# 编译固件

## 1. 取源码

NUT108 的板级支持**只在** [`banroku/qmk_firmware`](https://github.com/banroku/qmk_firmware) 里（上游 QMK 没有 `keyboards/leku/nut108`）。

Windows 上直接 `git clone` 大概率失败：

```
error: invalid path 'keyboards/et/k739/releases/et7499_k749_via_v1.hex:Zone.Identifier'
```

仓库里混进了含 `:` 的文件名，NTFS 不接受。改用 tarball：

```bash
curl -L -o qmk.tar.gz https://ghfast.top/https://github.com/banroku/qmk_firmware/archive/refs/heads/master.tar.gz
tar -xzf qmk.tar.gz --exclude='*:Zone.Identifier' --one-top-level=qmk_firmware --strip-components=1
```

## 2. 工具链

### 路线 A：QMK MSYS（省事，推荐）

从 [qmk/qmk_distro_msys](https://github.com/qmk/qmk_distro_msys/releases) 装 `QMK_MSYS.exe`（约 600 MB），它自带 ARM GCC、`make`、`qmk` CLI。

### 路线 B：自建 MSYS2（本项目实际使用的路线）

```bash
# MSYS2 基础环境（清华镜像）
pacman -Syu --noconfirm
pacman -S --noconfirm make git python python-pip \
    mingw-w64-ucrt-x86_64-arm-none-eabi-toolchain
```

注意包名 —— `mingw-w64-x86_64-arm-none-eabi-gcc` **不存在**，正确的是 `ucrt-x86_64-arm-none-eabi-toolchain`。

`qmk` CLI 会检查 `'mingw64' in sys.executable`，所以虚拟环境路径里必须带 `mingw64`：

```bash
python -m venv /path/to/mingw64-venv
/path/to/mingw64-venv/Scripts/pip install qmk
export MSYSTEM=MINGW64
export USERPROFILE="C:/Users/<you>"     # 只设 HOME 不够，Windows 版 Python 认 USERPROFILE
```

## 3. 补齐 lib 子模块

tarball 里没有 git submodule，这几个要按 QMK 的版本手动放进去（`lib/` 下）：

| 目录 | 仓库 | 提交 |
|---|---|---|
| `lib/chibios` | qmk/ChibiOS | `8bd61b80` |
| `lib/chibios-contrib` | qmk/ChibiOS-Contrib | `ce623329` |
| `lib/printf` | qmk/printf | `c2e3b4e1` |
| `lib/lufa` | qmk/lufa | `549b9732` |

缺哪个编译就会报对应路径不存在（例如 `startup_wb32fq95xx.mk: No such file or directory`）。

## 4. 打补丁

```bash
python patch_nut108.py /path/to/qmk_firmware
```

脚本会做 8 处改动，幂等（重复执行会直接退出）：

| # | 文件 | 改动 |
|---|---|---|
| 0 | `signalrgb/` | 复制模块目录进 keymap |
| 1 | `nut108.c` | 引入 `signalrgb.h` |
| 2 | `nut108.c` | 把 `rgb_matrix_indicators_advanced_kb` 里的 99 条 `mirror_map` 提升到文件作用域，封装 `nut108_mirror_leds()` |
| 3 | `nut108.c` | 函数内的内联镜像循环改为调用 |
| 4 | `nut108.c` | indicators 开头加 `signalrgb_sync_mode()` 短路 |
| 5 | `nut108.c` | `housekeeping_task_user` 开头同样短路 |
| 6 | `rgb_matrix_user.inc` | **末尾**追加 `RGB_MATRIX_EFFECT(SIGNALRGB)` |
| 7 | `wls/wls.c` | `via_command_kb()` 里拦截 raw HID |
| 8 | `post_rules.mk` | 引入 `signalrgb.mk` |

第 6 步必须追加在**末尾** —— 自定义 effect 的枚举值等于它在文件里的出现顺序，插在已有 effect 前面会让 EEPROM 里存的 `rgb_matrix_config.mode` 整体偏移一位，刷完用户的灯效会跳到别的效果上。

校验：输出 `镜像表条目：99（应为 99）`。

## 5. 编译

```bash
cd /path/to/qmk_firmware
make leku/nut108:default
```

产物在 `src/.build/leku_nut108_default.bin`（约 71 KB）。

```bash
make leku/nut108:default:clean    # 清理
```

### 内存占用参考

```
   text    data     bss     dec     hex
  67812    1256    ...             ...      ← flash 71300 字节，芯片 256 KB
```

## 6. 验证符号

```bash
arm-none-eabi-nm src/.build/leku_nut108_default.elf | grep -E "SIGNALRGB|srgb_raw_hid_rx|signalrgb_sync_mode"
```

应能看到 `T SIGNALRGB`、`T srgb_raw_hid_rx`、`T signalrgb_sync_mode`。

## 常见坑

| 报错 | 处理 |
|---|---|
| `It seems you are not using the MINGW64 terminal` | venv 路径要含 `mingw64`，并设 `MSYSTEM=MINGW64` |
| `Could not determine home directory` | 设 `USERPROFILE`（不是 `HOME`） |
| `No rule to make target 'leku/nut108:default'` | `qmk list-keyboards` 在 Windows 输出反斜杠路径，`Makefile` 用 `/` 精确匹配。用 shell wrapper 把 `\` 换成 `/`，或直接用 `make` 的完整目标 |
| `HIDClassCommon.h: No such file` | 缺 `lib/lufa` |
| 找不到 `replaced_hid_send` | 这是 `keyboards/linker/wireless/md_raw.c` 导出的，编译时 `wls` 必须在源列表里（NUT108 默认就是） |
