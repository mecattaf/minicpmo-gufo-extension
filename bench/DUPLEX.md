# What worked in one Gufo conversation

> These recordings and the scripts that made them belong to v0.2.1, which
> used its own events on a patched Gufo 0.45.0. To repeat them, check out
> the `v0.2.1` tag. Some of the scripts named here exist only there.
> [items](items/README.md) tests the current events.

Tested on a Framework Desktop with a Ryzen AI Max+ 395, Radeon 8060S
(gfx1151), 128 GB shared memory and Gufo 0.45.0 on 30 December 2026.
The host includes the [duplex extension API changes](../packaging/README.md).
The [client contract](../REALTIME.md) covers the exact wire events.
Both official GGUF decoders use the same English reference WAV. Select
one decoder at startup and one output mode per connection.

## Capability matrix

| Input or control | Q4_K_M | Q8_0 | What this established |
| --- | --- | --- | --- |
| Spoken question, image and typed selector | 4/4 | 4/4 | Correct side on four fresh connections with the same microphone samples |
| Change the picture and selector in one conversation | 4/4 | 4/4 | Correct on all four successive questions |
| Two typed questions while sending silence | Four, five | Four, five | Text can steer the same stream without stopping the clock |
| Observe quietly, release, ask for a code word | lobster | lobster | The microphone still entered context |
| Quiet input with tools enabled | 3/3 facts | 3/3 facts | Recalled the typed word, ball color and delayed forecast in both output modes |
| Delayed tool result and typed intervening question | four, snow | four, snow | One structured Paris call, answer during the wait, then use the result |
| Typed correction before the result | four, blue | four, blue | The correction superseded the forecast on this example |
| Text output with images and audio input | No PCM | No PCM | Assistant text can be consumed by a separate renderer |
| Missing, corrupt or late picture | Reported | Reported | No silent transfer to a later unit |
| Read a small ID on a 1920 × 1080 desktop at default detail | 3019 | 30 | Both missed 7284. A 640 × 320 crop worked on both |
| Read the whole desktop at six slices | 7284 | 7284 | More spatial detail costs processing time |

The shape test swaps the circle and square and changes only the typed
selector. One lucky guess would be weak evidence. On the fixed first
layout the audio-only and text-plus-audio controls also guessed left.
Q8 even described an oak tree with no image. A missing frame is a
**transport fact** that an app should surface before relying on an answer.

The tool is a local fixture. No external service ran. The client checked
the call ID, name and parsed arguments, then supplied a fake result eight
units later. An unknown ID and a duplicate were rejected. A model can
still repeat tool output. Keep permissions, tool execution, cancellation
and private state in the caller.

## What a stop sounded like

These are paired real-time WebSocket runs with 480-sample microphone
packets every 20 ms. The caller asks the assistant to count, then speaks
at 8.263 s and finishes the correction at 10.892 s. The player consumes
PCM as soon as possible in arrival order, with no device reserve.

| Decoder | Action | Last old sound after caller starts | First new sound after caller ends |
| --- | --- | ---: | ---: |
| Q4_K_M | Voice alone | 2.606 s | 2.939 s |
| Q4_K_M | Scripted interrupt | 1.222 s | 2.920 s |
| Q8_0 | Voice alone | 2.653 s | 1.950 s |
| Q8_0 | Scripted interrupt | 1.271 s | 1.992 s |

The scripted client knew the timing in advance. It interrupted the
8–9 s input and held 9–10 s quiet. We deliberately let the old playback
queue drain to measure what a server-side stop can accomplish alone.
The interrupt spared about 1.38 seconds of old speech in each replay.
It barely changed the time of the **new** answer. The larger Q4/Q8
difference on this answer is close to a whole model step. This single
pair cannot establish that either decoder consistently yields faster.

In a third test the example client used `--interrupt-dbfs -35` on
the same microphone samples, with no advance cue. It discarded queued
output and interrupted one unit. It left the following unit open.

| Replay | Local trigger from onset | Queued sound discarded | Server confirmation from onset | Next signal relative to caller end |
| --- | ---: | ---: | ---: | ---: |
| [Q4](results/realtime/autocut4-gate.json) | 138 ms | 1380 ms | 823 ms | 283 ms early |
| [Q8](results/realtime/autocut8-gate.json) | 138 ms | 1220 ms | 972 ms | 363 ms early |

The sample clock accounts for one 20 ms microphone read before the
first playback tick. The wall-clock trigger includes scheduling delay.
This measures a client loop on clean input. It excludes device
buffers. Both answered Paris, but both began *before* the question ended.
The detector changed the playback queue and the number of quiet units.
A fast local cut gives no guarantee of better turn-taking. To reproduce,
run `python3 bench/interrupt_gate.py --fixtures /tmp/mixed-input` with
the [socket fixtures](socket_README.md) and an 8192-token server.

For a separate playback example, repeat the command above with
`--adaptive-buffer --stereo example.wav`. These captures account for
the first microphone read and play out queued samples at the end.
The server used the stock 16 kHz English reference and the packaged
0.45 host. The caller is synthetic. These captures use v0.2.1.

The early signal in the table above had no words. After an interruption
the model opened and closed a turn without saying anything, and the
renderer still made a short sound for it. On Q4 that was about 1 s of
sound as the caller finished. Version 0.2.1 drops such turns. In two
replays per decoder and version the first signal after the cut moved from
287 ms before the caller finished to 3.9 s after on Q4, and from 583 ms
before to about 3.0 s after on Q8. The answer itself starts at the same
time as before.

[Q4 stereo](samples/gate-q4.wav) ·
[Q4 receipt](results/realtime/fullgate4-gate.json) ·
[Q8 stereo](samples/gate-q8.wav) ·
[Q8 receipt](results/realtime/fullgate8-gate.json)

We also tried allowing a sampled listen decision during ongoing speech,
inspired by [this native change](https://github.com/tc-mb/llama.cpp-omni/commit/4ba988d0040b0d524f1f152bc9f11e7bc678ec59).
On both decoders the ordinary count interruption, scripted cut and
correction produced identical PCM with and without that experiment.
The forced pause and hold cases changed. We left the change out.
Compare [Q4 control](results/realtime/yieldbefore4.jsonl) and
[experiment](results/realtime/yieldafter4.jsonl), or
[Q8 control](results/realtime/yieldbefore8.jsonl) and
[experiment](results/realtime/yieldafter8.jsonl). Each set includes
four paced and seven accelerated cases.

### Speaking while a tool runs

The rows above type the question and the correction. Here the caller
speaks both while the Paris call is still open. Results name their city.

| Spoken after the call | Q4_K_M | Q8_0 |
| --- | --- | --- |
| Nothing. Result after 4.3 s | Snow in Paris | Snow in Paris |
| “Actually, not Paris. Check the weather in Berlin instead.” The Paris result arrives after the correction | Second call for Berlin, then sunny in Berlin | Same |
| “While we wait, please count slowly from one to twenty.” The Paris result arrives before the count starts | Counts to twenty, then snow in Paris | Same |

One paced run per cell on v0.2.0 and one on v0.2.1, with the same
outcome. Earlier runs whose results said only `{"forecast":"snow"}` made
Q8 announce snow in Berlin, twice out of twice. The old call still
finished. Stopping it is up to the application.

Raw results are in [Q4](results/realtime/spoken-v021-Q4_K_M.jsonl) and
[Q8](results/realtime/spoken-v021-Q8_0.jsonl). Reproduce them with
[`socket_spoken.py`](socket_spoken.py) and `--echo --cases tool correct
overlap`. The two clips are eSpeak NG `en-us` at 150 words per minute,
saved as `correction.wav` and `count.wav` beside `request.wav`.

A quiet hold and a cut also behaved differently when the caller said
“lobster”. After the hold, Q4 delivered another 27,840 samples without
new text, Q8 delivered 23,040. A cut reduced that count to zero on both.
An application can attenuate playback reversibly while deciding if the
caller is interrupting. For an explicit stop, discard queued audio locally
and send the interrupt with the next unit. A server cannot unsay samples
the audio device already has. See [the controls](../CONTROLS.md).

For the four short shape questions the median gap to first audible
signal was **1.526 s for Q4 and 1.681 s for Q8**. The first active
sample is a signal threshold, not a judgment of whether a word was
useful. We used synthetic callers and generated scenes on loopback.
There was no acoustic echo, hardware capture, network jitter injection
or human listening panel. The separate Q4 visual correction recording
ends during active speech. Its first corrected sound is measurable,
but the recording cannot establish the complete answer duration.

## Evidence and boundaries

* [CLI and decode results](TURNS.md) measure model throughput, with
  the Gufo Qwen4 kernels and the accelerated speech projection. CLI
  tokens per second exclude prefill and speech generation.
* [Native adapter records](results/native-evidence/) exercise the
  pinned C++ library directly. These include the initial feature probes
  and peak process RSS. Some ran while software was compiling. Use
  them for behavior and resource estimates only.
* [Socket records](results/realtime/) use Gufo's actual
  `/v1/realtime`. The `e1q` and `e2trial` files cover input controls,
  text-only output and protocol errors. `detailws` used six slices
  and a 16,384-token context. `live` used the ordinary vision setting
  and 8,192 tokens, before moving the text callback ahead of speech
  synthesis. Use only rows marked `paced: true` for conversation
  timing. A byte count of zero in text mode is expected.
* [Replay instructions](socket_README.md) describe the fixtures and
  arrival-clock player. Run `python3 bench/receipts.py path/to/case.json`
  with its sibling WAV to verify an ordinary capture. The compact records
  use median, nearest-rank p95 and maximum for timing triples. `context`
  gives first, peak and last occupied cells. `elapsed_s` is wall time.
  The capture label identifies the test run. Files include hashes and
  generated answers so that differing outputs remain visible.

The live interface accepts one timestamped picture per second of audio.
The application can send a camera frame, a desktop image, a crop or
a composite. It cannot attach two independent pictures to a unit.
Assistant speech and tool events are separate. User transcription, echo
cancellation, durable memory, desktop capture and action permissions are
outside this extension.

## Caption and cancellation latency

The provider can publish the words while the native speech engine
finishes the same unit. The sender still owns that unit until synthesis
completes. This lets a client update a caption or request cancellation
earlier without overlapping two submissions.

We replayed six synthetic cases in a fixed order on fresh connections
per decoder with 8,192 tokens. The input, annotations, session settings,
turn markers, context positions, response lengths, text and generated
PCM matched across all three settings within each quant. The first
setting had `MCPMO_WAIT_FOR_PCM=1`. The second used early text. The
third also used `MCPMO_DEVICE_SNAPSHOT=1`. Each figure is the median
from submitting the relevant one-second packet to receiving its first
text or first packet containing active signal. These are **unpaced**
loopback timings. They exclude caller turn detection and player latency.

| Decoder | Wait, text | Early, text | Early + GPU checkpoint, text | Wait, PCM | Early, PCM | Early + GPU checkpoint, PCM |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Q4_K_M | 476 ms | 238 ms | 232 ms | 476 ms | 459 ms | 453 ms |
| Q8_0 | 520 ms | 314 ms | 300 ms | 520 ms | 531 ms | 529 ms |

The median paired text advantage was 243 ms for Q4 and 213 ms for Q8.
The corresponding PCM differences were 5 ms earlier and 14 ms later.
Single passes in a fixed order are sensitive to cold-start cost and
system load. Do not treat these as speech speedups.

In the same six sessions, the ten recurrent-state saves per decoder
took a median 22.15 → 3.68 ms on Q4 and 20.97 → 2.41 ms on Q8. The
device path reduced the reported host checkpoint from 65,864,428 bytes
to 748 bytes. The state still consumes memory on the device. The
first Q8 device save took 40.47 ms. Keep this option experimental.
The [rollback probe](cut/README.md) independently compared all 36
native units per quant across host and device storage, with identical
metadata, transcript bytes and float PCM in each pair.

A separate, paced probe cancelled the first response as soon as the
client saw its ID. Both received provisional text and zero samples
from the cancelled unit. Both answered the same question again on the
following unit. Clients should retire that provisional caption. This
race can go either way. Check the final response status.

The [client control replay](https://github.com/mecattaf/minicpmo-gufo-extension/blob/v0.2.1/bench/socket_talk.py) exercised the actual
example client against Gufo with a simulated audio device. After
attenuating and restoring live samples it removed 11,040 queued
samples on Q4 and 12,480 on Q8. Each discarded a further 24,000
in-flight samples, emitted only silence during the requested hold,
then answered “lobster”. The interrupt acknowledgement took 1.06 s
and 1.08 s. The player did not wait for it to silence the output.

[Q4 timing](results/realtime/delivery4.json) ·
[Q8 timing](results/realtime/delivery8.json) ·
[Q4 cancellation](results/realtime/early4.jsonl) ·
[Q8 cancellation](results/realtime/early8.jsonl) ·
[Q4 controls](results/realtime/controls4.json) ·
[Q8 controls](results/realtime/controls8.json)

A [Q4](results/realtime/adaptive4.json) and
[Q8](results/realtime/adaptive8.json) repeat with adaptive buffering
also discarded the in-flight second and answered “lobster”. The larger
reserves increased how much queued speech the cut removed. Both passed
the live attenuation, restoration and quiet checks.

To reproduce, use the [socket runner](socket_README.md) in fast mode
with `--cases typed left-circle right-square count-normal hold stop`,
the fixture system instructions and `--wav`. Launch an independent
server per configuration. Set `MCPMO_DEVICE_SNAPSHOT=0` on both host
runs to enable timing logs. Save server stderr for the early host and
device runs. These must be the first six speaking sessions in each log.

```bash
python3 bench/compare_delivery.py wait early --device device \
  --host-log early.log --device-log device.log
```

## Fifteen-minute walkthrough

We sent the synthetic tour in real time through Gufo with a 32,768-token
context, default image detail, a new socket per quant and no tools.
The first 900 seconds included a repeated narration, quiet observation,
typed notes, camera views or desktop crops, a deliberately missing frame,
a late retry and two speaking intervals. The last 15 seconds included
a spoken question and time to reply. Both received identical PCM and
59 pictures. The client verified every processed sample interval and
all 861 requested quiet units.

| Measure | Q4_K_M | Q8_0 |
| --- | ---: | ---: |
| Completed units | 915 | 915 |
| Completed more than a second late | 0 | 0 |
| Median / p95 / max completion lag | 88 / 275 / 543 ms | 106 / 275 / 657 ms |
| Final unit lag | 91 ms | 108 ms |
| Final occupied cells | 19,967 | 19,959 |
| Peak Gufo process RSS | 19.98 GiB | 34.63 GiB |
| Final answer | right, lobster | right, lobster |

Completion lag starts at the end of each second of input and ends when
the client gets the processed receipt or, for output, the response end.
It excludes audio already queued in the player. RSS is a Linux process
high-water mark. Total shared GPU memory was not measured. Neither
conversation exhausted the context. Reconnecting started at 193 cells
and both answered a new arithmetic question correctly.

At 436 seconds the caller interrupted a count with “Stop. What is two
plus two?” Q4 continued to eight and never answered. Q8 continued to
seven, ended that turn, then answered “Four” in a new turn. In the FIFO
simulation old speech continued for 4.75 s on Q4 and 3.23 s on Q8.
Q8's new answer began 1.65 s after the caller finished. Inspect the
per-unit words and turn boundaries. A number in a count is a poor
proxy for understanding a correction. The single replay per quant
does not establish an accuracy ranking.

[Q4 receipts](results/realtime/walk4.jsonl) ·
[Q8 receipts](results/realtime/walk8.jsonl) ·
[Unpaced short-context control](results/realtime/shortroll.jsonl)

The separate Q4 control passed the same input through an 8,192-token
window as fast as possible. Occupancy fell at units 281, 464, 645 and
825. The final answers survived, but Q4 missed the spoken correction
there as well. A sliding context can forget old facts. Keep task state
outside the session. See [the separate tool-enabled runs](#accelerated-endurance-with-tools-enabled) below.

## DIVE application events and delayed tool results

Each row is **one paced 24-second replay** in 20 ms packets. The client
sent a spoken Paris request, received a weather call in unit 2 and asked
for two plus two in unit 4. Both models answered four. Units 6–14 stayed
quiet with no new calls. The client sent a typed correction (maple) in
unit 6 with an optional one-slice red ball picture. The first independent
update (green) queued in 6 and was consumed in 7. Unit 10 consumed both
the second update (tiger) and the simulated forecast (snow), with separate
receipts in `consumed_events` and `consumed_results`.

Unit 15 asked for the facts. Times start at the **end** of unit 15.
**Add 1,000 ms to measure from the start of the request.** First fact measures the
first assistant text delta completing any expected word. FIFO signal
estimates the first active sample (−42 dBFS) in immediate playback.
It can precede the spoken fact and excludes device latency.

| Decoder | Output | Picture | First fact (ms) | FIFO signal (ms) |
| --- | --- | --- | ---: | ---: |
| Q4_K_M | Audio | No | 417 | 934 |
| Q4_K_M | Audio | Yes | 425 | 942 |
| Q4_K_M | Text | No | 367 | — |
| Q4_K_M | Text | Yes | 385 | — |
| Q8_0 | Audio | No | 495 | 1,162 |
| Q8_0 | Audio | Yes | 503 | 1,170 |
| Q8_0 | Text | No | 454 | — |
| Q8_0 | Text | Yes | 451 | — |

All eight replies contained all applicable words. A match can include
a guess or negation. No unit completed over a second late. Audio runs
paired `interrupt` in unit 6 with a simulated local cut that discarded
1.31–1.74 s of queued and later-arriving old PCM. Zero old samples
played after the cut in that simulation. Text runs emitted no PCM.

Unpaced checks rejected malformed, duplicate and excess updates. The
eight-slot queue preserved order across clear and interruption. After
disconnect with seven updates pending, the new socket rejected a stale
result before the next call. Once the same call ID recurred, **the client**
blocked the old callback by socket identity. The older host rejected
the event with `invalid_request`.

With 4,096 context cells and sliding disabled, both decoders queued
twelve 1,024-byte updates and consumed eleven. Unit 12 hit `context_full`.
Clear did not restore the session. A fresh socket consumed the retried
ID. A queue acknowledgement alone cannot confirm delivery.

[Replay instructions](fc/README.md) · [Q4](results/realtime/events4.jsonl) ·
[Q8](results/realtime/events8.jsonl) · [Older host](results/realtime/legacy4-legacy.json) ·
[Q4 limit](results/realtime/bottom4-event-limit.json) · [Q8 limit](results/realtime/bottom8-event-limit.json)

## Accelerated endurance with tools enabled

These unpaced audio runs test context capacity. The full replay used a
24-unit spoken Paris exchange, 900 quiet walkthrough units with typed
notes and 59 pictures, then a 24-unit typed Oslo exchange. The client
supplied synthetic results eight units after each call.

| Decoder | Context | Units completed | Peak cells | Wall time | Outcome |
| --- | ---: | ---: | ---: | ---: | --- |
| [Q4_K_M](results/realtime/toolswalk4-toolsfast.jsonl) | 32,768 | 948 | 23,792 | 304 s | Snow, rain |
| [Q8_0](results/realtime/toolswalk8-toolsfast.jsonl) | 32,768 | 948 | 23,790 | 290 s | Snow, rain |
| [Q4_K_M control](results/realtime/toolslimit-toolsshort.jsonl) | 8,192 | 298 | 7,671 | 88 s | Snow, then `context_full` at 299 |

No run showed a drop in occupied cells. The short control exhausted its
context during observation, before Oslo. All three rejected duplicate
results. Fresh sockets rejected stale IDs, started at 426 cells and
answered the repeated Paris request correctly.

With the [experimental function-calling window](fc/README.md#a-pending-result-across-a-context-trim)
enabled, both [Q4](results/realtime/window4-toolsfast.jsonl) and
[Q8](results/realtime/window8-toolsfast.jsonl) completed 948 units at
8,192 context. Each showed nine drops in occupancy and peaked at 5,117
cells. Both returned the expected Paris and Oslo forecasts, rejected
duplicate results and rejected a stale ID on a new socket. This used
accelerated input with 900 quiet units and 59 images. It tests a
conversation that crosses several context trims. It does not show
that a model remembers everything it observed before a trim.

### A result arrives during a context trim

On fresh sockets we sent 12 quiet seconds, then a request for the Paris
weather. Both decoders requested the tool on unit 14. While that call was
open both crossed an artificially small 820-cell threshold. The first
visible drop occurred on unit 22 when the result arrived. Each returned
the expected rain forecast and then snow after a reset with a different
mock result. These were accelerated text-output tests, with no tool
execution outside the client.

| Target | Q4 before → after | Q8 before → after |
| --- | ---: | ---: |
| 720 | [885 → 715](results/realtime/cross4-crossing.jsonl) | [957 → 747](results/realtime/cross8-crossing.jsonl) |
| 760 | [885 → 755](results/realtime/crossB4-crossing.jsonl) | [957 → 747](results/realtime/crossB8-crossing.jsonl) |

**The 720 check failed on Q8.** The server log showed 13 of 14 units
removed, leaving the most recent unit and the retained prompt. The
window cannot discard the last unit to satisfy a smaller target. We kept
that failure and repeated with a 760 target on both. Both passed.
These thresholds belong to the [stress test](fc/README.md#a-pending-result-across-a-context-trim).
Leave headroom for the largest tool result, pictures and answer.

## Camera, desktop and mixed pictures

Each decoder received seven paced scenes at the default detail setting.
Across 129 seconds per decoder, no unit completed over a second late.
Both identified the red ball after quiet observation and described
left-to-right motion. Both missed the small desktop ID. Cropping just
the relevant area worked on both.

We then repeated three cases at six slices. Both read 7284 from the
whole desktop and returned 7284 and red from a composite image.
When the inputs alternated, Q4 gave both answers and Q8 gave the
ball color alone. The six-slice composite took 16 of 19 units over
a second on Q4 and 11 of 19 on Q8, including time queued. A single
composite or alternating pictures must share one input slot.
Two independent simultaneous video streams are unsupported.

These are synthetic fixtures. Compare the returned text and completion
lag for [Q4 default](results/realtime/desk4.jsonl),
[Q8 default](results/realtime/desk8.jsonl),
[Q4 detailed](results/realtime/detail4.jsonl) and
[Q8 detailed](results/realtime/detail8.jsonl).
