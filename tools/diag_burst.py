#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""判定「burst 丢包」是真丢 OUT 包，还是渲染层问题（差分实验）。

结论（2026-11-30）：判定 A/B 均全亮，尾部探针 6/6 —— 零丢包，
旧「丢 34%/66%」为肉眼误判；快动画「断」的真凶是帧撕裂。

客观探针（不需要肉眼）：
  狂发 130 个合法单灯包后，紧跟一个非法包（led_count=10，固件必回 254 错误）
  和一个查询包。raw HID 是顺序处理的：
    * 错误响应/查询响应到了 → 处理到了 burst 尾部 → 前面的包都被消费了
    * 都没到 → 尾部被丢 → 存在静默覆盖/丢包

肉眼差分（看键盘，两个二选一判定）：
  阶段1 慢速彩虹 3s   → 基线，应全亮
  阶段2 黑屏 1s 后狂发 130 包彩虹，保持 4s → 判定A：全亮 / 不全亮
  阶段3 慢速补发同一帧彩虹，保持 4s        → 判定B：全亮 / 仍不全亮
  判读：
    A不全亮 + B全亮   → 包都应用了，burst 期间刷新/DMA 卡住（渲染问题）
    A不全亮 + B不全亮 → 包真丢了，或 DMA 永久卡死
    A全亮             → 1000 包/s 根本不丢，旧目测结论不成立

运行：uv run --with hidapi --python 3.12 python tools/diag_burst.py
"""
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nut108_stream import Device, CMD_STREAM, CMD_TOTAL_LEDS, LOGICAL_LEDS  # noqa: E402


def rainbow(i):
    hue = i / LOGICAL_LEDS
    r = int(255 * abs(hue * 6 % 2 - 1))
    g = max(0, min(255, int(255 * (1 - abs((hue * 6) % 2 - 1)))))
    b = 60
    return r, g, b


def slow_frame(dev, gap=0.005):
    for i in range(LOGICAL_LEDS):
        r, g, b = rainbow(i)
        dev._write([CMD_STREAM, i, 1, r, g, b])
        time.sleep(gap)


def black(dev):
    for s in range(0, LOGICAL_LEDS, 9):
        n = min(9, LOGICAL_LEDS - s)
        dev._write([CMD_STREAM, s, n] + [0, 0, 0] * n)


def burst(dev):
    ws = []
    for i in range(LOGICAL_LEDS):
        r, g, b = rainbow(i)
        t0 = time.perf_counter()
        dev._write([CMD_STREAM, i, 1, r, g, b])
        ws.append((time.perf_counter() - t0) * 1000)
    return ws


def drain(dev):
    while dev.dev.read(32, 5):
        pass


def probe_tail(dev):
    """burst 尾部探针：非法包应回 [0x24, 254]，查询应回 [0x27, 130]。"""
    drain(dev)
    dev._write([CMD_STREAM, 0, 10] + [0] * 27)   # 非法：count >= 10
    err = dev._request([CMD_STREAM], timeout_ms=200)
    qry = dev._request([CMD_TOTAL_LEDS], timeout_ms=200)
    return (err is not None and err[1] == 254), qry is not None


def stat(tag, ws):
    ws = sorted(ws)
    n = len(ws)
    stalls = sum(1 for w in ws if w > 2.0)
    print(f"  {tag}: 中位 {ws[n//2]:.2f} ms  P95 {ws[int(n*0.95)]:.2f} ms  "
          f"最大 {ws[-1]:.2f} ms  >2ms 阻塞 {stalls}/{n}")


def main():
    dev = Device()
    print("握手:", dev.probe())
    try:
        dev.enable()
        dev.compact(False)
        time.sleep(0.2)

        print("\n== 客观探针：3 轮 burst + 尾部错误包/查询 ==")
        for rnd in range(3):
            black(dev)
            time.sleep(0.15)
            ws = burst(dev)
            err_ok, qry_ok = probe_tail(dev)
            stat(f"轮{rnd+1} write", ws)
            print(f"      尾部错误响应: {'收到' if err_ok else '丢失'}   "
                  f"尾部查询响应: {'收到' if qry_ok else '丢失'}")

        print("\n== 肉眼差分：请按时间轴看键盘 ==")
        print("  现在起 3s：慢速彩虹（基线，应全亮）")
        slow_frame(dev)
        time.sleep(3)
        print("  黑屏 1s ...")
        black(dev)
        time.sleep(1)
        print("  >>> 判定A：狂发 130 包！看接下来 4s 是否全亮彩虹 <<<")
        burst(dev)
        time.sleep(4)
        print("  >>> 判定B：慢速补发同一帧，看接下来 4s 是否恢复全亮 <<<")
        slow_frame(dev)
        time.sleep(4)
        print("\n结束。请把 判定A / 判定B 的结果（全亮/不全亮）告诉助手。")
    finally:
        dev.disable()
        dev.close()
        print("已交还固件控制")


if __name__ == "__main__":
    main()