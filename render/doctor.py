#!/usr/bin/env python3
"""Offline capability check. No installations, uploads, jobs or network calls."""

import argparse
import importlib.util
import json
import os
import platform
import shutil
import sys
import time
from pathlib import Path

from common import ff, probe, run


def check_environment(root):
    out = {
        "python": platform.python_version(),
        "system": platform.system(),
        "cores": os.cpu_count(),
        "free_mib": round(shutil.disk_usage(root).free / 1024 / 1024),
        "required": {},
        "optional": {},
    }
    essentials = out["required"]
    optional = out["optional"]
    essentials["python_3_9_plus"] = sys.version_info >= (3, 9)
    for cmd in ("ffmpeg", "ffprobe"):
        essentials[cmd] = bool(shutil.which(cmd))
        if essentials[cmd]:
            try:
                out[cmd] = run([cmd, "-version"]).splitlines()[0]
            except (ValueError, OSError):
                essentials[cmd] = False
    for package in ["numpy", "cv2", "ncnn"]:
        optional[package] = importlib.util.find_spec(package) is not None
    if essentials["ffmpeg"]:

        def available(kind):
            return {
                line.split()[1]
                for line in run(["ffmpeg", "-hide_banner", "-" + kind]).splitlines()
                if len(line.split()) >= 2
            }

        filters = available("filters")
        enc = available("encoders")
        need = "scale fps trim setsar settb setpts setparams format overlay blend tpad fade pan asetpts amix atrim aresample afade adelay alimiter volume blackdetect freezedetect silencedetect ebur128 tile select testsrc2 anullsrc aformat apad asetnsamples crop colorchannelmixer".split()
        out["missing_filters"] = [n for n in need if n not in filters]
        essentials["filters"] = not out["missing_filters"]
        for codec in ("libx264", "aac", "pcm_s24le", "mjpeg"):
            essentials[codec] = codec in enc
        optional.update(
            {
                n: n in filters
                for n in "perspective maskedmerge extractplanes colorkey alphaextract negate gblur colorbalance unsharp drawtext drawgrid minterpolate showwavespic pad drawbox eq split erosion lut".split()
            }
        )
    out["status"] = "ready_for_probe" if all(essentials.values()) else "missing"
    return out


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    a.out.mkdir(exist_ok=False, parents=True)
    started = time.monotonic()
    status = check_environment(a.out)
    if status["status"] == "ready_for_probe":
        try:
            target = a.out / "probe.mp4"
            vf = (
                "perspective=x0='(in-1)/4':eval=frame:interpolation=cubic,"
                if status["optional"]["perspective"]
                else ""
            )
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
                vf + "format=yuv420p",
                "-af",
                "alimiter=latency=true",
                "-c:v",
                "libx264",
                "-threads",
                "2",
                "-preset",
                "veryfast",
                "-c:a",
                "aac",
                "-b:a",
                "128k",
                "-ar",
                "48000",
                "-movflags",
                "+faststart",
                target,
            )
            d = probe(target, True)
            ok = (
                int(d["video"].get("nb_read_frames", 0)) == 24
                and d["audio"].get("sample_rate") == "48000"
            )
            status["status"] = "ok" if ok else "probe_failed"
        except (OSError, ValueError, KeyError) as err:
            status.update(status="probe_failed", error=str(err)[-600:])
    preferred = set(
        "perspective maskedmerge extractplanes colorkey alphaextract negate gblur colorbalance unsharp pad drawbox eq split erosion lut".split()
    )
    status["studio_filters"] = all(status["optional"].get(x) for x in preferred)
    status["missing_studio_filters"] = sorted(x for x in preferred if not status["optional"].get(x))
    status["neural_modules_found"] = all(status["optional"].get(x) for x in ("numpy", "cv2", "ncnn"))
    status["stage_modules_found"] = all(status["optional"].get(x) for x in ("numpy", "cv2"))
    status["elapsed_s"] = round(time.monotonic() - started, 2)
    result = json.dumps(status, indent=2, ensure_ascii=False) + "\n"
    (a.out / "doctor.json").write_text(result, encoding="utf-8")
    print(result)
    if status["status"] != "ok":
        sys.exit(1)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, KeyError) as e:
        sys.exit("確認が必要です  " + str(e))
