#!/usr/bin/env python3
"""Build the reproducible FLEURS ``es_419`` evaluation subset for M4-A (D-01).

M1 scored five hand-picked FLEURS clips, which is too small for stable WER
numbers. M4 needs a larger general-Spanish sample whose rows can be reproduced
from the public source plus two numbers: the requested count and the seed. This
tool produces that sample, writes the clips and a JSONL manifest with hashes and
source references, and never copies the parquet or the audio into the repository.

Selection algorithm (deterministic, stratified)
-----------------------------------------------
1. Every parquet row becomes a :class:`RowInfo` (source row, source id, duration
   from ``num_samples`` at 16 kHz, gender). Rows are sorted by
   ``(source_id, source_row)``: a stable order that does not depend on parquet
   reader internals.
2. Durations are bucketed as ``short`` <= 8 s, ``medium`` 8-15 s and ``long``
   > 15 s.
3. The requested ``count`` is dealt round-robin over the three duration buckets
   (balanced quotas capped by each bucket's capacity), then over the genders
   present in each bucket. Every duration bucket and both genders are represented
   as evenly as the source allows.
4. Inside each ``(bucket, gender)`` stratum the pre-sorted rows are shuffled with
   ``random.Random(seed)`` and the first ``quota`` rows are taken. Strata are
   disjoint, so no clip repeats; the same seed always yields the same rows, a
   different seed yields a different sample.
5. Selected clips are numbered ``fleurs-es-0001`` ... ``fleurs-es-NNNN`` in
   ``(bucket, source_id, source_row)`` order, so a rebuild with the same seed
   assigns the same ids.

Audio is embedded in the parquet as WAV bytes. The tool verifies RIFF/WAVE, 16 kHz,
mono and a supported sample format (16-bit PCM or 32-bit IEEE float, which is what
FLEURS stores) with a ``data`` chunk consistent with ``num_samples`` before writing;
it fails with a clear message instead of silently transcoding. Bytes are written
verbatim. Duration, sample rate, channels and codec are measured again with ffprobe
on the written file, and the SHA-256 is computed over the exact bytes stored.

``pyarrow`` is imported lazily and is **not** a project dependency: it is only
needed by this tool, on the machine that owns the source parquet.

Usage::

    python tools/datasets/build_fleurs_eval.py \\
      --parquet /tmp/opencode/voxmancer-m1/es_test.parquet \\
      --out /tmp/opencode/voxmancer-m4/dataset \\
      --manifest /tmp/opencode/voxmancer-m4/dataset/dataset_manifest.jsonl \\
      --summary /tmp/opencode/voxmancer-m4/dataset/dataset_summary.json \\
      --count 40 --seed 20261210

The manifest ``audio_path`` values are relative paths (``clips/...``), resolved
against the manifest's parent directory at build time. The manifest and summary
are small and safe to commit; the WAVs are not.
"""

from __future__ import annotations

import argparse
import hashlib
import importlib
import json
import random
import shlex
import shutil
import statistics
import sys
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT / "src") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "src"))
if str(REPO_ROOT / "tools" / "bench") not in sys.path:
    sys.path.insert(0, str(REPO_ROOT / "tools" / "bench"))

from scoring import normalize  # noqa: E402

from voxmancer.audio.probe import probe  # noqa: E402
from voxmancer.models import VoxmancerError  # noqa: E402

SOURCE = "google/fleurs"
SOURCE_CONFIG = "es_419"
SOURCE_SPLIT = "test"
LICENSE = "CC-BY-4.0"
DOMAIN = "general-read"
EXPECTED_SAMPLE_RATE_HZ = 16_000
EXPECTED_CHANNELS = 1
# WAVE format tag -> bits per sample accepted without transcoding. FLEURS stores
# float32; plain 16-bit PCM is accepted too. Anything else fails instead of being
# silently converted.
_WAV_SAMPLE_BITS: dict[int, int] = {1: 16, 3: 32}
SHORT_MAX_S = 8.0
MEDIUM_MAX_S = 15.0
BUCKET_ORDER: tuple[str, ...] = ("short", "medium", "long")
GENDERS: tuple[str, ...] = ("male", "female", "other", "unknown")
MIN_COUNT = 30
DEFAULT_COUNT = 40
DEFAULT_SEED = 20261210
REVIEW = {
    "status": "source-reference",
    "reviewer": None,
    "notes": "FLEURS transcription; not manually re-reviewed",
}


class DatasetError(RuntimeError):
    """Raised when the subset cannot be built as specified."""


@dataclass(frozen=True)
class RowInfo:
    """Selection-relevant metadata for one parquet row."""

    source_row: int
    source_id: str
    duration_s: float
    gender: str


@dataclass(frozen=True)
class ClipMeta:
    """A parquet row without its audio payload."""

    info: RowInfo
    sentence_id: int
    transcription: str
    raw_transcription: str
    language: str


@dataclass(frozen=True)
class ClipRow:
    """A selected row together with the WAV bytes embedded in the parquet."""

    info: RowInfo
    sentence_id: int
    transcription: str
    raw_transcription: str
    language: str
    audio_bytes: bytes


@dataclass(frozen=True)
class WavInfo:
    """What the RIFF header promises about the payload."""

    audio_format: int
    channels: int
    sample_rate_hz: int
    bits_per_sample: int
    data_bytes: int
    duration_s: float


def duration_bucket(duration_s: float) -> str:
    """Classify a clip duration into ``short`` / ``medium`` / ``long``."""
    if duration_s <= SHORT_MAX_S:
        return "short"
    if duration_s <= MEDIUM_MAX_S:
        return "medium"
    return "long"


def balanced_quota(
    total: int, capacities: Mapping[str, int], order: Sequence[str]
) -> dict[str, int]:
    """Deal ``total`` slots round-robin over ``order``, never exceeding capacity."""
    if total < 0:
        raise DatasetError("quota total must not be negative")
    quota = {key: 0 for key in order}
    remaining = total
    while remaining > 0:
        progressed = False
        for key in order:
            if remaining == 0:
                break
            if quota[key] < capacities.get(key, 0):
                quota[key] += 1
                remaining -= 1
                progressed = True
        if not progressed:
            raise DatasetError(f"cannot allocate {total} rows across {dict(capacities)}")
    return quota


def select_rows(rows: Sequence[RowInfo], *, count: int, seed: int) -> list[RowInfo]:
    """Select ``count`` rows with deterministic duration/gender stratification.

    The returned list is ordered by ``(bucket, source_id, source_row)`` so clip
    numbering is stable for a given seed.
    """
    if count < MIN_COUNT:
        raise DatasetError(f"--count must be >= {MIN_COUNT} (got {count})")
    if count > len(rows):
        raise DatasetError(f"--count {count} exceeds the {len(rows)} available rows")

    seen_rows: set[int] = set()
    for row in rows:
        if row.source_row in seen_rows:
            raise DatasetError(f"duplicate source row {row.source_row}")
        if row.duration_s <= 0:
            raise DatasetError(f"source row {row.source_row} has a non-positive duration")
        seen_rows.add(row.source_row)

    ordered = sorted(rows, key=lambda row: (row.source_id, row.source_row))
    buckets: dict[str, list[RowInfo]] = {bucket: [] for bucket in BUCKET_ORDER}
    for row in ordered:
        buckets[duration_bucket(row.duration_s)].append(row)

    empty = [bucket for bucket in BUCKET_ORDER if not buckets[bucket]]
    if empty:
        raise DatasetError(f"source has no rows in duration bucket(s): {', '.join(empty)}")

    bucket_quota = balanced_quota(
        count, {bucket: len(members) for bucket, members in buckets.items()}, BUCKET_ORDER
    )

    rng = random.Random(seed)
    chosen: list[RowInfo] = []
    for bucket in BUCKET_ORDER:
        by_gender: dict[str, list[RowInfo]] = {gender: [] for gender in GENDERS}
        for row in buckets[bucket]:
            by_gender[row.gender if row.gender in by_gender else "unknown"].append(row)
        gender_quota = balanced_quota(
            bucket_quota[bucket],
            {gender: len(members) for gender, members in by_gender.items()},
            GENDERS,
        )
        for gender in GENDERS:
            pool = list(by_gender[gender])
            rng.shuffle(pool)
            chosen.extend(pool[: gender_quota[gender]])

    if len(chosen) != count:
        raise DatasetError(f"selected {len(chosen)} rows, expected {count}")

    chosen.sort(
        key=lambda row: (
            BUCKET_ORDER.index(duration_bucket(row.duration_s)),
            row.source_id,
            row.source_row,
        )
    )
    return chosen


def normalize_reference(text: str) -> str:
    """Normalize a source transcription exactly like the WER scorer does."""
    return normalize(text)


def sha256_bytes(data: bytes) -> str:
    """Return the hexadecimal SHA-256 of ``data``."""
    return hashlib.sha256(data).hexdigest()


def inspect_wav(data: bytes) -> WavInfo:
    """Validate the RIFF/WAVE header and describe the embedded PCM payload.

    Raises :class:`DatasetError` when the payload is not 16 kHz mono 16-bit PCM or
    32-bit float, or when its ``data`` chunk disagrees with the header. Nothing is
    transcoded.
    """
    if len(data) < 12 or data[:4] != b"RIFF" or data[8:12] != b"WAVE":
        raise DatasetError("embedded audio is not a RIFF/WAVE file")

    fmt: tuple[int, int, int, int] | None = None
    data_bytes: int | None = None
    offset = 12
    while offset + 8 <= len(data):
        chunk_id = data[offset : offset + 4]
        chunk_size = int.from_bytes(data[offset + 4 : offset + 8], "little")
        payload_start = offset + 8
        payload_end = payload_start + chunk_size
        if payload_end > len(data):
            raise DatasetError(f"WAV chunk {chunk_id!r} overruns the file")
        if chunk_id == b"fmt ":
            if chunk_size < 16:
                raise DatasetError("WAV fmt chunk is too short")
            fmt = (
                int.from_bytes(data[payload_start : payload_start + 2], "little"),
                int.from_bytes(data[payload_start + 2 : payload_start + 4], "little"),
                int.from_bytes(data[payload_start + 4 : payload_start + 8], "little"),
                int.from_bytes(data[payload_start + 14 : payload_start + 16], "little"),
            )
        elif chunk_id == b"data":
            data_bytes = chunk_size
        offset = payload_end + (chunk_size & 1)

    if fmt is None:
        raise DatasetError("WAV file has no fmt chunk")
    if data_bytes is None:
        raise DatasetError("WAV file has no data chunk")

    audio_format, channels, sample_rate_hz, bits_per_sample = fmt
    allowed_bits = _WAV_SAMPLE_BITS.get(audio_format)
    if allowed_bits is None:
        raise DatasetError(
            f"WAV audio format {audio_format} is neither integer PCM (1) nor "
            "IEEE float (3); refusing to transcode"
        )
    if bits_per_sample != allowed_bits:
        raise DatasetError(
            f"WAV audio format {audio_format} with {bits_per_sample}-bit samples is not "
            f"supported (expected {allowed_bits}-bit)"
        )
    if channels != EXPECTED_CHANNELS:
        raise DatasetError(f"expected mono audio ({EXPECTED_CHANNELS} channel), found {channels}")
    if sample_rate_hz != EXPECTED_SAMPLE_RATE_HZ:
        raise DatasetError(f"expected {EXPECTED_SAMPLE_RATE_HZ} Hz, found {sample_rate_hz} Hz")

    bytes_per_second = sample_rate_hz * channels * bits_per_sample // 8
    duration_s = data_bytes / bytes_per_second
    if duration_s <= 0:
        raise DatasetError("WAV data chunk is empty")
    return WavInfo(
        audio_format=audio_format,
        channels=channels,
        sample_rate_hz=sample_rate_hz,
        bits_per_sample=bits_per_sample,
        data_bytes=data_bytes,
        duration_s=duration_s,
    )


def _pyarrow_parquet() -> Any:
    """Import ``pyarrow.parquet`` lazily with an actionable error.

    ``importlib`` keeps the import out of the type checker: pyarrow ships no
    type information and is not a Voxmancer dependency.
    """
    try:
        return importlib.import_module("pyarrow.parquet")
    except ImportError as exc:  # pragma: no cover - depends on the host
        raise DatasetError(
            "pyarrow is required to read the FLEURS parquet; install it in the "
            "tooling environment (it is not a Voxmancer dependency)"
        ) from exc


def _gender_names(hf_metadata: Mapping[bytes, bytes] | None) -> list[str]:
    """Read the Hugging Face ClassLabel names for ``gender`` from the schema."""
    if not hf_metadata:
        return []
    raw = hf_metadata.get(b"huggingface")
    if raw is None:
        return []
    try:
        payload: Any = json.loads(raw)
    except json.JSONDecodeError:
        return []
    if not isinstance(payload, dict):
        return []
    features = payload.get("info", {}).get("features", {})
    if not isinstance(features, dict):
        return []
    gender = features.get("gender", {})
    if not isinstance(gender, dict):
        return []
    names = gender.get("names")
    if not isinstance(names, list):
        return []
    return [str(name) for name in names]


def _gender_label(value: Any, names: Sequence[str]) -> str:
    try:
        index = int(value)
    except (TypeError, ValueError):
        return "unknown"
    if 0 <= index < len(names):
        label = names[index]
        return label if label in GENDERS else "unknown"
    return "unknown"


def load_metadata(parquet_path: Path) -> list[ClipMeta]:
    """Read every row's metadata (no audio) from the parquet file."""
    if not parquet_path.is_file():
        raise DatasetError(f"parquet file not found: {parquet_path}")
    pyarrow_parquet = _pyarrow_parquet()
    try:
        parquet_file = pyarrow_parquet.ParquetFile(parquet_path)
    except OSError as exc:
        raise DatasetError(f"cannot read parquet {parquet_path}: {exc}") from exc

    columns = [
        "id",
        "num_samples",
        "path",
        "transcription",
        "raw_transcription",
        "gender",
        "language",
    ]
    missing = [column for column in columns if column not in parquet_file.schema_arrow.names]
    if missing:
        raise DatasetError(f"parquet is missing column(s): {', '.join(missing)}")

    metadata = parquet_file.metadata.metadata if parquet_file.metadata is not None else None
    names = _gender_names(metadata)
    records: list[dict[str, Any]] = parquet_file.read(columns=columns).to_pylist()

    metas: list[ClipMeta] = []
    for index, record in enumerate(records):
        num_samples = record.get("num_samples")
        if not isinstance(num_samples, int) or num_samples <= 0:
            raise DatasetError(f"row {index} has an invalid num_samples: {num_samples!r}")
        source_id = Path(str(record.get("path") or "")).stem
        if not source_id:
            raise DatasetError(f"row {index} has no audio path to derive a source id from")
        transcription = str(record.get("transcription") or "")
        raw_transcription = str(record.get("raw_transcription") or transcription)
        if not raw_transcription.strip():
            raise DatasetError(f"row {index} ({source_id}) has an empty transcription")
        metas.append(
            ClipMeta(
                info=RowInfo(
                    source_row=index,
                    source_id=source_id,
                    duration_s=num_samples / EXPECTED_SAMPLE_RATE_HZ,
                    gender=_gender_label(record.get("gender"), names),
                ),
                sentence_id=int(record.get("id") or 0),
                transcription=transcription,
                raw_transcription=raw_transcription,
                language=str(record.get("language") or "unknown"),
            )
        )
    if not metas:
        raise DatasetError(f"parquet {parquet_path} has no rows")
    return metas


def load_audio_bytes(parquet_path: Path, source_rows: Iterable[int]) -> dict[int, bytes]:
    """Stream the parquet and return the embedded WAV bytes of ``source_rows``."""
    wanted = set(source_rows)
    if not wanted:
        return {}
    pyarrow_parquet = _pyarrow_parquet()
    parquet_file = pyarrow_parquet.ParquetFile(parquet_path)
    found: dict[int, bytes] = {}
    index = 0
    for batch in parquet_file.iter_batches(batch_size=32, columns=["audio"]):
        column = batch.column(0)
        for offset in range(batch.num_rows):
            row = index + offset
            if row not in wanted:
                continue
            payload: Any = column[offset].as_py()
            raw = payload.get("bytes") if isinstance(payload, dict) else None
            if not isinstance(raw, (bytes, bytearray)) or not raw:
                raise DatasetError(f"row {row} has no embedded audio bytes")
            found[row] = bytes(raw)
        index += batch.num_rows
        if len(found) == len(wanted):
            break
    missing = sorted(wanted - set(found))
    if missing:
        raise DatasetError(f"parquet ended before row(s) {missing} were read")
    return found


def write_dataset(
    clips: Sequence[ClipRow],
    *,
    out_dir: Path,
    manifest_path: Path,
    summary_path: Path,
    count: int,
    seed: int,
    command: str,
    source_info: Mapping[str, Any],
    force: bool = False,
) -> dict[str, Any]:
    """Write clips, manifest and summary for an already selected row set."""
    if len(clips) != count:
        raise DatasetError(f"received {len(clips)} clips, expected {count}")
    if shutil.which("ffprobe") is None:
        raise DatasetError(
            "ffprobe not found on PATH; it is required to measure audio "
            "(see docs/benchmark_protocol.md)"
        )

    ordered = sorted(
        clips,
        key=lambda clip: (
            BUCKET_ORDER.index(duration_bucket(clip.info.duration_s)),
            clip.info.source_id,
            clip.info.source_row,
        ),
    )
    clips_dir = out_dir / "clips"
    clips_dir.mkdir(parents=True, exist_ok=True)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)

    records: list[dict[str, Any]] = []
    for position, clip in enumerate(ordered, start=1):
        clip_id = f"fleurs-es-{position:04d}"
        target = clips_dir / f"{clip_id}.wav"
        if target.exists() and not force:
            raise DatasetError(f"{target} already exists; pass --force to overwrite")

        wav = inspect_wav(clip.audio_bytes)
        if abs(wav.duration_s - clip.info.duration_s) > 0.05:
            raise DatasetError(
                f"row {clip.info.source_row} ({clip.info.source_id}): WAV data is "
                f"{wav.duration_s:.3f} s but num_samples implies {clip.info.duration_s:.3f} s"
            )

        target.write_bytes(clip.audio_bytes)
        try:
            measured = probe(target)
        except VoxmancerError as exc:
            raise DatasetError(
                f"ffprobe rejected {target}: {getattr(exc, 'message', str(exc))}"
            ) from exc

        if measured.sample_rate != EXPECTED_SAMPLE_RATE_HZ:
            raise DatasetError(f"{target} measures {measured.sample_rate} Hz")
        if measured.channels != EXPECTED_CHANNELS:
            raise DatasetError(f"{target} measures {measured.channels} channel(s)")
        if abs(measured.duration_s - wav.duration_s) > 0.05:
            raise DatasetError(
                f"{target}: header says {wav.duration_s:.3f} s, ffprobe says "
                f"{measured.duration_s:.3f} s"
            )

        bucket = duration_bucket(measured.duration_s)
        if bucket != duration_bucket(clip.info.duration_s):
            raise DatasetError(f"{target}: measured duration falls into a different bucket")
        try:
            audio_path = target.relative_to(manifest_path.parent).as_posix()
        except ValueError:
            audio_path = target.relative_to(out_dir).as_posix()

        records.append(
            {
                "clip_id": clip_id,
                "source": SOURCE,
                "source_config": SOURCE_CONFIG,
                "source_split": SOURCE_SPLIT,
                "source_row": clip.info.source_row,
                "source_id": clip.info.source_id,
                "source_sentence_id": clip.sentence_id,
                "license": LICENSE,
                "audio_path": audio_path,
                "audio_sha256": sha256_bytes(clip.audio_bytes),
                "audio_bytes": len(clip.audio_bytes),
                "duration_s": round(measured.duration_s, 3),
                "duration_bucket": bucket,
                "sample_rate_hz": measured.sample_rate,
                "channels": measured.channels,
                "codec": measured.codec_name,
                "bits_per_sample": wav.bits_per_sample,
                "language": clip.language,
                "gender": clip.info.gender,
                "domain": DOMAIN,
                "synthetic": False,
                "reference": normalize_reference(clip.raw_transcription),
                "reference_raw": clip.raw_transcription,
                "reference_source": "raw_transcription",
                "review": dict(REVIEW),
            }
        )

    manifest_text = "".join(json.dumps(record, ensure_ascii=False) + "\n" for record in records)
    manifest_path.write_text(manifest_text, encoding="utf-8")

    summary = _build_summary(
        records,
        count=count,
        seed=seed,
        command=command,
        source_info=source_info,
        manifest_path=manifest_path,
        manifest_sha256=sha256_bytes(manifest_text.encode("utf-8")),
    )
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return summary


def _build_summary(
    records: Sequence[Mapping[str, Any]],
    *,
    count: int,
    seed: int,
    command: str,
    source_info: Mapping[str, Any],
    manifest_path: Path,
    manifest_sha256: str,
) -> dict[str, Any]:
    durations = [float(record["duration_s"]) for record in records]
    buckets = {bucket: 0 for bucket in BUCKET_ORDER}
    genders = {gender: 0 for gender in GENDERS}
    for record in records:
        buckets[str(record["duration_bucket"])] += 1
        genders[str(record["gender"])] = genders.get(str(record["gender"]), 0) + 1
    return {
        "dataset": "fleurs-es-419-eval",
        "generated_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "source": {
            "name": SOURCE,
            "config": SOURCE_CONFIG,
            "split": SOURCE_SPLIT,
            "language": "es",
            "license": LICENSE,
        },
        "selection": {
            "requested_count": count,
            "seed": seed,
            "algorithm": (
                "stable sort by (source_id, source_row); balanced quotas over "
                "duration buckets (short <=8 s, medium 8-15 s, long >15 s) then "
                "genders; seeded shuffle per (bucket, gender) stratum"
            ),
            "clip_id_order": "(bucket, source_id, source_row)",
        },
        "clips": len(records),
        "duration_buckets": buckets,
        "genders": {gender: total for gender, total in genders.items() if total},
        "duration_s": {
            "min": round(min(durations), 3),
            "median": round(statistics.median(durations), 3),
            "max": round(max(durations), 3),
            "total": round(sum(durations), 3),
        },
        "audio_bytes_total": sum(int(record["audio_bytes"]) for record in records),
        "license": LICENSE,
        "manifest": {
            "file": manifest_path.name,
            "sha256": manifest_sha256,
            "audio_path_root": "manifest parent directory",
        },
        "source_parquet": dict(source_info),
        "command": command,
        "review": dict(REVIEW),
        "notes": [
            "FLEURS es_419 is read speech; it is not the Q-14 technical Spanish set.",
            "References are FLEURS transcriptions, normalized for scoring, not re-reviewed.",
            "Audio is not stored in the repository; only hashes and references are.",
        ],
    }


def build_from_rows(
    rows: Sequence[ClipRow],
    *,
    out_dir: Path,
    manifest_path: Path,
    summary_path: Path,
    count: int,
    seed: int,
    command: str = "",
    source_info: Mapping[str, Any] | None = None,
    force: bool = False,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Test seam: select from in-memory rows and build, or preview when dry-run."""
    selected = select_rows([row.info for row in rows], count=count, seed=seed)
    if dry_run:
        return _preview(selected, count=count, seed=seed)
    by_row = {row.info.source_row: row for row in rows}
    clips = [by_row[info.source_row] for info in selected]
    return write_dataset(
        clips,
        out_dir=out_dir,
        manifest_path=manifest_path,
        summary_path=summary_path,
        count=count,
        seed=seed,
        command=command,
        source_info=source_info or {},
        force=force,
    )


def _preview(selected: Sequence[RowInfo], *, count: int, seed: int) -> dict[str, Any]:
    durations = [row.duration_s for row in selected]
    buckets = {bucket: 0 for bucket in BUCKET_ORDER}
    genders = {gender: 0 for gender in GENDERS}
    for row in selected:
        buckets[duration_bucket(row.duration_s)] += 1
        genders[row.gender if row.gender in genders else "unknown"] += 1
    return {
        "dry_run": True,
        "count": len(selected),
        "requested_count": count,
        "seed": seed,
        "duration_buckets": buckets,
        "genders": {gender: total for gender, total in genders.items() if total},
        "duration_s": {
            "min": round(min(durations), 3),
            "median": round(statistics.median(durations), 3),
            "max": round(max(durations), 3),
            "total": round(sum(durations), 3),
        },
        "rows": [
            {
                "position": position,
                "source_row": row.source_row,
                "source_id": row.source_id,
                "duration_s": round(row.duration_s, 3),
                "duration_bucket": duration_bucket(row.duration_s),
                "gender": row.gender,
            }
            for position, row in enumerate(selected, start=1)
        ],
    }


def _parquet_source_info(parquet_path: Path) -> dict[str, Any]:
    info: dict[str, Any] = {
        "file": parquet_path.name,
        "sha256": _sha256_file(parquet_path),
        "bytes": parquet_path.stat().st_size,
    }
    return info


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _count_arg(value: str) -> int:
    try:
        count = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"invalid count: {value!r}") from exc
    if count < MIN_COUNT:
        raise argparse.ArgumentTypeError(f"count must be >= {MIN_COUNT} (got {count})")
    return count


def _render_command(args: argparse.Namespace) -> str:
    parts = [
        "python",
        "tools/datasets/build_fleurs_eval.py",
        "--parquet",
        str(args.parquet),
        "--out",
        str(args.out),
        "--manifest",
        str(args.manifest),
        "--summary",
        str(args.summary),
        "--count",
        str(args.count),
        "--seed",
        str(args.seed),
    ]
    if args.force:
        parts.append("--force")
    return shlex.join(parts)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--parquet", type=Path, required=True, help="FLEURS parquet file")
    parser.add_argument("--out", type=Path, required=True, help="output directory (clips/...)")
    parser.add_argument(
        "--manifest",
        type=Path,
        default=None,
        help="manifest path (default: <out>/dataset_manifest.jsonl)",
    )
    parser.add_argument(
        "--summary",
        type=Path,
        default=None,
        help="summary path (default: <manifest>.summary.json)",
    )
    parser.add_argument("--count", type=_count_arg, default=DEFAULT_COUNT)
    parser.add_argument("--seed", type=int, default=DEFAULT_SEED)
    parser.add_argument("--dry-run", action="store_true", help="print the selection only")
    parser.add_argument("--force", action="store_true", help="overwrite existing clips")
    args = parser.parse_args(argv)

    manifest_path: Path = args.manifest or args.out / "dataset_manifest.jsonl"
    summary_path: Path = args.summary or Path(f"{manifest_path}.summary.json")
    args.manifest = manifest_path
    args.summary = summary_path
    command = _render_command(args)

    try:
        metas = load_metadata(args.parquet)
        selected = select_rows([meta.info for meta in metas], count=args.count, seed=args.seed)
        if args.dry_run:
            print(
                json.dumps(
                    _preview(selected, count=args.count, seed=args.seed),
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return 0

        by_row = {meta.info.source_row: meta for meta in metas}
        audio = load_audio_bytes(args.parquet, (info.source_row for info in selected))
        clips = [
            ClipRow(
                info=by_row[info.source_row].info,
                sentence_id=by_row[info.source_row].sentence_id,
                transcription=by_row[info.source_row].transcription,
                raw_transcription=by_row[info.source_row].raw_transcription,
                language=by_row[info.source_row].language,
                audio_bytes=audio[info.source_row],
            )
            for info in selected
        ]
        summary = write_dataset(
            clips,
            out_dir=args.out,
            manifest_path=manifest_path,
            summary_path=summary_path,
            count=args.count,
            seed=args.seed,
            command=command,
            source_info=_parquet_source_info(args.parquet),
            force=args.force,
        )
    except DatasetError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    print(f"wrote {summary['clips']} clips to {args.out / 'clips'}")
    print(f"manifest: {manifest_path}")
    print(f"summary:  {summary_path}")
    print(
        "buckets: "
        + ", ".join(f"{bucket}={total}" for bucket, total in summary["duration_buckets"].items())
        + " | genders: "
        + ", ".join(f"{gender}={total}" for gender, total in summary["genders"].items())
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
