"""Offline tests for the natural Spanish technical set builder (M4.3 / Q-14).

No network and no real audio: the archive is a tiny tar of synthetic WAV files,
the transcoder copies bytes, and the measurement stub reads the WAV header. The
real build (ffmpeg + ffprobe + the 750 MB Common Voice archive) is documented in
``docs/benchmarks/m4/natural_tech_README.md``.
"""

from __future__ import annotations

import hashlib
import io
import json
import sys
import tarfile
import wave
from dataclasses import replace
from datetime import UTC, datetime
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(REPO_ROOT / "tools" / "datasets"))

import build_natural_tech as bnt  # noqa: E402

FROZEN = datetime(2026, 12, 11, 0, 0, 0, tzinfo=UTC)

# 50 distinct terms so the fixture satisfies the 50-100 glossary bound.
FAKE_TERMS = [
    "servidor",
    "cliente",
    "router",
    "firewall",
    "subred",
    "paquete",
    "latencia",
    "ancho de banda",
    "protocolo",
    "enlace",
    "nodo",
    "conmutador",
    "puerto",
    "socket",
    "dns",
    "dhcp",
    "vlan",
    "proxy",
    "caché",
    "búfer",
    "kernel",
    "controlador",
    "módulo",
    "demón",
    "proceso",
    "hilo",
    "semáforo",
    "cola",
    "pila",
    "montículo",
    "índice",
    "tabla",
    "columna",
    "consulta",
    "transacción",
    "replicación",
    "partición",
    "instantánea",
    "registro",
    "bitácora",
    "contenedor",
    "imagen",
    "orquestador",
    "despliegue",
    "repositorio",
    "rama",
    "confirmación",
    "parche",
    "compilación",
    "artefacto",
]
assert len(FAKE_TERMS) == 50 and len(set(FAKE_TERMS)) == 50


def wav_bytes(duration_s: float = 1.0) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(16000)
        handle.writeframes(b"\x00\x00" * int(16000 * duration_s))
    return buffer.getvalue()


def wave_info(path: Path) -> bnt.AudioInfo:
    with wave.open(str(path), "rb") as handle:
        duration = handle.getnframes() / handle.getframerate()
        return bnt.AudioInfo(
            duration_s=duration,
            sample_rate=handle.getframerate(),
            channels=handle.getnchannels(),
            codec_name="pcm_s16le",
            size_bytes=path.stat().st_size,
        )


def copy_transcoder(src: Path, dest: Path, **_kwargs: object) -> None:
    Path(dest).write_bytes(Path(src).read_bytes())


def fake_clip(index: int, terms: tuple[str, ...]) -> bnt.Clip:
    sentence = (
        f"Se revisa {terms[0]} y {terms[1]} en la prueba."
        if len(terms) > 1
        else f"Se revisa {terms[0]} en la prueba."
    )
    return bnt.Clip(
        clip_id=f"tech-nat-{index:04d}",
        member=f"es_test_0/common_voice_es_{index:08d}.mp3",
        sentence=sentence,
        sentence_id=f"{index:064x}",
        up_votes=2,
        down_votes=0,
        accents="",
        gender="",
        duration_ms=1000,
        terms=terms,
        domains=("networking",),
        category="networking",
    )


def fake_curation() -> list[bnt.Clip]:
    clips: list[bnt.Clip] = []
    for index in range(1, 31):
        if index <= 20:
            terms = (FAKE_TERMS[2 * (index - 1)], FAKE_TERMS[2 * (index - 1) + 1])
        else:
            terms = (FAKE_TERMS[20 + (index - 1)],)
        clips.append(fake_clip(index, terms))
    return clips


def make_archive(directory: Path, clips: list[bnt.Clip], *, duration_s: float = 1.0) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    payload = wav_bytes(duration_s)
    archive = directory / "archive.tar"
    with tarfile.open(archive, "w") as tar:
        for clip in clips:
            info = tarfile.TarInfo(clip.member)
            info.size = len(payload)
            tar.addfile(info, io.BytesIO(payload))
    return archive


def build_fixture(tmp_path: Path, clips: list[bnt.Clip] | None = None) -> dict[str, object]:
    clips = clips or fake_curation()
    archive = make_archive(tmp_path / "src", clips)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    out = tmp_path / "out"
    manifest = out / "natural_tech_manifest.jsonl"
    summary_path = out / "natural_tech_summary.json"
    result = bnt.build(
        out_dir=out,
        manifest_path=manifest,
        summary_path=summary_path,
        archive=archive,
        curation=clips,
        expected_archive_sha256=digest,
        expected_archive_bytes=archive.stat().st_size,
        which=lambda name: f"/bin/{name}",
        measure=wave_info,
        transcoder=copy_transcoder,
        tool_meta={"ffmpeg_version": "test", "ffprobe_version": "test"},
        now=lambda: FROZEN,
        command="python tools/datasets/build_natural_tech.py --test",
    )
    return {"summary": result, "manifest": manifest, "summary_path": summary_path, "out": out}


# --- licence allow-list ---------------------------------------------------


@pytest.mark.parametrize(
    ("license_id", "license_url"),
    [
        ("CC0-1.0", "https://creativecommons.org/publicdomain/zero/1.0/"),
        ("CC-BY-4.0", "https://creativecommons.org/licenses/by/4.0/"),
        ("CC-BY-3.0", "https://creativecommons.org/licenses/by/3.0/"),
        ("CC-BY-2.5", "https://creativecommons.org/licenses/by/2.5/"),
        (
            "PUBLIC-DOMAIN-MARK-1.0",
            "https://creativecommons.org/publicdomain/mark/1.0/",
        ),
    ],
)
def test_allowed_licences_pass(license_id: str, license_url: str) -> None:
    bnt.check_license(license_id, license_url)


@pytest.mark.parametrize(
    "license_id",
    ["CC-BY-NC-4.0", "CC-BY-ND-4.0", "CC-BY-SA-4.0", "CC-BY-NC-SA-4.0", "Proprietary"],
)
def test_disallowed_licences_fail(license_id: str) -> None:
    with pytest.raises(bnt.NaturalTechError, match="not allowed"):
        bnt.check_license(license_id, "https://creativecommons.org/licenses/by/4.0/")
    assert license_id not in bnt.ALLOWED_LICENSES


def test_license_url_must_match_the_deed() -> None:
    with pytest.raises(bnt.NaturalTechError, match="expected"):
        bnt.check_license("CC-BY-4.0", "https://creativecommons.org/licenses/by-sa/4.0/")


# --- curation validation --------------------------------------------------


def test_real_curation_is_valid() -> None:
    bnt.validate_curation(bnt.CURATION)
    assert 30 <= len(bnt.CURATION) <= 60
    assert 50 <= len(bnt.corpus_glossary(bnt.CURATION)) <= 100
    assert all(clip.down_votes == 0 for clip in bnt.CURATION)
    assert all(clip.up_votes >= 2 for clip in bnt.CURATION)
    assert all(clip.terms for clip in bnt.CURATION)
    ids = [clip.clip_id for clip in bnt.CURATION]
    assert ids == sorted(ids)
    assert len({clip.member for clip in bnt.CURATION}) == len(bnt.CURATION)


def test_real_curation_terms_are_all_present_in_their_sentence() -> None:
    for clip in bnt.CURATION:
        reference = bnt.normalize_reference(clip.sentence)
        for term in clip.terms:
            assert bnt.term_present(term, reference), (clip.clip_id, term)


def test_curation_rejects_duplicate_clip_ids() -> None:
    clips = fake_curation()
    clips[1] = replace(clips[1], clip_id=clips[0].clip_id)
    with pytest.raises(bnt.NaturalTechError, match="duplicate clip_id"):
        bnt.validate_curation(clips)


def test_curation_rejects_a_term_that_is_not_in_the_reference() -> None:
    clips = fake_curation()
    clips[0] = replace(clips[0], terms=("kubernetes",))
    with pytest.raises(bnt.NaturalTechError, match="not in the reference"):
        bnt.validate_curation(clips)


def test_curation_rejects_down_votes_and_few_up_votes() -> None:
    clips = fake_curation()
    with pytest.raises(bnt.NaturalTechError, match="down vote"):
        bnt.validate_curation([replace(clips[0], down_votes=1), *clips[1:]])
    with pytest.raises(bnt.NaturalTechError, match="up vote"):
        bnt.validate_curation([replace(clips[0], up_votes=1), *clips[1:]])


def test_curation_rejects_too_few_or_too_many_clips() -> None:
    clips = fake_curation()
    with pytest.raises(bnt.NaturalTechError, match="expected 30-60"):
        bnt.validate_curation(clips[:29])
    with pytest.raises(bnt.NaturalTechError, match="expected 30-60"):
        bnt.validate_curation(clips + [replace(clips[0], clip_id="tech-nat-0031")] * 31)


def test_curation_rejects_a_glossary_outside_the_bounds() -> None:
    clips = [
        replace(
            clip,
            terms=("servidor",) if index % 2 else ("cliente",),
            sentence="Se revisa servidor y cliente en la prueba.",
        )
        for index, clip in enumerate(fake_curation(), start=1)
    ]
    with pytest.raises(bnt.NaturalTechError, match="glossary has 2 terms"):
        bnt.validate_curation(clips)


def test_curation_rejects_unsafe_members_and_bad_ids() -> None:
    clips = fake_curation()
    with pytest.raises(bnt.NaturalTechError, match="unsafe archive member"):
        bnt.validate_curation([replace(clips[0], member="../evil.mp3"), *clips[1:]])
    with pytest.raises(bnt.NaturalTechError, match="does not match"):
        bnt.validate_curation([replace(clips[0], clip_id="fleurs-0001"), *clips[1:]])


def test_curation_rejects_a_category_outside_its_domains() -> None:
    clips = fake_curation()
    with pytest.raises(bnt.NaturalTechError, match="is not one of its domains"):
        bnt.validate_curation([replace(clips[0], category="security"), *clips[1:]])


# --- references and terms -------------------------------------------------


def test_reference_is_normalized_but_keeps_accents() -> None:
    reference = bnt.normalize_reference("El servidor HTTP, después.")
    assert reference == "el servidor http después"
    assert bnt.term_present("servidor http", reference)
    assert not bnt.term_present("serv", reference)
    assert bnt.term_present("http", reference)


def test_manifest_terms_work_with_term_recall() -> None:
    from term_recall import clip_recall

    record = bnt.build_record(
        clip=fake_clip(1, ("servidor", "cliente")),
        audio_path="clips/tech-nat-0001.wav",
        audio_sha256="0" * 64,
        audio_bytes=32_000,
        duration_s=1.0,
    )
    present, total, present_terms, missing = clip_recall(record["terms"], record["reference"])
    assert (present, total, missing) == (2, 2, [])
    assert present_terms == ["servidor", "cliente"]
    assert clip_recall(record["terms"], "")[0] == 0


# --- manifest -------------------------------------------------------------


def test_build_record_has_the_fields_the_runner_requires() -> None:
    record = bnt.build_record(
        clip=fake_clip(7, ("latencia",)),
        audio_path="clips/tech-nat-0007.wav",
        audio_sha256="a" * 64,
        audio_bytes=32_000,
        duration_s=1.2345,
    )
    for field in ("clip_id", "audio_path", "audio_sha256", "duration_s", "reference"):
        assert record[field] not in (None, "")
    assert record["subset"] == "natural"
    assert record["synthetic"] is False
    assert record["reference_status"] == "pending_human_validation"
    assert record["review"]["reviewer"] is None
    assert record["license"] == "CC0-1.0"
    assert record["source_url"] == bnt.ARCHIVE_URL
    assert record["author"]
    assert record["duration_s"] == round(1.2345, 3)
    assert record["domain_tags"] == ["networking"]
    assert bnt.normalize_reference(record["reference_raw"]) == record["reference"]


# --- audio verification ---------------------------------------------------


def test_verify_audio_accepts_a_good_measurement() -> None:
    info = bnt.AudioInfo(
        duration_s=6.0, sample_rate=16000, channels=1, codec_name="pcm_s16le", size_bytes=1
    )
    assert bnt.verify_audio(Path("x.wav"), expected_duration_ms=6000, info=info) == 6.0


@pytest.mark.parametrize(
    ("info", "expected_ms", "match"),
    [
        (
            bnt.AudioInfo(1.0, 8000, 1, "pcm_s16le", 1),
            1000,
            "expected 16000",
        ),
        (bnt.AudioInfo(1.0, 16000, 2, "pcm_s16le", 1), 1000, "expected mono"),
        (bnt.AudioInfo(1.0, 16000, 1, "mp3", 1), 1000, "expected pcm_s16le"),
        (bnt.AudioInfo(2.5, 16000, 1, "pcm_s16le", 1), 4000, "differs from the source"),
    ],
)
def test_verify_audio_rejects_bad_measurements(
    info: bnt.AudioInfo, expected_ms: int, match: str
) -> None:
    with pytest.raises(bnt.NaturalTechError, match=match):
        bnt.verify_audio(Path("x.wav"), expected_duration_ms=expected_ms, info=info)


def test_transcode_builds_the_expected_ffmpeg_command(tmp_path: Path) -> None:
    calls: list[list[str]] = []

    class Completed:
        returncode = 0
        stderr = ""
        stdout = ""

    def runner(command: object) -> Completed:
        calls.append(list(command))  # type: ignore[arg-type]
        return Completed()

    dest = tmp_path / "out.wav"
    bnt.transcode(Path("in.mp3"), dest, ffmpeg="/usr/bin/ffmpeg", runner=runner)
    command = calls[0]
    assert command[:2] == ["/usr/bin/ffmpeg", "-hide_banner"]
    assert command[-1] == str(dest)
    for pair in (["-ar", "16000"], ["-ac", "1"], ["-c:a", "pcm_s16le"]):
        index = command.index(pair[0])
        assert command[index + 1] == pair[1]


def test_transcode_surfaces_ffmpeg_failures() -> None:
    class Failed:
        returncode = 1
        stderr = "boom"
        stdout = ""

    with pytest.raises(bnt.NaturalTechError, match="ffmpeg failed"):
        bnt.transcode(
            Path("in.mp3"), Path("out.wav"), ffmpeg="ffmpeg", runner=lambda command: Failed()
        )


# --- archive handling -----------------------------------------------------


def test_check_archive_rejects_wrong_size_and_digest(tmp_path: Path) -> None:
    archive = tmp_path / "a.tar"
    archive.write_bytes(b"1234")
    with pytest.raises(bnt.NaturalTechError, match="bytes, expected"):
        bnt.check_archive(archive, expected_sha256="0" * 64, expected_bytes=99)
    with pytest.raises(bnt.NaturalTechError, match="SHA-256"):
        bnt.check_archive(archive, expected_sha256="0" * 64, expected_bytes=4)


def test_extract_member_rejects_missing_and_unsafe_members(tmp_path: Path) -> None:
    archive = make_archive(tmp_path, fake_curation()[:1])
    with pytest.raises(bnt.NaturalTechError, match="not found"):
        bnt.extract_member(archive, "es_test_0/nope.mp3", tmp_path / "x.mp3")
    with pytest.raises(bnt.NaturalTechError, match="unsafe"):
        bnt.extract_member(archive, "../evil.mp3", tmp_path / "x.mp3")


# --- end-to-end build -----------------------------------------------------


def test_build_writes_a_manifest_the_runner_accepts(tmp_path: Path) -> None:
    from m4 import load_manifest

    fixture = build_fixture(tmp_path)
    summary = fixture["summary"]
    rows = load_manifest(fixture["manifest"])  # type: ignore[arg-type]
    assert len(rows) == 30
    assert summary["clips"] == 30  # type: ignore[index]
    assert summary["glossary_size"] == 50  # type: ignore[index]
    assert summary["status"] == "partial"  # type: ignore[index]
    assert summary["reference_status"]["human_validated_by_voxmancer"] == 0  # type: ignore[index]
    assert rows[0]["subset"] == "natural"
    assert rows[0]["reference_status"] == "pending_human_validation"
    assert rows[0]["audio_path"] == "clips/tech-nat-0001.wav"
    audio = (fixture["out"] / rows[0]["audio_path"]).resolve()  # type: ignore[operator]
    assert bnt.sha256_file(audio) == rows[0]["audio_sha256"]


def test_build_is_byte_identical_on_rebuild(tmp_path: Path) -> None:
    first = build_fixture(tmp_path / "one")
    second = build_fixture(tmp_path / "two")
    assert first["manifest"].read_bytes() == second["manifest"].read_bytes()  # type: ignore[union-attr]
    assert first["summary_path"].read_bytes() == second["summary_path"].read_bytes()  # type: ignore[union-attr]


def test_build_refuses_to_overwrite_without_force(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    clips = fake_curation()
    archive = make_archive(tmp_path / "src", clips)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    with pytest.raises(bnt.NaturalTechError, match="already exist"):
        bnt.build(
            out_dir=fixture["out"],  # type: ignore[arg-type]
            manifest_path=fixture["manifest"],  # type: ignore[arg-type]
            summary_path=fixture["summary_path"],  # type: ignore[arg-type]
            archive=archive,
            curation=clips,
            expected_archive_sha256=digest,
            expected_archive_bytes=archive.stat().st_size,
            which=lambda name: f"/bin/{name}",
            measure=wave_info,
            transcoder=copy_transcoder,
            tool_meta={"ffmpeg_version": "test", "ffprobe_version": "test"},
            now=lambda: FROZEN,
        )


def test_build_fails_when_a_member_is_missing(tmp_path: Path) -> None:
    clips = fake_curation()
    archive = make_archive(tmp_path / "src", clips[:-1])
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    with pytest.raises(bnt.NaturalTechError, match="not found"):
        bnt.build(
            out_dir=tmp_path / "out",
            manifest_path=tmp_path / "out" / "m.jsonl",
            summary_path=tmp_path / "out" / "s.json",
            archive=archive,
            curation=clips,
            expected_archive_sha256=digest,
            expected_archive_bytes=archive.stat().st_size,
            which=lambda name: f"/bin/{name}",
            measure=wave_info,
            transcoder=copy_transcoder,
            tool_meta={"ffmpeg_version": "test", "ffprobe_version": "test"},
        )


def test_build_fails_on_archive_digest_mismatch(tmp_path: Path) -> None:
    clips = fake_curation()
    archive = make_archive(tmp_path / "src", clips)
    with pytest.raises(bnt.NaturalTechError, match="SHA-256"):
        bnt.build(
            out_dir=tmp_path / "out",
            manifest_path=tmp_path / "out" / "m.jsonl",
            summary_path=tmp_path / "out" / "s.json",
            archive=archive,
            curation=clips,
            expected_archive_sha256="0" * 64,
            expected_archive_bytes=archive.stat().st_size,
            which=lambda name: f"/bin/{name}",
            measure=wave_info,
            transcoder=copy_transcoder,
            tool_meta={"ffmpeg_version": "test", "ffprobe_version": "test"},
        )


def test_dry_run_needs_no_tools_archive_or_network(tmp_path: Path) -> None:
    def forbidden(*_args: object, **_kwargs: object) -> None:
        raise AssertionError("dry run must not touch tools or the network")

    preview = bnt.build(
        out_dir=tmp_path / "out",
        manifest_path=tmp_path / "out" / "m.jsonl",
        summary_path=tmp_path / "out" / "s.json",
        curation=fake_curation(),
        dry_run=True,
        which=forbidden,
        opener=forbidden,
    )
    assert preview["dry_run"] is True
    assert preview["clips"] == 30
    assert preview["glossary_size"] == 50
    assert not (tmp_path / "out").exists()


def test_summary_is_json_and_keeps_status_honest(tmp_path: Path) -> None:
    fixture = build_fixture(tmp_path)
    payload = json.loads(fixture["summary_path"].read_text(encoding="utf-8"))  # type: ignore[union-attr]
    assert payload["dataset"] == "voxmancer-tech-es-natural"
    assert payload["synthetic"] is False
    assert payload["license"]["id"] == "CC0-1.0"
    assert payload["archive"]["sha256"]
    assert payload["duration_s"]["total"] == 30.0
    limitations = " ".join(payload["limitations"]).lower()
    assert "read speech" in limitations
    assert "pending owner validation" in limitations
    assert "20-60 s" in limitations
