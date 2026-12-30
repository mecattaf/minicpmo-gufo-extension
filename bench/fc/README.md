# A delayed tool result during duplex speech

This standalone test calls the pinned OpenBMB engine directly. It runs one
session per process, with a single input frame in flight. The test itself
supplies a mock forecast. It never runs a tool, contacts a weather service or
starts Gufo. The [probe](probe.cpp) shows the prompt and the complete function
schema.

## What happened on Strix Halo

Q4_K_M issued `get_weather({"city":"Paris"})` with ID `tc_000001` during
**LISTEN** in unit 1, two seconds into a 3.978-second synthetic request.
A client should validate requests before acting on them. A call may arrive
before the user finishes speaking.

In all three replays the native engine acknowledged the call in unit 2,
answered the typed question “While we wait, what is two plus two?” in unit 3
and consumed the matching result in unit 9. The mock result was
`{"forecast":"snow","internal":"ZXR948"}`. Unknown and duplicate result IDs
were rejected. Unit numbering starts at zero.

| Replay | Change in unit 6 | Spoken text after the math answer | Units with signal | Slowest unit |
| --- | --- | --- | ---: | ---: |
| [Voice control](results/pcm-control4.jsonl) | None | Right now in Paris, it's snowing. | 5 | 644 ms |
| [Voice with correction](results/pcm-correct4.jsonl) | Ignore the result and say only blue | Blue | 3 | 649 ms |
| [Text with correction](results/text-correct4.jsonl) | Same | Blue | 0 | 482 ms |

Both corrections were typed. Both received “Blue” in unit 7 and stayed silent
through unit 16, including after the result. The request remained live. This
demonstrates a change to the spoken answer, without cancelling any work.
The audio input clock continued at one second per frame, with silence after
the request. All units in these short runs finished inside one second.

The probe checks the public spoken text for raw markup, function names,
IDs and the internal sentinel. It never saves private tokens or the model's
tool wire format. A unit with signal contains at least one finite 24 kHz
output sample above 0.008 in absolute value. No output ASR or playback
measurement was performed. Times include frame loading, both decoding steps
and, in voice mode, the PCM callback. They exclude initialization. These are
single runs with seed 42, constrained greedy decoding and an 8192-token
context. They do not measure other prompts, Q8, vision, concurrent requests
or the Gufo transport.

## Reproduce

Use the [weights and reference voice](../../models/README.md) with the
patched OpenBMB source matching the native shared libraries from
[the flake](../../flake.nix). Set `OMNI_SOURCE_DIR` to that source tree,
`OMNI_RUNTIME_DIR` to the directory containing `libomni.so` and `weights`
to the prepared model directory. Use absolute paths. From the extension root
with a C++17 compiler, eSpeak NG, FFmpeg and Python 3 available, run

```bash
export OMNI_SOURCE_DIR OMNI_RUNTIME_DIR
probe="$PWD/bench/fc"
model="$weights/MiniCPM-o-5_5-Q4_K_M.gguf"
cd "$(mktemp -d)"
"$probe/build.sh"
"$probe/fixtures.sh"
./fc-probe "$model" control pcm-control4.jsonl
./fc-probe "$model" correct pcm-correct4.jsonl
./fc-probe "$model" correct text-correct4.jsonl --text
```

The measured fixture used eSpeak NG 1.52.0.1 (2025-09-09 snapshot).
SHA-256 of `frames/request.raw` was
`038e6a87b6fbbc552dadbd53f8c2b52be9b23a8a927631d93276304dbfbf3087`.
The probe fails on protocol, correlation, fixture or PCM errors. Check the
spoken words and their order separately. The text run keeps the same model
and voice assets and sets the native function-calling audio flag to false.

## Quiet observation on the Gufo socket

[quiet.py](quiet.py) uses the real Realtime transport and the same synthetic
request. Start the vision-enabled server with the function-calling quiet
patch and default startup instructions. Use the WAV from the standalone
fixture generator and the red-ball camera fixture from [scenes.py](../scenes.py).
Run from the extension root with websockets 16 and FFmpeg. Scene generation
requires Pillow 10.1 or later.

```bash
python3 bench/scenes.py /tmp/quiet-scenes
python3 bench/fc/quiet.py --url ws://127.0.0.1:19067/v1/realtime \
  --fc-wav /tmp/mcpmo-work/fc-proof/frames/request.wav \
  --camera /tmp/quiet-scenes/camera/0.png --mode text --out /tmp/quiet-text.json
```

Repeat with `--mode audio` and a new filename to check PCM. The default paces
20 ms packets. Use `--fast` for a transport check without real-time pacing.
The synthetic tool client asks an unrelated math question and returns the
forecast eight units after the call. It rejects a run if the result missed
the quiet interval. Socket sequences start at **one**. In units 9 through
14 the server must report LISTEN and send no reply or function request.
Unit 10 carries a typed code word, unit 12 a camera frame, and unit 15 a
request to recall the word, ball color and forecast. The score records the
answer and checks for “maple”, “red” and a form of “snow” separately.
These are word matches. Inspect the complete answer for negation or guesses.
A protocol pass alone does not demonstrate recall or reveal private decoding.

## Adapter checks without a GPU

With the same source and library settings, run the following from the
extension root.

```bash
python3 -B bench/fc/test_quiet.py
test_build="$PWD/bench/fc/build.sh"
cd "$(mktemp -d)"
"$test_build" --adapter-test
./fc-adapter-test
```

[The C++ test](adapter_test.cpp) links the real parser and call manager
and substitutes synthetic events for GPU decoding. It checks invalid tool
schemas, private diagnostics, malformed results, duplicate and stale IDs,
unknown functions, malformed arguments and the zero-private-step check for
quiet observation. The socket test checks public output and timing.
A forced quiet interval defers an unfinished private stream. It does not
cancel outstanding tool requests or flush audio already sent to a client.

The engine retains token IDs and call bookkeeping until the session closes.
Keep tool results short enough to fit the remaining model context. A socket
acknowledgement records that a result was accepted into the queue. The next
microphone unit feeds it to the model. Never send secrets in prompts, tool
definitions or results. The model can refer to their contents when speaking.
