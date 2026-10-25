# 安装、移植与内核开发路线

这份方法说明将官方构建流程与用户当前 Arch/BSP 环境分开。具体版本以官方页面及源码分支为准，核对日期 2026-10-24。

## 1. 安装和启动介质

- 官方 [下载页](https://docs.radxa.com/rock5/rock5b/download) 同时列出 5B 和 5B+，选择明确标注 **rock-5b-plus** 的镜像。当前官方 Linux 主线产品是 RadxaOS/Debian；用户现用 Arch 是另一套发行版和启动集成。
- [SD 启动](https://docs.radxa.com/rock5/rock5b/getting-started/install-os/boot_from_sd_card)：Mac 确认 diskutil 的介质容量/身份，下载校验、解压完整性、烧录及读回比对，然后移至板子测试。macOS 不挂载 Linux ext4 不代表卡坏。
- [eMMC](https://docs.radxa.com/rock5/rock5b/low-level-dev/install-os/rkdevtool-emmc) 与 [NVMe](https://docs.radxa.com/rock5/rock5b/getting-started/install-os/nvme)：先确定启动固件与介质链路。NVMe 能枚举不代表已有可用的引导器。用户当前 eMMC 是有数据的 home/Docker 分区，不能直接按新盘安装。
- [SPI 固件](https://docs.radxa.com/rock5/rock5b/low-level-dev/install-os/rkdevtool_spi)：按本 skill 的 rkdeveloptool 参考先选正确存储。SPI、eMMC 和 SD 的旧启动头都可能影响启动判断，不靠“灯亮/不亮”决定擦除。

工作链：BootROM → DDR/SPL/loader → U-Boot 或 UEFI → 内核+DTB/ACPI → initramfs/rootfs → systemd。用户当前是已验证的 SD/UEFI/GRUB/BSP 路径；更换为另一固件栈属于具体移植任务，需要匹配整个链路。

## 2. 系统移植的工作清单

先定板版本、目标发行版、启动介质、功能目标，再选择互相兼容的 loader/BL31、U-Boot/UEFI、内核分支、DTB、firmware、用户态驱动库。

| 层次 | 要解决的问题 |
| --- | --- |
| BootROM / DDR / SPL | RK3588 与本板 DDR 初始化，loader 能否正确识别存储 |
| 启动器 | U-Boot defconfig/板配置或 UEFI 平台支持、启动介质与分区布局 |
| 内核 / 设备树 | 5B+ compatible、regulator/clock/reset/pinctrl、PCIe/USB/GMAC、MMC、thermal、显示/相机 endpoints |
| rootfs | AArch64 ABI、init、根分区 UUID、模块安装位置、initramfs 和挂载依赖 |
| 固件和用户态 | Wi-Fi/BT firmware、GPU/Mesa 或 BSP 库、MPP/RGA、NPU driver/runtime 版本匹配 |
| 验收 | 串口启动、SSH、存储、重启、USB、网口/Wi-Fi、温控，再逐项验证显示/音频/相机/加速 |

用已知可启动配置作基线，每次改变一个层次，保留可回退的启动项。Linux 能进入 shell 不代表 GPU/NPU/编解码全部可用；记录验证范围，不以硬件标称替代实测。

## 3. 官方内核开发路线

官方 [环境准备](https://docs.radxa.com/rock5/rock5b/low-level-dev/build-system/install-env) 推荐 Linux x86_64 + Docker/Dev Container；[内核开发](https://docs.radxa.com/rock5/rock5b/low-level-dev/build-system/kernel) 当前指向：

```sh
git clone --recurse-submodules https://github.com/radxa-pkg/linux-rk2410
# 在该仓库的 Dev Container 中使用官方构建入口：
make deb
```

产物是 Debian 包。这些命令是官方 RadxaOS 构建路径，不是当前 Arch 板子的直接升级命令。Apple Silicon Mac 若运行该 x86 环境涉及 Linux 容器/虚拟机与架构仿真；先检查容器架构。也可使用能承受构建负载的 Linux 主机，避免未经验证就把官方 x86 指令搬到 macOS 宿主。

修改 DTS/Kconfig/驱动后，记录源码 commit、defconfig、toolchain、LOCALVERSION 和产物；内核 Image、modules、DTB/DTBO 与 initramfs 必须来自兼容构建。Arch 集成应使用匹配的 PKGBUILD/打包步骤或隔离安装，而不是在运行系统执行 dpkg -i。

## 4. U-Boot / BSP

官方 [U-Boot 开发](https://docs.radxa.com/rock5/rock5b/low-level-dev/u-boot) 提供 Radxa BSP 工具，当前表列 5B+ 产品 `rock-5b-plus`、profile `rk2410`：

```sh
git clone --recurse-submodules https://github.com/radxa-repo/bsp.git
cd bsp
./bsp --help
./bsp u-boot rk2410 rock-5b-plus --no-build
```

先查看该版本帮助；修改 `.src/u-boot` 后按官方 `--no-prepare-source` 路线保留本地改动，未加该选项可能重新准备源码。编译产物不自动等于已经刷入设备，部署位置、SPI/eMMC 镜像类型要另行核对，不套用 rock-5b 产品名。

## 5. 设备树和模块

先看运行设备树和日志，再对照当前内核分支的 DTS、binding 及原理图：

```sh
uname -r
tr '\000' '\n' < /proc/device-tree/compatible
cat /proc/cmdline
journalctl -b -k --no-pager
ls -l /usr/lib/modules/$(uname -r)/build
```

设备树调试涵盖 pinctrl、clock/reset、regulator、GPIO 极性、总线地址和 endpoint；检查 GPIO/I2C/SPI 是否被现有驱动占用。官方 rsetup overlay 方法属于 RadxaOS；当前 Arch/UEFI 路径是否加载 overlay 必须现场核对，不承诺添加任意 dtbo 就会生效。

外部模块示例（需要与**运行内核完全匹配**且已准备好的源码/headers）：

```sh
make -C /usr/lib/modules/$(uname -r)/build M="$PWD" modules
modinfo ./模块名.ko
```

若 build 链接或 BSP headers 缺失，先准备匹配源码、配置及符号，不能用 pacman 的通用内核 headers 代替当前 BSP。部署模块前检查 vermagic；测试时保存 dmesg/journal，按任务决定是否安装/加载。重新构建 initramfs 还需遵守 board.md 的 BSP 保护记录。

## 6. RadxaOS 镜像与其他系统

官方 [RSDK](https://docs.radxa.com/rock5/rock5b/low-level-dev/rsdk) 采用 [RadxaOS-SDK/rsdk](https://github.com/RadxaOS-SDK/rsdk)，支持容器构建和产品配置；该页说明可在 x86/ARM64 上运行。按当前文档使用 dev container/TUI，选择实际存在的 `rock-5b-plus` 对应项，查看最终产品/镜像配置，构建后检查 out 目录与 manifest。不要照抄页面里 rock-5b 的演示选择。

系统镜像仓库 [radxa-build/rock-5b-plus](https://github.com/radxa-build/rock-5b-plus) 主要承载镜像和构建工作流，内核源码需沿 workflow/包仓库定位。

官方栏目还有 Android、OpenWrt、FydeOS、Windows on ARM 和 [Yocto](https://docs.radxa.com/rock5/rock5b/other-os/yocto)。栏目出现不代表 5B+ 已有完整支持；例如 Yocto 页列举的某些 machine 是 rock-5b，移植到 Plus 需检查/补充板级 machine/DTS 和驱动。完整链接见 official-index.md。
