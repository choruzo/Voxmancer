from __future__ import annotations

import pytest
from pydantic import ValidationError

from voxmancer.settings import Settings, is_loopback


def test_defaults_are_loopback_and_limits() -> None:
    settings = Settings()
    assert settings.host == "127.0.0.1"
    assert settings.max_upload_bytes == 1_000_000_000
    assert settings.max_duration_s == 4 * 3600
    assert settings.auth_is_required is False


def test_network_without_auth_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(host="0.0.0.0", auth_required=False)


def test_network_requires_auth_by_default() -> None:
    settings = Settings(host="0.0.0.0")
    assert settings.auth_is_required is True


def test_loopback_detection() -> None:
    assert is_loopback("127.0.0.1")
    assert is_loopback("::1")
    assert is_loopback("localhost")
    assert not is_loopback("192.168.1.10")


def test_data_paths(tmp_path) -> None:
    settings = Settings(data_dir=tmp_path / "data")
    settings.ensure_dirs()
    assert settings.audio_dir.is_dir()
    assert settings.work_dir.is_dir()
    assert settings.artifact_dir.is_dir()
    assert settings.tmp_dir.is_dir()


def test_fake_engine_must_be_explicit() -> None:
    from voxmancer.engines.registry import build_registry

    with pytest.raises(ValueError):
        build_registry(Settings(engine="fake"))


def test_retention_must_not_be_negative() -> None:
    with pytest.raises(ValidationError):
        Settings(retention_audio_s=-1)


def test_zero_ttl_is_allowed_and_means_immediate() -> None:
    settings = Settings(retention_audio_s=0, retention_transcript_s=0)
    assert settings.retention_audio_s == 0
