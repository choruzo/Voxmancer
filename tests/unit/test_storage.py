from __future__ import annotations

import asyncio
import io
from pathlib import Path

import pytest
from starlette.datastructures import UploadFile

from voxmancer.settings import Settings
from voxmancer.storage import PayloadTooLarge, store_upload


def test_upload_without_content_length_is_limited_and_cleaned(tmp_path: Path) -> None:
    settings = Settings(
        data_dir=tmp_path / "data",
        max_upload_bytes=10,
        test_mode=True,
        engine="fake",
        allow_fake_engine=True,
    )
    upload = UploadFile(filename="x.wav", file=io.BytesIO(b"x" * 100))

    async def run() -> None:
        with pytest.raises(PayloadTooLarge):
            await store_upload(upload, asset_id="a1", settings=settings, content_length=None)

    asyncio.run(run())
    assert not list(settings.tmp_dir.glob("*"))
    assert not list(settings.audio_dir.glob("*"))
