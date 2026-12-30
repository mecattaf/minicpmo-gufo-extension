# What helped speech on Strix Halo

Run Gufo with its usual queue policy. Keep blocking launches and
speech graph capture off. For detailed pictures see [GPU tile
selection](VIDEO.md#gpu-tile-width-on-strix-halo). The timings below
are **accelerated voice replays**. Use [the paced trials](DUPLEX.md)
for conversational latency.

## The graph experiment

Thanks to Luna for sharing [llama-omni-strix](https://github.com/Amperthorpe/llama-omni-strix).
The [handoff](https://github.com/Amperthorpe/llama-omni-strix/commit/663060c74041db80068b815b15904bc25c065aa6)
proposes a graph and queue experiment. The [code](https://github.com/Amperthorpe/llama-omni-strix/commit/7a1814bc291e00b3d37ab41293af5c2180f146f1)
changes graph warmup, enables more audio paths and adds HIP test support.
The pinned OpenBMB engine already has graph variants and ranged
convolutions. Our package enables integrated GPU selection and the
ROCm registry. We isolated the earlier capture policy in
[an optional experiment](early-capture.patch). It also adds counters on
the actual audio encoder backend. The test keeps the same model, Gufo
bridge, GPU kernels and equality requirements. These results apply to
that change in this stack. We did not benchmark the other author's app.

The control waits for stable graph properties. The experiment captures
a previously seen variant even when properties change, and can recapture
changed variants earlier. Input cache growth makes recapture costly.
For each connection, we counted launches and captures from the end of
the first audio unit through the end of unit 16. The first reading can
include prompt setup. Each capture also counts as a launch.

### Test conditions

On the same Framework Desktop as the [video tests](VIDEO.md), each row
used a fresh instrumented server with three consecutive new WebSockets.
Every client sent the same 16 s counting input as fast as possible.
The client clock starts after connection and session setup. It includes
the complete replay through the clear acknowledgement. No images or
tools were sent. The speech encoder and renderer are active. The vision
encoder is loaded and idle.

- **Replay** is elapsed wall time. Divide it by 16 for wall time per
  input second. Divide by the emitted sample count / 24000 for wall
  time per output second, including any padding. Both measures include
  more than synthesis.
- **First PCM** is the arrival of the first audio buffer in this fast
  replay. It excludes server load and cannot predict the gap after a
  person finishes speaking.
- **Encoder** is the median audio encoder time per unit. **Wave 5** is
  the fifth nonempty speech block. Each table cell is the median across
  three connections. The [raw records](results/realtime) retain all
  runs, including slow first connections. Each timing array contains
  median, nearest-rank p95 and maximum. At 16 samples p95 equals max.

### Results

[Q4](results/realtime/study4.jsonl) and [Q8](results/realtime/study8.jsonl)
each have 36 replays. Within each decoder every row matched the same
input and session hashes, answer text, speech token trace, output sample
count and PCM digest. Q4 generated 293,760 samples, Q8 309,120.
The values in each cell are Q4 / Q8.

| Server | Replay s | First PCM ms | Encoder ms | Wave 5 ms |
| --- | ---: | ---: | ---: | ---: |
| Control | 5.105 / 5.899 | 703 / 804 | 19 / 19 | 144 / 145 |
| Earlier capture | 5.306 / 6.149 | 722 / 852 | 37 / 37 | 144 / 144 |
| Speech graphs | 5.559 / 6.362 | 699 / 802 | 19 / 19 | 584 / 595 |
| Earlier capture + speech graphs | 5.741 / 6.694 | 725 / 941 | 35 / 36 | 569 / 590 |
| Two queues | 5.110 / 5.864 | 701 / 798 | 19 / 19 | 144 / 145 |
| Earlier capture + two queues | 5.313 / 6.214 | 733 / 850 | 37 / 37 | 144 / 144 |
| Blocking | 6.811 / 7.673 | 946 / 1045 | 30 / 30 | 239 / 238 |
| Earlier capture + blocking | 6.848 / 7.722 | 913 / 1012 | 38 / 37 | 239 / 239 |
| Two queues + blocking | 6.827 / 7.830 | 949 / 1055 | 30 / 30 | 240 / 240 |
| Earlier capture + both | 6.864 / 7.932 | 920 / 1057 | 37 / 37 | 240 / 240 |
| Graph variants disabled | 5.075 / 5.837 | 665 / 764 | 19 / 19 | 144 / 144 |
| Control repeat | 5.099 / 5.866 | 700 / 798 | 19 / 19 | 144 / 144 |

For both quantizations, earlier capture raised median encoder captures
from 0 to 15 and launches from 15 to 30. Reuses stayed at 15. Replay
time increased about 4%. Speech graph capture brought back a large
fifth block. A second queue made little difference. Turning variants
off saved about 40 ms on first PCM here, with a much smaller difference
in total time than blocking or capture. We kept the pinned policy.
These are short tests. The slowest first Q8 control replay took
7.216 seconds. Run order, cache state and clock changes can matter.

To check the matched inputs and outputs, then recalculate the medians,
run the following from the extension root.

```bash
python3 bench/compare_backend.py bench/results/realtime/study{4,8}.jsonl
```

### Reproduce

On a disposable copy add `./bench/early-capture.patch` to the end of
the native patch list in [flake.nix](../flake.nix) and rebuild. The
normal package does not apply the experiment. Prepare the
[video fixtures](VIDEO.md#reproduce-the-moving-desktop-comparison).
Use the stock 16 kHz English WAV, an explicit decoder path and the
packaged server on port 19067.

```bash
export MCPMO_APM_GRAPH_STATS=1 MCPMO_PROFILE_UNITS=1 OMNI_SPEECH_BENCH=A
export MCPMO_HIP_GRAPH_WARMUP=0
prefix=study4base
gufo serve asr --model "$model" --minicpmo-voice "$voice" \
  --minicpmo-vision --minicpmo-tts-temperature 0.8 --context 16384 \
  --host 127.0.0.1 --port 19067 >"$prefix.log" 2>&1
```

In another terminal, with the same prefix and from the checkout root,
run the following once per server. Choose a new prefix for each row.

```bash
prefix=study4base
scenes=/tmp/video-scenes
policy=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["system"])' <"$scenes/speech.json")
for n in 1 2 3; do
  python3 bench/socket_replay.py --label "$prefix Q4_K_M" --fixtures "$scenes" \
    --out "$prefix-s$n" --wav --instructions "$policy" --fast --cases video-base
done
python3 bench/backend_study.py --fixtures "$scenes" --require-graphs "$prefix" >"$prefix.jsonl"
```

For Q8 use the matching `Q8_0` label and `study8` prefix. Suffixes
`base` and `base2` use the same settings. The latter is a repeat at
the end of each quant. For `amp*` set `MCPMO_HIP_GRAPH_WARMUP=1`.
Otherwise keep it zero. Unset the following options except as indicated.

| Suffix | Additional process settings |
| --- | --- |
| queue, ampqueue | `GPU_MAX_HW_QUEUES=2` |
| block, ampblock | `HIP_LAUNCH_BLOCKING=1` |
| both, ampboth | Both of the above |
| origgraph, ampgraph | `MCPMO_T2W_GRAPHS=1` |
| novar | `OMNI_O5_CUDA_GRAPH_VARIANTS=0` |

Gufo reported `cap=1` by default and `cap=operator:2` for the
two-queue request. Disabling graph variants still allows ordinary
graph execution. Keep the optional pitch, tile and batch switches
unset for this experiment.

## Pitch prediction

A different test kept the graph policy unchanged. The native pitch
predictor expands identical input data across 512 channels. A
[read-only view](../packaging/README.md#pitch-prediction) can remove
that copy while retaining the same multiplication and row sum.

| Q4 trial | Median waveform ms | Vocoder portion ms | Matches original PCM |
| --- | ---: | ---: | --- |
| Original | 144.85 | 60.89 | yes |
| Broadcast | 138.40 | 54.37 | yes |
| Alternative matrix product | 130.20 | 46.57 | no |
| Original repeat | 144.30 | 60.36 | yes |

Each row covers ten full steady one-second blocks in a single
unpaced replay. All trials produced the same words, speech token
trace and 293,760 samples. The faster matrix product changed PCM.
We excluded that implementation. The broadcast option saves about
6 ms per second of generated speech here. It cannot change the
one-second input clock or fix an interruption by itself.

For the original and broadcast paths, repeat the counting case
above once per fresh normal server, with `OMNI_PHASE_TRACE=1`
and `OMNI_SPEECH_BENCH=A`. Save `PREFIX.log` and use
`--out PREFIX-low`. Set `MCPMO_F0_BROADCAST=1` on the second
server only. Run `python3 bench/compare_vocoder.py PREFIX1 PREFIX2`.
[Recorded trials](results/realtime/f0.jsonl) include the excluded path.
