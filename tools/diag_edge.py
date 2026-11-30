#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""受控撕裂实验：合成"鼓点扩张 + 每帧快速回落"的边缘动画（内容零断崖），
分段对比「旧行为(逐包)」和「0x2A 原子提交」下的观感。

每段开头先全条白闪一次（通路心跳），然后跑 12s：
  ~3.3 次/秒 鼓点：亮区边缘瞬间跳向右侧，随后以 ~1.2 段/帧 的速度回落 ——
  持续制造"快退"场景（真实音乐里看到断的时刻）。

判读：
  * 只有 A 段断   -> 提交生效，撕裂源在 HID 传输窗口（已修复）
  * 两段都断同样位置 -> 撕裂与提交无关，查 flush/镜像/DMA/硬件
  * 两段都不断   -> 合成内容测不出，回到真实音乐场景抓数据
"""
import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nut108_stream import Device, SIDE_COUNT  # noqa: E402

HUE = [0.62 * (k / (SIDE_COUNT - 1)) for k in range(SIDE_COUNT)]


def hsv_local(h, s, v):
    import colorsys
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, max(0.0, min(1.0, s)), max(0.0, min(1.0, v)))
    return int(r * 255), int(g * 255), int(b * 255)


def sweep_frame(dev, pos):
    """边缘中心在 pos，±1.5 段线性渐变；亮侧满幅、暗侧纯黑。"""
    for k in range(SIDE_COUNT):
        d = (k - pos) / 1.5
        v = 1.0 if d <= -1 else (0.0 if d >= 1 else (1 - d) / 2)
        dev.set(k, *hsv_local(HUE[k], 0.9, v))


def flash_white(dev):
    for k in range(SIDE_COUNT):
        dev.set(k, 255, 255, 255)
    dev.flush(force=True)


def phase(dev, use_commit, seconds, fps=30):
    # 重发 compact(True)：把固件 atomic 标志复位回"逐包立即生效"，
    # B 段靠本阶段第一条 0x2A 再进原子模式；否则 A 段会冻在上一次提交的画面。
    dev.compact(True)
    dev.supports_commit = use_commit
    random.seed(69)          # A/B 两段动画逐帧完全相同，只差提交方式
    print(f"  >> 本段开头全条白闪（commit={use_commit}），随后是鼓点回落动画")
    flash_white(dev)
    time.sleep(0.25)
    n = int(seconds * fps)
    sent = 0
    edge = 4.0
    for f in range(n):
        if f % 9 == 0:                       # ~3.3Hz 鼓点：瞬间扩张
            edge = random.uniform(10.0, 20.0)
        else:                                # 其余帧：快速回落
            edge = max(4.0, edge - 1.2)
        sweep_frame(dev, edge)
        # 强制每帧全量 3 包：复现音乐模式的 3ms 传输窗口
        # （上一版 delta 每帧只发 ~1.4 包，根本跨不过 flush 边界，实验无效）
        sent += dev.flush(force=True)
        time.sleep(1 / fps)
    print(f"  << 本段结束：{sent} 包 (commit={use_commit})")


def main():
    dev = Device()
    print("握手:", dev.probe())
    try:
        dev.enable()
        if not dev.compact(True):
            sys.exit("固件不支持 compact")
        print("A 段 12s：旧行为（逐包，无提交）——盯住灯条中段有没有瞬断")
        phase(dev, False, 12)
        for k in range(SIDE_COUNT):
            dev.set(k, 0, 0, 0)
        dev.flush(force=True)
        print("过渡 2s")
        time.sleep(2)
        print("B 段 12s：原子提交（0x2A）——同样观察")
        phase(dev, True, 12)
        print("结束，交还")
    finally:
        dev.supports_commit = False
        dev.disable()
        dev.close()


if __name__ == "__main__":
    main()
