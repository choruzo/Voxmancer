from __future__ import annotations

import math
import time
import wave
from io import BytesIO
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from tests.helpers import wait_for_status
from voxmancer.analysis.llm.client import LlmConfig
from voxmancer.api.app import create_app
from voxmancer.settings import Settings


def tone_wav_bytes(seconds: float = 1.0, rate: int = 16000) -> bytes:
    buffer = BytesIO()
    samples = bytearray()
    for index in range(int(rate * seconds)):
        gate = 8000 if (index // (rate // 4)) % 2 == 0 else 2000
        value = int(gate * math.sin(2 * math.pi * 220 * index / rate))
        samples += value.to_bytes(2, "little", signed=True)
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(bytes(samples))
    return buffer.getvalue()


class FakeLlmClient:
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
        self.calls = 0

    async def chat_json(self, messages, *, max_tokens=None):
        self.calls += 1
        return (
            {
                "title": "Resumen de prueba",
                "overview": "Se habló de <script>alert(1)</script> y de desplegar.",
                "topics": [{"title": "Tema", "summary": "Detalle", "segment_ids": [0]}],
                "decisions": [{"text": "Desplegar", "segment_ids": [0]}],
                "action_items": [
                    {
                        "task": "Preparar el release",
                        "owner": None,
                        "due_date": None,
                        "segment_ids": [0],
                    }
                ],
                "open_questions": [],
                "warnings": [],
            },
            SimpleNamespace(input_tokens=20, output_tokens=10),
        )

    async def aclose(self) -> None:
        return None


@pytest.fixture
def analysis_client(tmp_path, monkeypatch) -> TestClient:
    fake = FakeLlmClient()
    monkeypatch.setattr("voxmancer.analysis.manager.build_client", lambda settings: fake)
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        diarization_backend="fake",
        llm_base_url="http://127.0.0.1:9/v1",
        llm_model="fake-llm",
    )
    with TestClient(create_app(settings)) as client:
        yield client


def _upload(client: TestClient) -> str:
    response = client.post(
        "/api/v1/jobs",
        files={"file": ("clip.wav", tone_wav_bytes(), "audio/wav")},
        data={"language": "es"},
    )
    assert response.status_code == 202, response.text
    job_id = response.json()["id"]
    wait_for_status(client, job_id, {"completed"})
    return job_id


def _wait_analysis(client: TestClient, analysis_id: str, timeout_s: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout_s
    last: dict = {}
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/analysis/{analysis_id}")
        assert response.status_code == 200, response.text
        last = response.json()
        if last["status"] in {"succeeded", "failed", "cancelled"}:
            return last
        time.sleep(0.02)
    raise AssertionError(f"analysis {analysis_id} did not finish: {last}")


def test_diarization_analysis_preserves_asr_text(analysis_client: TestClient) -> None:
    job_id = _upload(analysis_client)
    before = analysis_client.get(f"/api/v1/jobs/{job_id}/result").json()

    created = analysis_client.post(f"/api/v1/jobs/{job_id}/analysis", json={"kind": "diarization"})
    assert created.status_code == 202, created.text
    analysis = _wait_analysis(analysis_client, created.json()["id"])
    assert analysis["status"] == "succeeded", analysis
    assert analysis["result"]["speaker_count"] >= 1

    diarization = analysis_client.get(f"/api/v1/jobs/{job_id}/diarization")
    assert diarization.status_code == 200, diarization.text
    payload = diarization.json()
    assert payload["turns"]
    assert payload["segments"]
    assert payload["speaker_count"] >= 1

    after = analysis_client.get(f"/api/v1/jobs/{job_id}/result").json()
    assert after["text"] == before["text"]
    assert [segment["start"] for segment in after["segments"]] == [
        segment["start"] for segment in before["segments"]
    ]


def test_llm_analysis_and_template_export(analysis_client: TestClient) -> None:
    job_id = _upload(analysis_client)
    created = analysis_client.post(
        f"/api/v1/jobs/{job_id}/analysis",
        json={"kind": "llm", "profile": "summary"},
    )
    assert created.status_code == 202, created.text
    analysis = _wait_analysis(analysis_client, created.json()["id"])
    assert analysis["status"] == "succeeded", analysis
    result = analysis["result"]["result"]
    assert result["decisions"][0]["segment_ids"] == [0]

    duplicate = analysis_client.post(
        f"/api/v1/jobs/{job_id}/analysis",
        json={"kind": "llm", "profile": "summary"},
    )
    assert duplicate.status_code in {202, 409}

    export = analysis_client.get(f"/api/v1/jobs/{job_id}/export/md?template=meeting_minutes")
    assert export.status_code == 200, export.text
    assert "## Resumen" in export.text
    assert "Desplegar" in export.text
    assert "[segmentos 0]" in export.text

    html = analysis_client.get(f"/api/v1/jobs/{job_id}/export/html?template=diarized_report")
    assert html.status_code == 200, html.text
    assert "<script>alert(1)</script>" not in html.text
    assert "&lt;script&gt;" in html.text


def test_missing_job_and_unknown_template_errors(analysis_client: TestClient) -> None:
    missing = analysis_client.post(
        "/api/v1/jobs/does-not-exist/analysis", json={"kind": "diarization"}
    )
    assert missing.status_code == 404

    job_id = _upload(analysis_client)
    unknown = analysis_client.get(f"/api/v1/jobs/{job_id}/export/md?template=nope")
    assert unknown.status_code == 404
    assert unknown.json()["error"]["code"] == "template_not_found"


class SlowLlmClient(FakeLlmClient):
    async def chat_json(self, messages, *, max_tokens=None):
        import asyncio

        self.calls += 1
        await asyncio.sleep(30)
        raise AssertionError("should have been cancelled")


def test_running_analysis_can_be_cancelled(tmp_path, monkeypatch) -> None:
    slow = SlowLlmClient()
    monkeypatch.setattr("voxmancer.analysis.manager.build_client", lambda settings: slow)
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        llm_base_url="http://127.0.0.1:9/v1",
        llm_model="slow-llm",
    )
    with TestClient(create_app(settings)) as client:
        job_id = _upload(client)
        created = client.post(
            f"/api/v1/jobs/{job_id}/analysis",
            json={"kind": "llm", "profile": "summary"},
        )
        assert created.status_code == 202, created.text
        analysis_id = created.json()["id"]
        cancelled = client.post(f"/api/v1/analysis/{analysis_id}/cancel")
        assert cancelled.status_code == 200, cancelled.text
        analysis = _wait_analysis(client, analysis_id)
        assert analysis["status"] == "cancelled"
        # The source job is untouched by cancelling a derived analysis.
        assert client.get(f"/api/v1/jobs/{job_id}").json()["status"] == "completed"


def test_task_completion_is_shared_and_reversible(analysis_client: TestClient):
    c = analysis_client
    job = _upload(c)
    url = f"/api/v1/jobs/{job}/analysis"
    aid = c.post(url, json={"kind": "llm", "profile": "actions"}).json()["id"]
    initial = _wait_analysis(c, aid)
    path = f"/api/v1/analysis/{aid}/tasks"
    assert c.patch(path + "/1", json={"completed": True}).status_code == 404
    assert c.patch(path + "/0", json={"completed": True}).status_code == 200
    updated = c.get(url).json()[0]
    assert updated["completed_tasks"] == [0]
    assert updated["result"] == initial["result"]
    assert c.patch(path + "/0", json={"completed": False}).json()["completed_tasks"] == []
    c.patch(f"/api/v1/jobs/{job}/result", json={"segments": [{"index": 0, "text": "edited"}]})
    assert c.patch(path + "/0", json={"completed": True}).status_code == 409
