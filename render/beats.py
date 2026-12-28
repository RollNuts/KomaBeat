#!/usr/bin/env python3
"""Measure musical attacks, propose a constant pulse, and prepare sample-aligned shot guides."""

import argparse
import array
import json
import math
import statistics
import subprocess
import sys
import wave
from fractions import Fraction
from pathlib import Path

from common import AFILES, FPS, RATE, ff, integer, media, number, probe, require
from review import beatgrid

TICKS = 200  # 5 ms steps
SAMPLES = RATE // FPS


def novelty(source):
    args = [
        "ffmpeg",
        "-v",
        "error",
        "-nostdin",
        *media(source),
        "-t",
        "180",
        "-map",
        "0:a:0",
        "-vn",
        "-ac",
        "1",
        "-ar",
        "12000",
        "-f",
        "s16le",
        "-",
    ]
    p = subprocess.run(args, stdin=subprocess.DEVNULL, capture_output=True, timeout=180)
    require(p.returncode == 0, "音源を読み込めません。")
    data = array.array("h", p.stdout)
    if sys.byteorder != "little":
        data.byteswap()
    width = 12000 // TICKS
    size = len(data) // width
    require(size >= TICKS * 2, "2秒以上の音源を指定してください。")
    rms = []
    high = []
    last = 0
    for i in range(size):
        a = b = 0
        for val in data[width * i : width * (i + 1)]:
            a += val * val
            b += (val - last) ** 2
            last = val
        rms.append(math.sqrt(a / width))
        high.append(math.sqrt(b / width))
    curve = [0.0] * size
    for values in (rms, high):
        ref = max(1, statistics.median(values) * 0.34)
        log = [math.log1p(v / ref) for v in values]
        for i in range(4, size - 2):
            jump = max(0, (log[i] + log[i + 1]) * 0.5 - max(log[i - 4 : i - 1]) - 0.045)
            for off, weight in ((-2, 0.3), (-1, 0.71), (0, 1.0), (1, 0.71), (2, 0.3)):
                curve[i + off] += weight * min(1.5, jump)
    return curve, rms


def find_pulse(curve):
    norm = sum(v * v for v in curve)
    if norm < 1:
        return []

    def corr(d):
        return sum(u * v for u, v in zip(curve, curve[d:])) / norm

    acf = [corr(d) for d in range(0, min(402, len(curve) // 2))]
    scores = []
    for d in range(55, min(199, len(acf) // 2)):
        if acf[d] < max(acf[d - 1], acf[d + 1]):
            continue
        score = acf[d] + 0.55 * acf[2 * d]
        if d % 2 == 0:
            score += 0.12 * acf[d // 2]
        delta = acf[d - 1] - 2 * acf[d] + acf[d + 1]
        shift = 0 if abs(delta) < 1e-6 else (acf[d - 1] - acf[d + 1]) / (2 * delta)
        bpm = 60 * TICKS / (d + shift)
        scores.append((score, round(bpm, 2)))
    # A single autocorrelation peak has a 5 ms step and may track a swung note.
    # Resolve the same period across distant bars before reporting its tempo.
    refined = []
    for score, b in sorted(scores, reverse=True)[:6]:
        if score <= 0.07:
            continue
        d = 60 * TICKS / b
        estimates = []
        for beats in (4, 8, 16, 32, 64):
            if d * beats > len(curve) * 0.68:
                continue
            center = round(d * beats)
            spread = round(min(d * 0.32, max(8, beats * 2)))
            lo = max(1, center - spread)
            hi = min(len(curve) - 1, center + spread)
            best = max(range(lo, hi + 1), key=corr)
            estimates.append((best / beats, corr(best)))
        if estimates:
            strong = [v for v, quality in estimates if quality >= max(s for _, s in estimates) * 0.36]
            if strong:
                d = strong[-1]
        b = round(60 * TICKS / d, 2)
        if all(abs(x["bpm"] - b) > 0.4 for x in refined):
            refined.append(dict(bpm=b, periodicity=round(score, 3)))
    return refined[:4]


def fit(curve, bpm):
    length = TICKS * 60 / bpm
    phases = []
    for p in range(round(length)):
        at = p
        score = 0
        while at < len(curve) - 1:
            score += curve[round(at)]
            at += length
        phases.append(score)
    best = max(range(len(phases)), key=phases.__getitem__)
    if best >= len(phases) - 2:
        best = 0
    return best, round(phases[best] / max(1e-6, statistics.mean(phases)), 2)


def analyze(source, bpm=None, offset=None):
    curve, rms = novelty(source)
    candidates = find_pulse(curve)
    if bpm is None and candidates:
        bpm = candidates[0]["bpm"]
    if bpm is not None:
        number(bpm, 35, 280, "bpm")
    peak = max(rms)
    last = next((len(rms) - i for i, v in enumerate(reversed(rms)) if v > max(1.0, peak * 0.008)), 0)
    threshold = max(0.14, max(curve) * 0.21)
    peaklist = [
        i
        for i in range(2, len(curve) - 2)
        if curve[i] == max(curve[i - 2 : i + 3]) and curve[i] > threshold
    ]
    total = round(len(curve) * FPS / TICKS)
    report = dict(
        duration_s=round(len(rms) / TICKS, 3),
        trailing_quiet_s=round((len(rms) - last) / TICKS, 3),
        candidates=candidates,
        tempo_bpm=bpm,
        analysis="No reliable pulse"
        if bpm is None
        else "Constant-pulse estimate, verify downbeat by ear",
    )
    if bpm is not None:
        phase, ratio = fit(curve, bpm)
        zero = (
            round(phase * FPS / TICKS) if offset is None else integer(offset, 0, total - 1, "beat_zero")
        )
        attacks = []
        for f in beatgrid(bpm, zero, total):
            expected = round(f * TICKS / FPS)
            m = min(14, round(60 * TICKS / bpm * 0.22))
            nearby = [v for v in peaklist if abs(v - expected) <= m]
            hit = max(nearby, key=curve.__getitem__) if nearby else None
            attacks.append(
                dict(
                    frame=f,
                    attack_ms=hit * 5 if hit is not None else None,
                    delta_ms=round((hit / TICKS - f / FPS) * 1000, 2) if hit is not None else None,
                )
            )
        report.update(
            phase_ratio=ratio,
            beat_zero=zero,
            beats=attacks,
            near_attacks=sum(1 for a in attacks if a["attack_ms"] is not None),
        )
    return report


def boundaries(bpm, count, bars):
    # Keep each boundary on the nearest 24 fps frame. Never accumulate rounding errors.
    integer(count, 1, 48, "shots")
    integer(bars, 1, 16, "bars")
    number(bpm, 35, 280, "bpm")
    period = Fraction(FPS * 60 * bars * 4) / Fraction(str(bpm))
    times = [round(i * period) for i in range(count + 1)]
    require(times[-1] <= 180 * FPS, "全長が180秒を超えます。")
    require(
        all(4 * FPS <= b - a <= 30 * FPS for a, b in zip(times, times[1:])),
        "ガイドは1本4〜30秒です。小節数を変更してください。",
    )
    return times


def guides(audio, dest, bpm, count, bars, zero):
    seq = boundaries(bpm, count, bars)
    total = seq[-1]
    require(0 <= zero < total, "最初の拍が範囲外です。")
    span = float(probe(audio)["duration"])
    require(span * FPS >= total - 0.01, "曲が短すぎます。カット数か小節数を減らしてください。")
    dest.mkdir(parents=True, exist_ok=False)
    guide = dest / "guides"
    guide.mkdir()
    (dest / "clips").mkdir()
    music = dest / "score.wav"
    ff(
        *media(audio),
        "-map",
        "0:a:0",
        "-vn",
        "-map_metadata",
        "-1",
        "-af",
        f"aresample={RATE},atrim=end_sample={total * SAMPLES}",
        "-ac",
        "2",
        "-c:a",
        "pcm_s16le",
        music,
    )
    shots = []
    clips = []
    cue = []
    beats = beatgrid(bpm, zero, total)
    with wave.open(str(music), "rb") as src:
        require(src.getnframes() == total * SAMPLES, "音源の実サンプル数が不足しています。")
        for i, (lo, hi) in enumerate(zip(seq, seq[1:]), 1):
            tag = f"S{i:02}"
            duration = hi - lo
            wav = guide / (tag + ".wav")
            with wave.open(str(wav), "wb") as f:
                f.setparams(src.getparams())
                f.writeframes(src.readframes(duration * SAMPLES))
            clip = dict(id=tag, file="clips/" + tag + ".mp4", frames=duration, camera=[])
            clips.append(clip)
            local = [f - lo for f in beats if lo <= f < hi]
            shots.append(
                dict(
                    clip=tag,
                    start=lo,
                    guide="guides/" + wav.name,
                    generation_seconds=math.ceil(duration / FPS),
                    use_frames=duration,
                    beats_in_clip=local,
                    seconds=round(duration / FPS, 6),
                )
            )
            cue.append(dict(at=lo, note=tag))
    plan = dict(
        format="komabeat/1",
        name="Edit",
        fps=FPS,
        bpm=bpm,
        beat_zero=zero,
        clips=clips,
        cues=cue,
        markers=seq[:-1],
        plates=[],
        audio=[dict(file=music.name, role="music", at=0, frames=total, fade_out=3)],
    )
    for fn, obj in [("edit.json", plan), ("shots.json", shots)]:
        (dest / fn).write_text(json.dumps(obj, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return total


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("file", type=Path)
    p.add_argument("--out", type=Path, required=True)
    p.add_argument("--bpm", type=float, help="指定したテンポに実測した音の位置を照合")
    p.add_argument("--zero", type=int, help="最初の拍のコマ")
    p.add_argument("--shots", type=int, help="4拍子のガイドを作るには本数と --bpm を指定")
    p.add_argument("--bars", type=int, default=4)
    a = p.parse_args()
    src = a.file.resolve()
    require(src.is_file() and src.suffix.lower() in AFILES, "音声付きファイルが必要です。")
    require(not a.out.exists(), "保存先に新しい名前を指定してください。")
    data = analyze(src, a.bpm, a.zero)
    if a.shots is not None:
        require(a.bpm is not None, "ガイド作成には確認済みの --bpm が必要です。")
        n = guides(src, a.out, a.bpm, a.shots, a.bars, data["beat_zero"])
        print(f"{a.shots} guides / {n} frames / {n / FPS:.3f}s")
    else:
        a.out.mkdir(parents=True)
    (a.out / "beats.json").write_text(
        json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({k: v for k, v in data.items() if k != "beats"}, ensure_ascii=False))


if __name__ == "__main__":
    try:
        main()
    except (ValueError, KeyError, OSError, TypeError, OverflowError, subprocess.SubprocessError) as e:
        sys.exit("確認が必要です  " + str(e))
