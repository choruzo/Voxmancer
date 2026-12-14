"""Installation-wide LLM destinations. Never put credentials in job configs."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlsplit
from uuid import uuid4

import httpx
from pydantic import BaseModel, Field, SecretStr

from voxmancer.analysis.llm.client import (
    LlmClient,
    LlmDisabled,
    LlmError,
    LlmRemoteNotAllowed,
    configured_client,
)
from voxmancer.settings import Settings, is_loopback

ProviderId = Literal["nan", "openai", "ollama", "lmstudio", "custom"]
PRESETS = {
    "nan": "https://api.nan.builders/v1",
    "openai": "https://api.openai.com/v1",
    "ollama": "http://127.0.0.1:11434/v1",
    "lmstudio": "http://127.0.0.1:1234/v1",
}


class ProviderDraft(BaseModel):
    provider: ProviderId
    base_url: str = Field(default="", max_length=512)
    model: str = Field(default="", max_length=200)
    api_key: SecretStr | None = None
    make_default: bool = False


class Providers:
    def __init__(self, settings: Settings, environment: LlmClient | None):
        self.settings = settings
        self.environment = environment
        self._nan_key = os.getenv(settings.llm_nan_api_key_env, "").strip()
        if (
            not self._nan_key.isascii()
            or not self._nan_key.isprintable()
            or len(self._nan_key) > 4096
        ):
            self._nan_key = ""
        self.path = settings.data_dir / "secrets" / "llm.json"
        self.entries: dict[str, dict[str, str]] = {}
        self.default = "environment"
        try:
            stored = json.loads(self.path.read_bytes())
        except FileNotFoundError:
            return
        self.entries = stored["entries"]
        self.default = stored["default"]
        if not environment and self.default == "environment" and self.entries:
            self.default = next(iter(self.entries))

    @property
    def nan_key_available(self) -> bool:
        return bool(self._nan_key)

    def _entry(self, draft: ProviderDraft) -> dict[str, str]:
        url = PRESETS.get(draft.provider, draft.base_url.strip().rstrip("/"))
        try:
            parts = urlsplit(url)
            host = parts.hostname or ""
            if (
                not host
                or parts.scheme not in {"https", "http"}
                or parts.username is not None
                or parts.query
                or parts.fragment
                or "\\" in url
                or not url.isascii()
                or any(ord(char) <= 32 for char in url)
                or parts.port == 0
                or httpx.URL(url).host != host
            ):
                raise ValueError
        except (ValueError, httpx.InvalidURL) as exc:
            raise LlmError("invalid provider base URL") from exc
        if not is_loopback(host) and parts.scheme != "https" and host != "host.docker.internal":
            raise LlmError("remote providers require HTTPS")
        prior = self.entries.get(draft.provider, {})
        key = draft.api_key.get_secret_value().strip() if draft.api_key else ""
        if not key and prior.get("url") == url:
            key = prior["key"]
        if not key and (
            draft.provider == "openai" or (draft.provider == "nan" and not self._nan_key)
        ):
            raise LlmError("an API key is required")
        if len(key) > 4096 or not key.isascii() or not key.isprintable():
            raise LlmError("invalid API key")
        return {"url": url, "model": draft.model.strip(), "key": key, "revision": uuid4().hex}

    def _client(self, provider: str, entry: dict[str, str]) -> LlmClient:
        key = entry["key"]
        if not key and provider == "nan" and entry["url"] == PRESETS["nan"]:
            key = self._nan_key
        return configured_client(self.settings, entry["url"], entry["model"], key or None)

    def resolve(self, provider: str) -> tuple[LlmClient, str]:
        if provider == "environment" and self.environment:
            client = self.environment
            config = client.config
            # Preserve the existing revision for direct connections.
            revision = hashlib.sha256(
                json.dumps([config.base_url, config.model, False]).encode()
            ).hexdigest()
        else:
            if provider not in self.entries:
                raise LlmDisabled("the selected provider is unavailable")
            entry = self.entries[provider]
            client = self._client(provider, entry)
            revision = entry["revision"]

        if client.config.proxy_url:
            # Bind consent to the same destination HTTPX uses, without hashing
            # proxy credentials into a revision exposed to API clients.
            proxy = httpx.URL(client.config.proxy_url)
            revision = hashlib.sha256(
                json.dumps([revision, proxy.scheme, proxy.host, proxy.port]).encode()
            ).hexdigest()
        return client, revision

    def info(self) -> dict[str, Any]:
        choices = []
        for name in (["environment"] if self.environment else []) + list(self.entries):
            client, revision = self.resolve(name)
            config = client.config
            remote = not is_loopback(config.host) or bool(config.proxy_url)
            choices.append(
                {
                    "id": name,
                    "host": config.host,
                    "model": config.model,
                    "remote": remote,
                    "revision": revision,
                    "enabled": (not remote or config.allow_remote)
                    and (name != "nan" or bool(config.api_key)),
                    "uses_environment_key": name == "nan"
                    and not self.entries[name]["key"]
                    and bool(config.api_key),
                    "base_url": config.base_url if name == "custom" else None,
                    "has_key": bool(config.api_key),
                }
            )
        return {
            "providers": choices,
            "default": self.default,
            "allow_remote": self.settings.llm_allow_remote,
        }

    def select(self, provider: str, revision: str | None, consent: bool) -> tuple[LlmClient, str]:
        client, current = self.resolve(provider)
        config = client.config
        if provider == "nan" and not config.api_key:
            raise LlmDisabled("the NaN key is unavailable")
        if revision is not None and revision != current:
            raise LlmDisabled("the provider changed; refresh and select it again")
        if not is_loopback(config.host) or config.proxy_url:
            if not config.allow_remote or not consent or revision != current:
                raise LlmRemoteNotAllowed(
                    "remote analysis requires authorization and consent for this destination"
                )
        return client, current

    def _write(self, entries: dict[str, dict[str, str]], default: str) -> None:
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as handle:
            temp = Path(handle.name)
            try:
                handle.write(json.dumps({"entries": entries, "default": default}).encode())
                handle.flush()
                os.fsync(handle.fileno())
                temp.replace(self.path)
            finally:
                temp.unlink(missing_ok=True)
        self.entries, self.default = entries, default

    def save(self, draft: ProviderDraft) -> None:
        entry = self._entry(draft)
        if not entry["model"]:
            raise LlmError("a model is required")
        default = (
            draft.provider
            if draft.make_default or (not self.environment and not self.entries)
            else self.default
        )
        self._write({**self.entries, draft.provider: entry}, default)

    def set_default(self, provider: str) -> None:
        self.resolve(provider)
        self._write(self.entries, provider)

    def remove(self, provider: ProviderId) -> None:
        entries = self.entries.copy()
        entries.pop(provider, None)
        default = self.default
        if default == provider:
            default = "environment" if self.environment else next(iter(entries), "environment")
        self._write(entries, default)

    async def discover(self, draft: ProviderDraft) -> list[str]:
        client = self._client(draft.provider, self._entry(draft))
        if client.config.proxy_url and not client.config.allow_remote:
            raise LlmRemoteNotAllowed("proxy connections require remote authorization")
        try:
            return await client.models()
        finally:
            await client.aclose()
