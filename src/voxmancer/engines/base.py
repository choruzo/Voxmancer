"""Engine protocol.

Every integration (CrispASR, vLLM, transformers, fake servers) implements this
protocol and declares its capabilities. Business code must not branch on a
concrete engine id outside the adapter layer.
"""

from __future__ import annotations

from typing import Protocol

from voxmancer.models import Capabilities, TranscriptionRequest, TranscriptionResult


class Transcriber(Protocol):
    id: str
    capabilities: Capabilities

    def transcribe(self, request: TranscriptionRequest) -> TranscriptionResult:
        """Transcribe one audio file synchronously.

        Raises an ``EngineError`` subclass on failure. Implementations must not
        write to persistence or logs of their own beyond the engine process.
        """
        ...
