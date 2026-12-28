#!/usr/bin/env python3
"""Optional replacement of a plain gray studio. Use local footage and a still backdrop.

The left and right edges of every row must be clear. Preserve weak floor shadows
as luminance changes and protect small enclosed highlights. No person model.
"""

import argparse
import json
import math
import subprocess
import sys
from pathlib import Path

from common import FPS, VFILES, integer, media, number, probe, require


def libraries():
    global np, cv
    import cv2 as cv
    import numpy as np

    cv.setNumThreads(1)


def ramp(a, b, x):
    y = np.clip((x - a) / (b - a), 0.0, 1.0)
    return y * y * (3.0 - 2.0 * y)


def matte(frame, strength=1.0, feather=1.0, floor=0.64):
    h, w = frame.shape[:2]
    border = max(6, w // 20)
    size = max(0.42, h / 720)
    # Sample each margin separately so gentle side light is part of the estimate.
    sides = np.concatenate([frame[:, :border], frame[:, -border:]], axis=1).reshape(h, 2, border, 3)
    avg = np.median(sides, axis=2).astype(np.float32)
    span = np.ptp(avg, axis=1).max(1)
    colored = np.ptp(avg, axis=2)
    diff = np.percentile(sides, 90, axis=2) - np.percentile(sides, 10, axis=2)
    blocked = (span > 24) | (np.max(diff, axis=(1, 2)) > 28) | (np.max(colored, axis=1) > 35)
    require(np.count_nonzero(blocked) < h * 0.04, "背景が均一ではないか、左右の端に被写体があります。")
    estimate = cv.resize(avg, (w, h), interpolation=cv.INTER_LINEAR)
    estimate = cv.GaussianBlur(estimate, (1, 0), max(0.5, 0.84 * size))
    orig = frame.astype(np.float32)
    delta = orig - estimate
    gray = delta.mean(axis=2)
    chroma = np.max(delta, axis=2) - np.min(delta, axis=2)
    rows = np.arange(h, dtype=np.float32)[:, None] / h
    contact = ramp(floor - 0.065, floor + 0.14, rows)
    shade = np.maximum(0, -gray)
    metric = np.maximum.reduce(
        (
            chroma / (1.22 * strength),
            np.maximum(0, gray) / (strength * 1.18),
            shade / (strength * (1.63 + 2.25 * contact)),
        )
    )
    edge = ramp(8.75, 20.5, metric)
    # Reject isolated codec speckles, then repair small specular holes without
    # filling negative spaces in the silhouette.
    core = (metric >= 15).astype(np.uint8)
    rad = max(1, round(1.25 * size))
    kernel = cv.getStructuringElement(cv.MORPH_ELLIPSE, (2 * rad + 1,) * 2)
    seed = cv.morphologyEx(core, cv.MORPH_CLOSE, kernel)
    cc, ids, stats, centers = cv.connectedComponentsWithStats(seed, 8)
    keep = stats[:, cv.CC_STAT_AREA] > max(20, 178 * size * size)
    keep[0] = False
    core = keep[ids].astype(np.uint8)
    # Thin outlines often enclose near-white fabric. Use differences and edges
    # for topology only. Floor shadows remain translucent.
    gray8 = cv.cvtColor(frame, cv.COLOR_BGR2GRAY)
    edges = cv.Canny(gray8, 24, 53, L2gradient=True)
    gradients = (edges > 0) & (metric > 4.25)
    surround = cv.dilate(core, cv.getStructuringElement(cv.MORPH_RECT, (2 * round(size * 22) + 1,) * 2))
    hints = np.maximum(core, (gradients & (surround > 0)).astype(np.uint8))
    k2 = max(2, round(2.75 * size))
    hatch = cv.getStructuringElement(cv.MORPH_ELLIPSE, (2 * k2 + 1,) * 2)
    enclosed = cv.morphologyEx(hints, cv.MORPH_CLOSE, hatch)
    cc, ids, stats, centers = cv.connectedComponentsWithStats(1 - enclosed, 8)
    fill = stats[:, cv.CC_STAT_AREA] < max(60, 2060 * size * size)
    for border_ids in [ids[0], ids[-1], ids[:, 0], ids[:, -1]]:
        fill[border_ids] = False
    # Fill enclosed detail, and keep its thin border where close to visible color.
    repaired = fill[ids].astype(np.uint8)
    core[repaired > 0] = 1
    rim = cv.dilate(repaired, kernel)
    core[(rim > 0) & (enclosed > 0)] = 1
    dense = cv.morphologyEx(
        core, cv.MORPH_CLOSE, cv.getStructuringElement(cv.MORPH_ELLIPSE, (2 * round(6 * size) + 1,) * 2)
    )
    core = np.where((metric > 4.7) & (dense > 0), np.uint8(1), core)
    # Do not flatten the ends of matte edges onto the floor.
    core = cv.morphologyEx(core, cv.MORPH_CLOSE, hatch)
    support = cv.dilate(core, kernel)
    interior = cv.erode(core, kernel)
    alpha = np.clip(0.57 * core + 0.43 * edge * support, 0, 1)
    alpha = np.maximum(interior.astype(np.float32), alpha)
    alpha = cv.GaussianBlur(alpha, (0, 0), max(0.27, 0.62 * feather * size))
    shadow = ramp(6, 52, shade) * contact * (1 - ramp(10, 32, chroma)) * (1 - ramp(45, 121, shade))
    shadow = cv.GaussianBlur(shadow, (0, 0), max(1.0, size * 1.72))
    return alpha, shadow, estimate


def over(frame, back, alpha, shadow, estimate, shadow_strength=0.33, warmth=0.0, wrap=0.075):
    scale = max(0.5, frame.shape[0] / 720)
    base = back.astype(np.float32) * (1.0 - shadow_strength * shadow[:, :, None])
    original = frame.astype(np.float32)
    # Correct the bright fringe of the old backdrop only on the transition.
    a = alpha[:, :, None]
    color = np.clip(
        original + (original - estimate) * np.clip((1 - a) / np.maximum(a, 0.37), 0, 1.55) * 0.81, 0, 255
    )
    if warmth:
        color *= np.array([1.0 - 0.065 * warmth, 1.0 + 0.007 * warmth, 1.0 + 0.047 * warmth], np.float32)
    if wrap:
        rim = np.clip(1.0 - cv.GaussianBlur(alpha, (0, 0), 6.0 * scale), 0, 1)[:, :, None]
        color += wrap * rim * (cv.GaussianBlur(base, (0, 0), 4.0 * scale) - color)
    return np.clip(base * (1.0 - a) + color * a + 0.5, 0, 255).astype(np.uint8)


def backdrop(image, w, h, x, y, z=1):
    ih, iw = image.shape[:2]
    zoom = max(w / iw, h / ih) * z
    tw, th = w / zoom, h / zoom
    crop = np.array(
        [[1 / zoom, 0, max(0, iw - tw) * x], [0, 1 / zoom, max(0, ih - th) * y]], dtype=np.float32
    )
    return cv.warpAffine(
        image, crop, (w, h), flags=cv.INTER_CUBIC | cv.WARP_INVERSE_MAP, borderMode=cv.BORDER_REPLICATE
    )


def read_path(path, n):
    points = json.loads(path.read_text(encoding="utf-8-sig"))
    require(
        isinstance(points, list) and 1 <= len(points) <= 48, "背景のカメラは1〜48点で指定してください。"
    )
    last = -1
    for p in points:
        require(isinstance(p, list) and len(p) == 4, "背景は [コマ,倍率,横,縦] の配列です。")
        last = integer(p[0], last + 1, n - 1, "frame")
        number(p[1], 1, 4, "zoom")
        number(p[2], 0, 1, "x")
        number(p[3], 0, 1, "y")
    return points


def pose(points, n):
    if n <= points[0][0]:
        return points[0][1:]
    for a, b in zip(points, points[1:]):
        if n <= b[0]:
            u = (1.0 - math.cos(math.pi * (n - a[0]) / (b[0] - a[0]))) * 0.5
            return [x + (y - x) * u for x, y in zip(a[1:], b[1:])]
    return points[-1][1:]


def process(p, v, output, source, photo):
    w, h = v["width"], v["height"]
    require(
        128 <= w <= 3840 and 128 <= h <= 2160 and w % 2 == h % 2 == 0,
        "偶数の画素数で、最大3840×2160です。",
    )
    require(
        not any(d.get("rotation", 0) % 360 for d in v.get("side_data_list", []))
        and v.get("sample_aspect_ratio", "1:1") in ("1:1", "0:1", "N/A"),
        "正方画素・回転なしの映像を指定してください。",
    )
    require(
        photo.is_file() and photo.suffix.lower() in (".jpg", ".png", ".jpeg", ".webp"),
        "背景の画像が必要です。",
    )
    libraries()
    img = cv.imread(str(photo), cv.IMREAD_COLOR)
    require(img is not None and max(img.shape[:2]) <= 8192, "背景画像を確認してください。")
    points = read_path(p.path, p.frames) if p.path else [[0, p.zoom, p.x, p.y]]
    oh = h + 2 * p.padding
    require(oh <= 2160, "余白を含む縦の大きさは2160pxまでです。")
    back = None
    previous = None
    read = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-xerror",
        "-filter_threads",
        "1",
        *media(source),
        "-map",
        "0:V:0",
        "-an",
        "-vf",
        f"setpts=PTS-STARTPTS,fps=24,trim=start_frame={p.start}:end_frame={p.start + p.frames},format=bgr24",
        "-f",
        "rawvideo",
        "-",
    ]
    encode = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        "-xerror",
        "-f",
        "rawvideo",
        "-framerate",
        "24",
        "-s",
        f"{w}x{oh}",
        "-pixel_format",
        "bgr24",
        "-i",
        "-",
        "-filter_threads",
        "1",
        "-an",
        "-map_metadata",
        "-1",
        "-vf",
        "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-preset",
        "veryfast",
        "-crf",
        "14",
        "-colorspace",
        "bt709",
        "-color_trc",
        "bt709",
        "-color_primaries",
        "bt709",
        "-movflags",
        "+faststart",
        output / "work.mp4",
    ]
    count = 0
    review = []
    with (
        subprocess.Popen(read, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE) as dec,
        subprocess.Popen(encode, stdin=subprocess.PIPE) as enc,
    ):
        try:
            while count < p.frames:
                raw = dec.stdout.read(w * h * 3)
                if not raw:
                    break
                require(len(raw) == w * h * 3, "デコードが途中で止まりました。")
                frame = np.frombuffer(raw, np.uint8).reshape(h, w, 3)
                alpha, shadow, estimate = matte(frame, p.threshold, p.feather, p.floor)
                occupied = float(np.mean(alpha > 0.5))
                require(0.003 < occupied < 0.83, f"背景と人物を区別できません。コマ {count}")
                pos = pose(points, count)
                if pos != previous:
                    z, x, y = pos
                    back = backdrop(img, w, oh, x, y, z)
                    if p.blur:
                        back = cv.GaussianBlur(back, (0, 0), p.blur)
                    previous = pos
                result = back.copy()
                result[p.padding : p.padding + h] = over(
                    frame,
                    back[p.padding : p.padding + h],
                    alpha,
                    shadow,
                    estimate,
                    p.shadow,
                    p.warmth,
                    p.wrap,
                )
                enc.stdin.write(memoryview(result))
                if count in p.at:
                    stem = f"f{count:04d}"
                    proof = np.hstack(
                        (
                            frame,
                            cv.cvtColor((alpha * 255).astype(np.uint8), cv.COLOR_GRAY2BGR),
                            result[p.padding : p.padding + h],
                        )
                    )
                    require(
                        cv.imwrite(str(output / (stem + ".jpg")), proof, [cv.IMWRITE_JPEG_QUALITY, 94]),
                        "比較画像を保存できません。",
                    )
                    review.append(
                        dict(frame=count, subject_fraction=round(occupied, 4), file=stem + ".jpg")
                    )
                count += 1
            enc.stdin.close()
            require(enc.wait() == 0 and dec.wait() == 0 and count > 0, "合成が完了しませんでした。")
        finally:
            for proc in (dec, enc):
                if proc.poll() is None:
                    proc.kill()
    require(count > max(p.at, default=-1), "対象コマが短すぎます。")
    converted = probe(output / "work.mp4", True)["video"]
    require(int(converted["nb_read_frames"]) == count, "実コマ数が違います。")
    metadata = dict(
        file="stage.mp4",
        frames=count,
        source_start=p.start,
        source_padding=p.padding,
        size=[w, oh],
        fps=FPS,
        comparison=review,
        note="Check hair, light fabric, gaps and contact shadows in every shot. The estimate may need adjustment.",
    )
    (output / "stage.json").write_text(json.dumps(metadata, indent=2) + "\n", encoding="utf8")
    (output / "work.mp4").replace(output / "stage.mp4")
    print(json.dumps(metadata))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("video", type=Path)
    parser.add_argument("background", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--frames", type=int, default=30 * FPS)
    parser.add_argument("--start", type=int, default=0)
    parser.add_argument(
        "--padding", type=int, default=0, help="上下に背景を加える画素数。元の人物の欠けは復元しません。"
    )
    parser.add_argument("--path", type=Path, help="背景のカメラ指定 JSON [コマ,倍率,横,縦] の配列")
    parser.add_argument("--at", type=int, nargs="+", default=[0], help="出力に対する比較コマ")
    specs = {
        "x": (0.5, 0, 1),
        "y": (0.5, 0, 1),
        "zoom": (1.0, 1, 4),
        "warmth": (0.0, -1, 1),
        "blur": (0, 0, 16),
        "wrap": (0.075, 0, 0.4),
        "threshold": (1.0, 0.45, 3),
        "feather": (1.0, 0.3, 4),
        "floor": (0.64, 0, 1.3),
        "shadow": (0.33, 0, 1),
    }
    for key, (value, lo, hi) in specs.items():
        parser.add_argument("--" + key, type=float, default=value)
    p = parser.parse_args()
    for k, (_, lo, hi) in specs.items():
        number(getattr(p, k), lo, hi, k)
    integer(p.frames, 1, 180 * FPS)
    integer(p.padding, 0, 512, "padding")
    integer(p.start, 0, 180 * FPS - 1)
    require(1 <= len(p.at) <= 16, "比較コマは1〜16点です。")
    for f in p.at:
        integer(f, 0, p.frames - 1)
    source = p.video.resolve()
    require(source.is_file() and source.suffix.lower() in VFILES, "入力動画が必要です。")
    p.out.mkdir(exist_ok=False, parents=True)
    process(p, probe(source)["video"], p.out, source, p.background.resolve())


if __name__ == "__main__":
    try:
        main()
    except (
        ImportError,
        OSError,
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        OverflowError,
        subprocess.SubprocessError,
    ) as e:
        sys.exit("確認が必要です  " + str(e))
