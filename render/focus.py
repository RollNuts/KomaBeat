#!/usr/bin/env python3
"""Offline framing assistant for a single moving subject against a plain stage.

Report possible clipping and horizontal framing risks, never claim that pose, face or
identity is correct. A flat backdrop is required. Complex scenes need review.
"""

import argparse
import json
import statistics
import subprocess
import sys
from pathlib import Path

from common import FPS, VFILES, ff, integer, media, number, probe, require


def foreground(raw, w, h):
    # Compare each scanline to a robust estimate from both outside edges.
    # Only rows whose two sides agree can count as background.
    valid = 0
    points = 0
    lower = []
    top_x = []
    rows = []
    for y in range(h):
        line = raw[3 * w * y : 3 * w * (y + 1)]
        perimeter = [i * 3 for i in (0, 2, 4, w - 5, w - 3, w - 1)]
        bg = [sum(line[j + k] for j in perimeter) // len(perimeter) for k in range(3)]
        if (
            sum(
                max(line[j + k] for j in perimeter) - min(line[j + k] for j in perimeter)
                for k in range(3)
            )
            > 70
        ):
            continue
        valid += 1
        r, g, b = bg
        cols = []
        for i in range(0, w * 3, 3):
            dr = line[i] - r
            dg = line[i + 1] - g
            db = line[i + 2] - b
            # Ignore light, nearly achromatic shadows on a white cyclorama.
            if (dr + dg + db) ** 2 > 150**2 or max(dr, dg, db) - min(dr, dg, db) > 21:
                cols.append(i // 3)
        if len(cols) >= 2:
            rows.append((y, cols[0], cols[-1]))
            points += len(cols)
    if valid < h * 0.87 or len(rows) < h * 0.13 or not 0.006 < points / (w * h) < 0.77:
        return None
    # Ignore isolated specks. Keep broad outstretched gestures.
    groups = [(a, b, c) for a, b, c in rows if c - b >= 2]
    if not groups:
        return None
    top, bottom = groups[0][0], groups[-1][0]
    left = min(row[1] for row in groups)
    right = max(row[2] for row in groups)
    for y, x0, x1 in groups:
        if y <= top + 0.17 * (bottom - top):
            top_x.append((x0 + x1) * 0.5)
        if y >= bottom - 0.12 * (bottom - top):
            lower.append((x0 + x1) * 0.5)
    if not lower or not top_x:
        return None
    return {
        "box": [round(v, 4) for v in (left / w, top / h, (right + 1) / w, (bottom + 1) / h)],
        "upper_x": round(statistics.median(top_x) / w, 4),
        "lower_x": round(statistics.median(lower) / w, 4),
        "available_edge_fraction": round(valid / h, 3),
    }


def ranges(times):
    if not times:
        return []
    result = [[times[0], times[0]]]
    for i in times[1:]:
        if i == result[-1][1] + 1:
            result[-1][1] = i
        else:
            result.append([i, i])
    return result


def track(observations, aspect, margin=0.06):
    # Ease median centers. assess() then verifies every interpolated crop.
    size = len(observations)
    require(size > 0, "コマがありません。")
    if aspect < 9 / 16 - 1e-6 or any(row is None for row in observations):
        return None
    count = min(size, 24, 2 + size // 8)
    anchors = sorted(set(round(j * (size - 1) / max(1, count - 1)) for j in range(count)))
    width = min(1, (9 / 16) / aspect)
    raw = []
    for i in anchors:
        frames = observations[max(0, i - 6) : min(size, i + 7)]
        c = statistics.median((r["box"][0] + r["box"][2]) * 0.5 for r in frames)
        raw.append(min(1 - width / 2, max(width / 2, c)))
    for _ in range(3):
        raw = [
            (raw[max(0, i - 1)] + 2 * x + raw[min(len(raw) - 1, i + 1)]) / 4 for i, x in enumerate(raw)
        ]
    return [[i, round(x, 6), 0.5, 1] for i, x in zip(anchors, raw)]


def assess(observations, aspect, margin):
    import math

    timeline = track(observations, aspect, margin)
    cut = []
    border = []
    unread = []
    failed = []
    for i, r in enumerate(observations):
        if r is None:
            unread.append(i)
            continue
        l, t, x, b = r["box"]
        if min(l, t, 1 - x, 1 - b) < 0.012:
            cut.append(i)
        if min(l, t, 1 - x, 1 - b) < margin:
            border.append(i)
        if timeline:
            k = next((k for k, row in enumerate(timeline) if row[0] >= i), len(timeline) - 1)
            p, q = timeline[max(k - 1, 0)], timeline[k]
            a = (i - p[0]) / max(1, q[0] - p[0])
            center = p[1] + (q[1] - p[1]) * (1 - math.cos(math.pi * a)) * 0.5
            width = (9 / 16) / aspect
            if l < center - width * (0.5 - margin) or x > center + width * (0.5 - margin):
                failed.append(i)
    # This describes a recommended region only when every frame fits horizontally.
    safe = bool(timeline) and not (failed or unread or cut or border)
    return dict(
        mode="plain_stage",
        frames=len(observations),
        fps=FPS,
        unreadable_frames=ranges(unread),
        possible_source_clip=ranges(cut),
        near_margin=ranges(border),
        crop_risk=ranges(failed),
        view=timeline if safe else None,
        note="Silhouette estimate only. Inspect the full source and the rendered frames. A close-up can intentionally cross the edge.",
    )


def analyze(path, start, length, margin):
    d = probe(path)
    v = d["video"]
    aspect = v["width"] / v["height"]
    require(
        not any(r.get("rotation", 0) % 360 for r in v.get("side_data_list", [])),
        "先に回転を反映してください。",
    )
    require(0.25 <= aspect <= 3, "縦横比を確認してください。")
    require(v.get("sample_aspect_ratio", "1:1") in ("1:1", "0:1", "N/A"), "正方画素を使用してください。")
    h = 90
    w = max(10, round(h * aspect / 2) * 2)
    f = f"setpts=PTS-STARTPTS,fps=24,trim=start_frame={start}:end_frame={start + length},scale={w}:{h}:flags=area,format=rgb24"
    args = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-filter_threads",
        "1",
        *media(path),
        "-map",
        "0:V:0",
        "-an",
        "-vf",
        f,
        "-f",
        "rawvideo",
        "-",
    ]
    output = subprocess.run(args, capture_output=True, stdin=subprocess.DEVNULL, timeout=240)
    require(output.returncode == 0, "映像をデコードできませんでした。")
    chunk = w * h * 3
    count = len(output.stdout) // chunk
    require(count > 0, "範囲内に映像がありません。")
    obs = [foreground(output.stdout[i * chunk : (i + 1) * chunk], w, h) for i in range(count)]
    report = assess(obs, aspect, margin)
    report.update(source_start=start, threshold=margin, observations=obs)
    return report


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("file", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--start", type=int, default=0)
    p.add_argument("--frames", type=int, default=30 * FPS)
    p.add_argument("--margin", type=float, default=0.055)
    a = p.parse_args()
    pth = a.file.resolve()
    require(pth.is_file() and pth.suffix.lower() in VFILES, "映像を指定してください。")
    require(not a.out.exists(), "新しい保存先を指定してください。")
    r = analyze(
        pth, integer(a.start), integer(a.frames, 1, 180 * FPS), number(a.margin, 0.01, 0.32, "margin")
    )
    a.out.mkdir(parents=True, exist_ok=False)
    (a.out / "focus.json").write_text(
        json.dumps(r, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
    )
    # Show full-width source views, including any cut-off parts in the vertical crop.
    marks = sorted(
        set(
            [0, r["frames"] - 1]
            + [
                (a + b) // 2
                for key in ["possible_source_clip", "crop_risk", "unreadable_frames", "near_margin"]
                for a, b in r[key]
            ]
        )
    )
    if len(marks) > 16:
        marks = [marks[round(k * (len(marks) - 1) / 15)] for k in range(16)]
    import math

    filters = (
        "setpts=PTS-STARTPTS,fps=24,select='"
        + "+".join(f"eq(n,{j + r['source_start']})" for j in marks)
        + "'"
    )
    filters += f",scale=290:250:force_original_aspect_ratio=decrease,pad=290:250:(ow-iw)/2:(oh-ih)/2:color=0x182229,tile={min(4, len(marks))}x{math.ceil(len(marks) / 4)}:padding=3:color=0x253238"
    ff(*media(pth), "-an", "-vf", filters, "-frames:v", "1", "-q:v", "2", a.out / "source.jpg")
    (a.out / "frames.json").write_text(json.dumps([j + a.start for j in marks]) + "\n")
    print(json.dumps({k: v for k, v in r.items() if k != "observations"}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, OverflowError, subprocess.SubprocessError) as e:
        sys.exit("確認が必要です  " + str(e))
