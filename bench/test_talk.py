"""Client transport tests. No network or audio devices needed."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "examples"))
from talk import Audio, FRAME, SILENCE


class TestControls(unittest.TestCase):
    def test_midword_pause(self):
        audio = Audio()
        a, b = bytes([12]) * FRAME, bytes([13]) * FRAME
        audio.append(a + b)
        self.assertEqual(audio.tick(a), (a, a))
        audio.paused = True
        audio.append(a)  # a reply that was in flight at pause
        for _ in range(500):
            self.assertEqual(audio.tick(b), (None, SILENCE))
        audio.paused = False
        self.assertEqual(audio.tick(a), (a, b))
        self.assertEqual(audio.tick(a), (a, a))
        self.assertEqual(audio.tick(a), (a, SILENCE))

    def test_mute_and_buffer(self):
        audio = Audio(30)
        tone = bytes([1]) * FRAME
        audio.muted = True
        audio.append(tone)
        audio.append(tone)
        self.assertEqual(audio.tick(tone), (SILENCE, SILENCE))
        self.assertEqual(audio.tick(tone), (SILENCE, SILENCE[:FRAME//2] + tone[:FRAME//2]))
        audio.muted = False
        self.assertEqual(audio.tick(tone), (tone, tone))

    def test_bad_reply(self):
        audio = Audio()
        with self.assertRaises(ValueError):
            audio.append(b"1")
        with self.assertRaises(RuntimeError):
            audio.append(bytes(6 * 48000))


if __name__ == "__main__":
    unittest.main()
