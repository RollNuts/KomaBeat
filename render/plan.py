"""Parse the edit decision list. No ffmpeg filter text comes from the document."""

import re

from common import FPS, H, W, input_ok, integer, keys, number, require


def validate_plate(e, base, memo, total):
    keys(e, "file mode at frames in loop opacity fade_in fade_out shift key")
    e["_p"], dur = input_ok(base, e.get("file"), "video", memo)
    src = max(1, round(dur * FPS))
    e["_source"] = src
    require(
        e.get("mode") in ("screen", "multiply", "replace"), "mode は screen / multiply / replace です。"
    )
    require(type(e.get("loop", False)) == bool, "loop は true または false です。")
    integer(e.get("at", 0), 0, total - 1, "plate at")
    first = integer(e.get("in", 0), 0, src - 1, "plate in")
    length = integer(e.get("frames", src - first), 1, 180 * FPS, "plate frames")
    require(
        e.get("loop") or first + length <= src,
        "素材の尺を超えます。ループ時は loop に true を指定してください。",
    )
    e["_n"] = length
    require(
        integer(e.get("fade_in", 0), 0, length, "fade_in")
        + integer(e.get("fade_out", 0), 0, length, "fade_out")
        <= length,
        "フェードが重なっています。",
    )
    if e["mode"] == "replace":
        require(
            not e.get("fade_in") and not e.get("fade_out"), "replace では素材のフェードを使えません。"
        )
    number(e.get("opacity", 1), 0, 1, "opacity")
    s = e.get("shift", [0, 0])
    require(isinstance(s, list) and len(s) == 2, "shift は [横,縦] です。")
    integer(s[0], -W + 1, W - 1, "dx")
    integer(s[1], -H + 1, H - 1, "dy")
    if "key" in e:
        key = e["key"]
        keys(key, "rgb tolerance softness blur chroma")
        if "chroma" in key:
            number(key["chroma"], 0.001, 0.25, "chroma")
        require(
            isinstance(key.get("rgb"), str) and re.fullmatch(r"[0-9a-fA-F]{6}", key["rgb"]),
            "背景色はRGBの16進数6桁です。",
        )
        number(key.get("tolerance", 0.045), 0.01, 0.50, "tolerance")
        number(key.get("softness", 0.035), 0.001, 0.5, "softness")
        number(key.get("blur", 1.3), 0, 12, "blur")


def validate(plan, base):
    keys(plan, "format name fps bpm clips fx audio master_db markers cues plates beat_zero grade")
    require(plan.get("format", "komabeat/1") == "komabeat/1", "編集表の形式が違います。")
    require(
        isinstance(plan.get("name", ""), str) and len(plan.get("name", "")) <= 200,
        "name を確認してください。",
    )
    grade = plan.get("grade", {})
    keys(grade, "lift contrast saturation warmth sharpness")
    for field, lo, hi in [
        ("lift", -0.2, 0.2),
        ("contrast", 0.5, 1.5),
        ("saturation", 0, 2),
        ("warmth", -1, 1),
        ("sharpness", 0, 1),
    ]:
        if field in grade:
            number(grade[field], lo, hi, field)
    require(plan.get("fps") == FPS, "この版は24fpsの時間軸専用です。")
    if "bpm" in plan:
        number(plan["bpm"], 35, 280, "bpm")
    memo = {}
    start = 0
    for k, a, b in [
        ("clips", 1, 48),
        ("fx", 0, 120),
        ("audio", 1, 160),
        ("markers", 0, 4320),
        ("cues", 0, 2000),
        ("plates", 0, 96),
    ]:
        seq = plan.setdefault(k, [])
        require(isinstance(seq, list) and a <= len(seq) <= b, f"{k} は {a}〜{b} 件で指定してください。")
    for c in plan["clips"]:
        keys(c, "id file in frames camera view edge retime floor")
        require(
            isinstance(c.get("id", ""), str) and len(c.get("id", "")) <= 64,
            "clip id は64字以内の文字列で指定してください。",
        )
        c["_p"], duration = input_ok(base, c.get("file"), "video", memo)
        first = integer(c.get("in", 0), name="in")
        n = integer(c["frames"], 1, 24 * 180, "frames")
        speed = c.get("retime", [[0, 0], [n, n]])
        require(
            isinstance(speed, list) and 2 <= len(speed) <= 24, "retime は2〜24点で指定してください。"
        )
        out = src = -1
        for pt in speed:
            require(isinstance(pt, list) and len(pt) == 2, "retime は [出力コマ,元のコマ] です。")
            out = integer(pt[0], out + 1, n, "output")
            src = integer(pt[1], src + 1, FPS * 180, "source")
        require(
            speed[0] == [0, 0] and out == n, "retime は [0,0] から始まり、出力の末尾境界で終了します。"
        )
        c["_take"] = src
        require((first + src) / FPS <= duration + 0.012, "指定尺が元動画を超えます " + c["file"])
        c["_start"] = start
        start += n
        s = memo[c["_p"]]["video"]
        c["_ar"] = s["width"] / s["height"]
        view = c.get("view", [])
        require(isinstance(view, list) and len(view) <= 24, "view は24点以内です。")
        require(c.get("edge", "crop") in ("extend", "crop"), "edge は crop または extend です。")
        prev = -1
        for pt in view:
            require(isinstance(pt, list) and len(pt) == 4, "view は [コマ,中心x,中心y,高さ比] です。")
            prev = integer(pt[0], prev + 1, n - 1, "view frame")
            x = number(pt[1], 0, 1, "cx")
            y = number(pt[2], 0, 1, "cy")
            h = number(pt[3], 0.16, 1.65, "height")
            w = h * 9 / 16 / c["_ar"]
            limit = 0.40 if c.get("edge") == "extend" else 0
            require(
                min(x - w / 2, 1 - x - w / 2, y - h / 2, 1 - y - h / 2) >= -limit - 0.000001,
                "view が映像の範囲を超えます。単色の背景に限り edge に extend を指定できます。",
            )
        if "floor" in c:
            require(
                view
                and c.get("edge") == "extend"
                and isinstance(c["floor"], str)
                and re.fullmatch(r"[0-9a-fA-F]{6}", c["floor"]),
                "床の色は view と edge=extend のあるカットで指定できるRGBの16進6桁です。",
            )
        if view:
            rots = [v.get("rotation", 0) for v in s.get("side_data_list", [])]
            require(
                all(v % 360 == 0 for v in rots)
                and s.get("sample_aspect_ratio", "1:1") in ("0:1", "1:1", "N/A"),
                "view 指定には正方画素、回転なしの映像が必要です。",
            )
        k = c.get("camera", [])
        require(isinstance(k, list) and len(k) <= 18, "camera はカットごとに18点までです。")
        prev = -1
        for pt in k:
            require(
                isinstance(pt, list) and len(pt) == 4,
                "カメラは [カット内のコマ,倍率,横の中心,縦の中心] です。",
            )
            prev = integer(pt[0], prev + 1, n - 1, "camera frame")
            number(pt[1], 1, 2.5, "zoom")
            number(pt[2], 0, 1, "pan X")
            number(pt[3], 0, 1, "pan Y")
    require(start <= FPS * 180, "全長180秒以内で指定してください。")
    for m in plan["markers"]:
        integer(m, 0, start - 1, "marker")
    integer(plan.get("beat_zero", 0), 0, start - 1, "beat_zero")
    for cue in plan["cues"]:
        keys(cue, "at note")
        integer(cue["at"], 0, start - 1, "cue")
        require(
            isinstance(cue.get("note"), str) and 1 <= len(cue["note"]) <= 700, "cue に注記が必要です。"
        )
    for plate in plan["plates"]:
        validate_plate(plate, base, memo, start)
    for e in plan["fx"]:
        keys(e, "file at x y size opacity end_x end_y")
        e["_p"], dur = input_ok(base, e.get("file"), "video", memo, True)
        e["_n"] = max(1, round(dur * FPS))
        require(e["_n"] <= FPS * 8, "VFXは8秒以内にしてください。")
        integer(e["at"], 0, start - 1, "fx at")
        integer(e["size"], 28, 2048, "fx size")
        for k, maxval in [("x", W), ("y", H)]:
            number(e[k], 0, maxval, k)
            number(e.get("end_" + k, e[k]), 0, maxval, k)
        number(e.get("opacity", 1), 0, 1, "opacity")
    for a in plan["audio"]:
        keys(a, "file at in frames gain_db fade_in fade_out lead_ms pan duck role")
        require(
            a.get("role", "effect") in ("music", "voice", "effect", "ambient"),
            "role を確認してください。",
        )
        a["_p"], dur = input_ok(base, a.get("file"), "audio", memo)
        first = integer(a.get("in", 0), name="audio in")
        at = integer(a.get("at", 0), 0, start - 1, "audio at")
        remain = dur - first / FPS
        require(remain > 0.001, "音源が短すぎます " + a["file"])
        if "frames" in a:
            require(
                integer(a["frames"], 1, start) / FPS <= remain + 0.012,
                "音源の長さが足りません " + a["file"],
            )
        for k in ("fade_in", "fade_out"):
            integer(a.get(k, 0), 0, 48, k)
        number(a.get("gain_db", 0), -80, 12, "gain_db")
        number(a.get("lead_ms", 0), -5000, 5000, "lead_ms")
        number(a.get("pan", 0), -1, 1, "pan")
        length = min(remain, a.get("frames", start) / FPS)
        t0 = at / FPS - a.get("lead_ms", 0) / 1000
        require(t0 + length > 0 and t0 < start / FPS, "音が映像の範囲外です " + a["file"])
        a["_length"] = length
        ducks = a.get("duck", [])
        require(isinstance(ducks, list) and len(ducks) <= 30, "duck は30件までです。")
        for d in ducks:
            require(isinstance(d, list) and len(d) == 3, "duck は [全体のコマ,片側の幅,下げるdB] です。")
            integer(d[0], 0, start - 1, "duck at")
            integer(d[1], 1, 48, "duck width")
            number(d[2], -18, 0, "duck dB")
    number(plan.get("master_db", 0), -20, 12, "master_db")
    return start
