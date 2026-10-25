# ROCK 5B/5B+ 官方资料索引

检索/访问日期：2026-10-24。依据 [Radxa 站点地图](https://docs.radxa.com/sitemap.xml) 收集该栏目及合规入口的 **126 个 URL**，逐个 HTTP 获取成功并提取标题。这里是分类链接索引与方法参考，不是整个官网的离线镜像；不声称逐篇操作都在本台板子验证。

Radxa 将 5B/5B+ 放在同一栏目，既有共用说明，也有只适用 5B 的页面。特别是 E Key、Yocto machine、镜像名称、原理图版本，要核对 5B+ 支持。中文与 /en/ 英文页有时更新不同，遇到差异比较原文与源码。

## 5B+ 设计文件与核心入口

- [5B+ 产品规格](https://radxa.com/products/rock5/5bp/)
- [官方下载页：镜像/loader/工具/图纸](https://docs.radxa.com/rock5/rock5b/download)
- [硬件接口/引脚表](https://docs.radxa.com/rock5/rock5b/hardware-design/hardware-interface)
- [5B+ Product Brief PDF](https://dl.radxa.com/rock5/5b%2B/docs/radxa_rock5bp_product_brief_Revision_1.0.pdf)
- [v1.2 原理图 pdf](https://dl.radxa.com/rock5/5b%2B/docs/hw/radxa_rock5bp_v1.2_schematic.pdf)
- [v1.2 位号图 pdf](https://dl.radxa.com/rock5/5b%2B/docs/hw/radxa_rock5bp_v1.2_components_placement_map.pdf)
- [v1.2 2D DXF](https://dl.radxa.com/rock5/5b%2B/docs/hw/radxa_rock5bp_v12_2d.zip)
- [v1.2 3D STP](https://dl.radxa.com/rock5/5b%2B/docs/hw/rock5bp_pcba_3d_V1_2_20250314.stp)

v1.2 原理图旧框图与实际接口有差异；当前 5B+ 为双 M Key + B Key，没有 E Key，详见下载页官方注记。上列原始 PDF/CAD 文件来自官方索引，未下载覆盖用户现有 official_information 目录。

## 官方镜像与开发源码

- [ROCK 5B+ 官方镜像及 workflow](https://github.com/radxa-build/rock-5b-plus)
- [ROCK 5B+ 镜像 releases](https://github.com/radxa-build/rock-5b-plus/releases)
- [RSDK 系统构建工具](https://github.com/RadxaOS-SDK/rsdk)
- [Radxa BSP 工具](https://github.com/radxa-repo/bsp)
- [当前内核开发文档指向 linux-rk2410](https://github.com/radxa-pkg/linux-rk2410)
- [Radxa kernel：选择匹配分支，不默认追 master](https://github.com/radxa/kernel)
- [Radxa U-Boot](https://github.com/radxa/u-boot)
- [Rockchip rkdeveloptool](https://github.com/rockchip-linux/rkdeveloptool)
- [Radxa rkdeveloptool 分支](https://github.com/radxa/rkdeveloptool)
- [Rockchip rkbin：二进制 loader/固件需核对许可与版本](https://github.com/rockchip-linux/rkbin)
- [旧 Radxa Wiki ROCK 5 下载](https://wiki.radxa.com/Rock5/downloads)
- [旧 Wiki 刷机工具](https://wiki.radxa.com/Rock5/install/rockchip-flash-tools)
- [Radxa 社区论坛](https://forum.radxa.com/c/rock5)

下列 loader/SPI/镜像链接是官方页面在检索日期提供的版本，不代表未来最新，也不代表可直接刷入当前 Arch 配置：

- [RK3588_SPL_Loader_v1.15.113.bin](https://dl.radxa.com/rock5/sw/images/loader/rock-5b/release/rk3588_spl_loader_v1.15.113.bin)
- [spi_image.img](https://dl.radxa.com/rock5/sw/images/loader/rock-5b/release/rock-5b-spi-image-gd1cf491-20240523.img)
- [rock-5b-plus_bookworm_kde_r7](https://github.com/radxa-build/rock-5b-plus/releases/download/rsdk-r7/rock-5b-plus_bookworm_kde_r7.output_512.img.xz)
- [ROCK_5B+_Android12_gpt](https://github.com/radxa/manifests/releases/download/android12-radxa-20240708/Rock5BPlus-Android12-rkr14-SD-or-eMMC-20240705-1-gpt.zip)
- [ROCK_5B+_Android12_update](https://github.com/radxa/manifests/releases/download/android12-radxa-20240708/Rock5BPlus-Android12-rkr14-SPI_NVME-20240705-update.zip)

## 栏目与综合入口（2 页）

- [https://docs.radxa.com/compliance/rock5/rock5b](https://docs.radxa.com/compliance/rock5/rock5b)
- [https://docs.radxa.com/rock5/rock5b](https://docs.radxa.com/rock5/rock5b)

## 下载总览（1 页）

- [https://docs.radxa.com/rock5/rock5b/download](https://docs.radxa.com/rock5/rock5b/download)

## 上手、安装和外设接口（23 页）

- [https://docs.radxa.com/rock5/rock5b/getting-started](https://docs.radxa.com/rock5/rock5b/getting-started)
- [https://docs.radxa.com/rock5/rock5b/getting-started/basic-software-conf](https://docs.radxa.com/rock5/rock5b/getting-started/basic-software-conf)
- [https://docs.radxa.com/rock5/rock5b/getting-started/install-os](https://docs.radxa.com/rock5/rock5b/getting-started/install-os)
- [https://docs.radxa.com/rock5/rock5b/getting-started/install-os/boot-from-emmc](https://docs.radxa.com/rock5/rock5b/getting-started/install-os/boot-from-emmc)
- [https://docs.radxa.com/rock5/rock5b/getting-started/install-os/boot_from_sd_card](https://docs.radxa.com/rock5/rock5b/getting-started/install-os/boot_from_sd_card)
- [https://docs.radxa.com/rock5/rock5b/getting-started/install-os/erase_spi-flash](https://docs.radxa.com/rock5/rock5b/getting-started/install-os/erase_spi-flash)
- [https://docs.radxa.com/rock5/rock5b/getting-started/install-os/nvme](https://docs.radxa.com/rock5/rock5b/getting-started/install-os/nvme)
- [https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage](https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage)
- [https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/emmc_module](https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/emmc_module)
- [https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/fan](https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/fan)
- [https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/hdmi](https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/hdmi)
- [https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/headphone-jack](https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/headphone-jack)
- [https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/metal-case](https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/metal-case)
- [https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/mipi-csi](https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/mipi-csi)
- [https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/mipi-dsi](https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/mipi-dsi)
- [https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/pcie-b-key](https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/pcie-b-key)
- [https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/pcie-e-key](https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/pcie-e-key)
- [https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/pcie-m-key](https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/pcie-m-key)
- [https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/pin-40-test](https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/pin-40-test)
- [https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/usb](https://docs.radxa.com/rock5/rock5b/getting-started/interface-usage/usb)
- [https://docs.radxa.com/rock5/rock5b/getting-started/introduction](https://docs.radxa.com/rock5/rock5b/getting-started/introduction)
- [https://docs.radxa.com/rock5/rock5b/getting-started/power-supply](https://docs.radxa.com/rock5/rock5b/getting-started/power-supply)
- [https://docs.radxa.com/rock5/rock5b/getting-started/quick-start](https://docs.radxa.com/rock5/rock5b/getting-started/quick-start)

## 硬件设计与供电引脚（3 页）

- [https://docs.radxa.com/rock5/rock5b/hardware-design](https://docs.radxa.com/rock5/rock5b/hardware-design)
- [https://docs.radxa.com/rock5/rock5b/hardware-design/hardware-interface](https://docs.radxa.com/rock5/rock5b/hardware-design/hardware-interface)
- [https://docs.radxa.com/rock5/rock5b/hardware-design/power_board_from_40pin](https://docs.radxa.com/rock5/rock5b/hardware-design/power_board_from_40pin)

## 底层开发、内核、U-Boot、RSDK、USB 刷机（12 页）

- [https://docs.radxa.com/rock5/rock5b/low-level-dev](https://docs.radxa.com/rock5/rock5b/low-level-dev)
- [https://docs.radxa.com/rock5/rock5b/low-level-dev/build-system](https://docs.radxa.com/rock5/rock5b/low-level-dev/build-system)
- [https://docs.radxa.com/rock5/rock5b/low-level-dev/build-system/install-env](https://docs.radxa.com/rock5/rock5b/low-level-dev/build-system/install-env)
- [https://docs.radxa.com/rock5/rock5b/low-level-dev/build-system/kernel](https://docs.radxa.com/rock5/rock5b/low-level-dev/build-system/kernel)
- [https://docs.radxa.com/rock5/rock5b/low-level-dev/install-os](https://docs.radxa.com/rock5/rock5b/low-level-dev/install-os)
- [https://docs.radxa.com/rock5/rock5b/low-level-dev/install-os/rkdevtool-emmc](https://docs.radxa.com/rock5/rock5b/low-level-dev/install-os/rkdevtool-emmc)
- [https://docs.radxa.com/rock5/rock5b/low-level-dev/install-os/rkdevtool_maskrom](https://docs.radxa.com/rock5/rock5b/low-level-dev/install-os/rkdevtool_maskrom)
- [https://docs.radxa.com/rock5/rock5b/low-level-dev/install-os/rkdevtool_spi](https://docs.radxa.com/rock5/rock5b/low-level-dev/install-os/rkdevtool_spi)
- [https://docs.radxa.com/rock5/rock5b/low-level-dev/install-os/rkdevtool_use](https://docs.radxa.com/rock5/rock5b/low-level-dev/install-os/rkdevtool_use)
- [https://docs.radxa.com/rock5/rock5b/low-level-dev/rk_anti_copy_board](https://docs.radxa.com/rock5/rock5b/low-level-dev/rk_anti_copy_board)
- [https://docs.radxa.com/rock5/rock5b/low-level-dev/rsdk](https://docs.radxa.com/rock5/rock5b/low-level-dev/rsdk)
- [https://docs.radxa.com/rock5/rock5b/low-level-dev/u-boot](https://docs.radxa.com/rock5/rock5b/low-level-dev/u-boot)

## RadxaOS 系统管理与驱动使用（19 页）

- [https://docs.radxa.com/rock5/rock5b/radxa-os](https://docs.radxa.com/rock5/rock5b/radxa-os)
- [https://docs.radxa.com/rock5/rock5b/radxa-os/ap](https://docs.radxa.com/rock5/rock5b/radxa-os/ap)
- [https://docs.radxa.com/rock5/rock5b/radxa-os/apt](https://docs.radxa.com/rock5/rock5b/radxa-os/apt)
- [https://docs.radxa.com/rock5/rock5b/radxa-os/autologin](https://docs.radxa.com/rock5/rock5b/radxa-os/autologin)
- [https://docs.radxa.com/rock5/rock5b/radxa-os/backup](https://docs.radxa.com/rock5/rock5b/radxa-os/backup)
- [https://docs.radxa.com/rock5/rock5b/radxa-os/bootparam](https://docs.radxa.com/rock5/rock5b/radxa-os/bootparam)
- [https://docs.radxa.com/rock5/rock5b/radxa-os/display](https://docs.radxa.com/rock5/rock5b/radxa-os/display)
- [https://docs.radxa.com/rock5/rock5b/radxa-os/fcitx-usage](https://docs.radxa.com/rock5/rock5b/radxa-os/fcitx-usage)
- [https://docs.radxa.com/rock5/rock5b/radxa-os/headless](https://docs.radxa.com/rock5/rock5b/radxa-os/headless)
- [https://docs.radxa.com/rock5/rock5b/radxa-os/mali-gpu](https://docs.radxa.com/rock5/rock5b/radxa-os/mali-gpu)
- [https://docs.radxa.com/rock5/rock5b/radxa-os/media](https://docs.radxa.com/rock5/rock5b/radxa-os/media)
- [https://docs.radxa.com/rock5/rock5b/radxa-os/msodbcsql](https://docs.radxa.com/rock5/rock5b/radxa-os/msodbcsql)
- [https://docs.radxa.com/rock5/rock5b/radxa-os/rsetup](https://docs.radxa.com/rock5/rock5b/radxa-os/rsetup)
- [https://docs.radxa.com/rock5/rock5b/radxa-os/serial](https://docs.radxa.com/rock5/rock5b/radxa-os/serial)
- [https://docs.radxa.com/rock5/rock5b/radxa-os/software](https://docs.radxa.com/rock5/rock5b/radxa-os/software)
- [https://docs.radxa.com/rock5/rock5b/radxa-os/usbnet](https://docs.radxa.com/rock5/rock5b/radxa-os/usbnet)
- [https://docs.radxa.com/rock5/rock5b/radxa-os/user](https://docs.radxa.com/rock5/rock5b/radxa-os/user)
- [https://docs.radxa.com/rock5/rock5b/radxa-os/using-apt](https://docs.radxa.com/rock5/rock5b/radxa-os/using-apt)
- [https://docs.radxa.com/rock5/rock5b/radxa-os/wayland](https://docs.radxa.com/rock5/rock5b/radxa-os/wayland)

## 应用、GPIO、多媒体、GPU/NPU/AI（45 页）

- [https://docs.radxa.com/rock5/rock5b/app-development](https://docs.radxa.com/rock5/rock5b/app-development)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai](https://docs.radxa.com/rock5/rock5b/app-development/ai)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/clip](https://docs.radxa.com/rock5/rock5b/app-development/ai/clip)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/deeplabv3](https://docs.radxa.com/rock5/rock5b/app-development/ai/deeplabv3)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/lprnet](https://docs.radxa.com/rock5/rock5b/app-development/ai/lprnet)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/mobilenet](https://docs.radxa.com/rock5/rock5b/app-development/ai/mobilenet)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/mobilesam](https://docs.radxa.com/rock5/rock5b/app-development/ai/mobilesam)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/ppocr](https://docs.radxa.com/rock5/rock5b/app-development/ai/ppocr)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/ppyoloe](https://docs.radxa.com/rock5/rock5b/app-development/ai/ppyoloe)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/resnet](https://docs.radxa.com/rock5/rock5b/app-development/ai/resnet)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/retinaface](https://docs.radxa.com/rock5/rock5b/app-development/ai/retinaface)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/rkllm-deepseek-r1](https://docs.radxa.com/rock5/rock5b/app-development/ai/rkllm-deepseek-r1)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/rkllm-install](https://docs.radxa.com/rock5/rock5b/app-development/ai/rkllm-install)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/rkllm-qwen2-vl](https://docs.radxa.com/rock5/rock5b/app-development/ai/rkllm-qwen2-vl)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/rkllm-smolvlm2](https://docs.radxa.com/rock5/rock5b/app-development/ai/rkllm-smolvlm2)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/rkllm-usage](https://docs.radxa.com/rock5/rock5b/app-development/ai/rkllm-usage)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/rknn-custom-yolo](https://docs.radxa.com/rock5/rock5b/app-development/ai/rknn-custom-yolo)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/rknn-install](https://docs.radxa.com/rock5/rock5b/app-development/ai/rknn-install)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/rknn-model-zoo](https://docs.radxa.com/rock5/rock5b/app-development/ai/rknn-model-zoo)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/rknn-quick-start](https://docs.radxa.com/rock5/rock5b/app-development/ai/rknn-quick-start)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/rknn-stable-diffusion](https://docs.radxa.com/rock5/rock5b/app-development/ai/rknn-stable-diffusion)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/rknn-toolkit-lite2-yolov5](https://docs.radxa.com/rock5/rock5b/app-development/ai/rknn-toolkit-lite2-yolov5)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/rknn-toolkit-lite2-yolov8](https://docs.radxa.com/rock5/rock5b/app-development/ai/rknn-toolkit-lite2-yolov8)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/rknn-toolkit2-pc](https://docs.radxa.com/rock5/rock5b/app-development/ai/rknn-toolkit2-pc)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/rknn-ultralytics](https://docs.radxa.com/rock5/rock5b/app-development/ai/rknn-ultralytics)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/wav2vec2](https://docs.radxa.com/rock5/rock5b/app-development/ai/wav2vec2)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/whisper](https://docs.radxa.com/rock5/rock5b/app-development/ai/whisper)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/yolo-world](https://docs.radxa.com/rock5/rock5b/app-development/ai/yolo-world)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/yolov8](https://docs.radxa.com/rock5/rock5b/app-development/ai/yolov8)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/yolov8-multi-stream](https://docs.radxa.com/rock5/rock5b/app-development/ai/yolov8-multi-stream)
- [https://docs.radxa.com/rock5/rock5b/app-development/ai/yolov8-seg](https://docs.radxa.com/rock5/rock5b/app-development/ai/yolov8-seg)
- [https://docs.radxa.com/rock5/rock5b/app-development/frigate-rk](https://docs.radxa.com/rock5/rock5b/app-development/frigate-rk)
- [https://docs.radxa.com/rock5/rock5b/app-development/gpiod](https://docs.radxa.com/rock5/rock5b/app-development/gpiod)
- [https://docs.radxa.com/rock5/rock5b/app-development/hdmi-rx](https://docs.radxa.com/rock5/rock5b/app-development/hdmi-rx)
- [https://docs.radxa.com/rock5/rock5b/app-development/moonlight](https://docs.radxa.com/rock5/rock5b/app-development/moonlight)
- [https://docs.radxa.com/rock5/rock5b/app-development/mraa](https://docs.radxa.com/rock5/rock5b/app-development/mraa)
- [https://docs.radxa.com/rock5/rock5b/app-development/openclaw](https://docs.radxa.com/rock5/rock5b/app-development/openclaw)
- [https://docs.radxa.com/rock5/rock5b/app-development/opencv](https://docs.radxa.com/rock5/rock5b/app-development/opencv)
- [https://docs.radxa.com/rock5/rock5b/app-development/qt-cross-compile](https://docs.radxa.com/rock5/rock5b/app-development/qt-cross-compile)
- [https://docs.radxa.com/rock5/rock5b/app-development/redroid](https://docs.radxa.com/rock5/rock5b/app-development/redroid)
- [https://docs.radxa.com/rock5/rock5b/app-development/rga-usage-guide](https://docs.radxa.com/rock5/rock5b/app-development/rga-usage-guide)
- [https://docs.radxa.com/rock5/rock5b/app-development/ros2-humble](https://docs.radxa.com/rock5/rock5b/app-development/ros2-humble)
- [https://docs.radxa.com/rock5/rock5b/app-development/rtsp](https://docs.radxa.com/rock5/rock5b/app-development/rtsp)
- [https://docs.radxa.com/rock5/rock5b/app-development/venv-usage](https://docs.radxa.com/rock5/rock5b/app-development/venv-usage)
- [https://docs.radxa.com/rock5/rock5b/app-development/vscode-remote-ssh](https://docs.radxa.com/rock5/rock5b/app-development/vscode-remote-ssh)

## Android / OpenWrt / Yocto / 其他系统（18 页）

- [https://docs.radxa.com/rock5/rock5b/other-os](https://docs.radxa.com/rock5/rock5b/other-os)
- [https://docs.radxa.com/rock5/rock5b/other-os/android](https://docs.radxa.com/rock5/rock5b/other-os/android)
- [https://docs.radxa.com/rock5/rock5b/other-os/android/app-development](https://docs.radxa.com/rock5/rock5b/other-os/android/app-development)
- [https://docs.radxa.com/rock5/rock5b/other-os/android/app-development/libgpiod](https://docs.radxa.com/rock5/rock5b/other-os/android/app-development/libgpiod)
- [https://docs.radxa.com/rock5/rock5b/other-os/android/app-development/mediacodec](https://docs.radxa.com/rock5/rock5b/other-os/android/app-development/mediacodec)
- [https://docs.radxa.com/rock5/rock5b/other-os/android/getting-started](https://docs.radxa.com/rock5/rock5b/other-os/android/getting-started)
- [https://docs.radxa.com/rock5/rock5b/other-os/android/install-os](https://docs.radxa.com/rock5/rock5b/other-os/android/install-os)
- [https://docs.radxa.com/rock5/rock5b/other-os/android/install-os/emmc](https://docs.radxa.com/rock5/rock5b/other-os/android/install-os/emmc)
- [https://docs.radxa.com/rock5/rock5b/other-os/android/install-os/microsd](https://docs.radxa.com/rock5/rock5b/other-os/android/install-os/microsd)
- [https://docs.radxa.com/rock5/rock5b/other-os/android/install-os/nvme-ssd](https://docs.radxa.com/rock5/rock5b/other-os/android/install-os/nvme-ssd)
- [https://docs.radxa.com/rock5/rock5b/other-os/android/low-level-dev](https://docs.radxa.com/rock5/rock5b/other-os/android/low-level-dev)
- [https://docs.radxa.com/rock5/rock5b/other-os/android/remote-login](https://docs.radxa.com/rock5/rock5b/other-os/android/remote-login)
- [https://docs.radxa.com/rock5/rock5b/other-os/fydeos](https://docs.radxa.com/rock5/rock5b/other-os/fydeos)
- [https://docs.radxa.com/rock5/rock5b/other-os/openwrt](https://docs.radxa.com/rock5/rock5b/other-os/openwrt)
- [https://docs.radxa.com/rock5/rock5b/other-os/openwrt/argon-theme](https://docs.radxa.com/rock5/rock5b/other-os/openwrt/argon-theme)
- [https://docs.radxa.com/rock5/rock5b/other-os/openwrt/install-os](https://docs.radxa.com/rock5/rock5b/other-os/openwrt/install-os)
- [https://docs.radxa.com/rock5/rock5b/other-os/wor](https://docs.radxa.com/rock5/rock5b/other-os/wor)
- [https://docs.radxa.com/rock5/rock5b/other-os/yocto](https://docs.radxa.com/rock5/rock5b/other-os/yocto)

## 附件与机械结构（2 页）

- [https://docs.radxa.com/rock5/rock5b/accessories](https://docs.radxa.com/rock5/rock5b/accessories)
- [https://docs.radxa.com/rock5/rock5b/accessories/3d-case](https://docs.radxa.com/rock5/rock5b/accessories/3d-case)

## FAQ（1 页）

- [https://docs.radxa.com/rock5/rock5b/faq](https://docs.radxa.com/rock5/rock5b/faq)

## 使用与更新

先按任务查看 hardware.md / development.md，再打开需要的原文。新文档可能未进入本次 sitemap；后续检索仍以官网和产品源码为准。此索引没有递归枚举每个下载服务器目录、论坛帖子、所有历史 release 或闭源 SDK，且不把所有 5B 教程宣称为 5B+ 支持。

原文归 Radxa 所有；Radxa Docs 标示 [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/)；这里保留原始链接和归属，方法说明为整理和适配，未复制完整手册。
