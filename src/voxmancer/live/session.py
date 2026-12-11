"""One live transcription session.

A session owns the bounded audio queue, the VAD/segmenter, the final and
partial inference queues, and the server-to-client event stream. It never
persists audio or text; temporary segment WAVs live under ``data/work/live``
and are removed on completion, cancellation or failure.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from enum import StrEnum
from pathlib import Path
from threading import Event as ThreadEvent
from typing import Any, Protocol

from voxmancer.engines.base import Transcriber
from voxmancer.live.pcm import SAMPLE_RATE, write_wav
from voxmancer.live.protocol import (
    PROTOCOL_NAME,
    PROTOCOL_VERSION,
    error_event,
    warning_event,
)
from voxmancer.live.segmenter import (
    SegmentAudio,
    SegmentClosed,
    Segmenter,
    SegmenterConfig,
    VadChanged,
)
from voxmancer.live.vad import EnergyVad
from voxmancer.metrics import (
    INFERENCE_ERRORS,
    LIVE_AUDIO_INFERRED_SECONDS_TOTAL,
    LIVE_AUDIO_PROCESSED_SECONDS,
    LIVE_AUDIO_RECEIVED_SECONDS,
    LIVE_FINAL_LATENCY,
    LIVE_FIRST_PARTIAL,
    LIVE_FRAMES_TOTAL,
    LIVE_INFERENCE_SECONDS_TOTAL,
    LIVE_PARTIALS_TOTAL,
    LIVE_PROTOCOL_ERRORS,
    LIVE_QUEUE_LATENCY,
    LIVE_RTF_SUSTAINED,
    LIVE_SEGMENTS_DISCARDED,
    LIVE_SESSION_SECONDS,
    LIVE_SESSIONS_TOTAL,
    LIVE_VAD_LATENCY,
)
from voxmancer.models import (
    EngineCancelledError,
    EngineTimeoutError,
    TranscriptionRequest,
    TranscriptionResult,
    VoxmancerError,
)
from voxmancer.settings import Settings

log = logging.getLogger(__name__)


class BlockingRunner(Protocol):
    async def run_blocking(self, fn: Callable[..., Any], /, *args: Any, **kwargs: Any) -> Any: ...


class LiveState(StrEnum):
    READY = "ready"
    ACTIVE = "active"
    PAUSED = "paused"
    STOPPING = "stopping"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


_TERMINAL = {LiveState.COMPLETED, LiveState.FAILED, LiveState.CANCELLED}


class _Control(StrEnum):
    PAUSE = "pause"
    RESUME = "resume"
    STOP = "stop"


@dataclass(frozen=True)
class AudioChunk:
    sequence: int
    flags: int
    pcm: bytes
    received_at: float

    @property
    def discontinuity(self) -> bool:
        return bool(self.flags & 1)


@dataclass(frozen=True)
class LiveSessionConfig:
    engine_id: str
    model: str
    language: str | None
    partials: bool
    frame_ms: int


@dataclass
class LiveSession:
    session_id: str
    config: LiveSessionConfig
    settings: Settings
    engine: Transcriber
    runner: BlockingRunner
    engine_slot: Callable[[], AbstractAsyncContextManager[None]]
    state: LiveState = LiveState.READY
    events: asyncio.Queue[dict[str, Any]] = field(init=False)
    _audio_queue: asyncio.Queue[AudioChunk | _Control] = field(init=False)
    _segment_queue: asyncio.Queue[SegmentAudio | None] = field(init=False)
    _partial_queue: asyncio.Queue[SegmentAudio] = field(init=False)
    _segmenter: Segmenter = field(init=False)
    _cancel_event: ThreadEvent = field(init=False, default_factory=ThreadEvent)
    _finished: asyncio.Event = field(init=False)
    _tasks: list[asyncio.Task[None]] = field(init=False, default_factory=list)
    _started_at: float = field(init=False, default=0.0)
    _stop_requested: bool = field(init=False, default=False)
    _client_slow: bool = field(init=False, default=False)
    _state_vad: bool = field(init=False, default=False)
    _expected_seq: int | None = field(init=False, default=None)
    _buffered_bytes: int = field(init=False, default=0)
    _frames_received: int = field(init=False, default=0)
    _frames_rejected: int = field(init=False, default=0)
    _audio_received_s: float = field(init=False, default=0.0)
    _audio_processed_s: float = field(init=False, default=0.0)
    _inference_seconds: float = field(init=False, default=0.0)
    _inferred_audio_s: float = field(init=False, default=0.0)
    _finals: list[dict[str, Any]] = field(init=False, default_factory=list)
    _final_ids: set[int] = field(init=False, default_factory=set)
    _partial_revisions: dict[int, int] = field(init=False, default_factory=dict)
    _last_partial_at: float = field(init=False, default=0.0)
    _first_partial_at: float | None = field(init=False, default=None)
    _last_warning_at: dict[str, float] = field(init=False, default_factory=dict)
    _overload_since: float | None = field(init=False, default=None)
    _timeout_task: asyncio.Task[None] | None = field(init=False, default=None)

    def __post_init__(self) -> None:
        self.events = asyncio.Queue(maxsize=self.settings.live_max_event_queue)
        self._audio_queue = asyncio.Queue(maxsize=2048)
        self._segment_queue = asyncio.Queue(maxsize=self.settings.live_max_segment_queue)
        self._partial_queue = asyncio.Queue(maxsize=1)
        self._finished = asyncio.Event()
        self._segmenter = Segmenter(
            config=SegmenterConfig(
                frame_ms=20,
                pre_roll_ms=self.settings.live_vad_pre_roll_ms,
                post_roll_ms=self.settings.live_vad_post_roll_ms,
                min_speech_ms=self.settings.live_vad_min_speech_ms,
                min_silence_ms=self.settings.live_vad_min_silence_ms,
                max_segment_s=self.settings.live_segment_max_s,
            ),
            vad=EnergyVad(
                threshold=self.settings.live_vad_threshold,
                noise_floor=self.settings.live_vad_noise_floor,
                noise_ratio=self.settings.live_vad_noise_ratio,
            ),
        )

    # -- lifecycle -----------------------------------------------------

    @property
    def finished(self) -> bool:
        return self._finished.is_set()

    @property
    def client_slow(self) -> bool:
        return self._client_slow

    @property
    def buffer_seconds(self) -> float:
        return self._buffered_bytes / (SAMPLE_RATE * 2)

    async def start(self) -> None:
        if self._tasks:
            return
        self._started_at = time.monotonic()
        self._tasks = [
            asyncio.create_task(self._audio_loop(), name=f"live-audio-{self.session_id}"),
            asyncio.create_task(self._inference_loop(), name=f"live-infer-{self.session_id}"),
            asyncio.create_task(self._partial_loop(), name=f"live-partial-{self.session_id}"),
            asyncio.create_task(self._stats_loop(), name=f"live-stats-{self.session_id}"),
        ]
        self._timeout_task = asyncio.create_task(
            self._timeout_loop(), name=f"live-timeout-{self.session_id}"
        )

    def ready_event(self) -> dict[str, Any]:
        return {
            "type": "ready",
            "protocol": PROTOCOL_NAME,
            "version": PROTOCOL_VERSION,
            "session_id": self.session_id,
            "config": {
                "engine": self.config.engine_id,
                "model": self.config.model,
                "language": self.config.language,
                "partials": self.config.partials,
                "frame_ms": self.config.frame_ms,
            },
            "limits": {
                "max_sessions": self.settings.live_max_sessions,
                "max_session_s": self.settings.live_session_timeout_s,
                "max_frame_ms": self.settings.live_max_frame_ms,
                "buffer_s": self.settings.live_buffer_seconds,
                "max_segment_queue": self.settings.live_max_segment_queue,
            },
            "vad": {
                "threshold": self.settings.live_vad_threshold,
                "min_speech_ms": self.settings.live_vad_min_speech_ms,
                "min_silence_ms": self.settings.live_vad_min_silence_ms,
                "pre_roll_ms": self.settings.live_vad_pre_roll_ms,
                "post_roll_ms": self.settings.live_vad_post_roll_ms,
                "max_segment_s": self.settings.live_segment_max_s,
            },
        }

    async def push_frame(self, sequence: int, flags: int, pcm: bytes) -> None:
        if self.state in _TERMINAL or self._stop_requested:
            self._reject_frame("session_state", "the session is not accepting audio")
            return
        if self.state is LiveState.PAUSED:
            self._reject_frame("session_state", "the session is paused")
            return
        duration_s = (len(pcm) // 2) / SAMPLE_RATE
        if self._audio_received_s + duration_s > self.settings.live_session_timeout_s:
            self._emit(
                error_event("session_timeout", "maximum session duration reached", fatal=True)
            )
            await self.stop()
            return
        buffered = self._buffered_bytes + len(pcm)
        if (
            buffered > int(self.settings.live_buffer_seconds * SAMPLE_RATE * 2)
            or self._audio_queue.full()
        ):
            self._frames_rejected += 1
            LIVE_FRAMES_TOTAL.labels(result="rejected").inc()
            now = time.monotonic()
            if self._overload_since is None:
                self._overload_since = now
            self._warn(
                "buffer_overflow",
                "the audio buffer is full; the frame was rejected",
                buffered_s=round(self._buffered_bytes / (SAMPLE_RATE * 2), 3),
            )
            if now - self._overload_since > self.settings.live_overload_grace_s:
                await self._fail("overloaded", "the service cannot keep up with real time")
            return
        self._overload_since = None
        self._buffered_bytes = buffered
        self._frames_received += 1
        self._audio_received_s += duration_s
        LIVE_FRAMES_TOTAL.labels(result="accepted").inc()
        LIVE_AUDIO_RECEIVED_SECONDS.inc(duration_s)
        self._audio_queue.put_nowait(
            AudioChunk(sequence=sequence, flags=flags, pcm=pcm, received_at=time.monotonic())
        )
        if self.state is LiveState.READY:
            self.state = LiveState.ACTIVE
            self._emit_state()

    async def pause(self) -> None:
        if self.state is not LiveState.ACTIVE:
            self._protocol_error("session_state", "pause is only valid while active")
            return
        await self._audio_queue.put(_Control.PAUSE)

    async def resume(self) -> None:
        if self.state is not LiveState.PAUSED:
            self._protocol_error("session_state", "resume is only valid while paused")
            return
        await self._audio_queue.put(_Control.RESUME)

    async def stop(self) -> None:
        if self.state in _TERMINAL or self._stop_requested:
            return
        self._stop_requested = True
        self.state = LiveState.STOPPING
        self._emit_state()
        try:
            self._audio_queue.put_nowait(_Control.STOP)
        except asyncio.QueueFull:
            # The audio loop checks _stop_requested after each chunk.
            pass

    async def wait_finished(self, timeout_s: float) -> bool:
        try:
            await asyncio.wait_for(self._finished.wait(), timeout=timeout_s)
        except TimeoutError:
            return False
        return True

    async def disconnect(self) -> None:
        if self.state in _TERMINAL:
            return
        self.state = LiveState.CANCELLED
        self._cancel_event.set()
        self._stop_requested = True
        self._cancel_tasks()
        self._clear_queues()
        self._cleanup_temp()
        LIVE_SESSIONS_TOTAL.labels(status="cancelled").inc()
        self._observe_duration()
        self._finished.set()

    async def _complete(self) -> None:
        if self.state in _TERMINAL:
            return
        self.state = LiveState.COMPLETED
        segments = sorted(self._finals, key=lambda item: int(item["segment_id"]))
        text = " ".join(str(item["text"]) for item in segments if item.get("text")).strip()
        self._emit(
            {
                "type": "completed",
                "session_id": self.session_id,
                "text": text,
                "segments": segments,
                "duration_s": round(self._segmenter.audio_clock_s, 3),
                "frames_received": self._frames_received,
                "frames_rejected": self._frames_rejected,
            }
        )
        LIVE_SESSIONS_TOTAL.labels(status="completed").inc()
        self._observe_duration()
        # No final inference remains; stop any partial decode still in flight.
        self._cancel_event.set()
        self._cancel_auxiliary()
        self._cleanup_temp()
        self._finished.set()

    async def _fail(self, code: str, message: str) -> None:
        if self.state in _TERMINAL:
            return
        self.state = LiveState.FAILED
        self._cancel_event.set()
        self._stop_requested = True
        self._emit(error_event(code, message, fatal=True))
        LIVE_SESSIONS_TOTAL.labels(status="failed").inc()
        self._observe_duration()
        self._cancel_tasks()
        self._clear_queues()
        self._cleanup_temp()
        self._finished.set()

    # -- audio loop ----------------------------------------------------

    async def _audio_loop(self) -> None:
        try:
            while True:
                if self.state in _TERMINAL:
                    return
                if self._stop_requested and self._audio_queue.empty():
                    break
                item = await self._audio_queue.get()
                try:
                    if isinstance(item, _Control):
                        if item is _Control.PAUSE:
                            await self._flush()
                            self.state = LiveState.PAUSED
                            self._emit_state()
                        elif item is _Control.RESUME:
                            self.state = LiveState.ACTIVE
                            self._emit_state()
                        elif item is _Control.STOP:
                            break
                        continue
                    await self._handle_audio(item)
                finally:
                    if isinstance(item, AudioChunk):
                        self._buffered_bytes = max(0, self._buffered_bytes - len(item.pcm))
                    self._audio_queue.task_done()
            await self._flush()
            self.state = LiveState.STOPPING
            await self._segment_queue.put(None)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001 - a session error must be reported
            log.error("live audio loop failed")
            await self._fail("internal_error", "the live session failed internally")

    async def _handle_audio(self, chunk: AudioChunk) -> None:
        if self.state is LiveState.PAUSED or self.state in _TERMINAL:
            self._frames_rejected += 1
            LIVE_FRAMES_TOTAL.labels(result="rejected").inc()
            return
        if self._expected_seq is None:
            self._expected_seq = chunk.sequence
        if chunk.sequence < self._expected_seq:
            self._frames_rejected += 1
            LIVE_FRAMES_TOTAL.labels(result="duplicate").inc()
            self._warn(
                "sequence_duplicate",
                "the frame sequence went backwards and the frame was rejected",
                expected=self._expected_seq,
                received=chunk.sequence,
            )
            return
        if chunk.sequence > self._expected_seq:
            LIVE_FRAMES_TOTAL.labels(result="gap").inc()
            self._warn(
                "sequence_gap",
                "a frame was lost; the current segment is closed",
                expected=self._expected_seq,
                received=chunk.sequence,
            )
            await self._flush()
        self._expected_seq = chunk.sequence + 1
        if chunk.discontinuity:
            await self._flush()

        events = self._segmenter.feed(chunk.pcm, closed_at=time.monotonic())
        await self._handle_events(events)
        duration_s = (len(chunk.pcm) // 2) / SAMPLE_RATE
        self._audio_processed_s += duration_s
        LIVE_AUDIO_PROCESSED_SECONDS.inc(duration_s)
        LIVE_VAD_LATENCY.observe(max(0.0, time.monotonic() - chunk.received_at))
        self._maybe_partial()

    async def _handle_events(self, events: list[Any]) -> None:
        for event in events:
            if isinstance(event, VadChanged):
                if event.speech != self._state_vad:
                    self._state_vad = event.speech
                    self._emit_state()
            elif isinstance(event, SegmentClosed):
                await self._segment_queue.put(event.audio)

    async def _flush(self) -> None:
        events = self._segmenter.flush(closed_at=time.monotonic())
        await self._handle_events(events)

    def _maybe_partial(self) -> None:
        if not self.config.partials:
            return
        snapshot = self._segmenter.current_audio()
        if snapshot is None or snapshot.duration_s < 1.0:
            return
        now = time.monotonic()
        if now - self._last_partial_at < self.settings.live_partial_interval_ms / 1000:
            return
        if self._partial_queue.full():
            return
        self._last_partial_at = now
        self._partial_queue.put_nowait(snapshot)

    # -- inference loops -----------------------------------------------

    async def _inference_loop(self) -> None:
        try:
            while True:
                audio = await self._segment_queue.get()
                try:
                    if audio is None:
                        break
                    await self._run_inference(audio, final=True)
                finally:
                    self._segment_queue.task_done()
            await self._complete()
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            log.error("live inference loop failed")
            await self._fail("internal_error", "the live session failed internally")

    async def _partial_loop(self) -> None:
        try:
            while True:
                audio = await self._partial_queue.get()
                try:
                    if audio.segment_id in self._final_ids:
                        continue
                    await self._run_inference(audio, final=False)
                finally:
                    self._partial_queue.task_done()
        except asyncio.CancelledError:
            raise
        except Exception:
            # A partial failure must not kill the session.
            LIVE_SEGMENTS_DISCARDED.labels(reason="partial_error").inc()

    async def _run_inference(self, audio: SegmentAudio, *, final: bool) -> None:
        if self.state in _TERMINAL:
            return
        wait_started = time.monotonic()
        async with self.engine_slot():
            queue_wait = time.monotonic() - wait_started
            LIVE_QUEUE_LATENCY.labels(engine=self.config.engine_id).observe(queue_wait)
            if queue_wait > 2.0:
                self._warn(
                    "inference_backlog",
                    "the shared engine slot was busy; live latency increased",
                    queue_wait_s=round(queue_wait, 3),
                )
            if self.state in _TERMINAL:
                return
            path = self._segment_path(audio.segment_id, final=final)
            try:
                try:
                    write_wav(path, audio.pcm)
                except OSError:
                    LIVE_SEGMENTS_DISCARDED.labels(reason="storage_error").inc()
                    self._warn(
                        "storage_error",
                        "the segment could not be written and was discarded",
                        segment_id=audio.segment_id,
                    )
                    return
                request = TranscriptionRequest(
                    audio_path=path,
                    model=self.config.model,
                    language=self.config.language,
                    transcript_mode="verbatim",
                    word_timestamps=True,
                )
                started = time.monotonic()
                result: TranscriptionResult | None = None
                try:
                    result = await self.runner.run_blocking(
                        self.engine.transcribe_controlled,
                        request,
                        cancel_event=self._cancel_event,
                        timeout_s=self.settings.inference_timeout_s,
                    )
                except EngineCancelledError:
                    return
                except EngineTimeoutError:
                    INFERENCE_ERRORS.labels(
                        engine=self.config.engine_id, code="engine_timeout"
                    ).inc()
                    LIVE_SEGMENTS_DISCARDED.labels(reason="timeout").inc()
                    self._warn(
                        "engine_timeout",
                        "a segment timed out and was discarded",
                        segment_id=audio.segment_id,
                    )
                    return
                except Exception as exc:  # noqa: BLE001
                    code = exc.code if isinstance(exc, VoxmancerError) else "engine_error"
                    INFERENCE_ERRORS.labels(engine=self.config.engine_id, code=code).inc()
                    LIVE_SEGMENTS_DISCARDED.labels(reason="engine_error").inc()
                    self._warn(
                        "engine_error",
                        "a segment failed and was discarded",
                        segment_id=audio.segment_id,
                        engine_code=code,
                    )
                    return
                if result is None:
                    return
                elapsed = time.monotonic() - started
                self._inference_seconds += elapsed
                self._inferred_audio_s += audio.duration_s
                LIVE_INFERENCE_SECONDS_TOTAL.labels(engine=self.config.engine_id).inc(elapsed)
                LIVE_AUDIO_INFERRED_SECONDS_TOTAL.labels(engine=self.config.engine_id).inc(
                    audio.duration_s
                )
                if self._inferred_audio_s > 0:
                    LIVE_RTF_SUSTAINED.labels(engine=self.config.engine_id).set(
                        self._inference_seconds / self._inferred_audio_s
                    )
            finally:
                path.unlink(missing_ok=True)

        if self.state in _TERMINAL:
            return
        if final:
            if audio.segment_id in self._final_ids:
                return
            self._final_ids.add(audio.segment_id)
            text = result.text.strip()
            if not text:
                LIVE_SEGMENTS_DISCARDED.labels(reason="empty").inc()
                return
            event = self._result_event("final", audio, result, revision=self._next_revision(audio))
            self._finals.append(event)
            LIVE_FINAL_LATENCY.labels(engine=self.config.engine_id).observe(
                max(0.0, time.monotonic() - audio.closed_at)
            )
            self._emit(event)
            return

        if audio.segment_id in self._final_ids:
            return
        text = result.text.strip()
        if not text:
            return
        revision = self._next_revision(audio)
        if self._first_partial_at is None:
            self._first_partial_at = time.monotonic()
            LIVE_FIRST_PARTIAL.labels(engine=self.config.engine_id).observe(
                self._first_partial_at - self._started_at
            )
        LIVE_PARTIALS_TOTAL.inc()
        self._emit(self._result_event("partial", audio, result, revision=revision))

    def _next_revision(self, audio: SegmentAudio) -> int:
        revision = self._partial_revisions.get(audio.segment_id, 0) + 1
        self._partial_revisions[audio.segment_id] = revision
        return revision

    def _result_event(
        self,
        kind: str,
        audio: SegmentAudio,
        result: TranscriptionResult,
        *,
        revision: int,
    ) -> dict[str, Any]:
        offset = audio.start_s
        return {
            "type": kind,
            "segment_id": audio.segment_id,
            "revision": revision,
            "text": result.text.strip(),
            "start_s": round(offset, 3),
            "end_s": round(offset + audio.duration_s, 3),
            "segments": [
                {
                    "index": segment.index,
                    "start": round(offset + segment.start, 3),
                    "end": round(offset + segment.end, 3),
                    "text": segment.text,
                    "words": [
                        {
                            "text": word.text,
                            "start": round(offset + word.start, 3),
                            "end": round(offset + word.end, 3),
                        }
                        for word in segment.words
                    ],
                }
                for segment in result.segments
            ],
        }

    def _segment_path(self, segment_id: int, *, final: bool) -> Path:
        suffix = "final" if final else "partial"
        return self.settings.work_dir / "live" / f"{self.session_id}-{segment_id}-{suffix}.wav"

    # -- stats, timeout and events -------------------------------------

    async def _stats_loop(self) -> None:
        try:
            while not self._finished.is_set():
                await asyncio.sleep(2.0)
                if self._finished.is_set():
                    return
                rtf = (
                    self._inference_seconds / self._inferred_audio_s
                    if self._inferred_audio_s
                    else None
                )
                self._emit(
                    {
                        "type": "stats",
                        "audio_clock_s": round(self._segmenter.audio_clock_s, 3),
                        "frames_received": self._frames_received,
                        "frames_rejected": self._frames_rejected,
                        "audio_received_s": round(self._audio_received_s, 3),
                        "audio_processed_s": round(self._audio_processed_s, 3),
                        "buffer_s": round(self._buffered_bytes / (SAMPLE_RATE * 2), 3),
                        "segment_queue": self._segment_queue.qsize(),
                        "partials": sum(self._partial_revisions.values()),
                        "rtf_sustained": round(rtf, 4) if rtf is not None else None,
                    }
                )
        except asyncio.CancelledError:
            raise

    async def _timeout_loop(self) -> None:
        try:
            await asyncio.sleep(self.settings.live_session_timeout_s)
        except asyncio.CancelledError:
            return
        if self.state in _TERMINAL:
            return
        self._emit(error_event("session_timeout", "maximum session duration reached", fatal=True))
        await self.stop()

    def _emit_state(self) -> None:
        self._emit(
            {
                "type": "state",
                "state": self.state.value,
                "vad": self._state_vad,
                "audio_clock_s": round(self._segmenter.audio_clock_s, 3),
                "session_id": self.session_id,
            }
        )

    def _emit(self, event: dict[str, Any]) -> None:
        if self._finished.is_set() and event.get("type") != "completed":
            return
        try:
            self.events.put_nowait(event)
        except asyncio.QueueFull:
            self._client_slow = True
            LIVE_PROTOCOL_ERRORS.labels(code="client_slow").inc()

    def _warn(self, code: str, message: str, **details: Any) -> None:
        now = time.monotonic()
        if now - self._last_warning_at.get(code, 0.0) < 1.0:
            return
        self._last_warning_at[code] = now
        self._emit(warning_event(code, message, **details))

    def _protocol_error(self, code: str, message: str) -> None:
        LIVE_PROTOCOL_ERRORS.labels(code=code).inc()
        self._emit(error_event(code, message))

    def emit_pong(self, ping_id: int) -> None:
        self._emit({"type": "pong", "id": ping_id})

    def reject_frame(self, code: str, message: str) -> None:
        """Reject a frame that could not be parsed; the client gets a warning."""
        self._reject_frame(code, message)

    def _reject_frame(self, code: str, message: str) -> None:
        self._frames_rejected += 1
        LIVE_FRAMES_TOTAL.labels(result="rejected").inc()
        self._protocol_error(code, message)

    def _cancel_auxiliary(self) -> None:
        current = asyncio.current_task()
        for task in (self._timeout_task,):
            if task is not None and task is not current:
                task.cancel()
        for task in self._tasks:
            if task is current:
                continue
            name = task.get_name()
            if name.startswith("live-stats-") or name.startswith("live-partial-"):
                task.cancel()

    def _cancel_tasks(self) -> None:
        current = asyncio.current_task()
        for task in self._tasks:
            if task is not current:
                task.cancel()
        if self._timeout_task is not None and self._timeout_task is not current:
            self._timeout_task.cancel()

    def _clear_queues(self) -> None:
        for queue in (self._audio_queue, self._segment_queue, self._partial_queue):
            while not queue.empty():
                try:
                    queue.get_nowait()
                    queue.task_done()
                except (asyncio.QueueEmpty, ValueError):
                    break
        self._buffered_bytes = 0

    def _observe_duration(self) -> None:
        if self._started_at:
            LIVE_SESSION_SECONDS.observe(max(0.0, time.monotonic() - self._started_at))

    def _cleanup_temp(self) -> None:
        directory = self.settings.work_dir / "live"
        if not directory.is_dir():
            return
        for path in directory.glob(f"{self.session_id}-*.wav"):
            path.unlink(missing_ok=True)
