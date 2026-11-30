#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""录一段真实回环，把 nut108_stream.eff_audio 当前算法的每帧 21 段输出
离线跑「视觉断」判据，区分：
  * 主机推给固件的数据本身就断  → 算法问题
  * 主机数据干净但肉眼仍见断    → 固件侧（compact 3 包非原子的撕裂 / 镜像 / 硬件）

与 nut108_stream.py 的渲染公式保持逐行一致（v5 固定色相 + 凹陷填补 + 0.005 门限）。
不碰键盘，随便什么时候跑，电脑放着歌即可。
"""
import argparse
import colorsys
import math
import sys
import time

import numpy as np
import soundcard as sc

SR = 48000
BLOCK = 2048
BANDS = 21


def hsv(h, s=1.0, v=1.0):
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, max(0.0, min(1.0, s)), max(0.0, min(1.0, v)))
    return int(r * 255), int(g * 255), int(b * 255)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=15.0)
    ap.add_argument("--gain", type=float, default=1.0)
    ap.add_argument("--desat", type=float, default=0.25)
    ap.add_argument("--device", default=None)
    args = ap.parse_args()

    spk = sc.default_speaker()
    mic = sc.get_microphone(id=str(args.device or spk.name), include_loopback=True)
    freqs = np.fft.rfftfreq(BLOCK, 1 / SR)
    win = np.hanning(BLOCK)
    win_rms = float(np.sqrt((win ** 2).sum()))
    edges = np.logspace(math.log10(55), math.log10(16000), BANDS + 1)
    idx = [np.where((freqs >= edges[i]) & (freqs < edges[i + 1]))[0] for i in range(BANDS)]

    FLOOR_DB = -78.0
    range_db = 20.0 * max(args.gain, 0.2)
    ref_db = FLOOR_DB
    smoothed = np.zeros(BANDS)
    band_hue = [0.62 * (k / (BANDS - 1)) for k in range(BANDS)]

    luma_frames = []
    t_end = time.time() + args.seconds
    with mic.recorder(samplerate=SR, blocksize=BLOCK, channels=2) as rec:
        while time.time() < t_end:
            data = rec.record(numframes=BLOCK)
            mono = data.mean(axis=1)
            spec = np.abs(np.fft.rfft(mono * win)) / win_rms * 2.0
            rms = np.array([float(np.sqrt((spec[ix] ** 2).mean())) if len(ix) else 0.0 for ix in idx])
            db = 20.0 * np.log10(rms + 1e-9)

            frame_ref = float(np.percentile(db, 85))
            if frame_ref > ref_db:
                ref_db += (frame_ref - ref_db) * 0.42
            else:
                ref_db = max(frame_ref, ref_db - 0.60)
            ref_db = max(ref_db, FLOOR_DB)

            v = np.clip((db - ref_db + range_db) / range_db, 0.0, 1.0)
            v[db < FLOOR_DB] = 0.0
            vp = np.pad(v, 1, mode="edge")
            v = 0.25 * vp[:-2] + 0.5 * vp[1:-1] + 0.25 * vp[2:]
            vp = np.pad(v, 1, mode="edge")
            v = np.maximum(v, np.minimum(vp[:-2], vp[2:]) * 0.9)
            smoothed = np.maximum(v, smoothed * 0.68)

            cols = []
            for k in range(BANDS):
                vv = float(smoothed[k])
                cols.append((0, 0, 0) if vv < 0.005
                            else hsv(band_hue[k], 0.97 - 0.70 * args.desat * vv,
                                     0.06 + 0.94 * vv ** 0.8))
            luma_frames.append([0.2126 * r + 0.7152 * g + 0.0722 * b for r, g, b in cols])

    L = np.array(luma_frames)
    print(f"设备: {spk.name}   帧数={len(L)}   帧均亮度={L.mean():.0f}   峰值={L.max():.0f}")
    if L.max() < 20:
        print("⚠️ 几乎全黑：确认电脑正在放歌且走这个输出设备")
        return 2

    gap_rows = []
    for fi in range(len(L)):
        for k in range(1, BANDS - 1):
            nb = min(L[fi, k - 1], L[fi, k + 1])
            if nb > 40 and L[fi, k] < 0.35 * nb:
                gap_rows.append((fi, k))
                break
    print(f"\n主机数据本身的「视觉断」帧: {len(gap_rows)}/{len(L)} = {len(gap_rows)/len(L):.1%}"
          f"（判据：邻居亮度>40 且本段 < 0.35×较暗邻居）")

    # 断的位置分布
    if gap_rows:
        from collections import Counter
        pos = Counter(k for _, k in gap_rows)
        print("断段分布:", dict(sorted(pos.items())))
        fi, k = gap_rows[len(gap_rows) // 2]
        row = L[fi]
        bb = "".join("█" if x > 170 else "▓" if x > 85 else "░" if x > 25 else "·" if x > 4 else " " for x in row)
        print(f"示例 帧{fi} 断在段{k}：{bb}")

    # 尾部恒暗（高频段无内容）占比
    tail_dark = float((L[:, -6:] < 25).mean())
    print(f"右侧 6 段亮度<25 的时间占比: {tail_dark:.0%}")

    # 方向性台阶：回落帧里（整体亮度在降），出现「左暗右亮」的大落差
    # 判据：L[k] < 0.35*L[k+1] 且 L[k+1] > 60 且 左半区平均正在变暗
    trend = np.convolve(L.mean(axis=1), np.ones(4) / 4, mode="same")
    cliff_rows = []
    for fi in range(1, len(L) - 1):
        if trend[fi] >= trend[fi - 1]:          # 只看回落中的帧
            continue
        for k in range(1, BANDS - 2):
            if L[fi, k + 1] > 60 and L[fi, k] < 0.35 * L[fi, k + 1] and L[fi, max(0, k - 2):k].mean() < L[fi, k]:
                cliff_rows.append((fi, k))
                break
    print(f"\n回落期「左暗右亮陡坎」帧: {len(cliff_rows)}/{len(L)} = {len(cliff_rows)/len(L):.1%}")
    if cliff_rows:
        from collections import Counter
        pos = Counter(k for _, k in cliff_rows)
        print("陡坎位置分布(段号):", dict(sorted(pos.items())))
        fi, k = cliff_rows[len(cliff_rows) // 2]
        bb = "".join("█" if x > 170 else "▓" if x > 85 else "░" if x > 25 else "·" if x > 4 else " " for x in L[fi])
        print(f"示例 帧{fi} 坎在段{k}->{k+1}：{bb}")
    return 0


if __name__ == "__main__":
    sys.exit(main())