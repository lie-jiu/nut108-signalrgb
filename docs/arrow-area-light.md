# 方向键区装饰灯与 Fn+[ / Fn+] 控制路径调查

> 调查日期：2026-12-01。范围：NUT108 stock QMK（`banroku/qmk_firmware` master）、
> 本仓库的 SignalRGB 补丁（固定版本 `710da0d`）、`nut108-driver` 现状。
> 结论来自实际读源码，不来自推测。

## 1. 结论

- 官方 `Fn+[` 切灯效、`Fn+]` 切亮度，改的是**方向键区域**的装饰灯
  （3D 预览里的「⊐」形导光条 + 右上角方形灯），不是整机 `rgb_matrix` 灯效。
- 默认 keymap 里 `[` = `RL1_MOD`，`]` = `RL1_VAI`。
- 这两个键码在固件里只做一件事：把 `HS_SIDE_LIGHT_MODE_PIN`（D2）拉高，
  分别维持 **50 ms** 和 **100 ms** 后拉低。也就是向 D2 所接的外部灯控芯片
  发一个脉冲命令。预设表**不在 QMK 源码里**，固件源码中找不到模式列表。
- 另一组 `RL_MOD` / `RL_VAI` / `RL_VAD` 是**软件侧灯模式**，改的是物理灯
  115–229，共 14 种模式；它们在 Fn 层绑在 Backspace / PgUp / PgDn，
  与 `[` / `]` 无关。
- `nut108-driver` 目前**无法从软件直接控制这组灯**：没有对应 HID 命令、
  没有触发键码/宏的接口，宏编码还会把 0x7E10 截断。
- **2026-12-01 已补齐这条通道**：固件 69.0.3 新增 `0x2C`（发 50 ms / 100 ms
  D2 脉冲），驱动侧对应「方向键装饰区」控件。做法与限制见第 4 节。

## 2. 源码证据

### 2.1 默认键位绑定

`keyboards/leku/nut108/keymaps/default/keymap.c` 的 `_FL` 层：

```c
/* 第 1 行（数字行），base 层 col13 = KC_BSPC, col16 = KC_PGUP */
_______, _______, ..., RL_MOD,  MUS_STA, _______, RL_VAI, ...

/* 第 2 行（QWERTY 行），base 层 col11 = KC_LBRC, col12 = KC_RBRC,
   col13 = KC_BSLS, col14 = KC_DEL, col16 = KC_PGDN */
_______, KC_BT1, KC_BT2, KC_BT3, KC_2G4, KC_USB, _______, _______,
_______, _______, _______, RL1_MOD, RL1_VAI, RGB_MOD, MUS_CUT,
_______, RL_VAD, ...
```

所以：

| 键 | Fn 层键码 | base 层位置 |
|---|---|---|
| `[` | `RL1_MOD` | 第 2 行 col11 |
| `]` | `RL1_VAI` | 第 2 行 col12 |
| Backspace | `RL_MOD` | 第 1 行 col13 |
| PgUp | `RL_VAI` | 第 1 行 col16 |
| PgDn | `RL_VAD` | 第 2 行 col16 |

VIA 自定义键码把 `RL1_*` 的标题写成 "Front light bar mode switch" /
"Front light panel brightness switch"，但按实机验证，它控的是方向键区，
命名与实物位置不一致。

### 2.2 `RL1_MOD` / `RL1_VAI` 的实现是硬件脉冲

`keyboards/leku/nut108/nut108.c` 的 `process_record_user()`：

```c
case RL1_MOD:{
    static bool hs_once_fg = false;
    if (record->event.pressed && !hs_once_fg) {
        gpio_write_pin_high(HS_SIDE_LIGHT_MODE_PIN);
        side_light_pulse_start_time = timer_read32();
        side_light_pulse_active     = true;
        hs_once_fg = true;
    } else {
        hs_once_fg = false;
    }
    return false;
} break;

case RL1_VAI:{
    static bool hs_once_fg = false;
    if (record->event.pressed && !hs_once_fg) {
        gpio_write_pin_high(HS_SIDE_LIGHT_MODE_PIN);
        side_light_val_start_time = timer_read32();
        side_light_val_active     = true;
        hs_once_fg = true;
    } else {
        hs_once_fg = false;
    }
    return false;
} break;
```

`housekeeping_task_user()` 里按时长拉低同一根脚：

```c
if (side_light_pulse_active &&
    timer_elapsed32(side_light_pulse_start_time) >= HS_SIDE_LIGHT_DEFAULT_TIMER) {
    gpio_write_pin_low(HS_SIDE_LIGHT_MODE_PIN);
    side_light_pulse_active = false;
}
if (side_light_val_active &&
    timer_elapsed32(side_light_val_start_time) >= HS_SIDE_LIGHT_VAI_TIMER) {
    gpio_write_pin_low(HS_SIDE_LIGHT_MODE_PIN);
    side_light_val_active = false;
}
```

`keyboards/leku/nut108/config.h`：

```c
#define HS_SIDE_LIGHT_MODE_PIN              D2 // SIDE LIGHT MODE PIN
#define HS_SIDE_LIGHT_DEFAULT_TIMER         50
#define HS_SIDE_LIGHT_VAI_TIMER             100
#define HS_SIDE_LIGHT_MAX_MODE              13
```

两个键码共用 D2，只靠**脉冲宽度**区分命令：50 ms = 切模式，100 ms = 加亮度。
固件不做状态机、不记当前档位，也不读外部控制器——预设表在外部芯片里。

### 2.3 另一组：`RL_MOD` / `RL_VAI` / `RL_VAD` 是软件侧灯

`nut108.c` 里这组走 `confinfo` 状态，不碰 D2：

```c
case RL_MOD: {
    if (!hs_side_light_switch()) return false;
    if (record->event.pressed) {
        confinfo.hs_music_cut = false;
        music_cut_flag        = true;
        gpio_write_pin_low(HS_MUSIC_CUT_PIN);
        if (rgblight_cut_flag) {
            rgblight_cut_flag = false;
        } else {
            confinfo.rgb_light_mode ++;
            if (confinfo.rgb_light_mode > HS_SIDE_LIGHT_MAX_MODE) {
                confinfo.rgb_light_mode = 0;
            }
        }
        eeconfig_confinfo_update();
    }
    return false;
} break;
```

`RL_VAI` / `RL_VAD` 把 `confinfo.rgb_light_val` 在 0–3 之间加减，
并在 `rgb_light_mode == HS_SIDE_LIGHT_MAX_MODE`（即 13）时禁用。
`hs_side_light_switch()` 在整机 effect 属于
`{31, 36, 37, 38, 39, 40, 41, 42, 43, 44}` 时返回 false，此时这组键码不生效。

`keyboards/leku/nut108/rgb_record/rgb_rgblight.c` 的 `hs_rgblight_increase()`
按 `confinfo.rgb_light_mode` 给物理灯 `115..229`（`RGBLED_NUM = 115`）上色。
`HS_SIDE_LIGHT_MAX_MODE = 13`，加上 mode 0，共 **14 种**软件侧灯模式：

| mode | 效果 | 亮度表 |
|---|---|---|
| 0 | 彩虹流水（反向） | colorful 20/32/45/60 |
| 1 | 彩虹流水（正向） | colorful 20/32/45/60 |
| 2 | 中心向两侧扩散彩虹 | colorful 20/32/45/60 |
| 3 | 静态彩虹渐变（随机初相） | colorful 20/32/45/60 |
| 4 | 八色呼吸（红橙黄绿青蓝紫白循环） | breathe 50/80/120/150 |
| 5 | 单色红 | 25/50/75/100% |
| 6 | 单色橙 | 25/50/75/100% |
| 7 | 单色黄（低亮） | two-color 3/5/8/10 |
| 8 | 单色绿 | 25/50/75/100% |
| 9 | 单色青（低亮） | two-color 3/5/8/10 |
| 10 | 单色蓝 | 25/50/75/100% |
| 11 | 单色紫（低亮） | two-color 3/5/8/10 |
| 12 | 单色白（低亮） | white 3/5/7/9 |
| 13 | 全灭 | — |

这 14 种是 `RL_MOD` 的软件模式，**不是** `Fn+[` / `Fn+]` 切的外部控制器预设。

### 2.4 与 SignalRGB 通道 / 3D 预览的关系

本仓库协议文档明确：130 颗逻辑灯 = 109 键 + 21 侧灯锚点；230 颗物理灯里
99 颗从灯由 `mirror_map[99]` 从锚点复制颜色，另有 1 颗孤儿灯。
方向键区的两组装饰灯**没有独立灯位**，不在 `signalrgb_led_map[130]` 里。

`nut108-driver` 的提交 `3deeff0` 在 3D 里补画了这两组灯，颜色借
`anchorColors[18]`（RGB 记录 0 的 cell 144）近似，无数据时回退 `#3ad9ef`。
这只是**视觉近似**，不是已验证的硬件映射，改这个锚点不会影响 D2 那颗外部控制器。

## 3. 主机驱动现状（nut108-driver）

| 能力 | 结论 |
|---|---|
| 读/写整机灯效、亮度、速度、颜色 | 可以，VIA channel 3 value 2/1/3/4 |
| 写逐键颜色记录 0 的 147 格 | 可以 |
| SignalRGB 推流 130 逻辑灯 | 可以 |
| 把 `RL1_MOD` / `RL1_VAI` 分配到某个键 | 可以，raw 0x7E10 / 0x7E11 已在 catalog |
| 点 UI 按钮直接发 D2 脉冲 | **可以（69.0.3 起）**，`0x2C` 两个 action |
| 远程触发键码或播放宏 | **不可以**，Tauri 命令只有 `read_macros` / `write_macros` |
| 把 `RL1_MOD` 写进宏 | **不可以**，`macros.rs` 的 tap/down/up 只编码 `& 0xFF`，0x7E10 会截断 |
| 读回当前是第几档预设 | **不可以**，固件和外部控制器都没有读回通道 |
| 直接给装饰灯上色 | **不可以**，这两组灯没有独立灯位（230 项里没有） |

## 4. 软件控制通道（69.0.3 起已实现）

固件侧加了 `0x2C`（协议细节见 [protocol.md](protocol.md#0x2c-方向键装饰灯脉冲6903-起)）：

```
[0x2C, action] → [0x2C, action, status]
action 0 = 切下一档（50 ms 脉冲），1 = 加亮度（100 ms 脉冲）
status 0 = 成功，1 = 未知 action，2 = 该键盘没有这根脚
```

`signalrgb.c` 里 `arrow_light_pulse()` 复用键盘 `config.h` 的
`HS_SIDE_LIGHT_DEFAULT_TIMER` / `HS_SIDE_LIGHT_VAI_TIMER`，所以与 `Fn+[` /
`Fn+]` 的脉冲宽度完全一致；`#ifdef HS_SIDE_LIGHT_MODE_PIN` 让别的键盘（如
nut65 移植）明确回「不支持」而不是假装成功。

**为什么同步阻塞到点再拉低**：`patch_nut108.py` 第 5 步在
`housekeeping_task_user` 开头就短路返回，SignalRGB 接管期间 stock 那段
「按时长拉低 D2」根本跑不到——这正是 `docs/handoff.md` 里记录的「RL1_* 接管
期间 D2 可能卡高」。新命令自己等待到点再拉低，函数返回时 D2 必为低电平，
不存在卡高路径。代价是主循环阻塞 50–100 ms，与用户按住 `Fn+[` 等价。

仍然做不到的（都是硬件限制，不是没写）：

- 不能「直接选第 N 档」：外部芯片没有读回协议，固件也不记档位。
- 不能「亮度 −」：原厂没把减亮度接到任何键码，也没有已知脉冲宽度。
- 不能给装饰灯单独上色：这两组灯在 `g_led_config` 的 230 项里没有独立条目，
  `rgb_matrix` 管不到它们。想在软件里指定颜色，只能逆向外部灯控芯片协议，
  或者把模式管理搬进 QMK 并让灯珠有独立灯位——两者都要动硬件映射。

驱动侧：`nut108-core` 的 `SrgbCommand::SetArrowLight` + `ArrowLightAction`，
runtime `pulse_arrow_light`，GUI 灯效页「方向键装饰区」两个按钮，
CLI `nut108 light arrow mode|brightness`。

## 5. 来源与校验

stock QMK 源码（master，读取日 2026-12-01，本机经代理 7897 拉取）：

| 文件 | SHA-256 |
|---|---|
| `keyboards/leku/nut108/nut108.c` | `fb28c5101ab8b4d2dbea20e77010ef6d0e49313fbaf3b4b5a2fdf41f00afe619` |
| `keyboards/leku/nut108/keymaps/default/keymap.c` | `c9b65852821f540fd8043bd47edbf20b5890848eda99d364f1cea86e4c3840ea` |
| `keyboards/leku/nut108/config.h` | `42be9a51e951187780ae65ed098c993447e680e283baf3606a6ea8c249f2b60d` |
| `keyboards/leku/nut108/rgb_record/rgb_rgblight.c` | `00b1431a370e592823010f8c25fec6df1ea7b112441b4f40927c42f6a9be2bdd` |

注意：stock QMK 只固定到 master 分支，未固定 commit；上面的 SHA-256 用于本次复核，
严谨引用时应把上游 commit 也固定下来。

本仓库相关固定版本：固件 `710da0d`，VIA 定义 `6925aee`（主机的固定记录见
[nut108-driver 的 sources.md](https://github.com/lie-jiu/nut108-driver/blob/main/docs/baseline/sources.md)）。
驱动 3D 补灯的提交是 `nut108-driver@3deeff0`。
