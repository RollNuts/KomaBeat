#!/usr/bin/env python3
"""Prepare local handoff files after independent human or operator review.

This tool never posts, requests credentials, assumes a platform account or
schedules work. Its media checks are narrower than any platform's policies.
"""

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

from cache import fingerprint
from common import ff, integer, media, probe, require
from edit import inspect
from rate import RATES

CHANNELS = ("instagram", "tiktok", "threads")
CHECKS = ("identity", "motion", "sound", "usage_rights", "disclosures", "originality", "caption")
TEXT_LIMITS = {"instagram": 2200, "tiktok": 2200, "threads": 500}
GATES = ("social", "long_original", "sponsored")


def template():
    return {
        "media_sha256": "",
        "checks": {c: None for c in CHECKS},
        "posts": [
            dict(
                platform=p,
                account="",
                caption="",
                mode="social",
                paid_partnership=False,
                ai_label="unverified",
                approval_id="",
            )
            for p in CHANNELS
        ],
    }


def review(package, sha, n, fps):
    require(
        isinstance(package, dict) and set(package) == {"media_sha256", "checks", "posts"},
        "公開前チェック表の項目が違います。",
    )
    require(package["media_sha256"] == sha, "動画が変わっています。この版の検品とチェック表が必要です。")
    flags = package["checks"]
    require(isinstance(flags, dict) and set(flags) == set(CHECKS), "検品項目を確認してください。")
    missing = [c for c in CHECKS if flags.get(c) is not True]
    require(not missing, "未確認の項目があります  " + ", ".join(missing))
    posts = package["posts"]
    require(isinstance(posts, list) and 1 <= len(posts) <= 3, "媒体を1〜3つ指定してください。")
    seen = set()
    approved = []
    for post in posts:
        require(
            isinstance(post, dict) and set(post) == set(template()["posts"][0]),
            "投稿欄を確認してください。",
        )
        p = post["platform"]
        require(p in CHANNELS and p not in seen, "媒体を重複させないでください。")
        seen.add(p)
        for k in ["account", "caption", "approval_id"]:
            require(
                isinstance(post[k], str) and post[k].strip() and "\0" not in post[k],
                f"{p} の {k} を確認してください。",
            )
        require(
            len(post["caption"]) <= TEXT_LIMITS[p]
            and len(post["account"]) <= 128
            and len(post["approval_id"]) <= 200,
            "文章またはIDが長すぎます。",
        )
        require(
            post["mode"] in GATES and type(post["paid_partnership"]) is bool,
            "掲載区分を確認してください。",
        )
        require(
            post["ai_label"] in ("required", "not_required", "already_applied"),
            "AI表示の要否を確認してください。",
        )
        if post["mode"] == "long_original":
            require(
                p == "tiktok" and n > 60 * fps and post["paid_partnership"] is False,
                "long_original は60秒を超えるTikTok向け非案件動画のみです。",
            )
        require(
            (post["mode"] == "sponsored") == post["paid_partnership"], "案件区分と提携欄が一致しません。"
        )
        approved.append(post)
    return approved


def check_media(source, report):
    require(
        report.get("technical_status") == "pass"
        and report.get("warning") == []
        and report.get("stage") == "master"
        and report.get("file") == "final.mp4",
        "完成版の再検査が必要です。",
    )
    fps = report.get("fps")
    require(type(fps) is int and fps in RATES and fps <= 60, "SNS向けには24、30、48、60fpsを使います。")
    n = integer(report.get("frames"), 3 * fps, 180 * fps, "frames")
    require(source.is_file() and not source.is_symlink(), "動画が見つかりません。")
    require(source.stat().st_size < 1_000_000_000, "動画ファイルが1GB以上です。")
    video = probe(source)["video"]
    w, h = video["width"], video["height"]
    require(
        (w, h) in [(720, 1280), (1080, 1920)] and video.get("pix_fmt") == "yuv420p",
        "縦長の投稿用MP4を指定してください。",
    )
    data = inspect(source, n, w, h, fps)
    require(data["technical_status"] == "pass", "映像と音の検査に警告があります。")
    require(
        0 < data["video_bps"] <= 25_000_000 and 0 < data["audio_bps"] <= 132000,
        "映像または音の平均ビットレートを確認してください。",
    )
    return data


def cover(source, frame, dest):
    # Content-safe full-height fit on a blurred fill. No crop to the subject.
    fg = "scale=1080:1350:force_original_aspect_ratio=decrease:flags=lanczos,setsar=1"
    bg = "scale=1080:1350:force_original_aspect_ratio=increase:flags=lanczos,crop=1080:1350,gblur=sigma=42,eq=brightness=-.14"
    ff(
        *media(source),
        "-filter_complex",
        f"[0:V:0]select='eq(n,{frame})',split=2[a][b];[a]{bg}[base];[b]{fg}[fit];[base][fit]overlay=(W-w)/2:(H-h)/2,setsar=1[c]",
        "-map",
        "[c]",
        "-an",
        "-frames:v",
        "1",
        "-q:v",
        "2",
        dest,
    )
    require(dest.is_file(), "カバーのコマを確認してください。")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path, help="書き出し済みのフォルダ")
    parser.add_argument("--form", type=Path, help="未記入のチェック表を作成")
    parser.add_argument("--approval", type=Path, help="この動画を検品した記録")
    parser.add_argument("--cover", type=int, default=0, help="入力動画のコマ番号")
    parser.add_argument("--out", type=Path)
    a = parser.parse_args()
    root = a.folder.resolve()
    require(root.is_dir(), "入力フォルダを確認してください。")
    require(
        bool(a.form) != bool(a.approval) and bool(a.out) == bool(a.approval),
        "--form または --approval と --out を指定します。",
    )
    source = root / "final.mp4"
    report = json.loads((root / "report.json").read_text(encoding="utf-8"))
    require(isinstance(report, dict), "report.json の内容を確認してください。")
    require(source.is_file() and not source.is_symlink(), "通常の final.mp4 が必要です。")
    sha = fingerprint(source)
    if a.form:
        check_media(source, report)
        doc = template()
        doc["media_sha256"] = sha
        with a.form.open("x", encoding="utf-8") as f:
            f.write(json.dumps(doc, ensure_ascii=False, indent=2) + "\n")
        print("記入待ち  " + str(a.form))
        return
    require(not a.out.exists(), "新しい保存先を指定してください。")
    entries = json.loads(a.approval.read_text(encoding="utf-8-sig"))
    posts = review(entries, sha, report.get("frames"), report.get("fps"))
    a.out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".bundle-", dir=a.out.parent) as tmp:
        folder = Path(tmp) / "package"
        folder.mkdir()
        media_file = folder / "final.mp4"
        shutil.copyfile(source, media_file)
        require(fingerprint(media_file) == sha, "検査中に映像が変わりました。")
        tech = check_media(media_file, report)
        index = integer(a.cover, 0, tech["frames"] - 1, "cover")
        cover(media_file, index, folder / "cover-4x5.jpg")
        for p in posts:
            (folder / (p["platform"] + ".txt")).write_text(p["caption"].strip() + "\n", encoding="utf-8")
        meta = dict(
            prepared_only=True,
            publication="not_performed",
            media="final.mp4",
            media_sha256=sha,
            cover_frame=index,
            checks=entries["checks"],
            tech=tech,
            posts=posts,
        )
        (folder / "handoff.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
        )
        folder.rename(a.out)
    print("投稿工程への受け渡し用。未投稿  " + str(a.out))


if __name__ == "__main__":
    try:
        main()
    except (TypeError, OSError, ValueError, KeyError, IndexError, OverflowError, ZeroDivisionError) as e:
        sys.exit("確認が必要です  " + str(e))
