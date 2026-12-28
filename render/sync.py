#!/usr/bin/env python3
"""Align observed contacts with a musical grid. Works with local files and an explicit cue list."""

import argparse
import copy
import json
import sys
from pathlib import Path

from common import integer, keys, number, require
from plan import validate
from review import beatgrid


def align(plan, contacts, base):
    """Map observed source frames to output beats. Refuse to guess an unsafe speed change."""
    sheet = copy.deepcopy(plan)
    timeline = copy.deepcopy(plan)
    total = validate(timeline, base)
    keys(contacts, "events max_change")
    change = number(contacts.get("max_change", 0.15), 0, 0.30, "max_change")
    rows = contacts["events"]
    require(isinstance(rows, list) and 1 <= len(rows) <= 160, "動作は1〜160件で指定してください。")
    grid = beatgrid(plan.get("bpm"), plan.get("beat_zero", 0), total)
    anchors = {}
    ai = sheet.setdefault("audio", [])
    notes = sheet.setdefault("cues", [])
    markers = set(sheet.setdefault("markers", []))
    audit = []
    for event in rows:
        keys(event, "shot source beat offset frame note sound")
        i = integer(event["shot"], 1, len(timeline["clips"]), "shot") - 1
        c = timeline["clips"][i]
        n, take = c["frames"], c["_take"]
        require("retime" not in c, "速度指定済みのカットです。未調整の編集表から始めてください。")
        require(("beat" in event) != ("frame" in event), "beat または frame の片方を指定してください。")
        if "beat" in event:
            require(grid, "拍の指定には bpm が必要です。")
            beat = integer(event["beat"], 1, len(grid), "beat")
            t = grid[beat - 1] + integer(event.get("offset", 0), -48, 48, "offset")
        else:
            require("offset" not in event, "offset は beat と併用してください。")
            t = integer(event["frame"], 0, total - 1, "frame")
        local = integer(t - c["_start"], 0, n - 1, "カット内の目標コマ")
        observed = integer(event["source"], 0, take - 1, "source")
        anchor = anchors.setdefault(i, {0: 0, n: take})
        require(anchor.get(local, observed) == observed, "同じ時刻に異なる元コマを指定できません。")
        anchor[local] = observed
        markers.add(t)
        if "note" in event:
            notes.append(dict(at=t, note=event["note"]))
        if "sound" in event:
            sound = event["sound"]
            keys(sound, "file in frames fade_in fade_out gain_db lead_ms pan")
            ai.append(dict(sound, at=t, role="effect"))
        audit.append(dict(shot=i + 1, source=observed, frame=t, shift_frames=local - observed))
    for i, anchor in anchors.items():
        points = sorted(anchor.items())
        for (x0, y0), (x1, y1) in zip(points, points[1:]):
            rate = (y1 - y0) / (x1 - x0)
            require(
                abs(1 - rate) <= change + 1e-9,
                f"カット {i + 1} の {x0}〜{x1}コマが {rate:.3f}倍です。別テイクまたは別の拍を選んでください。",
            )
        if any(x != y for x, y in points):
            sheet["clips"][i]["retime"] = [list(p) for p in points]
    sheet["markers"] = sorted(markers)
    require(validate(copy.deepcopy(sheet), base) == total, "全体の尺が変わっています。")
    return sheet, audit


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("plan", type=Path)
    p.add_argument("contacts", type=Path)
    p.add_argument("--out", type=Path, required=True)
    a = p.parse_args()
    base = a.plan.resolve().parent
    require(
        a.out.resolve().parent == base and a.out.suffix.lower() == ".json",
        "元の編集表の隣に新しいJSONを作ってください。",
    )

    def read(path):
        return json.loads(path.read_text(encoding="utf-8-sig"))

    plan, audit = align(read(a.plan), read(a.contacts), base)
    payload = json.dumps(plan, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    with a.out.open("x", encoding="utf-8") as f:
        f.write(payload)
    print(json.dumps(audit, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    try:
        main()
    except (KeyError, TypeError, IndexError, ValueError, OSError, ZeroDivisionError, OverflowError) as e:
        sys.exit("確認が必要です  " + str(e))
