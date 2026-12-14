"""ADR 0028. The installation's idle timeout is admin-only and survives restart."""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from tests.helpers import seed_key
from voxmancer.api.app import create_app
from voxmancer.settings import Settings

ROUTE = "/api/v1/settings/resident"


def _settings(root: Path) -> Settings:
    return Settings(
        data_dir=root,
        test_mode=True,
        engine="crispasr-server",
        crispasr_bin=root / "absent",
        crispasr_model=root / "absent.gguf",
        crispasr_idle_timeout_s=67,
    )


def test_change_persist_and_restore_default(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    app = create_app(settings)
    with TestClient(app) as client:
        state = client.get("/api/v1/system").json()["resident"]
        assert state == {
            "idle_timeout_s": 67,
            "default_idle_timeout_s": 67,
            "overridden": False,
            "loaded_workers": 0,
            "max_workers": 1,
            "editable": True,
        }
        for payload in ({"idle_timeout_s": x} for x in [0, -1, 86401, 1.1, True, "4"]):
            assert client.put(ROUTE, json=payload).status_code == 422
        assert client.put(ROUTE, json={}).status_code == 422
        assert client.put(ROUTE, json={"idle_timeout_s": 3, "host": "another"}).status_code == 422
        assert client.put(ROUTE, json={"idle_timeout_s": 86400}).json()["overridden"]
        assert app.state.registry.resident.idle_timeout.seconds == 86400
        assert (tmp_path / "preferences/resident.json").stat().st_mode & 0o777 == 0o600
    settings.crispasr_idle_timeout_s = 10
    with TestClient(create_app(settings)) as client:
        state = client.get("/api/v1/system").json()["resident"]
        assert state["idle_timeout_s"] == 86400 and state["default_idle_timeout_s"] == 10
        result = client.put(ROUTE, json={"idle_timeout_s": None}).json()
        assert result["idle_timeout_s"] == 10 and not result["overridden"]
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/system").json()["resident"]["idle_timeout_s"] == 10


def test_permissions_and_failed_write(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = _settings(tmp_path)
    settings.auth_required = True
    read = {"Authorization": "Bearer " + seed_key(settings, scopes="read,write", name="reader")}
    admin = {"Authorization": "Bearer " + seed_key(settings, scopes="admin", name="admin")}
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/system", headers=read).json()["resident"]["editable"] is False
        payload = {"idle_timeout_s": 20}
        assert client.put(ROUTE, json=payload).status_code == 401
        assert client.put(ROUTE, json=payload, headers=read).status_code == 403
        assert client.put(ROUTE, json=payload, headers=admin).status_code == 200

        def fail(*args: object) -> None:
            raise OSError("private detail")

        with monkeypatch.context() as patch:
            patch.setattr(Path, "replace", fail)
            response = client.put(ROUTE, json={"idle_timeout_s": 10}, headers=admin)
        assert (
            response.status_code == 503
            and response.json()["error"]["code"] == "settings_write_failed"
        )
        assert "private detail" not in response.text
        assert (
            client.get("/api/v1/system", headers=admin).json()["resident"]["idle_timeout_s"] == 20
        )
        assert list((tmp_path / "preferences").iterdir()) == [
            tmp_path / "preferences/resident.json"
        ]


def test_other_engines_reject_settings(tmp_path: Path) -> None:
    settings = Settings(data_dir=tmp_path, engine="fake", allow_fake_engine=True, test_mode=True)
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/system").json()["resident"] is None
        response = client.put(ROUTE, json={"idle_timeout_s": 30})
        assert (
            response.status_code == 409
            and response.json()["error"]["code"] == "resident_unavailable"
        )


def test_idle_environment_bounds(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("VOXMANCER_CRISPASR_IDLE_TIMEOUT_S", "1")
    assert Settings().crispasr_idle_timeout_s == 1
    for value in ("0", "-1", "86401", "NaN"):
        monkeypatch.setenv("VOXMANCER_CRISPASR_IDLE_TIMEOUT_S", value)
        with pytest.raises(ValidationError):
            Settings()
