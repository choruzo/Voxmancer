# Benchmark host registry

Every measurement is tied to one `host_id`. Never pool numbers from different
hosts, and never treat a detected GPU as validated acceleration.

| host_id | CPU | RAM | GPU | Role | Status |
|---|---|---|---:|---|---|
| `current-7730u` | Ryzen 7 7730U, 8C/16T (Zen 3) | 11 GiB | Radeon integrated; no ROCm | M4-A development | Measured; CPU-only |
| `target-9900x-r9700` | Ryzen 9 9900X, 12C/24T (Zen 5) | 32 GiB DDR5 | Radeon AI PRO R9700, 32 GB | M4-B target | **Not measured** |

## current-7730u

- Fingerprint: [`current-7730u.json`](hosts/current-7730u.json).
- CPU flags of interest: AVX2 and FMA present; AVX-512F/BF16/VNNI and AMX absent.
- Kernel `7.0.0-48-generic`, Ubuntu 26.04.1 LTS.
- GPU provider reports an AMD device, but no ROCm runtime is installed and no
  GPU benchmark exists. `gpu_acceleration_validated` is `false`.
- This host produced the M4-A evidence in `docs/benchmarks/m4.md`. It is
  CPU-only; any GPU statement about it would be false.

## target-9900x-r9700

- Procedure: [`docs/host_target_r9700.md`](../host_target_r9700.md).
- CPU-only baseline: `tools/bench/target_host_baseline.sh`.
- Fingerprint: **pending** (the host is not available).
- AVX-512, ROCm and Vulkan: **not evaluated**. Do not claim acceleration.
- M4-B remains blocked until real hardware runs the tests.

## Rules

1. `host_id` is written in every `manifest.json` and `fingerprint.json`.
2. Raw runs stay in `benchmarks/m4/<host_id>/` (outside Git); lightweight
   fingerprints and analyses go to `docs/benchmarks/hosts/<host_id>/`.
3. A comparison table states CPU, RAM, kernel, build and date.
4. A GPU result also states driver/runtime version and device.
5. A failed or unavailable GPU probe is recorded as such, never as a slow CPU
   number or a zero.
