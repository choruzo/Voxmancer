from __future__ import annotations

import asyncio
import io
import time
import uuid
import wave

from fastapi.testclient import TestClient

from voxmancer.db import create_engine, create_sessionmaker, init_db
from voxmancer.models_db import ApiKey
from voxmancer.security import generate_key, hash_key
from voxmancer.settings import Settings


def wav_bytes(seconds: float = 0.5, rate: int = 16000) -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as handle:
        handle.setnchannels(1)
        handle.setsampwidth(2)
        handle.setframerate(rate)
        handle.writeframes(b"\x00\x00" * int(seconds * rate))
    return buffer.getvalue()


def wait_for_status(
    client: TestClient, job_id: str, wanted: set[str], timeout_s: float = 5.0
) -> dict:
    deadline = time.monotonic() + timeout_s
    last: dict = {}
    while time.monotonic() < deadline:
        response = client.get(f"/api/v1/jobs/{job_id}")
        assert response.status_code == 200, response.text
        last = response.json()
        if last["status"] in wanted:
            return last
        time.sleep(0.02)
    raise AssertionError(f"job {job_id} did not reach {wanted}; last={last}")


def seed_key(settings: Settings, *, scopes: str = "read,write,admin", name: str = "test") -> str:
    settings.ensure_dirs()
    full_key, prefix = generate_key()

    async def _run() -> None:
        engine = create_engine(settings)
        try:
            await init_db(engine)
            sessionmaker = create_sessionmaker(engine)
            async with sessionmaker() as session:
                session.add(
                    ApiKey(
                        id=uuid.uuid4().hex,
                        name=name,
                        prefix=prefix,
                        key_hash=hash_key(full_key),
                        scopes=scopes,
                    )
                )
                await session.commit()
        finally:
            await engine.dispose()

    asyncio.run(_run())
    return full_key
