"""Prometheus metrics for Voxmancer.

Jobs, inference and (since M4.1) system observability. Label values are always
low cardinality: engine/model identifiers, job phases, metric names, data-dir
kinds and bounded sensor names. Job ids, filenames, users and paths never
become labels.
"""

from __future__ import annotations

import threading

from prometheus_client import Counter, Gauge, Histogram

from voxmancer.gpu import GpuSnapshot, GpuUnavailable
from voxmancer.observability import (
    AVAILABILITY_KEYS,
    DATA_DIR_KINDS,
    SystemSnapshot,
    unavailable_snapshot,
)

RESIDENT_STARTUP = Histogram(
    "voxmancer_resident_startup_seconds",
    "Time from worker launch to authenticated readiness, including warmup",
    ["engine", "model"],
)
RESIDENT_STOPS = Counter(
    "voxmancer_resident_stops_total",
    "Resident inference workers reaped by reason",
    ["reason"],
)

JOBS_TOTAL = Counter(
    "voxmancer_jobs_total",
    "Jobs by final or intermediate status",
    ["status", "engine", "model"],
)
AUDIO_SECONDS_TOTAL = Counter(
    "voxmancer_audio_seconds_total",
    "Audio duration processed",
    ["engine", "model"],
)
JOB_DURATION = Histogram(
    "voxmancer_job_duration_seconds",
    "End-to-end job duration",
    ["engine", "model", "status"],
    buckets=(0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600, 1800, 3600),
)
INFERENCE_SECONDS = Histogram(
    "voxmancer_inference_seconds",
    "Engine inference time",
    ["engine", "model"],
    buckets=(0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60, 120, 300, 900, 3600),
)
RTF = Histogram(
    "voxmancer_rtf",
    "Real time factor (processing seconds / audio seconds)",
    ["engine", "model"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30),
)
QUEUE_WAIT = Histogram(
    "voxmancer_queue_wait_seconds",
    "Time a job waited in the queue",
    ["engine"],
    buckets=(0.01, 0.1, 0.5, 1, 5, 10, 30, 60, 300, 1800),
)
INFERENCE_ERRORS = Counter(
    "voxmancer_inference_errors_total",
    "Engine failures by code",
    ["engine", "code"],
)
ACTIVE_JOBS = Gauge("voxmancer_active_jobs", "Jobs currently being processed")
QUEUE_DEPTH = Gauge("voxmancer_queue_depth", "Jobs waiting in the queue")

# -- job phases and inference (M4.1) ---------------------------------

JOB_PHASE_SECONDS = Histogram(
    "voxmancer_job_phase_seconds",
    "Time spent in each job phase",
    ["phase", "engine", "model"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60, 120, 300, 900, 3600),
)
RTFX = Histogram(
    "voxmancer_rtfx",
    "Speed factor on this engine (audio seconds / engine seconds)",
    ["engine", "model"],
    buckets=(0.5, 1, 2, 4, 8, 12, 16, 24, 32, 64, 128),
)
INFERENCE_IN_FLIGHT = Gauge(
    "voxmancer_inference_in_flight",
    "Engine calls currently executing",
    ["engine", "model"],
)
JOBS_CANCELLED = Counter(
    "voxmancer_jobs_cancelled_total",
    "Jobs that ended as cancelled",
    ["engine", "model"],
)
JOB_TIMEOUTS = Counter(
    "voxmancer_job_timeouts_total",
    "Engine calls that hit the inference timeout",
    ["engine", "model"],
)
ENGINE_SECONDS_TOTAL = Counter(
    "voxmancer_engine_seconds_total",
    "Cumulative engine call seconds, including model load for the CLI",
    ["engine", "model"],
)
RTF_WEIGHTED = Gauge(
    "voxmancer_rtf_weighted_ratio",
    "Duration-weighted RTF: cumulative inference seconds / cumulative audio seconds",
    ["engine", "model"],
)

# -- system gauges (M4.1) --------------------------------------------

SYSTEM_CPU_UTILIZATION = Gauge(
    "voxmancer_system_cpu_utilization_ratio",
    "Host CPU utilization over the last sample interval (0..1)",
)
PROCESS_RESIDENT_MEMORY = Gauge(
    "voxmancer_process_resident_memory_bytes",
    "Resident memory of the Voxmancer process",
)
INFERENCE_RESIDENT_MEMORY = Gauge(
    "voxmancer_inference_resident_memory_bytes",
    "Summed resident memory of active inference child processes",
)
PIPELINE_RESIDENT_MEMORY = Gauge(
    "voxmancer_pipeline_resident_memory_bytes",
    "Summed resident memory of all API child processes",
)
FFMPEG_RESIDENT_MEMORY = Gauge(
    "voxmancer_ffmpeg_resident_memory_bytes",
    "Summed resident memory of active ffmpeg/ffprobe children",
)
SYSTEM_MEMORY_AVAILABLE = Gauge(
    "voxmancer_system_memory_available_bytes",
    "Host memory available to new processes",
)
SYSTEM_MEMORY_TOTAL = Gauge(
    "voxmancer_system_memory_total_bytes",
    "Host total memory",
)
DISK_UTILIZATION = Gauge(
    "voxmancer_disk_utilization_ratio",
    "Used space ratio of the filesystem holding the data directory",
    ["path"],
)
DATA_DIR_BYTES = Gauge(
    "voxmancer_data_dir_bytes",
    "Bytes under the data directory by kind",
    ["kind"],
)
SYSTEM_TEMPERATURE = Gauge(
    "voxmancer_system_temperature_celsius",
    "Host sensor temperature in degrees Celsius",
    ["sensor"],
)
ENERGY_JOULES = Gauge(
    "voxmancer_energy_joules",
    "Cumulative RAPL/powercap energy in joules",
)
METRIC_AVAILABLE = Gauge(
    "voxmancer_metric_available",
    "1 when the metric source could be read, 0 otherwise",
    ["metric"],
)
GPU_AVAILABLE = Gauge(
    "voxmancer_gpu_available",
    "1 when the GPU backend returned real metrics, 0 otherwise",
    ["vendor", "device"],
)
GPU_MEMORY_USED = Gauge(
    "voxmancer_gpu_memory_used_bytes",
    "GPU memory in use",
    ["vendor", "device"],
)
GPU_MEMORY_TOTAL = Gauge(
    "voxmancer_gpu_memory_total_bytes",
    "GPU memory total",
    ["vendor", "device"],
)
GPU_UTILIZATION = Gauge(
    "voxmancer_gpu_utilization_ratio",
    "GPU utilization ratio (0..1)",
    ["vendor", "device"],
)
GPU_TEMPERATURE = Gauge(
    "voxmancer_gpu_temperature_celsius",
    "GPU temperature in degrees Celsius",
    ["vendor", "device"],
)
GPU_POWER = Gauge(
    "voxmancer_gpu_power_watts",
    "GPU power draw in watts",
    ["vendor", "device"],
)

_inference_lock = threading.Lock()
_inference_totals: dict[tuple[str, str], tuple[float, float]] = {}
_system_lock = threading.Lock()
_known_sensors: set[str] = set()
_known_gpu_labels: set[tuple[str, str]] = set()


def observe_inference_completion(
    *,
    engine: str,
    model: str,
    audio_seconds: float,
    inference_seconds: float,
) -> None:
    """Record one completed engine call and refresh the weighted RTF gauge.

    RTF is inference/audio; RTFx is audio/inference. Neither is observed when
    either side is zero. The weighted gauge is cumulative per (engine, model),
    which is what PromQL would compute from the counters anyway.
    """
    INFERENCE_SECONDS.labels(engine=engine, model=model).observe(inference_seconds)
    ENGINE_SECONDS_TOTAL.labels(engine=engine, model=model).inc(inference_seconds)
    if audio_seconds > 0:
        AUDIO_SECONDS_TOTAL.labels(engine=engine, model=model).inc(audio_seconds)
        if inference_seconds > 0:
            RTF.labels(engine=engine, model=model).observe(inference_seconds / audio_seconds)
            RTFX.labels(engine=engine, model=model).observe(audio_seconds / inference_seconds)
            with _inference_lock:
                audio_total, inference_total = _inference_totals.get((engine, model), (0.0, 0.0))
                audio_total += audio_seconds
                inference_total += inference_seconds
                _inference_totals[(engine, model)] = (audio_total, inference_total)
                if audio_total > 0:
                    RTF_WEIGHTED.labels(engine=engine, model=model).set(
                        inference_total / audio_total
                    )


def _set_or_nan(gauge: Gauge, value: float | int | None) -> None:
    gauge.set(float("nan") if value is None else float(value))


def update_system_metrics(snapshot: SystemSnapshot) -> None:
    """Copy a snapshot into the system gauges.

    Unreadable sources are exported as NaN (never as 0) and flagged by
    ``voxmancer_metric_available`` so a dashboard can tell "no data" from a real
    zero.
    """
    global _known_sensors

    with _system_lock:
        _set_or_nan(SYSTEM_CPU_UTILIZATION, snapshot.cpu_utilization)
        _set_or_nan(PROCESS_RESIDENT_MEMORY, snapshot.process_rss_bytes)
        _set_or_nan(INFERENCE_RESIDENT_MEMORY, snapshot.inference_rss_bytes)
        _set_or_nan(PIPELINE_RESIDENT_MEMORY, snapshot.pipeline_rss_bytes)
        _set_or_nan(FFMPEG_RESIDENT_MEMORY, snapshot.ffmpeg_rss_bytes)
        _set_or_nan(SYSTEM_MEMORY_AVAILABLE, snapshot.memory_available_bytes)
        _set_or_nan(SYSTEM_MEMORY_TOTAL, snapshot.memory_total_bytes)
        _set_or_nan(DISK_UTILIZATION.labels(path="data"), snapshot.disk_utilization)

        data = snapshot.data_dir_bytes
        for kind in DATA_DIR_KINDS:
            value: int | None = None if data is None else getattr(data, kind)
            _set_or_nan(DATA_DIR_BYTES.labels(kind=kind), value)

        current_sensors = {reading.sensor for reading in snapshot.temperatures}
        for stale in _known_sensors - current_sensors:
            try:
                SYSTEM_TEMPERATURE.remove(stale)
            except KeyError:  # pragma: no cover - defensive
                pass
        for reading in snapshot.temperatures:
            SYSTEM_TEMPERATURE.labels(sensor=reading.sensor).set(reading.celsius)
        _known_sensors = current_sensors

        _set_or_nan(ENERGY_JOULES, snapshot.energy_joules)
        _update_gpu_metrics(snapshot.gpu)
        for key in AVAILABILITY_KEYS:
            METRIC_AVAILABLE.labels(metric=key).set(1 if snapshot.availability.get(key) else 0)


def _clear_gpu_series(vendor: str, device: str) -> None:
    for gauge in (
        GPU_MEMORY_USED,
        GPU_MEMORY_TOTAL,
        GPU_UTILIZATION,
        GPU_TEMPERATURE,
        GPU_POWER,
    ):
        try:
            gauge.remove(vendor, device)
        except KeyError:
            pass


def _update_gpu_metrics(gpu: GpuSnapshot | GpuUnavailable | None) -> None:
    """Expose real GPU values or an explicit unavailable series; never zeros."""
    global _known_gpu_labels

    if isinstance(gpu, GpuSnapshot):
        labels = {"vendor": gpu.vendor, "device": str(gpu.device)}
        _known_gpu_labels.add((gpu.vendor, str(gpu.device)))
        GPU_AVAILABLE.labels(**labels).set(1)
        gauges = (
            (GPU_MEMORY_USED, gpu.memory_used_bytes),
            (GPU_MEMORY_TOTAL, gpu.memory_total_bytes),
            (GPU_UTILIZATION, gpu.utilization_ratio),
            (GPU_TEMPERATURE, gpu.temperature_celsius),
            (GPU_POWER, gpu.power_watts),
        )
        for gauge, value in gauges:
            _set_or_nan(gauge.labels(**labels), value)
        return

    if isinstance(gpu, GpuUnavailable):
        vendor = gpu.vendor
        device = str(gpu.device)
        _known_gpu_labels.add((vendor, device))
        GPU_AVAILABLE.labels(vendor=vendor, device=device).set(0)
        _clear_gpu_series(vendor, device)
        return

    # No provider state at all (sampling error / uninitialised): clear every
    # previously known series, not just a synthetic "none" label.
    for vendor, device in _known_gpu_labels:
        GPU_AVAILABLE.labels(vendor=vendor, device=device).set(0)
        _clear_gpu_series(vendor, device)
    _known_gpu_labels.clear()


def mark_system_metrics_unavailable(reason: str = "sampling_error") -> None:
    """Clear every system gauge after a sampling failure (availability=0)."""
    update_system_metrics(unavailable_snapshot(reason))


# -- live transcription (M5) -----------------------------------------

LIVE_SESSIONS_ACTIVE = Gauge(
    "voxmancer_live_sessions_active",
    "Live sessions currently open",
)
LIVE_SESSIONS_TOTAL = Counter(
    "voxmancer_live_sessions_total",
    "Live sessions by terminal state",
    ["status"],
)
LIVE_FRAMES_TOTAL = Counter(
    "voxmancer_live_frames_total",
    "Audio frames received by result",
    ["result"],
)
LIVE_AUDIO_RECEIVED_SECONDS = Counter(
    "voxmancer_live_audio_received_seconds_total",
    "Audio duration accepted from clients",
)
LIVE_AUDIO_PROCESSED_SECONDS = Counter(
    "voxmancer_live_audio_processed_seconds_total",
    "Audio duration processed by the segmenter",
)
LIVE_BUFFER_SECONDS = Gauge(
    "voxmancer_live_buffer_seconds",
    "Largest pending audio buffer across live sessions",
)
LIVE_VAD_LATENCY = Histogram(
    "voxmancer_live_vad_latency_seconds",
    "Time from frame arrival to the VAD decision",
    buckets=(0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2, 5),
)
LIVE_QUEUE_LATENCY = Histogram(
    "voxmancer_live_queue_latency_seconds",
    "Time a closed segment waits for the shared engine slot",
    ["engine"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30, 60),
)
LIVE_FIRST_PARTIAL = Histogram(
    "voxmancer_live_first_partial_seconds",
    "Time from session start to the first partial result (includes initial silence)",
    ["engine"],
    buckets=(0.25, 0.5, 1, 2, 3, 5, 10, 30),
)
LIVE_VOICE_FIRST_PARTIAL = Histogram(
    "voxmancer_live_voice_first_partial_seconds",
    "Time from the first detected voice to the first partial result",
    ["engine"],
    buckets=(0.25, 0.5, 1, 2, 3, 5, 10, 30),
)
LIVE_INFERENCE_START_DELAY = Histogram(
    "voxmancer_live_inference_start_delay_seconds",
    "Time from segment close to the start of the engine call (slot wait included)",
    ["engine"],
    buckets=(0.01, 0.05, 0.1, 0.25, 0.5, 1, 2, 5, 10, 30),
)
LIVE_FINAL_LATENCY = Histogram(
    "voxmancer_live_final_latency_seconds",
    "Time from segment close to the final result",
    ["engine"],
    buckets=(0.1, 0.25, 0.5, 1, 2, 3, 5, 10, 30, 60),
)
LIVE_RTF_SUSTAINED = Gauge(
    "voxmancer_live_rtf_sustained_ratio",
    "Last live session engine RTF (inference / inferred audio); not an aggregate",
    ["engine"],
)
LIVE_PARTIALS_TOTAL = Counter(
    "voxmancer_live_partials_total",
    "Partial results emitted",
)
LIVE_SEGMENTS_DISCARDED = Counter(
    "voxmancer_live_segments_discarded_total",
    "Segments discarded without text",
    ["reason"],
)
LIVE_RECONNECTIONS = Counter(
    "voxmancer_live_reconnections_total",
    "Live sessions opened with reconnect=true",
)
LIVE_PROTOCOL_ERRORS = Counter(
    "voxmancer_live_protocol_errors_total",
    "Protocol errors by stable code",
    ["code"],
)
LIVE_SESSION_SECONDS = Histogram(
    "voxmancer_live_session_seconds",
    "Live session wall duration",
    buckets=(1, 5, 15, 30, 60, 120, 300, 600, 1800, 3600),
)
LIVE_INFERENCE_SECONDS_TOTAL = Counter(
    "voxmancer_live_inference_seconds_total",
    "Cumulative live engine call seconds (final and partial)",
    ["engine"],
)
LIVE_AUDIO_INFERRED_SECONDS_TOTAL = Counter(
    "voxmancer_live_audio_inferred_seconds_total",
    "Cumulative audio seconds sent to live inference (includes partial decodes)",
    ["engine"],
)
LIVE_AUDIO_UNIQUE_SECONDS_TOTAL = Counter(
    "voxmancer_live_audio_unique_seconds_total",
    "Cumulative unique audio seconds accepted by live sessions",
    ["engine"],
)
LIVE_AUDIO_LOST_SECONDS_TOTAL = Counter(
    "voxmancer_live_audio_lost_seconds_total",
    "Cumulative audio seconds lost to rejected or missing client frames",
    ["engine", "reason"],
)
LIVE_SESSION_WALL_SECONDS_TOTAL = Counter(
    "voxmancer_live_session_wall_seconds_total",
    "Cumulative live session wall seconds",
    ["engine"],
)
LIVE_CLIENT_SLOW_DROPS_TOTAL = Counter(
    "voxmancer_live_client_slow_drops_total",
    "Live events dropped because the client did not drain its queue",
    ["kind"],
)
LIVE_SEGMENTS_TOTAL = Counter(
    "voxmancer_live_segments_total",
    "Live segments by integrity outcome",
    ["outcome"],
)

# -- M6 derived analysis ---------------------------------------------

ANALYSIS_JOBS_TOTAL = Counter(
    "voxmancer_analysis_jobs_total",
    "Derived analysis jobs by kind and terminal status",
    ["kind", "status"],
)
ANALYSIS_JOBS_ACTIVE = Gauge(
    "voxmancer_analysis_jobs_active",
    "Derived analysis jobs currently running",
    ["kind"],
)
ANALYSIS_DURATION = Histogram(
    "voxmancer_analysis_duration_seconds",
    "Derived analysis job duration",
    ["kind"],
    buckets=(0.1, 0.5, 1, 2, 5, 10, 30, 60, 120, 300, 600, 900, 1800),
)
LLM_REQUESTS_TOTAL = Counter(
    "voxmancer_llm_requests_total",
    "LLM HTTP requests by outcome",
    ["outcome"],
)
LLM_TOKENS_TOTAL = Counter(
    "voxmancer_llm_tokens_total",
    "LLM tokens reported by the provider",
    ["direction"],
)
LLM_CHUNKS_TOTAL = Counter(
    "voxmancer_llm_chunks_total",
    "LLM chunks processed by phase",
    ["phase"],
)
DIARIZATION_SPEAKERS = Histogram(
    "voxmancer_diarization_speakers",
    "Speaker clusters per diarization job",
    buckets=(1, 2, 3, 4, 5, 6, 7, 8),
)
BATCHES_TOTAL = Counter(
    "voxmancer_batches_total",
    "Batches by terminal status",
    ["status"],
)
BATCH_JOBS_TOTAL = Counter(
    "voxmancer_batch_jobs_total",
    "Jobs finished inside a batch by status",
    ["status"],
)
SEARCH_QUERIES_TOTAL = Counter(
    "voxmancer_search_queries_total",
    "History searches by outcome",
    ["outcome"],
)
