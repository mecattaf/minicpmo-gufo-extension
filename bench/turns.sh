#!/usr/bin/env bash
# Run after fixtures.sh in the same empty output directory.
set -euo pipefail

synth() {
  espeak-ng -v "$2" -s "$3" -w "$1-src.wav" "$4"
  ffmpeg -v error -n -i "$1-src.wav" -ar 24000 -ac 1 "$1.wav"
}
synth math en-us 164 'Two plus two?'
synth france en-gb 158 'What is the capital of France?'
# The en-us+f3 voice varied on repeat synthesis. Reuse the exact input.
# Original: synth planets en-us+f3 160 'Name the first three planets in order from the sun.'
cp -n "$(dirname "$0")/fixtures/planets.wav" planets.wav
synth greeting en-gb+f2 150 'Hello!'
synth partial en-us 150 'Can you tell me'
synth follow en-us 150 'how many days there are in a week?'
ffmpeg -v error -n -i partial.wav -i follow.wav \
  -filter_complex '[0:a]apad=pad_dur=0.85[a];[a][1:a]concat=n=2:v=0:a=1' -ar 24000 pause.wav
synth agree en-us 150 'Uh huh.'
synth halt en-us 150 'Stop.'
synth wait en-us 150 'Pause. Wait until I say continue.'
synth continue en-us 150 'Continue.'
synth hold en-us 150 'Pause.'
synth go en-us 150 'Go on.'
for cue in agree halt wait hold; do
  ffmpeg -v error -n -i caller24.wav -i "$cue.wav" \
    -filter_complex '[1:a]adelay=8000:all=1[cue];[0:a][cue]amix=inputs=2:duration=longest:normalize=0' \
    -ar 24000 -ac 1 "count-$cue.wav"
done
for pair in wait-continue hold-go; do
  ffmpeg -v error -n -i "count-${pair%-*}.wav" -i "${pair#*-}.wav" \
    -filter_complex '[1:a]adelay=14000:all=1[go];[0:a][go]amix=inputs=2:duration=longest:normalize=0' \
    -ar 24000 -ac 1 "count-$pair.wav"
done
