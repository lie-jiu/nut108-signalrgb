# 刷机与回滚

NUT108 用 **WB32FQ95**，bootloader 是 `wb32-dfu`。DFU 模式下的 USB ID 是 `342D:DFA0`（app 模式是 `342D:E554`）。

## 刷之前

```bat
:: 1. 备份全部层的动态键位（只读，安全）
python tools\nut108_via_dump.py -o my_keymap.json

:: 2. 确认手上有原厂固件用于回滚
::    仓库里已带一份：firmware\stock\leku_nut108_stock.bin
::    校验值见 firmware\stock\NOTICE.md，官方从未公开发布过 bin
```

一定要用 **USB 有线**连接 —— 无线模式下改不了动态键位，也进不了 DFU。

## 装 DFU 驱动（只需一次）

Windows 第一次把键盘置入 DFU 时不会自动装驱动，设备会显示成"未知设备"（`CM_PROB_FAILED_INSTALL`，`Service` 为空），此时 `wb32-dfu-updater_cli -l` 会报 `Not found device`。

1. 下载 [Zadig](https://zadig.akeo.ie/)
2. 菜单 **Options → List All Devices**
3. 下拉框选 **`WB Device in DFU Mode (342D DFA0)`**
   ⚠️ 确认是 `342D / DFA0`，不要选成键盘的 `E554` HID 接口
4. 右边驱动保持 **WinUSB**，点 **Install Driver**

装好后设备显示为 `USBDevice` / `Service: WinUSB` / `Status: OK`。

Linux 一般免驱动，直接用 `wb32-dfu-updater_cli` 或 `dfu-util` 即可。

## 刷

```bat
python tools\nut108_flash.py go --bin dist\leku_nut108_signalrgb.bin
```

`go` 会依次做：

1. 读当前 Esc 键值（`layer 0, row 0, col 0`）并记下来
2. 把它临时写成 `QK_BOOT`（`0x7C00`）
3. 等你按一下 Esc → 固件执行 `bootloader_jump()`，键盘断开、进入 DFU
4. 检测到 `342D:DFA0` 后刷入（`-t -R -D`）。⚠️ 实测这个组合里的 `-R` 经常不生效，设备会停在 DFU——属正常，按下一节单独补发 `-R` 即可（2026-11-30 刷 69.0.1-rc1 复现）
5. 等键盘以 app 模式重新枚举，把 Esc 改回原键值

分步做也行：

```bat
python tools\nut108_flash.py keyboot     :: 只改键
:: ...按 Esc...
python tools\nut108_flash.py flash       :: 只刷
python tools\nut108_flash.py restore     :: 只改回 Esc
```

### 刷完设备不回 app

WB32 bootloader 刷完常常停在 DFU 不动（`342D:DFA0`，灯全灭）。**先别再刷一遍**，单独发一次复位就行 —— 实测比拔插更省事：

```bat
wb32-dfu-updater_cli.exe -R
```

`-R` 只是让 bootloader 复位跳转，不带 `-D` 不会写 flash。跑完 `probe` 一次，能返回握手数据就说明回到 app 模式了。

如果复位后还是没动静，再拔掉 USB、等 2 秒插回去。

刷入是否正确可以直接读回校验：

```bat
wb32-dfu-updater_cli.exe -U readback.bin -Z 71300
fc /b readback.bin dist\leku_nut108_signalrgb.bin
```

## 验证

```bat
python tools\nut108_stream.py probe
:: {'protocol': '1.0.6', 'leds': 130, 'firmware_type': 2}
```

返回这个就说明流式模块已在工作。接着 `solid FF3300` 上色验证灯表。

## 回滚

```bat
python tools\nut108_flash.py flash --bin firmware\stock\leku_nut108_stock.bin
```

原厂固件随仓库带着（`firmware/stock/leku_nut108_stock.bin`，70796 字节），来源与校验值见 [firmware/stock/NOTICE.md](../firmware/stock/NOTICE.md)。厂商没有公开发布过这个 bin，所以它是从同型号机器上读回的备份。

回滚只覆盖 app 区，**不会恢复 EEPROM 里的键位** —— 刷完记得 `restore-keymap` 写回备份。

## 常见问题

| 现象 | 原因 / 处理 |
|---|---|
| 按 Esc 后键盘灯全灭 | **已经在 DFU 里**。bootloader 不点灯，属正常 |
| 工具报 `Not found device` 但键盘确实不亮 | DFU 设备没绑驱动，去装 Zadig/WinUSB |
| 刷完灯效键失效、自定义键码丢了 | `QK_BOOT` 会先执行 `eeconfig_disable()`，把 dynamic keymap 重置回编译默认值。用 `restore-keymap` 写回 |
| 刷完完全没反应 | 拔插 USB；仍不行就用手动方式进 DFU（见下）再刷回 stock |
| `-t` 之后键位乱了 | `-t`（解除读保护）有概率连带擦 EEPROM，用备份写回即可 |

### 手动进 DFU

工具自动改键失败时的兜底：

1. 拔掉 USB
2. **按住 Esc 不放**，插上 USB（部分批次是 `Fn + 右Shift + Esc`）
3. 设备管理器里出现 `342D:DFA0` 即成功

`QK_BOOT` 也可以从 VIA 直接写到任意键上按一下 —— 但记住它会清 EEPROM 配置。

## EEPROM 写回

```bat
python tools\nut108_flash.py restore-keymap --json my_keymap.json
```

按 `{"layers": N, "keymap": {"0": [[...]], ...}}` 的结构逐层逐键写回，写完会重新读一遍确认。
