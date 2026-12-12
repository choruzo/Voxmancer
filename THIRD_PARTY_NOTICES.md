# Third-party notices

Voxmancer is distributed under the Apache License 2.0 (see `LICENSE`). This file
lists the **direct** dependencies and their licences at the time of packaging.
It is not a complete transitive inventory; the resolved versions and their
licences are pinned by `uv.lock` (Python) and `web/package-lock.json`
(JavaScript) and can be regenerated from those lock files.

No model weights are distributed with Voxmancer. ASR, diarization and embedding
models are external files supplied by the operator; their licence, revision and
SHA-256 belong to the model manifest (see `docs/m7_plan.md`, section 7).

## Python runtime

| Package | Licence |
|---|---|
| fastapi | MIT |
| uvicorn | BSD-3-Clause |
| sqlalchemy | MIT |
| alembic | MIT |
| aiosqlite | MIT |
| pydantic-settings | MIT |
| python-multipart | Apache-2.0 |
| argon2-cffi | MIT |
| prometheus-client | Apache-2.0 AND BSD-2-Clause |
| httpx | BSD-3-Clause |

## Python optional extras

| Extra | Package | Licence |
|---|---|---|
| `silero` | onnxruntime | MIT |
| `silero` / `diarization` | numpy | BSD-3-Clause AND 0BSD AND MIT AND Zlib AND CC0-1.0 |
| `diarization` | sherpa-onnx | Apache-2.0 |

## Python development

| Package | Licence |
|---|---|
| pytest | MIT |
| pytest-asyncio | Apache-2.0 |

## Frontend (direct)

| Package | Licence |
|---|---|
| react | MIT |
| react-dom | MIT |
| react-router-dom | MIT |
| openapi-fetch | MIT |
| @playwright/test | Apache-2.0 |
| @axe-core/playwright | MPL-2.0 |
| @testing-library/jest-dom | MIT |
| @testing-library/react | MIT |
| @testing-library/user-event | MIT |
| @types/node | MIT |
| @types/react | MIT |
| @types/react-dom | MIT |
| @vitejs/plugin-react | MIT |
| jsdom | MIT |
| openapi-typescript | MIT |
| typescript | Apache-2.0 |
| vite | MIT |
| vitest | MIT |

## System tools

`ffmpeg`/`ffprobe` and the CrispASR binary are system/external tools. Voxmancer
does not redistribute them; the operator is responsible for their licence and
installation. Review the ffmpeg build's codec licences before redistribution.
