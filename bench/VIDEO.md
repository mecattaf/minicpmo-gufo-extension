# Vision on a continuous microphone clock

The client can attach one picture to each second of audio. The maximum
input cadence is 1 fps. At 0.5 fps a frame arrives every second unit.
At 0.25 fps it arrives every fourth unit. The microphone still sends
50 packets per second, including silence. A screen and a camera share
that single picture slot. Compose them or choose which source to update.

## Three different rates

- **Visual tokens per second of input** are the sum of packed visual
  embeddings divided by the duration of the synthetic caller. For fixed
  tiling this is tokens per picture times pictures per second.
- **Prefill tokens/s** divide the native count of multi-token evaluations
  by their evaluation time. Audio, visual embeddings, text and control
  tokens can be processed together. The vision encoder has a separate
  cost. Compressed positions can differ from occupied cache cells.
- **Decode tokens/s** divide all single-token evaluations, including
  control tokens, by the time spent in those evaluations. The model
  can decode quickly while the conversation falls behind in prefill.

For realtime use, inspect the **end lag** from each input boundary to
the final response or the processed receipt for a silent step. Repeated
growth means a backlog. A single high-detail frame can temporarily
exceed a second and recover on subsequent audio-only units. Averages
can conceal this. Also check the first audible signal, stale playback
and whether the answer is right. The [socket timing comparison](TRANSPORT.md)
uses the same captures to separate queued inference from time outside
the native timer.

## Reproduce the moving desktop comparison

Use [the packaged server](../README.md#realtime-websocket) with context
16,384, `--minicpmo-vision`, `--minicpmo-max-slices 6` and the environment
variable `MCPMO_PROFILE_UNITS=1`. Capture stderr from a fresh server
for each pass. Do not share server logs. The report reads the counters
and verifies the synthetic client waveform. Run from the extension root
with the [socket dependencies](socket_README.md).

```bash
python3 bench/mixed.py /tmp/mixed-input
python3 bench/video_sweep.py /tmp/mixed-input /tmp/video-scenes
policy=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["system"])' </tmp/video-scenes/speech.json)
python3 bench/socket_replay.py --fixtures /tmp/video-scenes --out vid4 --wav \
  --instructions "$policy" --label "Q4_K_M" --cases video-base video-360-1 \
  video-540-1 video-720-1 video-1080-1 video-1080-2 video-1080-4 video-720-2 video-720-4
python3 bench/video_report.py vid4 vid4.log --order video >vid4.jsonl
```

With Q8_0, reverse the nine cases, change the label and paths and use
`--order reverse`. For the default-detail pair, omit the server's
`--minicpmo-max-slices`, use just `video-540-1 video-1080-1` in that
order for both decoders and report with `--order low`. Do not reuse
a server log across passes or silently reorder cases.

A moving cursor and graph cover the same synthetic editor at 360p,
540p, 720p and 1080p. The input is the same spoken counting request
on every run. Silence replaces the correction after seven seconds.
All 16 images at each resolution have different pixels. Half- and
quarter-rate runs subsample those exact files. Each point covers
16 seconds and one synthetic caller. These short trials test processing
and speech under visual load. They do not measure screen-reading accuracy.

## One detailed picture in the same conversation

Start a fresh server with `OMNI_SLICE_CAP=6` and `--minicpmo-vision`,
leaving the default request at one. Use the same mixed fixtures.

```bash
python3 bench/detail_session.py --label Q4_K_M --fixtures /tmp/mixed-input \
  --out inspection-q4 --mode audio
```

Repeat for Q8_0 and in text mode. The test rejects out-of-policy
requests before sending any microphone input. It changes the slice
request on identical pixels, presents a tight crop, skips a frame,
and changes the desktop. Inspect the literal answers to both questions
against 7284 and 5932. The receipt gives the requested maximum.
The vision log gives actual chunks. They can differ. The client
reports a gap to first signal. Inspect the spoken words separately.

Both decoders returned **7284** then **5932** with native speech paced
and with text output accelerated. The first question followed several
views and a crop. The second followed the screen change. This tests
whether the model updates its answer in one conversation. Use the
isolated [desktop tests](DUPLEX.md) to compare detail settings.

| Decoder | First full ID in caption | Changed ID in caption | Units over one second late |
| --- | ---: | ---: | ---: |
| Q4 | 1,296 ms | 2,280 ms | 3 / 38 |
| Q8 | 1,359 ms | 1,364 ms | 3 / 38 |

Times run from the final active caller sample to the text delta
completing the expected digits. First audio began between 157 ms before
and 32 ms after the caller stopped. A spoken introduction to a number
can overlap the question. Use the caption times to judge when the
information first became available to the client.

The [verification script](detail_report.py) matched each native log to
the socket traces. Only unit 3 reused the encoded picture. Changing the
cap on identical pixels forced a new encoding. The detailed frame used
seven chunks with 444 visual tokens, the overview and crop one chunk
with 66. Reuse saves encoder work. The native engine still processes the
visual embeddings again in the new unit.

[Q4 receipts](results/realtime/frames4.jsonl) ·
[Q8 receipts](results/realtime/frames8.jsonl)

## What keeps up on Strix Halo

**Start with one slice at 1 fps.** To read small text, try a crop before
asking for extra detail. A 1920 × 1080 source at one slice had no late
units on either decoder. Each detailed frame at the same resolution used
almost seven times as many visual tokens. The cost follows the actual
tiles more closely than the incoming pixel dimensions.

These are 22 paced runs on Gufo 0.45.0 and gfx1151. Each pair is Q4_K_M
then Q8_0. The step is the mean across all 16 units in that run. Final
lag measures backlog plus processing time on the last unit. Late counts
use the one-second threshold. A single trial per configuration cannot
establish tail percentiles for production use.

| Input | Max slices | fps | Visual tokens per input second | Decode tok/s | Step ms | Final lag ms | Late units |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Voice only | – | 0 | 0 | 54.9 / 42.6 | 325 / 368 | 84 / 340 | 0 / 0 |
| 360p | 6 | 1 | 194 | 41.3 / 33.7 | 867 / 853 | 654 / 630 | 8 / 4 |
| 540p | 6 | 1 | 194 | 41.2 / 32.7 | 862 / 871 | 658 / 642 | 4 / 4 |
| 720p | 6 | 1 | 444 | 32.3 / 27.1 | 1649 / 1583 | 11404 / 10342 | 16 / 16 |
| 1080p | 6 | 1 | 444 | 32.7 / 28.9 | 1663 / 1561 | 11617 / 9999 | 16 / 16 |
| 1080p | 6 | 0.5 | 222 | 44.2 / 35.6 | 967 / 940 | 1321 / 1041 | 14 / 14 |
| 1080p | 6 | 0.25 | 111 | 45.5 / 36.7 | 614 / 680 | 82 / 102 | 7 / 6 |
| 720p | 6 | 0.5 | 222 | 44.4 / 35.8 | 955 / 962 | 1179 / 1291 | 14 / 14 |
| 720p | 6 | 0.25 | 111 | 45.6 / 36.9 | 623 / 658 | 84 / 103 | 7 / 7 |
| 540p | 1 | 1 | 66 | 51.1 / 39.1 | 491 / 551 | 277 / 273 | 0 / 0 |
| 1080p | 1 | 1 | 66 | 50.9 / 39.5 | 486 / 527 | 274 / 348 | 0 / 0 |

With a 6-slice ceiling, 360p and 540p used 194 visual tokens per
frame. At 720p and 1080p that rose to 444. Delivering one of the larger
pictures every four seconds lets the stream catch up. Six or seven
intermediate units still exceeded the deadline. Avoid treating low final
lag as proof of smooth playback.

[Q4 high detail](results/realtime/vid4.jsonl) ·
[Q8 high detail](results/realtime/vid8.jsonl) ·
[Q4 ordinary detail](results/realtime/low4.jsonl) ·
[Q8 ordinary detail](results/realtime/low8.jsonl)

Use `--fixtures /tmp/video-scenes --build BUILD_ID` on each report
command to check the source images, policy and microphone and record
the package label. The published rows use `e8app`, the test build
with per-picture receipts and the pinned native driver.

### Comparisons with Apple hardware

[CPM-DIVE’s default client](https://github.com/yangzhanyu1994/CPM-DIVE/blob/450fa0259a583bf8fafef5a2b7eb9e609598dcc7/Sources/CPMDiveProviders/Speech/MiniCPMRealtimeProtocol.swift#L284-L286)
uses a hosted WebSocket and a two-slice default. Its
[30 fps demonstration](https://github.com/yangzhanyu1994/CPM-DIVE/releases/tag/v0.1.2)
uses separate local motion tracking. Its useful precedent is the
[single-slot image refresh](https://github.com/yangzhanyu1994/CPM-DIVE/blob/450fa0259a583bf8fafef5a2b7eb9e609598dcc7/README.md#L88),
which lets microphone input keep running while a screen grab is slow.
[OpenBMB’s M4 iPad result](https://github.com/OpenBMB/MiniCPM-o/blob/main/docs/minicpm_o5dot5_en.md)
reports 880 ms p95 decision latency with device-specific expert scheduling
and quantization. It gives no matching 444-token desktop run with these
English samples, decoder weights and timing boundaries.

## Larger native prefill batches for detailed pictures

The packaged build accepts `MCPMO_VISION_UBATCH=256` or `512` before
starting Gufo. This raises the cap on embeddings processed together by
the native decoder. Other values keep the normal 128 cap in ordinary
duplex. Tool sessions have a separate native setting and ignore this
option. This does not change picture resolution or the microphone clock.

We replayed the same six-slice 1080p fixtures at 512, one 16-second
pass each. Q4_K_M comes first in every pair. Compare to the table above.

| fps | Prefill tok/s | Decode tok/s | Mean step ms | Final lag ms | Late units |
| --- | ---: | ---: | ---: | ---: | ---: |
| 1 | 884 / 820 | 38.1 / 30.4 | 1103 / 1288 | 3204 / 5881 | 13 / 14 |
| 0.5 | 862 / 921 | 44.4 / 36.1 | 707 / 707 | 296 / 285 | 6 / 6 |
| 0.25 | 731 / 789 | 47.3 / 37.2 | 525 / 538 | 93 / 103 | 4 / 3 |

At 1 fps this reduced final backlog substantially, but both still
fell behind. At half rate each decoder recovered before the end yet
six units each were late. Use this for bursts of detail. Keep the
single-slice setting for routine conversation. Prefill counts reflect
these mixed inputs, including audio. Changing work per evaluation
can move the throughput number independently of visible latency.

For a separate check, replaying the 1 fps plan through the native
driver with the Gufo core linked directly gave mean unit times of
1669 / 1545 ms at 128 and 1123 / 1111 ms at 512. Q4 at 256 took
1308 ms. The high cost survives removing the socket. Concurrent host
load and sampling can vary, so avoid attributing the difference
between individual runs to one layer.

To repeat the socket check set the variable to 512, start a fresh
server for each model, and use the same command as above with
`--cases video-1080-1 video-1080-2 video-1080-4`. Pass
`--order batch --fixtures /tmp/video-scenes` to video_report.py.
See the [Q4 traces](results/realtime/batch4.jsonl) and
[Q8 traces](results/realtime/batch8.jsonl).

## GPU tile width on Strix Halo

In a separate run we kept the 512 batch cap and measured one additional
change. The decoder sends each token to eight of its 256 experts.
Roughly 15 rows reach an average expert in a 478-token batch. A smaller
matrix tile can reduce work on mostly empty tiles. This follows the
[Gufo Qwen4 approach](../packaging/README.md#kernel-selection) while
retaining the GGML prefill kernel. It only changes a supported tile
width on the matching gfx1151 route.

Same-build runs with six slices, 1080p, 1 fps. Each row represents
one 16-second replay. All runs used the same microphone, instructions
and exact image bytes. Within each decoder the PCM hashes, text,
token counts and context measurements matched across the tested
widths. This is a regression check for this fixture only.

| Decoder | Tile | Prefill tok/s | Decode tok/s | Mean step ms | Final lag ms |
| --- | ---: | ---: | ---: | ---: | ---: |
| Q4 | [Auto](results/realtime/tile4-0.jsonl) | 887 | 38.0 | 1102 | 3190 |
| Q4 | [16](results/realtime/tile4-16.jsonl) | 1230 | 37.8 | 963 | 1282 |
| Q4 | [32](results/realtime/tile4-32.jsonl) | 1179 | 39.0 | 996 | 1660 |
| Q4 | [48](results/realtime/tile4-48.jsonl) | 1174 | 38.4 | 971 | 1473 |
| Q8 | [Auto](results/realtime/tile8-0.jsonl) | 987 | 29.7 | 1095 | 3227 |
| Q8 | [16](results/realtime/tile8-16.jsonl) | 1201 | 30.0 | 1007 | 2071 |
| Q8 | [32](results/realtime/tile8-32.jsonl) | 1113 | 30.0 | 1050 | 2522 |

**Try `MCPMO_MOE_TILE=16 MCPMO_VISION_UBATCH=512` for repeated
high-detail inputs.** Prefill throughput rose 38.7% on Q4 and 21.7%
on Q8 compared with each fresh auto control. Q4's mean fell below a
second but speech still came in bursts. All seven runs had 13 late
units. The earlier Q8 batch sweep included a 3.56 s step. Comparing
against that run would overstate this improvement. Keep using crops
or fewer detailed frames for live conversation.

Start a fresh Gufo process per row. Use the same policy and server
settings as in the sweep, the 512 cap, and leave `MCPMO_MOE_TILE`
unset for auto. For a tuned run verify the `[mcpmo-mmq]` marker
in the log. Replay only `--cases video-1080-1` and use
`video_report.py` with `--order tile --fixtures /tmp/video-scenes`.
To check matched outputs and compute differences from saved reports,
run the following from the extension root.

```bash
cd bench/results/realtime
python3 ../../compare_tiles.py tile4-0.jsonl tile4-16.jsonl tile4-32.jsonl tile4-48.jsonl
python3 ../../compare_tiles.py tile8-0.jsonl tile8-16.jsonl tile8-32.jsonl
```

## Combined detailed settings

With `MCPMO_VISION_UBATCH=512 MCPMO_MOE_TILE=16 MCPMO_F0_BROADCAST=1`,
repeat the batch sweep above. These are new paced runs, with one trial
per point. All six PCM digests matched their earlier 512 batch runs at
the same quant and cadence. Several settings changed, so the table
measures the combination. See [the audio trials](BACKEND.md) for a
separate test of the speech renderer.

| Model | 1080p fps | Mixed prefill tok/s | Decode tok/s | Mean step ms | Final lag ms | Late units / 16 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [Q4](results/realtime/combine4.jsonl) | 1 | 1240 | 38.0 | 945 | 1117 | 13 |
| Q4 | 0.5 | 1164 | 44.2 | 630 | 138 | 6 |
| Q4 | 0.25 | 1006 | 46.0 | 464 | 84 | 3 |
| [Q8](results/realtime/combine8.jsonl) | 1 | 1166 | 30.1 | 1020 | 2221 | 13 |
| Q8 | 0.5 | 1074 | 35.7 | 669 | 193 | 6 |
| Q8 | 0.25 | 878 | 37.0 | 523 | 103 | 3 |

At 1 fps, late replies accumulated while the model spoke. At 0.5 fps
both caught up, but a player with no reserve still had within-turn
gaps of up to 549 ms on Q4 and 572 ms on Q8. Even a quarter of a
frame per second can stall an individual word. Send a crop or use
occasional detail when the user can tolerate a pause.

### Reading the logs

Use the synchronized `[mcpmo-unit]` evaluation counters. The native
`[prof] llm prefill` call can return while the GPU is still busy. On
the first detailed Q4 unit above, the call took 13.3 ms and the
synchronized evaluation took 348.5 ms. The model evaluated 475 inputs
(444 visual, 10 audio and 21 other tokens) while positions advanced
by 44. A forced listen decision can precede GPU completion. For client
latency use the completion time, including the final response for
speaking units.
