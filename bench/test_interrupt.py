import unittest

from interrupt import measure
from timeline import Playback


class InterruptTest(unittest.TestCase):
    def setUp(self):
        audio = Playback()
        voice = b"\x00\x40"*24000
        audio.append(1.4, voice)
        audio.append(2.2, voice[:24000] + bytes(24000))
        audio.append(5.3, voice)
        self.capture = audio.summary(voice*5)

    def test_fifo_replay_and_subsample_silence(self):
        r = measure(self.capture, 1.8, [1, 2])
        self.assertAlmostEqual(r["stop"], 1.1)
        self.assertAlmostEqual(r["remaining"], .7)
        self.assertAlmostEqual(r["instant"], .7)
        self.assertAlmostEqual(r["saving"], .4)
        self.assertAlmostEqual(r["next_sound"], .3)
        self.assertAlmostEqual(r["stop"], r["final_input"]+r["delivery"]+r["remaining"])

    def test_silent_flush_does_not_extend_word(self):
        chunks = self.capture["chunks"]
        chunks.insert(2, dict(arrival_s=3.1, samples=480, queue_s=.3,
                              sound_start_s=None, sound_end_s=None))
        r = measure(self.capture, 1.8, [1, 2, 3])
        self.assertAlmostEqual(r["stop"], 1.1)
        self.assertAlmostEqual(r["final_input"], .2)

    def test_incomplete_or_unmatched_cue(self):
        for onset, times in [(1.8, [1, 3]), (1.1, [1, 2]), (1.8, []), (1.8, [1, 2, 5])]:
            with self.assertRaises(ValueError):
                measure(self.capture, onset, times)
