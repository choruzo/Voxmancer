from __future__ import annotations

import asyncio
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from tests.api.test_analysis import SlowLlmClient, _upload
from voxmancer.analysis.llm.client import LlmConfig
from voxmancer.api.app import create_app
from voxmancer.settings import Settings


class FastLlmClient:
    def __init__(self) -> None:
        self.config = LlmConfig(
            base_url="http://127.0.0.1:9/v1",
            model="fake-llm",
            api_key=None,
            timeout_s=5.0,
            max_context_tokens=2048,
            max_output_tokens=512,
            temperature=0.0,
            json_mode=True,
            max_retries=0,
            allow_remote=False,
        )

    async def chat_json(self, messages, *, max_tokens=None):
        ids = [0]
        return (
            {
                "title": "Resumen",
                "overview": "Texto",
                "topics": [{"title": "Tema", "summary": "Detalle", "segment_ids": ids}],
                "decisions": [{"text": "Decisión", "segment_ids": ids}],
                "action_items": [],
                "open_questions": [],
                "warnings": [],
            },
            SimpleNamespace(input_tokens=1, output_tokens=1, finish_reason="stop"),
        )

    async def aclose(self) -> None:
        return None


class QueuedSlowClient(SlowLlmClient):
    async def chat_json(self, messages, *, max_tokens=None):  # type: ignore[override]
        self.calls += 1
        await asyncio.sleep(60)
        raise AssertionError("should have been cancelled")


def _settings(tmp_path, **overrides) -> Settings:
    values = dict(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        llm_base_url="http://127.0.0.1:9/v1",
        llm_model="fake-llm",
    )
    values.update(overrides)
    return Settings(**values)


def _wait(client: TestClient, analysis_id: str, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    last: dict = {}
    while time.monotonic() < deadline:
        last = client.get(f"/api/v1/analysis/{analysis_id}").json()
        if last["status"] in {"succeeded", "failed", "cancelled"}:
            return last
        time.sleep(0.02)
    return last


def test_admission_rejects_duplicate_and_saturated_queues(tmp_path, monkeypatch) -> None:
    slow = QueuedSlowClient()
    monkeypatch.setattr("voxmancer.analysis.manager.build_client", lambda settings: slow)
    with TestClient(create_app(_settings(tmp_path, analysis_max_pending=1))) as client:
        job_id = _upload(client)
        first = client.post(
            f"/api/v1/jobs/{job_id}/analysis", json={"kind": "llm", "profile": "summary"}
        )
        assert first.status_code == 202, first.text
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if client.get(f"/api/v1/analysis/{first.json()['id']}").json()["status"] == "running":
                break
            time.sleep(0.02)
        duplicate = client.post(
            f"/api/v1/jobs/{job_id}/analysis", json={"kind": "llm", "profile": "summary"}
        )
        assert duplicate.status_code == 409
        assert duplicate.json()["error"]["code"] == "analysis_exists"

        queued = client.post(
            f"/api/v1/jobs/{job_id}/analysis", json={"kind": "llm", "profile": "minutes"}
        )
        assert queued.status_code == 202, queued.text
        saturated = client.post(
            f"/api/v1/jobs/{job_id}/analysis", json={"kind": "llm", "profile": "actions"}
        )
        assert saturated.status_code == 429
        assert saturated.json()["error"]["code"] == "analysis_saturated"
        client.post(f"/api/v1/analysis/{first.json()['id']}/cancel")
        client.post(f"/api/v1/analysis/{queued.json()['id']}/cancel")


def test_delete_is_refused_while_an_analysis_is_active(tmp_path, monkeypatch) -> None:
    slow = QueuedSlowClient()
    monkeypatch.setattr("voxmancer.analysis.manager.build_client", lambda settings: slow)
    with TestClient(create_app(_settings(tmp_path))) as client:
        job_id = _upload(client)
        created = client.post(
            f"/api/v1/jobs/{job_id}/analysis", json={"kind": "llm", "profile": "summary"}
        )
        assert created.status_code == 202, created.text
        removed = client.delete(f"/api/v1/jobs/{job_id}")
        assert removed.status_code == 409
        assert removed.json()["error"]["code"] == "job_analysis_active"
        client.post(f"/api/v1/analysis/{created.json()['id']}/cancel")


def test_editing_the_transcript_marks_derived_results_stale(tmp_path, monkeypatch) -> None:
    fast = FastLlmClient()
    monkeypatch.setattr("voxmancer.analysis.manager.build_client", lambda settings: fast)
    with TestClient(create_app(_settings(tmp_path))) as client:
        job_id = _upload(client)
        created = client.post(
            f"/api/v1/jobs/{job_id}/analysis", json={"kind": "llm", "profile": "summary"}
        )
        assert created.status_code == 202, created.text
        finished = _wait(client, created.json()["id"])
        assert finished["status"] == "succeeded"
        assert finished["stale"] is False

        result = client.get(f"/api/v1/jobs/{job_id}/result").json()
        index = result["segments"][0]["index"]
        edited = client.patch(
            f"/api/v1/jobs/{job_id}/result",
            json={"segments": [{"index": index, "text": "texto corregido"}]},
        )
        assert edited.status_code == 200, edited.text
        refreshed = client.get(f"/api/v1/analysis/{created.json()['id']}").json()
        assert refreshed["stale"] is True
        assert refreshed["source_revision"]


@pytest.mark.parametrize(
    "payload",
    [
        {"kind": "diarization", "num_speakers": 2, "max_speakers": 3},
        {"kind": "llm", "profile": "summary", "num_speakers": 2},
    ],
)
def test_speaker_parameter_conflicts_are_rejected(tmp_path, payload) -> None:
    with TestClient(create_app(_settings(tmp_path))) as client:
        job_id = _upload(client)
        response = client.post(f"/api/v1/jobs/{job_id}/analysis", json=payload)
        assert response.status_code == 422


def test_cancellation_during_persistence_never_reports_success(tmp_path, monkeypatch) -> None:
    from voxmancer.analysis.manager import AnalysisManager

    fast = FastLlmClient()
    monkeypatch.setattr("voxmancer.analysis.manager.build_client", lambda settings: fast)
    started = asyncio.Event()
    original = AnalysisManager._persist_success

    async def slow_persist(self, analysis_id, job_id, payload, cancel_event):
        started.set()
        await asyncio.sleep(0.4)
        return await original(self, analysis_id, job_id, payload, cancel_event)

    monkeypatch.setattr(AnalysisManager, "_persist_success", slow_persist)
    with TestClient(create_app(_settings(tmp_path))) as client:
        job_id = _upload(client)
        created = client.post(
            f"/api/v1/jobs/{job_id}/analysis", json={"kind": "llm", "profile": "summary"}
        )
        assert created.status_code == 202, created.text
        deadline = time.monotonic() + 5
        while not started.is_set() and time.monotonic() < deadline:
            time.sleep(0.01)
        assert started.is_set()
        client.post(f"/api/v1/analysis/{created.json()['id']}/cancel")
        finished = _wait(client, created.json()["id"])
        assert finished["status"] == "cancelled"
        assert finished["result"] is None


def test_llm_backlog_does_not_block_diarization(tmp_path, monkeypatch) -> None:
    slow = QueuedSlowClient()
    monkeypatch.setattr("voxmancer.analysis.manager.build_client", lambda settings: slow)
    settings = _settings(
        tmp_path, llm_concurrency=1, analysis_concurrency=1, diarization_backend="fake"
    )
    with TestClient(create_app(settings)) as client:
        job_id = _upload(client)
        llm = client.post(
            f"/api/v1/jobs/{job_id}/analysis", json={"kind": "llm", "profile": "summary"}
        )
        assert llm.status_code == 202, llm.text
        diarization = client.post(f"/api/v1/jobs/{job_id}/analysis", json={"kind": "diarization"})
        assert diarization.status_code == 202, diarization.text
        finished = _wait(client, diarization.json()["id"])
        assert finished["status"] == "succeeded", finished
        client.post(f"/api/v1/analysis/{llm.json()['id']}/cancel")


def test_failed_analysis_never_exposes_a_persisted_partial_result() -> None:
    from datetime import UTC, datetime

    from voxmancer.api.analysis import _analysis_out
    from voxmancer.models_db import AnalysisJob

    now = datetime.now(UTC)
    row = AnalysisJob(
        id="a1",
        job_id="j1",
        kind="llm",
        status="failed",
        priority=0,
        progress=50,
        config_json="{}",
        result_json='{"result": {"decisions": ["parcial"]}}',
        created_at=now,
        queued_at=now,
    )
    assert _analysis_out(row).result is None


def test_llm_unavailability_does_not_affect_asr(tmp_path, monkeypatch) -> None:
    from voxmancer.analysis.llm.client import LlmError

    class FailingClient(FastLlmClient):
        async def chat_json(self, messages, *, max_tokens=None):
            raise LlmError("endpoint unavailable")

    failing = FailingClient()
    monkeypatch.setattr("voxmancer.analysis.manager.build_client", lambda settings: failing)
    with TestClient(create_app(_settings(tmp_path))) as client:
        job_id = _upload(client)
        created = client.post(
            f"/api/v1/jobs/{job_id}/analysis", json={"kind": "llm", "profile": "summary"}
        )
        assert created.status_code == 202, created.text
        finished = _wait(client, created.json()["id"])
        assert finished["status"] == "failed"
        assert finished["error_code"] == "llm_error"
        # The ASR path still works while the analysis endpoint is down.
        assert client.get(f"/api/v1/jobs/{job_id}").json()["status"] == "completed"
        assert _upload(client)
