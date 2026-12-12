from __future__ import annotations

from fastapi.testclient import TestClient


def test_builtin_templates_are_listed(client: TestClient) -> None:
    response = client.get("/api/v1/export-templates")
    assert response.status_code == 200, response.text
    names = {item["name"] for item in response.json()}
    assert {"default", "meeting_minutes", "interview", "diarized_report"} <= names


def test_custom_template_crud_and_validation(client: TestClient) -> None:
    definition = {
        "name": "mi_plantilla",
        "description": "Prueba",
        "format": "txt",
        "title": "Acta corta",
        "sections": ["metadata", "transcript"],
        "include_timestamps": False,
        "speaker_labels": False,
    }
    created = client.post("/api/v1/export-templates", json={"definition": definition})
    assert created.status_code == 201, created.text
    payload = created.json()
    assert payload["name"] == "mi_plantilla"
    assert payload["builtin"] is False

    duplicated = client.post("/api/v1/export-templates", json={"definition": definition})
    assert duplicated.status_code == 409

    invalid = client.post(
        "/api/v1/export-templates",
        json={"definition": {"name": "bad", "sections": ["not-a-section"]}},
    )
    assert invalid.status_code == 422
    assert invalid.json()["error"]["code"] == "template_invalid"

    builtin_name = client.post(
        "/api/v1/export-templates",
        json={"definition": {**definition, "name": "meeting_minutes"}},
    )
    assert builtin_name.status_code == 422

    deleted = client.delete(f"/api/v1/export-templates/{payload['id']}")
    assert deleted.status_code == 204
    names = {item["name"] for item in client.get("/api/v1/export-templates").json()}
    assert "mi_plantilla" not in names


def test_builtin_templates_cannot_be_deleted(client: TestClient) -> None:
    response = client.delete("/api/v1/export-templates/builtin:default")
    assert response.status_code == 422
