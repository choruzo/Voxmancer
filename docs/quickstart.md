# Voxmancer 0.1.0-alpha.1 — Quickstart

For a new Docker installation, see the [Linux and Windows installers](installers.md).
Run `./install.sh` or `.\install.cmd` from the extracted package or checkout.
They automate the engine and model downloads, database migration, first key
and startup. Windows needs Docker Desktop in Linux container mode. Full
validation on Windows is pending. The rest of this guide covers manual setup.

This guide takes a new operator from a clean Linux x86_64 machine to a first
transcription, the web UI, Live, optional diarization and optional LLM minutes.
It does not assume that you know the repository internals. Commands are written
for a shell; paths in `<>` are placeholders.

> **Scope of this alpha.** CPU-only Linux x86_64. No GPU support is claimed or
> validated. Diarization and generated summaries/minutes are **experimental**;
> they are not fully validated (D-09/D-10). Live is incremental segmented
> transcription, not native streaming. The figures in the reports come from an
> AMD Ryzen 7 7730U and are not representative of a Ryzen 9 9900X or any GPU.

The [application prerelease](releases/0.1.0-alpha.1.md) has Python packages
on GitHub. Build the Docker image locally. The installers are separate
artifacts and are pending release.

## 1. What you need

| Component | Requirement |
|---|---|
| OS | Linux x86_64 (validated on Ubuntu 26.04 and Debian 12/13 containers) |
| Python (native) | 3.11 or 3.12, managed with `uv` |
| `ffmpeg` / `ffprobe` | 6.1 or newer (8.0.1 on the validation host, 7.1.6 in the image) |
| Docker (optional) | Docker Engine with Compose v2 |
| RAM | 3 GiB conservative budget for one CPU job; more for concurrent jobs |
| Disk | Model + data + backups; the Nano Q4_K model is about 284 MB |
| Engine | CrispASR 0.8.57 CPU binary (MIT), external to the package |
| Model | Cohere Transcribe 2.0 Nano GGUF (Apache-2.0), external to the package |

The app and the manual installation never download models or engines. Keep them outside
the repository, in a directory readable by the service user, and verify their
SHA-256 before use.

## 2. Get and verify CrispASR

Download the **Linux x86_64 CPU** archive from the CrispASR `v0.8.57` release
page:

<https://github.com/CrispStrobe/CrispASR/releases/tag/v0.8.57>

The release page lists the asset names. Extract it so that the `crispasr`
executable and the shared libraries shipped with it are in the same directory:

```bash
sudo install -d -m 0755 /srv/voxmancer/crispasr
# Extract the downloaded archive into /srv/voxmancer/crispasr.
sudo chmod 0755 /srv/voxmancer/crispasr/crispasr
sha256sum /srv/voxmancer/crispasr/crispasr
```

Expected SHA-256 for the validated 0.8.57 CPU binary:

```text
4d29d4c23777ac9de64f2e122a1b575cb0ffb9eff224029f23d7cc3cb5d05f3b
```

The file must be executable and its libraries must resolve. If the hash does
not match, stop: do not run the binary. The manifest is
[`deploy/models/manifests/crispasr-0.8.57.json`](../deploy/models/manifests/crispasr-0.8.57.json).

Set `VOXMANCER_CRISPASR_SHA256` to this value. Voxmancer verifies the hash
**before** executing the binary, including `--version`; a mismatch makes the
engine unavailable instead of running an unverified binary.

## 3. Get and verify the model

The validated CPU model is Cohere Transcribe 2.0 Nano Q4_K:

```bash
sudo install -d -m 0755 /srv/voxmancer/models/cohere-nano
curl -L --fail --output /srv/voxmancer/models/cohere-nano/cohere-transcribe-2-nano-q4_k.gguf \
  "https://huggingface.co/cstr/cohere-transcribe-2.0-nano-GGUF/resolve/e6ea048e799a67d0d41085ccb48d72f34a6aaecb/cohere-transcribe-2-nano-q4_k.gguf"
sudo chmod 0644 /srv/voxmancer/models/cohere-nano/cohere-transcribe-2-nano-q4_k.gguf
sha256sum /srv/voxmancer/models/cohere-nano/cohere-transcribe-2-nano-q4_k.gguf
```

Expected SHA-256:

```text
8371a9b6f043166d2775094de78bf070f949959abb5739be247c5300b8deb3b6
```

Manifest and licence:
[`deploy/models/manifests/cohere-transcribe-2.0-nano-q4_k.json`](../deploy/models/manifests/cohere-transcribe-2.0-nano-q4_k.json).
Q8_0 and F16 variants are available; Q4_K is the CPU-first default. The 2B
models are documented but were not validated for this alpha on this host.

You can verify the manifests without contacting the network:

```bash
# Metadata only
python tools/verify_manifests.py

# Files under a root; --strict also fails on missing expected hashes
python tools/verify_manifests.py --root /srv/voxmancer --strict
```

## 4. Install with Docker (recommended for a first run)

### 4.1. Build the candidate image

The current candidate image is local; no registry or tag is published. From a
source checkout or an extracted sdist:

```bash
cp deploy/docker/voxmancer.env.example deploy/docker/voxmancer.env
cp deploy/docker/voxmancer.env.example .env

# Edit .env for Compose interpolation only:
#   VOXMANCER_MODELS_DIR=/srv/voxmancer/models
#   VOXMANCER_CRISPASR_DIR=/srv/voxmancer/crispasr
#   VOXMANCER_PUBLISHED_PORT=8080
#   VOXMANCER_EXTRAS=base        # or diarization, silero, all

docker compose build voxmancer
```

The image is CPU-first, runs as UID 10001, drops all capabilities, uses a
read-only root filesystem and mounts models/engine read-only. The base image is
Debian 13; residual CVEs and their exposure are recorded in
[`docs/m7_security.md`](m7_security.md). When a published image exists, use its
digest instead of building; do not substitute a floating tag.

### 4.2. Configure the container

`compose.yaml` reads the application environment from
`deploy/docker/voxmancer.env` (or `VOXMANCER_CONTAINER_ENV_FILE`). Keep secrets
in a host file with mode `0600`, never in Git:

```bash
cp deploy/docker/voxmancer.env.example /etc/voxmancer/container.env
chmod 600 /etc/voxmancer/container.env
# Edit /etc/voxmancer/container.env:
#   VOXMANCER_ENGINE=crispasr-cli
#   VOXMANCER_CRISPASR_BIN=/opt/crispasr/crispasr
#   VOXMANCER_CRISPASR_MODEL=/models/cohere-nano/cohere-transcribe-2-nano-q4_k.gguf
#   VOXMANCER_CRISPASR_SHA256=4d29...
#   VOXMANCER_CRISPASR_MODEL_SHA256=8371...
#   VOXMANCER_MAX_CONCURRENT_JOBS=1
#   VOXMANCER_CRISPASR_MAX_CONCURRENCY=1
export VOXMANCER_CONTAINER_ENV_FILE=/etc/voxmancer/container.env
```

The container always sets `VOXMANCER_DATA_DIR=/data`,
`VOXMANCER_HOST=0.0.0.0`, port `8080` and `VOXMANCER_AUTH_REQUIRED=true`; the
published port stays on `127.0.0.1` unless you deliberately change it.

### 4.3. Migrate, create a key and start

```bash
docker compose run --rm voxmancer db upgrade
docker compose run --rm voxmancer db current
# The key is printed once; store it in a password manager.
docker compose run --rm voxmancer keys create --name admin --scopes read,write,admin
docker compose up -d voxmancer

curl -fsS http://127.0.0.1:8080/health
curl -fsS http://127.0.0.1:8080/ready
```

Open <http://127.0.0.1:8080/> and paste the key into the UI. The API rejects
unauthenticated calls with `401`; this is intentional.

### 4.4. First transcription through the container

Copy an audio file into the data volume, then use the CLI:

```bash
docker compose cp ./sample.wav voxmancer:/data/sample.wav
docker compose exec voxmancer voxmancer transcribe \
  --audio /data/sample.wav --language es --format json
```

Or use the HTTP API (the key needs `read,write`):

```bash
KEY='<your key>'
curl -fsS -H "Authorization: Bearer $KEY" \
  -F "file=@sample.wav" -F "language=es" \
  http://127.0.0.1:8080/api/v1/jobs
```

## 5. Install natively (wheel + lock)

Use an isolated directory and a versioned virtualenv so that upgrade and
rollback do not overwrite a live environment:

```bash
export VOXMANCER_HOME="$HOME/.local/share/voxmancer"
export VOXMANCER_VERSION="0.1.0a1"
mkdir -p "$VOXMANCER_HOME"/{data,models,crispasr}

uv venv --python 3.12 "$VOXMANCER_HOME/venv-$VOXMANCER_VERSION"
uv pip install \
  --python "$VOXMANCER_HOME/venv-$VOXMANCER_VERSION/bin/python" \
  --require-hashes -r deploy/requirements/release.lock
uv pip install \
  --python "$VOXMANCER_HOME/venv-$VOXMANCER_VERSION/bin/python" \
  --no-deps dist/voxmancer-0.1.0a1-py3-none-any.whl

ln -sfn "venv-$VOXMANCER_VERSION" "$VOXMANCER_HOME/venv"
"$VOXMANCER_HOME/venv/bin/voxmancer" --version
```

`pip install voxmancer` without the lock resolves newer versions and is not
reproducible; for a convenience install, record the resolved versions. The
wheel is `py3-none-any`; CrispASR, GGUF weights and optional ONNX runtimes are
not inside it.

Optional extras, each with its own lock:

```bash
# Diarization
uv pip install --python "$VOXMANCER_HOME/venv/bin/python" \
  --require-hashes -r deploy/requirements/release-diarization.lock
# Silero VAD
uv pip install --python "$VOXMANCER_HOME/venv/bin/python" \
  --require-hashes -r deploy/requirements/release-silero.lock
```

Copy or symlink the engine and models under `$VOXMANCER_HOME` and keep them
read-only for the service user.

## 6. Configuration

Start from
[`deploy/systemd/voxmancer.env.example`](../deploy/systemd/voxmancer.env.example)
and store it as `~/.config/voxmancer/env` (user service) or
`/etc/voxmancer/voxmancer.env` (system service), mode `0600`.

Minimum native configuration:

```bash
VOXMANCER_DATA_DIR="$HOME/.local/share/voxmancer/data"
VOXMANCER_HOST=127.0.0.1
VOXMANCER_PORT=8080
VOXMANCER_AUTH_REQUIRED=true
VOXMANCER_ENGINE=crispasr-cli
VOXMANCER_CRISPASR_BIN="$HOME/.local/share/voxmancer/crispasr/crispasr"
VOXMANCER_CRISPASR_MODEL="$HOME/.local/share/voxmancer/models/cohere-nano/cohere-transcribe-2-nano-q4_k.gguf"
VOXMANCER_CRISPASR_SHA256=4d29d4c23777ac9de64f2e122a1b575cb0ffb9eff224029f23d7cc3cb5d05f3b
VOXMANCER_CRISPASR_MODEL_SHA256=8371a9b6f043166d2775094de78bf070f949959abb5739be247c5300b8deb3b6
VOXMANCER_CRISPASR_THREADS=4
VOXMANCER_MAX_CONCURRENT_JOBS=1
```

Important defaults and limits:

- Binding to `127.0.0.1` alone does not require a key. A reverse proxy on the
  same host connects from loopback, so set `VOXMANCER_AUTH_REQUIRED=true` before
  adding a proxy. For Docker it is already mandatory.
- Behind a proxy, set `VOXMANCER_TRUSTED_PROXIES` to the narrowest proxy
  address/subnet and `VOXMANCER_LIVE_ALLOWED_ORIGINS` to the public HTTPS
  origin.
- Each concurrent CPU job loads its own model copy. Keep
  `VOXMANCER_CRISPASR_MAX_CONCURRENCY=1` on a small host.
- Upload size, duration and queue limits:
  `VOXMANCER_MAX_UPLOAD_BYTES`, `VOXMANCER_MAX_DURATION_S`,
  `VOXMANCER_MAX_PENDING_JOBS`.
- Retention: `VOXMANCER_RETENTION_AUDIO_S`,
  `VOXMANCER_RETENTION_TRANSCRIPT_S`, `VOXMANCER_RETENTION_ARTIFACT_S`.
- Load the file into the environment before running the CLI or service:

```bash
set -a; . ~/.config/voxmancer/env; set +a
```

## 7. Migrations and API keys

Migrations are explicit and never run automatically at API startup:

```bash
"$VOXMANCER_HOME/venv/bin/voxmancer" db upgrade
"$VOXMANCER_HOME/venv/bin/voxmancer" db current
# c4d8f1a2b3e5 (head)
```

If the database is empty and you start the API without migrating, it refuses to
start with `database schema is not migrated`. That is a safety check, not a bug.

Create keys with the smallest scopes that work:

```bash
"$VOXMANCER_HOME/venv/bin/voxmancer" keys create \
  --name admin --scopes read,write,admin
# Separate key for Prometheus, only /metrics:
"$VOXMANCER_HOME/venv/bin/voxmancer" keys create \
  --name prometheus --scopes metrics
```

The full key is shown once. Voxmancer stores only an Argon2id hash. A key with
`read` can read jobs and results; `write` can submit and cancel; `admin` can
manage keys; `metrics` can scrape `/metrics` only.

## 8. Start the API and open the UI

```bash
set -a; . ~/.config/voxmancer/env; set +a
"$VOXMANCER_HOME/venv/bin/voxmancer" serve
```

Check readiness:

```bash
curl -fsS http://127.0.0.1:8080/health
curl -fsS http://127.0.0.1:8080/ready
```

`/health` is liveness. `/ready` checks the engine; a wrong engine hash, a
missing model or a missing shared library shows up here instead of failing
inside a job.

For a user systemd service, copy
[`deploy/systemd/voxmancer.user.service`](../deploy/systemd/voxmancer.user.service)
to `~/.config/systemd/user/`, then `systemctl --user daemon-reload` and
`systemctl --user enable --now voxmancer`. The system unit is a template and
requires the `voxmancer` user/directories; see
[`docs/m7_install.md`](m7_install.md) §9. The system unit was not installed on
the validation host because that requires `sudo`.

## 9. First transcription

### CLI

```bash
"$VOXMANCER_HOME/venv/bin/voxmancer" transcribe \
  --audio ./sample.wav --language es --format json
```

`--format` accepts `json`, `txt`, `srt`, `vtt` and `md`. `--mode clean` applies
the documented cleanup; `--no-word-timestamps` disables word timings. The CLI
uses the environment (or `--binary` / `--model`). Output is normalized segments
and words; export formats are generated from that model, not from plain text.

### Jobs API

```bash
KEY='<your key>'
JOB=$(curl -fsS -H "Authorization: Bearer $KEY" \
  -F "file=@sample.wav" -F "language=es" \
  http://127.0.0.1:8080/api/v1/jobs | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
curl -fsS -H "Authorization: Bearer $KEY" \
  "http://127.0.0.1:8080/api/v1/jobs/$JOB"
curl -fsS -H "Authorization: Bearer $KEY" \
  "http://127.0.0.1:8080/api/v1/jobs/$JOB/result"
```

Long files should use the jobs API, not the synchronous OpenAI-compatible
endpoint. Jobs survive a restart; an interrupted `running` job is reconciled to
`failed/worker_restart`, not silently reported as complete.

### Optional resident model for the API on Linux

Drain pending jobs before changing engines. Keep the existing binary, model
and checksum settings, then add these values to the server environment and
restart the API using your usual deployment method.

```dotenv
VOXMANCER_ENGINE=crispasr-server
VOXMANCER_CRISPASR_IDLE_TIMEOUT_S=300
VOXMANCER_CRISPASR_MAX_CONCURRENCY=1
```

The first request loads the model. Each idle copy is released after five
minutes by default. In **Ajustes → Modelo en memoria**, an administrator
can save a different interval (1–86400 seconds) for the installation.
It takes effect without a restart and persists across restarts. Choose
**Restaurar valor del servidor** to use the environment again. A shorter
interval never interrupts an active transcription.

For two independent CPU workers, set both `VOXMANCER_MAX_CONCURRENT_JOBS`
and `VOXMANCER_CRISPASR_MAX_CONCURRENCY` to 2 with the default global budget.
Allow RAM for both copies and see the [memory limits](architecture.md#131-topología-a--solo-cpu-servicio-permanente).
Clean mode uses the CLI. To return to per-request loading, drain the queue
and set `VOXMANCER_ENGINE=crispasr-cli` before restarting the API.

## 10. Live transcription

Open `/live` in the UI, grant microphone permission and start a session. Live
is **incremental segmented transcription**: the model has no native streaming.
Final segments are the default; partial results are optional and labelled.
With the CLI adapter and partials enabled, Voxmancer skips GGUF repacking on previews up to 5 seconds
long. Preview wording and timestamps can change. File jobs and final results
keep the usual decoding settings. To disable the shortcut, set
`VOXMANCER_CRISPASR_FAST_PARTIALS=false` before starting the API.
The microphone API requires a secure context: use `https://` or `localhost`.
Without TLS the browser blocks `getUserMedia` even if the API is healthy.

Behind a reverse proxy, forward WebSocket upgrades for `/api/v1/live`, keep
buffering off, and set `VOXMANCER_TRUSTED_PROXIES` and
`VOXMANCER_LIVE_ALLOWED_ORIGINS`. An origin mismatch is rejected with HTTP 403
before the upgrade.

## 11. Diarization (experimental)

Diarization is an optional post-process over a completed job. It produces
cluster labels `S1..Sn`, never names or identities. It was validated on a
60-second, two-speaker clip; long recordings and overlapping speech are **not**
fully validated (D-09).

1. Install the `diarization` extra or build the image with
   `VOXMANCER_EXTRAS=diarization`.
2. Download the two ONNX models from the pinned k2-fsa bundles and verify them:

| Role | File | SHA-256 |
|---|---|---|
| Segmentation | `model.onnx` (pyannote segmentation 3.0 bundle) | `220ad67ca923bef2fa91f2390c786097bf305bceb5e261d4af67b38e938e1079` |
| Embedding | `3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx` | `f1ee61be04000b50392a63442e5dd9feaea7e81dddd494d3647cf1c3d88a1498` |

3. Configure:

```bash
VOXMANCER_DIARIZATION_BACKEND=sherpa-onnx
VOXMANCER_DIARIZATION_SEGMENTATION_MODEL=/srv/voxmancer/models/diarization/segmentation.onnx
VOXMANCER_DIARIZATION_EMBEDDING_MODEL=/srv/voxmancer/models/diarization/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx
VOXMANCER_DIARIZATION_MAX_SPEAKERS=8
VOXMANCER_DIARIZATION_MAX_DURATION_S=3600
```

4. Create and poll the analysis:

```bash
ANALYSIS=$(curl -fsS -X POST -H "Authorization: Bearer $KEY" \
  -H 'Content-Type: application/json' \
  -d '{"kind":"diarization","num_speakers":2}' \
  "http://127.0.0.1:8080/api/v1/jobs/$JOB/analysis" \
  | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')
curl -fsS -H "Authorization: Bearer $KEY" \
  "http://127.0.0.1:8080/api/v1/analysis/$ANALYSIS"
curl -fsS -H "Authorization: Bearer $KEY" \
  "http://127.0.0.1:8080/api/v1/jobs/$JOB/diarization"
```

Without the extra or the models, the endpoint returns
`diarization_unavailable`; it does not fabricate a result. `num_speakers` is an
exact count; omit it to auto-detect, and use `max_speakers` only as an upper
bound.

## 12. LiteLLM, summaries and minutes (experimental)

LLM analysis is disabled until a provider is configured. Administrators can use
**Ajustes → Proveedores de IA** or configure the environment provider below.
See the [M8 guide](m8.md) for NaN, Ollama, LM Studio, OpenAI and custom endpoints.
Web credentials live in the private file `secrets/llm.json` under the data directory.
The built-in backup excludes this file. Analysis sends the
effective transcript to an OpenAI-compatible endpoint; that is an explicit
outbound call. Local endpoints do not need `VOXMANCER_LLM_ALLOW_REMOTE=true`;
non-loopback endpoints do, and should be on a trusted network.

### Native / same-host LiteLLM

```bash
VOXMANCER_LLM_BASE_URL=http://127.0.0.1:4000/v1
VOXMANCER_LLM_MODEL=voxmancer-chat
# VOXMANCER_LLM_API_KEY=<gateway key, if configured>
VOXMANCER_LLM_TIMEOUT_S=120
```

### Docker

Inside the container, `127.0.0.1` is the container itself. Use the Compose
gateway for a LiteLLM on the Docker host:

```bash
VOXMANCER_LLM_BASE_URL=http://host.docker.internal:4000/v1
VOXMANCER_LLM_MODEL=voxmancer-chat
VOXMANCER_LLM_ALLOW_REMOTE=true
```

The optional `litellm` profile is a configuration example, not a validated
deployment; see [`deploy/litellm/config.example.yaml`](../deploy/litellm/config.example.yaml).
It is not required to transcribe.

### Request a summary or minutes

The example uses a local default provider. For remote calls, check the selected
host in `GET /api/v1/system` under `llm.providers`. With explicit consent include
`provider` (its id), `provider_revision` (its revision) and `remote_consent: true`
in the JSON body. Existing remote API clients must also supply these fields.

```bash
curl -fsS -X POST -H "Authorization: Bearer $KEY" \
  -H 'Content-Type: application/json' \
  -d '{"kind":"llm","profile":"minutes"}' \
  "http://127.0.0.1:8080/api/v1/jobs/$JOB/analysis"
```

Profiles include `summary`, `minutes`, `actions`, `study`, plus `chat` and `custom` (with `instructions`, max
4 000 characters). The result is a derived artifact with segment groundings.
**Factual quality is not validated** (D-10); review minutes before using them.
Prompt injection detection is limited (D-13). The endpoint is not an
authorization boundary for the upstream model: use a local gateway and a
dedicated key.

## 13. OpenAI-compatible API

The synchronous endpoint is useful for short clips and existing OpenAI clients:

```bash
curl -fsS -H "Authorization: Bearer $KEY" \
  -F "file=@sample.wav" \
  -F "model=cohere-transcribe-2.0-nano" \
  -F "language=es" \
  -F "response_format=verbose_json" \
  http://127.0.0.1:8080/v1/audio/transcriptions
```

Supported response formats: `json`, `text`, `verbose_json`, `srt`, `vtt`.
`stream=true` is rejected with 422 because the model has no native streaming.
Non-empty `prompt`/`hotwords`, `temperature>0` and `diarized_json` are rejected
with 422 instead of being silently ignored. `timestamp_granularities[]=word`
requires `verbose_json` and a word-capable engine. See
[`docs/architecture.md`](architecture.md) §10.2 and ADR 0005 for the exact
contract. For long files use `/api/v1/jobs`.

LiteLLM can use Voxmancer as an OpenAI provider with `api_base` pointing at
`http://voxmancer:8080/v1`; this is the reverse direction of the optional LLM
feature and is not a requirement.

## 14. Prometheus and Grafana (optional)

They are not deployment requirements. Both profiles are off by default and
publish on loopback.

```bash
# Metrics-only key. The Prometheus image runs as nobody (65534); the token is
# a bind mount, not an encrypted store.
docker compose run --rm voxmancer keys create --name prometheus --scopes metrics
printf '%s' '<metrics key>' > deploy/prometheus/token
chmod 644 deploy/prometheus/token

export VOXMANCER_GRAFANA_PASSWORD='<long unique password>'
docker compose --profile observability up -d prometheus grafana
```

- Prometheus: <http://127.0.0.1:9090>
- Grafana: <http://127.0.0.1:3000> (admin + your password; no anonymous access)
- Dashboard: pre-provisioned source `Prometheus`, dashboard `Voxmancer`.

Grafana refuses to start with an empty or `change-me` password. Do not expose
either port publicly. Metric names, labels and limits are documented in
[`docs/observability.md`](observability.md). `/metrics` needs a key with the
`metrics` scope; a `read` key is not accepted there.

## 15. Backup and restore

Backups are **stopped-service** in this alpha. `backup create` takes the
instance lock and refuses to run while the scheduler is active.

```bash
systemctl --user stop voxmancer        # or: docker compose stop voxmancer

voxmancer backup create \
  --data-dir "$HOME/.local/share/voxmancer/data" \
  --output "$HOME/backups/voxmancer-$(date +%Y%m%dT%H%M%S).tar.gz" \
  --config "$HOME/.config/voxmancer/env"
voxmancer backup verify "$HOME/backups/voxmancer-....tar.gz"

# Restore into a new, empty directory. It never overwrites.
voxmancer backup restore "$HOME/backups/voxmancer-....tar.gz" \
  --target "$HOME/restore-voxmancer"
voxmancer db current
voxmancer transcribe --audio ./sample.wav --language es --format json
```

Docker equivalent (the data volume is `/data`; mount a host backup
directory so the archive survives the container):

```bash
docker compose stop voxmancer
mkdir -p ./backups
docker compose run --rm -v "$PWD/backups:/backups" voxmancer backup create \
  --data-dir /data --output /backups/voxmancer-$(date +%Y%m%dT%H%M%S).tar.gz
docker compose run --rm -v "$PWD/backups:/backups:ro" voxmancer backup verify \
  /backups/voxmancer-....tar.gz
docker compose up -d voxmancer
```

The archive contains `voxmancer.db` (SQLite backup API, WAL included),
`audio/`, `artifacts/`, `work/`, `preferences/` if present, an optional `config/`, and a manifest with
per-file SHA-256. `tmp/` and the scheduler lock are excluded; models are not
included. The archive is mode `0600` and contains transcripts, audio and API
key hashes: keep it private. Restore validates the TAR structure, rejects
duplicate/non-canonical/unsupported members, re-hashes while extracting from a
single open archive, checks `integrity_check`, `foreign_key_check`, schema and
FTS5, rewrites stored paths component-wise, and publishes with an atomic
rename. A failure leaves the target untouched.

## 16. Update, rollback and uninstall

### Native

1. Back up the data.
2. Install the new version in `venv-<new>` with its lock.
3. Stop the service, run `db upgrade`, repoint the `venv` symlink, start.
4. Check `/health`, `/ready` and a real transcription.
5. Keep the previous `venv-<old>` until the update is confirmed.

If a migration changed the schema, rolling back the binary also requires
restoring the pre-upgrade database; an older build refuses a newer schema and
does not migrate backwards.

### Docker

```bash
docker compose stop voxmancer
voxmancer backup create --data-dir ... --output ...
docker compose build voxmancer     # or pull the published digest
docker compose run --rm voxmancer db upgrade
docker compose up -d voxmancer
```

The `voxmancer-data` volume survives `docker compose down`. `docker compose
down -v` **deletes the data volume**; do not use it unless you intend to
destroy transcripts, audio and keys.

### Uninstall

```bash
# Native: stop and remove the venv; keep data/models unless you mean to delete.
systemctl --user disable --now voxmancer
rm -f ~/.local/share/voxmancer/venv
rm -rf ~/.local/share/voxmancer/venv-0.1.0a1
# Data and models are intentionally kept:
#   ~/.local/share/voxmancer/data
#   ~/.local/share/voxmancer/models
#   ~/.local/share/voxmancer/crispasr

# Docker: remove the container, keep the volume.
docker compose down
# Destructive, only on purpose:
# docker compose down -v
```

## 17. Troubleshooting

| Symptom / error | Cause and fix |
|---|---|
| `database schema is not migrated` | Run `voxmancer db upgrade` (or `docker compose run --rm voxmancer db upgrade`). Migrations are never automatic. |
| `engine_unavailable`, `/ready` not ready | Check the binary path, execute bit, shared libraries and `VOXMANCER_CRISPASR_SHA256`. A hash mismatch is intentional: the binary is not run. |
| `engine_unavailable` with a correct hash | The binary may be for another architecture or lack a library; run it manually from the same user and check `ldd`. |
| `diarization_unavailable` | Install the `diarization` extra or use the `diarization`/`all` image variant, and set both model paths. |
| LLM features do nothing / `llm_disabled` | Configure a provider in Settings or set `VOXMANCER_LLM_BASE_URL` and `VOXMANCER_LLM_MODEL`. A non-loopback URL also needs `VOXMANCER_LLM_ALLOW_REMOTE=true`. |
| Docker cannot reach a host LiteLLM | `127.0.0.1` is the container. Use `host.docker.internal`, set `ALLOW_REMOTE=true`, and keep the gateway on a trusted network. |
| `401` from the API | Send `Authorization: Bearer <key>`. Loopback native mode may not require a key, but Docker always does. |
| `413` on upload | Raise `VOXMANCER_MAX_UPLOAD_BYTES` / `_MULTIPART_OVERHEAD_BYTES`, or split the file. |
| `422 unsupported_language` | Use one of the 14 supported ISO-639-1 codes or `auto`. |
| `422 unsupported_parameter` | Remove `prompt`, `hotwords`, `temperature>0`, `stream=true` or `diarized_json`; the model cannot honour them. |
| `429` / queue full | Wait for jobs to finish or raise `VOXMANCER_MAX_PENDING_JOBS`; analysis has its own limits. |
| Microphone blocked in Live | Serve the UI over HTTPS or `localhost`; `getUserMedia` requires a secure context. |
| Live WebSocket 403 behind a proxy | Set `VOXMANCER_TRUSTED_PROXIES` to the proxy and `VOXMANCER_LIVE_ALLOWED_ORIGINS` to the public origin; forward the WebSocket upgrade. |
| `Permission denied` on the data directory (Docker) | The container runs as UID/GID 10001. `chown -R 10001:10001` the data volume or use a named volume. |
| First job is slow | Each CPU process loads the model; concurrent jobs load separate copies. Use one job at a time on a small host. |
| `database is locked` / instance lock | Only one scheduler may own a data directory. Stop the other process; do not point two containers at the same volume. |
| Empty or poor transcript | Check the file with `ffprobe`, use a supported language and a clean 16 kHz mono source. The model is not a quality guarantee and has a 35 s chunk limit handled internally. |

## 18. What is experimental or unsupported

- **Diarization:** experimental; validated on one 60 s two-speaker clip, not on
  long recordings or overlapping speech (D-09).
- **LLM summaries/minutes:** experimental; lifecycle and grounding validated,
  factual quality not validated (D-10); injection detection is limited (D-13).
- **Live:** incremental segmented transcription, not native streaming; the
  model has no streaming API. M5-AC11 (a ≥10 min live session) remains a
  documented debt.
- **GPU:** not supported or validated in this alpha. M4-B is blocked by
  hardware. Do not extrapolate the Ryzen 7 7730U figures to a Ryzen 9 9900X or
  a GPU.
- **Platforms:** Linux x86_64 only. Other architectures, macOS and Windows are
  not validated.
- **Models:** Nano Q4_K/Q8_0 are the validated CPU models; 2B variants are
  documented but not validated on this host.
- **Security:** the image still carries residual CVEs in Debian 13 packages; see
  [`docs/m7_security.md`](m7_security.md). A container is not a security
  boundary by itself.

For the technical details behind these limits, read
[`docs/m7_review.md`](m7_review.md), [`docs/m7_security.md`](m7_security.md) and
[`docs/experimental_debt.md`](experimental_debt.md).
