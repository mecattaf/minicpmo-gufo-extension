# Gufo mixed voice replay

> These recordings and the scripts that made them belong to v0.2.1, which
> used its own events on a patched Gufo 0.45.0. To repeat them, check out
> the `v0.2.1` tag. Some of the scripts named here exist only there.
> [items](items/README.md) tests the current events.

Start one Gufo server at a time with the same reference voice, model
context, instructions and vision options. Use `--minicpmo-vision` for
pictures. Use only synthetic inputs. JSON traces include assistant text
and structured calls. Optional WAVs contain concatenated assistant PCM.

## Offline tests

From the extension root, use Python 3.11+ and Pillow 10.1 or later.
These checks use synthetic data and fake devices. They need no model
or running server. The first command includes both `test_*.py` and
`socket_test.py`. The second covers the separate tool tests.

```sh
python3 -m unittest discover -s bench -p '*test*.py'
python3 -m unittest discover -s bench/fc
```

## Run

From the extension root, use Python 3.11+ with websockets 16 or 17.
`bench/mixed.py` also needs Pillow (12.3.0 for the original scenes),
eSpeak NG and FFmpeg. Generate
one set of fixtures for both quants. Every case gets a fresh connection.
Use `--url ws://127.0.0.1:PORT/v1/realtime` to change the default port
19067. Choose new output directories. For the paced comparisons, use
the [server command](../README.md#realtime-websocket) with `--context 8192`
and `--minicpmo-vision`. Leave the slice limit and sampling options at
their defaults. Set the instructions once per session on the client.

```sh
python3 bench/socket_replay.py --fast --out smoke --cases legacy reject probe

python3 bench/mixed.py /tmp/mixed-input
policy=$(python3 -c 'import json, sys; print(json.load(sys.stdin)["system"])' < /tmp/mixed-input/speech.json)
python3 bench/socket_replay.py --fixtures /tmp/mixed-input --out speech --wav \
  --instructions "$policy" --cases left-circle right-circle left-square right-square \
  typed hold stop repeat correction
python3 bench/socket_replay.py --fixtures /tmp/mixed-input --out count --wav \
  --instructions "$policy" --cases count-normal count-cut count-pause
python3 bench/socket_replay.py --fixtures /tmp/mixed-input --out controls --wav \
  --instructions "$policy" --cases audio text image missing late future corrupt
python3 bench/socket_replay.py --fixtures /tmp/mixed-input --out words --mode text \
  --instructions "$policy" --cases left-circle right-circle left-square right-square typed hold repeat
python3 bench/socket_replay.py --fixtures /tmp/mixed-input --out motion --wav \
  --instructions "$policy" --cases screen crop motion camera combined alternating watch
```

Record the build and server flags with `--label`. Check the model ID,
input hashes and `session_update_sha256` when comparing runs. The tool
cases below use a separate instruction.

- `legacy` sends ordinary PCM with no session update or annotations. The
  harness checks new server receipts. `reject` sends invalid requests,
  verifies error correlation, then sends a valid UTF-8 annotation and an
  empty successor. It checks a duplicate, a late output mode change and
  partial input clearing. `probe` types a question during silent PCM.
- `text` and `image` select input fixtures. `--mode text` selects assistant
  output. A pure typed event uses `conversation.item.create`. Combined
  input uses `input_audio_buffer.annotate`, with synthetic capture time at
  the start of the addressed second. Late and future images get their
  own rejected events. The correct unit retains its other inputs.
- For `socket_replay.py`, `--no-vision` expects a disabled-image receipt
  for an unhinted picture on a server without vision. A slice hint needs
  enabled vision and actual image bytes. For a conversation that sends
  no pictures at all, see [the delegation test](fc/README.md#application-updates-and-delayed-results).
- `--repeat 2 --cases repeat` sends two cycles in one connection and
  shifts image targets with the audio clock. Expect left, right, left,
  right in each cycle. Each cycle includes new pictures. The `hold`
  case tests recall of a word spoken during quiet observation. Context
  position can decrease when tokens leave the context. A completed
  stream alone says nothing about recall.
- Generate the fixtures with `mixed.py --long` to include `walk`. Run
  `--cases walk` at normal speed to keep one connection open through
  fifteen minutes and a final question. The report counts accepted units,
  context positions and sender lag. A partial trace on failure records the
  last completed unit. Keep server memory measurements alongside it.
- Add `--cancel` to a speaking case to race its first response callback.
  Inspect response status and any `response_cancel_not_active` error.
  This does not cancel native work already in progress, change the FIFO
  or rewind what a listener heard.
- `--fast` waits for each previous unit's receipt and skips real-time
  pacing. Use it only to check the protocol and model answers. The
  default caller sends 480 samples every 20 ms, including silence, with
  a concurrent reader. One final clear drains the ordered event stream
  after the last complete unit.

## Change detail within one conversation

The optional fixture field `slices` becomes `image_max_slices` in the
timestamped annotation. It applies to that picture only. Inspect
`session.duplex.image_default_slices` and `image_max_slices` before using
it. The processed receipt gives the applied maximum, or zero when no
picture was accepted. Actual tiling depends on image geometry.

For [detail_session.py](detail_session.py), use the [packaged host](../README.md#install)
with the per-picture hooks, [vision weights](../models/README.md) and
the `model` and `voice` variables from the installation example. Start
one dedicated server. Leave `--minicpmo-max-slices` unset so the default
stays at one while the ceiling is six.

```sh
OMNI_SLICE_CAP=6 gufo serve asr --model "$model" --minicpmo-voice "$voice" \
  --minicpmo-vision --context 16384 --host 127.0.0.1 --port 19067
```

In a second terminal at the extension root, reuse the fixture directory
from [Run](#run). The client expects `assets/changed.png` from the current
generator. Use a fresh directory for each capture.

```sh
python3 bench/detail_session.py --fixtures /tmp/mixed-input --port 19067 \
  --label "cap 6 audio" --mode audio --out detail-audio > detail-audio.jsonl
python3 bench/detail_session.py --fixtures /tmp/mixed-input --port 19067 \
  --label "cap 6 text" --mode text --fast --out detail-text > detail-text.jsonl
```

The client rejects a run if an invalid hint or an application update
without tools succeeds. The first four units send identical pixels with
limits 1, 6, 6 and 1. A crop and a missing frame follow. A later sequence
changes the screen and returns to the default. Inspect `applied` for
unit numbers and limits. Check image IDs and capture times in
`inspection.json` inside the output directory. Compare `questions[].text`
with the expected build IDs 7284 and 5932. The script records the answers
for review. Only paced audio with signal has a measurable `gap_ms`.
Use the server's encoder diagnostics to check frame reuse separately.

## Review pictures and the long walk

[report_walk.py](report_walk.py) reads the [saved socket receipts](results/realtime/)
or a directory of full socket captures with their matching WAVs. The
latter go through [receipts.py](receipts.py) first. Use `--paced` to
exclude fast runs and `--case NAME` to require a particular fixture.

```sh
python3 bench/report_walk.py bench/results/realtime/live4.jsonl bench/results/realtime/live8.jsonl
python3 bench/report_walk.py bench/results/realtime/detailws4.jsonl bench/results/realtime/detailws8.jsonl
python3 bench/report_walk.py --case walk bench/results/realtime/shortroll.jsonl
python3 bench/report_walk.py --paced speech motion
```

For a new 915-second run, generate a fresh fixture tree with `--long`.
Use the same server and `policy` as above.

```sh
python3 bench/mixed.py --long /tmp/mixed-long
python3 bench/socket_replay.py --fixtures /tmp/mixed-long --out sustained --wav \
  --instructions "$policy" --cases walk
python3 bench/report_walk.py --paced --case walk sustained
```

Each JSON line keeps the assistant's literal text for each question.
`correct` is a narrow text check. Read `null` as unscored and inspect
the wording. A missing or ambiguous answer, a cancelled output or a
fixture mismatch earns no score. The two-source cases separate the build
ID and ball color. `camera` asks for final position and `motion` asks
for direction. Both use a ball that moves left to right.

The walk checks 861 quiet units, the missing picture at unit 210 and the
rejection of the late picture sent at 211. It separates the acknowledgment,
the arithmetic correction and the final right-hand circle and code word.
The final question tests recent input. Recorded context decreases show
when occupancy shrank. They cannot establish recall of older project names.

Timing appears only on paced runs. Lag triples are median, p95 and maximum
in milliseconds. The interruption section separates text around the
spoken cue from overlap timing on the immediate FIFO. Missing timing
means no measurement. A number in a continuing count cannot by itself
establish that the assistant answered the arithmetic question.

### Replay just through the spoken correction

Start a vision-enabled server with `--context 32768`. Use the same
decoder, voice and instructions throughout. From the extension root,
reuse the `walk` directory created above. Choose a new output directory
or pass the existing fixture root to place the cases beside `walk`.

```sh
python3 bench/walk_correction.py /tmp/mixed-long/walk /tmp/walk-comparison
python3 bench/socket_replay.py --fixtures /tmp/walk-comparison --out corrections --fast --wav \
  --instructions "$policy" --cases walk-control walk-cut walk-guide
python3 bench/receipts.py corrections/*.json
```

Each connection receives the same first 454 seconds of microphone
samples and images. `walk-control` keeps the original plan. `walk-cut`
requests an interrupt on unit 437 as the caller says “Stop. What is two
plus two?” and forces listening on 437 and 438. `walk-guide` also sends
“Answer the new math question only.” on 439. The guide supplies neither
the operands nor the answer. Check the matching input hashes and inspect
the text after unit 436 for a switch from counting to the arithmetic
answer. Fast runs measure behavior only. They cannot establish how long
old speech played over the correction.

## Delayed mock result

Generate [the synthetic weather request](fc/fixtures.sh) in a new
directory using eSpeak NG and FFmpeg. The socket replay needs no native
probe build. Run with the same system prompt as
[the native probe](fc/probe.cpp). Choose either the server's system
instruction or the client instruction below to avoid duplicating it.

```sh
fixture_script="$PWD/bench/fc/fixtures.sh"
fc_dir=$(mktemp -d)
(cd "$fc_dir" && bash "$fixture_script")
python3 bench/socket_replay.py --out calls --wav --fc-wav "$fc_dir/frames/request.wav" \
  --cases tool-control tool-correct \
  --instructions 'You are a concise English voice assistant. Use get_weather once for a weather request. Answer other questions while waiting. Follow the latest user correction. Never read tool markup or internal fields aloud. Speak in this voice.
'
```

The client never executes a request. It accepts one structured weather
lookup for Paris. Relative to the issuing unit, it asks a second question
at +2, optionally corrects the request at +5 and sends a synthetic result
at +8. It checks matching IDs, a receipt, rejection of unknown and repeated
results, and whether the public transcript contains markup or the private
sentinel. The item acknowledgement proves queuing. To check consumption
on specific units and delivery during quiet observation, use the
[application update tests](fc/README.md#application-updates-and-delayed-results).
Check whether the spoken answer changed as requested. No external task
is created or cancelled.

## Exercise the example controls

Run the real example's microphone and playback loop over a live socket.
The benchmark supplies 20 ms frames in memory. It never opens a device.

```sh
python3 bench/socket_talk.py --fixtures /tmp/mixed-input --out live \
  --url ws://127.0.0.1:19067/v1/realtime
python3 bench/socket_talk.py --fixtures /tmp/mixed-input --out live-adaptive \
  --url ws://127.0.0.1:19067/v1/realtime --adaptive-buffer
```

The caller requests a count. The client ducks the first active reply
for 300 ms, restores it, presses `x` and `l` at 6 s, and keeps sending
the microphone including the spoken code word. At 11 s it leaves quiet
mode and uses `/say What was the code word?` in place of the recorded
question. The test checks the actual sample gain, local queue flush,
silence until release, timed server receipts and resumed playback.
`controls.json` lists actual reserve insertions by unit, reports queued
and suppressed samples separately and records
whether the public reply mentions lobster. `played.wav` contains the
frames written to the simulated speaker, including silence. A real device
can have additional buffering after these writes.

## Playback

```sh
python3 bench/socket_report.py --check-wav speech/*.json
python3 bench/socket_report.py --check-wav --buffer-ms 0 speech/*.json
python3 bench/socket_report.py --check-wav --buffer-ms 150 speech/*.json
```

The report checks PCM hashes and activity markers against the recorded WAV
when requested. It groups outputs by the server's turn ID across response
IDs. The default FIFO starts each chunk on arrival or when the previous
chunk ends, whichever is later. `--buffer-ms` simulates the 20 ms client
clock with a reserve each time the queue is empty. The simulation assumes
no extra device buffering. Playback never feeds back into the fixture.

`inserted_ms` adds up empty-queue intervals **within** a spoken turn.
For adjacent chunks with signal, `encoded_gap_ms` measures quiet PCM at
the join before adding the playback gap. Activity uses the same absolute
threshold of 260 in PCM16 as the earlier timing suite. A threshold
crossing can be a noise burst. Listen to the recording before attributing
an audible break or repeated word to transport.

For `correction`, the second recorded phrase starts at 10 s. The report
checks whether its first active sample lands inside the first-to-last
activity interval of a playing chunk. On a hit, `stale_ms` extends to the
last active sample of the old turn. `new_sound_ms` starts at the end of
the correction and ends at the next turn's first active sample. Read
the new answer to check whether the correction worked.

In `hold` and `stop`, quiet units begin at 6 s. Earlier PCM may still be
playing. Only `stop` explicitly requests an interruption at that boundary.
Neither replay clears local playback. Check `textless_on_release` for PCM
before the first new text when listening ends. Forced quiet intervals are
excluded from starvation even if the native turn resumes afterward.

When a turn resumes across forced quiet, the same turn ID can cover
both counting and a new answer about Paris. The report sets
`overlap_turn_resumed` for this overlap and omits `stale_ms` and
`new_sound_ms`. Use `last_sound_before_quiet_s` for the final signal
from units **submitted before** quiet mode, which can still play after
the boundary. `first_sound_after_quiet_s` is the first signal from units
submitted after release. These are playback times on the caller's clock.
They do not identify which words the model spoke.

The three `count-*` cases use the same spoken correction at 8.25 s.
`count-normal` leaves the decision to the model. `count-pause` and
`count-cut` force quiet from 8 to 10 s, with an explicit interruption
only in `count-cut`. `interrupt_processed_ms` runs from the targeted
unit's nominal start to its processed receipt, including capture time.
The cut command is scripted before the spoken correction. Only
`socket_talk.py` measures what the example actually discards.

Backlog measures receipt delay relative to each nominal input deadline
and includes processing. These are client estimates. Only device recordings
can establish actual microphone-to-ear latency.

To hear the measured gaps with the caller on the same timeline, use a
single-cycle paced replay. The existing renderer checks both PCM hashes.

```sh
ffmpeg -v error -f s16le -ar 24000 -ac 1 -i /tmp/mixed-input/correction/input.s16le -n caller.wav
python3 bench/render.py --caller caller.wav --reply speech/correction.wav \
  --timeline speech/correction.json --output correction.wav
python3 bench/render.py --caller caller.wav --reply speech/correction.wav \
  --timeline speech/correction.json --buffer-ms 150 --output buffered.wav
python3 bench/render.py --caller caller.wav --reply speech/correction.wav \
  --timeline speech/correction.json --adaptive-buffer --output adaptive.wav
```

## Compare playback policies

[playout.py](https://github.com/mecattaf/minicpmo-gufo-extension/blob/v0.2.1/bench/playout.py) feeds the same captured PCM and arrival times
through [the example client](../examples/talk.py) on a 20 ms clock.
It verifies each recording's hash and checks both fixed policies against
the renderer sample by sample. To summarize the included measurements
or run a new comparison on one quant's paced captures, run

```sh
python3 bench/playout.py --report bench/results/playout.jsonl
python3 bench/playout.py --report bench/results/playout-probes.jsonl
python3 bench/playout.py --traces speech/*.json count/*.json calls/*.json --save measured.jsonl
```

The [28 recordings](results/playout.jsonl) cover 14 cases per quant on
the [live builds](DUPLEX.md). Each policy saw 50 spoken turns. Added
delay measures the first active sample of each turn against the same
turn on the zero-reserve clock. Later turns exclude the first turn of
each connection, leaving 22. Gaps count only empty queues inside a
turn, excluding forced quiet. Times are milliseconds.

| Policy | Mean added delay | Median added delay | Later median | Gaps | Total gap | Longest gap |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Zero | 0 | 0 | 0 | 9 | 540 | 180 |
| Fixed 150 | 147.6 | 150 | 150 | 2 | 400 | 220 |
| Adaptive | 104.4 | 150 | 40 | 1 | 30 | 30 |

Both reserves eliminated Q4's three gaps. Q8's remaining adaptive gap
was in `left-square`. Refilling an empty queue mid-answer can delay PCM
that is already late. In Q8 `hold`, unit 14, the zero-reserve gap was
100 ms and the fixed policy stretched it to 220 ms. Adaptive playback
kept that join continuous. The [two earlier arithmetic probes](results/playout-probes.jsonl)
had no gaps under any policy. Both reserves added 150 ms there.

The adaptive player uses only the current receipt and earlier packet
timings. On a new turn or a return from forced listening, it can prefill
an empty queue once. The first eligible packet gets 150 ms with no
history. Otherwise it takes the largest of the previous four PCM arrival
lags, subtracts the current lag, adds one tick and clamps the result to
40–150 ms. Lag uses the next playback tick relative to the receipt's
`sample_end`. Only the first nonempty PCM packet per unit is considered.
An all-zero packet, an active hold, an already populated queue or a
single final packet gets no extra silence. No waveform is trimmed.

These simulated queue gaps cannot establish what a listener heard or
measure device latency. Queue timing is sensitive to scheduling.
The same recordings informed the policy. Q4 `correction` ended with a
turn still open, so the data covers only delivered samples. No policy
flushes audio on a scripted interruption in this comparison. Use
`socket_talk.py` above to exercise the local flush.

The saved rows identify the input and output PCM by hash. Each policy
stores the sample index of first activity per turn and each gap as
`[one-based input unit, empty samples]` at 24 kHz. Replaying a policy
requires the original timed JSON and WAV together.
