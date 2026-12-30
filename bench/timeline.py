"""Estimate playback at a client that enqueues PCM on receipt and never drops it."""
from array import array
import sys


def bounds(pcm):
    """First and last active sample, exclusive end. Peak threshold of -42 dBFS."""
    samples = array("h", pcm)
    if sys.byteorder == "big":
        samples.byteswap()
    first = next((i for i, x in enumerate(samples) if abs(x) >= 260), None)
    if first is None:
        return None
    tail = next(i for i, x in enumerate(reversed(samples)) if abs(x) >= 260)
    return first / 24000, (len(samples) - tail) / 24000


class Playback:
    def __init__(self):
        self.chunks = []
        self.end = 0

    def append(self, arrival, pcm):
        start = max(arrival, self.end)
        activity = bounds(pcm)
        self.chunks.append({
            "arrival_s": arrival,
            "samples": len(pcm) // 2,
            "queue_s": start - arrival,
            "starved_s": max(0, arrival - self.end) if self.chunks else 0,
            "sound_start_s": start + activity[0] if activity else None,
            "sound_end_s": start + activity[1] if activity else None,
        })
        self.end = start + len(pcm) / 48000

    def summary(self, caller_pcm):
        activity = bounds(caller_pcm)
        first = next((c["sound_start_s"] for c in self.chunks
                      if c["sound_start_s"] is not None), None)
        if first is None or activity is None:
            raise ValueError("Both input and output must include non-silent audio")
        return {
            "caller_last_active_s": activity[1],
            "first_sound_s": first,
            "gap_ms": round(1000 * (first - activity[1]), 2),
            "max_starved_ms": round(1000 * max(c["starved_s"] for c in self.chunks), 2),
            "peak_queued_ms": round(1000 * max(c["queue_s"] for c in self.chunks), 2),
            "chunks": self.chunks,
        }
