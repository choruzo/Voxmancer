"""Closed output schema and grounding checks for LLM analyses.

The schema is intentionally small. ``owner`` and ``due_date`` are nullable and
are never inferred: the prompt asks for ``null`` and the validator only flags a
value it cannot find in the cited segments (it does not silently rewrite it).
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field, ValidationError

_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


class Citation(BaseModel):
    segment_ids: list[int] = Field(default_factory=list, max_length=500)


class Topic(Citation):
    title: str = Field(default="", max_length=500)
    summary: str = Field(default="", max_length=4000)


class Decision(Citation):
    text: str = Field(default="", max_length=2000)


class ActionItem(Citation):
    task: str = Field(default="", max_length=1000)
    owner: str | None = Field(default=None, max_length=200)
    due_text: str | None = Field(default=None, max_length=100)
    due_date: str | None = Field(default=None, max_length=32)


class OpenQuestion(Citation):
    text: str = Field(default="", max_length=1000)


class LlmOutput(BaseModel):
    title: str | None = Field(default=None, max_length=300)
    overview: str = Field(default="", max_length=8000)
    topics: list[Topic] = Field(default_factory=list, max_length=60)
    decisions: list[Decision] = Field(default_factory=list, max_length=80)
    action_items: list[ActionItem] = Field(default_factory=list, max_length=80)
    open_questions: list[OpenQuestion] = Field(default_factory=list, max_length=60)
    warnings: list[str] = Field(default_factory=list, max_length=40)


@dataclass
class ValidationReport:
    output: LlmOutput
    warnings: list[str] = field(default_factory=list)
    dropped: int = 0
    citations_provided: int = 0
    citations_available: int = 0
    citations_dropped: int = 0
    owner_unverified: int = 0
    date_unverified: int = 0
    injection_dropped: int = 0
    semantic_grounding_checked: bool = False
    requires_human_review: bool = True


def _normalize(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def _cites(text: str, needle: str) -> bool:
    return _normalize(needle) in _normalize(text)


def _filter_ids(ids: list[int], valid: set[int]) -> list[int]:
    return [value for value in ids if value in valid]


def validate_output(
    payload: dict[str, Any] | LlmOutput,
    *,
    segment_texts: dict[int, str],
    suspicious_ids: set[int] | None = None,
) -> ValidationReport:
    """Validate schema and ground every citation on real segments.

    Items with citations that do not exist are dropped, not repaired. Items
    whose only support is a segment that looks like an instruction aimed at the
    model are dropped as ``dropped_instruction_injection``. A citation is
    availability, not semantic proof: ``semantic_grounding_checked`` is always
    false and human review remains required.
    """
    suspicious = suspicious_ids or set()
    warnings: list[str] = []
    dropped = 0
    injection_dropped = 0
    citations_provided = 0
    citations_available = 0
    citations_dropped = 0
    owner_unverified = 0
    date_unverified = 0
    try:
        output = payload if isinstance(payload, LlmOutput) else LlmOutput.model_validate(payload)
    except ValidationError as exc:
        raise ValueError(f"invalid LLM output schema: {exc.error_count()} error(s)") from exc

    valid_ids = set(segment_texts)

    def _count(ids: list[int]) -> list[int]:
        nonlocal citations_provided, citations_available, citations_dropped
        citations_provided += len(ids)
        kept = _filter_ids(ids, valid_ids)
        citations_available += len(kept)
        citations_dropped += len(ids) - len(kept)
        return kept

    def _only_injection(ids: list[int]) -> bool:
        nonlocal injection_dropped
        if suspicious and set(ids) <= suspicious:
            injection_dropped += 1
            return True
        return False

    topics: list[Topic] = []
    for topic in output.topics:
        ids = _count(topic.segment_ids)
        if not topic.title.strip() or not ids:
            warnings.append("dropped_topic_without_valid_citation")
            dropped += 1
            continue
        if _only_injection(ids):
            warnings.append("dropped_instruction_injection")
            dropped += 1
            continue
        topics.append(topic.model_copy(update={"segment_ids": ids}))

    decisions: list[Decision] = []
    for decision in output.decisions:
        ids = _count(decision.segment_ids)
        if not decision.text.strip() or not ids:
            warnings.append("dropped_decision_without_valid_citation")
            dropped += 1
            continue
        if _only_injection(ids):
            warnings.append("dropped_instruction_injection")
            dropped += 1
            continue
        decisions.append(decision.model_copy(update={"segment_ids": ids}))

    actions: list[ActionItem] = []
    for action in output.action_items:
        ids = _count(action.segment_ids)
        if not action.task.strip() or not ids:
            warnings.append("dropped_action_without_valid_citation")
            dropped += 1
            continue
        if _only_injection(ids):
            warnings.append("dropped_instruction_injection")
            dropped += 1
            continue
        cited_text = " ".join(segment_texts.get(index, "") for index in ids)
        owner = action.owner
        if owner is not None and owner.strip():
            if not _cites(cited_text, owner):
                warnings.append("owner_unverified_removed")
                owner_unverified += 1
                owner = None
        else:
            owner = None
        due = action.due_date
        if due is not None and due.strip():
            due = due.strip()
            if not _DATE.match(due):
                warnings.append("date_invalid_removed")
                date_unverified += 1
                due = None
            elif not _cites(cited_text, due):
                warnings.append("date_unverified_removed")
                date_unverified += 1
                due = None
        else:
            due = None
        relative = (action.due_text or "").strip() or None
        if relative and not any(_cites(segment_texts[i], relative) for i in ids):
            warnings.append("relative_date_unverified_removed")
            date_unverified += 1
            relative = None
        actions.append(
            action.model_copy(
                update={"segment_ids": ids, "owner": owner, "due_date": due, "due_text": relative}
            )
        )

    questions: list[OpenQuestion] = []
    for question in output.open_questions:
        ids = _count(question.segment_ids)
        if not question.text.strip() or not ids:
            warnings.append("dropped_question_without_valid_citation")
            dropped += 1
            continue
        if _only_injection(ids):
            warnings.append("dropped_instruction_injection")
            dropped += 1
            continue
        questions.append(question.model_copy(update={"segment_ids": ids}))

    cleaned = output.model_copy(
        update={
            "topics": topics,
            "decisions": decisions,
            "action_items": actions,
            "open_questions": questions,
            "warnings": [*output.warnings, *warnings][:40],
        }
    )
    return ValidationReport(
        output=cleaned,
        warnings=warnings,
        dropped=dropped,
        citations_provided=citations_provided,
        citations_available=citations_available,
        citations_dropped=citations_dropped,
        owner_unverified=owner_unverified,
        date_unverified=date_unverified,
        injection_dropped=injection_dropped,
    )
