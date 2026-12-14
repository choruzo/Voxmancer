# Voxmancer

**Summon words from sound.**

Self-hosted, privacy-first speech-to-text engine. Voxmancer runs open-weight ASR
models entirely on your own hardware: no cloud API, no telemetry, no audio leaving
the machine.

> **Security update [0.1.0-alpha.1](docs/releases/0.1.0-alpha.1.md)**
> Docker users should rebuild and recreate the service from this version.
> No PyPI or GHCR upload.
> The CLI and the HTTP API run Cohere Transcribe 2.0 Nano (GGUF Q8_0/Q4_K)
> through CrispASR on CPU, with word-level timestamps, a persistent scheduler,
> API keys, retention and exports. The React web interface (M3) is closed; M4-A
> added the benchmark matrix, corrected per-run memory measurement, the
> technical Spanish corpus and the residual dashboard fixes. M5 adds
> incremental segmented live transcription over WebSocket (not native
> streaming). M6 adds optional local diarization, an optional LLM analysis
> pipeline, batches with priority, explicit live-session persistence, FTS5
> history search and declarative export templates; M6.7/M6.8 add bounded
> admission, atomic artifacts, retention guarantees, transport privacy,
> effective subprocess cancellation and real-engine validation. M7 adds
> packaging, Docker/Compose, native install, security/SBOM, backup/restore, CI
> and an eight-hour soak. **Diarization and generated minutes are experimental
> and not fully validated** (D-09/D-10); M4-B (GPU) is blocked by hardware. See
> [`docs/m1_closure.md`](docs/m1_closure.md),
> [`docs/m2_review.md`](docs/m2_review.md),
> [`docs/m3_review.md`](docs/m3_review.md),
> [`docs/m4_review.md`](docs/m4_review.md),
> [`docs/m5_review.md`](docs/m5_review.md),
> [`docs/m6_closure.md`](docs/m6_closure.md),
> [`docs/m6_plan.md`](docs/m6_plan.md),
> [`docs/m6_review.md`](docs/m6_review.md),
> [`docs/m7_plan.md`](docs/m7_plan.md) and
> [`docs/project_status.md`](docs/project_status.md).

## Quickstart

For a fresh installation you need an x64 CPU with AVX2, an internet
connection and a running local Docker engine with Compose 2.24 or newer.
On Windows, start Docker Desktop in Linux container mode.

### Linux

Open the temporary setup wizard without cloning the repository. This runs
[install.sh](install.sh) as your user. Review the script before running it.

```sh
curl -fsSL https://raw.githubusercontent.com/choruzo/Voxmancer/main/install.sh | sh
```

For a terminal-only installation with progress updates, use `--cli`.
This starts the downloads immediately.

```sh
curl -fsSL https://raw.githubusercontent.com/choruzo/Voxmancer/main/install.sh | sh -s -- --cli --port 8080 --threads 4 --model q4_k
```

From a checkout or an extracted Linux package, run `./install.sh` for the
wizard or `./install.sh --cli` for the terminal.

### Windows

[Download the source ZIP](https://github.com/choruzo/Voxmancer/archive/refs/heads/main.zip),
extract it and double-click `install.cmd` inside `Voxmancer-main`. Keep the
console open while you use the wizard. For terminal-only setup, open
PowerShell in the same folder and run the following command.

```powershell
.\install.cmd --cli --port 8080 --threads 4 --model q4_k
```

Full installation with Docker Desktop on Windows still needs validation.

### First sign-in

The [wizard](docs/screenshots/installer/config.png) asks you to confirm the
model and engine downloads. Both modes verify the files, build the image
and start Voxmancer. **Save the admin key when it appears.** It is shown
once. Open <http://127.0.0.1:8080/> or the port you chose and enter the key.
You can then close the wizard. Voxmancer keeps running in Docker.

See the [installation guide](docs/installers.md) for the standalone Linux
script, packaged installers, `--no-browser`, data locations and recovery.

### Manual installation

The complete, self-contained guide is [`docs/quickstart.md`](docs/quickstart.md).
It covers Docker and native installs, CrispASR/model verification, configuration,
migrations, keys, first transcription, Live, diarization, LiteLLM, minutes, the
OpenAI-compatible API, Prometheus/Grafana, backup/restore, upgrades and
troubleshooting.

**Docker Compose**

```bash
cp deploy/docker/voxmancer.env.example deploy/docker/voxmancer.env
# Put CrispASR and the GGUF under the paths in .env; the image never contains them.
docker compose build voxmancer
docker compose run --rm voxmancer db upgrade
docker compose run --rm voxmancer keys create --name admin --scopes read,write,admin
docker compose up -d voxmancer
# UI and API: http://127.0.0.1:8080
```

**Native wheel (reproducible install):**

```bash
uv venv --python 3.12 ~/.local/share/voxmancer/venv-0.1.0a1
uv pip install --python ~/.local/share/voxmancer/venv-0.1.0a1/bin/python \
  --require-hashes -r deploy/requirements/release.lock
uv pip install --python ~/.local/share/voxmancer/venv-0.1.0a1/bin/python \
  --no-deps dist/voxmancer-0.1.0a1-py3-none-any.whl
~/.local/share/voxmancer/venv-0.1.0a1/bin/voxmancer --version
```

The engine and weights are **not** bundled. Obtain CrispASR 0.8.57 and the
Nano Q4_K GGUF, verify their SHA-256 against
[`deploy/models/manifests/`](deploy/models/manifests/), then configure
`VOXMANCER_CRISPASR_BIN`, `VOXMANCER_CRISPASR_MODEL` and the matching
`*_SHA256` variables. Voxmancer refuses to run a binary whose hash does not
match. See [`docs/quickstart.md`](docs/quickstart.md) §2–§3.

**First transcription:**

```bash
voxmancer transcribe --audio ./sample.wav --language es --format json
```

**Screenshots (real UI, not mockups):**

| Dashboard | New transcription |
|---|---|
| ![Dashboard](docs/screenshots/01-dashboard.png) | ![New transcription](docs/screenshots/02-new-transcription.png) |
| **Transcript** | **Jobs** |
| ![Transcript](docs/screenshots/03-transcript.png) | ![Jobs](docs/screenshots/04-jobs.png) |

![Settings](docs/screenshots/05-settings.png)

The UI keeps the API key in memory by default (optional `sessionStorage` for the
tab) and loads no external resources. The screenshots are from the M3 UI and
show the same SPA shipped in the M7 wheel and image.

## What it is meant to be

- Local transcription of audio and video files, including long recordings.
- A permanent, low-resource CPU service for continuous transcription, plus a GPU
  path for high-quality or high-throughput jobs.
- A stable REST API, including an OpenAI-compatible
  `POST /v1/audio/transcriptions` surface.
- Word-level timestamps where the model supports them, and honest labelling when it
  does not.
- Live transcription in the browser with VAD, final segments by default and optional
  partial results, explicitly labelled as incremental segmented transcription (the
  model has no native streaming).
- Optional local speaker clustering (diarization) as a post-process, with cluster
  labels rather than identities.
- Optional summaries and minutes through an OpenAI-compatible LLM endpoint that is
  disabled by default and only leaves the host with an explicit opt-in.
- Batch jobs with priority, opt-in persistence of live sessions, full-text history
  search and declarative export templates.
- A web UI that is independent from the inference backend.
- Metrics and benchmarks that make performance claims reproducible.

Initial models: **Cohere Transcribe 2.0** (2B) and **Cohere Transcribe 2.0 Nano**
(450M), both Apache-2.0, 14 languages including Spanish.

## Principles

1. Local by default. No external service is required to transcribe.
2. Measure, do not assume. Every performance claim needs an experiment; vendor
   numbers are cited as vendor numbers and never presented as ours.
3. Modular monolith first. Components are separated in code, not deployed as
   microservices until there is a technical reason.
4. Evidence over features. Capabilities are labelled confirmed, experimental,
   pending validation, or unsupported.
5. Boring dependencies. Every dependency must justify its operational cost.

## What works today (M1)

The M1 proof of concept is a CPU-only CLI:

```bash
python3.11 -m venv .venv
.venv/bin/pip install -e ".[dev]"

voxmancer transcribe \
  --binary /path/to/crispasr \
  --model /path/to/cohere-transcribe-2-nano-q8_0.gguf \
  --audio speech.wav --language es --format json
```

It returns a normalized result with segments, 10 ms word timestamps and engine
metadata. `--format` accepts `json`, `txt`, `srt`, `vtt` and `md`. The engine runs
out of process; the application never imports torch or ggml.

Optional derived features are opt-in. Local diarization needs
`pip install -e ".[diarization]"` plus local segmentation/embedding model paths;
LLM analysis is off by default. Configure a provider in **Ajustes → Proveedores de IA**
or set `VOXMANCER_LLM_BASE_URL` and `VOXMANCER_LLM_MODEL`. The [M8 guide](docs/m8.md)
covers provider setup, consent, study notes and chat with citations. See
[ADR 0030](docs/adr/0030-ai-providers.md) for transport and credential handling.

### HTTP API (M2, local)

```bash
# One-time schema migration (Alembic is the source of truth).
# Works from a source checkout and from an installed wheel, which bundles the
# Alembic config and migration scripts.
voxmancer db upgrade

# Fake engine, no model needed (explicit opt-in only)
VOXMANCER_ALLOW_FAKE_ENGINE=true VOXMANCER_ENGINE=fake voxmancer serve

# Real CPU engine
VOXMANCER_ENGINE=crispasr-cli \
VOXMANCER_CRISPASR_BIN=/path/to/crispasr \
VOXMANCER_CRISPASR_MODEL=/path/to/cohere-transcribe-2-nano-q8_0.gguf \
voxmancer serve
```

Then:

```bash
curl -F "file=@speech.wav" -F "language=es" \
  http://127.0.0.1:8080/v1/audio/transcriptions -F "model=cohere-transcribe-2.0-nano"

curl -F "file=@speech.wav" -F "language=es" \
  http://127.0.0.1:8080/api/v1/jobs
```

### Web interface (M3, local)

The React app lives in `web/`. It uses the OpenAPI contract, keeps the API key in
memory by default (optional `sessionStorage` via “Remember in this tab”) and
loads no external resources.

```bash
cd web
npm ci
npm run dev        # http://127.0.0.1:5173 with a proxy to 127.0.0.1:8080
```

For a single-process, same-origin deployment:

```bash
cd web && npm run build
cd ..
VOXMANCER_WEB_DIR="$PWD/web/dist" .venv/bin/python -m voxmancer serve
```

Details: [`web/README.md`](web/README.md).

Loopback needs no key by default. For a network bind, configure auth and create a key:

```bash
VOXMANCER_HOST=0.0.0.0 VOXMANCER_AUTH_REQUIRED=true voxmancer keys create \
  --name admin --scopes read,write,admin
```

First measured result on the current CPU host (not the target hardware): 11.5–13.0×
real time, ~1.0 GB RSS, aggregate WER 4.62 % on five FLEURS Spanish clips, with text
and timestamps identical to the Transformers reference on the three clips compared.
Details and limitations: [`docs/benchmarks/m1.md`](docs/benchmarks/m1.md).


## Reference hardware

**Target host (future):** Ubuntu Linux, AMD Ryzen 9 9900X, 32 GB DDR5, AMD Radeon
AI PRO R9700 (32 GB) and Intel Arc Pro B50 (16 GB). The GPUs are not dedicated to
Voxmancer and the design must coexist with other inference services. The R9700 is
planned hardware and is not available yet.

**Current development host:** AMD Ryzen 7 7730U (8C/16T, AVX2), 11 GiB RAM, integrated
Radeon graphics, no discrete GPU and no ROCm. M1 runs on CPU here; performance figures
from this machine are labelled as such and are not representative of the target host.


## Documentation

The M0 deliverable set lives in `docs/`. Documents are currently written in Spanish;
see [Q-01](docs/open_questions.md).

| Document | Contents |
| --- | --- |
| [docs/requirements.md](docs/requirements.md) | Functional and non-functional requirements with acceptance criteria |
| [docs/architecture.md](docs/architecture.md) | Recommended architecture, components, data flow, rejected alternatives |
| [docs/roadmap.md](docs/roadmap.md) | M0–M7 with exit criteria and the detailed M1 plan |
| [docs/research/models.md](docs/research/models.md) | Cohere Transcribe 2.0 / Nano: architecture, formats, limits, licences |
| [docs/research/inference_backends.md](docs/research/inference_backends.md) | transformers, vLLM, CrispASR, Rust port, fast-gpu-asr, others |
| [docs/research/hardware_compatibility.md](docs/research/hardware_compatibility.md) | CPU, ROCm, Vulkan, SYCL/XPU compatibility matrix |
| [docs/benchmark_protocol.md](docs/benchmark_protocol.md) | Reproducible benchmark and WER/CER protocol |
| [docs/open_questions.md](docs/open_questions.md) | Decisions pending approval |
| [docs/risks.md](docs/risks.md) | Risk register |
| [docs/project_status.md](docs/project_status.md) | Current milestone, evidence, gates |
| [docs/m1_closure.md](docs/m1_closure.md) | M1 audit, acceptance criteria status and evidence |
| [docs/m2_plan.md](docs/m2_plan.md) | M2 subtasks and acceptance criteria |
| [docs/m2_review.md](docs/m2_review.md) | M2.13 hardening findings and evidence |
| [docs/m3_plan.md](docs/m3_plan.md) | M3 web subtasks and acceptance criteria |
| [docs/m3_validation.md](docs/m3_validation.md) | M3 evidence: unit, E2E, accessibility and real-engine validation |
| [docs/m3_review.md](docs/m3_review.md) | M3 closure and residual findings (M3-R01..R07) |
| [docs/m4_plan.md](docs/m4_plan.md) | M4 experimental design, experiments and acceptance criteria |
| [docs/observability.md](docs/observability.md) | Prometheus metric families, availability semantics and PromQL |
| [docs/m4_review.md](docs/m4_review.md) | M4-A experiment matrix, findings M4-R01..R16 and closure evidence |
| [docs/m4_final_report.md](docs/m4_final_report.md) | Final M4-A revision report: resolved points, human decisions and limitations |
| [docs/m4_closure.md](docs/m4_closure.md) | M4-A owner approval, accepted limitations and open exceptions |
| [docs/profiles.md](docs/profiles.md) | Candidate CPU profiles (Eco, Balanced, Quality Lite, Quality, Benchmark) |
| [docs/host_target_r9700.md](docs/host_target_r9700.md) | Reproducible CPU-first procedure for the 9900X/R9700 target host |
| [docs/m5_plan.md](docs/m5_plan.md) | M5 live design, versioned WebSocket protocol, limits and acceptance criteria |
| [docs/benchmarks/m5.md](docs/benchmarks/m5.md) | M5 validation: VAD comparison, replay and latency results |
| [docs/m6_closure.md](docs/m6_closure.md) | M6 closure: acceptance matrix, evidence, accepted limits and integration record |
| [docs/m6_plan.md](docs/m6_plan.md) | M6 design: diarization, LLM analysis, batches, search and templates |
| [docs/m6_review.md](docs/m6_review.md) | M6.7 hardening findings, real-engine evidence and acceptance matrix |
| [docs/m7_plan.md](docs/m7_plan.md) | M7 distribution, packaging, deployment and release criteria |
| [docs/m7_packaging.md](docs/m7_packaging.md) | M7.1 reproducible wheel/sdist, bundled SPA and migrations, clean-install verification |
| [docs/m7_docker.md](docs/m7_docker.md) | M7.2 CPU-first image, Compose stack and Docker validation |
| [docs/installers.md](docs/installers.md) | Docker setup wizard and CLI for Linux and Windows |
| [docs/m7_install.md](docs/m7_install.md) | M7.3 native install, systemd templates, reverse proxy and validation |
| [docs/m7_security.md](docs/m7_security.md) | M7.4 dependency/licence audit, SBOM, model provenance and residual risk |
| [docs/m7_recovery.md](docs/m7_recovery.md) | M7.5 backup, restore, upgrade/rollback and process recovery |
| [docs/quickstart.md](docs/quickstart.md) | End-to-end user quickstart: Docker/native install, engine/model verification, UI, Live, diarization, LiteLLM, API, observability, backup, upgrade and troubleshooting |
| [docs/benchmarks/m7_soak.md](docs/benchmarks/m7_soak.md) | M7.7 eight-hour soak report, verdict, deviations and limits |
| [docs/benchmarks/m7_soak_evidence.md](docs/benchmarks/m7_soak_evidence.md) | Criterion-to-evidence traceability for the soak, including the 300 s/900 s preflight deviation |
| [docs/m7_review.md](docs/m7_review.md) | M7.9 release-candidate review, compatibility matrix, validation and residual risks |
| [docs/releases/0.1.0-alpha.md](docs/releases/0.1.0-alpha.md) | `0.1.0-alpha` release notes and known limitations |
| [docs/releases/artifacts.md](docs/releases/artifacts.md) | Candidate artifact inventory, source commit, SHA-256 checksums and SBOM locations |
| [docs/releases/compatibility.md](docs/releases/compatibility.md) | Validated host, runtime, engine/model and optional-service matrix |
| [CHANGELOG.md](CHANGELOG.md) | Release changelog |
| [docs/benchmarks/m6.md](docs/benchmarks/m6.md) | M6 evaluation harnesses, real DER/LLM results and limits |
| [docs/adr/0020-diarization.md](docs/adr/0020-diarization.md) | Diarization as optional local post-process, labels not identities |
| [docs/adr/0026-m6-7-hardening.md](docs/adr/0026-m6-7-hardening.md) | M6.7 admission, retention, transport and grounding policies |
| [docs/benchmarks/m4.md](docs/benchmarks/m4.md) | M4 benchmark report (M4-A results) |
| [docs/benchmarks/m4/natural_tech_README.md](docs/benchmarks/m4/natural_tech_README.md) | 60-clip CC0 natural technical corpus, pending human validation |
| [docs/benchmarks/m4/tech_conversation_README.md](docs/benchmarks/m4/tech_conversation_README.md) | 30-clip real technical conversation set (CC BY-SA), ASR-draft references pending validation |
| [docs/benchmarks/m4/dataset_README.md](docs/benchmarks/m4/dataset_README.md) | Reproducible 40-clip FLEURS es_419 evaluation subset |
| [docs/benchmarks/m4/synthetic_tech_README.md](docs/benchmarks/m4/synthetic_tech_README.md) | Labelled synthetic Spanish technical complement (not Q-14 natural data) |
| [docs/openapi.json](docs/openapi.json) | Versioned OpenAPI 3.1 document |
| [docs/experimental_debt.md](docs/experimental_debt.md) | Deferred experiments with exit criteria |
| [docs/licenses.md](docs/licenses.md) | Dependency, model and dataset licence inventory |
| [docs/benchmarks/m1.md](docs/benchmarks/m1.md) | First CPU benchmark results and limitations |
| [docs/adr/0001-project-scope.md](docs/adr/0001-project-scope.md) | Scope decision record |
| [docs/adr/](docs/adr/) | ADRs 0001–0018 (scope, stack, inference, API, hardware, retention, auth, limits, closure, web API, GPU, profiles, playback token, persistent engine, live protocol, VAD, live budget) |
| [AGENTS.md](AGENTS.md) | Working rules for development agents |

## Requirements (M2)

- Linux x86_64.
- Python 3.11+ (target 3.12).
- `ffmpeg` / `ffprobe` 6.1 or newer.
- Python API dependencies from `pyproject.toml` (`pip install -e ".[dev]"`).
- CrispASR v0.8.57 CPU binary (MIT), from its GitHub releases.
- Cohere Transcribe 2.0 Nano GGUF (Apache-2.0); Q8_0 is the current default.
- Node LTS and npm for the M3 web build (not needed for the API or CLI).

The M1 CLI has no third-party runtime dependency. M2 adds FastAPI, SQLAlchemy,
Alembic, Argon2id and Prometheus client. `pytest`, `ruff` and `mypy` are development
extras.

## Licence

Voxmancer is licensed under the Apache License 2.0; see [LICENSE](LICENSE).
Model weights are distributed by their authors under Apache-2.0. Third-party engines
keep their own licences; see [docs/research/inference_backends.md](docs/research/inference_backends.md).

## Research sources

All M0 claims are sourced from primary material (model cards, upstream repositories,
vendor documentation) consulted on 2026-12-08. Inline links are kept in the research
documents so claims can be re-checked.
