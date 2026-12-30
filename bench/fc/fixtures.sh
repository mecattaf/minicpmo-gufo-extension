#!/usr/bin/env bash
# Run in a fresh benchmark directory. All inputs are synthetic.
set -euo pipefail
mkdir frames
espeak-ng -v en-us -s 150 -w frames/request.wav \
    'Please check the weather in Paris, France, right now.'
ffmpeg -v error -n -i frames/request.wav -ar 16000 -ac 1 -f s16le frames/request.raw
python3 - <<'PY'
from pathlib import Path
import wave
speech = Path('frames/request.raw').read_bytes()
assert 0 < len(speech) <= 6 * 32000
for i in range(7):
    with wave.open(f'frames/{i}.wav', 'wb') as out:
        out.setparams((1, 2, 16000, 0, 'NONE', ''))
        out.writeframes(speech[i * 32000:(i + 1) * 32000].ljust(32000, b'\0'))
PY
