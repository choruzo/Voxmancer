"""Deterministic fake engine for tests and M2 development.

It exercises the full job pipeline without a model, GPU or network.
"""

from __future__ import annotations

import time
from pathlib import Path

from voxmancer.audio.probe import probe
from voxmancer.config import LANGUAGES
from voxmancer.engines.base import Transcriber
from voxmancer.models import (
    Capabilities,
    EngineInfo,
    Segment,
    TranscriptionRequest,
    TranscriptionResult,
    UnsupportedLanguageError,
    Word,
    WordTimestampsInfo,
)


class FakeEngine(Transcriber):
    def __init__(self, *, delay_s: float = 0.0, fail: bool = False) -> None:
        self.id = "fake"
        self.delay_s = delay_s
        self.fail = fail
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
        if request.language is not None and request.language not in self.capabilities.languages:
            raise UnsupportedLanguageError(
                f"language '{request.language}' is not supported", param="language"
            )
        if self.delay_s:
            time.sleep(self.delay_s)
        if self.fail:
            raise RuntimeError("fake engine failure")

        duration = probe(Path(request.audio_path)).duration_s
        end = min(2.0, max(0.1, duration))
        words = [
            Word("hola", 0.0, min(0.5, end / 2)),
            Word("mundo", min(0.5, end / 2), end),
        ]
        segment = Segment(0, 0.0, end, "hola mundo", words)
        return TranscriptionResult(
            text="hola mundo",
            language_requested=request.language or "auto",
            language_detected=None,
            duration_s=duration,
            segments=[segment],
            engine=EngineInfo(id=self.id, version="0.0.0", model=request.model, device="cpu"),
            word_timestamps=WordTimestampsInfo(True, 10, "fake"),
        )
