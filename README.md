# MiniCPM-o 5.5 for Gufo

Have a spoken conversation with [OpenBMB MiniCPM-o 5.5](https://huggingface.co/openbmb/MiniCPM-o-5_5)
on Strix Halo. Keep sending microphone audio while the assistant speaks. The
model decides when to listen, answer or yield. It can change course when
interrupted. Each model step consumes one second of audio.

The extension runs OpenBMB's native C++ duplex engine **inside Gufo**.
It registers `minicpmo-duplex` for `gufo speak --mode chat` and
`minicpmo-realtime` for the Gufo voice WebSocket. Both use the same
weights and one persistent conversation per stream. No separate inference
server, Python model runtime or cloud account is needed.

**Read the [tuning guide](TUNING.md) before choosing settings for an application.**
Test a correction, a busy screen and a delayed tool result with your
own input. A shorter startup delay, a more detailed picture or a large
context can each change how a conversation feels. See the [release
notes and measurements](RELEASES.md), [live API](REALTIME.md) and
[voice setup](VOICE.md).

**Hear the example client cut playback** on
[Q4](https://raw.githubusercontent.com/mecattaf/minicpmo-gufo-extension/main/bench/samples/gate-q4.wav)
or [Q8](https://raw.githubusercontent.com/mecattaf/minicpmo-gufo-extension/main/bench/samples/gate-q8.wav).
These replays use `--adaptive-buffer --interrupt-dbfs -35`.
Listen at eight seconds for the caller's correction. The mic trigger
stops playback quickly. The answer follows about three to four seconds
after the caller finishes.
[How we timed it](bench/DUPLEX.md#what-a-stop-sounded-like).

**Earlier model-driven interruption** — [Q4_K_M](https://raw.githubusercontent.com/mecattaf/minicpmo-gufo-extension/main/bench/samples/duplex-q4.wav)
and [Q8_0](https://raw.githubusercontent.com/mecattaf/minicpmo-gufo-extension/main/bench/samples/duplex-q8.wav).
At eight seconds the synthetic caller cuts in to ask about France.
The stereo renders preserve the measured WebSocket output timing and
overlap. The caller is louder on the left and the model on the right.
Both voices are synthetic. Playback assumes no extra device buffering.
These first captures include underruns. [Compare the answer with the raw
model audio](bench/CONVERSATION.md#does-the-wav-repeat-part-of-france).

See [the mixed-input results](bench/DUPLEX.md) for what both decoders
heard, saw and remembered during the same conversation.

## Choose weights

Pick **Q4_K_M** or **Q8_0** explicitly with `--model`. Both expose the
same microphone, voice and [conversation controls](CONTROLS.md).
Q4 uses about 14.7 GiB less disk. There is no established quality winner.

| Official decoder | Disk including optional vision file | CLI decode | WebSocket gap |
| --- | ---: | ---: | ---: |
| Q4_K_M | 22.97 GiB | 53.99 tok/s | 1.57 s |
| Q8_0 | 37.63 GiB | 42.72 tok/s | 1.72 s |

The [Strix Halo tests](bench/TURNS.md) measure two different things.
CLI decode is the median language model rate during unpaced replays
(four Q4, two Q8). The gap is the median time from caller speech end
to first audible playback over loopback at four start offsets. The
median paired difference was 57 ms. Q4 had one 2.05 s stall later
in the answer. Both quants can talk over a spoken interruption.

Try “wait until I say continue” for a conversational pause. Use the
client's manual hold for a predictable stop. See the [earlier CLI
benchmarks](bench/README.md) and [WebSocket results](bench/CONVERSATION.md)
for the initial implementation.

## Install

Requires Linux x86-64, gfx1151, ROCm device access and Nix with flakes.
The flake pins Gufo **v0.45.0**, applies the voice API change and uses
Gufo's own SDK module installer. It provides an isolated executable.
The checkpoint, voice WAV and test recordings are separate from the package.

```bash
nix build --accept-flake-config
./result/bin/gufo diagnose --section extensions --json
export PATH="$PWD/result/bin:$PATH"
```

[Prepare the weights and reference voice](models/README.md), then return
to the extension root. Set `weights` to the same directory you used for
the download. Keep the official filenames. Point `--model` at a single
GGUF when both are installed.
The speech stack uses eight shared components. Both downloads together
with the optional vision component use 57.34 GiB. Choose a reference voice
you have permission to use. The WAV is an audio prompt. The renderer
loads a separate five-step speaker template from the model directory.
[Prepare a matching pair](VOICE.md) to change both.

```bash
weights="$HOME/models/MiniCPM-o-5_5-gguf"
model="$weights/MiniCPM-o-5_5-Q4_K_M.gguf"
voice="$weights/assets/ref_audio_en_16k.wav"
```

## Talk

Use headphones. There is no acoustic echo cancellation. With PipeWire
on the same machine, wait for initialization, speak and leave the microphone
running. Use Ctrl-C to disconnect.

```bash
pw-record --raw --format s16 --rate 16000 --channels 1 - |
  examples/stream "$weights" Q4_K_M |
  pw-play --raw --format s16 --rate 24000 --channels 1 -
```

[examples/stream](examples/stream) routes the audio through a dedicated
pipe. Only the model and Gufo need to run on the GPU machine. You can
put the middle command behind `ssh -T` and use the audio devices on
the client. Set `GUFO` to an absolute executable and `VOICE` to a custom
reference WAV if needed. Avoid speaking before the model has loaded as
microphone input may queue during startup.

For a recorded request, supply a mono WAV. The driver converts it to 16 kHz,
pads the final unit, then supplies silence to give the model time to finish.
WAV output contains generated audio only. The session can also choose silence.

```bash
gufo speak --mode chat --model "$model" --voice "$voice" --context 8192 \
  --audio question.wav --output answer.wav --format json
```

With `--audio -`, send signed little-endian 16 kHz mono PCM16, including
silence. EOF ends the stream. An output FIFO gets raw 24 kHz mono PCM16,
a regular file gets a WAV header. `--max-frames` bounds one-second input
units. For development, `MCPMO_METRICS_FILE` writes JSONL with timings
and assistant text. Treat logs as conversation data.

## Realtime WebSocket

```bash
gufo serve asr --model "$model" --minicpmo-voice "$voice" \
  --context 8192 --host 127.0.0.1 --port 19067
```

Open a second terminal at the extension root with Python 3.11+ and
`websockets` 16 or 17. Try a typed arithmetic question over nine seconds
of silent PCM. Choose a new output directory for each run.

```bash
python3 bench/socket_replay.py --out probe-run --cases probe --wav
```

Check `probe-run/probe.json` for the receipts and answer. The WAV holds
assistant audio only. Add `--mode text` to skip synthesis.

For interactive use, run `python3 examples/talk.py --adaptive-buffer` with
headphones and PipeWire. Try `/say What did
I just ask?` then Enter. Press `l` then Enter to let the model listen
quietly, or `x` then Enter to interrupt it. Run `python3 examples/talk.py --text-output`
on its own to disable synthesis. This client always opens the mic. It handles
speech and typed messages. Use [the controls](CONTROLS.md) to choose between
holding playback, ducking volume and interrupting an answer. With
headphones, try `--interrupt-dbfs -35` to discard queued speech on mic
activity. The [measured cut](bench/DUPLEX.md#what-a-stop-sounded-like)
took about 138 ms in a clean replay. Echo and noise can trigger it.

For pictures, install the matching [vision file](models/README.md).
Start the same server with `--minicpmo-vision`. For occasional fine
desktop detail, set `image_max_slices` to 6 on just that picture.
More tiles cost time and context. A tight crop can be faster.
[Compare picture detail, reading accuracy and speed](bench/VIDEO.md#choosing-a-detail-level-for-1080p).
The [full sweep](bench/VIDEO.md) also covers 360p, 540p and 720p.

Connect to `ws://127.0.0.1:19067/v1/realtime` without an intent.
After `session.created`, configure output, instructions and tools before the
first input. Send continuous 24 kHz mono PCM16, including silence, through
`input_audio_buffer.append`. Read replies concurrently. Each completed
second produces a receipt, even while the model listens. Send an optional
picture, typed text and listening controls on that same sample clock.

- [Realtime protocol and examples](REALTIME.md) covers timing, structured
  calls, results and error handling.
- [Replay tests](bench/socket_README.md) exercise this path without devices.
  [Audio only](bench/realtime.py) uses the smaller continuous interface.

## Scope and compatibility

- This release needs Gufo 0.45.0 with the packaged host patch, which the
  flake applies. It does not build on stock v0.46.0 or on current `main`.
  Stock v0.45.0 (API 0.3.138) refuses the manifest (`>= 0.3.141`); for
  continuous CLI input there, follow the [CLI-only
  steps](packaging/README.md).
  [Gufo #2707](https://github.com/gufo-org/gufo/pull/2707) merged after
  v0.46.0 with a continuous socket whose interface differs from this one. This checkout also needs the follow-up for annotations,
  unit receipts and asynchronous tool results, plus the separate change for
  [application updates and detail selection](REALTIME.md#application-events-and-per-picture-detail). The flake carries both in
  the [release patch](packaging/gufo-0.45-duplex.patch). A separate
  [main patch](packaging/gufo-main-duplex.patch) targets a8c1d609 and no
  longer applies to `main`.
  Use one matching patch and rebuild the module against that host.
  Each speaking unit here ends a response. Group them by turn ID.
  The merged upstream version groups several units into one response.
  Its SDK differs. An API version check alone cannot establish compatibility.
  Avoid layering these patches over an updated upstream voice API.
- If the bundled module is missing, unset `GUFO_EXTENSIONS_DIR` before
  starting the packaged Gufo. An inherited setting overrides its default.
- Typed input and text output still need a running audio stream, which
  can be silent. There is no plain text chat. Changing between text and
  spoken output needs a new session.
- A session with tools does not slide its context. At `--context 8192` it
  lasts about five minutes. Use 32768 and see
  [the limit](REALTIME.md#hand-off-a-task).
- A server admits one conversation at a time. Connections share weights.
  Each reconnect gets fresh context. Keep the socket on loopback or use a
  secure tunnel. The built-in browser page uses turn-based controls.
- Your application supplies frames, timestamps and microphone samples.
  It owns playback, approval, execution and cancellation of external work.
  There is no standalone transcription or standalone TTS provider here.
  The speech path uses the five-step Token2Wav cache. For `gufo speak`,
  use `--system` and `--seed` for instructions and sampling seeds.
- The [development notes](packaging/README.md) cover the standalone SDK
  build, the stock CLI option and the reused Qwen4 kernels. See also the
  [licenses and dependency notices](THIRD_PARTY_NOTICES.md).
