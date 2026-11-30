# NUT108 完整驱动 — 设计方案

> **本文已迁移**：[lie-jiu/nut108-driver](https://github.com/lie-jiu/nut108-driver) 的 `docs/design.md` 与 `docs/plan.md` 是活文档（技术栈已定案 Rust，里程碑见 plan.md）。这里保留一份历史副本，不再更新。
>
> 目标：不是"音乐律动小工具"，而是 **NUT108 的一体化驱动**（对齐 [DMLit](https://github.com/MoChaPF/DMLit) 的形态）：连接状态、键位改键、灯效模式、逐键上色、音乐律动、休眠设置、托盘常驻、开机自启。
>
> 本文是设计稿，先定边界与顺序，再动手。

## 0. 结论摘要

| 问题 | 结论 |
|---|---|
| 有现成驱动能直接用吗 | **没有**。唯一形态接近的 DMLit 只适配 VEGA108，且它自己的适配电图明确写着"QMK/VIA 键盘别用 DMLit" |
| 要逆向私有协议吗 | **不用**。NUT108 是 QMK + VIA（协议 12），键位和灯效参数都有标准命令，比 DMLit 那套厂商私有协议省事得多 |
| 需要改固件吗 | **大部分不用**。灯效模式/亮度/速度/颜色、改键、逐键上色、休眠时间全部走现成通道；只有"实时读色""电量""连接方式"需要加命令 |
| 外壳怎么做 | Python + pywebview(WebView2) + HTML，和 DMLit 同构，界面骨架可参考它（MIT） |
| 工作量重心 | 不在协议，在 **UI + 状态管理 + 打包** |

## 1. 先看轮子

| 项目 | 语言 / 形态 | 能不能用 | 值得借鉴的 |
|---|---|---|---|
| [MoChaPF/DMLit](https://github.com/MoChaPF/DMLit) | Python + pywebview，MIT | **不能直接用**：协议层是 VEGA108 逆向出来的 `0xAA` 私有帧，且适配指南第 1 节写着 QMK/VIA 键盘不适用 | 整体形态：`app.py`(HID+状态) + `index.html`(界面) + `layout.json`(键位)；托盘常驻、最小化自动暂停、`state.json` 记忆、PyInstaller 打包（`collect_data_files('webview')`，否则 `window.pywebview.api` 是空对象） |
| [CalcProgrammer1/KeyboardVisualizer](https://github.com/CalcProgrammer1/KeyboardVisualizer) | C++/Qt，607★ | 不能：只驱动 OpenRGB 支持的设备，我们的自定义固件不在设备库里 | 频谱柱渲染、多设备抽象 |
| [zzeneg/qmk-hid-host](https://github.com/zzeneg/qmk-hid-host) | Rust，78★ | 不相关：只做时间/音量/媒体/天气，**没有灯效** | Rust + egui 的托盘形态 |
| [pk-vishnu/lazersync](https://github.com/pk-vishnu/lazersync) | Python，5★，WIP | 思路相同但功能更浅：只发"每段亮几行"，无 GUI、无配色、无 delta | 验证了 Python + FFT + raw HID 这条路可行 |
| [kolbenhans/audio-visualizer-gui](https://github.com/kolbenhans/audio-visualizer-gui) | Rust/egui | 不能：走 VIA/Vial 的 `key_colors` 模块，音频靠 Linux 的 `pactl/parec`，Windows 无采集 | 功能分组方式（音频 / 壁纸取色 / 屏幕取色） |
| [lie-jiu/nut108-via](https://github.com/lie-jiu/nut108-via) | JSON | **直接用**：109 键的 `row,col` + `x/y/w/h` + 键码表 + 自定义键码，正是界面需要的键位数据 | 键位页的数据源，不用手画 |
| SignalRGB + qmk2srgb | 商业软件 | 不能：不认识我们的 `0x29` compact，全量推流快动画有帧撕裂（带宽本身够，2026-11-30 实测 1000 包/s 零丢包） | — |

一句话：**外壳可以照着 DMLit 做，协议层反而是我们自己最熟的部分。**

## 2. 为什么 NUT108 比 DMLit 好做

DMLit 给 VEGA108 做适配，要在厂商网页驱动里注入钩子抓 HID 包，再猜 `0xAA + cmd + len + addr` 的字段含义。NUT108 不需要：

| 需求 | 通道 | 状态 |
|---|---|---|
| 读/写全部层的键位 | VIA `id_dynamic_keymap_get_keycode = 0x04` / `set = 0x05` | 已验证（`nut108_via_dump.py` 导出、`restore-keymap` 写回 550 键，全量 diff = 0） |
| 灯效模式 / 亮度 / 速度 / 颜色 | VIA custom channel `0x07`，`channel = 3`（rgb_matrix），`value_id` 1/2/3/4 | 固件里现成（`quantum/via.c: via_qmk_rgb_matrix_command`） |
| 逐键上色（持久） | 厂商 `rgb_record` 模块 + VIA custom channel（`id_rgbrec_channel / data / buffer`） | 固件里现成，`nut108_rgb.py` 已在用 |
| 休眠时间 | VIA custom channel `id_sleep_timeout = 0x01` | 固件里现成 |
| 音乐律动 / 任意逐灯动画 | 我们自己的 `0x21–0x29`（含 compact） | 已实现 |
| 实时读色 / 电量 / 连接方式 | 无标准通道 | **需加固件命令**（见 §3） |

## 3. 能力矩阵（DMLit 功能 → NUT108 实现）

| DMLit 功能 | NUT108 怎么做 | 要改固件 |
|---|---|---|
| 固件灯效 19 种 | QMK `rgb_matrix` 自带 30+ 种（另加我们的 `SIGNALRGB`），VIA channel 3 / value 2 设模式 | 否 |
| 亮度、速度、颜色 | VIA channel 3 / value 1、3、4 | 否 |
| 方向 | VIA 通道**不暴露** `rgb_matrix_config.flags` | 是（加命令）或不做 |
| 音乐律动（柱状/火山/彩虹波/脉冲） | 已有 `audio` 引擎，21 段 + compact；多形态只是渲染函数不同 | 否 |
| 单键改色（持久） | `rgb_record` 走 EEPROM | 否 |
| 单键改色（临时/动画） | RAM 流式 `0x24`，30 fps | 否 |
| 单键改键 | VIA 0x04/0x05，整层写 | 否 |
| 宏 | QMK `0x0C–0x0F`（macro count / buffer size / get / set） | 否，但需先确认 EEPROM 剩余空间 |
| 休眠时间 | VIA custom channel `id_sleep_timeout` | 否 |
| 实时读色（预览当前灯色） | QMK 没有读回命令 | 是：加 `0x2A GET_LED_RGB`（从 ws2812 缓冲读 130 颗） |
| 电量 | wls 只有 `HS_BAT_CABLE_PIN`（线缆检测），电量在无线模块 `md_*` 里 | 待验证，可能做不了 |
| 有线 / 2.4G 识别 | 固件有 `wireless_get_current_devs()` | 是：加 `0x2B GET_LINK_MODE` |
| 状态记忆 / 托盘 / 自启 | 纯主机侧 | 否 |
| 固件升级 | WB32 DFU + WinUSB 驱动（`nut108_flash.py` 已跑通） | 否 |

> 结论：**先做"不用改固件"的 80%**，固件命令留到最后一批，避免协议和 UI 同时动。

## 4. 架构

```
app/
  nut108_app.py        入口：pywebview 窗口 + Api 桥 + 托盘
  proto/via.py         VIA 协议：键位、灯效参数、custom channel、宏
  proto/srgb.py        0x21–0x29：流式、compact、握手
  engine/audio.py      AudioEngine（从 tools/nut108_stream.py 抽出，可热更参数）
  web/index.html       界面：连接 / 灯效 / 律动 / 键位 / 设置
  web/layout.json      由 nut108-via-v3.json 转出：109 键坐标 + 矩阵位置 + LED 编号
```

关键约束：

- **所有 raw HID 请求串行化**（一把锁）。律动 30 fps 在写、用户点"改键"也在写，不串行就是随机错包。
- **只有采集线程碰 HID**；UI 线程只改参数（`gain/desat/fps` 原子赋值），不直接写设备。
- 律动运行时点"改键" → 先自动停律动，改完再恢复（DMLit 也是这个思路）。
- CLI 保留：`tools/nut108_stream.py` 改成薄壳，复用 `engine/audio.py`，不破坏现有用法。

## 5. 页面

| 页 | 内容 |
|---|---|
| 连接 | 设备名/VID:PID、固件协议版本、灯数 130、compact 支持、连接方式、电量（能读就显示） |
| 灯效 | 模式网格（来自 `rgb_matrix` 效果表）、亮度、速度、颜色轮、方向（待定）。切模式即释放律动 |
| 律动 | 音频源下拉、灵敏度、去白、帧率、**21 段实时频谱预览**、带宽占用条（`包/s / 200`） |
| 键位 | 键盘图（来自 VIA JSON）+ 5 层切换 + 点键改键 + 键码表搜索 + 整层保存/恢复 |
| 逐键上色 | 调色板 + 点键上色 + 批量（全选/WASD/数字键/方向键）+ "写入键盘"（EEPROM）或"仅本次"（RAM） |
| 设置 | 休眠时间、开机自启、关窗口行为、恢复默认、固件刷写入口 |

带宽条不是装饰：这次"运动太快就断"的根因就是 450 包/s 超了 200 的上限，把它可视化，用户自己能判断该不该降帧率。

## 6. 里程碑

| 阶段 | 内容 | 验收 |
|---|---|---|
| P0 | `proto/via.py` + `proto/srgb.py` + 全局 HID 锁；CLI 改薄壳 | `probe` / `audio` / 键位导出三项行为与现在完全一致 |
| P1 | 壳 + 连接页 | 启动 2 s 内显示"已连接 130 灯 · compact ✓" |
| P2 | 灯效页 + 律动页 | 点模式键盘真的变；律动页频谱预览与键盘同步；带宽条显示 90/200 |
| P3 | 键位页 | 读出现有 5 层、改一个键、写回、重新读出校验一致 |
| P4 | 逐键上色 + 设置页 | 上色后断电重启仍在（EEPROM 路径）；休眠时间可改 |
| P5 | 托盘 + 自启 + 状态记忆 + 最小化暂停 | 关窗口进托盘，CPU < 1% |
| P6 | 固件补命令 `0x2A/0x2B` + 打包发布 | 干净机器双击可用；`GET_LED_RGB` 预览准确 |

## 7. 风险

1. **EEPROM 磨损**：`rgb_record` 是持久写，每次上色都在写 flash。UI 上必须把"仅本次（RAM）"作为默认，"写入键盘"要二次确认。
2. **VIA 抢设备**：VIA 网页/客户端占着 raw HID 时我们会写失败 → 启动时探测并提示关掉 VIA。
3. **电量/无线通道未知**：`md_*` 无线模块的电源管理命令没有文档，需要抓 2.4G 通道的包才能确认。列为可选项，做不了就从 UI 撤掉。
4. **方向参数**：QMK VIA 通道不暴露 effect flags，要做只能加命令，收益低，先不做。
5. **打包**：`collect_data_files('webview')` 必须加，否则前端拿不到 `window.pywebview.api`；`hidapi.dll` 要显式 `--add-binary`。
6. **键位图数据**：`nut108-via-v3.json` 第 6 行有 21 个 `h: 0.5` 的伪键（其实是侧灯条占位），渲染时要单独处理，别当成真键。

## 8. 不做的事

- 不 fork DMLit 代码库（协议层 100% 不同，fork 后同步上游成本高于收益）；只参考结构与交互，MIT 允许，注明来源。
- 不做网页版驱动（音频回环要用户每次手点共享屏幕，体验倒退）。
- 不重写 VIA 的完整键码编辑器体验，只做常用集合 + 搜索。
