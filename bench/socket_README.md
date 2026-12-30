# Gufo mixed voice replay

Start one Gufo server at a time with the same reference voice, model
context, instructions and vision options. Use `--minicpmo-vision` for
pictures. Use only synthetic inputs. JSON traces include assistant text
and structured calls. Optional WAVs contain concatenated assistant PCM.

## Run

From the extension root, use Python 3.11+ with websockets 16 or 17.
`bench/mixed.py` also needs Pillow, eSpeak NG and FFmpeg. Generate
one set of fixtures for both quants. Every case gets a fresh connection.
Use `--url ws://127.0.0.1:PORT/v1/realtime` to change the default port
19067. Choose new output directories.

```sh
python3 -m unittest discover -s bench -p 'socket_test*.py'
python3 bench/socket_replay.py --fast --out smoke --cases legacy reject probe

python3 bench/mixed.py /tmp/mixed-input
python3 bench/socket_replay.py --fixtures /tmp/mixed-input --out speech --wav \
  --cases left-circle right-circle left-square right-square audio text image \
  missing late future corrupt typed hold stop correction repeat
python3 bench/socket_replay.py --fixtures /tmp/mixed-input --out words --mode text \
  --cases left-circle right-circle left-square right-square typed hold repeat
python3 bench/socket_replay.py --fixtures /tmp/mixed-input --out motion --wav \
  --cases screen crop motion camera combined alternating watch
```

- `legacy` sends ordinary PCM with no session update or annotations. The
  harness checks new server receipts. `reject` sends invalid requests,
  verifies error correlation, then sends a valid UTF-8 annotation and an
  empty successor. It checks a duplicate, a late output mode change and
  partial input clearing. `probe` types a question during silent PCM.
- `text` and `image` select input fixtures. `--mode text` selects assistant
  output. A pure typed event uses `conversation.item.create`. Combined
  input uses `input_audio_buffer.annotate`, with synthetic capture time at
  the start of the addressed second. Late and future images get their
  own rejected events. The correct unit retains its other inputs.
- `--no-vision` expects a disabled-image receipt from a server without
  vision enabled. Slices are a **server** setting. For the `slices` case,
  launch Gufo with `--minicpmo-max-slices 4`. Replay never overrides it.
- `--repeat 2 --cases repeat` sends two cycles in one connection and
  shifts image targets with the audio clock. Expect left, right, left,
  right in each cycle. Each cycle includes new pictures. The `hold`
  case tests recall of a word spoken during quiet observation. Context
  position can decrease when tokens leave the context. A completed
  stream alone says nothing about recall.
- Add `--cancel` to a speaking case to race its first response callback.
  Inspect response status and any `response_cancel_not_active` error.
  This does not cancel native work already in progress, change the FIFO
  or rewind what a listener heard.
- `--fast` waits for each previous unit's receipt and skips real-time
  pacing. Use it only to check the protocol and model answers. The
  default caller sends 480 samples every 20 ms, including silence, with
  a concurrent reader. One final clear drains the ordered event stream
  after the last complete unit.

## Delayed mock result

Use [the function calling fixture](fc/README.md) to create
`frames/request.wav`. Run with the same system prompt as
[the native probe](fc/probe.cpp). Choose either the server's system
instruction or the client instruction below to avoid duplicating it.

```sh
python3 bench/socket_replay.py --out calls --wav --fc-wav frames/request.wav \
  --cases tool-control tool-correct \
  --instructions 'You are a concise English voice assistant. Use get_weather once for a weather request. Answer other questions while waiting. Follow the latest user correction. Never read tool markup or internal fields aloud. Speak in this voice.
'
```

The client never executes a request. It accepts one structured weather
lookup for Paris. Relative to the issuing unit, it asks a second question
at +2, optionally corrects the request at +5 and sends a synthetic result
at +8. It checks matching IDs, a receipt, rejection of unknown and repeated
results, and whether the public transcript contains markup or the private
sentinel. A receipt proves acceptance. Check whether the spoken answer
changed as requested. No external task is created or cancelled.

## Playback

```sh
python3 bench/socket_report.py --check-wav speech/*.json
python3 bench/socket_report.py --check-wav --buffer-ms 0 speech/*.json
python3 bench/socket_report.py --check-wav --buffer-ms 150 speech/*.json
```

The report checks PCM hashes and activity markers against the recorded WAV
when requested. It groups outputs by the server's turn ID across response
IDs. The default FIFO starts each chunk on arrival or when the previous
chunk ends, whichever is later. `--buffer-ms` simulates the 20 ms client
clock with a reserve each time the queue is empty. The simulation assumes
no extra device buffering. Playback never feeds back into the fixture.

`inserted_ms` adds up empty-queue intervals **within** a spoken turn.
For adjacent chunks with signal, `encoded_gap_ms` measures quiet PCM at
the join before adding the playback gap. Activity uses the same absolute
threshold of 260 in PCM16 as the earlier timing suite. A threshold
crossing can be a noise burst. Listen to the recording before attributing
an audible break or repeated word to transport.

For `correction`, the second recorded phrase starts at 10 s. The report
checks whether its first active sample lands inside the first-to-last
activity interval of a playing chunk. On a hit, `stale_ms` extends to the
last active sample of the old turn. `new_sound_ms` starts at the end of
the correction and ends at the next turn's first active sample. Read
the new answer to check whether the correction worked.

In `hold` and `stop`, quiet units begin at 6 s. Earlier PCM may still be
playing. Only `stop` explicitly requests an interruption at that boundary.
Backlog measures receipt delay relative to each nominal input deadline
and includes processing. These are client estimates. Only device recordings
can establish actual microphone-to-ear latency.
