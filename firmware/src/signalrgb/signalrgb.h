// Copyright 2026 Behcet (NUT65 original), 2026 NUT108 port
// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

#include <stdbool.h>
#include <stdint.h>

// One logical LED per visual position: 109 key LEDs
// + 21 light-bar anchor LEDs (the bar's 99 slave LEDs are mirrored by the
// board's own mirror_map inside rgb_matrix_indicators_advanced_kb).
#define SIGNALRGB_LOGICAL_LED_COUNT 130

// Compressed mode: the host only streams the 21 anchor LEDs. The firmware
// expands each anchor to its whole column of keys (key_anchor table) plus the
// bar's slave LEDs. That cuts a full frame from 15 USB reports (~15 ms, spans
// the 16 ms flush snapshot -> visible tearing on fast animation) to 3 (~3 ms,
// near-atomic). Measured 2026-11-30: no packet loss even at 1000 reports/s;
// tearing, not bandwidth, was the original "broken animation" symptom.
#define SIGNALRGB_KEY_COUNT    109
#define SIGNALRGB_ANCHOR_START 109
#define SIGNALRGB_ANCHOR_COUNT 21

// 0x2D 读色单包上限：与 0x24 推流对称，9 颗灯 27 字节颜色 + 4 字节头 = 31 ≤ 32。
#define SIGNALRGB_READ_LEDS_PER_PACKET 9

// 本项目改版固件的自有版本号，通过 GET_QMK_VERSION(0x21) 上报。
// 69.x.y 是本通道的语义，与 QMK 上游版本无关；SignalRGB 插件兼容性看 0x22。
#define SIGNALRGB_FW_VERSION_MAJOR 69
#define SIGNALRGB_FW_VERSION_MINOR 2
#define SIGNALRGB_FW_VERSION_PATCH 1

enum signalrgb_commands {
    GET_QMK_VERSION = 0x21,
    GET_PROTOCOL_VERSION = 0x22,
    GET_UNIQUE_IDENTIFIER = 0x23,
    STREAM_RGB_DATA = 0x24,
    SET_SIGNALRGB_MODE_ENABLE = 0x25,
    SET_SIGNALRGB_MODE_DISABLE = 0x26,
    GET_TOTAL_LEDS = 0x27,
    GET_FIRMWARE_TYPE = 0x28,
    SET_SIGNALRGB_COMPACT = 0x29,
    SIGNALRGB_FRAME_COMMIT = 0x2A,
    SET_SIGNALRGB_LEVELS = 0x2B,
    SET_ARROW_LIGHT = 0x2C,
    // 69.1.0：读当前 ws2812 帧缓冲（130 逻辑灯语义，不随 compact 变）。
    GET_LED_COLORS = 0x2D,
    // 69.1.0：电量 / 连接方式 / 充电 / 接管状态，一包回完。
    GET_DEVICE_STATUS = 0x2E,
    // 69.2.0：上色层（锁定键在固件效果/律动之后逐帧覆写）。
    SET_PAINT_LAYER = 0x2F,
};

// 0x2F 的子操作。
enum signalrgb_paint_op {
    PAINT_OP_SET_MASK   = 0,
    PAINT_OP_SET_COLORS = 1,
    PAINT_OP_CLEAR      = 2,
    PAINT_OP_ENABLE     = 3,
};

// 0x2F 的响应状态字节（response[2]）。
enum signalrgb_paint_status {
    PAINT_STATUS_OK          = 0,
    PAINT_STATUS_BOUNDS      = 253,
    PAINT_STATUS_LED_COUNT   = 254,
    PAINT_STATUS_UNKNOWN_OP  = 255,
};

// 130 个逻辑灯位 = 17 字节位图；颜色单包最多 14 颗（2 字节 H/S + 4 字节头）。
#define SIGNALRGB_PAINT_MASK_BYTES      17
#define SIGNALRGB_PAINT_LEDS_PER_PACKET 14

// 0x2C 的动作码。方向键区的装饰灯挂在一颗外部灯控芯片上，固件只有一根
// HS_SIDE_LIGHT_MODE_PIN（D2），靠脉冲宽度区分命令——所以动作码最终映射成
// 「脉冲多少毫秒」，主机不能指定档位，只能「切下一档 / 加亮度」。
// 脉冲宽度直接复用键盘 config.h 的常量，保证与 Fn+[ / Fn+] 完全一致。
enum signalrgb_arrow_action {
    ARROW_LIGHT_MODE_NEXT     = 0,
    ARROW_LIGHT_BRIGHTNESS_UP = 1,
};

// 0x2C 的响应状态字节（response[2]）。
enum signalrgb_arrow_status {
    ARROW_LIGHT_OK             = 0,
    ARROW_LIGHT_UNKNOWN_ACTION = 1,
    ARROW_LIGHT_UNSUPPORTED    = 2,
    ARROW_LIGHT_BUSY           = 3,
};

enum signalrgb_responses {
    PROTOCOL_VERSION_BYTE_1 = 1,
    PROTOCOL_VERSION_BYTE_2 = 0,
    PROTOCOL_VERSION_BYTE_3 = 6,
    DEVICE_UNIQUE_IDENTIFIER_BYTE_1 = 0,
    DEVICE_UNIQUE_IDENTIFIER_BYTE_2 = 0,
    DEVICE_UNIQUE_IDENTIFIER_BYTE_3 = 0,
    FIRMWARE_TYPE_BYTE = 2,
    DEVICE_ERROR_LED_BOUNDS = 253,
    DEVICE_ERROR_LED_COUNT = 254,
};

// 0x2E 的 status 字节（response[1]）。
enum signalrgb_status {
    SIGNALRGB_STATUS_OK          = 0,
    SIGNALRGB_STATUS_UNSUPPORTED = 1,
};

// 0x2E 的 flags 位（response[6]）。
enum signalrgb_status_flags {
    SIGNALRGB_STATUS_CHARGING    = 1 << 0,
    SIGNALRGB_STATUS_CHARGE_FULL = 1 << 1,
    SIGNALRGB_STATUS_STREAMING   = 1 << 2,
    SIGNALRGB_STATUS_COMPACT     = 1 << 3,
    SIGNALRGB_STATUS_LEVELS      = 1 << 4,
    // 69.2.0：上色层已启用（mask 非空且 paint_enabled）。
    SIGNALRGB_STATUS_PAINT       = 1 << 5,
};

bool srgb_raw_hid_rx(uint8_t *data, uint8_t length);
bool signalrgb_is_enabled(void);
// 接管期间每帧调用：灯效模式被切走时返回 false 并自动释放控制权。
bool signalrgb_sync_mode(void);
// 同一判断的缓存版本（housekeeping 用）：不读 rgb_matrix_config.mode，
// 取上一帧 sync_mode() 的结果。用户切走灯效后最多滞后一帧。
bool signalrgb_is_active(void);
// 每轮主循环最先调用（housekeeping 短路之前）：清关灯时的 active 缓存、
// 推进 0x2C 非阻塞脉冲并在到点时补发响应。
void signalrgb_tick(void);

// 精简模式：host 只推 21 颗锚点，固件把每颗锚点铺满它那一列的按键。
bool signalrgb_is_compact(void);
void signalrgb_expand_compact(void);

// 上色层：在固件效果/律动铺完色之后调用，覆写锁定键。
// 普通效果路径每帧调用（原厂效果会覆盖 framebuffer）；SIGNALRGB 接管路径只在
// repaint 脏位置起时调用（0x2F 数据变化或全局亮度变化），随后再补 mirror。
// mask 为空或亮度未变时会直接短路，不逐键扫描。
void signalrgb_paint_overlay(void);
// 前灯条专用覆写（69.2.1 起）：厂商 hs_rgblight_increase() 会在 indicators
// 中段把物理 115–229 整片重刷，必须等它跑完再补写锚点，否则前灯条永远被盖掉。
void signalrgb_paint_overlay_anchors(void);
// 是否有侧灯锚点（逻辑灯 109–129）被锁定：有则在覆写后补一次 mirror。
bool signalrgb_paint_has_anchor(void);

// 接管期重绘脏位：guard 每帧问一次，只有显示内容需要变化才重铺 framebuffer。
// 置位来源：0x24/0x2A/0x2B/0x2F、0x25/0x26/0x29、指示灯解锁、全局亮度变化。
// 取走即清零；内容不变时跳过 130+99 次 set_color 与上色层覆写。
bool signalrgb_repaint_needed(void);
// 强制下一帧重铺（不依赖主机改内容）。用于 FN+Win 指示灯解锁后把 Win 键刷回律动色。
void signalrgb_force_repaint(void);
