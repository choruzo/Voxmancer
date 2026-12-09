"""Engine protocol.

Every integration (CrispASR, vLLM, transformers, fake servers) implements this
protocol and declares its capabilities. Business code must not branch on a
concrete engine id outside the adapter layer.
"""

from __future__ import annotations

from threading import Event
from typing import Protocol

from voxmancer.models import Capabilities, TranscriptionRequest, TranscriptionResult


class Transcriber(Protocol):
    id: str
    capabilities: Capabilities
    supports_cancellation: bool

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        """Transcribe one audio file synchronously.

        Raises an ``EngineError`` subclass on failure. Implementations must not
        write to persistence or logs of their own beyond the engine process.
        """
        ...

    def transcribe_controlled(
        self,
        request: TranscriptionRequest,
        *,
        cancel_event: Event,
        timeout_s: float | None,
    ) -> TranscriptionResult:
        """Run inference with cooperative cancellation and a hard deadline.

        The call must not return while the engine is still consuming resources.
        On cancellation or timeout the implementation must stop/kill its child
        process, reap it, and raise ``EngineCancelledError`` or
        ``EngineTimeoutError``. This is the only path the scheduler uses.
        """
        ...
