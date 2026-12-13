# Changelog

All notable changes to Voxmancer are recorded here. The project uses PEP 440
versions; `0.1.0-alpha` is `0.1.0a0`. Dates are UTC.

## [0.1.0-alpha.1] — 2026-12-13

### Security

- Remove libmbedcrypto16 and libxml2 from the Docker runtime by building a
  local-only FFmpeg 7.1.6. Addresses CVE-2026-115490, CVE-2026-116375 and
  CVE-2026-6653. Rebuild and recreate the service to apply the update.
- Check all seven input formats, generate a CycloneDX inventory and fail
  Docker CI on critical Trivy findings.

## [0.1.0-alpha] — 2026-12-13

First GitHub prerelease.

### Added

- CPU-first transcription with Cohere Transcribe 2.0 Nano GGUF (Q8_0/Q4_K)
  through CrispASR 0.8.57, with word-level timestamps and TXT/JSON/SRT/VTT/Markdown
  exports generated from the internal segment/word model.
- FastAPI service with a persistent SQLite scheduler, cancellation, priority
  batches, API keys with scopes, retention, FTS5 history search, declarative
  export templates and `/metrics`.
- React single-page UI served by the API, with in-memory API keys by default and
  no external resources.
- Incremental segmented Live transcription over WebSocket (`/api/v1/live`),
  final-only by default, optional partials, VAD, tickets and explicit session
  persistence. This is **not** native model streaming.
- Optional local diarization through `sherpa-onnx` (post-process, cluster labels
  `S1..Sn`, no identities) and an optional OpenAI-compatible LLM analysis
  pipeline (summary/minutes/actions/custom) with segment groundings.
- Strict OpenAI-compatible `POST /v1/audio/transcriptions` surface, including
  explicit 422 responses for parameters the model cannot honour.
- Reproducible wheel and sdist with the built SPA, Alembic config and migrations
  bundled; hashed deployment locks; isolated wheel verification on Python 3.11
  and 3.12.
- CPU-first Docker image and Compose stack: non-root UID 10001, read-only root
  filesystem, dropped capabilities, loopback port, healthcheck, explicit
  migrations and keys. Optional `base`, `silero`, `diarization` and `all`
  variants.
- Native install with `uv`, versioned virtualenvs, systemd user/system templates
  and an HTTPS reverse-proxy example.
- Backup/verify/restore with the SQLite backup API, per-file SHA-256, TAR
  hardening, component-wise path confinement, integrity and foreign-key checks,
  and atomic publication by rename.
- Prometheus metrics, a pre-provisioned Grafana dashboard and an optional
  LiteLLM Compose profile. Observability and LiteLLM are optional.
- SBOMs (CycloneDX) for Python, web, the runtime image and the optional images.
- GitHub Actions CI with `contents: read`, actions pinned by SHA, Python 3.11 and
  3.12, ruff/format/mypy/pytest, web tests/typecheck/build, wheel/sdist checks,
  Docker smoke with the synthetic engine, and a separate manual real-engine
  workflow. No publishing.
- Eight-hour soak report with criterion-to-evidence traceability, charts and
  preserved partial evidence from an interrupted first window.

### Changed

- The Docker runtime base moved to Debian 13 (`python:3.12-slim-trixie`) with
  security updates applied at build time. This reduced the audited CVE counts
  substantially; residual CVEs are documented.
- Engine hash verification now happens **before** any execution, including
  `--version`; an unverified binary is never run.
- Restore rejects duplicate TAR members/manifest entries, non-canonical or
  equivalent paths, unsupported member types, prefixes, `..` and external
  absolute paths, and re-hashes bytes while extracting from a single open
  archive.
- The dashboard job-link accessible name was corrected after the soak; the
  eight-hour soak remains attributed to image revision `6914e59`.

### Fixed

- SQLite sidecars appearing after the backup manifest.
- Orphan `normalized_wav` rows when a job is cancelled.
- Restore atomicity when the target is an existing empty directory.
- Backup cancellation/artifact cleanup and worker-slot retention.
- CI races in aggregate counters and analysis admission tests (tests now poll
  the observable state instead of assuming an instant).
- Flaky CI ordering by waiting for the idempotent aggregate and the first
  analysis run.
- Docker entrypoint verifies the CrispASR SHA-256 **before** running
  `--version`; an unverified binary is never executed.
- Restore rebases working-directory-relative paths such as
  `data/audio/x.wav` into the restored data directory.

### Security

- API keys are hashed with Argon2id and compared in constant time; keys are
  shown once.
- Network binds require authentication; loopback is the default. Docker enforces
  auth because the bridge is reachable.
- Uploads are validated by real MIME type, size, duration and `ffprobe`; stored
  under generated names outside the static tree; temporaries are cleaned by TTL
  and on cancellation/failure.
- No audio, transcript or personal path is logged. LLM calls are opt-in and
  disabled by default; non-loopback LLM endpoints require explicit opt-in.
- The image runs as UID 10001, read-only, `cap_drop: ALL`,
  `no-new-privileges`, with `/data` and a 256 MiB `/tmp` tmpfs as the only
  writable paths.
- Residual image CVEs and optional-image findings are recorded in
  [`docs/m7_security.md`](docs/m7_security.md). They are not claimed as fixed.

### Known limitations

- Linux x86_64 only; no validated GPU path, no macOS/Windows, no arm64.
- One node and one SQLite database; no high availability or clustering.
- Diarization (D-09) and generated minutes (D-10) are experimental and not
  fully validated; prompt-injection detection is limited (D-13).
- One-hour diarization is not validated.
- SQLite growth per completed job remains above the legacy M4 threshold
  (25 742 B/job vs 16 384 B/job); M7.7 measures total disk growth instead.
- The M4 legacy verdict `stable=False` is preserved; it is not rewritten.
- M5-AC11 (a ≥10 min Live session) remains an accepted exception.
- Q-14/Q-15, M4-B and the systemd mount-sandbox validation remain open.
- The image is not bit-reproducible because Debian `apt` packages are not; the
  wheel/sdist are reproducible from a clean tree with a pinned
  `SOURCE_DATE_EPOCH`.
- The LiteLLM Compose profile is configuration-validated, not runtime-validated.
- The eight-hour soak was run on an AMD Ryzen 7 7730U with 11 GiB RAM and no GPU;
  its numbers must not be extrapolated to a Ryzen 9 9900X or a GPU.
