#!/usr/bin/env python3
"""Compare attributed post snapshots, offline. No platform login, posting or scheduling."""

import argparse
import csv
import json
import math
import re
import sys
from datetime import datetime
from pathlib import Path
from statistics import median

from common import require

KEYS = "platform account post_id published_at observed_at kind traffic length_s".split()
COUNTS = (
    "views reach follows saves shares replies profile_visits clicks inquiries orders revenue_jpy".split()
)
RATIOS = "avg_watch_s retained_3s_pct completion_pct".split()
FIELDS = KEYS + COUNTS + RATIOS + ["experiment"]
WINDOWS = {"24h": (22, 27, 24), "7d": (162, 180, 168)}
PLATFORMS = ("instagram", "tiktok", "threads")
DOMAINS = {
    "instagram": {"reel", "carousel", "image"},
    "tiktok": {"video", "carousel"},
    "threads": {"video", "text", "image", "carousel"},
}
# These are planning assumptions. Change one control after reviewing the underlying post.
POLICY = {
    "instagram": ("follows_per_1k_reach", "reach"),
    "tiktok": ("follows_per_1k_views", "views"),
    "threads": ("replies_per_1k_views", "views"),
}


def timestamp(s):
    value = datetime.fromisoformat(s.replace("Z", "+00:00"))
    require(value.utcoffset() is not None, "日時には +09:00 などの時差を付けてください。")
    return value


def parse(row):
    r = {k: (v or "").strip() for k, v in row.items()}
    require(None not in r and all(r.get(key) for key in KEYS[:-1]), "必須欄を確認してください。")
    p = r["platform"].lower()
    require(p in PLATFORMS and r["kind"] in DOMAINS[p], "platform と kind の組合せを確認してください。")
    r["platform"] = p
    for k in ("account", "post_id"):
        require(re.fullmatch(r"[\w@.-]{1,140}", r[k]) is not None, f"{k} にはIDのみ指定してください。")
    require(r["traffic"] in ("organic", "paid", "sponsored", "trial"), "traffic を確認してください。")
    start = timestamp(r["published_at"])
    end = timestamp(r["observed_at"])
    hours = (end - start).total_seconds() / 3600
    require(hours >= 0, "計測時刻が投稿時刻より前です。")
    r.update(age_h=hours, published=start, observed=end)
    for k in ["length_s", *COUNTS, *RATIOS]:
        text = r.get(k, "")
        val = None
        if text.lower() not in ("", "na", "n/a", "null", "-"):
            val = int(text) if k in COUNTS else float(text)
            require(math.isfinite(val) and 0 <= val <= 10**14, f"{k} の範囲を確認してください。")
            if k.endswith("_pct"):
                require(val <= 100, f"{k} は0〜100で指定してください。")
        r[k] = val
    if r["kind"] in ("reel", "video"):
        require(r["length_s"] and r["length_s"] > 0, "動画の length_s が必要です。")
    else:
        require(r["length_s"] is None, "動画以外の length_s は空欄です。")
    return r


def load(source):
    result = []
    with source.open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f, strict=True)
        names = reader.fieldnames or []
        require(
            len(names) == len(set(names)) and set(KEYS) <= set(names) <= set(FIELDS),
            "ヘッダーを --template に合わせてください。",
        )
        seen = set()
        constants = {}
        for n, row in enumerate(reader, 2):
            require(n < 50002, "50,000件以内で処理してください。")
            try:
                require(None not in row, "列数を確認してください。")
                d = parse(row)
                post = (d["platform"], d["account"], d["post_id"])
                key = (*post, d["observed"])
                require(key not in seen, "同じ計測が重複しています。")
                attrs = (d["published"], d["kind"], d["traffic"], d["length_s"])
                require(
                    constants.setdefault(post, attrs) == attrs,
                    "同じ投稿の公開時刻・形式・配信区分・尺が変わっています。",
                )
                result.append(d)
                seen.add(key)
            except (TypeError, ValueError, OverflowError) as e:
                raise ValueError(f"CSV {n}行目  {e}") from e
    return result


def divide(num, den, q):
    return num * q / den if num is not None and den else None


def metrics(d):
    out = {key: d[key] for key in COUNTS + RATIOS}
    for name in (
        "follows",
        "saves",
        "shares",
        "replies",
        "profile_visits",
        "clicks",
        "inquiries",
        "orders",
    ):
        out[name + "_per_1k_views"] = divide(d[name], d["views"], 1000)
    out["follows_per_1k_reach"] = divide(d["follows"], d["reach"], 1000)
    out["watch_to_length_pct"] = divide(d["avg_watch_s"], d["length_s"], 100)
    out["inquiries_per_100_clicks"] = divide(d["inquiries"], d["clicks"], 100)
    out["orders_per_100_inquiries"] = divide(d["orders"], d["inquiries"], 100)
    return out


def similar(current, peer):
    if any(current[k] != peer[k] for k in ("platform", "account", "kind", "traffic")):
        return False
    if current["length_s"] is None:
        return peer["length_s"] is None
    return abs(peer["length_s"] - current["length_s"]) <= max(1.0, current["length_s"] * 0.15) and (
        current["length_s"] > 60
    ) == (peer["length_s"] > 60)


def group(rows, period, asof):
    start, stop, center = WINDOWS[period]
    posts = {}
    for item in rows:
        if not start <= item["age_h"] <= stop or (asof and item["observed"] > asof):
            continue
        key = (item["platform"], item["account"], item["post_id"])
        old = posts.get(key)
        if not old or (abs(item["age_h"] - center), item["observed"]) < (
            abs(old["age_h"] - center),
            old["observed"],
        ):
            posts[key] = item
    return sorted(posts.values(), key=lambda d: (d["published"], d["observed"]), reverse=True)


def rounded(x):
    return round(x, 5) if isinstance(x, float) else x


def compare(d, peers):
    history = [metrics(e) for e in peers]
    result = {}
    for k, v in metrics(d).items():
        group = [h[k] for h in history if h[k] is not None]
        center = median(group) if len(group) >= 3 else None
        delta = None if center is None or v is None else v - center
        result[k] = {
            "value": rounded(v),
            "n": len(group),
            "median": rounded(center),
            "delta": rounded(delta),
        }
    return result


def plan(platform, kind, table, minimum):
    primary, den = POLICY[platform]

    def reliable(key):
        stat = table[key]
        return stat["n"] >= 3 and stat["delta"] is not None

    def low(key):
        return reliable(key) and table[key]["delta"] < 0

    def trial(key, item, goal):
        return dict(
            status="hypothesis",
            change=item,
            measure=key,
            keep_if=goal,
            note="一つの仮説です。因果関係は未確認です。比較条件と投稿前の変更点を記録してください。",
        )

    if not reliable(primary) or (table[den]["value"] or 0) < minimum:
        return dict(
            status="insufficient",
            change=None,
            measure=primary,
            keep_if=None,
            note="取得できた数値のみ記録し、条件をそろえて観測を続けてください。",
        )
    goal = "同条件で次の3本を確認。検証指標の中央値が基準を上回り、主指標が低下しなければ継続候補。"
    if platform == "threads":
        return trial(
            primary,
            "最後の問いを、次に取り上げる音の二択に絞る。"
            if low(primary)
            else "冒頭の一文を撮影中に見つけた音の描写に変える。",
            goal,
        )
    if kind in ("reel", "video"):
        if low("retained_3s_pct"):
            return trial(
                "retained_3s_pct", "冒頭1秒だけを変え、最初の音と動きの原因を同じ画面に収める。", goal
            )
        if low("completion_pct"):
            return trial(
                "completion_pct", "中盤の同じ振りの繰り返しを、同じ尺の返しの動きに差し替える。", goal
            )
        if low("shares_per_1k_views"):
            return trial("shares_per_1k_views", "終盤の一度だけ、冒頭の二音を別の動作で返す。", goal)
    if low(primary):
        return trial(primary, "投稿文の末尾だけを次回の音の予告にする。", goal)
    return trial(primary, "同じ企画の冒頭で、最初の画角だけを一段近くする。", goal)


def digest(rows, period="24h", platform=None, account=None, post=None, asof=None, minimum=200):
    entries = group(rows, period, asof)
    pool = {}
    for r in rows:
        pool.setdefault((r["platform"], r["account"]), []).append(r)
    selected = {}
    for item in entries:
        if platform and platform != item["platform"]:
            continue
        if account and item["account"] != account:
            continue
        if post and post != item["post_id"]:
            continue
        selected.setdefault((item["platform"], item["account"]), item)
    outcome = []
    for (channel, handle), item in sorted(selected.items()):
        # Keep snapshots as they would have appeared at the time of this review.
        # A newer, closer-to-24h measurement must not hide an earlier eligible one.
        eligible = [
            r
            for r in pool[channel, handle]
            if r["published"] < item["published"]
            and r["observed"] <= item["observed"]
            and similar(item, r)
        ]
        candidates = group(eligible, period, item["observed"])[:7]
        table = compare(item, candidates)
        outcome.append(
            dict(
                platform=channel,
                account=handle,
                post_id=item["post_id"],
                kind=item["kind"],
                traffic=item["traffic"],
                published_at=item["published_at"],
                observed_at=item["observed_at"],
                length_s=item["length_s"],
                age_h=round(item["age_h"], 3),
                primary=POLICY[channel][0],
                experiment=item.get("experiment", ""),
                prior_ids=[p["post_id"] for p in candidates],
                comparison=table,
                next_test=plan(channel, item["kind"], table, minimum),
            )
        )
    return dict(
        window=period,
        observed_hours=list(WINDOWS[period][:2]),
        minimum_current=minimum,
        posts=outcome,
        status="available" if outcome else "no_matching_snapshot",
        note="欠損は null。過去3本未満の指標は比較を保留。売上は投稿に帰属が確認された入力値だけを表示。広告と自然流入は別集計。",
    )


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("file", type=Path, nargs="?")
    p.add_argument("--template", type=Path, help="空の集計表を作成する")
    p.add_argument("--out", type=Path)
    p.add_argument("--window", choices=WINDOWS, default="24h")
    p.add_argument("--platform", choices=PLATFORMS)
    p.add_argument("--account")
    p.add_argument("--post", help="指定時は媒体とアカウントも指定")
    p.add_argument("--as-of", type=timestamp, help="この時点までに測った数字だけ使う。時差必須")
    p.add_argument("--minimum", type=int, default=200)
    a = p.parse_args()
    if a.template:
        require(a.file is None and a.out is None, "雛形の作成と集計は別々に実行します。")
        with a.template.open("x", encoding="utf-8-sig", newline="") as f:
            csv.writer(f).writerow(FIELDS)
        return
    require(a.file and 1 <= a.minimum <= 10**10, "CSVと正の最小件数を指定してください。")
    require(not a.post or a.account and a.platform, "--post には --platform と --account が必要です。")
    output = digest(load(a.file), a.window, a.platform, a.account, a.post, a.as_of, a.minimum)
    text = json.dumps(output, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if a.out:
        with a.out.open("x", encoding="utf-8") as f:
            f.write(text)
    for row in output["posts"]:
        if a.out:
            print(
                row["platform"], row["post_id"], row["next_test"]["change"] or row["next_test"]["note"]
            )
    if not a.out or not output["posts"]:
        print(text, end="")


if __name__ == "__main__":
    try:
        main()
    except (TypeError, ValueError, OverflowError, csv.Error, OSError) as e:
        sys.exit("確認が必要です  " + str(e))
