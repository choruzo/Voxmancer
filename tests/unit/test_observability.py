from __future__ import annotations

from pathlib import Path

import pytest
from prometheus_client import generate_latest

from voxmancer.gpu import (
    GpuSnapshot,
    GpuUnavailable,
    UnavailableGpuProvider,
    detect_gpu_provider,
)
from voxmancer.observability import (
    SystemSampler,
    SystemSnapshot,
    cpu_utilization,
    measure_data_dir,
    parse_cpu_stat,
    parse_meminfo,
    parse_status_rss,
    read_energy_joules,
    read_temperatures,
    sum_status_rss,
    unavailable_snapshot,
)


class FakeClock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def test_parse_cpu_stat_and_utilization() -> None:
    first = parse_cpu_stat("cpu  100 0 100 800 0 0 0 0 0 0\ncpu0 1 2 3 4\n")
    second = parse_cpu_stat("cpu  300 0 200 1500 0 0 0 0 0 0\n")
    assert first == (1000.0, 800.0)
    assert second == (2000.0, 1500.0)
    assert cpu_utilization(first, second) == pytest.approx(0.3)


def test_parse_cpu_stat_rejects_malformed() -> None:
    assert parse_cpu_stat("") is None
    assert parse_cpu_stat("cpu 1 2\n") is None
    assert parse_cpu_stat("cpu a b c d\n") is None
    assert cpu_utilization(None, (10.0, 5.0)) is None
    assert cpu_utilization((10.0, 5.0), (10.0, 5.0)) is None


def test_sampler_cpu_needs_two_samples(tmp_path: Path) -> None:
    proc = tmp_path / "proc"
    _write(proc / "stat", "cpu  100 0 100 800 0 0 0 0 0 0\n")
    sampler = SystemSampler(data_dir=tmp_path / "data", proc_root=proc, sys_root=tmp_path / "sys")
    first = sampler.sample()
    assert first.cpu_utilization is None
    assert first.availability["cpu"] is False
    assert first.unavailable_reasons["cpu"] == "first_sample"

    _write(proc / "stat", "cpu  300 0 200 1500 0 0 0 0 0 0\n")
    second = sampler.sample()
    assert second.cpu_utilization == pytest.approx(0.3)
    assert second.availability["cpu"] is True


def test_parse_meminfo_and_status_rss() -> None:
    values = parse_meminfo("MemTotal: 2048 kB\nMemAvailable: 1024 kB\nHugePages: 4\n")
    assert values["MemTotal"] == 2_097_152
    assert values["MemAvailable"] == 1_048_576
    assert values["HugePages"] == 4
    assert parse_status_rss("Name:\tvoxmancer\nVmRSS:\t 2048 kB\n") == 2_097_152
    assert parse_status_rss("Name:\tvoxmancer\n") is None


def test_sampler_reads_memory_and_self_rss(tmp_path: Path) -> None:
    proc = tmp_path / "proc"
    _write(proc / "meminfo", "MemTotal: 2048 kB\nMemAvailable: 1024 kB\n")
    _write(proc / "self" / "status", "Name:\tvoxmancer\nVmRSS:\t 512 kB\n")
    sampler = SystemSampler(data_dir=tmp_path / "data", proc_root=proc, sys_root=tmp_path / "sys")
    snapshot = sampler.sample()
    assert snapshot.memory_total_bytes == 2_097_152
    assert snapshot.memory_available_bytes == 1_048_576
    assert snapshot.process_rss_bytes == 524_288
    assert snapshot.availability["memory"] is True


def test_data_dir_categories(tmp_path: Path) -> None:
    data = tmp_path / "data"
    _write(data / "audio" / "a.bin", "x" * 10)
    _write(data / "artifacts" / "b.bin", "x" * 20)
    _write(data / "work" / "c.bin", "x" * 30)
    _write(data / "voxmancer.db", "x" * 40)
    _write(data / "voxmancer.db-wal", "x" * 5)
    _write(data / "tmp" / "ignored.bin", "x" * 7)

    measured = measure_data_dir(data)
    assert measured.audio == 10
    assert measured.artifacts == 20
    assert measured.work == 30
    assert measured.database == 40
    assert measured.wal == 5
    assert measured.total == 112


def test_data_dir_bytes_are_cached_until_ttl(tmp_path: Path) -> None:
    clock = FakeClock()
    data = tmp_path / "data"
    _write(data / "audio" / "a.bin", "x" * 10)
    sampler = SystemSampler(
        data_dir=data,
        proc_root=tmp_path / "proc",
        sys_root=tmp_path / "sys",
        clock=clock,
        cache_ttl_s=10.0,
    )
    assert sampler.data_dir_bytes().audio == 10
    _write(data / "audio" / "b.bin", "x" * 5)
    assert sampler.data_dir_bytes().audio == 10  # still cached

    clock.advance(11.0)
    assert sampler.data_dir_bytes().audio == 15

    _write(data / "audio" / "c.bin", "x" * 1)
    clock.advance(1.0)
    assert sampler.data_dir_bytes(force=True).audio == 16


def test_cache_is_disabled_when_ttl_is_zero(tmp_path: Path) -> None:
    clock = FakeClock()
    data = tmp_path / "data"
    _write(data / "audio" / "a.bin", "x")
    sampler = SystemSampler(
        data_dir=data,
        proc_root=tmp_path / "proc",
        sys_root=tmp_path / "sys",
        clock=clock,
        cache_ttl_s=0.0,
    )
    assert sampler.data_dir_bytes().audio == 1
    _write(data / "audio" / "b.bin", "xx")
    assert sampler.data_dir_bytes().audio == 3


def test_temperature_parsing_and_cap(tmp_path: Path) -> None:
    sys_root = tmp_path / "sys"
    _write(sys_root / "class" / "hwmon" / "hwmon0" / "name", "coretemp\n")
    _write(sys_root / "class" / "hwmon" / "hwmon0" / "temp1_input", "45000\n")
    _write(sys_root / "class" / "hwmon" / "hwmon0" / "temp2_input", "50000\n")
    readings = read_temperatures(sys_root)
    assert [(r.sensor, r.celsius) for r in readings] == [
        ("coretemp:temp1", 45.0),
        ("coretemp:temp2", 50.0),
    ]

    for index in range(1, 11):
        _write(
            sys_root / "class" / "hwmon" / "hwmon1" / f"temp{index}_input",
            f"{60000 + index}\n",
        )
    assert len(read_temperatures(sys_root)) == 8


def test_energy_parsing(tmp_path: Path) -> None:
    sys_root = tmp_path / "sys"
    assert read_energy_joules(sys_root) is None
    _write(sys_root / "class" / "powercap" / "intel-rapl:0" / "energy_uj", "12500000\n")
    _write(sys_root / "class" / "powercap" / "intel-rapl:1" / "energy_uj", "2500000\n")
    assert read_energy_joules(sys_root) == pytest.approx(15.0)

    # A subdomain must not be added on top of its package counter.
    _write(
        sys_root / "class" / "powercap" / "intel-rapl:0" / "intel-rapl:0:0" / "energy_uj",
        "9000000\n",
    )
    assert read_energy_joules(sys_root) == pytest.approx(15.0)


def test_missing_sources_are_unavailable_not_zero(tmp_path: Path) -> None:
    sampler = SystemSampler(
        data_dir=tmp_path / "missing-data",
        proc_root=tmp_path / "missing-proc",
        sys_root=tmp_path / "missing-sys",
    )
    snapshot = sampler.sample()
    assert snapshot.cpu_utilization is None
    assert snapshot.memory_total_bytes is None
    assert snapshot.process_rss_bytes is None
    assert snapshot.inference_rss_bytes is None
    assert snapshot.disk_utilization is None
    assert snapshot.energy_joules is None
    assert snapshot.temperatures == ()
    assert snapshot.data_dir_bytes is None or snapshot.data_dir_bytes.total == 0
    for key in (
        "cpu",
        "memory",
        "disk",
        "temperature",
        "energy",
        "inference_rss",
        "pipeline_rss",
        "ffmpeg_rss",
        "gpu",
    ):
        assert snapshot.availability[key] is False
        assert key in snapshot.unavailable_reasons


def test_sampler_sums_inference_rss_from_the_registry(tmp_path: Path) -> None:
    from voxmancer.proc import register_process, unregister_process

    proc = tmp_path / "proc"
    _write(proc / "444" / "status", "Name:\tengine\nVmRSS:\t 100 kB\n")
    _write(proc / "555" / "status", "Name:\tengine\nVmRSS:\t 250 kB\n")
    register_process(444)
    register_process(555)
    try:
        sampler = SystemSampler(
            data_dir=tmp_path / "data", proc_root=proc, sys_root=tmp_path / "sys"
        )
        snapshot = sampler.sample()
        assert snapshot.inference_rss_bytes == (100 + 250) * 1024
        assert snapshot.availability["inference_rss"] is True
    finally:
        unregister_process(444)
        unregister_process(555)
    warmer = SystemSampler(data_dir=tmp_path / "data", proc_root=proc, sys_root=tmp_path / "sys")
    assert warmer.sample().inference_rss_bytes is None


def test_sum_status_rss_skips_missing_pids(tmp_path: Path) -> None:
    proc = tmp_path / "proc"
    _write(proc / "111" / "status", "Name:\ta\nVmRSS:\t 100 kB\n")
    _write(proc / "222" / "status", "Name:\tb\nVmRSS:\t 250 kB\n")
    assert sum_status_rss(proc, [111, 222]) == (100 + 250) * 1024
    assert sum_status_rss(proc, [111, 999]) == 100 * 1024
    assert sum_status_rss(proc, [999]) is None
    assert sum_status_rss(proc, []) is None


def test_detect_gpu_provider_without_drm_is_unavailable(tmp_path: Path) -> None:
    provider = detect_gpu_provider(sys_root=tmp_path / "sys", dev_root=tmp_path / "dev")
    snapshot = provider.snapshot()
    assert isinstance(snapshot, GpuUnavailable)
    assert snapshot.reason == "no_device"


def test_detect_gpu_provider_without_collector_does_not_fake_metrics(tmp_path: Path) -> None:
    _write(tmp_path / "sys" / "class" / "drm" / "card0" / "device" / "vendor", "0x1002\n")
    (tmp_path / "dev" / "dri").mkdir(parents=True)
    provider = detect_gpu_provider(sys_root=tmp_path / "sys", dev_root=tmp_path / "dev")
    snapshot = provider.snapshot()
    assert isinstance(snapshot, GpuUnavailable)
    assert snapshot.vendor == "amd"
    assert snapshot.reason == "not_configured"


def test_sampler_reports_gpu_unavailable_without_inventing_values(tmp_path: Path) -> None:
    sampler = SystemSampler(
        data_dir=tmp_path / "data",
        proc_root=tmp_path / "proc",
        sys_root=tmp_path / "sys",
        dev_root=tmp_path / "dev",
        gpu_provider=UnavailableGpuProvider(vendor="amd", reason="not_configured"),
    )
    snapshot = sampler.sample()
    assert isinstance(snapshot.gpu, GpuUnavailable)
    assert snapshot.gpu.reason == "not_configured"
    assert snapshot.availability["gpu"] is False
    assert snapshot.unavailable_reasons["gpu"] == "not_configured"


def test_sampler_accepts_a_real_gpu_snapshot(tmp_path: Path) -> None:
    class FakeProvider:
        vendor = "fake"

        def snapshot(self) -> GpuSnapshot:
            return GpuSnapshot(
                vendor="fake",
                device=0,
                memory_used_bytes=1024,
                memory_total_bytes=2048,
                utilization_ratio=0.5,
                source="test",
            )

    sampler = SystemSampler(
        data_dir=tmp_path / "data",
        proc_root=tmp_path / "proc",
        sys_root=tmp_path / "sys",
        dev_root=tmp_path / "dev",
        gpu_provider=FakeProvider(),
    )
    snapshot = sampler.sample()
    assert isinstance(snapshot.gpu, GpuSnapshot)
    assert snapshot.availability["gpu"] is True
    assert snapshot.gpu.memory_total_bytes == 2048


def test_unavailable_gpu_snapshot_clears_a_previously_exported_series() -> None:
    from voxmancer import metrics

    metrics.update_system_metrics(
        SystemSnapshot(
            gpu=GpuSnapshot(
                vendor="test-clear",
                device=7,
                memory_total_bytes=2048,
                utilization_ratio=0.5,
                source="test",
            )
        )
    )
    before = generate_latest().decode()
    assert 'voxmancer_gpu_available{device="7",vendor="test-clear"} 1.0' in before
    assert 'voxmancer_gpu_memory_total_bytes{device="7",vendor="test-clear"} 2048.0' in before

    metrics.mark_system_metrics_unavailable()
    after = generate_latest().decode()
    assert 'voxmancer_gpu_available{device="7",vendor="test-clear"} 0.0' in after
    assert 'voxmancer_gpu_memory_total_bytes{device="7",vendor="test-clear"}' not in after


def test_unavailable_snapshot_never_has_values() -> None:
    snapshot = unavailable_snapshot("boom")
    assert snapshot.cpu_utilization is None
    assert snapshot.energy_joules is None
    assert all(not value for value in snapshot.availability.values())
    assert set(snapshot.availability) == {
        "cpu",
        "memory",
        "disk",
        "temperature",
        "energy",
        "inference_rss",
        "pipeline_rss",
        "ffmpeg_rss",
        "gpu",
    }
    assert set(snapshot.unavailable_reasons.values()) == {"boom"}


def test_sampler_separates_pipeline_and_ffmpeg_rss(tmp_path: Path) -> None:
    import os

    proc = tmp_path / "proc"
    root = os.getpid()
    _write(proc / str(root) / "stat", f"{root} (api) S 1 0 0 0 0 0 0 0 0 0 0 0\n")
    _write(proc / "700" / "stat", f"700 (crispasr) S {root} 0 0 0 0 0 0 0 0 0 0 0 0\n")
    _write(proc / "700" / "status", "Name:\tcrispasr\nVmRSS:\t 300 kB\n")
    _write(proc / "700" / "comm", "crispasr\n")
    _write(proc / "701" / "stat", f"701 (ffmpeg) S {root} 0 0 0 0 0 0 0 0 0 0 0 0\n")
    _write(proc / "701" / "status", "Name:\tffmpeg\nVmRSS:\t 100 kB\n")
    _write(proc / "701" / "comm", "ffmpeg\n")
    _write(proc / "702" / "stat", f"702 (other) S {root} 0 0 0 0 0 0 0 0 0 0 0 0\n")
    _write(proc / "702" / "status", "Name:\tother\nVmRSS:\t 50 kB\n")
    _write(proc / "702" / "comm", "other\n")

    sampler = SystemSampler(data_dir=tmp_path / "data", proc_root=proc, sys_root=tmp_path / "sys")
    snapshot = sampler.sample()
    assert snapshot.pipeline_rss_bytes == (300 + 100 + 50) * 1024
    assert snapshot.ffmpeg_rss_bytes == 100 * 1024
    assert snapshot.availability["pipeline_rss"] is True
    assert snapshot.availability["ffmpeg_rss"] is True
