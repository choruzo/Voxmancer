# Artifact inventory — 0.1.0-alpha

**Version:** `0.1.0-alpha` / PEP 440 `0.1.0a0`  
**Source commit:** `579caf6a7703d28b7d7f6b0656068a30fefec885`  
**Branch:** `feat/m7-distribution`  
**Build date:** 2026-12-13  
**Status:** candidate, **not published**. No PyPI/GHCR upload, tag or release.

The artifacts below were built from a clean export of the source commit. The
repo-only files of the owner (`.opencode/`, `AGENTS.md`, `.opencode/d1-guard.json`)
are excluded from the wheel/sdist and were not read as secrets.

## 1. Python artifacts

| File | Size (B) | SHA-256 |
|---|---:|---|
| `voxmancer-0.1.0a0-py3-none-any.whl` | 319 442 | `a6955ee14a301102ddd26dcbf73e083714e8bf788bc0cfff01c2f8721d36f7a5` |
| `voxmancer-0.1.0a0.tar.gz` | 2 212 938 | `beb1bc8e4fbdfd0bb2a80b80b3be8a3d58cdc42fa9dfe4927e2adaabe90fee82` |

Checksums: [`SHA256SUMS`](SHA256SUMS) (same content in the local `dist/`).
Build command:

```bash
TMPDIR=/home/ai/voxmancer-validation/tmp \
  uv run python tools/build_release.py
```

Recorded build tools: `uv 0.13.14`, Node `v22.23.2`, npm `10.9.8`, Python
`3.11.15`, ffmpeg `8.0.1`. `SOURCE_DATE_EPOCH=1797190889` (commit timestamp).

### Reproducibility

`tools/repro_build.py` exported two clean `git archive` trees, built both and
rebuilt the wheel from the sdist offline with no Node. All hashes matched:

```text
wheel-a           a6955ee14a301102ddd26dcbf73e083714e8bf788bc0cfff01c2f8721d36f7a5
wheel-b           a6955ee14a301102ddd26dcbf73e083714e8bf788bc0cfff01c2f8721d36f7a5
sdist-a           beb1bc8e4fbdfd0bb2a80b80b3be8a3d58cdc42fa9dfe4927e2adaabe90fee82
sdist-b           beb1bc8e4fbdfd0bb2a80b80b3be8a3d58cdc42fa9dfe4927e2adaabe90fee82
wheel-from-sdist a6955ee14a301102ddd26dcbf73e083714e8bf788bc0cfff01c2f8721d36f7a5
```

This proves byte reproducibility of the **wheel/sdist** for this tree. It does
not claim bit reproducibility of the Docker image (Debian `apt` is not
reproducible between snapshots).

### Isolated install

`tools/verify_wheel.py --python 3.12 --python 3.11` passed on both runtimes:

- provenance: package, `alembic.ini` and SPA resolve inside the venv;
- unmigrated/unknown schemas are refused;
- `db upgrade` → `c4d8f1a2b3e5`;
- production-shaped server: `/health` 200, `/ready` 200, auth 401/200;
- bundled JS/CSS assets load with correct SHA-256;
- extras `silero` and `diarization` install and import in separate venvs
  (`onnxruntime 1.32.0`, `sherpa-onnx 2.0.4`).

## 2. Container image

The candidate image is local; no registry digest exists because it is not
pushed. The immutable local ID is the identity for this candidate:

| Field | Value |
|---|---|
| Image ID | `sha256:97d69da2aaaf96d083694c4f2ce7fa749440d7648eae2021383d22d1836dd9d3` |
| Size | 676 910 148 B |
| Revision label | `579caf6` |
| Base | `python:3.12-slim-trixie` (Debian 13.8), Python 3.12.16 |
| User | UID/GID 10001 |
| Variant | `base` (no optional Python extras) |

Build:

```bash
docker build -f deploy/docker/Dockerfile \
  --build-arg SOURCE_DATE_EPOCH=1797190889 \
  --build-arg SOURCE_REVISION=579caf6 \
  -t voxmancer:0.1.0-alpha .
```

Validated in the candidate run:

- `/health` 200, `/ready` 200, unauthenticated API 401, authenticated 200;
- SPA `/` 200 and the bundled JS asset 200;
- real CrispASR transcription with the verified engine/model;
- Live replay: 2 finals, 458 characters, 0 errors;
- backup create/verify and restore; a new transcription from the restored data;
- UID 10001; `/models` and `/opt/crispasr` empty (external mounts only); no
  Docker socket in the image;
- residual vulnerabilities: 3 critical, 71 high, 345 medium, 223 low,
  47 unknown (Trivy 0.77.0, 2026-12-13). See
  [`docs/m7_security.md`](../m7_security.md).

Evidence: `<validation-dir>/results/m7-release-candidate/`.

## 3. SBOMs

| File | Format | Components | SHA-256 |
|---|---|---:|---|
| `deploy/sbom/python-runtime.cdx.json` | CycloneDX 1.6 | 56 | `18ea36fc98483e718d064c209d2a945752f4831e7354f17c4eb44cb5789d9b15` |
| `deploy/sbom/web.cdx.json` | CycloneDX 1.5 | 138 | `ecf9eb77cabe032e4def5a3964aa7a16a168ca554a37653b7cb4c9c8f8bb9216` |
| `deploy/sbom/image-0.1.0-alpha.cdx.json` | CycloneDX 1.7 | 332 | `85f0820132b28ad591f5c7528f5d76721486d4c20c955a3833ce489fbf740b44` |
| `deploy/sbom/image-prometheus.cdx.json` | CycloneDX | — | `9135ba106797829a3eabdc3cb93ef35f71ef44d4a04bac0fc8d3d5ebbda6a963` |
| `deploy/sbom/image-grafana.cdx.json` | CycloneDX | — | `0efa42f826032f08565ed663f90e13f94efc51db609e91e988236121ad67a457` |
| `deploy/sbom/image-litellm.cdx.json` | CycloneDX | — | `913350337f6efe1913d1857be3b6a4b1de21fb30acc959d08e5be4e06f4f5bf5` |

Checksums: [`deploy/sbom/SHA256SUMS`](../../deploy/sbom/SHA256SUMS). The optional
images are external, pinned by digest and off by default; their M7-R20 findings
are unchanged.

## 4. Deployment locks

| File | SHA-256 |
|---|---|
| `deploy/requirements/release.lock` | `db8057424f084ac3a6181c9857fd8f0630830882d652aac255c70af6d766cf61` |
| `deploy/requirements/release-silero.lock` | `e8e22a2e9fae55b31b0ca629497e42ac78081eae4e85b2f688fc3e3999fff95e` |
| `deploy/requirements/release-diarization.lock` | `f3d4baf6895949bd215c81b57a4ef8f5b2f370a44a98553d917599a74b9ac0eb` |

## 5. What is not published

- No `voxmancer` package on PyPI.
- No image on GHCR or any registry; the local image ID is not a registry digest.
- No Git tag, GitHub release or PR.
- Models, CrispASR and validation audio are not distributed; only manifests and
  hashes are in the repository.
- The owner-local OpenCode files are not in the artifacts.

## 6. Verification commands

```bash
# Artifact checksums (from the directory containing the files)
sha256sum -c SHA256SUMS

# Python SBOM and web SBOM
sha256sum -c deploy/sbom/SHA256SUMS

# Image identity and revision
docker image inspect voxmancer:0.1.0-alpha \
  --format '{{.Id}} {{.Size}} {{index .Config.Labels "org.opencontainers.image.revision"}}'
```
