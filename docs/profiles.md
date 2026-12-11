# Product execution profiles (CPU, M4-A)

These are **candidate** presets, not defaults. The current default stays
`max_concurrent_jobs=1`, `crispasr_max_concurrency=1`, engine `crispasr-cli`,
model chosen by the operator. Nothing selects a profile automatically.

Each profile separates five independent decisions:

| Axis | Environment variable |
|---|---|
| engine | `VOXMANCER_ENGINE=crispasr-cli` |
| model file | `VOXMANCER_CRISPASR_MODEL` |
| quantization | encoded in the model file (Q4_K / Q8_0), not a second switch |
| threads per job | `VOXMANCER_CRISPASR_THREADS` |
| concurrent jobs | `VOXMANCER_MAX_CONCURRENT_JOBS` **and** `VOXMANCER_CRISPASR_MAX_CONCURRENCY` |

Both concurrency limits must match. Raising only `MAX_CONCURRENT_JOBS` leaves
the engine semaphore serializing the second job (ADR 0013).

## Candidates

| Profile | Model | Quant | Jobs | Threads | Measured peak RSS/job | Quality (WER FLEURS / synthetic / natural) |
|---|---|---|---:|---:|---:|---|
| **Eco** | Cohere Nano | Q4_K | 1 | 4 | ~0.6 GiB | 3.32 / 5.21 / 1.80 % |
| **Balanced** | Cohere Nano | Q8_0 | 2 | 4 | ~1.0 GiB per job | 3.22 / 5.57 / 1.65 % |
| **Quality Lite** | Cohere 2B | Q4_K | 1 | 4 | ~2.4 GiB | 3.42 / 3.59 / 0.45 % |
| **Quality** | Cohere 2B | Q8_0 | 1 | 4 | ~4.4 GiB | 3.63 / 3.52 / 0.60 % |
| **Benchmark** | Cohere Nano | Q8_0 | 1 | 4 | ~1.0 GiB | reference configuration |

The RSS column is the measured per-run process-tree peak from M4-E02/E04
(`docs/benchmarks/m4.md`). It is not a reservation: leave headroom for the API,
the OS and concurrent uploads.

`threads=4` is a **benchmark constant**, not a tuned value. M4-R14 shows the
CrispASR `cohere_v2` backend in build 0.8.57 uses a fixed ~4-way hot path and
ignores `--threads` (and `OMP_NUM_THREADS`, `OPENBLAS_NUM_THREADS`,
`COHERE_THREADS`) on this host. Keeping 4 records the tested configuration
without pretending it is adjustable.

## Selection rules

- **Eco** — shared or small machine; minimum memory; one job.
- **Balanced** — provisional recommendation for this 11 GiB host; two jobs and
  Q8_0. It is not the default until the owner approves it.
- **Quality Lite** — 2B domain accuracy with a ~2.4 GiB budget; one job.
- **Quality** — 2B Q8_0 reference; requires ~4.5 GiB free and one job. Do not run
  it concurrently with another 2B job on this host.
- **Benchmark** — fixed flags, one job, no adaptation. Use it to compare runs,
  not as a serving profile.

The 2B advantage is on the technical sets (synthetic −2.04 pp, natural −1.05 pp
vs Nano Q8_0 in M4-E05). On FLEURS it is not better. Choose Quality/Quality Lite
only when the domain justifies the memory and latency cost.

## Usage

```bash
export VOXMANCER_MODELS_DIR="$HOME/models/voxmancer"
set -a
. deploy/profiles/balanced.env
set +a
.venv/bin/voxmancer serve
```

The files do not set `VOXMANCER_DATA_DIR`, API keys, retention or host paths.
They contain no secrets.

## Verification

- `tools/profiles/check_profiles.py` validates that every preset declares the
  five axes, that both concurrency limits agree, and that the measured RSS fits
  the declared budget.
- The presets are documentation + operator convenience. The application reads
  the underlying environment variables; no hidden profile logic exists.

## Open points

- The owner has not approved a new default.
- M4-B (GPU) is blocked until R9700 hardware exists; these profiles are CPU-only.
- Q-14 (human validation of the natural corpus) remains open, so the natural WER
  column is provisional.
