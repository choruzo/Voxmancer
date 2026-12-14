from __future__ import annotations

import array
import asyncio
import math
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, cast

import pytest

from voxmancer.engines.fake import FakeEngine
from voxmancer.engines.registry import EngineRegistry
from voxmancer.jobs.manager import JobManager
from voxmancer.live.segmenter import SegmentAudio, SegmentClosed
from voxmancer.live.session import LiveSession, LiveSessionConfig, LiveState
from voxmancer.models import TranscriptionResult
from voxmancer.settings import Settings


def tone(seconds: float, amplitude: float = 0.2) -> bytes:
    data = array.array("h")
    for index in range(int(16_000 * seconds)):
        data.append(int(amplitude * 32767 * math.sin(2 * math.pi * 220 * index / 16_000)))
    return data.tobytes()


def silence(seconds: float) -> bytes:
    return b"\x00\x00" * int(16_000 * seconds)


def frames(pcm: bytes, *, frame_ms: int = 100, start: int = 0) -> list[bytes]:
    block = 16_000 * frame_ms // 1000 * 2
    return [
        pcm[offset : offset + block]
        for offset in range(0, len(pcm), block)
        if len(pcm[offset : offset + block]) == block
    ]


def make_session(
    settings: Settings, engine: FakeEngine, *, partials: bool = False
) -> tuple[LiveSession, JobManager]:
    settings.ensure_dirs()
    registry = EngineRegistry({engine.id: cast(Any, engine)})
    manager = JobManager(settings, cast(Any, None), registry)
    session = LiveSession(
        session_id="test-session",
        config=LiveSessionConfig(
            engine_id=engine.id,
            model=engine.capabilities.models[0],
            language="es",
            partials=partials,
            frame_ms=100,
        ),
        settings=settings,
        engine=cast(Any, engine),
        runner=manager,
        engine_slot=lambda: manager.inference_slot(engine.id),
    )
    return session, manager


async def feed(session: LiveSession, pcm: bytes, *, start: int = 0) -> None:
    for offset, chunk in enumerate(frames(pcm), start=start):
        await session.push_frame(offset, 0, chunk)


async def collect(session: LiveSession) -> list[dict[str, Any]]:
    events: list[dict[str, Any]] = []
    for _ in range(2000):
        event = await session.next_event(0.05)
        if event is None:
            break
        events.append(event)
    return events


def live_settings(tmp_path: Path, **overrides: Any) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        live_partial_interval_ms=100,
        **overrides,
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("close_while_waiting", [False, True])
async def test_closed_segment_skips_queued_partial(
    tmp_path: Path, close_while_waiting: bool
) -> None:
    """FR-72: a queued preview must never delay the final of a closed segment."""
    engine = FakeEngine()
    session, _ = make_session(live_settings(tmp_path), engine, partials=True)
    audio = SegmentAudio(1, 0, tone(1.0), time.monotonic())
    waiting = asyncio.Event()
    release = asyncio.Event()

    @asynccontextmanager
    async def slot() -> AsyncIterator[None]:
        waiting.set()
        await release.wait()
        yield

    session.engine_slot = slot
    if not close_while_waiting:
        await session._handle_events([SegmentClosed(audio)])
    task = asyncio.create_task(session._run_inference(audio, final=False))
    if close_while_waiting:
        await asyncio.wait_for(waiting.wait(), 2)
        await session._handle_events([SegmentClosed(audio)])
    release.set()
    await task
    assert engine.max_active == 0
    assert waiting.is_set() is close_while_waiting
    assert session._pending_ids == {1}
    closed = await session._segment_queue.get()
    assert closed is not None
    await session._run_inference(closed, final=True)
    assert engine.max_active == 1
    assert session._integrity()["complete"]
    assert session._final_ids == {1}


@pytest.mark.parametrize("reason", ["empty", "timeout"])
def test_late_partial_does_not_restore_dropped_segment(tmp_path: Path, reason: str) -> None:
    """FR-72: a second engine slot may finish a preview after segment_dropped."""
    from unittest.mock import Mock

    session, _ = make_session(live_settings(tmp_path), FakeEngine(), partials=True)
    audio = SegmentAudio(1, 0, tone(1.0), time.monotonic())
    session._segment_failed(1, reason, final=True)
    session._partial_result(audio, Mock(text="preview", segments=[]))
    assert session._first_partial_at is None
    assert not session._partial_revisions


def test_partial_is_copied_only_when_due(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    session, _ = make_session(live_settings(tmp_path), FakeEngine(), partials=True)
    session._segmenter.feed(tone(1.2))
    start = time.monotonic()
    session._maybe_partial()
    assert session._partial_queue.get_nowait().closed_at >= start
    monkeypatch.setattr(session._segmenter, "current_audio", lambda: pytest.fail("extra copy"))
    session._last_partial_at = time.monotonic()
    session._maybe_partial()


@pytest.mark.asyncio
async def test_complete_session_reports_integrity(tmp_path: Path) -> None:
    settings = live_settings(tmp_path)
    session, _ = make_session(settings, FakeEngine())
    await session.start()
    await feed(session, silence(0.2) + tone(1.2) + silence(0.8))
    await session.stop()
    assert await session.wait_finished(5.0)
    events = await collect(session)
    completed = [event for event in events if event["type"] == "completed"][-1]
    assert completed["complete"] is True
    assert completed["integrity"]["completed_segments"] == 1
    assert completed["integrity"]["failed_segments"] == 0
    assert completed["integrity"]["missing_segments"] == 0
    assert session.state is LiveState.COMPLETED
    metrics = completed["metrics"]
    assert metrics["first_partial_from_session_s"] is None  # final-only
    assert metrics["first_partial_from_voice_s"] is None
    assert metrics["inference_start_delay_s"] >= 0
    assert metrics["inference_start_delay_max_s"] >= metrics["inference_start_delay_s"]
    assert 0 <= metrics["inference_local_delay_s"] <= metrics["inference_start_delay_s"]
    assert list((settings.work_dir / "live").glob("*.wav")) == []


@pytest.mark.asyncio
async def test_latency_metrics_separate_session_voice_and_inference(tmp_path: Path) -> None:
    settings = live_settings(tmp_path)
    session, _ = make_session(settings, FakeEngine(), partials=True)
    await session.start()
    await feed(session, silence(0.1) + tone(2.0))
    await asyncio.sleep(0.5)
    await session.stop()
    assert await session.wait_finished(5.0)
    events = await collect(session)
    completed = [event for event in events if event["type"] == "completed"][-1]
    metrics = completed["metrics"]
    assert metrics["first_partial_from_session_s"] is not None
    assert metrics["first_partial_from_voice_s"] is not None
    assert metrics["first_partial_from_voice_s"] <= metrics["first_partial_from_session_s"]
    assert metrics["inference_start_delay_s"] >= 0


@pytest.mark.asyncio
async def test_failed_final_marks_session_incomplete_and_drops_partial(
    tmp_path: Path,
) -> None:
    settings = live_settings(tmp_path)
    session, _ = make_session(settings, FakeEngine(fail=True), partials=True)
    await session.start()
    await feed(session, silence(0.2) + tone(1.2) + silence(0.8))
    await session.stop()
    assert await session.wait_finished(5.0)
    events = await collect(session)
    completed = [event for event in events if event["type"] == "completed"][-1]
    assert completed["complete"] is False
    assert completed["result_status"] == "incomplete"
    assert completed["integrity"]["failed_segments"] == 1
    assert completed["integrity"]["completed_segments"] == 0
    assert any(event["type"] == "segment_dropped" for event in events)
    assert session.state is LiveState.COMPLETED_INCOMPLETE


@pytest.mark.asyncio
async def test_empty_final_is_not_presented_as_complete(tmp_path: Path) -> None:
    class EmptyEngine(FakeEngine):
        def transcribe_controlled(self, request, *, cancel_event, timeout_s):  # type: ignore[no-untyped-def]
            result: TranscriptionResult = super().transcribe_controlled(
                request, cancel_event=cancel_event, timeout_s=timeout_s
            )
            result.text = "   "
            result.segments = []
            return result

    settings = live_settings(tmp_path)
    session, _ = make_session(settings, EmptyEngine())
    await session.start()
    await feed(session, silence(0.2) + tone(1.2) + silence(0.8))
    await session.stop()
    assert await session.wait_finished(5.0)
    events = await collect(session)
    completed = [event for event in events if event["type"] == "completed"][-1]
    assert completed["integrity"]["empty_segments"] == 1
    assert completed["complete"] is False


@pytest.mark.asyncio
async def test_sequence_gap_advances_the_audio_clock(tmp_path: Path) -> None:
    settings = live_settings(tmp_path)
    session, _ = make_session(settings, FakeEngine())
    await session.start()
    await feed(session, silence(0.2), start=0)
    await asyncio.sleep(0.05)
    before = session.audio_clock_s
    # Skip four 100 ms frames and send the next one.
    await feed(session, tone(0.2), start=6)
    await asyncio.sleep(0.1)
    after = session.audio_clock_s
    assert after >= before + 0.4
    integrity = session._integrity()
    assert integrity["frames_lost"] == 4
    assert any(item["reason"] == "sequence_gap" for item in integrity["unknown_intervals"])
    await session.disconnect()
    assert await session.wait_finished(5.0)


@pytest.mark.asyncio
async def test_pause_gap_is_recorded_as_paused_not_lost(tmp_path: Path) -> None:
    settings = live_settings(tmp_path)
    session, _ = make_session(settings, FakeEngine())
    await session.start()
    await feed(session, silence(0.2), start=0)
    await asyncio.sleep(0.05)
    await session.pause()
    await asyncio.sleep(0.05)
    await session.resume()
    await asyncio.sleep(0.05)
    await feed(session, tone(0.2), start=12)
    await asyncio.sleep(0.1)
    integrity = session._integrity()
    assert integrity["frames_lost"] == 0
    assert integrity["paused_audio_s"] > 0
    assert any(item["reason"] == "paused" for item in integrity["unknown_intervals"])
    await session.disconnect()
    assert await session.wait_finished(5.0)


@pytest.mark.asyncio
async def test_disconnect_during_inference_waits_for_the_engine(tmp_path: Path) -> None:
    settings = live_settings(tmp_path)
    engine = FakeEngine(delay_s=5.0)
    session, manager = make_session(settings, engine)
    await session.start()
    await feed(session, silence(0.2) + tone(1.2) + silence(0.8))
    await asyncio.sleep(0.3)
    started = time.monotonic()
    await session.disconnect()
    assert await session.wait_finished(3.0)
    elapsed = time.monotonic() - started
    assert elapsed < 3.0
    assert session.state is LiveState.CANCELLED
    assert manager.active_processes == 0
    assert list((settings.work_dir / "live").glob("*.wav")) == []


@pytest.mark.asyncio
async def test_terminal_events_are_not_dropped_by_a_full_normal_queue(
    tmp_path: Path,
) -> None:
    settings = live_settings(tmp_path, live_max_event_queue=2)
    session, _ = make_session(settings, FakeEngine())
    for index in range(10):
        session._emit({"type": "stats", "index": index})
    session._emit({"type": "final", "segment_id": 1, "text": "ok"})
    assert not session.critical_events.empty()
    event = session.critical_events.get_nowait()
    assert event["type"] == "final"
