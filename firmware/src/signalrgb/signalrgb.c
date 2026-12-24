// Copyright 2026 Behcet
// SPDX-License-Identifier: GPL-2.0-or-later
//
// NUT108 port of https://github.com/bhctsntrk/nut65-signalrgb
// RAM-only RGB streaming over raw HID: no EEPROM writes, no flash wear.

#include QMK_KEYBOARD_H

#include <string.h>

#include "gpio.h"
#include "timer.h"

#ifdef WIRELESS_ENABLE
#    include "wireless.h"
#endif

#include "signalrgb.h"

#ifndef RAW_ENABLE
#    error "SignalRGB requires RAW_ENABLE"
#endif

#ifndef RGB_MATRIX_ENABLE
#    error "SignalRGB requires RGB_MATRIX_ENABLE"
#endif

#define SIGNALRGB_REPORT_SIZE 32

// QMK 的 ws2812 帧缓冲（quantum/rgb_matrix/rgb_matrix_drivers.c 的全局符号）。
// 这是「当前实际显示颜色」的唯一来源：原厂灯效、SIGNALRGB effect、compact
// 铺开后的结果全写在这里，读色不需要再维护一份 130×3 的镜像。
// nut108.c 的 mirror_map 也在用它，符号名已实测可用。
extern LED_TYPE rgb_matrix_ws2812_array[RGB_MATRIX_LED_COUNT];

// 从下往上亮：compact 模式下键区不再整列同亮度，而是按该频段电平只点亮
// 底部前 N 颗。侧灯条没有垂直方向，保持原有横向频谱柱。设为 0 可回到旧行为。
#ifndef SIGNALRGB_RISING_ENABLE
#    define SIGNALRGB_RISING_ENABLE 1
#endif

static bool    signalrgb_enabled = false;
static bool    signalrgb_compact = false;
static bool    signalrgb_atomic  = false;
static uint8_t response[SIGNALRGB_REPORT_SIZE];
// 精简模式下缓存 21 颗锚点的颜色：host 推的是锚点，键区要在渲染阶段铺开。
// 铺开阶段不直接读 rgb_matrix_ws2812_array：渲染中途读 framebuffer 会和 flush
// 快照抢时序。读色命令 0x2D 是另一条路径，在 raw HID 回调里同步读，没有这个问题；
// 早期「该符号在模块内不可见」的判断也不成立——nut108.c 的 mirror_map 早就在 extern 它。
// anchor_rgb 是 active（每帧 flush 唯一可见的），anchor_shadow 是 staging：
// 原子模式下 0x24 只进 shadow，0x2A 提交时才整帧换入 active —— 保证 flush
// 快照永远落在完整帧边界，消除快退时「左 1/3 新帧 + 右 2/3 旧帧」的撕裂。
static uint8_t anchor_rgb[SIGNALRGB_ANCHOR_COUNT][3];
static uint8_t anchor_shadow[SIGNALRGB_ANCHOR_COUNT][3];
// 0x2B 推来的 21 段电平，和颜色一样走 shadow → 0x2A → active。
// 没收到过 0x2B 的旧主机由 expand_compact 从颜色亮度反推电平。
static uint8_t anchor_level[SIGNALRGB_ANCHOR_COUNT];
static uint8_t level_shadow[SIGNALRGB_ANCHOR_COUNT];
static bool    signalrgb_levels_valid  = false;
static bool    signalrgb_levels_pending = false;
// 接管是否真正生效（enabled 且 mode 仍是 SIGNALRGB）。
// 只由 indicators 钩子里的 signalrgb_sync_mode() 每帧刷新一次，housekeeping 只读它——
// housekeeping 跑得比 flush 快得多（每个主循环），原来两处各读一次 rgb_matrix_config.mode。
static bool    signalrgb_active = false;
// 重绘脏位：guard 每 16 ms 跑一次（62.5 Hz），但只有主机真的改了显示内容
// 才需要重铺 framebuffer（compact 130 + 99 次 set_color，full 99 次镜像）。
// framebuffer 是唯一显示来源，接管期没有别的东西会覆盖它，跳过重写 = 显示不变。
// 置位来源见 led_streaming / set_levels / frame_commit / set_compact / mode_*。
static bool    signalrgb_repaint_pending = false;

#ifdef HS_SIDE_LIGHT_MODE_PIN
// 0x2C 非阻塞脉冲状态（详见下方 0x2C 一节）；signalrgb_tick() 与命令处理共用。
static bool     arrow_light_pending  = false;
static uint32_t arrow_light_start    = 0;
static uint32_t arrow_light_duration = 0;
static uint8_t  arrow_light_action   = 0;
#endif

// ---- 上色层（0x2F，69.2.0 起）-------------------------------------------
//
// 单键上色不再和动态灯效/律动互斥：这里保存一层“锁定键”的颜色，每帧在
// 固件效果或 SIGNALRGB 律动铺完色之后逐键覆写。mask 按 130 个逻辑灯位
// （109 键 + 21 锚点）寻址，17 字节位图；颜色只存 H/S，渲染时套当前全局亮度。
static uint8_t paint_mask[SIGNALRGB_PAINT_MASK_BYTES];
static uint8_t paint_hs[SIGNALRGB_LOGICAL_LED_COUNT][2]; // [H, S]
static bool    paint_enabled = true;
// mask 在 0x2F 写入时一次性算出并缓存，避免每帧 130+21 次位扫描；
// paint_last_v 记录上一次用于换算锁定键颜色的全局亮度，变化时置 repaint 脏位。
static bool    paint_mask_empty    = true;
static bool    paint_anchor_locked = false;
static uint8_t paint_last_v        = 0;

static bool signalrgb_paint_mask_is_empty(void) {
    return paint_mask_empty;
}

// 由 SET_MASK / CLEAR 调用，刷新两份缓存标志。
static void signalrgb_paint_mask_refresh(void) {
    paint_mask_empty    = true;
    paint_anchor_locked = false;
    for (uint16_t i = 0; i < SIGNALRGB_LOGICAL_LED_COUNT; i++) {
        if (!(paint_mask[i >> 3] & (1 << (i & 7)))) {
            continue;
        }
        paint_mask_empty = false;
        if (i >= SIGNALRGB_ANCHOR_START) {
            paint_anchor_locked = true;
        }
    }
}

// Wireless builds remap raw_hid_send(); this is the transport-aware sender.
extern void replaced_hid_send(uint8_t *data, uint8_t length);

// Visual order, generated from keyboards/leku/nut108/keyboard.json:
// logical index -> physical LED index in g_led_config.
static const uint8_t signalrgb_led_map[SIGNALRGB_LOGICAL_LED_COUNT] = {
    11,  12,  13,  14,  15,  16,  17,  18,  19,  20,  21,  22,  23,  24,  1,   25,  26,  27,  28,  29,
    49,  48,  47,  46,  45,  44,  43,  42,  41,  40,  39,  38,  37,  36,  35,  34,  33,  0,   32,  31,  30,
    50,  2,   3,   4,   5,   6,   51,  52,  53,  54,  55,  56,  57,  58,  60,  61,  62,  63,  64,  65,  66,
    7,   81,  80,  79,  78,  77,  76,  75,  74,  73,  72,  71,  70,  69,  68,  67,
    82,  83,  84,  85,  86,  87,  88,  89,  90,  91,  92,  93,  94,  95,  96,  97,  98,  99,
    9,   8,   114, 111, 108, 107, 106, 105, 104, 103, 102, 101, 100,
    115, 121, 127, 133, 139, 145, 150, 155, 160, 165, 170, 175, 180, 185, 190, 195, 200, 206, 212, 218, 224,
};

// 精简模式：每颗按键灯所属的侧灯条锚点（0..20），按物理 x 坐标最近吸附生成。
// host 侧的 KEY_BAND 用同一算法，所以视觉上完全等价 —— 每列按键与正下方那颗
// 侧灯同色。这样一帧只需推 21 颗锚点（3 包），而不是 130 颗（15 包）。
static const uint8_t signalrgb_key_anchor[SIGNALRGB_KEY_COUNT] = {
     1,  2,  3,  4,  5,  6,  7,  8,  9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19,
    20,  0,  1,  2,  3,  4,  5,  6,  7,  8,  9, 10, 11, 12, 13, 14, 15, 16, 17,
    18, 19, 20,  0,  1,  2,  3,  4,  5,  6,  7,  8,  9, 10, 11, 12, 13, 14, 15,
    16, 17, 18, 19, 20,  0,  2,  3,  4,  5,  6,  7,  8,  9, 10, 11, 12, 13, 17,
    18, 19,  1,  0,  1,  2,  3,  4,  5,  6,  7,  8,  9, 10, 11, 15, 17, 18, 19,
    20,  0,  1,  2,  5,  9, 10, 11, 13, 14, 15, 16, 17, 19,
};

#if SIGNALRGB_RISING_ENABLE
// 从下往上亮用的预计算表。按键逻辑序 0..108 是「行从上到下、行内从左到右」，
// 所以从底行往顶行扫一遍就能给每颗键标出它在该频段列里从下往上的序号。
// 每个频段的按键数不一样（x 吸附 + 各行长度不同），不能用固定步进。
// 两张表由 signalrgb_key_anchor 生成，改了那张表必须同步重算。
static const uint8_t signalrgb_anchor_key_count[SIGNALRGB_ANCHOR_COUNT] = {
     5,  6,  6,  5,  5,  6,  5,  5,  5,  6,  6,  6,  4,  5,  4,  5,  4,  6,  5,  6,  4,
};
static const uint8_t signalrgb_key_rank[SIGNALRGB_KEY_COUNT] = {
     5,  5,  4,  4,  5,  4,  4,  4,  5,  5,  5,  3,  4,  3,  4,  3,
     5,  4,  5,  3,  4,  4,  4,  3,  3,  4,  3,  3,  3,  4,  4,  4,
     2,  3,  2,  3,  2,  4,  3,  4,  2,  3,  3,  3,  2,  2,  3,  2,
     2,  2,  3,  3,  3,  1,  2,  1,  2,  1,  3,  2,  3,  1,  2,  2,
     1,  1,  2,  1,  1,  1,  2,  2,  2,  0,  1,  2,  1,  2,  1,  1,
     2,  1,  0,  0,  1,  0,  0,  0,  1,  1,  1,  1,  1,  0,  1,  0,
     0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,  0,
};
#endif

bool signalrgb_is_enabled(void) {
    return signalrgb_enabled;
}

bool signalrgb_is_compact(void) {
    return signalrgb_compact;
}

#if SIGNALRGB_RISING_ENABLE
// 锚点颜色的 HSV V 值就是三通道最大值（主机 hsv() 生成），旧主机没发 0x2B
// 时用它反推电平。峰值取当前帧最亮锚点，是为了让 --peak 压暗颜色后仍能
// 用满整列高度；全暗时所有列都不亮。
static uint8_t anchor_value(uint8_t a) {
    const uint8_t r = anchor_rgb[a][0];
    const uint8_t g = anchor_rgb[a][1];
    const uint8_t b = anchor_rgb[a][2];
    const uint8_t rg = r > g ? r : g;
    return rg > b ? rg : b;
}
#endif

// 把 21 颗锚点（active 缓存）铺到锚点物理灯 + 109 颗按键灯。
// 必须在 rgb_matrix_indicators_advanced_kb 里调用（flush 快照之前）。
void signalrgb_expand_compact(void) {
#if SIGNALRGB_RISING_ENABLE
    uint8_t level[SIGNALRGB_ANCHOR_COUNT];
    if (signalrgb_levels_valid) {
        memcpy(level, anchor_level, sizeof(level));
    } else {
        uint8_t peak = 0;
        for (uint8_t a = 0; a < SIGNALRGB_ANCHOR_COUNT; a++) {
            const uint8_t v = anchor_value(a);
            if (v > peak) {
                peak = v;
            }
        }
        for (uint8_t a = 0; a < SIGNALRGB_ANCHOR_COUNT; a++) {
            level[a] = peak ? (uint8_t)(((uint16_t)anchor_value(a) * 255) / peak) : 0;
        }
    }
#endif

    // 侧灯条只有一排，没有垂直方向，照原样显示横向频谱柱。
    for (uint8_t a = 0; a < SIGNALRGB_ANCHOR_COUNT; a++) {
        rgb_matrix_set_color(signalrgb_led_map[SIGNALRGB_ANCHOR_START + a], anchor_rgb[a][0],
                             anchor_rgb[a][1], anchor_rgb[a][2]);
    }
    for (uint8_t i = 0; i < SIGNALRGB_KEY_COUNT; i++) {
        const uint8_t a = signalrgb_key_anchor[i];
#if SIGNALRGB_RISING_ENABLE
        // 只点亮该频段列里从下往前的 round(level/255 * 该列灯数) 颗。
        const uint8_t lit = (uint8_t)(((uint16_t)level[a] * signalrgb_anchor_key_count[a] + 127) / 255);
        if (signalrgb_key_rank[i] >= lit) {
            rgb_matrix_set_color(signalrgb_led_map[i], 0, 0, 0);
            continue;
        }
#endif
        rgb_matrix_set_color(signalrgb_led_map[i], anchor_rgb[a][0], anchor_rgb[a][1], anchor_rgb[a][2]);
    }
}

// 上色层：把锁定灯位重新写回 framebuffer。
//
// 调用点：
//   1. SIGNALRGB 接管 guard 里、expand_compact 之后（指示灯补白之前），仅 repaint
//      置位时调用——数据变化或全局亮度变化由 signalrgb_tick() 置脏；
//   2. 普通效果路径在厂商指示灯之前调用（每帧，原厂效果会重刷 framebuffer）；
//   3. 普通效果路径在厂商 hs_rgblight_increase() 之后，只补写 21 个前灯条锚点
//      （signalrgb_paint_overlay_anchors）——否则侧灯模式会把锚点整片盖掉。
//
// 颜色按当前全局亮度（rgb_matrix_config.hsv.v）换算，和逐键记录 0 的自定义
// 效果一致：用户调暗整机亮度时，锁定键也会跟着变暗，不会单独刺眼。
static void paint_overlay_range(uint16_t start, uint16_t end) {
    if (!paint_enabled || paint_mask_empty) {
        return;
    }
    // 没有锁定侧灯锚点时，109..129 的位图必为 0，直接收窄范围。
    if (!paint_anchor_locked && end > SIGNALRGB_ANCHOR_START) {
        end = SIGNALRGB_ANCHOR_START;
    }
    if (start >= end) {
        return;
    }
    for (uint16_t i = start; i < end; i++) {
        if (!(paint_mask[i >> 3] & (1 << (i & 7)))) {
            continue;
        }
        const uint8_t h = paint_hs[i][0];
        const uint8_t s = paint_hs[i][1];
        // 逐键记录的口径与 rgb_record 一致：0x0000 是黑、0x0101 是白，
        // 不能直接套 hsv_to_rgb —— QMK 里 S=0 会变成白色。
        if (h == 0 && s == 0) {
            rgb_matrix_set_color(signalrgb_led_map[i], 0, 0, 0);
            continue;
        }
        if (h == 1 && s == 1) {
            const uint8_t v = rgb_matrix_config.hsv.v;
            rgb_matrix_set_color(signalrgb_led_map[i], v, v, v);
            continue;
        }
        HSV hsv = {h, s, rgb_matrix_config.hsv.v};
        RGB rgb = hsv_to_rgb(hsv);
        rgb_matrix_set_color(signalrgb_led_map[i], rgb.r, rgb.g, rgb.b);
    }
}

void signalrgb_paint_overlay(void) {
    paint_overlay_range(0, SIGNALRGB_LOGICAL_LED_COUNT);
}

// 前灯条专用：只覆写 21 个锚点。
//
// 厂商的软件侧灯效果 hs_rgblight_increase() 在 rgb_matrix_indicators_advanced_kb()
// 中段按 confinfo.rgb_light_mode 把物理灯 115–229 整片重刷，Fn+Back（RL_MOD）
// 切换侧灯模式时尤其明显。上色层如果只在函数开头跑，锚点和 99 颗从灯一定会被
// 厂商效果盖掉；普通效果路径必须在厂商效果之后再补一次这里。
void signalrgb_paint_overlay_anchors(void) {
    paint_overlay_range(SIGNALRGB_ANCHOR_START, SIGNALRGB_LOGICAL_LED_COUNT);
}

// 普通效果路径调用：只有上色层碰到侧灯锚点时才需要补 mirror，避免无谓地
// 把 99 颗从灯改成锚点色、改变原厂灯效在侧灯条上的观感。
bool signalrgb_paint_has_anchor(void) {
    return paint_enabled && !paint_mask_empty && paint_anchor_locked;
}

// 标记下一帧需要重铺。只在本文件内调用：所有会改变可见内容的入口都在这里。
static void signalrgb_mark_repaint(void) {
    signalrgb_repaint_pending = true;
}

// 取走脏位：guard 每帧问一次，需要就重铺并清零。
bool signalrgb_repaint_needed(void) {
    const bool needed = signalrgb_repaint_pending;
    signalrgb_repaint_pending = false;
    return needed;
}

// 强制下一帧重铺。nut108.c 的 FN+Win 锁定指示灯解锁后靠它把 Win 键刷回律动色：
// 解锁那一刻主机没改内容，脏位本来不会被置起，不补这一下停推时该键会一直留白。
void signalrgb_force_repaint(void) {
    signalrgb_mark_repaint();
}

// 每帧检查一次：如果灯效模式已经不是 SIGNALRGB，说明用户按了灯效键或从 VIA
// 切走了，此时必须让出控制权，否则旧画面会一直锁在 framebuffer 里。
//
// 只在 indicators 钩子里调用（每帧一次），顺手刷新 signalrgb_active：
// 这是唯一读 rgb_matrix_config.mode 的地方，housekeeping 只读缓存。
bool signalrgb_sync_mode(void) {
    if (!signalrgb_enabled) {
        signalrgb_active = false;
        return false;
    }
    if (rgb_matrix_config.mode != RGB_MATRIX_CUSTOM_SIGNALRGB) {
        signalrgb_enabled = false;
        signalrgb_active  = false;
        return false;
    }
    // 关灯/挂起恢复后：QMK 的 rgb_matrix_none(init=true) 已把帧缓冲清黑，
    // 且 housekeeping 期间 signalrgb_tick() 会把 active 清掉。
    // 重新接管时置脏，保证下一帧把律动画面重铺回来。
    if (!signalrgb_active) {
        signalrgb_mark_repaint();
    }
    signalrgb_active = true;
    return true;
}

// housekeeping 用：只看上一帧刷新的结果，不再重复读 mode。
//
// 用户按 Fn 切走灯效后，缓存最多滞后一帧（16 ms）才失效；这期间 housekeeping
// 会少跑一次电池/心跳查询，肉眼无感，下一次 flush 就恢复正常。
// rgb_matrix_config.enable 的清除由 signalrgb_tick() 完成，这里保持纯读。
bool signalrgb_is_active(void) {
    return signalrgb_active && rgb_matrix_config.enable;
}

static void signalrgb_reset_response(uint8_t command) {
    memset(response, 0, sizeof(response));
    response[0] = command;
}

static void signalrgb_send_current_response(void) {
    replaced_hid_send(response, sizeof(response));
}

static void signalrgb_send_response(uint8_t command) {
    signalrgb_reset_response(command);
    signalrgb_send_current_response();
}

// 主循环每轮调用，位置在 housekeeping_task_user() 最前面、短路之前。
//
// 1) QMK 在 rgb_matrix_config.enable=0（关灯/挂起）时 effect=0，不会调用
//    rgb_matrix_indicators_advanced()，sync_mode() 也就没机会刷新缓存。
//    这里清掉 active：否则 housekeeping 会被永久短路，电量 INQVOL、充电状态
//    上报、Win/Mac 层同步与无线睡眠配置全部停摆；重新开灯时 sync_mode()
//    也会据此置脏重铺被 rgb_matrix_none 清黑的帧缓冲。
// 2) 推进 0x2C 的非阻塞脉冲：到点拉低 D2 并补发响应。放在短路之前，保证
//    接管期、关灯、切走灯效等任何状态下都不会把 D2 留高。
void signalrgb_tick(void) {
    if (!rgb_matrix_config.enable) {
        signalrgb_active = false;
    }
    // 上色层按全局亮度换算锁定键颜色，而亮度键 / VIA 改亮度不经过 raw HID，
    // 不会置 repaint 脏位；这里比对缓存，变化时补一次脏位让 guard 重铺。
    if (rgb_matrix_config.hsv.v != paint_last_v) {
        paint_last_v = rgb_matrix_config.hsv.v;
        signalrgb_mark_repaint();
    }
#ifdef HS_SIDE_LIGHT_MODE_PIN
    if (arrow_light_pending && timer_elapsed32(arrow_light_start) >= arrow_light_duration) {
        gpio_write_pin_low(HS_SIDE_LIGHT_MODE_PIN);
        arrow_light_pending = false;
        signalrgb_reset_response(SET_ARROW_LIGHT);
        response[1] = arrow_light_action;
        response[2] = ARROW_LIGHT_OK;
        signalrgb_send_current_response();
    }
#endif
}

static void get_qmk_version(void) {
    signalrgb_reset_response(GET_QMK_VERSION);
    // 本项目改版固件自有版本（69.x.y），与上游 QMK 版本无关；
    // SignalRGB 兼容性判定走 0x22 的协议版本，不受影响。
    response[1] = SIGNALRGB_FW_VERSION_MAJOR;
    response[2] = SIGNALRGB_FW_VERSION_MINOR;
    response[3] = SIGNALRGB_FW_VERSION_PATCH;
    signalrgb_send_current_response();
}

static void get_signalrgb_protocol_version(void) {
    signalrgb_reset_response(GET_PROTOCOL_VERSION);
    response[1] = PROTOCOL_VERSION_BYTE_1;
    response[2] = PROTOCOL_VERSION_BYTE_2;
    response[3] = PROTOCOL_VERSION_BYTE_3;
    signalrgb_send_current_response();
}

static void get_unique_identifier(void) {
    signalrgb_reset_response(GET_UNIQUE_IDENTIFIER);
    response[1] = DEVICE_UNIQUE_IDENTIFIER_BYTE_1;
    response[2] = DEVICE_UNIQUE_IDENTIFIER_BYTE_2;
    response[3] = DEVICE_UNIQUE_IDENTIFIER_BYTE_3;
    signalrgb_send_current_response();
}

static void get_total_leds(void) {
    signalrgb_reset_response(GET_TOTAL_LEDS);
    // 精简模式下 host 实际能寻址的只有 21 颗锚点
    response[1] = signalrgb_compact ? SIGNALRGB_ANCHOR_COUNT : SIGNALRGB_LOGICAL_LED_COUNT;
    signalrgb_send_current_response();
}

static void get_firmware_type(void) {
    signalrgb_reset_response(GET_FIRMWARE_TYPE);
    response[1] = FIRMWARE_TYPE_BYTE;
    signalrgb_send_current_response();
}

static void signalrgb_error(uint8_t error) {
    signalrgb_reset_response(STREAM_RGB_DATA);
    response[1] = error;
    signalrgb_send_current_response();
}

static void led_streaming(uint8_t *data) {
    const uint8_t start_led = data[1];
    const uint8_t led_count = data[2];

    if (led_count >= 10) {
        signalrgb_error(DEVICE_ERROR_LED_COUNT);
        return;
    }

    // 精简模式下只接受 0..20 的锚点索引，键区由固件自己铺开
    const uint8_t limit = signalrgb_compact ? SIGNALRGB_ANCHOR_COUNT : SIGNALRGB_LOGICAL_LED_COUNT;
    if ((uint16_t)start_led + led_count > limit) {
        signalrgb_error(DEVICE_ERROR_LED_BOUNDS);
        return;
    }

    bool painted = false;
    for (uint8_t i = 0; i < led_count; i++) {
        const uint8_t offset = (i * 3) + 3;
        if (signalrgb_compact) {
            const uint8_t a = start_led + i;
            anchor_shadow[a][0] = data[offset];
            anchor_shadow[a][1] = data[offset + 1];
            anchor_shadow[a][2] = data[offset + 2];
            // 未收到过 0x2A 的旧主机：保持逐包立即生效的原行为
            if (!signalrgb_atomic) {
                memcpy(anchor_rgb[a], anchor_shadow[a], 3);
                painted = true;
            }
        } else {
            rgb_matrix_set_color(signalrgb_led_map[start_led + i], data[offset], data[offset + 1], data[offset + 2]);
            painted = true;
        }
    }
    // 原子模式下 0x24 只写 shadow，画面要等 0x2A 提交，所以这里不置脏。
    if (painted) {
        signalrgb_mark_repaint();
    }
}

// 0x2B 推 21 段电平（0..255），一包发完，不回响应。
// 电平只决定键区从下往上亮几颗，不影响颜色/侧灯条亮度（后者仍由 --peak 控制）。
static void signalrgb_set_levels(uint8_t *data, uint8_t length) {
    if (!signalrgb_compact || length < 1 + SIGNALRGB_ANCHOR_COUNT) {
        return;
    }
    memcpy(level_shadow, data + 1, SIGNALRGB_ANCHOR_COUNT);
    // 未收到过 0x2A 的旧主机：逐包立即生效，和旧版 0x24 行为一致。
    if (!signalrgb_atomic) {
        memcpy(anchor_level, level_shadow, sizeof(anchor_level));
        signalrgb_levels_valid   = true;
        signalrgb_levels_pending = false;
        // 电平已生效，键区点亮高度变了，下一帧必须重铺。
        signalrgb_mark_repaint();
    } else {
        signalrgb_levels_pending = true;
    }
}

// ---- 方向键区装饰灯（0x2C，69.0.3 起）-----------------------------------
//
// 「⊐」形导光条和右上角方灯不归 rgb_matrix 管：它们挂在 D2 所接的外部灯控
// 芯片上，固件只能发脉冲——50 ms 切下一档预设、100 ms 加亮度。芯片没有读回
// 通道，固件也不记档位，所以主机只能「切下一档 / 加亮度」。命令格式见
// docs/protocol.md 的 0x2C 一节。
//
// SignalRGB 接管期间 nut108.c 的 housekeeping 被短路（patch_nut108.py 第 5 步），
// stock 那段「按时长拉低 D2」跑不到，指望不上。这里用非阻塞状态机：raw HID
// 回调只拉高 D2 并记录到期时间，signalrgb_tick() 在每轮主循环（housekeeping 开头、
// 短路之前）检查到点拉低并回响应。既不阻塞按键扫描和 WS2812 flush，又保证
// 「status=0 时 D2 已回到低电平」的协议语义；即便中途关灯或切走灯效，tick
// 仍会跑完脉冲，不会把 D2 留高。
#ifdef HS_SIDE_LIGHT_MODE_PIN
#    ifndef HS_SIDE_LIGHT_DEFAULT_TIMER
#        define HS_SIDE_LIGHT_DEFAULT_TIMER 50
#    endif
#    ifndef HS_SIDE_LIGHT_VAI_TIMER
#        define HS_SIDE_LIGHT_VAI_TIMER 100
#    endif

// 成功时只启动脉冲，响应由 signalrgb_tick() 在脉冲结束后补发；
// 错误分支立即回 [0x2C, action, status]，主机据此报错，不靠猜。
static void signalrgb_arrow_light(uint8_t *data) {
    const uint8_t action = data[1];
    uint8_t status       = ARROW_LIGHT_OK;

    if (arrow_light_pending) {
        // 上一发脉冲还没结束：直接合并会拉出一段更长的脉宽（如 50+50=100 ms）
        // 触发错误的外部芯片动作，所以明确拒掉这一发。
        status = ARROW_LIGHT_BUSY;
    } else {
        switch (action) {
            case ARROW_LIGHT_MODE_NEXT:
                arrow_light_duration = HS_SIDE_LIGHT_DEFAULT_TIMER;
                break;
            case ARROW_LIGHT_BRIGHTNESS_UP:
                arrow_light_duration = HS_SIDE_LIGHT_VAI_TIMER;
                break;
            default:
                status = ARROW_LIGHT_UNKNOWN_ACTION;
                break;
        }
        if (status == ARROW_LIGHT_OK) {
            arrow_light_action = action;
            arrow_light_start  = timer_read32();
            arrow_light_pending = true;
            gpio_write_pin_high(HS_SIDE_LIGHT_MODE_PIN);
            return;
        }
    }

    signalrgb_reset_response(SET_ARROW_LIGHT);
    response[1] = action;
    response[2] = status;
    signalrgb_send_current_response();
}
#else
// 别的键盘（如 nut65 移植）没有这根脚：明确回「不支持」而不是假装成功。
static void signalrgb_arrow_light(uint8_t *data) {
    signalrgb_reset_response(SET_ARROW_LIGHT);
    response[1] = data[1];
    response[2] = ARROW_LIGHT_UNSUPPORTED;
    signalrgb_send_current_response();
}
#endif

// ---- 读色与状态（0x2D / 0x2E，69.1.0 起）---------------------------------
//
// 0x2D 读色：从 ws2812 帧缓冲读当前实际显示颜色。索引固定 130 逻辑灯语义，
// 不随 compact 变 —— 读的是「现在屏幕上是什么」，不是「主机推了什么」。
// compact 下未点亮的键区灯在这里就是 0，如实反映。错误分支也回显 start/count，
// 主机不用猜是哪一段失败。
static void signalrgb_read_led_colors(uint8_t *data) {
    const uint8_t start = data[1];
    const uint8_t count = data[2];

    signalrgb_reset_response(GET_LED_COLORS);
    response[1] = start;
    response[2] = count;
    if (count > SIGNALRGB_READ_LEDS_PER_PACKET) {
        response[3] = DEVICE_ERROR_LED_COUNT;
    } else if ((uint16_t)start + count > SIGNALRGB_LOGICAL_LED_COUNT) {
        response[3] = DEVICE_ERROR_LED_BOUNDS;
    } else {
        response[3] = 0;
        for (uint8_t i = 0; i < count; i++) {
            const uint8_t phys = signalrgb_led_map[start + i];
            const uint8_t off  = 4 + (i * 3);
            response[off]      = rgb_matrix_ws2812_array[phys].r;
            response[off + 1]  = rgb_matrix_ws2812_array[phys].g;
            response[off + 2]  = rgb_matrix_ws2812_array[phys].b;
        }
    }
    signalrgb_send_current_response();
}

// 0x2E 状态：电量 + 连接方式 + 充电 + 接管状态，一包回完。
//
// 关键：SignalRGB 接管期间 nut108.c 的 housekeeping_task_user 被整体短路，
// 而 INQVOL 轮询、HS_BAT_CABLE_PIN / BAT_FULL_PIN 的读取全在里面——不管的话
// md_info.bat 会冻结、充电状态是旧值。所以这里自己补一次查询与读脚。
// md_inquire_bat() 是异步的（发 UART 命令，模块另回 BATVOL），本包返回的是
// 上一次的缓存；主机按 1 s 轮询即可收敛。
static void signalrgb_get_device_status(void) {
    signalrgb_reset_response(GET_DEVICE_STATUS);
#ifdef WIRELESS_ENABLE
    static uint32_t last_inquiry = 0;
    if (!last_inquiry || timer_elapsed32(last_inquiry) >= 1000) {
        last_inquiry = timer_read32();
        md_inquire_bat();
    }

    uint8_t flags = 0;
#    ifdef HS_BAT_CABLE_PIN
    if (readPin(HS_BAT_CABLE_PIN)) {
        flags |= SIGNALRGB_STATUS_CHARGING;
    }
#    endif
#    ifdef BAT_FULL_PIN
    if (readPin(BAT_FULL_PIN)) {
        flags |= SIGNALRGB_STATUS_CHARGE_FULL;
    }
#    endif
    if (signalrgb_enabled) {
        flags |= SIGNALRGB_STATUS_STREAMING;
    }
    if (signalrgb_compact) {
        flags |= SIGNALRGB_STATUS_COMPACT;
    }
    if (signalrgb_levels_valid) {
        flags |= SIGNALRGB_STATUS_LEVELS;
    }
    if (paint_enabled && !signalrgb_paint_mask_is_empty()) {
        flags |= SIGNALRGB_STATUS_PAINT;
    }

    response[1] = SIGNALRGB_STATUS_OK;
    response[2] = *md_getp_bat();
    response[3] = wireless_get_current_devs();
    response[4] = (uint8_t)get_transport();
    response[5] = *md_getp_state();
    response[6] = flags;
#else
    // 非无线移植（如 nut65）：没有 md_* 模块，明确回「不支持」而不是假装成功。
    response[1] = SIGNALRGB_STATUS_UNSUPPORTED;
#endif
    signalrgb_send_current_response();
}

// 0x2A 帧提交（仅 compact 有意义）：shadow 整帧换入 active。
// 不回响应，语义与 0x24 相同。
static void signalrgb_frame_commit(void) {
    if (!signalrgb_compact) {
        return;
    }
    signalrgb_atomic = true;
    memcpy(anchor_rgb, anchor_shadow, sizeof(anchor_rgb));
    if (signalrgb_levels_pending) {
        memcpy(anchor_level, level_shadow, sizeof(anchor_level));
        signalrgb_levels_valid   = true;
        signalrgb_levels_pending = false;
    }
    // active 换帧了：下一帧按新内容重铺。
    signalrgb_mark_repaint();
}

static void signalrgb_mode_enable(void) {
    signalrgb_enabled = true;
    rgb_matrix_mode_noeeprom(RGB_MATRIX_CUSTOM_SIGNALRGB);
    // 已经切到 SIGNALRGB：缓存立刻置真，housekeeping 从下一次调用起就短路厂商逻辑。
    signalrgb_active = true;
    // 接管（或从 sync_mode 释放后重新接管）：framebuffer 里是旧灯效，必须重铺。
    signalrgb_mark_repaint();
    signalrgb_send_response(SET_SIGNALRGB_MODE_ENABLE);
}

static void signalrgb_mode_disable(void) {
    signalrgb_enabled = false;
    signalrgb_compact = false;
    signalrgb_atomic  = false;
    signalrgb_levels_valid   = false;
    signalrgb_levels_pending = false;
    signalrgb_active = false;
    rgb_matrix_reload_from_eeprom();
    // 交还后 guard 不再运行，脏位留给下次接管时立刻重铺。
    signalrgb_mark_repaint();
    signalrgb_send_response(SET_SIGNALRGB_MODE_DISABLE);
}

// 切换精简模式。开启后 host 只推 21 颗锚点（3 包/帧），固件负责铺满键区。
// 同时清掉上一轮的缓冲与原子标志——主机若支持帧提交，首个 0x2A 会重新启用。
static void signalrgb_set_compact(uint8_t *data) {
    signalrgb_compact = (data[1] != 0);
    signalrgb_atomic  = false;
    signalrgb_levels_valid   = false;
    signalrgb_levels_pending = false;
    memset(anchor_rgb, 0, sizeof(anchor_rgb));
    memset(anchor_shadow, 0, sizeof(anchor_shadow));
    memset(anchor_level, 0, sizeof(anchor_level));
    memset(level_shadow, 0, sizeof(level_shadow));
    // 缓冲清空 + 原子标志复位：下一帧必须把画面重铺成黑，不能留着上一轮内容。
    signalrgb_mark_repaint();
    signalrgb_send_response(SET_SIGNALRGB_COMPACT);
}

// ---- 上色层命令（0x2F，69.2.0 起）---------------------------------------
//
//   [0x2F, 0, m0..m16]                 写 130 bit 位图
//   [0x2F, 1, start, count, H,S, ...]  写颜色，单包 ≤ 14 颗
//   [0x2F, 2]                          清空 mask/颜色
//   [0x2F, 3, on]                      启停上色层（不清数据）
// 响应：[0x2F, op, status]
static void signalrgb_paint_response(uint8_t op, uint8_t status) {
    signalrgb_reset_response(SET_PAINT_LAYER);
    response[1] = op;
    response[2] = status;
    signalrgb_send_current_response();
}

static void signalrgb_set_paint_layer(uint8_t *data, uint8_t length) {
    if (length < 2) {
        signalrgb_paint_response(0, PAINT_STATUS_UNKNOWN_OP);
        return;
    }
    const uint8_t op = data[1];
    switch (op) {
        case PAINT_OP_SET_MASK:
            if (length < 2 + SIGNALRGB_PAINT_MASK_BYTES) {
                signalrgb_paint_response(op, PAINT_STATUS_BOUNDS);
                return;
            }
            memcpy(paint_mask, data + 2, SIGNALRGB_PAINT_MASK_BYTES);
            signalrgb_paint_mask_refresh();
            paint_enabled = true;
            signalrgb_mark_repaint();
            signalrgb_paint_response(op, PAINT_STATUS_OK);
            return;
        case PAINT_OP_SET_COLORS: {
            if (length < 4) {
                signalrgb_paint_response(op, PAINT_STATUS_LED_COUNT);
                return;
            }
            const uint8_t start = data[2];
            const uint8_t count = data[3];
            if (count > SIGNALRGB_PAINT_LEDS_PER_PACKET) {
                signalrgb_paint_response(op, PAINT_STATUS_LED_COUNT);
                return;
            }
            if ((uint16_t)start + count > SIGNALRGB_LOGICAL_LED_COUNT) {
                signalrgb_paint_response(op, PAINT_STATUS_BOUNDS);
                return;
            }
            if (length < 4 + count * 2) {
                signalrgb_paint_response(op, PAINT_STATUS_LED_COUNT);
                return;
            }
            for (uint8_t i = 0; i < count; i++) {
                const uint8_t offset       = 4 + i * 2;
                paint_hs[start + i][0] = data[offset];     // H
                paint_hs[start + i][1] = data[offset + 1]; // S
            }
            paint_enabled = true;
            signalrgb_mark_repaint();
            signalrgb_paint_response(op, PAINT_STATUS_OK);
            return;
        }
        case PAINT_OP_CLEAR:
            memset(paint_mask, 0, sizeof(paint_mask));
            memset(paint_hs, 0, sizeof(paint_hs));
            signalrgb_paint_mask_refresh();
            paint_enabled = true;
            signalrgb_mark_repaint();
            signalrgb_paint_response(op, PAINT_STATUS_OK);
            return;
        case PAINT_OP_ENABLE:
            if (length < 3) {
                signalrgb_paint_response(op, PAINT_STATUS_LED_COUNT);
                return;
            }
            paint_enabled = data[2] != 0;
            signalrgb_mark_repaint();
            signalrgb_paint_response(op, PAINT_STATUS_OK);
            return;
        default:
            signalrgb_paint_response(op, PAINT_STATUS_UNKNOWN_OP);
            return;
    }
}

bool srgb_raw_hid_rx(uint8_t *data, uint8_t length) {
    if (length < SIGNALRGB_REPORT_SIZE) {
        return false;
    }

    switch (data[0]) {
        case GET_QMK_VERSION:
            get_qmk_version();
            return true;
        case GET_PROTOCOL_VERSION:
            get_signalrgb_protocol_version();
            return true;
        case GET_UNIQUE_IDENTIFIER:
            get_unique_identifier();
            return true;
        case STREAM_RGB_DATA:
            led_streaming(data);
            return true;
        case SET_SIGNALRGB_MODE_ENABLE:
            signalrgb_mode_enable();
            return true;
        case SET_SIGNALRGB_MODE_DISABLE:
            signalrgb_mode_disable();
            return true;
        case GET_TOTAL_LEDS:
            get_total_leds();
            return true;
        case GET_FIRMWARE_TYPE:
            get_firmware_type();
            return true;
        case SET_SIGNALRGB_COMPACT:
            signalrgb_set_compact(data);
            return true;
        case SIGNALRGB_FRAME_COMMIT:
            signalrgb_frame_commit();
            return true;
        case SET_SIGNALRGB_LEVELS:
            signalrgb_set_levels(data, length);
            return true;
        case SET_ARROW_LIGHT:
            signalrgb_arrow_light(data);
            return true;
        case GET_LED_COLORS:
            signalrgb_read_led_colors(data);
            return true;
        case GET_DEVICE_STATUS:
            signalrgb_get_device_status();
            return true;
        case SET_PAINT_LAYER:
            signalrgb_set_paint_layer(data, length);
            return true;
        default:
            return false;
    }
}
