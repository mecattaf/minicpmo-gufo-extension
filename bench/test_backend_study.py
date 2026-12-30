import unittest

from backend_study import components, graph_count


class Counters(unittest.TestCase):
    def test_skip_first_unit(self):
        self.assertEqual(graph_count([(7+i, 12+2*i) for i in range(16)]),
                         dict(captures=15, launches=30, reuses=15))
        self.assertIsNone(graph_count([]))

    def test_missing_and_inconsistent(self):
        for counters in [[(0, 0)]*15, [(1, 1), (2, 1)]+[(3, 4)]*14,
                         [(2, 1)]+[(3, 3)]*15, [(2, 3)]+[(1, 3)]*15]:
            with self.assertRaises(ValueError):
                graph_count(counters)

    def test_new_session(self):
        block = ["[mcpmo-apm] iter=1 captures=3 launches=4",
                 "[prof] encoder index=1 APM=8.5ms",
                 "[speech] unit=0 count=25 ids=ff32",
                 "[prof] tts unit=0 n_text=4 cond=5 n_audio=25 talker_ms=12.3"]
        a, b = components(block * 2)
        self.assertEqual(a, b)
        self.assertEqual(a["speech"], [("0", "25")])
        self.assertEqual(a["ids"], [("0", "25", "ff32")])
        self.assertEqual(a["graphs"], [(3, 4)])


class MatchedTrials(unittest.TestCase):
    def setUp(self):
        import json
        from pathlib import Path
        path = Path(__file__).parent / "results/realtime/study4.jsonl"
        self.rows = [json.loads(line) for line in path.read_text().splitlines()]

    def test_graph_changes(self):
        from compare_backend import summarize
        by_name = {r["name"]: r for r in summarize(self.rows)}
        self.assertEqual(len(by_name), 12)
        self.assertEqual(by_name["study4base"]["captures"], 0)
        self.assertEqual(by_name["study4amp"]["captures"], 15)

    def test_reject_unmatched_inputs_or_output(self):
        from compare_backend import summarize
        for key in ("cap", "input_sha256", "speech_id_trace", "text", "output_sha256", "trial", "graphs"):
            bad = {**self.rows[-1], key: 0}
            with self.subTest(key=key), self.assertRaises(ValueError):
                list(summarize(self.rows[:-1]+[bad]))
