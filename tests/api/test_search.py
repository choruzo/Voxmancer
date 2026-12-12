from __future__ import annotations

from fastapi.testclient import TestClient

from tests.conftest import wait_for_status, wav_bytes


def _completed_job(client: TestClient) -> str:
    response = client.post(
        "/api/v1/jobs",
        files={"file": ("clip.wav", wav_bytes(), "audio/wav")},
        data={"language": "es"},
    )
    assert response.status_code == 202, response.text
    job_id = response.json()["id"]
    wait_for_status(client, job_id, {"completed"})
    return job_id


def test_search_finds_text_and_survives_edits(client: TestClient) -> None:
    job_id = _completed_job(client)
    found = client.get("/api/v1/search", params={"q": "hola"})
    assert found.status_code == 200, found.text
    payload = found.json()
    assert payload["total"] >= 1
    assert payload["mode"] in {"fts5", "like"}
    assert payload["items"][0]["job_id"] == job_id

    edit = client.patch(
        f"/api/v1/jobs/{job_id}/result",
        json={"segments": [{"index": 0, "text": "adios mundo"}]},
    )
    assert edit.status_code == 200, edit.text

    edited = client.get("/api/v1/search", params={"q": "adios"})
    assert edited.status_code == 200
    assert edited.json()["total"] >= 1
    assert edited.json()["items"][0]["edited"] is True

    accents = client.get("/api/v1/search", params={"q": "ADIÓS"})
    assert accents.status_code == 200


def test_search_excludes_deleted_jobs(client: TestClient) -> None:
    job_id = _completed_job(client)
    assert client.delete(f"/api/v1/jobs/{job_id}").status_code == 204
    payload = client.get("/api/v1/search", params={"q": "hola"}).json()
    assert payload["total"] == 0


def test_invalid_query_is_a_400(client: TestClient) -> None:
    response = client.get("/api/v1/search", params={"q": " ".join(["word"] * 13)})
    assert response.status_code == 400
    assert response.json()["error"]["code"] == "invalid_query"


def test_search_filters_by_model(client: TestClient) -> None:
    _completed_job(client)
    assert (
        client.get("/api/v1/search", params={"q": "hola", "model": "fake-model"}).json()["total"]
        >= 1
    )
    assert client.get("/api/v1/search", params={"q": "hola", "model": "nope"}).json()["total"] == 0
