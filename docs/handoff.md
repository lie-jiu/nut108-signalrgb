# 交接状态（2026-12-06）

跨会话快照：今天定了什么案、现场什么状态、接下来做什么。技术细节在 [protocol.md](protocol.md) / [audio.md](audio.md)，这里只留状态与待办。

## 现场

- **69.2.1 已出正式版、已刷机、真机自检通过（2026-12-06）**：在 69.2.0 的 `0x2F` 上色层之上，把「覆写顺序」修对——普通效果路径等厂商侧灯效果 `hs_rgblight_increase()`（物理灯 115–229）跑完，再补写 21 个锁定锚点并只镜像侧灯条，`Fn+Back`（`RL_MOD`）切侧灯模式不再把前灯条上色整片盖掉。预发行 `v69.2.1-rc1`（CI run `47545432603` success）bin **69692 B** / SHA256 `9e589357…0cc4`，已刷入并完成 5 层键位备份。

  | 项 | 真机结果（USB 有线，`probe` = 1.0.6 / 69.2.1 / 130 / type 2） |
  |---|---|
  | 锚点覆盖 | `SET_MASK` 锁 109–129 后逐颗读回 **21/21 保持锁定色**，无漏覆盖 ⇒ 修复在**普通效果路径**（未 `0x25` 接管）生效 |
  | 混色定位 | 109–113 红/绿/蓝/白/橙 位置全对；`ENABLE 0` 回基础效果、`ENABLE 1` 恢复锁定色 |
  | 错误码 | `128+3`(131) → 253、`count=15` → 254、未知 `op` → 255，与 [protocol.md](protocol.md#0x2f-上色层6920-起) 一致 |
  | 键位 | 刷前 dump 与刷后 `keymap diff` **5 层 0 差异**（`dist/nut108_keymap_*69.2.1*`） |

  **遗留**：`H=1,S=1`（白）读回 `(65,65,65)`，而同帧红/绿/蓝最大通道只有 **12**，差 5.4 倍且稳定复现 —— `paint_overlay_range()` 的白分支直接 `rgb_matrix_set_color(v,v,v)`，其他色走 `hsv_to_rgb`，两者 V 口径不一致，与文档「白按全局亮度出光」不符。观感/灯珠电流项，不阻塞发布，排 69.2.2 统一。**未验**：`Fn+Back` 手动切档瞬间（无 HID 命令可触发，只能人眼）。

- **69.1.0-rc1 已出包、已刷机、真机验证通过（2026-12-02 19:20）**：tag `v69.1.0-rc1` → CI run `46869530296` success（1m50s），bin **68736 B** / SHA256 `450d35b3…8543`。新增 `GET_LED_COLORS(0x2D)` 与 `GET_DEVICE_STATUS(0x2E)`，版本号 minor +1。`0x2D` 从 QMK 的 `rgb_matrix_ws2812_array` 读当前实际显示颜色（130 逻辑灯索引固定，不随 compact 变，9 颗/包，零新增 RAM）；`0x2E` 一包回电量 / `devs` / `transport` / `md_state` / flags。**关键实现**：接管期间 `housekeeping_task_user` 被 patch 短路，`0x2E` 自己补 `md_inquire_bat()` 与充电脚读取（节流 1 s）。协议见 [protocol.md](protocol.md#0x2d-读色6910-起)。

  | 项 | 真机结果（USB 有线，刷前整片备份 `bc65304c…6846`） |
  |---|---|
  | 刷写 | 269 页 / 68736 B 逐页读回；复位后 20 s 内回 app；`probe` 回 **69.1.0** |
  | 键位 | 刷前 dump 与刷后 `keymap diff` **5 层 0 差异**；`restore-esc` 已写回 `0x29` |
  | `0x2E` | `2e 00 64 00 01 00 03`：bat=100 / devs=USB / transport=USB / md_state=3（DISCONNECTED）/ flags=0x03（充电+充满） |
  | `0x2D` | 9 灯正常返回原厂渐变色；`count=10` → `fe`(254)、`127+9` → `fd`(253)、`121+9`(130 边界) 通过、`count=0` 通过 |
  | compact | `29 01` 后 `27` 回 **21**，读 `109–117` 锚点正常；`122+9` → 253；`29 00` 后 `27` 回 **130** |
  | 接管 | `25` 后 flags **0x07**（多 bit2 接管中），`26` 后回 **0x03** |

  **实测结论**：USB 直连时 `md_state = DISCONNECTED`（无线模块不在线），`md_info.bat` 停在 100 不可信——印证驱动侧「USB 有线不显示电量」的口径。**未验**：2.4G dongle 下往返延迟；接管期间电量是否随时间变化（USB 下看不出）。

- **69.0.3-rc1 已打 tag、CI 构建成功、已刷机（2026-12-01 晚）**：`060fd11`，tag `v69.0.3-rc1`（run `46661723694` 两个 job 全绿，bin `16b6f727…a36`，68520 字节），bin 已下载到 `dist/leku_nut108_signalrgb_v69.0.3-rc1.bin`。新增 `0x2C` 方向键装饰灯脉冲命令，把 `Fn+[` / `Fn+]` 的 D2 硬件动作搬到主机侧（`action` 0 = 切下一档 50 ms / 1 = 加亮度 100 ms，回 `[0x2C, action, status]`）。同步等待到点再拉低，因此接管期间不会把 D2 卡高。协议见 [protocol.md](protocol.md#0x2c-方向键装饰灯脉冲6903-起)，限制见 [arrow-area-light.md](arrow-area-light.md#4-软件控制通道6903-起已实现)。**真机验证**：`probe` 回 `fw 69.0.3 / 装饰灯 0x2C true`；`nut108 light arrow mode` ×2 + `brightness` ×1 三条命令都成功、设备随后仍在线；刷前备份的 5 层键位刷后逐键比对 **0 差异**（`dist/keymap_backup_2026-12-01_pre6903.json`）。**未验**：装饰灯肉眼是否真的换档/加亮、按完 `Fn+[` 后 D2 是否不卡高（需要人手看）。

- **键盘已刷 69.0.2-rc1**：`probe` 显示 `fw: 69.0.2`，从下往上亮已生效；刷前备份的 5 层键位与刷后逐键比对 **0 差异**，Esc=0x29；跑过 3 秒 `audio` 端到端后已 `off` 交还原厂灯效。备份文件 `dist/nut108_keymap_backup_2026-12-01.json`
- **实机跑通（本轮）**：`probe` 69.0.2、`leds=21`（compact 生效）；默认输出为「扬声器 (High Definition Audio Device)」，往该设备播 10s 粉噪+70Hz 鼓点、录 8s（187 帧）验证 **21/21 频段有能量**。随后踩到**双进程抢帧 → 持续频闪**：`Stop-Process` 只杀了 python 外壳，残留 worker 仍在读已切走的 DTC 480（静音）并推黑帧，与跟随默认输出的新进程交替。用 `taskkill /F /T` 清干净后正常；收尾已 `off`，`probe` 回到 `leds=130`，无残留推流进程。坑已写入 [audio.md](audio.md#诊断)
- **git**：main HEAD `7caecc5` 已推送；`v69.0.2-rc1` = **Pre-release**（bin + SHA256SUMS，Action run `46606513972` 两个 job 全 success），`v69.0.1-rc1`、`v0.1.0` 保留；正式 `v69.0.2` 未打
- **取证样本**（离线重放任意算法变体不用重新录音）：
  - `%TEMP%\audio_rec.npz`（40s）、`%TEMP%\audio_rec2.npz`（60s，含 31 帧"尾巴洞"原始证据）
  - 字段：`t / db / v / sm / col`（时间、原始 dB、映射值、平滑值、最终颜色）

## 定案链（详细数据在 docs/audio.md 第五/六版）

1. ~~「~200 包/s 带宽墙、burst 丢 34%/66%」~~ —— 肉眼数灯误判。实测 **1000 包/s 零丢包**（尾部错误探针 6/6 + 目视全亮）
2. 真机制：QMK `ws2812_dirty` 脏门控（静态零开销）+ 16ms flush 快照 + 内容变化时 ~7ms SPI 阻塞（WB32 LLD 行为，原厂固件同样存在，**决策：不碰**）
3. **0x2A 帧提交**（69.0.1 已实现已刷）：合成 A/B 对照（`tools/diag_edge.py`，逐帧相同鼓点快退动画）证明残余断裂**与传输窗口无关**——0x2A 保留是协议完整性，不是对症药
4. 残余"快退中间断"真凶：凹陷填补跑在时间平滑**之前**，盖不住「衰减尾巴-真空-新峰」洞 → **平滑后桥接**修复（31/1406 → 0，全在段 12-17 偏右，与肉眼观察吻合）
5. "左边光墙"：流行曲低频比参考高 20-40dB 常年削顶 → **`--tilt` shelf + 85 分位参考取在倾斜谱上**（右 8 段活动 15%→70%）；当前默认 24dB（15%→70% 是 16dB 时测的）
6. 观感参数定调：`--floor` 默认 **0**（无能量=纯黑是产品语义，断用桥接治、不用底光遮）；`--peak` 用于压亮度；从下往上亮后 `--peak` 只压颜色亮度，不再决定柱子高度
7. 版本约定：改版自有版本走 **69 前缀**（0x21 上报），SignalRGB 兼容性仍走 0x22=1.0.6；CI 按 tag 区分 Release / Pre-release（`-rc` 后缀即预发行），tag 与 `signalrgb.h` 版本不符直接 fail
8. 从下往上亮（69.0.2）：键区每列按 `0x2B` 的电平只点亮底部 N 颗；颜色亮度（`--peak`）与柱子高度解耦，侧灯条保持横向频谱柱；旧主机可从颜色亮度反推电平

## 电流声（已定案）

- **灯珠电流**：`--peak 0.03`（USB 传输 + SPI flush 满载照跑、灯珠近零电流）→ **完全无声**；`--peak 0.6` 音乐律动时仍响。USB 负载 / SPI 时序 / 固件节拍全部排除。⚠ 对照实验不能用 `--peak 0`：画面恒黑 → delta 不发 → SPI 不刷，等于空载
- **静态全亮对照**：`python tools\nut108_stream.py solid FFFFFF --seconds 30`（最大稳态电流、零跳动）→ **无声**。排除“平均电流型供电轨重载啸叫”。
- **定案**：噪声源为**灯珠电流的快速变化（节拍同步 di/dt 型）**，只在律动模式下频闪/明暗切换时出现。
- **后续**：固件层可实施「锚点错峰刷出」（compact 模式下 21 个侧灯锚点提交时刻错开几 ms，避免所有 LED 同时拉电流），下轮 rc 候选考虑。
- 侧灯条硬件线索（D2 MODE 脚、RL1_* 接管期按可能卡高）未排除，但用户不按键时也有声，优先级低；`Fn+[`/`Fn+]` 与 D2 的完整控制路径见 [arrow-area-light.md](arrow-area-light.md)

## 待办

| 项 | 触发条件 |
|---|---|
| ~~打 `v69.1.0-rc1` tag 并刷机验证 `0x2D`/`0x2E`~~ **已完成（2026-12-02 19:20）**：出包→刷写→5 层键位 0 差异→两命令真机通过，见上方现场 | — |
| 真机验 2.4G dongle 下 `0x2D`/`0x2E` 往返延迟 | 把开关拨到 2.4G、插 dongle，用 `nut108 raw` 各发 100 次统计 p95 |
| 真机肉眼确认装饰灯在换档/加亮、按 `Fn+[` 后 D2 不卡高 | 已发 3 条 `0x2C` 且设备仍在线，但颜色/档位没有读回通道，只能人眼看；顺手按一次 `Fn+[` 确认仍生效 |
| ~~打正式 tag `v69.0.2`~~ **已被 69.2.1 取代**：上色层与覆写修复一并进正式版 `v69.2.1`（2026-12-06） | — |
| 上色层白色亮度统一（`H=1,S=1` 实测 65 vs 其它色 12） | 已定位到 `paint_overlay_range()` 白分支与 `hsv_to_rgb` 的 V 口径不一致；改法二选一：白也走 `hsv_to_rgb`，或查 QMK 侧 V 缩放。排 69.2.2 |
| 电流声静态对照（solid FFFFFF 30s） | **已完成**：无声，排除平均电流型 |
| 固件：锚点错峰刷出 | 已判定为 di/dt 型，可排入下轮 rc 候选 |
| 固件：housekeeping 收窄（接管期电池/heartbeat 停、RL1_* 卡 D2） | 独立小活，随时可做 |
| 全量模式（15 包）双缓冲 | 低优先级（audio 默认走 compact） |
| ~~固件：音乐律动“从下往上亮”~~ | **已完成并刷机**：`v69.0.2-rc1` = `0x2B` 推 21 段电平 + `expand_compact` 预计算行序只点亮每列底部 N 颗；侧灯条与全量模式不变，`SIGNALRGB_RISING_ENABLE=0` 可回退 |

## 快速复现

```bat
:: 环境：本机无 QMK 树/MSYS2，固件构建走 GitHub Actions（.github/workflows/build-firmware.yml）
:: 主机工具统一用 uv 临时依赖：
uv run --with hidapi --python 3.12 python tools\nut108_stream.py probe
uv run --with numpy --with soundcard --with hidapi --python 3.12 python tools\nut108_stream.py audio --seconds 40 --record %TEMP%\rec.npz
:: 诊断五件套：diag_bottleneck / diag_burst / diag_stall / diag_gap_live / diag_edge
:: 刷机：Fn+右Shift+Esc 进 DFU → nut108_flash.py flash --bin <bin>；
:: ⚠ 组合参数里的 -R 常不生效，停在 DFU 时单独跑 dist\wb32-dfu-updater_cli.exe -R
```
