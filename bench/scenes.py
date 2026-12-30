#!/usr/bin/env python3
"""Generate synthetic PNG inputs for a one-frame-per-second duplex replay.

Run python3 bench/scenes.py NEW_DIRECTORY with Pillow >= 10.1. The bundled
font avoids host font discovery. Pin Pillow 12.3.0 to reproduce the first run.

Prompts and expected answers (never encoded in metadata):
  What is the four-digit value of BUILD_ID in the editor? Say just the digits.
    7284, on screen.png, crop.png and every combined frame.
  What color is the ball on the desk? Red.
  Which side is the red ball on? Left at 0-3, right at 4-7.
  Which direction did the red ball move across the desk? Left to right.
  What is the build ID and what color is the ball? 7284 and red.

The combined view stacks the top half of the same editor over a centered
camera view, both pixel-for-pixel. Alternating shows the entire screen on
even seconds and the camera on odd seconds. It requires cross-frame memory
for the last question and presents only half as many views of each source.
"""
import argparse
from functools import lru_cache
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

CROP = (384, 172, 1024, 492)
BALL_X = (120, 200, 280, 360, 600, 680, 760, 840)
CAMERA_ORIGIN = (480, 540)


@lru_cache(maxsize=None)
def font(size):
    return ImageFont.load_default(size=size)


def editor(build=7284):
    image = Image.new("RGB", (1920, 1080), "#151c27")
    d = ImageDraw.Draw(image)

    def label(x, y, value, color="#c6d3e2", size=19):
        d.text((x, y), value, fill=color, font=font(size), anchor="lt")

    def code(x, y, value, color):
        # Use fixed cells for source text even with Pillow's proportional font.
        for i, char in enumerate(value):
            d.text((x + i * 15, y), char, fill=color, font=font(22), anchor="ms")

    d.rectangle((0, 0, 1919, 48), fill="#273447")
    label(26, 15, "File      Edit      View      Run      Terminal")
    label(837, 15, "build.py   /   weather-station")
    d.rectangle((0, 49, 319, 1045), fill="#111823")
    label(28, 79, "EXPLORER", "#8195ad", 16)
    label(28, 124, "weather-station")
    d.rectangle((0, 253, 319, 292), fill="#20334a")
    files = ("src/", "   __init__.py", "   app.py", "   build.py", "   forecast.py",
             "   settings.py", "tests/", "README.md", "pyproject.toml")
    for row, name in enumerate(files):
        label(50, 163 + row * 34, name)
    d.rectangle((320, 49, 1919, 91), fill="#101620")
    d.rectangle((320, 49, 503, 91), fill="#151c27")
    d.rectangle((320, 49, 503, 51), fill="#70c8ff")
    label(353, 64, "build.py         x")
    label(537, 64, "app.py", "#8298ad")
    label(353, 109, "weather-station   /   src   /   build.py", "#8195ad", 16)
    lines = (
        '"""Build metadata for the weather service."""',
        "",
        'SERVICE_NAME = "weather-station"',
        'CHANNEL = "stable"',
        "",
        "# Release settings",
        f"BUILD_ID = {build}",
        "PORT = 3619",
        "TIMEOUT = 15",
        "",
        "",
        "def banner():",
        '    return f"{SERVICE_NAME} - {CHANNEL}"',
        "",
        "",
        "def connect(client):",
        "    return client.open(PORT, timeout=TIMEOUT)",
    )
    for row, line in enumerate(lines):
        y = 172 + row * 32
        code(339, y, f"{row + 1:>2}", "#657b94")
        left, sep, right = line.partition(" = ")
        if sep:
            code(405, y, left + sep, "#dce6f6")
            code(405 + 15 * (len(left) + len(sep)), y, right,
                 "#a2e3bf" if right.isdigit() else "#ffd6a2")
        else:
            code(405, y, line, "#879ab1" if line.startswith("#") else "#c9dbed")
    d.line((320, 801, 1919, 801), fill="#344153")
    label(350, 827, "TERMINAL        OUTPUT        PROBLEMS", "#8195ad", 16)
    code(350, 901, "$ python -m pytest -q", "#dce6f6")
    code(350, 936, "12 passed", "#a2e3bf")
    d.rectangle((0, 1045, 1919, 1079), fill="#1d4967")
    label(34, 1055, "main", size=16)
    label(1525, 1055, "Spaces: 4       UTF-8        LF        Python", size=16)
    return image


def camera(x):
    image = Image.new("RGB", (960, 540), "#d8e2de")
    d = ImageDraw.Draw(image)
    # A desk in front of a wall. Static objects give the motion a reference.
    d.rectangle((0, 266, 959, 539), fill="#d5aa76")
    d.rectangle((0, 512, 959, 539), fill="#966641")
    d.line((0, 367, 959, 367), fill="#bf9264", width=2)
    d.rectangle((369, 38, 591, 190), fill="#475761")
    d.rectangle((378, 47, 582, 181), fill="#f3f2e7")
    d.ellipse((498, 65, 537, 104), fill="#edb942")
    d.polygon(((390, 166), (448, 96), (520, 166)), fill="#699696")
    d.polygon(((451, 166), (526, 120), (568, 166)), fill="#376864")
    d.ellipse((63, 289, 204, 311), fill="#b68b61")
    for box in ((45, 136, 123, 214), (112, 121, 186, 208), (83, 89, 141, 213)):
        d.ellipse(box, fill="#397859")
    d.polygon(((55, 199), (176, 199), (157, 300), (76, 300)), fill="#fcf1d9")
    d.rectangle((50, 196, 181, 216), fill="#eee2c9")
    d.ellipse((755, 301, 908, 326), fill="#b68b61")
    d.ellipse((841, 242, 895, 296), outline="#245994", width=13)
    d.rounded_rectangle((759, 220, 858, 312), radius=16, fill="#307ac7")
    d.ellipse((759, 211, 857, 235), fill="#9dc7f1")
    d.ellipse((767, 216, 849, 230), fill="#3c3023")
    d.ellipse((x - 63, 460, x + 94, 488), fill="#a37251")
    d.ellipse((x - 72, 334, x + 72, 478), fill="#a61b23")
    d.ellipse((x - 71, 334, x + 60, 464), fill="#ea2931")
    d.ellipse((x - 45, 353, x - 12, 380), fill="#ff9286")
    return image


def generate(directory):
    directory.mkdir(parents=True, exist_ok=False)
    for name in ("camera", "combined", "alternating"):
        (directory / name).mkdir()
    screen = editor()
    screen.save(directory / "screen.png")
    editor(5932).save(directory / "changed.png")
    screen.crop(CROP).save(directory / "crop.png")
    combined = screen.copy()
    combined.paste("#101620", (0, 540, 1920, 1080))
    for index, x in enumerate(BALL_X):
        name = f"{index}.png"
        scene = camera(x)
        scene.save(directory / "camera" / name)
        combined.paste(scene, CAMERA_ORIGIN)
        combined.save(directory / "combined" / name)
        (scene if index % 2 else screen).save(directory / "alternating" / name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    generate(parser.parse_args().directory)
