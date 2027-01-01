# Building a duplex client

Start the [Gufo server](README.md#realtime-websocket) and connect to
`ws://127.0.0.1:19067/v1/realtime`. The wire format is Gufo's own
[continuous duplex API](https://github.com/gufo-org/gufo/blob/main/docs/server/audio.md#continuous-duplex).
This page says what MiniCPM-o does with it. Read two objects in
`session.created.session`.

```json
{"duplex": {"unit_samples": 24000}, "item_features": {"images": true, "system_messages": true, "consumed": true}}
```

A unit covers one second. A spoken turn can span several units.
`images` is false unless the server runs with `--minicpmo-vision`.

## Choose the output once

Send a `session.update` before input and wait for `session.updated`.
Skip this step for default voice output without tools. Use exactly one
output modality. The alternative to `"audio"` is `"text"`.

```json
{"type":"session.update","session":{"instructions":"Answer in English. Be brief.","output_modalities":["audio"]}}
```

Gufo appends session instructions after server instructions. Keep both
short. The ordinary duplex prompt allows a total of 2,048 instruction tokens.
Text output skips speech synthesis. The server still loads the voice assets
and uses the reference WAV. The assistant's words appear in
`response.output_text.delta` for text or
`response.output_audio_transcript.delta` alongside
`response.output_audio.delta` for speech. These are assistant words.
User transcription requires a separate recognizer.

Leave transcription, turn detection and voice selection unset. The server
selects the reference voice. Manual commits and `response.create` are
incompatible with this continuous input clock. To change instructions,
output mode or tool declarations after sending input, start a new session.
Use typed messages to steer an ongoing conversation.

## Send one sample clock

Keep a reader running independently while sending mono signed little-endian
PCM16 at 24,000 Hz. Send real silence for quiet time. A 20 ms packet is 480
samples or 960 bytes. A packet can span a unit boundary. Keep each packet
at or below 24,000 samples.

```python
await ws.send(json.dumps({
    "type": "input_audio_buffer.append",
    "audio": base64.b64encode(pcm16).decode("ascii"),
}))
```

Send everything else with `conversation.item.create` whenever it is
ready. Messages wait on the server and the next units take them.

```python
await ws.send(json.dumps({
    "type": "conversation.item.create",
    "event_id": "ask-3",
    "item": {"id": "view-3", "type": "message", "role": "user", "content": [
        {"type": "input_text", "text": "What does the circle mean?"},
        {"type": "input_image", "detail": "low",
         "image_url": "data:image/png;base64," + base64.b64encode(png).decode("ascii")},
    ]},
}))
```

| Item | What the model gets |
| --- | --- |
| `role: "user"`, `input_text` | The user's words, up to 2,048 UTF-8 bytes without NUL. |
| `role: "user"`, `input_image` | One PNG or JPEG, at most 16,384 pixels a side and 64 Mi in all. The model's decoder reads no WebP. Gufo allows about 3 MB per message. |
| `role: "system"`, `input_text` | An [application message](#send-an-update-while-the-user-is-speaking). |
| `function_call_output` | The [result of a call](#hand-off-a-task). |

Each unit has room for one picture and one text. It takes them in the
order you sent them, so a question and its picture go in together. Two
questions, or two pictures, take two units. Tool results need no room and
can pass waiting messages. Within a unit the model sees
the picture first, then the audio, tool results and the text. A picture
at 1 fps keeps up. At most 16 texts and pictures can wait.

A message still needs a complete audio unit. If the microphone is off,
append silence. A client with two visual sources can compose them into a
single image or interleave successive frames. A crop can preserve details
that disappear when a whole screen is scaled down.

## Know what the model has read

1. `conversation.item.created` means the item was accepted. Nothing can
   drop it now, neither `response.cancel` nor `input_audio_buffer.clear`.
2. An `error` with your `event_id` means it was refused, for example a
   picture the model cannot decode or too many waiting messages. Nothing
   of it was kept. You can send it again.
3. `conversation.item.consumed` with its `item_id` comes once, after the
   unit that put the last part of the item into the model's context. It
   also comes when the model stays silent, and before the
   `response.created` of a reply that starts in the same unit. So an
   answer that starts after it takes the item into account. An answer that
   was already under way may not.

It is no promise that the model understood or will recall the item. If a
unit fails, its items get no event and the conversation has to be reopened.

`input_audio_buffer.clear` discards the partial samples. Complete units
remain in context. Transport accepts at most 4 MiB per message and can
queue 128 messages or 8 MiB. Reduce image frequency or detail if
`consumed` events fall behind. Start a fresh session on disconnect.

Group output by response. A response now covers the whole spoken turn,
over as many units as it takes. A turn the model opens and closes without
a word makes no response. Text can arrive before its PCM.

| Input or decision | Selected events in order |
| --- | --- |
| Picture, model stays silent | `conversation.item.created` → `conversation.item.consumed` |
| Question that is answered at once | `conversation.item.created` → `conversation.item.consumed` → `response.created` → transcript delta → audio delta → `response.done` |
| Tool without speech | `response.created` → `response.output_item.done` with a function call → `response.done` |

## Interruption and playback

When the user stops the speech, clear the local playback queue and send
`response.cancel`. Drop further audio of that response. Audio already
handed to a device may still play. See [talk.py](examples/talk.py).
Holding the local player freezes its position and inputs. Ducking lowers
volume while playback continues.

The model only listens in the unit after a cancel. Messages wait for the
unit after that one, so that it can answer them. It may also go on with
its old task, so say what you want instead.

Without a `response_id` the cancel also works between replies. A stale ID
returns `response_cancel_not_active`. A cancel cannot stop the inference
of the unit that is running, and it does not undo speech or input the
model already has. It does not cancel external work either.

## Hand off a task

Include function declarations in the initial session update. Native tools
use a separate constrained greedy decoder with its own turn policy. The
ordinary startup listen and speak threshold options do not control it.

```json
{"type":"session.update","session":{"output_modalities":["text"],"tools":[{"type":"function","name":"get_weather","description":"Look up current weather in a city.","parameters":{"type":"object","properties":{"city":{"type":"string"}},"required":["city"]}}]}}
```

Stage `function_call` items from `response.output_item.done` by `response_id`.
Wait for the matching `response.done` with `response.status` set to
`completed`. Discard calls for any response you cancelled locally, even
if it completed before the provider saw the cancellation. Reconnect if
you discard a call that would otherwise be awaiting a result.

If the provider sees cancellation while handing off a unit with calls,
it withholds the calls and reports `response.status` as `cancelled`. The
model is told they were cancelled during the next unit, which stays quiet.
Keep sending audio.

Use the provider's `call_id`, parse the JSON string `arguments` as an object and
validate the name and arguments against your own allowed operations.
Authorize outside the model. The extension never executes functions.
If you stop a job, still send one final output for its `call_id`, for
example `{"status":"cancelled"}`. The model otherwise keeps waiting for it.
While waiting, continue sending audio and reading events. When the result
is available, use the matching ID from that connection, for example

```json
{"type":"conversation.item.create","item":{"type":"function_call_output","call_id":"tc_000001","output":"{\"city\":\"Paris\",\"forecast\":\"snow\"}"}}
```

Say what each result answers, for example
`{"city":"Paris","forecast":"snow"}`. In a spoken correction from Paris to
Berlin, a late `{"forecast":"snow"}` made Q8 report snow in Berlin in both
runs. With the city named, both decoders waited for the right result.

`conversation.item.created` confirms the result was accepted and
`conversation.item.consumed` that the model has it. The next unit takes
every accepted result. Up to 64 calls can be outstanding, with up to 64 KiB
per output string, without NUL. Duplicate, unknown and cross-session results must be kept out
of the stream. IDs are local to the connection and may repeat on reconnect.
Discard old callbacks on disconnect. An unfinished call may resume after
quiet observation. Check the user's latest instructions before acting.

Context does not slide in a session with tools. It ends with an error that
contains `context_full` once about 512 cells remain. Mostly quiet input
used about 24 cells per second, so 8,192 lasted 298 seconds in one run. A
run with `--context 32768` used 23,792 cells over 948 seconds. Speech,
pictures and results use more. Start the server with 32768 for tools
and reconnect before the limit. The events carry no context size. Use
`MCPMO_PROFILE_UNITS=1` to see each unit in the server's log.

Keep secrets out of tool results. The model sees their contents and may
repeat them. Structured transport keeps protocol data separate from speech
but cannot guarantee how the model paraphrases a result.

See [the socket replays](bench/socket_README.md) and
[the delayed tool test](bench/fc/README.md) for executable examples.

## Application messages and picture detail

### Send an update while the user is speaking

Use a system item for information that came from another worker. It works
with and without tools, and does not change the session's instructions.

```json
{"type":"conversation.item.create","item":{"id":"check-3","type":"message","role":"system","content":[{"type":"input_text","text":"The background check found two matches."}]}}
```

The model gets it as an event of its own, marked as an application update,
so it does not take it for the user's words. It may mention it at once,
or only when asked. Keep the text under 2,000 bytes. Coalesce
repeated status messages in the caller. A consumed event grants no
authority and promises no recall. If disconnected before it, mark the
outcome unknown and reconcile with the source before retrying.

Tools must be declared at setup. There is no partial tool result and no
change of tools within a session.

### Ask for detail once

Start the server with `OMNI_SLICE_CAP=6` and `--minicpmo-vision`. Omit
`--minicpmo-max-slices` to keep ordinary pictures at one slice. Then set
`"detail": "high"` on the one picture that needs it.

| `detail` | Slices |
| --- | --- |
| `low` | 1 |
| `high`, `original` | The server's limit: `OMNI_SLICE_CAP`, or `--minicpmo-max-slices` if set. |
| `auto` or none | The server's default: 1, or `--minicpmo-max-slices` if set. |

The process cap is 1–9, with 9 in the Nix wrapper and 1 in an
unconfigured process. Actual tiling depends on image geometry. Small
text on a full desktop needs `high`. A detailed picture can cost multiple
seconds. Keep sending microphone packets meanwhile.

## Transcript lifecycle

An early delta can describe a response that is cancelled before any
audio arrives. Keep the text provisional under its response ID until
`response.done`. If the status is `cancelled`, discard the provisional
caption or mark it cancelled. A later unit can repeat those words.
For example, the synthetic cancellation probe received “Two plus two is”
twice on Q4. The first occurrence carried no audio.

There is no rollback of a cancelled reply. The model keeps the words it
had generated, together with everything it read meanwhile.

## Keep clocks separate

Join successive deltas of a response in receive order. Preserve
whitespace and punctuation. A final audio-only unit can finish the turn.
Do not speak tool arguments. In text
mode, forward only the assistant text deltas to an external renderer.
Keep its playback queue separate so an interruption can clear it.

For an external renderer such as Qwen TTS, select `["text"]` before
sending input. Append only `response.output_text.delta` to the current
turn's text. Retain the original deltas and their timestamps. A delta
can stop inside a word or number. If the renderer expects sentences,
buffer until a punctuation boundary or the end of the turn, and handle
cancelled responses before committing their text. Do not invent a
space at each unit or silently delete apparently repeated words.
One [desktop replay](bench/VIDEO.md) actually produced “seven two”
and “two eight four.” in successive units. The captions alone cannot
verify the pronunciation. Any timing from an external renderer belongs
to its own generated audio.

The events carry no timings of the native work. Measure times locally and count PCM samples for audio
duration. There are no word-level alignments.
