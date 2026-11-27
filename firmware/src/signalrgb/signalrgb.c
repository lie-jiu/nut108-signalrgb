// Copyright 2026 Behcet
// SPDX-License-Identifier: GPL-2.0-or-later
//
// NUT108 port of https://github.com/bhctsntrk/nut65-signalrgb
// RAM-only RGB streaming over raw HID: no EEPROM writes, no flash wear.

#include QMK_KEYBOARD_H

#include <string.h>

#include "signalrgb.h"

#ifndef RAW_ENABLE
#    error "SignalRGB requires RAW_ENABLE"
#endif

#ifndef RGB_MATRIX_ENABLE
#    error "SignalRGB requires RGB_MATRIX_ENABLE"
#endif

#define SIGNALRGB_REPORT_SIZE 32

static bool    signalrgb_enabled = false;
static bool    signalrgb_compact = false;
static uint8_t response[SIGNALRGB_REPORT_SIZE];
// 精简模式下缓存 21 颗锚点的颜色：host 推的是锚点，键区要在渲染阶段铺开。
// 不直接读 rgb_matrix_ws2812_array，一是该符号在模块内不可见，二是渲染阶段
// 读 framebuffer 有刷新时序风险。
static uint8_t anchor_rgb[SIGNALRGB_ANCHOR_COUNT][3];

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

bool signalrgb_is_enabled(void) {
    return signalrgb_enabled;
}

bool signalrgb_is_compact(void) {
    return signalrgb_compact;
}

// 把 21 颗锚点的颜色铺满整个键区：每颗按键灯取它所在列那颗锚点的当前颜色。
// 必须在 rgb_matrix_indicators_advanced_kb 里调用。
void signalrgb_expand_compact(void) {
    for (uint8_t i = 0; i < SIGNALRGB_KEY_COUNT; i++) {
        const uint8_t a = signalrgb_key_anchor[i];
        rgb_matrix_set_color(signalrgb_led_map[i], anchor_rgb[a][0], anchor_rgb[a][1], anchor_rgb[a][2]);
    }
}

// 每帧检查一次：如果灯效模式已经不是 SIGNALRGB，说明用户按了灯效键或从 VIA
// 切走了，此时必须让出控制权，否则旧画面会一直锁在 framebuffer 里。
bool signalrgb_sync_mode(void) {
    if (!signalrgb_enabled) {
        return false;
    }
    if (rgb_matrix_config.mode != RGB_MATRIX_CUSTOM_SIGNALRGB) {
        signalrgb_enabled = false;
        return false;
    }
    return true;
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

static void get_qmk_version(void) {
    signalrgb_reset_response(GET_QMK_VERSION);
    response[1] = 0;
    response[2] = 0;
    response[3] = 0;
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

    for (uint8_t i = 0; i < led_count; i++) {
        const uint8_t offset = (i * 3) + 3;
        const uint8_t idx    = signalrgb_compact ? (SIGNALRGB_ANCHOR_START + start_led + i) : (start_led + i);
        rgb_matrix_set_color(signalrgb_led_map[idx], data[offset], data[offset + 1], data[offset + 2]);
        if (signalrgb_compact) {
            anchor_rgb[start_led + i][0] = data[offset];
            anchor_rgb[start_led + i][1] = data[offset + 1];
            anchor_rgb[start_led + i][2] = data[offset + 2];
        }
    }
}

static void signalrgb_mode_enable(void) {
    signalrgb_enabled = true;
    rgb_matrix_mode_noeeprom(RGB_MATRIX_CUSTOM_SIGNALRGB);
    signalrgb_send_response(SET_SIGNALRGB_MODE_ENABLE);
}

static void signalrgb_mode_disable(void) {
    signalrgb_enabled = false;
    signalrgb_compact = false;
    rgb_matrix_reload_from_eeprom();
    signalrgb_send_response(SET_SIGNALRGB_MODE_DISABLE);
}

// 切换精简模式。开启后 host 只推 21 颗锚点（3 包/帧），固件负责铺满键区。
static void signalrgb_set_compact(uint8_t *data) {
    signalrgb_compact = (data[1] != 0);
    memset(anchor_rgb, 0, sizeof(anchor_rgb));
    signalrgb_send_response(SET_SIGNALRGB_COMPACT);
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
        default:
            return false;
    }
}
