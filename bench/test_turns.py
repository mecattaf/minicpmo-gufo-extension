import unittest

from compare_turns import compare, dialog


class TestTurns(unittest.TestCase):
    def test_require_matched_input(self):
        capture = dict(input_sha256="a", caller_last_active_s=4.5, lead_ms=250, gap_ms=1000)
        self.assertEqual(compare(capture, dict(capture, gap_ms=1100)), (1000, 1100))
        for change in (dict(input_sha256="b"), dict(lead_ms=0), dict(caller_last_active_s=4.3)):
            with self.assertRaises(ValueError):
                compare(capture, dict(capture, **change))

    def test_resume_before_cue(self):
        responses = [dict(done_s=9, transcript="one"), dict(done_s=10, transcript="one"),
                     dict(done_s=13.25, transcript="one two")]
        self.assertEqual(dialog(dict(responses=responses)), "9.00 one / 13.25 two")


if __name__ == "__main__":
    unittest.main()
