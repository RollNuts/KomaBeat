"""Generate a self-contained controller next to the rendered movie. No server."""

import array
import base64
import json
import subprocess
import sys
from pathlib import Path

from common import FPS, ff, media, require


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


def monitor_files(plan, folder, frames, cap=40 * 1024 * 1024):
    # Explicitly requested private audio proxy. Maintain each original clip's
    # start time with PCM so there is no encoder priming or new timing offset.
    needs = {}
    for track in plan["audio"]:
        key = track["file"]
        duration = min(track["_length"], frames / FPS + 5) + track.get("in", 0) / FPS
        if key not in needs or needs[key][1] < duration:
            needs[key] = track["_p"], duration
    require(
        sum(96_000 * length + 100 for _, length in needs.values()) <= cap,
        "試聴用の音声が40MiBを超えます。素材を短くするか --monitor を外してください。",
    )
    clips = []
    for i, (name, (path, duration)) in enumerate(needs.items()):
        dest = folder / f"audition-{i:03d}.wav"
        ff(
            *media(path),
            "-vn",
            "-map",
            "0:a:0",
            "-t",
            f"{duration:.6f}",
            "-ac",
            "2",
            "-ar",
            "24000",
            "-map_metadata",
            "-1",
            "-c:a",
            "pcm_s16le",
            dest,
        )
        clips.append([name, base64.b64encode(dest.read_bytes()).decode("ascii")])
        dest.unlink()
    return clips


def write_review(dest, report, source, audio, proxies=None, movie=None):
    if movie is not None:
        require(
            movie.stat().st_size <= 96 * 1024 * 1024,
            "単体試写は96MiBまで。--draft か通常の試写を使ってください。",
        )
    model = dict(
        plan=source,
        proxies=proxies or [],
        movie=base64.b64encode(movie.read_bytes()).decode("ascii") if movie is not None else "",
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
