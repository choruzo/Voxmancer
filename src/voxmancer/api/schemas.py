"""Pydantic response models for the M2 API."""

from __future__ import annotations

from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field


class ResidentSettingsOut(BaseModel):
    idle_timeout_s: int
    default_idle_timeout_s: int
    overridden: bool
    loaded_workers: int
    max_workers: int
    editable: bool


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
    priority: int = 0
    source: str = "file"
    batch_id: str | None = None
    integrity: dict[str, Any] | None = None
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
    original: str | None = None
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


class SegmentEdit(BaseModel):
    index: int = Field(ge=0)
    text: str = Field(max_length=20_000)


class ResultEdit(BaseModel):
    segments: list[SegmentEdit] = Field(min_length=1, max_length=10_000)


class RetainedStats(BaseModel):
    """Figures computed from the jobs that are still retained."""

    total_jobs: int
    by_status: dict[str, int]
    audio_seconds: float
    average_rtf: float | None
    weighted_rtf: float | None
    inference_seconds: float
    completed_last_24h: int
    failed_last_24h: int


class HistoricalStats(BaseModel):
    """All-time counters persisted before retention can delete a job."""

    total_jobs: int
    completed_jobs: int
    failed_jobs: int
    cancelled_jobs: int
    audio_seconds: float
    inference_seconds: float
    average_rtf: float | None
    weighted_rtf: float | None
    completed_last_24h: int
    failed_last_24h: int
    since: datetime | None = None
    as_of: datetime | None = None


class StatsOut(BaseModel):
    total_jobs: int
    by_status: dict[str, int]
    audio_seconds: float
    average_rtf: float | None
    weighted_rtf: float | None = None
    inference_seconds: float = 0.0
    queue_depth: int
    completed_last_24h: int
    failed_last_24h: int
    retained: RetainedStats
    historical: HistoricalStats


class PlaybackTokenOut(BaseModel):
    token: str
    expires_at: datetime
    url: str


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


class LiveTicketOut(BaseModel):
    ticket: str
    expires_at: datetime
    protocol_version: int


class LiveLimitsOut(BaseModel):
    max_sessions: int
    max_session_s: float
    max_frame_ms: int
    max_frame_bytes: int
    buffer_s: float
    max_segment_queue: int
    max_pending_tickets: int
    max_tickets_per_principal: int
    max_consumed_tickets: int
    max_pending_connections: int
    send_timeout_s: float


class LiveConfigOut(BaseModel):
    protocol: str
    version: int
    sample_rate: int
    channels: int
    format: str
    frame_ms_min: int
    frame_ms_max: int
    partials_default: bool
    limits: LiveLimitsOut
    vad: dict[str, Any]
    engines: list[CapabilitiesOut]
