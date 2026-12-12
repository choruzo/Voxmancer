#!/usr/bin/env python3
"""Start a disposable Voxmancer backend for Playwright.

Seeds one admin key, serves the built SPA from ``web/dist`` and uses the
deterministic fake engine. Never touches the user's data directory.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import sys
import uuid
from pathlib import Path

WEB = Path(__file__).resolve().parents[1]
ROOT = WEB.parent
sys.path.insert(0, str(ROOT / "src"))

from voxmancer.api.app import create_app  # noqa: E402
from voxmancer.db import create_engine, create_sessionmaker, init_db  # noqa: E402
from voxmancer.models_db import ApiKey  # noqa: E402
from voxmancer.security import generate_key, hash_key  # noqa: E402
from voxmancer.settings import Settings  # noqa: E402

DATA = Path(os.environ.get("VOXMANCER_E2E_DATA_DIR", "/tmp/opencode/voxmancer-e2e"))
KEY_FILE = WEB / "e2e" / ".api-key"
PORT = int(os.environ.get("VOXMANCER_E2E_PORT", "8099"))


def seed(settings: Settings) -> str:
    settings.ensure_dirs()
    full_key, prefix = generate_key()

    async def run() -> None:
        engine = create_engine(settings)
        try:
            await init_db(engine)
            async with create_sessionmaker(engine)() as session:
                session.add(
                    ApiKey(
                        id=uuid.uuid4().hex,
                        name="e2e",
                        prefix=prefix,
                        key_hash=hash_key(full_key),
                        scopes="read,write,admin",
                    )
                )
                await session.commit()
        finally:
            await engine.dispose()

    asyncio.run(run())
    KEY_FILE.parent.mkdir(parents=True, exist_ok=True)
    KEY_FILE.write_text(full_key, encoding="utf-8")
    KEY_FILE.chmod(0o600)
    return full_key


def main() -> int:
    if os.environ.get("VOXMANCER_E2E_RESET", "1") == "1":
        shutil.rmtree(DATA, ignore_errors=True)
    engine = os.environ.get("VOXMANCER_E2E_ENGINE", "fake")
    settings = Settings(
        data_dir=DATA,
        engine=engine,
        allow_fake_engine=True,
        test_mode=True,
        host="127.0.0.1",
        port=PORT,
        auth_required=True,
        fake_delay_s=2.0,
        diarization_backend="fake",
        crispasr_bin=os.environ.get("VOXMANCER_CRISPASR_BIN") or None,
        crispasr_model=os.environ.get("VOXMANCER_CRISPASR_MODEL") or None,
        max_upload_bytes=20 * 1024 * 1024,
        web_dir=WEB / "dist",
    )
    seed(settings)
    print(f"Voxmancer E2E backend on http://127.0.0.1:{PORT} (data {DATA})", flush=True)

    import uvicorn

    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        log_level="warning",
        ws_max_size=settings.live_ws_max_message_bytes,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
