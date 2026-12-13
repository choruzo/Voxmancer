# SBOM — 0.1.0-alpha candidate

These CycloneDX JSON files are evidence for the dependency audit. They are
snapshots, not a publishing pipeline.

| File | Scope | Generator | Notes |
|---|---|---|---|
| `python-runtime.cdx.json` | `uv export` with all extras (`silero`, `diarization`) | `cyclonedx-py` 9.x | 56 components; reproducible output (no timestamp) |
| `web.cdx.json` | `web/package-lock.json` | `npm sbom --sbom-format cyclonedx` (npm 10.9.8) | 138 components |
| `image-0.1.0-alpha.cdx.json` | candidate runtime image, local ID `sha256:1e12dcff…a98760`, revision `18c0208` | Trivy 0.77.0 | 332 components; Debian 13.8, Python 3.12.16, bundled SPA |
| `image-base.cdx.json` | historical M7.4 image (`m74-base`) | Trivy 0.58.1 | kept as history, not the candidate |
| `image-prometheus.cdx.json` | `prom/prometheus:v3.9.1@sha256:1f0f50f0…a702` | Trivy 0.77.0 | optional observability profile |
| `image-grafana.cdx.json` | `grafana/grafana:12.4.0@sha256:b0ae311a…de20` | Trivy 0.77.0 | optional observability profile |
| `image-litellm.cdx.json` | `ghcr.io/berriai/litellm@sha256:64fa7b03…3dbb` | Trivy 0.77.0 | optional LLM profile; not runtime-validated |

Candidate image snapshot:

- Image ID `sha256:1e12dcffc0bc1494ac32d81664a196fedd616209e8a674603f00e65851a98760`.
- Size 676 910 552 B; revision label `18c0208`.
- Trivy vulnerability DB updated 2026-12-13; counts in
  [docs/m7_security.md](../../docs/m7_security.md).
- No models or engine binary are inside the image; `/models` and `/opt/crispasr`
  are empty at build time.

Checksums: [`SHA256SUMS`](SHA256SUMS).

Regenerate (the commands are evidence, not a mandate to rebuild before every
deployment):

```bash
uv export --frozen --no-dev --no-emit-project --all-extras -o /tmp/all.lock
uvx --from cyclonedx-bom cyclonedx-py requirements /tmp/all.lock \
  --of json -o deploy/sbom/python-runtime.cdx.json --output-reproducible
( cd web && npm sbom --sbom-format cyclonedx > ../deploy/sbom/web.cdx.json )
docker run --rm -v /var/run/docker.sock:/var/run/docker.sock:ro \
  -v "$PWD/deploy/sbom:/reports" aquasec/trivy:0.77.0 image \
  --format cyclonedx -o /reports/image-0.1.0-alpha.cdx.json voxmancer:0.1.0-alpha
```

The optional-image scans used Trivy 0.77.0 and the vulnerability database of
2026-12-12; their counts are recorded in
[docs/m7_security.md](../../docs/m7_security.md) §10. The absence of a reported
CVE is not a guarantee: scanners, databases and reachability analysis have
limits.
