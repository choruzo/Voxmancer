from __future__ import annotations

import pytest

from voxmancer.analysis.llm.client import (
    LlmClient,
    LlmConfig,
    LlmRemoteNotAllowed,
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
