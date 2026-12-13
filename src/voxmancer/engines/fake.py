"""Deterministic fake engine for tests and M2 development.

It exercises the full job pipeline without a model, GPU or network, and it
implements the same cancellation/timeout contract as real engines.
"""

from __future__ import annotations

import threading
import time
from threading import Event

from voxmancer.audio.probe import transcription_duration_s
from voxmancer.config import LANGUAGES
from voxmancer.engines.base import Transcriber
from voxmancer.models import (
    Capabilities,
    EngineCancelledError,
    EngineInfo,
    EngineTimeoutError,
    Segment,
    TranscriptionRequest,
    TranscriptionResult,
    UnsupportedLanguageError,
    Word,
    WordTimestampsInfo,
)


class FakeEngine(Transcriber):
    supports_cancellation = True

    def __init__(self, *, delay_s: float = 0.0, fail: bool = False) -> None:
        self.id = "fake"
        self.delay_s = delay_s
        self.fail = fail
        self._active = 0
        self.max_active = 0
        self._lock = threading.Lock()
        self.capabilities = Capabilities(
            id=self.id,
            models=("fake-model",),
            languages=(*LANGUAGES, "auto"),
            transcript_modes=("verbatim", "clean"),
            segment_timestamps=True,
            word_timestamps=True,
            word_resolution_ms=10,
            native_streaming=False,
            max_concurrency=1,
            device="cpu",
            supports_sampling=False,
        )

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        return self.transcribe_controlled(request, cancel_event=Event(), timeout_s=None)

    def transcribe_controlled(
        self,
        request: TranscriptionRequest,
        *,
        cancel_event: Event,
        timeout_s: float | None,
    ) -> TranscriptionResult:
        if request.language is not None and request.language not in self.capabilities.languages:
            raise UnsupportedLanguageError(
                f"language '{request.language}' is not supported", param="language"
            )
        with self._lock:
            self._active += 1
            self.max_active = max(self.max_active, self._active)
        try:
            return self._run_controlled(request, cancel_event, timeout_s)
        finally:
            with self._lock:
                self._active -= 1

    def _run_controlled(
        self,
        request: TranscriptionRequest,
        cancel_event: Event,
        timeout_s: float | None,
    ) -> TranscriptionResult:
        deadline = None if timeout_s is None else time.monotonic() + timeout_s
        remaining = self.delay_s
        while remaining > 0:
            if cancel_event.is_set():
                raise EngineCancelledError("fake engine cancelled")
            if deadline is not None and time.monotonic() >= deadline:
                raise EngineTimeoutError("fake engine timed out")
            step = min(0.01, remaining)
            time.sleep(step)
            remaining -= step
        if cancel_event.is_set():
            raise EngineCancelledError("fake engine cancelled")
        if deadline is not None and time.monotonic() >= deadline:
            raise EngineTimeoutError("fake engine timed out")

        if self.fail:
            raise RuntimeError("fake engine failure")

        duration = transcription_duration_s(
            request.audio_path, normalized_pcm=request.normalized_pcm
        )
        end = min(2.0, max(0.1, duration))
        words = [
            Word("hola", 0.0, min(0.5, end / 2)),
            Word("mundo", min(0.5, end / 2), end),
        ]
        segment = Segment(0, 0.0, end, "hola mundo", words)
        return TranscriptionResult(
            text="hola mundo",
            language_requested=request.language or "auto",
            language_detected=request.language or "es",
            duration_s=duration,
            segments=[segment],
            engine=EngineInfo(id=self.id, version="0.0.0", model=request.model, device="cpu"),
            word_timestamps=WordTimestampsInfo(True, 10, "fake"),
        )
