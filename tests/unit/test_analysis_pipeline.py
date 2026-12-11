from __future__ import annotations

import math
from pathlib import Path
from types import SimpleNamespace

import pytest

from voxmancer.analysis.diarization import DiarizationRequest, FakeDiarizer
from voxmancer.analysis.llm.pipeline import (
    AnalysisSource,
    SourceSegment,
    build_chunks,
    run_analysis,
)
from voxmancer.analysis.models import SpeakerTurn, assign_speakers


def _tone_wav(path: Path, *, bursts: int = 2) -> Path:
    import wave

    rate = 16000
    samples = bytearray()
    for _ in range(bursts):
        for index in range(rate // 2):
            value = int(8000 * math.sin(2 * math.pi * 220 * index / rate))
            samples += value.to_bytes(2, "little", signed=True)
        samples += b"\x00\x00" * (rate // 2)
    with wave.open(str(path), "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(bytes(samples))
    return path


def test_fake_diarizer_splits_speech_and_marks_synthetic(tmp_path: Path) -> None:
    audio = _tone_wav(tmp_path / "clip.wav")
    result = FakeDiarizer().diarize(DiarizationRequest(audio))
    assert result.speaker_count >= 2
    assert {turn.speaker for turn in result.turns} == {"S1", "S2"}
    assert "synthetic_backend" in result.warnings
    assert all(turn.confidence is None for turn in result.turns)


def test_assign_speakers_uses_largest_overlap_and_keeps_gaps_null() -> None:
    turns = [
        SpeakerTurn(0.0, 2.0, "S1"),
        SpeakerTurn(2.0, 4.0, "S2"),
    ]
    mapping = assign_speakers([(0, 0.5, 1.5), (1, 1.9, 2.6), (2, 8.0, 9.0)], turns)
    assert mapping[0] == "S1"
    assert mapping[1] == "S2"
    assert mapping[2] is None


def test_build_chunks_respects_budget_without_splitting_words() -> None:
    segments = [
        SourceSegment(index=i, start=float(i), end=float(i + 1), text="palabra " * 40)
        for i in range(20)
    ]
    chunks = build_chunks(segments, max_chars=500)
    assert len(chunks) > 1
    for chunk in chunks:
        assert len(" ".join(_line_text(item) for item in chunk)) <= 700


def _line_text(segment: SourceSegment) -> str:
    return f"[{segment.index}] {segment.text}"


class FakeClient:
    def __init__(self, *, max_context_tokens: int = 1000) -> None:
        self.config = SimpleNamespace(
            model="fake",
            host="127.0.0.1",
            max_context_tokens=max_context_tokens,
            temperature=0.0,
        )
        self.calls = 0

    async def chat_json(self, messages, *, max_tokens=None):
        self.calls += 1
        return (
            {
                "title": "Resumen",
                "overview": "Todo el contenido",
                "topics": [{"title": "Tema", "summary": "Detalle", "segment_ids": [0, 1, 2]}],
                "decisions": [{"text": "Decisión", "segment_ids": [0]}],
                "action_items": [],
                "open_questions": [],
                "warnings": [],
            },
            SimpleNamespace(input_tokens=10, output_tokens=5),
        )


def _is_consolidation(messages) -> bool:
    return any("Consolida" in message["content"] for message in messages)


def _source(count: int, *, complete: bool = True) -> AnalysisSource:
    return AnalysisSource(
        job_id="job",
        language="es",
        complete=complete,
        revision="r1",
        segments=[
            SourceSegment(
                index=index,
                start=float(index),
                end=float(index + 1),
                text="contenido de la reunion " * 20,
            )
            for index in range(count)
        ],
    )


@pytest.mark.asyncio
async def test_long_transcript_is_chunked_and_consolidated() -> None:
    client = FakeClient(max_context_tokens=1000)
    outcome = await run_analysis(client, _source(30))
    assert outcome.provenance["chunks"] > 1
    assert outcome.provenance["tree_depth"] >= 1
    assert client.calls > outcome.provenance["chunks"]
    assert outcome.output.decisions[0].segment_ids == [0]


@pytest.mark.asyncio
async def test_incomplete_source_is_flagged() -> None:
    client = FakeClient()
    outcome = await run_analysis(client, _source(2, complete=False))
    assert "source_session_incomplete" in outcome.warnings
    assert outcome.provenance["source_complete"] is False
