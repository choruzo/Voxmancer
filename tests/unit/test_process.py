from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

from voxmancer.proc import ProcessCancelled, ProcessTimeout, run_controlled


def _wait_gone(pid: int, timeout_s: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def test_run_controlled_returns_exit_code() -> None:
    assert run_controlled(["true"], cancel_event=None, timeout_s=5) == 0
    assert run_controlled(["false"], cancel_event=None, timeout_s=5) == 1


def test_run_controlled_cancels_the_whole_process_group(tmp_path: Path) -> None:
    pid_file = tmp_path / "pid"
    cancel = threading.Event()

    def cancel_later() -> None:
        time.sleep(0.2)
        cancel.set()

    threading.Thread(target=cancel_later, daemon=True).start()
    started = time.monotonic()
    with pytest.raises(ProcessCancelled):
        run_controlled(
            ["sh", "-c", f"echo $$ > {pid_file}; sleep 30"],
            cancel_event=cancel,
            timeout_s=30,
        )
    assert time.monotonic() - started < 5
    pid = int(pid_file.read_text().strip())
    assert _wait_gone(pid), "the child process survived cancellation"


def test_run_controlled_enforces_the_deadline() -> None:
    started = time.monotonic()
    with pytest.raises(ProcessTimeout):
        run_controlled(["sleep", "30"], cancel_event=None, timeout_s=0.1)
    assert time.monotonic() - started < 5


def test_run_controlled_honours_an_already_set_cancel() -> None:
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(ProcessCancelled):
        run_controlled(["sleep", "30"], cancel_event=cancel, timeout_s=30)
