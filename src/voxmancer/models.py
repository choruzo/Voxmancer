"""Internal data model shared by engines, exports and the CLI.

The model is intentionally small: it represents a transcription result, not an
API schema. API schemas will be built on top of it in M2.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

SCHEMA_VERSION = "1"


@dataclass(frozen=True)
class Word:
    text: str
    start: float
    end: float

    def to_dict(self) -> dict[str, Any]:
        return {"text": self.text, "start": round(self.start, 3), "end": round(self.end, 3)}


@dataclass
class Segment:
    index: int
    start: float
    end: float
    text: str
    words: list[Word] = field(default_factory=list)
    edited: str | None = None
    original: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "start": round(self.start, 3),
            "end": round(self.end, 3),
            "text": self.text,
            "words": [w.to_dict() for w in self.words],
        }


@dataclass(frozen=True)
class EngineInfo:
    id: str
    version: str
    model: str
    device: str

    def to_dict(self) -> dict[str, str]:
        return {
            "id": self.id,
            "version": self.version,
            "model": self.model,
            "device": self.device,
        }


@dataclass(frozen=True)
class WordTimestampsInfo:
    supported: bool
    resolution_ms: int | None
    source: str | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "supported": self.supported,
            "resolution_ms": self.resolution_ms,
            "source": self.source,
        }


@dataclass
class TranscriptionResult:
    text: str
    language_requested: str | None
    duration_s: float
    segments: list[Segment]
    engine: EngineInfo
    word_timestamps: WordTimestampsInfo
    language_detected: str | None = None
    warnings: list[dict[str, Any]] = field(default_factory=list)
    schema_version: str = SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "text": self.text,
            "language": {
                "requested": self.language_requested,
                "detected": self.language_detected,
            },
            "duration_s": round(self.duration_s, 3),
            "segments": [s.to_dict() for s in self.segments],
            "word_timestamps": self.word_timestamps.to_dict(),
            "engine": self.engine.to_dict(),
            "warnings": self.warnings,
        }


@dataclass(frozen=True)
class Capabilities:
    """What an engine can actually do.

    Declared explicitly and verified at startup; never inferred from the model
    name. ``resolution_ms`` is the real resolution the engine serves, not the
    model's theoretical one.
    """

    id: str
    models: tuple[str, ...]
    languages: tuple[str, ...]
    transcript_modes: tuple[str, ...]
    segment_timestamps: bool
    word_timestamps: bool
    word_resolution_ms: int | None
    native_streaming: bool
    max_concurrency: int
    device: str
    supports_sampling: bool = False


@dataclass(frozen=True)
class TranscriptionRequest:
    audio_path: Path
    model: str
    language: str | None = None
    transcript_mode: str = "verbatim"
    word_timestamps: bool = True
    beam_size: int | None = None
    # Internal hints only. Raw user inputs must always go through ffprobe.
    normalized_pcm: bool = False
    is_partial: bool = False


class VoxmancerError(Exception):
    """Base error with a stable code for the API layer."""

    code = "internal_error"

    def __init__(self, message: str, *, param: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.param = param

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.param is not None:
            payload["param"] = self.param
        return payload


class EngineError(VoxmancerError):
    code = "engine_error"


class EngineUnavailableError(EngineError):
    code = "engine_unavailable"


class EngineTimeoutError(EngineError):
    code = "engine_timeout"


class EngineCancelledError(EngineError):
    code = "engine_cancelled"


class UnsupportedLanguageError(EngineError):
    code = "unsupported_language"


class UnsupportedParameterError(EngineError):
    code = "unsupported_parameter"


class InvalidAudioError(VoxmancerError):
    code = "invalid_audio"


class ResultValidationError(VoxmancerError):
    code = "invalid_result"
