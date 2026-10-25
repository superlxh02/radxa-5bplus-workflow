# rk5b+_rk_rate：Mac 与开发板通信测速

通过 SSH 依次测试上传（Mac → 板子）和下载（板子 → Mac），在终端显示 Mbps、MiB/s、实际时长和传输量。默认连接 `dev-lxh@192.168.50.100:22`，每个方向测试 5 秒。

这是 **SSH 加密通道的应用吞吐量**，适合判断 SSH 开发、文件传输的实际速度。结果受 Mac/板子的 CPU、SSH 加密、Wi-Fi/有线网络和其他流量影响；不代表网卡标称带宽，也不等同于 iperf3 的裸 TCP 测试。Mac 若走 Wi-Fi，测到的链路仍包含 Wi-Fi。

## 使用

从项目根目录执行：

```sh
./operation-cli/bin/rk5b+_rk_rate
./operation-cli/bin/rk5b+_rk_rate --duration 10
./operation-cli/bin/rk5b+_rk_rate --direction upload --duration 5
./operation-cli/bin/rk5b+_rk_rate --direction download --duration 5
./operation-cli/bin/rk5b+_rk_rate --host 192.168.50.100 --port 22 --user dev-lxh
./operation-cli/bin/rk5b+_rk_rate --json
./operation-cli/bin/rk5b+_rk_rate --help
```

参数：

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `--host` | `192.168.50.100` | IP、主机名或 SSH 别名；IPv6 不加方括号 |
| `--port` | `22` | SSH 服务端口 |
| `--user` | `dev-lxh` | 远端用户 |
| `--identity` | Mac 上存在时使用 `~/.ssh/id_ed25519_rock5bplus` | 私钥；`--identity ''` 使用 SSH 默认配置/agent |
| `--duration` | `5` | 每方向秒数，允许 1～3600；慢链路排空缓冲区时实际时长可能稍长 |
| `--direction` | `both` | `both`、`upload`、`download` |
| `--json` | 关闭 | 标准输出为 JSON 数组，进度写标准错误 |

示例输出格式：

```text
上传 Mac → 开发板：45.40 Mbps | 5.41 MiB/s | 2.31 秒 | 12.50 MiB
下载 开发板 → Mac：516.45 Mbps | 61.57 MiB/s | 2.01 秒 | 123.75 MiB
```

这是本次一次 2 秒测试的读数，仅反映当时链路；需要比较时建议重复几次并使用相同网络和时长。Mbps 是十进制兆比特每秒，MiB/s 是二进制兆字节每秒。

## 原理和依赖

本机只需系统 `ssh`；板子需 `sshd` 和 `python3`，当前均已具备。无需在板子开放额外端口、安装 iperf3 或写入测速文件。程序通过 SSH 临时运行 Python，以 256 KiB 数据块发送/接收内存数据；上传核对双方统计的字节数，下载以 SSH 正常结束确认传输完成。关闭 SSH 压缩，避免零数据压缩导致虚高。

SSH 认证与握手不计入测速；统计从远端就绪开始，包含真实传输和缓冲区排空时间。测试顺序为先上传、后下载，不是同时双向测速。Ctrl+C 可停止，失败返回非零退出码。

采用密钥认证，不弹出密码输入，不保存密码。严格检查已有 SSH 主机密钥。默认固定 IP 复用已信任的 `rock5bplus.local` 主机密钥；连接新服务器前先手动 SSH 核对并信任主机密钥。连接问题可先运行根目录 README 中的 SSH 命令。

## 源码与构建

源码为本目录 `main.go`，共享 SSH 代码在 `../internal/remote`，只用 Go 标准库。在 `operation-cli` 执行：

```sh
./build.sh
```

需要 Go 1.24 或以上。生成本目录 `rk5b+_rk_rate`，并复制一份到 `../bin/rk5b+_rk_rate`。当前交付是 macOS ARM64 原生可执行文件；不需要 Go 运行环境，也不是开发板上的 Linux 程序。
