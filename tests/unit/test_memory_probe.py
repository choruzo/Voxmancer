from __future__ import annotations

import asyncio
import json
from pathlib import Path

from voxmancer.memory_probe import MemoryProbe, capture, start_tracemalloc_if_requested


def _fake_proc(root: Path, *, db: Path | None = None) -> Path:
    proc = root / "proc"
    self_dir = proc / "self"
    (self_dir / "fd").mkdir(parents=True)
    (self_dir / "task" / "123").mkdir(parents=True)
    (self_dir / "task" / "124").mkdir(parents=True)
    (self_dir / "status").write_text(
        "Name:\tvoxmancer\nVmRSS:\t 2048 kB\nVmData:\t 1024 kB\nThreads:\t2\n",
        encoding="utf-8",
    )
    (self_dir / "smaps_rollup").write_text(
        "Rss: 2048 kB\nPss: 1536 kB\nPrivate_Dirty: 1024 kB\nAnonymous: 1024 kB\n",
        encoding="utf-8",
    )
    (self_dir / "task" / "123" / "comm").write_text("voxmancer\n", encoding="utf-8")
    (self_dir / "task" / "124" / "comm").write_text("aiosqlite\n", encoding="utf-8")
    (self_dir / "fd" / "1").symlink_to("/dev/null")
    if db is not None:
        (self_dir / "fd" / "2").symlink_to(db)
        (self_dir / "fd" / "3").symlink_to(f"{db}-wal")
    return proc


def test_capture_reads_proc_without_fabricating(tmp_path: Path) -> None:
    proc = _fake_proc(tmp_path)

    async def run():
        return capture(
            proc_root=proc,
            data_dir=tmp_path,
            include_tracemalloc=False,
            include_gc=False,
        )

    sample = asyncio.run(run())
    payload = sample.as_dict()
    assert payload["rss_bytes"] == 2048 * 1024
    assert payload["pss_bytes"] == 1536 * 1024
    assert payload["private_dirty_bytes"] == 1024 * 1024
    assert payload["threads"] == 2
    assert payload["aiosqlite_threads"] == 1
    assert payload["asyncio_tasks"] == 1


def test_capture_counts_sqlite_fds(tmp_path: Path) -> None:
    db = tmp_path / "voxmancer.db"
    db.write_bytes(b"")
    proc = _fake_proc(tmp_path, db=db)

    async def run() -> None:
        return capture(
            proc_root=proc, data_dir=tmp_path, include_tracemalloc=False, include_gc=False
        )

    sample = asyncio.run(run())
    assert sample.sqlite_fds == 2


def test_capture_reports_none_when_proc_missing(tmp_path: Path) -> None:
    async def run() -> None:
        return capture(
            proc_root=tmp_path / "absent",
            data_dir=None,
            include_tracemalloc=False,
            include_gc=False,
        )

    sample = asyncio.run(run())
    assert sample.rss_bytes is None
    assert sample.pss_bytes is None
    assert sample.fds is None


def test_probe_writes_jsonl_and_stops(tmp_path: Path) -> None:
    path = tmp_path / "probe.jsonl"

    async def run() -> int:
        start_tracemalloc_if_requested(path)
        probe = MemoryProbe(path, interval_s=0.01, data_dir=tmp_path)
        probe.start()
        await asyncio.sleep(0.05)
        await probe.stop()
        return probe.samples

    samples = asyncio.run(run())
    assert samples >= 1
    lines = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(lines) >= 1
    assert "rss_bytes" in lines[0]
    assert "asyncio_tasks" in lines[0]
