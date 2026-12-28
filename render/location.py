#!/usr/bin/env python3
"""Plan shots from fixed coordinates and clean views. One local set per sequence."""

import argparse
import html
import json
import math
import re
import subprocess
import sys
from pathlib import Path

from common import ff, keys, number, require

PATTERN = r"[A-Za-z0-9][A-Za-z0-9_-]{0,31}"


def word(x, size=180):
    require(
        isinstance(x, str) and 0 < len(x.strip()) <= size and all(ord(q) >= 32 for q in x),
        "名前や目印の記述を確認してください。",
    )
    return x


def point(p, n=2):
    require(isinstance(p, list) and len(p) == n, f"座標は数値{n}個の配列です。")
    return [number(x, -10000, 10000, "座標") for x in p]


def box(coords):
    x, y, u, v = point(coords, 4)
    require(u - x >= 0.001 and v - y >= 0.001, "範囲は [左, 手前, 右, 奥] の順で指定します。")
    return x, y, u, v


def contains(region, p):
    x, y, u, v = region
    return x <= p[0] <= u and y <= p[1] <= v


def slug(s):
    require(
        isinstance(s, str) and re.fullmatch(PATTERN, s), "IDは英数字・ハイフン・下線で32字以内です。"
    )
    return s


def load_set(path):
    base = path.resolve().parent
    site = json.loads(path.read_text(encoding="utf-8-sig"))
    keys(site, "format name bounds stage anchors views light")
    require(site.get("format") == "komabeat/location-1", "ロケーションの書式を確認してください。")
    word(site["name"], 60)
    word(site["light"])
    bounds = box(site["bounds"])
    floor = box(site["stage"])
    require(contains(bounds, floor[:2]) and contains(bounds, floor[2:]), "ダンスエリアが場外です。")
    require(isinstance(site["anchors"], list) and 1 <= len(site["anchors"]) <= 40, "目印は1〜40件です。")
    ids = set()
    for a in site["anchors"]:
        keys(a, "id at label")
        word(a["label"], 60)
        xyz = point(a["at"], 3)
        code = slug(a["id"])
        require(code not in ids and contains(bounds, xyz), "目印の重複または位置を確認してください。")
        ids.add(code)
    views = site["views"]
    require(isinstance(views, dict) and 1 <= len(views) <= 12, "カメラは1〜12台です。")
    for k, cam in views.items():
        slug(k)
        keys(cam, "position target lens image note shift_y")
        x, y, _ = point(cam["position"], 3)
        tx, ty, _ = point(cam["target"], 3)
        require(
            contains(bounds, (x, y)) and math.hypot(tx - x, ty - y) >= 0.001,
            "カメラ位置か向きを確認してください。",
        )
        number(cam["lens"], 8, 300, "レンズ")
        number(cam.get("shift_y", 0), -0.5, 0.5, "shift_y")
        word(cam["note"])
        name = word(cam["image"], 180)
        p = (base / name).resolve()
        require(
            not Path(name).is_absolute()
            and base in p.parents
            and p.is_file()
            and p.suffix.lower() in (".png", ".jpg", ".jpeg", ".webp")
            and 0 < p.stat().st_size <= 32 * 1024**2,
            "背景見本が不正か、見つかりません。" + k,
        )
    return site


def project(cam, p):
    """Normalized 9:16 pinhole, vertical 36 mm, no roll, world +Z up."""
    origin = cam["position"]
    x, y, z = [b - a for a, b in zip(origin, cam["target"])]
    d = math.hypot(x, y)
    r = math.hypot(d, z)
    depth = [x / r, y / r, z / r]
    right = [y / d, -x / d, 0]
    up = [-x * z / (r * d), -y * z / (r * d), d / r]
    delta = [b - a for a, b in zip(origin, p)]

    def dot(v):
        return sum(a * b for a, b in zip(delta, v))

    if dot(depth) <= 0.00001:
        return None
    scale = cam["lens"] / 36 / dot(depth)
    return (0.5 + dot(right) * scale * 16 / 9, 0.5 - dot(up) * scale + cam.get("shift_y", 0))


def cues(cam, anchors):
    result = []
    for a in anchors:
        pos = project(cam, a["at"])
        item = {"id": a["id"], "label": a["label"], "center": None, "visible": False}
        if pos is not None:
            u, v = pos
            item["center"] = [round(u, 4), round(v, 4)]
            item["visible"] = 0 <= u <= 1 and 0 <= v <= 1
            if item["visible"]:
                item["zone"] = "left" if u < 0.4 else "right" if u > 0.6 else "center"
        result.append(item)
    return sorted(result, key=lambda p: (p["center"] or [1e6])[0])


def blocking(site, shots):
    require(isinstance(shots, list) and 1 <= len(shots) <= 48, "カット表は1〜48件です。")
    previous = None
    result = []
    codes = set()
    for s in shots:
        keys(s, "id view from to cut")
        tag = slug(s["id"])
        require(tag not in codes, "カットIDが重複しています。")
        codes.add(tag)
        view = slug(s["view"])
        require(view in site["views"], "未登録のカメラです。 " + view)
        cam = site["views"][view]
        start, end = point(s["from"]), point(s["to"])
        require(all(contains(site["stage"], p) for p in [start, end]), "移動範囲を超えます。 " + tag)
        cut = s.get("cut", "match")
        require(cut in ("match", "reset"), "cut は match / reset")
        issues = []
        if previous and cut == "match":
            before = site["views"][previous["view"]]
            if math.dist(previous["to"], start) > 1e-5:
                issues.append("position_jump")
            # The action axis follows the last non-zero travel, or world X when still.
            dx, dy = [b - a for a, b in zip(previous["from"], previous["to"])]
            if math.hypot(dx, dy) < 1e-4:
                dx, dy = [b - a for a, b in zip(start, end)]
            if math.hypot(dx, dy) < 1e-4:
                dx, dy = 1, 0

            def side(c):
                x, y, _ = c["position"]
                return (x - start[0]) * dy - (y - start[1]) * dx

            if side(before) * side(cam) < -1e-6:
                issues.append("axis_crossing")
        for pos in (start, end):
            x, y = pos
            center = project(cam, [x, y, cam["target"][2]])
            if not center or not 0.09 <= center[0] <= 0.91:
                issues.append("framing")
                break
        hints = cues(cam, site["anchors"])
        names = [f"{a['label']} ({a['zone']})" for a in hints if a["visible"]]
        result.append(
            dict(
                id=tag,
                view=view,
                image=cam["image"],
                start=start,
                end=end,
                cut=cut,
                anchors=hints,
                issues=issues,
                brief=f"{site['name']} / {view}. {cam['note']} {site['light']}"
                + ("  " + " · ".join(names) if names else ""),
            )
        )
        previous = s
    return result


def svg(site, sequence):
    esc = html.escape
    x, y, u, v = site["bounds"]
    factor = min(896 / (u - x), 658 / (v - y))

    def xy(p):
        return (490 + (p[0] - (x + u) / 2) * factor, 438 - (p[1] - (y + v) / 2) * factor)

    items = [
        '<svg xmlns="http://www.w3.org/2000/svg" width="1440" height="840" viewBox="0 0 1440 840">',
        '<rect width="1440" height="840" fill="#f6f0e3"/>',
        '<g font-family="Noto Sans CJK JP, sans-serif" fill="#172e32">',
        '<text x="44" y="55" font-size="28" font-weight="bold">' + esc(site["name"]) + "</text>",
        '<text x="44" y="86" font-size="15">KomaBeat   /   BLOCKING     •     TOP VIEW      +Y ↑      +X →      /      9 × 16</text>',
    ]

    def rect(region, fill, line):
        a, b = xy([region[0], region[3]])
        c, d = xy([region[2], region[1]])
        items.append(
            f'<rect x="{a:.2f}" y="{b:.2f}" width="{c - a:.2f}" height="{d - b:.2f}" rx="5" fill="{fill}" stroke="{line}" stroke-width="2"/>'
        )

    def path(points, c, w):
        pts = " ".join("%.1f,%.1f" % xy(p) for p in points)
        items.append(
            f'<polyline points="{pts}" fill="none" stroke="{c}" stroke-linecap="round" stroke-width="{w}"/>'
        )

    def dot(p, r, c, txt):
        a, b = xy(p)
        items.append(
            f'<circle cx="{a:.2f}" cy="{b:.2f}" r="{r}" fill="{c}"/><text x="{a:.2f}" y="{b + 5:.2f}" text-anchor="middle" font-size="14" font-weight="bold" fill="white">'
            + esc(txt)
            + "</text>"
        )

    rect(site["bounds"], "#fffaf1", "#9ea994")
    rect(site["stage"], "#c1e3cf", "#468979")
    for key, cam in site["views"].items():
        p = cam["position"]
        t = cam["target"]
        dx, dy = t[0] - p[0], t[1] - p[1]
        z = (36 * 9 / 16) / 2 / cam["lens"]
        for s in (-z, z):
            path([p, [t[0] + s * dy, t[1] - s * dx]], "#a2b3ae", 1.6)
        path([p, t], "#356f71", 1.8)
        dot(p, 15, "#14534e", key[:3])
    for shot in sequence:
        path([shot["start"], shot["end"]], "#ca502f", 4)
        dot(shot["end"], 5, "#ca502f", "")
    for i, a in enumerate(site["anchors"]):
        dot(a["at"], 13, "#19373b", str(i + 1))
    items.append('<text x="982" y="116" font-size="19" font-weight="bold">LANDMARKS</text>')
    row = min(29, 540 / max(1, len(site["anchors"])))
    for i, a in enumerate(site["anchors"]):
        label = esc(a["label"])
        items.append(
            f'<text x="982" y="{148 + i * row}" font-size="{min(16, row - 2, 410 / (len(label) + 5)):.1f}">{i + 1:02}   {label}</text>'
        )
    vlist = "  ".join(esc(s["view"]) for s in sequence[:12])
    items.append('<text x="982" y="736" font-size="16">CAMERAS   /   ' + vlist[:42] + "</text>")
    items.append(
        '<text x="44" y="814" font-size="16">緑の範囲　移動可　　　橙の線　立ち位置の移動　　　扇形　画角の目安　　　配置図は撮影計画専用</text></g></svg>'
    )
    return "\n".join(items)


def portraits(site, base, folder):
    """Clean per-view portrait references. Do not include guides or other metadata."""
    folder.mkdir(exist_ok=False)
    for code, cam in site["views"].items():
        source = (base / cam["image"]).resolve()
        ff(
            "-f",
            "image2",
            "-pattern_type",
            "none",
            "-protocol_whitelist",
            "file",
            "-i",
            source,
            "-map",
            "0:v:0",
            "-an",
            "-map_metadata",
            "-1",
            "-frames:v",
            "1",
            "-vf",
            "scale=720:1280:flags=lanczos:force_original_aspect_ratio=increase:force_divisible_by=2,crop=720:1280,setsar=1",
            "-q:v",
            "1",
            "-pix_fmt",
            "yuvj444p",
            "-threads",
            "1",
            folder / (code + ".jpg"),
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("site", type=Path)
    parser.add_argument("shots", type=Path)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument(
        "--portraits", action="store_true", help="カメラ別に縦長720×1280の背景画像も作る"
    )
    p = parser.parse_args()
    site = load_set(p.site)
    shots = json.loads(p.shots.read_text(encoding="utf-8-sig"))
    seq = blocking(site, shots)
    issues = {s["id"]: s["issues"] for s in seq if s["issues"]}
    result = dict(status="review" if issues else "planned", issues=issues, shots=seq)
    p.out.mkdir(parents=True, exist_ok=False)
    if p.portraits:
        portraits(site, p.site.resolve().parent, p.out / "portraits")
        for s in seq:
            s["portrait"] = "portraits/" + s["view"] + ".jpg"
    (p.out / "floor.svg").write_text(svg(site, seq), encoding="utf-8")
    (p.out / "views.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    lines = [f"{s['id']}   {s.get('portrait', s['image'])}\n{s['brief']}\n" for s in seq]
    (p.out / "views.txt").write_text("\n".join(lines), encoding="utf-8")
    print(p.out, result["status"], issues)
    if issues:
        sys.exit(2)


if __name__ == "__main__":
    try:
        main()
    except (KeyError, ValueError, TypeError, OverflowError, OSError, subprocess.SubprocessError) as e:
        sys.exit("位置を確認してください  " + str(e))
