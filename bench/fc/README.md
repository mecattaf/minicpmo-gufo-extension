# Tool calls and application updates during duplex speech

> These recordings and the scripts that made them belong to v0.2.1, which
> used its own events on a patched Gufo 0.45.0. To repeat them, check out
> the `v0.2.1` tag. Some of the scripts named here exist only there.
> [items](../items/README.md) tests the current events.

The [socket tests](#socket-fixture) use Gufo's realtime API. They cover
[independent updates](#application-updates-and-delayed-results),
[context exhaustion](#an-update-at-context-exhaustion) and
[long sessions](#long-tool-sessions-and-reconnect) with synthetic data.
The tests supply results themselves. There is no tool executor.

## Native probe

This standalone test calls the pinned OpenBMB engine directly. It runs one
session per process, with a single input frame in flight. The test itself
supplies a mock forecast. It never runs a tool, contacts a weather service or
starts Gufo. The [probe](probe.cpp) shows the prompt and the complete function
schema.

### What happened on Strix Halo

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

### Reproduce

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

## Socket fixture

Use the [packaged Gufo and matching extension](../../README.md#install).
Run one dedicated server at a time on loopback. Keep the same quant,
reference voice and default startup instructions across comparisons.
The client selects its tools and instructions before sending audio. The
new tests require the [capabilities and receipts](../../REALTIME.md#application-events-and-per-picture-detail)
in this build. Check the advertised features when testing other hosts.

Run client commands from the extension root in a second terminal. Use
Python 3.11+, websockets 16 or 17, eSpeak NG and FFmpeg. Scene generation
requires Pillow 10.1 or later. No native probe build, microphone, speakers
or desktop capture are needed. Keep this shell open and use new output
paths for each run. Unit numbers on the socket start at one.

```bash
fixture_script="$PWD/bench/fc/fixtures.sh"
fc_dir=$(mktemp -d)
url=ws://127.0.0.1:19067/v1/realtime
(cd "$fc_dir" && bash "$fixture_script")
python3 bench/scenes.py "$fc_dir/scenes"
request="$fc_dir/frames/request.wav"
camera="$fc_dir/scenes/camera/0.png"
```

## Application updates and delayed results

In the server terminal, set [`model` and `voice`](../../README.md#install),
install the vision component and start Gufo. Leave the picture default
at one and allow up to six slices per picture.

```bash
OMNI_O5_FC_WINDOW=0 OMNI_SLICE_CAP=6 gufo serve asr \
  --model "$model" --minicpmo-voice "$voice" --minicpmo-vision \
  --context 16384 --host 127.0.0.1 --port 19067
```

In the client terminal run [events.py](events.py) with the synthetic
red-ball picture. The audio control keeps the existing playback queue.
The cut adds an interrupt and estimates a local flush.

```bash
python3 bench/fc/events.py --url "$url" --fc-wav "$request" --camera "$camera" \
  --mode audio --out "$fc_dir/camera-control.json"
python3 bench/fc/events.py --url "$url" --fc-wav "$request" --camera "$camera" \
  --mode audio --cut --out "$fc_dir/camera-cut.json"
python3 bench/fc/events.py --url "$url" --fc-wav "$request" --camera "$camera" \
  --mode text --out "$fc_dir/camera-text.json"
```

To keep pictures entirely outside the conversation, restart the same
server without `--minicpmo-vision`. Run the following in the client
terminal. The caller still sends continuous audio in text output mode.

```bash
python3 bench/fc/events.py --url "$url" --fc-wav "$request" --no-vision \
  --mode audio --cut --out "$fc_dir/delegate-cut.json"
python3 bench/fc/events.py --url "$url" --fc-wav "$request" --no-vision \
  --mode text --out "$fc_dir/delegate-text.json"
```

Each invocation opens two connections. The first is unpaced. It checks
ordinary-mode rejection, UTF-8 byte limits, malformed messages,
duplicate IDs, the eight-entry queue, retry after rejection and FIFO
order across clear, typed input and interruption. It disconnects with
a pending weather call and unconfirmed updates. The second connection
rejects the old result before the next request. When the same public
call ID recurs, the **client** blocks the old callback by checking which
socket owned it. In an application treat unconfirmed work as unknown
and reconcile with its source before retrying.

The second connection sends 24 seconds of input in 20 ms packets. Use
`--fast` only for unpaced checks. The protocol checks follow this sequence.

| Input | Expected evidence |
| --- | --- |
| Paris request, then math two units after the call | One structured weather request. Starting the call leaves `consumed_results` empty. |
| Unit 6 | Typed correction, optional picture and optional interrupt share the annotation. The independent update receives a queue acknowledgement. |
| Unit 7 | The first update's ID appears once in `consumed_events`. |
| Eight units after the call | A second update and the weather result arrive during quiet observation. The same processed unit lists the update ID and public call ID in separate arrays. |
| Units 6–14, then 15 | Quiet units allow no replies or new calls. Unit 15 asks a fresh recall question. |

Inspect `updates`, `tool` and `receipts` for ordering. Queuing, consuming
and answering are separate. A receipt grants no authority to act. The
compact report omits event bodies, tool arguments, results and transcripts.
`score` checks words for the correction, both updates, ball color and
forecast independently. Camera recall is null without a picture. A word
match can include a guess or negation. A completed run can miss a word.

Paced audio runs count queued samples at correction and old packets
arriving afterward. The simulated drop and stale counts assume an
immediate 24 kHz player. Use [the example replay](../socket_README.md#exercise-the-example-controls)
to exercise actual client queue handling. Neither test measures device
latency. A late unit finishes more than one second after its scheduled end.

For a separate older server that omits the application event capability,
run `python3 bench/fc/events.py --url "$url" --legacy --out "$fc_dir/legacy.json"`.
This checks explicit rejection on that server. A current session with
`application_events: false` before tools are configured is a different case.

## An update at context exhaustion

Start a fresh server with the function-calling window disabled. The
[limit probe](event_limit.py) only needs websockets and synthetic silence.
It writes one JSON record to standard output.

```bash
# Server terminal
OMNI_O5_FC_WINDOW=0 gufo serve asr --model "$model" --minicpmo-voice "$voice" \
  --context 4096 --host 127.0.0.1 --port 19067
```

```bash
# Client terminal
python3 bench/fc/event_limit.py --url "$url" --mode text > "$fc_dir/limit.json"
```

Each unit queues a 1,024-byte observation. The test requires at least one
successful consumption and an explicit `context_full` within 16 attempts.
The failing unit must have no processed receipt. A clear must report the
last completed sample boundary and a further update must fail. Check
`unconsumed_id` and `reset_consumed` for reuse on a fresh socket.
The probe also compares initial context occupancy across connections.

## Long tool sessions and reconnect

For [endurance.py](endurance.py) start a fresh server in the server
terminal. Use a separate output file for each context size and window
setting. Keep ordinary voice and tool-enabled sessions separate.

```bash
OMNI_O5_FC_WINDOW=0 gufo serve asr --model "$model" --minicpmo-voice "$voice" \
  --context 32768 --host 127.0.0.1 --port 19067
```

In the client terminal run

```bash
python3 bench/fc/endurance.py --url "$url" \
  --fc-wav "$fc_dir/frames/request.wav" \
  --fast --out "$fc_dir/long-tool.json"
```

The script sends the spoken Paris request, 900 seconds of forced listening
and a typed Oslo request on one socket. Each request has a 24-second window.
It injects a math question two units after a call, returns a synthetic
forecast eight units after the call and checks that a duplicate is rejected.
It never executes tools. It opens a fresh socket even after a failure, checks
that a stale ID is rejected before the first call, repeats the Paris request
and compares the first unit's context occupancy. Check `summary.answers` for
the forecast match separately from the transaction checks.

The default pace is one whole audio packet per second. `--fast` preserves
the sample clock and skips waits. This measures capacity, with no simulation
of playback. Use `--mode audio` for voice output. For a shorter check, set
`--seconds` to the desired number of quiet units.

To probe exhaustion, restart this server with `--context 8192` and run
the following client command. It requires an explicit `context_full` and
a successful fresh session. Other failures remain failures.

```bash
python3 bench/fc/endurance.py --url "$url" --fc-wav "$fc_dir/frames/request.wav" \
  --fast --expect-full --out "$fc_dir/full.json"
```

To exercise the experimental function-calling window with mixed input,
restart with `OMNI_O5_FC_WINDOW=1`, `--context 8192` and
`--minicpmo-vision`. Leave the two context threshold variables unset.
The following retains the first 900 seconds of the walk's samples, typed
notes and on-time pictures, with forced listening throughout.

```bash
python3 bench/mixed.py --long "$fc_dir/walk-input"
python3 bench/fc/endurance.py --url "$url" --fc-wav "$fc_dir/frames/request.wav" \
  --fixtures "$fc_dir/walk-input" --fast --out "$fc_dir/window-walk.json"
```

### A pending result across a context trim

The short `--crossing` fixture uses fixed thresholds to put the first
visible drop in context occupancy on a quiet result unit. Use a fresh
server with the [experimental window patch](../../packaging/fc-window-option.patch).
These thresholds are specific to this probe.

```bash
# Server terminal
OMNI_O5_FC_WINDOW=1 OMNI_O5_CONTEXT_MAX_TOKENS=820 OMNI_O5_CONTEXT_LOW_TOKENS=760 \
  gufo serve asr --model "$model" --minicpmo-voice "$voice" --minicpmo-vision \
  --context 8192 --host 127.0.0.1 --port 19067
```

```bash
# Client terminal
python3 bench/fc/endurance.py --url "$url" --fc-wav "$fc_dir/frames/request.wav" \
  --crossing --fast --mode text --out "$fc_dir/crossing.json"
```

Twelve quiet units precede a 24-unit Paris request and response window.
The test requires occupancy to rise above 820 cells while the call is
pending. The first decrease must occur on the result unit and take
occupancy to at most 760 cells.
The preceding unit and the result unit must both stay quiet. The next
unit asks for the forecast. The expected keyword is rain, then snow on a
fresh connection. Check `long.summary.crossing` against the server's
window diagnostics. Occupancy changes alone cannot establish what content
survived. The fixed fixture excludes `--seconds`, `--fixtures` and
`--expect-full`.

The native [trim loop](https://github.com/OpenBMB/llama.cpp-omni/blob/de250a94fbeb31711891e702b12963002bf676a7/tools/omni/omni.cpp#L1478)
keeps at least one unit. The low target is best effort. To reproduce
the stricter probe use `OMNI_O5_CONTEXT_LOW_TOKENS=720` on the server
and add `--crossing-low 720` on the client. This check failed on Q8
even though the result arrived and the forecast was correct.
[Compare the receipts](../DUPLEX.md#a-result-arrives-during-a-context-trim).

### Verify endurance traces

[endurance_report.py](endurance_report.py) reads one or more full
`endurance.py` traces offline. Pass only files you generated. The report
writes one JSON line per trace and exits unsuccessfully if any row lists
issues.

```bash
python3 bench/fc/endurance_report.py "$fc_dir/long-tool.json" "$fc_dir/full.json" \
  "$fc_dir/window-walk.json" "$fc_dir/crossing.json" > "$fc_dir/endurance.jsonl"
```

Check `long` and `reset` separately. The verifier checks sample continuity,
calls and arguments, delayed result timing, forecast keywords and initial
context occupancy on reconnect. `step_ms` gives the median, p95 and maximum
of the processed receipt's reported time. Read the literal `text` entries
for meaning. These files retain public assistant output. Use only synthetic
inputs. For explicit consumption IDs use [events.py](events.py).

## Quiet observation on the Gufo socket

[quiet.py](quiet.py) uses the real Realtime transport and the same synthetic
request. Use the [vision-enabled server](#application-updates-and-delayed-results)
and the [socket fixture](#socket-fixture) above. The client uses the
red-ball camera fixture from [scenes.py](../scenes.py).

```bash
python3 bench/fc/quiet.py --url "$url" \
  --fc-wav "$fc_dir/frames/request.wav" \
  --camera "$fc_dir/scenes/camera/0.png" --mode text --out "$fc_dir/quiet-text.json"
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
python3 -B -m unittest discover -s bench/fc
test_build="$PWD/bench/fc/build.sh"
cd "$(mktemp -d)"
"$test_build" --adapter-test
./fc-adapter-test
```

Link it to the v0.2.1 library. Built with newer Gufo kernels,
`libggml-hip.so` needs a memory function that only a Gufo host provides,
so standalone programs no longer link with it.

[The C++ test](adapter_test.cpp) links the real parser and call manager
and substitutes synthetic events for GPU decoding. It checks invalid tool
schemas, private diagnostics, malformed results, duplicate and stale IDs,
unknown functions, malformed arguments and the zero-private-step check for
quiet observation. The socket test checks public output and timing.
A forced quiet interval defers an unfinished private stream. It does not
cancel outstanding tool requests or flush audio already sent to a client.

The engine retains token IDs and call bookkeeping until the session closes.
Keep tool results short enough to fit the remaining model context. Check
`consumed_results` on a successful processed unit before marking a queued
result delivered. Never send secrets in prompts, updates, tool definitions
or results. The model can refer to their contents when speaking.
