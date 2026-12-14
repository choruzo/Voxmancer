"""M8 FR-92..95. No external traffic or real credentials."""

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from tests.api.test_analysis import _upload, _wait_analysis
from tests.helpers import seed_key
from voxmancer.analysis.llm.client import LlmClient
from voxmancer.api.app import create_app
from voxmancer.settings import Settings

SAVE = "/api/v1/llm/providers"
TEST = "/api/v1/llm/models"
SYSTEM = "/api/v1/system"
NAN = {"provider": "nan", "model": "deepseek-v4-flash", "api_key": "test-only-secret"}


def settings(tmp_path: Path, **kwargs) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        host="127.0.0.1",
        test_mode=True,
        llm_base_url="",
        llm_model="",
        **kwargs,
    )


@pytest.fixture
def requests(monkeypatch):
    calls = []

    def respond(request: httpx.Request):
        calls.append(request)
        if request.method == "GET":
            return httpx.Response(200, json={"data": [{"id": "z"}, {"id": "a"}, {"id": "z"}, {}]})
        reply = {
            "overview": "unsupported",
            "topics": [{"title": "Topic", "summary": "Answer", "segment_ids": [0]}],
        }
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(reply)}}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 9},
            },
        )

    async def get_client(self):
        if self._client is None:
            self._client = httpx.AsyncClient(transport=httpx.MockTransport(respond))
        return self._client

    monkeypatch.setattr(LlmClient, "_get_client", get_client)
    return calls


def test_private_by_default(tmp_path, requests):
    opts = settings(tmp_path, llm_allow_remote=False)
    with TestClient(create_app(opts)) as c:
        assert not c.get(SYSTEM).json()["llm"]["available"]
        failed = c.put(SAVE, json={"api_key": NAN["api_key"]})
        assert failed.status_code == 422 and NAN["api_key"] not in failed.text
        saved = c.put(SAVE, json=NAN)
        assert saved.status_code == 200 and NAN["api_key"] not in saved.text
        assert not saved.json()["providers"][0]["enabled"]
        assert c.post(TEST, json=NAN).status_code == 422
        assert (opts.data_dir / "secrets" / "llm.json").stat().st_mode & 0o077 == 0
    with TestClient(create_app(opts)) as c:
        info = c.get(SYSTEM)
        assert NAN["api_key"] not in info.text
        assert info.json()["llm"]["default"] == "nan"
        assert not c.delete(SAVE + "/nan").json()["available"]
        assert NAN["api_key"] not in (opts.data_dir / "secrets" / "llm.json").read_text()
    assert not requests


def test_models_consent_and_chat(tmp_path, requests):
    with TestClient(create_app(settings(tmp_path, llm_allow_remote=True))) as c:
        info = c.put(SAVE, json=NAN).json()
        revision = info["providers"][0]["revision"]
        assert c.post(TEST, json={"provider": "nan"}).json() == ["a", "z"]
        assert str(requests[0].url) == "https://api.nan.builders/v1/models"
        assert not requests[0].content
        assert requests[0].headers["Authorization"] == "Bearer " + NAN["api_key"]
        job = _upload(c)
        url = f"/api/v1/jobs/{job}/analysis"
        body = {"kind": "llm", "profile": "chat", "provider": "nan", "instructions": "What?"}
        for extra in ({}, {"remote_consent": True}, {"provider_revision": revision}):
            assert c.post(url, json=body | extra).status_code == 422
        assert len(requests) == 1
        body.update(remote_consent=True, provider_revision=revision)
        first = c.post(url, json=body)
        assert first.status_code == 202
        result = _wait_analysis(c, first.json()["id"])["result"]
        assert result["question"] == "What?"
        assert result["result"]["overview"] == "Answer"
        assert result["provenance"]["usage"] == {"input_tokens": 12, "output_tokens": 9}
        assert result["provenance"]["remote_consent"]
        assert str(requests[-1].url) == "https://api.nan.builders/v1/chat/completions"
        assert json.loads(requests[-1].content)["model"] == NAN["model"]
        assert NAN["api_key"] not in c.get(url).text
        body.update(previous_id=first.json()["id"], instructions="Why?")
        other = _upload(c)
        assert c.post(f"/api/v1/jobs/{other}/analysis", json=body).status_code == 409
        second = c.post(url, json=body)
        assert _wait_analysis(c, second.json()["id"])["status"] == "succeeded"
        assert b"Answer" in requests[-1].content and b"Why?" in requests[-1].content
        third = c.post(
            url, json={**body, "previous_id": second.json()["id"], "instructions": "When?"}
        )
        assert _wait_analysis(c, third.json()["id"])["status"] == "succeeded"
        assert all(term in requests[-1].content for term in (b"What?", b"Why?", b"When?"))
        c.put(SAVE, json=NAN)
        assert c.post(url, json=body).status_code == 422
        assert len(requests) == 4


def test_local_selection_and_key_isolation(tmp_path, requests):
    with TestClient(create_app(settings(tmp_path, llm_allow_remote=True))) as c:
        c.put(SAVE, json=NAN)
        draft = {
            "provider": "custom",
            "base_url": "http://127.0.0.1:8082/v1",
            "model": "local",
            "make_default": True,
        }
        saved = c.put(SAVE, json=draft | {"api_key": "only-local"}).json()
        assert saved["default"] == "custom"
        assert c.put("/api/v1/llm/default/nan").json()["default"] == "nan"
        assert c.put("/api/v1/llm/default/custom").json()["default"] == "custom"
        assert c.post(TEST, json=draft | {"base_url": "https://example.org/v1"}).status_code == 200
        assert "Authorization" not in requests[-1].headers
        job = _upload(c)
        url = f"/api/v1/jobs/{job}/analysis"
        assert (
            c.post(url, json={"kind": "llm", "profile": "custom", "instructions": " "}).status_code
            == 422
        )
        study = c.post(url, json={"kind": "llm", "profile": "study"})
        assert _wait_analysis(c, study.json()["id"])["status"] == "succeeded"
        assert requests[-1].url.host == "127.0.0.1"
        assert requests[-1].headers["Authorization"] == "Bearer only-local"
        assert b"apuntes" in requests[-1].content
        for bad in [
            "https://user:pass@example.org",
            "http://example.org",
            "https://example.org/?key=value",
            "file:///tmp",
        ]:
            assert c.put(SAVE, json=draft | {"base_url": bad}).status_code == 422


def test_provider_admin_only(tmp_path, requests):
    opts = settings(tmp_path, auth_required=True)
    key = seed_key(opts, scopes="read,write")
    with TestClient(create_app(opts), headers={"Authorization": f"Bearer {key}"}) as c:
        assert not c.get(SYSTEM).json()["llm"]["editable"]
        assert c.put(SAVE, json=NAN).status_code == 403
        assert c.post(TEST, json=NAN).status_code == 403
        assert c.delete(SAVE + "/nan").status_code == 403
        assert c.put("/api/v1/llm/default/nan").status_code == 403
    assert not requests


def test_environment_removal_retains_saved_providers(tmp_path):
    opts = settings(tmp_path)
    opts.llm_base_url = "http://localhost:9000/v1"
    opts.llm_model = "operator"
    with TestClient(create_app(opts)) as c:
        assert (
            c.put(SAVE, json={"provider": "ollama", "model": "small"}).json()["default"]
            == "environment"
        )
    with TestClient(create_app(settings(tmp_path))) as c:
        assert c.get(SYSTEM).json()["llm"]["default"] == "ollama"


def test_chat_rejects_answer_without_citations(tmp_path, monkeypatch):
    from voxmancer.analysis.llm.client import LlmUsage

    async def chat(self, messages, **kwargs):
        return {
            "overview": "Unsupported answer",
            "topics": [{"title": "Topic", "summary": "Unsupported answer", "segment_ids": [777]}],
        }, LlmUsage()

    monkeypatch.setattr(LlmClient, "chat_json", chat)
    with TestClient(create_app(settings(tmp_path))) as c:
        c.put(SAVE, json={"provider": "ollama", "model": "small"})
        job = _upload(c)
        created = c.post(
            f"/api/v1/jobs/{job}/analysis",
            json={"kind": "llm", "profile": "chat", "instructions": "Question?"},
        )
        result = _wait_analysis(c, created.json()["id"])["result"]["result"]
        assert not result["topics"]
        assert "Unsupported answer" not in result["overview"]


def test_nan_uses_environment_only_for_fixed_destination(tmp_path, requests, monkeypatch):
    monkeypatch.setenv("NAN_API_KEY", "synthetic-env-key")
    opts = settings(tmp_path, llm_allow_remote=True)
    with TestClient(create_app(opts)) as c:
        info = c.get(SYSTEM).json()["llm"]
        assert info["nan_key_available"] and not info["available"] and not requests
        draft = {
            "provider": "nan",
            "model": "deepseek-v4-flash",
            "base_url": "https://example.org/v1",
        }
        assert c.post(TEST, json=draft).status_code == 200
        assert requests[-1].url.host == "api.nan.builders"
        assert requests[-1].headers["Authorization"] == "Bearer synthetic-env-key"
        saved = c.put(SAVE, json=draft)
        assert saved.json()["providers"][0]["has_key"]
        assert "synthetic-env-key" not in saved.text
        assert "synthetic-env-key" not in (opts.data_dir / "secrets" / "llm.json").read_text()
        assert c.post(TEST, json={**draft, "provider": "custom"}).status_code == 200
        assert "Authorization" not in requests[-1].headers
    monkeypatch.delenv("NAN_API_KEY")
    with TestClient(create_app(opts)) as c:
        assert not c.get(SYSTEM).json()["llm"]["providers"][0]["enabled"]
        assert c.post(TEST, json=draft).status_code == 422
        assert len(requests) == 2


@pytest.mark.parametrize("provider", ["environment", "ollama"])
def test_proxy_change_invalidates_queued_consent(tmp_path, requests, monkeypatch, provider):
    from voxmancer.analysis.manager import AnalysisManager

    opts = settings(tmp_path, llm_allow_remote=True, llm_proxy_url="http://proxy-a.example:8080")
    opts.llm_base_url = "http://127.0.0.1:8082/v1"
    opts.llm_model = "local"

    async def defer_workers(self):
        pass

    def revision(client):
        choices = client.get(SYSTEM).json()["llm"]["providers"]
        return next(p["revision"] for p in choices if p["id"] == provider)

    with monkeypatch.context() as patch:
        patch.setattr(AnalysisManager, "start", defer_workers)
        with TestClient(create_app(opts)) as c:
            if provider == "ollama":
                assert c.put(SAVE, json={"provider": provider, "model": "small"}).is_success
            url = f"/api/v1/jobs/{_upload(c)}/analysis"
            old = revision(c)
            body = {
                "kind": "llm",
                "profile": "summary",
                "provider": provider,
                "provider_revision": old,
                "remote_consent": True,
            }
            queued = c.post(url, json=body).json()
            assert queued["status"] == "queued"

    opts.llm_proxy_url = "http://proxy-b.example:8080"
    with TestClient(create_app(opts)) as c:
        restored = _wait_analysis(c, queued["id"])
        assert restored["error_code"] == "llm_disabled"
        assert c.post(url, json=body).status_code == 422
        assert not requests
        fresh = revision(c)
        assert fresh != old
        accepted = c.post(url, json={**body, "provider_revision": fresh})
        assert _wait_analysis(c, accepted.json()["id"])["status"] == "succeeded"
        assert len(requests) == 1
