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

**Hear the interruption** — [Q4_K_M](https://raw.githubusercontent.com/mecattaf/minicpmo-gufo-extension/main/bench/samples/duplex-q4.wav)
and [Q8_0](https://raw.githubusercontent.com/mecattaf/minicpmo-gufo-extension/main/bench/samples/duplex-q8.wav).
At eight seconds the synthetic caller cuts in to ask about France.
The stereo renders preserve the measured WebSocket output timing and
overlap. The caller is louder on the left and the model on the right.
Both voices are synthetic. Playback assumes no extra device buffering.
These first captures include underruns. [Compare the answer with the raw
model audio](bench/CONVERSATION.md#does-the-wav-repeat-part-of-france).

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

[Prepare the weights and reference voice](models/README.md). Keep the
official filenames. Point `--model` at a single GGUF when both are installed.
The speech stack uses eight shared components. Both downloads together
with the optional vision component use 57.34 GiB. Choose a reference voice
you have permission to use.

```bash
weights=/tmp/mcpmo-work/models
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

For an interactive client with PipeWire, Python and `websockets` 16 or 17,
run `python3 examples/talk.py --buffer-ms 150`. Use headphones. Press
Enter to pause and resume, type `m` then Enter to mute the mic, or
`q` then Enter to quit. See [the controls](CONTROLS.md) for startup
timing, turn decisions and system instructions.

Connect to `ws://127.0.0.1:19067/v1/realtime` with no intent. After
`session.created`, send continuous 24 kHz mono PCM16 through
`input_audio_buffer.append` (base64, at most one second per append).
Read audio and transcript deltas concurrently. One `response.done`
completes one output unit. Keep the connection open through silence.
See [bench/realtime.py](bench/realtime.py) for a working client.

Leave turn detection and input transcription null. Manual commits,
`response.create` and turn items are rejected. `input_audio_buffer.clear`
discards unprocessed partial input. `response.cancel` can interrupt an active
response callback. It cannot rewind processed inputs or cut an in-progress
native inference step. Ordinary spoken interruptions use the microphone.
The built-in browser page has turn-based controls.

## Scope and compatibility

- Gufo 0.45.0 is the floor. Stock v0.45.0 supports continuous CLI input.
  The socket needs [Gufo #2707](https://github.com/gufo-org/gufo/pull/2707).
  The flake carries a [backport](packaging/gufo-0.45-duplex.patch) to
  the release. The patch for [main at a8c1d609](packaging/gufo-main-duplex.patch)
  uses the newer Rust model table. Apply one matching patch only. Once
  upstream includes the API, use its SDK and rebuild the module.
- One active conversation per server. The first is preloaded. A fresh
  model context reuses the weights after disconnect. Send short appends and keep
  consuming replies. Only short sessions have been tested.
- This is voice chat. Standalone transcription, standalone TTS, text-only
  generation, tool calls and video input are outside these providers.
  Use `--system` and `--seed` with `gufo speak` for custom instructions
  and sampling seeds. The speech path uses the five-step Token2Wav cache.
- The [development notes](packaging/README.md) cover the standalone SDK
  build, the stock CLI option and the reused Qwen4 kernels. See also the
  [licenses and dependency notices](THIRD_PARTY_NOTICES.md).
