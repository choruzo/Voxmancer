from __future__ import annotations

import sys
import threading
import time
from pathlib import Path
from threading import Event as ThreadEvent

import pytest
from fastapi.testclient import TestClient

from tests.api.test_analysis import _upload
from voxmancer.analysis.diarization import (
    DiarizationCancelled,
    DiarizationError,
    DiarizationRequest,
    DiarizationTimeout,
    SubprocessDiarizer,
)
from voxmancer.api.app import create_app
from voxmancer.proc import active_pids
from voxmancer.settings import Settings

FAKE_WORKER = """\
import argparse, json, os, time

parser = argparse.ArgumentParser()
parser.add_argument("--request")
parser.add_argument("--result")
args = parser.parse_args()
mode = os.environ.get("FAKE_DIAR_MODE", "ok")
if mode == "crash":
    raise SystemExit(3)
if mode == "sleep":
    time.sleep(60)
if mode == "partial":
    with open(args.result, "w") as handle:
        handle.write('{"turns": [')
        handle.flush()
    time.sleep(60)
if mode == "garbage":
    with open(args.result, "w") as handle:
        handle.write("not json")
    raise SystemExit(0)
payload = {
    "schema_version": "1",
    "speaker_count": 2,
    "turns": [
        {"start": 1.0, "end": 2.0, "speaker": "S1", "confidence": None},
        {"start": 0.0, "end": 1.0, "speaker": "S2", "confidence": None},
    ],
    "backend": {"id": "fake-worker"},
    "warnings": [],
}
with open(args.result, "w") as handle:
    json.dump(payload, handle)
"""


def _worker(tmp_path: Path) -> list[str]:
    script = tmp_path / "fake_worker.py"
    script.write_text(FAKE_WORKER, encoding="utf-8")
    return [sys.executable, str(script)]


def _diarizer(tmp_path: Path, *, timeout_s: float = 30.0) -> SubprocessDiarizer:
    segmentation = tmp_path / "segmentation.onnx"
    embedding = tmp_path / "embedding.onnx"
    segmentation.write_bytes(b"model")
    embedding.write_bytes(b"model")
    return SubprocessDiarizer(
        segmentation,
        embedding,
        work_dir=tmp_path / "work",
        timeout_s=timeout_s,
        worker_command=_worker(tmp_path),
    )


def _wait_for_child(deadline_s: float = 10.0) -> None:
    deadline = time.monotonic() + deadline_s
    while time.monotonic() < deadline:
        if active_pids():
            return
        time.sleep(0.02)
    raise AssertionError("the diarization child process never started")


def test_a_valid_child_result_is_parsed_and_time_ordered(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("FAKE_DIAR_MODE", "ok")
    result = _diarizer(tmp_path).diarize(DiarizationRequest(tmp_path / "a.wav"))
    assert result.speaker_count == 2
    assert [turn.speaker for turn in result.turns] == ["S2", "S1"]
    assert not any((tmp_path / "work").glob("voxmancer-diar-*"))


def test_cancellation_terminates_the_child_and_cleans_scratch(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("FAKE_DIAR_MODE", "sleep")
    diarizer = _diarizer(tmp_path)
    cancel = ThreadEvent()
    errors: list[BaseException] = []
    before = active_pids()

    def run() -> None:
        try:
            diarizer.diarize(
                DiarizationRequest(tmp_path / "a.wav", cancel_event=cancel, timeout_s=60)
            )
        except BaseException as exc:  # noqa: BLE001 - asserted below
            errors.append(exc)

    worker = threading.Thread(target=run)
    worker.start()
    try:
        _wait_for_child()
        assert active_pids() - before
    finally:
        cancel.set()
        worker.join(10)
    assert not worker.is_alive()
    assert len(errors) == 1 and isinstance(errors[0], DiarizationCancelled)
    assert active_pids() == before
    assert not any((tmp_path / "work").glob("voxmancer-diar-*"))


def test_timeout_kills_the_child_and_leaves_no_result(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("FAKE_DIAR_MODE", "sleep")
    before = active_pids()
    started = time.monotonic()
    with pytest.raises(DiarizationTimeout):
        _diarizer(tmp_path, timeout_s=0.4).diarize(DiarizationRequest(tmp_path / "a.wav"))
    assert time.monotonic() - started < 10
    assert active_pids() == before
    assert not any((tmp_path / "work").glob("voxmancer-diar-*"))


def test_a_cancelled_partial_result_is_never_parsed(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("FAKE_DIAR_MODE", "partial")
    diarizer = _diarizer(tmp_path)
    cancel = ThreadEvent()
    errors: list[BaseException] = []

    def run() -> None:
        try:
            diarizer.diarize(
                DiarizationRequest(tmp_path / "a.wav", cancel_event=cancel, timeout_s=60)
            )
        except BaseException as exc:  # noqa: BLE001 - asserted below
            errors.append(exc)

    worker = threading.Thread(target=run)
    worker.start()
    try:
        _wait_for_child()
    finally:
        time.sleep(0.2)
        cancel.set()
        worker.join(10)
    assert len(errors) == 1 and isinstance(errors[0], DiarizationCancelled)
    leftovers = list((tmp_path / "work").rglob("*")) if (tmp_path / "work").exists() else []
    assert leftovers == []


def test_a_crashed_child_is_reported_without_a_result(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("FAKE_DIAR_MODE", "crash")
    with pytest.raises(DiarizationError):
        _diarizer(tmp_path).diarize(DiarizationRequest(tmp_path / "a.wav"))


def test_invalid_or_missing_child_json_is_rejected(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("FAKE_DIAR_MODE", "garbage")
    with pytest.raises(DiarizationError):
        _diarizer(tmp_path).diarize(DiarizationRequest(tmp_path / "a.wav"))


class SlowDiarizer:
    id = "slow"

    def __init__(self) -> None:
        self.started = threading.Event()
        self.finished = threading.Event()

    def info(self) -> dict[str, object]:
        return {"id": self.id, "synthetic": False}

    def diarize(self, request: DiarizationRequest) -> object:
        assert request.cancel_event is not None
        self.started.set()
        request.cancel_event.wait(10)
        self.finished.set()
        raise DiarizationCancelled("cancelled")


def test_the_manager_waits_for_the_worker_before_releasing_the_slot(tmp_path, monkeypatch) -> None:
    slow = SlowDiarizer()
    monkeypatch.setattr("voxmancer.analysis.manager.build_diarizer", lambda settings: slow)
    monkeypatch.setattr("voxmancer.analysis.manager.build_client", lambda settings: None)
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        diarization_backend="fake",
    )
    with TestClient(create_app(settings)) as client:
        job_id = _upload(client)
        created = client.post(f"/api/v1/jobs/{job_id}/analysis", json={"kind": "diarization"})
        assert created.status_code == 202, created.text
        analysis_id = created.json()["id"]
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline and not slow.started.is_set():
            time.sleep(0.02)
        assert slow.started.is_set(), "the diarizer never started"
        cancelled = client.post(f"/api/v1/analysis/{analysis_id}/cancel")
        assert cancelled.status_code == 200, cancelled.text
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            final = client.get(f"/api/v1/analysis/{analysis_id}").json()
            if final["status"] in {"succeeded", "failed", "cancelled"}:
                break
            time.sleep(0.02)
        assert final["status"] == "cancelled"
        # The worker observed the cancellation and had already returned when
        # the manager committed the terminal state.
        assert slow.finished.is_set()


def _real_models() -> tuple[Path, Path, Path] | None:
    import os

    values = (
        os.environ.get("VOXMANCER_TEST_SEGMENTATION_MODEL"),
        os.environ.get("VOXMANCER_TEST_EMBEDDING_MODEL"),
        os.environ.get("VOXMANCER_TEST_AUDIO"),
    )
    if not all(values):
        return None
    paths = tuple(Path(value) for value in values)
    if not all(path.is_file() for path in paths):
        return None
    return paths  # type: ignore[return-value]


@pytest.mark.integration
def test_real_sherpa_runs_and_is_killed_on_timeout(tmp_path) -> None:
    models = _real_models()
    if models is None:
        pytest.skip("set VOXMANCER_TEST_{SEGMENTATION,EMBEDDING}_MODEL and _AUDIO")
    segmentation, embedding, audio = models
    before = active_pids()
    diarizer = SubprocessDiarizer(
        segmentation,
        embedding,
        work_dir=tmp_path / "work",
        timeout_s=120.0,
    )
    result = diarizer.diarize(
        DiarizationRequest(audio, num_speakers=2, max_duration_s=3600, timeout_s=120.0)
    )
    assert result.speaker_count >= 1
    assert result.turns
    assert result.backend["id"] == "sherpa-onnx"
    assert active_pids() == before
    assert not any((tmp_path / "work").glob("voxmancer-diar-*"))

    with pytest.raises(DiarizationTimeout):
        SubprocessDiarizer(
            segmentation,
            embedding,
            work_dir=tmp_path / "work",
            timeout_s=0.05,
            terminate_grace_s=1.0,
        ).diarize(DiarizationRequest(audio, timeout_s=0.05))
    assert active_pids() == before
    assert not any((tmp_path / "work").glob("voxmancer-diar-*"))


def test_a_later_run_recovers_after_a_child_failure(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("FAKE_DIAR_MODE", "crash")
    diarizer = _diarizer(tmp_path)
    with pytest.raises(DiarizationError):
        diarizer.diarize(DiarizationRequest(tmp_path / "a.wav"))
    monkeypatch.setenv("FAKE_DIAR_MODE", "ok")
    result = diarizer.diarize(DiarizationRequest(tmp_path / "a.wav"))
    assert result.speaker_count == 2
