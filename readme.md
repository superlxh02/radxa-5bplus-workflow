# Radxa ROCK 5B+

一台常开在家里的 RK3588 开发板，装 Arch Linux ARM，不接显示器，从 Mac 走局域网 SSH 使用。它承担两件事：

- **居家远程开发**：本地改代码，板端用真实工具链构建、测试、运行，结果回传。需要 ARM64 原生行为、容器环境或长时间编译时，比在笔记本上跨架构模拟更可靠，也方便交给 AI 反复迭代。
- **板端 Linux 运维**：系统与内核、代理、温控、文件传输和 Web 面板这些日常维护，也有对应的命令行工具和说明。

不需要公网 IP，不需要端口转发，也不需要显示器。仓库由三部分组成：

| 部分 | 内容 |
| --- | --- |
| **开发工作流** | `rk5b+_dev`：源码同步 → 板端构建 → 测试 → 运行 → 结果回收 |
| **运维工具** | 测速、备份、上传、代理、温控等自制命令行工具，外加一个 Web 面板 |
| **板端资料** | 硬件、内核、刷机与官方文档索引，同时以 agent skill 形式提供 |

```text
Mac ── Wi-Fi ── 家庭路由器 192.168.50.1 ── 以太网 ── ROCK 5B+ 192.168.50.100:22
```

- [快速开始](#快速开始)
- [仓库结构](#仓库结构)
- [工具集](#工具集)
- [远程开发闭环](#远程开发闭环)
- [运维工具](#运维工具)
- [板端环境](#板端环境)
- [网络与登录](#网络与登录)
- [构建与刷机](#构建与刷机)
- [资料与 agent skill](#资料与-agent-skill)
- [约束与凭据](#约束与凭据)

## 快速开始

| 位置 | 依赖 |
| --- | --- |
| Mac | Go 1.24+（CLI；面板使用 Go 1.26.10）、Python 3、ssh / sftp / rsync、`~/.ssh/config` 中已配好 `rock5bplus` 别名 |
| 板端 | Python 3、rsync、SFTP；沙箱模式另需 bwrap，代理工具另需 python-yaml |

**1. 克隆并编译**（Mac）

```sh
git clone git@github.com:superlxh02/radxa-5bplus-workflow.git
cd radxa-5bplus-workflow
./operation-cli/build.sh     # 编译 CLI 并跑单元测试，产物复制到 operation-cli/bin
```

**2. 连接开发板**

```sh
ssh rock5bplus               # ~/.ssh/config 已配好别名与密钥
```

**3. 跑一遍闭环**（回到 Mac 上的仓库根）

```sh
# 检查板端环境与工具链
./operation-cli/bin/rk5b+_dev doctor --config workspace/remote-demo/.rkdev.json

# 同步 → 板端构建 → 测试 → 运行 → 回收结果
./operation-cli/bin/rk5b+_dev cycle --config workspace/remote-demo/.rkdev.json
```

命令均在仓库根执行；`workspace/remote-demo` 是可直接运行的 C++ / CTest 示例。Git 不包含预编译 CLI，首次克隆后需先执行 `operation-cli/build.sh`，生成当前系统和 CPU 架构的工具。

仓库可以移动或改名，工具、备份与工作区路径都由当前项目根推导，不依赖固定绝对路径。目录名与 GitHub 仓库名一致（`radxa-5bplus-workflow`），其他名字只要结构一致同样可用；从全局 skill 发起时可运行定位器确定根目录，见 [资料与 agent skill](#资料与-agent-skill)。

## 仓库结构

```text
<项目目录>/
├── operation-cli/        CLI 源码、构建脚本与预编译产物
│   ├── bin/              rk5b+_* 可执行文件（macOS ARM64）
│   ├── dev/              远程开发闭环
│   ├── perf/             板端性能分析 CLI（strace/ltrace/perf/tcpdump/dmesg/gdb）
│   ├── clash/            板端 Mihomo 代理管理
│   ├── fan/              风扇温控阈值服务
│   ├── rk_rate/          Mac ↔ 板端吞吐测速
│   ├── sync-data/        板端 home 备份到 Mac
│   └── upload-data/      SFTP 上传
├── panel/                Go + Vue 板端管理面板
├── skills/               rock5bplus agent skill（gpt / claude 两套）
├── workspace/            示例项目
└── official_information/ 官方 loader 等原始资料
```

## 工具集

所有自制二进制位于 `operation-cli/bin`，命名统一为 `rk5b+_*`，目标平台 macOS ARM64，运行时不依赖 Go。刷机沿用 Homebrew 的 `rkdeveloptool`，不套用此前缀。

| 命令 | 作用 | 说明 |
| --- | --- | --- |
| `rk5b+_dev` | 远程开发闭环：同步、构建、测试、运行、回收 | [dev/readme.md](operation-cli/dev/readme.md) |
| `rk5b+_perf` | 板端性能分析：trace、采样、抓包、内核日志、线程栈 | [perf/README.md](operation-cli/perf/README.md) |
| `rk5b+_sync-data` | 从板端备份用户数据到 Mac | [sync-data/readme.md](operation-cli/sync-data/readme.md) |
| `rk5b+_upload-data` | 通过 SFTP 上传文件到板端 | [upload-data/readme.md](operation-cli/upload-data/readme.md) |
| `rk5b+_rk_rate` | 测量 Mac ↔ 板端实际 SSH 吞吐 | [rk_rate/readme.md](operation-cli/rk_rate/readme.md) |
| `rk5b+_clash` | 管理板端 Mihomo 代理 | [clash/readme.md](operation-cli/clash/readme.md) |

## 远程开发闭环

本地改代码，板端用真实工具链验证，结果与制品回传。CLI 只做确定性执行与结果回收，**本身不调用模型**；失败信息交给下一轮修改。

```sh
# 在仓库根执行
./operation-cli/bin/rk5b+_dev doctor --config <项目>/.rkdev.json   # 检查环境
./operation-cli/bin/rk5b+_dev cycle  --config <项目>/.rkdev.json   # 同步→构建→测试→运行→回收
```

### 执行链路

本地源码同步 → 板端独立工作区编译 → 测试 → 运行 → 收回日志、报告与产物。任务以源码清单摘要标识实际验证的代码；失败同样保留结果并返回非零退出码。

| 场景 | 用法 |
| --- | --- |
| Mac 编辑 | 改本地源码，跑默认 `cycle` |
| 板端编辑 | 改配置的 `remote_dir`，`cycle --mode remote`，验证后 `pull` 合并回 Mac |
| 断线重连 | 启动时加 `--detach` 拿任务 ID，之后用 `status` / `logs` / `wait` / `collect` |
| 停止任务 | `cancel <任务ID>`；中断本地等待不会杀死板端任务 |

### 项目配置

源码根放 `.rkdev.json`，声明板端目录、构建 / 测试 / 运行命令、超时、环境变量与制品。`init --name <项目> --template cpp|rust|custom` 只生成配置，不覆盖已有源码。传输按摘要发送差量，`pull` 可保留两边不同文件的改动，同文件冲突时停止。

### 沙箱策略

普通开发默认经 bwrap 在「根只读、仅 home 可写」的沙箱内执行；性能分析、benchmark、对比类任务默认直接在板端执行。策略由 `sandbox: auto|on|off` 与 `intent` 决定，CLI 检查 `--intent` 与执行命令里的关键词（性能分析、性能测试、基准测试、对比、benchmark、profiling、performance、compare），显式 `--sandbox` 优先：

```sh
./operation-cli/bin/rk5b+_dev cycle --intent '性能分析与benchmark对比' --config <项目>/.rkdev.json
```

沙箱模式下写入边界由 bwrap 强制；关闭沙箱时仅靠 home 存储约定与路径检查，无法拦截任意程序向外写，因此仍禁止 sudo，且需先修正项目里硬编码的系统路径。沙箱通过只读副本保留 `/etc/resolv.conf` 在 `/run` 下的解析配置，规则见[开发工具的存储边界](operation-cli/dev/readme.md#存储边界)。

### 性能诊断

`rk5b+_perf` 封装 strace、ltrace、perf、tcpdump、dmesg、gdb 的采集和中文解析，支持附加 PID 或 `-- <命令>` 跟随启动：

```sh
./operation-cli/bin/rk5b+_perf doctor
./operation-cli/bin/rk5b+_perf ps
./operation-cli/bin/rk5b+_perf perf record --pid <PID> --duration 15
./operation-cli/bin/rk5b+_perf perf record -- ./media-pipeline --workers 4
./operation-cli/bin/rk5b+_perf tcpdump --interface any --filter 'tcp port 443'
./operation-cli/bin/rk5b+_perf gdb --pid <PID>
```

默认输出一句话结论、指标、中文问题项（findings）、时间线、热点表和下一步命令。`--json` 输出 `rkperf/v1`，`--ndjson` 输出进度事件，`--detach` 可以在 SSH 断开后继续查询。看板「性能诊断」页与 CLI 共用板端 runner，配置项由 schema 生成中文表单，结果按工具切换。valgrind / ASAN / TSAN 当前不开放；tcpdump 使用 deploy.py 安装的私有 `cap_net_raw` 副本。详见 [perf/README.md](operation-cli/perf/README.md)。

### 板端路径

全部位于 home 内：源码 `/home/dev-lxh/workspace/<项目>`、agent `/home/dev-lxh/.local/share/rkdev/agents`、任务状态 `/home/dev-lxh/.local/state/rkdev/<项目>/runs/<任务ID>`、临时文件 `/home/dev-lxh/tmp`。

### 结果与校验

本地结果在源码根 `.rkdev/runs/<任务ID>`，含请求、阶段结果、日志、源码清单与产物 SHA-256；终态 `passed` / `failed` / `timeout` / `cancelled`，仅 `passed` 表示请求阶段通过。默认排除 `.git`、`.rkdev`、构建缓存与凭据目录。

合并回本地后，比较最终源码摘要与通过任务的源码摘要；若有保留的本地改动或板端验证后又改过，重跑一次 `cycle`，不要沿用旧结论。

## 运维工具

开发之外的日常维护都在这一组：文件进出、板上网络出口、散热与运行状态。

### 文件传输与备份

测速、备份、上传共用同一套连接参数：

```sh
# 测速：双向 SSH 吞吐，全程内存传输，板上不落文件
./operation-cli/bin/rk5b+_rk_rate
./operation-cli/bin/rk5b+_rk_rate --duration 10 --direction download

# 备份板端 home 到 Mac
./operation-cli/bin/rk5b+_sync-data --dry-run          # 先预览
./operation-cli/bin/rk5b+_sync-data                    # 备份 /home/dev-lxh
./operation-cli/bin/rk5b+_sync-data --interval 24h     # 周期执行

# 上传本地文件到板端（标准 SFTP，远端无需 rsync）
./operation-cli/bin/rk5b+_upload-data --source ./workspace --path /home/dev-lxh/uploads --dry-run
./operation-cli/bin/rk5b+_upload-data --source ./workspace --path /home/dev-lxh/uploads
```

三个工具方向固定：测速只测网络，备份只从板端取回，上传只从 Mac 送出。都支持 `--host` / `--port` / `--user` 覆盖默认连接参数。

备份与上传都是**增量不覆盖**语义：每次新建带时间戳的独立副本（`dev-lxh-时间戳` / `workspace-时间戳`），完成前带 `.partial` 标记，不删除旧副本，也不改写远端。备份保留软硬链接但符号链接不跟随，父目录权限 `0700`。周期模式需 Mac 常在线，可用 tmux 挂后台。

### 板端代理

Mihomo v1.19.33（Linux ARM64）独立运行在开发板上，Mac 可以关机。订阅从 Mac 上的 Clash Verge Rev 导入，默认状态：**服务运行、自启开启、rule 模式、系统代理开启，LAN / TUN 关闭**。

系统代理对 GNOME、新开 shell 及后续用户服务生效；Docker daemon、已有容器、sudo 默认环境与忽略代理的应用不会自动继承 —— 需要接管这些程序时改用 TUN。

```sh
# 在仓库根执行
C=./operation-cli/bin/rk5b+_clash

$C status | $C check          # 状态 / 自检
$C start | $C stop            # 服务控制
$C autostart on|off           # 开机设置
$C mode rule|global|direct    # 匹配模式
$C system-proxy on|off        # 系统代理
$C lan on|off                 # 对内网开放 7890
$C tun on|off                 # TUN 接管
$C groups                     # 策略组
$C nodes  --group "节点选择"
$C select --group "节点选择" --node "自动选择"
$C import --from-verge        # 从 Clash Verge 导入订阅
$C import --file /path/config.yaml
$C update                     # 刷新订阅
```

连接参数写在子命令前（`rk5b+_clash --host ... status`），加 `--json` 输出机器可读结果。`stop` 会连带关闭系统代理与 TUN，重新 `start` 后需再次开启系统代理。

代理端口 `7890` 默认只监听 `127.0.0.1`，`lan on` 后家中其他设备可用 `192.168.50.100:7890`。控制 API 始终是带独立 secret 的 `127.0.0.1:9090`，只经 SSH 管理，不暴露内网。TUN 会排除家庭网段，开启前建立 90 秒自动回退，需通过**全新 SSH** 确认真实 TUN 网卡后才生效，未确认则板端自动关闭。

订阅、节点凭据与 API secret 只存在板端 `/data/mihomo` 的私有配置里，不写入 README、skill 或 CLI 日志。从文件导入会清除原订阅 URL，用 `import --from-verge` 恢复。每次变更前都会校验并备份旧配置。

### 风扇温控

内核 `pwm-fan` 配 step_wise 调速：50°C 起转、2°C 迟滞、85°C 降频、115°C 保护。起转阈值由 `rk5b-fan-threshold.service` 开机经 sysfs 写入，不改内核与 DTB，源码与回退方法见 [风扇温控说明](operation-cli/fan/readme.md)。

低占空比下可能起转不足，硬件也不支持 RPM 回读，因此软件档位不能证明叶片真的在转。监控：

```sh
ssh -t rock5bplus btop
ssh -t rock5bplus "watch -n 1 sensors"
```

### Web 管理面板

Go + Vue 轻量面板，入口 [http://192.168.50.100:12345](http://192.168.50.100:12345)。总览顶部显示板卡型号、CPU、GPU、内存、存储、发行版和内核；性能诊断页提供 strace、ltrace、perf、tcpdump、dmesg、gdb 的图形化配置与结果查看。面板还包含监控、存储与网络、进程、双栏文件管理、Docker、Mihomo 与温控。实现、部署与能力边界见 [panel](panel/README.md)。登录分两个固定账号：`admin` 全权、`dev` 只读（角色 `viewer`）；账号文件由 `panel/.secrets/users` 生成，不进入 Git。

## 板端环境

| 项目 | 配置 |
| --- | --- |
| 板型 / SoC | Radxa ROCK 5B+ / Rockchip RK3588 |
| CPU / GPU / NPU | 4×Cortex-A76 + 4×Cortex-A55 / Mali-G610 MC4 / 6 TOPS |
| 内存 | 16GB（系统显示约 15GiB） |
| 系统介质 | 32GB microSD（约 29.1GiB），根分区 ext4，boot 分区 FAT |
| 数据介质 | 128GB 板载 eMMC（约 116.5GiB），ext4，标签 `emmc-data`，挂载于 `/data` |
| 系统 / 内核 | Arch Linux ARM / `6.1.75-rockchip-g4867586ad5ce-dirty` |
| 桌面 | GNOME + GDM，无显示器可用 |
| 扩展接口 | 2× PCIe 3.0 x2 M Key、1× B Key/SIM、板载 Wi-Fi/BT，无 E Key |
| 供电 / 散热 | 官方 PD 电源；内核 pwm-fan 温控 |
| 工具链 | C++、Rust（stable/rustup）、交叉编译与 QEMU；Docker 已加入用户组 |

系统根分区在 SD 卡上，`/home/dev-lxh` 通过绑定挂载落在 eMMC 的 `/data/home/dev-lxh`，Docker 数据在 `/data/docker`。因此备份 `/home/dev-lxh` 即备份 eMMC 上的用户目录，但默认不含镜像与卷。

> 启动依赖 BSP 内核与配套 initramfs，**不要换成通用内核包**；BSP preset 的自动重建已关闭，改内核前先读 [启动保护记录](skills/gpt/rock5bplus/references/board.md)。

芯片规格与接口定义见 [官方产品页](https://radxa.com/products/rock5/5bp/) 与 [官方硬件资料](https://docs.radxa.com/rock5/rock5b/hardware-design/hardware-interface)。**5B 与 5B+ 的 eMMC、M Key、E Key 并不相同，图纸和镜像不能混用。**

## 网络与登录

有线是主链路，Wi-Fi 只作备用；只允许密钥登录，不开密码认证。

| 项目 | 值 |
| --- | --- |
| 主机名 / mDNS | `rock5bplus` / `rock5bplus.local` |
| 有线 IPv4 | `192.168.50.100/24`（静态，主链路） |
| Wi-Fi IPv4 | DHCP（备用链路，地址会变） |
| 网关 / DNS | `192.168.50.1` |
| SSH | TCP 22，密钥登录，用户 `dev-lxh` |
| Mac 私钥 / 别名 | `~/.ssh/id_ed25519_rock5bplus` / `rock5bplus` |

```sh
ssh rock5bplus

# 直连固定 IP；复用已核对过的主机密钥
ssh -p 22 -o HostKeyAlias=rock5bplus.local -i ~/.ssh/id_ed25519_rock5bplus dev-lxh@192.168.50.100
```

SSH 开机自启，系统已关闭自动挂起 / 休眠，熄屏不影响连接。日常 SSH、CLI 和面板使用普通用户权限。部署面板时，`panel/deploy/deploy.py` 会通过 SSH 使用板端 sudo 安装 hostctl、风扇配置和私有 tcpdump 副本；这是部署脚本的明确例外，不属于日常开发流程。

**VS Code Remote-SSH**：若客户端下载不到服务器包（SSH 本身正常），可从微软官方地址取同 commit 的 ARM64 CLI 与 Linux ARM64 Server，核对 SHA-256 后装入板端 `~/.vscode-server`；升级 VS Code 时需同步匹配新版本的服务器。

## 构建与刷机

### 构建

CLI 需要 Go 1.24+；面板指定 Go 1.26.10 工具链。CLI 在 `operation-cli` 下构建：

```sh
cd operation-cli
./build.sh                       # 编译 + 测试，产物复制到 bin
shasum -a 256 -c bin/SHA256SUMS  # 校验备份的二进制
```

面板单独构建，见 [panel](panel/README.md)。

### 刷机

通过 Homebrew 安装的 `rkdeveloptool`（`igorkha/rkdeveloptool/rkdeveloptool`）经 USB Maskrom/loader 协议工作，不占用 SSH 端口。

```sh
rkdeveloptool -v
rkdeveloptool ld          # 列出设备
rkdeveloptool db <loader> # 下载 loader 到内存
rkdeveloptool cs 1|2|9    # 选择 eMMC / SD / SPI NOR
rkdeveloptool rfi         # 核实容量
rkdeveloptool rl / wl / ef / rd   # 读 / 写 / 擦除 / 重启
```

**`db` 之后默认选中 128GB eMMC，要切 `cs 9` 才能看到 16MB SPI，不能直接照抄 `ef` 命令。** eMMC 上存着 home 与 Docker 数据。loader 见 `official_information/`，完整流程见 [rkdeveloptool 参考](skills/gpt/rock5bplus/references/rkdeveloptool.md)。

## 资料与 agent skill

板端资料以 skill 形式同时提供给 Codex 与 Claude Code：Codex 中 `$rock5bplus`，Claude Code 中 `/rock5bplus`，也会被 agent 自动匹配。

| 平台 | 项目内入口 | 发布位置 |
| --- | --- | --- |
| GPT / Codex | [skills/gpt/rock5bplus/SKILL.md](skills/gpt/rock5bplus/SKILL.md) | `~/.codex/skills/rock5bplus/` |
| Claude Code | [skills/claude/rock5bplus/SKILL.md](skills/claude/rock5bplus/SKILL.md) | `~/.claude/skills/rock5bplus/` |

```sh
./skills/sync-global.sh                # 发布两套
./skills/sync-global.sh --target gpt   # 只发 Codex
./skills/sync-global.sh --target claude
```

两套 skill 各自携带只读定位器，用于从全局 skill 反向找到本地仓库：

```sh
# Codex；Claude Code 改用 "$HOME/.claude/skills/rock5bplus"
project_root="$(python3 "$HOME/.codex/skills/rock5bplus/scripts/locate-project.py")" || exit 1
cd "$project_root" || exit 1
```

定位器只读检查，不创建目录、不联网、不克隆。顺序是先试当前目录（项目子目录可向上确认根），再从用户 home 向下最多 10 层；不使用旧缓存或环境变量插队。找不到或存在多个候选时，AI 用询问弹窗索取路径，收到后以 `--root` 验证；只有用户确认本地没有仓库，才再次询问是否同意从 [GitHub 仓库](https://github.com/superlxh02/radxa-5bplus-workflow)克隆到 `~/.local/radxa-5bplus-workflow`，且不覆盖已有目标。克隆后需验证源码结构，空仓库先等待源码发布。

参考资料（以下指向 GPT 版，Claude 版在同名 `references` 目录按平台维护）：

- [远程开发与 AI 迭代](skills/gpt/rock5bplus/references/remote-dev.md)
- [官方资料完整分类索引](skills/gpt/rock5bplus/references/official-index.md) — 按官网地图整理 126 个 5B/5B+ 页面
- [硬件设计与接口](skills/gpt/rock5bplus/references/hardware.md)
- [系统安装、移植与内核开发](skills/gpt/rock5bplus/references/development.md)
- [Clash/Mihomo 代理](skills/gpt/rock5bplus/references/clash.md)
- [板端性能分析](skills/gpt/rock5bplus/references/performance.md)

这些是资料索引与操作方法，不是官网全站镜像，具体条目仍需核对 5B+ 适用性与版本。

## 约束与凭据

**板端写入边界**：日常开发和性能采集只允许写入 `/home/dev-lxh` 及其子目录，临时文件只放 `/home/dev-lxh/tmp`。源码、构建输出、缓存、日志、报告与制品均遵守此约束；读取现有系统工具与库不受限。不使用 sudo，不装系统包，不写 systemd unit。`panel/deploy/deploy.py` 是面板部署的例外，会安装文档中列出的 hostctl、风扇配置和私有 tcpdump 副本。`/data` 下的代理配置与 Docker 数据由板端既有服务管理，不通过开发流程写入。

**凭据**：登录凭据在 `.private/board-access.md`，面板账号在 `panel/.secrets/users`（`admin` / `dev`），Mihomo 凭据只在板端 —— 三者均由 Git 忽略，不进入提交、日志或源码同步。
