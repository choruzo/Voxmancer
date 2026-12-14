from __future__ import annotations

import os
import sys
import threading
import time
from pathlib import Path

import pytest

from voxmancer.proc import (
    ProcessCancelled,
    ProcessTimeout,
    active_pids,
    register_process,
    run_controlled,
    unregister_process,
)


def _wait_gone(pid: int, timeout_s: float = 5.0) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        time.sleep(0.05)
    return False


def test_run_controlled_escalates_to_sigkill_when_a_child_ignores_sigterm(
    tmp_path: Path,
) -> None:
    pid_file = tmp_path / "pid"
    cancel = threading.Event()
    script = (
        "import os, signal, sys, time\n"
        "signal.signal(signal.SIGTERM, signal.SIG_IGN)\n"
        "open(sys.argv[1], 'w').write(str(os.getpid()))\n"
        "time.sleep(60)\n"
    )

    def cancel_later() -> None:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if pid_file.exists() and pid_file.read_text():
                cancel.set()
                return
            time.sleep(0.02)

    worker = threading.Thread(target=cancel_later)
    worker.start()
    with pytest.raises(ProcessCancelled):
        run_controlled(
            [sys.executable, "-c", script, str(pid_file)],
            cancel_event=cancel,
            timeout_s=60,
            terminate_grace_s=0.2,
        )
    worker.join(5)
    pid = int(pid_file.read_text())
    assert _wait_gone(pid), "the SIGTERM-ignoring child was not killed"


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


def test_process_registry_tracks_active_pids() -> None:
    register_process(12345)
    register_process(67890)
    assert {12345, 67890} <= active_pids()
    unregister_process(12345)
    assert 12345 not in active_pids()
    assert 67890 in active_pids()
    unregister_process(67890)
    assert 67890 not in active_pids()


def test_registry_ignores_invalid_pids() -> None:
    register_process(-1)
    register_process(0)
    assert -1 not in active_pids()
    assert 0 not in active_pids()


def test_pidfd_denied_falls_back_and_reaps(monkeypatch: pytest.MonkeyPatch) -> None:
    """FR-32: hardened containers can deny pidfd_open."""

    def denied(pid: int) -> int:
        raise PermissionError

    monkeypatch.setattr(os, "pidfd_open", denied, raising=False)
    before = active_pids()
    assert run_controlled(["true"], cancel_event=None, timeout_s=5, register=True) == 0
    with pytest.raises(ProcessTimeout):
        run_controlled(["sleep", "30"], cancel_event=None, timeout_s=0.02, register=True)
    assert active_pids() == before


def test_cancel_before_start_never_spawns(tmp_path: Path) -> None:
    cancel = threading.Event()
    cancel.set()
    with pytest.raises(ProcessCancelled):
        run_controlled([str(tmp_path / "not-installed")], cancel_event=cancel, timeout_s=5)
