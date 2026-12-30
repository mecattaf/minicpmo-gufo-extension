# MiniCPM-o 5.5 for Gufo · extension v0.2.1

Fixes for interruptions and tools. Models, settings and the Gufo host
patch are unchanged from v0.2.0.

- **No more stray sound after an interruption.** The model sometimes opens
  and closes a turn without a word, and v0.2.0 played the sound rendered
  for it. On Q4 this was about 1 s as the caller finished. Listen again to
  [Q4](https://raw.githubusercontent.com/mecattaf/minicpmo-gufo-extension/v0.2.1/bench/samples/gate-q4.wav)
  and [Q8](https://raw.githubusercontent.com/mecattaf/minicpmo-gufo-extension/v0.2.1/bench/samples/gate-q8.wav).
  The answer still takes three to four seconds in this replay.
- **Cancelling a reply that contains a tool call keeps the session.**
  v0.2.0 needed a new connection.
- **Running out of context while decoding with tools now reports
  `context_full`**, as it already did for input.
- **The example client explains connection and audio device failures**
  instead of printing a traceback.
- **Documented limits.** A session with tools does not slide its context
  and lasts about five minutes at `--context 8192`. Use 32768.

New [spoken tests while a tool runs](https://github.com/mecattaf/minicpmo-gufo-extension/blob/v0.2.1/bench/DUPLEX.md#speaking-while-a-tool-runs).
Both decoders took a spoken correction from Paris to Berlin while the
first call was open, and counted to twenty while waiting. Say what each
tool result answers, for example `{"city":"Paris","forecast":"snow"}`.
Without the city, Q8 took a late Paris result for Berlin.

All callers are synthetic and all tools are fake. The cancelled tool call
and `context_full` fixes are covered by CPU tests, not by a run with the
model.

---

# MiniCPM-o 5.5 for Gufo · extension v0.2.0

Talk, type and send camera or screen images on one continuous microphone
stream. The model can observe silently, speak with its native voice, or
return text to another speech renderer. Both official GGUF decoders,
**Q4_K_M** and **Q8_0**, use the same interface.

**Spend a few minutes with the [tuning guide](https://github.com/mecattaf/minicpmo-gufo-extension/blob/v0.2.0/TUNING.md).**
Try talking over a reply and reading a small number on your own screen.
The example client declares no tools. The
[socket replays](https://github.com/mecattaf/minicpmo-gufo-extension/blob/v0.2.0/bench/socket_README.md) do. Start with Q4 and a single
picture slice. Try Q8 on the same conversation before choosing.

## Results on Strix Halo

Framework Desktop, Ryzen AI Max+ 395, Radeon 8060S, 128 GB shared
memory, Linux, Gufo 0.45.0 with the packaged host patch. Measurements
on 30 December 2026 used paced synthetic inputs on loopback. The
qualification series spans development builds, with the larger prefill
batch repeated on the 0.2.0 candidate.

| Workload or measure | Q4_K_M | Q8_0 |
| --- | ---: | ---: |
| Voice only, prefill / decode tok/s | 298 / 54.9 | 229 / 42.6 |
| 1080p overview, 1 fps, prefill / decode tok/s | 459 / 50.9 | 433 / 39.5 |
| 1080p overview, 1 fps, final lag | 274 ms | 348 ms |
| Detailed 1080p, 0.5 fps, final lag at batch cap 128 → 512 | 1321 → 296 ms | 1041 → 285 ms |
| Four short visual questions, median end of caller to first signal | 1.53 s | 1.68 s |
| 915 s walkthrough, p95 completion lag | 275 ms | 275 ms |
| Walkthrough, peak process RSS | 19.98 GiB | 34.63 GiB |

The throughput rows use 16-second counting trials and a 16,384-token
context. Prefill counts mixed model inputs. Decode includes control
tokens. The vision encoder and speech renderer have separate costs.
The walkthrough was mostly quiet and used 59 pictures. Both kept up,
but Q4 missed one spoken correction that Q8 answered.

Detailed 1080p at 1 fps still built up a backlog. Cropping solved a small
text task both decoders missed at overview detail. With ordinary voice
interruption, old speech continued for about 2.6 s in one replay on
both models. A scripted interrupt reduced this to about 1.2–1.3 s with
the playback queue draining. In a separate run the example headset
client with `--interrupt-dbfs -35` flushed playback about 138 ms after
caller onset on both. Both began the new answer early. Noise and echo
can cause false cuts, so automatic interruption is off by default.

For detailed pictures, try `MCPMO_VISION_UBATCH=512 MCPMO_MOE_TILE=16`.
At the same 512 cap, changing the routed tile raised mixed prefill
from 887 to 1230 tok/s on Q4 and 987 to 1201 on Q8. Each still had
13 late units out of 16 at six slices and 1 fps. Use crops or lower
the picture rate when speaking.

In the first [paired desktop sweep](https://github.com/mecattaf/minicpmo-gufo-extension/blob/v0.2.0/bench/VIDEO.md#choosing-a-detail-level-for-1080p)
we also enabled `MCPMO_F0_BROADCAST=1`. With a two-slice cap at 1 fps,
Q4 and Q8 reached 1131 / 1000 prefill and 41.5 / 33.0 decode tok/s.
Across three trials neither missed a one-second deadline at cap 2.
On the separate reading test Q8 repeated a digit. At cap 5 both read the number correctly.
Across three 16-second trials at cap 5, Q4 missed 0 of 48 deadlines
and Q8 missed 14. Q4's slowest unit finished with just 13 ms to spare.
One screenshot cannot establish general reading accuracy.

In 72 accelerated speech replays, earlier GPU graph capture increased
median wall time by about 4% for each quant. Forcing blocking GPU
launches was slower. All configurations matched the reference PCM
within each decoder. The [backend study](https://github.com/mecattaf/minicpmo-gufo-extension/blob/v0.2.0/bench/BACKEND.md)
includes controls, first PCM, timing definitions and the experimental patch.

[Video sweep and raw results](https://github.com/mecattaf/minicpmo-gufo-extension/blob/v0.2.0/bench/VIDEO.md) ·
[Mixed input, interruptions and tools](https://github.com/mecattaf/minicpmo-gufo-extension/blob/v0.2.0/bench/DUPLEX.md) ·
[Transport measurements](https://github.com/mecattaf/minicpmo-gufo-extension/blob/v0.2.0/bench/TRANSPORT.md)

## Audio examples

Listen to [Q4](https://raw.githubusercontent.com/mecattaf/minicpmo-gufo-extension/v0.2.0/bench/samples/gate-q4.wav)
or [Q8](https://raw.githubusercontent.com/mecattaf/minicpmo-gufo-extension/v0.2.0/bench/samples/gate-q8.wav)
with headphones. A synthetic caller interrupts the count at 8.26 s.
These recordings use the example client's optional microphone trigger
and adaptive playback reserve. The caller is louder on the left and
the model on the right. Listen for both the cut and the overlap as the
new reply starts. The clips contain the public example speaker.

## What applications can use

- Timestamp one picture per second of audio, choose its detail and
  attach typed input. The application supplies the pixels.
- Queue application updates independently of tool calls and correlate
  consumption by ID. Declare tools at setup to enable these events.
  The client owns tool permissions and execution.
- Choose native PCM or text per connection. Keep model instructions
  independent of the speaker WAV and five-step decoder cache. Matched
  voice caches improved speaker similarity in a small Q4 test.
- Request delivery in plain language. Slower requests lengthened all
  eight paired examples. Exact pauses and word timings are unavailable.

[Install](https://github.com/mecattaf/minicpmo-gufo-extension/tree/v0.2.0#install) ·
[Realtime contract](https://github.com/mecattaf/minicpmo-gufo-extension/blob/v0.2.0/REALTIME.md) ·
[Speaker setup](https://github.com/mecattaf/minicpmo-gufo-extension/blob/v0.2.0/VOICE.md) ·
[Prosody tests](https://github.com/mecattaf/minicpmo-gufo-extension/blob/v0.2.0/PROSODY.md)

This is a source release for Linux gfx1151. The Nix build pins Gufo
0.45.0 and applies its matching host changes. Stock 0.45.0 supports
the CLI route only. The [upstream PR](https://github.com/gufo-org/gufo/pull/2707)
covers continuous voice. Additional capabilities here require the
packaged host. Weights and personal voice assets are separate.
