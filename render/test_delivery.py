"""Local-only packaging, segmentation and audio monitor regression cases."""

import base64
import copy
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from common import ff
from delivery import CHECKS, check_media, review, template
from review import monitor_files
from stage import pose, read_path


class ReviewGate(unittest.TestCase):
    def setUp(self):
        self.packet = template()
        self.packet["checks"] = dict.fromkeys(CHECKS, True)
        self.packet["media_sha256"] = "test"
        for row in self.packet["posts"]:
            row.update(account="demo", caption="demo", approval_id="fixture", ai_label="required")

    def test_empty_form_never_passes(self):
        with self.assertRaises(ValueError):
            review(template(), "", 1600, 24)
        self.assertEqual(len(review(self.packet, "test", 1600, 24)), 3)
        with self.assertRaises(ValueError):
            review(self.packet, "other", 1600, 24)
        for name in CHECKS:
            for v in [False, None, "true", 1]:
                bad = copy.deepcopy(self.packet)
                bad["checks"][name] = v
                with self.assertRaises(ValueError):
                    review(bad, "test", 1600, 24)

    def test_key_fields(self):
        for field, val in [
            ("caption", " "),
            ("account", ""),
            ("approval_id", None),
            ("ai_label", "unverified"),
            ("mode", "sponsored"),
            ("paid_partnership", True),
        ]:
            d = copy.deepcopy(self.packet)
            d["posts"][1][field] = val
            with self.assertRaises(ValueError):
                review(d, "test", 1600, 24)
        self.packet["posts"][2]["caption"] = "a" * 501
        with self.assertRaises(ValueError):
            review(self.packet, "test", 1600, 24)

    def test_duration_and_paid(self):
        self.packet["posts"][1].update(mode="long_original")
        self.assertEqual(len(review(self.packet, "test", 1441, 24)), 3)
        with self.assertRaises(ValueError):
            review(self.packet, "test", 1440, 24)
        self.packet["posts"][1]["paid_partnership"] = True
        with self.assertRaises(ValueError):
            review(self.packet, "test", 1550, 24)
        self.packet["posts"][1]["mode"] = "sponsored"
        self.assertEqual(len(review(self.packet, "test", 520, 24)), 3)

    def test_rate_limits(self):
        data = dict(
            technical_status="pass", warning=[], file="final.mp4", fps=60, stage="master", frames=240
        )
        for field, value in [
            ("fps", 120),
            ("fps", 240),
            ("stage", "draft"),
            ("frames", 179),
            ("technical_status", "review"),
            ("warning", ["check"]),
        ]:
            with patch("delivery.probe", side_effect=AssertionError("invalid input")):
                with self.assertRaises(ValueError):
                    check_media(None, dict(data, **{field: value}))

    def test_background_camera(self):
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "movement.json"
            p.write_text("[[2,1,0.1,0.3],[12,2,0.5,0.7]]")
            positions = read_path(p, 15)
            self.assertEqual(pose(positions, 0), [1, 0.1, 0.3])
            self.assertAlmostEqual(pose(positions, 7)[0], 1.5)
            self.assertEqual(pose(positions, 13), [2, 0.5, 0.7])
            with self.assertRaises(ValueError):
                read_path(p, 12)
            p.write_text("[[5,1,0,1],[2,1,1,1]]")
            with self.assertRaises(ValueError):
                read_path(p, 15)

    @unittest.skipUnless(
        importlib.util.find_spec("cv2") and importlib.util.find_spec("numpy"), "optional stage"
    )
    def test_studio_matte(self):
        import numpy as np
        from stage import libraries, matte, over

        libraries()
        a = np.full((288, 320, 3), 215, dtype=np.uint8)
        a[85:230, 110:173, :] = [41, 34, 29]
        a[143:149, 129:145, :] = 214
        a[235:274, 60:215, :] = 191
        b = np.full_like(a, 112)
        alpha, shadow, estimate = matte(a)
        mixed = over(a, b, alpha, shadow, estimate, wrap=0)
        self.assertEqual(mixed[11, 35, 0], 112)
        self.assertEqual(mixed[100, 120, 0], 41)
        self.assertGreater(mixed[145, 136, 0], 200)
        self.assertLess(mixed[252, 150, 0], 110)
        a[:, :42] = 10
        with self.assertRaises(ValueError):
            matte(a)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs FFmpeg")
    def test_private_monitor_deduplicates(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            f = d / "example.wav"
            ff("-f", "lavfi", "-i", "anullsrc=cl=stereo:r=48000:d=2", "-c:a", "pcm_s16le", f)
            source = dict(file=f.name, _p=f, _length=1)
            plan = dict(audio=[source, dict(source, _length=2)])
            samples = monitor_files(plan, d, 48)
            self.assertEqual(len(samples), 1)
            pcm = base64.b64decode(samples[0][1])
            self.assertEqual(pcm[:4], b"RIFF")
            self.assertTrue(192000 < len(pcm) < 192102)
            self.assertFalse((d / "audition-000.wav").exists())
            with self.assertRaises(ValueError):
                monitor_files(plan, d, 48, cap=1500)

    @unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "needs FFmpeg")
    def test_package(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            assets = d / "movie"
            assets.mkdir()
            ff(
                "-f",
                "lavfi",
                "-i",
                "testsrc2=s=720x1280:r=24:d=3",
                "-f",
                "lavfi",
                "-i",
                "anoisesrc=c=pink:a=.55:d=3:r=48000:s=99",
                "-threads",
                "2",
                "-c:v",
                "libx264",
                "-preset",
                "ultrafast",
                "-pix_fmt",
                "yuv420p",
                "-ac",
                "2",
                "-c:a",
                "aac",
                "-b:a",
                "124k",
                assets / "final.mp4",
            )
            tech = dict(
                technical_status="pass", warning=[], stage="master", file="final.mp4", frames=72, fps=24
            )
            (assets / "report.json").write_text(json.dumps(tech))
            script = Path(__file__).with_name("delivery.py").resolve()

            def cmd(*args, code=0):
                proc = subprocess.run(
                    [sys.executable, script, "movie", *args],
                    cwd=d,
                    timeout=180,
                    capture_output=True,
                    text=True,
                )
                self.assertEqual(proc.returncode, code, proc.stdout + proc.stderr)

            cmd("--form", "form.json")
            form = json.loads((d / "form.json").read_text())
            cmd("--approval", "form.json", "--out", "deny", code=1)
            self.assertFalse((d / "deny").exists())
            self.packet["media_sha256"] = form["media_sha256"]
            (d / "ok.json").write_text(json.dumps(self.packet))
            cmd("--approval", "ok.json", "--cover", "35", "--out", "package")
            result = d / "package"
            self.assertTrue((result / "threads.txt").exists())
            self.assertTrue(json.loads((result / "handoff.json").read_text())["prepared_only"])
            img = subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-select_streams",
                    "v:0",
                    "-show_entries",
                    "stream=width,height",
                    "-of",
                    "csv=p=0",
                    result / "cover-4x5.jpg",
                ],
                text=True,
            )
            self.assertEqual(img.strip(), "1080,1350")
            cmd("--approval", "ok.json", "--out", "package", code=1)


if __name__ == "__main__":
    unittest.main()
