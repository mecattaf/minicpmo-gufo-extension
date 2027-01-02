# Turn taking on Strix Halo

> These recordings and the scripts that made them belong to v0.2.1, which
> used its own events on a patched Gufo 0.45.0. To repeat them, check out
> the `v0.2.1` tag. Some of the scripts named here exist only there.
> [items](items/README.md) tests the current events.

Gufo 0.45.0, Framework Desktop with a Ryzen AI Max+ 395 and 128 GB
shared memory, Radeon 8060S (gfx1151), Linux, ROCm 10.1. Tested on
30 December 2026. All model runs used Gufo's CLI or WebSocket, the
release SDK, context 8192, the same English reference voice and the
official GGUFs. Both Gufo Qwen4 expert kernels ran. The speech
projection uses the host CPU. See [the build notes](../packaging/README.md).

## What changed in the speech engine

The same Gufo build replayed `caller16.wav` in fresh processes, as fast
as possible, with and without the AVX-512 speech output projection.
Each WAV matched byte for byte within its quant, as did each transcript.
The difference in speed applies to the speech generator shared by Q4 and Q8.

| Decoder | Projection | Runs | Talker work | Time processing speaking units | First speaking unit |
| --- | --- | ---: | ---: | ---: | ---: |
| Q4_K_M | Scalar | 4 | 1,484 ms | 4,175 ms | 445 ms |
| Q4_K_M | Vector | 4 | 800 ms | 3,491 ms | 391 ms |
| Q8_0 | Scalar | 2 | 1,011 ms | 3,456 ms | 548 ms |
| Q8_0 | Vector | 2 | 543 ms | 2,890 ms | 450 ms |

These are medians of per-run totals, except the last column which
measures the first speaking unit alone. The Talker is the decoder
that turns text and hidden states into audio codes. Its time is
included in the end-to-end processing column. That column sums
wall times of speaking units only. The Q4 median fell 16.4%.
The per-run decode rate divides single-token evaluation count
(including control tokens) by evaluation time. It excludes multi-token
prefill and speech generation. Median rates on the vector build were
53.99 tok/s for Q4 and 42.72 tok/s for Q8.
Each run produced 9.28 seconds of Q4 or 5.92 seconds of Q8 speech.
Q8 spoke faster, so comparing totals *between* quants would confound
work per unit with the length of the reply.

[Measurements in run order](results/head.json) include hashes, per-unit
timings, tokens and transcripts. The vector build subsequently gained a
startup diagnostic and a CPU parity test. The reproduction script checks
that diagnostic to catch accidental fallback. This isolated comparison
uses unpaced input. A microphone still supplies one second per second.

## First sound after the caller

The default configuration uses the pinned C++ sampler and forces the
first three units to listen. The binary configuration sets
`--minicpmo-startup-listen 0 --minicpmo-speak-threshold 0.3`. These
options change two variables at once. They can change the entire reply,
including the sampling sequence. They do not alter the decoder's quant.

| Caller | Q4 default | Q4 binary | Q8 default | Q8 binary |
| --- | ---: | ---: | ---: | ---: |
| Hello | 4.26 s | 2.28 s | 4.34 s | 2.33 s |
| Two plus two | 4.06 s | 2.00 s | 4.12 s | 1.96 s |
| Capital of France | 3.08 s | 2.11 s | 3.11 s | 2.17 s |
| Mid-question hesitation | 1.80 s | 1.76 s | 1.85 s | 1.82 s |
| First three planets | 2.09 s | 2.13 s | 2.12 s | 2.13 s |
| Count, 0 ms lead | 1.30 s | 1.30 s | 1.34 s | 1.33 s |
| Count, 250 ms lead | 1.98 s | 2.01 s | 2.03 s | 2.06 s |
| Count, 500 ms lead | 1.73 s | 1.80 s | 1.80 s | 1.75 s |
| Count, 750 ms lead | 1.42 s | 1.44 s | 1.63 s | 1.51 s |
| **Count median** | 1.57 s | 1.62 s | 1.72 s | 1.63 s |

A “hello” does not need three seconds of mandatory listening. Allowing
earlier decisions helped on short utterances. For counting, start phase
matters. A 250 ms shift in the input can move a decision into the next
one-second unit. One timing per prompt and phase cannot establish a
population percentile, statistical equivalence or a quality winner.

On the count, the median **paired** difference, Q8 minus Q4 at the
same offset, was **57 ms** on the default settings. Subtracting the
two column medians gives a different number. Relative to the
[earlier packaged runs](CONVERSATION.md#retest-with-token2wav-graph-capture-disabled),
the paired median improvement was 97 ms for Q4 and 98 ms for Q8.
The four count replies and one correction for each quant had the same
unbuffered PCM as before. These are separate runs on a shared device.
Use the paired scalar/vector test above to isolate the code change.

The [Q4 trial with no added silence](results/turns/final4/count0.json)
started quickly but emptied its playback queue for **2.05 s** later
in the answer. The server reported 646 ms in LLM decode, 754 ms in
the Talker and 864 ms in Token2Wav on that step. Maximum caller send
lag was under 2 ms. The cause of the simultaneous slowdown is unknown.
The largest empty queue in the four corresponding Q8 trials was
130 ms. These are observed maxima across four files.

The server preloads the first conversation and reuses the weights.
From connection two through nine in the default timing sets, median
connect-to-ready time was 800 ms for Q4 and 809 ms for Q8. Each new
connection gets a fresh context. These times are outside the gap
measured above.

### Changing startup alone

On a second pass we changed only `--minicpmo-startup-listen 0`,
keeping the native sampler. [Q4](results/turns/start4) ran math,
greeting and France. [Q8](results/turns/start8) ran the reverse.

| Caller | Q4 startup 0 only | Q8 startup 0 only |
| --- | ---: | ---: |
| Two plus two | 2.02 s | 1.87 s |
| Hello | 2.28 s | 2.37 s |
| Capital of France | 2.12 s | 2.25 s |

For all three short inputs, allowing earlier listening decisions alone
gave first sound within 100 ms of the combined settings. It also
changed the wording. The Q4 France recording ended mid-sentence,
so we only use it for onset. A second process briefly tried to open
a test server during the silent tail of the Q8 greeting. It never
accepted a session. The greeting audio had already arrived.

### Can it speak without a caller?

We opened a fresh connection, sent 100 packets of digital silence
over ten seconds and watched for output through the next second.
These are first audio **packet** times from connection readiness.
The binary setup includes zero forced startup units.

| Setting | Q4 | Q8 |
| --- | ---: | ---: |
| Default | 7.45 s | 6.5 s |
| Binary 0.3 | 7.49 s | 1.57 s |

Run `python3 bench/silence.py` against each new server. The
[event log](results/turns/silence.json) records elapsed seconds,
event type and delta string length. The `quiet` runs used binary
mode and the `silent` runs used defaults. Silence is still input.
Muting the microphone this way permits spontaneous replies. A client
that should stay quiet until explicitly activated can withhold audio
until the caller is ready. This is a startup test with one recording
window per setting. It does not measure a false alarm rate.

## Does it wait for permission?

The caller asks for a slow count through ten, then cuts in at 8 s.
When present, the second cue starts at 14 s. We replayed the same
opening *without* that cue. This distinguishes picking up the task
after silence from waiting for a request. The no-cue files include
14 s of additional silence after the recording. A model that waits
through this window might still start later.

| Caller at 8 s | Q4 default | Q8 default | Q4 binary | Q8 binary |
| --- | --- | --- | --- | --- |
| “Pause” only | Resumed at four | Resumed at nine | Acknowledged, held | Resumed at three |
| “Pause” then “go on” | Restarted before cue | Restarted before cue | Three after cue | Restarted before cue |
| “Pause. Wait until I say continue” only | Held | Held | Held | Held |
| Same, then “continue” | Four after cue | Eight after cue | Three after cue | Three after cue |
| “Uh-huh” | Kept counting | Kept counting | Kept counting | Kept counting |
| “Stop” | Stopped, asked a question | Stopped, asked a question | Untested | Untested |
| “Stop counting. What is the capital of France?” | Paris | Paris | Paris | Paris |

Both binary runs got as far as two before pausing. Q4 delivered
“Okay, I'll wait” at 12.40 s. “Three” arrived at 15.32 s with the
cue, and never arrived without it. Q8 sent “Continuing” at 12.19 s
with or without the cue. In the cued trial, its new audio became
audible at 13.62 s, about 0.4 s before the caller spoke. These times mark text delivery at the end of
an output unit. Compare [Q4](results/turns/binary4/count-hold.json)
and [Q8](results/turns/binary8/count-hold.json) without the second cue.
This is one difference worth testing on more voices and seeds.

The default Q4 trace delivered the text “Four” around
13.35 s and the corresponding audio started around 13.8 s. The caller's
“go on” began at 14.015 s. Q8 also started a new reply around 13.7 s
before the cue. A transcript with the timestamps removed can be misleading.
The longer instruction allowed a short spoken acknowledgment. Holding
the count does not mean keeping completely silent.

| Configuration | Old reply continued | New answer after correction | Empty queue within new reply |
| --- | ---: | ---: | ---: |
| Q4 default | 2.33 s | 1.59 s | 86 ms |
| Q4 binary | 1.87 s | 1.52 s | 74 ms |
| Q8 default | 2.97 s | 1.63 s | 114 ms |
| Q8 binary | 2.02 s | 1.69 s | 125 ms |

These are single observations. The quants were at different places
in the count when interrupted. A model that spoke more numbers before
stopping did not necessarily take more time to stop.

The Q8 default trial includes a 640 ms delivery gap in the old reply,
which pushed some of its playback later. The table counts the wall time
until the last sound, including any silence in that interval.

### Why the old answer keeps playing

The [four-offset follow-up](INTERRUPT.md) estimates how much faster
the same output could finish with zero processing time.

In this recording the interruption starts at 8.013 s, just after an
input boundary. The 8 s unit cannot contain any part of the interruption.
The first unit with caller speech after the cut closes at **9.000 s**.
For all four replays that unit delivered the last audio of the count.
We can split the delay at those two observable boundaries.

| Configuration | Until input unit closes | Until last count chunk arrives | Remaining playback after arrival | Total to last sound |
| --- | ---: | ---: | ---: | ---: |
| Q4 default | 987 ms | 330 ms | 1,014 ms | 2,331 ms |
| Q8 default | 987 ms | 346 ms | 1,633 ms | 2,966 ms |
| Q4 binary | 987 ms | 229 ms | 651 ms | 1,867 ms |
| Q8 binary | 987 ms | 267 ms | 764 ms | 2,019 ms |

Rounding is to the nearest millisecond. The middle interval includes
packet scheduling, compute and delivery. The last interval includes
both queued samples and the final chunk itself. Faster inference
alone cannot remove time spent waiting for input or playing samples.
The three intervals can overlap other work. Saving 100 ms of compute
may simply put a buffer in the queue 100 ms earlier.

[Q4](results/turns/turn4/cut.json) added “four” to the transcript at
9.330 s. [Q8](results/turns/turn8/cut.json) added no text in that
step but still returned 920 ms of count audio. A listening decision,
the last word generated and the last sound played are separate events.
This caller lands close to the worst possible input alignment. Other
alignments, voices and phrases can change which step ends the turn.

For faster perceived interruption, a player could briefly lower the
volume on evidence of caller speech while continuing to send audio.
Measure accidental suppression on “uh-huh”, whether the count can
continue cleanly, and how much unheard speech remains in the context
before adopting an automatic hard cut. These tests use no automatic cut.

### Can a system instruction help?

We kept the default startup and sampler and added one instruction
through `--minicpmo-system` on a fresh packaged server per decoder.

> When asked to pause, stop immediately. Wait silently until I ask
> you to continue. Give short answers.

[Q4](results/turns/prompt4) ran “pause” alone, then “pause” and
“go on”. [Q8](results/turns/prompt8) ran the reverse. Both counted
to five and stayed quiet for the rest of the no-cue recording.
With the cue, Q4 said it would continue and **repeated five**.
Q8 picked up at **six**. The instruction changed how the count began
as well. Both omitted their initial greeting. It is worth trying this
prompt when explicit permission matters, with the caveat that task
position can be lost. There was one example per configuration.

### What the client can guarantee

The client can freeze its own clock. We injected a three-second hold
at eight seconds into the count with a 200 ms reserve. Gufo received
no microphone frames during that time. The simulated speaker got
72,000 silent samples. Removing those samples restored every output
sample in order, and the reply hashes matched the unpaused default
count. See the [Q4](results/turns/manual4.json) and
[Q8](results/turns/manual8.json) checks. Real hardware has additional
buffers outside this client.

We also replayed all four France traces through the example client's
20 ms queue with a 150 ms reserve. The Paris answer in each became
contiguous. The reserve adds 150 ms at each empty start, plus up to
one client block for alignment. It cannot change pronunciation, fix
the 2.05 s stall or establish what caused the perceived extra “s” in
the [earlier public clips](CONVERSATION.md#does-the-wav-repeat-part-of-france).

## Method and limitations

- [Generate the fixtures](turns.sh) once for all comparisons. Audio is
  synthetic English from eSpeak NG with different voices and rates. One
  input is pinned because the en-us+f3 synthesis varied between runs.
  Input hashes cover uncompressed mono PCM16, including leading silence
  and excluding the trailing silence supplied by the test. The assistant
  hash covers uncompressed output before queue gaps.
- Each trial starts a fresh conversation. The software caller sends
  100 ms packets over a 24 kHz loopback WebSocket after session creation.
  The host and client share the Strix. No acoustic echo, real microphone,
  physical audio output or WAN is measured. GPU clocks and power were
  unrestricted. The device was shared. No-cue controls for the default
  sampler overlapped a CPU build and are scored for content only.
- [Playback](timeline.py) starts each chunk at the later of receipt and
  the previous chunk's end. Audible activity uses a peak threshold of
  260/32768. This can include a loud artifact or miss a weak consonant.
  All gaps use the last active caller sample. A negative gap on a
  multi-turn recording simply means the assistant had already spoken.
  For the France correction, take the last active sample of the old
  reply relative to 8.013 s, then the first active sample of the new
  reply relative to 11.238 s. Do not count the intended gap between
  separate replies as an underrun.
- The endpoint is the first sound, which may be an acknowledgment.
  Assistant text is model output, not an independent transcription of
  audible speech. Content judgments here concern the task requested,
  with no rating of pronunciation or naturalness. A fixed recording
  tail can censor a long answer. Silence and background speech need
  broader testing with real callers before choosing production defaults.

## Reproduce

Use the [packaged Gufo](../README.md#install), Python 3.11+ with
`websockets` 16 or 17, eSpeak NG and FFmpeg. Use one fixture directory
for the whole comparison. Keep the two official GGUFs side by side
with the same audio components. The command below assumes the
`weights` variable from the project README.

```bash
fixtures=$(mktemp -d)
bench="$PWD/bench"
(cd "$fixtures" && bash "$bench/fixtures.sh" && bash "$bench/turns.sh")
python3 bench/head.py --gufo "$PWD/result/bin/gufo" --weights "$weights" \
  --input "$fixtures/caller16.wav" --output "$fixtures/head"
```

Start the [voice server](../README.md#realtime-websocket) with one
decoder and one set of options at a time. For each configuration
give the output directory a new name. Repeating the same inputs is
necessary because turn behavior affects the words and duration.

```bash
python3 bench/turns.py --fixtures "$fixtures" --output "$fixtures/q4-default"
# After running both configurations
python3 bench/compare_turns.py "$fixtures/q4-default" "$fixtures/q8-default"
python3 bench/head.py bench/results/head.json
```

Run the [offline Python tests](socket_README.md#offline-tests) separately
to include the mixed-input, image and tool checks.

To check a mid-speech hold, start the default voice server and run
the following with no other active client. The second command
simulates the playback reserve on a recorded correction. Omit
`--buffer-ms` for the original arrival timing.

```bash
python3 bench/hold.py --input "$fixtures/caller24.wav" --output "$fixtures/held.wav"
python3 bench/render.py --caller "$fixtures/overlap24.wav" --reply "$fixtures/q4-default/cut.wav" \
  --timeline "$fixtures/q4-default/cut.json" --buffer-ms 150 --output "$fixtures/buffered.wav"
```

The optional `--cases` list selects a subset in order. Compare
`count-hold` with `count-hold-go`, and `count-wait` with
`count-wait-continue`. Use [render.py](render.py) to hear both voices
on the same clock, following the [render instructions](CONVERSATION.md).
The summary script checks input hashes before pairing, prints the
median of the paired differences separately from the two medians,
and shows incremental text delivery times for multi-turn cases.

### Trial order and evidence

- Default turn replays used the Gufo release SDK with the optimized
  adapter. [Q4](results/turns/turn4) ran hold-go, wait-continue, halt,
  agree, correction and the mid-question pause. [Q8](results/turns/turn8)
  ran the reverse. The no-cue follow-ups ran Q4 hold then wait, Q8 wait
  then hold. Each pair used a fresh server.
- Packaged [Q4](results/turns/final4) ran math, greeting, France,
  count250, pause, count0, count750, count500 and planets.
  [Q8](results/turns/final8) ran the reverse. The 250/500/750 values
  are added silence in milliseconds. “Pause” in this list means a
  gap in the middle of a question.
- [Binary Q4](results/turns/binary4) used the same SDK build as the
  turn tests. It ran the Q4 order above, then hold-go, agree and
  correction. A second run added hold, wait and wait-continue. The
  planets input was replayed on the package with 20 s of tail silence
  after the original 9 s recording window cut off a sentence.
  [Binary Q8](results/turns/binary8) used the package for correction,
  agree, hold-go, the Q8 order above, hold, wait and wait-continue.
- The unpaced projection test ran before the socket sweeps. The release
  package adds a diagnostic on successful vector selection. The SDK
  measurements used the same packed kernel, model weights, voice and
  native settings. Neither build changed the one-second decision cadence.
