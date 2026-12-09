from __future__ import annotations

import pytest

from voxmancer.jobs.state import (
    InvalidTransition,
    JobStatus,
    assert_transition,
    can_transition,
    is_active,
)


def test_happy_path_transitions() -> None:
    sequence = [
        JobStatus.QUEUED,
        JobStatus.PREPROCESSING,
        JobStatus.RUNNING,
        JobStatus.POSTPROCESSING,
        JobStatus.COMPLETED,
    ]
    for current, target in zip(sequence, sequence[1:], strict=False):
        assert can_transition(current, target)
        assert_transition(current, target)


def test_cancel_queued() -> None:
    assert can_transition(JobStatus.QUEUED, JobStatus.CANCELLING)
    assert can_transition(JobStatus.CANCELLING, JobStatus.CANCELLED)


def test_terminal_states_are_final() -> None:
    for terminal in (JobStatus.COMPLETED, JobStatus.FAILED, JobStatus.CANCELLED):
        assert not can_transition(terminal, JobStatus.RUNNING)
        assert not is_active(terminal)
        with pytest.raises(InvalidTransition):
            assert_transition(terminal, JobStatus.RUNNING)


def test_active_states() -> None:
    for status in (
        JobStatus.QUEUED,
        JobStatus.PREPROCESSING,
        JobStatus.RUNNING,
        JobStatus.POSTPROCESSING,
        JobStatus.CANCELLING,
    ):
        assert is_active(status)
