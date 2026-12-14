"""Subprocess helpers with cooperative cancellation.

Cancelling an asyncio task does not stop a thread or the child process it is
waiting on. Both audio extraction and engine adapters therefore drive
termination from a ``threading.Event`` and always reap the process group before
returning.
"""

from __future__ import annotations

import os
import select
import signal
import subprocess
import threading
import time
from collections.abc import Callable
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


def _wait_controlled(
    proc: subprocess.Popen[bytes], cancel_event: Event | None, timeout_s: float
) -> int:
    """Wake on child exit on Linux, checking cancellation at least every 50 ms."""
    deadline = time.monotonic() + timeout_s
    try:
        fd = os.pidfd_open(proc.pid)
    except (AttributeError, OSError):
        # Older kernels and some container profiles do not allow pidfd_open.
        fd = None
    try:
        if fd is not None:
            poller = select.poll()
            poller.register(fd, select.POLLIN)
        while proc.poll() is None:
            if cancel_event is not None and cancel_event.is_set():
                raise ProcessCancelled("process cancelled")
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise ProcessTimeout(f"process exceeded the {timeout_s:.0f} s timeout")
            interval = min(remaining, 0.05)
            if fd is not None:
                poller.poll(max(1, int(interval * 1000)))
            elif cancel_event is not None:
                cancel_event.wait(interval)
            else:
                time.sleep(interval)
        assert proc.returncode is not None
        return proc.returncode
    finally:
        if fd is not None:
            os.close(fd)


def run_controlled(
    command: list[str],
    *,
    cancel_event: Event | None,
    timeout_s: float,
    stdout: int | None = subprocess.DEVNULL,
    stderr: int | None = subprocess.DEVNULL,
    register: bool = False,
    terminate_grace_s: float = 2.0,
    env: dict[str, str] | None = None,
    on_child_start: Callable[[int], None] | None = None,
) -> int:
    """Run ``command`` in its own session, honouring cancellation and a deadline.

    Raises ``ProcessCancelled`` or ``ProcessTimeout`` after the child group has
    been terminated and reaped. Returns the exit code otherwise.

    ``register`` exposes the child PID through :func:`active_pids` while the
    process is alive (observability); it is always unregistered before return.
    """
    if cancel_event is not None and cancel_event.is_set():
        raise ProcessCancelled("process cancelled")
    proc = subprocess.Popen(
        command,
        stdin=subprocess.DEVNULL,
        stdout=stdout,
        stderr=stderr,
        start_new_session=True,
        env=env,
    )
    if register:
        register_process(proc.pid)
    try:
        if on_child_start is not None:
            try:
                on_child_start(proc.pid)
            except Exception:  # noqa: BLE001 - an observer must never abort inference
                pass
        return _wait_controlled(proc, cancel_event, timeout_s)
    finally:
        try:
            if proc.poll() is None:
                terminate_group(proc, terminate_grace_s)
                proc.wait()
        finally:
            if register:
                unregister_process(proc.pid)
