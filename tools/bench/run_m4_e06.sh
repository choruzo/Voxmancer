#!/usr/bin/env bash
# M4-E06 concurrency matrix: threads per job 1/2/4/8 x concurrent jobs 1/2/4 x
# short/medium/long audio, 5 measured repetitions per level and one discarded
# warm-up burst per level.
#
# Uses Nano Q4_K (the Balanced candidate) so that 4 concurrent CLI processes fit
# under the 1 GiB MemAvailable floor. Each concurrent job is its own process
# with its own copy of the weights; that is the real deployment shape.
#
# Usage: tools/bench/run_m4_e06.sh
set -u

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
PY="$REPO/.venv/bin/python"
BIN="${VOXMANCER_CRISPASR_BIN:-/tmp/opencode/voxmancer-m1/bin/crispasr-linux-x86_64/crispasr}"
MODEL="${VOXMANCER_CONCURRENCY_MODEL:-/home/ai/models/voxmancer/cohere-nano/cohere-transcribe-2-nano-q4_k.gguf}"
AUDIO_ROOT="${VOXMANCER_CONCURRENCY_AUDIO:-/tmp/opencode/voxmancer-m4/concurrency}"
OUT="${VOXMANCER_M4_OUT:-$REPO/benchmarks/m4}"
RUN_ID="${VOXMANCER_E06_RUN_ID:-m4a-20261211}"
LOG="$OUT/matrix-e06.log"

mkdir -p "$OUT"

free_mib() {
  awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo
}

port=8110
for audio in short medium long; do
  for threads in 1 2 4 8; do
    need=1600
    now=$(free_mib)
    if (( now < need )); then
      echo "[skip] $audio t$threads: ${now} MiB available < ${need}" | tee -a "$LOG"
      continue
    fi
    run_id="s-${audio}-t${threads}-${RUN_ID}"
    echo "[run] audio=$audio threads=$threads available=${now}MiB port=$port" | tee -a "$LOG"
    "$PY" "$HERE/concurrency.py" \
      --binary "$BIN" --model "$MODEL" \
      --model-label nano --quant q4_k --threads "$threads" \
      --audio "$AUDIO_ROOT/$audio.wav" \
      --levels 1,2,4 --reps 5 --warmups-per-level 1 \
      --min-free-mib 1024 --port "$port" \
      --experiment-id M4-E06 --run-id "$run_id" --out "$OUT/M4-E06" --force \
      2>&1 | tee -a "$LOG"
    port=$((port + 1))
  done
done
echo "[done] E06 matrix" | tee -a "$LOG"
