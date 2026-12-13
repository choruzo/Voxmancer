"""Managed, exclusive CrispASR HTTP workers on Linux (ADR 0028)."""

from __future__ import annotations

import os
import secrets
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager, suppress
from dataclasses import replace
from pathlib import Path
from typing import Any

import httpx

from voxmancer.audio.probe import transcription_duration_s
from voxmancer.engines.crispasr import CrispAsrEngine
from voxmancer.metrics import RESIDENT_STARTUP, RESIDENT_STOPS
from voxmancer.models import (
    EngineCancelledError,
    EngineError,
    EngineTimeoutError,
    EngineUnavailableError,
    ResultValidationError,
    Segment,
    TranscriptionRequest,
    TranscriptionResult,
    Word,
)
from voxmancer.observability import parse_meminfo, parse_status_rss
from voxmancer.proc import register_process, terminate_group, unregister_process
from voxmancer.settings import IdleTimeout, Settings
from voxmancer.transcripts.validate import validate_result

# Linux delivers PDEATHSIG when the spawning thread exits. Launch from a
# long-lived slot thread, never a request thread. A separate interpreter
# avoids calling preexec_fn in the multithreaded API.
_LAUNCH = """
import ctypes, os, signal, sys
if ctypes.CDLL(None).prctl(1, signal.SIGKILL, 0, 0, 0) or os.getppid() != int(sys.argv[1]):
    sys.exit(1)
os.execv(sys.argv[2], sys.argv[2:])
"""
_MIB = 1024**2


def _available() -> int:
    available = parse_meminfo(Path("/proc/meminfo").read_text()).get("MemAvailable", 0)
    # A container's memory ceiling may be much lower than the host's.
    root = Path("/sys/fs/cgroup")
    if (root / "memory.max").is_file():
        limit = (root / "memory.max").read_text().strip()
        if limit.isdigit():
            available = min(available, int(limit) - int((root / "memory.current").read_text()))
    return available


def _owns_listener(pid: int, port: int) -> bool:
    """Do not send credentials or audio to an unrelated service on a reused port."""
    root = Path("/proc") / str(pid)
    address = f"0100007F:{port:04X}"
    listeners = {
        f"socket:[{fields[9]}]"
        for line in (root / "net/tcp").read_text().splitlines()[1:]
        if len(fields := line.split()) >= 10 and fields[1] == address and fields[3] == "0A"
    }
    for fd in (root / "fd").iterdir():
        with suppress(FileNotFoundError):
            if os.readlink(fd) in listeners:
                return True
    return False


class _Worker:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.thread = ThreadPoolExecutor(max_workers=1, thread_name_prefix="crispasr")
        self.proc: subprocess.Popen[bytes] | None = None
        self.client: httpx.Client | None = None
        self.last_used = 0.0

    def stop(self, reason: str) -> None:
        if self.proc is not None:
            proc = self.proc
            if proc.poll() is None:
                terminate_group(proc, grace_s=0.25)
            proc.wait()
            unregister_process(proc.pid)
            self.proc = None
            RESIDENT_STOPS.labels(reason=reason).inc()
        if self.client is not None:
            self.client.close()
            self.client = None


class CrispAsrServer(CrispAsrEngine):
    """One local server per occupied slot. Never multiplex unrelated decodes."""

    def __init__(self, cfg: Settings) -> None:
        if not sys.platform.startswith("linux") or not cfg.crispasr_bin or not cfg.crispasr_model:
            raise ValueError("crispasr-server requires Linux, the CrispASR binary and a GGUF model")
        count = min(cfg.crispasr_max_concurrency, cfg.inference_concurrency_limit)
        super().__init__(
            binary=cfg.crispasr_bin.resolve(),
            model_path=cfg.crispasr_model.resolve(),
            binary_sha256=cfg.crispasr_sha256,
            threads=cfg.crispasr_threads,
            timeout_s=cfg.inference_timeout_s,
            max_concurrency=count,
            fast_partials=False,
        )
        self.id = "crispasr-server"
        self.capabilities = replace(self.capabilities, id=self.id)
        self.idle_timeout = IdleTimeout(cfg.data_dir, cfg.crispasr_idle_timeout_s)
        self._floor = cfg.crispasr_min_available_mib * _MIB
        self._limit = cfg.crispasr_worker_memory_mib * _MIB
        self._workers = [_Worker() for _ in range(count)]
        self._closing = threading.Event()
        self._guard = threading.Lock()
        self._sweeper: threading.Thread | None = None

    @property
    def loaded_workers(self) -> int:
        return sum(w.proc is not None for w in self._workers)

    def health(self) -> dict[str, Any]:
        ok = not self._closing.is_set() and super().health()["ok"]
        return {
            "ok": ok,
            "version": self._version,
            "resident_workers": self.loaded_workers,
        }

    def close(self) -> None:
        with self._guard:
            self._closing.set()
            sweeper = self._sweeper
        if sweeper:
            sweeper.join()
        for worker in self._workers:
            with worker.lock:
                worker.stop("shutdown")
                worker.thread.shutdown()

    def _memory_ok(self, worker: _Worker) -> bool:
        try:
            if _available() < self._floor:
                return False
            if worker.proc is None:
                return True
            status = Path(f"/proc/{worker.proc.pid}/status").read_text()
            rss = parse_status_rss(status)
            return rss is not None and rss <= self._limit
        except (OSError, ValueError):
            return False

    def _expire(self, worker: _Worker) -> None:
        if worker.proc is None:
            return
        if worker.proc.poll() is not None:
            worker.stop("exit")
        elif time.monotonic() - worker.last_used >= self.idle_timeout.seconds:
            worker.stop("idle")
        elif not self._memory_ok(worker):
            worker.stop("memory")

    def _sweep(self) -> None:
        while not self._closing.wait(0.5):
            for worker in self._workers:
                if worker.lock.acquire(blocking=False):
                    try:
                        self._expire(worker)
                    finally:
                        worker.lock.release()

    def _remaining(self, cancel: threading.Event, deadline: float) -> float:
        if cancel.is_set() or self._closing.is_set():
            raise EngineCancelledError("resident inference cancelled")
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise EngineTimeoutError("resident inference timed out")
        return remaining

    @contextmanager
    def _lease(self, cancel: threading.Event, deadline: float) -> Iterator[_Worker]:
        with self._guard:
            self._remaining(cancel, deadline)
            if self._sweeper is None:
                self._sweeper = threading.Thread(target=self._sweep, daemon=True)
                self._sweeper.start()
        while True:
            self._remaining(cancel, deadline)
            # Prefer the most recently used, warm copy so extra copies can expire.
            for worker in sorted(
                self._workers, key=lambda w: (w.proc is not None, w.last_used), reverse=True
            ):
                if worker.lock.acquire(blocking=False):
                    try:
                        self._remaining(cancel, deadline)
                        self._expire(worker)
                        yield worker
                    finally:
                        worker.last_used = time.monotonic()
                        worker.lock.release()
                    return
            cancel.wait(0.025)

    def _start(self, worker: _Worker, cancel: threading.Event, deadline: float) -> None:
        self._verify_binary()
        if not self._memory_ok(worker):
            raise EngineUnavailableError("insufficient memory for resident inference")
        key = secrets.token_urlsafe(32)
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        args = [
            sys.executable,
            "-I",
            "-S",
            "-c",
            _LAUNCH,
            str(os.getpid()),
            str(self.binary),
            "--server",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
            "--server-workers",
            "1",
            "-m",
            str(self.model_path),
            "--threads",
            str(self.threads),
        ]
        # Match the CLI's OpenMP environment, including an unset thread count.
        # Overriding it only here can shift word boundaries by one frame.
        env = {
            k: os.environ[k]
            for k in (
                "PATH",
                "LD_LIBRARY_PATH",
                "OMP_NUM_THREADS",
                "OPENBLAS_NUM_THREADS",
                "CRISPASR_GGUF_REPACK",
            )
            if k in os.environ
        }
        env["CRISPASR_API_KEYS"] = key
        client = worker.client = httpx.Client(
            base_url=f"http://127.0.0.1:{port}",
            trust_env=False,
            limits=httpx.Limits(max_connections=1, keepalive_expiry=None),
        )
        started = time.monotonic()
        proc = worker.proc = worker.thread.submit(
            subprocess.Popen,
            args,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
            env=env,
        ).result()
        register_process(proc.pid)
        deadline = min(deadline, started + 30.0)
        while proc.poll() is None:
            remaining = self._remaining(cancel, deadline)
            if not self._memory_ok(worker):
                raise EngineUnavailableError("resident worker exceeded memory budget")
            try:
                response = client.get("/health", timeout=min(remaining, 0.25))
            except httpx.ConnectError:
                cancel.wait(0.025)
                continue
            if not _owns_listener(proc.pid, port) or response.status_code not in (200, 401):
                break
            endpoint = "/v1/audio/transcriptions"
            if client.post(endpoint, timeout=0.25).status_code != 401:
                break
            client.headers["Authorization"] = f"Bearer {key}"
            ready = client.get("/health", timeout=0.25)
            if ready.is_success and ready.json().get("backend") == "cohere_v2":
                RESIDENT_STARTUP.labels(engine=self.id, model=self.model_id).observe(
                    time.monotonic() - started
                )
                return
            break
        raise EngineUnavailableError("failed to start private CrispASR worker")

    def _infer(
        self,
        worker: _Worker,
        request: TranscriptionRequest,
        cancel: threading.Event,
        deadline: float,
    ) -> TranscriptionResult:
        duration = transcription_duration_s(
            request.audio_path, normalized_pcm=request.normalized_pcm
        )
        if worker.proc is None:
            self._start(worker, cancel, deadline)
        proc, client = worker.proc, worker.client
        assert proc is not None and client is not None
        if proc.poll() is not None:
            raise EngineUnavailableError("resident worker exited")
        language = request.language or "auto"
        with request.audio_path.open("rb") as audio:
            future = worker.thread.submit(
                client.post,
                "/v1/audio/transcriptions",
                files={"file": ("sample.wav", audio, "audio/wav")},
                data={
                    "language": language,
                    "response_format": "verbose_json",
                    "timestamp_granularities[]": "word",
                },
                timeout=self._remaining(cancel, deadline),
            )
            try:
                while True:
                    remaining = self._remaining(cancel, deadline)
                    if not self._memory_ok(worker):
                        raise EngineUnavailableError("resident worker exceeded memory budget")
                    try:
                        response = future.result(timeout=min(remaining, 0.05))
                        break
                    except TimeoutError:
                        continue
                self._remaining(cancel, deadline)
            except EngineError:
                # The server continues decoding on HTTP disconnect. Reap it
                # before releasing either the audio handle or the engine slot.
                worker.stop("interrupted")
                with suppress(Exception):
                    future.result()
                raise
        data = response.raise_for_status().json()
        if data["language"] != language or not isinstance(data["segments"], list):
            raise EngineError("unexpected resident response")
        segments = [
            Segment(
                index=i,
                start=float(s["start"]),
                end=float(s["end"]),
                text=s["text"].strip(),
                words=[
                    Word(w["word"], float(w["start"]), float(w["end"])) for w in s.get("words", [])
                ],
            )
            for i, s in enumerate(data["segments"])
        ]
        if any(not isinstance(word.text, str) for seg in segments for word in seg.words):
            raise EngineError("invalid resident word")
        result = self._build_result(request, duration, segments)
        try:
            # Live bypasses job persistence. Validate here too, without adding
            # the same warnings twice for file jobs.
            validate_result(replace(result, warnings=[]))
        except ResultValidationError as exc:
            raise EngineError("invalid resident timestamps") from exc
        return result

    def transcribe_controlled(
        self,
        request: TranscriptionRequest,
        *,
        cancel_event: threading.Event,
        timeout_s: float | None,
    ) -> TranscriptionResult:
        deadline = time.monotonic() + (self.timeout_s if timeout_s is None else timeout_s)
        self._validate_request(request)
        with self._lease(cancel_event, deadline) as worker:
            # The pinned HTTP API does not guarantee per-request clean/beam options.
            if request.transcript_mode == "clean" or request.beam_size:
                worker.stop("cli")
                return super().transcribe_controlled(
                    request,
                    cancel_event=cancel_event,
                    timeout_s=self._remaining(cancel_event, deadline),
                )
            try:
                return self._infer(worker, request, cancel_event, deadline)
            except EngineError:
                worker.stop("error")
                raise
            except httpx.TimeoutException as exc:
                worker.stop("timeout")
                raise EngineTimeoutError("resident inference timed out") from exc
            except (
                OSError,
                httpx.HTTPError,
                AttributeError,
                KeyError,
                OverflowError,
                TypeError,
                ValueError,
            ) as exc:
                worker.stop("error")
                raise EngineError("invalid or interrupted resident response") from exc
