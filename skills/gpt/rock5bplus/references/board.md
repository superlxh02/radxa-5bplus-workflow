# 设备与家庭内网

设备与工具链于 2026-10-25 通过 SSH 只读复核；下列历史配置记录来自 2026-10-24。主记录：已定位项目根下的 `readme.md`。

## 当前写入约束

2026-10-25 用户要求：板端所有新增、修改、删除仅在 `/home/dev-lxh` 下；临时文件仅在 `/home/dev-lxh/tmp`。`/home/dev-lxh` 当前与系统根 `/` 位于不同设备，开发流每次通过 `doctor` 复核。`bwrap` 已可在普通用户下运行；新开发流借此将系统根只读并把命令写入限定到 home。详细步骤见 [remote-dev.md](remote-dev.md)。

以下 `/data` 挂载、`/root` 备份、系统服务与启动保护路径是既有状态记录，不是新任务允许的写入位置。当前流程读取系统工具 / 库，但不修改这些历史部署。

## 所有权、网络和账号

这是 lxh 自己的开发板，放在家里；Mac 用 Wi-Fi，板子用有线以太网连接同一路由器，通过 `192.168.50.0/24` 内网互通。

```text
Mac ── Wi-Fi ── 家庭路由器 192.168.50.1 ── 以太网 ── ROCK 5B+
                                                  192.168.50.100:22
                 └── 开发板自身 Wi-Fi：DHCP（曾分配 .212）
```

有线接口 `enP4p65s0`，静态 `.100/24`、metric 100；Wi-Fi `wlP2p33s0`，DHCP、metric 600。网关/DNS 都是 `192.168.50.1`，优先走有线。Wi-Fi 地址可能变化，不能把 `.212` 当成固定地址。

```sh
ssh rock5bplus
ssh -o HostName=192.168.50.100 -o HostKeyAlias=rock5bplus.local rock5bplus
ssh -o BatchMode=yes -o ConnectTimeout=8 rock5bplus 'hostname; uname -r; ip -br -4 address'
```

别名由当前 Mac 的 SSH 配置提供；使用 `ssh -G rock5bplus` 核对实际配置位置与 IdentityFile，不固定密钥绝对路径。历史配置为 HostName `rock5bplus.local`、User `dev-lxh`。`.local` 使用 mDNS，必要时用显式 IPv4。保留主机密钥校验，私钥不传到板子。

`dev-lxh` UID 1000，默认 zsh，有 wheel/docker/uucp 等组。SSH 密钥免密不等于 sudo 免密。登录凭据只保存在已定位本机项目的 `.private/board-access.md`，由 Git 忽略；不嵌入 README、skill、脚本、命令历史或任务日志。开发闭环使用普通用户的 SSH 密钥，不需要密码或 sudo。

## 已装环境

- ROCK 5B+ / RK3588 / 16GB RAM（系统约 15GiB），官方 PD 电源。
- 32GB SD（约 29.1GiB）装系统，128GB 板载 eMMC（约 116.5GiB）存用户与 Docker 数据。
- Arch Linux ARM，运行内核 `6.1.75-rockchip-g4867586ad5ce-dirty`；pacman 中另有通用内核包，不等于当前运行内核。
- GNOME/GDM、NetworkManager、sshd、Docker/containerd 开机启动。
- Mihomo v1.19.33 已安装，服务与自启动开启，规则模式，系统代理开启，LAN/TUN 默认关闭；实际用 `rk5b+_clash status` 核实，详见 [clash.md](clash.md)。
- C++/CMake/Clang/GCC、Rust stable/rustup、ARM32/RISC-V 交叉工具、QEMU 已原生安装，用户工具链在 home/eMMC。

## 存储布局

设备编号仅是上次观测，写盘前必须重新识别：

| 挂载或用途 | 来源 |
| --- | --- |
| `/` | SD `/dev/mmcblk1p3`，ext4 |
| `/boot` | SD `/dev/mmcblk1p2`，FAT |
| `/data` | eMMC `/dev/mmcblk0p1`，ext4，标签 `emmc-data` |
| `/home/dev-lxh` | `/data/home/dev-lxh` 绑定挂载 |
| `/var/lib/docker` | `/data/docker` 绑定挂载；data-root `/data/docker` |
| `/var/lib/containerd` | `/data/containerd` 绑定挂载 |

eMMC UUID `41ad34d0-bc18-4550-b014-2c55678f6360`。备份 `/home/dev-lxh` 只覆盖该用户数据，不含 Docker 卷、镜像和系统根。fstab 将这些挂载作为必要依赖。

```sh
ssh rock5bplus 'lsblk -o NAME,SIZE,FSTYPE,LABEL,MOUNTPOINTS; df -h / /boot /home/dev-lxh /data'
ssh rock5bplus 'findmnt -T /home/dev-lxh; findmnt -T /data/docker; docker info --format "{{.DockerRootDir}}"'
ssh rock5bplus 'systemctl is-active sshd NetworkManager docker gdm; systemctl --failed --no-pager'
ssh rock5bplus 'ip -4 route; nmcli -f NAME,UUID,DEVICE connection show --active'
```

NetworkManager profile：有线 UUID `e57dfa99-4581-3fb6-967c-83e3aecadefa`；Wi-Fi UUID `6ecc7d1a-a18b-40ff-beab-4c70ed73704b`。更改前的备份位于 `/root/codex-network-backup.*`。

## 24 小时运行与风扇

系统禁止自动 suspend/hibernate，GNOME 空闲睡眠关闭，Wi-Fi 省电关闭，sshd 开机启动；无显示器也可上电 SSH。屏幕熄灭不代表系统休眠。dev-lxh 已加入 docker 组，docker 无需 sudo。

风扇由内核 pwm-fan 与 step_wise 温控管理。2026-10-24 曾出现约 61°C 不转，满速测试能转；将首个风扇阈值由 60°C 改为 50°C 后，用户确认自动温控下持续转动。已启用 rk5b-fan-threshold.service 开机设置此阈值，保留 2°C 迟滞、85°C 降频和 115°C critical。源码及回退说明在项目 operation-cli/fan/readme.md；停止并禁用该服务恢复原 60°C。低占空比起转不足是可能原因，并未证明唯一根因；sysfs 数值不等于实际转动，仍无 RPM 反馈。

## 启动保护与已修复问题

BSP 内核/启动镜像不是通用 Arch 内核包提供。mkinitcpio 的 systemd hook 曾因旧 BSP 缺少 crypto_lz4 重建失败；已恢复实际启动验证过的 initramfs，并将 `/etc/mkinitcpio.d/linux-aarch64-rockchip-bsp6.1-joshua-git.preset` 的 `PRESETS` 设为空，防止常规包升级破坏 BSP 启动。手动重建先解决兼容性，再决定改 preset。

关键文件：

- `/boot/vmlinuz-linux-aarch64-rockchip-bsp6.1-joshua-git`
- `/boot/initramfs-linux-aarch64-rockchip-bsp6.1-joshua-git.img`
- initramfs 已验证 SHA-256：`276e28d0f06f1c1628bac29f7f4c60669b2ec49b859950ec5fab8ae9bd299988`
- 启动/环境备份 `/root/codex-dev-setup.4eAOjV`；存储迁移备份 `/root/codex-storage-backup.vueVwM`。

GNOME 应用曾因 `LANG=C` 和缺少 GUI 依赖打不开，已切到 `en_US.UTF-8` 并补齐依赖。终端打不开时先看 locale 和用户日志。

VS Code 1.142.0 下载 TLS 错误已通过 Mac 下载同 commit ARM64 CLI/Server 并校验后安装解决；commit `6d62b1d5dace93a33b3a6d3eca1317bd5e15bcb1`，真实 Remote-SSH 窗口连接成功。升级可能需要新包，服务目录 `~/.vscode-server` 在 eMMC，不要为下载失败直接清空扩展和用户数据。

VS Code Remote-SSH 若出现持续显示的“此 shell 正在本地计算机运行”终端，先看隧道与 exec server 是否已连接成功。本机 remote.SSH.showLoginTerminal 曾为 true，已于 2026-10-24 改为 false；这是连接辅助终端显示开关，不代表远端 shell 阻塞。下次重连生效；不要为此 Ctrl+C 杀掉维持连接的辅助终端。需要交互 shell 时在远端窗口新建终端。排查时临时开启显示，结束后恢复关闭。
