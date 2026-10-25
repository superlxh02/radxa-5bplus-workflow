# 从 Mac 管理 ROCK 5B+ 的 Mihomo / Clash

2026-10-24 已安装官方 Mihomo v1.19.33 Linux ARM64，校验 release 的 SHA-256。数据位于 eMMC `/data/mihomo`，导入用户 Mac Clash Verge Rev 当前启用的订阅；源配置当时含 43 节点、17 策略组。

本机可执行文件：`"$project_root/operation-cli/bin/rk5b+_clash"`。源码、agent、unit、部署脚本和完整 readme 在项目 `operation-cli/clash`。优先用此工具管理，不用 UI 控制地址或手工修改敏感 YAML 代替。

## 当前默认和方向

- 服务运行，systemd `rk5b-mihomo.service` 已 enable。
- `rule` 模式；`节点选择` 为 `自动选择`，`GLOBAL` 为 `节点选择`。
- 板端系统代理开启；LAN 与 TUN 默认关闭。
- 用户 Mac 通过 SSH `192.168.50.100:22` 管理；Mac 网络设置不被此工具修改。
- 代理端口 7890。LAN off 时只供板子；LAN on 时允许家庭 `192.168.50.0/24` 使用。
- API 始终 `127.0.0.1:9090`，有独立 secret，仅经 SSH/板端管理器调用，不暴露给家庭内网。

以上是设置完成时的快照，实际先运行 status。

## 常用命令

先按当前 skill 定位并确认 `project_root`，以下命令使用本次确认的路径：

```sh
"$project_root/operation-cli/bin/rk5b+_clash" status
"$project_root/operation-cli/bin/rk5b+_clash" start
"$project_root/operation-cli/bin/rk5b+_clash" stop
"$project_root/operation-cli/bin/rk5b+_clash" restart
"$project_root/operation-cli/bin/rk5b+_clash" autostart on
"$project_root/operation-cli/bin/rk5b+_clash" autostart off
"$project_root/operation-cli/bin/rk5b+_clash" lan on
"$project_root/operation-cli/bin/rk5b+_clash" lan off
"$project_root/operation-cli/bin/rk5b+_clash" system-proxy on
"$project_root/operation-cli/bin/rk5b+_clash" system-proxy off
"$project_root/operation-cli/bin/rk5b+_clash" mode rule
"$project_root/operation-cli/bin/rk5b+_clash" mode global
"$project_root/operation-cli/bin/rk5b+_clash" mode direct
"$project_root/operation-cli/bin/rk5b+_clash" groups
"$project_root/operation-cli/bin/rk5b+_clash" nodes --group "节点选择"
"$project_root/operation-cli/bin/rk5b+_clash" select --group "节点选择" --node "自动选择"
"$project_root/operation-cli/bin/rk5b+_clash" select --group GLOBAL --node "节点选择"
"$project_root/operation-cli/bin/rk5b+_clash" delay --node "自动选择"
"$project_root/operation-cli/bin/rk5b+_clash" import --from-verge
"$project_root/operation-cli/bin/rk5b+_clash" import --file /绝对路径/config.yaml
"$project_root/operation-cli/bin/rk5b+_clash" update
"$project_root/operation-cli/bin/rk5b+_clash" check
"$project_root/operation-cli/bin/rk5b+_clash" tun on
"$project_root/operation-cli/bin/rk5b+_clash" tun off
```

公共参数放子命令之前：`--host`、`--port`、`--user`、`--identity`、`--json`。例如 `rk5b+_clash --json status`。端口是 SSH，默认 22；不要误传 7890/9090。

autostart 只改变开机启用状态；start/stop 改运行状态。stop 同时关闭系统代理和 TUN，并取消尚未确认的回退。再次 start 后需要时再 system-proxy on。节点选择持久化，Selector 组只允许其实际成员。

## 系统代理与 SSH

system-proxy 设置 dev-lxh 的 GNOME、登录/新启动 zsh 环境和后续用户服务环境。已有进程的 env 不会被修改，必要时新开终端，或在板端 source `/etc/profile.d/rk5b-clash-proxy.sh`。Docker daemon、已有容器、sudo 默认环境和不支持代理变量的程序不会自动走此代理；按任务另行配置或使用 TUN，不能宣称普通系统代理覆盖全机所有流量。

Mac ↔ 板子 SSH 不使用 HTTP_PROXY/ALL_PROXY 自动转发；当前 SSH 配置直连内网。TUN 排除家庭私网、回环、链路本地、IPv6 本地/组播，使用 system stack、auto-route、非 strict-route，无 auto-redirect。

开启 TUN 前自动创建 90 秒回退 timer，应用后 Mac 必须通过**新的 SSH 连接**验证 API 和真实 TUN 网卡，成功才取消 timer。若失联，等待板端自动关闭；pending 时 tun off/stop 可立即取消。不要用手改 config/restart 绕过此保护去首次开 TUN。确认之后的其他网络变更仍按实际状态排查。

## 订阅和配置

从 Verge 读取 `~/Library/Application Support/io.github.clash-verge-rev.clash-verge-rev/profiles.yaml` 的 current 及对应 profiles 文件，仅将内容经 SSH stdin 发送，不在命令行展开 URL。原始 YAML 与订阅地址保存板端 root 私有数据目录。可用时复制 Mac 的 Selector 选择，Mac 的 JS/Merge 增强不自动执行。

文件导入清除原订阅 URL；需要恢复独立更新，重新 import --from-verge。update 尝试板端代理后直连获取订阅，校验/重启失败保留或恢复旧配置。导入保留管理器当前 mode/LAN/TUN 设置，并覆盖 Mac 特有的 interface/utun/API/端口。引用本地 provider 文件的配置需额外部署那些文件。

不要把 source.yaml、config.yaml、state.json、订阅 URL、节点凭据、API secret 放进 README、skill 或工具日志。status 只输出版本、开关和策略选择；不为“核实导入”打印整份配置。

## 板端部署与维护

内核 `/usr/local/bin/mihomo`；服务 `/etc/systemd/system/rk5b-mihomo.service`；管理器 `/usr/local/libexec/rk5b-clash-agent.py`；入口 `/usr/local/sbin/rk5b-clash-agent`。sudoers 只允许 dev-lxh 免密执行该入口，不授予任意命令免密。

数据目录 `/data/mihomo` 权限 0700，source/config/state 权限 0600，备份位于其 backups；包含 GEO 数据与缓存。系统代理管理 `/etc/profile.d/rk5b-clash-proxy.sh`、`/etc/environment.d/90-rk5b-clash-proxy.conf` 及托管 zsh hook。

Mac CLI 依赖 Go YAML 库，模块版本/校验在 go.mod/go.sum；板端依赖 python-yaml。修改 agent 后需要使用管理员权限同步 root 拥有的板端副本，单独 build.sh 只更新 Mac 二进制。

实机验收脚本 `operation-cli/tests/clash_integration.py` 会改变真实模式、节点、自启动、LAN、系统代理和 TUN并刷新订阅，仅在任务需要时运行；结束恢复 rule/服务/系统代理/autostart on，LAN/TUN off。另已验证无确认 TUN 自动回退、公共地址确实经过 TUN、无显式代理的 HTTPS 访问及 SSH 正常。

官方参考：[Mihomo](https://github.com/MetaCubeX/mihomo/releases)、[API](https://wiki.metacubex.one/api/)、[TUN](https://wiki.metacubex.one/config/inbound/tun/)。
