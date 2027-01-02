# Controlling a MiniCPM-o conversation

## Speaking to the model

Try “pause”, “wait until I say continue”, “go on”, “stop” or a new
question while it is speaking. These are ordinary utterances. The model
can acknowledge a request out loud, talk over it, restart on its own or
pick up a different part of a task. A spoken “stop” is a poor choice
for a mute button.

The distinction matters in [the Strix tests](bench/TURNS.md). For
example, after “pause” both default configurations began another response before the
recorded “go on” reached them. Reading the final transcript alone
makes the exchange look like a successful pause and resume.

A [system instruction](bench/TURNS.md#can-a-system-instruction-help)
also helped both quants wait through silence in this test. On resumption
Q4 repeated the last number and Q8 continued at the next one. Use the
local hold when the exact position matters.

## Local controls

Start [the Gufo voice socket](README.md#realtime-websocket). On the
client, use headphones, PipeWire, Python 3.11+ and `websockets` 16 or 17.
Use the same machine or forward localhost over SSH. The microphone
stream is unencrypted on a plain WebSocket.

```bash
python3 examples/talk.py --buffer-ms 150
```

| Key | What the client does | What Gufo sees |
| --- | --- | --- |
| Enter | Hold playback at the next 20 ms block. Enter again resumes queued samples in order. | No new microphone packets during the hold. A unit already submitted can finish. |
| m then Enter | Toggle microphone mute while playback continues. | Zero samples replace microphone input. Time advances and the model can speak. |
| d then Enter | Lower or restore the queued audio over 20 ms. The default reduction is 12 dB. | Playback advances normally and microphone input continues. |
| x then Enter | Flush local playback immediately and drop the rest of the open reply. | `response.cancel`. The model stops and only listens for the next unit. Keep the microphone running. |
| /say TEXT then Enter | Send a typed message. | A user item, up to 2,048 UTF-8 bytes. |
| /note TEXT then Enter | Send an [application message](REALTIME.md#send-an-update-while-the-user-is-speaking). | A system item. |
| /look FILE then Enter | Show a PNG or JPEG at high detail. | A user item with a picture. Needs `--minicpmo-vision`. |
| q then Enter | Close the connection and release the audio devices. | End of conversation. A reconnect starts with fresh context. |

Choose `--duck-db 1` through `--duck-db 60` for the volume reduction.
Ducking cannot recover words you missed while the volume was low.
Use Enter if the next word must wait for you. An interrupt discards queued
audio and cannot restore it. Messages sent while holding wait for the
microphone to resume. The client says when the model has read one. With `--text-output`, the
example skips the speaker process and writes assistant words to stdout.

The microphone stays open during hold and mute. Captured blocks are
discarded locally. Devices can still play samples already submitted to
them. The transcript shows generated text, which can run ahead of
playback. A network failure ends the session. A hold does not persist
across a disconnect.

### Automatic interruption with a headset

Try `python3 examples/talk.py --interrupt-dbfs -35` on a quiet microphone.
This optional client feature triggers the same cut as `x` during queued
playback. It requires audio output. It leaves
the microphone samples intact. Leave it off for model-driven turns.

The gate arms after six quiet 40 ms windows. It triggers on four active
windows in the last five, including the latest. An active window has an
RMS level at or above the configured threshold. More negative values
make it more sensitive. An onset during idle playback consumes the
trigger. Mute and hold disable it.

A cough, keyboard noise or echo can discard an answer. Speech without
a quiet lead-in can be missed. The model may start a new reply while you
are still talking. See [the measured overlap](bench/DUPLEX.md#what-a-stop-sounded-like).
Use `d` for reversible attenuation or Enter for an exact local hold.

### Playback timing

The default plays on the next 20 ms tick. For a fixed reserve,
`--buffer-ms` accepts 0 to 500 and inserts that much silence whenever
new audio reaches an empty queue, including halfway through a reply.

If you hear gaps, try `--buffer-ms 150`. It cannot hide a long stall. The
client aborts if queued audio exceeds five seconds.

If Gufo reports a failed `response.done`, the client stops and shows
the reported reason, even if you already saw part of the transcript.
A cancelled reply leaves the conversation open.

## Model settings

Choose the decoder explicitly via `--model`. Both Q4_K_M and Q8_0
support the same settings. These flags apply to `gufo serve asr`
and configure the whole server. Omit them to reproduce the original
sampling behavior.

| Option | Effect |
| --- | --- |
| `--minicpmo-voice PATH` | Required reference WAV for the speaker. |
| `--minicpmo-startup-listen N` | Force the first N one-second units to listen. Default 3, range 0–3. Zero allows an immediate decision after the first complete unit. |
| `--minicpmo-speak-threshold P` | Switch to a binary decision at the start of a turn. Begin speech when the probability of speaking exceeds P, strictly between 0 and 1. Omit for native token sampling. |
| `--minicpmo-tts-temperature T` | Speech-code sampling temperature. Default 0.8, range 0.1–2. See [prosody](PROSODY.md). |
| `--minicpmo-system TEXT` | Optional instructions in the native duplex prompt, up to 2,048 tokens. For example, ask for concise answers or for the model to wait through pauses. |
| `--minicpmo-vision` | Load the optional F16 vision model. Pictures are otherwise refused. |
| `--minicpmo-max-slices N` | Enable up to 1–9 tiles per picture, plus the overview. The native default is one overview. |

For brief questions, try changing only `--minicpmo-startup-listen 0`
first. For a separate experiment, add `--minicpmo-speak-threshold 0.3`.
Both quants generated audio on pure silence with that combination
in [one startup test](bench/TURNS.md#can-it-speak-without-a-caller).
Use Enter to freeze the session.
Muting the microphone alone still advances the model.

Lower thresholds can cause premature replies. In binary mode
the engine normalizes the listen and speak logits against each other.
An open speaking turn stays in speak mode until the model ends it.
Changing this threshold therefore cannot implement a fast stop button.
Changing the decision path can change later words and cadence even
with the same seed.

For `gufo speak --mode chat`, use Gufo's `--system TEXT` and
`--seed N`. The default seed 0 selects this extension's reference
seed 42. Explicit seeds range from 1 to 4294967294. The command keeps
the native sampling and three-unit startup policy. Gufo 0.45 exposes
provider options on the serving path.

## Where the boundaries are

- Gufo receives 24 kHz mono PCM16 over the socket. The extension feeds
  the model one second of 16 kHz audio per step. A 20 ms client packet
  is a transport choice. Interruptions still need model steps.
- Clearing an input buffer discards the pending partial unit. It cannot
  undo a completed step. Cancelling a response can stop an active
  callback. The [native rollback function](https://github.com/OpenBMB/llama.cpp-omni/blob/de250a94fbeb31711891e702b12963002bf676a7/tools/omni/omni.cpp#L13787)
  targets an entire undelivered reply. There is no sample-accurate
  rewind of model memory for a partially heard utterance.
- [Items](REALTIME.md) let applications send a picture and
  words in the same unit. One image can contain a composite made by the
  caller. Capture and source selection belong to the application.
- The [tool path](bench/fc/README.md) runs its own constrained decoder.
  It starts immediately and makes its own turn decisions. The quiet unit
  after a cancel defers an unfinished call. Interrupting speech cannot retract a published
  tool call. Deal with task cancellation separately in your application.
