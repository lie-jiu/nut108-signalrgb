#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""诊断音乐律动的频段能量分布：对比不同 FFT 窗口，并复现旧算法的归一化结果。"""
import math
import sys
import time

import numpy as np

import soundcard as sc

SR = 48000
BANDS = 21
GAIN = 1.6
SECONDS = 2.0


def loopback():
    spk = sc.default_speaker()
    return sc.get_microphone(id=str(spk.name), include_loopback=True), spk.name


def analyse(block, seconds=SECONDS):
    freqs = np.fft.rfftfreq(block, 1 / SR)
    edges = np.logspace(math.log10(35), math.log10(16000), BANDS + 1)
    idx = [np.where((freqs >= edges[i]) & (freqs < edges[i + 1]))[0] for i in range(BANDS)]
    mic, name = loopback()
    frames = int(seconds * SR / block)
    raw_hist = []
    with mic.recorder(samplerate=SR, blocksize=block, channels=2) as rec:
        for _ in range(frames):
            data = rec.record(numframes=block)
            mono = data.mean(axis=1)
            spec = np.abs(np.fft.rfft(mono * np.hanning(len(mono))))
            row = np.array([spec[ix].mean() if len(ix) else 0.0 for ix in idx])
            raw_hist.append(row)
    raw = np.array(raw_hist)                      # frames x bands
    return raw, idx, name


def old_algo(raw):
    """复现当前脚本：log1p + 全局 AGC + clip。"""
    smoothed = np.zeros(BANDS)
    agc = 1e-3
    out = []
    for row in raw:
        level = np.log1p(row * GAIN)
        m = float(level.max())
        agc = max(agc * 0.985, m, 1e-3)
        level = np.clip(level / agc, 0.0, 1.0)
        smoothed = np.maximum(level, smoothed * 0.70)
        out.append(smoothed.copy())
    return np.array(out)


def main():
    raw, idx, name = analyse(2048)
    print(f"设备: {name}   采样 {len(raw)} 帧 / 2048 samples")
    db = 20 * np.log10(raw + 1e-12)
    print("\n段  bins   平均dB   P95dB   峰值dB   原始幅度")
    for k in range(BANDS):
        print(f"{k:2d}  {len(idx[k]):3d}  {db[:,k].mean():7.1f}  "
              f"{np.percentile(db[:,k],95):7.1f}  {db[:,k].max():7.1f}  {raw[:,k].mean():9.4f}")

    norm = old_algo(raw)
    print("\n旧算法归一化后（0..1）——std 小说明该段几乎不动")
    print("段   mean    std    min    max   顶格占比")
    for k in range(BANDS):
        c = norm[:, k]
        sat = float((c > 0.97).mean())
        print(f"{k:2d}  {c.mean():5.2f}  {c.std():5.3f}  {c.min():5.2f}  {c.max():5.2f}   {sat:5.0%}")

    stuck = [k for k in range(BANDS) if norm[:, k].std() < 0.05]
    print(f"\n几乎不变化的段: {stuck}")
    print(f"平均幅度最高的 3 段: {np.argsort(-raw.mean(axis=0))[:3].tolist()}")
    print(f"平均幅度最低的 3 段: {np.argsort(raw.mean(axis=0))[:3].tolist()}")


if __name__ == "__main__":
    sys.exit(main())
