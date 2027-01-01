#!/usr/bin/env python3
"""PipeWire client for a Gufo continuous voice socket. Use headphones."""
import argparse
import asyncio
import base64
import json
import mimetypes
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


def message(role, *content):
    return dict(type="conversation.item.create", item=dict(type="message", role=role, content=list(content)))


def picture(path, detail="high"):
    """A PNG or JPEG file as a user message. The model reads no WebP."""
    kind = mimetypes.guess_type(path)[0]
    if kind not in ("image/png", "image/jpeg"):
        raise ValueError("Use a .png or .jpg file.")
    with open(path, "rb") as file:
        data = file.read(3 << 20 | 1)
    if len(data) > 3 << 20:
        raise ValueError("Use a picture of at most 3 MiB.")
    url = f"data:{kind};base64,{base64.b64encode(data).decode()}"
    return message("user", dict(type="input_image", image_url=url, detail=detail))


class Conversation(Audio):
    """Turns terminal commands into events for the socket that carries the PCM."""
    def __init__(self, buffer_ms=0, duck_db=12, text_output=False, features=None, interrupt_dbfs=None):
        super().__init__(buffer_ms, duck_db)
        self.gate = InterruptGate(interrupt_dbfs) if interrupt_dbfs is not None else None
        self.text_output = text_output
        self.features = features or {}
        self.outbox = deque()
        self.sent = 0
        self.response = self.stale = None

    def tick(self, mic):
        if self.gate and not (self.paused or self.muted):
            # Consume a speech onset even when idle. Only cut queued playout.
            if self.gate.trigger(mic) and self.pending:
                self.command("x")
        return super().tick(mic)

    def queue(self, event):
        self.sent += 1
        self.outbox.append(dict(event, event_id=f"talk_{self.sent}"))

    def command(self, line):
        line = line.strip()
        key = line.lower()
        text = line.partition(" ")[2].strip()
        if not key:
            self.paused = not self.paused
        elif key == "d" and not self.text_output:
            self.ducked = not self.ducked
        elif key == "m":
            self.muted = not self.muted
        elif key == "x":
            # The reply that is open now may still send audio. Drop that too.
            self.pending.clear()
            self.stale = self.response
            self.queue(dict(type="response.cancel"))
        elif key.startswith("/say "):
            self.queue(message("user", dict(type="input_text", text=text)))
        elif key.startswith("/note "):
            if not self.features.get("system_messages"):
                raise ValueError("This server takes no application messages.")
            self.queue(message("system", dict(type="input_text", text=text)))
        elif key.startswith("/look "):
            if not self.features.get("images"):
                raise ValueError("This server takes no pictures. Start it with --minicpmo-vision.")
            self.queue(picture(text))
        else:
            raise ValueError("Unknown command.")
        if self.gate and key in ("", "m", "x"):
            self.gate.reset()

    def received(self, event):
        """Apply one server event. Returns assistant text to print."""
        kind = event["type"]
        if kind == "error":
            error = event["error"]
            if not str(error.get("event_id", "")).startswith("talk_"):
                raise RuntimeError(error)
            print(f"\n[Refused: {error['message']}]", file=sys.stderr)
        elif kind == "conversation.item.consumed":
            print("\n[The model has read your message]", file=sys.stderr)
        elif kind == "response.created":
            self.response = event["response"]["id"]
        elif kind == "response.done":
            self.response = None
            status = event["response"]["status"]
            details = event["response"].get("status_details") or {}
            if status == "failed":
                reason = (details.get("error") or {}).get("message") or "no error details"
                raise RuntimeError(f"Gufo response failed: {reason}")
            if status == "cancelled":  # by us, or because the model yielded
                self.pending.clear()
        elif event.get("response_id") == self.stale is not None:
            pass
        elif kind == "response.output_audio.delta":
            if self.text_output:
                raise RuntimeError("Unexpected audio in text mode")
            self.append(base64.b64decode(event["delta"], validate=True))
        elif kind in ("response.output_audio_transcript.delta", "response.output_text.delta"):
            return event["delta"]
        return ""


async def pump(ws, audio, mic, speaker):
    while True:
        mic_frame = await mic.readexactly(FRAME)
        send, play = audio.tick(mic_frame)
        if speaker is not None:
            speaker.write(play)
            await speaker.drain()
        while audio.outbox:
            await ws.send(json.dumps(audio.outbox.popleft()))
        if send is not None:
            await ws.send(json.dumps(dict(type="input_audio_buffer.append",
                                          audio=base64.b64encode(send).decode())))


async def receive(ws, audio):
    async for raw in ws:
        print(audio.received(json.loads(raw)), end="", flush=True)


async def controls(audio):
    stream = asyncio.StreamReader()
    loop = asyncio.get_running_loop()
    pipe, _ = await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(stream), sys.stdin)
    try:
        print("Press Enter to hold/resume. Type a command then Enter. "
              "m toggles mic mute, q quits.", file=sys.stderr)
        if not audio.text_output:
            print(f"d lowers/restores playback by {audio.duck_db} dB.", file=sys.stderr)
        print("x interrupts, /say TEXT sends a message, /note TEXT an application message, "
              "/look FILE a picture.", file=sys.stderr)
        while line := await stream.readline():
            if line.strip().lower() == b"q":
                return
            try:
                audio.command(line.decode("utf-8"))
            except (ValueError, OSError) as e:
                print(e, file=sys.stderr)
                continue
            state = ["paused" if audio.paused else "running", "mic muted" if audio.muted else "mic on"]
            if not audio.text_output:
                state.append(f"-{audio.duck_db} dB" if audio.ducked else "normal volume")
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
        if not event["session"].get("duplex"):
            raise RuntimeError("This server holds no continuous conversations.")
        features = event["session"].get("item_features")
        if args.text_output:
            await ws.send(json.dumps(dict(type="session.update", session={"output_modalities": ["text"]})))
            update = json.loads(await asyncio.wait_for(ws.recv(), 120))
            if update["type"] != "session.updated" or update["session"]["output_modalities"] != ["text"]:
                raise RuntimeError(update.get("error", "Text output unavailable"))
        audio = Conversation(args.buffer_ms, args.duck_db, args.text_output, features,
                             args.interrupt_dbfs)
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
    p.add_argument("--buffer-ms", type=int, default=0, help="prefill on an empty playback queue (0 to 500)")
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
