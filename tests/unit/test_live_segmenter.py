from __future__ import annotations

import array
import math
from collections.abc import Iterable

import pytest

from voxmancer.live.segmenter import (
    SegmentAudio,
    SegmentClosed,
    Segmenter,
    SegmenterConfig,
    VadChanged,
)
from voxmancer.live.vad import EnergyVad


def tone(seconds: float, amplitude: float = 0.2, freq: float = 220.0) -> bytes:
    data = array.array("h")
    for index in range(int(16000 * seconds)):
        value = amplitude * math.sin(2 * math.pi * freq * index / 16000)
        data.append(int(value * 32767))
    return data.tobytes()


def silence(seconds: float) -> bytes:
    return b"\x00\x00" * int(16000 * seconds)


def make(**overrides: object) -> Segmenter:
    config = SegmenterConfig(**overrides)  # type: ignore[arg-type]
    return Segmenter(config=config, vad=EnergyVad(threshold=0.006))


def segment_events(events: Iterable[object]) -> list[SegmentAudio]:
    return [event.audio for event in events if isinstance(event, SegmentClosed)]


def test_short_blip_is_ignored() -> None:
    speech = make(min_speech_ms=120)
    events = speech.feed(tone(0.04) + silence(1.0))
    assert segment_events(events) == []
    assert not speech.in_speech


def test_pre_roll_keeps_first_syllable() -> None:
    speech = make(pre_roll_ms=300, min_speech_ms=120, min_silence_ms=500)
    events = speech.feed(silence(0.4) + tone(0.5) + silence(0.8))
    segments = segment_events(events)
    assert len(segments) == 1
    segment = segments[0]
    # Speech starts at 0.4 s; the 300 ms pre-roll must start before it.
    assert segment.start_s == pytest.approx(0.1, abs=0.03)
    assert segment.start_s < 0.4
    assert segment.duration_s >= 0.5
    assert segment.end_s >= 0.9
    assert any(isinstance(event, VadChanged) and event.speech for event in events)
    assert any(isinstance(event, VadChanged) and not event.speech for event in events)


def test_flush_closes_active_segment() -> None:
    speech = make(min_speech_ms=120)
    speech.feed(silence(0.2) + tone(0.7))
    assert speech.in_speech
    events = speech.flush(closed_at=123.0)
    segments = segment_events(events)
    assert len(segments) == 1
    assert segments[0].closed_at == 123.0
    assert segments[0].duration_s >= 0.7
    # A flushed segment is final even if the trailing silence was short.
    assert segment_events(speech.feed(silence(0.1))) == []


def test_max_segment_splits_without_gap() -> None:
    speech = make(max_segment_s=1.0, min_speech_ms=120, min_silence_ms=500)
    events = speech.feed(silence(0.2) + tone(2.5) + silence(0.8))
    segments = segment_events(events)
    assert len(segments) == 3
    assert [round(segment.start_s, 2) for segment in segments] == [0.0, 1.0, 2.0]
    # 0.2 s pre-roll + 2.5 s speech + 0.3 s post-roll.
    assert sum(segment.duration_s for segment in segments) == pytest.approx(3.0, abs=0.05)
    assert all(segment.duration_s <= 1.01 for segment in segments)


def test_silence_only_has_no_segment() -> None:
    speech = make()
    events = speech.feed(silence(3.0))
    assert segment_events(events) == []
    assert speech.audio_clock_s == pytest.approx(3.0)


def test_current_audio_snapshot() -> None:
    speech = make(min_speech_ms=120)
    speech.feed(silence(0.2) + tone(0.8))
    snapshot = speech.current_audio()
    assert snapshot is not None
    assert snapshot.duration_s >= 0.8
    assert snapshot.start_s <= 0.2


def test_partial_frames_are_buffered() -> None:
    speech = make()
    pcm = tone(0.2)
    # Feed in odd chunks; only complete 20 ms frames are consumed.
    events = speech.feed(pcm[:100])
    assert speech.audio_clock_s == 0.0
    assert segment_events(events) == []
    speech.feed(pcm[100:700])
    assert speech.audio_clock_s == pytest.approx(0.02, abs=0.001)
    speech.feed(pcm[700:])
    assert speech.audio_clock_s == pytest.approx(0.2, abs=0.001)


def test_reset_clears_state() -> None:
    speech = make()
    speech.feed(silence(0.2) + tone(0.5))
    speech.reset()
    assert not speech.in_speech
    assert speech.audio_clock_s == 0.0
    assert speech.current_audio() is None
