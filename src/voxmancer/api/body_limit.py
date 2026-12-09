"""ASGI request-body limit.

The multipart parser may spool the whole body before a route sees it, so a
declared ``Content-Length`` check alone is not enough. This middleware:

- rejects a declared length that exceeds the body budget before parsing;
- counts the bytes actually received and aborts a chunked body that goes over
  the budget, even without a ``Content-Length`` header;
- leaves the audio-file limit to ``store_upload``, so multipart overhead is not
  charged against the user file.

The body budget is ``max_upload_bytes + max_multipart_overhead_bytes``.
"""

from __future__ import annotations

import json
from typing import Any, cast

from voxmancer.models import VoxmancerError


class BodyTooLarge(VoxmancerError):
    code = "payload_too_large"


class BodyLimitMiddleware:
    def __init__(self, app: Any, max_body_bytes: int) -> None:
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        headers = {k.decode("latin-1").lower(): v for k, v in scope.get("headers", [])}
        raw = headers.get("content-length")
        if raw is not None:
            try:
                length = int(raw)
            except ValueError:
                await self._reject(send, 400, "invalid_content_length", "invalid Content-Length")
                return
            if length > self.max_body_bytes:
                await self._reject(
                    send,
                    413,
                    "payload_too_large",
                    f"request body exceeds the {self.max_body_bytes} byte limit",
                )
                return

        received = 0
        exceeded = False
        started = False
        rejected = False

        async def limited_receive() -> dict[str, Any]:
            nonlocal received, exceeded
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_body_bytes:
                    exceeded = True
                    raise BodyTooLarge(f"request body exceeds the {self.max_body_bytes} byte limit")
            return cast(dict[str, Any], message)

        async def tracked_send(message: dict[str, Any]) -> None:
            nonlocal started, rejected
            if exceeded:
                # FastAPI turns a parser failure into a generic 400. Replace
                # that response with the real 413 and drop its body.
                if message["type"] == "http.response.body" and not message.get("more_body", False):
                    if not rejected:
                        rejected = True
                        await self._reject(
                            send,
                            413,
                            "payload_too_large",
                            f"request body exceeds the {self.max_body_bytes} byte limit",
                        )
                return
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, limited_receive, tracked_send)
        except BodyTooLarge as exc:
            # Exception handlers normally turn this into a 413 inside the app;
            # this is the fallback when the body was cut before routing.
            if not started:
                await self._reject(send, 413, exc.code, exc.message)
            else:
                raise

    @staticmethod
    async def _reject(send: Any, status: int, code: str, message: str) -> None:
        body = json.dumps({"error": {"code": code, "message": message}}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": status,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": body})
