#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""NUT108 刷机助手（WB32 DFU）。

进 DFU 的方式：用 VIA 动态键位把 Esc 临时写成 QK_BOOT(0x7C00)，
按下 Esc 后走固件 process_record_user 里的 case QK_BOOT ->
bootloader_jump() -> 软复位跳 WB32 bootloader。

之所以不用 VIA 的 0x0B 命令：这个固件版本的 quantum/via.c 里
根本没有 id_bootloader_jump 分支，发了也没人接。

子命令：
    status              看当前是 app 模式还是 DFU 模式
    keyboot             仅把 Esc 改成 QK_BOOT
    restore             仅把 Esc 改回原键值
    flash               等 DFU 出现后刷入（需先 keyboot + 按 Esc）
    go                  一条龙：keyboot -> 提示按键 -> 等 DFU -> 刷 -> 恢复 Esc
    restore-keymap      把备份的 JSON 键位整份写回（5 层）
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import time

import hid

VID, PID = 0x342D, 0xE554
USAGE_PAGE, USAGE = 0xFF60, 0x61
REPORT = 32

ID_GET_PROTOCOL = 0x01
ID_DYNAMIC_KEYMAP_GET_KEYCODE = 0x04
ID_DYNAMIC_KEYMAP_SET_KEYCODE = 0x05

QK_BOOTLOADER = 0x7C00
KC_ESC = 0x0029

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)                 # 仓库根（tools 的上一层）

# wb32-dfu-updater_cli 来自 qmk/qmk_flashutils，需要单独下载：
#   https://github.com/qmk/qmk_flashutils/releases
# 查找顺序：--dfu 参数 > 环境变量 WB32_DFU > tools/ > dist/ > PATH
DFU_ENV = "WB32_DFU"
DFU_EXE = None                               # 由 resolve_dfu() 在运行时填充


def _first_file(*cands):
    for c in cands:
        if c and os.path.isfile(c):
            return c
    return None


def find_dfu(explicit=None):
    which = shutil.which("wb32-dfu-updater_cli") or shutil.which("wb32-dfu-updater_cli.exe")
    return _first_file(
        explicit,
        os.environ.get(DFU_ENV),
        os.path.join(HERE, "wb32-dfu-updater_cli.exe"),
        os.path.join(REPO, "dist", "wb32-dfu-updater_cli.exe"),
        which,
    )


def resolve_dfu(explicit=None):
    global DFU_EXE
    DFU_EXE = find_dfu(explicit)
    if not DFU_EXE:
        raise SystemExit(
            "找不到 wb32-dfu-updater_cli。\n"
            "  下载 https://github.com/qmk/qmk_flashutils/releases 后：\n"
            "    · 放进 tools/ 目录，或\n"
            "    · 设环境变量 WB32_DFU=<路径>，或\n"
            "    · 运行时加 --dfu <路径>"
        )
    return DFU_EXE


def find_bin(name):
    """固件 bin 优先找仓库内 dist/，也兼容开发目录 _build/dist。"""
    return _first_file(
        os.path.join(REPO, "dist", name),
        os.path.join(HERE, name),
        os.path.join(REPO, "_build", "dist", name),
    )


DEFAULT_BIN = find_bin("leku_nut108_signalrgb.bin")
STOCK_BIN = find_bin("leku_nut108_stock.bin")


# ---------------------------------------------------------------- raw HID
class Keyboard:
    def __init__(self, timeout_ms=400):
        info = None
        for dev in hid.enumerate(VID, PID):
            if dev["usage_page"] == USAGE_PAGE and dev["usage"] == USAGE:
                info = dev
                break
        if info is None:
            raise SystemExit("NUT108 不在 app 模式：请确认 USB 已连接（DFU 模式下无法改键）")
        self.dev = hid.device()
        self.dev.open_path(info["path"])
        self.dev.set_nonblocking(0)
        self.timeout = timeout_ms

    def close(self):
        try:
            self.dev.close()
        except Exception:
            pass

    def xfer(self, payload, expect=None):
        buf = [0x00] + list(payload)
        buf += [0x00] * (REPORT + 1 - len(buf))
        self.dev.write(buf[: REPORT + 1])
        want = payload[0] if expect is None else expect
        deadline = time.time() + self.timeout / 1000.0
        while time.time() < deadline:
            r = self.dev.read(REPORT, 20)
            if r and r[0] == want:
                return bytes(r)
        return None

    def get_keycode(self, layer, row, col):
        r = self.xfer([ID_DYNAMIC_KEYMAP_GET_KEYCODE, layer, row, col])
        return None if not r else (r[4] << 8) | r[5]

    def set_keycode(self, layer, row, col, code):
        self.xfer([ID_DYNAMIC_KEYMAP_SET_KEYCODE, layer, row, col, (code >> 8) & 0xFF, code & 0xFF])
        return self.get_keycode(layer, row, col)

    def protocol(self):
        r = self.xfer([ID_GET_PROTOCOL])
        return None if not r else (r[1] << 8) | r[2]


# ---------------------------------------------------------------- DFU
def dfu_list():
    if not DFU_EXE:
        resolve_dfu()
    p = subprocess.run([DFU_EXE, "-l"], capture_output=True, text=True, timeout=30)
    out = (p.stdout or "") + (p.stderr or "")
    return None if "Not found device" in out else out.strip()


def app_present():
    return any(
        d["usage_page"] == USAGE_PAGE and d["usage"] == USAGE
        for d in hid.enumerate(VID, PID)
    )


def wait_dfu(timeout=120, prompt=False):
    t0 = time.time()
    last = None
    while time.time() - t0 < timeout:
        info = dfu_list()
        if info:
            return info
        last = time.time() - t0
        if prompt and int(last) % 10 == 0:
            sys.stdout.write(f"\r等待 DFU... {int(last)}s / {timeout}s   请按一下 Esc 键")
            sys.stdout.flush()
        time.sleep(0.4)
    return None


def wait_app(timeout=60):
    t0 = time.time()
    while time.time() - t0 < timeout:
        if app_present():
            time.sleep(1.5)   # 等固件把 USB / EEPROM 初始化完
            return True
        time.sleep(0.3)
    return False


def do_flash(bin_path, toolbox=True):
    bin_path = bin_path or DEFAULT_BIN
    if not bin_path:
        raise SystemExit("找不到固件 bin，请用 --bin 指定（或放到 dist/ 目录）")
    if not os.path.exists(bin_path):
        raise SystemExit(f"固件不存在：{bin_path}")
    size = os.path.getsize(bin_path)
    print(f"刷入 {os.path.basename(bin_path)}  ({size} 字节)")
    cmd = [DFU_EXE]
    if toolbox:
        cmd.append("-t")          # 自动解除读保护（QMK 对 WB32 的标准流程）
    cmd += ["-R", "-D", bin_path]
    print("  " + " ".join(cmd))
    p = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
    out = ((p.stdout or "") + (p.stderr or "")).strip()
    print(out if out else "(无输出)")
    if "success" not in out.lower():
        print("⚠ 工具没有明确返回 success，请结合下面的设备状态判断")
    return out


# ---------------------------------------------------------------- 命令
def cmd_status(args):
    print("app 模式 (342D:E554) :", "在线" if app_present() else "不在")
    info = dfu_list()
    print("DFU 模式 (342D:DFA0) :", info if info else "不在")
    if app_present():
        k = Keyboard()
        try:
            print("VIA 协议版本        :", k.protocol())
            print("Esc 当前键值        :", hex(k.get_keycode(0, 0, 0) or 0))
        finally:
            k.close()
    return 0


def cmd_keyboot(args):
    k = Keyboard()
    try:
        old = k.get_keycode(0, 0, 0)
        print(f"Esc 原键值: {hex(old) if old is not None else 'None'}")
        now = k.set_keycode(0, 0, 0, QK_BOOTLOADER)
        print(f"写入 QK_BOOT 后读回: {hex(now) if now is not None else 'None'}")
        if now != QK_BOOTLOADER:
            print("⚠ 写入未生效（固件可能禁用了 dynamic keymap）")
            return 1
        print("\n现在按一下键盘上的 Esc —— 键盘会立刻进入 DFU 并断连。")
        print("进 DFU 后运行：python nut108_flash.py flash")
        return 0
    finally:
        k.close()


def cmd_restore(args):
    k = Keyboard()
    try:
        code = args.code
        now = k.set_keycode(0, 0, 0, code)
        print(f"Esc 已恢复为 {hex(code)}，读回 {hex(now) if now is not None else 'None'}")
        return 0 if now == code else 1
    finally:
        k.close()


def cmd_flash(args):
    info = dfu_list()
    if not info:
        print("当前没有 DFU 设备。先执行 keyboot 并按下 Esc，或用下面命令等待：")
        info = wait_dfu(timeout=args.timeout, prompt=True)
        print()
        if not info:
            print("超时：始终没等到 DFU 设备")
            return 1
    print("发现 DFU 设备：")
    print(info)
    do_flash(args.bin, toolbox=not args.no_toolbox)
    print("\n等待键盘以 app 模式重新枚举...")
    if wait_app(args.app_timeout):
        print("app 模式已回来")
        if args.restore_after:
            k = Keyboard()
            try:
                now = k.set_keycode(0, 0, 0, args.code)
                print(f"Esc 已恢复为 {hex(args.code)}，读回 {hex(now) if now is not None else 'None'}")
            finally:
                k.close()
        return 0
    print("⚠ 刷完后设备没有回到 app 模式，可能是固件没起来。")
    print(f"   回滚命令：python nut108_flash.py flash --bin {STOCK_BIN or "<原厂固件路径>.bin"}")
    return 1


def cmd_go(args):
    # 1) 若已在 DFU，直接刷
    if not app_present():
        info = dfu_list()
        if info:
            print("设备已在 DFU 模式，直接刷入")
            do_flash(args.bin, toolbox=not args.no_toolbox)
            if wait_app(args.app_timeout) and args.restore_after:
                k = Keyboard()
                try:
                    k.set_keycode(0, 0, 0, args.code)
                finally:
                    k.close()
            return 0
        print("既不在 app 模式也不在 DFU：请插上 USB")
        return 1

    # 2) 改键
    k = Keyboard()
    try:
        old = k.get_keycode(0, 0, 0)
        args.code = old if old is not None else KC_ESC
        print(f"Esc 原键值 {hex(args.code)}，临时改为 QK_BOOT")
        now = k.set_keycode(0, 0, 0, QK_BOOTLOADER)
        if now != QK_BOOTLOADER:
            print(f"⚠ 写键失败，读回 {hex(now) if now is not None else 'None'}")
            return 1
    finally:
        k.close()

    # 3) 等用户按 Esc
    print("\n>>> 请现在按一下键盘上的 Esc 键 <<<")
    info = wait_dfu(timeout=args.timeout, prompt=True)
    print()
    if not info:
        print("超时未进 DFU。Esc 仍是 QK_BOOT，随时可再按；")
        print("或运行 python nut108_flash.py restore 取消。")
        return 1
    print("已进入 DFU：")
    print(info)

    # 4) 刷
    do_flash(args.bin, toolbox=not args.no_toolbox)

    # 5) 等 app 回来并恢复
    print("\n等待键盘以 app 模式重新枚举...")
    if not wait_app(args.app_timeout):
        print("⚠ 设备没有回到 app 模式。")
        print(f"   回滚：python nut108_flash.py flash --bin {STOCK_BIN or "<原厂固件路径>.bin"}")
        return 1
    print("app 模式已回来")
    if args.restore_after:
        k2 = Keyboard()
        try:
            now = k2.set_keycode(0, 0, 0, args.code)
            print(f"Esc 已恢复为 {hex(args.code)}，读回 {hex(now) if now is not None else 'None'}")
        finally:
            k2.close()
    return 0


def cmd_restore_keymap(args):
    path = args.json or os.path.join(os.path.expanduser("~"), "Documents", "nut108_keymap_backup.json")
    if not os.path.exists(path):
        raise SystemExit(f"找不到键位备份：{path}")
    data = json.load(open(path, encoding="utf-8"))
    km = data["keymap"]
    k = Keyboard(timeout_ms=300)
    total = 0
    try:
        for layer_key in sorted(km.keys(), key=lambda x: int(x)):
            layer = int(layer_key)
            rows = km[layer_key]
            for r, row in enumerate(rows):
                for c, code in enumerate(row):
                    if not code:
                        continue
                    k.set_keycode(layer, r, c, code)
                    total += 1
            print(f"  layer {layer} 写入完成")
        print(f"共写入 {total} 个键位")
        return 0
    finally:
        k.close()


def main():
    # --dfu 允许出现在任意位置，先摘出来再交给 argparse
    argv = sys.argv[:]
    dfu_arg = None
    if "--dfu" in argv:
        i = argv.index("--dfu")
        if i + 1 >= len(argv):
            raise SystemExit("--dfu 后面需要跟上 wb32-dfu-updater_cli 的路径")
        dfu_arg = argv[i + 1]
        del argv[i:i + 2]

    p = argparse.ArgumentParser(description="NUT108 WB32 DFU 刷机助手")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("status", help="查看设备状态")

    sub.add_parser("keyboot", help="把 Esc 改成 QK_BOOT")

    r = sub.add_parser("restore", help="把 Esc 改回")
    r.add_argument("--code", type=lambda s: int(s, 0), default=KC_ESC)

    for name, helptext in (("flash", "等 DFU 后刷入"), ("go", "全自动：改键->按键->刷->恢复")):
        s = sub.add_parser(name, help=helptext)
        s.add_argument("--bin", default=None, help="固件 bin 路径，默认找 dist/leku_nut108_signalrgb.bin")
        s.add_argument("--timeout", type=float, default=120, help="等 DFU 的超时秒数")
        s.add_argument("--app-timeout", type=float, default=90, help="等 app 回来的超时秒数")
        s.add_argument("--no-toolbox", action="store_true", help="不传 -t（不自动解除读保护）")
        s.add_argument("--no-restore", dest="restore_after", action="store_false", help="刷完不改回 Esc")
        s.add_argument("--code", type=lambda s: int(s, 0), default=KC_ESC)

    rk = sub.add_parser("restore-keymap", help="把备份 JSON 整份写回")
    rk.add_argument("--json", default=None)

    args = p.parse_args(argv[1:])
    resolve_dfu(dfu_arg)
    if not hasattr(args, "restore_after"):
        args.restore_after = True
    if not hasattr(args, "code"):
        args.code = KC_ESC

    return {
        "status": cmd_status,
        "keyboot": cmd_keyboot,
        "restore": cmd_restore,
        "flash": cmd_flash,
        "go": cmd_go,
        "restore-keymap": cmd_restore_keymap,
    }[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
