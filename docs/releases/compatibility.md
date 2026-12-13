# Compatibility matrix — 0.1.0-alpha

**Status:** release candidate, not published. This matrix records what was
actually validated, not what might work. “Not validated” is not a claim of
incompatibility; it means there is no evidence for this release.

## 1. Hosts

| Platform | Status | Evidence / note |
|---|---|---|
| Linux x86_64, native `uv` install | **Supported** | Ubuntu 26.04.1, Python 3.11.15/3.12.16, wheel verified in isolation |
| Linux x86_64, Docker/Compose | **Supported** | Docker 29.9.2, Compose v5.6.1; Debian 13.8 runtime, UID 10001 |
| Linux arm64 | Not validated | No build or test evidence |
| macOS / Windows | Not supported in this alpha | No build, service or UI validation |
| GPU (ROCm/CUDA/oneAPI) | Not validated / not supported | M4-B blocked by hardware; no GPU path in the candidate |
| Ryzen 9 9900X / R9700 target | Not measured | The only measured host is a Ryzen 7 7730U; do not extrapolate |

Validation host: AMD Ryzen 7 7730U (8C/16T, AVX2), 11.1 GiB RAM, integrated
Radeon graphics, no discrete GPU, Ubuntu 26.04.1, kernel `7.0.0-48-generic`.

## 2. Runtime

| Component | Validated version | Requirement / note |
|---|---|---|
| Python | 3.11.15 and 3.12.16 | `>=3.11`; Docker fixes 3.12.16 |
| `uv` | 0.13.14 | Environment and lock management |
| `ffmpeg` / `ffprobe` | 8.0.1 host; 7.1.6 in image | Minimum documented 6.1; tested with 5.1.9 in an older container for decode compatibility |
| SQLite | Python runtime SQLite | Schema revision `c4d8f1a2b3e5`; single writer/instance |
| Node | 22.23.2 | Build-time only; pinned in `.nvmrc` |
| npm | 10.9.8 | Build-time only |
| Docker Engine | 29.9.2 | Compose v2 required |
| Docker Compose | v5.6.1 | `compose.yaml` |

The system Python on the validation host (3.14.4) is **not** the runtime; the
project venv and artifacts use 3.11/3.12.

## 3. Engine and models

| Component | Version / file | Status |
|---|---|---|
| CrispASR | 0.8.57 CPU binary, SHA-256 `4d29d4c2…d05f3b` | **Validated**; hash checked before execution |
| Cohere Transcribe 2.0 Nano Q4_K | `cohere-transcribe-2-nano-q4_k.gguf`, SHA-256 `8371a9b6…b3b6` | **Validated** on CPU; default |
| Cohere Transcribe 2.0 Nano Q8_0 | `cohere-transcribe-2-nano-q8_0.gguf`, SHA-256 `190d17c4…9037` | Validated in earlier CPU work; documented |
| Cohere Transcribe 2.0 Nano F16 | `cohere-transcribe-2-nano-f16.gguf`, SHA-256 `c3dca055…824c` | Documented; not revalidated for this candidate |
| Cohere Transcribe 2.0 (2B) Q4_K/Q8_0 | manifests | Measured in M4 on CPU; not revalidated for this candidate |
| Cohere Transcribe 2.0 (2B) F16 | — | Not viable on 11 GiB; not validated |
| Diarization segmentation | pyannote segmentation 3.0 ONNX, SHA-256 `220ad67c…079` | Validated on a 60 s two-speaker clip |
| Diarization embedding | 3D-Speaker ERes2Net base, SHA-256 `f1ee61be…a1498` | Validated on the same clip |
| Silero VAD v5 | `silero_vad.onnx`, SHA-256 `f6f4407b…9b31` | Optional; M5 comparison, not adopted as default |

Models and the engine are **not** in the wheel, sdist or image. Obtain them from
the sources in [`deploy/models/manifests/`](../../deploy/models/manifests/), then
verify with `tools/verify_manifests.py --root <dir> --strict`.

## 4. Optional services

| Component | Version / digest | Validation |
|---|---|---|
| Prometheus | `prom/prometheus:v3.9.1@sha256:1f0f50f0…a702` | Compose profile; metrics scrape and dashboard provisioned; image scanned (residual CVEs) |
| Grafana | `grafana/grafana:12.4.0@sha256:b0ae311a…de20` | Compose profile; explicit password required; dashboard provisioned; image scanned (residual CVEs) |
| LiteLLM | `ghcr.io/berriai/litellm:main-stable@sha256:64fa7b03…3dbb` | Configuration only; not runtime-validated; optional |
| OpenAI-compatible LLM | Any endpoint implementing chat completions | Pipeline tested with Qwen3-1.7B + llama.cpp; quality not validated (D-10) |

The three profiles are off by default, publish on loopback, and are not required
to transcribe. Their vulnerabilities are separate from the Voxmancer image; see
[`docs/m7_security.md`](../m7_security.md).

## 5. Interfaces

| Interface | Status |
|---|---|
| `POST /api/v1/jobs`, job/result/export/cancel | Validated |
| `POST /v1/audio/transcriptions` (OpenAI-compatible) | Validated for documented subset; `stream`, `prompt`, `hotwords`, `temperature>0`, `diarized_json` return 422 |
| WebSocket `/api/v1/live` | Validated; incremental segmented, not native streaming |
| Analysis `kind=diarization` | Validated with `sherpa-onnx` on a 60 s clip; experimental |
| Analysis `kind=llm` | Lifecycle validated with a local stub and Qwen3-1.7B; quality experimental |
| Backup/restore CLI | Validated on temporary and restored installations |
| Prometheus `/metrics` | Validated with a `metrics` scope key |
| SPA `/` | Validated in the image and wheel; Playwright Chromium (Chrome channel) |

## 6. Browser and UI

| Browser | Status |
|---|---|
| Chromium (Playwright, Chrome channel) | Validated: unit, accessibility and E2E |
| Firefox | Not validated |
| Safari / WebKit | Not validated |
| Mobile browsers | Not validated; Live microphone requires HTTPS |

The UI keeps the API key in memory by default; optional `sessionStorage` is
explicit. It loads no external resources.

## 7. Explicit non-support

- No validated GPU, ROCm, CUDA, Vulkan, oneAPI or Intel Arc path.
- No multi-node, HA, cluster or multi-writer SQLite.
- No native streaming ASR; Live is segmented and incremental.
- No identity recognition or biometric speaker embeddings persisted.
- No automatic model download or redistribution.
- No PyPI/GHCR publication, tag or release in this candidate.
