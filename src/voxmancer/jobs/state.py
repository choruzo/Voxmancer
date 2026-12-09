"""Explicit job state machine.

Every transition is checked before it is persisted. The API and the worker must
use ``assert_transition`` instead of assigning ``job.status`` directly.
"""

from __future__ import annotations

from enum import StrEnum


class JobStatus(StrEnum):
    QUEUED = "queued"
    PREPROCESSING = "preprocessing"
    RUNNING = "running"
    POSTPROCESSING = "postprocessing"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLING = "cancelling"
    CANCELLED = "cancelled"


ACTIVE_STATUSES = frozenset(
    {
        JobStatus.QUEUED,
        JobStatus.PREPROCESSING,
        JobStatus.RUNNING,
        JobStatus.POSTPROCESSING,
        JobStatus.CANCELLING,
    }
)

TERMINAL_STATUSES = frozenset({JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED})

ALLOWED: dict[JobStatus, frozenset[JobStatus]] = {
    JobStatus.QUEUED: frozenset({JobStatus.PREPROCESSING, JobStatus.CANCELLING, JobStatus.FAILED}),
    JobStatus.PREPROCESSING: frozenset({JobStatus.RUNNING, JobStatus.CANCELLING, JobStatus.FAILED}),
    JobStatus.RUNNING: frozenset(
        {JobStatus.POSTPROCESSING, JobStatus.CANCELLING, JobStatus.FAILED}
    ),
    JobStatus.POSTPROCESSING: frozenset(
        {JobStatus.COMPLETED, JobStatus.CANCELLING, JobStatus.FAILED}
    ),
    JobStatus.CANCELLING: frozenset({JobStatus.CANCELLED, JobStatus.FAILED}),
    JobStatus.COMPLETED: frozenset(),
    JobStatus.FAILED: frozenset(),
    JobStatus.CANCELLED: frozenset(),
}


class InvalidTransition(RuntimeError):
    def __init__(self, current: JobStatus, target: JobStatus) -> None:
        super().__init__(f"invalid job transition {current} -> {target}")
        self.current = current
        self.target = target


def can_transition(current: JobStatus, target: JobStatus) -> bool:
    return target in ALLOWED.get(current, frozenset())


def assert_transition(current: JobStatus, target: JobStatus) -> None:
    if not can_transition(current, target):
        raise InvalidTransition(current, target)


def is_active(status: JobStatus) -> bool:
    return status in ACTIVE_STATUSES
