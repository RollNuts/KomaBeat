#!/usr/bin/env python3
"""Run KomaBeat's offline maintainer checks, including a clean, end-to-end render."""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def call(*command):
    print("+", *command, flush=True)
    subprocess.run(command, cwd=ROOT, check=True, timeout=1800)


def py(*args):
    call(sys.executable, *args)


def data(path):
    return json.loads(path.read_text(encoding="utf-8"))


def verify(editor):
    for name in ("node", "ffmpeg", "ffprobe"):
        if not shutil.which(name):
            raise ValueError(f"{name} missing")
    call("node", "--test", "test.cjs", "review-test.cjs")
    py("-m", "unittest", "discover", "-s", "render", "-p", "test*.py", "-v")
    with tempfile.TemporaryDirectory(prefix="kb-check-") as folder:
        d = Path(folder)
        if editor:
            call("node", "batch.cjs", "blank", d / "KomaBeat.html")
            if (d / "KomaBeat.html").read_bytes() != (ROOT / "KomaBeat.html").read_bytes():
                raise ValueError("KomaBeat.html is out of date. Rebuild the blank editor.")
        py("render/doctor.py", "--out", d / "doctor")
        if data(d / "doctor/doctor.json")["status"] != "ok":
            raise ValueError("doctor failed")
        root = d / "demo"
        py("examples/demo.py", "--out", root)
        py(
            "render/location.py",
            root / "set.json",
            root / "route.json",
            "--portraits",
            "--out",
            d / "map",
        )
        py("render/sync.py", root / "edit.json", root / "events.json", "--out", root / "aligned.json")
        for k in ["one", "two"]:
            py(
                "render/edit.py",
                root / "aligned.json",
                "--out",
                d / k,
                "--cache",
                d / "cache",
                "--portable",
                "--monitor",
            )
        result = data(d / "two/report.json")
        if (
            result["frames"] != 96
            or not all(c["cache_hit"] for c in result["cuts"])
            or result["warning"]
        ):
            raise ValueError("cache or validation failed")
        py("render/delivery.py", d / "two", "--form", d / "blank.json")
        if any(data(d / "blank.json")["checks"].values()):
            raise ValueError("delivery checklist must be empty by default")
        py("render/insights.py", "--template", d / "metrics.csv")
    print("KomaBeat checks passed. No network or publishing step.", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--skip-html-rebuild", action="store_true")
    try:
        verify(not parser.parse_args().skip_html_rebuild)
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as e:
        sys.exit(str(e))
