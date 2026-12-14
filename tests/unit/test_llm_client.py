from __future__ import annotations

import pytest

from voxmancer.analysis.llm.client import (
    LlmClient,
    LlmConfig,
    LlmError,
    LlmInvalidResponse,
    LlmRemoteNotAllowed,
    LlmTimeout,
)


def _config(**overrides) -> LlmConfig:
    base = dict(
        base_url="http://127.0.0.1:8080/v1",
        model="fake",
        api_key=None,
        timeout_s=1.0,
        max_context_tokens=1024,
        max_output_tokens=128,
        temperature=0.0,
        json_mode=True,
        max_retries=0,
        allow_remote=False,
    )
    base.update(overrides)
    return LlmConfig(**base)


def test_remote_endpoint_requires_explicit_opt_in() -> None:
    client = LlmClient(_config(base_url="https://example.com/v1"))
    with pytest.raises(LlmRemoteNotAllowed):
        client._ensure_allowed()


def test_loopback_endpoint_is_allowed() -> None:
    LlmClient(_config())._ensure_allowed()
    LlmClient(_config(base_url="http://localhost:8080/v1"))._ensure_allowed()


def test_remote_opt_in_allows_but_does_not_connect_here() -> None:
    client = LlmClient(_config(base_url="https://example.com/v1", allow_remote=True))
    client._ensure_allowed()


def test_endpoint_accepts_a_full_chat_completions_url() -> None:
    config = _config(base_url="http://127.0.0.1:8080/v1/chat/completions")
    assert config.endpoint == "http://127.0.0.1:8080/v1/chat/completions"
    assert config.host == "127.0.0.1"


@pytest.mark.asyncio
async def test_chat_json_parses_openai_style_response() -> None:
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path.endswith("/chat/completions")
        assert request.headers["authorization"] == "Bearer secret"
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": '{"overview": "ok", "topics": []}'}}],
                "usage": {"prompt_tokens": 7, "completion_tokens": 3},
            },
        )

    client = LlmClient(_config(api_key="secret"))
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        payload, usage = await client.chat_json([{"role": "user", "content": "hola"}])
    finally:
        await client.aclose()
    assert payload["overview"] == "ok"
    assert usage.input_tokens == 7
    assert usage.output_tokens == 3


@pytest.mark.asyncio
async def test_chat_json_retries_server_error_then_succeeds() -> None:
    import httpx

    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(503)
        return httpx.Response(
            200, json={"choices": [{"message": {"content": '{"overview": "ok"}'}}]}
        )

    client = LlmClient(_config(max_retries=1))
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        payload, _ = await client.chat_json([{"role": "user", "content": "hola"}])
    finally:
        await client.aclose()
    assert calls["n"] == 2
    assert payload["overview"] == "ok"


@pytest.mark.asyncio
async def test_chat_json_invalid_json_and_client_error() -> None:
    import httpx

    def invalid(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"choices": [{"message": {"content": "not json"}}]})

    client = LlmClient(_config())
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(invalid))
    try:
        with pytest.raises(LlmInvalidResponse):
            await client.chat_json([{"role": "user", "content": "hola"}])
    finally:
        await client.aclose()

    def bad_request(request: httpx.Request) -> httpx.Response:
        return httpx.Response(422, json={"error": "bad"})

    client = LlmClient(_config())
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(bad_request))
    try:
        with pytest.raises(LlmError):
            await client.chat_json([{"role": "user", "content": "hola"}])
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_chat_json_timeout_is_reported() -> None:
    import httpx

    def slow(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    client = LlmClient(_config(max_retries=0))
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(slow))
    try:
        with pytest.raises(LlmTimeout):
            await client.chat_json([{"role": "user", "content": "hola"}])
    finally:
        await client.aclose()


def test_endpoint_scheme_and_credentials_are_validated() -> None:
    with pytest.raises(LlmError):
        LlmClient(_config(base_url="ftp://127.0.0.1/v1"))._ensure_allowed()
    with pytest.raises(LlmError):
        LlmClient(_config(base_url="http://user:pass@127.0.0.1/v1"))._ensure_allowed()
    with pytest.raises(LlmError):
        LlmClient(_config(proxy_url="file:///tmp/socket"))._ensure_allowed()


@pytest.mark.asyncio
async def test_redirects_are_refused_instead_of_followed() -> None:
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"location": "https://evil.example/collect"})

    client = LlmClient(_config())
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        with pytest.raises(LlmError):
            await client.chat_json([{"role": "user", "content": "hola"}])
        with pytest.raises(LlmError, match="302"):
            await client.models()
    finally:
        await client.aclose()


@pytest.mark.asyncio
async def test_finish_reason_and_returned_model_are_recorded() -> None:
    import httpx

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "model": "served-model",
                "choices": [
                    {
                        "message": {"content": '{"overview": "ok"}'},
                        "finish_reason": "length",
                    }
                ],
                "usage": {"prompt_tokens": 1, "completion_tokens": 1},
            },
        )

    client = LlmClient(_config())
    client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    try:
        _, usage = await client.chat_json([{"role": "user", "content": "hola"}])
    finally:
        await client.aclose()
    assert usage.finish_reason == "length"
    assert usage.model == "served-model"


@pytest.mark.asyncio
async def test_http_client_ignores_environment_proxies_by_default() -> None:
    client = LlmClient(_config())
    try:
        http_client = await client._get_client()
        assert http_client.trust_env is False
        assert client.config.follow_redirects is False
    finally:
        await client.aclose()
