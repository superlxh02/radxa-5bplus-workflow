# rk5b+_sync-data：远端目录备份

通过 SSH + rsync，把服务器指定目录及其全部子目录备份到 Mac。默认源为开发板 eMMC 上的 `/home/dev-lxh`，默认目标为本项目 `backup/data`。

每次生成一个独立的完整副本，以“源目录名 + 本机时间戳”命名，例如：

```text
backup/data/
├── dev-lxh-20261024-150000.123456789+0800/
│   ├── .config/
│   ├── .ssh/
│   ├── .zshrc
│   └── 其他原有文件和子目录……
├── dev-lxh-20261024-150000.123456789+0800.json
└── dev-lxh-20261024-150000.123456789+0800.log
```

源目录内容直接放入时间戳目录，不再套一层 `dev-lxh`。`.json` 记录来源、端口、起止时间和完成状态；`.log` 保存 rsync 日志。时间戳包含纳秒和时区，默认取 Mac 时间（当前为北京时间）。

## 常用命令

从项目根目录执行：

```sh
# 预览将备份的内容，不创建备份目录
./operation-cli/bin/rk5b+_sync-data --dry-run

# 立即完整备份开发板用户目录
./operation-cli/bin/rk5b+_sync-data

# 自定义 IP、SSH 端口和远端目录
./operation-cli/bin/rk5b+_sync-data --host 192.168.50.100 --port 22 --user dev-lxh --path /home/dev-lxh

# 包含空格的路径请使用引号
./operation-cli/bin/rk5b+_sync-data --host 192.168.50.100 --port 22 --path '/home/dev-lxh/my projects'

# 自定义本地备份父目录
./operation-cli/bin/rk5b+_sync-data --path /home/dev-lxh --dest /Volumes/Backup/radxa/data

# 周期备份：立即执行一次，完成后等待 24 小时再执行；Ctrl+C 停止
./operation-cli/bin/rk5b+_sync-data --interval 24h

# 每次完成后等待 30 分钟，共执行 3 次
./operation-cli/bin/rk5b+_sync-data --interval 30m --count 3

./operation-cli/bin/rk5b+_sync-data --help
```

周期模式需要进程持续运行，可放在 Mac 的 tmux 会话中；Mac 关机或休眠期间不会执行。本工具不注册系统定时任务。执行失败会返回非零退出码并停止该轮周期进程，不会将失败备份当成成功继续。

## 参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `--host` | `192.168.50.100` | IP、主机名或 SSH 别名；IPv6 不加方括号 |
| `--port` | `22` | **SSH 端口**，不是 rsync daemon 的 873 端口 |
| `--user` | `dev-lxh` | 读取远端文件的用户 |
| `--identity` | 存在时使用 `~/.ssh/id_ed25519_rock5bplus` | 私钥；`--identity ''` 使用 SSH 默认配置/agent |
| `--path` | `/home/dev-lxh` | 远端绝对目录路径，不支持 `~` 展开 |
| `--dest` | 本项目 `backup/data` | 本地备份父目录；从可执行文件位置推导，和当前工作目录无关 |
| `--dry-run` | 关闭 | 只预览，不创建目录、日志或元数据，不能与周期模式同时使用 |
| `--interval` | `0` | 完成一轮后等待的时间，例如 `30m`、`6h`、`24h`；`0` 为单次 |
| `--count` | `0` | 周期次数，`0` 表示持续；没有 interval 时只执行一次 |

把程序单独复制到本项目以外使用时，请显式提供 `--dest`。保留在 `operation-cli/bin` 或源码目录运行时可自动定位默认目录。

仓库可以移动或改名。AI 应先用已加载 skill 的定位器确认本轮 `project_root`，再明确传入 `--dest "$project_root/backup/data"`；不能仅凭程序所在目录或旧位置提示开始备份。项目未找到、搜索不完整或存在多个候选时停止写入，先明确正确位置。

## 备份范围及失败处理

- 递归读取全部普通文件、隐藏文件和子目录，没有预设缓存/工具链排除规则；包含 `.cargo`、`.rustup`、`.ssh` 等目录。
- 保留文件内容、修改时间、权限位、符号链接和副本内部的硬链接。符号链接保持为链接，不跟随去读取目标；因此指向 home 外部的链接目标不会额外备份。
- 每次新建完整副本；不增量复用旧副本，不自动清理历史备份，不修改或删除远端内容，不运行 `--delete`。
- 不复制 Linux UID/GID 所有权、ACL、扩展属性和设备节点。套接字等运行时特殊文件不是普通文件，rsync 会跳过；这不是可启动磁盘镜像，也不包含 home 以外的 Docker 数据或系统根目录。
- 当前用户无法读取的文件、空间不足、连接失败、传输时文件消失等导致 rsync 非零退出时，整体标记为未完成；未完成目录为 `.dev-lxh-时间戳.partial`。日志仍保留，已有成功备份不受影响。修复原因后再次运行会创建新的副本，旧 partial 可检查后手动删除。
- 备份期间文件仍可能被应用修改，这不是文件系统一致性快照。需要一致的项目数据时，先停止相关写入，再备份。
- 为保护 home 内的 SSH 密钥等内容，程序把 `--dest` 指定的备份父目录权限设置为 `0700`；日志和元数据为 `0600`。建议使用 APFS 等支持 Unix 权限及符号链接的本地文件系统。

## 依赖与认证

Mac 需要 `ssh` 和 `rsync`，当前系统自带的 openrsync 已通过实机测试；远端需要 `sshd`、`rsync` 和可用 shell，当前开发板已具备。无需远端 root、sudo 或额外端口。

使用密钥认证且不弹出密码输入，不保存密码。严格校验已知 SSH 主机密钥。默认固定 IP 使用已信任的 `rock5bplus.local` 主机密钥；新服务器应先通过普通 SSH 核对并信任主机密钥，再运行工具。首次认证失败可先查看根目录连接说明。

## 构建与测试

源码在本目录 `main.go`；共享 SSH 代码在 `../internal/remote`。在 `operation-cli` 执行 `./build.sh`，生成本目录 `rk5b+_sync-data`，并复制到 `../bin/rk5b+_sync-data`。当前为 macOS ARM64 原生可执行文件，Go 1.24+ 仅用于重新构建。

实机验收：在 `operation-cli` 执行 `python3 tests/integration.py`。该测试会连接当前开发板，只在远端 `/tmp/radxa-cli-test-随机串` 创建小型测试数据，完成后清理；验证递归备份、隐藏文件、中文/空格/引号路径、软硬链接、周期执行、dry-run 和错误退出，不备份或改写真实 home。
