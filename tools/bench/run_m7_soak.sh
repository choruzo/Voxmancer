#!/usr/bin/env bash
# M7.7 eight-hour soak orchestration. All evidence stays under --out.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VAL="${VOXMANCER_VALIDATION_DIR:-/home/ai/voxmancer-validation}"
BIN="$VAL/engines/crispasr-linux-x86_64/crispasr"
MODEL="$VAL/models/asr/cohere-transcribe-2-nano-q4_k.gguf"
SEG="$VAL/models/diarization/segmentation.onnx"
EMB="$VAL/models/diarization/3dspeaker_speech_eres2net_base_sv_zh-cn_3dspeaker_16k.onnx"
FIX="$VAL/fixtures"
ENGINE_SHA="4d29d4c23777ac9de64f2e122a1b575cb0ffb9eff224029f23d7cc3cb5d05f3b"

RUN_ID=""
DURATION=28800
OUT="$VAL/results/m7-soak"
PORT=18098
POST_PORT=18099
LLM_PORT=18000

while [ $# -gt 0 ]; do
  case "$1" in
    --run-id) RUN_ID="$2"; shift 2 ;;
    --duration-s) DURATION="$2"; shift 2 ;;
    --out) OUT="$2"; shift 2 ;;
    *) echo "unknown argument: $1" >&2; exit 2 ;;
  esac
done
if [ -z "$RUN_ID" ]; then
  RUN_ID="soak-$(date -u +%Y%m%dT%H%M%SZ)"
fi

RUN_DIR="$OUT/$RUN_ID"
LOGS="$OUT/logs/$RUN_ID"
mkdir -p "$RUN_DIR" "$LOGS" "$VAL/work"
chmod 700 "$RUN_DIR" "$LOGS" "$VAL/work"
export VOXMANCER_BENCH_TMP="$VAL/work"
export VOXMANCER_CRISPASR_SHA256="$ENGINE_SHA"
export VOXMANCER_SOAK_LLM_BASE_URL="http://127.0.0.1:$LLM_PORT/v1"
export VOXMANCER_SOAK_LLM_MODEL="stub-model"
export VOXMANCER_SOAK_LLM_ALLOW_REMOTE="false"
export VOXMANCER_SOAK_DIARIZATION_BACKEND="sherpa-onnx"
export VOXMANCER_SOAK_DIARIZATION_SEGMENTATION_MODEL="$SEG"
export VOXMANCER_SOAK_DIARIZATION_EMBEDDING_MODEL="$EMB"
export VOXMANCER_SOAK_DIARIZATION_MAX_SPEAKERS="2"
export VOXMANCER_SOAK_DIARIZATION_MAX_DURATION_S="60"

AUDIO_ARGS=()
for wav in "$FIX/es-005s.wav" "$FIX/es-015s.wav" "$FIX/es-030s.wav" \
           "$FIX/es-060s.wav" "$FIX/es-120s.wav" "$FIX/es-300s.wav" \
           "$FIX/es-diar-060s.wav" "$FIX/en-030s.wav"; do
  AUDIO_ARGS+=(--audio "$wav")
done

echo "run_dir=$RUN_DIR"
echo "duration_s=$DURATION"
cd "$ROOT"

setsid uv run python tools/bench/llm_stub.py --port "$LLM_PORT" \
  --counter "$LOGS/llm-requests.txt" >"$LOGS/llm-stub.log" 2>&1 &
LLM_PID=$!

setsid uv run python tools/bench/soak.py \
  --binary "$BIN" --model "$MODEL" --model-label nano --quant q4_k --language es \
  "${AUDIO_ARGS[@]}" \
  --duration-s "$DURATION" --concurrency 2 --interval-s 0.5 \
  --cancel-every 7 --cancel-delay-s 0.8 \
  --retention-audio-s 900 --retention-artifact-s 1800 --retention-sweep-s 60 \
  --threads 4 --out "$OUT" --run-id "$RUN_ID" --port "$PORT" \
  --sample-interval-s 5 --health-interval-s 2 \
  --timeout-s 1800 --engine-timeout-s 1800 --drain-timeout-s 180 \
  --keep-data-dir --experiment-id M7-E01 --hypothesis H9 \
  --notes "M7.7 nominal soak: batch ASR, live replay, diarization, simulated LLM, scheduled cancellations" \
  >"$LOGS/soak.log" 2>&1 &
SOAK_PID=$!

cleanup() {
  touch "$OUT/$RUN_ID.stop-observer" 2>/dev/null || true
  kill "$SCENARIO_PID" "$OBSERVER_PID" "$LLM_PID" 2>/dev/null || true
}
SCENARIO_PID=""
OBSERVER_PID=""
trap cleanup EXIT

for _ in $(seq 1 180); do
  if [ -f "$RUN_DIR/data-dir.txt" ]; then break; fi
  if ! kill -0 "$SOAK_PID" 2>/dev/null; then
    echo "soak exited before creating a data directory" >&2
    tail -50 "$LOGS/soak.log" >&2 || true
    exit 1
  fi
  sleep 2
done
DATA_DIR="$(cat "$RUN_DIR/data-dir.txt")"
echo "data_dir=$DATA_DIR"
git -C "$ROOT" rev-parse HEAD >"$LOGS/git-commit.txt"
docker image inspect voxmancer:0.1.0-alpha \
  --format '{{.Id}} {{json .RepoDigests}} {{index .Config.Labels "org.opencontainers.image.revision"}}' \
  >"$LOGS/image.txt" 2>/dev/null || echo "image not found" >"$LOGS/image.txt"

for _ in $(seq 1 180); do
  code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$PORT/health" || true)"
  [ "$code" = "200" ] && break
  sleep 2
done
if [ "$code" != "200" ]; then
  echo "API did not become healthy" >&2
  tail -50 "$LOGS/soak.log" >&2 || true
  exit 1
fi

setsid uv run python tools/bench/soak_observer.py \
  --data-dir "$DATA_DIR" --port "$PORT" --out "$RUN_DIR/observer" \
  --interval-s 5 --integrity-interval-s 60 --stop-file "$OUT/$RUN_ID.stop-observer" \
  >"$LOGS/observer.log" 2>&1 &
OBSERVER_PID=$!

setsid uv run python tools/bench/soak_scenarios.py \
  --base-url "http://127.0.0.1:$PORT" \
  --results "$RUN_DIR/results.jsonl" \
  --out "$RUN_DIR/scenarios" \
  --duration-s "$((DURATION + 300))" \
  --live-wav "$FIX/es-030s.wav" \
  --engine crispasr-cli --model cohere-transcribe-2.0-nano \
  --live-every-s 1200 --live-start-s 120 --live-timeout-s 180 \
  --llm-every-s 900 \
  >"$LOGS/scenarios.log" 2>&1 &
SCENARIO_PID=$!

set +e
wait "$SOAK_PID"
SOAK_RC=$?
set -e
echo "soak_rc=$SOAK_RC"

touch "$OUT/$RUN_ID.stop-observer"
sleep 5
kill "$SCENARIO_PID" 2>/dev/null || true
wait "$OBSERVER_PID" 2>/dev/null || true
kill "$LLM_PID" 2>/dev/null || true
trap - EXIT

if [ "$SOAK_RC" -ne 0 ]; then
  echo "soak failed; skipping post-run recovery" >&2
  exit "$SOAK_RC"
fi

# --- post-run: backup, restore and a new transcription ---------------------
POST="$RUN_DIR/post"
mkdir -p "$POST"
chmod 700 "$POST"
uv run voxmancer backup create --data-dir "$DATA_DIR" --output "$POST/backup.tar.gz" \
  >"$POST/backup-create.json" 2>"$POST/backup-create.err"
uv run voxmancer backup verify "$POST/backup.tar.gz" >"$POST/backup-verify.json" \
  2>"$POST/backup-verify.err"
uv run voxmancer backup restore "$POST/backup.tar.gz" --target "$POST/restored" \
  >"$POST/backup-restore.json" 2>"$POST/backup-restore.err"

uv run voxmancer transcribe --binary "$BIN" --binary-sha256 "$ENGINE_SHA" \
  --model "$MODEL" --audio "$FIX/es-005s.wav" --language es --format json \
  >"$POST/new-transcription.json" 2>"$POST/new-transcription.err"

VOXMANCER_DATA_DIR="$POST/restored" VOXMANCER_ENGINE=crispasr-cli \
  VOXMANCER_CRISPASR_BIN="$BIN" VOXMANCER_CRISPASR_MODEL="$MODEL" \
  VOXMANCER_CRISPASR_SHA256="$ENGINE_SHA" VOXMANCER_AUTH_REQUIRED=false \
  VOXMANCER_HOST=127.0.0.1 VOXMANCER_PORT="$POST_PORT" \
  setsid uv run voxmancer serve >"$LOGS/post-server.log" 2>&1 &
POST_PID=$!
for _ in $(seq 1 120); do
  code="$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$POST_PORT/health" || true)"
  [ "$code" = "200" ] && break
  sleep 2
done
if [ "$code" = "200" ]; then
  curl -s "http://127.0.0.1:$POST_PORT/api/v1/jobs?limit=5" >"$POST/restored-jobs.json"
  job_id="$(curl -s -X POST -F "file=@$FIX/es-005s.wav;type=audio/wav" \
    -F "language=es" -F "word_timestamps=true" \
    "http://127.0.0.1:$POST_PORT/api/v1/jobs" | python3 -c 'import json,sys; print(json.load(sys.stdin)["id"])')"
  echo "$job_id" >"$POST/restored-job-id.txt"
  for _ in $(seq 1 180); do
    status="$(curl -s "http://127.0.0.1:$POST_PORT/api/v1/jobs/$job_id" | python3 -c 'import json,sys; print(json.load(sys.stdin)["status"])')"
    [ "$status" = "completed" ] && break
    [ "$status" = "failed" ] && break
    sleep 2
  done
  curl -s "http://127.0.0.1:$POST_PORT/api/v1/jobs/$job_id/result" >"$POST/restored-result.json" || true
fi
kill "$POST_PID" 2>/dev/null || true
wait "$POST_PID" 2>/dev/null || true
printf '%s\n' "$SOAK_RC" >"$RUN_DIR/soak-exit-code.txt"
echo "post-run complete: $POST"
