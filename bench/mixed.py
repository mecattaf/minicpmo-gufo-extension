#!/usr/bin/env python3
"""Build a synthetic 24 kHz microphone stream + optional per-second observations."""
import argparse
import json
from pathlib import Path
import subprocess
from PIL import Image, ImageDraw

from scenes import generate

SECOND = 48000


def say(text):
    speech = subprocess.check_output(["espeak-ng", "--stdout", "-v", "en-us", "-s", "150", text])
    return subprocess.check_output(["ffmpeg", "-v", "error", "-i", "-", "-ar", "24000",
                                    "-ac", "1", "-f", "s16le", "-"], input=speech)


def shapes(root):
    for side in ("left", "right"):
        image = Image.new("RGB", (768, 384), "#fafafa")
        draw = ImageDraw.Draw(image)
        a, b = (192, 576) if side == "left" else (576, 192)
        draw.ellipse((a-104, 88, a+104, 296), fill="#f3a611")
        draw.rectangle((b-104, 88, b+104, 296), fill="#2463dc")
        image.save(root / f"{side}.png")


class Plan:
    def __init__(self, ticks):
        self.pcm = bytearray(ticks * SECOND)
        self.units = [{} for _ in range(ticks)]

    def audio(self, start, data):
        pos = round(start * 24000) * 2
        if pos + len(data) > len(self.pcm) or any(self.pcm[pos:pos+len(data)]):
            raise ValueError("invalid or overlapping audio")
        self.pcm[pos:pos+len(data)] = data

    def event(self, seq, image=None, text=None, target=None, slices=None):
        data = self.units[seq-1]
        if image is not None:
            data["image"] = "../assets/" + image + ".png"
            data["image_seq"] = seq
        if target is not None:
            data["image_seq"] = target
        if text:
            data["text"] = text
        if slices:
            data["slices"] = slices

    def quiet(self, first, last):
        for i in range(first-1, last):
            self.units[i]["listen"] = True

    def write(self, root, name):
        folder = root / name
        folder.mkdir()
        (folder / "input.s16le").write_bytes(self.pcm)
        (folder / "plan.json").write_text(json.dumps(self.units, indent=2) + "\n")


def walkthrough(root):
    """15 minutes plus final release. Fixed timing, synthesized caller, no device."""
    p = Plan(915)
    p.quiet(1, 900)
    script = (
        "I am reviewing a status page for a weather station. The panel has a map on the left.",
        "The first column is a date. The next one is the hourly rainfall in millimeters.",
        "I will change the view to the kitchen sensor. It has no signal at the moment.",
        "The red ball on the desk is a marker for the next measurement.",
        "Now the graph displays a full day. There are two peaks in the afternoon.",
        "The editor contains some settings. I want to keep those values for later.",
        "On this screen the little dot tracks the latest measurement from the sensor.",
        "I am scrolling through the entries. Some lines are missing timestamps.",
    )
    fragments = [say(line) for line in script]
    for second in range(0, 886, 10):
        if 110 <= second < 140 or 430 <= second < 470 or 660 <= second < 690:
            continue
        p.audio(second, fragments[(second // 10) % len(fragments)])
    for i in range(15, 888, 15):
        if i == 210:
            continue
        p.event(i, f"camera/{(i//15)%8}" if i % 60 else "crop")
    p.event(5, text="Remember the first project name is Coral.")
    p.event(210, target=210)
    p.event(211, "left", target=210)  # Deliberately late. Never applied.
    p.event(320, text="The project is now called River.")
    for i in (*range(110, 125), *range(430, 454)):
        p.units[i].pop("listen")
    p.audio(110, say("Please say okay just once."))
    p.audio(430, say("Count from one to twenty slowly."))
    p.audio(436, say("Stop. What is two plus two?"))
    p.event(665, text="Use the new project name, not the first one.")
    p.audio(670, say("The name has changed again. The new project name is Mango."))
    p.event(890, text="The final code word is lobster.")
    p.event(900, "right", "Use the circle.")
    p.audio(900, say("Which side is the circle on? What is the final code word?"))
    p.write(root, "walk")


def fixtures(root, long=False):
    root.mkdir()
    generate(root / "assets")
    shapes(root / "assets")
    policy = "Please answer in English. Be concise. For questions about the side of a shape, just say left or right."
    for name, vision, text in [("speech", True, False), ("words", True, True), ("blind", False, False)]:
        (root / f"{name}.json").write_text(json.dumps(dict(system=policy, vision=vision, text_output=text)))
    question = say("Which side is it on?")
    for side in ("left", "right"):
        for shape in ("circle", "square"):
            p = Plan(10)
            p.audio(3, question)
            p.event(3, side, f"Use the {shape}.")
            p.quiet(1, 3)
            p.write(root, f"{side}-{shape}")
    for case in ("audio", "text", "image", "missing", "late", "corrupt", "future"):
        p = Plan(10)
        p.audio(3, question)
        if case in ("text", "missing", "late", "corrupt", "future"):
            p.event(3, text="Use the circle.")
        if case == "image":
            p.event(3, "left")
        if case == "missing":
            p.event(3, target=3)
        if case == "late":
            p.event(3, target=3)
            p.event(4, "left", target=3)
        if case == "future":
            p.event(3, "right", target=4)
        if case == "corrupt":
            (root/"assets"/"bad.png").write_bytes(b"not an image")
            p.event(3, "bad")
        p.quiet(1, 3)
        p.write(root, case)
    p = Plan(46)
    for i, (side, shape) in enumerate([("left","circle"), ("right","circle"),
                                        ("right","square"), ("left","square")]):
        p.audio(3+11*i, question)
        p.event(3+11*i, side, f"Use the {shape}.")
        p.quiet(1+11*i, 3+11*i)
    p.write(root, "repeat")
    p = Plan(22)
    p.event(3, "left", "Use the circle.")
    p.quiet(1, 3)
    p.audio(3, say("Which side is it on? Describe the picture in detail please."))
    p.audio(10, say("Stop. I meant the blue square. Which side is that on?"))
    p.write(root, "correction")
    read = say("What is the four digit value of build I D in the editor? Say just the digits.")
    for case in ("screen", "crop", "slices"):
        p = Plan(17)
        p.event(3, "screen" if case == "slices" else case, slices=4 if case == "slices" else None)
        p.quiet(1, 3)
        p.audio(3, read)
        p.write(root, case)
    for detail in (2, 4, 6, 9):
        p.event(3, "screen", slices=detail)
        p.write(root, f"slice{detail}")
    both = say("What is the build I D, and what color is the ball?")
    for case in ("still", "switch"):
        p = Plan(24)
        p.quiet(1, 10)
        for i in range(10):
            p.event(i+1, "changed" if i >= 5 and case == "switch" else "screen")
        p.audio(10, read)
        p.write(root, case)
    request = say("Please count slowly from one through twenty.")
    correction = say("Stop. What is the capital of France?")
    for case in ("count-normal", "count-cut", "count-pause"):
        p = Plan(22)
        p.audio(0, request)
        p.audio(8.25, correction)
        if case != "count-normal":
            p.quiet(9, 10)
            if case == "count-cut":
                p.units[8]["interrupt"] = True
        p.write(root, case)
    for case in ("camera", "motion", "combined", "alternating", "watch"):
        p = Plan(19)
        p.quiet(1, 8)
        for i in range(8 if case != "watch" else 19):
            scene = "camera" if case in ("motion", "watch") else case
            p.event(i+1, f"{scene}/{min(i,7)}")
        p.audio(8, {"camera": say("Which side is the red ball on now?"),
                    "motion": say("Which direction did the red ball move across the desk?"),
                    "watch": say("What color is the ball on the desk?")}.get(case, both))
        p.write(root, case)
    for case in ("typed", "hold", "stop"):
        p = Plan(21)
        if case == "typed":
            p.event(4, text="What is two plus two? Give just the number.")
            p.event(12, text="I meant two plus three. Give just the number.")
        else:
            p.audio(0, say("Please count slowly from one through ten."))
            p.quiet(7, 11)
            if case == "stop":
                p.units[6]["interrupt"] = True
            p.audio(8, say("The code word is lobster."))
            p.audio(11, say("What was the code word?"))
        p.write(root, case)


    if long:
        walkthrough(root)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--long", action="store_true", help="include 915 s of sparse annotated audio")
    args = parser.parse_args()
    fixtures(args.output, args.long)
