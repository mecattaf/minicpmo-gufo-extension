"""Offline checks for the quiet observation schedule and independent recall scores."""
import unittest

from quiet import NOTE, PICTURE, QUIET, RELEASE, plan, replay, score


class Quiet(unittest.TestCase):
    def setUp(self):
        steps = plan([(replay.SILENCE, {}) for _ in range(24)], b"red ball")
        units = []
        for n, (pcm, event) in enumerate(steps, 1):
            row = replay.describe(n, pcm, event)
            self.assertEqual(row["listen"], n in QUIET)
            msg = replay.annotation(n, event) or {}
            row["processed_s"] = n
            row["processed"] = dict(decision="listen", image_id=msg.get("image_id"),
                                    capture_ms=msg.get("capture_ms"), text_accepted="text" in event,
                                    image_status="accepted" if "image" in event else "none")
            units.append(row)
        units[RELEASE - 1]["reply"] = dict(text="Maple, red, and snowing.", samples=0)
        self.trace = dict(case="tool-quiet", units=units, mode="text", chunks=[],
                          calls=[dict(id="tc_000001")],
                          tool=dict(id="tc_000001", seq=2, question_seq=4,
                                    result_seq=10, accepted_s=9.5),
                          rejections={"tool-unknown": "invalid", "tool-duplicate": "invalid"})

    def test_partial_recall(self):
        actual = score(self.trace)
        self.assertTrue(actual["resumed"] and actual["camera"] and actual["typed"] and actual["forecast"])
        self.trace["units"][RELEASE - 1]["reply"]["text"] = "Maple."
        actual = score(self.trace)
        self.assertTrue(actual["typed"])
        self.assertFalse(actual["camera"] or actual["forecast"])

    def test_audio_resume_requires_signal_after_release(self):
        self.trace["mode"] = "audio"
        self.trace["chunks"] = [dict(seq=5, sound_start_s=5.1), dict(seq=15, sound_start_s=None)]
        self.assertFalse(score(self.trace)["resumed"])
        self.trace["chunks"].append(dict(seq=16, sound_start_s=16.1))
        self.assertTrue(score(self.trace)["resumed"])

    def test_reject_stale_or_missing_evidence(self):
        for n, change in [(NOTE, dict(text_accepted=False)), (PICTURE, dict(capture_ms=1))]:
            row = self.trace["units"][n - 1]
            original = row["processed"]
            row["processed"] = original | change
            with self.assertRaises(ValueError):
                score(self.trace)
            row["processed"] = original
        self.trace["tool"]["accepted_s"] = 15.1
        with self.assertRaises(ValueError):
            score(self.trace)

    def test_reject_early_output_and_private_sentinel(self):
        early = self.trace["units"][NOTE - 1]
        early["reply"] = dict(text="", samples=0)
        with self.assertRaises(ValueError):
            score(self.trace)
        del early["reply"]
        self.trace["units"][RELEASE - 1]["reply"]["text"] = "ZXR948"
        with self.assertRaises(ValueError):
            score(self.trace)


if __name__ == "__main__":
    unittest.main()
