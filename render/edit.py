#!/usr/bin/env python3
"""KomaBeat • Render an edit list without a GUI, network or API. Python 3.9+ and FFmpeg."""

import argparse
import copy
import json
import math
import re
import shutil
import subprocess
import sys
import tempfile
import time
from fractions import Fraction
from pathlib import Path

from cache import ShotCache
from common import FPS, RATE, ff, integer, media, num, probe, require, run, sec
from plan import validate
from review import monitor_files, write_review
from video import segment


def audio(plan, n, path):
    nodes = []
    inputs = []
    count = 0
    total = n * 2000
    for a in plan["audio"]:
        start = a.get("at", 0) * 2000 - round(a.get("lead_ms", 0) * 48)
        offset = a.get("in", 0) * 2000 + max(0, -start)
        length = min(round(a["_length"] * RATE) + min(0, start), total - max(0, start))
        if length <= 0:
            continue
        pan = a.get("pan", 0)
        gl = math.sqrt(1 - pan)
        gr = math.sqrt(1 + pan)
        inputs += media(a["_p"])
        f = [
            f"[{count}:a:0]aresample=48000",
            "aformat=sample_fmts=fltp:channel_layouts=stereo",
            f"atrim=start_sample={offset}:end_sample={offset + length}",
            "asetpts=PTS-STARTPTS",
            f"pan=stereo|c0={num(gl)}*c0|c1={num(gr)}*c1",
            f"volume={num(a.get('gain_db', 0))}dB",
        ]
        fi = min(length // 2, 2000 * a.get("fade_in", 0))
        fo = min(length // 2, 2000 * a.get("fade_out", 0))
        if fi:
            f.append(f"afade=t=in:ss=0:ns={fi}")
        if fo:
            f.append(f"afade=t=out:ss={length - fo}:ns={fo}")
        if start > 0:
            f.append(f"adelay={start}S:all=1")
        if a.get("duck"):
            # Short, smooth gain dips restore space for the clap and landing.
            f.append("asetnsamples=n=480:p=0")
            for fr, radius, db in a["duck"]:
                depth = 1 - pow(10, db / 20)
                f.append(
                    f"volume='1-{num(depth * 0.5)}*(1+cos(PI*clip((t*24-{fr})/{radius},-1,1)))':eval=frame"
                )
        nodes.append(",".join(f) + f"[a{count}]")
        count += 1
    require(count > 0, "この範囲に音源がありません。")
    mix = "".join(f"[a{i}]" for i in range(count))
    nodes.append(
        mix + f"amix=inputs={count}:duration=longest:normalize=0:dropout_transition=0,"
        f"volume={num(plan.get('master_db', 0))}dB,apad=whole_len={total},atrim=end_sample={total},"
        "aresample=96000,alimiter=limit=0.62:attack=5:release=95:level=false:latency=true,"
        f"aresample=48000,apad=whole_len={total},atrim=end_sample={total},"
        f"afade=t=out:ss={max(0, total - 576)}:ns={min(total, 576)}[mix]"
    )
    ff(
        *inputs,
        "-filter_complex",
        ";".join(nodes),
        "-map",
        "[mix]",
        "-c:a",
        "pcm_s24le",
        "-ac",
        "2",
        "-ar",
        "48000",
        path,
    )


def inspect(path, n, w, h, fps=FPS):
    data = probe(path, True)
    v = data["video"]
    a = data["audio"]
    frames = int(v.get("nb_read_frames", 0))
    av = round((float(a["duration"]) - float(v["duration"])) * 1000, 3)
    offset = round((float(a.get("start_time", 0)) - float(v.get("start_time", 0))) * 1000, 3)
    require(abs(offset) <= 42, "音声と映像の開始時刻にずれがあります。")
    require(
        frames == n and Fraction(v["avg_frame_rate"]) == fps and Fraction(v["r_frame_rate"]) == fps,
        "フレーム数またはfpsの検査に失敗しました。",
    )
    require(
        abs(av) <= 42 and abs(float(v["duration"]) - n / fps) < 0.001, "音声と映像の尺が一致しません。"
    )
    require((v["width"], v["height"]) == (w, h), "画面サイズが正しくありません。")
    require(
        v["codec_name"] == "h264"
        and a["codec_name"] == "aac"
        and a["sample_rate"] == "48000"
        and a["channels"] == 2,
        "コーデックを確認してください。",
    )
    log = ff(
        *media(path),
        "-filter_complex",
        "[0:v]blackdetect=d=0.20:pix_th=0.035,freezedetect=n=-51dB:d=0.75[v];"
        "[0:a]silencedetect=noise=-55dB:d=1.0,ebur128=peak=true:framelog=verbose[a]",
        "-map",
        "[v]",
        "-map",
        "[a]",
        "-f",
        "null",
        "-",
        level="info",
        log=True,
    )

    def measure(pattern):
        vals = re.findall(pattern, log)
        return float(vals[-1]) if vals and vals[-1] != "-inf" else None

    lufs = measure(r"\bI:\s+(-?[\d.]+|-inf) LUFS")
    peak = measure(r"\bPeak:\s+(-?[\d.]+|-inf) dBFS")
    warn = []
    if lufs is None or not -22 <= lufs <= -10:
        warn.append("音量を確認")
    if peak is None or peak > -1:
        warn.append("ピークを確認")
    for tag in ("freeze_start", "black_start", "silence_start"):
        starts = re.findall(tag + r"\s*[:=]\s*([\d.]+)", log)
        if starts:
            warn.append(tag + " " + ", ".join(starts[:8]))
    return dict(
        technical_status="review" if warn else "pass",
        warning=warn,
        frames=frames,
        duration_s=round(n / fps, 5),
        fps=fps,
        size=[v["width"], v["height"]],
        video="H.264",
        video_bps=int(v.get("bit_rate", 0)),
        audio_bps=int(a.get("bit_rate", 0)),
        audio="AAC stereo 48000",
        audio_minus_video_ms=av,
        audio_start_minus_video_ms=offset,
        integrated_lufs=lufs,
        true_peak_dbtp=peak,
    )


def contact(path, marks, dest):
    count = len(marks)
    require(count and all(0 <= m for m in marks), "一覧コマを確認してください。")
    m = min(4, count)
    rows = math.ceil(count / m)
    choose = "+".join(f"eq(n,{i})" for i in marks)
    ff(
        *media(path),
        "-an",
        "-vf",
        f"select='{choose}',scale=207:368:flags=lanczos,tile={m}x{rows}:padding=3:margin=3:color=0x141d35",
        "-frames:v",
        "1",
        "-q:v",
        "2",
        dest,
    )


def smoke(path):
    # No asset, API, desktop or network connection is needed.
    ff(
        "-f",
        "lavfi",
        "-i",
        "testsrc2=s=720x1280:r=24:d=1",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=48000:cl=stereo:d=1",
        "-vf",
        "perspective=x0='(in-1)/4':eval=frame:interpolation=cubic",
        "-af",
        "alimiter=latency=true",
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-preset",
        "veryfast",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "aac",
        "-movflags",
        "+faststart",
        path,
    )
    p = probe(path, True)
    require(
        p["video"]["codec_name"] == "h264"
        and p["audio"]["codec_name"] == "aac"
        and int(p["video"]["nb_read_frames"]) == 24,
        "1秒テストに失敗しました。",
    )
    print("OK  1s / 24 frames / 720×1280 / H.264 + AAC 48kHz / " + str(path))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path, nargs="?", default=Path("edit.json"))
    parser.add_argument("--out", type=Path, default=Path("output"))
    parser.add_argument("--limit", type=int, metavar="FRAMES", help="冒頭だけ書き出すコマ数")
    parser.add_argument("--draft", action="store_true", help="確認用 360×640")
    parser.add_argument("--check", action="store_true", help="1秒の環境テストだけ実行")
    parser.add_argument("--validate", action="store_true", help="素材と編集表だけ検査")
    parser.add_argument(
        "--monitor", action="store_true", help="調整中の音を試聴できる非公開HTML。使用音源を内蔵します。"
    )
    parser.add_argument(
        "--portable", action="store_true", help="試写用の映像をHTMLに内蔵します（96MiB以内・非公開）。"
    )
    parser.add_argument("--hd", action="store_true", help="本番用 1080×1920")
    parser.add_argument(
        "--cache", type=Path, help="オンデマンドで映像カットを再利用する、作品別の非公開ディレクトリ"
    )
    args = parser.parse_args()
    require(not (args.draft and args.hd), "--hd と --draft は併用できません。")
    w, h = (1080, 1920) if args.hd else ((360, 640) if args.draft else (720, 1280))
    start = time.monotonic()
    require(sys.version_info >= (3, 9), "Python 3.9 以降が必要です。")
    for name in ("ffmpeg", "ffprobe"):
        require(shutil.which(name), f"{name} がありません。")
        print(run([name, "-version"]).splitlines()[0], flush=True)
    dest = args.out
    if args.check:
        dest.mkdir(exist_ok=False, parents=True)
        smoke(dest / "check.mp4")
        return
    data = json.loads(args.plan.read_text(encoding="utf-8-sig"))
    source = copy.deepcopy(data)
    total = validate(data, args.plan.resolve().parent)
    n = total if args.limit is None else integer(args.limit, 1, total, "limit")
    print(
        f"編集表 OK　{total}コマ / 今回 {n}コマ / VFX {len(data['fx']) + len(data['plates'])}件 / 音源 {len(data['audio'])}件",
        flush=True,
    )
    if args.validate:
        return
    dest.mkdir(exist_ok=False, parents=True)
    marks = sorted(set([0, n - 1] + [m for m in data.get("markers", []) if m < n]))
    if len(marks) <= 2:
        marks = sorted(
            set(marks + [min(n - 1, c["_start"] + 2) for c in data["clips"] if c["_start"] < n])
        )
    if len(marks) > 20:
        marks = [marks[round(i * (len(marks) - 1) / 19)] for i in range(20)]
    cache = ShotCache(args.cache) if args.cache else None
    with tempfile.TemporaryDirectory(prefix="work-", dir=dest) as tmp:
        work = Path(tmp)
        cat = []
        cuts = []
        for i, c in enumerate(data["clips"]):
            count = min(c["frames"], n - c["_start"])
            if count <= 0:
                break
            name = f"part-{i:03}.mp4"
            ncues, hit = (
                cache.render(c, count, data, work / name, w, h)
                if cache
                else (segment(c, count, data, work / name, w, h), False)
            )
            cat.extend([f"file {name}", f"duration {sec(count)}"])
            cuts.append(
                dict(
                    id=c.get("id", str(i + 1)),
                    file=c["file"],
                    start=c["_start"],
                    frames=count,
                    overlays=ncues,
                    cache_hit=hit,
                )
            )
            print(f"  {i + 1}　{c['file']}  {count}f  VFX {ncues} {'cached' if hit else ''}", flush=True)
        (work / "list.txt").write_text("\n".join(cat) + "\n", encoding="utf-8")
        audio(data, n, work / "mix.wav")
        temp = work / "verify.mp4"
        ff(
            "-f",
            "concat",
            "-safe",
            "1",
            "-i",
            work / "list.txt",
            "-i",
            work / "mix.wav",
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-map_metadata",
            "-1",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "124k",
            "-ar",
            "48000",
            "-movflags",
            "+faststart",
            temp,
        )
        report = inspect(temp, n, w, h)
        report.update(
            purpose="draft" if args.draft or args.limit is not None else "delivery_candidate",
            interpolated=False,
            original_fps=FPS,
            stage="draft" if args.draft or args.limit is not None else "master",
            cuts=cuts,
            sheet_frames=marks,
            elapsed_s=round(time.monotonic() - start, 2),
            notes="Technical tests only. Inspect anatomy, beat contact and continuity separately.",
        )
        contact(temp, marks, dest / "sheet.jpg")
        name = "draft.mp4" if args.draft or args.limit is not None else "final.mp4"
        if report["warning"]:
            name = "review.mp4"
        report["file"] = name
        (dest / "report.json").write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
        )
        preview = monitor_files(data, work, n) if args.monitor else None
        write_review(dest, report, source, work / "mix.wav", preview, temp if args.portable else None)
        temp.replace(dest / name)
    print(
        f"{dest / name}  {report['technical_status']}  {report['elapsed_s']}s  {report['integrated_lufs']} LUFS  {report['true_peak_dbtp']} dBTP"
    )
    if report["warning"]:
        print(report["warning"])
        sys.exit(2)


if __name__ == "__main__":
    try:
        main()
    except (
        OverflowError,
        OSError,
        ValueError,
        KeyError,
        TypeError,
        IndexError,
        ZeroDivisionError,
        subprocess.SubprocessError,
    ) as e:
        sys.exit("確認が必要です  " + str(e))
