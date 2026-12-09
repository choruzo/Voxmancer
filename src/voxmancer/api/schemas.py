"""Pydantic response models for the M2 API."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class CapabilitiesOut(BaseModel):
    id: str
    models: list[str]
    languages: list[str]
    transcript_modes: list[str]
    segment_timestamps: bool
    word_timestamps: bool
    word_resolution_ms: int | None
    native_streaming: bool
    max_concurrency: int
    device: str


class JobOut(BaseModel):
    id: str
    status: str
    engine: str
    model: str
    language: str | None
    transcript_mode: str
    word_timestamps: bool
    progress: int
    engine_version: str | None = None
    device: str | None = None
    language_detected: str | None = None
    word_resolution_ms: int | None = None
    error_code: str | None
    error_message: str | None
    audio_duration_s: float | None
    rtf: float | None
    result_expired: bool
    created_at: datetime
    queued_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class JobList(BaseModel):
    items: list[JobOut]
    total: int


class JobCreated(BaseModel):
    id: str
    status: str


class WordOut(BaseModel):
    text: str
    start: float
    end: float


class SegmentOut(BaseModel):
    index: int
    start: float
    end: float
    text: str
    edited: str | None = None
    words: list[WordOut] = Field(default_factory=list)


class ResultOut(BaseModel):
    schema_version: str = "1"
    job_id: str
    text: str
    language: str | None
    language_detected: str | None = None
    duration_s: float
    segments: list[SegmentOut]
    word_timestamps: dict[str, Any]
    engine: dict[str, Any]
    warnings: list[dict[str, Any]] = Field(default_factory=list)


class KeyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    scopes: list[str] = Field(default_factory=lambda: ["read", "write"])


class KeyCreated(BaseModel):
    id: str
    name: str
    key: str
    scopes: list[str]
    created_at: datetime


class KeyOut(BaseModel):
    id: str
    name: str
    scopes: list[str]
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


class ErrorBody(BaseModel):
    code: str
    message: str
    param: str | None = None


class ErrorResponse(BaseModel):
    error: ErrorBody
