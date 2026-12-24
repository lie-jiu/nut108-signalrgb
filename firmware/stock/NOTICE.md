# 固件二进制说明

这个目录放两份**预编译好的固件**，给不想自己搭编译链的人直接用。

**69.0.1 起的新产物一律走 GitHub Releases**（本仓库 Actions 自动构建）：tag 带 `-rc` 等后缀的是**预发行版**（刷机验证用），无后缀的才是**正式发行版**；本目录不再追加新 bin。

| 文件 | 大小 | 用途 |
|---|---|---|
| `leku_nut108_stock.bin` | 70796 字节 | **原厂固件**，刷了本项目后想退回原厂状态时用 |
| `leku_nut108_signalrgb_v0.1.0.bin` | 71612 字节 | 本项目编译产物（含 `0x21`–`0x29` 流式通道），v0.1.0 |

## 校验值

```
60ae5d366ff5fa60d739baf75d22e5f899c2777c89dc0996dd440c8a05797df7  leku_nut108_stock.bin
2f38a903b7355d34eff68de95823ffdcc88c50d9bce21a707b994a209e53e64e  leku_nut108_signalrgb_v0.1.0.bin
```

刷之前对一下 `certutil -hashfile <文件名> SHA256`，不一致就不要刷。

## 原厂固件从哪来

WEIKAV / LEKU 官方**没有公开发布** NUT108 的固件包（`keyboards/leku/nut108/releases/` 里只有说明文字）。这份是从本人自购的机器上、在 DFU 模式里用 `wb32-dfu-updater_cli -U` 读回来的备份，对应 MCU `WB32FQ95`、bootloader `0.4`、USB `342D:E554`。

## 版权

原厂固件是厂商的闭源二进制，版权归 WEIKAV / LEKU 所有。放在这里**不是**任何开源许可下的分发，只是给持有同型号设备的人留一条可回滚的路 —— 请勿商用或再次分发。

更稳妥的做法是**自己备份一份**：刷机前把键盘置入 DFU（`342D:DFA0`），用 `wb32-dfu-updater_cli.exe -U` 读回。读回来的文件同样能用于回滚；刷机工具与步骤见 [nut108-driver](https://github.com/lie-jiu/nut108-driver)。

> 读回需要先解除读保护（`-t`），这一步有概率连带擦掉 EEPROM 里的键位，所以顺序是：**先备份键位 → 再读固件 → 再刷机**。
