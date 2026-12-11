"""Origin validation for the live WebSocket."""

from __future__ import annotations

from urllib.parse import urlsplit

from voxmancer.settings import Settings


def origin_allowed(origin: str | None, host: str | None, settings: Settings) -> bool:
    """Accept an explicit allow-list, same-origin, or non-browser clients.

    ``None`` means the client did not send an Origin header (native tools). A
    browser always sends one, including ``null`` for sandboxed documents; the
    latter is only accepted if it is in the explicit list.
    """
    if origin is None:
        return True
    if origin == "null":
        return "null" in settings.live_allowed_origin_list
    parsed = urlsplit(origin)
    if not parsed.scheme or not parsed.netloc:
        return False
    normalized = f"{parsed.scheme}://{parsed.netloc}".lower()
    allowed = {value.lower() for value in settings.live_allowed_origin_list}
    if allowed:
        return normalized in allowed
    if host is None:
        return False
    return parsed.netloc.lower() == host.lower()


__all__ = ["origin_allowed"]
