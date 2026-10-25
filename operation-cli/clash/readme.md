# rk5b+_clash：从 Mac 管理开发板代理

在 Mac 本地执行命令，通过 SSH 管理家里的 ROCK 5B+ 上的 Mihomo。支持服务启停、开机自启动、LAN 访问、板端系统代理、规则/全局/直连模式、策略组与节点选择、本机配置导入、订阅刷新、TUN 开关。

源码是本目录 `main.go`；本机可执行文件 `rk5b+_clash`，备份副本 `../bin/rk5b+_clash`。板端管理器源码 `agent.py`、服务定义 `rk5b-mihomo.service`、部署脚本 `install-board.sh` 同目录保存，便于审查和维护。

## 已部署状态

2026-10-24：官方 Mihomo **v1.19.33 Linux ARM64** 已安装到开发板，导入 Mac Clash Verge Rev 当前启用的订阅。初始源配置含 43 个节点和 17 个策略组；Mihomo 还会提供 GLOBAL 等内置组，订阅后续更新数量可能变化。

最终默认：**服务运行、自启动开启、rule 模式、板端系统代理开启；LAN/TUN 关闭**。`节点选择` 选 `自动选择`，`GLOBAL` 选 `节点选择`。Mac 不需要一直开机，板子使用独立保存的配置和订阅地址。

当前拓扑：Mac 经 Wi-Fi、板子经以太网连接同一路由器；板子 `192.168.50.100:22`，用户 `dev-lxh`。CLI 使用专用 SSH 密钥，不保存密码，不开放管理 API 到内网。

## 常用命令

以下从项目根目录执行：

先通过当前工作区或已加载 skill 的定位器确认 `project_root`；仓库移动后重新定位，不沿用历史绝对路径。

```sh
cd "$project_root"

# 状态、启动、停止、重启
./operation-cli/bin/rk5b+_clash status
./operation-cli/bin/rk5b+_clash start
./operation-cli/bin/rk5b+_clash stop
./operation-cli/bin/rk5b+_clash restart

# 开机自启动；只改变启动设置，不立即启停服务
./operation-cli/bin/rk5b+_clash autostart on
./operation-cli/bin/rk5b+_clash autostart off

# 允许/禁止家庭内网连接板子的代理端口
./operation-cli/bin/rk5b+_clash lan on
./operation-cli/bin/rk5b+_clash lan off

# 板端系统代理（GNOME + 新启动的用户 shell）
./operation-cli/bin/rk5b+_clash system-proxy on
./operation-cli/bin/rk5b+_clash system-proxy off

# 代理模式：规则、全局、直连
./operation-cli/bin/rk5b+_clash mode rule
./operation-cli/bin/rk5b+_clash mode global
./operation-cli/bin/rk5b+_clash mode direct

# 查看策略组、组成员和节点
./operation-cli/bin/rk5b+_clash groups
./operation-cli/bin/rk5b+_clash nodes
./operation-cli/bin/rk5b+_clash nodes --group "节点选择"

# 选择节点或子策略组；名称必须是该组的成员
./operation-cli/bin/rk5b+_clash select --group "节点选择" --node "自动选择"
./operation-cli/bin/rk5b+_clash select --group GLOBAL --node "节点选择"
./operation-cli/bin/rk5b+_clash delay --node "自动选择"

# 从 Mac 当前 Clash Verge Rev 订阅导入，并保存更新地址
./operation-cli/bin/rk5b+_clash import --from-verge

# 从本机自备 YAML 导入；会清除此前订阅更新地址
./operation-cli/bin/rk5b+_clash import --file /绝对路径/config.yaml

# 更新已保存订阅；失败保留旧配置
./operation-cli/bin/rk5b+_clash update

# 用板子的实际代理访问外网
./operation-cli/bin/rk5b+_clash check

# 开启/关闭 TUN
./operation-cli/bin/rk5b+_clash tun on
./operation-cli/bin/rk5b+_clash tun off

./operation-cli/bin/rk5b+_clash --help
```

规则模式使用订阅规则及相关策略组；全局模式使用 GLOBAL 的当前选择。节点选择目前支持 `Selector` 手动组，可选实际节点或组内子策略组，不能将组外名称强行写入。选择会保存，服务重启后恢复。

## 连接参数与输出

全局参数放在子命令**之前**：

```sh
./operation-cli/bin/rk5b+_clash --host 192.168.50.100 --port 22 --user dev-lxh status
./operation-cli/bin/rk5b+_clash --host rock5bplus --identity ~/.ssh/id_ed25519_rock5bplus status
./operation-cli/bin/rk5b+_clash --json status
```

`--host` 默认 `.100`、`--port` 默认 22、`--user` 默认 dev-lxh、`--identity` 默认本机已有的专用密钥。端口指 SSH，不是代理/API 端口。空 identity 使用 SSH 默认配置/agent。严格校验主机密钥；固定 IP 复用 rock5bplus.local 已知密钥。目标必须已经部署本管理器，本工具不会自动给陌生服务器安装软件。

默认输出操作名称与易读 JSON。`--json` 只在标准输出写 JSON，适合脚本。状态包含实际运行的 mode/LAN/TUN/端口、服务状态、自启动、订阅是否配置、保存的节点选择；不输出订阅 URL、节点凭据或 API secret。失败返回非零退出码。

## “系统代理”的范围

`system-proxy on` 设置的是**开发板**，不会改变 Mac 网络：

- dev-lxh 的 GNOME HTTP/HTTPS/SOCKS 代理为 `127.0.0.1:7890`，排除家庭内网和 `.local`。
- `/etc/profile.d/rk5b-clash-proxy.sh` 提供大小写 HTTP/HTTPS/ALL/NO_PROXY 变量；zsh 的托管系统 hook 让 dev-lxh 新开的 SSH/VS Code shell 也能使用。
- `/etc/environment.d/90-rk5b-clash-proxy.conf` 与用户 systemd 环境用于后续启动的用户服务。

已经运行的 shell/应用无法被外部命令改写环境变量。新开终端，或在**板子终端**执行：

```sh
source /etc/profile.d/rk5b-clash-proxy.sh
```

关闭后同样可以 source 该文件，清除本管理器设置的代理值。GNOME 设置即时切换。程序是否走代理仍取决于它是否支持系统代理/环境变量；Docker daemon、现有容器、忽略代理的程序和 sudo 的默认环境不自动继承，按需要另行配置。若目标是接管不支持代理的程序，使用 TUN。

`stop` 会同步关闭系统代理、取消待确认的 TUN 回退并将 TUN 持久化为关闭，避免终端继续指向已停止的服务。之后 `start` 只启动内核，若需要系统代理，再执行 `system-proxy on`。

## LAN 与端口

| 用途 | 地址 |
| --- | --- |
| SSH 管理 | `192.168.50.100:22` |
| HTTP/SOCKS 混合代理，LAN 关闭 | `127.0.0.1:7890`（仅板子） |
| 混合代理，LAN 开启 | `192.168.50.100:7890`；允许 `192.168.50.0/24` 家庭内网 |
| 控制 API | 始终 `127.0.0.1:9090`，独立随机 secret，通过 SSH 调用 |

LAN on 后，Mac 上其他支持代理的软件可显式使用 `http://192.168.50.100:7890` 或 SOCKS5 该端口；本 CLI 不自动更改 Mac 系统代理。

## TUN 与 SSH 回退

TUN 使用 `rk5b-tun`、system 协议栈、auto-route，排除 RFC1918 私网、回环、链路本地、IPv6 本地/组播等；关闭 strict-route/auto-redirect，避免接管路由器式转发。TUN 启用时采用 redir-host DNS。

`tun on` 在修改前创建 **90 秒 systemd 自动回退任务**。应用后 CLI 通过全新的 SSH 连接确认管理器、API 和实际 TUN 网卡；确认成功才取消回退。如果 SSH 中断、CLI 退出或确认失败，计时器会在板子独立执行 `tun off`。等待期间也可手动 `tun off` 或 `stop` 立即取消。

该保护针对开启过程；确认后的后续网络变化仍需按实际排查。TUN on/off 已实机验证，包含公共地址路由进入网卡、新 SSH 可连接和无确认时自动关闭。开机是否启用 TUN 取决于保存的设置，默认关闭。

## 配置导入和部署位置

从 Verge 导入会读取当前 profile 及其订阅地址；如果 Mac 回环 API 可访问，还尝试复制手动组选择。复制的是当前原始订阅 YAML，不直接复制 Verge 的 JS/Merge 增强逻辑；如需增强后的配置，可导入对应 YAML。

本地 Mac 的 utun/interface、监听端口、API secret 等会被板端设置覆盖，避免把 Mac 路由和管理端口带过去。导入保留管理器当前的 mode/LAN/TUN 设置；固定代理端口 7890、API 回环 9090。provider/规则引用的本地文件必须在板子可访问，当前订阅为内联节点并已复制需要的 GEO 文件；任意外部 provider 文件不自动递归上传。

每次导入/设置先执行 `mihomo -t` 校验，再替换并启动，失败尝试恢复旧 source/config/state。变更前配置保存在 `/data/mihomo/backups`；没有自动清理策略。请求/配置上限 8MiB；订阅地址仅在板子私有状态文件保存，CLI 不在参数或日志里展开。

| 文件 | 位置 |
| --- | --- |
| 内核 | `/usr/local/bin/mihomo` |
| 数据/GEO/缓存/配置备份 | `/data/mihomo`（eMMC，目录 0700） |
| 原始订阅配置 | `/data/mihomo/source.yaml`（0600） |
| 实际运行配置 | `/data/mihomo/config.yaml`（0600） |
| 状态、secret 和订阅 URL | `/data/mihomo/state.json`（0600） |
| 管理器 | `/usr/local/libexec/rk5b-clash-agent.py`，root 拥有 |
| 管理入口 | `/usr/local/sbin/rk5b-clash-agent`，隔离 Python 环境运行 |
| systemd 服务 | `/etc/systemd/system/rk5b-mihomo.service` |
| sudo 授权 | `/etc/sudoers.d/90-rk5b-clash-agent`，仅允许此管理入口免密 |

首次部署使用 root 经 SSH 安装 python-yaml、核对官方二进制 SHA-256，再调用 `install-board.sh 准备目录`。此脚本只部署，不包含密码、订阅或下载器。后续普通管理不需要 sudo 密码，也没有给用户所有命令开放 NOPASSWD。TUN 需要服务具有网络管理能力，当前以带有限 capability 的 root systemd 服务运行。

## 构建与测试

```sh
cd "$project_root/operation-cli"
./build.sh
shasum -a 256 -c bin/SHA256SUMS

# 实机验收：会实际切换板子模式/节点/LAN/系统代理/TUN并更新订阅
python3 tests/clash_integration.py
```

Go 1.24+；本工具解析 Verge YAML 使用 `gopkg.in/yaml.v3`，版本和校验记录在 go.mod/go.sum。板端 Python 依赖 python-yaml。修改 `agent.py` 后需同步安装板端 root 副本；仅重编译 Mac 二进制不会更新板端代码。

官方参考：[Mihomo releases](https://github.com/MetaCubeX/mihomo/releases)、[API](https://wiki.metacubex.one/api/)、[TUN](https://wiki.metacubex.one/config/inbound/tun/)、[systemd 服务](https://wiki.metacubex.one/startup/service/)。
