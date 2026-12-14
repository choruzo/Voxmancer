"""Ephemeral loopback UI, separate from the installed application and its credentials."""

from __future__ import annotations

import json
import platform
import secrets
import threading
import time
import webbrowser
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, cast

from .engine import SOURCE, VERSION, Deployment, InstallError, Options

UI = Path(__file__).with_name("ui")
FILES = {
    "/": (UI / "index.html", "text/html"),
    "/theme.css": (SOURCE / "web/src/styles/app.css", "text/css"),
    "/installer.css": (UI / "installer.css", "text/css"),
    "/installer.js": (UI / "installer.js", "text/javascript"),
}
IDLE_SECONDS = 15 * 60


class Assistant(ThreadingHTTPServer):
    daemon_threads = False  # Finish the close response before exiting.

    def __init__(self, deployment: Deployment, options: Options) -> None:
        super().__init__(("127.0.0.1", 0), Handler)
        self.timeout = 0.5
        self.token = secrets.token_hex(32)
        self.host = f"127.0.0.1:{self.server_port}"
        self.url = f"http://{self.host}/#{self.token}"
        self.deployment = deployment
        self.lock = threading.Lock()
        self.closed = threading.Event()
        self.deadline = time.monotonic() + IDLE_SECONDS
        self.key: str | None = None
        self.status: dict[str, Any] = {
            "platform": platform.system(),
            "version": VERSION,
            **asdict(options),
            "phase": "idle",
            "step": "",
            "progress": 0,
            "error": "",
        }

    def run(self) -> None:
        with self:
            while not self.closed.is_set():
                with self.lock:
                    if self.status["phase"] != "running" and time.monotonic() >= self.deadline:
                        self.closed.set()
                        break
                self.handle_request()

    def _progress(self, step: str, progress: int) -> None:
        with self.lock:
            self.status.update(step=step, progress=progress)

    def _install(self, options: Options) -> None:
        try:
            key = self.deployment.install(options, self._progress)
        except InstallError as exc:
            error = str(exc)
        except Exception:
            # Paths, Docker diagnostics and any tokens must stay out of the browser.
            error = "io_error"
        else:
            with self.lock:
                self.key = key
                self.status.update(phase="done")
                self.deadline = time.monotonic() + IDLE_SECONDS
            return
        with self.lock:
            self.status.update(phase="error", error=error)
            self.deadline = time.monotonic() + IDLE_SECONDS

    def request_api(self, path: str, data: dict[str, object] | None) -> tuple[int, dict[str, Any]]:
        with self.lock:
            if self.closed.is_set():
                return 410, {"error": "unauthorized"}
            if path == "/api/status" and data is None:
                return 200, {**self.status, "keyAvailable": self.key is not None}
            if data is None:
                return 404, {"error": "not_found"}
            if self.status["phase"] == "running":
                return 409, {"error": "install_busy"}
            if path == "/api/close":
                self.key = None
                self.closed.set()
                return 200, {"ok": True}
            if path == "/api/key":
                if self.key is None:
                    return 409, {"error": "key_unavailable"}
                key, self.key = self.key, None
                return 200, {"key": key}
            if path == "/api/install":
                if self.status["phase"] == "done":
                    return 409, {"error": "already_installed"}
                if set(data) != {"port", "threads", "model"}:
                    return 400, {"error": "invalid_settings"}
                try:
                    options = Options(**cast(dict[str, Any], data))
                except InstallError:
                    return 400, {"error": "invalid_settings"}
                self.status.update(
                    **asdict(options), phase="running", error="", step="check", progress=0
                )
                threading.Thread(target=self._install, args=(options,), daemon=False).start()
                return 202, {"ok": True}
            return 404, {"error": "not_found"}


class Handler(BaseHTTPRequestHandler):
    server: Assistant
    timeout = 5

    def log_message(self, format: str, *args: Any) -> None:
        pass

    def _send(self, status: int, content: bytes, mime: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", mime + "; charset=utf-8")
        self.send_header("Content-Length", str(len(content)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; "
            "img-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(content)

    def _json(self, code: int, data: dict[str, Any]) -> None:
        self._send(code, json.dumps(data).encode(), "application/json")

    def _allowed(self) -> bool:
        origin = "http://" + self.server.host
        return (
            self.headers.get("Host") == self.server.host
            and self.headers.get("Origin", origin) == origin
        )

    def do_GET(self) -> None:
        if self.path == "/favicon.ico" and self._allowed():
            self._send(204, b"", "image/x-icon")
        elif self.path in FILES and self._allowed():
            path, mime = FILES[self.path]
            self._send(200, path.read_bytes(), mime)
        else:
            self._api()

    def do_POST(self) -> None:
        self._api()

    def _api(self) -> None:
        token = self.headers.get("X-Installer-Token", "").encode()
        if not self._allowed() or not secrets.compare_digest(token, self.server.token.encode()):
            self._json(403, {"error": "unauthorized"})
            return
        data = None
        if self.command == "POST":
            try:
                size = int(self.headers.get("Content-Length", "0"))
                if not 1 <= size <= 1024 or self.headers.get_content_type() != "application/json":
                    raise ValueError
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError
            except ValueError:
                self._json(400, {"error": "invalid_settings"})
                return
        self._json(*self.server.request_api(self.path, data))


def serve(deployment: Deployment, options: Options, open_browser: bool) -> None:
    assistant = Assistant(deployment, options)
    print(f"Voxmancer · {assistant.url}", flush=True)
    print("Enlace privado. El asistente caduca tras 15 minutos sin instalar.", flush=True)
    if open_browser:
        threading.Thread(target=webbrowser.open, args=(assistant.url,), daemon=True).start()
    assistant.run()
