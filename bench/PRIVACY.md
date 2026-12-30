# Live duplex privacy checks

[privacy.py](privacy.py) runs an installed Gufo binary on loopback. Use
the packaged extension, official weights including the vision component
and the public reference WAV from [model preparation](../models/README.md).
The script supplies silent PCM, generated purple pictures, synthetic
instructions and a mock tool declaration. It opens no devices for recording
or playback, executes no tools and reads no existing application logs.

## Run

Use a free GPU on the test host. The full check requires Python 3.11 or
later and websockets 16 or 17. From the extension root, run the following
inside a disposable test environment with access to the GPU. The
script requires no microphone or speaker.

```bash
weights="$HOME/models/MiniCPM-o-5_5-gguf"
python3 -B bench/privacy.py --gufo "$PWD/result/bin/gufo" \
  --model "$weights/MiniCPM-o-5_5-Q4_K_M.gguf" \
  --voice "$weights/assets/ref_audio_en_16k.wav"
```

The child processes use a temporary home and working directory under
`/tmp`. The client connects only after its child reports a bound IPv4
loopback address on a kernel-selected port. Servers start in sequence.
The script captures their stdout and stderr in memory and prints one
JSON summary on success. A failed or inconclusive check exits nonzero.
Model load and port binding failures count as setup failures.

## What it checks

- `--guards-only` runs six rejected launches. Five `gufo speak` invocations
  cover duplex tracing, Token2Wav output, vision tracing and the two
  hidden-state directory cases, including an empty value. A sixth
  invocation uses `gufo serve asr` with both `Omni_DEBUG_GRAPH` and
  `OMNI_VISION_DUMP_DIR` present. Each must name the expected guard and
  exit before creating the requested outputs. A broken build may start
  loading the model, so reserve the test host even for this subset.
- The full check also starts a server with an empty `OMNI_FC_TRACE`.
  Adding tools must fail. A separate server uses an ordinary text session
  with a deliberately short KV window. The probe requires evidence of a
  generated span moving into history and checks the corresponding
  diagnostic lines for empty text.
- A quiet tool session checks rejection of oversized text, picture IDs,
  event IDs, image payloads and capture timestamps. Clearing 480 samples
  with an annotation must advance the sample clock, discard that picture
  and text, and reject a late retry. The next completed unit must report
  no picture. Two identical pictures then use distinct IDs on their own
  sample intervals, with the largest exact integer capture timestamp.
  The receipts must contain neither the raw note nor the encoded picture.
- `oversized_error_id_echoed` reports whether Gufo echoed a rejected
  513-byte ID in its error. Add `--bounded-errors` when testing a host
  that omits oversized correlation IDs. This is separate from rejecting
  the annotation itself.
- Add `--fc-window` only with the experimental native FC window patch.
  A separate process opts in and uses 1024 and 768 live cells as test
  thresholds. The script requires a visible occupancy drop and native
  eviction diagnostics without previous-text rendering. This short case
  does not replace the delayed-result and reconnect tests in
  [the endurance probe](fc/README.md).

## Limits

The log scan checks literal synthetic markers and a prefix of the PNG's
base64 encoding. It cannot detect arbitrary transformations, prove secure
memory erasure or audit other processes. The public session update and
item receipts can echo data intentionally. A client must protect its own
transcripts, tool results and logs. Clearing partial audio preserves
completed units and accepted tool outputs. The wire test cannot inspect a
provider's internal metadata accessor between appends. The image test
covers the compressed envelope limit and normal decoding. It does not
stress large pixel allocations. No check establishes model accuracy,
real-time pacing, or safety of an external action.

## Release check

The Linux gfx1151 release candidate ran the full command with
`--bounded-errors --fc-window` on Q4. Six launches were rejected.
Tool setup with tracing enabled was refused. The error omitted the
oversized ID. Ten history checks included a generated span, and the
experimental function-calling run showed five drops in occupancy.
