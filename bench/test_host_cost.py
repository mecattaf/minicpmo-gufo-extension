"""Offline checks for the two timing boundaries and backlog prediction."""
import json
from pathlib import Path
import tempfile
import unittest

import host_cost
import test_video_report


class HostCost(unittest.TestCase):
    def setUp(self):
        # The next second is already sent when the first reply finishes.
        # Its early text receipt alone would make the second look unqueued.
        reply = dict(done_s=2.3, first_text_s=1.502, samples=240)
        self.trace = dict(units=[
            dict(seq=1, sent_s=1.0, processed_s=1.501, processed=dict(total_ms=500), reply=reply),
            dict(seq=2, sent_s=2.0, processed_s=2.7, processed=dict(total_ms=399)),
            dict(seq=3, sent_s=3.0, processed_s=3.1, processed=dict(total_ms=99))],
            chunks=[dict(seq=1, arrival_s=2.299, samples=240)])
        self.frames = [dict(decision="speak", total_ms=1298),
                       dict(decision="listen", total_ms=399),
                       dict(decision="listen", total_ms=99)]

    def test_completion_and_pcm_use_final_native_timer(self):
        rows = host_cost.measure(self.trace, self.frames)
        stats = host_cost.summary(rows)
        self.assertEqual(stats["unqueued_completion_residual"], dict(n=2, ms=[1.5, 2, 2]))
        self.assertEqual(stats["unqueued_pcm_residual"], dict(n=1, ms=[1, 1, 1]))
        self.assertEqual(stats["unqueued_residual_percent"], round(300/1400, 3))
        self.assertEqual(stats["native_after_receipt_timer"]["ms"], [798]*3)
        self.assertEqual(stats["pcm_to_done"]["ms"], [1]*3)
        self.assertEqual(stats["processed_to_text"]["ms"], [1]*3)

    def test_queue_prediction_uses_no_observed_completions_and_can_recover(self):
        rows = host_cost.measure(self.trace, self.frames)
        self.assertNotIn("residual", rows[1])
        self.assertEqual([r["predicted"] for r in rows], [2298, 2697, 3099])
        self.assertEqual(rows[1]["finish"] - rows[1]["predicted"], 3)
        self.assertEqual(rows[2]["finish"] - rows[2]["predicted"], 1)

    def test_empty_audio_and_text_distributions(self):
        rows = host_cost.measure(self.trace, self.frames)
        result = host_cost.summary(rows[1:])
        self.assertEqual(result["unqueued_pcm_residual"], dict(n=0, ms=None))
        self.assertEqual(result["processed_to_text"], dict(n=0, ms=None))

    def test_inconsistent_timestamps_and_audio_are_rejected(self):
        for target, key, value in [(self.frames[0], "total_ms", 400),
                                   (self.trace["units"][0]["reply"], "first_text_s", 1.4),
                                   (self.trace["chunks"][0], "arrival_s", 2.31),
                                   (self.trace["chunks"][0], "samples", 241),
                                   (self.trace["units"][1], "processed_s", float("nan"))]:
            with self.subTest(key=key):
                original = target[key]
                target[key] = value
                with self.assertRaises(ValueError):
                    host_cost.measure(self.trace, self.frames)
                target[key] = original

    def test_report_verifies_the_sweep_before_summarizing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            builder = test_video_report.VideoReport()
            builder.root = root
            lines = []
            for name in ("video-540-1", "video-1080-1"):
                path, profile = builder.capture(name, range(1, 17))
                trace = json.loads(path.read_text())
                trace["units"][7]["processed_s"] = 8.08
                trace["units"][7]["processed"]["total_ms"] = 77
                path.write_text(json.dumps(trace))
                lines.extend(profile)
            log = root / "server.log"
            log.write_text("\n".join(lines))
            result = host_cost.report(root, log, "low")
            self.assertEqual(result["units"], 32)
            self.assertEqual(result["unqueued_completion_residual"]["n"], 30)
            self.assertEqual(result["native_after_receipt_timer"]["ms"], [123]*3)
            trace["units"][7]["reply"]["usage"]["input_tokens"] += 1
            path.write_text(json.dumps(trace))
            with self.assertRaisesRegex(ValueError, "evaluation counters"):
                host_cost.report(root, log, "low")


if __name__ == "__main__":
    unittest.main()
