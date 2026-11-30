#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""隔离 7ms 写阻塞的触发条件：内容变化 / 锚点灯 / compact / 包数。

结论（2026-11-30）：阻塞间隔恒为 16-17ms（= RGB_MATRIX_LED_FLUSH_LIMIT），
仅当帧缓冲内容真的变化时触发（QMK ws2812_dirty 门控）；与锚点/compact 无关。

burst（130 个不同单灯包）有 ~12 次 7ms 阻塞，而 E2（500 个相同包）只有 1 次。
本脚本对比 5 种灌包模式，记录每次阻塞的时间戳与间隔，找触发因子。
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nut108_stream import Device, CMD_STREAM, LOGICAL_LEDS  # noqa: E402


def drain(dev):
    while dev.dev.read(32, 5):
        pass


def run(dev, tag, payloads):
    drain(dev)
    time.sleep(0.1)
    t_start = time.perf_counter()
    stalls = []
    total = 0.0
    for p in payloads:
        t0 = time.perf_counter()
        dev._write(p)
        dt = (time.perf_counter() - t0) * 1000
        total += dt
        if dt > 2.0:
            stalls.append(((t0 - t_start) * 1000, dt))
    gaps = [round(stalls[i+1][0] - stalls[i][0]) for i in range(len(stalls)-1)]
    print(f"  {tag}: {len(payloads)} 包 / {total:.0f}ms  阻塞 {len(stalls)} 次"
          f"  阻塞间隔(ms): {gaps[:15]}")


def main():
    dev = Device()
    print("握手:", dev.probe())
    try:
        dev.enable()
        dev.compact(False)
        time.sleep(0.2)

        same = [CMD_STREAM, 0, 9] + [10] * 27
        run(dev, "1 相同内容×500 (E2复现)", [same] * 500)

        diff = [[CMD_STREAM, i, 1, (i*7) & 0xFF, (i*3) & 0xFF, 60]
                for i in range(LOGICAL_LEDS)]
        run(dev, "2 不同单灯×130 (burst复现)", diff)

        keys = [[CMD_STREAM, i, 1, (i*7) & 0xFF, (i*3) & 0xFF, 60]
                for i in range(109)]
        run(dev, "3 不同单灯×109 仅键区", keys)

        anch = [[CMD_STREAM, 109 + (i % 21), 1, (i*9) & 0xFF, (i*5) & 0xFF, 60]
                for i in range(126)]
        run(dev, "4 锚点单灯×126 (全量模式)", anch)

        dev.compact(True)
        cdiff = [[CMD_STREAM, i % 21, 1, (i*7) & 0xFF, (i*3) & 0xFF, 60]
                 for i in range(126)]
        run(dev, "5 锚点单灯×126 (compact)", cdiff)

        dev.compact(False)
        full = []
        for s in range(0, LOGICAL_LEDS, 9):
            n = min(9, LOGICAL_LEDS - s)
            full.append([CMD_STREAM, s, n] + [(i*7) & 0xFF for i in range(n*3)])
        run(dev, "6 全量9灯包×15 循环×8", full * 8)
    finally:
        dev.disable()
        dev.close()
        print("已交还固件控制")


if __name__ == "__main__":
    main()