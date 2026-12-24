#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""给 WEIKAV/LEKU NUT108 的 QMK 固件打 SignalRGB 流式补丁。

结构照 bhctsntrk/nut65-signalrgb，改造成 NUT108 的 130 颗逻辑灯 + 99 条侧灯镜像。

用法：
    python patch_nut108.py /path/to/qmk_firmware
    QMK_HOME=/path/to/qmk_firmware python patch_nut108.py

脚本是幂等的：检测到已经打过补丁会直接退出，不会重复插入。
"""
import argparse
import io
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SRC_DIR = os.path.join(HERE, "src", "signalrgb")


def read(p):
    with io.open(p, encoding="utf-8", newline="") as f:
        return f.read()


def write(p, s):
    with io.open(p, "w", encoding="utf-8", newline="") as f:
        f.write(s)


def copy_module(base):
    """把 signalrgb/ 模块放进 keymap 目录。"""
    dst = os.path.join(base, "signalrgb")
    if not os.path.isdir(dst):
        shutil.copytree(SRC_DIR, dst)
        print(f"[0/8] 复制 signalrgb/ 模块 -> {dst}")
    else:
        print("[0/8] signalrgb/ 已存在，跳过复制")


def patch_nut108_c(c, base):
    assert "SIGNALRGB" not in c, "nut108.c 已包含 SIGNALRGB，可能已经打过补丁"

    # 1) 引入模块头
    anchor = '#include "rgb_record/rgb_rgblight.h"\n'
    assert anchor in c, "找不到 rgb_record 的 include，源码版本可能不同"
    c = c.replace(anchor, anchor + '#include "signalrgb/signalrgb.h"\n', 1)

    # 2) 把 indicators 函数里的镜像表提到文件作用域，封装成可复用函数
    start_marker = ("    extern LED_TYPE rgb_matrix_ws2812_array[RGB_MATRIX_LED_COUNT];\n"
                    "    \n"
                    "    const uint8_t mirror_map[][2] = {\n")
    start = c.index(start_marker)
    body_start = start + len(start_marker)
    end = c.index("\n    };\n", body_start)
    table_body = c[body_start:end + 1]
    c = c[:start] + c[end + len("\n    };\n"):]

    dedented = "\n".join(line[4:] if line.startswith("    ") else line
                         for line in table_body.split("\n"))

    # Esc 的孤儿灯（物理 10）跟随逻辑灯 0（物理 11）：推流只寻址 130 颗逻辑灯，
    # 碰不到 10，Esc 会停在上一次厂商灯效的颜色（真机 2026-12-04 复现）。
    # 行格式跟随厂商原表：它用 `{a, b},` 就补大括号，用 `a, b,` 就补平铺，避免混用。
    esc_row = "    {11, 10},\n" if "{" in dedented else "    11, 10,\n"

    hoisted = (
        "extern LED_TYPE rgb_matrix_ws2812_array[RGB_MATRIX_LED_COUNT];\n"
        "\n"
        "// 侧灯条与重复灯珠：把锚点颜色复制到同一矩阵单元里的其余灯珠。\n"
        "static const uint8_t mirror_map[][2] = {\n"
        + dedented + "\n"
        "    // Esc 的孤儿灯：物理 10 不在 130 颗逻辑灯映射里，跟随逻辑灯 0（物理 11）。\n"
        "    // 没有这条时推流永远碰不到它，Esc 会停在上一次厂商灯效的颜色。\n"
        + esc_row +
        "};\n"
        "\n"
        "static void nut108_mirror_leds(void) {\n"
        "    for (uint8_t i = 0; i < ARRAY_SIZE(mirror_map); i++) {\n"
        "        uint8_t src = mirror_map[i][0];\n"
        "        uint8_t dst = mirror_map[i][1];\n"
        "        rgb_matrix_set_color(dst, rgb_matrix_ws2812_array[src].r,\n"
        "                             rgb_matrix_ws2812_array[src].g,\n"
        "                             rgb_matrix_ws2812_array[src].b);\n"
        "    }\n"
        "}\n"
        "\n"
        "// 只镜像侧灯条（物理 RGBLED_NUM..END）。厂商侧灯效果跑完之后补写锚点时用：\n"
        "// 键区的重复灯珠/孤儿灯在 stock 流程里已经镜像过，这里再镜像会盖掉锁定键。\n"
        "static void nut108_mirror_bar_leds(void) {\n"
        "    for (uint8_t i = 0; i < ARRAY_SIZE(mirror_map); i++) {\n"
        "        uint8_t src = mirror_map[i][0];\n"
        "        if (src < RGBLED_NUM) {\n"
        "            continue;\n"
        "        }\n"
        "        uint8_t dst = mirror_map[i][1];\n"
        "        rgb_matrix_set_color(dst, rgb_matrix_ws2812_array[src].r,\n"
        "                             rgb_matrix_ws2812_array[src].g,\n"
        "                             rgb_matrix_ws2812_array[src].b);\n"
        "    }\n"
        "}\n"
        "\n"
        "// 厂商的 Caps / Num / Scroll / Win 锁定指示层写在 rgb_matrix_indicators_advanced_kb\n"
        "// 的末尾，而 SignalRGB 的接管 guard 在函数开头就 return —— 那几行永远跑不到，\n"
        "// 指示灯会被律动色盖掉。这里补回同样的语义：亮态每帧写白（推流盖不住），\n"
        "// 由亮转灭的那一帧写黑并请求重铺，键回到律动色（停推时也不留白）。\n"
        "#ifdef SIGNALRGB_SUPPORT_ENABLE\n"
        "typedef struct {\n"
        "    uint8_t led;\n"
        "    bool    lit;\n"
        "} nut108_indicator_t;\n"
        "\n"
        "static void nut108_indicator_apply(nut108_indicator_t *ind, uint8_t led, bool lit) {\n"
        "    if (lit) {\n"
        "        rgb_matrix_set_color(led, 0xff, 0xff, 0xff);\n"
        "        ind->led = led;\n"
        "        ind->lit = true;\n"
        "    } else if (ind->lit) {\n"
        "        ind->lit = false;\n"
        "        rgb_matrix_set_color(ind->led, 0x00, 0x00, 0x00);\n"
        "        signalrgb_force_repaint();\n"
        "    }\n"
        "}\n"
        "\n"
        "// 厂商的 Caps / Num / Scroll 指示只在有主机链路时显示（USB 或 2.4G 已连），\n"
        "// 否则 host_keyboard_led_state() 全为 0，Num 会被误判成「关闭」而常亮。\n"
        "static bool nut108_host_led_ready(void) {\n"
        "#ifdef WIRELESS_ENABLE\n"
        "    return USB_DRIVER.state == USB_ACTIVE || *md_getp_state() == MD_STATE_CONNECTED;\n"
        "#else\n"
        "    // 有线-only 移植：灯态由 QMK 核心的 USB 报文维护，直接用。\n"
        "    return true;\n"
        "#endif\n"
        "}\n"
        "#endif\n"
        "\n"
    )
    fn_marker = "bool rgb_matrix_indicators_advanced_kb(uint8_t led_min, uint8_t led_max) {\n"
    assert fn_marker in c, "找不到 rgb_matrix_indicators_advanced_kb"
    c = c.replace(fn_marker, hoisted + fn_marker, 1)

    # 3) 函数内的内联镜像循环改为函数调用
    loop = """        for (uint8_t i = 0; i < ARRAY_SIZE(mirror_map); i++) {
            uint8_t src = mirror_map[i][0];
            uint8_t dst = mirror_map[i][1];
            uint8_t r = rgb_matrix_ws2812_array[src].r;
            uint8_t g = rgb_matrix_ws2812_array[src].g;
            uint8_t b = rgb_matrix_ws2812_array[src].b;
            rgb_matrix_set_color(dst, r, g, b);
        }
"""
    assert loop in c, "找不到内联镜像循环"
    c = c.replace(loop, "        nut108_mirror_leds();\n", 1)

    # 4) 灯效指示器短路：SignalRGB 接管时先补镜像，再跳过厂商覆盖层
    guard = """#ifdef SIGNALRGB_SUPPORT_ENABLE
    // SignalRGB 接管时，先铺律动帧/镜像，再叠上色层，最后跳过厂商覆盖层。
    if (signalrgb_sync_mode()) {
        // 只有主机改过显示内容才重铺 framebuffer：接管期没有别的东西会覆盖它，
        // 每帧无条件重写纯属重复劳动（暂停/停推时更是一直在空转）。
        const bool repaint = signalrgb_repaint_needed();
        if (repaint) {
            // 精简模式：host 只推了 21 颗锚点，键区由这里按列铺开
            if (signalrgb_is_compact()) {
                signalrgb_expand_compact();
            }
        }
        // 上色层在律动铺色之后覆写锁定键；若锁定了侧灯锚点，mirror 必须在
        // 覆写之后跑，99 颗从灯才能跟着锚点变色。锁定锚点时每帧补镜像：
        // 上色层按全局亮度换算，用户调亮度不会置 repaint 脏位，但从灯要跟着变。
        signalrgb_paint_overlay();
        if (repaint || signalrgb_paint_has_anchor()) {
            nut108_mirror_leds();
        }
        // 厂商的 Caps / Num / Scroll / Win 锁定指示层就在本函数的短路之后，接管期
        // 根本不执行，律动会把这几颗键刷成频段色。这里按厂商原本的条件在铺色之后
        // 补白，每帧都写 —— 推流的键区颜色盖不住它；由亮转灭时写黑并请求重铺，
        // 下一帧回到律动色（不置脏的话停推时这些键会一直留白）。
        // Num 的语义照抄厂商：Num Lock 关闭且未禁用该指示时才亮白。
        static nut108_indicator_t caps_ind, num_ind, scr_ind, win_ind;
        const bool host_led = nut108_host_led_ready();
        nut108_indicator_apply(&caps_ind, HS_RGB_INDEX_CAPS,
                               host_led && host_keyboard_led_state().caps_lock);
        nut108_indicator_apply(&num_ind, HS_RGB_INDEX_NUM,
                               host_led && !host_keyboard_led_state().num_lock && !confinfo.hs_num_flag);
        nut108_indicator_apply(&scr_ind, HS_RGB_INDEX_SCR,
                               host_led && host_keyboard_led_state().scroll_lock);
        nut108_indicator_apply(&win_ind, HS_RGB_INDEX_WIN_LOCK,
                               !keymap_is_mac_system() && keymap_config.no_gui);
        return true;
    }
#endif

#ifdef SIGNALRGB_SUPPORT_ENABLE
    // 普通固件效果路径：effect 已经渲染完，这里覆写锁定键；随后厂商的
    // Caps/Num/Scroll/Win 指示器仍可再盖一层（指示灯优先级最高）。
    // 锁定侧灯锚点时补一次 mirror：原厂那次镜像在 !rk_bat_req_flag 分支内，
    // 电量查询请求期间不会跑，这里保证 99 颗从灯仍跟着锚点变色。
    signalrgb_paint_overlay();
    if (signalrgb_paint_has_anchor()) {
        nut108_mirror_leds();
    }
#endif
"""
    c = c.replace(fn_marker, fn_marker + guard, 1)

    # 4b) 普通效果路径的前灯条补丁：厂商 hs_rgblight_increase() 在 indicators
    # 中段按 confinfo.rgb_light_mode 重刷物理 115–229，会把开头写入的上色层
    # 锚点和 99 颗从灯全部盖掉（Fn+Back / RL_MOD 切侧灯模式时最明显）。
    # 必须在厂商效果、指示灯和 blink 任务都跑完之后再补写锚点并只镜像侧灯条。
    end_marker = "    return true;\n}\n\nbool hs_side_light_switch(void)"
    assert end_marker in c, "找不到 indicators 函数末尾（return true / hs_side_light_switch）"
    tail_guard = """#ifdef SIGNALRGB_SUPPORT_ENABLE
    // 锁定格留色，未锁定格继续跟随固件侧灯效果。只镜像侧灯条，避免把键区
    // 已经镜像好的重复灯珠/孤儿灯又覆盖一次。
    signalrgb_paint_overlay_anchors();
    if (signalrgb_paint_has_anchor()) {
        nut108_mirror_bar_leds();
    }
#endif

"""
    c = c.replace(end_marker, tail_guard + end_marker, 1)

    # 5) housekeeping 短路（sync_mode 会在用户切走灯效时自动释放）
    hk = "void housekeeping_task_user(void) { // loop\n"
    assert hk in c, "找不到 housekeeping_task_user"
    c = c.replace(hk, hk + """#ifdef SIGNALRGB_SUPPORT_ENABLE
    // 短路之前先跑每轮 tick：关灯时清 active 缓存、推进 0x2C 非阻塞脉冲。
    signalrgb_tick();
    // 读上一帧 sync_mode() 的缓存结果，不再重复读 rgb_matrix_config.mode；
    // 用户切走灯效后最多滞后一帧（16 ms），下一次 flush 就恢复正常执行。
    if (signalrgb_is_active()) {
        return;
    }
#endif
""", 1)

    return c


def patch_user_inc(inc):
    assert "SIGNALRGB" not in inc
    eff = """#ifdef SIGNALRGB_SUPPORT_ENABLE
RGB_MATRIX_EFFECT(SIGNALRGB)
#    ifdef RGB_MATRIX_CUSTOM_EFFECT_IMPLS

// 帧内容由 raw HID 直接写进 ws2812 缓冲，这个 effect 本身不重绘。
bool SIGNALRGB(effect_params_t *params) {
    RGB_MATRIX_USE_LIMITS(led_min, led_max);
    return rgb_matrix_check_finished_leds(led_max);
}

#    endif // RGB_MATRIX_CUSTOM_EFFECT_IMPLS
#endif

"""
    # 必须追加到末尾：自定义 effect 的枚举值等于出现顺序，
    # 插在已有 effect 之前会让 EEPROM 里存的 rgb_matrix_config.mode 指向错位。
    return inc.rstrip("\n") + "\n\n" + eff


def patch_wls(w):
    assert "signalrgb" not in w
    w = w.replace('#include "wls.h"\n',
                  '#include "wls.h"\n#include "signalrgb/signalrgb.h"\n', 1)
    old = """bool via_command_kb(uint8_t *data, uint8_t length) {
    
    hs_rgb_blink_set_timer(timer_read32());
"""
    new = """bool via_command_kb(uint8_t *data, uint8_t length) {
    
    hs_rgb_blink_set_timer(timer_read32());

#ifdef SIGNALRGB_SUPPORT_ENABLE
    if (srgb_raw_hid_rx(data, length)) {
        return true;
    }
#endif
"""
    assert old in w, "找不到 via_command_kb"
    return w.replace(old, new, 1)


def patch_post_rules(pm):
    assert "signalrgb" not in pm
    assert "RGB_MATRIX_CUSTOM_USER = yes\n" in pm, "post_rules.mk 里没有 RGB_MATRIX_CUSTOM_USER"
    return pm.replace("RGB_MATRIX_CUSTOM_USER = yes\n",
                      "RGB_MATRIX_CUSTOM_USER = yes\n\n"
                      "include keyboards/leku/nut108/signalrgb/signalrgb.mk\n", 1)


def main():
    ap = argparse.ArgumentParser(description="给 NUT108 打 SignalRGB 流式补丁")
    ap.add_argument("qmk_home", nargs="?", default=os.environ.get("QMK_HOME"),
                    help="QMK 固件根目录（含 keyboards/、quantum/），默认取 $QMK_HOME")
    ap.add_argument("--check", action="store_true", help="只检查补丁状态，不修改文件")
    args = ap.parse_args()

    if not args.qmk_home:
        sys.exit("用法：patch_nut108.py <qmk_home> 或先 export QMK_HOME=<qmk_home>")
    base = os.path.join(args.qmk_home, "keyboards", "leku", "nut108")
    if not os.path.isdir(base):
        sys.exit(f"找不到 {base}\n确认目标树里带 keyboards/leku/nut108（banroku/qmk_firmware 分支）")

    paths = {
        "c": os.path.join(base, "nut108.c"),
        "wls": os.path.join(base, "wls", "wls.c"),
        "inc": os.path.join(base, "rgb_matrix_user.inc"),
        "post": os.path.join(base, "post_rules.mk"),
    }
    for name, p in paths.items():
        if not os.path.isfile(p):
            sys.exit(f"缺少 {p}")

    c = read(paths["c"])
    if "SIGNALRGB" in c:
        print("已经打过补丁，无需重复执行。")
        return 0
    if args.check:
        print("尚未打补丁（可以执行）。")
        return 1

    copy_module(base)
    write(paths["c"], patch_nut108_c(c, base))
    print("[1-5/8] nut108.c：include + 镜像表提升 + 双重短路")
    write(paths["inc"], patch_user_inc(read(paths["inc"])))
    print("[6/8] rgb_matrix_user.inc：追加 SIGNALRGB effect")
    write(paths["wls"], patch_wls(read(paths["wls"])))
    print("[7/8] wls/wls.c：via_command_kb 拦截 raw HID")
    write(paths["post"], patch_post_rules(read(paths["post"])))
    print("[8/8] post_rules.mk：引入 signalrgb.mk")

    mirrors = len(re.findall(r"\{[0-9]+, [0-9]+\}", read(paths["c"])))
    print(f"\n完成。镜像表条目：{mirrors}（应为 100 = 99 侧灯从灯 + 1 ESC 孤儿灯）")
    print("接着编译：make leku/nut108:default")
    return 0


if __name__ == "__main__":
    sys.exit(main())
