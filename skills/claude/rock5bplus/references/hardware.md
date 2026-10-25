# 硬件设计、接口与接线

资料核对日期：2026-10-24。官方将 5B 与 5B+ 放在同一栏目，用页内 **ROCK 5B+** 分页；接线前核对 PCB 丝印、引脚 1 方向和板版本。

## 设计资料入口

官方 [5B+ 产品页](https://radxa.com/products/rock5/5bp/)、[硬件接口/引脚表](https://docs.radxa.com/rock5/rock5b/hardware-design/hardware-interface)、[下载汇总](https://docs.radxa.com/rock5/rock5b/download)。

5B+ v1.2 原理图、元件位号、2D DXF 和 3D STEP 的直接链接在 [official-index.md](official-index.md) 的“5B+ 设计文件”中。原理图用于网名、电源和电气关系，位号图用于定位元件，DXF/STEP 用于外壳、开孔和机械干涉。不要把 5B V1.4x 的图纸当成 5B+ v1.2 图纸。

官网说明 v1.2 原理图中的旧 Block Diagram 有接口标注滞后，接口总览优先参考当前说明；实际 **5B+ 是 2 个 PCIe M Key、1 个 B Key，没有 E Key**。[来源](https://docs.radxa.com/rock5/rock5b/download)

## 5B+ 关键组成和区别

RK3588 的 CPU 为 4×Cortex-A76 + 4×Cortex-A55，GPU Mali-G610 MC4，NPU 标称 6 TOPS。本台内存为 16GB，eMMC 为 128GB；产品页支持的规格不等于本台安装规格。5B+ 改为板载 eMMC、板载 Wi-Fi 6/BT、双 M Key、B Key+SIM、独立 PD 输入和全尺寸 HDMI 输入。[产品规格](https://radxa.com/products/rock5/5bp/)

## 接口任务与验证方式

| 接口/设计 | 查看什么、如何验证 | 官方说明 |
| --- | --- | --- |
| eMMC / microSD / SPI NOR | 电压、数据线、启动介质；Linux 用 lsblk/findmnt、串口与 loader rfi | [eMMC](https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/emmc_module)、[SD](https://docs.radxa.com/rock5/rock5b/getting-started/install-os/boot_from_sd_card) |
| 双 M Key NVMe | 5B+ 每槽 PCIe 3.0 x2，核对槽位、供电与散热；用 lspci -nn/-vv、nvme list（工具存在时） | [M Key](https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/pcie-m-key) |
| B Key / SIM | 面向蜂窝模块；Key 形状不代表所有 PCIe/SATA 模块都兼容，核对 USB/SIM 引脚 | [B Key](https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/pcie-b-key) |
| USB-A / Type-C 数据 | 区分 Host/OTG 与 PD 输入，检查线缆、lsusb -t 和 dmesg | [USB](https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/usb) |
| HDMI 输出/输入 | 接显示器使用输出口；输入是采集，不能用作输出；核对 DRM/V4L2 设备 | [HDMI](https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/hdmi)、[HDMI RX](https://docs.radxa.com/rock5/rock5b/app-development/hdmi-rx) |
| MIPI CSI / DSI | 排线针数、方向、电压、sensor/panel、设备树 endpoint 与驱动 | [CSI](https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/mipi-csi)、[DSI](https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/mipi-dsi) |
| 40-pin GPIO / UART / I2C / SPI / PWM | 引脚物理号、SoC GPIO、pinctrl 和 overlay；不要混用编号体系 | [40-pin 测试](https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/pin-40-test)、[libgpiod](https://docs.radxa.com/rock5/rock5b/app-development/gpiod) |
| 风扇 | 电压、接口方向、pwm-fan、thermal cooling/trip；本台已设 50°C 风扇启动阈值，详见 board.md | [风扇](https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/fan) |
| 音频 | 耳机接口、codec、ALSA/PipeWire，硬件有接口不代表当前 BSP 完整支持 | [音频](https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/headphone-jack) |
| 供电/电源键/Maskrom/RTC | 核对板版本、PMIC/电源轨、按键用途及电池接口 | [供电](https://docs.radxa.com/rock5/rock5b/getting-started/power-supply)、[硬件总表](https://docs.radxa.com/rock5/rock5b/hardware-design/hardware-interface) |

更完整的以太网、Wi-Fi/BT、GPIO、显示、存储等接口电气引脚均以官方硬件接口页和原理图为准；本文不复制整套针脚表，以免板版本变化后产生冲突。

## 串口调试

官方 [UART 控制台](https://docs.radxa.com/rock5/rock5b/radxa-os/serial)：40-pin **物理 pin 6 GND，pin 8 板端 TX，pin 10 板端 RX**；USB-TTL RX 接板 TX，USB-TTL TX 接板 RX，共地。使用 3.3V TTL，不接红色供电线，不接 RS-232 电平。

Rockchip 默认 `1500000 baud, 8N1，无流控`。Mac 先枚举 `/dev/cu.*`，原来出现过 `/dev/cu.usbserial-1130`，不要认为这个编号永远存在。串口转换器需要支持 1.5M 波特率；先接串口再上电，保存从 DDR/loader 到 Linux 的完整日志。仅见 DDR 文本不能证明 U-Boot 或内核已经启动。

官方 Mac 示例为 `picocom -b 1500000 -d 8 /dev/tty.usbserial-设备号`；安装方式参见原文。已有 `work/uart_bridge.py` 在之前 Codex 工作目录，可现场确认路径与串口号后复用。

## 供电和硬件调试方法

官方电源页将 5B+ 建议功率列为 40W，并推荐 PD65W，和 5B 的 PD30W 不同；本台用户只确认“官方 PD”，未核对铭牌额定功率。SSD/蜂窝模块会增加负载。[来源](https://docs.radxa.com/rock5/rock5b/getting-started/power-supply)

硬件故障按电源→复位/时钟→DDR→启动存储→外设枚举分层判断；绿灯常亮只表示有限的供电状态，键鼠不亮也不能单独证明镜像坏。40-pin 没有 PMIC PWRON 或唤醒信号；不要把 GPIO 当成外部电源键。通电下不插拔 FPC 或 eMMC；测电源与连接器前以对应原理图定位。[接口依据](https://docs.radxa.com/rock5/rock5b/hardware-design/hardware-interface)
