from __future__ import annotations

import hashlib
import json
import random
import sys
from pathlib import Path
from typing import Any

import pytest

BENCH_DIR = Path(__file__).resolve().parents[2] / "tools" / "bench"
sys.path.insert(0, str(BENCH_DIR))

import m4  # noqa: E402
from scoring import cer as score_cer  # noqa: E402
from scoring import wer as score_wer  # noqa: E402

from voxmancer.models import (  # noqa: E402
    EngineError,
    EngineInfo,
    TranscriptionResult,
    WordTimestampsInfo,
)

# --------------------------------------------------------------------------- #
# Fixtures and helpers
# --------------------------------------------------------------------------- #


class FakeEngine:
    """Deterministic stand-in for CrispAsrEngine; never spawns a process."""

    def __init__(
        self,
        *,
        calls: list[str] | None = None,
        warmup_text: str = "texto de calentamiento",
        measured_text: str = "hola mundo",
        duration_s: float = 6.0,
        engine_seconds: float | None = 1.5,
        wall_seconds: float = 2.0,
        fail_on: Any = None,
    ) -> None:
        self.id = "crispasr-cli"
        self.model_id = "nano"
        self.binary: Path | None = None
        self.model_path = Path("fake.gguf")
        self.threads = 4
        self.last_engine_seconds: float | None = None
        self.last_wall_seconds: float | None = None
        self.calls = calls if calls is not None else []
        self.warmup_text = warmup_text
        self.measured_text = measured_text
        self.duration_s = duration_s
        self.engine_seconds = engine_seconds
        self.wall_seconds = wall_seconds
        self.fail_on = fail_on

    def version(self) -> str:
        return "fake-v1"

    def transcribe_controlled(
        self, request: Any, *, cancel_event: Any, timeout_s: float
    ) -> TranscriptionResult:
        index = len(self.calls)
        self.calls.append(request.audio_path.name)
        if self.fail_on is not None:
            error = self.fail_on(index)
            if error is not None:
                raise error
        text = self.warmup_text if index == 0 else self.measured_text
        self.last_engine_seconds = self.engine_seconds
        self.last_wall_seconds = self.wall_seconds
        return TranscriptionResult(
            text=text,
            language_requested="es",
            duration_s=self.duration_s,
            segments=[],
            engine=EngineInfo(id=self.id, version="fake-v1", model="nano", device="cpu"),
            word_timestamps=WordTimestampsInfo(
                supported=True, resolution_ms=10, source="boundary_head"
            ),
        )


def write_dataset(
    root: Path,
    entries: list[tuple[str, str, float]],
) -> tuple[Path, Path]:
    """Create audio blobs and a JSONL manifest; returns (manifest, audio_root)."""
    audio_root = root / "dataset"
    (audio_root / "clips").mkdir(parents=True)
    lines: list[str] = []
    for clip_id, reference, duration in entries:
        payload = f"audio-bytes-{clip_id}".encode()
        clip_path = audio_root / "clips" / f"{clip_id}.wav"
        clip_path.write_bytes(payload)
        lines.append(
            json.dumps(
                {
                    "clip_id": clip_id,
                    "audio_path": f"clips/{clip_id}.wav",
                    "audio_sha256": hashlib.sha256(payload).hexdigest(),
                    "duration_s": duration,
                    "reference": reference,
                    "license": "CC-BY-4.0",
                }
            )
        )
    manifest = root / "dataset_manifest.jsonl"
    manifest.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return manifest, audio_root


def make_config(
    tmp_path: Path,
    manifest: Path,
    audio_root: Path,
    **overrides: Any,
) -> m4.RunConfig:
    values: dict[str, Any] = {
        "manifest": manifest,
        "audio_root": audio_root,
        "experiment_id": "M4-TEST",
        "system": "S1",
        "model_label": "nano",
        "quant": "q8_0",
        "threads": 4,
        "language": "es",
        "warmups": 1,
        "reps": 2,
        "bootstrap": 200,
        "seed": 7,
        "out": tmp_path / "out",
        "run_id": "2026-01-01T00-00-00Z",
    }
    values.update(overrides)
    return m4.RunConfig(**values)


def run_dir_for(cfg: m4.RunConfig, run_id: str | None = None) -> Path:
    assert cfg.out is not None
    return cfg.out / (run_id or cfg.run_id or "")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


# --------------------------------------------------------------------------- #
# Manifest loading and audio verification
# --------------------------------------------------------------------------- #


def test_load_manifest_accepts_valid_rows(tmp_path: Path) -> None:
    manifest, _ = write_dataset(tmp_path, [("c1", "hola mundo", 6.0), ("c2", "uno dos", 4.0)])
    clips = m4.load_manifest(manifest)
    assert [clip["clip_id"] for clip in clips] == ["c1", "c2"]


def test_load_manifest_rejects_duplicate_clip_ids(tmp_path: Path) -> None:
    path = tmp_path / "manifest.jsonl"
    row = {
        "clip_id": "dup",
        "audio_path": "clips/dup.wav",
        "audio_sha256": "0" * 64,
        "duration_s": 1.0,
        "reference": "hola",
    }
    path.write_text(json.dumps(row) + "\n" + json.dumps(row) + "\n", encoding="utf-8")
    with pytest.raises(m4.BenchmarkError, match="duplicate clip_id") as info:
        m4.load_manifest(path)
    assert info.value.code == "manifest_duplicate_clip"


def test_load_manifest_rejects_missing_fields(tmp_path: Path) -> None:
    path = tmp_path / "manifest.jsonl"
    path.write_text(json.dumps({"clip_id": "c1"}) + "\n", encoding="utf-8")
    with pytest.raises(m4.BenchmarkError) as info:
        m4.load_manifest(path)
    assert info.value.code == "manifest_missing_field"


def test_load_manifest_rejects_invalid_json(tmp_path: Path) -> None:
    path = tmp_path / "manifest.jsonl"
    path.write_text("{not json}\n", encoding="utf-8")
    with pytest.raises(m4.BenchmarkError) as info:
        m4.load_manifest(path)
    assert info.value.code == "manifest_invalid_json"


def test_verify_clip_audio_matches(tmp_path: Path) -> None:
    manifest, audio_root = write_dataset(tmp_path, [("c1", "hola", 3.0)])
    clip = m4.load_manifest(manifest)[0]
    path, digest = m4.verify_clip_audio(clip, audio_root)
    assert path.is_file()
    assert digest == clip["audio_sha256"]


def test_verify_clip_audio_detects_mismatch(tmp_path: Path) -> None:
    manifest, audio_root = write_dataset(tmp_path, [("c1", "hola", 3.0)])
    clip = m4.load_manifest(manifest)[0]
    (audio_root / "clips" / "c1.wav").write_bytes(b"tampered")
    with pytest.raises(m4.BenchmarkError) as info:
        m4.verify_clip_audio(clip, audio_root)
    assert info.value.code == "audio_sha256_mismatch"


def test_verify_clip_audio_detects_missing_file(tmp_path: Path) -> None:
    manifest, audio_root = write_dataset(tmp_path, [("c1", "hola", 3.0)])
    clip = m4.load_manifest(manifest)[0]
    (audio_root / "clips" / "c1.wav").unlink()
    with pytest.raises(m4.BenchmarkError) as info:
        m4.verify_clip_audio(clip, audio_root)
    assert info.value.code == "audio_missing"


# --------------------------------------------------------------------------- #
# Run loop
# --------------------------------------------------------------------------- #


def test_warmups_are_discarded_and_reps_recorded(tmp_path: Path) -> None:
    manifest, audio_root = write_dataset(tmp_path, [("c1", "hola mundo", 6.0)])
    cfg = make_config(tmp_path, manifest, audio_root, warmups=1, reps=2)
    fake = FakeEngine()
    code = m4.run_experiment(cfg, engine_factory=lambda: fake)
    assert code == 0
    assert len(fake.calls) == 3  # 1 warmup + 2 measured
    records = read_jsonl(run_dir_for(cfg) / "results.jsonl")
    assert [record["rep"] for record in records] == [1, 2]
    assert [record["run_kind"] for record in records] == ["cold", "cold"]
    assert all(record["text"] == "hola mundo" for record in records)
    assert records[0]["cold_start_s"] is not None
    assert records[1]["cold_start_s"] is not None
    assert records[0]["process_time_s"] == 1.5
    assert records[0]["wall_time_s"] == 2.0
    assert records[0]["rtf"] == pytest.approx(0.25)
    assert records[0]["run_kind"] == "cold"


def test_failed_clip_is_recorded_and_run_continues(tmp_path: Path) -> None:
    manifest, audio_root = write_dataset(
        tmp_path, [("good", "hola mundo", 6.0), ("bad", "uno dos", 4.0)]
    )
    (audio_root / "clips" / "bad.wav").write_bytes(b"corrupted")
    cfg = make_config(tmp_path, manifest, audio_root, warmups=0, reps=1)
    fake = FakeEngine()
    code = m4.run_experiment(cfg, engine_factory=lambda: fake)
    assert code == 0  # failures are recorded, the manifest is not aborted
    records = read_jsonl(run_dir_for(cfg) / "results.jsonl")
    assert len(records) == 2
    assert records[0]["clip_id"] == "good"
    assert records[0]["status"] == "ok"
    assert records[1]["clip_id"] == "bad"
    assert records[1]["status"] == "failed"
    assert records[1]["error_code"] == "audio_sha256_mismatch"
    assert records[1]["error_reason"]
    assert len(fake.calls) == 1  # only the good clip reached the engine
    summary = json.loads((run_dir_for(cfg) / "summary.json").read_text(encoding="utf-8"))
    assert summary["failures"]["count"] == 1
    assert summary["failures"]["by_code"] == {"audio_sha256_mismatch": 1}


def test_engine_error_is_recorded_and_run_continues(tmp_path: Path) -> None:
    manifest, audio_root = write_dataset(tmp_path, [("c1", "hola mundo", 6.0)])
    cfg = make_config(tmp_path, manifest, audio_root, warmups=0, reps=2)
    fake = FakeEngine(fail_on=lambda index: EngineError("boom") if index == 1 else None)
    code = m4.run_experiment(cfg, engine_factory=lambda: fake)
    assert code == 0
    records = read_jsonl(run_dir_for(cfg) / "results.jsonl")
    assert [record["status"] for record in records] == ["ok", "failed"]
    assert records[1]["error_code"] == "engine_error"
    assert records[1]["error_reason"] == "boom"


def test_resume_skips_completed_pairs(tmp_path: Path) -> None:
    manifest, audio_root = write_dataset(tmp_path, [("c1", "hola mundo", 6.0)])
    cfg = make_config(tmp_path, manifest, audio_root, warmups=1, reps=2)
    calls: list[str] = []
    fake = FakeEngine(calls=calls)
    m4.run_experiment(cfg, engine_factory=lambda: fake)
    first = read_jsonl(run_dir_for(cfg) / "results.jsonl")
    assert len(calls) == 3

    resume_cfg = make_config(tmp_path, manifest, audio_root, warmups=1, reps=2, resume=True)
    m4.run_experiment(resume_cfg, engine_factory=lambda: fake)
    assert len(calls) == 3  # no new engine calls
    assert read_jsonl(run_dir_for(cfg) / "results.jsonl") == first


def test_refuses_to_overwrite_without_resume_or_force(tmp_path: Path) -> None:
    manifest, audio_root = write_dataset(tmp_path, [("c1", "hola mundo", 6.0)])
    cfg = make_config(tmp_path, manifest, audio_root)
    fake = FakeEngine()
    m4.run_experiment(cfg, engine_factory=lambda: fake)
    with pytest.raises(m4.BenchmarkError) as info:
        m4.run_experiment(cfg, engine_factory=lambda: fake)
    assert info.value.code == "run_dir_not_empty"


# --------------------------------------------------------------------------- #
# Bootstrap and micro scoring
# --------------------------------------------------------------------------- #


def _sample(clip_id: str, errors: int, tokens: int) -> m4.ScoreSample:
    return m4.ScoreSample(
        clip_id=clip_id,
        errors=errors,
        ref_tokens=tokens,
        char_errors=errors * 3,
        ref_chars=tokens * 5,
    )


def test_bootstrap_is_deterministic_and_ordered() -> None:
    samples = [_sample("a", 1, 10), _sample("b", 0, 10), _sample("c", 2, 10), _sample("d", 0, 10)]
    first = m4.bootstrap_ci(samples, resamples=300, rng=random.Random(42))
    second = m4.bootstrap_ci(samples, resamples=300, rng=random.Random(42))
    assert first == second
    assert first["ci_low"] <= first["ci_high"]
    assert first["ci_low"] <= first["point"] <= first["ci_high"]
    assert first["resamples"] == 300


def test_bootstrap_uniform_sample_collapses_to_the_point() -> None:
    samples = [_sample(clip_id, 1, 10) for clip_id in ("a", "b", "c")]
    result = m4.bootstrap_ci(samples, resamples=100, rng=random.Random(1))
    assert result["ci_low"] == pytest.approx(0.1)
    assert result["ci_high"] == pytest.approx(0.1)


def test_paired_bootstrap_sign() -> None:
    a = [_sample("a", 2, 10), _sample("b", 2, 10), _sample("c", 1, 10)]
    b = [_sample("a", 0, 10), _sample("b", 0, 10), _sample("c", 0, 10)]
    forward = m4.paired_bootstrap(a, b, resamples=200, rng=random.Random(5))
    backward = m4.paired_bootstrap(b, a, resamples=200, rng=random.Random(5))
    assert forward["point"] > 0
    assert forward["ci_low"] > 0
    assert forward["conclusion"] == "A tiene mayor tasa de error"
    assert backward["point"] < 0
    assert backward["ci_high"] < 0
    assert backward["conclusion"] == "B tiene mayor tasa de error"


def test_paired_bootstrap_reports_no_difference_when_ci_crosses_zero() -> None:
    a = [_sample("a", 1, 10), _sample("b", 0, 10)]
    b = [_sample("a", 0, 10), _sample("b", 1, 10)]
    result = m4.paired_bootstrap(a, b, resamples=200, rng=random.Random(9))
    assert result["ci_low"] <= 0 <= result["ci_high"]
    assert result["conclusion"] == "sin diferencia demostrable"


def test_micro_wer_and_cer_aggregation() -> None:
    records = [
        {
            "status": "ok",
            "clip_id": "c1",
            "reference": "hola mundo",
            "text": "hola mando",
        },
        {
            "status": "ok",
            "clip_id": "c2",
            "reference": "uno dos tres",
            "text": "uno dos",
        },
    ]
    samples = m4.score_samples(records)
    assert [sample.clip_id for sample in samples] == ["c1", "c2"]
    expected_wer = (
        score_wer("hola mundo", "hola mando") * 2 + score_wer("uno dos tres", "uno dos") * 3
    ) / 5
    expected_cer = (
        score_cer("hola mundo", "hola mando") * len("holamundo")
        + score_cer("uno dos tres", "uno dos") * len("unodostres")
    ) / (len("holamundo") + len("unodostres"))
    assert m4._micro(samples, "errors", "ref_tokens") == pytest.approx(expected_wer)
    assert m4._micro(samples, "char_errors", "ref_chars") == pytest.approx(expected_cer)


# --------------------------------------------------------------------------- #
# Fingerprint and dry run
# --------------------------------------------------------------------------- #


def _walk_keys(value: Any) -> list[str]:
    keys: list[str] = []
    if isinstance(value, dict):
        for key, item in value.items():
            keys.append(str(key))
            keys.extend(_walk_keys(item))
    elif isinstance(value, list):
        for item in value:
            keys.extend(_walk_keys(item))
    return keys


def test_fingerprint_is_honest_and_has_no_secrets(tmp_path: Path) -> None:
    manifest, audio_root = write_dataset(tmp_path, [("c1", "hola", 3.0)])
    cfg = make_config(tmp_path, manifest, audio_root)
    engine = FakeEngine()
    fingerprint = m4.build_fingerprint(
        cfg,
        engine,
        manifest_sha256="a" * 64,
        clips=m4.load_manifest(manifest),
        run_id=cfg.run_id or "run",
        argv=["tools/bench/m4.py", "--experiment-id", "M4-TEST"],
    )
    gpu = fingerprint["gpu"][0]
    assert gpu["available"] is False
    assert gpu["reason"] in {
        "no_device",
        "not_supported",
        "no_permission",
        "timeout",
        "provider_error",
        "not_configured",
    }
    assert fingerprint["engine"]["binary_sha256"] is None
    assert fingerprint["model"]["sha256"] is None
    assert fingerprint["dataset"]["manifest_sha256"] == "a" * 64
    assert fingerprint["host"]["cpu"]
    forbidden = ("secret", "token", "password", "api_key", "apikey", "credential")
    for key in _walk_keys(fingerprint):
        assert not any(word in key.lower() for word in forbidden), key


def test_dry_run_writes_nothing(tmp_path: Path) -> None:
    manifest, audio_root = write_dataset(tmp_path, [("c1", "hola", 3.0)])
    cfg = make_config(tmp_path, manifest, audio_root, dry_run=True)
    fake = FakeEngine()
    code = m4.run_experiment(cfg, engine_factory=lambda: fake)
    assert code == 0
    assert fake.calls == []
    assert not (tmp_path / "out").exists()


def test_limit_restricts_the_clip_subset(tmp_path: Path) -> None:
    manifest, audio_root = write_dataset(tmp_path, [("c1", "hola", 3.0), ("c2", "mundo", 3.0)])
    cfg = make_config(tmp_path, manifest, audio_root, warmups=0, reps=1, limit=1)
    fake = FakeEngine()
    m4.run_experiment(cfg, engine_factory=lambda: fake)
    records = read_jsonl(run_dir_for(cfg) / "results.jsonl")
    assert [record["clip_id"] for record in records] == ["c1"]
