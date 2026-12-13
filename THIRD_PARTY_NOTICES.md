# Third-party notices

Voxmancer is distributed under the Apache License 2.0 (see `LICENSE`). This file
lists the **direct** dependencies and their licences at the time of packaging.
The resolved versions and their licences are pinned by `uv.lock` (Python) and
`web/package-lock.json` (JavaScript) and can be regenerated from those lock files.
The CycloneDX snapshots in `deploy/sbom/` contain the full transitive inventory
and per-component licences for the Python, JavaScript and image scopes.

Notable transitive runtime licences: Mako, PyYAML, SQLAlchemy, Alembic, FastAPI,
pydantic, aiosqlite, argon2-cffi, uvicorn and watchfiles (MIT); httpx,
httpcore, starlette, idna, click, MarkupSafe, websockets and python-dotenv
(BSD-3-Clause); python-multipart and opentelemetry-api (Apache-2.0); certifi
(MPL-2.0); cffi (MIT-0); typing_extensions (PSF-2.0); greenlet
(MIT AND PSF-2.0). MPL-2.0 applies at file level to certifi and does not change
the licence of Voxmancer's source.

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

CrispASR remains operator-supplied. Native installations use system FFmpeg.
The Docker runtime includes FFmpeg and ffprobe 7.1.6 built from
[unmodified source](https://ffmpeg.org/releases/ffmpeg-7.1.6.tar.xz)
under LGPL-2.1-or-later, with shared libraries. See `deploy/docker/Dockerfile`
for the source checksum and build commands. The license and configuration
are in `/usr/local/share/doc/ffmpeg/` in the image. Provide corresponding
source with any redistribution and review applicable codec licensing.
