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
| `0x21` | GET_QMK_VERSION | `[0x21]` | `[0x21, 69, 2, 1]`（当前固件 69.2.1；本项目自有版本，见下） |
| `0x22` | GET_PROTOCOL_VERSION | `[0x22]` | `[0x22, 1, 0, 6]`（1.0.6） |
| `0x23` | GET_UNIQUE_IDENTIFIER | `[0x23]` | `[0x23, 0, 0, 0]` |
| `0x24` | STREAM_RGB_DATA | 见下 | 仅出错时回 |
| `0x25` | SET_SIGNALRGB_MODE_ENABLE | `[0x25]` | `[0x25]` + 切到 `RGB_MATRIX_CUSTOM_SIGNALRGB` |
| `0x26` | SET_SIGNALRGB_MODE_DISABLE | `[0x26]` | `[0x26]` + `rgb_matrix_reload_from_eeprom()` |
| `0x27` | GET_TOTAL_LEDS | `[0x27]` | `[0x27, 130]` |
| `0x28` | GET_FIRMWARE_TYPE | `[0x28]` | `[0x28, 2]`（2 = VIA 风格） |
| `0x29` | SET_SIGNALRGB_COMPACT | `[0x29, on]` | `[0x29]`（`on` = 0 关闭 / 1 开启） |
| `0x2A` | SIGNALRGB_FRAME_COMMIT | `[0x2A]` | 无响应（同 `0x24` 语义），compact 下 shadow→active 整帧提交 |
| `0x2B` | SET_SIGNALRGB_LEVELS | `[0x2B, lvl0..lvl20]` | 无响应，compact 下 21 段电平（0–255）进 shadow，等 `0x2A` 提交 |
| `0x2C` | SET_ARROW_LIGHT | `[0x2C, action]` | `[0x2C, action, status]`，`action` 0 = 切下一档 / 1 = 加亮度，`status` 见下 |
| `0x2D` | GET_LED_COLORS | `[0x2D, start, count]` | `[0x2D, start, count, status, r0,g0,b0, …]`，最多 9 颗/包，见下 |
| `0x2E` | GET_DEVICE_STATUS | `[0x2E]` | `[0x2E, status, battery, devs, transport, md_state, flags]`，见下 |
| `0x2F` | SET_PAINT_LAYER | `[0x2F, op, …]` | `[0x2F, op, status]`，见下 |

`0x29`–`0x2F` 是本项目扩展（nut65 没有）。老固件不认识这些命令，会走 VIA 的默认分支回 `0xFF` 或直接无响应 —— 主机据此判断是否需要回退。`0x21` 返回的是**改版固件自有版本**（69 开头，当前 69.2.1；0.1.0 及更早返回全 0），主机用它判定 `0x2A` / `0x2B` / `0x2C` / `0x2D` / `0x2E` / `0x2F` 支持；SignalRGB 生态的兼容性判定走 `0x22` 协议版本（1.0.6），两者互不影响。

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

早期版本认为带宽是硬瓶颈（"~200 包/s 吞吐墙"），2026-11-30 实测推翻：物理灯链 **230 颗 WS2812**（官方 `RGB_MATRIX_LED_COUNT`，130 是逻辑灯数），SPI 输出（4 个 SPI bit 编码 1 个 WS2812 bit），一轮线上时间约 6.9 ms；QMK rgb_matrix 每 **16 ms**（`RGB_MATRIX_LED_FLUSH_LIMIT`）快照一次帧缓冲，且 `ws2812_dirty` 脏标记保证内容不变时不发 SPI。实测 1000 包/s burst 零丢包（尾部错误探针 6/6 + 目视 130 全亮），全量 30 fps（450 包/s）持续无超时；唯一的周期成本是内容变化时 flush 边界 ~7 ms 的主循环阻塞（SPI 发送，原厂固件同样存在）。快动画"断"的真凶是**帧撕裂**：全量一帧 15 包 ~15 ms 发完，flush 快照到半成品帧缓冲。

开启 compact 后，逻辑灯索引只剩 21 颗锚点（侧灯条那一排），`0x24` 的 `start_led` 直接指向锚点序号 `0–20`，一帧降到 3 包（~3 ms 发完，近似原子提交，避开帧撕裂）。109 颗按键灯的频段归属本来就是按 x 坐标吸附到锚点的，所以固件用 `signalrgb_key_anchor[109]` 把锚点颜色铺回键区。69.0.2 起该项铺开改为"从下往上亮"：固件另收 `0x2B` 的 21 段电平，只点亮每列底部前 N 颗；侧灯条和全量模式不受影响。

| 模式 | 逻辑灯数 | 一帧包数（9 灯/包） | 一帧发送耗时 | 30 fps 包率 |
|---|---|---|---|---|
| 全量 | 130 | 15 | ~15 ms（跨 16 ms flush 周期 → 撕裂） | 450 包/s（实测可承受） |
| compact | 21 | 3 | ~3 ms（近似原子） | 90 包/s |

关闭 compact（`[0x29, 0]`）后索引恢复 0–129 全量语义，可以在运行中随时切回。

### 0x2A 帧提交（69.0.1 起）

compact 一帧虽是 3 包，但包与包之间隔 ~1 ms USB 轮询；若 flush 快照恰好落在这 ~3 ms 窗口内，显示的就是「左 1/3 新帧 + 右 2/3 旧帧」。频谱快速回落时表现为灯条约 40% 处（段 8|9 边界）瞬间断裂——左边已暗、右边还亮。

69.0.1 的修复：compact 模式下 `0x24` 只写 shadow 缓存，主机一帧发完后追加 `[0x2A]`，固件把 shadow 整帧换入 active，`expand_compact`/镜像只读 active —— flush 快照永远落在完整帧边界。未收到过 `0x2A` 的旧主机会回退逐包立即生效的原行为（shadow 同时同步进 active），所以老工具配新固件也不会花屏。

### 0x2B 频段电平（69.0.2 起）

```
[0x2B, level0, level1, ..., level20]
```

一包 22 字节，21 个电平对应侧灯条 anchor #0–#20，取值 0–255。电平与颜色解耦：颜色仍由 `0x24` 推，压暗颜色不会压低柱子高度。

- 电平和颜色一样走 shadow → `0x2A` → active，保证从下往上的高度也在完整帧边界切换。
- 未发过 `0x2A` 的旧主机：电平逐包立即生效。
- 固件没收到过 `0x2B` 时：`signalrgb_expand_compact()` 从锚点颜色的最大通道反推电平（按当前帧最亮锚点归一），所以老主机配新固件也能看到从下往上亮。
- 非 compact 模式忽略；侧灯条不受电平影响，保持横向频谱柱。

### 0x2C 方向键装饰灯脉冲（69.0.3 起）

```
[0x2C, action]  →  [0x2C, action, status]
```

方向键区的两组装饰灯（「⊐」形导光条 + 右上角方灯）不在 `g_led_config` 里，由 D2 所接的外部灯控芯片自己驱动，固件只能发脉冲。这条命令把 `Fn+[` / `Fn+]` 的硬件动作搬到主机侧（`signalrgb.c` 的 `signalrgb_arrow_light()` 与 `signalrgb_tick()`）。

| `action` | 动作 | 脉冲宽度 |
|---|---|---|
| 0 | 切下一档预设 | 50 ms（`HS_SIDE_LIGHT_DEFAULT_TIMER`） |
| 1 | 亮度 +1 | 100 ms（`HS_SIDE_LIGHT_VAI_TIMER`） |

| `status` | 含义 |
|---|---|
| 0 | 已发出脉冲，D2 已回到低电平 |
| 1 | 未知 `action`，未发脉冲 |
| 2 | 该键盘没有 `HS_SIDE_LIGHT_MODE_PIN`，未发脉冲 |
| 3 | 上一发脉冲尚未结束，本发被拒（避免两发合并成更长的脉宽） |

脉冲宽度直接复用键盘 `config.h` 的两个常量，所以主机发的命令与用户按 `Fn+[` / `Fn+]` 完全等价。SignalRGB 接管期间 `housekeeping_task_user` 被短路，stock 的「按时长拉低」跑不到；固件改用非阻塞状态机：`0x2C` 只拉高 D2 并记录到期时间，由 `signalrgb_tick()`（每轮主循环、短路之前）到点拉低并补发响应。主循环不阻塞，且任何状态下都不会把 D2 留高。

限制是硬件决定的，不是实现取舍：

- **只能「下一档」，不能「选第 N 档」**：外部芯片没有读回协议，固件也不记当前档位。
- **没有「亮度 −」**：原厂只把加亮度接在 `Fn+]`，没有减亮度的键码，也没有已知脉冲宽度。
- 响应仍在脉冲结束后才回（50–100 ms），连续操作需等上一发的响应或处理 `status=3`；**不要**把它放进 30 fps 推流路径。
- 装饰灯颜色不参与推流：130 颗逻辑灯里没有它们的位置，`0x24` 改不到它们。

### 0x2D 读色（69.1.0 起）

```
[0x2D, start, count]  →  [0x2D, start, count, status, r0,g0,b0, r1,g1,b1, …]
```

从 QMK 的 ws2812 帧缓冲（`rgb_matrix_ws2812_array`）读**当前实际显示颜色**，不是主机推了什么。原厂灯效、`SIGNALRGB` effect、compact 铺开后的结果都在这个缓冲里，固件不另存副本。

| 字段 | 约束 |
|---|---|
| `start` | 逻辑灯索引 `0–129`，**固定语义，不随 compact 变** |
| `count` | **必须 ≤ 9**（`SIGNALRGB_READ_LEDS_PER_PACKET`），超了回 `254` |
| `start + count` | 必须 ≤ 130，否则回 `253` |
| `status` | 0 成功；253 `DEVICE_ERROR_LED_BOUNDS`；254 `DEVICE_ERROR_LED_COUNT` |

错误分支也回显 `start` / `count`，主机不用猜是哪一段失败。成功时 `start` 之后紧跟 `count × 3` 字节颜色，不足 32 字节的尾部补 0。

- 全量 130 颗需要 15 包（`start` 递增 9）。
- compact 下未点亮的键区灯在这里就是 `0`，如实反映屏幕状态；想少发包可以只读 `109–129`（21 颗锚点，3 包）。
- 读到的是 flush 之前的当前帧缓冲，最多落后一帧（`RGB_MATRIX_LED_FLUSH_LIMIT` = 16 ms），预览用途足够。
- **不要在 30 fps 推流路径里插读色**：一帧 90 包/s 已占满节奏，查询会打乱 `0x24` → `0x2A` 的帧序。

### 0x2E 设备状态（69.1.0 起）

```
[0x2E]  →  [0x2E, status, battery, devs, transport, md_state, flags]
```

| 字节 | 字段 | 取值 |
|---|---|---|
| 1 | `status` | 0 成功；1 不支持（非无线构建，没有 `md_*` 模块） |
| 2 | `battery` | 0–100，直接读 `md_info.bat`（**初值 100**，固件不区分「未知」） |
| 3 | `devs` | `DEVS_USB`=0，`DEVS_BT1..BT5`=1–5，`DEVS_2G4`=6 |
| 4 | `transport` | `TRANSPORT_NONE`=0，`TRANSPORT_USB`=1，`TRANSPORT_WLS`=2 |
| 5 | `md_state` | `MD_STATE_NONE`=0，`PAIRING`=1，`CONNECTED`=2，`DISCONNECTED`=3，`REJECT`=4 |
| 6 | `flags` | bit0 充电中；bit1 充满；bit2 SignalRGB 接管中；bit3 compact；bit4 电平有效；bit5 上色层启用 |

**为什么接管期间也准**：`patch_nut108.py` 第 5 步把 `housekeeping_task_user()` 整段短路，而 `INQVOL` 轮询、`HS_BAT_CABLE_PIN` / `BAT_FULL_PIN` 的读取全在里面。本命令自己补一次查询与读脚（节流 1 s），否则 `md_info.bat` 会冻结、充电状态是旧值。

`md_inquire_bat()` 是异步的（发 UART 命令，无线模块另回 `MD_REV_CMD_BATVOL`），本包返回的是**上一次的缓存值**；主机按 1 s 轮询即可收敛，第一包可能是初值 100。

连接口径：`devs` 是用户选的档位，`transport` 是实际链路，`md_state` 是无线模块状态。三者组合才能判断「USB 有线 / 2.4G 已连 / 蓝牙已连」。**蓝牙模式没有 raw HID 通道**：`replaced_hid_send()` 在 `TRANSPORT_WLS` 下走 `md_send_raw()` → UART，只有 2.4G dongle 会把 raw 包转回 USB HID，所以主机在蓝牙下根本连不上，只能提示切 USB/2.4G。

### 0x2F 上色层（69.2.0 起）

把「单键上色」做成独立图层：固件先在每帧里渲染基础灯效或律动帧，再逐键覆写锁定灯位。因此动态灯效和音乐律动都不会改变已上色的键。

```
[0x2F, op, ...]  →  [0x2F, op, status]
```

| `op` | 名称 | 请求 | 说明 |
|---|---|---|---|
| 0 | SET_MASK | `[0x2F, 0, m0..m16]` | 130 bit 位图，1 = 锁定；一次发完；LSB-first，灯 i 对应 `m[i/8]` 的 bit `i%8` |
| 1 | SET_COLORS | `[0x2F, 1, start, count, H,S, …]` | 单包最多 14 颗，`start + count ≤ 130` |
| 2 | CLEAR | `[0x2F, 2]` | 清空 mask 与颜色 |
| 3 | ENABLE | `[0x2F, 3, on]` | 启停图层，不清数据 |

`status`：0 成功；253 `start + count > 130`；254 单包数量超限或请求过短；255 未知 `op`。

- 颜色只存 H/S，渲染时套当前全局亮度（`rgb_matrix_config.hsv.v`），和逐键记录 0 的自定义效果一致：`H=0,S=0` 是黑，`H=1,S=1` 是白（按全局亮度出光），其余按 HSV 换算。
- 覆写顺序：基础灯效/律动 → 上色层 → Caps/Num/Scroll/Win 指示器。指示灯优先级最高，不受上色层影响。
- 侧灯锚点（逻辑灯 109–129）被锁定时，固件会在覆写后每帧补一次 99 颗从灯镜像，全局亮度变化也同步。
- 69.2.1 起，普通效果路径会等厂商侧灯效果 `hs_rgblight_increase()`（物理灯 115–229）跑完，再补写锁定锚点并只镜像侧灯条。否则 `Fn+Back`（`RL_MOD`）切换侧灯模式时会把前灯条上色整片盖掉；现在锁定格保持，未锁定格继续跟随固件侧灯效果。
- 上色层只存在 RAM；mask 由主机保存并在连接后重推。重启后需要主机重新下发。
- 普通固件效果路径与 `SIGNALRGB` 接管路径都会调用同一个覆写函数，所以按键盘上的灯效键切效果时，锁定键仍保持固定。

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

主键区的 x 坐标只有 22 个唯一值（步进 11.2），侧灯锚点 21 个（同一套网格）。把每颗键的 x 吸附到最近的锚点 x，就得到"每一列对应一个频段"的映射（固件内的 `signalrgb_key_anchor[109]`）：

- x = 0, 11, 22, …, 134, 146, 157, …, 224 各自对应 anchor #0–#20
- x = 145 与 x = 146 是同一个窄键区的两个位置，同属 anchor #13

## 与 nut65-signalrgb 的差异

| 项 | nut65 | 本项目 |
|---|---|---|
| 逻辑灯数 | 96 | **130**（109 键 + 21 锚点） |
| 发送函数 | `raw_hid_send` | **`replaced_hid_send`**（无线架构需要） |
| 状态同步 | 无 | **`signalrgb_sync_mode()`**，用户切走灯效自动释放 |
| 侧灯镜像 | 无 | **`nut108_mirror_leds()`** + `mirror_map[99]` |
| 帧提交 | 无 | **`0x2A`**（69.0.1 起），compact 帧原子 |
| 键区律动 | 整列同亮度 | **`0x2B`** + 预计算行序（69.0.2 起），从下往上亮 |
