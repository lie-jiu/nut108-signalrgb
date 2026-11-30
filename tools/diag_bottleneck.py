#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""定位 raw HID 吞吐瓶颈的黑盒实测（不改固件）。

结论（2026-11-30）：「~200 包/s 墙」不存在——1000 包/s burst 零丢包，
全量 30fps 可承受；周期成本是内容变化时 16ms flush 边界的 ~7ms SPI 阻塞，
静态内容时 QMK ws2812_dirty 门控使主循环保持 ~2ms。

假设：
  H1  ws2812 刷新阻塞主循环（SPI DMA 完成等待 / 同步发送）
  H2  厂商 housekeeping 占用主循环（接管短路后应消失）
  H3  USB 接收队列覆盖丢包（主机灌得进，固件消费慢）
  H5  厂商 wls/raw 通道本身有节拍（与主循环快慢无关）

判据：
  * 查询 0x27 的 RTT ≈ 主循环处理一圈的耗时（写→处理→回包→读）
  * A(原厂灯效) vs B(接管静态)：隔离 H2
  * B 的 RTT 地板 ≈ 6.9ms 刷新周期 → H1；≈1ms → 刷新异步，墙在 H3/H5
  * 连续灌包的单包 write 耗时：出现 NAK 背压 = 固件消费速率的 direct 读数

运行：uv run --with hidapi --python 3.12 python tools/diag_bottleneck.py
测试期间键盘灯会被接管约 15 秒，结束自动交还。
"""
import os
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nut108_stream import (  # noqa: E402
    Device, CMD_STREAM, CMD_TOTAL_LEDS, LOGICAL_LEDS, ANCHOR_COUNT,
)


def drain(dev):
    while dev.dev.read(32, 5):
        pass


def query_rtt(dev):
    t0 = time.perf_counter()
    r = dev._request([CMD_TOTAL_LEDS], timeout_ms=100)
    return (time.perf_counter() - t0) * 1000 if r else None


def report(tag, samples):
    ok = [s for s in samples if s is not None]
    lost = len(samples) - len(ok)
    if not ok:
        print(f"  {tag}: 全部超时 ({lost}/{len(samples)})")
        return
    ok.sort()
    n = len(ok)
    print(f"  {tag}: 中位 {ok[n//2]:6.2f} ms  P95 {ok[int(n*0.95)]:6.2f} ms  "
          f"最大 {ok[-1]:6.2f} ms  超时 {lost}/{len(samples)}")


def stream_frame(dev, phase, compact):
    count = ANCHOR_COUNT if compact else LOGICAL_LEDS
    idx = 0
    while idx < count:
        n = min(9, count - idx)
        payload = [CMD_STREAM, idx, n]
        for i in range(n):
            payload += [(phase * 7 + idx + i) & 0xFF, ((idx + i) * 3) & 0xFF,
                        (phase * 11) & 0xFF]
        dev._write(payload)
        idx += n


def paced_rounds(dev, rounds, fps, compact):
    """每帧推流后紧跟一个查询，按 fps 限速。返回查询 RTT 样本。"""
    samples = []
    for f in range(rounds):
        t0 = time.perf_counter()
        stream_frame(dev, f, compact)
        samples.append(query_rtt(dev))
        rest = 1.0 / fps - (time.perf_counter() - t0)
        if rest > 0:
            time.sleep(rest)
    return samples


def main():
    dev = Device()
    info = next(d for d in __import__("hid").enumerate(0x342D, 0xE554)
                if d.get("usage_page") == 0xFF60)
    print(f"设备: {info.get('product_string')!r}  path={info['path'].decode(errors='replace')}")
    p = dev.probe()
    print(f"握手: {p}\n")
    if not p:
        sys.exit("握手失败：确认有线 USB 模式")

    try:
        # ---- A: 原厂灯效（housekeeping 正常运行）
        dev.disable()
        drain(dev)
        time.sleep(0.2)
        print("A) 原厂灯效，纯查询 RTT（200 次）")
        report("RTT", [query_rtt(dev) for _ in range(200)])

        # ---- B: 接管 + 静态画面（housekeeping 被短路，无新数据）
        dev.enable()
        dev.compact(False)
        stream_frame(dev, 0, False)
        drain(dev)
        time.sleep(0.2)
        print("\nB) 接管静态，纯查询 RTT（200 次）")
        report("RTT", [query_rtt(dev) for _ in range(200)])

        # ---- E2: 连续灌包背压（B 状态下，500 包不等回复）
        print("\nE2) 接管静态，连续灌 500 包的单包 write 耗时")
        ws = []
        for _ in range(500):
            t0 = time.perf_counter()
            dev._write([CMD_STREAM, 0, 9] + [10] * 27)
            ws.append((time.perf_counter() - t0) * 1000)
        report("write", ws)
        stalls = sum(1 for w in ws if w > 2.0)
        print(f"      >2ms 的阻塞包: {stalls}/500")
        drain(dev)

        # ---- C: compact 30fps（3 包/帧 + 查询）
        dev.compact(True)
        print("\nC) compact 30fps，每帧后查询 RTT（100 帧）")
        report("RTT", paced_rounds(dev, 100, 30, True))

        # ---- D: 全量 30fps（15 包/帧 + 查询，已知超载）
        dev.compact(False)
        print("\nD) 全量 30fps，每帧后查询 RTT（100 帧）")
        report("RTT", paced_rounds(dev, 100, 30, False))

        # ---- E: 全量不限速（饱和灌包 + 查询）
        print("\nE) 全量不限速，15 包+查询 连续 100 轮")
        t0 = time.perf_counter()
        samples = paced_rounds(dev, 100, 10000, False)
        dt = time.perf_counter() - t0
        report("RTT", samples)
        print(f"      总耗时 {dt:.2f}s → {100/dt:.0f} 轮/s（每轮 16 包）")

    finally:
        dev.disable()
        dev.close()
        print("\n已交还固件控制")


if __name__ == "__main__":
    main()