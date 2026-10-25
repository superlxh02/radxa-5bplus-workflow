# Homebrew rkdeveloptool 与 USB 恢复

2026-10-24 实机检查：Homebrew 安装的 `rkdeveloptool`，位置在每次操作前用 `command -v rkdeveloptool` 确认，不固定 Homebrew 前缀；当时版本 `1.32`，Homebrew formula 为 `igorkha/rkdeveloptool/rkdeveloptool`，依赖 libusb。它是 Linux/macOS 的 USB Rockchip 工具；Windows 工具 RKDevTool 是另一个程序。不要将 SSH/SFTP 网络端口与 Maskrom USB 连接混淆。

## 安装信息和命令帮助

```sh
command -v rkdeveloptool
rkdeveloptool -v
rkdeveloptool -h
brew info igorkha/rkdeveloptool/rkdeveloptool
# 仅当未安装时：
brew install igorkha/rkdeveloptool/rkdeveloptool
```

Homebrew tap 是第三方打包，源码上游为 [Rockchip rkdeveloptool](https://github.com/rockchip-linux/rkdeveloptool)；Radxa 也提供 [分支](https://github.com/radxa/rkdeveloptool)。以本机帮助输出确认功能，不假设其他版本支持 `cs`。

## Maskrom 与存储识别

先按 [5B/5B+ Maskrom 官方步骤](https://docs.radxa.com/rock5/rock5b/low-level-dev/install-os/rkdevtool_maskrom) 核对 **5B+** 的按键及 OTG/数据 Type-C 位置。5B+ 有独立 PD 电源口，不要把仅供电连接当成 USB 数据连接。使用支持数据的线，进入 Maskrom 后：

```sh
rkdeveloptool ld
# 下载 loader 到内存，初始化 DDR/存储；此步骤不是永久烧录 bootloader：
rkdeveloptool db /绝对路径/rk3588_spl_loader_v1.15.113.bin
rkdeveloptool rci
rkdeveloptool rcb
rkdeveloptool rfi
```

本机帮助明确支持 `cs`：`1=eMMC`、`2=SD`、`9=SPINOR`。**db 后默认选中的介质不一定是 SPI。** 之前这台板子 `rfi` 首先显示约 119276 MB 的 Samsung eMMC；切换后才显示 16 MB SPI。不能只看到 Downloading bootloader succeeded 就直接 ef。

```sh
# 选择并核实 SPI：
rkdeveloptool cs 9
rkdeveloptool rfi
# 选择并核实 eMMC：
rkdeveloptool cs 1
rkdeveloptool rfi
```

每次重新进入 Maskrom、重新加载 loader 或重置后都重新核实所选介质。命令卡住时，不无限追加 db/读取；先记录最后响应，检查 USB、供电和设备占用，必要时协调重新进入 Maskrom。

## 读取备份

先按当前 skill 定位并确认 `project_root`。以下示例在已核实 SPI 为 16 MiB 后，读取其全部 32768 个 **512 字节扇区**，输出到本次项目的 `backup/firmware`，不写入 skill 安装目录或历史项目位置：

```sh
rkdeveloptool cs 9
rkdeveloptool rfi
backup_dir="$project_root/backup/firmware"
backup_file="$backup_dir/spi-$(date +%Y%m%dT%H%M%S).img"
mkdir -p "$backup_dir"
test ! -e "$backup_file" || exit 1
rkdeveloptool rl 0 32768 "$backup_file"
shasum -a 256 "$backup_file"
```

`rl <起始扇区> <扇区数量> <输出文件>`；`wl <起始扇区> <输入文件>`。长度单位不是字节。eMMC 读取长度应根据当前容量/分区计算，不能照抄 SPI 的 32768。备份文件为 00/FF 混合并不能单凭该统计判断固件完整或是否擦除干净；结合启动头、扇区位置与串口日志判断。

## 写入/擦除命令说明

这是操作参考，不是让 agent 在普通诊断时执行的脚本。只有用户当前目标需要写盘时，才在匹配 loader、镜像、目标介质和备份后执行相应命令。

| 命令 | 作用 |
| --- | --- |
| `db loader.bin` | 将 loader 送入内存执行 |
| `ul loader.bin` | 升级存储中的 loader，与 db 不同 |
| `cs 1/2/9` | 切换 eMMC / SD / SPI NOR |
| `rfi` / `rid` / `ppt` | 查看当前存储容量、ID、分区 |
| `rl start count file` | 读扇区至本地文件 |
| `wl start image` | 将原始镜像写入所选存储 |
| `wlx partition image` | 按分区名写入，先核对当前分区 |
| `gpt file` / `prm file` | 写分区表/parameter，改变磁盘布局 |
| `ef` | 擦除当前所选存储 |
| `rd` | 重启设备，连接会中断 |

例如用户明确要求写 SPI 固件时，顺序是 `db` → `cs 9` → `rfi` 确认 16MB → 必要备份 → `wl 0 /路径/spi.img` → `rd`。若明确要求擦 SPI，写入动作替换为 `ef`。不要未经介质选择直接套用官方跨平台示例的 ef。

用户 eMMC 已有 home、Docker 和 containerd。对 eMMC 执行 ef、wl、gpt 会破坏当前数据布局。无关 SSH、网络或桌面故障不需要这些操作。

官方参考：[SPI](https://docs.radxa.com/rock5/rock5b/low-level-dev/install-os/rkdevtool_spi)、[eMMC](https://docs.radxa.com/rock5/rock5b/low-level-dev/install-os/rkdevtool-emmc)、[工具概览](https://docs.radxa.com/rock5/rock5b/low-level-dev/install-os/rkdevtool_use)、[旧版 Mac/Linux 工具说明](https://wiki.radxa.com/Rock5/install/rockchip-flash-tools)。
