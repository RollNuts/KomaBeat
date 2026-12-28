"""Generate a self-contained controller next to the rendered movie. No server."""

import array
import json
import subprocess
import sys
from pathlib import Path

from common import FPS


def waveform(path, frames):
    # 12,000 Hz mono, 125 samples per column. This is a display, not a loudness meter.
    raw = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-i",
            path,
            "-vn",
            "-ac",
            "1",
            "-ar",
            "12000",
            "-f",
            "s16le",
            "-",
        ],
        check=True,
        capture_output=True,
        stdin=subprocess.DEVNULL,
        timeout=90,
    ).stdout
    samples = array.array("h", raw)
    if sys.byteorder != "little":
        samples.byteswap()
    size = 12000 // FPS // 4
    return [
        max(map(abs, samples[i : i + size]), default=0) // 128 for i in range(0, frames * size, size)
    ]


def beatgrid(bpm, offset, n):
    if not bpm:
        return []
    from fractions import Fraction

    period = Fraction(60 * FPS) / Fraction(str(bpm))
    beats = []
    # Accumulate fractions, not rounded frame lengths.
    for i in range(1000):
        f = round(i * period) + offset
        if f >= n:
            break
        beats.append(f)
    return beats


def write_review(dest, report, source, audio):
    model = dict(
        plan=source,
        report=report,
        wave=waveform(audio, report["frames"]),
        beats=beatgrid(source.get("bpm"), source.get("beat_zero", 0), report["frames"]),
    )
    payload = json.dumps(model, ensure_ascii=True, separators=(",", ":"), allow_nan=False)
    payload = payload.replace("<", r"\u003c").replace(">", r"\u003e").replace("&", r"\u0026")
    html = Path(__file__).with_name("review.html").read_text(encoding="utf-8")
    if html.count("<!--KB_DATA-->") != 1:
        raise ValueError("検品画面のテンプレートが違います。")
    (dest / "review.html").write_text(html.replace("<!--KB_DATA-->", payload), encoding="utf-8")
