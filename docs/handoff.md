# 交接状态（2026-11-30）

跨会话快照：今天定了什么案、现场什么状态、接下来做什么。技术细节在 [protocol.md](protocol.md) / [audio.md](audio.md)，这里只留状态与待办。

## 现场

- **键盘干净**：接管已全部 `off` 交还原厂灯效；已刷 **69.0.1-rc1**（`probe` 显示 `fw: 69.0.1`，键位无损，Esc=0x29）
- **git**：main HEAD 已推送；`v69.0.1-rc1` = **Pre-release**（bin + SHA256SUMS），`v0.1.0` = Latest
- **取证样本**（离线重放任意算法变体不用重新录音）：
  - `%TEMP%\audio_rec.npz`（40s）、`%TEMP%\audio_rec2.npz`（60s，含 31 帧"尾巴洞"原始证据）
  - 字段：`t / db / v / sm / col`（时间、原始 dB、映射值、平滑值、最终颜色）

## 定案链（详细数据在 docs/audio.md 第五/六版）

1. ~~「~200 包/s 带宽墙、burst 丢 34%/66%」~~ —— 肉眼数灯误判。实测 **1000 包/s 零丢包**（尾部错误探针 6/6 + 目视全亮）
2. 真机制：QMK `ws2812_dirty` 脏门控（静态零开销）+ 16ms flush 快照 + 内容变化时 ~7ms SPI 阻塞（WB32 LLD 行为，原厂固件同样存在，**决策：不碰**）
3. **0x2A 帧提交**（69.0.1 已实现已刷）：合成 A/B 对照（`tools/diag_edge.py`，逐帧相同鼓点快退动画）证明残余断裂**与传输窗口无关**——0x2A 保留是协议完整性，不是对症药
4. 残余"快退中间断"真凶：凹陷填补跑在时间平滑**之前**，盖不住「衰减尾巴-真空-新峰」洞 → **平滑后桥接**修复（31/1406 → 0，全在段 12-17 偏右，与肉眼观察吻合）
5. "左边光墙"：流行曲低频比参考高 20-40dB 常年削顶 → **`--tilt 16` shelf + 85 分位参考取在倾斜谱上**（右 8 段活动 15%→70%）
6. 观感参数定调：`--floor` 默认 **0**（无能量=纯黑是产品语义，断用桥接治、不用底光遮）；`--peak` 用于压亮度
7. 版本约定：改版自有版本走 **69 前缀**（0x21 上报），SignalRGB 兼容性仍走 0x22=1.0.6；CI 按 tag 区分 Release / Pre-release（`-rc` 后缀即预发行），tag 与 `signalrgb.h` 版本不符直接 fail

## 电流声（半结案）

- **已锁定灯珠电流**：`--peak 0.03`（USB 传输 + SPI flush 满载照跑、灯珠近零电流）→ 用户确认**完全无声**；`--peak 0.6` 仍响。USB 负载 / SPI 时序 / 固件节拍全部排除。⚠ 对照实验不能用 `--peak 0`：画面恒黑 → delta 不发 → SPI 不刷，等于空载
- **待测最后一刀**：`python tools\nut108_stream.py solid FFFFFF --seconds 30`（最大稳态电流、零跳动）
  - 响 → 平均电流型：供电轨重载啸叫，软件侧只能压 `--peak`
  - 不响 → 节拍同步 di/dt 型：可做固件「锚点错峰刷出」（21 段提交时刻错开几 ms，下轮 rc 候选）
- 侧灯条硬件线索（D2 MODE 脚、RL1_* 接管期按可能卡高）未排除，但用户不按键时也有声，优先级低

## 待办

| 项 | 触发条件 |
|---|---|
| 打正式 tag `v69.0.1`（自动转正式 Release） | 用户确认新观感（桥接+tilt 版）＋电流声静态对照有结论 |
| 电流声静态对照（命令见上） | 下一条消息就能做 |
| 固件：锚点错峰刷出 | 静态对照判定为 di/dt 型才做 |
| 固件：housekeeping 收窄（接管期电池/heartbeat 停、RL1_* 卡 D2） | 独立小活，随时可做 |
| 全量模式（15 包）双缓冲 | 低优先级（audio 默认走 compact） |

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
