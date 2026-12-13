#!/usr/bin/env python3
"""Deterministic OpenAI-compatible stub for the M7.7 lifecycle scenario.

It returns a schema-valid analysis object and counts requests. It validates the
lifecycle and error handling only; it is **not** evidence of LLM quality.
"""

from __future__ import annotations

import argparse
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

RESPONSE = {
    "title": "Stub summary",
    "overview": "Resumen simulado para validar el ciclo de vida; no es una validación de calidad.",
    "topics": [],
    "decisions": [],
    "action_items": [],
    "open_questions": [],
    "warnings": ["simulated_llm"],
}


class Handler(BaseHTTPRequestHandler):
    counter_path: Path

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return

    def _count(self) -> None:
        try:
            value = int(self.counter_path.read_text(encoding="utf-8").strip() or "0")
        except (OSError, ValueError):
            value = 0
        self.counter_path.write_text(str(value + 1), encoding="utf-8")

    def do_GET(self) -> None:  # noqa: N802
        if self.path.endswith("/health"):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"ok")
            return
        self.send_error(404)

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        if not self.path.rstrip("/").endswith("/chat/completions"):
            self.send_error(404)
            return
        self._count()
        body = {
            "id": "stub-1",
            "object": "chat.completion",
            "model": "stub-model",
            "choices": [
                {
                    "index": 0,
                    "message": {"role": "assistant", "content": json.dumps(RESPONSE)},
                    "finish_reason": "stop",
                }
            ],
            "usage": {"prompt_tokens": 10, "completion_tokens": 10},
        }
        payload = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--port", type=int, default=18000)
    parser.add_argument("--counter", type=Path, required=True)
    args = parser.parse_args()
    args.counter.parent.mkdir(parents=True, exist_ok=True)
    args.counter.write_text("0", encoding="utf-8")
    Handler.counter_path = args.counter
    server = ThreadingHTTPServer(("127.0.0.1", args.port), Handler)
    print(f"llm stub on 127.0.0.1:{args.port}", flush=True)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        threading.Event().wait()
    except KeyboardInterrupt:
        server.shutdown()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
