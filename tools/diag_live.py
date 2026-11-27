#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""抓真实回环音频，离线回放侧灯条渲染，定位"中间断"是数值黑洞还是视觉问题。

用法：先在电脑上放首歌，然后运行本脚本（默认录 8 秒）。
"""
import argparse
import math
import sys
import time

import numpy as np
import soundcard as sc

SR = 48000
BLOCK = 2048
BANDS = 21
FLOOR_DB = -78.0


def hsv(h, s=1.0, v=1.0):
    import colorsys
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, max(0.0, min(1.0, s)), max(0.0, min(1.0, v)))
    return int(r * 255), int(g * 255), int(b * 255)


def record(seconds, device=None):
    spk = sc.default_speaker()
    dev_name = spk.name
    mic = sc.get_microphone(id=str(device or spk.name), include_loopback=True)
    freqs = np.fft.rfftfreq(BLOCK, 1 / SR)
    win = np.hanning(BLOCK)
    win_rms = float(np.sqrt((win ** 2).sum()))
    edges = np.logspace(math.log10(55), math.log10(16000), BANDS + 1)
    idx = [np.where((freqs >= edges[i]) & (freqs < edges[i + 1]))[0] for i in range(BANDS)]

    frames = int(seconds * SR / BLOCK)
    rows = []
    with mic.recorder(samplerate=SR, blocksize=BLOCK, channels=2) as rec:
        for _ in range(frames):
            data = rec.record(numframes=BLOCK)
            mono = data.mean(axis=1)
            spec = np.abs(np.fft.rfft(mono * win)) / win_rms * 2.0
            rows.append([float(np.sqrt((spec[ix] ** 2).mean())) if len(ix) else 0.0 for ix in idx])
    return np.array(rows), dev_name, idx


def render(raw, gain=1.0, space=True, fill=0, t_smooth=0.68):
    """与 nut108_stream.eff_audio 同顺序，返回每帧 21 段亮度。"""
    range_db = 20.0 * max(gain, 0.2)
    ref = FLOOR_DB
    sm = np.zeros(BANDS)
    out = []
    for row in raw:
        db = 20 * np.log10(row + 1e-9)
        fr = float(np.percentile(db, 85))
        if fr > ref:
            ref += (fr - ref) * 0.42
        else:
            ref = max(fr, ref - 0.60)
        ref = max(ref, FLOOR_DB)
        v = np.clip((db - ref + range_db) / range_db, 0.0, 1.0)
        v[db < FLOOR_DB] = 0.0
        if space:
            vp = np.pad(v, 1, mode="edge")
            v = 0.25 * vp[:-2] + 0.5 * vp[1:-1] + 0.25 * vp[2:]
        for _ in range(fill):
            vp = np.pad(v, 1, mode="edge")
            v = np.maximum(v, np.minimum(vp[:-2], vp[2:]) * 0.9)
        sm = np.maximum(v, sm * t_smooth)
        out.append(sm.copy())
    return np.array(out)


def analyse(a, gate=0.02, dark=0.04, lit=0.35):
    """返回断帧列表：中间段被切黑、但左右有亮。"""
    cases = []
    for fi in range(len(a)):
        shown = a[fi].copy()
        if gate is not None:
            shown[shown < gate] = 0.0
        for k in range(1, BANDS - 1):
            if shown[k] < dark and (shown[k - 1] > lit or shown[k + 1] > lit):
                cases.append((fi, k, shown.copy()))
                break
    return cases


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--seconds", type=float, default=8.0)
    ap.add_argument("--gain", type=float, default=1.0)
    ap.add_argument("--device", default=None)
    args = ap.parse_args()

    print(f"录音 {args.seconds:.0f}s（请确保电脑正在放歌）...", flush=True)
    raw, name, idx = record(args.seconds, args.device)
    db = 20 * np.log10(raw + 1e-9)
    print(f"设备: {name}   帧数={len(raw)}")
    print(f"整体电平: 均值 {db[db > -78].mean() if (db > -78).any() else -99:.1f} dB   "
          f"峰值 {db.max():.1f} dB")

    if db.max() < -70:
        print("\n⚠️ 全是静音，没法分析。确认有声音在放、且走的是这个输出设备。")
        return 2

    print("\n段  平均dB   P95dB   亮度mean  亮std")
    a = render(raw, gain=args.gain)
    m = a.mean(axis=0)
    for k in range(BANDS):
        bar = "#" * int(round(m[k] * 30))
        print(f"{k:2d}  {db[:,k].mean():6.1f}  {np.percentile(db[:,k],95):6.1f}   "
              f"{m[k]:8.2f}  {a[:,k].std():6.3f}  {bar}")

    def luma_of(vals):
        """按侧灯条实际渲染公式算 Rec.709 感知亮度（0-255）。"""
        out = []
        for v in vals:
            r, g, b = hsv(0.62 - 0.30 * v, 0.95 - 0.75 * v, 0.25 + 0.75 * v)
            out.append(0.2126 * r + 0.7152 * g + 0.0722 * b)
        return np.array(out)

    def report_gaps(tag, arr):
        """视觉断：中间段感知亮度 < 两侧较暗者的 35%，且两侧都可见。"""
        cnt, samples, maxdrop = 0, [], 0.0
        for fi in range(len(arr)):
            L = luma_of(arr[fi])
            d = np.abs(np.diff(arr[fi]))
            if len(d):
                maxdrop = max(maxdrop, float(d.max()))
            for k in range(1, BANDS - 1):
                nb = min(L[k - 1], L[k + 1])
                if nb > 40 and L[k] < 0.35 * nb:
                    cnt += 1
                    if len(samples) < 5:
                        samples.append((fi, k, L[k], nb, arr[fi].copy()))
                    break
        print(f"\n{tag}：视觉断帧 {cnt}/{len(arr)} = {cnt/len(arr):.1%}"
              f"   最大相邻落差 {maxdrop:.2f}")
        for fi, k, lk, nb, vals in samples:
            bb = "".join("█" if x > .66 else "▓" if x > .33 else "░" if x > .1 else ("·" if x > 0 else " ") for x in vals)
            print(f"  帧{fi:4d} 段{k:2d} 自身luma={lk:5.1f} 侧邻={nb:5.1f}  {bb}")
            print("        " + " ".join(f"{x:.2f}" for x in vals))
        return cnt

    print("\n=== 硬门限 0.02（当前配置）===")
    cases = analyse(a)
    print(f"数值黑洞（v 被切黑）：{len(cases)}/{len(a)} = {len(cases)/len(a):.1%}")
    for fi, k, shown in cases[:6]:
        rgb = hsv(0.62 - 0.30 * shown[k], 0.95 - 0.75 * shown[k], 0.25 + 0.75 * shown[k])
        bb = "".join("█" if x > .66 else "▓" if x > .33 else "░" if x > .1 else ("·" if x > 0 else " ") for x in shown)
        print(f"  帧{fi:4d} 段{k:2d} v={shown[k]:.3f} RGB={rgb}  {bb}")

    report_gaps("当前渲染", a)
    report_gaps("去门限 + 填补 x2", render(raw, gain=args.gain, fill=2))

    # 断点究竟是黑还是"深蓝看着黑"
    if cases:
        blacks = sum(1 for _, _, s in cases if s.max() < 0.01)
        print(f"\n其中整帧全黑(真静音)：{blacks} 帧；其余中间切黑的位置亮度：")
        vals = sorted(set(round(float(s[k]), 3) for _, k, s in cases))
        print("  被切掉的 v 值分布:", vals[:10])

    print("\n=== 去门限 ===")
    cases2 = analyse(a, gate=None)
    print(f"断帧：{len(cases2)}/{len(a)} = {len(cases2)/len(a):.1%}")

    print("\n=== 去门限 + 凹陷填补 x2 ===")
    a3 = render(raw, gain=args.gain, fill=2)
    cases3 = analyse(a3, gate=None)
    print(f"断帧：{len(cases3)}/{len(a)} = {len(cases3)/len(a):.1%}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
