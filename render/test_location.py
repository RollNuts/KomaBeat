"""A tiny synthetic room. The fixtures contain no third-party footage or fonts."""

import copy
import json
import math
import shutil
import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from common import ff
from location import blocking, cues, load_set, portraits, project, svg
from scout import H, W, decode, describe, inspect_sample, mirrored, sheet


def room():
    return dict(
        format="komabeat/location-1",
        name="Hall & <sample>",
        light="soft",
        bounds=[-10, -10, 10, 8],
        stage=[-1, -1, 1, 1],
        views={
            k: dict(position=[x, y, 2], target=[0, 0, 2], lens=40, image=k + ".jpg", note="Test")
            for k, x, y in [("a", 0, -7), ("b", -3, -6), ("c", 0, 6)]
        },
        anchors=[
            dict(id="clock", at=[0, 4, 3], label='Clock & "sign"'),
            dict(id="post", at=[1, 4, 1], label="Post"),
        ],
    )


def cut(k, view="a", start=0, end=0.25):
    return {"id": k, "view": view, "from": [start, 0], "to": [end, 0]}


class Locations(unittest.TestCase):
    def test_projection(self):
        doc = room()
        a, b = doc["views"]["a"], doc["views"]["b"]
        self.assertEqual(project(a, [0, 0, 2]), (0.5, 0.5))
        self.assertLess(project(a, [0, 0, 3])[1], 0.5)
        self.assertIsNone(project(a, [0, -8, 1]))
        self.assertLess(project(b, [0, 5, 2])[0], 0.4)
        self.assertGreater(project(a, [1, 0, 2])[0], 0.5)
        self.assertAlmostEqual(project(dict(a, shift_y=0.04), [0, 0, 2])[1], 0.54)
        self.assertEqual(cues(a, doc["anchors"])[0]["zone"], "center")

    def test_bounds_axis_reset(self):
        doc = room()
        first = cut("one")
        seq = blocking(doc, [first, cut("two", "b", 0.25, 0), cut("three", "c", 0.5, 0.2)])
        self.assertEqual(seq[1]["issues"], [])
        self.assertEqual(seq[-1]["issues"], ["position_jump", "axis_crossing"])
        reset = blocking(doc, [first, dict(cut("two", "c", 0.4, 0.8), cut="reset")])
        self.assertEqual(reset[1]["issues"], [])
        for other in (
            first,
            cut("x", end=2),
            cut("x", view="else"),
            cut("x", start=math.nan),
            cut("x", start=True),
            cut("<bad>"),
        ):
            with self.assertRaises(ValueError):
                blocking(doc, [first, other])

    def test_files_and_svg(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp) / "set"
            root.mkdir()
            spec = root / "place.json"
            doc = room()
            for v in doc["views"].values():
                (root / v["image"]).write_bytes(b"test")
            spec.write_text(json.dumps(doc))
            expected = load_set(spec)
            chart = svg(expected, blocking(expected, [cut("one")]))
            self.assertIn("&lt;sample&gt;", chart)
            self.assertNotIn("<sample>", chart)
            ET.fromstring(chart)
            (root.parent / "file.jpg").write_bytes(b"test")
            for mutated in [
                "../file.jpg",
                str((root / "a.jpg").resolve()),
                "https://invalid/",
                "no.png",
            ]:
                mod = copy.deepcopy(doc)
                mod["views"]["a"]["image"] = mutated
                spec.write_text(json.dumps(mod))
                with self.assertRaises(ValueError):
                    load_set(spec)
            for key, value in [
                ("stage", [-1, -1, 20, 20]),
                ("bounds", [-1, -1, 1, 1]),
                ("light", "\x00"),
                ("anchors", doc["anchors"] * 2),
            ]:
                spec.write_text(json.dumps(dict(doc, **{key: value})))
                with self.assertRaises(ValueError):
                    load_set(spec)

    def test_angle_and_mirror(self):
        a = bytes(int((x * 5 + y * 3) % 255) for y in range(H) for x in range(W))
        b = bytes(int((y * 10 + (x // 12) * 49) % 255) for y in range(H) for x in range(W))
        samples = {
            k: describe(d)
            for k, d in [("L", a), ("L-mirror", mirrored(a)), ("R", b), ("R-mirror", mirrored(b))]
        }

        def inspect_frame(image):
            return inspect_sample(describe(image), samples, "L", 0.28, 0.05)

        covered = bytes(
            131 if W * 0.34 < i % W < W * 0.68 and H * 0.1 < i // W < H * 0.82 else px
            for i, px in enumerate(a)
        )
        self.assertEqual(inspect_frame(covered)["issues"], [])
        self.assertIn("different_angle_or_flip", inspect_frame(mirrored(a))["issues"])
        self.assertIn("different_angle", inspect_frame(b)["issues"])
        symmetric = describe(bytes([119] * (H * W)))
        report = inspect_sample(symmetric, {"L": symmetric, "L-mirror": symmetric}, "L", 0.28, 0.05)
        self.assertIn("orientation_unclear", report["issues"])

    @unittest.skipUnless(shutil.which("ffmpeg"), "ffmpeg")
    def test_pair_sheet(self):
        with tempfile.TemporaryDirectory() as temp:
            d = Path(temp)
            ff("-f", "lavfi", "-i", "testsrc2=size=160x224:r=24:d=1", "-frames:v", "1", d / "r.png")
            ff("-f", "lavfi", "-i", "testsrc2=size=160x224:r=24:d=1", "-c:v", "libx264", d / "v.mp4")
            cfg = room()
            cfg["views"] = {"front": dict(cfg["views"]["a"], image="r.png")}
            portraits(cfg, d, d / "clean")
            portrait = d / "clean/front.jpg"
            import subprocess

            resolution = subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "stream=width,height",
                    "-of",
                    "csv=p=0",
                    portrait,
                ],
                text=True,
            ).strip()
            self.assertEqual(resolution, "720,1280")
            compare = decode(d / "r.png")[0]
            images = decode(d / "v.mp4", [0, 12, 23])
            self.assertEqual(len(images), 3)
            self.assertNotEqual(images[0], images[-1])
            sheet(d / "p.jpg", compare, images)
            self.assertGreater((d / "p.jpg").stat().st_size, 500)
            self.assertFalse((d / "p.pgm").exists())
