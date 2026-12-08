"""Tests for transcript export writers (TXT, JSON, SRT, VTT, Markdown)."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from pathlib import Path

import pytest

from voxmancer.export import (
    to_json,
    to_markdown,
    to_srt,
    to_txt,
    to_vtt,
    write_export,
)
from voxmancer.models import (
    EngineInfo,
    Segment,
    TranscriptionResult,
    Word,
    WordTimestampsInfo,
)

SRT_TIMESTAMP = re.compile(r"^\d{2}:\d{2}:\d{2},\d{3} --> \d{2}:\d{2}:\d{2},\d{3}$", re.MULTILINE)
VTT_TIMESTAMP = re.compile(r"^\d{2}:\d{2}:\d{2}\.\d{3} --> \d{2}:\d{2}:\d{2}\.\d{3}$", re.MULTILINE)


@pytest.fixture
def result() -> TranscriptionResult:
    first_words = [
        Word(text="Hello", start=0.0, end=0.4),
        Word(text="world", start=0.4, end=0.9),
        Word(text="again.", start=0.9, end=1.4),
    ]
    second_words = [
        Word(text="Second", start=1.4, end=1.8),
        Word(text="segment.", start=1.8, end=2.5),
    ]
    return TranscriptionResult(
        text="Hello world again. Second segment.",
        language_requested="en",
        language_detected="en",
        duration_s=2.5,
        segments=[
            Segment(index=0, start=0.0, end=1.4, text="Hello world again.", words=first_words),
            Segment(index=1, start=1.4, end=2.5, text="Second segment.", words=second_words),
        ],
        engine=EngineInfo(id="fake", version="0.1.0", model="tiny", device="cpu"),
        word_timestamps=WordTimestampsInfo(supported=True, resolution_ms=10, source="engine"),
    )


def test_txt_joins_segments_with_trailing_newline(result: TranscriptionResult) -> None:
    assert to_txt(result) == "Hello world again.\nSecond segment.\n"


def test_txt_keeps_empty_segments() -> None:
    result = _result_with_segments([Segment(index=0, start=0.0, end=1.0, text="Kept")])
    result.segments.append(Segment(index=1, start=1.0, end=1.5, text=""))
    assert to_txt(result) == "Kept\n\n"


def test_json_round_trip_matches_model_dict(result: TranscriptionResult) -> None:
    payload = json.loads(to_json(result))
    assert payload == result.to_dict()
    assert payload["text"] == "Hello world again. Second segment."
    assert payload["engine"]["id"] == "fake"
    assert payload["language"] == {"requested": "en", "detected": "en"}
    assert len(payload["segments"]) == 2
    assert payload["segments"][0]["words"][0] == {"text": "Hello", "start": 0.0, "end": 0.4}


def test_json_keeps_empty_segments(result: TranscriptionResult) -> None:
    result.segments.append(Segment(index=2, start=2.5, end=2.6, text=""))
    payload = json.loads(to_json(result))
    assert len(payload["segments"]) == 3


def test_json_ends_with_newline(result: TranscriptionResult) -> None:
    assert to_json(result).endswith("}\n")


def test_srt_cues_are_indexed_and_ordered(result: TranscriptionResult) -> None:
    srt = to_srt(result)
    blocks = [block for block in srt.split("\n\n") if block]
    assert len(blocks) == 2

    first = blocks[0].splitlines()
    assert first[0] == "1"
    assert first[1] == "00:00:00,000 --> 00:00:01,400"
    assert first[2] == "Hello world again."

    second = blocks[1].splitlines()
    assert second[0] == "2"
    assert second[1] == "00:00:01,400 --> 00:00:02,500"
    assert second[2] == "Second segment."

    assert SRT_TIMESTAMP.findall(srt) == [
        "00:00:00,000 --> 00:00:01,400",
        "00:00:01,400 --> 00:00:02,500",
    ]
    assert srt.endswith("\n\n")


def test_srt_skips_empty_segments() -> None:
    result = _result_with_segments(
        [
            Segment(index=0, start=0.0, end=1.0, text="One"),
            Segment(index=1, start=1.0, end=2.0, text="   "),
            Segment(index=2, start=2.0, end=3.0, text="Two"),
        ]
    )
    srt = to_srt(result)
    assert "1\n00:00:00,000 --> 00:00:01,000\nOne" in srt
    assert "2\n00:00:02,000 --> 00:00:03,000\nTwo" in srt
    assert srt.count("-->") == 2


def test_vtt_header_and_cues(result: TranscriptionResult) -> None:
    vtt = to_vtt(result)
    assert vtt.startswith("WEBVTT\n\n")
    blocks = vtt[len("WEBVTT\n\n") :].split("\n\n")
    first = blocks[0].splitlines()
    assert first[0] == "00:00:00.000 --> 00:00:01.400"
    assert first[1] == "Hello world again."
    second = blocks[1].splitlines()
    assert second[0] == "00:00:01.400 --> 00:00:02.500"
    assert second[1] == "Second segment."
    assert VTT_TIMESTAMP.findall(vtt) == [
        "00:00:00.000 --> 00:00:01.400",
        "00:00:01.400 --> 00:00:02.500",
    ]


def test_markdown_has_metadata_and_segment_times(result: TranscriptionResult) -> None:
    markdown = to_markdown(result)
    assert markdown.startswith("# Transcript\n")
    assert "- Engine: fake 0.1.0 (model: tiny, device: cpu)" in markdown
    assert "- Language: en" in markdown
    assert "- Duration: 00:00:02.500" in markdown
    assert "**[00:00:00.000]** Hello world again." in markdown
    assert "**[00:00:01.400]** Second segment." in markdown
    assert markdown.index("**[00:00:00.000]**") < markdown.index("**[00:00:01.400]**")


def test_markdown_skips_empty_segments_and_reports_requested_language() -> None:
    result = _result_with_segments(
        [
            Segment(index=0, start=0.0, end=1.0, text="Only line"),
            Segment(index=1, start=1.0, end=2.0, text=""),
        ]
    )
    result.language_requested = "auto"
    result.language_detected = None
    markdown = to_markdown(result)
    assert markdown.count("**[") == 1
    assert "- Language: auto (requested)" in markdown


def test_timestamps_clamp_at_zero_and_cross_a_minute() -> None:
    result = _result_with_segments(
        [
            Segment(index=0, start=-0.5, end=59.999, text="Starts before zero"),
            Segment(index=1, start=59.999, end=60.001, text="Crosses a minute"),
            Segment(index=2, start=3599.999, end=3600.0, text="Crosses an hour"),
        ]
    )
    srt = to_srt(result)
    assert "00:00:00,000 --> 00:00:59,999" in srt
    assert "00:00:59,999 --> 00:01:00,001" in srt
    assert "00:59:59,999 --> 01:00:00,000" in srt

    vtt = to_vtt(result)
    assert "00:00:00.000 --> 00:00:59.999" in vtt
    assert "00:00:59.999 --> 00:01:00.001" in vtt

    markdown = to_markdown(result)
    assert "**[00:00:00.000]** Starts before zero" in markdown
    assert "**[00:00:59.999]** Crosses a minute" in markdown
    assert "**[00:59:59.999]** Crosses an hour" in markdown

    txt = to_txt(result)
    assert txt.startswith("Starts before zero\n")


def test_timestamp_rounds_halfway_up_instead_of_truncating() -> None:
    # 59.9996 s * 1000 = 59999.6 ms -> 60000 ms, i.e. exactly one minute.
    result = _result_with_segments([Segment(index=0, start=0.0, end=59.9996, text="Edge")])
    assert "00:00:00,000 --> 00:01:00,000" in to_srt(result)


@pytest.mark.parametrize(
    ("fmt", "writer"),
    [
        ("txt", to_txt),
        ("json", to_json),
        ("srt", to_srt),
        ("vtt", to_vtt),
        ("md", to_markdown),
        ("markdown", to_markdown),
    ],
)
def test_write_export_writes_same_content(
    result: TranscriptionResult,
    tmp_path: Path,
    fmt: str,
    writer: Callable[[TranscriptionResult], str],
) -> None:
    target = write_export(result, fmt, tmp_path / "nested" / "deeper" / f"transcript.{fmt}")
    assert target == tmp_path / "nested" / "deeper" / f"transcript.{fmt}"
    assert target.exists()
    written = target.read_text(encoding="utf-8")
    assert written == writer(result)
    assert "\r" not in written


def test_write_export_is_case_insensitive_and_strips(
    result: TranscriptionResult, tmp_path: Path
) -> None:
    target = write_export(result, " SRT ", tmp_path / "transcript.srt")
    assert target.read_text(encoding="utf-8") == to_srt(result)


def test_write_export_unknown_format_raises(result: TranscriptionResult, tmp_path: Path) -> None:
    target = tmp_path / "transcript.docx"
    with pytest.raises(ValueError, match="unknown export format"):
        write_export(result, "docx", target)
    assert not target.exists()


def _result_with_segments(segments: list[Segment]) -> TranscriptionResult:
    return TranscriptionResult(
        text=" ".join(segment.text for segment in segments).strip(),
        language_requested="en",
        duration_s=max((segment.end for segment in segments), default=0.0),
        segments=segments,
        engine=EngineInfo(id="fake", version="0.1.0", model="tiny", device="cpu"),
        word_timestamps=WordTimestampsInfo(supported=False, resolution_ms=None, source=None),
    )
