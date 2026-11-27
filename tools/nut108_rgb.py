#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""NUT108 逐键颜色工具 —— 走固件自带的 VIA 自定义通道，无需刷固件。

必须 USB 有线。2.4G / 蓝牙下 raw HID 响应慢一拍，VIA 会整队重试失败。

协议来源（已实测）：
  qmk_firmware/quantum/via.h        -> cmd 0x07 custom_set / 0x08 custom_get
  keyboards/leku/nut108/wls/wls.c   -> value_id 0x02 通道 / 0x03 单键 / 0x04 批量
  keyboards/leku/nut108/rgb_record/rgb_record.c

  report: 33B = [0x00(report id), 0x07, 0x00(custom ch), value_id, payload...]
  value_id 0x02  payload = ch            （切换即进入 RGBR_PLAY 并显示该通道）
  value_id 0x03  payload = ch,row,col,h,s
  value_id 0x04  payload = offH,offL,size(<=26),bytes...
  偏移 = (ch * 147 + row * 21 + col) * 2，每位置 2 字节 [S, H]
  H/S 各 8 位；V 由全局亮度统一决定；0x0000 黑，0x0101 白。

写入走 EEPROM（wear_leveling/spi_flash）：只适合静态配色。高频动画会磨损
flash 且带宽不够——那需要固件 RAM 通道，另议。
"""
import argparse
import colorsys
import json
import os
import sys
import time

import hid

VID, PID = 0x342D, 0xE554
VIA_USAGE_PAGE, VIA_USAGE = 0xFF60, 0x61

ROWS, COLS = 7, 21
CHANNELS = 4
CELLS = ROWS * COLS
CMD_SET, CMD_GET = 0x07, 0x08
CH_CUSTOM, CH_RGB_MATRIX = 0x00, 0x03
VAL_CHANNEL, VAL_HS_DATA, VAL_HS_BUFFER = 0x02, 0x03, 0x04
VAL_LIGHT_EFFECT, VAL_LIGHT_BRIGHTNESS = 0x02, 0x01

HERE = os.path.dirname(os.path.abspath(__file__))
LAYOUT_JSON = os.path.join(HERE, "nut108_keyboard.json")

NAMED = {
    "off": (0, 0, 0), "black": (0, 0, 0), "red": (255, 0, 0), "green": (0, 255, 0),
    "blue": (0, 0, 255), "yellow": (255, 255, 0), "purple": (128, 0, 255),
    "cyan": (0, 255, 255), "white": (255, 255, 255), "orange": (255, 128, 0),
    "pink": (255, 64, 128), "teal": (0, 128, 128),
}


# ---------------------------------------------------------------- color
def parse_color(text):
    t = text.strip().lower().lstrip("#")
    if t in NAMED:
        return NAMED[t]
    if len(t) == 3:
        t = "".join(c * 2 for c in t)
    if len(t) != 6:
        raise SystemExit(f"bad color: {text} (use RRGGBB or a name)")
    return tuple(int(t[i : i + 2], 16) for i in (0, 2, 4))


def rgb_to_hs(rgb):
    r, g, b = rgb
    if r == 0 and g == 0 and b == 0:
        return 0x0000
    h, s, _v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
    if s == 0:
        return 0x0101  # 固件把 H=1,S=1 解释为白，按全局亮度出光
    return ((round(h * 255) % 256) << 8) | max(1, round(s * 255))


def hs_to_rgb(hs):
    h, s = hs >> 8, hs & 0xFF
    if h == 0 and s == 0:
        return (0, 0, 0)
    if h == 1 and s == 1:
        return (255, 255, 255)
    r, g, b = colorsys.hsv_to_rgb(h / 255.0, s / 255.0, 1.0)
    return (round(r * 255), round(g * 255), round(b * 255))


# ---------------------------------------------------------------- geometry
def load_cells():
    """matrix (row,col) -> 物理坐标，只保留真正挂了 LED 的位置。

    rgb_matrix.layout 是 230 颗灯的真实映射；同一个 matrix 位置可能对应多颗
    灯珠（长条/指示灯），rgbrec_play 会给它们上同色，所以按 matrix 去重。
    """
    try:
        with open(LAYOUT_JSON, encoding="utf-8") as f:
            data = json.load(f)
        leds = data["rgb_matrix"]["layout"]
    except Exception as exc:  # noqa: BLE001
        print(f"warn: cannot read {LAYOUT_JSON}: {exc}", file=sys.stderr)
        return {}
    cells = {}
    for led in leds:
        m = led.get("matrix")
        if m:
            cells.setdefault((m[0], m[1]), (led.get("x", 0), led.get("y", 0)))
    return cells


# ---------------------------------------------------------------- transport
class Keyboard:
    def __init__(self, verbose=False):
        info = None
        for dev in hid.enumerate(VID, PID):
            if dev["usage_page"] == VIA_USAGE_PAGE and dev["usage"] == VIA_USAGE:
                info = dev
                break
        if info is None:
            raise SystemExit("NUT108 未找到：确认 USB 有线连接、且没有切到 2.4G/蓝牙")
        self.path = info["path"]
        self.dev = hid.device()
        self.dev.open_path(self.path)
        self.dev.set_nonblocking(1)
        self.verbose = verbose

    def xfer(self, payload, timeout_ms=400, expect=None):
        buf = [0x00] + list(payload)
        buf += [0x00] * (33 - len(buf))
        self.dev.write(buf[:33])
        want = expect if expect is not None else payload[0]
        deadline = time.time() + timeout_ms / 1000.0
        while time.time() < deadline:
            r = self.dev.read(32, 20)
            if r and r[0] == want:
                return bytes(r)
        if self.verbose:
            print(f"  (no reply for {payload[:3]}, payload={payload[:8]})", file=sys.stderr)
        return None

    # ---- lighting (VIA 标准 rgb_matrix 通道)
    def get_effect(self):
        r = self.xfer([CMD_GET, CH_RGB_MATRIX, VAL_LIGHT_EFFECT])
        return r[3] if r else None

    def set_effect(self, effect):
        self.xfer([CMD_SET, CH_RGB_MATRIX, VAL_LIGHT_EFFECT, effect])

    def set_brightness(self, value):
        self.xfer([CMD_SET, CH_RGB_MATRIX, VAL_LIGHT_BRIGHTNESS, max(0, min(255, value))])

    # ---- rgb_record
    def show_channel(self, ch):
        """切通道 + 进入 RGBR_PLAY，键盘立即显示该通道内容。"""
        self.xfer([CMD_SET, CH_CUSTOM, VAL_CHANNEL, ch], timeout_ms=600)

    def get_hs(self, ch, row, col):
        r = self.xfer([CMD_GET, CH_CUSTOM, VAL_HS_DATA, ch, row, col])
        if not r or r[0] == 0xFF:
            return None
        return r[6] | (r[7] << 8)

    def set_hs(self, ch, row, col, hs):
        self.xfer([CMD_SET, CH_CUSTOM, VAL_HS_DATA, ch, row, col, hs & 0xFF, hs >> 8])

    def write_cells(self, ch, mapping):
        """mapping: {(row,col): hs}；按矩阵连续块打包，每包最多 13 个位置(26B)。"""
        seq = sorted(mapping, key=lambda rc: rc[0] * COLS + rc[1])
        sent = 0
        i = 0
        while i < len(seq):
            block = [seq[i]]
            i += 1
            while i < len(seq) and len(block) < 13:
                prev = block[-1][0] * COLS + block[-1][1]
                cur = seq[i][0] * COLS + seq[i][1]
                if cur != prev + 1:
                    break
                block.append(seq[i])
                i += 1
            base = block[0][0] * COLS + block[0][1]
            offset = (ch * CELLS + base) * 2
            data = []
            for rc in block:
                hs = mapping[rc]
                data += [hs & 0xFF, hs >> 8]  # EEPROM 里低字节在前
            self.xfer(
                [CMD_SET, CH_CUSTOM, VAL_HS_BUFFER, (offset >> 8) & 0xFF, offset & 0xFF, len(data)] + data,
                timeout_ms=250,
            )
            sent += len(block)
        return sent

    def close(self):
        self.dev.close()


# ---------------------------------------------------------------- commands
def cmd_probe(kbd):
    r = kbd.xfer([0x01])
    proto = ((r[1] << 8) | r[2]) if r else None
    r = kbd.xfer([CMD_GET, CH_CUSTOM, VAL_CHANNEL])
    channels = r[3] if r else None
    print(f"protocol : {proto}")
    print(f"channels : {channels}")
    print(f"effect   : {kbd.get_effect()}")


def cmd_map(_kbd):
    cells = load_cells()
    if not cells:
        return
    print("matrix -> 物理坐标（row,col: x,y）")
    for row in range(ROWS):
        items = [f"{col}:{cells[(row, col)][0]:g},{cells[(row, col)][1]:g}" for col in range(COLS) if (row, col) in cells]
        if items:
            print(f"  r{row}: " + "  ".join(items))


def cmd_read(kbd, channel, only_colored=True):
    cells = load_cells() or {(r, c): (0, 0) for r in range(ROWS) for c in range(COLS)}
    shown = 0
    for rc in sorted(cells):
        hs = kbd.get_hs(channel, *rc)
        if hs is None:
            print("read failed (设备掉线或不在有线模式)")
            return
        if hs == 0 and only_colored:
            continue
        r, g, b = hs_to_rgb(hs)
        print(f"  ch{channel} r{rc[0]}c{rc[1]}  #{r:02X}{g:02X}{b:02X}  (hs={hs:04X})")
        shown += 1
    print(f"-- {shown} 个非黑位置")


def parse_rect(text):
    parts = [int(p) for p in text.replace(" ", "").split(",")]
    if len(parts) != 4:
        raise SystemExit("rect 格式: r1,c1,r2,c2")
    r1, c1, r2, c2 = parts
    return range(min(r1, r2), max(r1, r2) + 1), range(min(c1, c2), max(c1, c2) + 1)


def build_mapping(dimension, color):
    cells = load_cells()
    if not cells:
        cells = {(r, c): (0, 0) for r in range(ROWS) for c in range(COLS)}
    hs = rgb_to_hs(color)
    mapping = {}
    if dimension is None:
        keys = list(cells)
    else:
        kind, arg = dimension
        if kind == "rect":
            rows, cols = arg
            keys = [k for k in cells if k[0] in rows and k[1] in cols]
        elif kind == "row":
            keys = [k for k in cells if k[0] == arg]
        else:
            keys = [k for k in cells if k[1] == arg]
    for k in keys:
        mapping[k] = hs
    return mapping


def cmd_paint(kbd, args):
    if args.gradient:
        cells = load_cells() or {(r, c): (0, c) for r in range(ROWS) for c in range(COLS)}
        xs = [p[0] for p in cells.values()] or [0]
        lo, hi = min(xs), max(xs)
        mapping = {}
        for rc, (x, _y) in cells.items():
            t = 0.0 if hi == lo else (x - lo) / (hi - lo)
            h = t
            if args.gradient == "rainbow":
                rgb = colorsys.hsv_to_rgb(h, 1, 1)
            else:
                a, b = parse_color(args.color), parse_color(args.color2 or "000000")
                rgb = tuple(a[i] + (b[i] - a[i]) * t for i in range(3))
            mapping[rc] = rgb_to_hs(tuple(int(v) for v in rgb))
        n = kbd.write_cells(args.channel, mapping)
        print(f"ch{args.channel}: 渐变写入 {n} 个位置")
        return

    if not args.color:
        raise SystemExit("需要颜色，例如 FF3300 / red")
    dimension = None
    if args.rect:
        dimension = ("rect", parse_rect(args.rect))
    elif args.row is not None:
        dimension = ("row", args.row)
    elif args.col is not None:
        dimension = ("col", args.col)
    mapping = build_mapping(dimension, parse_color(args.color))
    n = kbd.write_cells(args.channel, mapping)
    print(f"ch{args.channel}: 写入 {n} 个位置 = {args.color}")


def cmd_demo(kbd, channel):
    """端到端自检：写渐变 -> 显示 -> 读回 -> 恢复原灯效。"""
    original = kbd.get_effect()
    print(f"原灯效: {original}")
    cells = load_cells()
    xs = [p[0] for p in cells.values()] or [0]
    lo, hi = min(xs), max(xs)
    mapping = {}
    for rc, (x, _y) in cells.items():
        t = 0.0 if hi == lo else (x - lo) / (hi - lo)
        rgb = colorsys.hsv_to_rgb(t, 1, 1)
        mapping[rc] = rgb_to_hs(tuple(int(v * 255) for v in rgb))
    n = kbd.write_cells(channel, mapping)
    print(f"写入 ch{channel}: {n} 个位置（彩虹横向渐变）")
    kbd.show_channel(channel)
    print("已切到 RGBR_PLAY，键盘应显示该渐变")
    time.sleep(1.0)
    sample = list(sorted(cells))[:3]
    for rc in sample:
        hs = kbd.get_hs(channel, *rc)
        r, g, b = hs_to_rgb(hs or 0)
        print(f"  读回 r{rc[0]}c{rc[1]} = #{r:02X}{g:02X}{b:02X}")
    if original is not None:
        kbd.set_effect(original)
        print(f"已恢复原灯效 {original}")


def main():
    p = argparse.ArgumentParser(description="NUT108 逐键颜色工具（VIA 自定义通道）")
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("probe")
    sub.add_parser("map")

    r = sub.add_parser("read")
    r.add_argument("-c", "--channel", type=int, default=0)
    r.add_argument("--all", action="store_true", help="连黑色位置一起打印")

    s = sub.add_parser("show")
    s.add_argument("channel", type=int)

    b = sub.add_parser("brightness")
    b.add_argument("value", type=int)

    paint = sub.add_parser("paint")
    paint.add_argument("color", nargs="?")
    paint.add_argument("--color2", help="渐变终点色")
    paint.add_argument("--gradient", choices=["rainbow", "fade"])
    paint.add_argument("--channel", type=int, default=3, help="默认写通道 3，不动 0/1/2 的原厂图案")
    paint.add_argument("--rect", help="r1,c1,r2,c2")
    paint.add_argument("--row", type=int)
    paint.add_argument("--col", type=int)

    d = sub.add_parser("demo")
    d.add_argument("--channel", type=int, default=3)

    args = p.parse_args()
    kbd = Keyboard(verbose=args.verbose)
    try:
        if args.cmd == "probe":
            cmd_probe(kbd)
        elif args.cmd == "map":
            cmd_map(kbd)
        elif args.cmd == "read":
            cmd_read(kbd, args.channel, only_colored=not args.all)
        elif args.cmd == "show":
            kbd.show_channel(args.channel)
            print(f"已切到通道 {args.channel}")
        elif args.cmd == "brightness":
            kbd.set_brightness(args.value)
            print(f"亮度 -> {args.value}")
        elif args.cmd == "paint":
            cmd_paint(kbd, args)
        elif args.cmd == "demo":
            cmd_demo(kbd, args.channel)
    finally:
        kbd.close()


if __name__ == "__main__":
    main()
