"""Small, explicit models shared by every analysis backend.

Nothing here represents a person: speakers are cluster labels (``S1``, ``S2``)
and confidence is optional. The ASR text and timestamps are never rewritten by
diarization.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

SCHEMA_VERSION = "1"

ANALYSIS_STATUSES = frozenset({"queued", "running", "succeeded", "failed", "cancelled"})
TERMINAL_ANALYSIS_STATUSES = frozenset({"succeeded", "failed", "cancelled"})
ANALYSIS_KINDS = frozenset({"diarization", "llm"})
LLM_PROFILES = frozenset({"summary", "minutes", "actions", "custom"})


@dataclass(frozen=True)
class SpeakerTurn:
    start: float
    end: float
    speaker: str
    confidence: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "speaker": self.speaker,
            "confidence": self.confidence,
        }


@dataclass(frozen=True)
class DiarizationResult:
    turns: list[SpeakerTurn]
    speaker_count: int
    backend: dict[str, Any]
    warnings: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": SCHEMA_VERSION,
            "speaker_count": self.speaker_count,
            "turns": [turn.to_dict() for turn in self.turns],
            "backend": self.backend,
            "warnings": self.warnings,
        }


def assign_speakers(
    segments: list[tuple[int, float, float]],
    turns: list[SpeakerTurn],
) -> dict[int, str | None]:
    """Map each segment to the speaker with the largest temporal overlap.

    A segment with no overlap is explicitly ``None``; it is never assigned to
    the nearest speaker because that would invent an attribution.
    """
    mapping: dict[int, str | None] = {}
    for index, start, end in segments:
        best_speaker: str | None = None
        best_overlap = 0.0
        for turn in turns:
            overlap = min(end, turn.end) - max(start, turn.start)
            if overlap > best_overlap:
                best_overlap = overlap
                best_speaker = turn.speaker
        mapping[index] = best_speaker
    return mapping


def normalize_label(speaker: int) -> str:
    """Cluster labels are ``S1..Sn`` and carry no identity."""
    return f"S{max(1, speaker)}"
