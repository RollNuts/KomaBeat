#!/usr/bin/env python3
"""KomaBeat. Shot-aware output rates. Originals and review metadata stay beside the input."""

import argparse
import json
import math
import subprocess
import sys
import tempfile
import time
from fractions import Fraction
from pathlib import Path

from common import VFILES, ff, integer, media, probe, require
from edit import contact, inspect

RATES = (24, 30, 48, 60, 120, 240)


def ceildiv(a, b):
    return (a + b - 1) // b


def spans(total, cuts):
    # Explicit shot boundaries are authoritative. Do not guess via image histograms.
    limits = [0] + list(cuts) + [total]
    require(2 <= len(limits) <= 49, "カットは48件以内で指定してください。")
    for a, b in zip(limits, limits[1:]):
        integer(b, a + 1, total, "cut")
    return list(zip(limits, limits[1:]))


def output_args(rate, path):
    social = rate <= 60
    return [
        "-map_metadata",
        "-1",
        "-an",
        "-c:v",
        "libx264",
        "-preset",
        "fast" if social else "veryfast",
        "-threads",
        "2",
        "-crf",
        "16" if social else "15",
        "-maxrate",
        "18M" if social else "44M",
        "-bufsize",
        "21M" if social else "48M",
        "-pix_fmt",
        "yuv420p",
        "-colorspace",
        "bt709",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-video_track_timescale",
        "24000",
        "-r",
        str(rate),
        "-g",
        str(rate * 2),
        path,
    ]


def neural(input_path, tmp, rate, src, edits, w, h, model, proxy):
    import numpy as np
    from flow import Flow

    flow = Flow(model, proxy)
    framebytes = w * h * 3
    read = [
        "ffmpeg",
        "-v",
        "error",
        "-xerror",
        "-nostdin",
        *media(input_path),
        "-map",
        "0:V:0",
        "-an",
        "-threads",
        "1",
        "-vf",
        "scale=in_color_matrix=bt709:out_range=pc,format=rgb24",
        "-pix_fmt",
        "rgb24",
        "-f",
        "rawvideo",
        "-",
    ]
    enc = [
        "ffmpeg",
        "-v",
        "error",
        "-xerror",
        "-nostdin",
        "-f",
        "rawvideo",
        "-s",
        f"{w}x{h}",
        "-pix_fmt",
        "rgb24",
        "-framerate",
        str(rate),
        "-i",
        "-",
        "-filter_threads",
        "2",
        "-vf",
        "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
        *output_args(rate, tmp),
    ]

    def get(s):
        raw = s.read(framebytes)
        require(len(raw) == framebytes, "映像が途中で途切れています。")
        return np.frombuffer(raw, dtype=np.uint8).reshape(h, w, 3)

    made = 0
    try:
        with (
            subprocess.Popen(read, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE) as decoder,
            subprocess.Popen(enc, stdin=subprocess.PIPE) as encoder,
        ):
            try:
                for cut, (start, stop) in enumerate(edits, 1):
                    a = get(decoder.stdout)
                    a0 = flow.proxy(a)
                    for k in range(start, stop):
                        if k + 1 < stop:
                            b = get(decoder.stdout)
                            b0 = flow.proxy(b)
                        for j in range(ceildiv(k * rate, src), ceildiv((k + 1) * rate, src)):
                            phase = j * src - k * rate
                            if not phase or k + 1 == stop:
                                z = a
                            else:
                                z = flow.render(a, b, a0, b0, phase / rate)
                            encoder.stdin.write(memoryview(z))
                            made += 1
                        if k + 1 < stop:
                            a, a0 = b, b0
                    print(f"  shot {cut}/{len(edits)}   {made}f", flush=True)
                require(decoder.stdout.read(1) == b"", "入力のコマ数が検査値と一致しません。")
                encoder.stdin.close()
                require(encoder.wait() == 0 and decoder.wait() == 0, "映像の変換に失敗しました。")
            finally:
                for p in [decoder, encoder]:
                    if p.poll() is None:
                        p.kill()
    finally:
        flow.close()
    return made


def optical(input_path, tmp, rate, src, edits):
    # Render each cut separately. Extra donor frames for the motion estimator
    # are held inside the current shot, never borrowed from the next shot.
    all_parts = []
    frames = 0
    for i, (s, e) in enumerate(edits):
        lo = ceildiv(s * rate, src)
        count = ceildiv(e * rate, src) - lo
        mult = src // math.gcd(s * rate, src)
        phase = (lo * src - s * rate) * mult // src
        f = f"trim=start_frame={s}:end_frame={e},setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop=4,"
        f += f"minterpolate=fps={rate * mult}:mi_mode=mci:mc_mode=aobmc:me_mode=bidir:me=epzs:vsbmc=1:scd=fdiff:scd_threshold=8"
        if mult > 1:
            f += f",select='eq(mod(n,{mult}),{phase})'"
        f += f",trim=end_frame={count},settb=1/{rate},setpts=N,format=yuv420p"
        part = tmp.parent / f"rate-{i:03d}.mp4"
        ff(*media(input_path), "-map", "0:V:0", "-vf", f, *output_args(rate, part))
        require(int(probe(part)["video"]["nb_frames"]) == count, "補間後のカット長が一致しません。")
        all_parts.extend([f"file {part.name}", f"duration {count / rate:.10f}"])
        frames += count
        print(f"  shot {i + 1}/{len(edits)}   {frames}f", flush=True)
    log = tmp.parent / "rate-list.txt"
    log.write_text("\n".join(all_parts) + "\n", encoding="utf-8")
    ff("-f", "concat", "-safe", "1", "-i", log, "-map", "0:v", "-an", "-c:v", "copy", tmp)
    return frames


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument(
        "input", type=Path, help="書き出し済みのフォルダ。単一動画のときは --cuts または --single を指定"
    )
    p.add_argument("--fps", type=int, choices=RATES, required=True)
    p.add_argument("--engine", choices=["ffmpeg", "rife", "native"], default="ffmpeg")
    p.add_argument("--model", type=Path, help="NCNN RIFE v4.6 のモデルディレクトリ")
    p.add_argument("--proxy", type=int, choices=[384, 512, 576, 640, 768, 960, 1088], default=576)
    p.add_argument("--out", type=Path, required=True)
    cut_group = p.add_mutually_exclusive_group()
    cut_group.add_argument("--cuts", nargs="+", type=int, help="先頭を除く切替コマ。元動画のコマ番号")
    cut_group.add_argument("--single", action="store_true", help="カットのない単一素材")
    a = p.parse_args()
    start = time.monotonic()
    root = a.input.resolve()
    inherited = []
    if root.is_dir():
        require(a.cuts is None and not a.single, "編集済みフォルダでは report.json の境界を使います。")
        info = json.loads((root / "report.json").read_text(encoding="utf-8"))
        require(
            isinstance(info, dict)
            and isinstance(info.get("file"), str)
            and isinstance(info.get("cuts"), list),
            "report.json の形式を確認してください。",
        )
        source = (root / info["file"]).resolve()
        require(source.parent == root, "report.json の映像ファイル名を確認してください。")
        cuts = [c["start"] for c in info["cuts"][1:]]
        inherited = info.get("warning", [])
    else:
        require(a.cuts is not None or a.single, "カット境界を指定してください。")
        info = {}
        source = root
        cuts = a.cuts or []
    require(source.is_file() and source.suffix.lower() in VFILES, "入力動画を確認してください。")
    data = probe(source)
    v = data["video"]
    require("audio" in data, "音声付き動画が必要です。")
    require(
        not any(row.get("rotation", 0) % 360 for row in v.get("side_data_list", []))
        and v.get("sample_aspect_ratio", "1:1") in ("1:1", "0:1", "N/A"),
        "正方画素で回転のない動画を指定してください。",
    )
    rate = a.fps
    src = int(Fraction(v["avg_frame_rate"]))
    require(
        src in RATES and Fraction(v["avg_frame_rate"]) == src and Fraction(v["r_frame_rate"]) == src,
        "固定フレームレートの動画を使用してください。",
    )
    total = integer(int(v.get("nb_frames", 0)), 1, 180 * src, "frames")
    w, h = v["width"], v["height"]
    require(
        w * 16 == h * 9 and w <= 1080 and w % 2 == 0 and h % 2 == 0,
        "9対16、最大1080×1920の動画が必要です。",
    )
    require(
        info.get("fps", src) == src and info.get("frames", total) == total,
        "report.json と入力動画の尺が異なります。",
    )
    if info:
        require(
            isinstance(info.get("warning"), list) and all(isinstance(x, str) for x in inherited),
            "report.json の警告欄が不正です。",
        )
        require(
            info.get("stage") in ("draft", "master")
            and info.get("technical_status") in ("pass", "review")
            and (info["technical_status"] == "pass") == (not inherited),
            "出力情報と検査結果を確認してください。",
        )
        pos = 0
        for row in info["cuts"]:
            require(row["start"] == pos, "report.json のカット境界が連続していません。")
            pos += integer(row["frames"], 1, total, "frames")
        require(pos == total, "report.json のカット合計が一致しません。")
    edits = spans(total, cuts)
    expect = ceildiv(total * rate, src)
    sound = data["audio"]
    require(
        abs(float(sound.get("duration") or data["duration"]) - total / src) <= 0.042
        and abs(float(sound.get("start_time", 0)) - float(v.get("start_time", 0))) <= 0.042,
        "元動画の音声の開始と終了を確認してください。",
    )
    require(
        (rate > src) == (a.engine != "native"),
        "高fps化には ffmpeg か rife、間引きには native を選択してください。",
    )
    require(a.engine != "ffmpeg" or min(w, h) >= 32, "FFmpeg補間には32px以上の短辺が必要です。")
    require(a.engine != "rife" or a.model, "--model が必要です。")
    require(not a.out.exists(), "新しい出力先を選んでください。")
    print(f"{src} → {rate} fps  {total} → {expect} frames  {len(edits)} shots", flush=True)
    a.out.mkdir(parents=True)
    with tempfile.TemporaryDirectory(dir=a.out, prefix="work-") as d:
        work = Path(d)
        movie = work / "image.mp4"
        if a.engine == "native":
            require(src % rate == 0, "間引きは整数比で指定してください。")
            f = f"select='not(mod(n,{src // rate}))',settb=1/{rate},setpts=N"
            ff(*media(source), "-map", "0:V:0", "-vf", f, *output_args(rate, movie))
            made = int(probe(movie)["video"]["nb_frames"])
        elif a.engine == "ffmpeg":
            made = optical(source, movie, rate, src, edits)
        else:
            made = neural(source, movie, rate, src, edits, w, h, a.model, a.proxy)
        require(made == expect, "出力コマ数が一致しません。")
        dest = work / "verify.mp4"
        # Reuse a compliant stream without adding codec delay or a lossy generation.
        duration_delta = abs(float(sound.get("duration") or data["duration"]) - total / src)
        same_audio = (
            sound.get("codec_name") == "aac"
            and sound.get("sample_rate") == "48000"
            and sound.get("channels") == 2
            and sound.get("profile") == "LC"
            and 0 < int(sound.get("bit_rate", 0)) <= 132000
            and duration_delta < 0.001
        )
        audio_args = (
            ["-c:a", "copy"]
            if same_audio
            else [
                "-af",
                f"aresample=48000,apad=whole_len={total * 48000 // src},atrim=end_sample={total * 48000 // src}",
                "-c:a",
                "aac",
                "-ar",
                "48000",
                "-ac",
                "2",
                "-b:a",
                "124k",
            ]
        )
        ff(
            *media(movie),
            *media(source),
            "-map",
            "0:V:0",
            "-map",
            "1:a:0",
            "-map_metadata",
            "-1",
            "-c:v",
            "copy",
            *audio_args,
            "-movflags",
            "+faststart",
            dest,
        )
        report = inspect(dest, expect, w, h, rate)
        report["warning"] = list(dict.fromkeys([*inherited, *report["warning"]]))
        report["technical_status"] = "review" if report["warning"] else "pass"
        report["cuts"] = [
            dict(start=ceildiv(s * rate, src), frames=ceildiv(e * rate, src) - ceildiv(s * rate, src))
            for s, e in edits
            if ceildiv(e * rate, src) > ceildiv(s * rate, src)
        ]
        surviving = [
            i for i, (s, e) in enumerate(edits) if ceildiv(e * rate, src) > ceildiv(s * rate, src)
        ]
        for row, i in zip(report["cuts"], surviving):
            row["id"] = info["cuts"][i].get("id", str(i + 1)) if info else str(i + 1)
        report["stage"] = info.get("stage", "master" if w >= 720 else "draft")
        report["source_fps"] = src
        report["audio_copied"] = same_audio
        report["original_fps"] = info.get("original_fps", info.get("source_fps", src))
        report["notes"] = (
            "Technical tests only. Check new frames for artifacts, especially across fast gestures."
        )
        report["engine"] = a.engine
        report["interpolated"] = a.engine != "native" or bool(info.get("interpolated"))
        report["purpose"] = (
            "slow_motion_master"
            if rate > 60
            else ("draft" if report["stage"] == "draft" else "delivery_candidate")
        )
        report["elapsed_s"] = round(time.monotonic() - start, 2)
        report["file"] = (
            "review.mp4"
            if report["warning"]
            else ("draft.mp4" if report["stage"] == "draft" else "final.mp4")
        )
        q = sorted(
            set(
                [0, expect - 1]
                + [
                    min(expect - 1, ceildiv(integer(q, 0, total - 1, "sheet_frames") * rate, src))
                    for q in info.get("sheet_frames", [])
                ]
            )
        )
        if len(q) <= 2:
            q = sorted(set(q + [round(i * (expect - 1) / 9) for i in range(1, 9)]))
        if len(q) > 20:
            q = [q[round(i * (len(q) - 1) / 19)] for i in range(20)]
        report["sheet_frames"] = q
        contact(dest, q, a.out / "sheet.jpg")
        (a.out / "report.json").write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n", encoding="utf-8"
        )
        dest.replace(a.out / report["file"])
    print(
        f"{report['file']}  {report['technical_status']}  {expect}f / {rate}fps  {report['elapsed_s']}s"
    )
    if report["warning"]:
        print(report["warning"])
        sys.exit(2)


if __name__ == "__main__":
    try:
        main()
    except (
        ValueError,
        KeyError,
        TypeError,
        OSError,
        OverflowError,
        ZeroDivisionError,
        ImportError,
        IndexError,
        subprocess.SubprocessError,
    ) as e:
        sys.exit("確認が必要です  " + str(e))
