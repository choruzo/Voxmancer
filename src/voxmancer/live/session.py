"""One live transcription session.

A session owns the bounded audio queue, the VAD/segmenter, the final and
partial inference queues, and the server-to-client event stream. It never
persists audio or text; temporary segment WAVs live under ``data/work/live``
and are removed only after the engine call that uses them has returned.

Lifecycle rules (M5-R02):

- ``stop`` is a graceful request: drain audio, close the last segment, wait for
  every final inference and emit ``completed``.
- ``disconnect``/``abort`` set the engine cancel token, wake the loops and wait
  for the blocking engine threads before releasing slots or deleting files.
- Terminal state, ``_finished`` and temporary cleanup are only set after the
  tasks and their engine threads are done (or after an explicit timeout is
  logged), so a cancelled request is never reported as an effective finish.

Persistence is opt-in (``hello.config.persist``): a completed session can be
materialized as a transcript job through an injected hook. The session never
stores audio, and without the flag nothing is written (ADR 0024).
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager, suppress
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
from voxmancer.live.vad import EnergyVad, SileroVad, Vad
from voxmancer.metrics import (
    INFERENCE_ERRORS,
    LIVE_AUDIO_INFERRED_SECONDS_TOTAL,
    LIVE_AUDIO_LOST_SECONDS_TOTAL,
    LIVE_AUDIO_PROCESSED_SECONDS,
    LIVE_AUDIO_RECEIVED_SECONDS,
    LIVE_AUDIO_UNIQUE_SECONDS_TOTAL,
    LIVE_CLIENT_SLOW_DROPS_TOTAL,
    LIVE_FINAL_LATENCY,
    LIVE_FIRST_PARTIAL,
    LIVE_FRAMES_TOTAL,
    LIVE_INFERENCE_SECONDS_TOTAL,
    LIVE_INFERENCE_START_DELAY,
    LIVE_PARTIALS_TOTAL,
    LIVE_PROTOCOL_ERRORS,
    LIVE_QUEUE_LATENCY,
    LIVE_RTF_SUSTAINED,
    LIVE_SEGMENTS_DISCARDED,
    LIVE_SEGMENTS_TOTAL,
    LIVE_SESSION_SECONDS,
    LIVE_SESSION_WALL_SECONDS_TOTAL,
    LIVE_SESSIONS_TOTAL,
    LIVE_VAD_LATENCY,
    LIVE_VOICE_FIRST_PARTIAL,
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
    COMPLETED_INCOMPLETE = "completed_incomplete"
    FAILED = "failed"
    CANCELLED = "cancelled"


_TERMINAL = {
    LiveState.COMPLETED,
    LiveState.COMPLETED_INCOMPLETE,
    LiveState.FAILED,
    LiveState.CANCELLED,
}

_CRITICAL_EVENTS = {"final", "completed", "segment_dropped"}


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
    principal_id: str = ""
    persist: bool = False


@dataclass
class LiveSession:
    session_id: str
    config: LiveSessionConfig
    settings: Settings
    engine: Transcriber
    runner: BlockingRunner
    engine_slot: Callable[[], AbstractAsyncContextManager[None]]
    persist_hook: Callable[[dict[str, Any]], Awaitable[str | None]] | None = None
    state: LiveState = LiveState.READY
    events: asyncio.Queue[dict[str, Any]] = field(init=False)
    critical_events: asyncio.Queue[dict[str, Any]] = field(init=False)
    _audio_queue: asyncio.Queue[AudioChunk | _Control] = field(init=False)
    _segment_queue: asyncio.Queue[SegmentAudio | None] = field(init=False)
    _partial_queue: asyncio.Queue[SegmentAudio] = field(init=False)
    _segmenter: Segmenter = field(init=False)
    _cancel_event: ThreadEvent = field(init=False, default_factory=ThreadEvent)
    _finished: asyncio.Event = field(init=False)
    _event_signal: asyncio.Event = field(init=False)
    _tasks: list[asyncio.Task[None]] = field(init=False, default_factory=list)
    _timeout_task: asyncio.Task[None] | None = field(init=False, default=None)
    _finalize_task: asyncio.Task[None] | None = field(init=False, default=None)
    _finalize_target: LiveState | None = field(init=False, default=None)
    _finalize_lock: asyncio.Lock = field(init=False, default_factory=asyncio.Lock)
    _started_at: float = field(init=False, default=0.0)
    _stop_requested: bool = field(init=False, default=False)
    _cancel_requested: bool = field(init=False, default=False)
    _delivery_failed: bool = field(init=False, default=False)
    _state_vad: bool = field(init=False, default=False)
    _expected_seq: int | None = field(init=False, default=None)
    _expect_pause_gap: bool = field(init=False, default=False)
    _buffered_bytes: int = field(init=False, default=0)
    _frames_received: int = field(init=False, default=0)
    _frames_accepted: int = field(init=False, default=0)
    _frames_processed: int = field(init=False, default=0)
    _frames_rejected: int = field(init=False, default=0)
    _frames_duplicate: int = field(init=False, default=0)
    _frames_lost: int = field(init=False, default=0)
    _audio_received_s: float = field(init=False, default=0.0)
    _audio_processed_s: float = field(init=False, default=0.0)
    _inference_seconds: float = field(init=False, default=0.0)
    _inferred_audio_s: float = field(init=False, default=0.0)
    _speech_audio_s: float = field(init=False, default=0.0)
    _lost_audio_s: float = field(init=False, default=0.0)
    _paused_audio_s: float = field(init=False, default=0.0)
    _finals: list[dict[str, Any]] = field(init=False, default_factory=list)
    _final_ids: set[int] = field(init=False, default_factory=set)
    _expected_ids: set[int] = field(init=False, default_factory=set)
    _pending_ids: set[int] = field(init=False, default_factory=set)
    _empty_ids: set[int] = field(init=False, default_factory=set)
    _failed_segments: dict[int, str] = field(init=False, default_factory=dict)
    _partial_revisions: dict[int, int] = field(init=False, default_factory=dict)
    _intervals: list[dict[str, Any]] = field(init=False, default_factory=list)
    _interval_count: int = field(init=False, default=0)
    _last_partial_at: float = field(init=False, default=0.0)
    _first_partial_at: float | None = field(init=False, default=None)
    _first_voice_at: float | None = field(init=False, default=None)
    _last_inference_start_delay: float = field(init=False, default=0.0)
    _max_inference_start_delay: float = field(init=False, default=0.0)
    _last_inference_local_delay: float = field(init=False, default=0.0)
    _max_inference_local_delay: float = field(init=False, default=0.0)
    _last_warning_at: dict[str, float] = field(init=False, default_factory=dict)
    _overload_since: float | None = field(init=False, default=None)
    _last_queue_latency: float = field(init=False, default=0.0)
    _max_queue_latency: float = field(init=False, default=0.0)
    _last_final_latency: float = field(init=False, default=0.0)
    _max_final_latency: float = field(init=False, default=0.0)
    _last_final_end_s: float = field(init=False, default=0.0)

    def __post_init__(self) -> None:
        self.events = asyncio.Queue(maxsize=self.settings.live_max_event_queue)
        self.critical_events = asyncio.Queue(maxsize=self.settings.live_max_critical_event_queue)
        self._audio_queue = asyncio.Queue(maxsize=2048)
        self._segment_queue = asyncio.Queue(maxsize=self.settings.live_max_segment_queue)
        self._partial_queue = asyncio.Queue(maxsize=1)
        self._finished = asyncio.Event()
        self._event_signal = asyncio.Event()
        self._segmenter = Segmenter(
            config=SegmenterConfig(
                frame_ms=20,
                pre_roll_ms=self.settings.live_vad_pre_roll_ms,
                post_roll_ms=self.settings.live_vad_post_roll_ms,
                min_speech_ms=self.settings.live_vad_min_speech_ms,
                min_silence_ms=self.settings.live_vad_min_silence_ms,
                max_segment_s=self.settings.live_segment_max_s,
            ),
            vad=_make_vad(self.settings),
        )

    # -- lifecycle -----------------------------------------------------

    @property
    def finished(self) -> bool:
        return self._finished.is_set()

    @property
    def client_slow(self) -> bool:
        return self._delivery_failed

    @property
    def delivery_failed(self) -> bool:
        return self._delivery_failed

    @property
    def buffer_seconds(self) -> float:
        return self._buffered_bytes / (SAMPLE_RATE * 2)

    @property
    def audio_clock_s(self) -> float:
        return self._segmenter.audio_clock_s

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
                "max_frame_bytes": self.settings.live_max_frame_bytes,
                "buffer_s": self.settings.live_buffer_seconds,
                "max_segment_queue": self.settings.live_max_segment_queue,
                "max_pending_tickets": self.settings.live_max_pending_tickets,
                "max_tickets_per_principal": self.settings.live_max_tickets_per_principal,
                "max_consumed_tickets": self.settings.live_max_consumed_tickets,
                "max_pending_connections": self.settings.live_max_pending_connections,
                "send_timeout_s": self.settings.live_send_timeout_s,
            },
            "vad": {
                "kind": self.settings.live_vad,
                "threshold": (
                    self.settings.live_silero_threshold
                    if self.settings.live_vad == "silero"
                    else self.settings.live_vad_threshold
                ),
                "min_speech_ms": self.settings.live_vad_min_speech_ms,
                "min_silence_ms": self.settings.live_vad_min_silence_ms,
                "pre_roll_ms": self.settings.live_vad_pre_roll_ms,
                "post_roll_ms": self.settings.live_vad_post_roll_ms,
                "max_segment_s": self.settings.live_segment_max_s,
            },
        }

    async def push_frame(self, sequence: int, flags: int, pcm: bytes) -> None:
        self._frames_received += 1
        if self.state in _TERMINAL or self._stop_requested:
            self._reject_frame("session_state", "the session is not accepting audio")
            return
        if self.state is LiveState.PAUSED:
            self._reject_frame("session_state", "the session is paused")
            return
        duration_s = (len(pcm) // 2) / SAMPLE_RATE
        buffered = self._buffered_bytes + len(pcm)
        if (
            buffered > int(self.settings.live_buffer_seconds * SAMPLE_RATE * 2)
            or self._audio_queue.full()
        ):
            self._reject_frame(
                "buffer_overflow",
                "the audio buffer is full; the frame was rejected",
            )
            self._warn(
                "buffer_overflow",
                "the audio buffer is full; the frame was rejected",
                buffered_s=round(self._buffered_bytes / (SAMPLE_RATE * 2), 3),
            )
            now = time.monotonic()
            if self._overload_since is None:
                self._overload_since = now
            if now - self._overload_since > self.settings.live_overload_grace_s:
                await self._fail("overloaded", "the service cannot keep up with real time")
            return
        self._overload_since = None
        self._buffered_bytes = buffered
        self._frames_accepted += 1
        self._audio_received_s += duration_s
        LIVE_FRAMES_TOTAL.labels(result="accepted").inc()
        LIVE_AUDIO_RECEIVED_SECONDS.inc(duration_s)
        LIVE_AUDIO_UNIQUE_SECONDS_TOTAL.labels(engine=self.config.engine_id).inc(duration_s)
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
        """Client went away: request cancellation and wait for resources."""
        if self.state in _TERMINAL:
            if self._finalize_task is not None and not self._finalize_task.done():
                try:
                    await asyncio.shield(self._finalize_task)
                except asyncio.CancelledError:
                    raise
            else:
                await self.wait_finished(self.settings.shutdown_timeout_s)
            return
        await self._finalize(LiveState.CANCELLED, "client_disconnected", None)

    async def abort_delivery(self) -> None:
        """The client did not drain terminal events within the send timeout."""
        if self.state in _TERMINAL:
            return
        await self._finalize(
            LiveState.FAILED,
            "client_slow",
            "the client stopped consuming live events; the session was closed",
        )

    async def _complete(self) -> None:
        if self._cancel_requested:
            return
        if self._finalize_task is None or self._finalize_task.done():
            self._finalize_target = LiveState.COMPLETED
            self._finalize_task = asyncio.create_task(
                self._complete_inner(), name=f"live-complete-{self.session_id}"
            )
            self._finalize_task.add_done_callback(self._on_finalizer_done)
        try:
            await asyncio.shield(self._finalize_task)
        except asyncio.CancelledError:
            # Finalisation keeps running in its own task. Never report the
            # session as finished from a cancelled caller.
            raise

    async def _complete_inner(self) -> None:
        async with self._finalize_lock:
            if self.state in _TERMINAL or self._cancel_requested:
                return
            integrity = self._integrity()
            incomplete = not integrity["complete"]
            self.state = LiveState.COMPLETED_INCOMPLETE if incomplete else LiveState.COMPLETED
            segments = sorted(self._finals, key=lambda item: int(item["segment_id"]))
            text = " ".join(str(item["text"]) for item in segments if item.get("text")).strip()
            result_status = "incomplete" if incomplete else "complete"
            payload: dict[str, Any] = {
                "type": "completed",
                "session_id": self.session_id,
                "text": text,
                "segments": segments,
                "duration_s": round(self._segmenter.audio_clock_s, 3),
                "frames_received": self._frames_received,
                "frames_accepted": self._frames_accepted,
                "frames_processed": self._frames_processed,
                "frames_rejected": self._frames_rejected,
                "frames_duplicate": self._frames_duplicate,
                "frames_lost": self._frames_lost,
                "result_status": result_status,
                "complete": not incomplete,
                "integrity": integrity,
                "metrics": self._metrics_payload(),
                "config": {
                    "engine": self.config.engine_id,
                    "model": self.config.model,
                    "language": self.config.language,
                    "partials": self.config.partials,
                    "frame_ms": self.config.frame_ms,
                },
            }
            if self.config.persist and self.persist_hook is not None:
                try:
                    persisted = await self.persist_hook(payload)
                    payload["persisted_job_id"] = persisted
                except Exception:
                    log.exception("live session persistence failed")
                    payload["persist_error"] = "storage_error"
            self._emit(payload)
            LIVE_SESSIONS_TOTAL.labels(status=self.state.value).inc()
            self._observe_duration()
            self._cancel_auxiliary()
            await self._drain_tasks(timeout_s=self.settings.shutdown_timeout_s)
            self._clear_queues()
            self._cleanup_temp()
            self._finished.set()
            self._event_signal.set()

    async def _fail(self, code: str, message: str) -> None:
        await self._finalize(LiveState.FAILED, code, message)

    async def _finalize(self, target: LiveState, code: str, message: str | None) -> None:
        # Set the cancellation flags synchronously, before any await, so a
        # completion task that is already queued observes them.
        self._cancel_requested = True
        self._stop_requested = True
        self._cancel_event.set()
        if self._finalize_task is None or self._finalize_task.done():
            self._finalize_target = target
            self._finalize_task = asyncio.create_task(
                self._finalize_inner(target, code, message),
                name=f"live-finalize-{self.session_id}",
            )
            self._finalize_task.add_done_callback(self._on_finalizer_done)
        elif self._finalize_target not in (LiveState.FAILED, LiveState.CANCELLED):
            # A completion finaliser is in flight. Replace it with the
            # cancellation finaliser; the old task returns on the flag.
            self._finalize_target = target
            self._finalize_task = asyncio.create_task(
                self._finalize_inner(target, code, message),
                name=f"live-finalize-{self.session_id}",
            )
            self._finalize_task.add_done_callback(self._on_finalizer_done)
        try:
            await asyncio.shield(self._finalize_task)
        except asyncio.CancelledError:
            # The finaliser is an independent task: a cancelled endpoint must
            # not abort slot release or temporary cleanup.
            raise

    async def _finalize_inner(self, target: LiveState, code: str, message: str | None) -> None:
        async with self._finalize_lock:
            if self.state in _TERMINAL:
                return
            self.state = target
            self._cancel_requested = True
            self._stop_requested = True
            self._cancel_event.set()
            if target is LiveState.FAILED and code:
                self._emit(error_event(code, message or code, fatal=True))
            LIVE_SESSIONS_TOTAL.labels(status=target.value).inc()
            self._observe_duration()
            # Wake both loops. The inference loop is cancelled too, but the
            # BlockingRunner waits for its thread before the engine slot is
            # released, and the segment file is unlinked in its finally block.
            try:
                self._audio_queue.put_nowait(_Control.STOP)
            except asyncio.QueueFull:
                pass
            try:
                self._segment_queue.put_nowait(None)
            except asyncio.QueueFull:
                pass
            self._cancel_auxiliary()
            await self._drain_tasks(timeout_s=self.settings.shutdown_timeout_s)
            self._clear_queues()
            self._cleanup_temp()
            self._finished.set()
            self._event_signal.set()

    def _on_finalizer_done(self, task: asyncio.Task[None]) -> None:
        if task.cancelled():
            return
        error = task.exception()
        if error is None:
            return
        log.error("live finalisation failed: %s", type(error).__name__)
        # A failed finaliser must not leave waiters blocked forever. Normal
        # completion and the replacement cancellation finaliser set this flag
        # themselves once resources are released.
        self._finished.set()
        self._event_signal.set()

    async def _drain_tasks(self, *, timeout_s: float) -> None:
        current = asyncio.current_task()
        pending = [
            task
            for task in (*self._tasks, self._timeout_task)
            if task is not None and task is not current and not task.done()
        ]
        if not pending:
            return
        done, still = await asyncio.wait(pending, timeout=timeout_s)
        del done
        if still:
            log.error("live session tasks did not stop in time; cancelling")
            for task in still:
                task.cancel()
            _done, still = await asyncio.wait(still, timeout=timeout_s)
            if still:
                # The BlockingRunner waits for its engine thread on
                # cancellation, so this only happens if the engine ignores the
                # token and its timeout. Keep the task reference and do not
                # pretend the session released resources.
                log.error("live session still has %d orphan task(s)", len(still))
        await asyncio.gather(
            *(task for task in self._tasks if task is not current), return_exceptions=True
        )
        if self._timeout_task is not None and self._timeout_task is not current:
            await asyncio.gather(self._timeout_task, return_exceptions=True)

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
                            self._expect_pause_gap = True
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
            self._frames_duplicate += 1
            LIVE_FRAMES_TOTAL.labels(result="duplicate").inc()
            self._warn(
                "sequence_duplicate",
                "the frame sequence went backwards and the frame was rejected",
                expected=self._expected_seq,
                received=chunk.sequence,
            )
            return
        if chunk.sequence > self._expected_seq:
            gap_frames = chunk.sequence - self._expected_seq
            gap_s = gap_frames * self.config.frame_ms / 1000
            await self._flush()
            if self._expect_pause_gap:
                reason = "paused"
                self._paused_audio_s += gap_s
            else:
                reason = "sequence_gap"
                self._frames_lost += gap_frames
                self._lost_audio_s += gap_s
                LIVE_AUDIO_LOST_SECONDS_TOTAL.labels(
                    engine=self.config.engine_id, reason=reason
                ).inc(gap_s)
                self._warn(
                    "sequence_gap",
                    "a frame was lost; the current segment is closed",
                    expected=self._expected_seq,
                    received=chunk.sequence,
                    lost_s=round(gap_s, 3),
                )
            self._expect_pause_gap = False
            self._segmenter.advance(int(gap_s * SAMPLE_RATE))
            self._record_interval(reason, gap_s)
        self._expected_seq = chunk.sequence + 1
        if chunk.discontinuity:
            await self._flush()
            self._record_interval("discontinuity", 0.0)

        events = self._segmenter.feed(chunk.pcm, closed_at=time.monotonic())
        await self._handle_events(events)
        duration_s = (len(chunk.pcm) // 2) / SAMPLE_RATE
        self._audio_processed_s += duration_s
        self._frames_processed += 1
        LIVE_FRAMES_TOTAL.labels(result="processed").inc()
        LIVE_AUDIO_PROCESSED_SECONDS.inc(duration_s)
        LIVE_VAD_LATENCY.observe(max(0.0, time.monotonic() - chunk.received_at))
        self._maybe_partial()

    async def _handle_events(self, events: list[Any]) -> None:
        for event in events:
            if isinstance(event, VadChanged):
                if event.speech and self._first_voice_at is None:
                    self._first_voice_at = time.monotonic()
                if event.speech != self._state_vad:
                    self._state_vad = event.speech
                    self._emit_state()
            elif isinstance(event, SegmentClosed):
                self._expected_ids.add(event.audio.segment_id)
                self._pending_ids.add(event.audio.segment_id)
                self._speech_audio_s += event.audio.duration_s
                await self._segment_queue.put(event.audio)

    async def _flush(self) -> None:
        events = self._segmenter.flush(closed_at=time.monotonic())
        await self._handle_events(events)

    def _maybe_partial(self) -> None:
        if not self.config.partials or self._partial_queue.full():
            return
        now = time.monotonic()
        if now - self._last_partial_at < self.settings.live_partial_interval_ms / 1000:
            return
        if self._segmenter.pending_frames * self._segmenter.config.frame_samples < SAMPLE_RATE:
            return
        snapshot = self._segmenter.current_audio()
        if snapshot is None:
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
                    await self._run_inference(audio, final=False)
                finally:
                    self._partial_queue.task_done()
        except asyncio.CancelledError:
            raise
        except Exception:
            # A partial failure must not kill the session.
            LIVE_SEGMENTS_DISCARDED.labels(reason="partial_error").inc()

    async def _run_inference(self, audio: SegmentAudio, *, final: bool) -> None:
        if self.state in _TERMINAL or self._cancel_requested:
            if final:
                self._pending_ids.discard(audio.segment_id)
            return
        # A closed segment already has a final queued, even if it hasn't run.
        if not final and audio.segment_id in self._expected_ids:
            return
        wait_started = time.monotonic()
        async with self.engine_slot():
            # It may have closed while waiting for the shared inference slot.
            if not final and audio.segment_id in self._expected_ids:
                return
            queue_wait = time.monotonic() - wait_started
            self._last_queue_latency = queue_wait
            self._max_queue_latency = max(self._max_queue_latency, queue_wait)
            LIVE_QUEUE_LATENCY.labels(engine=self.config.engine_id).observe(queue_wait)
            if queue_wait > 2.0:
                self._warn(
                    "inference_backlog",
                    "the shared engine slot was busy; live latency increased",
                    queue_wait_s=round(queue_wait, 3),
                )
            if self.state in _TERMINAL or self._cancel_requested:
                if final:
                    self._pending_ids.discard(audio.segment_id)
                return
            inference_delay = max(0.0, time.monotonic() - audio.closed_at)
            self._last_inference_start_delay = inference_delay
            self._max_inference_start_delay = max(self._max_inference_start_delay, inference_delay)
            LIVE_INFERENCE_START_DELAY.labels(engine=self.config.engine_id).observe(inference_delay)
            path = self._segment_path(audio.segment_id, final=final)
            try:
                try:
                    write_wav(path, audio.pcm)
                except OSError:
                    self._segment_failed(audio.segment_id, "storage_error", final=final)
                    return
                request = TranscriptionRequest(
                    audio_path=path,
                    normalized_pcm=True,
                    is_partial=not final,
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
                    if final:
                        self._pending_ids.discard(audio.segment_id)
                    return
                except EngineTimeoutError:
                    INFERENCE_ERRORS.labels(
                        engine=self.config.engine_id, code="engine_timeout"
                    ).inc()
                    self._segment_failed(audio.segment_id, "timeout", final=final)
                    return
                except Exception as exc:  # noqa: BLE001
                    code = exc.code if isinstance(exc, VoxmancerError) else "engine_error"
                    INFERENCE_ERRORS.labels(engine=self.config.engine_id, code=code).inc()
                    self._segment_failed(audio.segment_id, code, final=final)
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
                with suppress(OSError):
                    path.unlink(missing_ok=True)

        if self.state in _TERMINAL or self._cancel_requested:
            if final:
                self._pending_ids.discard(audio.segment_id)
            return
        if final:
            self._final_result(audio, result)
            return
        self._partial_result(audio, result)

    def _final_result(self, audio: SegmentAudio, result: TranscriptionResult) -> None:
        if audio.segment_id in self._final_ids:
            return
        text = result.text.strip()
        if not text:
            self._segment_failed(audio.segment_id, "empty", final=True)
            return
        self._final_ids.add(audio.segment_id)
        self._pending_ids.discard(audio.segment_id)
        self._partial_revisions.pop(audio.segment_id, None)
        event = self._result_event("final", audio, result, revision=self._next_revision(audio))
        self._finals.append(event)
        latency = max(0.0, time.monotonic() - audio.closed_at)
        self._last_final_latency = latency
        self._max_final_latency = max(self._max_final_latency, latency)
        self._last_final_end_s = audio.end_s
        LIVE_FINAL_LATENCY.labels(engine=self.config.engine_id).observe(latency)
        LIVE_SEGMENTS_TOTAL.labels(outcome="completed").inc()
        self._emit(event)

    def _partial_result(self, audio: SegmentAudio, result: TranscriptionResult) -> None:
        if (
            audio.segment_id in self._final_ids
            or audio.segment_id in self._empty_ids
            or audio.segment_id in self._failed_segments
        ):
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
            if self._first_voice_at is not None:
                LIVE_VOICE_FIRST_PARTIAL.labels(engine=self.config.engine_id).observe(
                    self._first_partial_at - self._first_voice_at
                )
        LIVE_PARTIALS_TOTAL.inc()
        self._emit(self._result_event("partial", audio, result, revision=revision))

    def _segment_failed(self, segment_id: int, reason: str, *, final: bool) -> None:
        if not final:
            LIVE_SEGMENTS_DISCARDED.labels(reason=f"partial_{reason}").inc()
            return
        self._pending_ids.discard(segment_id)
        self._partial_revisions.pop(segment_id, None)
        if reason == "empty":
            self._empty_ids.add(segment_id)
            LIVE_SEGMENTS_TOTAL.labels(outcome="empty").inc()
        else:
            self._failed_segments[segment_id] = reason
            LIVE_SEGMENTS_TOTAL.labels(outcome="failed").inc()
        LIVE_SEGMENTS_DISCARDED.labels(reason=reason).inc()
        code = {
            "timeout": "engine_timeout",
            "storage_error": "storage_error",
            "empty": "empty_segment",
        }.get(reason, "engine_error")
        self._warn(
            code,
            "a definitive segment was lost",
            segment_id=segment_id,
            reason=reason,
        )
        # The client must not keep showing a provisional text for a segment
        # that will never receive a final result.
        self._emit(
            {
                "type": "segment_dropped",
                "segment_id": segment_id,
                "reason": reason,
                "recoverable": False,
            }
        )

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

    # -- stats, integrity and events -----------------------------------

    def _integrity(self) -> dict[str, Any]:
        missing = (
            self._expected_ids - self._final_ids - self._empty_ids - set(self._failed_segments)
        )
        failed = len(self._failed_segments)
        empty = len(self._empty_ids)
        # A rejected or lost frame means audio was never transcribed, even if
        # every segment that reached the engine completed.
        complete = (
            failed == 0
            and empty == 0
            and not missing
            and self._frames_rejected == 0
            and self._frames_lost == 0
        )
        return {
            "status": "complete" if complete else "incomplete",
            "complete": complete,
            "expected_segments": len(self._expected_ids),
            "completed_segments": len(self._final_ids),
            "empty_segments": empty,
            "failed_segments": failed,
            "missing_segments": len(missing),
            "pending_segments": len(self._pending_ids),
            "frames_received": self._frames_received,
            "frames_accepted": self._frames_accepted,
            "frames_processed": self._frames_processed,
            "frames_rejected": self._frames_rejected,
            "frames_duplicate": self._frames_duplicate,
            "frames_lost": self._frames_lost,
            "lost_audio_s": round(self._lost_audio_s, 3),
            "paused_audio_s": round(self._paused_audio_s, 3),
            "unknown_intervals": list(self._intervals),
            "unknown_interval_count": self._interval_count,
            "failures": [
                {"segment_id": segment_id, "reason": reason}
                for segment_id, reason in sorted(self._failed_segments.items())
            ],
        }

    def _metrics_payload(self) -> dict[str, Any]:
        unique = self._audio_received_s
        inferred = self._inferred_audio_s
        engine_rtf = self._inference_seconds / inferred if inferred else None
        rtf_unique = self._inference_seconds / unique if unique else None
        wall_s = max(0.0, time.monotonic() - self._started_at) if self._started_at else 0.0
        lag = max(0.0, self._segmenter.audio_clock_s - self._last_final_end_s)
        return {
            "wall_s": round(wall_s, 3),
            "inference_s": round(self._inference_seconds, 3),
            "unique_audio_s": round(unique, 3),
            "inferred_audio_s": round(inferred, 3),
            "reprocessed_audio_s": round(max(0.0, inferred - unique), 3),
            "speech_audio_s": round(self._speech_audio_s, 3),
            "work_amplification": round(inferred / unique, 4) if unique else None,
            "work_amplification_vs_speech": (
                round(inferred / self._speech_audio_s, 4) if self._speech_audio_s else None
            ),
            "engine_rtf": round(engine_rtf, 4) if engine_rtf is not None else None,
            "rtf_unique": round(rtf_unique, 4) if rtf_unique is not None else None,
            "segment_lag_s": round(lag, 3),
            "queue_latency_s": round(self._last_queue_latency, 4),
            "queue_latency_max_s": round(self._max_queue_latency, 4),
            "final_latency_s": round(self._last_final_latency, 4),
            "final_latency_max_s": round(self._max_final_latency, 4),
            "first_partial_from_session_s": (
                round(self._first_partial_at - self._started_at, 4)
                if self._first_partial_at is not None and self._started_at
                else None
            ),
            "first_partial_from_voice_s": (
                round(self._first_partial_at - self._first_voice_at, 4)
                if self._first_partial_at is not None and self._first_voice_at is not None
                else None
            ),
            "inference_start_delay_s": round(self._last_inference_start_delay, 4),
            "inference_start_delay_max_s": round(self._max_inference_start_delay, 4),
            "inference_local_delay_s": round(self._last_inference_local_delay, 4),
            "inference_local_delay_max_s": round(self._max_inference_local_delay, 4),
        }

    async def _stats_loop(self) -> None:
        try:
            while not self._finished.is_set():
                await asyncio.sleep(2.0)
                if self._finished.is_set():
                    return
                self._emit(
                    {
                        "type": "stats",
                        "audio_clock_s": round(self._segmenter.audio_clock_s, 3),
                        "frames_received": self._frames_received,
                        "frames_accepted": self._frames_accepted,
                        "frames_processed": self._frames_processed,
                        "frames_rejected": self._frames_rejected,
                        "frames_duplicate": self._frames_duplicate,
                        "frames_lost": self._frames_lost,
                        "audio_received_s": round(self._audio_received_s, 3),
                        "audio_processed_s": round(self._audio_processed_s, 3),
                        "buffer_s": round(self._buffered_bytes / (SAMPLE_RATE * 2), 3),
                        "segment_queue": self._segment_queue.qsize(),
                        "partials": sum(self._partial_revisions.values()),
                        "rtf_sustained": self._metrics_payload()["engine_rtf"],
                        **self._metrics_payload(),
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
        await self._fail("session_timeout", "maximum session duration reached")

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
        if self._finished.is_set():
            return
        kind = str(event.get("type", "unknown"))
        critical = kind in _CRITICAL_EVENTS or (kind == "error" and bool(event.get("fatal")))
        queue = self.critical_events if critical else self.events
        try:
            queue.put_nowait(event)
        except asyncio.QueueFull:
            if critical:
                self._delivery_failed = True
                LIVE_CLIENT_SLOW_DROPS_TOTAL.labels(kind=kind).inc()
                LIVE_PROTOCOL_ERRORS.labels(code="client_slow").inc()
            else:
                # Partials and intermediate stats are expendable; finals,
                # segment_dropped and completed are not.
                LIVE_CLIENT_SLOW_DROPS_TOTAL.labels(kind=kind).inc()
        self._event_signal.set()

    async def next_event(self, timeout_s: float) -> dict[str, Any] | None:
        """Return the next event, prioritising critical results."""
        deadline = time.monotonic() + timeout_s
        while True:
            if not self.critical_events.empty():
                return self.critical_events.get_nowait()
            if not self.events.empty():
                return self.events.get_nowait()
            if self._finished.is_set():
                return None
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            try:
                await asyncio.wait_for(self._event_signal.wait(), timeout=remaining)
            except TimeoutError:
                return None
            self._event_signal.clear()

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

    def _record_interval(self, reason: str, duration_s: float) -> None:
        self._interval_count += 1
        if len(self._intervals) >= 100:
            return
        start = max(0.0, self._segmenter.audio_clock_s - duration_s)
        self._intervals.append(
            {
                "start_s": round(start, 3),
                "end_s": round(self._segmenter.audio_clock_s, 3),
                "duration_s": round(duration_s, 3),
                "reason": reason,
            }
        )

    def _cancel_auxiliary(self) -> None:
        current = asyncio.current_task()
        if self._timeout_task is not None and self._timeout_task is not current:
            self._timeout_task.cancel()
        for task in self._tasks:
            if task is current:
                continue
            name = task.get_name()
            if (
                name.startswith("live-stats-")
                or name.startswith("live-partial-")
                or name.startswith("live-audio-")
                or name.startswith("live-infer-")
            ):
                task.cancel()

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
            elapsed = max(0.0, time.monotonic() - self._started_at)
            LIVE_SESSION_SECONDS.observe(elapsed)
            LIVE_SESSION_WALL_SECONDS_TOTAL.labels(engine=self.config.engine_id).inc(elapsed)

    def _cleanup_temp(self) -> None:
        directory = self.settings.work_dir / "live"
        if not directory.is_dir():
            return
        for path in directory.glob(f"{self.session_id}-*.wav"):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                log.warning("could not remove a live temporary file; startup cleanup will retry")


def _make_vad(settings: Settings) -> Vad:
    if settings.live_vad == "silero":
        if settings.live_silero_model is None:
            raise ValueError("live_vad=silero requires live_silero_model")
        return SileroVad(
            settings.live_silero_model,
            threshold=settings.live_silero_threshold,
        )
    return EnergyVad(
        threshold=settings.live_vad_threshold,
        noise_floor=settings.live_vad_noise_floor,
        noise_ratio=settings.live_vad_noise_ratio,
    )


__all__ = [
    "AudioChunk",
    "BlockingRunner",
    "LiveSession",
    "LiveSessionConfig",
    "LiveState",
]
