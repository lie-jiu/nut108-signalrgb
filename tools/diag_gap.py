#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""诊断侧灯条"中间断"：量化硬门限与频谱凹陷对连续性的影响。

断的定义：某段 v[k] < 0.04，但左右邻段之一 > 0.35
          —— 视觉上就是亮珠子中间夹了一颗黑珠子。
"""
import math
import sys

import numpy as np

sys.path.insert(0, __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0])
from sim_audio import BANDS, bands_of, make_music  # noqa: E402

T = 0.68          # 时间平滑：下降保留比例
SPACE = True      # 3 点空间平滑


def render(raw, gain=1.0, floor_gate=0.02, fill=0, lit=0.35, dark=0.04):
    """按主脚本的真实顺序跑一遍，返回每帧 21 段的 v 和"断"的计数。"""
    range_db = 20.0 * max(gain, 0.2)
    ref = -78.0
    sm = np.zeros(BANDS)
    out, gaps = [], 0
    gap_rows = []
    for row in raw:
        db = 20 * np.log10(row + 1e-9)
        fr = float(np.percentile(db, 85))
        if fr > ref:
            ref += (fr - ref) * 0.42
        else:
            ref = max(fr, ref - 0.60)
        ref = max(ref, -78.0)

        v = np.clip((db - ref + range_db) / range_db, 0.0, 1.0)
        v[db < -78.0] = 0.0

        if SPACE and BANDS >= 3:
            vp = np.pad(v, 1, mode="edge")
            v = 0.25 * vp[:-2] + 0.5 * vp[1:-1] + 0.25 * vp[2:]

        # 凹陷填补：只有左右都亮时，才把中间抬起来（不破坏左高右低的坡度）
        for _ in range(fill):
            vp = np.pad(v, 1, mode="edge")
            bridge = np.minimum(vp[:-2], vp[2:]) * 0.9
            v = np.maximum(v, bridge)

        sm = np.maximum(v, sm * T)

        shown = sm.copy()
        if floor_gate is not None:
            shown[shown < floor_gate] = 0.0
        out.append(sm.copy())

        # 断：黑洞两侧有亮
        for k in range(1, BANDS - 1):
            if shown[k] < dark:
                if shown[k - 1] > lit or shown[k + 1] > lit:
                    gaps += 1
                    gap_rows.append((len(out) - 1, k))
                    break
    return np.array(out), gaps, gap_rows


def dip_signal(depth_db=22.0, centers=(8, 9, 14)):
    """在 make_music 上挖几个谱凹陷，模拟真实音乐的 EQ 空洞/分频点。"""
    sig = make_music()
    n = len(sig)
    SR = 48000
    f = np.fft.rfftfreq(n, 1 / SR)
    X = np.fft.rfft(sig)
    edges = np.logspace(math.log10(55), math.log10(16000), BANDS + 1)
    for k in centers:
        g = 10 ** (-depth_db / 20.0)
        m = (f >= edges[k]) & (f < edges[k + 1])
        X[m] *= g
    return np.fft.irfft(X, n)


def main():
    cases = [
        ("基线（无凹陷）", bands_of(make_music())),
        ("凹陷 22dB @ 段 8,9,14", bands_of(dip_signal(22.0))),
        ("凹陷 30dB @ 段 8,9,14", bands_of(dip_signal(30.0))),
    ]

    variants = [
        ("当前：硬门限 0.02", dict(floor_gate=0.02, fill=0)),
        ("去门限", dict(floor_gate=None, fill=0)),
        ("去门限 + 填补 x1", dict(floor_gate=None, fill=1)),
        ("去门限 + 填补 x2", dict(floor_gate=None, fill=2)),
    ]

    for cname, raw in cases:
        print(f"\n{'=' * 62}\n{cname}   帧数={len(raw)}")
        print(f"{'方案':<20} {'断帧数':>6} {'占比':>7}  {'mean':>5} {'最左':>5} {'最右':>5}")
        for vname, kw in variants:
            a, gaps, rows = render(raw, **kw)
            m = a.mean(axis=0)
            print(f"{vname:<20} {gaps:>6} {gaps / len(raw) * 100:>6.1f}%  "
                  f"{a.mean():5.2f} {m[0]:5.2f} {m[-1]:5.2f}")

    # 看一帧真实的断长什么样
    raw = bands_of(dip_signal(22.0))
    a, gaps, rows = render(raw, floor_gate=0.02, fill=0)
    if rows:
        fi, bk = rows[len(rows) // 2]
        print(f"\n典型断帧 #{fi}，断在段 {bk}：")
        bb = "".join("█" if x > .66 else "▓" if x > .33 else "░" if x > .1 else ("·" if x > 0 else " ") for x in a[fi])
        print(f"  {bb}")
        print("  " + " ".join(f"{x:.2f}" for x in a[fi]))


if __name__ == "__main__":
    main()
