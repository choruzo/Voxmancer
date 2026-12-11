#!/usr/bin/env bash
# CPU-only baseline for a new benchmark host (M4-R16).
#
# This script records the host fingerprint and runs the same small CPU
# configuration on a new machine before any GPU work. It does not install
# drivers, change governors, edit BIOS or touch ROCm/Vulkan configuration.
# A detected GPU is not a validated acceleration path.
#
# Required environment:
#   VOXMANCER_HOST_ID       short id used in every output path
#   VOXMANCER_CRISPASR_BIN  path to the crispasr binary
#   VOXMANCER_MODELS_DIR    directory with cohere-nano/ and cohere-2b/
#   VOXMANCER_MANIFEST      clip manifest (JSONL)
#   VOXMANCER_AUDIO_ROOT    directory holding the manifest audio_path files
#
# Optional:
#   VOXMANCER_REPS          measured reps (default 3)
#   VOXMANCER_MIN_FREE_MIB  memory floor (default 2048)
#
# Output: benchmarks/m4/<host_id>/host.json and
#         benchmarks/m4/<host_id>/M4-E04/<system>-cpu-baseline/
set -euo pipefail

: "${VOXMANCER_HOST_ID:?set VOXMANCER_HOST_ID}"
: "${VOXMANCER_CRISPASR_BIN:?set VOXMANCER_CRISPASR_BIN}"
: "${VOXMANCER_MODELS_DIR:?set VOXMANCER_MODELS_DIR}"
: "${VOXMANCER_MANIFEST:?set VOXMANCER_MANIFEST}"
: "${VOXMANCER_AUDIO_ROOT:?set VOXMANCER_AUDIO_ROOT}"

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
PY="${REPO_ROOT}/.venv/bin/python"
OUT="${REPO_ROOT}/benchmarks/m4/${VOXMANCER_HOST_ID}"
REPS="${VOXMANCER_REPS:-3}"
MIN_FREE="${VOXMANCER_MIN_FREE_MIB:-2048}"
BIN="${VOXMANCER_CRISPASR_BIN}"
MODELS="${VOXMANCER_MODELS_DIR}"
mkdir -p "$OUT/host"

echo "[host] recording fingerprint for ${VOXMANCER_HOST_ID}"
"$PY" "${REPO_ROOT}/tools/bench/host_probe.py" \
  --host-id "$VOXMANCER_HOST_ID" --cpu-only \
  --out "${OUT}/host.json"

free_mib() {
  awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo
}

run_cpu() {
  local system="$1" label="$2" quant="$3" model="$4"
  local now
  now="$(free_mib)"
  if (( now < MIN_FREE )); then
    echo "[skip] ${system} ${label} ${quant}: ${now} MiB available < ${MIN_FREE} MiB" >&2
    return 3
  fi
  echo "[cpu] ${system} ${label} ${quant} reps=${REPS} available=${now} MiB"
  "$PY" "${REPO_ROOT}/tools/bench/m4.py" \
    --manifest "$VOXMANCER_MANIFEST" --audio-root "$VOXMANCER_AUDIO_ROOT" \
    --binary "$BIN" --model "$model" \
    --experiment-id M4-E04 --system "$system" \
    --model-label "$label" --quant "$quant" --threads 4 \
    --warmups 1 --reps "$REPS" --bootstrap 1000 --seed 20261210 \
    --min-free-mib "$MIN_FREE" \
    --out "${OUT}/M4-E04" --run-id "${system}-cpu-baseline" --resume
}

run_cpu S1 nano q8_0 "${MODELS}/cohere-nano/cohere-transcribe-2-nano-q8_0.gguf"
run_cpu S2 nano q4_k "${MODELS}/cohere-nano/cohere-transcribe-2-nano-q4_k.gguf"

cat <<EOF
[cpu] baseline complete for ${VOXMANCER_HOST_ID}

Next, in this order:
1. Keep these CPU numbers separate from the 11 GiB host and from any GPU run.
2. Inspect ${OUT}/host.json: CPU flags, RAM, and GPU presence.
3. Only after the CPU baseline, check whether ROCm/Vulkan is usable for THIS
   model and build. Do not install or reconfigure drivers without the owner.
4. Any GPU result must carry host_id=${VOXMANCER_HOST_ID} and device metadata.
   Until then gpu_acceleration_validated stays false.
5. Do not pool CPU and GPU results in one table.
EOF
