"""Headless regression tests. Synthetic local fixtures only."""

import array
import base64
import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
import wave
from fractions import Fraction
from pathlib import Path
from unittest.mock import patch

from beats import analyze, boundaries, find_pulse, guides
from cache import ShotCache
from common import ff, input_ok, media, number, probe
from edit import audio, inspect
from focus import assess, foreground, ranges
from plan import validate
from rate import ceildiv, spans
from review import beatgrid, write_review
from sync import align
from video import segment, window

ROOT = Path(__file__).resolve().parent


class Logic(unittest.TestCase):
    def test_offset_even_with_matching_durations(self):
        tracks = dict(
            video=dict(nb_read_frames="48", duration="2", start_time="0.0"),
            audio=dict(duration="2.000", start_time="0.25"),
        )
        with patch("edit.probe", return_value=tracks):
            with self.assertRaisesRegex(ValueError, "開始"):
                inspect(None, 48, 720, 1280)

    def test_beats(self):
        self.assertEqual(boundaries(120, 8, 4), list(range(0, 1537, 192)))
        self.assertEqual(boundaries(96, 7, 4)[-1], 1680)
        self.assertEqual(boundaries(160, 11, 4)[-1], 1584)
        self.assertEqual(beatgrid(120, 1, 30), [1, 13, 25])
        self.assertEqual(
            boundaries(117.2, 18, 4)[-1], round(Fraction(24 * 60 * 4 * 4 * 18, 1) / Fraction("117.2"))
        )
        for args in ((180, 1, 1), (35, 3, 5), (120, 25, 4), (120, False, 4)):
            with self.assertRaises(ValueError):
                boundaries(*args)
        self.assertEqual(find_pulse([0] * 1000), [])
        self.assertAlmostEqual(find_pulse([1.0, *([0.0] * 99)] * 65)[0]["bpm"], 120, places=1)

    def test_intervals(self):
        self.assertEqual(window({"at": 9, "_n": 10}, 12, 5), (-3, 0, 5))
        self.assertEqual(window({"at": 9, "_n": 10}, 0, 14), (9, 9, 14))
        self.assertEqual(spans(240, [12, 48]), [(0, 12), (12, 48), (48, 240)])
        for cuts in [[10, 8], [0], [24], [23, 23], [True]]:
            with self.assertRaises(ValueError):
                spans(24, cuts)
        for src in (24, 30, 48, 60, 120, 240):
            for dst in (24, 30, 48, 60, 120, 240):
                self.assertEqual(
                    sum(
                        ceildiv(e * dst, src) - ceildiv(b * dst, src)
                        for b, e in spans(src * 10, [1, 5, 13, 27])
                    ),
                    10 * dst,
                )

    def test_safe_numbers(self):
        for x in (True, False, float("nan"), float("inf"), None, "1", []):
            with self.assertRaises(ValueError):
                number(x, 0, 1)

    def test_no_external_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp) / "project"
            base.mkdir()
            other = base.parent / "other.mp4"
            other.touch()
            for f in (str(other), "../other.mp4", "https://example.org/music.mp4", ""):
                with self.assertRaises(ValueError):
                    input_ok(base, f, "video", {})
            if os.name != "nt":
                (base / "clip.mp4").symlink_to(other)
                with self.assertRaises(ValueError):
                    input_ok(base, "clip.mp4", "video", {})

    def test_plain_stage(self):
        w, h = 64, 64

        def figure(row):
            return b"".join(
                b"\xff\xff\xff" if x < 25 or x >= 39 or row < 7 or row > 56 else b"\x23\x42\x63"
                for x in range(w)
            )

        item = foreground(b"".join(figure(row) for row in range(h)), w, h)
        self.assertTrue(0.37 < item["box"][0] < 0.4)
        self.assertIsNotNone(assess([item] * 16, 1, 0.05)["view"])
        self.assertIsNone(foreground(bytes(w * h * 3), w, h))
        self.assertIsNone(assess([item, None], 1, 0.05)["view"])
        self.assertIsNone(assess([dict(box=[0, 0.22, 0.70, 0.83])], 1, 0.05)["view"])
        self.assertEqual(ranges([0, 2, 3, 4, 9]), [[0, 0], [2, 4], [9, 9]])

    def test_escaping(self):
        value = "</script><img src=x onerror=alert(1)>"
        with tempfile.TemporaryDirectory() as tmp, patch("review.waveform", return_value=[0] * 48):
            root = Path(tmp)
            write_review(root, dict(frames=12), dict(name=value), None)
            text = (root / "review.html").read_text()
            self.assertNotIn(value, text)
            self.assertIn("\\u003c/script\\u003e", text)


def rawvideo(source, vf):
    return subprocess.check_output(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            *media(source),
            "-an",
            "-vf",
            vf,
            "-pix_fmt",
            "gray",
            "-f",
            "rawvideo",
            "-",
        ]
    )


@unittest.skipUnless(shutil.which("ffmpeg") and shutil.which("ffprobe"), "FFmpeg required")
class Media(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.home = tempfile.TemporaryDirectory()
        cls.p = Path(cls.home.name).resolve()
        for clip, source in [
            ("moving", "testsrc2=size=108x192:r=24:d=2"),
            ("gray", "color=c=gray:s=108x192:r=24:d=1"),
            ("white", "color=c=white:s=108x192:r=24:d=1"),
            ("black", "color=c=black:s=108x192:r=24:d=1"),
            ("stripe", "color=white:s=108x192:r=24:d=1,drawbox=x=31:y=0:w=42:h=192:color=black:t=fill"),
        ]:
            ff(
                "-f",
                "lavfi",
                "-i",
                source,
                "-an",
                "-threads",
                "1",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                cls.p / (clip + ".mp4"),
            )
        ff(
            "-f",
            "lavfi",
            "-i",
            "color=c=white@0.95:s=64x64:r=24:d=0.25,format=rgba",
            "-an",
            "-threads",
            "1",
            "-c:v",
            "qtrle",
            cls.p / "glow.mov",
        )
        ff(
            "-f",
            "lavfi",
            "-i",
            "anoisesrc=r=48000:d=9:c=pink:a=0.57:s=212",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            cls.p / "noise.wav",
        )
        ff(
            *media(cls.p / "moving.mp4"),
            *media(cls.p / "noise.wav"),
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-t",
            "1",
            "-c:v",
            "libx264",
            "-threads",
            "1",
            "-c:a",
            "aac",
            "-b:a",
            "124k",
            cls.p / "test.mp4",
        )
        cls.base = dict(
            format="komabeat/1",
            fps=24,
            bpm=120,
            clips=[dict(file="moving.mp4", frames=24)],
            audio=[dict(file="noise.wav", role="music")],
        )
        (cls.p / "test.json").write_text(json.dumps(cls.base))

    @classmethod
    def tearDownClass(cls):
        cls.home.cleanup()

    def run_tool(self, tool, *args, expected=(0,)):
        c = subprocess.run(
            [sys.executable, ROOT / tool, *map(str, args)],
            cwd=self.p,
            capture_output=True,
            text=True,
            timeout=150,
        )
        self.assertIn(c.returncode, expected, c.stdout + c.stderr)
        return c

    def test_bad_data(self):
        invalids = [
            dict(fps=60),
            dict(fps=True),
            dict(unknown="noop"),
            dict(clips=[]),
            dict(grade=dict(saturation=4)),
            dict(beat_zero=25),
            dict(plates=[dict(file="moving.mp4", mode="screen", key=dict(rgb="XX:abc"))]),
            dict(audio=[dict(file="noise.wav", gain_db="0dB,asplit")]),
            dict(clips=[dict(file="gray.mp4", frames=24, retime=[[0, 0], [23, 25]])]),
            dict(clips=[dict(file="gray.mp4", frames=24, view=[[0, 0, 0, 1]])]),
            dict(fx=[dict(file="moving.mp4", at=0, x=3, y=1, size=120)]),
        ]
        for bad in invalids:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                validate(dict(copy.deepcopy(self.base), **bad), self.p)

    def test_beats_guides_are_sample_accurate(self):
        out = self.p / "split"
        total = guides(self.p / "noise.wav", out, 120, 2, 2, 0)
        self.assertEqual(total, 192)

        def read(path):
            with wave.open(str(path), "rb") as f:
                return f.readframes(f.getnframes())

        self.assertEqual(
            read(out / "score.wav"), b"".join(read(f) for f in sorted((out / "guides").glob("*.wav")))
        )
        report = analyze(out / "score.wav", 120, 0)
        self.assertEqual(len(report["beats"]), 16)
        self.assertRaises(ValueError, guides, self.p / "noise.wav", self.p / "too-short", 120, 3, 2, 0)

    def test_sync(self):
        events = dict(
            events=[
                dict(
                    shot=1, source=13, beat=2, sound=dict(file="noise.wav", gain_db=-18), note="landing"
                )
            ]
        )
        tuned, report = align(self.base, events, self.p)
        self.assertEqual(tuned["clips"][0]["retime"], [[0, 0], [12, 13], [24, 24]])
        self.assertEqual(tuned["audio"][1]["at"], 12)
        self.assertEqual(report[0]["shift_frames"], -1)
        self.assertNotIn("retime", self.base["clips"][0])
        with self.assertRaises(ValueError):
            align(tuned, events, self.p)
        for change in [dict(source=6), dict(frame=12), dict(offset=15), dict(beat=3), dict(shot=2)]:
            with self.assertRaises(ValueError):
                align(self.base, dict(events=[dict(events["events"][0], **change)]), self.p)

    def test_audio_alignment(self):
        # One isolated synthetic impulse. The sound must hit exactly on frame 12.
        with wave.open(str(self.p / "impulse.wav"), "wb") as f:
            f.setparams((2, 2, 48000, 0, "NONE", "not compressed"))
            f.writeframes(bytes(480 * 4) + b"\x00\x16\x00\x16" + bytes(7200 * 4))
        plan = dict(
            copy.deepcopy(self.base), audio=[dict(file="impulse.wav", at=12, lead_ms=10, pan=-1)]
        )
        validate(plan, self.p)
        audio(plan, 24, self.p / "tap.wav")
        pcm = subprocess.check_output(
            ["ffmpeg", "-loglevel", "error", *media(self.p / "tap.wav"), "-f", "s16le", "-"]
        )
        a = array.array("h", pcm)
        if sys.byteorder != "little":
            a.byteswap()
        self.assertEqual(len(a), 96000)
        self.assertEqual(max(map(abs, a[1::2])), 0)
        self.assertLessEqual(abs(max(range(48000), key=lambda i: abs(a[2 * i])) - 24000), 1)

    def test_transparent_timing(self):
        d = dict(
            copy.deepcopy(self.base),
            clips=[dict(file="gray.mp4", frames=24)],
            fx=[dict(file="glow.mov", at=8, size=256, x=360, y=640)],
        )
        validate(d, self.p)
        out = self.p / "overlay.mp4"
        self.assertEqual(segment(d["clips"][0], 24, d, out, 108, 192), 1)
        center = rawvideo(out, "crop=12:12,scale=1:1:flags=area")
        self.assertEqual([i for i, v in enumerate(center) if v > 200], list(range(8, 14)))

    def test_plate_window(self):
        for mode in ("screen", "multiply", "replace"):
            d = dict(
                copy.deepcopy(self.base),
                clips=[dict(file="gray.mp4", frames=24)],
                plates=[
                    dict(
                        file=("black" if mode == "multiply" else "white") + ".mp4",
                        mode=mode,
                        at=9,
                        frames=4,
                    )
                ],
            )
            validate(d, self.p)
            out = self.p / (mode + ".mp4")
            segment(d["clips"][0], 24, d, out, 108, 192)
            values = rawvideo(out, "scale=1:1:flags=area")
            self.assertEqual(
                [i for i, x in enumerate(values) if abs(x - 128) > 85],
                [9, 10, 11, 12],
                (mode, list(values)),
            )

    def test_keep_subject(self):
        d = dict(
            copy.deepcopy(self.base),
            clips=[dict(file="stripe.mp4", frames=12)],
            plates=[dict(file="gray.mp4", mode="replace", key=dict(rgb="FFFFFF", chroma=0.04, blur=0))],
        )
        validate(d, self.p)
        out = self.p / "matte.mp4"
        segment(d["clips"][0], 12, d, out, 108, 192)
        row = rawvideo(out, "scale=9:1:flags=area")[:9]
        self.assertGreater(row[0], 100)
        self.assertLess(row[0], 155)
        self.assertLess(row[4], 10)

    def test_shot_cache(self):
        d = copy.deepcopy(self.base)
        validate(d, self.p)
        c = ShotCache(self.p / "cache")

        def render(tag):
            return c.render(d["clips"][0], 24, d, self.p / (tag + ".mp4"), 108, 192)

        self.assertEqual(render("first"), (0, False))
        d["audio"][0]["gain_db"] = -4
        self.assertEqual(render("second"), (0, True))
        stored = next(c.folder.glob("*.mp4"))
        stored.write_bytes(b"truncated")
        self.assertEqual(render("repair"), (0, False))
        self.assertEqual(render("repaired"), (0, True))
        d["grade"] = dict(contrast=1.06)
        self.assertEqual(render("changed"), (0, False))

    def test_rate_conversion(self):
        for rate in [30, 48, 60, 120, 240]:
            folder = self.p / f"converted{rate}"
            self.run_tool("rate.py", "test.mp4", "--cuts", "11", "--fps", rate, "--out", folder)
            result = json.loads((folder / "report.json").read_text())
            self.assertEqual(result["cuts"][1]["start"], ceildiv(11 * rate, 24))
            self.assertTrue(result["interpolated"])
            self.assertEqual(result["frames"], rate)
            self.assertEqual(result["stage"], "draft")
        self.run_tool("rate.py", "converted240", "--fps", "60", "--engine", "native", "--out", "quarter")
        info = json.loads((self.p / "quarter/report.json").read_text())
        self.assertTrue(info["interpolated"])
        self.assertEqual(info["original_fps"], 24)
        self.assertEqual(info["frames"], 60)
        self.run_tool("rate.py", "test.mp4", "--fps", "60", "--out", "no-cuts", expected=(1,))
        self.run_tool(
            "rate.py",
            "converted240",
            "--fps",
            "48",
            "--engine",
            "native",
            "--out",
            "quarter",
            expected=(1,),
        )

    def test_draft_warning_review(self):
        self.run_tool("doctor.py", "--out", "health")
        self.assertEqual(json.loads((self.p / "health/doctor.json").read_text())["status"], "ok")
        d = dict(
            copy.deepcopy(self.base),
            clips=[
                dict(file="moving.mp4", frames=13, retime=[[0, 0], [7, 6], [13, 13]]),
                dict(file="moving.mp4", frames=11, camera=[[0, 1, 0.5, 0.5], [9, 1.1, 0.4, 0.3]]),
            ],
            plates=[dict(file="black.mp4", mode="screen", at=5, frames=12, fade_in=4, fade_out=5)],
        )
        (self.p / "mixed.json").write_text(json.dumps(d))
        self.run_tool("edit.py", "mixed.json", "--out", "trial", "--draft", "--monitor", "--portable")
        html = (self.p / "trial/review.html").read_text(encoding="utf-8")
        data = json.loads(html.split('id="kbdata"', 1)[1].split(">", 1)[1].split("</script>", 1)[0])
        self.assertEqual(base64.b64decode(data["movie"]), (self.p / "trial/draft.mp4").read_bytes())
        self.assertEqual(base64.b64decode(data["proxies"][0][1])[:4], b"RIFF")
        self.assertNotIn("movie", data["plan"])
        self.assertNotIn("proxies", data["plan"])
        self.assertEqual(int(probe(self.p / "trial/draft.mp4")["video"]["nb_frames"]), 24)
        self.run_tool("look.py", "trial/draft.mp4", "--at", "0", "11", "--grid", "--out", "frames")
        self.assertTrue((self.p / "frames/f0011.jpg").is_file())
        self.run_tool("edit.py", "mixed.json", "--out", "trial", "--draft", expected=(1,))
        ff(
            *media(self.p / "black.mp4"),
            "-f",
            "lavfi",
            "-i",
            "anullsrc=r=48000:cl=stereo:d=1",
            "-map",
            "0:v",
            "-map",
            "1:a",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            self.p / "silence.mp4",
        )
        flags = inspect(self.p / "silence.mp4", 24, 108, 192)
        self.assertEqual(flags["technical_status"], "review")
        self.assertTrue(any("black_start" in text for text in flags["warning"]))


if __name__ == "__main__":
    unittest.main()
