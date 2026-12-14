"""Disposable, single-slot CrispASR server for the latency experiment only (ADR 0015)."""

from __future__ import annotations

import json
import secrets
import socket
import subprocess
import time
from collections.abc import AsyncIterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import replace
from threading import Event
from typing import Any
from unittest.mock import patch

import httpx
from fastapi import FastAPI
from procmon import mem_available_bytes, read_rss_bytes

from voxmancer.api import app as api
from voxmancer.audio.probe import transcription_duration_s
from voxmancer.engines.crispasr import CrispAsrEngine
from voxmancer.engines.registry import EngineRegistry
from voxmancer.models import (
    EngineCancelledError,
    EngineError,
    EngineInfo,
    EngineTimeoutError,
    EngineUnavailableError,
    Segment,
    TranscriptionRequest,
    TranscriptionResult,
    Word,
    WordTimestampsInfo,
)
from voxmancer.proc import terminate_group
from voxmancer.settings import Settings


class ResidentProbe(CrispAsrEngine):
    """Lazy first load. The scheduler grants one exclusive slot, including Live."""

    def __init__(self, cfg: Settings) -> None:
        if not cfg.test_mode or not cfg.crispasr_bin or not cfg.crispasr_model:
            raise ValueError("the resident experiment requires an isolated test API")
        super().__init__(
            binary=cfg.crispasr_bin,
            binary_sha256=cfg.crispasr_sha256,
            model_path=cfg.crispasr_model,
            threads=cfg.crispasr_threads,
            timeout_s=cfg.inference_timeout_s,
        )
        self.id = "crispasr-server"
        self.capabilities = replace(
            self.capabilities, id=self.id, languages=("es",), transcript_modes=("verbatim",)
        )
        self.data = cfg.data_dir
        self.proc: subprocess.Popen[bytes] | None = None
        self.client: httpx.Client | None = None

    def close(self) -> None:
        if self.proc is not None:
            if self.proc.poll() is None:
                terminate_group(self.proc, grace_s=0.25)
            self.proc.wait()
            self.proc = None
        if self.client is not None:
            self.client.close()
            self.client = None

    @staticmethod
    def _remaining(cancel: Event, deadline: float) -> float:
        if cancel.is_set():
            raise EngineCancelledError("server request cancelled")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise EngineTimeoutError("server deadline exceeded")
        return remaining

    def _start(self, cancel: Event, deadline: float) -> None:
        self._verify_binary()
        if (mem_available_bytes() or 0) < 1024**3:
            raise EngineUnavailableError("memory floor reached")
        key = secrets.token_urlsafe(32)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        args = [
            str(self.binary),
            "--server",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--server-workers",
            "1",
            "--api-keys",
            key,
            "-m",
            str(self.model_path),
            "--threads",
            str(self.threads),
        ]
        self.client = httpx.Client(
            base_url=f"http://127.0.0.1:{port}",
            trust_env=False,
            headers={"Authorization": f"Bearer {key}"},
        )
        start = time.monotonic()
        self.proc = subprocess.Popen(
            args,
            cwd=self.data,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
        deadline = min(deadline, start + 15)
        while self.proc.poll() is None:
            remaining = self._remaining(cancel, deadline)
            try:
                response = self.client.get("/health", timeout=min(remaining, 0.1))
            except httpx.ConnectError:
                cancel.wait(0.01)
                continue
            if response.is_success and response.json().get("backend") == "cohere_v2":
                startup = {
                    "pid": self.proc.pid,
                    "startup_s": time.monotonic() - start,
                    "ready_rss_bytes": read_rss_bytes(self.proc.pid),
                }
                (self.data / "startup.json").write_text(json.dumps(startup))
                return
            break
        raise EngineUnavailableError("resident worker did not become ready")

    def transcribe_controlled(
        self, request: TranscriptionRequest, *, cancel_event: Event, timeout_s: float | None
    ) -> TranscriptionResult:
        deadline = time.monotonic() + (self.timeout_s if timeout_s is None else timeout_s)
        self._remaining(cancel_event, deadline)
        self._validate_request(request)
        if request.language != "es" or request.model != self.model_id or request.beam_size:
            raise EngineError("unsupported experiment parameters")
        duration = transcription_duration_s(
            request.audio_path, normalized_pcm=request.normalized_pcm
        )
        try:
            if self.proc is None:
                self._start(cancel_event, deadline)
            if self.proc is None or self.proc.poll() is not None or self.client is None:
                raise EngineUnavailableError("resident worker exited")
            # Closing the HTTP socket alone leaves decode running. Kill the exclusive
            # worker before joining the HTTP thread on interruption, then reload lazily.
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(
                    self.client.post,
                    "/v1/audio/transcriptions",
                    files={"file": ("sample.wav", request.audio_path.read_bytes(), "audio/wav")},
                    data={
                        "language": "es",
                        "response_format": "verbose_json",
                        "timestamp_granularities[]": "word",
                    },
                    timeout=self._remaining(cancel_event, deadline),
                )
                try:
                    while True:
                        remaining = self._remaining(cancel_event, deadline)
                        try:
                            response = future.result(timeout=min(remaining, 0.025))
                            break
                        except TimeoutError:
                            continue
                    self._remaining(cancel_event, deadline)
                except (EngineCancelledError, EngineTimeoutError):
                    self.close()
                    raise
            payload = response.raise_for_status().json()
            return self._result(payload, duration, request.word_timestamps)
        except httpx.TimeoutException as exc:
            self.close()
            raise EngineTimeoutError("server request timed out") from exc
        except (OSError, httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
            self.close()
            raise EngineError("resident request failed") from exc
        except EngineError:
            self.close()
            raise

    def _result(self, payload: dict[str, Any], duration: float, words: bool) -> TranscriptionResult:
        if payload["language"] != "es":
            raise EngineError("unexpected server language")
        segments = [
            Segment(
                index=i,
                start=s["start"],
                end=s["end"],
                text=s["text"].strip(),
                words=[Word(w["word"], w["start"], w["end"]) for w in s["words"]] if words else [],
            )
            for i, s in enumerate(payload["segments"])
        ]
        return TranscriptionResult(
            text=" ".join(s.text for s in segments if s.text).strip(),
            language_requested="es",
            duration_s=duration,
            segments=segments,
            engine=EngineInfo(self.id, self.version(), self.model_id, "cpu"),
            word_timestamps=WordTimestampsInfo(True, 10, "boundary_head"),
        )


def create_app() -> FastAPI:
    """Uvicorn factory used only by the B process. Keep production wiring unchanged."""
    app = api.create_app()
    original = app.router.lifespan_context
    engine = ResidentProbe(app.state.settings)
    registry = EngineRegistry({engine.id: engine})

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        try:
            with patch.object(api, "build_registry", return_value=registry):
                async with original(app):
                    yield
        finally:
            engine.close()

    app.router.lifespan_context = lifespan
    return app
