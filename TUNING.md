# Tuning a live conversation on Strix Halo

Start with **Q4_K_M**, the stock English voice, an 8,192-token context
and the native turn policy. Listen to a short question and a longer reply.
Then change one setting at a time. If you need pictures or tools, add
them after you know how the same conversation sounds with audio alone.

## Start a baseline

After [installation](README.md#install) and [weight setup](models/README.md),
run from the extension root on the GPU host.

```bash
weights="$HOME/models/MiniCPM-o-5_5-gguf"
model="$weights/MiniCPM-o-5_5-Q4_K_M.gguf"
voice="$weights/assets/ref_audio_en_16k.wav"
gufo serve asr --model "$model" --minicpmo-voice "$voice" \
  --context 8192 --host 127.0.0.1 --port 19067
```

In another terminal, with headphones, PipeWire, Python 3.11+ and
`websockets` 16 or 17, run `python3 examples/talk.py`. Wait for the
connection before speaking. This provider serves one conversation at a
time. Keep the socket on loopback or use an SSH tunnel. The example
client has no acoustic echo cancellation.

| What you notice | First change | Where |
| --- | --- | --- |
| Short opening questions take too long | Add `--minicpmo-startup-listen 0` | Restart Gufo |
| The assistant speaks during a walkthrough | Toggle quiet observation with `l` then Enter | Client |
| Speech breaks up halfway through | Try `python3 examples/talk.py --adaptive-buffer` | Client |
| Old speech continues over a correction | Press `x` then Enter and keep talking | Client and next available unit |
| Small screen text is wrong | Send a tight crop before increasing detail | Picture source |
| Input falls further behind every second | Reduce image frequency and detail. Check completion lag | Client and server |
| A long session, or any session with tools, runs out of context | Increase `--context` (32768 with tools) and monitor `context_tokens` | Restart Gufo |
| You want text only or a different speech engine | Choose `--text-output` or `output_modalities: ["text"]` | New connection |

## Slow first reply or premature speech

The initial three one-second units are listen-only by default. Set
`--minicpmo-startup-listen` to 0–3 to change this for ordinary voice.
Zero allows a decision after the first complete second. On a synthetic
“two plus two” opener, changing startup alone reduced the caller-end to
first-sound gap from 4.06 to 2.02 seconds on Q4 and from 4.12 to 1.87
seconds on Q8. Longer requests saw less benefit. A small shift in when
you start talking can move the decision across a whole unit boundary.

Leave `--minicpmo-speak-threshold` unset for native sampling. An explicit
value strictly between 0 and 1 switches to a binary listen/speak decision
at turn start. A lower threshold makes it easier to speak. Try 0.3 as a
separate experiment. With startup zero and that threshold, Q8 emitted
audio after 1.57 seconds of digital silence in one trial. Even the
defaults can produce speech on silence. The threshold cannot stop a turn
already in progress. Tool sessions use a separate turn policy and start
immediately. See [turn timing and silence tests](bench/TURNS.md).

## Interruptions and playback gaps

A spoken “stop” can leave seconds of old speech. In one [Q4 count](bench/TURNS.md#why-the-old-answer-keeps-playing)
the caller waited 987 ms for the input boundary, 330 ms for the last
chunk and 1,014 ms for playback to finish. Choose a local control when
you need a predictable stop.

- **Keep the next word.** Enter holds queued playback and stops sending
  microphone packets. Enter again resumes. Audio captured during hold
  is discarded. An already submitted unit can still finish.
- **Discard the answer.** `x` then Enter flushes local playback and marks
  the next available unit with `interrupt: true`, which implies quiet
  observation. The client suppresses stale audio through the matching
  receipt. Sound already sent to a device may still play.
- **Cut on microphone activity.** Try `--interrupt-dbfs -35` on the
  headset client. One synthetic correction triggered a local cut in
  138 ms on both decoders. This can mistake noise for a speaker.
  [Check how it arms](CONTROLS.md#automatic-interruption-with-a-headset)
  before using it. It cannot guarantee that the next answer waits.
- **Let the model observe.** `l` then Enter keeps sending input with
  `listen_only`. Buffered speech can resume later. `m` sends
  silence and permits replies. `d` lowers playback by 12 dB while both
  streams continue. Set `--duck-db` to 1–60 to change the reduction.

Start with zero playback reserve for the earliest sound. Across 50
recorded turns, `--adaptive-buffer` reduced nine within-turn gaps to one
30 ms gap. It added a median 150 ms at onset, falling to 40 ms on later
turns. A fixed `--buffer-ms 150` also waits after a mid-reply underrun,
which can stretch a gap. Choose one policy. Neither hides a multi-second
stall. Compare the [paired playback simulations](bench/socket_README.md#compare-playback-policies)
and [interactive controls](CONTROLS.md).

In a custom client, scope `response.cancel` to an active `response_id`.
Cancellation is best effort during output. Inference inside the current
append can continue. Clearing input drops partial audio and its annotation.
Neither operation retracts a published tool call or undoes heard speech.

## Voice, expression and speaking rate

Use a reference you have permission to use. The speaker WAV and the
five-step Token2Wav prompt cache both matter. Follow [custom voice
setup](VOICE.md) before comparing voices. Keep the same
decoder, words and turn policy while listening for intelligibility,
speaker similarity, phrasing and pauses.

Set server-wide guidance with `--minicpmo-system`. A socket can append
`session.instructions` before input, within a combined 2,048-token limit.
Describe the delivery you want in words. Pace and expression depend on
the model. There is no calibrated words-per-minute or pitch control.
Keep the PCM sample rate fixed. Changing it alters the timing of the
whole stream. For file-based comparisons use `gufo speak --mode chat`
with `--voice`, `--system` and the same `--seed` for each trial. Seed 0
selects 42. The CLI keeps the three-unit startup and native sampler.

## Pictures and input rate

The socket uses 24 kHz mono PCM16 in both directions. The example sends
480 samples every 20 ms, including silence. The model still steps once
per second. The raw `gufo speak --mode chat` pipe takes 16 kHz input
and returns 24 kHz audio.

Each second has **one picture slot**. For a changing view try 960 × 540
at the default detail. For a mostly static view, send changes or select
every second or fourth unit for 0.5 or 0.25 fps. Keep the microphone
clock running. A camera and desktop must share that slot. At default
detail both decoders missed a small ID on a 1920 × 1080 desktop and read
it correctly from a 640 × 320 crop in the [mixed replay](bench/DUPLEX.md).

For occasional close inspection, prefix the server command with
`OMNI_SLICE_CAP=6` and add `--minicpmo-vision`. Omit
`--minicpmo-max-slices` to keep one overview by default. Send
`image_max_slices: 6` alongside a single image and its ID. The next
picture uses the default again. An explicit server flag sets **both**
the default and the client ceiling. The process cap is 1–9, default 9
in the packaged wrapper. Read the advertised limits in `session.duplex`.
Actual tile count depends on geometry. High detail can cost several
seconds, even when the image repeats. See [resolution and cadence](bench/VIDEO.md).

## Context, tools and background updates

The accepted `--context` range is 4,096–262,144 tokens. Size the context
for the workload and available memory. For a long narrated walkthrough,
try 32,768. In a [915-second paced replay](bench/DUPLEX.md#fifteen-minute-walkthrough)
with 59 pictures, mostly quiet observation and no tools, both decoders
ended near 20,000 occupied cells. Neither fell a full second behind.
This is one workload. A sliding context can forget earlier details.

On the [socket](REALTIME.md), set the output mode and tool catalog
before input. Check capabilities again after `session.updated`. Audio
and text are alternative modes. Text skips synthesis but still requires
the voice assets. A worker can inspect a screen independently while
Gufo runs with vision disabled.

Use an annotation for user words or a picture. In a tool-enabled session,
send independent updates as `input_audio_buffer.event`. A typed correction
or interrupt defers the update. Coalesce frequent changes before the
eight-entry queue fills. Track `consumed_events` and `consumed_results`
on processed receipts. A queued ID alone cannot establish consumption.
Authorize tools in your application and keep task state outside Gufo.
Scope callbacks to their connection because IDs can repeat after reconnect.

Budget tool sessions separately. Their context never slides, so 8,192
lasts about five minutes. Start with `--context 32768`. The function-calling window is off by
default. `OMNI_O5_FC_WINDOW=1` is experimental. See the [tool endurance
and exhaustion probes](bench/fc/README.md) before enabling it. On
`context_full` or a failed response, reopen with fresh context and
reconcile any unconfirmed external work.

## Measure the bottleneck

The [Strix measurements](bench/TURNS.md) gave Q4 and Q8 median CLI
decode rates of 53.99 and 42.72 tokens/s. The paced counting test gave
median first-sound gaps of 1.57 and 1.72 seconds. These measure different
parts of a conversation. Neither establishes a voice quality winner.

1. Compare the same caller audio at several start offsets. Measure first
   audible output from the end of the question. Text can arrive earlier.
2. Track each input boundary to `response.done` or the processed receipt
   for a silent step. A growing delay indicates a backlog. Compare sent
   samples against acknowledged `sample_end`. The example client stops
   at five seconds of unacknowledged microphone input.
3. If lag grows with pictures, compare encoder time and multi-token
   prefill with audio alone. Set `MCPMO_PROFILE_UNITS=1` on a disposable
   test server for per-unit counters. Keep logs private. CLI
   `MCPMO_METRICS_FILE` includes assistant text.
4. If processing keeps up but playback breaks, compare the reserve
   policies on identical PCM. Inspect what the assistant said after
   interruptions separately from how quickly it started speaking.

For controlled experiments, `MCPMO_WAIT_FOR_PCM=1` delays provisional
text until speech is ready. Unset it for early captions.
`MCPMO_DEVICE_SNAPSHOT=1` requests GPU storage for recurrent-state
checkpoints and remains experimental. Leave `MCPMO_T2W_GRAPHS` unset
on gfx1151. Enabling capture stalled the [fifth speech chunk](bench/README.md#fifth-speech-chunk)
in testing.
See [caption timings](bench/DUPLEX.md#caption-and-cancellation-latency),
[packaging notes](packaging/README.md) and [privacy checks](bench/PRIVACY.md).

## A detailed picture occasionally

Try `MCPMO_VISION_UBATCH=512` before launching an ordinary vision
session if you often need tiled pictures. With six slices at 1080p,
a picture every two seconds let both decoders recover in the
[16-second test](bench/VIDEO.md#larger-native-prefill-batches-for-detailed-pictures).
Some individual steps were still late. The default 128 cap remains
appropriate for short audio and overview units. A larger batch can
use more memory and has no effect on tool sessions. Measure again
on your own scene before making it permanent.

For a detailed desktop try the following as a second step.

```bash
OMNI_SLICE_CAP=6 MCPMO_MOE_TILE=16 MCPMO_VISION_UBATCH=512 \
  gufo serve asr --model "$model" --minicpmo-voice "$voice" \
    --context 16384 --minicpmo-vision --host 127.0.0.1 --port 19067
```

This allows a detailed request and keeps the default at one. Then send
`image_max_slices: 6` only when needed. To benchmark every frame at
six add `--minicpmo-max-slices 6`. The environment bounds accepted
requests. The flag sets the default and narrows that bound.

`MCPMO_MOE_TILE=16` reduces wasted work when an expert has few rows
to process. It helped [large prefills](bench/VIDEO.md#gpu-tile-width-on-strix-halo).
It does not raise the one-picture-per-second limit.

For 1080p at 1 fps, try a cap of two before increasing to five or
six. On the [same synthetic editor](bench/VIDEO.md#choosing-a-detail-level-for-1080p)
both models read the number at five and both missed it at four.
Different limits choose different tile layouts. In three short
[cap 5 runs](bench/VIDEO.md#how-stable-was-1-fps), Q4 had 0 late units out
of 48, Q8 had 14. The slowest Q4 unit finished just 13 ms before the
deadline. Allow room for other GPU work. Verify any important
digits independently, even if a detailed image was accepted.

To experiment with
native speech generation, try `MCPMO_F0_BROADCAST=1` separately. It
saved around 6 ms per second of Q4 speech in one [renderer test](bench/BACKEND.md).
Leave these optional switches unset to use the original settings.
