"""Structural validation of transcription results.

Engines are external processes; their output is untrusted. This module rejects
structurally impossible results (negative times, overlaps, words outside their
segment) and records non-fatal anomalies as warnings.
"""

from __future__ import annotations

import math
from typing import Any

from voxmancer.models import ResultValidationError, TranscriptionResult

DEFAULT_TOLERANCE_S = 0.05


def validate_result(
    result: TranscriptionResult,
    *,
    tolerance_s: float = DEFAULT_TOLERANCE_S,
) -> list[dict[str, Any]]:
    """Validate ``result`` in place and return extra warnings.

    Raises ``ResultValidationError`` when the result cannot be represented
    honestly (negative/NaN times, segments out of order or beyond the audio).
    """
    warnings: list[dict[str, Any]] = []
    if not math.isfinite(result.duration_s) or result.duration_s <= 0:
        raise ResultValidationError("audio duration must be a positive finite number")

    previous_end = 0.0
    for segment in result.segments:
        _check_interval(segment.start, segment.end, result.duration_s, tolerance_s, segment.index)
        if segment.start + tolerance_s < previous_end:
            raise ResultValidationError(
                f"segment {segment.index} overlaps or is out of order "
                f"({segment.start:.3f} < {previous_end:.3f})"
            )
        previous_end = max(previous_end, segment.end)

        previous_word_end = segment.start
        for word in segment.words:
            _check_interval(word.start, word.end, segment.end, tolerance_s, segment.index)
            if word.start + tolerance_s < previous_word_end:
                raise ResultValidationError(
                    f"word '{word.text}' in segment {segment.index} is out of order"
                )
            previous_word_end = max(previous_word_end, word.end)

        if segment.words and abs(segment.words[0].start - segment.start) > 1.0:
            warnings.append(
                {
                    "code": "segment_start_mismatch",
                    "message": "first word start differs from segment start by more than 1 s",
                    "segment": segment.index,
                }
            )

    if result.word_timestamps.supported and not any(s.words for s in result.segments):
        warnings.append(
            {
                "code": "no_word_timestamps",
                "message": "engine declares word timestamps but returned none",
            }
        )

    if result.language_requested == "auto" and result.language_detected is None:
        warnings.append(
            {
                "code": "language_not_reported",
                "message": "automatic language detection does not report the detected language",
            }
        )

    result.warnings.extend(warnings)
    return warnings


def _check_interval(start: float, end: float, limit: float, tolerance: float, index: int) -> None:
    if not (math.isfinite(start) and math.isfinite(end)):
        raise ResultValidationError(f"segment {index} contains a non-finite timestamp")
    if start < 0:
        raise ResultValidationError(f"segment {index} starts before zero")
    if end + tolerance < start:
        raise ResultValidationError(f"segment {index} ends before it starts")
    if start > limit + tolerance:
        raise ResultValidationError(f"segment {index} starts after the audio ends")
    if end > limit + tolerance:
        raise ResultValidationError(f"segment {index} ends after the audio ends")
