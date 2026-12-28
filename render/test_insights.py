"""Test fixtures use invented local IDs and counts."""

import csv
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from insights import FIELDS, digest, load, metrics, parse, timestamp


def row(n, at=24, **changes):
    day = datetime(2026, 1, 1, tzinfo=timezone(timedelta(hours=9))) + timedelta(days=n)
    r = dict(
        account="example",
        post_id=str(n),
        platform="instagram",
        published_at=day.isoformat(),
        observed_at=(day + timedelta(hours=at)).isoformat(),
        traffic="organic",
        kind="reel",
        length_s="64",
        views="1400",
        reach="1000",
        follows="8",
        avg_watch_s="32",
        completion_pct="39",
        retained_3s_pct="61",
    )
    r.update(changes)
    return r


class Insights(unittest.TestCase):
    def test_different_audiences(self):
        posts = [parse(row(i)) for i in range(5)]
        for i in range(5, 11):
            change = [
                dict(length_s="59"),
                dict(traffic="trial"),
                dict(traffic="paid"),
                dict(traffic="sponsored"),
                dict(account="guest"),
                dict(kind="carousel", length_s=""),
            ][i - 5]
            posts.append(parse(row(i, **change)))
        posts.append(parse(row(11, retained_3s_pct="45", follows="7")))
        d = digest(posts, platform="instagram", account="example")["posts"][0]
        self.assertEqual(d["prior_ids"], ["4", "3", "2", "1", "0"])
        self.assertEqual(d["comparison"][d["primary"]], dict(value=7, n=5, median=8, delta=-1))
        self.assertEqual(d["next_test"]["measure"], "retained_3s_pct")
        self.assertIsNone(d["comparison"]["orders"]["median"])

    def test_snapshots(self):
        posts = [parse(row(i)) for i in range(11)]
        posts.extend([parse(row(9, at=23, follows="220")), parse(row(9, at=165)), parse(row(10, at=17))])
        self.assertEqual(digest(posts, period="7d")["posts"][0]["post_id"], "9")
        result = digest(posts)["posts"][0]
        self.assertEqual(result["prior_ids"], ["9", "8", "7", "6", "5", "4", "3"])
        self.assertEqual(result["comparison"]["follows"]["median"], 8)
        self.assertEqual(digest(posts, post="99")["status"], "no_matching_snapshot")
        self.assertEqual(
            digest(posts, asof=timestamp("2026-01-03T00:00:00+09:00"))["posts"][0]["post_id"], "1"
        )

    def test_missing_zero_and_hypothesis(self):
        for unknown in ["", "N/A", "-", "null"]:
            d = parse(row(1, follows=unknown, reach="0", orders="0", revenue_jpy=unknown))
            r = metrics(d)
            self.assertIsNone(r["follows_per_1k_reach"])
            self.assertIsNone(r["revenue_jpy"])
            self.assertEqual(r["orders"], 0)
        for edits in (dict(follows=""), dict(reach="0"), dict(reach="145")):
            rows = [parse(row(i)) for i in range(4)] + [parse(row(6, **edits))]
            self.assertIsNone(digest(rows)["posts"][0]["next_test"]["change"])
        d = digest([parse(row(i)) for i in range(3)])["posts"][0]
        self.assertIsNone(d["comparison"]["views"]["median"])
        self.assertIsNone(d["next_test"]["change"])

    def test_no_later_metrics_in_backtest(self):
        # The next post came an hour after the first, and was reviewed after 22 h.
        # Only the earlier 22 h snapshot of the first post existed at that instant.
        one = parse(row(1, at=22, follows="5"))
        later = parse(row(1, at=24, follows="9"))
        two = parse(
            row(
                1,
                at=23,
                post_id="second",
                published_at=(one["published"] + timedelta(hours=1)).isoformat(),
                experiment="opening",
            )
        )
        result = digest([one, later, two], post="second")["posts"][0]
        self.assertEqual(result["prior_ids"], ["1"])
        self.assertEqual(result["experiment"], "opening")

    def test_platform_specific(self):
        rows = []
        for platform, kind in [("threads", "text"), ("instagram", "reel"), ("tiktok", "video")]:
            rows.extend(
                parse(
                    row(
                        i,
                        platform=platform,
                        kind=kind,
                        length_s="" if kind == "text" else "68",
                        replies="3",
                    )
                )
                for i in range(4)
            )
        self.assertEqual(
            {r["primary"] for r in digest(rows)["posts"]},
            {"replies_per_1k_views", "follows_per_1k_reach", "follows_per_1k_views"},
        )

    def test_csv(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "posts.csv"

            def write(rows):
                with path.open("w", encoding="utf-8-sig", newline="") as f:
                    w = csv.DictWriter(f, fieldnames=FIELDS)
                    w.writeheader()
                    for r in rows:
                        w.writerow(r)

            write([row(1), row(1, at=168)])
            self.assertEqual(len(load(path)), 2)
            for extra in [
                row(1),
                row(1, at=166, traffic="paid"),
                row(2, replies="-2"),
                row(3, length_s="nan"),
                row(2, at=-1),
                row(4, completion_pct="105"),
                row(5, post_id="=1*3"),
            ]:
                write([row(1), extra])
                with self.assertRaises(ValueError):
                    load(path)
            write([])
            self.assertEqual(digest(load(path))["posts"], [])


if __name__ == "__main__":
    unittest.main()
