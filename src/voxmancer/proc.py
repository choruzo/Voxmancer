"""Subprocess helpers with cooperative cancellation.

Cancelling an asyncio task does not stop a thread or the child process it is
waiting on. Both audio extraction and engine adapters therefore drive
termination from a ``threading.Event`` and always reap the process group before
returning.
"""

from __future__ import annotations

import os
import signal
import subprocess
import threading
import time
from threading import Event

_registry_lock = threading.Lock()
_active_pids: set[int] = set()


def register_process(pid: int) -> None:
    """Mark an inference child PID as active so observability can read its RSS."""
    if pid <= 0:
        return
    with _registry_lock:
        _active_pids.add(pid)


def unregister_process(pid: int) -> None:
    with _registry_lock:
        _active_pids.discard(pid)


def active_pids() -> frozenset[int]:
    """Snapshot of the PIDs currently registered as inference children."""
    with _registry_lock:
        return frozenset(_active_pids)


class ProcessCancelled(Exception):
    """The caller asked to stop the child process."""


class ProcessTimeout(Exception):
    """The child process exceeded its deadline."""


def terminate_group(proc: subprocess.Popen[bytes], grace_s: float = 2.0) -> None:
    """Terminate a process group, escalating to SIGKILL and always reaping."""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    except OSError:
        proc.terminate()
    try:
        proc.wait(timeout=grace_s)
        return
    except subprocess.TimeoutExpired:
        pass
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    except OSError:
        proc.kill()
    proc.wait()


def run_controlled(
    command: list[str],
    *,
    cancel_event: Event | None,
    timeout_s: float,
    stdout: int | None = subprocess.DEVNULL,
    stderr: int | None = subprocess.DEVNULL,
    register: bool = False,
    terminate_grace_s: float = 2.0,
) -> int:
    """Run ``command`` in its own session, honouring cancellation and a deadline.

    Raises ``ProcessCancelled`` or ``ProcessTimeout`` after the child group has
    been terminated and reaped. Returns the exit code otherwise.

    ``register`` exposes the child PID through :func:`active_pids` while the
    process is alive (observability); it is always unregistered before return.
    """
    proc = subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=stdout,
        stderr=stderr,
        start_new_session=True,
    )
    if register:
        register_process(proc.pid)
    deadline = time.monotonic() + timeout_s
    try:
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                terminate_group(proc, terminate_grace_s)
                raise ProcessCancelled("process cancelled")
            if time.monotonic() >= deadline:
                terminate_group(proc, terminate_grace_s)
                raise ProcessTimeout(f"process exceeded the {timeout_s:.0f} s timeout")
            time.sleep(0.05)
        assert proc.returncode is not None
        return proc.returncode
    finally:
        try:
            if proc.poll() is None:
                terminate_group(proc, terminate_grace_s)
        finally:
            if register:
                unregister_process(proc.pid)
