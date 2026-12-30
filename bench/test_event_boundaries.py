"""Exercise the application-event probes across socket boundaries, entirely offline."""
import json
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

with patch.object(sys, "path", [str(Path(__file__).resolve().parent / "fc"), *sys.path]):
    import event_limit
    import events


def socket(*replies):
    ws = AsyncMock()
    ws.__aenter__.return_value = ws
    ws.recv.side_effect = [json.dumps(msg) for msg in replies]
    return ws


def connections(*sockets):
    # Both probes import connect lazily. No websockets installation or loopback listener.
    client = SimpleNamespace(connect=Mock(side_effect=sockets))
    return patch.dict(sys.modules, {"websockets.asyncio.client": client})


def reject(key, reason):
    return dict(type="error", error=dict(type="invalid_request_error", code="invalid_request",
                                         event_id=key, message=reason))


def attempt(seq, key, *, failure=False):
    fields = dict(client_event_id=f"unit-{seq}", sample_start=(seq-1)*24000,
                  capture_ms=(seq-1)*1000, listen_only=True, text_accepted=False)
    queued = dict(type=events.QUEUED, client_event_id=key)
    staged = dict(type="input_audio_buffer.annotated", **fields)
    if failure:
        return [queued, staged, reject(f"audio-{seq}", "context_full"),
                dict(type="input_audio_buffer.cleared", sample_start=fields["sample_start"]),
                reject("after-error", "reopen the conversation")]
    return [queued, staged, dict(type=events.PROCESSED, **fields, seq=seq, frame_id=seq,
            sample_end=seq*24000, decision="listen", image_status="none", image_max_slices=0,
            consumed_events=[key], consumed_results=[], context_tokens=500)]


class EventBoundaries(unittest.IsolatedAsyncioTestCase):
    async def test_legacy_requires_missing_capability_and_explicit_rejection(self):
        args = SimpleNamespace(url="unused", label="fixture", legacy=True)
        greeting = dict(type="session.created", session={})
        denied = reject("ordinary", "unsupported")
        result = {}
        legacy = socket(greeting, denied)
        with connections(legacy):
            await events.run(args, result)
        self.assertEqual(result["legacy_rejection"], "invalid_request")
        self.assertEqual(legacy.send.await_count, 1)
        self.assertNotIn("unpublished-sentinel", json.dumps(result))

        # A current provider before tool activation is a different case.
        current = socket(dict(greeting, session={"duplex": {"application_events": False}}), denied)
        with connections(current), self.assertRaises(events.Violation):
            await events.run(args, {})
        current.send.assert_not_awaited()
        accepted = socket(greeting, dict(type=events.QUEUED, client_event_id="ordinary"))
        with connections(accepted), self.assertRaises(ValueError):
            await events.run(args, {})

    async def test_repeated_public_id_never_redirects_old_callback(self):
        old, active = socket(), socket()
        # Two handles can compare equal by endpoint. Ownership requires identity.
        old.__eq__.return_value = active.__eq__.return_value = True
        call = "tc_000001"
        self.assertFalse(await events.deliver(active, old, call))
        old.send.assert_not_awaited()
        active.send.assert_not_awaited()
        self.assertTrue(await events.deliver(active, active, call))
        active.send.assert_awaited_once()
        self.assertEqual(json.loads(active.send.await_args.args[0])["item"]["call_id"], call)

    async def test_exhaustion_and_unconfirmed_id_reuse_on_new_socket(self):
        greeting = dict(type="session.created")
        caps = dict(annotations=True, unit_samples=24000, application_events=True, tool_receipts=True)
        ready = dict(type="session.updated", session=dict(model="test", duplex=caps,
                                                         output_modalities=["text"]))
        old = socket(greeting, ready, *attempt(1, "limit-1"), *attempt(2, "limit-2", failure=True))
        fresh = socket(greeting, ready, *attempt(1, "limit-2"))
        with connections(old, fresh):
            result = await event_limit.run(SimpleNamespace(url="unused", mode="text"))
        self.assertEqual((result["queued"], result["consumed"], result["clear_sample_start"]),
                         (2, 1, 24000))
        self.assertEqual(result["reset_consumed"], [result["unconsumed_id"]])
        messages = [json.loads(c.args[0]) for c in fresh.send.await_args_list]
        self.assertEqual(messages[1]["event_id"], "limit-2")
        self.assertEqual(messages[2]["sample_start"], 0)
        self.assertNotIn(event_limit.BODY, json.dumps(result))

    async def test_failed_unit_cannot_advance_clock_or_leak_a_receipt(self):
        for defect in ("advanced", "late", "receipt", "body"):
            replies = attempt(2, "job", failure=True)
            if defect == "advanced":
                replies[3]["sample_start"] += 24000
            elif defect == "late":
                replies.insert(3, attempt(2, "job")[-1])
            elif defect == "receipt":
                replies[2]["consumed_events"] = ["job"]
            else:
                replies[2]["error"]["message"] += event_limit.BODY
            with self.subTest(defect=defect), self.assertRaises(ValueError):
                await event_limit.attempt(socket(*replies), 2, "job")


class ReportPrivacy(unittest.TestCase):
    def test_unexpected_error_details_never_reach_cli_or_report(self):
        private = "private-fixture-body"
        bad = reject(private, private)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "report.json"
            args = ["events.py", "--legacy", "--out", str(path)]
            ws = socket(dict(type="session.created", session={}), bad)
            with connections(ws), patch.object(sys, "argv", args), self.assertRaises(SystemExit) as caught:
                events.main()
            self.assertEqual(ws.recv.await_count, 2)
            self.assertNotIn(private, str(caught.exception))
            self.assertNotIn(private, path.read_text())
            report = json.loads(path.read_text())
            self.assertFalse(report["completed"])
            self.assertEqual(report["failure"], "ValueError")


if __name__ == "__main__":
    unittest.main()
