# Strix Halo replay

For the newer packaged speech projection, startup controls, matched
caller trials and no-cue tests, see [Turn taking on Strix Halo](TURNS.md).
The following runs document the initial implementation.

Tested 2026-12-30 on a Framework Desktop, Radeon 8060S (gfx1151), 128 GB
shared memory, Linux x86-64, ROCm 10.1. Gufo v0.45.0 with the continuous
voice patch, SDK-built module, native Release build with GGML_NATIVE enabled.
The Nix package uses portable CPU code. These are measurements of a single
synthetic caller and English reference voice. They do not measure other
speakers or long conversations.

## Counting

The caller asks the model to count slowly through ten, then sends silence.
The two quants share the audio encoder, speech decoder and five-step
Token2Wav stack. Both counted through ten in every replay. Q8 spoke faster
and acknowledged the caller before counting. Q4 took 9.28 seconds of speech
and Q8 took 5.92 seconds. The speech durations reflect different pacing.

| Run | LLM decode tok/s | First buffer ms after WAV | Unit p95 ms | Units >1 s / 17 |
| --- | ---: | ---: | ---: | ---: |
| Q4 | 31.94 | 1211 | 1510 | 3 |
| Q4 b | 51.98 | 599 | 964 | 0 |
| Q4 c | 51.95 | 600 | 959 | 0 |
| Q8 | 40.46 | 645 | 975 | 0 |
| Q8 b | 37.85 | 855 | 1051 | 1 |
| Q8 c | 41.10 | 646 | 1028 | 1 |
| Q4 off | 51.24 | 595 | 964 | 0 |
| Q4 off b | 51.32 | 594 | 962 | 0 |
| Q8 off | 41.54 | 634 | 1034 | 1 |
| Q8 off b | 41.13 | 639 | 1037 | 1 |

The first six rows use the Gufo Qwen4 expert paths. Median per-run rates
are 51.95 and 40.46 tok/s. Median first audio buffer is 600 and 646 ms.
Q4 is the starting choice for interactive use. The slow first Q4 run
matters for tail latency. Neither variant consistently finishes every
one-second unit in time. Keep listening during output.

The last four rows set `MCPMO_DISABLE_GUFO_MMQ=1` for a GGML control.
The Qwen4 dispatch ran on both models. It gave a small change in steady
Q4 decode and did not establish an end-to-end speedup. Run order was
4, 8, 8 off, 4 off, 4 off b, 8 off b, 8 b, 4 b, 4 c, 8 c.
No fixed GPU clock or power limit was imposed.

Each folder under [results](results) has the per-unit JSONL and a summary.
The counts (30 for Q4 and 34 for Q8) are llama.cpp single-token evaluations
including control tokens, divided by their own evaluation time for tok/s.
This excludes multi-token prefill and speech generation. `total_ms` includes
the audio path through PCM availability. With 17 samples, nearest-rank p95
is the maximum. First buffer time is when the reader sees an output buffer with
absolute peak at least 256, relative to the end of the 4.902 s WAV.
It excludes model initialization, sound-device buffering and network delay.

## Interruptions and WebSocket

The second utterance starts eight seconds into the call. The original CLI
[Q4 interruption](results/interrupt4/units.jsonl) stopped at five and
answered Paris. Its negative first-audio offset is expected because the
caller file includes both utterances. The model spoke before the second
utterance ended.

The [release WebSocket](results/ws0.txt) counted through ten. On patched
main at a8c1d609, [Q4](results/ws-main.txt) stopped at four and
[Q8](results/ws-main8.txt) at seven. Both answered Paris. These checks ran
during compilation and use a 24 kHz input path. Compare the table above for
latency. Each socket first rejected two manual turns and an odd byte of PCM,
then accepted valid 100 ms appends on the same connection.

## Reproduce

From the repository root with the packaged Gufo on PATH, set `weights`
to the directory from [model preparation](../models/README.md). Generate
fixtures with espeak-ng (1.52.0.1, 2025-09-09 snapshot) and FFmpeg.
The input SHA-256 for caller16.wav was
`15b8d0692e14cdd72fd3cd02b443be9ddfb615863cd13735c16389b62e5a5589`.

```bash
mkdir /tmp/duplex-fixtures
script=$PWD/bench/fixtures.sh
(cd /tmp/duplex-fixtures && "$script")
for q in Q4_K_M Q8_0; do
  python3 bench/replay.py --model "$weights/MiniCPM-o-5_5-$q.gguf" \
    --voice "$weights/assets/ref_audio_en_16k.wav" \
    --input /tmp/duplex-fixtures/caller16.wav --output "/tmp/replay-$q"
done
```

Replay directories must be new. Use `overlap.wav` to interrupt via the
CLI. To test a running server, use Python with websockets 16.1.

```bash
python3 bench/realtime.py --input /tmp/duplex-fixtures/overlap24.wav \
  --output /tmp/answer.wav
```

The client fails on unexpected protocol errors, failed responses or missing
speech. Inspect the transcript and listen to the answer for content.

## Fifth speech chunk

The native profiler reported a Token2Wav spike on the fifth chunk that
produced audio in all ten counting runs above. In Q8 b, two consecutive
units each generated seven LLM tokens. Decision time changed from 262 to
264 ms while the whole unit rose from 594 to 1,051 ms. The corresponding
Token2Wav calls rose from 153 to 613 ms.

We compared the pinned native session with and without graph capture
for just the speech renderer, using the same ROCm libraries and WAV
file input. This is a separate, unpaced experiment. Twelve runs, three
per combination. [Raw profile times and WAV hashes](results/token2wav.json).

| Median fifth nonempty Token2Wav feed | Capture on | Capture off |
| --- | ---: | ---: |
| Q4_K_M | 943 ms | 187 ms |
| Q8_0 | 583 ms | 146 ms |

The WAV was byte-identical across all six runs for each quant. The fifth
feed was faster with capture disabled in each pair. The magnitude varies
with system load, especially during the last repeats when a build was
running. These numbers measure one speech-stage call. They do not predict
an equal change in response onset. Long sessions may benefit from graph
reuse. The short-utterance configuration now disables capture in the
Token2Wav session. All language-model optimizations remain enabled.

To repeat, use the [recorded request command](../README.md#talk) with
`caller16.wav` and capture stderr. Compare the fifth `[prof] t2w` line
with nonzero audio duration in fresh processes, with and without
`MCPMO_T2W_GRAPHS=1`. Repetition A ran off Q4, off Q8, on Q4, on Q8.
B ran on then off for Q4 and then for Q8. C ran off then on for Q8 and
then for Q4.
