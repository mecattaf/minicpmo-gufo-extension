#!/usr/bin/env python3
"""Check whether a fresh Gufo session generates a reply on digital silence."""
import argparse
import asyncio
import base64
import json
import time

from websockets.asyncio.client import connect


async def idle(url):
    async with connect(url, proxy=None, open_timeout=120) as conn:
        ready = json.loads(await asyncio.wait_for(conn.recv(), 120))
        if ready["type"] != "session.created":
            raise ValueError(ready)
        start = time.monotonic()

        async def send():
            packet = json.dumps(dict(type="input_audio_buffer.append",
                                     audio=base64.b64encode(bytes(4800)).decode()))
            for i in range(100):
                await asyncio.sleep(max(0, (i+1)/10 + start - time.monotonic()))
                await conn.send(packet)

        task = asyncio.create_task(send())
        outputs = []
        while time.monotonic() - start < 11:
            try:
                msg = json.loads(await asyncio.wait_for(conn.recv(), .5))
            except asyncio.TimeoutError:
                continue
            if msg["type"] == "error":
                raise RuntimeError(msg)
            if msg["type"] in ["response.output_audio.delta", "response.output_audio_transcript.delta"]:
                outputs.append([round(time.monotonic()-start, 2), msg["type"], len(msg["delta"])])
        await task
        print(json.dumps(dict(seconds=10, outputs=outputs)))


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--url", default="ws://127.0.0.1:19067/v1/realtime")
    asyncio.run(idle(p.parse_args().url))
