#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""NUT108 实时灯效 / 音乐律动（走 SignalRGB 风格的 RAM 流式通道，不写 EEPROM、不磨 flash）。

需要先刷入带 signalrgb 模块的固件（_build/dist/leku_nut108_signalrgb.bin）。
协议照 bhctsntrk/nut65-signalrgb：0x21-0x28，0x24 每包最多 9 颗灯，报告 32 字节无 report id。

用法：
    python nut108_stream.py probe                     # 握手，确认固件支持
    python nut108_stream.py solid FF3300              # 全键盘单色（保持，Ctrl+C 退出后仍保持）
    python nut108_stream.py rainbow                   # 静态彩虹
    python nut108_stream.py wave                      # 流动波浪
    python nut108_stream.py audio                     # 音乐律动（系统回环）
    python nut108_stream.py audio --device "扬声器"    # 指定回环设备
    python nut108_stream.py off                       # 交还固件控制

设计说明：
  * 固件的 rgb_matrix framebuffer 不会逐帧清空，所以这里只发"变化的块"（delta），
    未变化的灯会保留上一帧颜色，30 FPS 下平均每帧只要 2-4 包。
  * 逻辑灯 130 颗不是规则网格（109 键 + 21 侧灯条，各行长度不一），
    所以按 SECTIONS 分段处理，绝不做 row*COLS+col 的越界寻址。
"""
import argparse
import colorsys
import math
import sys
import time

import hid

VID, PID = 0x342D, 0xE554
USAGE_PAGE, USAGE = 0xFF60, 0x61
REPORT = 32                 # 无 report id，写 33 字节（0x00 + 32）、读 32 字节
LEDS_PER_PACKET = 9         # 固件上限：led_count >= 10 直接报错
LOGICAL_LEDS = 130

CMD_QMK_VERSION = 0x21
CMD_PROTOCOL_VERSION = 0x22
CMD_UNIQUE_ID = 0x23
CMD_STREAM = 0x24
CMD_ENABLE = 0x25
CMD_DISABLE = 0x26
CMD_TOTAL_LEDS = 0x27
CMD_FIRMWARE_TYPE = 0x28
CMD_COMPACT = 0x29          # 精简模式：只推 21 颗锚点，键区由固件铺开
CMD_COMMIT = 0x2A           # 帧提交：compact 下 shadow→active 整帧换入（固件 >= 69.0.1）
CMD_LEVELS = 0x2B           # 21 段电平：决定键区从下往上亮几颗（固件 >= 69.0.2）

# 逻辑灯分段：与固件 signalrgb_led_map 的排列顺序严格一致
# 20 + 21 + 21 + 16 + 18 + 13 = 109 个按键灯，末尾 21 个是侧灯条锚点
SECTIONS = [
    ("fn",   0,   20),    # 顶部功能键区
    ("num",  20,  41),    # 数字行
    ("qwer", 41,  62),    # QWERTY 行
    ("asdf", 62,  78),    # 主键区
    ("zxcv", 78,  96),
    ("bot",  96,  109),   # 底行
    ("side", 109, 130),   # 21 段侧灯条
]
KEY_END = 109
SIDE_START, SIDE_END = 109, 130
SIDE_COUNT = SIDE_END - SIDE_START   # 21
ANCHOR_COUNT = SIDE_COUNT            # 精简模式下 host 可寻址的灯数

# 主键区每颗灯（逻辑索引 0..108）所属的频段号 0..20，低音在左、高音在右。
# 由 keyboard.json 的 rgb_matrix.layout 真实 x 坐标吸附到最近的侧灯条锚点得到
# （22 个唯一 x 列对齐 21 个锚点，x=145/146 同属 anchor#13），
# 所以主键区每一列都跟正下方那颗侧灯同频段。
KEY_BAND = [
     1,  2,  3,  4,  5,  6,  7,  8,  9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20,  0,  1,
     2,  3,  4,  5,  6,  7,  8,  9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20,  0,  1,  2,
     3,  4,  5,  6,  7,  8,  9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20,  0,  2,  3,  4,
     5,  6,  7,  8,  9, 10, 11, 12, 13, 17, 18, 19,  1,  0,  1,  2,  3,  4,  5,  6,  7,  8,
     9, 10, 11, 15, 17, 18, 19, 20,  0,  1,  2,  5,  9, 10, 11, 13, 14, 15, 16, 17, 19,
]


class Device:
    def __init__(self):
        info = None
        for dev in hid.enumerate(VID, PID):
            if dev["usage_page"] == USAGE_PAGE and dev["usage"] == USAGE:
                info = dev
                break
        if info is None:
            raise SystemExit("NUT108 未找到：确认 USB 有线、且没被 VIA / SignalRGB 占用")
        self.dev = hid.device()
        self.dev.open_path(info["path"])
        self.dev.set_nonblocking(0)
        self.led_count = LOGICAL_LEDS
        self.compact_mode = False
        self.fw_version = (0, 0, 0)     # 改版固件自有版本（69.x.y），原厂为 (0,0,0)
        self.supports_commit = False
        self.supports_levels = False
        self._levels_pending = False
        self._frame = [0] * (self.led_count * 3)
        self._sent = [-1] * (self.led_count * 3)   # -1 保证首帧全量下发

    def close(self, restore=False):
        """restore=False 时只关句柄，让固件保持最后一帧画面。"""
        try:
            if restore:
                self.disable()
        finally:
            self.dev.close()

    # ---------------------------------------------------------------- 底层
    def _write(self, payload):
        buf = [0x00] + list(payload)
        buf += [0x00] * (REPORT + 1 - len(buf))
        self.dev.write(buf[: REPORT + 1])

    def _request(self, payload, timeout_ms=200):
        self._write(payload)
        deadline = time.time() + timeout_ms / 1000.0
        while time.time() < deadline:
            r = self.dev.read(REPORT, 20)
            if r and r[0] == payload[0]:
                return bytes(r)
        return None

    # ---------------------------------------------------------------- 协议
    def probe(self):
        proto = self._request([CMD_PROTOCOL_VERSION])
        if not proto:
            return None
        total = self._request([CMD_TOTAL_LEDS])
        fwtype = self._request([CMD_FIRMWARE_TYPE])
        ver = self._request([CMD_QMK_VERSION])
        fw = tuple(ver[1:4]) if ver and ver[0] == CMD_QMK_VERSION else (0, 0, 0)
        return {
            "protocol": ".".join(str(b) for b in proto[1:4]),
            "fw": ".".join(str(b) for b in fw),
            "leds": total[1] if total else None,
            "firmware_type": fwtype[1] if fwtype else None,
        }

    def enable(self):
        self._request([CMD_ENABLE], timeout_ms=300)
        # 进入流模式后清空本地记录，保证第一帧全量覆盖任何残留画面
        self._sent = [-1] * (self.led_count * 3)
        ver = self._request([CMD_QMK_VERSION], timeout_ms=300)
        self.fw_version = tuple(ver[1:4]) if ver and ver[0] == CMD_QMK_VERSION else (0, 0, 0)
        self.supports_commit = self.fw_version[0] == 69
        self.supports_levels = self.fw_version >= (69, 0, 2)

    def disable(self):
        self._request([CMD_DISABLE], timeout_ms=300)

    def compact(self, on=True):
        """切换精简模式：host 只推 21 颗锚点，键区由固件按列铺开。

        一帧 15 包 -> 3 包。全量一帧 ~15 ms 发完，跨过固件 16 ms 的 flush
        快照周期，快动画会撕裂（"断"的真凶，非丢包——实测 1000 包/s 零丢包）；
        compact 3 包 ~3 ms 近似原子提交。返回 False 表示固件不支持（老版本）。
        """
        r = self._request([CMD_COMPACT, 1 if on else 0])
        if not r or r[0] != CMD_COMPACT:
            return False
        self.compact_mode = bool(on)
        self.led_count = ANCHOR_COUNT if on else LOGICAL_LEDS
        self._frame = [0] * (self.led_count * 3)
        self._sent = [-1] * (self.led_count * 3)
        self._levels_pending = False
        return True

    # ---------------------------------------------------------------- 帧
    def set(self, index, r, g, b):
        if index < 0 or index >= self.led_count:
            return
        base = index * 3
        self._frame[base] = int(r) & 0xFF
        self._frame[base + 1] = int(g) & 0xFF
        self._frame[base + 2] = int(b) & 0xFF

    def fill(self, r, g, b):
        for i in range(self.led_count):
            self.set(i, r, g, b)

    def set_levels(self, levels):
        """推 21 段电平（0–255）， firmware 用它决定键区从下往上亮几颗。

        老固件不认 0x2B，主机靠版本号跳过；此时固件会从锚点颜色亮度反推。
        """
        if not self.supports_levels or not self.compact_mode:
            return False
        payload = [CMD_LEVELS]
        for k in range(ANCHOR_COUNT):
            payload.append(max(0, min(255, int(levels[k]))))
        self._write(payload)
        self._levels_pending = True
        return True

    def flush(self, force=False):
        writes = 0
        for start in range(0, self.led_count, LEDS_PER_PACKET):
            count = min(LEDS_PER_PACKET, self.led_count - start)
            base = start * 3
            chunk = self._frame[base: base + count * 3]
            if not force and chunk == self._sent[base: base + count * 3]:
                continue
            self._write([CMD_STREAM, start, count] + chunk)
            self._sent[base: base + count * 3] = chunk
            writes += 1
        # compact 帧尾提交：固件把 shadow 整帧换入 active，flush 快照只落在完整帧边界。
        # 电平单独发来时也要提交（这一帧颜色可能没变），否则电平会卡在 shadow。
        if (writes or self._levels_pending) and self.compact_mode and self.supports_commit:
            self._write([CMD_COMMIT])
            self._levels_pending = False
        return writes


def hsv(h, s=1.0, v=1.0):
    r, g, b = colorsys.hsv_to_rgb(h % 1.0, max(0.0, min(1.0, s)), max(0.0, min(1.0, v)))
    return int(r * 255), int(g * 255), int(b * 255)


# -------------------------------------------------------------------- 效果
def eff_static(dev, color):
    dev.fill(*color)
    dev.flush(force=True)


def eff_rainbow(dev):
    for i in range(LOGICAL_LEDS):
        dev.set(i, *hsv(i / LOGICAL_LEDS))
    dev.flush(force=True)


def eff_wave(dev, seconds=None, fps=30):
    t0 = time.time()
    while True:
        t = time.time() - t0
        # 按键区：沿逻辑序列流动的宽波
        for i in range(KEY_END):
            v = 0.30 + 0.70 * (0.5 + 0.5 * math.sin(t * 2.0 - i * 0.14))
            dev.set(i, *hsv(t * 0.06 + i * 0.005, 1.0, v))
        # 侧灯条：反向流动 + 更亮，做出"光带扫过"的观感
        for k in range(SIDE_COUNT):
            v = 0.25 + 0.75 * (0.5 + 0.5 * math.sin(t * 2.4 + k * 0.45))
            dev.set(SIDE_START + k, *hsv(t * 0.08 - k * 0.03, 1.0, v))
        dev.flush()
        if seconds and t > seconds:
            return
        time.sleep(1 / fps)


def _loopback_device(name=None):
    try:
        import soundcard as sc
    except ImportError:
        raise SystemExit("需要 soundcard：pip install soundcard -i https://mirrors.aliyun.com/pypi/simple/")
    if name:
        return sc.get_microphone(id=str(name), include_loopback=True)
    spk = sc.default_speaker()
    return sc.get_microphone(id=str(spk.name), include_loopback=True)


def eff_audio(dev, device_name=None, fps=30, seconds=None, gain=1.0, desat=0.25,
              record=None, floor=0.0, tilt=16.0, peak=1.0):
    """系统音频回环 -> 21 频段频谱柱 -> 侧灯条与主键区各列。

    归一化用「一个慢速全局参考电平」，而不是每段各自归一化：
      * 各段共享同一参考，所以低音亮、高音暗的相对形状能保住，不会每段都顶到满；
      * 参考取自 85 分位并慢速跟随（上升 ~0.4s，下落 ~0.6 dB/s），
        既不会被单帧尖峰顶到饱和，也不会在安静时立刻把高音段"喂"亮。

    低频 shelf 补偿（--tilt，默认 16dB）：流行曲低频段比全局参考高 20-40dB，
    不补偿的话左 6 段常年削顶（26%）、中右段全被压暗。段 0-6 满量削减、
    段 12 归零，且 85 分位参考也在**倾斜后**的谱上取——否则参考仍被低音
    拽高，中段亮不起来。实测（同一 60s 录音回放）：右 8 段活动占比
    15% -> 70%，左 6 段削顶只剩最低段 16%（底鼓冲感）。

    compact 模式下固件 69.0.2 起会把键区做成「从下往上亮」的频谱柱：
    每列只点亮底部 round(smoothed[k] * 该列灯数) 颗，侧灯条维持原样。
    """
    import numpy as np
    import warnings
    # Windows 回环偶发丢帧，soundcard 会刷 SoundcardRuntimeWarning，对显示无影响
    warnings.filterwarnings("ignore", message="data discontinuity in recording")

    mic = _loopback_device(device_name)

    # 精简模式：只推 21 颗锚点（3 包/帧 ~3 ms，近似原子提交），键区与侧灯从灯由固件铺开。
    # 全量 15 包/帧 ~15 ms，跨 16 ms flush 快照周期 → 快动画帧撕裂（实测不丢包）。
    compact = dev.compact(True)
    if not compact:
        print("⚠️  固件不支持精简模式（缺少 0x29），回退到全量推送："
              "不丢包，但快动画可能有撕裂感。建议重刷固件。", file=sys.stderr)

    samplerate = 48000
    blocksize = 2048          # 23.4 Hz 分辨率；1024 时低频段只剩 1 个 bin，抖动或恒零
    freqs = np.fft.rfftfreq(blocksize, 1 / samplerate)
    win = np.hanning(blocksize)
    win_rms = float(np.sqrt((win ** 2).sum()))     # 让幅度与信号能量同比

    bands = SIDE_COUNT
    # 从 55 Hz 起：普通扬声器/耳机在 35-55 Hz 基本没有输出，留着只是浪费一段
    edges = np.logspace(math.log10(55), math.log10(16000), bands + 1)
    idx = [np.where((freqs >= edges[i]) & (freqs < edges[i + 1]))[0] for i in range(bands)]

    FLOOR_DB = -78.0
    # 动态跨度：参考电平往下多少 dB 映射到 0。跨度越小坡度越陡，越少段被点亮。
    # gain 越大越灵敏（跨度越大，亮区越容易往右推）。
    range_db = 20.0 * max(gain, 0.2)
    ATTACK = 0.42                      # 参考上升速度（每帧插值比例）
    REF_FALL = 0.60                    # 参考回落速度（dB/帧，约 18 dB/s）
    REF_PCT = 85                       # 参考取分位，避开单段尖峰
    # 低频 shelf：段 0-6 满量削减 tilt dB，段 12 起归零
    cut = np.array([tilt if k <= 6 else max(0.0, tilt * (12 - k) / 6)
                    for k in range(bands)])

    ref_db = FLOOR_DB
    smoothed = np.zeros(bands)
    band_hue = [0.62 * (k / (SIDE_COUNT - 1)) for k in range(SIDE_COUNT)]
    rec_rows = []
    t0 = time.time()
    last = t0

    with mic.recorder(samplerate=samplerate, blocksize=blocksize, channels=2) as rec:
        while True:
            data = rec.record(numframes=blocksize)
            mono = data.mean(axis=1)
            spec = np.abs(np.fft.rfft(mono * win)) / win_rms * 2.0
            rms = np.array([float(np.sqrt((spec[ix] ** 2).mean())) if len(ix) else 0.0 for ix in idx])
            db = 20.0 * np.log10(rms + 1e-9)

            # 全局参考电平：85 分位（在 shelf 补偿后的谱上取），上升快、下落慢
            frame_ref = float(np.percentile(db - cut, REF_PCT))
            if frame_ref > ref_db:
                ref_db += (frame_ref - ref_db) * ATTACK
            else:
                ref_db = max(frame_ref, ref_db - REF_FALL)
            ref_db = max(ref_db, FLOOR_DB)

            # 统一映射：参考电平为 1.0，向下 range_db 线性到 0（含 shelf 补偿）
            v = (db - cut - ref_db + range_db) / range_db
            v = np.clip(v, 0.0, 1.0)
            v[db < FLOOR_DB] = 0.0

            # 空间平滑（3 点），让频谱柱之间有连续过渡，消掉锯齿状的乱闪
            if bands >= 3:
                vp = np.pad(v, 1, mode="edge")
                v = 0.25 * vp[:-2] + 0.5 * vp[1:-1] + 0.25 * vp[2:]
                # 凹陷填补：只有左右邻段都有能量时，才把中间那颗抬起来。
                # 真实音乐在分频点、混音 EQ、房间驻波处常有 10-20 dB 的空洞，
                # 不填就会被两侧亮段夹成一颗「黑洞」（视觉上的断层）。
                # 用 min(左, 右) 而不是 max，所以「左暗右亮」的正常坡度不受影响。
                vp = np.pad(v, 1, mode="edge")
                v = np.maximum(v, np.minimum(vp[:-2], vp[2:]) * 0.9)

            # 快起慢落，避免逐帧抖动
            smoothed = np.maximum(v, smoothed * 0.68)
            # 时间平滑后再桥接一次：快退时会出现「k-1 靠衰减尾巴还亮、
            # k 从没亮过、k+1 新起」的三明治——平滑前的凹陷填补管不到这种
            # 由衰减尾巴造成的断层，这里按邻位最小值 ×0.85 抬起来。
            vp = np.pad(smoothed, 1, mode="edge")
            smoothed = np.maximum(smoothed, np.minimum(vp[:-2], vp[2:]) * 0.85)

            # 21 颗锚点的颜色：色相按位置固定，只有亮度变化。
            # 旧写法让色相随能量漂移（0.62 - 0.30v），一颗灯在播放中能漂移 100° 以上
            # （段 18 实测在橙黄 115° 和深蓝 223° 之间来回变），相邻段跳变最大 54°；
            # 能量一低就掉成深蓝 RGB(6,31,73)、感知亮度只剩 28，被两侧亮段夹住时
            # 看起来就是「侧灯中间断了」。固定色相后相邻段跳变恒为 11°（频段步进），
            # 低能量只是「变暗」，不会变成另一种看不到的颜色。
            band_col = []
            for k in range(SIDE_COUNT):
                vv = float(smoothed[k])
                # 亮度下限 floor：无能量段保留微光而不是全黑，
                # 灯条整体读作"渐变"而不是"缺口"。floor=0 回到旧行为（纯黑）。
                # 饱和度只轻微随能量下降：低频段几乎永远顶在 vv=1.0，
                # 如果按 0.95-0.70v 去白，它们会常年停在 s≈0.25 的粉白
                # （低音越响越明显）。desat 默认 0.25：v=1 时 s≈0.79，红的还是红。
                lv = (floor + (1.0 - floor) * vv ** 0.8) * peak
                band_col.append(hsv(band_hue[k],
                                    0.97 - 0.70 * desat * vv,
                                    lv))

            if compact:
                # 只推 21 颗锚点：固件按 key_anchor 表把它们铺满 109 颗键 + 侧灯从灯
                for k in range(SIDE_COUNT):
                    dev.set(k, *band_col[k])
            else:
                # 全量回退：键区每列取它正下方那颗锚点的颜色
                for i in range(KEY_END):
                    dev.set(i, *band_col[KEY_BAND[i]])
                for k in range(SIDE_COUNT):
                    dev.set(SIDE_START + k, *band_col[k])

            if compact:
                # 电平决定键区每列从下往上亮几颗；颜色亮度仍由 --peak 控制，
                # 两者解耦（压低 --peak 降电流时不会把律动高度一起压没）。
                dev.set_levels([round(float(x) * 255) for x in smoothed])

            if record:
                rec_rows.append((time.time() - t0, db.copy(), v.copy(),
                                 smoothed.copy(), list(band_col)))

            dev.flush()

            now = time.time()
            if seconds and now - t0 > seconds:
                if record and rec_rows:
                    import numpy as _np
                    _np.savez(record,
                              t=_np.array([r[0] for r in rec_rows]),
                              db=_np.array([r[1] for r in rec_rows]),
                              v=_np.array([r[2] for r in rec_rows]),
                              sm=_np.array([r[3] for r in rec_rows]),
                              col=_np.array([r[4] for r in rec_rows], dtype=_np.uint8))
                    print(f"已录制 {len(rec_rows)} 帧 -> {record}", file=sys.stderr)
                return
            # 限速，FFT 比渲染快很多
            sleep = 1.0 / fps - (now - last)
            if sleep > 0:
                time.sleep(sleep)
            last = time.time()


def main():
    p = argparse.ArgumentParser(description="NUT108 流式灯效 / 音乐律动")
    p.add_argument("mode", choices=["probe", "solid", "rainbow", "wave", "audio", "off"])
    p.add_argument("color", nargs="?", default="FF3300")
    p.add_argument("--device", help="回环设备名，默认跟随默认扬声器")
    p.add_argument("--seconds", type=float, default=None, help="运行多久后退出（默认一直跑）")
    p.add_argument("--fps", type=float, default=30)
    p.add_argument("--gain", type=float, default=0.6,
                   help="灵敏度：越大亮区越容易往右推（0.6 较收敛，鼓点能亮；1.0 只亮左侧，2.0 容易推到中间）")
    p.add_argument("--desat", type=float, default=0.25,
                   help="高亮时去白程度：0 = 颜色始终饱和（低音不会发白），1 = 满幅接近白色")
    p.add_argument("--record", metavar="NPZ",
                   help="audio 模式：把每帧 db/v/smoothed/颜色录到 npz，供断灯取证")
    p.add_argument("--floor", type=float, default=0.0,
                   help="频段亮度下限：0（默认）= 无能量段全黑，>0 = 保留淡底微光")
    p.add_argument("--tilt", type=float, default=24.0,
                   help="低频 shelf 补偿 dB（段 0-6 满量、段 12 归零）：0 = 关闭，24 = 默认（适度压低频光墙）")
    p.add_argument("--peak", type=float, default=0.2,
                   help="最高亮度缩放（0-1）：0.2 = 最亮的灯只到 20%%，用于降电流/降刺眼")
    args = p.parse_args()

    if args.mode == "probe":
        d = Device()
        try:
            info = d.probe()
            if not info:
                print("固件没有响应 0x22：还是原厂固件，需要先刷 signalrgb 版本")
                return 1
            print("NUT108 握手成功：", info)
        finally:
            d.close()
        return 0

    if args.mode == "off":
        d = Device()
        try:
            d.disable()
            print("已交还固件控制")
        finally:
            d.dev.close()
        return 0

    d = Device()
    restore = False
    try:
        d.enable()
        if args.mode == "solid":
            t = args.color.lstrip("#")
            if len(t) != 6:
                raise SystemExit("颜色格式应为 RRGGBB，例如 FF3300")
            eff_static(d, tuple(int(t[i:i + 2], 16) for i in (0, 2, 4)))
            print("已上色，固件保持该画面。Ctrl+C 退出后仍然保持；要恢复固件灯效请运行 off")
            if args.seconds:
                time.sleep(args.seconds)
            else:
                while True:
                    time.sleep(3600)
        elif args.mode == "rainbow":
            eff_rainbow(d)
            print("已上彩虹，固件保持该画面。Ctrl+C 退出后仍然保持；要恢复固件灯效请运行 off")
            if args.seconds:
                time.sleep(args.seconds)
            else:
                while True:
                    time.sleep(3600)
        elif args.mode == "wave":
            eff_wave(d, args.seconds, fps=args.fps)
        elif args.mode == "audio":
            eff_audio(d, args.device, fps=args.fps, seconds=args.seconds,
                      gain=args.gain, desat=args.desat, record=args.record,
                      floor=args.floor, tilt=args.tilt, peak=args.peak)
    except KeyboardInterrupt:
        # 动态效果中断后画面停在半成品，交还固件更自然
        restore = args.mode in ("wave", "audio")
    finally:
        d.close(restore=restore)
    return 0


if __name__ == "__main__":
    sys.exit(main())
