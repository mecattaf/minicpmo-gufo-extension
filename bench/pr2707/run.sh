#!/usr/bin/env bash
# On strix-coordinator: runtime-test --allow-gpu ... bash run.sh Q4_K_M out.jsonl
set -eu
W=/tmp/mcpmo-work; quant=$1; out=$2; shift 2
export PYTHONPATH=/nix/store/by107cd2x9rx90ckr00svbyvf67dlsmk-python3.14-websockets-16.1/lib/python3.14/site-packages
export GUFO_EXTENSIONS_DIR=/tmp/gufo-2707-modules OMNI_O5_REQUIRE_PROMPT_CACHE=1 OMNI_O5_FC_WINDOW=0 MCPMO_PROFILE_UNITS=1
port=19077; log=${out%.jsonl}.log
/tmp/gufo-2707-sdk/bin/gufo serve asr --model $W/models/MiniCPM-o-5_5-$quant.gguf --minicpmo-tts-temperature 0.8 \
  --minicpmo-voice $W/models/assets/ref_audio_en_16k.wav --context 8192 --host 127.0.0.1 --port $port >"$log" 2>&1 &
server=$!; trap 'kill -TERM $server 2>/dev/null; wait $server || true' EXIT
for i in $(seq 300); do kill -0 $server || { tail -20 "$log"; exit 1; }; curl -sf --max-time 2 http://127.0.0.1:$port/v1/models >/dev/null && break; sleep 1; done
fn="You are a concise English voice assistant. Use get_weather once for a weather request. Answer other questions while waiting. Follow the latest user correction."
python3 "$(dirname "$0")/probe.py" --url ws://127.0.0.1:$port/v1/realtime --label "$quant" --count $W/mixed-fixtures/count-normal/input.s16le \
  --request ${WAV_DIR:-$W/fc-proof/frames}/request.wav --instructions "$fn" "$@" >>"$out" || { tail -20 "$log"; exit 1; }
