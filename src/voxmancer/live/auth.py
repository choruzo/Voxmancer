"""Origin validation for the live WebSocket.

An Origin is a full ``scheme://host[:port]`` tuple. Comparing only the host is
not enough: ``http://example`` and ``https://example`` (or another port) are
different origins. When Voxmancer runs behind a reverse proxy, forwarded headers
are trusted only when the peer is in ``VOXMANCER_TRUSTED_PROXIES``.
"""

from __future__ import annotations

import ipaddress
from dataclasses import dataclass
from urllib.parse import urlsplit

from voxmancer.settings import Settings

_DEFAULT_PORTS = {"http": 80, "https": 443}


@dataclass(frozen=True)
class Origin:
    scheme: str
    host: str
    port: int

    @property
    def normalized(self) -> str:
        return f"{self.scheme}://{_format_host(self.host)}:{self.port}"


def parse_origin(value: str) -> Origin | None:
    try:
        parsed = urlsplit(value.strip())
    except ValueError:
        return None
    scheme = parsed.scheme.lower()
    if scheme not in _DEFAULT_PORTS:
        return None
    if not parsed.hostname:
        return None
    # An Origin header is only a scheme/host/port; paths, queries and
    # userinfo are never valid here.
    if parsed.path not in ("", "/") or parsed.query or parsed.fragment or parsed.username:
        return None
    try:
        port = parsed.port or _DEFAULT_PORTS[scheme]
    except ValueError:
        return None
    return Origin(scheme=scheme, host=parsed.hostname.lower(), port=port)


def expected_origin(
    *,
    scheme: str,
    host: str | None,
    client_host: str | None,
    settings: Settings,
    forwarded_proto: str | None = None,
    forwarded_host: str | None = None,
) -> Origin | None:
    """Resolve the origin this connection actually reached.

    Direct connections use the WebSocket scheme and the Host header. If the
    peer is a configured trusted proxy, the first ``X-Forwarded-Proto`` and
    ``X-Forwarded-Host`` values are used instead. Headers from any other peer
    are ignored.
    """
    use_forwarded = _is_trusted_proxy(client_host, settings)
    effective_scheme = scheme.lower()
    effective_host = host
    if use_forwarded:
        if forwarded_proto:
            candidate = forwarded_proto.split(",")[0].strip().lower()
            if candidate in ("http", "https", "ws", "wss"):
                effective_scheme = "https" if candidate in ("https", "wss") else "http"
        if forwarded_host:
            candidate = forwarded_host.split(",")[0].strip()
            if candidate:
                effective_host = candidate
    if effective_scheme in ("ws", "wss"):
        effective_scheme = "https" if effective_scheme == "wss" else "http"
    if effective_scheme not in _DEFAULT_PORTS or not effective_host:
        return None
    try:
        parsed = urlsplit(f"//{effective_host}")
        hostname = parsed.hostname
        if not hostname:
            return None
        port = parsed.port or _DEFAULT_PORTS[effective_scheme]
    except ValueError:
        return None
    return Origin(scheme=effective_scheme, host=hostname.lower(), port=port)


def origin_allowed(
    origin: str | None,
    expected: Origin | None,
    settings: Settings,
) -> bool:
    """Accept an explicit allow-list, the exact same origin, or no Origin.

    ``None`` means the client did not send an Origin header (native tools). A
    browser always sends one, including ``null`` for sandboxed documents; the
    latter is only accepted if it is in the explicit list.
    """
    if origin is None:
        return True
    if origin == "null":
        return "null" in settings.live_allowed_origin_list
    parsed = parse_origin(origin)
    if parsed is None:
        return False
    allowed = {value.lower() for value in settings.live_allowed_origin_list}
    if allowed:
        return parsed.normalized in {_normalize_allowed(value) for value in allowed}
    if expected is None:
        return False
    return parsed.normalized == expected.normalized


def _normalize_allowed(value: str) -> str:
    parsed = parse_origin(value)
    return parsed.normalized if parsed is not None else value.lower()


def _is_trusted_proxy(client_host: str | None, settings: Settings) -> bool:
    if not client_host:
        return False
    try:
        address = ipaddress.ip_address(client_host)
    except ValueError:
        return False
    for entry in settings.trusted_proxy_list:
        try:
            if address in ipaddress.ip_network(entry, strict=False):
                return True
        except ValueError:
            continue
    return False


def _format_host(host: str) -> str:
    return f"[{host}]" if ":" in host else host


__all__ = ["Origin", "expected_origin", "origin_allowed", "parse_origin"]
