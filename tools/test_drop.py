#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""判定丢包方向：快速发 130 条单灯命令，看键盘实际亮起多少颗。

发 130 条在 130 ms 内完成（约 1000 包/s），远超固件 ~200 包/s 的处理能力。
如果全部收到 → 130 颗全亮（每颗不同色，彩虹扫过）。
如果大量丢弃 → 只有零星十几到几十颗亮。

这能区分：
  * 命令被丢（OUT） → 灯不更新，实际亮起的颗数远少于 130  ← 就是"运动太快会断"
  * 仅响应被丢（IN）  → 灯仍会全部亮起，只是握手超时
"""
import sys
import time

sys.path.insert(0, __file__.rsplit("\\", 1)[0].rsplit("/", 1)[0])
from nut108_stream import LOGICAL_LEDS, Device  # noqa: E402


def main():
    dev = Device()
    try:
        print("握手:", dev.probe())
        dev.enable()
        time.sleep(0.3)

        # 先清屏
        dev.fill(0, 0, 0)
        dev.flush(force=True)
        time.sleep(0.3)
        print("\n清屏完成，键盘应全黑。请观察接下来的一瞬间。\n")

        input("按回车开始：狂发 130 条单灯命令（约 130 ms）...")

        t0 = time.time()
        for i in range(LOGICAL_LEDS):
            # 每颗灯一个独立颜色（彩虹），方便格点计数
            hue = i / LOGICAL_LEDS
            r = int(255 * abs(hue * 6 % 2 - 1))
            g = int(255 * abs((hue * 6 + 4) % 6 - 3))
            g = max(0, min(255, int(255 * (1 - abs((hue * 6) % 2 - 1)))))
            dev._write([0x24, i, 1, r, g, 60])
        dt = time.time() - t0
        print(f"已发 {LOGICAL_LEDS} 条，耗时 {dt*1000:.0f} ms（{LOGICAL_LEDS/dt:.0f} 条/s）")
        print("保持 8 秒不再发包，画面就停在这里。\n")

        for i in range(8, 0, -1):
            print(f"  {i}...", end="\r", flush=True)
            time.sleep(1)
        print()
        print("=" * 56)
        print("现在请数一下键盘上实际亮起的灯珠数量：")
        print("  * 130 颗全亮（完整彩虹）  → OUT 没丢包，问题在别处")
        print("  * 只亮二三十颗、其余黑着  → 确认 OUT 丢包，就是「运动太快就断」")
        print("  * 亮的颗数不定、每次不同  → 丢包是随机的，同样确诊")
        print("=" * 56)
        input("\n看完按回车，把控制权交还固件...")
    finally:
        dev.disable()
        dev.close()
        print("已交还固件控制（键盘回到原厂灯效）")


if __name__ == "__main__":
    main()
