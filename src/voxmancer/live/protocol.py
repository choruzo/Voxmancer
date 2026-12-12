"""Versioned JSON control plane for live transcription.

The binary audio format lives in :mod:`voxmancer.live.pcm`. This module only
defines the client/server control messages and stable error codes.
"""

from __future__ import annotations

import json
from typing import Any, Literal, TypeAlias

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

PROTOCOL_NAME = "voxmancer.live"
PROTOCOL_VERSION = 1

# WebSocket close codes used by the live endpoint.
CLOSE_PROTOCOL = 4400
CLOSE_AUTH = 4401
CLOSE_ORIGIN = 4403
CLOSE_HELLO_TIMEOUT = 4408
CLOSE_SESSION_LIMIT = 4429
CLOSE_INTERNAL = 1011


class ProtocolError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class LiveConfig(BaseModel):
    model_config = ConfigDict(extra="forbid")

    engine: str | None = None
    model: str = Field(min_length=1, max_length=200)
    language: str | None = Field(default=None, max_length=32)
    partials: bool = False
    frame_ms: int = Field(default=100, ge=20, le=200)
    # Explicit opt-in: without it nothing about the session is stored (ADR 0024).
    persist: bool = False

    @field_validator("frame_ms")
    @classmethod
    def _frame_multiple(cls, value: int) -> int:
        if value % 20:
            raise ValueError("frame_ms must be a multiple of 20")
        return value


class HelloMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: Literal["hello"]
    protocol: str
    version: int
    ticket: str = Field(min_length=16, max_length=512)
    config: LiveConfig
    reconnect: bool = False


class PauseMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["pause"]


class ResumeMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["resume"]


class StopMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["stop"]


class PingMessage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    type: Literal["ping"]
    id: int = Field(ge=0, le=2**31 - 1)


ControlMessage: TypeAlias = PauseMessage | ResumeMessage | StopMessage | PingMessage
ClientMessage: TypeAlias = HelloMessage | ControlMessage


def parse_client_message(text: str) -> ClientMessage:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ProtocolError("bad_message", "message is not valid JSON") from exc
    if not isinstance(payload, dict):
        raise ProtocolError("bad_message", "message must be a JSON object")
    kind = payload.get("type")
    model: type[BaseModel]
    if kind == "hello":
        model = HelloMessage
    elif kind == "pause":
        model = PauseMessage
    elif kind == "resume":
        model = ResumeMessage
    elif kind == "stop":
        model = StopMessage
    elif kind == "ping":
        model = PingMessage
    else:
        raise ProtocolError("bad_message", f"unknown message type '{kind}'")
    try:
        parsed = model.model_validate(payload)
    except ValidationError as exc:
        raise ProtocolError("bad_message", _validation_message(exc)) from exc
    return parsed


def _validation_message(exc: ValidationError) -> str:
    errors = exc.errors()
    if not errors:
        return "invalid message"
    first = errors[0]
    location = ".".join(str(part) for part in first["loc"])
    message = first["msg"]
    return f"{location}: {message}" if location else message


def validate_hello(hello: HelloMessage) -> None:
    if hello.protocol != PROTOCOL_NAME:
        raise ProtocolError(
            "protocol_version",
            f"expected protocol '{PROTOCOL_NAME}', got '{hello.protocol}'",
        )
    if hello.version != PROTOCOL_VERSION:
        raise ProtocolError(
            "protocol_version",
            f"unsupported live protocol version {hello.version}; expected {PROTOCOL_VERSION}",
        )


def error_event(code: str, message: str, *, fatal: bool = False) -> dict[str, Any]:
    return {"type": "error", "code": code, "message": message, "fatal": fatal}


def warning_event(code: str, message: str, **details: Any) -> dict[str, Any]:
    event: dict[str, Any] = {"type": "warning", "code": code, "message": message}
    if details:
        event["details"] = details
    return event


def encode_event(event: dict[str, Any]) -> str:
    return json.dumps(event, ensure_ascii=False, separators=(",", ":"))


__all__ = [
    "CLOSE_AUTH",
    "CLOSE_HELLO_TIMEOUT",
    "CLOSE_INTERNAL",
    "CLOSE_ORIGIN",
    "CLOSE_PROTOCOL",
    "CLOSE_SESSION_LIMIT",
    "ClientMessage",
    "ControlMessage",
    "HelloMessage",
    "LiveConfig",
    "PauseMessage",
    "PingMessage",
    "PROTOCOL_NAME",
    "PROTOCOL_VERSION",
    "ProtocolError",
    "ResumeMessage",
    "StopMessage",
    "encode_event",
    "error_event",
    "parse_client_message",
    "validate_hello",
    "warning_event",
]
