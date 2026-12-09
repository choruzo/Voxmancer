"""Early Content-Length rejection.

The multipart parser may spool the body before a route sees it. This middleware
rejects an oversized declared length before parsing. The real byte count is
still enforced while streaming the upload, including when the header is absent.
"""

from __future__ import annotations

import json
from typing import Any


class ContentLengthLimitMiddleware:
    def __init__(self, app: Any, max_bytes: int) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope["type"] == "http":
            headers = {k.decode("latin-1").lower(): v for k, v in scope.get("headers", [])}
            raw = headers.get("content-length")
            if raw is not None:
                try:
                    length = int(raw)
                except ValueError:
                    await self._reject(send, "invalid Content-Length")
                    return
                if length > self.max_bytes:
                    await self._reject(send, "request body exceeds the configured limit")
                    return
        await self.app(scope, receive, send)

    async def _reject(self, send: Any, message: str) -> None:
        body = json.dumps({"error": {"code": "payload_too_large", "message": message}}).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 413,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": body})
