# Building a duplex client

Start the [Gufo server](README.md#realtime-websocket) and connect to
`ws://127.0.0.1:19067/v1/realtime`. This interface uses the Gufo host
patch shipped with the extension. Check `session.created.session.duplex`
for `unit_samples: 24000` and `annotations: true` before using annotations.
A unit covers one second. A spoken turn can span several units.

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

Before the packet that finishes the unit, optionally send **one** annotation.
Combine a picture, words and any controls in the same event. A user text
item also consumes the slot.
This example targets the third second, samples 48,000 through 71,999.
Use the same socket for all events. A picture is an encoded still, with no
assumption about its source. `capture_ms` is a client timestamp. Gufo
echoes it without using it to reschedule media.

```python
await ws.send(json.dumps({
    "type": "input_audio_buffer.annotate",
    "event_id": "note-3",
    "sample_start": 48000,
    "capture_ms": 2071,
    "image_id": "frame-3",
    "image": base64.b64encode(png_or_jpeg).decode("ascii"),
    "text": "Use the circle.",
    "listen_only": True,
}))
```

| Field | Contract |
| --- | --- |
| `sample_start` | Required zero-based offset of the current unfinished unit. Late, future and duplicate annotations produce errors. |
| `event_id` | Optional nonempty client ID up to 512 UTF-8 bytes without NUL. Returned as `client_event_id`. |
| `capture_ms` | Optional nonnegative integer, at most 2⁵³ − 1. |
| `image_id` | Nonempty, up to 64 UTF-8 bytes without NUL. Required for image data. Send it alone to mark a missing picture. |
| `image_max_slices` | Optional per-picture maximum. Requires vision and image data. See [detail selection](#ask-for-detail-once). |
| `image` | Standard base64, at most 2 MiB decoded. The native decoder bounds each side at 16,384 pixels and total pixels at 64 Mi. Resize at capture time. |
| `text` | One nonempty message up to 2,048 UTF-8 bytes. No NUL. |
| `listen_only` | Consume this unit without speaking or publishing new tool calls. Keep sending it on every quiet unit. |
| `interrupt` | Ask the provider to discard pending speech and observe this unit. Implies `listen_only`. Explicit false for `listen_only` conflicts with this request. |

For a typed message without an image or controls, this standard item uses
the same single annotation slot by arrival order.

```json
{"type":"conversation.item.create","item":{"type":"message","role":"user","content":[{"type":"input_text","text":"I meant the square."}]}}
```

A typed message still needs a complete audio unit. If the microphone is
off, append silence. A client with two visual sources can compose them
into a single image or interleave successive frames. Keep the mapping
between sources and IDs on the client. A crop can preserve details that
disappear when a whole screen is scaled down.

## Read the receipts

1. `input_audio_buffer.annotated` confirms staging only. On a rejected
   annotation, keep the microphone moving. Never retarget an old image to
   make a retry succeed. Match a rejection on `error.event_id` to the
   client request. The outer `event_id` identifies the server event.
   Rejected PCM does not advance the accepted sample clock.
2. `input_audio_buffer.processed` confirms a completed unit, including
   quiet ones. Check the sample range, `seq` and `frame_id` (one-based),
   `client_event_id`, `capture_ms`, `image_id`, `text_accepted`,
   `listen_only` and `interrupt`. The sample end is exclusive.
   `image_status` can be `none`, `accepted`, `missing`, `invalid` or
   `disabled`. A malformed envelope fails before staging. A valid envelope
   containing undecodable image bytes can complete with `invalid`. Late
   and future units are rejected by the host. A model can still guess when
   it has no image. Check the receipt before trusting an answer.
3. Group output by `turn_id` and `turn_end`. Zero means no active spoken
   turn. `decision` is `speak` or `listen`. A turn the model opens and
   closes without a word counts as `listen` and sends no sound. A listening unit can still
   publish a tool call when quiet observation is off. `response.done`
   closes a single output unit. Keep reading for the next one.
4. `decision_ms` measures native frame processing to the spoken decision
   and text. `total_ms` measures through the processed receipt, including
   pending tool decoding. Speaking units can still be synthesizing.
   Check `response.done.response.timings` for optional final durations.
   `context_tokens` estimates occupied model cache cells. Without tools it
   can shrink after eviction. With tools it only grows. Use client timestamps for playback and network
   latency. A text delta can be ahead of the sound it describes.

`input_audio_buffer.clear` discards the partial samples and staged
annotation. Resume at the `sample_start` in the cleared receipt. Complete
units remain in context. Keep the sender bounded by the difference
between submitted samples and acknowledged `sample_end`. Reduce image
frequency if the gap grows. Transport accepts at most 4 MiB per message
and can queue 128 messages or 8 MiB. The worker has a separate 8 MiB
queue. The example client limits unacknowledged microphone input to
five seconds. Worker overflow ends the session
with `duplex_input_overflow` and WebSocket close 1013 if the socket
can still deliver it. The transport has separate limits and may close
with 1009. Start a fresh session at sample zero on disconnect. Never
blindly resend unacknowledged PCM.

A reader can expect these common sequences. The table omits item and
content-part bookkeeping. Text can arrive before PCM. The last speech
packet can contain PCM without text.

| Input or decision | Selected events in order |
| --- | --- |
| Observed picture | `input_audio_buffer.annotated` → `input_audio_buffer.processed` with `decision: listen` |
| Speech | `input_audio_buffer.processed` → `response.created` → transcript delta → audio delta → `response.done` |
| Tool without speech | `input_audio_buffer.processed` → `response.created` → `response.output_item.done` with a function call → `response.done` |

## Interruption and playback

Clear the local playback queue immediately when the user explicitly stops
speech. Reject in-flight audio until the matching interrupt unit has
completed. Audio already handed to a device may still play. See
[talk.py](examples/talk.py) for this ordering. Quiet observation alone can
leave speech queued for release. Holding the local player freezes its
position and inputs. Ducking lowers volume while playback continues.

`response.cancel` is scoped to an active output callback, which may have
finished by the time the event arrives. It cannot stop a long inference
inside the current append. Specify `response_id` from `response.created`
to avoid cancelling a newer unit. A stale ID or an idle session returns
`response_cancel_not_active`. There is no sample-accurate undo of earlier
speech or earlier input. An interrupt does not cancel external work.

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
Keep sending audio. The withheld IDs never appear in `consumed_results`.
Version 0.2.0 failed the response here and needed a new connection.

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

A successful receipt is `conversation.item.created`. An accepted result
enters the next unit. Up to 64 calls can be outstanding, with up to 64 KiB
per output string, without NUL. Duplicate, unknown and cross-session results must be kept out
of the stream. IDs are local to the connection and may repeat on reconnect.
Discard old callbacks on disconnect. An unfinished call may resume after
quiet observation. Check the user's latest instructions before acting.

Context does not slide in a session with tools. It ends with an error that
contains `context_full` once about 512 cells remain. Mostly quiet input
used about 24 cells per second, so 8,192 lasted 298 seconds in one run. A
run with `--context 32768` used 23,792 cells over 948 seconds. Speech,
pictures and results use more. Start the server with 32768 for tools,
watch `context_tokens` and reconnect before the limit.

Keep secrets out of tool results. The model sees their contents and may
repeat them. Structured transport keeps protocol data separate from speech
but cannot guarantee how the model paraphrases a result.

See [the socket replays](bench/socket_README.md) and
[the delayed tool test](bench/fc/README.md) for executable examples.

## Application events and per-picture detail

This section needs the additional host hooks in the packaged Gufo build.
Check capabilities on the wire, even if a version string looks recent.
After each successful configuration, read `session.updated.session.duplex`.
A missing field means the client cannot rely on that feature.

| Capability | Meaning in this provider |
| --- | --- |
| `session_instructions` | Set the prompt at session setup before sending audio. |
| `typed_text` | Send text on a microphone unit, including during a quiet observation. |
| `server_voice` | The server selects the reference WAV and cache at startup. |
| `vision` | Server loaded the vision encoder. Audio-only sessions can still delegate work. |
| `image_default_slices`, `image_max_slices` | Default and ceiling for a single picture. Zero when vision is off. |
| `application_events`, `tool_receipts` | Available after explicitly selecting a session with tools. Both start false. |
| `interrupt` | An annotation can end pending speech at a unit boundary. |
| `output_modalities` | Choices supported by the provider. The enclosing session has the selected output. |

### Send an update while the user is speaking

Use an independent event for information that came from another worker,
even if it arrived before any tool was called. This example assumes a
tool-enabled session. A read-only delegate can run entirely outside Gufo.

```json
{"type":"input_audio_buffer.event","event_id":"check-3","text":"The background check found two matches."}
```

Gufo replies with `input_audio_buffer.event_queued` and
`client_event_id: "check-3"`. Keep sending 24 kHz samples. The event has its
own queue. The client can still send one annotation containing a picture,
the user's words and an interrupt in the same interval. A typed message or
an interrupt defers the update. Each otherwise eligible unit takes at most
one update, oldest first. Quiet units accept updates. Clearing partial
audio does not retract a queued update or a tool result. Use a fresh
connection to change the session settings.

There are three different milestones for each ID.

| Milestone | What to track |
| --- | --- |
| Queued | Match `input_audio_buffer.event_queued.client_event_id` for updates or `conversation.item.created.item.call_id` for results. |
| Consumed | Look for the event ID in `input_audio_buffer.processed.consumed_events` and the public call ID in `consumed_results`. The two arrays can be empty, including when a tool just started. |
| Outcome | Separately verify the reply, playback or external change. A receipt grants no authority and promises no recall. |

The model receives a labeled application update via the native standalone
event input. It shares a native slot with typed words. The public ID stays
out of the payload. Keep it short and opaque. Event IDs are 1–64 UTF-8 bytes
and bodies are 1–1,024 UTF-8 bytes, both without NUL. The provider admits
eight pending events and 4,096 unique accepted event IDs per connection.
Coalesce repeated status messages in the caller. A full queue rejects the
new event. An explicitly rejected update can be corrected and resubmitted.
Reusing an accepted event ID fails, even after consumption. Keep the
connection identity with each callback. If disconnected before confirmation,
mark the outcome unknown and reconcile with the source before retrying.

Tools must be declared at setup. Do not invent a dummy tool to enable
notifications. This provider exposes a final result for each call and a
separate notification channel. It has no partial tool result protocol or
mid-session tool catalog replacement. There is no separate audio-free
model step. Send silence if the caller is typing or observing quietly.

### Ask for detail once

Start the packaged server with `OMNI_SLICE_CAP=6` and
`--minicpmo-vision`. Omit `--minicpmo-max-slices` to keep ordinary
pictures at one slice. Add the field to a single image annotation.

```python
await ws.send(json.dumps({
    "type": "input_audio_buffer.annotate",
    "event_id": "read-7", "sample_start": 144000, "capture_ms": 6120,
    "image_id": "view-7", "image": base64.b64encode(png).decode("ascii"),
    "image_max_slices": 6, "listen_only": True,
}))
```

The next picture returns to the server default. The native process cap
is 1–9, with 9 in the Nix wrapper and 1 in an unconfigured native
process. An explicit `--minicpmo-max-slices N` sets both the default and
the client ceiling, within that process cap. Hints must be positive
integers within the advertised limit and accompany real image data.
The processed receipt reports the applied maximum, or zero when no
picture was accepted. Actual tiling depends on image geometry. A higher
cap can cost multiple seconds. Keep sending microphone packets during
the operation and watch the acknowledged sample position.

## Transcript lifecycle

An early delta can describe a response that is cancelled before any
audio arrives. Keep the text provisional under its response ID until
`response.done`. If the status is `cancelled`, discard the provisional
caption or mark it cancelled. A later unit can repeat those words.
For example, the synthetic cancellation probe received “Two plus two is”
twice on Q4. The first occurrence carried no audio.

Only the first speaking unit of an ordinary voice reply can roll back
to its pre-reply snapshot. The model may accept more user input before
it emits its first audio. Cancelling a later callback must preserve
that newer input. For tool sessions and text output there is no native
reply rollback. Continue using the interrupt control to end an ongoing
spoken turn.

## Keep clocks separate

In the packaged provider a spoken turn can generate several
`response.done` events. Join successive deltas by turn in receive order.
Preserve whitespace and punctuation. A final audio-only unit can finish
the turn. Do not speak input annotations or tool arguments. In text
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

An optional `response.done.response.timings` object records native work
on this unit. `total_ms` includes the final synthesis step. When available,
`first_text_ms` and `first_audio_ms` mark the first provider output of
each type relative to the same unit's processing start. Missing or
invalid measurements are omitted. Treat a missing field as unknown.
These clocks exclude waiting in the input queue, network transit and
playback. Do not add them to a client wall-clock time without a shared
origin. Measure receipt times locally and count PCM samples for audio
duration. There are no word-level alignments.
