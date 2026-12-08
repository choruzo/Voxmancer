"""CrispASR CLI adapter.

Runs the ``crispasr`` binary out of process and normalizes its ``-ojf`` JSON.
The process boundary keeps ggml/C++ out of the application and lets the
benchmark measure real wall time and child RSS.
"""

from __future__ import annotations

import json
import re
import subprocess
import tempfile
import time
from pathlib import Path
from typing import Any

from voxmancer.audio.probe import probe
from voxmancer.config import LANGUAGES
from voxmancer.engines.base import Transcriber
from voxmancer.models import (
    Capabilities,
    EngineError,
    EngineInfo,
    EngineTimeoutError,
    EngineUnavailableError,
    Segment,
    TranscriptionRequest,
    TranscriptionResult,
    UnsupportedLanguageError,
    Word,
    WordTimestampsInfo,
)

LANGUAGE_CHOICES = (*LANGUAGES, "auto")
_VERSION_RE = re.compile(r"version\s*:\s*(\S+)")
_TIMING_RE = re.compile(r"transcribed\s+([\d.]+)s audio in\s+([\d.]+)s")


class CrispAsrEngine(Transcriber):
    def __init__(
        self,
        *,
        binary: Path,
        model_path: Path,
        model_id: str = "cohere-transcribe-2.0-nano",
        threads: int = 4,
        timeout_s: float = 3600.0,
    ) -> None:
        self.id = "crispasr-cli"
        self.binary = Path(binary)
        self.model_path = Path(model_path)
        self.model_id = model_id
        self.threads = threads
        self.timeout_s = timeout_s
        self.capabilities = Capabilities(
            id=self.id,
            models=(model_id,),
            languages=LANGUAGE_CHOICES,
            transcript_modes=("verbatim", "clean"),
            segment_timestamps=True,
            word_timestamps=True,
            word_resolution_ms=10,
            native_streaming=False,
            max_concurrency=1,
            device="cpu",
            supports_sampling=False,
        )
        self._version: str | None = None
        self.last_wall_seconds: float | None = None
        self.last_engine_seconds: float | None = None
        self.last_audio_seconds: float | None = None

    # -- public API -----------------------------------------------------

    def version(self) -> str:
        if self._version is None:
            self._version = self._read_version()
        return self._version

    def health(self) -> dict[str, Any]:
        missing = [str(p) for p in (self.binary, self.model_path) if not p.exists()]
        return {
            "ok": not missing,
            "missing": missing,
            "version": self.version() if not missing else None,
        }

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        started = time.perf_counter()
        self._validate_request(request)
        info = probe(request.audio_path)
        self.last_engine_seconds = None
        self.last_audio_seconds = None

        with tempfile.TemporaryDirectory(prefix="voxmancer-crispasr-") as tmp:
            prefix = Path(tmp) / "result"
            cmd = [
                str(self.binary),
                "-m",
                str(self.model_path),
                "-f",
                str(request.audio_path),
                "-l",
                request.language or "auto",
                "-ojf",
                "-of",
                str(prefix),
                "--threads",
                str(self.threads),
            ]
            if request.transcript_mode == "clean":
                cmd += ["--transcript-mode", "clean"]
            if request.beam_size:
                cmd += ["-bs", str(request.beam_size)]

            self._run(cmd)
            data = self._read_json(prefix.with_suffix(".json"))

        segments = self._parse_segments(data)
        text = " ".join(s.text for s in segments if s.text).strip()
        if request.word_timestamps is False:
            for segment in segments:
                segment.words = []

        warnings: list[dict[str, Any]] = []
        if (request.language or "auto") == "auto":
            warnings.append(
                {
                    "code": "language_not_reported",
                    "message": "the model does not report the detected language",
                }
            )
        if request.word_timestamps and not any(s.words for s in segments):
            warnings.append(
                {
                    "code": "no_word_timestamps",
                    "message": "CrispASR returned no word timestamps for this audio",
                }
            )

        self.last_wall_seconds = time.perf_counter() - started
        return TranscriptionResult(
            text=text,
            language_requested=request.language or "auto",
            language_detected=None,
            duration_s=info.duration_s,
            segments=segments,
            engine=EngineInfo(
                id=self.id,
                version=self.version(),
                model=self.model_id,
                device="cpu",
            ),
            word_timestamps=WordTimestampsInfo(
                supported=True,
                resolution_ms=10,
                source="boundary_head",
            ),
            warnings=warnings,
        )

    # -- internals ------------------------------------------------------

    def _validate_request(self, request: TranscriptionRequest) -> None:
        if request.language is not None and request.language not in LANGUAGE_CHOICES:
            raise UnsupportedLanguageError(
                f"language '{request.language}' is not supported",
                param="language",
            )
        if request.transcript_mode not in self.capabilities.transcript_modes:
            raise EngineError(
                f"transcript mode '{request.transcript_mode}' is not supported",
                param="transcript_mode",
            )
        if not self.binary.exists():
            raise EngineUnavailableError(f"crispasr binary not found: {self.binary}")
        if not self.model_path.exists():
            raise EngineUnavailableError(f"GGUF model not found: {self.model_path}")

    def _run(self, cmd: list[str]) -> str:
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                timeout=self.timeout_s,
                check=False,
            )
        except FileNotFoundError as exc:
            raise EngineUnavailableError(f"cannot execute {self.binary}") from exc
        except subprocess.TimeoutExpired as exc:
            raise EngineTimeoutError(
                f"crispasr exceeded the {self.timeout_s:.0f} s timeout"
            ) from exc

        if proc.returncode != 0:
            tail = " | ".join(proc.stderr.strip().splitlines()[-3:])
            raise EngineError(f"crispasr failed with exit code {proc.returncode}: {tail}")

        timing = _TIMING_RE.search(proc.stderr)
        if timing:
            self.last_audio_seconds = float(timing.group(1))
            self.last_engine_seconds = float(timing.group(2))
        return proc.stdout

    def _read_version(self) -> str:
        if not self.binary.exists():
            return "unknown"
        try:
            proc = subprocess.run(
                [str(self.binary), "--version"],
                capture_output=True,
                text=True,
                timeout=15,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired):
            return "unknown"
        match = _VERSION_RE.search(proc.stdout + proc.stderr)
        return match.group(1) if match else "unknown"

    @staticmethod
    def _read_json(path: Path) -> dict[str, Any]:
        if not path.exists():
            raise EngineError(f"crispasr did not write the expected JSON: {path}")
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise EngineError("crispasr wrote invalid JSON") from exc
        if not isinstance(data, dict) or "transcription" not in data:
            raise EngineError("crispasr JSON has no 'transcription' field")
        return data

    @staticmethod
    def _parse_segments(data: dict[str, Any]) -> list[Segment]:
        raw_segments = data.get("transcription")
        if not isinstance(raw_segments, list):
            raise EngineError("crispasr 'transcription' is not a list")

        segments: list[Segment] = []
        for index, raw in enumerate(raw_segments):
            offsets = raw.get("offsets") or {}
            start = _ms(offsets.get("from", raw.get("t0", 0)))
            end = _ms(offsets.get("to", raw.get("t1", 0)))
            words: list[Word] = []
            for raw_word in raw.get("words") or []:
                word_offsets = raw_word.get("offsets") or {}
                words.append(
                    Word(
                        text=str(raw_word.get("text", "")),
                        start=_ms(word_offsets.get("from", raw_word.get("t0", 0))),
                        end=_ms(word_offsets.get("to", raw_word.get("t1", 0))),
                    )
                )
            segments.append(
                Segment(
                    index=index,
                    start=start,
                    end=end,
                    text=str(raw.get("text", "")).strip(),
                    words=words,
                )
            )
        return segments


def _ms(value: Any) -> float:
    try:
        return max(0.0, float(value) / 1000.0)
    except (TypeError, ValueError):
        return 0.0
