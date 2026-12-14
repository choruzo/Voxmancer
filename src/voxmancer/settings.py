"""M2 application settings.

All values are configurable through ``VOXMANCER_*`` environment variables and
validated at startup. No secrets belong here.
"""

from __future__ import annotations

import ipaddress
import os
import tempfile
import threading
from pathlib import Path

from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from voxmancer.jobs.priority_queue import MIN_AGING_BONUS

LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}
MAX_IDLE_SECONDS = 86400


class ResidentPreference(BaseModel, extra="forbid"):
    """Null clears the override and restores the operator's configured value."""

    idle_timeout_s: int | None = Field(strict=True, ge=1, le=MAX_IDLE_SECONDS)


class IdleTimeout:
    """One local preference per installation. Publish only after atomic replace."""

    def __init__(self, data_dir: Path, default: int) -> None:
        self.path = data_dir / "preferences" / "resident.json"
        self.default = default
        self._lock = threading.Lock()
        try:
            self.override = ResidentPreference.model_validate_json(
                self.path.read_bytes()
            ).idle_timeout_s
        except FileNotFoundError:
            self.override = None

    @property
    def seconds(self) -> int:
        return self.override or self.default

    def save(self, preference: ResidentPreference) -> None:
        with self._lock:
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as handle:
                temp = Path(handle.name)
                try:
                    handle.write(preference.model_dump_json().encode())
                    handle.flush()
                    os.fsync(handle.fileno())
                    temp.replace(self.path)
                finally:
                    temp.unlink(missing_ok=True)
            self.override = preference.idle_timeout_s


def is_loopback(host: str) -> bool:
    if host in LOOPBACK_HOSTS:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="VOXMANCER_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    data_dir: Path = Path("data")
    host: str = "127.0.0.1"
    port: int = 8080
    log_level: str = "info"

    # None means "required unless bound to loopback".
    auth_required: bool | None = None

    max_upload_bytes: int = 1_000_000_000
    max_multipart_overhead_bytes: int = 1024 * 1024
    max_duration_s: float = 4 * 3600
    max_pending_jobs: int = 32
    max_concurrent_jobs: int = 1
    # Fairness for the ASR scheduler (M6-R24). Accepted priorities are -10..10
    # and the aging bonus must exceed that span, otherwise new priority-10
    # jobs can keep a queued priority-(-10) job waiting forever.
    job_aging_interval_s: float = 60.0
    job_aging_max_bonus: int = MIN_AGING_BONUS
    # Total engine calls allowed across file jobs and live sessions. 0 means
    # "same as max_concurrent_jobs". The per-engine semaphore is still applied
    # on top of this global budget; see ADR 0018.
    max_concurrent_inference: int = 0
    inference_timeout_s: float = 3600
    request_timeout_s: float = 300
    shutdown_timeout_s: float = 30.0
    auth_max_concurrent_ops: int = 4

    # Optional absolute path to alembic.ini; auto-detected when omitted.
    alembic_ini: Path | None = None
    # Optional built frontend directory served same-origin under "/".
    web_dir: Path | None = None

    retention_audio_s: int = 24 * 3600
    retention_transcript_s: int = 30 * 24 * 3600
    retention_artifact_s: int = 7 * 24 * 3600
    retention_sweep_s: int = 300

    # Opt-in diagnostics for M4-R11. When set, the API writes one JSON line per
    # interval with tracemalloc, gc, asyncio and /proc memory data. Off by
    # default; never exposed over HTTP.
    memory_probe_path: Path | None = None
    memory_probe_interval_s: float = 30.0

    engine: str = "fake"
    allow_fake_engine: bool = False
    test_mode: bool = False
    fake_delay_s: float = 0.0
    fake_fail: bool = False
    crispasr_bin: Path | None = None
    # Optional expected SHA-256 of the CrispASR binary. When set, the adapter
    # refuses to execute the binary (including ``--version``) unless it matches.
    crispasr_sha256: str | None = None
    crispasr_model: Path | None = None
    crispasr_threads: int = 4
    crispasr_idle_timeout_s: int = Field(default=300, ge=1, le=MAX_IDLE_SECONDS)
    crispasr_worker_memory_mib: int = Field(default=1536, gt=0)
    crispasr_min_available_mib: int = Field(default=1024, gt=0)
    # Skip GGUF repacking only for replaceable Live previews up to five seconds.
    crispasr_fast_partials: bool = True
    # Each concurrent CrispASR job is a separate CLI process with its own copy
    # of the model weights, so RAM scales with this value. Default 1 preserves
    # the serialized behaviour; raise it only with a measured memory budget.
    crispasr_max_concurrency: int = 1

    # -- M5 live transcription -----------------------------------------
    # Limits are explicit backpressure, not performance promises. See
    # docs/m5_plan.md and ADR 0016..0018.
    live_max_sessions: int = 2
    live_session_timeout_s: float = 3600.0
    live_hello_timeout_s: float = 5.0
    live_ticket_ttl_s: float = 30.0
    live_max_pending_tickets: int = 128
    live_max_tickets_per_principal: int = 8
    live_max_consumed_tickets: int = 256
    live_max_pending_connections: int = 16
    live_min_frame_ms: int = 20
    live_max_frame_ms: int = 200
    live_buffer_seconds: float = 30.0
    live_max_segment_queue: int = 4
    live_max_event_queue: int = 1024
    live_max_critical_event_queue: int = 256
    live_send_timeout_s: float = 5.0
    live_max_control_bytes: int = 65536
    live_ws_max_message_bytes: int = 1024 * 1024
    live_max_frame_bytes: int = 65536
    live_partial_interval_ms: int = 1200
    live_partials_default: bool = False
    live_segment_max_s: float = 25.0
    live_overload_grace_s: float = 15.0
    # VAD selection: "energy" (default) or the optional "silero" adapter.
    live_vad: str = "energy"
    live_silero_model: Path | None = None
    live_silero_threshold: float = 0.5
    # Energy VAD thresholds; see ADR 0017.
    live_vad_threshold: float = 0.006
    live_vad_noise_floor: float = 0.0025
    live_vad_noise_ratio: float = 3.0
    live_vad_min_speech_ms: int = 120
    live_vad_min_silence_ms: int = 500
    live_vad_pre_roll_ms: int = 300
    live_vad_post_roll_ms: int = 300
    # Comma-separated scheme://host:port list. Empty allows same-origin and
    # non-browser clients with no Origin header.
    live_allowed_origins: str = ""
    # Comma-separated IPs/CIDRs allowed to supply X-Forwarded-Proto/Host.
    # Forwarded headers from any other peer are ignored.
    trusted_proxies: str = ""

    # -- M6 derived analysis -------------------------------------------
    # Derived jobs (diarization, LLM) have their own lifecycle and budget; see
    # ADR 0022. They never acquire an ASR engine slot.
    analysis_concurrency: int = 2
    analysis_timeout_s: float = 900.0
    # Admission and fairness (M6.7). ``analysis_max_pending`` bounds queued
    # derived jobs; ``analysis_max_active`` bounds running ones (0 = the sum of
    # the per-kind worker counts). A low-priority job gains one effective
    # priority step per ``analysis_aging_interval_s``. The bonus must exceed the
    # -10..10 span so it cannot starve (M6-R24); the minimum is enforced below.
    analysis_max_pending: int = 64
    analysis_max_active: int = 0
    analysis_aging_interval_s: float = 60.0
    analysis_aging_max_bonus: int = MIN_AGING_BONUS
    diarization_backend: str = "none"
    diarization_segmentation_model: Path | None = None
    diarization_embedding_model: Path | None = None
    diarization_max_speakers: int = 8
    # The ASR four-hour limit is not automatically safe for a diarizer: PCM is
    # held in memory and the speaker model adds its own working set.
    diarization_max_duration_s: float = 3600.0
    diarization_segmentation_license: str = "see model card"
    diarization_embedding_license: str = "see model card"

    # OpenAI-compatible chat completions endpoint. Empty disables the feature;
    # it is never enabled implicitly. Remote endpoints need an explicit opt-in.
    llm_base_url: str = ""
    llm_model: str = ""
    llm_nan_api_key_env: str = "NAN_API_KEY"
    llm_api_key_env: str = "VOXMANCER_LLM_API_KEY"
    llm_timeout_s: float = 120.0
    llm_max_context_tokens: int = 8192
    llm_max_output_tokens: int = 2048
    llm_temperature: float = 0.0
    llm_concurrency: int = 1
    llm_allow_remote: bool = False
    llm_json_mode: bool = True
    llm_max_retries: int = 1
    # Environment proxies are ignored by default (trust_env=False). Setting an
    # explicit proxy is the only way to route the request through one.
    llm_proxy_url: str = ""

    # Batches (M6.3); the scheduler orders by priority, then FIFO.
    batch_max_jobs: int = 500
    export_max_templates: int = 100

    @field_validator(
        "max_upload_bytes",
        "max_multipart_overhead_bytes",
        "max_pending_jobs",
        "max_concurrent_jobs",
        "auth_max_concurrent_ops",
        "crispasr_max_concurrency",
        "live_max_sessions",
        "live_max_pending_tickets",
        "live_max_tickets_per_principal",
        "live_max_consumed_tickets",
        "live_max_pending_connections",
        "live_min_frame_ms",
        "live_max_frame_ms",
        "live_max_segment_queue",
        "live_max_event_queue",
        "live_max_critical_event_queue",
        "live_max_control_bytes",
        "live_ws_max_message_bytes",
        "live_max_frame_bytes",
        "live_partial_interval_ms",
        "live_vad_min_speech_ms",
        "live_vad_min_silence_ms",
        "live_vad_pre_roll_ms",
        "live_vad_post_roll_ms",
        "analysis_concurrency",
        "diarization_max_speakers",
        "analysis_max_pending",
        "llm_max_context_tokens",
        "llm_max_output_tokens",
        "llm_concurrency",
        "batch_max_jobs",
        "export_max_templates",
    )
    @classmethod
    def _positive_int(cls, value: int) -> int:
        if value <= 0:
            raise ValueError("must be positive")
        return value

    @field_validator("analysis_max_active")
    @classmethod
    def _non_negative_analysis(cls, value: int) -> int:
        if value < 0:
            raise ValueError("must be zero or positive")
        return value

    @field_validator("analysis_aging_max_bonus", "job_aging_max_bonus")
    @classmethod
    def _aging_bonus_prevents_starvation(cls, value: int) -> int:
        if value < MIN_AGING_BONUS:
            raise ValueError(
                f"must be at least {MIN_AGING_BONUS} so the lowest priority can "
                "outrank a stream of highest-priority work"
            )
        return value

    @field_validator("max_concurrent_inference")
    @classmethod
    def _non_negative_inference(cls, value: int) -> int:
        if value < 0:
            raise ValueError("must be zero or positive")
        return value

    @field_validator("llm_max_retries")
    @classmethod
    def _non_negative_retries(cls, value: int) -> int:
        if value < 0:
            raise ValueError("must be zero or positive")
        return value

    @field_validator("llm_temperature")
    @classmethod
    def _temperature(cls, value: float) -> float:
        if not 0.0 <= value <= 2.0:
            raise ValueError("llm_temperature must be between 0 and 2")
        return value

    @field_validator(
        "max_duration_s",
        "inference_timeout_s",
        "request_timeout_s",
        "shutdown_timeout_s",
        "memory_probe_interval_s",
        "live_session_timeout_s",
        "live_hello_timeout_s",
        "live_ticket_ttl_s",
        "live_send_timeout_s",
        "live_buffer_seconds",
        "live_segment_max_s",
        "live_overload_grace_s",
        "live_vad_threshold",
        "live_vad_noise_floor",
        "live_vad_noise_ratio",
        "live_silero_threshold",
        "analysis_timeout_s",
        "llm_timeout_s",
        "diarization_max_duration_s",
        "analysis_aging_interval_s",
        "job_aging_interval_s",
    )
    @classmethod
    def _positive_float(cls, value: float) -> float:
        if value <= 0:
            raise ValueError("must be positive")
        return value

    @field_validator("retention_audio_s", "retention_transcript_s", "retention_artifact_s")
    @classmethod
    def _non_negative(cls, value: int) -> int:
        if value < 0:
            raise ValueError("must be zero or positive")
        return value

    @field_validator("live_vad")
    @classmethod
    def _vad_kind(cls, value: str) -> str:
        if value not in {"energy", "silero"}:
            raise ValueError("live_vad must be 'energy' or 'silero'")
        return value

    @field_validator("diarization_backend")
    @classmethod
    def _diarization_kind(cls, value: str) -> str:
        if value not in {"none", "sherpa-onnx", "sherpa", "fake"}:
            raise ValueError("diarization_backend must be 'none', 'sherpa-onnx' or 'fake'")
        return value

    @model_validator(mode="after")
    def _silero_model(self) -> Settings:
        if self.live_vad == "silero" and self.live_silero_model is None:
            raise ValueError("live_vad=silero requires live_silero_model")
        return self

    @model_validator(mode="after")
    def _auth_policy(self) -> Settings:
        if not is_loopback(self.host) and self.auth_required is False:
            raise ValueError(
                "auth_required=false is only allowed when bound to loopback; "
                "refusing to start an unauthenticated network service"
            )
        return self

    @property
    def auth_is_required(self) -> bool:
        if self.auth_required is not None:
            return self.auth_required
        return not is_loopback(self.host)

    @property
    def live_allowed_origin_list(self) -> tuple[str, ...]:
        return tuple(
            part.strip().rstrip("/")
            for part in self.live_allowed_origins.split(",")
            if part.strip()
        )

    @property
    def trusted_proxy_list(self) -> tuple[str, ...]:
        return tuple(part.strip() for part in self.trusted_proxies.split(",") if part.strip())

    @property
    def inference_concurrency_limit(self) -> int:
        """Effective global engine-call budget (0 delegates to max jobs)."""
        return max(1, self.max_concurrent_inference or self.max_concurrent_jobs)

    @property
    def llm_enabled(self) -> bool:
        """An LLM endpoint is only used when explicitly configured."""
        return bool(self.llm_base_url.strip() and self.llm_model.strip())

    @property
    def diarization_enabled(self) -> bool:
        if self.diarization_backend == "fake":
            return True
        return (
            self.diarization_backend in {"sherpa", "sherpa-onnx"}
            and self.diarization_segmentation_model is not None
            and self.diarization_embedding_model is not None
        )

    @property
    def database_url(self) -> str:
        return f"sqlite+aiosqlite:///{self.data_dir / 'voxmancer.db'}"

    @property
    def max_body_bytes(self) -> int:
        """Multipart body budget: file limit plus framing overhead."""
        return self.max_upload_bytes + self.max_multipart_overhead_bytes

    @property
    def sync_database_url(self) -> str:
        return f"sqlite:///{self.data_dir / 'voxmancer.db'}"

    @property
    def audio_dir(self) -> Path:
        return self.data_dir / "audio"

    @property
    def work_dir(self) -> Path:
        return self.data_dir / "work"

    @property
    def artifact_dir(self) -> Path:
        return self.data_dir / "artifacts"

    @property
    def tmp_dir(self) -> Path:
        return self.data_dir / "tmp"

    def ensure_dirs(self) -> None:
        for path in (self.data_dir, self.audio_dir, self.work_dir, self.artifact_dir, self.tmp_dir):
            path.mkdir(parents=True, exist_ok=True, mode=0o700)
            try:
                path.chmod(0o700)
            except OSError:
                pass


def get_settings() -> Settings:
    return Settings()


__all__ = ["Settings", "get_settings", "is_loopback", "LOOPBACK_HOSTS", "Field"]
