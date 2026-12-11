from __future__ import annotations

import sys
import time
from pathlib import Path
from threading import Event
from typing import Any

BENCH_DIR = Path(__file__).resolve().parents[2] / "tools" / "bench"
sys.path.insert(0, str(BENCH_DIR))

import procmon  # noqa: E402


def fake_proc(tmp_path: Path) -> Path:
    proc = tmp_path / "proc"
    proc.mkdir()
    (proc / "meminfo").write_text(
        "MemTotal:       1000 kB\nMemAvailable:    400 kB\n", encoding="utf-8"
    )
    # root 100 with child 200 and grandchild 300
    for pid, ppid, rss, hwm, pss in (
        (100, 1, 100, 150, 80),
        (200, 100, 50, 60, 40),
        (300, 200, 25, 30, 20),
    ):
        directory = proc / str(pid)
        directory.mkdir()
        (directory / "status").write_text(
            f"Name:\tfake\nVmRSS:\t{rss} kB\nVmHWM:\t{hwm} kB\n", encoding="utf-8"
        )
        (directory / "smaps_rollup").write_text(f"Pss:\t{pss} kB\n", encoding="utf-8")
        (directory / "stat").write_text(
            f"{pid} (fake) S {ppid} " + " ".join(["0"] * 9) + " 7 3 0 0\n",
            encoding="utf-8",
        )
        if pid == 100:
            task = directory / "task" / "100"
            task.mkdir(parents=True)
            (task / "children").write_text("200\n", encoding="utf-8")
        if pid == 200:
            task = directory / "task" / "200"
            task.mkdir(parents=True)
            (task / "children").write_text("300\n", encoding="utf-8")
        if pid == 300:
            task = directory / "task" / "300"
            task.mkdir(parents=True)
            (task / "children").write_text("", encoding="utf-8")
    return proc


def test_meminfo_and_status_parsing(tmp_path: Path, monkeypatch: Any) -> None:
    proc = fake_proc(tmp_path)
    monkeypatch.setattr(procmon, "PROC", proc)
    info = procmon.read_meminfo()
    assert info["MemTotal"] == 1000 * 1024
    assert info["MemAvailable"] == 400 * 1024
    assert procmon.read_rss_bytes(100) == 100 * 1024
    assert procmon.read_hwm_bytes(100) == 150 * 1024
    assert procmon.read_pss_bytes(200) == 40 * 1024
    assert procmon.read_cpu_jiffies(100) == (7, 3)


def test_process_tree_is_recursive(tmp_path: Path, monkeypatch: Any) -> None:
    proc = fake_proc(tmp_path)
    monkeypatch.setattr(procmon, "PROC", proc)
    assert procmon.process_tree(100) == [100, 200, 300]
    assert procmon.process_tree(300) == [300]


def test_snapshot_aggregates_tree(tmp_path: Path, monkeypatch: Any) -> None:
    proc = fake_proc(tmp_path)
    monkeypatch.setattr(procmon, "PROC", proc)
    snap = procmon.snapshot(100)
    assert snap["processes"] == 3
    assert snap["rss_bytes"] == (100 + 50 + 25) * 1024
    assert snap["pss_bytes"] == (80 + 40 + 20) * 1024
    assert snap["root_hwm_bytes"] == 150 * 1024
    assert snap["mem_available_bytes"] == 400 * 1024


def test_sampler_measures_own_tree() -> None:
    sampler = procmon.ProcessTreeSampler(interval_s=0.01)
    sampler.start()
    time.sleep(0.1)
    result = sampler.stop()
    assert result.method == "proc-tree-sampler"
    assert result.root_pid > 0
    assert result.samples >= 2
    assert result.peak_rss_bytes and result.peak_rss_bytes > 0
    assert result.root_peak_hwm_bytes and result.root_peak_hwm_bytes > 0
    assert result.min_mem_available_bytes and result.min_mem_available_bytes > 0
    assert result.peak_processes >= 1
    assert result.limitations


def test_memory_guard_trips_below_floor(monkeypatch: Any) -> None:
    monkeypatch.setattr(procmon, "mem_available_bytes", lambda: 10 * 1024 * 1024)
    cancel = Event()
    guard = procmon.MemoryGuard(floor_mib=100, interval_s=0.01, cancel_event=cancel)
    guard.start()
    time.sleep(0.05)
    state = guard.stop()
    assert state["tripped"] is True
    assert cancel.is_set()
    assert state["min_available_bytes"] == 10 * 1024 * 1024


def test_memory_guard_stays_quiet_above_floor(monkeypatch: Any) -> None:
    monkeypatch.setattr(procmon, "mem_available_bytes", lambda: 4096 * 1024 * 1024)
    cancel = Event()
    guard = procmon.MemoryGuard(floor_mib=1024, interval_s=0.01, cancel_event=cancel)
    guard.start()
    time.sleep(0.05)
    state = guard.stop()
    assert state["tripped"] is False
    assert not cancel.is_set()
    assert state["samples"] >= 1
