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
| q then Enter | Close the connection and release the audio devices. | End of conversation. A reconnect starts with fresh context. |

The microphone stays open during hold and mute. Captured blocks are
discarded locally. Devices can still play samples already submitted to
them. The transcript shows generated text, which can run ahead of
playback. A network failure ends the session. A hold does not persist
across a disconnect.

`--buffer-ms` accepts 0 to 500. It inserts that much silence when
new audio reaches an empty output queue. Zero is the default. Start at
150 if you hear gaps, then reduce it if onset feels slow. It costs
latency, including after natural gaps, and cannot fix large stalls.
The client aborts if queued audio exceeds five seconds.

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
| `--minicpmo-system TEXT` | Optional instructions in the native duplex prompt, up to 2,048 tokens. For example, ask for concise answers or for the model to wait through pauses. |

For brief questions, try changing only `--minicpmo-startup-listen 0`
first. For a separate experiment, add `--minicpmo-speak-threshold 0.3`.
Both quants generated audio on pure silence with that combination
in [one startup test](bench/TURNS.md#can-it-speak-without-a-caller).
If the assistant must stay quiet, use Enter to hold the session.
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
- OpenBMB's [full model](https://huggingface.co/openbmb/MiniCPM-o-5_5)
  also supports video and tool calling. [DuFlex](https://github.com/OpenBMB/MiniCPM-o/blob/main/docs/DuFlex_en.md)
  describes steering behavior with context, instructions and tools.
  This extension exposes audio conversation and assistant transcripts.
  It does not expose a camera, agent actions or a tool-execution loop.
- The [pinned native library](https://github.com/OpenBMB/llama.cpp-omni/blob/de250a94fbeb31711891e702b12963002bf676a7/tools/omni/omni-ios.h#L89-L103)
  also has per-unit listen-only, text and image inputs. Gufo's current
  continuous socket carries microphone audio. Exposing forced listening
  while continuing to ingest speech would require a distinct per-unit
  control. Pausing the local client deliberately freezes the input clock.
