#!/usr/bin/env python3
"""In-process benchmark engines for M4-E04 (model comparison).

These adapters exist only for benchmarking. They are not the production path:
Voxmancer runs inference out of process (ADR 0004). They implement the same
duck-typed surface that ``tools/bench/m4.py`` already uses for CrispASR
(``transcribe_controlled``, ``last_engine_seconds``, ``last_wall_seconds``,
``id``, ``version``) so quality and resource metrics can be collected with the
same runner and the same clips.

Honesty rules:

- ``process_mode = "in_process"``: the model is loaded once and stays resident.
  This is a *different* runtime from the CrispASR CLI, where every job reloads
  the weights. Results are always labelled with the engine id, and engine
  timing is never compared across runtimes as if it were the same metric.
- ``last_engine_seconds`` is the model call only, excluding model load.
  ``last_load_seconds`` is measured when the model is constructed.
- Cancellation and timeout cannot hard-kill a Python/torch inference thread.
  The adapters raise the project's cancellation/timeout errors and document the
  limitation; this is acceptable for a benchmark, not for production.
"""

from __future__ import annotations

import time
from pathlib import Path
from threading import Event, Thread
from typing import Any

from voxmancer.models import (
    EngineCancelledError,
    EngineInfo,
    EngineTimeoutError,
    TranscriptionRequest,
    TranscriptionResult,
    WordTimestampsInfo,
)


class _InProcessEngine:
    id = "in-process"
    process_mode = "in_process"
    supports_cancellation = False

    def __init__(self, *, threads: int = 4) -> None:
        self.threads = threads
        self.last_engine_seconds: float | None = None
        self.last_wall_seconds: float | None = None
        self.last_load_seconds: float | None = None
        self.last_audio_seconds: float | None = None
        self.model_path: Path | None = None
        self.model_id = "unknown"

    def version(self) -> str:
        return "unknown"

    def _run_with_guard(
        self,
        call: Any,
        *,
        cancel_event: Event,
        timeout_s: float | None,
    ) -> Any:
        """Run ``call`` in a worker thread and honour cancel/timeout best effort."""
        outcome: dict[str, Any] = {}

        def target() -> None:
            try:
                outcome["value"] = call()
            except BaseException as exc:  # noqa: BLE001 - re-raised in the caller
                outcome["error"] = exc

        worker = Thread(target=target, name=f"{self.id}-inference", daemon=True)
        started = time.perf_counter()
        worker.start()
        deadline = None if not timeout_s else started + timeout_s
        while worker.is_alive():
            if cancel_event.is_set():
                raise EngineCancelledError(f"{self.id} cancelled")
            if deadline is not None and time.perf_counter() >= deadline:
                raise EngineTimeoutError(f"{self.id} exceeded the {timeout_s:.0f} s timeout")
            time.sleep(0.02)
        worker.join()
        if "error" in outcome:
            raise outcome["error"]
        return outcome.get("value")


class FasterWhisperEngine(_InProcessEngine):
    """faster-whisper (CTranslate2) with a resident model."""

    id = "faster-whisper"

    def __init__(
        self,
        *,
        model_path: Path,
        model_id: str = "whisper-large-v3-turbo",
        threads: int = 4,
        compute_type: str = "int8",
    ) -> None:
        super().__init__(threads=threads)
        import faster_whisper
        from faster_whisper import WhisperModel

        self.model_path = Path(model_path)
        self.model_id = model_id
        self.compute_type = compute_type
        self._version = faster_whisper.__version__
        started = time.perf_counter()
        self._model = WhisperModel(
            str(self.model_path),
            device="cpu",
            compute_type=compute_type,
            cpu_threads=threads,
        )
        self.last_load_seconds = time.perf_counter() - started

    def version(self) -> str:
        return str(self._version)

    def transcribe_controlled(
        self,
        request: TranscriptionRequest,
        *,
        cancel_event: Event,
        timeout_s: float | None,
    ) -> TranscriptionResult:
        language = None if request.language in (None, "auto") else request.language
        started = time.perf_counter()

        def call() -> Any:
            segments, info = self._model.transcribe(
                str(request.audio_path),
                language=language,
                task="transcribe",
                beam_size=1,
                vad_filter=False,
                word_timestamps=bool(request.word_timestamps),
                condition_on_previous_text=False,
            )
            collected = list(segments)
            return collected, info

        result = self._run_with_guard(call, cancel_event=cancel_event, timeout_s=timeout_s)
        segments, info = result
        text = " ".join(segment.text.strip() for segment in segments).strip()
        self.last_engine_seconds = time.perf_counter() - started
        self.last_wall_seconds = self.last_engine_seconds
        duration = float(getattr(info, "duration", 0.0) or 0.0)
        self.last_audio_seconds = duration
        has_words = any(getattr(segment, "words", None) for segment in segments)
        return TranscriptionResult(
            text=text,
            language_requested=request.language or "auto",
            language_detected=getattr(info, "language", None),
            duration_s=duration,
            segments=[],
            engine=EngineInfo(
                id=self.id,
                version=self.version(),
                model=self.model_id,
                device="cpu",
            ),
            word_timestamps=WordTimestampsInfo(
                supported=has_words,
                resolution_ms=20 if has_words else None,
                source="faster_whisper" if has_words else "none",
            ),
            warnings=[],
        )


class TransformersWhisperEngine(_InProcessEngine):
    """Transformers Whisper pipeline with a resident model (quality reference)."""

    id = "transformers-whisper"

    def __init__(
        self,
        *,
        model_path: Path,
        model_id: str = "whisper-large-v3-turbo",
        threads: int = 4,
        dtype: str = "float32",
    ) -> None:
        super().__init__(threads=threads)
        import torch
        from transformers import __version__ as transformers_version
        from transformers import pipeline

        self.model_path = Path(model_path)
        self.model_id = model_id
        self.dtype = dtype
        self._version = transformers_version
        torch.set_num_threads(max(1, threads))
        torch_dtype = torch.float32 if dtype == "float32" else torch.bfloat16
        started = time.perf_counter()
        self._pipe = pipeline(
            "automatic-speech-recognition",
            model=str(self.model_path),
            device="cpu",
            torch_dtype=torch_dtype,
            chunk_length_s=30,
        )
        self.last_load_seconds = time.perf_counter() - started

    def version(self) -> str:
        return str(self._version)

    def transcribe_controlled(
        self,
        request: TranscriptionRequest,
        *,
        cancel_event: Event,
        timeout_s: float | None,
    ) -> TranscriptionResult:
        language = None if request.language in (None, "auto") else request.language
        kwargs: dict[str, Any] = {"task": "transcribe"}
        if language:
            kwargs["language"] = language
        started = time.perf_counter()

        def call() -> Any:
            return self._pipe(
                str(request.audio_path),
                generate_kwargs=kwargs,
                return_timestamps="word" if request.word_timestamps else False,
            )

        output = self._run_with_guard(call, cancel_event=cancel_event, timeout_s=timeout_s)
        elapsed = time.perf_counter() - started
        self.last_engine_seconds = elapsed
        self.last_wall_seconds = elapsed
        text = str(output.get("text") or "").strip()
        chunks = output.get("chunks") or []
        duration = 0.0
        if chunks:
            last = chunks[-1]
            timestamp = last.get("timestamp") or (0.0, 0.0)
            if isinstance(timestamp, (list, tuple)) and timestamp:
                duration = float(timestamp[-1] or 0.0)
        self.last_audio_seconds = duration
        return TranscriptionResult(
            text=text,
            language_requested=request.language or "auto",
            language_detected=None,
            duration_s=duration or None,
            segments=[],
            engine=EngineInfo(
                id=self.id,
                version=self.version(),
                model=self.model_id,
                device="cpu",
            ),
            word_timestamps=WordTimestampsInfo(
                supported=bool(chunks),
                resolution_ms=20 if chunks else None,
                source="transformers_pipeline" if chunks else "none",
            ),
            warnings=[],
        )


class TransformersCohereEngine(_InProcessEngine):
    """Transformers Cohere ASR v2 reference (bf16/fp32), resident model."""

    id = "transformers-cohere"

    def __init__(
        self,
        *,
        model_path: Path,
        model_id: str = "cohere-transcribe-2.0-nano",
        threads: int = 4,
        dtype: str = "bfloat16",
    ) -> None:
        super().__init__(threads=threads)
        import torch
        from transformers import AutoModelForSpeechSeq2Seq, AutoProcessor
        from transformers import __version__ as transformers_version

        self.model_path = Path(model_path)
        self.model_id = model_id
        self.dtype = dtype
        self._version = transformers_version
        torch.set_num_threads(max(1, threads))
        torch_dtype = torch.bfloat16 if dtype == "bfloat16" else torch.float32
        started = time.perf_counter()
        self._processor = AutoProcessor.from_pretrained(str(self.model_path))
        self._model = AutoModelForSpeechSeq2Seq.from_pretrained(
            str(self.model_path), torch_dtype=torch_dtype
        )
        self._model.to("cpu").eval()
        self.last_load_seconds = time.perf_counter() - started

    def version(self) -> str:
        return str(self._version)

    def transcribe_controlled(
        self,
        request: TranscriptionRequest,
        *,
        cancel_event: Event,
        timeout_s: float | None,
    ) -> TranscriptionResult:
        import torch

        language = None if request.language in (None, "auto") else request.language
        started = time.perf_counter()

        def call() -> Any:
            inputs = self._processor.apply_transcription_request(
                str(request.audio_path),
                language=language,
                transcript_mode=request.transcript_mode,
            ).to(self._model.device, dtype=self._model.dtype)
            with torch.inference_mode():
                outputs = self._model.generate(**inputs)
            return self._processor.batch_decode(outputs, skip_special_tokens=True)[0]

        text = str(self._run_with_guard(call, cancel_event=cancel_event, timeout_s=timeout_s))
        elapsed = time.perf_counter() - started
        self.last_engine_seconds = elapsed
        self.last_wall_seconds = elapsed
        self.last_audio_seconds = None
        return TranscriptionResult(
            text=text.strip(),
            language_requested=request.language or "auto",
            language_detected=None,
            duration_s=None,
            segments=[],
            engine=EngineInfo(
                id=self.id,
                version=self.version(),
                model=self.model_id,
                device="cpu",
            ),
            word_timestamps=WordTimestampsInfo(supported=False, resolution_ms=None, source="none"),
            warnings=[],
        )


def build_engine(
    kind: str,
    *,
    model_path: Path | None,
    model_id: str,
    threads: int,
    quant: str = "",
    dtype: str = "float32",
) -> Any:
    """Construct a benchmark engine by kind; raises ValueError on bad input."""
    if model_path is None:
        raise ValueError(f"--model is required for engine '{kind}'")
    if kind == "faster-whisper":
        compute_type = "int8" if quant in ("", "int8") else quant
        return FasterWhisperEngine(
            model_path=model_path,
            model_id=model_id,
            threads=threads,
            compute_type=compute_type,
        )
    if kind == "transformers-whisper":
        return TransformersWhisperEngine(
            model_path=model_path,
            model_id=model_id,
            threads=threads,
            dtype=dtype,
        )
    if kind == "transformers-cohere":
        return TransformersCohereEngine(
            model_path=model_path,
            model_id=model_id,
            threads=threads,
            dtype=dtype,
        )
    raise ValueError(f"unknown engine kind: {kind}")
