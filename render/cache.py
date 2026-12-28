"""Opt-in, project-local cache for completed video shots. Audio is always mixed from scratch."""

import hashlib
import json
import shutil
import tempfile
from pathlib import Path

from common import probe, require, run
from video import segment, window


def fingerprint(path):
    with open(path, "rb") as file:
        sha = hashlib.sha256()
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            sha.update(chunk)
        return sha.hexdigest()


class ShotCache:
    def __init__(self, folder):
        self.folder = folder
        if folder.exists():
            require(
                folder.is_dir() and not folder.is_symlink(),
                "キャッシュには専用フォルダを指定してください。",
            )
        else:
            folder.mkdir(parents=True, mode=0o700)
        self.sources = {}
        self.version = [
            run(["ffmpeg", "-version"]),
            fingerprint(Path(__file__).with_name("video.py")),
            fingerprint(Path(__file__).with_name("common.py")),
            fingerprint(__file__),
        ]

    def identity(self, entry):
        p = entry["_p"]
        if p not in self.sources:
            self.sources[p] = fingerprint(p)
        return {**entry, "_p": self.sources[p]}

    def overlays(self, c, n, items):
        return [
            self.identity(e)
            for e in items
            if window(e, c["_start"], n)[1] < window(e, c["_start"], n)[2] and e.get("opacity", 1)
        ]

    def render(self, c, n, plan, path, w, h):
        fx = self.overlays(c, n, plan["fx"])
        plates = self.overlays(c, n, plan["plates"])
        obj = [self.version, self.identity(c), n, w, h, plan.get("grade", {}), fx, plates]
        key = hashlib.sha256(json.dumps(obj, sort_keys=True, allow_nan=False).encode()).hexdigest()
        cached = self.folder / (key + ".mp4")
        digest = self.folder / (key + ".sha256")
        if cached.is_file() and digest.is_file() and not cached.is_symlink() and not digest.is_symlink():
            if digest.stat().st_size == 64 and fingerprint(cached) == digest.read_text(
                encoding="ascii", errors="replace"
            ):
                stream = probe(cached)["video"]
                if stream["width"] == w and stream["height"] == h and int(stream["nb_frames"]) == n:
                    shutil.copyfile(cached, path)
                    return len(fx) + len(plates), True
        count = segment(c, n, plan, path, w, h)
        # Atomic replacement, no hard links from user media.
        with tempfile.TemporaryDirectory(dir=self.folder) as d:
            video = Path(d) / "part.mp4"
            stamp = Path(d) / "digest"
            shutil.copyfile(path, video)
            stamp.write_text(fingerprint(video), encoding="ascii")
            video.replace(cached)
            stamp.replace(digest)
        return count, False
