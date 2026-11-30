#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""压测 host -> 固件 的 raw HID 带宽，定位"运动太快就断"是不是丢包。

固件侧约束：
  * RAW_EPSIZE = 32，一个报告最多带 (32-3)/3 = 9 颗灯
  * `srgb_raw_hid_rx` 在 raw_hid_receive 里执行，只在主循环被调用
  * 物理灯链 230 颗 WS2812，flush 每 16 ms 一次，内容变化时 SPI 发送阻塞 ~7 ms
  * 2026-11-30 实测：1000 包/s burst 零丢包，全量 30 fps（450 包/s）可承受

本脚本保留作带宽回归压测；"运动太快就断"已证实为帧撕裂而非丢包。
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nut108_stream import LOGICAL_LEDS, LEDS_PER_PACKET, Device  # noqa: E402

PACKETS = (LOGICAL_LEDS + LEDS_PER_PACKET - 1) // LEDS_PER_PACKET


def bench_full(dev, frames=60, fps=30):
    """模拟快速运动：每帧所有灯都变（delta 完全失效），测真实耗时。"""
    t0 = time.time()
    per = []
    for f in range(frames):
        for i in range(LOGICAL_LEDS):
            # 每帧整体相位推进，保证 100% 都变
            dev.set(i, (f * 7 + i) & 0xFF, (i * 3) & 0xFF, (f * 11) & 0xFF)
        s = time.time()
        n = dev.flush()
        per.append(time.time() - s)
        # 按目标帧率限速
        rest = 1.0 / fps - (time.time() - s)
        if rest > 0:
            time.sleep(rest)
    total = time.time() - t0
    real_fps = frames / total
    return n, per, real_fps


def bench_side_only(dev, frames=60, fps=30):
    """只推 21 颗侧灯（3 包），主键区不动。"""
    dev.fill(0, 0, 0)
    dev.flush(force=True)
    per = []
    t0 = time.time()
    for f in range(frames):
        for k in range(21):
            dev.set(109 + k, (f * 9) & 0xFF, (k * 12) & 0xFF, 0)
        s = time.time()
        dev.flush()
        per.append(time.time() - s)
        rest = 1.0 / fps - (time.time() - s)
        if rest > 0:
            time.sleep(rest)
    return per, frames / (time.time() - t0)


def stat(tag, per, fps):
    per_ms = [p * 1000 for p in per]
    per_ms.sort()
    n = len(per_ms)
    print(f"  {tag}: 中位 {per_ms[n//2]:5.2f} ms  P95 {per_ms[int(n*0.95)]:5.2f} ms  "
          f"最大 {per_ms[-1]:5.2f} ms   实际 {fps:5.1f} fps")
    over = sum(1 for p in per_ms if p > 1000 / fps)
    if over:
        print(f"        超时帧 {over}/{n} = {over/n:.0%}（发送耗时 > 帧间隔）")


def main():
    dev = Device()
    print(f"设备已连接：{LOGICAL_LEDS} 颗灯，{PACKETS} 包/全量帧\n")
    dev.probe()
    dev.enable()
    time.sleep(0.2)

    try:
        print("1) 单包基线（同一包重复发，不被 delta 跳过）")
        t0 = time.time()
        for _ in range(200):
            dev._write([0x24, 0, 9] + [10] * 27)
        dt = time.time() - t0
        print(f"   200 包耗时 {dt*1000:.0f} ms → {200/dt:.0f} 包/s，单包 {dt/200*1000:.2f} ms\n")

        print("2) 全量帧（快速运动场景，15 包/帧）")
        for fps in (30, 20, 15, 10):
            n, per, real = bench_full(dev, 60, fps)
            stat(f"目标 {fps:2d} fps", per, real)
        print()

        print("3) 只推侧灯条 21 颗（3 包/帧）")
        per, real = bench_side_only(dev, 90, 30)
        stat("目标 30 fps", per, real)

    finally:
        dev.disable()
        dev.close()
        print("\n已交还固件控制")


if __name__ == "__main__":
    main()
