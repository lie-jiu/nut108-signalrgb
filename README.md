<div align="center">
  <h1>nut108-signalrgb</h1>

  <p><strong>WEIKAV / LEKU NUT108 的 SignalRGB 流式灯效固件</strong></p>
  <p>130 颗逻辑灯 · 30 FPS · 不写 EEPROM · raw HID 0x21–0x2F</p>

  <p>
    <a href="https://github.com/lie-jiu/nut108-signalrgb/actions/workflows/build-firmware.yml"><img src="https://github.com/lie-jiu/nut108-signalrgb/actions/workflows/build-firmware.yml/badge.svg" alt="固件构建" /></a>
    <a href="https://github.com/lie-jiu/nut108-signalrgb/releases"><img src="https://img.shields.io/github/v/release/lie-jiu/nut108-signalrgb?include_prereleases&display_name=tag" alt="最新版本" /></a>
    <a href="LICENSE"><img src="https://img.shields.io/badge/license-GPL--2.0--or--later-blue" alt="许可证" /></a>
  </p>
</div>

---

## 简介

NUT108 原厂固件有 VIA 自定义通道 `rgb_record`，能逐键上色，但**每笔都写 EEPROM**：一次全键盘上色就是几百次 flash 写入，做动画既慢又磨损存储。

本项目新增一个空的自定义灯效 `SIGNALRGB`，raw HID 收到 `0x24` 包时**直接写 rgb_matrix 的 WS2812 帧缓冲**，每帧只发变化的灯，完全不碰 flash。

- 固件结构照 [bhctsntrk/nut65-signalrgb](https://github.com/bhctsntrk/nut65-signalrgb) 的流式补丁，移植到 NUT108 的灯表与无线架构
- 协议是 SignalRGB 兼容子集 `0x21`–`0x28`，另加七条自用扩展命令（`0x29`–`0x2F`）；生态兼容性看 `0x22` 协议版本（1.0.6），功能差异看 `0x21` 上报的 69.x.y 自有版本
- **仅限 WEIKAV / LEKU NUT108**，不要刷到相近外壳的其他键盘；USB ID：app `342D:E554` · DFU `342D:DFA0` · MCU `WB32FQ95`
- 当前固件版本 **69.2.1**（`0x21` 回 `[0x21, 69, 2, 1]`）。已在 **Windows + USB 有线** 真机验证；**2.4G 未实测**，蓝牙没有 raw HID 通道、连不上

## 仓库结构

| 路径 | 内容 |
|---|---|
| `firmware/src/signalrgb/` | 流式模块本体（`signalrgb.c` / `.h` / `.mk`） |
| `firmware/patch_nut108.py` | 幂等补丁脚本，给 banroku 的 QMK 源码打补丁 |
| `firmware/README.md` | QMK 源码、工具链、子模块、补丁表与常见坑 |
| `firmware/stock/` | 原厂回滚包、早期 v0.1.0 固件与来源/校验说明 |
| `docs/protocol.md` | `0x21`–`0x2F` 命令帧、错误码、130 灯映射表 |
| `.github/workflows/build-firmware.yml` | tag 触发固件构建、符号校验与 Release 发布 |

主机侧驱动、刷机工具和灯效控制不在本仓库，见 [nut108-driver](https://github.com/lie-jiu/nut108-driver)。

## 获取固件

从 [Releases](https://github.com/lie-jiu/nut108-signalrgb/releases) 下载 `leku_nut108_signalrgb_v<版本>.bin`（带 `-rc` 的是预发行版）；`firmware/stock/` 里另有一份早期 v0.1.0 和一份原厂回滚包 `leku_nut108_stock.bin`，校验值与来源见 [firmware/stock/NOTICE.md](firmware/stock/NOTICE.md)。刷前用 `certutil -hashfile <文件名> SHA256` 核对校验值。

> [!WARNING]
> 刷机前先备份键位，并确认手上有可回滚的固件。`QK_BOOT` 会先执行 `eeconfig_disable()`，把 dynamic keymap 重置回编译默认值；`-t`（解除读保护）有概率连带擦掉 EEPROM。键位备份与 DFU 刷写步骤见 [nut108-driver](https://github.com/lie-jiu/nut108-driver)。

## 版本与命令

`0x21` 的 69.x.y 是**本项目自有版本**，与 QMK 上游版本无关；基础改键、灯效与 VIA 逐键上色用原厂固件即可，只有流式通道与扩展命令需要本项目固件。

| 版本 | 新增命令 | 对应能力 |
|---|---|---|
| v0.1.0 | `0x21`–`0x29` | 基础流式上色、compact |
| 69.0.1 | `0x2A` | compact 帧提交（shadow → active 整帧切换） |
| 69.0.2 | `0x2B` | 21 段电平，键区从下往上亮 |
| 69.0.3 | `0x2C` | 方向键装饰灯脉冲（D2，50 ms / 100 ms） |
| 69.1.0 | `0x2D`、`0x2E` | 读回 130 颗逻辑灯颜色、设备状态 |
| 69.2.0 | `0x2F` | 上色层（锁定单键颜色，RAM 内） |
| **69.2.1** | — | 上色层在厂商侧灯效果之后覆写；当前版本 |

命令帧格式、错误码与状态位见 [docs/protocol.md](docs/protocol.md)。`0x25` 会把 `rgb_matrix_config.mode` 切到 `SIGNALRGB`；此后每帧渲染前 `signalrgb_sync_mode()` 会检测模式是否被用户按灯效键切走，自动释放控制权，不需要长连接心跳。

**逻辑灯 ≠ 物理灯**：物理链是 230 颗 WS2812，其中 99 颗侧灯从灯由固件内的 `mirror_map` 从 21 个锚点复制，主机只推 130 颗逻辑灯（109 键 + 21 侧灯锚点）。另有 1 颗 ESC 孤儿灯跟随逻辑灯 0。完整映射见 [docs/protocol.md#灯映射](docs/protocol.md#灯映射)。

## 自己编译

NUT108 的板级支持只在 [banroku/qmk_firmware](https://github.com/banroku/qmk_firmware)，上游 QMK 没有。Windows 建议用 QMK MSYS 或按 [firmware/README.md](firmware/README.md) 自建 MSYS2；打补丁后 `make leku/nut108:default`。

```bat
python firmware\patch_nut108.py path\to\qmk_firmware
```

CI 用 `qmkfm/qmk_cli` 容器固定 `banroku/qmk_firmware@8e8ae40` 与四个 lib 子模块，校验补丁后的镜像表条目（100，含 ESC 孤儿灯）和 `SIGNALRGB` / `srgb_raw_hid_rx` / `signalrgb_sync_mode` / `signalrgb_expand_compact` 四个符号。tag `v<版本>` 发正式 Release，`v<版本>-rc<N>` 发预发行版，tag 与 `signalrgb.h` 里的版本不一致会直接构建失败；手动触发只出 artifact。

## 相关仓库

| 仓库 | 内容 |
|---|---|
| [nut108-driver](https://github.com/lie-jiu/nut108-driver) | 主机侧一体化驱动与刷机工具（Rust + Tauri）：改键、宏、灯效、上色、律动、整机备份与刷机 |
| [nut108-via](https://github.com/lie-jiu/nut108-via) | VIA 键盘定义：109 键 row/col、坐标、灯效菜单与自定义键码 |

## 致谢

- [bhctsntrk/nut65-signalrgb](https://github.com/bhctsntrk/nut65-signalrgb) —— 同 OEM 姊妹型号的流式补丁，本项目的结构来源
- [QMK Firmware](https://github.com/qmk/qmk_firmware) 与 [banroku/qmk_firmware](https://github.com/banroku/qmk_firmware) 的 `keyboards/leku/nut108`
- [SRGBmods/qmk-plugins](https://github.com/SRGBmods/qmk-plugins)、[Polyhaze/qmk2srgb](https://github.com/Polyhaze/qmk2srgb) —— SignalRGB 协议参考
- [WestberryTech/wb32-dfu-updater](https://github.com/WestberryTech/wb32-dfu-updater) —— WB32 DFU 工具与驱动

## 许可

固件基于 QMK，采用 **GPL-2.0-or-later**（源码头部 SPDX 标注）。`firmware/stock/` 里的原厂二进制是厂商闭源文件的备份，**不在任何开源许可下分发**。
