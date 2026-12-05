<div align="center">
  <h1>nut108-signalrgb</h1>

  <p><strong>WEIKAV / LEKU NUT108 的 RAM 流式灯效固件与主机工具</strong></p>
  <p>130 颗逻辑灯 · 30 FPS · 不写 EEPROM · 音乐律动 · 逐键上色层</p>

  <p>
    <a href="https://github.com/lie-jiu/nut108-signalrgb/actions/workflows/build-firmware.yml"><img src="https://github.com/lie-jiu/nut108-signalrgb/actions/workflows/build-firmware.yml/badge.svg" alt="固件构建" /></a>
    <a href="https://github.com/lie-jiu/nut108-signalrgb/releases"><img src="https://img.shields.io/github/v/release/lie-jiu/nut108-signalrgb?include_prereleases&display_name=tag" alt="最新版本" /></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/license-GPL--2.0--or--later-blue" alt="许可证" /></a>
  </p>

  <p>
    <a href="#它解决什么问题">为什么</a> · <a href="#功能一览">功能</a> · <a href="#快速开始">快速开始</a> · <a href="#命令与参数">命令</a> · <a href="#固件版本要求">固件版本</a> · <a href="#排障">排障</a> · <a href="#文档">文档</a>
  </p>
</div>

---

## 它解决什么问题

NUT108 原厂固件有 VIA 自定义通道 `rgb_record`，能逐键上色，但**每笔都写 EEPROM**：一次全键盘上色就是几百次 flash 写入，做动画既慢又磨损存储。

这个项目加的是另一条路：新增一个空的自定义灯效 `SIGNALRGB`，raw HID 收到 `0x24` 包时**直接写 rgb_matrix 的 WS2812 帧缓冲**。于是每帧只发变化的灯，完全不碰 flash，主机侧可以稳定推到 30 FPS。附带一套系统回环音乐律动，让侧灯条和主键区一起变成拾音灯。

- 固件侧照 [bhctsntrk/nut65-signalrgb](https://github.com/bhctsntrk/nut65-signalrgb) 的流式补丁结构，移植到 NUT108 的灯表与无线架构
- 协议是 SignalRGB 兼容子集 `0x21`–`0x28`，另加七条自用命令（`0x29`–`0x2F`）；生态兼容性看 `0x22` 协议版本（1.0.6），功能差异看 `0x21` 上报的 69.x.y 自有版本
- 主机侧是纯 Python 脚本：`hidapi` + `numpy` + `soundcard`，无额外运行时

> [!NOTE]
> 当前固件版本 **69.2.1**（`0x21` 回 `[0x21, 69, 2, 1]`）。已在 **Windows + USB 有线** 真机验证；**2.4G 未实测**，蓝牙没有 raw HID 通道、连不上。各功能的验证边界见 [docs/handoff.md](docs/handoff.md)。

## 功能一览

| 能力 | 说明 | 固件要求 |
|---|---|---|
| 流式上色 | `solid` / `rainbow` / `wave` 推 130 颗逻辑灯（109 键 + 21 侧灯锚点），退出后画面保持 | v0.1.0+ |
| 精简推流 | `0x29` compact：主机只推 21 颗锚点，固件铺满键区和 99 颗侧灯从灯，一帧 15 包 → 3 包 | v0.1.0+ |
| 帧提交 | `0x2A` shadow → active 整帧切换，消除跨快照的帧撕裂 | 69.0.1+ |
| 音乐律动 | 系统回环 → 21 段对数频谱；键区按列从下往上亮，侧灯条横向频谱柱 | 69.0.2+ |
| 方向键装饰灯 | `0x2C` 把 `Fn+[` / `Fn+]` 的脉冲动作搬到主机侧；外部芯片无读回，只能「下一档 / 加亮度」 | 69.0.3+ |
| 读当前灯色 | `0x2D` 从 ws2812 帧缓冲读回 130 颗逻辑灯（9 颗/包），用于预览和取证 | 69.1.0+ |
| 设备状态 | `0x2E` 一包回连接方式 / 电量 / 充电 / 接管状态 | 69.1.0+ |
| 上色层 | `0x2F` 在动态灯效或律动之上逐键锁定颜色，重启不保留、由主机重推 | 69.2.0+ |
| 前灯条覆写修复 | 69.2.1 起在厂商侧灯效果之后再补写锁定锚点，`Fn+Back` 切档不会盖掉上色 | 69.2.1 |

**逻辑灯 ≠ 物理灯**：物理链是 230 颗 WS2812，其中 99 颗侧灯从灯由固件内的 `mirror_map` 从 21 个锚点复制，主机只推 130 颗逻辑灯。另有 1 颗 ESC 孤儿灯跟随主灯。完整映射见 [docs/protocol.md](docs/protocol.md#灯映射)。

### 兼容范围

| 项 | 值 |
|---|---|
| 设备 | WEIKAV / LEKU NUT108（**仅限此型号**，不要刷到相近外壳的其他键盘） |
| USB ID | app `342D:E554` · DFU `342D:DFA0` · MCU `WB32FQ95` |
| 传输 | raw HID，usage page `0xFF60` / usage `0x61`，32 字节无 report ID |
| 主机 | Windows + USB 有线已验证；Python 3.8+（依赖版本见 `requirements.txt`） |
| 限制 | 蓝牙无 raw HID；接管期间厂商 battery/charging 与无线 heartbeat 暂停，退出前跑一次 `off` |
| SignalRGB | 协议兼容但没有内置插件；本仓库只提供固件通道与 Python 工具 |

## 快速开始

### 1. 刷固件

从 [Releases](https://github.com/lie-jiu/nut108-signalrgb/releases) 下载 `leku_nut108_signalrgb_v<版本>.bin`（带 `-rc` 的是预发行版）；仓库 `firmware/stock/` 里还有一份早期 v0.1.0 和一份原厂回滚包。刷机前**务必备份键位**：

```bat
python tools\nut108_via_dump.py -o my_keymap.json
python tools\nut108_flash.py go --bin path\to\leku_nut108_signalrgb.bin
```

Zadig / WinUSB 驱动、手动进 DFU、回滚与校验见 [docs/flashing.md](docs/flashing.md)。

### 2. 装依赖

```bat
pip install -r requirements.txt
```

> 只装 `hidapi`，**不要装 `hid`** —— 两个包提供同一个模块名，共存时 `import hid` 会失败。

### 3. 用

```bat
python tools\nut108_stream.py probe
python tools\nut108_stream.py solid FF3300
python tools\nut108_stream.py rainbow
python tools\nut108_stream.py wave
python tools\nut108_stream.py audio
python tools\nut108_stream.py off
```

`probe` 正常应返回 `protocol 1.0.6 / fw 69.2.1 / leds 130 / firmware_type 2`。`off` 把控制权交还固件灯效；`solid` / `rainbow` 的画面在进程退出后仍保持，也要用 `off` 清除。

## 命令与参数

`nut108_stream.py` 的六个模式：`probe`（握手）、`solid <RRGGBB>`（单色，默认 `FF3300`）、`rainbow`、`wave`、`audio`（音乐律动）、`off`（释放接管）。通用参数：

| 参数 | 默认 | 作用 |
|---|---|---|
| `--device` | 当前默认扬声器 | 指定回环设备名；中途切换默认输出需重启进程 |
| `--seconds` | 一直运行 | 定时退出，便于跑对照实验 |
| `--fps` | 30 | 推流帧率 |
| `--gain` | 0.6 | 灵敏度，越大亮区越往右推 |
| `--tilt` | 24 | 低频 shelf 补偿 dB，压低左侧光墙；0 关闭 |
| `--peak` | 0.2 | 最高亮度缩放，降刺眼 / 降灯电流；不影响柱子高度 |
| `--desat` | 0.25 | 高亮去白程度；0 保持饱和（低音不发白） |
| `--floor` | 0 | 无能量频段保留的底光；0 = 纯黑 |
| `--record` | — | `audio` 模式逐帧录制到 npz，用于断灯取证 |

```bat
python tools\nut108_stream.py audio --gain 1.6 --tilt 8 --peak 0.6 --fps 20
python tools\nut108_stream.py audio --device "扬声器 (Realtek)" --seconds 40 --record rec.npz
```

其他工具：

| 工具 | 用途 |
|---|---|
| `nut108_flash.py` | WB32 DFU 刷机：`status` / `keyboot` / `restore` / `flash` / `go` / `restore-keymap` |
| `nut108_via_dump.py` | 导出全部 5 层动态键位（只读，刷机前备份） |
| `nut108_rgb.py` | 原厂 EEPROM 版逐键上色：不刷机也能改静态颜色（`probe` / `paint` / `read` / `demo` 等） |
| `diag_*.py`、`sim_audio.py`、`bench_hid.py`、`test_drop.py` | 带宽 / 阻塞 / 帧撕裂 / 算法诊断，见 [docs/audio.md](docs/audio.md) |

## 固件版本要求

基础改键、灯效与 VIA 逐键上色用原厂固件即可；只有流式通道与扩展命令需要本项目固件。`0x21` 的 69.x.y 是**本项目自有版本**，与 QMK 上游版本无关。

| 版本 | 新增命令 | 对应能力 |
|---|---|---|
| v0.1.0 | `0x21`–`0x29` | 基础流式上色、compact |
| 69.0.1 | `0x2A` | compact 帧提交 |
| 69.0.2 | `0x2B` | 21 段电平，键区从下往上亮 |
| 69.0.3 | `0x2C` | 方向键装饰灯脉冲 |
| 69.1.0 | `0x2D`、`0x2E` | 读色、设备状态 |
| 69.2.0 | `0x2F` | 上色层（锁定单键颜色） |
| **69.2.1** | — | 上色层在厂商侧灯效果之后覆写；当前版本 |

老固件不认识 `0x29` 以后的命令，主机会回退到全量推流并提示升级。命令帧格式、错误码与状态位见 [docs/protocol.md](docs/protocol.md)。

## 设计与实测结论

早期文档里有「~200 包/s 吞吐墙、burst 丢 34%/66%」的说法，**已被 2026-11-30 实测推翻**：那是肉眼数灯的误判。

| 结论 | 依据 |
|---|---|
| 1000 包/s burst 零丢包 | 尾部错误探针 6/6 收到，目视 130 颗全亮（`diag_burst.py`） |
| 全量 30 fps（15 包/帧）也撑得住 | 查询零超时；内容变化时每个 16 ms flush 边界阻塞主循环 ~7 ms（SPI 发送，原厂固件同样存在） |
| 快动画「断」的真凶是帧撕裂，不是带宽 | 全量一帧 15 包跨 16 ms 快照窗口；compact + `0x2A` 把窗口压到近零 |
| 残余「快退中间断」在主机算法 | 凹陷填补跑在时间平滑之前；第六版改为平滑后桥接，`--tilt` 拆掉低频光墙 |

`0x29` / `0x2A` 保留作协议完整性与保险，不是最后一例的对症药。取证链与参数推导见 [docs/audio.md](docs/audio.md)。

## 刷机与回滚

> [!WARNING]
> 刷机前先备份键位，并确认手上有可回滚的固件。`QK_BOOT` 会先执行 `eeconfig_disable()`，把 dynamic keymap 重置回编译默认值；`-t`（解除读保护）有概率连带擦掉 EEPROM。键位备份可用 `restore-keymap` 写回。

- `go` 会临时把 Esc 改成 `QK_BOOT`，等你按一下 Esc 进 DFU，刷完再改回原键码；分步操作用 `keyboot` / `flash` / `restore`
- WB32 刷完常停在 DFU（`342D:DFA0`、灯全灭）：**别急着重刷**，单独跑一次 `wb32-dfu-updater_cli.exe -R` 复位即可
- 回滚：`python tools\nut108_flash.py flash --bin firmware\stock\leku_nut108_stock.bin`，之后按需要 `restore-keymap`
- 原厂 bin 是从自购机器读回的备份，厂商从未公开发布；版权归 WEIKAV / LEKU，仅供同型号持有者回滚，勿商用或再分发

## 排障

| 现象 | 原因 / 处理 |
|---|---|
| `probe` 说固件没响应 `0x22` | 还在原厂固件，先刷本项目固件 |
| 音乐律动抓不到声音 | 抓的是系统回环，必须电脑在出声；手机外放听不到。可用 `--device` 写死设备 |
| 频闪 / 明暗交替 | 外层 python 被杀但 worker 还在推帧。用 `taskkill /F /T /PID <外壳PID>` 整树结束 |
| 刷完自定义键码丢了 | `QK_BOOT` 重置了 dynamic keymap，用 `restore-keymap --json my_keymap.json` 写回 |
| 进 DFU 后 `Not found device` | 用 Zadig 给 `342D:DFA0` 绑 WinUSB，别选成 `E554` 的 HID 接口 |
| 按 Esc 后灯全灭 | 已在 DFU，bootloader 不点灯，属正常 |
| 律动期间电量不更新 | 接管期 `housekeeping_task_user` 被短路，退出先跑 `off`；`0x2E` 另有 1 s 节流的补偿查询 |
| 按灯效键后画面卡住 | 不会：`signalrgb_sync_mode()` 检测到模式被切走就自动释放控制权 |
| VIA / SignalRGB 同时开 | 两边同写会互相覆盖，使用前关掉占用 HID 的网页或软件 |

## 仓库结构

| 路径 | 内容 |
|---|---|
| `firmware/src/signalrgb/` | 流式模块本体（`signalrgb.c` / `.h` / `.mk`） |
| `firmware/patch_nut108.py` | 幂等补丁脚本，给 banroku 的 QMK 源码打 8 处改动 |
| `firmware/stock/` | 原厂回滚包、早期 v0.1.0 固件与来源说明 |
| `tools/nut108_stream.py` | 灯效与音乐律动主工具 |
| `tools/nut108_flash.py` | WB32 DFU 刷机助手 |
| `tools/nut108_rgb.py` / `nut108_via_dump.py` | EEPROM 版逐键上色 / 键位备份 |
| `tools/diag_*.py` 等 | 带宽、阻塞、帧撕裂、算法诊断与离线验证 |
| `docs/` | 协议、音频算法、刷机、交接与方向键装饰灯资料 |
| `.github/workflows/build-firmware.yml` | tag 触发固件构建、符号校验、Release 发布 |

## 文档

| 文档 | 用途 |
|---|---|
| [协议](docs/protocol.md) | `0x21`–`0x2F` 命令帧、错误码、130 灯映射表、与 nut65 的差异 |
| [音频算法](docs/audio.md) | 21 段频谱、平滑 / 桥接 / `--tilt` 的调参与断灯定案链 |
| [刷机与回滚](docs/flashing.md) | Zadig、DFU、刷写、复位、回滚与 EEPROM 写回 |
| [方向键装饰灯](docs/arrow-area-light.md) | D2 脉冲通道的硬件推导与 `0x2C` 限制 |
| [交接状态](docs/handoff.md) | 跨会话真机验收快照、定案链与待办 |
| [编译固件](firmware/README.md) | QMK 源码、工具链、子模块、补丁表与常见坑 |

## 自己编译

NUT108 的板级支持只在 [banroku/qmk_firmware](https://github.com/banroku/qmk_firmware)，上游 QMK 没有。Windows 建议用 QMK MSYS 或按 [firmware/README.md](firmware/README.md) 自建 MSYS2；打补丁后 `make leku/nut108:default`。

```bat
python firmware\patch_nut108.py path\to\qmk_firmware
```

CI 用 `qmkfm/qmk_cli` 容器固定 `banroku/qmk_firmware@8e8ae40` 与四个 lib 子模块，校验补丁后的镜像表条目（100，含 ESC 孤儿灯）和 `SIGNALRGB` / `srgb_raw_hid_rx` / `signalrgb_sync_mode` / `signalrgb_expand_compact` 四个符号。tag `v<版本>` 发正式 Release，`v<版本>-rc<N>` 发预发行版，tag 与 `signalrgb.h` 里的版本不一致会直接构建失败；手动触发只出 artifact。

## 相关仓库

| 仓库 | 内容 |
|---|---|
| [nut108-driver](https://github.com/lie-jiu/nut108-driver) | 主机侧一体化驱动（Rust + Tauri）：改键、宏、灯效、上色、律动、整机备份与刷机 |
| [nut108-via](https://github.com/lie-jiu/nut108-via) | VIA 键盘定义：109 键 row/col、坐标、灯效菜单与自定义键码 |

## 致谢

- [bhctsntrk/nut65-signalrgb](https://github.com/bhctsntrk/nut65-signalrgb) —— 同 OEM 姊妹型号的流式补丁，本项目的结构来源
- [QMK Firmware](https://github.com/qmk/qmk_firmware) 与 [banroku/qmk_firmware](https://github.com/banroku/qmk_firmware) 的 `keyboards/leku/nut108`
- [SRGBmods/qmk-plugins](https://github.com/SRGBmods/qmk-plugins)、[Polyhaze/qmk2srgb](https://github.com/Polyhaze/qmk2srgb) —— SignalRGB 协议参考
- [WestberryTech/wb32-dfu-updater](https://github.com/WestberryTech/wb32-dfu-updater) —— WB32 DFU 工具与驱动

## 许可

固件部分基于 QMK，采用 **GPL-2.0-or-later**（源码头部 SPDX 标注）；`tools/` 下的主机脚本可单独按 MIT 使用。`firmware/stock/` 里的原厂二进制是厂商闭源文件的备份，**不在任何开源许可下分发**。
