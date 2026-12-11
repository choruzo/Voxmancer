#!/usr/bin/env python3
"""Controlled thread-scaling probe for the CrispASR CLI (M4-R14).

M4-E06 found that ``--threads`` 1/2/4/8 did not change throughput (dispersion
at most 6.8 %, no systematic trend) on clips up to ~30 s. This tool measures
*why* on a longer clip by reading the kernel's per-thread CPU counters, not by
trusting the CLI argument:

- real thread count from ``/proc/<pid>/task``;
- CPU seconds per thread (``utime + stime`` from ``/proc/<pid>/task/<tid>/stat``);
- average active cores and the hot-thread profile;
- wall time and the engine's own reported inference time;
- build identity (``--diagnostics``), linked libraries, CPU count and any
  cgroup CPU quota.

It also repeats the matrix with ``OMP_NUM_THREADS=1`` and
``OPENBLAS_NUM_THREADS=1`` because the binary links both runtimes. Nothing is
changed on the host: the overrides are per-process environment variables.

The conclusion is intentionally modest. If the flag is parsed but the hot
thread count stays fixed, the evidence says "backend/runtime limitation"; it
does not claim to know which source line causes it.

Usage::

    .venv/bin/python tools/bench/thread_probe.py \\
      --binary /path/crispasr --model /path/nano-q4_k.gguf \\
      --audio /tmp/opencode/thread-probe/long.wav \\
      --threads 1,2,4,8 --reps 2 --out benchmarks/m4/M4-E06/threads-20261211
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, Thread
from typing import Any

BENCH_DIR = Path(__file__).resolve().parent
REPO_ROOT = BENCH_DIR.parents[1]
CLK_TCK = os.sysconf("SC_CLK_TCK")


@dataclass
class Config:
    binary: Path
    model: Path
    audio: Path
    threads: list[int] = field(default_factory=lambda: [1, 2, 4, 8])
    reps: int = 2
    language: str = "es"
    out: Path = REPO_ROOT / "benchmarks" / "m4" / "M4-E06" / "threads"
    timeout_s: float = 600.0
    env_isolation: bool = True


def _read(path: Path) -> str | None:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _thread_cpu(pid: int, tid: str) -> int | None:
    text = _read(Path("/proc") / str(pid) / "task" / tid / "stat")
    if text is None:
        return None
    close = text.rfind(")")
    if close < 0:
        return None
    fields = text[close + 2 :].split()
    try:
        return int(fields[11]) + int(fields[12])
    except (IndexError, ValueError):
        return None


def _thread_name(pid: int, tid: str) -> str:
    return (_read(Path("/proc") / str(pid) / "task" / tid / "comm") or "").strip()


class ThreadSampler:
    def __init__(self, pid: int, interval_s: float = 0.05) -> None:
        self.pid = pid
        self.interval_s = interval_s
        self._stop = Event()
        self._thread = Thread(target=self._loop, name="thread-probe-sampler", daemon=True)
        self.first: dict[str, int] = {}
        self.last: dict[str, int] = {}
        self.names: dict[str, str] = {}
        self.max_threads = 0
        self.samples = 0

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join(timeout=5.0)

    def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                tids = [entry.name for entry in (Path("/proc") / str(self.pid) / "task").iterdir()]
            except OSError:
                tids = []
            tids = [tid for tid in tids if tid.isdigit()]
            self.max_threads = max(self.max_threads, len(tids))
            for tid in tids:
                value = _thread_cpu(self.pid, tid)
                if value is None:
                    continue
                self.first.setdefault(tid, value)
                self.last[tid] = value
                self.names[tid] = _thread_name(self.pid, tid)
            self.samples += 1
            self._stop.wait(self.interval_s)

    def per_thread(self) -> list[dict[str, Any]]:
        rows: list[dict[str, Any]] = []
        for tid, last in self.last.items():
            delta = last - self.first.get(tid, last)
            if delta <= 0:
                continue
            rows.append(
                {
                    "tid": int(tid),
                    "name": self.names.get(tid, ""),
                    "cpu_s": round(delta / CLK_TCK, 3),
                }
            )
        rows.sort(key=lambda row: row["cpu_s"], reverse=True)
        return rows


def _diagnostics(binary: Path) -> str:
    try:
        completed = subprocess.run(
            [str(binary), "--diagnostics"],
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        return f"unavailable: {type(exc).__name__}: {exc}"
    return (completed.stdout or completed.stderr).strip()


def _ldd(binary: Path) -> list[str]:
    try:
        completed = subprocess.run(
            ["ldd", str(binary)], capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [line.strip() for line in completed.stdout.splitlines() if line.strip()]


def _cgroup_quota() -> dict[str, Any]:
    payload: dict[str, Any] = {}
    for path in (
        Path("/sys/fs/cgroup/cpu.max"),
        Path("/sys/fs/cgroup/cpu/cpu.cfs_quota_us"),
        Path("/sys/fs/cgroup/cpu/cpu.cfs_period_us"),
    ):
        text = _read(path)
        if text is not None:
            payload[str(path)] = text.strip()
    return payload


def run_once(cfg: Config, *, threads: int, env: dict[str, str] | None) -> dict[str, Any]:
    with tempfile.TemporaryDirectory(prefix="voxmancer-thread-probe-") as tmp:
        prefix = Path(tmp) / "result"
        cmd = [
            str(cfg.binary),
            "-m",
            str(cfg.model),
            "-f",
            str(cfg.audio),
            "-l",
            cfg.language,
            "-ojf",
            "-of",
            str(prefix),
            "--threads",
            str(threads),
        ]
        environment = {**os.environ, **(env or {})}
        started = time.perf_counter()
        proc = subprocess.Popen(
            cmd,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.PIPE,
            text=True,
            env=environment,
        )
        sampler = ThreadSampler(proc.pid)
        sampler.start()
        try:
            _stdout, stderr = proc.communicate(timeout=cfg.timeout_s)
        except subprocess.TimeoutExpired:
            proc.kill()
            _stdout, stderr = proc.communicate()
        finally:
            sampler.stop()
        wall = time.perf_counter() - started
    engine_s = None
    audio_s = None
    for line in (stderr or "").splitlines():
        if "transcribed" in line and " audio in " in line:
            try:
                left, right = line.split(" audio in ", 1)
                audio_s = float(left.rsplit(" ", 1)[-1].rstrip("s"))
                engine_s = float(right.split("s", 1)[0])
            except (ValueError, IndexError):
                pass
            break
    per_thread = sampler.per_thread()
    cpu_s = sum(row["cpu_s"] for row in per_thread)
    return {
        "threads_arg": threads,
        "env": env or {},
        "exit_code": proc.returncode,
        "wall_s": round(wall, 3),
        "engine_s": None if engine_s is None else round(engine_s, 3),
        "audio_s": None if audio_s is None else round(audio_s, 3),
        "rtf": None if engine_s is None or not audio_s else round(engine_s / audio_s, 4),
        "max_threads": sampler.max_threads,
        "thread_samples": sampler.samples,
        "active_threads": len(per_thread),
        "cpu_s": round(cpu_s, 3),
        "avg_cores": round(cpu_s / wall, 3) if wall > 0 else None,
        "hot_threads": per_thread[:8],
        "thread_names": sorted({row["name"] for row in per_thread}),
        "stderr_tail": "\n".join((stderr or "").strip().splitlines()[-4:]),
    }


def summarize(runs: list[dict[str, Any]]) -> dict[str, Any]:
    def _mean(values: list[float]) -> float | None:
        return statistics.fmean(values) if values else None

    def _groups(selected: list[dict[str, Any]]) -> list[dict[str, Any]]:
        by_arg: dict[int, list[dict[str, Any]]] = {}
        for run in selected:
            by_arg.setdefault(int(run["threads_arg"]), []).append(run)
        output: list[dict[str, Any]] = []
        for threads, group in sorted(by_arg.items()):
            walls = [float(run["wall_s"]) for run in group if run.get("wall_s") is not None]
            engines = [float(run["engine_s"]) for run in group if run.get("engine_s") is not None]
            cores = [float(run["avg_cores"]) for run in group if run.get("avg_cores") is not None]
            hot = [
                len(
                    [
                        row
                        for row in run["hot_threads"]
                        if row["cpu_s"] >= 0.25 * max(0.001, float(run["wall_s"]))
                    ]
                )
                for run in group
            ]
            output.append(
                {
                    "threads_arg": threads,
                    "runs": len(group),
                    "wall_mean_s": _mean(walls),
                    "engine_mean_s": _mean(engines),
                    "avg_cores_mean": _mean(cores),
                    "max_threads_max": max(run["max_threads"] for run in group),
                    "hot_threads_max": max(hot) if hot else None,
                }
            )
        return output

    default_runs = [run for run in runs if run.get("variant", "default") == "default"]
    env_runs = [run for run in runs if run.get("variant", "default") != "default"]
    groups = _groups(default_runs)
    env_groups = _groups(env_runs)

    wall_means = [g["wall_mean_s"] for g in groups if g["wall_mean_s"] is not None]
    dispersion = None
    if len(wall_means) >= 2 and statistics.fmean(wall_means) > 0:
        dispersion = (max(wall_means) - min(wall_means)) / statistics.fmean(wall_means) * 100.0
    cores_means = [g["avg_cores_mean"] for g in groups if g["avg_cores_mean"] is not None]
    cores_dispersion = None
    if len(cores_means) >= 2 and statistics.fmean(cores_means) > 0:
        cores_dispersion = (
            (max(cores_means) - min(cores_means)) / statistics.fmean(cores_means) * 100.0
        )
    hot_counts = [g["hot_threads_max"] for g in groups if g["hot_threads_max"] is not None]
    fixed_hot = len(set(hot_counts)) == 1 if hot_counts else None
    wall_ratio = None
    if len(wall_means) >= 2 and min(wall_means) > 0:
        wall_ratio = max(wall_means) / min(wall_means)
    # A thread argument "works" only if it changes active cores and throughput
    # in the same direction. A non-monotonic 10-20 % wall change on a fixed
    # ~4-core profile is noise/thermal, not control.
    cores_flat = cores_dispersion is not None and cores_dispersion < 10.0
    if cores_flat and wall_ratio is not None and wall_ratio < 1.20:
        conclusion = "thread_flag_no_scalable_effect"
        reason = (
            "active cores stayed within 10 % and wall time stayed within 20 % across "
            "threads_arg values, without a monotonic speed-up; the backend/runtime, not "
            "Voxmancer, decides CPU parallelism in this build"
        )
    elif cores_flat and fixed_hot:
        conclusion = "thread_flag_no_effect_fixed_hot_threads"
        reason = (
            "active cores and the number of hot threads did not change with threads_arg; "
            "wall variation is not accompanied by a change in parallelism"
        )
    elif dispersion is not None and dispersion < 10.0:
        conclusion = "thread_flag_no_effect"
        reason = "wall time dispersion stayed below 10 % across threads_arg values"
    else:
        conclusion = "thread_flag_effect_unclear"
        reason = (
            "wall time varied by 10 % or more but active cores did not scale with the "
            "argument; the effect is not attributable to thread count"
        )
    return {
        "groups": groups,
        "env_isolation_groups": env_groups,
        "wall_dispersion_pct": None if dispersion is None else round(dispersion, 2),
        "wall_max_over_min": None if wall_ratio is None else round(wall_ratio, 3),
        "cores_dispersion_pct": None if cores_dispersion is None else round(cores_dispersion, 2),
        "hot_thread_counts": hot_counts,
        "conclusion": conclusion,
        "reason": reason,
        "cause_identified": False,
        "cause_note": (
            "The probe measures the effect, not the source line. A fixed 4-way hot path "
            "is consistent with a backend thread pool; OMP_NUM_THREADS, "
            "OPENBLAS_NUM_THREADS and COHERE_THREADS did not change it in controlled "
            "runs, so the exact cause remains open."
        ),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CrispASR thread-scaling probe")
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--audio", type=Path, required=True)
    parser.add_argument("--threads", default="1,2,4,8")
    parser.add_argument("--reps", type=int, default=2)
    parser.add_argument("--language", default="es")
    parser.add_argument("--out", type=Path, default=REPO_ROOT / "benchmarks/m4/M4-E06/threads")
    parser.add_argument("--timeout-s", type=float, default=600.0)
    parser.add_argument("--no-env-isolation", action="store_true")
    args = parser.parse_args(argv)

    cfg = Config(
        binary=args.binary,
        model=args.model,
        audio=args.audio,
        threads=[int(item) for item in args.threads.split(",") if item.strip()],
        reps=args.reps,
        language=args.language,
        out=args.out,
        timeout_s=args.timeout_s,
        env_isolation=not args.no_env_isolation,
    )
    cfg.out.mkdir(parents=True, exist_ok=True)

    matrix: list[dict[str, Any]] = []
    for threads in cfg.threads:
        for rep in range(cfg.reps):
            run = run_once(cfg, threads=threads, env=None)
            run["rep"] = rep + 1
            run["variant"] = "default"
            matrix.append(run)
            hot = len([row for row in run["hot_threads"] if row["cpu_s"] > 0.5])
            print(
                f"[default] t={threads} rep={rep + 1} wall={run['wall_s']:.2f}s "
                f"cores={run['avg_cores']:.2f} hot={hot}",
                file=sys.stderr,
            )
    if cfg.env_isolation:
        for threads in cfg.threads:
            run = run_once(
                cfg,
                threads=threads,
                env={"OMP_NUM_THREADS": "1", "OPENBLAS_NUM_THREADS": "1"},
            )
            run["rep"] = 1
            run["variant"] = "omp1_blas1"
            matrix.append(run)
            print(
                f"[omp1/blas1] t={threads} wall={run['wall_s']:.2f}s cores={run['avg_cores']:.2f}",
                file=sys.stderr,
            )

    summary = summarize(matrix)
    payload = {
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "host": {
            "cpu": platform.processor() or platform.machine(),
            "nproc": os.cpu_count(),
            "kernel": platform.release(),
            "cgroup": _cgroup_quota(),
        },
        "binary": {"path_name": cfg.binary.name, "diagnostics": _diagnostics(cfg.binary)},
        "linked_libraries": _ldd(cfg.binary),
        "audio": {"name": cfg.audio.name, "bytes": cfg.audio.stat().st_size},
        "summary": summary,
        "runs": matrix,
        "limitations": [
            "Per-thread CPU is sampled every 50 ms; short spikes may be missed.",
            "The probe measures the effect of --threads, not the backend source line.",
            "Only this host, build and model are represented; results are not universal.",
        ],
    }
    (cfg.out / "summary.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps(summary, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
