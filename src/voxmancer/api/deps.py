"""FastAPI dependencies: sessions, engines, auth."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from voxmancer.analysis.manager import AnalysisManager
from voxmancer.api.errors import APIError
from voxmancer.api.playback import PlaybackTokenStore
from voxmancer.engines.registry import EngineRegistry
from voxmancer.jobs.manager import JobManager
from voxmancer.models_db import ApiKey
from voxmancer.security import SCOPES, scopes_satisfy, verify_key
from voxmancer.settings import Settings


@dataclass(frozen=True)
class Principal:
    id: str
    scopes: frozenset[str]


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.sessionmaker() as session:
        yield session


def get_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def get_registry(request: Request) -> EngineRegistry:
    return cast(EngineRegistry, request.app.state.registry)


def get_manager(request: Request) -> JobManager:
    return cast(JobManager, request.app.state.manager)


def get_analysis_manager(request: Request) -> AnalysisManager:
    return cast(AnalysisManager, request.app.state.analysis_manager)


def get_auth_limiter(request: Request) -> asyncio.Semaphore:
    return cast(asyncio.Semaphore, request.app.state.auth_semaphore)


def _extract_key(request: Request) -> str | None:
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()
    return request.headers.get("x-api-key")


async def _authenticate(request: Request, session: AsyncSession, settings: Settings) -> Principal:
    if not settings.auth_is_required:
        return Principal("local", frozenset(SCOPES))

    full_key = _extract_key(request)
    if not full_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="missing API key",
            headers={"WWW-Authenticate": "Bearer"},
        )

    prefix = full_key[:12]
    key = await session.scalar(select(ApiKey).where(ApiKey.prefix == prefix))
    valid = False
    if key is not None and key.revoked_at is None:
        limiter = get_auth_limiter(request)
        async with limiter:
            valid = await asyncio.to_thread(verify_key, full_key, key.key_hash)
    if key is None or key.revoked_at is not None or not valid:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="invalid or revoked API key",
            headers={"WWW-Authenticate": "Bearer"},
        )
    key.last_used_at = datetime.now(UTC)
    await session.commit()
    scopes = frozenset(part for part in key.scopes.split(",") if part)
    return Principal(key.id, scopes)


def require_scope(scope: str) -> Callable[..., Awaitable[Principal]]:
    async def dependency(
        request: Request,
        session: AsyncSession = Depends(get_session),
        settings: Settings = Depends(get_settings),
    ) -> Principal:
        principal = await _authenticate(request, session, settings)
        if not scopes_satisfy(principal.scopes, scope):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"scope '{scope}' required",
            )
        return principal

    return dependency


READ = require_scope("read")
WRITE = require_scope("write")
ADMIN = require_scope("admin")
# Prometheus only needs to scrape /metrics. A metrics key grants nothing else.
METRICS = require_scope("metrics")


async def authenticate_audio(
    request: Request,
    session: AsyncSession,
    settings: Settings,
    token: str | None,
) -> Principal:
    """Authorise audio playback with a header key or a scoped playback token.

    The normal API key model stays intact: a token only grants read access to
    the single job it was issued for, and only while it is unexpired. The
    header path keeps every existing behaviour, including 401/403 semantics.
    """
    if _extract_key(request):
        principal = await _authenticate(request, session, settings)
        if not scopes_satisfy(principal.scopes, "read"):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="scope 'read' required",
            )
        return principal

    job_id = request.path_params.get("job_id")
    if token is not None:
        store = getattr(request.app.state, "playback_tokens", None)
        if isinstance(job_id, str) and isinstance(store, PlaybackTokenStore):
            if store.resolve(token, job_id):
                return Principal("playback", frozenset({"read"}))
        raise APIError(
            401,
            "playback_token_invalid",
            "the playback token is invalid or expired",
        )

    principal = await _authenticate(request, session, settings)
    if not scopes_satisfy(principal.scopes, "read"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="scope 'read' required",
        )
    return principal
