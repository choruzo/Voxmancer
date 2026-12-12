"""Live session registry and resource limits."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Awaitable, Callable
from contextlib import AbstractAsyncContextManager
from typing import Any, Protocol

from voxmancer.engines.registry import EngineRegistry
from voxmancer.live.protocol import LiveConfig
from voxmancer.live.session import (
    BlockingRunner,
    LiveSession,
    LiveSessionConfig,
)
from voxmancer.live.tickets import LiveTicketStore
from voxmancer.metrics import LIVE_BUFFER_SECONDS, LIVE_SESSIONS_ACTIVE
from voxmancer.settings import Settings


class EngineBudget(Protocol):
    def inference_slot(self, engine_id: str) -> AbstractAsyncContextManager[None]: ...


class LiveManagerError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class LiveSessionManager:
    def __init__(
        self,
        settings: Settings,
        registry: EngineRegistry,
        runner: BlockingRunner,
        budget: EngineBudget,
        tickets: LiveTicketStore,
        persister: Callable[[dict[str, Any]], Awaitable[str | None]] | None = None,
    ) -> None:
        self.settings = settings
        self.registry = registry
        self.runner = runner
        self.budget = budget
        self.tickets = tickets
        self.persister = persister
        self._sessions: dict[str, LiveSession] = {}
        self._lock = asyncio.Lock()
        self._gauge_task: asyncio.Task[None] | None = None
        self._pending_connections = 0

    @property
    def active_count(self) -> int:
        return len(self._sessions)

    @property
    def pending_connections(self) -> int:
        return self._pending_connections

    def get(self, session_id: str) -> LiveSession | None:
        return self._sessions.get(session_id)

    async def start(self) -> None:
        if self._gauge_task is None:
            self._gauge_task = asyncio.create_task(self._gauge_loop(), name="live-gauges")
        LIVE_SESSIONS_ACTIVE.set(self.active_count)

    async def stop(self) -> None:
        if self._gauge_task is not None:
            self._gauge_task.cancel()
            await asyncio.gather(self._gauge_task, return_exceptions=True)
            self._gauge_task = None
        await self.close_all()

    async def acquire_pending_connection(self) -> bool:
        """Bound sockets that have not completed hello/authentication yet."""
        async with self._lock:
            if self._pending_connections >= self.settings.live_max_pending_connections:
                return False
            self._pending_connections += 1
            return True

    async def release_pending_connection(self) -> None:
        async with self._lock:
            self._pending_connections = max(0, self._pending_connections - 1)

    async def create_session(self, principal_id: str, config: LiveConfig) -> LiveSession:
        async with self._lock:
            if len(self._sessions) >= self.settings.live_max_sessions:
                raise LiveManagerError(
                    "session_limit",
                    f"the server allows at most {self.settings.live_max_sessions} live sessions",
                )
            engine_id = config.engine or self.registry.default_id
            try:
                engine = self.registry.get(engine_id)
            except Exception as exc:  # noqa: BLE001 - normalized to a protocol code
                raise LiveManagerError(
                    "unsupported_config", f"unknown engine '{engine_id}'"
                ) from exc
            caps = engine.capabilities
            if config.model not in caps.models:
                raise LiveManagerError(
                    "unsupported_config",
                    f"model '{config.model}' is not served by engine '{engine_id}'",
                )
            if config.language is not None and config.language not in caps.languages:
                raise LiveManagerError(
                    "unsupported_config",
                    f"language '{config.language}' is not served by engine '{engine_id}'",
                )
            if (
                not self.settings.live_min_frame_ms
                <= config.frame_ms
                <= self.settings.live_max_frame_ms
            ):
                raise LiveManagerError(
                    "unsupported_config",
                    f"frame_ms must be {self.settings.live_min_frame_ms}-"
                    f"{self.settings.live_max_frame_ms}",
                )
            session_id = uuid.uuid4().hex
            session = LiveSession(
                session_id=session_id,
                config=LiveSessionConfig(
                    engine_id=engine_id,
                    model=config.model,
                    language=config.language,
                    partials=config.partials,
                    frame_ms=config.frame_ms,
                    principal_id=principal_id,
                    persist=config.persist,
                ),
                settings=self.settings,
                engine=engine,
                runner=self.runner,
                engine_slot=lambda: self.budget.inference_slot(engine_id),
                persist_hook=self.persister,
            )
            self._sessions[session_id] = session
            LIVE_SESSIONS_ACTIVE.set(len(self._sessions))
        try:
            await session.start()
        except Exception:
            self._sessions.pop(session_id, None)
            LIVE_SESSIONS_ACTIVE.set(len(self._sessions))
            raise
        return session

    async def remove(self, session_id: str) -> None:
        async with self._lock:
            self._sessions.pop(session_id, None)
            LIVE_SESSIONS_ACTIVE.set(len(self._sessions))

    async def close_all(self) -> None:
        sessions = list(self._sessions.values())
        for session in sessions:
            await session.disconnect()
        if sessions:
            await asyncio.gather(
                *(session.wait_finished(self.settings.shutdown_timeout_s) for session in sessions),
                return_exceptions=True,
            )
        async with self._lock:
            self._sessions.clear()
            LIVE_SESSIONS_ACTIVE.set(0)

    def summary(self) -> dict[str, Any]:
        sessions = [
            {
                "session_id": session.session_id,
                "state": session.state.value,
                "engine": session.config.engine_id,
                "model": session.config.model,
                "partials": session.config.partials,
            }
            for session in self._sessions.values()
        ]
        return {
            "active_sessions": len(sessions),
            "max_sessions": self.settings.live_max_sessions,
            "pending_connections": self._pending_connections,
            "max_pending_connections": self.settings.live_max_pending_connections,
            "sessions": sessions,
        }

    def buffer_seconds(self) -> float:
        return max((session.buffer_seconds for session in self._sessions.values()), default=0.0)

    async def _gauge_loop(self) -> None:
        try:
            while True:
                self.tickets.prune()
                LIVE_SESSIONS_ACTIVE.set(self.active_count)
                LIVE_BUFFER_SECONDS.set(self.buffer_seconds())
                await asyncio.sleep(2.0)
        except asyncio.CancelledError:
            raise


def make_ticket_store(settings: Settings) -> LiveTicketStore:
    return LiveTicketStore(
        ttl_s=settings.live_ticket_ttl_s,
        max_pending=settings.live_max_pending_tickets,
        max_per_principal=settings.live_max_tickets_per_principal,
        max_consumed=settings.live_max_consumed_tickets,
    )


__all__ = ["LiveManagerError", "LiveSessionManager", "make_ticket_store"]
