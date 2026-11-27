#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""离线验证音频归一化算法：用合成音乐（每段独立包络）比较旧/新算法的动态范围。"""
import math

import numpy as np

SR = 48000
BLOCK = 2048
BANDS = 21
DUR = 6.0


def make_music():
    """粉红噪声 + 每段独立包络 + 高频衰减，模拟真实音乐的能量分布。"""
    rng = np.random.default_rng(7)
    n = int(SR * DUR)
    t = np.arange(n) / SR
    white = rng.standard_normal(n)
    X = np.fft.rfft(white)
    f = np.fft.rfftfreq(n, 1 / SR)
    X[1:] /= np.sqrt(f[1:])              # 1/f 幅度 = 粉红
    pink = np.fft.irfft(X, n)
    pink /= np.abs(pink).max()

    edges = np.logspace(math.log10(55), math.log10(16000), BANDS + 1)
    P = np.fft.rfft(pink)
    out = np.zeros(n)
    for k in range(BANDS):
        mask = (f >= edges[k]) & (f < edges[k + 1])
        band = np.fft.irfft(np.where(mask, P, 0), n)
        rate = 0.8 + 0.11 * k                       # 每段不同节奏
        env = 0.25 + 0.75 * np.abs(np.sin(2 * np.pi * rate * t + 1.7 * k))
        # 模拟音乐频谱倾斜：每段递减约 3 dB，低音最响、高音最弱
        out += band * env / (10 ** (0.10 * k))
    out /= np.abs(out).max()
    return out


def bands_of(signal, block=BLOCK):
    freqs = np.fft.rfftfreq(block, 1 / SR)
    win = np.hanning(block)
    win_rms = float(np.sqrt((win ** 2).sum()))
    edges = np.logspace(math.log10(55), math.log10(16000), BANDS + 1)
    idx = [np.where((freqs >= edges[i]) & (freqs < edges[i + 1]))[0] for i in range(BANDS)]
    rows = []
    for s in range(0, len(signal) - block, block):
        chunk = signal[s:s + block]
        spec = np.abs(np.fft.rfft(chunk * win)) / win_rms * 2.0
        rows.append([float(np.sqrt((spec[ix] ** 2).mean())) if len(ix) else 0.0 for ix in idx])
    return np.array(rows)


def old_algo(raw, gain=1.6):
    sm = np.zeros(BANDS)
    agc = 1e-3
    out = []
    for row in raw:
        level = np.log1p(row * gain)
        agc = max(agc * 0.985, float(level.max()), 1e-3)
        level = np.clip(level / agc, 0.0, 1.0)
        sm = np.maximum(level, sm * 0.70)
        out.append(sm.copy())
    return np.array(out)


def new_algo(raw, gain=1.6):
    range_db = 36.0 / max(gain, 0.2)
    peak = np.full(BANDS, -78.0)
    sm = np.zeros(BANDS)
    out = []
    for row in raw:
        db = 20 * np.log10(row + 1e-9)
        peak = np.maximum(peak - 0.35, db)
        peak = np.maximum(peak, -78.0)
        v = np.clip((db - (peak - range_db)) / range_db, 0, 1)
        v = np.clip((v - 0.10) / 0.90, 0, 1)
        v[db < -78.0] = 0.0
        v = v ** 0.75
        sm = np.maximum(v, sm * 0.62)
        out.append(sm.copy())
    return np.array(out)


def report(name, arr):
    print(f"\n{name}：每段 mean / std（std 越小 = 越像死色块）")
    for k in range(BANDS):
        c = arr[:, k]
        bar = "#" * int(round(c.std() * 100))
        print(f"  {k:2d}  mean={c.mean():4.2f}  std={c.std():.3f}  {bar}")
    print(f"  => 平均 std {arr.std(axis=0).mean():.3f}，"
          f"std<0.05 的段 {sum(arr.std(axis=0) < 0.05)}/{BANDS}")


def main():
    sig = make_music()
    raw = bands_of(sig)
    print(f"合成音乐 {DUR:.0f}s，{len(raw)} 帧，BLOCK={BLOCK}")
    report("旧算法（log1p + 全局 AGC）", old_algo(raw))
    report("新算法（每段独立峰值包络）", new_algo(raw))

    # 纯静音检查
    silent = new_algo(np.zeros((20, BANDS)))
    print(f"\n静音输入：最大亮度 {silent.max():.3f}（应为 0）")


if __name__ == "__main__":
    main()
