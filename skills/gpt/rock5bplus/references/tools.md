# 自制 Mac CLI

先完整执行当前 skill 的定位流程：当前目录优先，其次 home 最多 10 层；找不到、多候选或搜索不完整时先用询问弹窗确认路径，只有明确本地没有并另一次弹窗批准后才克隆。取得并确认 `project_root` 后才能执行以下命令。二进制位于 `$project_root/operation-cli/bin`，Go 编译的 macOS ARM64 程序，无需 Go 运行时；dev 工具运行还需要本地 / 板端 Python 3，沙箱模式需要板端 bwrap；clash 工具还使用 go.mod 中固定版本的 YAML 库。

| 命令 | 方向与用途 | 源码及说明目录 |
| --- | --- | --- |
| `rk5b+_dev` | Mac / 板端源码编辑，板端编译测试运行与结果回收 | `operation-cli/dev` |
| `rk5b+_rk_rate` | Mac ↔ 板子，SSH 实际吞吐量 | `operation-cli/rk_rate` |
| `rk5b+_sync-data` | 服务器 → Mac，递归备份 | `operation-cli/sync-data` |
| `rk5b+_upload-data` | Mac → 服务器，SFTP 上传 | `operation-cli/upload-data` |
| `rk5b+_clash` | Mac 经 SSH 管理板端 Mihomo 代理 | `operation-cli/clash` |
| `rk5b+_perf` | 板端性能分析 CLI，封装 strace/ltrace/perf/tcpdump/dmesg/gdb | `operation-cli/perf` |

二进制生成在源码目录并复制到 `operation-cli/bin`，不提交到 Git；各目录保留 `main.go` 与 `readme.md`。首次克隆后若所需 CLI 缺失，在项目结构验证通过后运行 `operation-cli/build.sh`，不能在空仓库中自行造工具。源码目录名和 Go 包路径不改。Homebrew rkdeveloptool 保留原名。

共同参数：`--host` 默认 `192.168.50.100`（dev 默认 `rock5bplus` SSH 别名）、`--port` 默认 22、`--user` 默认 dev-lxh、`--identity` 默认已存在的 `~/.ssh/id_ed25519_rock5bplus`，`--help` 查看帮助。`--identity ''` 使用 SSH 默认配置/agent。采用批处理密钥认证，严格校验主机密钥，不弹密码。

## 项目开发闭环

详见 [remote-dev.md](remote-dev.md) 和项目 `operation-cli/dev/readme.md`。板端所有写入仅在 `/home/dev-lxh`，临时文件仅在 `/home/dev-lxh/tmp`。源码同步按摘要比较基线并拒绝冲突，源码变化通过 `push` / `pull` 回传，构建产物和报告通过 `collect` 回收；旧上传和整目录备份仍用于文件传输与数据保护。

```sh
cd "$project_root"
"$project_root/operation-cli/bin/rk5b+_dev" doctor --config "$project_root/workspace/remote-demo/.rkdev.json"
"$project_root/operation-cli/bin/rk5b+_dev" cycle --config "$project_root/workspace/remote-demo/.rkdev.json"
"$project_root/operation-cli/bin/rk5b+_dev" cycle --mode remote --config "$project_root/workspace/remote-demo/.rkdev.json"
"$project_root/operation-cli/bin/rk5b+_dev" pull --config "$project_root/workspace/remote-demo/.rkdev.json"
```

`cycle` 默认本地编辑模式，执行 push、板端 build / test / run 和结果回收；`--mode remote` 跳过 push，用于直接编辑板端源码后验证。`--detach` 返回任务 ID 后可重连查询，`status`、`logs`、`wait`、`cancel`、`collect` 接收任务 ID。连接参数放在子命令前，`--config` 放在子命令后。

## 测速

```sh
"$project_root/operation-cli/bin/rk5b+_rk_rate" --duration 5
"$project_root/operation-cli/bin/rk5b+_rk_rate" --direction download --duration 10
"$project_root/operation-cli/bin/rk5b+_rk_rate" --json
```

`--direction` 为 both/upload/download；duration 每方向 1～3600 秒。输出 Mbps、MiB/s、字节数与时间。远端需 Python 3；内存传输，无测速文件或额外端口，SSH 压缩关闭。结果包含 SSH/CPU 开销及 Mac 的 Wi-Fi 链路，不能当成板子 2.5GbE 的物理速率。

## 下载备份

```sh
"$project_root/operation-cli/bin/rk5b+_sync-data" --dest "$project_root/backup/data" --dry-run
"$project_root/operation-cli/bin/rk5b+_sync-data" --dest "$project_root/backup/data" --host 192.168.50.100 --port 22 --user dev-lxh --path /home/dev-lxh
"$project_root/operation-cli/bin/rk5b+_sync-data" --dest "$project_root/backup/data" --interval 24h --count 3
```

path 为远端绝对目录，默认 `/home/dev-lxh`；dest 为本地父目录。AI 必须先确认项目位置，再显式传入 `--dest "$project_root/backup/data"`，不依赖旧位置或调用时的工作目录。CLI 的默认值可由当前可执行文件位置推导，但不能替代项目身份确认。每次独立完整备份至 `dev-lxh-时间戳`，含隐藏文件/子目录、软硬链接、JSON 来源记录和日志。需双方 rsync，不改远端，不含 home 外的 Docker 数据。

interval 24h 立即执行，再从每次完成起等待 24h；进程需持续运行，Mac 休眠期间不执行，不安装定时任务。失败退出并保留 partial，不自动清理历史。备份父目录权限设为 0700。详细限制见工具 readme。

## SFTP 上传

```sh
"$project_root/operation-cli/bin/rk5b+_upload-data" --host 192.168.50.100 --port 22 --user dev-lxh --path /home/dev-lxh/uploads --source "$project_root/workspace" --dry-run
"$project_root/operation-cli/bin/rk5b+_upload-data" --host 192.168.50.100 --port 22 --user dev-lxh --path /home/dev-lxh/uploads --source "$project_root/workspace"
```

source 为本地文件/目录，path 为远端绝对**父目录**，均必填。每次创建 `workspace-时间戳`，目录内容直接位于其中；单文件也有时间戳外层。真正使用 SFTP 子系统，无需远端 rsync/Python/shell。保留隐藏文件、空目录、符号链接，硬链接按普通文件复制。先上传 partial 再 rename，不覆盖旧数据。支持 dry-run，无周期模式，特殊文件或不支持的链接操作报错。

## 构建与校验

代理命令用法和 SSH/TUN 回退规则见 [clash.md](clash.md)。代理工具的连接参数放在子命令之前，默认 `status`，例如 `"$project_root/operation-cli/bin/rk5b+_clash" --json status`。

```sh
cd "$project_root/operation-cli"
./build.sh
shasum -a 256 -c bin/SHA256SUMS
```

Go 1.24+ 用于构建，二进制保持 `rk5b+_` 前缀，bin 内是备份。旧传输测试为 `tests/integration.py`、`tests/upload_integration.py`；执行前核对其板端临时路径已在 `/home/dev-lxh/tmp`，不直接运行仍使用系统 `/tmp` 的旧版本。新开发流验收使用独立示例项目，只操作自己的 home 内目录，不备份真实 home。
