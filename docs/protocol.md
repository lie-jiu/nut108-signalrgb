# 协议

SignalRGB QMK 协议的一个子集，与 [bhctsntrk/nut65-signalrgb](https://github.com/bhctsntrk/nut65-signalrgb) 保持兼容。

## 传输层

| 项 | 值 |
|---|---|
| USB ID | `342D:E554`（WEIKAV / LEKU NUT108） |
| 接口 | raw HID，usage page `0xFF60`，usage `0x61` |
| 报告长度 | 32 字节，**无 report ID** |
| 主机写入 | 33 字节（`0x00` + 32 字节负载） |
| 主机读取 | 32 字节 |
| 响应发送 | 固件侧走 `replaced_hid_send()`（无线架构会把 `raw_hid_send` 重定向到 USB 或 `md_send_raw`），长度必须**严格等于 `RAW_EPSIZE` = 32**，否则被静默丢弃 |

接收路径：

```
raw_hid_receive()  →  via_command_kb()  →  srgb_raw_hid_rx()
```

`srgb_raw_hid_rx()` 在 `keyboards/leku/nut108/wls/wls.c` 的 `via_command_kb()` 入口处拦截，返回 `true` 后 VIA 不再处理这一包。

## 命令

所有响应都以请求的命令号回填 `response[0]`，其余字节按表填充。

| 命令 | 名称 | 请求 | 响应 |
|---|---|---|---|
| `0x21` | GET_QMK_VERSION | `[0x21]` | `[0x21, 0, 0, 0]` |
| `0x22` | GET_PROTOCOL_VERSION | `[0x22]` | `[0x22, 1, 0, 6]`（1.0.6） |
| `0x23` | GET_UNIQUE_IDENTIFIER | `[0x23]` | `[0x23, 0, 0, 0]` |
| `0x24` | STREAM_RGB_DATA | 见下 | 仅出错时回 |
| `0x25` | SET_SIGNALRGB_MODE_ENABLE | `[0x25]` | `[0x25]` + 切到 `RGB_MATRIX_CUSTOM_SIGNALRGB` |
| `0x26` | SET_SIGNALRGB_MODE_DISABLE | `[0x26]` | `[0x26]` + `rgb_matrix_reload_from_eeprom()` |
| `0x27` | GET_TOTAL_LEDS | `[0x27]` | `[0x27, 130]` |
| `0x28` | GET_FIRMWARE_TYPE | `[0x28]` | `[0x28, 2]`（2 = VIA 风格） |
| `0x29` | SET_SIGNALRGB_COMPACT | `[0x29, on]` | `[0x29]`（`on` = 0 关闭 / 1 开启） |

`0x29` 是本项目扩展（nut65 没有）。老固件不认识这条命令，会走 VIA 的默认分支或直接无响应 —— 主机据此判断是否需要回退全量推流。

### 0x24 推流

```
[0x24, start_led, led_count, r0, g0, b0, r1, g1, b1, ...]
```

| 字段 | 约束 |
|---|---|
| `start_led` | 逻辑灯起始索引（0–129） |
| `led_count` | **必须 < 10**（一包最多 9 颗；≥10 回 `254`） |
| `start_led + led_count` | 必须 ≤ 130，否则回 `253` |
| 颜色负载 | `led_count × 3` 字节，超出部分忽略 |

LED 索引是**逻辑顺序**（见下节），不是物理 `g_led_config` 索引。

错误响应：

| 值 | 含义 |
|---|---|
| `253` (`DEVICE_ERROR_LED_BOUNDS`) | 越界 |
| `254` (`DEVICE_ERROR_LED_COUNT`) | 单包灯数超限 |

出现错误时 `response = [0x24, 错误码, 0, ...]`，该包颜色**不会**被应用。

### 0x29 精简推流（compact）

带宽是这套方案唯一的硬瓶颈，而它由硬件决定：130 颗 WS2812 每颗 1.25 µs，一轮刷新 4.9 ms，主循环因此约 5 ms，raw HID 只来得及处理 **~200 包/s**。全量模式一帧 15 包，30 fps 就是 450 包/s，超载时固件随机丢包，肉眼看到的就是"动作越快越容易断"。

开启 compact 后，逻辑灯索引只剩 21 颗锚点（侧灯条那一排），`0x24` 的 `start_led` 直接指向锚点序号 `0–20`，一帧降到 3 包（约 90 包/s，占用不到一半带宽）。109 颗按键灯的频段归属本来就是按 x 坐标吸附到锚点的，所以固件用 `signalrgb_key_anchor[109]` 把锚点颜色铺回键区即可，视觉结果与全量推流一致。

| 模式 | 逻辑灯数 | 一帧包数（9 灯/包） | 30 fps 带宽 |
|---|---|---|---|
| 全量 | 130 | 15 | 450 包/s（超载） |
| compact | 21 | 3 | 90 包/s |

关闭 compact（`[0x29, 0]`）后索引恢复 0–129 全量语义，可以在运行中随时切回。

### 状态同步

`0x25` 会把 `rgb_matrix_config.mode` 切到自定义 effect `SIGNALRGB`；此后每帧渲染前固件调用 `signalrgb_sync_mode()`：

```c
if (rgb_matrix_config.mode != RGB_MATRIX_CUSTOM_SIGNALRGB) {
    signalrgb_enabled = false;   // 用户按灯效键 / 从 VIA 切走了，自动让出
}
```

所以主机不需要长连接心跳，用户随时可以用键盘自己的灯效键夺回控制权。

## 灯映射

130 颗逻辑灯 = **109 颗按键灯 + 21 颗侧灯条锚点**。

物理上 `rgb_matrix.layout` 有 230 项，其中 99 项共享唯一矩阵单元 `(5,3)`（侧灯条从灯）—— 这些由固件内的 `mirror_map[99]` 从锚点复制颜色，主机**不需要**推。另有 1 项是孤儿灯（index 10 / matrix `[0,0]`），不在流式范围内。

`signalrgb_led_map[130]` 把逻辑索引映射到 `g_led_config` 物理索引，按键盘的视觉行序排列：

| 逻辑区间 | 行 | 数量 | 说明 |
|---|---|---|---|
| 0–19 | 顶部功能键 | 20 | Esc / F 区 / 旋钮区 |
| 20–40 | 数字行 | 21 | `1`–`0` / `-` / `=` / Backspace |
| 41–61 | QWERTY 行 | 21 | |
| 62–77 | ASDF 行 | 16 | 含 Caps / Enter |
| 78–95 | ZXCV 行 | 18 | |
| 96–108 | 底行 | 13 | Ctrl / Win / Alt / Space |
| 109–129 | 侧灯条锚点 | 21 | y = 64，x 等距分布 0–224 |

完整表（逻辑索引 → 物理索引）：

```
  0–19    11  12  13  14  15  16  17  18  19  20  21  22  23  24   1  25  26  27  28  29
 20–40    49  48  47  46  45  44  43  42  41  40  39  38  37  36  35  34  33   0  32  31  30
 41–61    50   2   3   4   5   6  51  52  53  54  55  56  57  58  60  61  62  63  64  65  66
 62–77     7  81  80  79  78  77  76  75  74  73  72  71  70  69  68  67
 78–95    82  83  84  85  86  87  88  89  90  91  92  93  94  95  96  97  98  99
 96–108    9   8 114 111 108 107 106 105 104 103 102 101 100
109–129   115 121 127 133 139 145 150 155 160 165 170 175 180 185 190 195 200 206 212 218 224
```

### 为什么主键区能按列对齐侧灯

主键区的 x 坐标只有 22 个唯一值（步进 11.2），侧灯锚点 21 个（同一套网格）。把每颗键的 x 吸附到最近的锚点 x，就得到"每一列对应一个频段"的映射（`tools/nut108_stream.py` 里的 `KEY_BAND`）：

- x = 0, 11, 22, …, 134, 146, 157, …, 224 各自对应 anchor #0–#20
- x = 145 与 x = 146 是同一个窄键区的两个位置，同属 anchor #13

## 与 nut65-signalrgb 的差异

| 项 | nut65 | 本项目 |
|---|---|---|
| 逻辑灯数 | 96 | **130**（109 键 + 21 锚点） |
| 发送函数 | `raw_hid_send` | **`replaced_hid_send`**（无线架构需要） |
| 状态同步 | 无 | **`signalrgb_sync_mode()`**，用户切走灯效自动释放 |
| 侧灯镜像 | 无 | **`nut108_mirror_leds()`** + `mirror_map[99]` |
