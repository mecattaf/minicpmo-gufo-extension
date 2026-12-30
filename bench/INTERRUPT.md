# What can Gufo do about talking over the caller?

**For a fast audible stop, change the player first.** A model can finish
generating long before the caller speaks and still talk over the caller.
It can also decide to yield while audio from the old answer is in flight.
Measure the last sound the user hears separately from model output.

## Move the interruption, keep the first request fixed

We varied the start of “Stop counting. What is the capital of France?”
by inserting silence at 7 s, after the initial count request. The first
cue begins at 8.013 s, just after an input boundary. Even the last case
gives the model a little of the correction before the 9 s boundary.
We verified active assistant audio within the preceding 100 ms.
Each run used a fresh connection to the [packaged Gufo on Strix
Halo](TURNS.md), native sampling, the default three startup units,
loopback, 100 ms sends and immediate FIFO playback. The timings are
estimated from received PCM. No echo or output device was involved.

| Decoder | Offset | Old speech after cue | Instant | Potential saving | Paris |
| --- | ---: | ---: | ---: | ---: | ---: |
| Q4 | 0 ms | 2.329 s | 1.866 s | 0.462 s | 1.593 s |
| Q4 | 250 ms | 2.172 s | 1.710 s | 0.461 s | 2.078 s |
| Q4 | 500 ms | 2.235 s | 1.749 s | 0.486 s | 2.031 s |
| Q4 | 750 ms | 2.740 s | 2.277 s | 0.463 s | 1.801 s |
| **Q4** | **Median** | **2.282 s** | **1.808 s** | **0.463 s** | **1.916 s** |
| Q8 | 0 ms | 2.442 s | 1.879 s | 0.563 s | 1.631 s |
| Q8 | 250 ms | 2.535 s | 1.942 s | 0.593 s | 1.385 s |
| Q8 | 500 ms | 2.043 s | 1.485 s | 0.558 s | 2.214 s |
| Q8 | 750 ms | 2.509 s | 1.948 s | 0.561 s | 1.926 s |
| **Q8** | **Median** | **2.475 s** | **1.911 s** | **0.562 s** | **1.778 s** |

“Instant” is a counterfactual. Keep every generated sample and the
same one-second input boundaries. Deliver each chunk **at its input
boundary**, removing all transport, scheduling, compute and synthesis
time for the entire count. Start it as soon as the previous chunk
finishes. Preserve all silence within the PCM. Then measure from
caller onset to the final active count sample again. The difference
estimates how much time this fixed output schedule could save with
unlimited processing speed. Another model, earlier streaming of speech
within a step, a different turn decision or discarding samples changes
the experiment. The “Paris” column measures first sound in the new
reply after the question ends. It does not time the word Paris.

The 750 ms Q8 offset reached ten before switching to Paris. The count
ended, but calling this a successful early interruption would be
misleading. The Q4 run at 250 ms ended with a silent 280 ms flush.
We use its preceding active chunk for the end of the count.
The saving column uses paired differences. Its median need not equal
the difference of the other medians.

This is one synthetic voice at four offsets per quant. The offsets
are paired. The number of words spoken and the positions in the
count differ. No distribution or speech quality ranking follows.
For an example separating delivery and queued audio, see the
[earlier single-offset study](TURNS.md#why-the-old-answer-keeps-playing).

## Which layer owns each lever?

| Owner | What it can do | What to watch for |
| --- | --- | --- |
| Player | Hold now, reduce volume temporarily, or discard unplayed samples. Track one playback clock across response IDs and the heard sample count per item. | A real sound device has its own queue. A dropped chunk can leave the model believing the user heard words they missed. |
| Gufo host | Keep microphone packets and timed annotations in order. Report each processed unit and route cancellation to an active response. | The continuous interface leaves turn decisions to the provider. Filtering out silence would change the model's input clock. |
| Extension | Tune startup listening, accept instructions, optimize compute and report native turn boundaries. | A 20 ms packet still goes into a one-second unit. One Gufo response can be just part of an utterance. |
| Native engine | Generate listening or speaking tokens, close a turn and flush speech codes. | An active turn can resume after quiet observation. Request an explicit interruption to discard pending speech. |
| Model | Decide how to treat “uh-huh”, “wait”, “stop” or a correction, and how to resume. | Instructions helped both quants wait. Q4 repeated a number on resumption. A spoken request gives no exact playback guarantee. |

### What changed after these measurements

The original timing build waited in `AppendAudio` for the whole native
step, including speech synthesis. Cancellation could interrupt delivery
during `Respond` and could attempt whole-reply rollback even after an
earlier unit had been delivered. The example offered a local hold.

With the [current controls](../CONTROLS.md), `x` then Enter flushes the
client's queued audio, keeps the microphone running and requests a quiet
interrupt unit. The [provider](../src/minicpmo_realtime.cpp) can deliver
text first and finish receiving PCM in `Respond`. Whole-reply rollback on
cancellation is limited to previously undelivered speech in ordinary
audio sessions. It is disabled for tool and text sessions. Neither a
cancellation nor an interrupt can recall audio submitted to a device.
See [the wire protocol](../REALTIME.md#interruption-and-playback).

### Native constraints

- The [audio encoder](https://github.com/OpenBMB/llama.cpp-omni/blob/de250a94fbeb31711891e702b12963002bf676a7/tools/omni/audition.cpp#L2282-L2333)
  needs a full continuing step. The [O5 turn loop](https://github.com/OpenBMB/llama.cpp-omni/blob/de250a94fbeb31711891e702b12963002bf676a7/tools/omni/omni.cpp#L13858-L13952)
  keeps an unfinished speaking turn in speech until its end token under
  normal operation. The binary threshold gates onset. The adapter sets
  the binary switch and threshold only. OpenBMB's [server defaults](https://github.com/OpenBMB/llama.cpp-omni/blob/de250a94fbeb31711891e702b12963002bf676a7/tools/server/ws_handler.cpp#L506-L532)
  also configure token handling. Our binary measurements apply to Gufo.
- A [native rollback](https://github.com/OpenBMB/llama.cpp-omni/blob/de250a94fbeb31711891e702b12963002bf676a7/tools/omni/omni.cpp#L13764-L13825)
  restores a whole reply snapshot. It can erase later microphone input
  too. Use it only between steps for a wholly undelivered reply with a
  plan for preserving intervening input. The provider rejects partial
  truncation.

## What to build for the next model

1. **Keep microphone capture independent of playback.** Record microphone
   onset, detection receipt, model step boundaries, generated samples,
   actual device playback and queue depth on one clock. Preserve silence.
   The MiniCPM example caps the playback queue at five seconds.
2. **Try reversible attenuation first.** On likely caller speech, lower
   speaker volume and keep recording. Restore it on a brief acknowledgment
   or noise. A confirmed interruption can suppress stale audio only when
   the provider can identify the old turn. Keep a separate explicit hold.
   A client that lowers the volume can still obscure words. Test with
   speaker echo before making this automatic.
3. **Advertise independent capabilities.** Continuous input, a stable
   utterance boundary, generation cancellation, and heard-prefix
   truncation are different contracts. Expose each only where supported.
   Preserve existing VAD behavior for turn-based clients. Avoid guessing
   from the model name or treating one response ID as an utterance.
4. **Gate changes on both sides of the tradeoff.** Repeat the correction,
   acknowledgment, no-cue pause, mid-sentence silence, nearby voice,
   echo and long-reply cases. Track missed corrections, false stops,
   first useful answer, words skipped or repeated, and playback gaps.
   Include deliberate stalls and mismatched input/output device clocks.
   Compare against the same PCM with no attenuation. Require a real
   device test before publishing microphone-to-ear latency.

## Reproduce

Use the [fixture instructions](TURNS.md#reproduce). Keep the same first
request across offsets. Run the server with default settings for each
decoder. Run Q4 in the order shown, then Q8 in reverse in a new directory.

```bash
python3 bench/phases.py --input "$fixtures/overlap24.wav" --output "$fixtures"
python3 bench/turns.py --fixtures "$fixtures" --output "$fixtures/phase4" \
  --cases cut500 cut0 cut750 cut250
python3 bench/interrupt.py bench/results/interrupt/phase4
python3 bench/interrupt.py bench/results/interrupt/phase8
```

The last two commands analyze the included [Q4](results/interrupt/phase4)
and [Q8](results/interrupt/phase8) captures. For new recordings, build
`boundaries.json` from the provider's actual first-turn log. Each entry
needs the recording name, caller onset in seconds and one required
input time per old PCM chunk. Here each logged Talker unit maps to
one audio chunk, including a possible silent flush. The zero-based
unit number plus one gives the required input time in seconds.
Check counts and alignment against the trace before using this mapping.
For a provider delivering multiple chunks per step, repeat its input
time. Never infer the step merely by rounding a packet's arrival.
