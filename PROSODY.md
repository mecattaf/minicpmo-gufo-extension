# Steering speech in full duplex

Ask for a delivery style in plain language. The model decides how to
perform it. Neither the pinned Python duplex APIs nor Gufo specifies
an emotion scale, pitch contour, words per minute, word stress, SSML
or exact pause duration.

* **For a session**, set `--minicpmo-system` on the server or send
  [session instructions](REALTIME.md#choose-the-output-once) before audio.
  Try “Speak warmly and slowly. Leave a short pause between sentences.”
* **For one reply**, say the request or type
  `/say For this reply only, say “I wanted the blue one” and stress BLUE.`
  in [talk.py](CONTROLS.md). This is a user message on the next available
  one-second input unit. The model can paraphrase or retain the style.
* **For the speaker**, choose a [reference WAV and matching renderer cache](VOICE.md)
  before starting Gufo. There is no per-turn voice picker.

OpenBMB’s [expressive voice and persona examples](https://github.com/OpenBMB/MiniCPM-o/blob/d2fd600330ccad3a72356a5506fd7ee11b8035d8/docs/minicpm_o5dot5/transformers.md#L699-L765)
appear under [half-duplex](https://github.com/OpenBMB/MiniCPM-o/blob/d2fd600330ccad3a72356a5506fd7ee11b8035d8/docs/minicpm_o5dot5/transformers.md#L444-L448).
They combine a voice sample and instructions. They provide no guarantee
that full duplex will reproduce the same performance.

## What changes in the native implementation

* **Special tokens.** The [tokenizer](https://huggingface.co/openbmb/MiniCPM-o-5_5/blob/360ce87c6f5b6d88a0744d1cf1c5e267f2ca91be/tokenizer_config.json#L47-L52)
  reserves emotion, speed and pitch markers. The released duplex examples
  define no syntax or values for them. Native ordinary duplex disables
  special-token parsing in both [system instructions](https://github.com/OpenBMB/llama.cpp-omni/blob/de250a94fbeb31711891e702b12963002bf676a7/tools/omni/omni.cpp#L14923-L14930)
  and [typed input](https://github.com/OpenBMB/llama.cpp-omni/blob/de250a94fbeb31711891e702b12963002bf676a7/tools/omni/omni.cpp#L13828-L13838).
* **Voice changes.** Python ordinary duplex can [refresh the renderer cache](https://huggingface.co/openbmb/MiniCPM-o-5_5/blob/360ce87c6f5b6d88a0744d1cf1c5e267f2ca91be/utils.py#L1839-L1867)
  when the [prompt WAV changes](https://huggingface.co/openbmb/MiniCPM-o-5_5/blob/360ce87c6f5b6d88a0744d1cf1c5e267f2ca91be/cap_duplex.py#L923-L932).
  Python [tool sessions](https://huggingface.co/openbmb/MiniCPM-o-5_5/blob/360ce87c6f5b6d88a0744d1cf1c5e267f2ca91be/cap_fc_duplex.py#L1064-L1075)
  take the WAV at setup. The [native server](https://github.com/OpenBMB/llama.cpp-omni/blob/de250a94fbeb31711891e702b12963002bf676a7/tools/server/ws_handler.cpp#L1938-L1942)
  uses its deployed cache even when a client supplies `tts_prompt_audio`.
* **Sampling.** Python exposes [speech temperature and repetition penalty](https://huggingface.co/openbmb/MiniCPM-o-5_5/blob/360ce87c6f5b6d88a0744d1cf1c5e267f2ca91be/utils.py#L1988-L2008).
  OpenBMB’s [own socket server](https://github.com/OpenBMB/llama.cpp-omni/blob/de250a94fbeb31711891e702b12963002bf676a7/tools/server/ws_handler.cpp#L661-L666)
  reads `tts_temperature`. Gufo keeps the [native default of 0.8](https://github.com/OpenBMB/llama.cpp-omni/blob/de250a94fbeb31711891e702b12963002bf676a7/tools/omni/omni.h#L687).
  Native speech sampling [fixes repetition penalty at 1.05](https://github.com/OpenBMB/llama.cpp-omni/blob/de250a94fbeb31711891e702b12963002bf676a7/tools/omni/omni.cpp#L8808-L8812).
  These affect [audio token choice](https://github.com/OpenBMB/llama.cpp-omni/blob/de250a94fbeb31711891e702b12963002bf676a7/tools/omni/omni.cpp#L8981-L9002).
  A [spoken text token budget](https://huggingface.co/openbmb/MiniCPM-o-5_5/blob/360ce87c6f5b6d88a0744d1cf1c5e267f2ca91be/cap_duplex.py#L671-L687)
  limits decoding work and cannot set speaking speed.
* **Turn start.** Python ordinary duplex exposes [initial silence, short-turn padding and smoothing](https://huggingface.co/openbmb/MiniCPM-o-5_5/blob/360ce87c6f5b6d88a0744d1cf1c5e267f2ca91be/cap_duplex.py#L102-L129).
  [Native ordinary duplex](https://github.com/OpenBMB/llama.cpp-omni/blob/de250a94fbeb31711891e702b12963002bf676a7/tools/omni/omni.cpp#L11536-L11541)
  can release a short first packet. Native tool sessions retain
  [prefix and smoothing settings](https://github.com/OpenBMB/llama.cpp-omni/blob/de250a94fbeb31711891e702b12963002bf676a7/tools/omni/token2wav/token2wav.cpp#L284-L318).
  These settings address how speech starts.

## Timing a pause

Press Enter in `talk.py` to hold playback at the next 20 ms block.
This also stops sending microphone packets. For continued observation,
`listen_only` keeps a unit quiet. It leaves queued audio intact. Use
[interrupt and local flush](REALTIME.md#interruption-and-playback) to
discard an unfinished reply. Startup listening and the speak threshold
govern turn entry in ordinary duplex.

In ordinary Python duplex, [`current_time`](https://huggingface.co/openbmb/MiniCPM-o-5_5/blob/360ce87c6f5b6d88a0744d1cf1c5e267f2ca91be/cap_duplex.py#L738)
is a chunk index. Gufo’s input sample offsets locate microphone audio.
Count received mono PCM16 samples at 24 kHz to measure rendered duration.
Transcript deltas can precede audio, and final audio can arrive alone.
Neither path supplies word or phoneme timestamps.

## What changed when the words stayed the same

We held the stock reference and cache fixed and requested two English
sentences in several styles. Each decoder produced 28 speech clips
and six text controls. Every assistant transcript matched its target
after stripping outer whitespace. No delivery directions appeared in
those transcripts. We did not independently transcribe or rate the
audio, so this cannot guarantee the directions will never be spoken.

| Decoder | Instructions | Plain / slow / fast, sentence one | Plain / slow / fast, sentence two |
| --- | --- | ---: | ---: |
| Q4_K_M | At setup | 2.52 / 3.67 / 2.52 s | 2.25 / 2.70 / 1.91 s |
| Q4_K_M | In the turn | 2.52 / 4.26 / 2.28 s | 2.25 / 4.77 / 2.04 s |
| Q8_0 | At setup | 2.76 / 3.31 / 2.76 s | 2.08 / 4.07 / 1.89 s |
| Q8_0 | In the turn | 2.76 / 4.74 / 2.14 s | 2.08 / 3.86 / 2.03 s |

Measured from first to last active 10 ms RMS window at −42 dBFS.
Slower requests lengthened all eight examples. Faster requests
shortened six. When asked for a one-second pause after word four,
the longest interior low-level interval was 220–430 ms across the eight
requests. The measurements cannot locate the pause against a word.
Pitch and level changed, but neither proves perceived emotion or stress.
Turn requests shared a conversation, so history and order can affect
the comparison. A repeated neutral request can retain prior delivery.

Use `--minicpmo-tts-temperature` on `gufo serve asr` to change speech-code
sampling at startup (0.1–2.0, default 0.8). Leave `OMNI_TTS_GREEDY`
unset if supplying this flag. Temperature changes randomness. Use
natural language to ask for a different pace. For exact timing,
choose text output and an external renderer that supports alignment.

[Q4 measurements](bench/results/realtime/style4.jsonl) ·
[Q8 measurements](bench/results/realtime/style8.jsonl).
For a local rerun, use the [socket dependencies](bench/socket_README.md),
NumPy and praat-parselmouth (tested with 0.4.7). Start a dedicated
server with the stock voice, no tools and a 16,384-token context.

```bash
python3 bench/expression.py --out style-run --port 19067
python3 bench/expression_report.py style-run >style.jsonl
```
