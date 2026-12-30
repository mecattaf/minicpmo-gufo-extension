#!/usr/bin/env python3
"""PipeWire client for a Gufo continuous voice socket. Use headphones."""
import argparse
import asyncio
import base64
import json
import struct
import sys
from collections import deque
from contextlib import AsyncExitStack

RATE = 24000
FRAME = RATE * 2 // 50  # 20 ms mono PCM16
SILENCE = bytes(FRAME)
SAMPLES = struct.Struct(f"<{FRAME // 2}h")


class Audio:
    def __init__(self, buffer_ms=0, duck_db=12):
        self.paused = self.muted = self.ducked = False
        self.duck_db = duck_db
        self.gain = 1.0
        self.pending = bytearray()
        self.buffer_bytes = buffer_ms * RATE // 1000 * 2

    def append(self, pcm):
        if len(pcm) % 2:
            raise ValueError("partial PCM16 sample")
        if not self.pending and pcm:
            self.pending.extend(bytes(self.buffer_bytes))
        self.pending.extend(pcm)
        if len(self.pending) > 5 * RATE * 2:
            raise RuntimeError("more than five seconds of playback queued")

    def tick(self, mic):
        if self.paused:
            return None, SILENCE
        output = bytes(self.pending[:FRAME]).ljust(FRAME, b"\0")
        del self.pending[:FRAME]
        # Fade over the next 20 ms of playback. The queued PCM and microphone
        # stay untouched, even when a frame straddles two response items.
        target = 10 ** (-self.duck_db / 20) if self.ducked else 1.0
        if self.gain != 1.0 or target != 1.0:
            samples = SAMPLES.unpack(output)
            step = (target - self.gain) / len(samples)
            output = SAMPLES.pack(*(round(x * (self.gain + i * step))
                                    for i, x in enumerate(samples, 1)))
            self.gain = target
        return SILENCE if self.muted else mic, output


class AdaptiveReserve:
    """Reserve once per speech onset. Measure PCM arrivals on the microphone clock."""
    def __init__(self):
        self.recent = []
        self.turn = self.unit = None

    def processed(self, event):
        if event.get("listen_only") or event.get("interrupt"):
            self.turn = self.unit = None
            return
        self.unit = event if event.get("decision") == "speak" else None

    def padding(self, pcm, position, blocked):
        # A receipt may have no audio or several deltas. Only the first
        # nonempty delta can start a reserve or contribute a lag sample.
        if not pcm or self.unit is None:
            return 0
        unit, self.unit = self.unit, None
        turn = unit.get("turn_id")
        fresh = turn != self.turn
        self.turn = turn
        if blocked or not turn or not any(pcm):
            return 0
        # Delay relative to the end of this input unit, in 24 kHz samples.
        # A local hold freezes both the mic clock and playout.
        lag = position + FRAME // 2 - unit["sample_end"]
        reserve = 0
        if fresh and unit.get("turn_end") is False:
            reserve = 150 * RATE // 1000
            if self.recent:
                target = max(self.recent) - lag + FRAME // 2
                reserve = max(40 * RATE // 1000, min(reserve, target))
        self.recent = (self.recent + [lag])[-4:]
        return 2 * reserve


class InterruptGate:
    """Arm after 240 ms of quiet. Check 40 ms RMS windows on the mic clock."""
    def __init__(self, dbfs):
        # Two PCM16 frames contain FRAME samples in total.
        self.threshold = FRAME * (32768 * 10 ** (dbfs / 20)) ** 2
        self.reset()

    def reset(self):
        self.first = None
        self.quiet = 0
        self.recent = deque(maxlen=5)

    def trigger(self, mic):
        energy = sum(x * x for x in SAMPLES.unpack(mic))
        if self.first is None:
            self.first = energy
            return False
        active = self.first + energy >= self.threshold
        self.first = None
        if self.quiet < 6:
            self.quiet = 0 if active else self.quiet + 1
            return False
        self.recent.append(active)
        if active and sum(self.recent) >= 4:
            self.reset()
            return True
        return False


class Conversation(Audio):
    """Reserve at most one annotation per input second on the same socket as the PCM."""
    def __init__(self, buffer_ms=0, duck_db=12, text_output=False, annotations=True,
                 adaptive_buffer=False, interrupt_dbfs=None):
        super().__init__(buffer_ms, duck_db)
        if adaptive_buffer and (not annotations or text_output or buffer_ms):
            raise RuntimeError("Adaptive buffering requires timed voice output without a fixed reserve.")
        self.reserve = AdaptiveReserve() if adaptive_buffer else None
        if interrupt_dbfs is not None and (not annotations or text_output):
            raise RuntimeError("Automatic interruption requires timed voice output.")
        self.gate = InterruptGate(interrupt_dbfs) if interrupt_dbfs is not None else None
        self.text_output = text_output
        self.annotations = annotations
        self.position = 0
        self.processed_end = 0
        self.annotated = self.interrupt_at = None
        self.observe = False
        self.words = ""

    def tick(self, mic):
        if self.gate and not (self.paused or self.muted or self.observe or self.interrupt_at is not None):
            # Consume a speech onset even when idle. Only cut queued playout.
            if self.gate.trigger(mic) and self.pending:
                self.command("x")
        return super().tick(mic)

    def append(self, pcm):
        if self.reserve:
            blocked = self.paused or self.observe or self.interrupt_at is not None
            self.buffer_bytes = self.reserve.padding(pcm, self.position, blocked)
        super().append(pcm)

    def command(self, line):
        key = line.strip().lower()
        if not key:
            self.paused = not self.paused
        elif key == "d" and not self.text_output:
            self.ducked = not self.ducked
        elif key == "m":
            self.muted = not self.muted
        elif not self.annotations:
            raise ValueError("This server has no timed input controls.")
        elif key == "l":
            self.observe = not self.observe
        elif key == "x":
            self.pending.clear()
            start = self.position // RATE * RATE
            # An already annotated unit cannot be changed. Ignore earlier
            # output until the server processes this particular interruption.
            if self.interrupt_at != start:
                self.interrupt_at = start + RATE if self.annotated == start else start
        elif key.startswith("/say "):
            text = line.strip()[5:].strip()
            if self.words:
                raise ValueError("A typed message is still waiting for its input unit.")
            if not text or "\0" in text or len(text.encode()) > 2048:
                raise ValueError("Use 1 to 2048 UTF-8 bytes without NUL.")
            self.words = text
        else:
            raise ValueError("Unknown command.")
        if self.gate and key in ("", "m", "l", "x"):
            self.gate.reset()

    def before_packet(self):
        # Called only for a packet that will actually be sent. A hold freezes
        # this clock. Muting still sends every frame, filled with zeros.
        if self.annotations and self.position - self.processed_end >= 5 * RATE:
            raise RuntimeError("Five seconds of microphone input await processing. "
                               "Reconnect to start a fresh conversation.")
        start = self.position // RATE * RATE
        self.position += FRAME // 2
        interrupt = self.interrupt_at == start
        if self.annotated == start or not (interrupt or self.observe or self.words):
            return None
        self.annotated = start
        note = dict(type="input_audio_buffer.annotate", sample_start=start,
                    listen_only=self.observe or interrupt)
        if interrupt:
            note["interrupt"] = True
        if self.words:
            note["text"], self.words = self.words, ""
        return note

    def processed(self, event):
        # This client never clears the input buffer. Every completed second,
        # even silence, must advance the exclusive end by exactly one unit.
        end = event.get("sample_end")
        if type(end) is not int or end != self.processed_end + RATE or end > self.position:
            raise RuntimeError("Unexpected microphone sample_end. Reconnect to start a fresh conversation.")
        self.processed_end = end
        if self.reserve:
            self.reserve.processed(event)
        if self.interrupt_at is None or event["sample_start"] < self.interrupt_at:
            return
        if (event["sample_start"] != self.interrupt_at or not event.get("interrupt")
                or not event.get("listen_only") or event["decision"] != "listen"):
            raise RuntimeError("Gufo did not confirm the requested interruption")
        self.interrupt_at = None
        print("\n[Interruption processed]", file=sys.stderr)


async def pump(ws, audio, mic, speaker):
    while True:
        mic_frame = await mic.readexactly(FRAME)
        send, play = audio.tick(mic_frame)
        if speaker is not None:
            speaker.write(play)
            await speaker.drain()
        if send is not None:
            note = audio.before_packet()
            if note:
                await ws.send(json.dumps(note))
            await ws.send(json.dumps(dict(type="input_audio_buffer.append",
                                          audio=base64.b64encode(send).decode())))


async def receive(ws, audio):
    async for message in ws:
        event = json.loads(message)
        if event["type"] == "error":
            raise RuntimeError(event["error"])
        if event["type"] == "response.done" and event["response"]["status"] == "failed":
            details = event["response"].get("status_details") or {}
            reason = (details.get("error") or {}).get("message") or "no error details"
            raise RuntimeError(f"Gufo response failed: {reason}")
        if audio.annotations and event["type"] == "input_audio_buffer.processed":
            audio.processed(event)
        if audio.interrupt_at is not None:
            continue
        if event["type"] == "response.output_audio.delta":
            if audio.text_output:
                raise RuntimeError("Unexpected audio in text mode")
            audio.append(base64.b64decode(event["delta"], validate=True))
        if event["type"] in ("response.output_audio_transcript.delta", "response.output_text.delta"):
            print(event["delta"], end="", flush=True)


async def controls(audio):
    stream = asyncio.StreamReader()
    loop = asyncio.get_running_loop()
    pipe, _ = await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(stream), sys.stdin)
    try:
        print("Press Enter to hold/resume. Type a command then Enter. "
              "m toggles mic mute, q quits.", file=sys.stderr)
        if not audio.text_output:
            print(f"d lowers/restores playback by {audio.duck_db} dB.", file=sys.stderr)
        if audio.annotations:
            print("x interrupts, l toggles listen-only, /say TEXT sends a message.", file=sys.stderr)
        while line := await stream.readline():
            if line.strip().lower() == b"q":
                return
            try:
                audio.command(line.decode("utf-8"))
            except ValueError as e:
                print(e, file=sys.stderr)
                continue
            state = ["paused" if audio.paused else "running", "mic muted" if audio.muted else "mic on"]
            if not audio.text_output:
                state.append(f"-{audio.duck_db} dB" if audio.ducked else "normal volume")
            if audio.observe:
                state.append("listen-only")
            if audio.interrupt_at is not None:
                state.append("interrupt pending")
            if audio.words:
                state.append("message queued")
            print("\n[" + ", ".join(state) + "]", file=sys.stderr)
    finally:
        pipe.close()


async def close(child):
    if child.returncode is None:
        child.terminate()
    await child.wait()


async def run(args):
    from websockets.asyncio.client import connect
    async with connect(args.url, open_timeout=120, proxy=None) as ws, AsyncExitStack() as stack:
        event = json.loads(await asyncio.wait_for(ws.recv(), 120))
        if event["type"] != "session.created":
            raise RuntimeError(event)
        duplex = event["session"].get("duplex", {})
        annotations = duplex.get("unit_samples") == RATE and duplex.get("annotations", False)
        if args.interrupt_dbfs is not None and (annotations is not True or duplex.get("interrupt") is not True):
            raise RuntimeError("--interrupt-dbfs requires timed annotations and interrupt support.")
        if args.text_output:
            await ws.send(json.dumps(dict(type="session.update", session={"output_modalities": ["text"]})))
            update = json.loads(await asyncio.wait_for(ws.recv(), 120))
            if update["type"] != "session.updated" or update["session"]["output_modalities"] != ["text"]:
                raise RuntimeError(update.get("error", "Text output unavailable"))
        audio = Conversation(args.buffer_ms, args.duck_db, args.text_output, annotations,
                             args.adaptive_buffer, args.interrupt_dbfs)
        fmt = ["--raw", "--format", "s16", "--rate", str(RATE), "--channels", "1",
               "--latency", "20ms", "-"]
        playback = None
        if not args.text_output:
            speaker = await asyncio.create_subprocess_exec("pw-play", *fmt, stdin=asyncio.subprocess.PIPE)
            stack.push_async_callback(close, speaker)
            playback = speaker.stdin
        mic = await asyncio.create_subprocess_exec("pw-record", *fmt, stdout=asyncio.subprocess.PIPE)
        stack.push_async_callback(close, mic)
        tasks = [asyncio.create_task(coro) for coro in (
            pump(ws, audio, mic.stdout, playback), receive(ws, audio), controls(audio))]
        try:
            done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            for task in done:
                task.result()
            if tasks[1] in done:
                print("\n[Gufo closed the connection]", file=sys.stderr)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.gather(*tasks, return_exceptions=True)


def options(argv=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--url", default="ws://127.0.0.1:19067/v1/realtime")
    p.add_argument("--text-output", action="store_true", help="print spoken text without audio playback")
    reserve = p.add_mutually_exclusive_group()
    reserve.add_argument("--buffer-ms", type=int, default=0, help="prefill on an empty playback queue (0 to 500)")
    reserve.add_argument("--adaptive-buffer", action="store_true",
                         help="reserve up to 150 ms once at speech onset using timed unit receipts")
    p.add_argument("--duck-db", type=int, default=12,
                   help="playback reduction toggled by d + Enter (1 to 60 dB, default 12, starts off)")
    p.add_argument("--interrupt-dbfs", type=float, metavar="DBFS",
                   help="interrupt queued playback on sustained mic activity after quiet (-96 to 0 dBFS, off by default)")
    args = p.parse_args(argv)
    if args.interrupt_dbfs is not None:
        if args.text_output:
            p.error("--interrupt-dbfs requires audio output")
        if not -96 <= args.interrupt_dbfs <= 0:
            p.error("--interrupt-dbfs must be -96 to 0")
    if args.adaptive_buffer and args.text_output:
        p.error("--adaptive-buffer requires audio output")
    if not 0 <= args.buffer_ms <= 500:
        p.error("--buffer-ms must be 0 to 500")
    if not 1 <= args.duck_db <= 60:
        p.error("--duck-db must be 1 to 60")
    return args


if __name__ == "__main__":
    args = options()
    try:
        from websockets.exceptions import WebSocketException
    except ImportError:
        raise SystemExit("Install the Python package websockets, version 16 or 17.") from None
    try:
        asyncio.run(run(args))
    except KeyboardInterrupt:
        pass
    except RuntimeError as error:
        raise SystemExit(str(error)) from None
    except EOFError:
        raise SystemExit("The microphone stream ended. Check pw-record.") from None
    except FileNotFoundError as error:
        raise SystemExit(f"Cannot start {error.filename}. Install PipeWire tools.") from None
    except OSError as error:
        raise SystemExit(f"Cannot reach Gufo or the audio devices ({error}). "
                         "Wait until the server has loaded the model.") from None
    except WebSocketException as error:
        raise SystemExit(f"Connection to Gufo ended ({error}). "
                         "Reconnect to start a fresh conversation.") from None
