#!/usr/bin/env python3
"""Local framing check against clean location references. Visual aid, never approval."""

import argparse
import json
import math
import subprocess
import sys
from pathlib import Path

from common import FPS, VFILES, ff, integer, media, probe, require
from location import load_set, slug

W, H = 108, 192
PIXELS = W * H


def decode(source, frames=None):
    # Decode references as single images. No glob expansion or file sequences.
    args = (
        ["-f", "image2", "-pattern_type", "none", "-protocol_whitelist", "file", "-i", str(source)]
        if frames is None
        else media(source)
    )
    filters = []
    if frames is not None:
        indexes = "+".join(f"eq(n,{f})" for f in frames)
        filters = ["setpts=PTS-STARTPTS", f"fps={FPS}", f"select='{indexes}'"]
    common = [
        f"scale={W}:{H}:flags=area:force_original_aspect_ratio=increase:force_divisible_by=2",
        f"crop={W}:{H}",
        "setsar=1",
        "format=gray",
    ]
    n = 1 if frames is None else len(frames)
    raw = subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-xerror",
            "-filter_threads",
            "1",
            *args,
            "-map",
            "0:v:0",
            "-an",
            "-vf",
            ",".join(filters + common),
            "-fps_mode",
            "passthrough",
            "-frames:v",
            str(n),
            "-c:v",
            "rawvideo",
            "-threads",
            "1",
            "-f",
            "rawvideo",
            "pipe:1",
        ],
        input=b"",
        capture_output=True,
        check=True,
        timeout=300,
    ).stdout
    require(len(raw) == n * PIXELS, "参照画像または映像のフレーム数を確認してください。")
    return [raw[i * PIXELS : (i + 1) * PIXELS] for i in range(n)]


def mirrored(image):
    return b"".join(image[y : y + W][::-1] for y in range(0, len(image), W))


def describe(image):
    """Contrast-normalized peripheral patches. The center may contain a dancer."""
    sample = []
    for top in range(0, H - 11, 12):
        for left in range(0, W - 11, 12):
            if 12 <= top < H - 24 and 24 <= left < W - 24:
                continue
            vals = []
            for y in range(top, top + 12, 3):
                for x in range(left, left + 12, 3):
                    i = y * W + x
                    vals.append(
                        sum(image[i : i + 3])
                        + sum(image[i + W : i + W + 3])
                        + sum(image[i + 2 * W : i + 2 * W + 3])
                    )
            avg = sum(vals) / len(vals)
            centered = [q - avg for q in vals]
            dev = math.sqrt(sum(q * q for q in centered))
            sample.append((avg / 9, dev / (9 * 4), [q / max(1.0, dev) for q in centered]))
    return sample


def compare(reference, target):
    """Luma difference and signed local structure. Clip outlier patches for occlusion."""
    light = []
    edges = []
    for (a, c, x), (b, d, y) in zip(reference, target):
        light.append(min(1.0, abs(a - b) / 106))
        if c > 5.5 or d > 5.5:
            corr = max(-1.0, min(1.0, sum(i * j for i, j in zip(x, y))))
            if min(c, d) < 1.4:
                corr = 0.0
            edges.append((1 - corr) / 2)

    def average(arr):
        keep = sorted(arr)[: max(1, round(0.84 * len(arr)))]
        return sum(keep) / len(keep)

    return 0.43 * average(light) + 0.57 * (average(edges) if edges else 0.5)


def inspect_sample(target, lookup, chosen, limit, margin):
    scores = {k: compare(desc, target) for k, desc in lookup.items()}
    best = min(scores, key=scores.get)
    expected = scores[chosen]
    gap = expected - scores[best]
    issues = []
    if best != chosen and gap >= margin:
        issues.append("different_angle_or_flip" if best.endswith("-mirror") else "different_angle")
    if expected > limit:
        issues.append("weak_background_match")
    # A mirror cannot be ruled out if both templates are too similar.
    if abs(scores[chosen + "-mirror"] - expected) < margin:
        issues.append("orientation_unclear")
    return dict(
        expected=chosen,
        closest=best,
        issues=issues,
        distance=round(expected, 4),
        gap=round(gap, 4),
        distances={k: round(v, 4) for k, v in scores.items()},
    )


def sheet(path, ref, frames, width=252):
    # Left column: reference. Right: result. The JSON identifies rows.
    pair = [
        b"".join((ref[y : y + W], b"\xff" * 3, p[y : y + W]))
        for p in frames
        for y in range(0, PIXELS, W)
    ]
    height = H * len(frames)
    strip = path.with_suffix(".pgm")
    try:
        strip.write_bytes(f"P5\n{2 * W + 3} {height}\n255\n".encode() + b"".join(pair))
        ff(
            "-i",
            strip,
            "-frames:v",
            "1",
            "-vf",
            f"scale={width * 2}:-2:flags=bicubic",
            "-q:v",
            "2",
            path,
        )
    finally:
        strip.unlink(missing_ok=True)


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("site", type=Path)
    p.add_argument("file", type=Path)
    p.add_argument("--view", required=True)
    p.add_argument("--at", type=int, nargs="+")
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--limit", type=float, default=0.28)
    p.add_argument("--margin", type=float, default=0.05)
    args = p.parse_args()
    require(0 < args.limit < 1 and 0 < args.margin < 1, "距離の閾値は0〜1の範囲です。")
    site = load_set(args.site)
    key = slug(args.view)
    require(key in site["views"], "未登録のカメラです。")
    source = args.file.resolve()
    require(source.is_file() and source.suffix.lower() in VFILES, "映像ファイルを指定してください。")
    data = probe(source)
    require("video" in data, "動画トラックがありません。")
    v = data["video"]
    total = round(float(v.get("duration") or data["duration"]) * FPS)
    require(1 <= total <= 180 * FPS, "180秒以内で指定してください。")
    frames = sorted(
        set(args.at or [0, (total - 1) // 4, (total - 1) // 2, (total - 1) * 3 // 4, total - 1])
    )
    require(1 <= len(frames) <= 12, "検査は1〜12箇所です。")
    for f in frames:
        integer(f, 0, total - 1)
    lookup = {}
    for k, cam in site["views"].items():
        img = decode(args.site.resolve().parent / cam["image"])[0]
        if k == key:
            reference = img
        lookup[k] = describe(img)
        lookup[k + "-mirror"] = describe(mirrored(img))
    samples = decode(source, frames)
    result = [
        dict(frame=f, **inspect_sample(describe(img), lookup, key, args.limit, args.margin))
        for f, img in zip(frames, samples)
    ]
    review = any(i["issues"] for i in result)
    report = dict(
        fps=FPS,
        view=key,
        status="review" if review else "sampled",
        note="目安です。中央の被写体は評価外です。構図・照明・遮蔽の違いでも値は動きます。左右と小物を目視確認してください。",
        samples=result,
    )
    args.out.mkdir(parents=True, exist_ok=False)
    sheet(args.out / "pairs.jpg", reference, samples)
    (args.out / "location.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(report["status"], [(s["frame"], s["closest"], s["distance"], s["issues"]) for s in result])
    if review:
        sys.exit(2)


if __name__ == "__main__":
    try:
        main()
    except (KeyError, OSError, ValueError, TypeError, OverflowError, subprocess.SubprocessError) as e:
        sys.exit("背景の確認が必要です  " + str(e))
