"""Prometheus metrics for M2."""

from __future__ import annotations

from prometheus_client import Counter, Gauge, Histogram

JOBS_TOTAL = Counter(
    "voxmancer_jobs_total",
    "Jobs by final or intermediate status",
    ["status", "engine", "model"],
)
AUDIO_SECONDS_TOTAL = Counter(
    "voxmancer_audio_seconds_total",
    "Audio duration processed",
    ["engine", "model"],
)
JOB_DURATION = Histogram(
    "voxmancer_job_duration_seconds",
    "End-to-end job duration",
    ["engine", "model", "status"],
    buckets=(0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600, 1800, 3600),
)
INFERENCE_SECONDS = Histogram(
    "voxmancer_inference_seconds",
    "Engine inference time",
    ["engine", "model"],
    buckets=(0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60, 120, 300, 900, 3600),
)
RTF = Histogram(
    "voxmancer_rtf",
    "Real time factor (processing seconds / audio seconds)",
    ["engine", "model"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30),
)
QUEUE_WAIT = Histogram(
    "voxmancer_queue_wait_seconds",
    "Time a job waited in the queue",
    ["engine"],
    buckets=(0.01, 0.1, 0.5, 1, 5, 10, 30, 60, 300, 1800),
)
INFERENCE_ERRORS = Counter(
    "voxmancer_inference_errors_total",
    "Engine failures by code",
    ["engine", "code"],
)
ACTIVE_JOBS = Gauge("voxmancer_active_jobs", "Jobs currently being processed")
QUEUE_DEPTH = Gauge("voxmancer_queue_depth", "Jobs waiting in the queue")
