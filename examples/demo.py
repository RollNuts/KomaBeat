#!/usr/bin/env python3
"""Build a synthetic project with no downloaded media and no music."""

import argparse
import json
import subprocess
from pathlib import Path


def run(*args):
    subprocess.run(
        ["ffmpeg", "-nostdin", "-n", "-loglevel", "error", "-filter_threads", "1", *args], check=True
    )


def save(p, value):
    p.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def demo(root):
    root.mkdir(exist_ok=False, parents=True)
    run(
        "-f",
        "lavfi",
        "-i",
        "testsrc2=s=360x640:r=24:d=4",
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-crf",
        "16",
        "-threads",
        "2",
        "-pix_fmt",
        "yuv420p",
        root / "chart.mp4",
    )
    run(
        "-f",
        "lavfi",
        "-i",
        "anoisesrc=color=pink:duration=4:sample_rate=48000:amplitude=0.91:seed=911",
        "-ac",
        "2",
        "-c:a",
        "pcm_s16le",
        root / "bed.wav",
    )
    run(
        "-f",
        "lavfi",
        "-i",
        "anoisesrc=color=white:duration=0.08:sample_rate=48000:amplitude=0.45:seed=217",
        "-af",
        "afade=t=out:st=0:d=0.08",
        "-ac",
        "2",
        "-c:a",
        "pcm_s16le",
        root / "cue.wav",
    )
    plan = dict(
        format="komabeat/1",
        name="Studio test",
        fps=24,
        bpm=120,
        beat_zero=0,
        clips=[
            dict(id="A", file="chart.mp4", frames=48),
            {
                "id": "B",
                "file": "chart.mp4",
                "frames": 48,
                "in": 48,
                "camera": [[0, 1.4, 0.45, 0.35], [47, 1.01, 0.5, 0.5]],
            },
        ],
        markers=[0, 12, 47, 48, 93],
        audio=[dict(file="bed.wav", role="ambient", at=0, gain_db=2, fade_in=3, fade_out=5)],
    )
    save(root / "edit.json", plan)
    save(
        root / "events.json",
        dict(
            events=[
                dict(
                    shot=1,
                    source=25,
                    beat=3,
                    note="Calibration",
                    sound=dict(file="cue.wav", lead_ms=0, gain_db=-3, pan=0.17),
                )
            ]
        ),
    )
    run("-i", root / "chart.mp4", "-frames:v", "1", "-threads", "1", root / "reference.png")
    save(
        root / "set.json",
        dict(
            format="komabeat/location-1",
            name="Studio",
            light="Soft key from the right.",
            bounds=[-8, -9, 8, 7],
            stage=[-1, -1, 1, 1],
            anchors=[dict(id="mark", at=[-0.8, 4, 1.5], label="Left post")],
            views={
                "A": dict(
                    position=[0, -6, 2],
                    target=[0, 0, 2],
                    lens=42,
                    image="reference.png",
                    note="Front, locked-off.",
                )
            },
        ),
    )
    save(
        root / "route.json",
        [
            {"id": "S01", "view": "A", "from": [0.0, 0.0], "to": [0.4, 0.0]},
            {"id": "S02", "view": "A", "from": [0.4, 0.0], "to": [0.0, 0.0]},
        ],
    )


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    try:
        demo(parser.parse_args().out)
    except (OSError, subprocess.SubprocessError) as e:
        parser.exit(1, str(e) + "\n")
