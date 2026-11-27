#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""只读导出 NUT108 的 VIA 动态键位（所有层），用于刷机前备份用户布局。"""
import argparse
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from nut108_rgb import Keyboard, ROWS, COLS  # noqa: E402

# VIA 顶层命令（不是嵌套在 0x08 里的 value_id）
ID_GET_LAYER_COUNT = 0x11
ID_GET_KEYCODE = 0x04


def dump(out_path):
    kbd = Keyboard()
    try:
        r = kbd.xfer([ID_GET_LAYER_COUNT])
        layers = r[1] if r else 0
        if not layers:
            raise SystemExit("读不到层数（设备不在有线模式？）")
        print(f"layers: {layers}")
        data = {}
        for layer in range(layers):
            rows = []
            for row in range(ROWS):
                cols = []
                for col in range(COLS):
                    r = kbd.xfer([ID_GET_KEYCODE, layer, row, col])
                    cols.append(((r[4] << 8) | r[5]) if r and len(r) >= 6 else 0)
                rows.append(cols)
            data[str(layer)] = rows
            used = sum(1 for row in rows for kc in row if kc)
            print(f"  layer {layer}: {used} 个非空键位")
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump({"layers": layers, "rows": ROWS, "cols": COLS, "keymap": data},
                      f, ensure_ascii=False, indent=1)
        print("saved:", os.path.abspath(out_path))
        return 0
    finally:
        kbd.close()


def main():
    ap = argparse.ArgumentParser(description="只读导出 NUT108 全部层的动态键位（刷机前备份）")
    ap.add_argument("-o", "--out", default="nut108_keymap_backup.json", help="输出 JSON 路径")
    args = ap.parse_args()
    return dump(args.out)


if __name__ == "__main__":
    sys.exit(main())
