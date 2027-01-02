#!/usr/bin/env bash
# Start the server, run the cases against it and stop it again.
# usage: serve.sh GUFO WEIGHTS Q4_K_M|Q8_0 OUT [run.py arguments]
set -eu
gufo=$1 weights=$2 quant=$3 out=$4; shift 4
port=${PORT:-19067}
mkdir -p "$out"
export MCPMO_PROFILE_UNITS=1 OMNI_SLICE_CAP=${OMNI_SLICE_CAP:-6}
"$gufo" serve asr --model "$weights/MiniCPM-o-5_5-$quant.gguf" \
  --minicpmo-voice "$weights/assets/ref_audio_en_16k.wav" --minicpmo-vision \
  --context "${CONTEXT:-8192}" --host 127.0.0.1 --port "$port" >"$out/$quant-server.log" 2>&1 &
server=$!
trap 'kill -TERM $server 2>/dev/null; wait $server || true' EXIT
for _ in $(seq 300); do
  kill -0 $server || { tail -n 20 "$out/$quant-server.log"; exit 1; }
  curl -sf --max-time 2 "http://127.0.0.1:$port/v1/models" >/dev/null && break
  sleep 1
done
python3 "$(dirname "$0")/run.py" --url "ws://127.0.0.1:$port/v1/realtime" --label "$quant" "$@" \
  | tee "$out/$quant.jsonl" | python3 "$(dirname "$0")/report.py"
