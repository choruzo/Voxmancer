from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from tests.helpers import wav_bytes
from voxmancer.api.app import create_app
from voxmancer.settings import Settings

BOUNDARY = "----voxmancerbodytest"


def _multipart_chunks(chunks: int, size: int = 512):
    yield f"--{BOUNDARY}\r\n".encode()
    yield (
        b'Content-Disposition: form-data; name="file"; filename="big.wav"\r\n'
        b"Content-Type: audio/wav\r\n\r\n"
    )
    for _ in range(chunks):
        yield b"x" * size
    yield f"\r\n--{BOUNDARY}--\r\n".encode()


def test_declared_length_over_body_budget_is_rejected_early(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        max_upload_bytes=1024,
        max_multipart_overhead_bytes=512,
    )
    with TestClient(create_app(settings)) as client:
        response = client.post(
            "/api/v1/jobs",
            files={"file": ("big.wav", b"x" * 4096, "audio/wav")},
        )
        assert response.status_code == 413, response.text
        assert response.json()["error"]["code"] == "payload_too_large"

    assert not list(settings.tmp_dir.glob("*"))
    assert not list(settings.audio_dir.glob("*"))


def test_chunked_body_without_content_length_is_cut_off(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        max_upload_bytes=1024,
        max_multipart_overhead_bytes=512,
    )
    with TestClient(create_app(settings)) as client:
        response = client.post(
            "/api/v1/jobs",
            content=_multipart_chunks(20),
            headers={"content-type": f"multipart/form-data; boundary={BOUNDARY}"},
        )
        assert response.status_code == 413, response.text
        assert response.json()["error"]["code"] == "payload_too_large"

    assert not list(settings.tmp_dir.glob("*"))
    assert not list(settings.audio_dir.glob("*"))


def test_multipart_overhead_does_not_count_against_the_file_limit(tmp_path: Path) -> None:
    wav = wav_bytes()
    settings = Settings(
        data_dir=tmp_path / "data",
        engine="fake",
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        max_upload_bytes=len(wav),
        max_multipart_overhead_bytes=16 * 1024,
    )
    with TestClient(create_app(settings)) as client:
        # httpx declares a Content-Length larger than the file: the frame
        # headers must fit in the overhead allowance, not the file budget.
        response = client.post(
            "/api/v1/jobs",
            files={"file": ("clip.wav", wav, "audio/wav")},
        )
        assert response.status_code == 202, response.text
