# What worked in one Gufo conversation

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
| Delayed tool result and intervening question | four, snow | four, snow | One structured Paris call, answer during the wait, then use the result |
| Correct the task before the result | four, blue | four, blue | The correction superseded the forecast on this example |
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

The [client control replay](socket_talk.py) exercised the actual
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
outside the session. Tool-enabled runs require a separate check.
