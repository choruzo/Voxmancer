"""Tests for the synthetic Spanish technical set builder (M4.3 / Q-14 complement).

Everything here runs without audio: selection, manifest construction, reference
preservation, normalization and the missing-tool error path are pure-Python and
use no TTS. The one end-to-end test renders 30 clips with espeak-ng and ffmpeg,
so it is marked ``integration`` and skipped when the tools are absent.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "tools" / "datasets"))

import build_synthetic_tech as bst  # noqa: E402

requires_tts = pytest.mark.skipif(
    any(shutil.which(name) is None for name in ("espeak-ng", "ffmpeg", "ffprobe")),
    reason="espeak-ng, ffmpeg and ffprobe are required",
)
integration = pytest.mark.integration

SCRIPT_BY_ID = {script.script_id: script for script in bst.SCRIPTS}


def tool_meta() -> dict[str, str]:
    return {
        "tts_engine": "espeak-ng",
        "tts_version": "1.52.0",
        "ffmpeg_version": "8.0.1",
        "ffprobe_version": "8.0.1",
    }


def fake_record(clip_id: str, script: bst.Script, duration_s: float = 20.0) -> dict[str, Any]:
    return bst.build_record(
        clip_id=clip_id,
        script=script,
        audio_path=f"clips/{clip_id}.wav",
        audio_sha256="0" * 64,
        audio_bytes=640_000,
        duration_s=duration_s,
        tool_meta=tool_meta(),
    )


# --- selection ------------------------------------------------------------


def test_selection_is_deterministic_for_the_same_seed() -> None:
    first = bst.select_scripts(bst.SCRIPTS, count=30, seed=20261210)
    second = bst.select_scripts(bst.SCRIPTS, count=30, seed=20261210)
    assert [script.script_id for script in first] == [script.script_id for script in second]


def test_selection_changes_with_the_seed() -> None:
    first = {script.script_id for script in bst.select_scripts(bst.SCRIPTS, count=30, seed=1)}
    second = {script.script_id for script in bst.select_scripts(bst.SCRIPTS, count=30, seed=2)}
    assert first != second
    assert len(first) == len(second) == 30


def test_selection_keeps_curated_order() -> None:
    order = [script.script_id for script in bst.SCRIPTS]
    selected = bst.select_scripts(bst.SCRIPTS, count=30, seed=7)
    indices = [order.index(script.script_id) for script in selected]
    assert indices == sorted(indices)


def test_selection_always_includes_the_coverage_anchors() -> None:
    anchors = {bst.SCRIPTS[index].script_id for index in bst.anchor_indices(bst.SCRIPTS)}
    for seed in (1, 2, 20261210):
        selected = {
            script.script_id for script in bst.select_scripts(bst.SCRIPTS, count=30, seed=seed)
        }
        assert anchors <= selected


def test_selection_covers_required_terms_for_any_seed() -> None:
    for seed in (1, 2, 3, 20261210):
        selected = bst.select_scripts(bst.SCRIPTS, count=30, seed=seed)
        declared = {term for script in selected for term in script.terms}
        missing = [term for term in bst.REQUIRED_TERMS if term not in declared]
        assert not missing, f"seed {seed} misses {missing}"


def test_selection_rejects_a_count_below_the_minimum() -> None:
    with pytest.raises(bst.SyntheticTechError, match="count must be >= 30"):
        bst.select_scripts(bst.SCRIPTS, count=29, seed=7)


def test_selection_rejects_a_count_above_the_pool() -> None:
    with pytest.raises(bst.SyntheticTechError, match="exceeds"):
        bst.select_scripts(bst.SCRIPTS, count=len(bst.SCRIPTS) + 1, seed=7)


def test_selection_rejects_a_pool_without_a_required_topic() -> None:
    without_sql = tuple(script for script in bst.SCRIPTS if script.script_id != "tech-sql-04")
    with pytest.raises(bst.SyntheticTechError, match="required term"):
        bst.select_scripts(without_sql, count=30, seed=7)


# --- curated scripts ------------------------------------------------------


def test_curated_scripts_are_valid() -> None:
    bst.validate_scripts()  # raises on duplicate ids, short scripts or missing terms


def test_curated_scripts_have_two_to_four_sentences() -> None:
    for script in bst.SCRIPTS:
        assert bst.MIN_SENTENCES <= bst.count_sentences(script.text) <= bst.MAX_SENTENCES


def test_curated_scripts_are_long_enough_to_reach_the_minimum_duration() -> None:
    for script in bst.SCRIPTS:
        assert bst.count_words(script.text) >= bst.MIN_WORDS
        assert bst.estimate_duration_s(script.text) >= bst.MIN_CLIP_S - 2.0


def test_curated_scripts_cover_the_mandatory_technical_topics() -> None:
    declared = {term for script in bst.SCRIPTS for term in script.terms}
    for term in (
        "api",
        "gpu",
        "cpu",
        "ram",
        "sql",
        "http",
        "systemctl status",
        "docker compose up",
        "ffmpeg",
        "10.0.0.12",
        "2.4.1",
        "deployment",
    ):
        assert term in declared, f"topic {term!r} is not declared by any script"


def test_every_declared_term_is_literally_in_the_reference() -> None:
    for script in bst.SCRIPTS:
        reference = bst.normalize_reference(script.text)
        for term in script.terms:
            assert bst.term_present(term, reference), f"{script.script_id}: {term!r}"


def test_validate_scripts_rejects_a_term_that_is_not_in_the_script() -> None:
    broken = bst.Script(
        script_id="broken",
        category="it-terminology",
        text="Una frase corta. Otra frase corta con palabras suficientes para pasar.",
        terms=("kubernetes",),
    )
    with pytest.raises(bst.SyntheticTechError):
        bst.validate_scripts((broken,))


def test_estimate_duration_grows_with_more_words() -> None:
    short = bst.estimate_duration_s("Una frase breve sobre la api.")
    long = bst.estimate_duration_s("Una frase breve sobre la api. " * 4)
    assert long > short
    assert bst.duration_tolerance_s(short) == pytest.approx(2.0)
    assert bst.duration_tolerance_s(100.0) == pytest.approx(25.0)


def test_count_sentences_ignores_dots_inside_ips_and_versions() -> None:
    text = "El servidor está en 10.0.0.12. Luego subimos a la versión 2.4.1."
    assert bst.count_sentences(text) == 2


def test_count_sentences_counts_question_and_exclamation_marks() -> None:
    assert bst.count_sentences("¿Me escuchas? ¡Claro que sí! Vamos allá.") == 3


# --- normalization and references ----------------------------------------


def test_normalize_reference_keeps_diacritics_and_drops_punctuation() -> None:
    assert bst.normalize_reference("¡Hola, señor! ¿Qué tal?") == "hola señor qué tal"


def test_build_record_preserves_the_script_exactly() -> None:
    script = SCRIPT_BY_ID["tech-conv-01"]
    record = fake_record("tech-syn-0001", script)
    assert record["reference_raw"] == script.text
    assert "¿" in record["reference_raw"] and "mañana" in record["reference_raw"]
    assert record["reference"] == bst.normalize_reference(script.text)
    assert "¿" not in record["reference"]
    assert "mañana" in record["reference"]


def test_build_record_manifest_fields() -> None:
    script = SCRIPT_BY_ID["tech-net-08"]
    record = fake_record("tech-syn-0008", script, duration_s=18.24)
    assert record["clip_id"] == "tech-syn-0008"
    assert record["source"] == "synthetic-espeak-ng"
    assert record["source_config"] == "es"
    assert record["source_split"] == "synthetic"
    assert record["license"] == bst.LICENSE
    assert record["license"] == (
        "Generated locally with eSpeak NG (GPLv3 tool); audio not redistributed"
    )
    assert record["audio_path"] == "clips/tech-syn-0008.wav"
    assert record["audio_sha256"] == "0" * 64
    assert record["duration_s"] == pytest.approx(18.24)
    assert record["duration_bucket"] == "long"
    assert record["sample_rate_hz"] == 16_000
    assert record["channels"] == 1
    assert record["gender"] == "unknown"
    assert record["language"] == "Spanish"
    assert record["domain"] == "tech-synthetic"
    assert record["synthetic"] is True
    assert record["terms"] == list(script.terms)
    assert record["review"] == {
        "status": "script-reference",
        "reviewer": None,
        "notes": "TTS script is the ground truth; not natural speech",
    }
    assert record["tts"]["engine"] == "espeak-ng"
    assert record["tts"]["voice"] == "es"
    assert record["tts"]["rate_wpm"] == 150
    assert record["tts"]["pitch"] == 45


def test_render_manifest_is_stable_and_parseable() -> None:
    records = [
        fake_record(f"tech-syn-{position:04d}", script)
        for position, script in enumerate(bst.SCRIPTS[:3], start=1)
    ]
    first = bst.render_manifest(records)
    second = bst.render_manifest(records)
    assert first == second
    assert first.endswith("\n")
    parsed = [json.loads(line) for line in first.splitlines()]
    assert [row["clip_id"] for row in parsed] == [
        "tech-syn-0001",
        "tech-syn-0002",
        "tech-syn-0003",
    ]


# --- summary --------------------------------------------------------------


def summary_records() -> list[dict[str, Any]]:
    selected = bst.select_scripts(bst.SCRIPTS, count=30, seed=20261210)
    return [
        fake_record(f"tech-syn-{position:04d}", script, duration_s=16.0 + position * 0.1)
        for position, script in enumerate(selected, start=1)
    ]


def test_build_summary_only_changes_generated_at_with_the_clock() -> None:
    records = summary_records()
    first = bst.build_summary(
        records,
        requested_count=30,
        seed=20261210,
        command="cmd",
        tool_meta=tool_meta(),
        manifest_name="synthetic_tech_manifest.jsonl",
        manifest_sha256="a" * 64,
        now=lambda: datetime(2026, 12, 10, 10, 0, tzinfo=UTC),
    )
    second = bst.build_summary(
        records,
        requested_count=30,
        seed=20261210,
        command="cmd",
        tool_meta=tool_meta(),
        manifest_name="synthetic_tech_manifest.jsonl",
        manifest_sha256="a" * 64,
        now=lambda: datetime(2026, 12, 10, 11, 30, tzinfo=UTC),
    )
    assert first.pop("generated_at") != second.pop("generated_at")
    assert first == second


def test_build_summary_counts_and_limits() -> None:
    records = summary_records()
    summary = bst.build_summary(
        records,
        requested_count=30,
        seed=20261210,
        command="cmd",
        tool_meta=tool_meta(),
        manifest_name="synthetic_tech_manifest.jsonl",
        manifest_sha256="a" * 64,
    )
    assert summary["clips"] == 30
    assert summary["synthetic"] is True
    assert sum(summary["categories"].values()) == 30
    assert sum(summary["duration_buckets"].values()) == 30
    assert summary["duration_s"]["min"] <= summary["duration_s"]["median"]
    assert summary["duration_s"]["median"] <= summary["duration_s"]["max"]
    assert summary["glossary"] == sorted(set(summary["glossary"]))
    assert summary["glossary_size"] == len(summary["glossary"]) > 50
    assert summary["manifest"]["sha256"] == "a" * 64
    limitations = " ".join(summary["limitations"]).lower()
    assert "synthetic" in limitations
    assert "q-14" in limitations
    assert "not" in limitations


# --- tool handling --------------------------------------------------------


def test_ensure_tools_reports_a_missing_espeak() -> None:
    with pytest.raises(bst.SyntheticTechError, match="espeak-ng not found"):
        bst.ensure_tools(which=lambda name: None)


def test_ensure_tools_reports_a_missing_ffmpeg() -> None:
    def which(name: str) -> str | None:
        return "/usr/bin/espeak-ng" if name == "espeak-ng" else None

    with pytest.raises(bst.SyntheticTechError, match="ffmpeg not found"):
        bst.ensure_tools(which=which)


def test_ensure_tools_returns_resolved_paths() -> None:
    tools = bst.ensure_tools(which=lambda name: f"/usr/bin/{name}")
    assert tools.espeak == "/usr/bin/espeak-ng"
    assert tools.ffmpeg == "/usr/bin/ffmpeg"
    assert tools.ffprobe == "/usr/bin/ffprobe"


def test_tool_versions_parses_real_style_output(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    outputs = {
        "espeak-ng": "eSpeak NG text-to-speech: 1.52.0  Data at: /usr/lib/espeak-ng-data",
        "ffmpeg": "ffmpeg version 8.0.1-3ubuntu2 Copyright (c) 2000-2025",
        "ffprobe": "ffprobe version 8.0.1-3ubuntu2 Copyright (c) 2007-2025",
    }

    def fake_run(
        command: list[str], *, timeout_s: float = 180.0
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 0, stdout=outputs[command[0]], stderr="")

    monkeypatch.setattr(bst, "_run", fake_run)
    versions = bst.tool_versions(bst.Tools(espeak="espeak-ng", ffmpeg="ffmpeg", ffprobe="ffprobe"))
    assert versions["tts_version"] == "1.52.0"
    assert versions["ffmpeg_version"] == "8.0.1-3ubuntu2"
    assert versions["ffprobe_version"] == "8.0.1-3ubuntu2"


def test_synthesize_reports_an_espeak_failure(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    def fake_run(
        command: list[str], *, timeout_s: float = 180.0
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.CompletedProcess(command, 1, stdout="", stderr="unsupported voice")

    monkeypatch.setattr(bst, "_run", fake_run)
    tools = bst.Tools(espeak="espeak-ng", ffmpeg="ffmpeg", ffprobe="ffprobe")
    with pytest.raises(bst.SyntheticTechError, match="espeak-ng failed"):
        bst.synthesize("Hola.", tools=tools, dest=tmp_path / "clip.wav", work_dir=tmp_path)


# --- build orchestration (no audio) --------------------------------------


def test_dry_run_writes_nothing_and_skips_the_tools(tmp_path: Path) -> None:
    def boom(name: str) -> str | None:
        raise AssertionError("dry-run must not resolve external tools")

    out_dir = tmp_path / "set"
    summary = bst.build(
        out_dir=out_dir,
        manifest_path=out_dir / "manifest.jsonl",
        summary_path=out_dir / "summary.json",
        count=30,
        seed=20261210,
        dry_run=True,
        which=boom,
    )
    assert summary["dry_run"] is True
    assert summary["count"] == 30
    assert len(summary["scripts"]) == 30
    assert summary["scripts"][0]["clip_id"] == "tech-syn-0001"
    assert not out_dir.exists()


def test_build_refuses_existing_clips_without_force(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    tools = bst.Tools(espeak="espeak-ng", ffmpeg="ffmpeg", ffprobe="ffprobe")
    monkeypatch.setattr(bst, "ensure_tools", lambda **kwargs: tools)
    monkeypatch.setattr(bst, "tool_versions", lambda resolved: tool_meta())
    out_dir = tmp_path / "set"
    clips = out_dir / "clips"
    clips.mkdir(parents=True)
    (clips / "tech-syn-0001.wav").write_bytes(b"placeholder")

    with pytest.raises(bst.SyntheticTechError, match="--force"):
        bst.build(
            out_dir=out_dir,
            manifest_path=out_dir / "manifest.jsonl",
            summary_path=out_dir / "summary.json",
            count=30,
            seed=20261210,
        )


def test_build_writes_a_deterministic_manifest_with_a_fake_synthesizer(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The manifest must not depend on the clock: only the summary has a timestamp."""
    tools = bst.Tools(espeak="espeak-ng", ffmpeg="ffmpeg", ffprobe="ffprobe")
    monkeypatch.setattr(bst, "ensure_tools", lambda **kwargs: tools)
    monkeypatch.setattr(bst, "tool_versions", lambda resolved: tool_meta())

    def fake_synthesize(
        text: str, *, tools: bst.Tools, dest: Path, work_dir: Path, timeout_s: float = 180.0
    ) -> None:
        dest.write_bytes(b"RIFF" + text.encode("utf-8")[:32])

    def fake_verify(path: Path, *, text: str) -> tuple[float, int]:
        return 20.0, path.stat().st_size

    monkeypatch.setattr(bst, "synthesize", fake_synthesize)
    monkeypatch.setattr(bst, "verify_clip", fake_verify)

    manifests = []
    summaries = []
    for run, hour in enumerate((10, 11)):
        out_dir = tmp_path / f"set{run}"
        summary = bst.build(
            out_dir=out_dir,
            manifest_path=out_dir / "manifest.jsonl",
            summary_path=out_dir / "summary.json",
            count=30,
            seed=20261210,
            now=lambda hour=hour: datetime(2026, 12, 10, hour, tzinfo=UTC),
        )
        manifests.append((out_dir / "manifest.jsonl").read_bytes())
        summaries.append(summary)

    assert manifests[0] == manifests[1]
    assert summaries[0]["generated_at"] != summaries[1]["generated_at"]
    assert summaries[0]["clips"] == 30
    rows = [json.loads(line) for line in manifests[0].decode("utf-8").splitlines()]
    assert [row["clip_id"] for row in rows] == [
        f"tech-syn-{position:04d}" for position in range(1, 31)
    ]


# --- end to end (real TTS) ------------------------------------------------


@integration
@requires_tts
def test_build_real_30_clips_with_hashes_and_ffprobe(tmp_path: Path) -> None:
    out_dir = tmp_path / "tech-synthetic"
    manifest_path = out_dir / "synthetic_tech_manifest.jsonl"
    summary_path = out_dir / "synthetic_tech_summary.json"

    summary = bst.build(
        out_dir=out_dir,
        manifest_path=manifest_path,
        summary_path=summary_path,
        count=30,
        seed=20261210,
        command="python tools/datasets/build_synthetic_tech.py --count 30 --seed 20261210",
    )

    rows = [json.loads(line) for line in manifest_path.read_text(encoding="utf-8").splitlines()]
    assert len(rows) == 30
    assert [row["clip_id"] for row in rows] == [
        f"tech-syn-{position:04d}" for position in range(1, 31)
    ]
    assert len({row["audio_sha256"] for row in rows}) == 30

    from voxmancer.audio.probe import probe

    for row in rows:
        clip = out_dir / str(row["audio_path"])
        assert clip.is_file()
        assert row["audio_sha256"] == hashlib.sha256(clip.read_bytes()).hexdigest()
        assert row["reference"] == bst.normalize_reference(str(row["reference_raw"]))
        assert row["synthetic"] is True
        info = probe(clip)
        assert info.sample_rate == 16_000
        assert info.channels == 1
        assert info.codec_name == "pcm_s16le"
        assert bst.MIN_CLIP_S <= info.duration_s <= bst.MAX_CLIP_S
        assert abs(info.duration_s - float(row["duration_s"])) < 0.01

    assert summary["clips"] == 30
    assert summary["manifest"]["sha256"] == hashlib.sha256(manifest_path.read_bytes()).hexdigest()
    assert summary_path.is_file()

    # Rebuilding with the same seed must reproduce the manifest byte for byte.
    rebuilt = tmp_path / "rebuild"
    bst.build(
        out_dir=rebuilt,
        manifest_path=rebuilt / "synthetic_tech_manifest.jsonl",
        summary_path=rebuilt / "synthetic_tech_summary.json",
        count=30,
        seed=20261210,
        force=True,
    )
    assert (rebuilt / "synthetic_tech_manifest.jsonl").read_bytes() == manifest_path.read_bytes()
