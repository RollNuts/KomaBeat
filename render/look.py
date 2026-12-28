#!/usr/bin/env python3
"""Write small, ordered strips of frames around a contact or cut. Offline and read-only."""

import argparse
import json
import shutil
import sys
from pathlib import Path

from common import FPS, VFILES, ff, integer, media, probe, require, run


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("file", type=Path)
    p.add_argument(
        "--at", type=int, nargs="+", required=True, help="24fpsの0始まりのフレーム番号。最大16箇所"
    )
    p.add_argument("--grid", action="store_true", help="透過した位置測定用の目盛りを表示する")
    p.add_argument("--radius", type=int, default=2, help="前後のコマ数。1〜4")
    p.add_argument("--out", type=Path, default=Path("strips"))
    a = p.parse_args()
    src = a.file.resolve()
    require(src.is_file() and src.suffix.lower() in VFILES, "映像を指定してください。")
    info = probe(src)
    count = round(float(info["video"].get("duration") or info["duration"]) * FPS)
    r = integer(a.radius, 1, 4, "radius")
    require(
        0 < count <= 180 * FPS and 0 < len(set(a.at)) <= 16, "180秒以内・16箇所以内で指定してください。"
    )
    for f in a.at:
        integer(f, 0, count - 1, "at")
    dest = a.out
    dest.mkdir(parents=True, exist_ok=False)
    filters = run(["ffmpeg", "-hide_banner", "-filters"])
    fonts = shutil.which("fc-list")
    labels = "drawtext" in filters and fonts and run([fonts]).strip()
    data = []
    for f in dict.fromkeys(a.at):
        start = max(0, f - r)
        end = min(count - 1, f + r)
        title = f"f{f:04d}.jpg"
        opts = [
            "setpts=PTS-STARTPTS",
            "fps=24",
            f"select='between(n,{start},{end})'",
            "scale=720:1280:flags=lanczos:force_original_aspect_ratio=increase:force_divisible_by=2",
            "crop=720:1280",
            "setsar=1",
        ]
        if a.grid:
            opts += ["drawgrid=w=72:h=80:t=2:c=white@0.26", "drawgrid=w=360:h=640:t=2:c=yellow@0.58"]
        if labels:
            opts += [
                f"drawtext=text='F %{{eif\\:n+{start}\\:d\\:4}}':fontsize=38:x=14:y=14:fontcolor=white:box=1:boxcolor=black@0.66:boxborderw=6"
            ]
        opts += [
            f"drawbox=x=0:y=0:w=iw:h=ih:t=10:color=0x54ffe3:enable='eq(n,{f - start})'",
            "scale=270:480:flags=lanczos",
            f"tile={end - start + 1}x1:padding=5:margin=3:color=0x13192b",
        ]
        ff(*media(src), "-an", "-vf", ",".join(opts), "-frames:v", "1", "-q:v", "2", dest / title)
        require((dest / title).exists(), "必要なコマがありません。")
        data.append(
            dict(target=f, seconds=round(f / FPS, 5), frames=list(range(start, end + 1)), file=title)
        )
    (dest / "index.json").write_text(
        json.dumps(
            dict(
                ordered=data,
                coordinate_space="720 x 1280, before editorial zoom if source is a raw clip",
                grid_px=[72, 80] if a.grid else None,
            ),
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"{len(data)} strips → {dest}  /  24 fps, 0-based")


if __name__ == "__main__":
    try:
        main()
    except (KeyError, TypeError, OSError, ValueError) as e:
        sys.exit("確認が必要です  " + str(e))
