// Copyright 2026 Behcet (NUT65 original), 2026 NUT108 port
// SPDX-License-Identifier: GPL-2.0-or-later

#pragma once

#include <stdbool.h>
#include <stdint.h>

// One logical LED per visual position: 109 key LEDs
// + 21 light-bar anchor LEDs (the bar's 78 slave LEDs are mirrored by the
// board's own mirror_map inside rgb_matrix_indicators_advanced_kb).
#define SIGNALRGB_LOGICAL_LED_COUNT 130

enum signalrgb_commands {
    GET_QMK_VERSION = 0x21,
    GET_PROTOCOL_VERSION = 0x22,
    GET_UNIQUE_IDENTIFIER = 0x23,
    STREAM_RGB_DATA = 0x24,
    SET_SIGNALRGB_MODE_ENABLE = 0x25,
    SET_SIGNALRGB_MODE_DISABLE = 0x26,
    GET_TOTAL_LEDS = 0x27,
    GET_FIRMWARE_TYPE = 0x28,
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

bool srgb_raw_hid_rx(uint8_t *data, uint8_t length);
bool signalrgb_is_enabled(void);
// 接管期间每帧调用：灯效模式被切走时返回 false 并自动释放控制权。
bool signalrgb_sync_mode(void);
