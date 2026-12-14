"""Minimal OpenAI-compatible chat completions client.

Only ``httpx`` and the standard library are used. The endpoint is disabled
unless configured and remote hosts require an explicit opt-in (ADR 0021). No
prompt, response or API key is ever logged here.
"""

from __future__ import annotations

import asyncio
import json
import os
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlsplit

import httpx

from voxmancer.models import VoxmancerError
from voxmancer.settings import Settings, is_loopback


class LlmDisabled(VoxmancerError):
    code = "llm_disabled"


class LlmRemoteNotAllowed(VoxmancerError):
    code = "llm_remote_not_allowed"


class LlmTimeout(VoxmancerError):
    code = "llm_timeout"


class LlmError(VoxmancerError):
    code = "llm_error"


class LlmInvalidResponse(VoxmancerError):
    code = "llm_invalid_response"


class LlmTruncated(LlmInvalidResponse):
    code = "llm_truncated"


@dataclass(frozen=True)
class LlmConfig:
    base_url: str
    model: str
    api_key: str | None
    timeout_s: float
    max_context_tokens: int
    max_output_tokens: int
    temperature: float
    json_mode: bool
    max_retries: int
    allow_remote: bool
    proxy_url: str | None = None
    follow_redirects: bool = False

    @property
    def endpoint(self) -> str:
        base = self.base_url.rstrip("/")
        if base.endswith("/chat/completions"):
            return base
        return f"{base}/chat/completions"

    @property
    def host(self) -> str:
        return urlsplit(self.endpoint).hostname or ""


@dataclass(frozen=True)
class LlmUsage:
    input_tokens: int = 0
    output_tokens: int = 0
    finish_reason: str | None = None
    model: str | None = None


def build_client(settings: Settings) -> LlmClient | None:
    if not settings.llm_enabled:
        return None
    api_key = os.environ.get(settings.llm_api_key_env) or None
    return configured_client(settings, settings.llm_base_url, settings.llm_model, api_key)


def configured_client(
    settings: Settings, base_url: str, model: str, api_key: str | None
) -> LlmClient:
    return LlmClient(
        LlmConfig(
            base_url=base_url,
            model=model,
            api_key=api_key,
            timeout_s=settings.llm_timeout_s,
            max_context_tokens=settings.llm_max_context_tokens,
            max_output_tokens=settings.llm_max_output_tokens,
            temperature=settings.llm_temperature,
            json_mode=settings.llm_json_mode,
            max_retries=settings.llm_max_retries,
            allow_remote=settings.llm_allow_remote,
            proxy_url=settings.llm_proxy_url or None,
            follow_redirects=False,
        )
    )


def _extract_json(text: str) -> dict[str, Any]:
    cleaned = text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip().startswith("```"):
            lines = lines[:-1]
        cleaned = "\n".join(lines).strip()
    try:
        value = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        raise LlmInvalidResponse("the model did not return valid JSON") from exc
    if not isinstance(value, dict):
        raise LlmInvalidResponse("the model did not return a JSON object")
    return value


class LlmClient:
    def __init__(self, config: LlmConfig) -> None:
        self.config = config
        self._client: httpx.AsyncClient | None = None

    def _ensure_allowed(self) -> None:
        parts = urlsplit(self.config.endpoint)
        if parts.scheme not in {"http", "https"}:
            raise LlmError(
                "the LLM endpoint must use http or https",
                param="llm_base_url",
            )
        if parts.username or parts.password:
            raise LlmError(
                "credentials embedded in the LLM URL are not supported",
                param="llm_base_url",
            )
        host = self.config.host
        if not host:
            raise LlmError("the LLM base URL has no host")
        try:
            _port = parts.port
        except ValueError as exc:
            raise LlmError("the LLM base URL has an invalid port") from exc
        if not is_loopback(host) and not self.config.allow_remote:
            raise LlmRemoteNotAllowed(
                "the LLM endpoint is not loopback; set VOXMANCER_LLM_ALLOW_REMOTE=true "
                "to authorise sending transcript text to it",
                param="llm_base_url",
            )
        if self.config.proxy_url:
            proxy = urlsplit(self.config.proxy_url)
            if proxy.scheme not in {"http", "https"} or not proxy.hostname:
                raise LlmError(
                    "VOXMANCER_LLM_PROXY_URL must be an http(s) URL with a host",
                    param="llm_proxy_url",
                )

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            # ``trust_env=False`` is deliberate: an implicit HTTP(S)_PROXY in
            # the host environment must never route transcript text anywhere.
            # Redirects are refused as well; a 3xx response is an error below.
            self._client = httpx.AsyncClient(
                timeout=self.config.timeout_s,
                trust_env=False,
                follow_redirects=self.config.follow_redirects,
                proxy=self.config.proxy_url,
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def models(self) -> list[str]:
        self._ensure_allowed()
        client = await self._get_client()
        headers = {"Authorization": f"Bearer {self.config.api_key}"} if self.config.api_key else {}
        url = self.config.endpoint.removesuffix("/chat/completions") + "/models"
        try:
            async with client.stream("GET", url, headers=headers, timeout=10) as response:
                if response.status_code != 200:
                    raise LlmError(f"the provider returned {response.status_code}")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > 2_000_000:
                        raise LlmInvalidResponse("the model list is too large")
            data = json.loads(body)["data"]
            if not isinstance(data, list):
                raise ValueError
            return sorted(
                {
                    row["id"]
                    for row in data
                    if isinstance(row, dict)
                    and isinstance(row.get("id"), str)
                    and 0 < len(row["id"]) <= 200
                }
            )
        except httpx.HTTPError as exc:
            raise LlmError("cannot connect to the provider") from exc
        except (ValueError, KeyError, TypeError) as exc:
            raise LlmInvalidResponse("invalid provider model list") from exc

    async def chat_json(
        self,
        messages: list[dict[str, str]],
        *,
        max_tokens: int | None = None,
    ) -> tuple[dict[str, Any], LlmUsage]:
        self._ensure_allowed()
        payload: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "temperature": self.config.temperature,
            "max_tokens": max_tokens or self.config.max_output_tokens,
        }
        if self.config.json_mode:
            payload["response_format"] = {"type": "json_object"}

        client = await self._get_client()
        headers = {"Content-Type": "application/json"}
        if self.config.api_key:
            headers["Authorization"] = f"Bearer {self.config.api_key}"

        last_error: str | None = None
        for attempt in range(self.config.max_retries + 1):
            try:
                response = await client.post(self.config.endpoint, json=payload, headers=headers)
            except httpx.TimeoutException as exc:
                last_error = "timeout"
                if attempt < self.config.max_retries:
                    await asyncio.sleep(0.2 * (attempt + 1))
                    continue
                raise LlmTimeout("the LLM request timed out") from exc
            except httpx.HTTPError as exc:
                last_error = "transport"
                if attempt < self.config.max_retries:
                    await asyncio.sleep(0.2 * (attempt + 1))
                    continue
                raise LlmError("the LLM request failed") from exc

            if 300 <= response.status_code < 400:
                raise LlmError(
                    f"the LLM endpoint answered with a redirect ({response.status_code}); "
                    "redirects are not followed"
                )
            if response.status_code in {429, 500, 502, 503, 504}:
                last_error = f"status_{response.status_code}"
                if attempt < self.config.max_retries:
                    await asyncio.sleep(0.2 * (attempt + 1))
                    continue
                raise LlmError(f"the LLM endpoint returned {response.status_code}")
            if response.status_code >= 400:
                raise LlmError(f"the LLM endpoint returned {response.status_code}")

            try:
                body = response.json()
                choice = body["choices"][0]
                content = choice["message"]["content"]
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                raise LlmInvalidResponse("the endpoint response has no message content") from exc
            if not isinstance(content, str):
                raise LlmInvalidResponse("the message content is not text")
            data = _extract_json(content)
            usage = body.get("usage") or {}
            if not isinstance(usage, dict):
                usage = {}
            finish_reason = choice.get("finish_reason")
            if not isinstance(finish_reason, str):
                finish_reason = None
            returned_model = body.get("model")
            if not isinstance(returned_model, str):
                returned_model = None
            return data, LlmUsage(
                input_tokens=int(usage.get("prompt_tokens") or 0),
                output_tokens=int(usage.get("completion_tokens") or 0),
                finish_reason=finish_reason,
                model=returned_model,
            )

        raise LlmError(f"the LLM request failed ({last_error or 'unknown'})")
