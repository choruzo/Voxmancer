# Voxmancer

**Summon words from sound.**

Self-hosted, privacy-first speech-to-text engine. Voxmancer runs open-weight ASR
models entirely on your own hardware: no cloud API, no telemetry, no audio leaving
the machine.

> **Status: M0 — research and design.** There is no functional code yet. M1 (proof of
> concept) starts only after the M0 proposal is reviewed and approved. See
> [`docs/project_status.md`](docs/project_status.md).

## What it is meant to be

- Local transcription of audio and video files, including long recordings.
- A permanent, low-resource CPU service for continuous transcription, plus a GPU
  path for high-quality or high-throughput jobs.
- A stable REST API, including an OpenAI-compatible
  `POST /v1/audio/transcriptions` surface.
- Word-level timestamps where the model supports them, and honest labelling when it
  does not.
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
| [docs/adr/0001-project-scope.md](docs/adr/0001-project-scope.md) | Scope decision record |
| [AGENTS.md](AGENTS.md) | Working rules for development agents |

## Requirements

None yet. Planned: Python 3.12 application, `ffmpeg`, and one of the supported
inference engines (CrispASR for CPU/GGUF, vLLM for GPU). Exact pins and install
instructions are part of M1.

## Licence

Voxmancer is licensed under the Apache License 2.0; see [LICENSE](LICENSE).
Model weights are distributed by their authors under Apache-2.0. Third-party engines
keep their own licences; see [docs/research/inference_backends.md](docs/research/inference_backends.md).

## Research sources

All M0 claims are sourced from primary material (model cards, upstream repositories,
vendor documentation) consulted on 2026-12-08. Inline links are kept in the research
documents so claims can be re-checked.
