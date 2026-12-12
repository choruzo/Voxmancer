"""CrispASR CLI adapter.

Runs the ``crispasr`` binary out of process and normalizes its ``-ojf`` JSON.
The process boundary keeps ggml/C++ out of the application and lets the
benchmark measure real wall time and child RSS.

Concurrency is opt-in through ``max_concurrency`` (default 1). Every concurrent
job is a separate ``crispasr`` CLI process with its own copy of the model
weights, so RAM scales roughly linearly with the declared limit; no GPU is
involved because the adapter always runs on CPU.
"""

from __future__ import annotations

import json
import os
import re
import signal
import subprocess
import tempfile
import time
from collections.abc import Callable
from pathlib import Path
from threading import Event
from typing import Any

from voxmancer.audio.probe import probe, sha256_file
from voxmancer.config import LANGUAGES
from voxmancer.engines.base import Transcriber
from voxmancer.models import (
    Capabilities,
    EngineCancelledError,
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
from voxmancer.proc import register_process, unregister_process

LANGUAGE_CHOICES = (*LANGUAGES, "auto")
_VERSION_RE = re.compile(r"version\s*:\s*(\S+)")
_TIMING_RE = re.compile(r"transcribed\s+([\d.]+)s audio in\s+([\d.]+)s")


class CrispAsrEngine(Transcriber):
    supports_cancellation = True

    def __init__(
        self,
        *,
        binary: Path,
        model_path: Path,
        binary_sha256: str | None = None,
        model_id: str = "cohere-transcribe-2.0-nano",
        threads: int = 4,
        timeout_s: float = 3600.0,
        max_concurrency: int = 1,
        on_child_start: Callable[[int], None] | None = None,
    ) -> None:
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be >= 1")
        self.id = "crispasr-cli"
        self.binary = Path(binary)
        self.model_path = Path(model_path)
        self.binary_sha256 = binary_sha256.lower() if binary_sha256 else None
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
            max_concurrency=max_concurrency,
            device="cpu",
            supports_sampling=False,
        )
        self._version: str | None = None
        self._verified_key: tuple[str, int, int, int] | None = None
        self.last_wall_seconds: float | None = None
        self.last_engine_seconds: float | None = None
        self.last_audio_seconds: float | None = None
        self.last_pid: int | None = None
        # Optional hook used by benchmarks to start a per-run process-tree
        # sampler as soon as the child exists. It must never affect inference.
        self.on_child_start = on_child_start

    # -- public API -----------------------------------------------------

    def version(self) -> str:
        if self._version is None:
            self._version = self._read_version()
        return self._version

    def health(self) -> dict[str, Any]:
        missing = [str(p) for p in (self.binary, self.model_path) if not p.exists()]
        if missing:
            return {"ok": False, "missing": missing, "version": None}
        try:
            self._verify_binary()
        except EngineUnavailableError as exc:
            return {
                "ok": False,
                "missing": [],
                "version": None,
                "error": exc.code,
                "message": exc.message,
            }
        return {"ok": True, "missing": [], "version": self.version()}

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        return self.transcribe_controlled(request, cancel_event=Event(), timeout_s=self.timeout_s)

    def transcribe_controlled(
        self,
        request: TranscriptionRequest,
        *,
        cancel_event: Event,
        timeout_s: float | None,
    ) -> TranscriptionResult:
        started = time.perf_counter()
        self._validate_request(request)
        info = probe(request.audio_path)
        self.last_engine_seconds = None
        self.last_audio_seconds = None

        with tempfile.TemporaryDirectory(prefix="voxmancer-crispasr-") as tmp:
            prefix = Path(tmp) / "result"
            stderr_path = Path(tmp) / "stderr.log"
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

            self._run(cmd, stderr_path, cancel_event, timeout_s or self.timeout_s)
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

    def _verify_binary(self) -> None:
        """Refuse to execute a binary that does not match the expected hash."""
        if not self.binary.is_file():
            raise EngineUnavailableError(f"crispasr binary not found: {self.binary}")
        if self.binary_sha256 is None:
            return
        stat = self.binary.stat()
        key = (str(self.binary), stat.st_size, stat.st_mtime_ns, stat.st_ino)
        if self._verified_key == key:
            return
        digest = sha256_file(self.binary)
        if digest != self.binary_sha256:
            raise EngineUnavailableError(
                f"crispasr binary hash mismatch: expected {self.binary_sha256}, got {digest}",
                param="binary_sha256",
            )
        self._verified_key = key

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

    def _run(
        self,
        cmd: list[str],
        stderr_path: Path,
        cancel_event: Event,
        timeout_s: float,
    ) -> None:
        self._verify_binary()
        try:
            with stderr_path.open("wb") as stderr:
                proc = subprocess.Popen(
                    cmd,
                    stdin=subprocess.DEVNULL,
                    stdout=subprocess.DEVNULL,
                    stderr=stderr,
                    start_new_session=True,
                )
        except OSError as exc:
            raise EngineUnavailableError(f"cannot execute {self.binary}") from exc

        register_process(proc.pid)
        self.last_pid = proc.pid
        if self.on_child_start is not None:
            try:
                self.on_child_start(proc.pid)
            except Exception:  # noqa: BLE001 - an observer must never abort inference
                pass
        deadline = time.monotonic() + timeout_s
        try:
            while proc.poll() is None:
                if cancel_event.is_set():
                    self._terminate(proc)
                    raise EngineCancelledError("crispasr cancelled")
                if time.monotonic() >= deadline:
                    self._terminate(proc)
                    raise EngineTimeoutError(f"crispasr exceeded the {timeout_s:.0f} s timeout")
                time.sleep(0.05)
            proc.wait()
        finally:
            try:
                if proc.poll() is None:
                    self._terminate(proc)
                if proc.returncode is None:
                    proc.wait()
            finally:
                unregister_process(proc.pid)

        stderr_text = stderr_path.read_text(encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            tail = " | ".join(stderr_text.strip().splitlines()[-3:])
            raise EngineError(f"crispasr failed with exit code {proc.returncode}: {tail}")

        timing = _TIMING_RE.search(stderr_text)
        if timing:
            self.last_audio_seconds = float(timing.group(1))
            self.last_engine_seconds = float(timing.group(2))

    @staticmethod
    def _terminate(proc: subprocess.Popen[bytes]) -> None:
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            return
        except OSError:
            proc.terminate()
        try:
            proc.wait(timeout=2)
            return
        except subprocess.TimeoutExpired:
            pass
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            return
        except OSError:
            proc.kill()
        proc.wait()

    def _read_version(self) -> str:
        if not self.binary.exists():
            return "unknown"
        self._verify_binary()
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
