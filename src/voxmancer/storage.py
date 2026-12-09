"""Streaming upload storage with hard limits and cleanup."""

from __future__ import annotations

import asyncio
import hashlib
import re
from dataclasses import dataclass
from pathlib import Path

from fastapi import UploadFile

from voxmancer.audio.extract import enforce_limits
from voxmancer.audio.probe import probe
from voxmancer.models import InvalidAudioError, VoxmancerError
from voxmancer.settings import Settings

_CHUNK = 1024 * 1024
_SAFE_NAME = re.compile(r"[^A-Za-z0-9._ -]+")


class PayloadTooLarge(VoxmancerError):
    code = "payload_too_large"


@dataclass(frozen=True)
class StoredUpload:
    path: Path
    sha256: str
    size_bytes: int
    display_name: str | None
    mime: str | None
    duration_s: float
    sample_rate: int
    channels: int


def _safe_display_name(name: str | None) -> str | None:
    if not name:
        return None
    base = Path(name).name
    cleaned = _SAFE_NAME.sub("_", base).strip(" ._")
    return cleaned[:255] or None


async def store_upload(
    upload: UploadFile,
    *,
    asset_id: str,
    settings: Settings,
    content_length: int | None,
) -> StoredUpload:
    """Stream an upload to disk, enforce limits and probe the result.

    The final file is ``data/audio/<asset_id>.bin``. On any error the temporary
    and final files are removed before the exception propagates.
    """
    if content_length is not None and content_length > settings.max_upload_bytes:
        raise PayloadTooLarge(f"Content-Length exceeds the {settings.max_upload_bytes} byte limit")

    settings.ensure_dirs()
    tmp_path = settings.tmp_dir / f"{asset_id}.part"
    final_path = settings.audio_dir / f"{asset_id}.bin"
    digest = hashlib.sha256()
    size = 0
    try:
        with tmp_path.open("wb") as sink:
            while chunk := await upload.read(_CHUNK):
                size += len(chunk)
                if size > settings.max_upload_bytes:
                    raise PayloadTooLarge(
                        f"upload exceeds the {settings.max_upload_bytes} byte limit"
                    )
                digest.update(chunk)
                sink.write(chunk)
        if size == 0:
            raise InvalidAudioError("empty upload")

        info = await asyncio.to_thread(probe, tmp_path)
        enforce_limits(
            tmp_path,
            info,
            max_bytes=settings.max_upload_bytes,
            max_duration_s=settings.max_duration_s,
        )
        tmp_path.replace(final_path)
    except BaseException:
        tmp_path.unlink(missing_ok=True)
        final_path.unlink(missing_ok=True)
        raise

    return StoredUpload(
        path=final_path,
        sha256=digest.hexdigest(),
        size_bytes=size,
        display_name=_safe_display_name(upload.filename),
        mime=upload.content_type,
        duration_s=info.duration_s,
        sample_rate=info.sample_rate,
        channels=info.channels,
    )
