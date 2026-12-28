"""Local media access and validation helpers for KomaBeat."""

import json
import math
import subprocess
from pathlib import Path

FPS, W, H, RATE = 24, 720, 1280, 48000
VFILES = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
AFILES = VFILES | {".wav", ".mp3", ".aac", ".flac", ".m4a", ".ogg", ".opus"}


def require(cond, msg):
    if not cond:
        raise ValueError(msg)


def run(argv, limit=1800, stderr=False):
    try:
        p = subprocess.run(
            [str(x) for x in argv],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            encoding="utf-8",
            errors="replace",
            timeout=limit,
            check=False,
        )
    except subprocess.TimeoutExpired:
        raise ValueError("処理時間を超えました。未完成の映像は採用しません。")
    if p.returncode:
        raise ValueError(p.stderr.strip()[-1350:] or "コマンドが終了しました。")
    return p.stderr if stderr else p.stdout


def ff(*args, level="error", log=False):
    return run(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-v",
            level,
            "-xerror",
            "-filter_complex_threads",
            "2",
            "-filter_threads",
            "2",
            *args,
        ],
        stderr=log,
    )


def media(path):
    return [
        "-protocol_whitelist",
        "file",
        "-format_whitelist",
        "mov,matroska,webm,wav,flac,mp3,aac,ogg",
        "-threads",
        "2",
        "-i",
        path,
    ]


def probe(path, count=False):
    info = json.loads(
        run(
            [
                "ffprobe",
                "-v",
                "error",
                "-protocol_whitelist",
                "file",
                "-format_whitelist",
                "mov,matroska,webm,wav,flac,mp3,aac,ogg",
                *(["-count_frames"] if count else []),
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                path,
            ],
            600,
        )
    )
    data = {"duration": float(info.get("format", {}).get("duration") or 0)}
    for s in info["streams"]:
        kind = s["codec_type"]
        if (
            kind in ("audio", "video")
            and not s.get("disposition", {}).get("attached_pic")
            and kind not in data
        ):
            data[kind] = s
    return data


def number(x, a, b, name="value"):
    require(
        type(x) in (float, int) and math.isfinite(x) and a <= x <= b,
        f"{name} は {a}〜{b} の数値で指定してください。",
    )
    return x


def integer(x, a=0, b=FPS * 600, name="frame"):
    require(type(x) == int and a <= x <= b, f"{name} は {a}〜{b} の整数で指定してください。")
    return x


def keys(o, names):
    require(isinstance(o, dict), "JSONのオブジェクトが必要です。")
    extra = set(o) - set(names.split())
    require(not extra, "未対応のキー " + str(sorted(extra)))


def num(x):
    return format(x, ".9f").rstrip("0").rstrip(".") or "0"


def sec(f):
    return num(f / FPS)


def alpha(fmt):
    return fmt.startswith(("rgba", "argb", "bgra", "abgr", "yuva", "gbrap", "ya", "ayuv", "pal8"))


def input_ok(base, name, kind, memo, overlay=False):
    require(
        isinstance(name, str) and len(name) <= 360 and name and not Path(name).is_absolute(),
        "ファイル名は相対パスで指定してください。",
    )
    p = (base / name).resolve()
    require(base in p.parents and p.is_file(), "ファイルが見つかりません " + name)
    require(p.suffix.lower() in (VFILES if kind == "video" else AFILES), "未対応の形式 " + name)
    if p not in memo:
        memo[p] = probe(p)
    d = memo[p]
    require(kind in d, f"{kind} のトラックがありません {name}")
    s = d[kind]
    if kind == "video":
        require(0 < s["width"] * s["height"] <= 3840 * 2160, "映像の大きさを確認してください " + name)
        if overlay:
            require(alpha(s.get("pix_fmt", "")), "透過チャンネルが必要です " + name)
    length = float(s.get("duration") or d["duration"])
    require(length > 0, "尺が不明です " + name)
    return p, length
