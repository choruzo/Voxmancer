# SBOM generated during M7.4 (2026-12-12)

These CycloneDX 1.5 JSON files are evidence for the dependency audit. They are
**snapshots**, not a publishing pipeline: regenerate them for the final release
artifacts at M7.9.

| File | Scope | Generator | Notes |
|---|---|---|---|
| `python-runtime.cdx.json` | `uv.lock` with all extras (`silero`, `diarization`) | `cyclonedx-py 9.0.2` (`requirements` from `uv export`, reproducible output) | 50 components; no timestamp |
| `web.cdx.json` | `web/package-lock.json` | `npm sbom --sbom-format cyclonedx` (npm 10.9.8) | 138 components |
| `image-base.cdx.json` | `voxmancer:m74-base` runtime image (Debian 13.8, Python 3.12.16) | Trivy 0.58.1 | image ID recorded below |
| `image-prometheus.cdx.json` | `prom/prometheus:v3.9.1@sha256:1f0f50f0…a702` | Trivy 0.77.0 | optional observability profile |
| `image-grafana.cdx.json` | `grafana/grafana:12.4.0@sha256:b0ae311a…de20` | Trivy 0.77.0 | optional observability profile |
| `image-litellm.cdx.json` | `ghcr.io/berriai/litellm@sha256:64fa7b03…3dbb` | Trivy 0.77.0 | optional LLM profile; not runtime-validated |

Image snapshot:

- `voxmancer:m74-base` size 676 831 375 B; revision label from the local build.
- Trivy vulnerability DB updated 2026-12-12 13:08 UTC.
- The image SBOM includes OS packages, the Python venv and the bundled SPA.

Checksums (SHA-256):

```text
7fa885d886f5c44b26e840aed553a3edddd6e5aa823fabbe61f3e69d43489111  image-base.cdx.json
0efa42f826032f08565ed663f90e13f94efc51db609e91e988236121ad67a457  image-grafana.cdx.json
913350337f6efe1913d1857be3b6a4b1de21fb30acc959d08e5be4e06f4f5bf5  image-litellm.cdx.json
9135ba106797829a3eabdc3cb93ef35f71ef44d4a04bac0fc8d3d5ebbda6a963  image-prometheus.cdx.json
53fe8b711c6f70caa99dd2e923b10bdeafab15f8c4e2136e9a518201e4771ce5  python-runtime.cdx.json
d3d58787b9ef53a77bafcc53a2f1fb7e365fd35df9763634de566520934f6e1b  web.cdx.json
```

Regenerate (example):

```bash
uv export --frozen --no-dev --no-emit-project --all-extras -o /tmp/all.lock
uvx --from cyclonedx-bom cyclonedx-py requirements /tmp/all.lock \
  --of json -o deploy/sbom/python-runtime.cdx.json --output-reproducible
( cd web && npm sbom --sbom-format cyclonedx > ../deploy/sbom/web.cdx.json )
docker run --rm -v /var/run/docker.sock:/var/run/docker.sock:ro \
  -v "$PWD/deploy/sbom:/reports" aquasec/trivy:0.58.1 image \
  --format cyclonedx -o /reports/image-base.cdx.json voxmancer:m74-base
```

The optional-image scans used Trivy 0.77.0 and the vulnerability database of
2026-12-12; their counts are recorded in [docs/m7_security.md](../../docs/m7_security.md)
§10. The absence of a reported CVE is not a guarantee: scanners, databases and
reachability analysis have limits. See [docs/m7_security.md](../../docs/m7_security.md).
