from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image, ImageChops

from scenes import BALL_X, CAMERA_ORIGIN, CROP, generate


class TestScenes(unittest.TestCase):
    def test_pixel_correspondence(self):
        with TemporaryDirectory() as temp:
            root = Path(temp) / "scenes"
            generate(root)
            with self.assertRaises(FileExistsError):
                generate(root)

            def read(name):
                with Image.open(root / name) as image:
                    self.assertEqual(image.mode, "RGB")
                    self.assertEqual(image.format, "PNG")
                    self.assertFalse(image.text)
                    return image.copy()

            def same(first, second):
                self.assertEqual(first.size, second.size)
                self.assertIsNone(ImageChops.difference(first, second).getbbox())

            screen = read("screen.png")
            crop = read("crop.png")
            self.assertEqual(screen.size, (1920, 1080))
            self.assertEqual(crop.size, (640, 320))
            same(crop, screen.crop(CROP))
            self.assertEqual(len(BALL_X), 8)
            for i, x in enumerate(BALL_X):
                camera = read(f"camera/{i}.png")
                self.assertEqual(camera.size, (960, 540))
                self.assertEqual(camera.getpixel((x, 406)), (234, 41, 49))
                self.assertEqual(x < 480, i < 4)
                if i:
                    self.assertGreater(x, BALL_X[i - 1])
                combined = read(f"combined/{i}.png")
                self.assertEqual(combined.size, screen.size)
                left, top = CAMERA_ORIGIN
                same(combined.crop(CROP), crop)
                same(combined.crop((left, top, left + 960, top + 540)), camera)
                same(read(f"alternating/{i}.png"), camera if i % 2 else screen)


if __name__ == "__main__":
    unittest.main()
