from __future__ import annotations

import pytest

from voxmancer.analysis.llm.schemas import LlmOutput, validate_output


def _payload() -> dict:
    return {
        "title": "Reunión",
        "overview": "Se habló del despliegue.",
        "topics": [{"title": "Despliegue", "summary": "Se revisó.", "segment_ids": [0, 1]}],
        "decisions": [{"text": "Desplegar el viernes", "segment_ids": [1]}],
        "action_items": [
            {
                "task": "Preparar el release",
                "owner": "Ana",
                "due_date": "2026-12-20",
                "segment_ids": [1],
            }
        ],
        "open_questions": [{"text": "¿Hay presupuesto?", "segment_ids": [0]}],
        "warnings": [],
    }


def test_valid_output_keeps_citations() -> None:
    report = validate_output(
        _payload(),
        segment_texts={0: "Hablemos del despliegue", 1: "Ana dijo: desplegamos el 2026-12-20"},
    )
    assert not report.dropped
    assert report.output.decisions[0].segment_ids == [1]
    assert report.output.action_items[0].owner == "Ana"
    assert report.output.action_items[0].due_date == "2026-12-20"


def test_nonexistent_citations_are_dropped_not_repaired() -> None:
    payload = _payload()
    payload["decisions"][0]["segment_ids"] = [99]
    payload["topics"][0]["segment_ids"] = [98]
    report = validate_output(payload, segment_texts={0: "hola"})
    assert report.dropped >= 2
    assert report.output.topics == []
    assert report.output.decisions == []
    assert "dropped_decision_without_valid_citation" in report.warnings


def test_unverified_owner_and_date_are_flagged_and_removed() -> None:
    report = validate_output(
        _payload(),
        segment_texts={0: "hola", 1: "hay que preparar el release"},
    )
    assert report.output.action_items[0].owner is None
    assert "owner_unverified_removed" in report.warnings
    assert report.output.action_items[0].due_date is None
    assert "date_unverified_removed" in report.warnings


def test_invalid_date_is_cleared_with_warning() -> None:
    payload = _payload()
    payload["action_items"][0]["due_date"] = "el viernes"
    report = validate_output(payload, segment_texts={0: "hola", 1: "preparar release"})
    assert report.output.action_items[0].due_date is None
    assert "date_invalid_removed" in report.warnings


def test_invalid_schema_is_rejected() -> None:
    with pytest.raises(ValueError):
        validate_output(
            {"overview": 3, "topics": "not-a-list"},
            segment_texts={0: "hola"},
        )


def test_empty_llm_output_is_valid() -> None:
    report = validate_output(LlmOutput(), segment_texts={})
    assert report.output.decisions == []
    assert not report.dropped


def test_relative_deadlines_need_literal_evidence():
    payload = _payload()
    task = payload["action_items"][0]
    task.update(due_date=None, due_text="el miércoles")
    texts = {0: "Marta preparará la guía el miércoles", 1: "Otro asunto"}
    task["segment_ids"] = [0]
    assert (
        validate_output(payload, segment_texts=texts).output.action_items[0].due_text
        == "el miércoles"
    )
    task["due_text"] = "el jueves"
    assert validate_output(payload, segment_texts=texts).output.action_items[0].due_text is None
