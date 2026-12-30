"""Offline contract checks. Synthetic messages only, no server or model required."""
import asyncio
import base64
import json
from types import SimpleNamespace
import unittest

import events
from events import replay


class Scripted:
    """Feed fixed receipts at the boundaries of real socket_replay.stream packets."""

    def __init__(self):
        self.queue = asyncio.Queue()
        self.packets = 0

    def emit(self, kind, **fields):
        self.queue.put_nowait(json.dumps(dict(type=kind, **fields)))

    async def recv(self):
        return await self.queue.get()

    async def send(self, raw):
        m = json.loads(raw)
        kind, key = m["type"], m.get("event_id")
        if key in ("tool-unknown", "tool-duplicate"):
            self.emit("error", error=dict(type="invalid_request_error", code="rejected", event_id=key))
        elif key == "tool-result":
            self.emit("conversation.item.created", item=m["item"])
        elif kind == events.UPDATE:
            self.emit(events.QUEUED, client_event_id=key)
        elif kind == "input_audio_buffer.clear":
            self.emit("input_audio_buffer.cleared", sample_start=24*replay.RATE)
        elif kind == "input_audio_buffer.append":
            if len(base64.b64decode(m["audio"])) != 960:
                raise ValueError("expected 20 ms packet")
            self.packets += 1
            i, partial = divmod(self.packets, 50)
            if partial:
                return
            self.emit(events.PROCESSED, **self.metadata(i), seq=i, frame_id=i, sample_end=i*replay.RATE,
                      image_status="accepted" if i == 6 else "none", image_max_slices=int(i == 6),
                      decision="listen", consumed_events={7: ["job-01"], 10: ["job-02"]}.get(i, []),
                      consumed_results=["tc_000001"] if i == 10 else [])
            if i in (2, 4, 15):
                response = dict(id=f"r-{i}", output_modalities=["text"])
                self.emit("response.created", response=response)
                if i == 2:
                    self.emit("response.output_item.done", item=dict(
                        type="function_call", call_id="tc_000001", name="get_weather",
                        arguments='{"city":"Paris"}'))
                else:
                    self.emit("response.output_text.delta",
                              delta="Four." if i == 4 else "Maple. Green. Red. Snow.")
                self.emit("response.done", response=dict(response, status="completed"))
        elif kind == "input_audio_buffer.annotate" or key in ("unit-4", "unit-15"):
            self.emit("input_audio_buffer.annotated", **self.metadata(int(key.split("-")[1])))
        else:
            raise ValueError("unexpected outbound packet")

    @staticmethod
    def metadata(i):
        return dict(text_accepted=i in (4, 6, 15), sample_start=(i-1)*replay.RATE,
                    client_event_id=f"unit-{i}" if i == 4 or 6 <= i <= 15 else None,
                    listen_only=6 <= i < 15, interrupt=i == 6,
                    image_id="picture-6" if i == 6 else None, capture_ms=(i-1)*1000 if 6 <= i < 15 else None)


class ApplicationEvents(unittest.IsolatedAsyncioTestCase):
    async def test_real_packet_stream_and_partial_recall(self):
        ws = Scripted()
        script = events.Updates(object(), "tc_000001")
        report = dict(case="tool-events", mode="text", rejections={}, calls=[], paced=False)
        args = SimpleNamespace(mode="text", fast=True, no_vision=False, cancel=False)
        steps = events.plan([(replay.SILENCE, {}) for _ in range(24)], b"red ball", True)
        await replay.stream(ws, args, "tool-control", steps, report,
                            replay.Responses("text", None), events=script)
        self.assertEqual(ws.packets, 1200)

        def score():
            return events.score(report, script.updates, True, True)

        actual = score()
        for key in ("math", "typed", "camera", "forecast", "first_update", "resumed"):
            self.assertTrue(actual[key])
        self.assertFalse(actual["second_update"])
        for i, change in [(2, dict(consumed_results=["tc_000001"])), (6, dict(consumed_events=["job-01"])),
                          (7, dict(consumed_events=[])), (8, dict(text="private")),
                          (10, dict(consumed_results=[])), (11, dict(consumed_events=["job-02"]))]:
            row = report["units"][i - 1]
            original = row["processed"]
            row["processed"] = original | change
            with self.assertRaises(ValueError):
                score()
            row["processed"] = original
        report["units"][14]["reply"]["text"] = "GJL811"
        with self.assertRaises(events.Violation):
            score()

    def test_disconnect_and_repeated_acknowledgement(self):
        updates = events.Updates(object(), "tc_000001")
        with self.assertRaises(events.Violation):
            updates.received(dict(type=events.PROCESSED, consumed_events=[events.FIRST]), 1, 2)
        updates.updates[events.FIRST] = {"sent_seq": 6}
        message = dict(type=events.QUEUED, client_event_id=events.FIRST)
        updates.received(message, 5, 5.2)
        with self.assertRaises(events.Violation):
            updates.received(message, 5, 5.3)
        with self.assertRaises(events.Violation):
            events.queued(dict(message, text="private"), events.FIRST)

    def test_no_picture_and_playback_cut(self):
        steps = events.plan([(replay.SILENCE, {}) for _ in range(24)], None, False)
        self.assertFalse(any("image" in e or "interrupt" in e for _, e in steps))
        chunks = [dict(seq=4, arrival_s=4.5, samples=24000, queue_s=0),
                  dict(seq=5, arrival_s=5.1, samples=12000, queue_s=.4)]
        self.assertEqual(events.playback(chunks, 5, False)["simulated_stale_samples"], 24000)
        self.assertEqual(events.playback(chunks, 5, True)["simulated_drop_samples"], 24000)

    def test_legacy_and_blind_capabilities(self):
        args = SimpleNamespace(no_vision=True, mode="audio")
        event = dict(type="session.updated", session=dict(output_modalities=["audio"], model="test"))
        with self.assertRaises(events.Violation):
            events.capabilities(event, args, True)
        event["session"]["duplex"] = dict(vision=False, annotations=True, interrupt=True,
            application_events=True, tool_receipts=True, output_modalities=["audio", "text"],
            image_default_slices=0, image_max_slices=0, unit_samples=24000)
        self.assertEqual(events.capabilities(event, args, True), "test")


if __name__ == "__main__":
    unittest.main()
