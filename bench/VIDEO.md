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
and whether the answer is right.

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
