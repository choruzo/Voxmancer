#!/usr/bin/env bash
# M4-E03/E04/E05 model comparison matrix on the current host.
#
# Reproducible commands for the 11 GiB / Ryzen 7 7730U development host. Paths
# are host paths; override them with environment variables if the layout
# differs. Every run writes manifest.json + fingerprint.json before measuring
# and results.jsonl + summary.json after. Runs are resumable.
#
# Usage:
#   tools/bench/run_m4_e04.sh [fleurs|tech|both]
#
# Memory safety: m4.py runs a MemAvailable watchdog (1 GiB floor) and stops the
# run instead of letting the host swap. The runner is serial; do not run other
# heavy work at the same time.
set -u

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO="$(cd "$HERE/../.." && pwd)"
PY="$REPO/.venv/bin/python"
PY_FW="$REPO/.venv-fw/bin/python"
BIN="${VOXMANCER_CRISPASR_BIN:-/tmp/opencode/voxmancer-m1/bin/crispasr-linux-x86_64/crispasr}"
MODELS="${VOXMANCER_MODELS_DIR:-/home/ai/models/voxmancer}"
FLEURS_ROOT="${VOXMANCER_FLEURS_ROOT:-/tmp/opencode/voxmancer-m4/dataset}"
TECH_ROOT="${VOXMANCER_TECH_ROOT:-/tmp/opencode/voxmancer-m4/tech-synthetic}"
OUT="${VOXMANCER_M4_OUT:-$REPO/benchmarks/m4}"
RUN_ID="${VOXMANCER_M4_RUN_ID:-m4a-20261211}"
WHISPER_FW="${VOXMANCER_WHISPER_FW:-$HOME/.cache/huggingface/hub/models--mobiuslabsgmbh--faster-whisper-large-v3-turbo/snapshots/0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf}"

NATURAL_ROOT="${VOXMANCER_NATURAL_ROOT:-/tmp/opencode/voxmancer-m4/natural-tech}"

which="${1:-both}"
if [[ "$which" != "fleurs" && "$which" != "tech" && "$which" != "natural" && "$which" != "both" ]]; then
  echo "usage: $0 [fleurs|tech|natural|both]" >&2
  exit 2
fi

free_mib() {
  awk '/MemAvailable/ {print int($2/1024)}' /proc/meminfo
}

run_crispasr() {
  local exp="$1" system="$2" label="$3" quant="$4" model="$5" reps="$6" manifest="$7" root="$8"
  local need=1800
  if [[ "$label" == "cohere-2.0" && "$quant" == "q8_0" ]]; then need=3200; fi
  if [[ "$label" == "cohere-2.0" && "$quant" == "q4_k" ]]; then need=2800; fi
  local now; now=$(free_mib)
  if (( now < need )); then
    echo "[skip] $system $label $quant: ${now} MiB available < ${need} MiB required" | tee -a "$OUT/matrix.log"
    return 3
  fi
  echo "[run] $system $label $quant reps=$reps available=${now}MiB" | tee -a "$OUT/matrix.log"
  "$PY" "$HERE/m4.py" \
    --manifest "$manifest" --audio-root "$root" \
    --binary "$BIN" --model "$model" \
    --experiment-id "$exp" --system "$system" \
    --model-label "$label" --quant "$quant" --threads 4 \
    --warmups 3 --reps "$reps" --bootstrap 1000 --seed 20261210 \
    --min-free-mib 1024 --out "$OUT/$exp" --run-id "$system-$RUN_ID" --resume \
    2>&1 | tee -a "$OUT/matrix.log"
}

run_faster_whisper() {
  local exp="$1" system="$2" reps="$3" manifest="$4" root="$5"
  local now; now=$(free_mib)
  if (( now < 1800 )); then
    echo "[skip] $system whisper: ${now} MiB available" | tee -a "$OUT/matrix.log"
    return 3
  fi
  echo "[run] $system whisper int8 reps=$reps available=${now}MiB" | tee -a "$OUT/matrix.log"
  "$PY_FW" "$HERE/m4.py" \
    --manifest "$manifest" --audio-root "$root" \
    --engine faster-whisper --model "$WHISPER_FW" \
    --experiment-id "$exp" --system "$system" \
    --model-label whisper-large-v3-turbo --quant int8 --threads 4 \
    --warmups 1 --reps "$reps" --bootstrap 1000 --seed 20261210 \
    --min-free-mib 1024 --out "$OUT/$exp" --run-id "$system-$RUN_ID" --resume \
    2>&1 | tee -a "$OUT/matrix.log"
}

run_dataset() {
  local exp="$1" manifest="$2" root="$3" reps="$4"
  run_crispasr "$exp" S1 nano q8_0 "$MODELS/cohere-nano/cohere-transcribe-2-nano-q8_0.gguf" "$reps" "$manifest" "$root"
  run_crispasr "$exp" S2 nano q4_k "$MODELS/cohere-nano/cohere-transcribe-2-nano-q4_k.gguf" "$reps" "$manifest" "$root"
  run_crispasr "$exp" S10 nano f16 "$MODELS/cohere-nano/cohere-transcribe-2-nano-f16.gguf" "$reps" "$manifest" "$root"
  run_crispasr "$exp" S11 cohere-2.0 q4_k "$MODELS/cohere-2b/cohere-transcribe-2-q4_k.gguf" "$reps" "$manifest" "$root"
  run_crispasr "$exp" S5 cohere-2.0 q8_0 "$MODELS/cohere-2b/cohere-transcribe-2-q8_0.gguf" "$reps" "$manifest" "$root"
  run_faster_whisper "$exp" S13 "$reps" "$manifest" "$root"
}

run_natural() {
  local exp="M4-E05"
  local RUN_ID="natural-${RUN_ID}"
  local manifest="$REPO/docs/benchmarks/m4/natural_tech_manifest.jsonl"
  # Provisional natural corpus: one deterministic greedy rep per clip for WER;
  # references are pending human validation, so no timing claims are made.
  run_crispasr "$exp" S1 nano q8_0 "$MODELS/cohere-nano/cohere-transcribe-2-nano-q8_0.gguf" 1 "$manifest" "$NATURAL_ROOT"
  run_crispasr "$exp" S2 nano q4_k "$MODELS/cohere-nano/cohere-transcribe-2-nano-q4_k.gguf" 1 "$manifest" "$NATURAL_ROOT"
  run_crispasr "$exp" S5 cohere-2.0 q8_0 "$MODELS/cohere-2b/cohere-transcribe-2-q8_0.gguf" 1 "$manifest" "$NATURAL_ROOT"
  run_faster_whisper "$exp" S13 1 "$manifest" "$NATURAL_ROOT"
}

mkdir -p "$OUT"
if [[ "$which" == "natural" ]]; then
  run_natural
fi
if [[ "$which" == "fleurs" || "$which" == "both" ]]; then
  run_dataset M4-E04 "$REPO/docs/benchmarks/m4/dataset_manifest.jsonl" "$FLEURS_ROOT" 5
fi
if [[ "$which" == "tech" || "$which" == "both" ]]; then
  run_dataset M4-E05 "$REPO/docs/benchmarks/m4/synthetic_tech_manifest.jsonl" "$TECH_ROOT" 3
fi
echo "[done] $which; artifacts under $OUT" | tee -a "$OUT/matrix.log"
