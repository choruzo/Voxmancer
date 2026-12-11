"""Derived analysis over a finished transcription (M6).

The package keeps two independent concerns:

- ``diarization``: optional local speaker clustering over the full audio;
- ``llm``: structured summaries/minutes through an OpenAI-compatible endpoint.

Both run as ``analysis_jobs`` with their own lifecycle and budget (ADR 0022);
they never acquire an ASR engine slot.
"""

from __future__ import annotations

from voxmancer.analysis.models import (
    ANALYSIS_STATUSES,
    DiarizationResult,
    SpeakerTurn,
)

__all__ = ["ANALYSIS_STATUSES", "DiarizationResult", "SpeakerTurn"]
