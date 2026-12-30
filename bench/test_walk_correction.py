"""Verify exact prefix bytes, one-based controls and retained media paths."""
from hashlib import sha256
import json
from pathlib import Path
import tempfile
import unittest

from walk_correction import generate, SECOND


class WalkCorrection(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.walk = root / "input/walk"
        self.walk.mkdir(parents=True)
        self.output = root / "output"
        self.plan = [{} for _ in range(915)]
        self.plan[210] = {"image": "../assets/left.png", "image_seq": 210, "listen": True}
        self.plan[449] = {"image": "../assets/camera/7.png", "image_seq": 450}
        for i in [210, 449]:
            image = self.walk / self.plan[i]["image"]
            image.parent.mkdir(parents=True, exist_ok=True)
            image.write_bytes(str(i).encode())
        (self.walk / "plan.json").write_text(json.dumps(self.plan))
        with (self.walk / "input.s16le").open("wb") as f:
            f.truncate(915 * SECOND)
            for i in (436, 437, 438, 439, 454, 455):
                f.seek((i-1)*SECOND)
                f.write(i.to_bytes(2, "little"))

    def test_exact_variants(self):
        generate(self.walk, self.output)
        with (self.walk / "input.s16le").open("rb") as f:
            expected = sha256(f.read(454 * SECOND)).digest()
        for name in ("walk-control", "walk-cut", "walk-guide"):
            directory = self.output / name
            data = (directory / "input.s16le").read_bytes()
            self.assertEqual(len(data), 454 * SECOND)
            self.assertEqual(sha256(data).digest(), expected)
            self.assertEqual(data[436*SECOND:436*SECOND+2], (437).to_bytes(2, "little"))
            plan = json.loads((directory / "plan.json").read_text())
            expected_plan = self.plan[:454]
            if name in ("walk-cut", "walk-guide"):
                expected_plan[436:438] = [dict(listen=True, interrupt=True), dict(listen=True)]
            if name == "walk-guide":
                expected_plan[438] = dict(text="Answer the new math question only.")
            self.assertEqual(plan, expected_plan)
            for i in [210, 449]:
                self.assertEqual((directory / plan[i]["image"]).read_bytes(), str(i).encode())
        self.assertEqual(json.loads((self.walk / "plan.json").read_text()), self.plan)
        with self.assertRaises(FileExistsError):
            generate(self.walk, self.output)

    def test_refuses_partial_or_preannotated_input(self):
        self.plan[438]["text"] = "Already present"
        (self.walk / "plan.json").write_text(json.dumps(self.plan))
        with self.assertRaisesRegex(ValueError, "unmodified"):
            generate(self.walk, self.output)
        (self.walk / "input.s16le").write_bytes(b"\0")
        with self.assertRaisesRegex(ValueError, "complete"):
            generate(self.walk, self.output)
        self.assertFalse(self.output.exists())


if __name__ == "__main__":
    unittest.main()
