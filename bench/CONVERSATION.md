# What real time means for a voice conversation

A model can process a second of audio every second and still make a caller
wait two seconds for a reply. Track three clocks.

1. **Can it keep up?** Count units that take longer than the audio they
   consume, then check whether the input backlog grows. A burst can recover.
   Check playback gaps inside one reply too. Decode tokens per second only
   measure one stage of the pipeline.
2. **When do I hear it?** Measure the first audible response relative to
   the end of the caller's speech. A negative gap means overlap. Track first
   acknowledgment and actual answer separately. A prompt acknowledgment
   can be helpful while doing work, or tedious when answering a simple question.
3. **Can I redirect it?** During verified playback, measure how long the old
   answer keeps sounding after the caller cuts in. Separately time the
   new answer from the end of the correction, and score whether it follows
   the correction. A system that goes silent on every noise fails this test.

## Context for the numbers

[Skydive](https://openai.com/index/meet-skydive/) continuously takes in
audio and screen updates and can begin acting while the user is still
speaking. Its published 17× and 26× figures time a new visual cue to a
click. For speech, [GPT-Live](https://openai.com/index/introducing-gpt-live/)
is closer. It makes interaction decisions many times per second. Its
[engineering report](https://openai.com/index/continuous-voice-interaction-with-gpt-live/)
describes an uninterrupted media path, short queues, clock drift handling
and separate asynchronous tool execution. Here each Gufo socket accepts
100 ms packets, but MiniCPM sees a full second at a time. If the end of an
utterance falls uniformly inside that window and the decision requires the
complete unit, the expected wait just to close the window is 500 ms.

[Stivers et al.](https://doi.org/10.1073/pnas.0903616106) found a 208 ms
mean response offset for polar questions in ten languages, including visible
responses. [Lala et al.](https://www.isca-archive.org/interspeech_2019/lala19_interspeech.pdf)
found typical preferred onsets around 200–500 ms and a median slowest
acceptable onset near one second for selected Japanese dialogue clips.
These are reference points. Task complexity, speaker and social setting
matter. A local listening test should include examples below and above
one second and ask listeners to rate flow, timing and intrusiveness.

[Full-Duplex-Bench v1.5](https://arxiv.org/abs/2507.23159) distinguishes
interruptions from confirmations and background speech. The distinction
matters even for agents that stop quickly. In
[DuplexCUA-Bench](https://arxiv.org/abs/2612.32416), two systems had
similar median audio stop delays around 0.6 seconds yet very different
rates of honoring stop instructions in computer tasks. In the current
voice-only extension we test whether the spoken answer changes. There is
no claim about tool execution.

## What was measured

One synthetic English caller, same 24 kHz waveform on both models.
The software client and Gufo server shared a Strix Halo machine and a
loopback WebSocket. Each trial used a fresh conversation, 100 ms input
packets, context 8192, release Gufo 0.45.0 with the continuous voice patch
and the native Nix build. The two Qwen4 kernel markers appeared on both
quants. The caller started after session setup. Q4 ran in increasing order
of lead silence and Q8 in reverse order. No recording device or speaker
was in the loop.

The client timestamps PCM deltas with a monotonic clock. For each delta
the earliest playback start is the later of its arrival and the previous
buffer's end. It keeps queued samples and inserts silence if the queue
empties. The first and last samples with absolute amplitude at least
260/32768 (about −42 dBFS) estimate activity. This simple threshold
includes any loud artifact and can miss weak syllables. It is an estimate
of ideal local playback, excluding physical device or network latency.
The single-turn WAV contains 389 ms of trailing silence. The CLI measure
in [the throughput table](README.md) stops at buffer delivery and uses
file duration, so it answers a different question.

Use [the fixture script](fixtures.sh) and the [server command](../README.md#realtime-websocket).
Run once per quant with a new output directory.

```bash
for lead in 0 250 500 750; do
  python3 bench/realtime.py --input /tmp/duplex-fixtures/caller24.wav \
    --lead-ms "$lead" --tail 11 --output "$lead.wav" --timeline "$lead.json"
done
python3 bench/realtime.py --input /tmp/duplex-fixtures/overlap24.wav \
  --tail 12 --output reply.wav --timeline interrupt.json
python3 bench/render.py --caller /tmp/duplex-fixtures/overlap24.wav \
  --reply reply.wav --timeline interrupt.json --output both.wav
```

The interruption trace's whole-file gap is negative because the assistant
has already spoken during the file. Use the activity around the second
utterance instead. Its start and end are 8.013 s and 11.238 s. Do not
count the intentional silence between answers as a playback underrun.

## Initial results on Strix Halo

| Silence before caller | Q4 gap | Q8 gap | Q4 longest empty output queue | Q8 longest empty output queue |
| --- | ---: | ---: | ---: | ---: |
| 0 ms | 1,400 ms | 1,711 ms | 294 ms | 258 ms |
| 250 ms | 2,036 ms | 2,603 ms | 388 ms | 0 ms |
| 500 ms | 1,863 ms | 2,058 ms | 0 ms | 444 ms |
| 750 ms | 1,534 ms | 1,714 ms | 33 ms | 105 ms |

These traces and clips predate the [Token2Wav change](README.md#fifth-speech-chunk).
The four trials per model gave median gaps of **1.70 s Q4** and **1.89 s
Q8**. Both counted through ten in the transcript every time. A greeting
preceded the count in one Q4 trial and two Q8 trials. In those trials the
task itself starts later. Empty queue duration measures discontinuity in
buffer delivery. If a speaker is already pausing it need not sound like
a glitch. A long queue can hide jitter at the cost of delayed interruption.
Q8 queued almost a second of audio in one trial.

The first buffer contained 289–409 ms before its first active sample.
The 250 ms offset moves speech end from 4.513 s to 4.763 s. Both models
then replied on the sixth input unit instead of the fifth, despite both
endpoints falling inside that fifth unit. The model's choice to keep
listening matters alongside boundary wait, synthesis and playback. The
four phases show sensitivity to timing. They are too few for a tail
latency estimate, and power state and background activity were uncontrolled.
See the [raw timelines](results) named `time4-*.json` and `time8-*.json`.

## The interruption clips

| Quant | Old speech ends | Time to yield | First sound of new reply | Gap after correction |
| --- | ---: | ---: | ---: | ---: |
| [Q4](samples/duplex-q4.wav) | 10.392 s | 2.379 s | 12.871 s | 1.634 s |
| [Q8](samples/duplex-q8.wav) | 10.644 s | 2.631 s | 12.942 s | 1.705 s |

Both changed the answer to Paris. Both spoke over most of the correction.
These are one example each. The model transcript included four for Q4 and
seven for Q8 before switching topics. The spoken words can differ from
the text, especially at the cutoff. Listen to the samples for that distinction.
The speaker is eSpeak NG. MiniCPM uses OpenBMB's example English reference.
The stereo mix places 80% of the caller on the left and 80% of the generated
assistant on the right, with the remaining 20% on the opposite channel.

## Recommendation

Start with Q4 for latency and footprint. Q8 remains usable when a pause
is acceptable. Neither consistently feels immediate on these examples.
Measure whether the listener can stop stale playback sooner without
cutting off speech on an acknowledgment. Profile Token2Wav spikes and
the leading quiet portion of the first buffer before chasing more LLM
throughput. Cutting initial silence without bringing the following chunk
forward can introduce a gap mid-word.

A larger evaluation should randomize speakers and timing, include long
pauses inside sentences, acknowledgments, nearby speech and background
noise, and score missed corrections and false takeovers. Use repeated
timings, listener judgments and hardware loopback before setting a
service objective. The present comparison measures a synthetic voice
over loopback, with no acoustic echo or microphone capture.

## Retest with Token2Wav graph capture disabled

On the same machine we ran the same four phases per quant and the
interruption through the packaged host.
The assistant PCM matched the initial captures byte for byte in all ten
cases. The delivery times changed. See the [timelines](results) named
`live4-*.json` and `live8-*.json`.

| Lead | Q4 first sound gap | Q8 first sound gap | Q4 longest empty queue | Q8 longest empty queue |
| --- | ---: | ---: | ---: | ---: |
| 0 ms | 1,410 ms | 1,406 ms | 65 ms | 146 ms |
| 250 ms | 2,067 ms | 2,114 ms | 3 ms | 0 ms |
| 500 ms | 1,813 ms | 2,018 ms | 0 ms | 1,033 ms |
| 750 ms | 1,534 ms | 1,743 ms | 15 ms | 10 ms |

Median first sound was 1.67 s for Q4 and 1.88 s for Q8. The interrupted
answers took 2.415 and 2.523 s respectively to yield. After the correction,
the new answer began after 1.664 and 1.700 s. The largest Q8 delivery gap
occurred on the third speech unit of the 500 ms trial. It took 2,002 ms
including 1,609 ms of LLM decode and 148 ms of Token2Wav. The renderer
change addresses one cause of stalls. This trace shows a separate problem
earlier in inference. Four trials cannot estimate the rate of that failure.

## Does the WAV repeat part of France?

Listen to [Q4](https://raw.githubusercontent.com/mecattaf/minicpmo-gufo-extension/main/bench/samples/france-q4.wav)
or [Q8](https://raw.githubusercontent.com/mecattaf/minicpmo-gufo-extension/main/bench/samples/france-q8.wav).
Each file plays the same opening of the answer twice. First comes the right
channel of the published stereo clip. After a short pause, the same speech
plays with the original PCM chunks joined directly. The second version
starts at 4.44 s for Q4 and 4.51 s for Q8. The caller has stopped by this
point. [The comparison script](compare.py) verifies the samples against the
model output before generating the comparison. The gapless version retains
every generated sample, including internal pauses. It is an offline control.

The original Q4 render inserted 97 ms of silence at 13.383 s and 393 ms at
15.480 s. Q8 inserted 61 ms at 13.453 s, 28 ms at 14.514 s, and 471 ms at
15.543 s. Those boundaries can split a sound. They are separate from any
pronunciation issue already in the generated audio. Neither clip duplicated
a speech chunk. The transcript in both cases says “The capital of France is
Paris.” Text alone cannot settle how the model pronounced the transition.

In the retest the long third gap disappeared. Total underflow inside
the Paris reply was 98 ms for Q4 and 126 ms for Q8. A 150 ms initial
playback buffer would cover both of these replies, adding 150 ms of delay
unless it overlaps leading silence. This is a calculation for those two
traces, not a guarantee or a change to the original recordings.
