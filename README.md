# nut108-signalrgb

给 **WEIKAV / LEKU NUT108** 三模机械键盘加一套 **RAM 流式灯效通道**：130 颗灯（109 键 + 21 段侧灯条）可由电脑实时推送颜色，30 FPS，**不写 EEPROM、不磨损 flash**。附带一个系统音频频谱模式，让侧灯条和主键区变成拾音灯。

- 固件侧：照 [bhctsntrk/nut65-signalrgb](https://github.com/bhctsntrk/nut65-signalrgb) 的流式补丁结构，移植到 NUT108 的灯表与无线架构
- 协议：SignalRGB 兼容（`0x21`–`0x28`），加七条自用命令——精简推流 `0x29`、帧提交 `0x2A`（69.0.1 起）、频段电平 `0x2B`（69.0.2 起，驱动键区从下往上亮）、装饰灯脉冲 `0x2C`（69.0.3 起）、读色 `0x2D` 与设备状态 `0x2E`（69.1.0 起）、上色层 `0x2F`（69.2.0 起，在动态灯效/律动之上锁定单键颜色），所以理论上也能被 SignalRGB + 通用插件驱动
- 主机侧：纯 Python，`hidapi` + `numpy` + `soundcard`，无额外运行时

> 仅验证过 **USB 有线模式**。无线（2.4G / 蓝牙）下 raw HID 走的是 `md_send_raw()`，未做实测。

**相关仓库**：[nut108-via](https://github.com/lie-jiu/nut108-via)（VIA 键盘定义，改键/灯效参数用 `usevia.app` 即可）· [nut108-driver](https://github.com/lie-jiu/nut108-driver)（主机侧一体化驱动，Rust 重写中）。

## 为什么需要刷固件

NUT108 原厂固件有一个 VIA 自定义通道 `rgb_record`，能逐键上色，但每一笔都走 `eeprom_update_byte/block` —— 一次全键盘上色就是几百次 flash 写入，用来做动画会很快磨坏 EEPROM，而且帧率撑不到 20 FPS。

这个补丁加的是另一条路：新增一个空的自定义灯效 `SIGNALRGB`，raw HID 收到 `0x24` 包时**直接写 rgb_matrix 的 ws2812 帧缓冲**，effect 本身不重绘。于是：

- 每帧只发变化的灯（delta），静态画面 30 FPS 平均 2–4 个包
- 完全不碰 flash
- 侧灯条的 99 颗"从灯"由固件里新增的 `nut108_mirror_leds()` 从 21 个锚点复制，主机只需推 130 颗逻辑灯

### 带宽与"断"：2026-11-30 实测翻案

物理灯链是 **230 颗 WS2812**（官方 config.h 的 `RGB_MATRIX_LED_COUNT`；130 只是主机侧逻辑灯数），SPI 输出，刷一轮线上时间约 6.9 ms。QMK 的 rgb_matrix 每 **16 ms** 快照一次帧缓冲，且自带脏标记（`ws2812_dirty`）：内容不变时完全不发 SPI，主循环查询 RTT 仅 ~2 ms。

实测（`tools/diag_bottleneck.py` / `diag_burst.py` / `diag_stall.py`）：

- **1000 包/s burst 零丢包**：130 包狂发后尾部错误探针 6/6 收到，目视 130 颗全亮
- 内容变化时，每个 16 ms flush 边界阻塞主循环 ~7 ms（SPI 发送，WB32 LLD 行为，原厂固件同样有）
- 全量 30 fps（450 包/s）持续 100 帧，查询零超时

早期文档的"~200 包/s 吞吐墙、burst 丢 34%/66%"是肉眼数灯的误判，**已推翻**。传输层随后也被排除：合成 A/B 实验（`tools/diag_edge.py`，逐帧相同的鼓点快退动画，只差 0x2A 提交）**两段都不破**。

快退"中间断"的真凶最终定在**主机算法**：凹陷填补跑在时间平滑之前，盖不住"邻居靠衰减尾巴还亮、本段从没亮过"的平滑后断层——**第六版在平滑后补桥接**修掉，同时用 `--tilt` 低频 shelf 拆掉左侧光墙（详见 [docs/audio.md](docs/audio.md)）。`0x29` compact（3 包/帧）与 69.0.1 的 `0x2A` 帧提交保留：它们把全量 15ms 的跨快照窗口压到近零，属协议完整性与保险，不是这次的对症药。`audio` 模式默认自动开启，老固件自动回退全量并提示。

## 目录

```
firmware/
  patch_nut108.py          幂等补丁脚本（给 QMK 源码打 8 处改动）
  src/signalrgb/           流式模块本体（signalrgb.c/.h/.mk）
  stock/                   预编译固件：原厂 leku_nut108_stock.bin + 本项目 v0.1.0
tools/
  nut108_stream.py         灯效与音乐律动（主工具）
  nut108_flash.py          WB32 DFU 刷机助手
  nut108_rgb.py            EEPROM 版逐键上色（不刷机也能改静态颜色）
  nut108_via_dump.py       导出/备份全部层的动态键位
  diag_audio.py            频谱能量实测诊断
  diag_bottleneck.py       黑盒定位主循环/带宽真值（RTT+背压+尾部探针）
  diag_burst.py            burst 丢包差分实验（尾部错误探针+肉眼双证）
  diag_stall.py            7ms 写阻塞触发条件隔离
  diag_gap_live.py         真实回环逐帧取证（夹断/陡坎扫描）
  diag_edge.py             合成 A/B 撕裂对照实验
  sim_audio.py             归一化算法离线验证
docs/
  protocol.md              0x21–0x2E 协议与 130 灯映射表
  audio.md                 音乐律动的算法与调参（含断灯定案链）
  flashing.md              DFU 驱动、刷机、回滚
  handoff.md               跨会话交接状态（现场/定案/待办）
```

## 快速开始

### 1. 刷固件

直接刷仓库里的 `firmware/stock/leku_nut108_signalrgb_v0.1.0.bin`，或到 **Releases** 下载 CI 构建的 69.x 版本（带 `-rc` 后缀的是预发行版），或自己编（见 [firmware/README.md](firmware/README.md)）。

刷机前**务必备份键位**；回滚用的原厂固件也在仓库里（`firmware/stock/leku_nut108_stock.bin`，校验值见 [firmware/stock/NOTICE.md](firmware/stock/NOTICE.md)）：

```bat
python tools\nut108_via_dump.py -o my_keymap.json
python tools\nut108_flash.py go --bin path\to\leku_nut108_signalrgb.bin
```

DFU 驱动、Zadig 配置、回滚步骤见 [docs/flashing.md](docs/flashing.md)。

### 2. 装依赖

```bat
pip install -r requirements.txt
```

> 只装 `hidapi`，**不要装 `hid`** —— 两个包会抢同一个模块名，装完 `import hid` 直接报错。

### 3. 用

```bat
python tools\nut108_stream.py probe          :: 握手，应返回 protocol 1.0.6 / fw 69.0.2 / leds 130
python tools\nut108_stream.py solid FF3300   :: 全键盘单色（退出后画面保持）
python tools\nut108_stream.py rainbow        :: 静态彩虹
python tools\nut108_stream.py wave           :: 流动波浪
python tools\nut108_stream.py audio          :: 音乐律动（抓系统回环）
python tools\nut108_stream.py off            :: 交还固件控制
```

## 音乐律动

抓的是**系统回环**（默认跟随当前默认扬声器），所以必须是电脑在出声的内容 —— 手机外放它听不到。

21 个频段按对数分布，从左（低音，红）到右（高音，蓝）：

```
列 0  ← 55–73 Hz      红橙
列 10 ← 约 600 Hz     黄绿
列 20 ← 12–16 kHz     青蓝
```

主键区 109 颗灯按真实 x 坐标吸附到最近的侧灯锚点，所以**每一列都跟正下方那颗侧灯同频段**。固件 69.0.2 起键区是**从下往上亮**的频谱柱：每列按自己的电平只点亮底部前 N 颗，电平越高亮得越多；侧灯条仍然是一排横向频谱柱。`--peak` 只压颜色亮度（降电流/降刺眼），不再影响柱子高度。

### 调参

```bat
python tools\nut108_stream.py audio --gain 0.7    :: 更收敛，只有左边几列动
python tools\nut108_stream.py audio --gain 1.6    :: 更灵敏，亮区容易推到中间
python tools\nut108_stream.py audio --tilt 8      :: 低频削减少一点（默认 24dB shelf）
python tools\nut108_stream.py audio --peak 0.6    :: 整体压暗到 60%（降刺眼/降灯电流）
python tools\nut108_stream.py audio --desat 0     :: 颜色更饱和（低频段不发白）
python tools\nut108_stream.py audio --device "扬声器 (Realtek)"   :: 指定回环设备
python tools\nut108_stream.py audio --fps 20      :: 降低帧率
python tools\nut108_stream.py audio --record x.npz :: 逐帧录制，断灯取证用
```

算法细节（为什么要用"85 分位 + 慢速跟随"而不是全局 AGC）见 [docs/audio.md](docs/audio.md)。

## 注意事项

- **接管期间厂商逻辑暂停**：`housekeeping_task_user` 整体短路，电池/充电检测和无线 heartbeat 会停。插着 USB 用灯效时无影响，回到电池管理的状态跑一次 `off`。
- **默认输出只在启动时解析一次**：`audio` 不带 `--device` 时跟随当时的 Windows 默认扬声器，中途切设备要重启它；用 `--device` 可写死。
- **别只杀外层 python**：律动的 worker 是启动器的子进程，`Stop-Process` 只杀掉外壳后它会继续推帧；若它抓的是旧设备（静音），就会和新进程交替出现明暗频闪。停的时候用 `taskkill /F /T /PID <外壳PID>`。
- **按灯效键不会锁死**：`signalrgb_sync_mode()` 检测到 `rgb_matrix_config.mode` 被改走就自动释放控制权，不会把旧画面卡在 framebuffer 里。
- **别用 `QK_BOOT` 进 DFU**：它会先执行 `eeconfig_disable()`，把 dynamic keymap 重置回编译默认值。`nut108_flash.py` 走的是同一条路，所以刷完要检查自定义键码（工具会提示）。
- **`-t` 参数有风险**：解除读保护时可能连带擦掉 EEPROM。键位有备份就能用 `restore-keymap` 写回。
- **生效范围**：只影响 USB 有线模式下的灯效；键盘本身的按键功能、VIA 改键、无线连接都不受影响。

## 致谢

- [bhctsntrk/nut65-signalrgb](https://github.com/bhctsntrk/nut65-signalrgb) —— 同 OEM 姊妹型号的流式补丁，本项目的结构来源
- [QMK Firmware](https://github.com/qmk/qmk_firmware) 与 `banroku/qmk_firmware` 里的 `keyboards/leku/nut108`
- [SRGBmods/qmk-plugins](https://github.com/SRGBmods/qmk-plugins)、[Polyhaze/qmk2srgb](https://github.com/Polyhaze/qmk2srgb) —— SignalRGB 协议参考

## License

GPL-2.0（固件部分衍生自 QMK）。`tools/` 下的主机脚本可单独按 MIT 使用。
