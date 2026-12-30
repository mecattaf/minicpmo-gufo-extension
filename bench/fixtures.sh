#!/usr/bin/env bash
# Generate the two synthetic callers in an empty directory.
set -euo pipefail
espeak-ng -v en-us -s 150 -w caller.wav 'Hello, can you hear me? Please count slowly from one through ten.'
espeak-ng -v en-us -s 150 -w stop.wav 'Stop counting. What is the capital of France?'
ffmpeg -v error -n -i caller.wav -ar 16000 -ac 1 caller16.wav
ffmpeg -v error -n -i caller16.wav -ar 24000 caller24.wav
ffmpeg -v error -n -i caller16.wav -i stop.wav \
  -filter_complex '[1:a]aresample=16000,adelay=8000:all=1[stop];[0:a][stop]amix=inputs=2:duration=longest:normalize=0' \
  -ar 16000 -ac 1 overlap.wav
ffmpeg -v error -n -i overlap.wav -ar 24000 overlap24.wav
