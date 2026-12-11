from __future__ import annotations

from voxmancer.live.auth import expected_origin, origin_allowed, parse_origin
from voxmancer.settings import Settings


def settings(**overrides: object) -> Settings:
    return Settings(engine="fake", allow_fake_engine=True, **overrides)


def test_origin_keeps_scheme_and_port() -> None:
    assert parse_origin("https://Example.test:8443") is not None
    parsed = parse_origin("https://Example.test:8443")
    assert parsed is not None
    assert parsed.normalized == "https://example.test:8443"


def test_origin_rejects_paths_and_unknown_schemes() -> None:
    assert parse_origin("https://example.test/path") is None
    assert parse_origin("file://example.test") is None
    assert parse_origin("https://user@example.test") is None


def test_same_origin_requires_matching_scheme_and_port() -> None:
    settings_value = settings()
    expected = expected_origin(
        scheme="ws", host="example.test:8080", client_host="127.0.0.1", settings=settings_value
    )
    assert expected is not None
    assert origin_allowed("http://example.test:8080", expected, settings_value)
    assert not origin_allowed("https://example.test:8080", expected, settings_value)
    assert not origin_allowed("http://example.test:9999", expected, settings_value)


def test_explicit_allow_list_uses_full_origin() -> None:
    settings_value = settings(live_allowed_origins="https://app.example.test:8443")
    expected = expected_origin(
        scheme="wss", host="app.example.test:8443", client_host="127.0.0.1", settings=settings_value
    )
    assert expected is not None
    assert origin_allowed("https://app.example.test:8443", expected, settings_value)
    assert not origin_allowed("http://app.example.test:8443", expected, settings_value)


def test_forwarded_headers_only_from_trusted_proxies() -> None:
    trusted = settings(trusted_proxies="127.0.0.1/32")
    expected = expected_origin(
        scheme="ws",
        host="internal:8080",
        client_host="127.0.0.1",
        settings=trusted,
        forwarded_proto="https",
        forwarded_host="live.example.test",
    )
    assert expected is not None
    assert expected.normalized == "https://live.example.test:443"
    assert origin_allowed("https://live.example.test", expected, trusted)

    untrusted = settings()
    expected = expected_origin(
        scheme="ws",
        host="internal:8080",
        client_host="10.0.0.5",
        settings=untrusted,
        forwarded_proto="https",
        forwarded_host="live.example.test",
    )
    assert expected is not None
    assert expected.normalized == "http://internal:8080"
    assert not origin_allowed("https://live.example.test", expected, untrusted)


def test_missing_origin_is_allowed_for_native_clients() -> None:
    assert origin_allowed(None, None, settings())
