import unittest

from timeline import Playback, bounds


class TestTimeline(unittest.TestCase):
    def test_silence_and_threshold(self):
        self.assertIsNone(bounds(bytes(48000)))
        tone = bytes(24000) + b"\x04\x01" + bytes(23998)
        self.assertEqual(bounds(tone), (0.5, 12001 / 24000))

    def test_playout_tracks_queued_audio_and_underrun(self):
        playback = Playback()
        voiced = b"\x00\x40" * 24000
        playback.append(1.5, bytes(24000) + voiced[:24000])
        playback.append(2, voiced)
        playback.append(3.75, voiced)
        report = playback.summary(voiced + bytes(12000))
        self.assertEqual(report["gap_ms"], 1000)
        self.assertEqual(report["peak_queued_ms"], 500)
        self.assertEqual(report["max_starved_ms"], 250)

    def test_missing_voice(self):
        playback = Playback()
        playback.append(1, bytes(48000))
        with self.assertRaises(ValueError):
            playback.summary(b"\x04\x01")


if __name__ == "__main__":
    unittest.main()
