"""Tests for the FLEURS es_419 evaluation subset builder (M4-A / D-01).

The selection tests run on synthetic row metadata only: no pyarrow and no parquet.
The end-to-end test writes tiny synthetic WAVs and needs ffprobe, so it skips when
the system ffprobe is missing.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import struct
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "datasets"))

from build_fleurs_eval import (  # noqa: E402
    BUCKET_ORDER,
    ClipRow,
    DatasetError,
    RowInfo,
    build_from_rows,
    duration_bucket,
    inspect_wav,
    normalize_reference,
    select_rows,
    sha256_bytes,
)

requires_ffprobe = pytest.mark.skipif(shutil.which("ffprobe") is None, reason="ffprobe is required")
integration = pytest.mark.integration


def synthetic_rows(count: int = 60) -> list[RowInfo]:
    """Metadata covering three duration buckets and both genders."""
    rows: list[RowInfo] = []
    for index in range(count):
        base = (5.0, 10.0, 20.0)[index % 3]
        rows.append(
            RowInfo(
                source_row=index,
                source_id=f"clip-{index:03d}",
                duration_s=base + (index // 3) * 0.01,
                gender=("male", "female")[index % 2],
            )
        )
    return rows


def wav_bytes(
    *,
    sample_rate: int = 16_000,
    channels: int = 1,
    bits_per_sample: int = 32,
    audio_format: int = 3,
    num_samples: int = 1_600,
) -> bytes:
    """Build a minimal RIFF/WAVE payload without touching the filesystem."""
    block_align = channels * bits_per_sample // 8
    payload = b"\x00" * (num_samples * block_align)
    fmt = struct.pack(
        "<HHIIHH",
        audio_format,
        channels,
        sample_rate,
        sample_rate * block_align,
        block_align,
        bits_per_sample,
    )
    chunks = b"fmt " + struct.pack("<I", len(fmt)) + fmt
    chunks += b"data" + struct.pack("<I", len(payload)) + payload
    return b"RIFF" + struct.pack("<I", 4 + len(chunks)) + b"WAVE" + chunks


# --- selection ------------------------------------------------------------


def test_selection_is_deterministic_for_the_same_seed() -> None:
    rows = synthetic_rows()
    first = select_rows(rows, count=30, seed=20261210)
    second = select_rows(list(reversed(rows)), count=30, seed=20261210)
    assert [row.source_row for row in first] == [row.source_row for row in second]


def test_selection_changes_with_the_seed() -> None:
    rows = synthetic_rows()
    first = {row.source_row for row in select_rows(rows, count=30, seed=1)}
    second = {row.source_row for row in select_rows(rows, count=30, seed=2)}
    assert first != second


def test_selection_returns_exactly_count_unique_rows() -> None:
    rows = synthetic_rows()
    selected = select_rows(rows, count=30, seed=7)
    assert len(selected) == 30
    assert len({row.source_row for row in selected}) == 30


def test_selection_covers_every_duration_bucket_and_gender() -> None:
    selected = select_rows(synthetic_rows(), count=30, seed=7)
    buckets = {bucket: 0 for bucket in BUCKET_ORDER}
    genders: dict[str, set[str]] = {bucket: set() for bucket in BUCKET_ORDER}
    for row in selected:
        bucket = duration_bucket(row.duration_s)
        buckets[bucket] += 1
        genders[bucket].add(row.gender)
    assert all(count > 0 for count in buckets.values())
    assert all(present == {"male", "female"} for present in genders.values())


def test_selection_order_follows_bucket_then_source_id() -> None:
    selected = select_rows(synthetic_rows(), count=30, seed=7)
    keys = [
        (BUCKET_ORDER.index(duration_bucket(row.duration_s)), row.source_id) for row in selected
    ]
    assert keys == sorted(keys)


def test_selection_rejects_a_count_below_the_minimum() -> None:
    with pytest.raises(DatasetError, match="count must be >= 30"):
        select_rows(synthetic_rows(), count=29, seed=7)


def test_selection_rejects_a_count_above_the_pool() -> None:
    with pytest.raises(DatasetError, match="exceeds"):
        select_rows(synthetic_rows(count=40), count=41, seed=7)


def test_selection_rejects_duplicate_source_rows() -> None:
    rows = synthetic_rows()
    rows.append(rows[0])
    with pytest.raises(DatasetError, match="duplicate source row"):
        select_rows(rows, count=30, seed=7)


@pytest.mark.parametrize(
    ("duration_s", "bucket"),
    [
        (5.0, "short"),
        (8.0, "short"),
        (8.001, "medium"),
        (15.0, "medium"),
        (15.001, "long"),
        (26.0, "long"),
    ],
)
def test_duration_bucket_boundaries(duration_s: float, bucket: str) -> None:
    assert duration_bucket(duration_s) == bucket


# --- helpers --------------------------------------------------------------


def test_normalize_reference_keeps_diacritics_and_drops_punctuation() -> None:
    assert normalize_reference("¡Hola, señor! ¿Qué tal?") == "hola señor qué tal"


def test_sha256_bytes_matches_hashlib() -> None:
    payload = b"voxmancer"
    assert sha256_bytes(payload) == hashlib.sha256(payload).hexdigest()


def test_inspect_wav_accepts_float32_fleurs_style() -> None:
    info = inspect_wav(wav_bytes(audio_format=3, bits_per_sample=32, num_samples=16_000))
    assert info.sample_rate_hz == 16_000
    assert info.channels == 1
    assert info.bits_per_sample == 32
    assert info.duration_s == pytest.approx(1.0)


def test_inspect_wav_accepts_pcm16() -> None:
    info = inspect_wav(wav_bytes(audio_format=1, bits_per_sample=16, num_samples=8_000))
    assert info.bits_per_sample == 16
    assert info.duration_s == pytest.approx(0.5)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"sample_rate": 8_000}, "16000 Hz"),
        ({"channels": 2}, "mono"),
        ({"audio_format": 1, "bits_per_sample": 8}, "8-bit"),
        ({"audio_format": 6, "bits_per_sample": 8}, "neither integer PCM"),
    ],
)
def test_inspect_wav_rejects_unsupported_audio(kwargs: dict[str, int], message: str) -> None:
    with pytest.raises(DatasetError, match=message):
        inspect_wav(wav_bytes(**kwargs))


def test_inspect_wav_rejects_non_riff_payloads() -> None:
    with pytest.raises(DatasetError, match="RIFF/WAVE"):
        inspect_wav(b"not a wav file at all")


# --- end to end -----------------------------------------------------------


def clip_rows(count: int = 30) -> list[ClipRow]:
    rows: list[ClipRow] = []
    for index, info in enumerate(synthetic_rows(count)):
        num_samples = int(round(info.duration_s * 16_000))
        rows.append(
            ClipRow(
                info=info,
                sentence_id=1_000 + index,
                transcription=f"transcripcion sintetica {index}",
                raw_transcription=f"Transcripción sintética {index}.",
                language="Spanish",
                audio_bytes=wav_bytes(audio_format=1, bits_per_sample=16, num_samples=num_samples),
            )
        )
    return rows


def read_manifest(path: Path) -> list[dict[str, object]]:
    lines = path.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines]


def test_build_dry_run_writes_nothing(tmp_path: Path) -> None:
    summary = build_from_rows(
        clip_rows(),
        out_dir=tmp_path / "dataset",
        manifest_path=tmp_path / "dataset" / "dataset_manifest.jsonl",
        summary_path=tmp_path / "dataset" / "dataset_summary.json",
        count=30,
        seed=7,
        dry_run=True,
    )
    assert summary["dry_run"] is True
    assert summary["count"] == 30
    assert not (tmp_path / "dataset").exists()


@integration
@requires_ffprobe
def test_build_writes_clips_manifest_and_summary(tmp_path: Path) -> None:
    out_dir = tmp_path / "dataset"
    manifest_path = out_dir / "dataset_manifest.jsonl"
    summary_path = out_dir / "dataset_summary.json"

    summary = build_from_rows(
        clip_rows(),
        out_dir=out_dir,
        manifest_path=manifest_path,
        summary_path=summary_path,
        count=30,
        seed=7,
        command="python tools/datasets/build_fleurs_eval.py --count 30 --seed 7",
        source_info={"file": "es_test.parquet", "sha256": "0" * 64},
    )

    records = read_manifest(manifest_path)
    assert len(records) == 30
    assert [record["clip_id"] for record in records] == [
        f"fleurs-es-{position:04d}" for position in range(1, 31)
    ]

    for record in records:
        clip_path = out_dir / str(record["audio_path"])
        assert clip_path.is_file()
        assert record["audio_path"] == f"clips/{record['clip_id']}.wav"
        assert str(record["audio_path"]).startswith("clips/fleurs-es-")
        assert record["audio_sha256"] == sha256_bytes(clip_path.read_bytes())
        assert record["source"] == "google/fleurs"
        assert record["source_config"] == "es_419"
        assert record["source_split"] == "test"
        assert record["license"] == "CC-BY-4.0"
        assert record["synthetic"] is False
        assert record["domain"] == "general-read"
        assert record["sample_rate_hz"] == 16_000
        assert record["channels"] == 1
        assert record["duration_bucket"] in BUCKET_ORDER
        assert record["gender"] in {"male", "female"}
        assert record["reference"] == normalize_reference(str(record["reference_raw"]))
        assert record["review"]["status"] == "source-reference"
        assert record["review"]["reviewer"] is None

    assert summary["clips"] == 30
    assert set(summary["duration_buckets"]) == set(BUCKET_ORDER)
    assert sum(summary["duration_buckets"].values()) == 30
    assert summary["genders"] == {"male": 15, "female": 15}
    assert summary["license"] == "CC-BY-4.0"
    assert summary["selection"]["seed"] == 7
    assert summary["manifest"]["sha256"] == sha256_bytes(manifest_path.read_bytes())
    assert summary["duration_s"]["min"] <= summary["duration_s"]["median"]
    assert summary["duration_s"]["median"] <= summary["duration_s"]["max"]
    assert summary_path.is_file()
    assert json.loads(summary_path.read_text(encoding="utf-8"))["clips"] == 30


@integration
@requires_ffprobe
def test_build_is_reproducible_for_the_same_seed(tmp_path: Path) -> None:
    def build(name: str) -> bytes:
        out_dir = tmp_path / name
        build_from_rows(
            list(reversed(clip_rows())),
            out_dir=out_dir,
            manifest_path=out_dir / "dataset_manifest.jsonl",
            summary_path=out_dir / "dataset_summary.json",
            count=30,
            seed=7,
        )
        return (out_dir / "dataset_manifest.jsonl").read_bytes()

    assert build("first") == build("second")


@integration
@requires_ffprobe
def test_build_refuses_to_overwrite_existing_clips(tmp_path: Path) -> None:
    out_dir = tmp_path / "dataset"

    def build() -> None:
        build_from_rows(
            clip_rows(),
            out_dir=out_dir,
            manifest_path=out_dir / "dataset_manifest.jsonl",
            summary_path=out_dir / "dataset_summary.json",
            count=30,
            seed=7,
        )

    build()
    with pytest.raises(DatasetError, match="--force"):
        build()
