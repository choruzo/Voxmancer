"""Engine registry.

The API depends on this registry, never on a concrete engine module. Engines are
built from settings and expose declared capabilities.
"""

from __future__ import annotations

from typing import Protocol

from voxmancer.engines.base import Transcriber
from voxmancer.engines.crispasr import CrispAsrEngine
from voxmancer.engines.fake import FakeEngine
from voxmancer.engines.resident import CrispAsrServer
from voxmancer.models import Capabilities
from voxmancer.settings import Settings


class EngineNotFound(LookupError):
    pass


class EngineRegistry:
    def __init__(self, engines: dict[str, Transcriber]) -> None:
        if not engines:
            raise ValueError("at least one engine is required")
        self._engines = engines
        self.default_id = next(iter(engines))

    def get(self, engine_id: str | None = None) -> Transcriber:
        key = engine_id or self.default_id
        try:
            return self._engines[key]
        except KeyError as exc:
            raise EngineNotFound(f"unknown engine '{key}'") from exc

    def close(self) -> None:
        for engine in self._engines.values():
            close = getattr(engine, "close", None)
            if close is not None:
                close()

    @property
    def resident(self) -> CrispAsrServer | None:
        engine = self.get()
        return engine if isinstance(engine, CrispAsrServer) else None

    def capabilities(self) -> list[Capabilities]:
        return [engine.capabilities for engine in self._engines.values()]

    def ids(self) -> list[str]:
        return list(self._engines)


def build_registry(settings: Settings) -> EngineRegistry:
    engines: dict[str, Transcriber] = {}
    if settings.engine == "fake":
        if not settings.allow_fake_engine:
            raise ValueError(
                "the fake engine requires VOXMANCER_ALLOW_FAKE_ENGINE=true; "
                "it must never be selected implicitly in production"
            )
        engines["fake"] = FakeEngine(delay_s=settings.fake_delay_s, fail=settings.fake_fail)
    elif settings.engine == "crispasr-server":
        engines["crispasr-server"] = CrispAsrServer(settings)
    elif settings.engine == "crispasr-cli":
        if settings.crispasr_bin is None or settings.crispasr_model is None:
            raise ValueError(
                "crispasr-cli requires VOXMANCER_CRISPASR_BIN and VOXMANCER_CRISPASR_MODEL"
            )
        engine = CrispAsrEngine(
            binary=settings.crispasr_bin,
            model_path=settings.crispasr_model,
            binary_sha256=settings.crispasr_sha256,
            threads=settings.crispasr_threads,
            fast_partials=settings.crispasr_fast_partials,
            timeout_s=settings.inference_timeout_s,
            max_concurrency=settings.crispasr_max_concurrency,
        )
        engines[engine.id] = engine
    else:
        raise ValueError(f"unknown engine '{settings.engine}'")
    for registered in engines.values():
        if not getattr(registered, "supports_cancellation", False):
            raise ValueError(f"engine '{registered.id}' does not implement cancellation")
    return EngineRegistry(engines)


class SupportsHealth(Protocol):
    def health(self) -> dict[str, object]: ...
