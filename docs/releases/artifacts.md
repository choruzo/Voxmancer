# Artifact inventory — 0.1.0-alpha

**Version:** `0.1.0-alpha` / PEP 440 `0.1.0a0`  
**Source commit:** `18c02087dd09bb62c651c5a3cab7fa764b08e8fe`
**Branch:** `feat/m7-distribution`  
**Build date:** 2026-12-13  
**Status:** candidate, **not published**. No PyPI/GHCR upload, tag or release.

The artifacts were built from the source commit above. The later release-metadata
commit that records these hashes only edits `docs/` and checksum files; it does
not change the wheel, sdist or image.

The artifacts below were built from a clean export of the source commit. The
repo-only files of the owner (`.opencode/`, `AGENTS.md`, `.opencode/d1-guard.json`)
are excluded from the wheel/sdist and were not read as secrets.

## 1. Python artifacts

| File | Size (B) | SHA-256 |
|---|---:|---|
| `voxmancer-0.1.0a0-py3-none-any.whl` | 319 581 | `7fec0aedd5147b1f29d3b14a83b723b99e9250db420b965c5d8af9ff72cc9402` |
| `voxmancer-0.1.0a0.tar.gz` | 2 270 606 | `c042425e111d39e78d07a83c31fb14d340323ea4e70b8c224086be32f5ddc144` |

Checksums: [`SHA256SUMS`](SHA256SUMS) (same content in the local `dist/`).
Build command:

```bash
TMPDIR=<validation-dir>/tmp \
  uv run python tools/build_release.py
```

Recorded build tools: `uv 0.13.14`, Node `v22.23.2`, npm `10.9.8`, Python
`3.11.15`, ffmpeg `8.0.1`. `SOURCE_DATE_EPOCH=1797194814` (commit timestamp).

### Reproducibility

`tools/repro_build.py` exported two clean `git archive` trees, built both and
rebuilt the wheel from the sdist offline with no Node. All hashes matched:

```text
wheel-a           7fec0aedd5147b1f29d3b14a83b723b99e9250db420b965c5d8af9ff72cc9402
wheel-b           7fec0aedd5147b1f29d3b14a83b723b99e9250db420b965c5d8af9ff72cc9402
sdist-a           c042425e111d39e78d07a83c31fb14d340323ea4e70b8c224086be32f5ddc144
sdist-b           c042425e111d39e78d07a83c31fb14d340323ea4e70b8c224086be32f5ddc144
wheel-from-sdist 7fec0aedd5147b1f29d3b14a83b723b99e9250db420b965c5d8af9ff72cc9402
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
| Image ID | `sha256:1e12dcffc0bc1494ac32d81664a196fedd616209e8a674603f00e65851a98760` |
| Size | 676 910 552 B |
| Revision label | `18c0208` |
| Base | `python:3.12-slim-trixie` (Debian 13.8), Python 3.12.16 |
| User | UID/GID 10001 |
| Variant | `base` (no optional Python extras) |

Build:

```bash
docker build -f deploy/docker/Dockerfile \
  --build-arg SOURCE_DATE_EPOCH=1797194814 \
  --build-arg SOURCE_REVISION=18c0208 \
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

Evidence: `<validation-dir>/results/m7-release-final/`.

## 3. SBOMs

| File | Format | Components | SHA-256 |
|---|---|---:|---|
| `deploy/sbom/python-runtime.cdx.json` | CycloneDX 1.6 | 56 | `18ea36fc98483e718d064c209d2a945752f4831e7354f17c4eb44cb5789d9b15` |
| `deploy/sbom/web.cdx.json` | CycloneDX 1.5 | 138 | `ecf9eb77cabe032e4def5a3964aa7a16a168ca554a37653b7cb4c9c8f8bb9216` |
| `deploy/sbom/image-0.1.0-alpha.cdx.json` | CycloneDX 1.7 | 332 | `da3904beb120788a24072fef99dfac2ce8b8ecfc51c741d597fb696209866906` |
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
