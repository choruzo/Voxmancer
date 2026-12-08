from __future__ import annotations

import pytest

from voxmancer.models import (
    EngineInfo,
    ResultValidationError,
    Segment,
    TranscriptionResult,
    Word,
    WordTimestampsInfo,
)
from voxmancer.transcripts.validate import validate_result


def make_result(segments: list[Segment], duration: float = 10.0) -> TranscriptionResult:
    return TranscriptionResult(
        text=" ".join(s.text for s in segments),
        language_requested="es",
        duration_s=duration,
        segments=segments,
        engine=EngineInfo(id="fake", version="0", model="fake", device="cpu"),
        word_timestamps=WordTimestampsInfo(True, 10, "test"),
    )


def test_accepts_valid_result() -> None:
    result = make_result(
        [
            Segment(0, 0.0, 2.0, "hola", [Word("hola", 0.1, 0.5)]),
            Segment(1, 2.0, 4.0, "mundo", [Word("mundo", 2.1, 2.8)]),
        ]
    )
    assert validate_result(result) == []


def test_rejects_overlap() -> None:
    result = make_result(
        [
            Segment(0, 0.0, 3.0, "a"),
            Segment(1, 2.5, 4.0, "b"),
        ]
    )
    with pytest.raises(ResultValidationError):
        validate_result(result)


def test_rejects_out_of_bounds() -> None:
    result = make_result([Segment(0, 0.0, 12.0, "a")], duration=10.0)
    with pytest.raises(ResultValidationError):
        validate_result(result)


def test_rejects_word_out_of_order() -> None:
    result = make_result(
        [
            Segment(
                0,
                0.0,
                2.0,
                "a b",
                [Word("a", 0.5, 0.9), Word("b", 0.2, 0.4)],
            )
        ]
    )
    with pytest.raises(ResultValidationError):
        validate_result(result)


def test_warns_when_auto_language_has_no_label() -> None:
    result = make_result([Segment(0, 0.0, 1.0, "a")])
    result.language_requested = "auto"
    warnings = validate_result(result)
    assert any(w["code"] == "language_not_reported" for w in warnings)


def test_warns_when_word_timestamps_are_declared_but_missing() -> None:
    result = make_result([Segment(0, 0.0, 1.0, "a")])
    warnings = validate_result(result)
    assert any(w["code"] == "no_word_timestamps" for w in warnings)
