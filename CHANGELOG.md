# 变更说明

## 未发布 — 固件稳定性与性能三项优化

分支：`fix/signalrgb-active-enable` · 基线：69.2.1 · 提交：`d449347`、`87db584`、`1cdee33`

本次改动不升级 `0x21` 上报的固件版本号，也不改变 `0x22` 协议版本（1.0.6），不需要主机侧强制升级；但 `0x2C` 新增了一个响应状态码，主机按「非 0 即错误」处理即可兼容。

### 1. 修复关灯 / 挂起时 housekeeping 被永久短路

**问题**

`signalrgb_active` 只在 `rgb_matrix_indicators_advanced_kb()` 调用的 `signalrgb_sync_mode()` 中刷新。QMK 在 `rgb_matrix_config.enable == 0`（用户关灯或系统挂起）时 `effect = 0`，`rgb_matrix_task()` 根本不调用 `indicators_advanced()`，于是：

- `signalrgb_active` 滞留为 `true`，`housekeeping_task_user()` 的短路一直生效，原厂 housekeeping 里的电量 `INQVOL` 轮询、充电状态 `md_send_devctrl()`、USB 拔线提示、Win/Mac 层同步与无线睡眠配置全部冻结；`0x2E` 只补了 `INQVOL` 和读脚，补不回其余逻辑。
- 关灯时 `rgb_matrix_none(init=true)` 会把帧缓冲清黑；复亮后若没有重铺脏位，画面会一直全黑到下一次主机推流。

**改动**

- 新增 `signalrgb_tick()`，每轮主循环在 `housekeeping_task_user()` 最前面、短路之前调用；`!rgb_matrix_config.enable` 时清掉 `signalrgb_active`。
- `signalrgb_is_active()` 改为纯读 `signalrgb_active && rgb_matrix_config.enable`。
- `signalrgb_sync_mode()` 重新接管时若 `signalrgb_active` 为 `false`，主动置一次 `signalrgb_mark_repaint()`，复亮后重铺被清黑的帧缓冲。

**协议影响**：无。

### 2. `0x2C` 装饰灯脉冲改为非阻塞状态机

**问题**

`arrow_light_pulse()` 在 raw HID 回调里 `wait_ms(50/100)` 同步等待 D2 脉冲结束，期间主循环停摆 50–100 ms（3–6 个 16 ms 的 WS2812 渲染周期），按键扫描与灯效 flush 均被阻塞，可能丢键或出现灯效顿挫。

**改动**

- `signalrgb_arrow_light()` 只校验 action、拉高 D2 并用 `timer_read32()` 记录到期时间，不再等待。
- `signalrgb_tick()` 到点拉低 D2 并补发 `[0x2C, action, status]`。tick 位于短路之前，因此接管期、关灯或切走灯效都不会把 D2 留高。
- 上一发脉冲未结束时，新命令立即回 `ARROW_LIGHT_BUSY = 3`；避免两发脉宽直接合并（如 50+50=100 ms）触发错误的外部灯控动作。
- 移除 `wait.h`，改用 `timer.h`；`patch_nut108.py` 第 5 步插入 `signalrgb_tick()`；`docs/protocol.md` 同步更新状态码与时序说明。

**协议影响**：新增 `status = 3`（上一发脉冲未结束）。成功响应仍在脉冲结束后才回，「`status=0` 时 D2 已回到低电平」的语义不变；连续操作需等上一发响应或处理 `status=3`。

### 3. 缓存上色层 mask 状态与全局亮度

**问题**

guard 路径每帧无条件执行 `signalrgb_paint_overlay()`（130 次 mask 位测试 + 锁定键 `hsv_to_rgb`）和 `signalrgb_paint_has_anchor()`（21 次位测试）；普通效果路径每帧调用 `signalrgb_paint_has_anchor()` 两次，`0x2E` 再扫 17 字节位图。每帧重铺的唯一目的是感知全局亮度 `rgb_matrix_config.hsv.v` 变化（亮度键 / VIA 改亮度不经过 raw HID，不会置 repaint 脏位）。

**改动**

- 新增 `paint_mask_empty`、`paint_anchor_locked` 缓存标志，由 `signalrgb_paint_mask_refresh()` 在 `0x2F` 的 `SET_MASK` / `CLEAR` 时一次性算出；`signalrgb_paint_mask_is_empty()`、`signalrgb_paint_has_anchor()` 与 `paint_overlay_range()` 改为 O(1) 短路，无锁定锚点时覆写范围收窄到 0–108。
- `signalrgb_tick()` 比对 `paint_last_v` 与 `rgb_matrix_config.hsv.v`，亮度变化时补一次 `signalrgb_mark_repaint()`。
- `patch_nut108.py` 的 guard 路径把 `signalrgb_paint_overlay()` 与 `nut108_mirror_leds()` 移入 `if (repaint)`；普通效果路径保持每帧调用（原厂效果会重刷帧缓冲），但靠缓存标志在无锁键时立即返回。

**协议影响**：无；上色层亮度同步最多滞后一帧（16 ms）。

### 涉及文件

| 文件 | 改动 |
|---|---|
| `firmware/src/signalrgb/signalrgb.c` | 三项主体实现：`signalrgb_tick()`、0x2C 非阻塞脉冲、上色层缓存与亮度脏位 |
| `firmware/src/signalrgb/signalrgb.h` | 新增 `ARROW_LIGHT_BUSY`、`signalrgb_tick()`，更新注释 |
| `firmware/patch_nut108.py` | 第 5 步在 housekeeping 短路前调用 `signalrgb_tick()`；guard 路径上色层移入 `if (repaint)` |
| `docs/protocol.md` | `0x2C` 非阻塞说明、状态码 3 与响应时序限制 |

### 验证结果

| 提交 | CI 运行 | 结论 | `.bin` 大小 | ELF `text / data / bss` | 产物 |
|---|---|---|---|---|---|
| `d449347`（优化 1） | [51594721307](https://github.com/lie-jiu/nut108-signalrgb/actions/runs/51594721307) | success | 69728 B | 67044 / 2684 / 25984 | `firmware-v0.0.0-dev.d449347` |
| `87db584`（优化 2） | [51595776255](https://github.com/lie-jiu/nut108-signalrgb/actions/runs/51595776255) | success | 69848 B | 67164 / 2684 / 25984 | `firmware-v0.0.0-dev.87db584` |
| `1cdee33`（优化 3） | [51600995133](https://github.com/lie-jiu/nut108-signalrgb/actions/runs/51600995133) | success | 69952 B | 67268 / 2684 / 25984 | `firmware-v0.0.0-dev.1cdee33` |

三次 CI 均通过补丁镜像表 100 条与 `SIGNALRGB` / `srgb_raw_hid_rx` / `signalrgb_sync_mode` / `signalrgb_expand_compact` 符号校验。另用宿主 `gcc -fsyntax-only -Wall -Wextra` 检查了有 / 无 `HS_SIDE_LIGHT_MODE_PIN` 两条编译分支，均零告警。

### 待确认事项

- 以上仅为编译与符号验证，**尚未真机验证**：关灯 / 复亮后的电量与画面恢复、`0x2C` 50/100 ms 脉宽在外部灯控芯片上的实际档位切换、上色层亮度同步。
- 若主机在 50–100 ms 内连续点击 `0x2C`，会收到 `status=3`；需确认主机侧按错误处理或重试的表现。
- 普通效果路径下若恰好在 `0x2C` 脉冲期间按下 `Fn+[` / `Fn+]`，原厂 housekeeping 的脉冲状态机可能提前拉低 D2；属低概率边缘场景。
- 三项改动目前仅在分支 `fix/signalrgb-active-enable`，尚未合并到 `main`。
