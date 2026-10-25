# rk5b+_upload-data：通过 SFTP 上传数据

将 Mac 指定文件或目录主动上传到指定服务器。连接参数与 `sync-data` 一致：IP/主机名、SSH/SFTP 端口、用户、密钥；方向改为 **Mac → 服务器**。

使用系统 OpenSSH `sftp` 实际传输，不依赖远端 rsync、Python 或 shell；支持仅有 SFTP 子系统权限的账户。目标路径以该账户可见的文件系统为准。

## 快速使用

从项目根目录执行：

```sh
# 先预览，不连接服务器
./operation-cli/bin/rk5b+_upload-data --source ./workspace --path /home/dev-lxh/uploads --dry-run

# 上传整个 workspace，包括全部子目录和隐藏文件
./operation-cli/bin/rk5b+_upload-data --source ./workspace --path /home/dev-lxh/uploads

# 指定 IP、端口、用户、目标父目录和本地传输路径
./operation-cli/bin/rk5b+_upload-data --host 192.168.50.100 --port 22 --user dev-lxh --path /home/dev-lxh/uploads --source ./workspace

# 上传单个文件
./operation-cli/bin/rk5b+_upload-data --source ./readme.md --path /home/dev-lxh/uploads

# 其他服务器和私钥
./operation-cli/bin/rk5b+_upload-data --host 192.168.50.123 --port 2222 --user developer --identity ~/.ssh/id_ed25519 --path /srv/uploads --source './workspace/my project'

./operation-cli/bin/rk5b+_upload-data --help
```

## 目标目录规则

与 `sync-data` 相同，每次创建独立的“本地源名称＋时间戳”副本，不覆盖或删除之前的文件。`--path` 是远端**父目录**，不是最终副本名；不存在的父目录会尝试逐级创建。

假设本地源是 `workspace`，指定 `--path /home/dev-lxh/uploads`，成功后类似：

```text
/home/dev-lxh/uploads/
└── workspace-20261024-153000.123456789+0800/
    ├── .gitignore
    ├── project-a/
    └── project-b/
```

目录源的内容直接位于时间戳目录内，不再嵌套一层 `workspace`。单文件也创建时间戳目录，里面保存原文件名。时间戳采用 Mac 当前时间及其时区。

执行时先上传到 `.workspace-时间戳.partial`，全部内容处理成功后重命名为正式目录。失败返回非零退出码，可能留下 partial 供检查，不会标记成功或自动清理远端数据；再次执行会创建新的副本。

## 参数

| 参数 | 默认值 | 说明 |
| --- | --- | --- |
| `--host` | `192.168.50.100` | IP、主机名或 SSH 别名；IPv6 不加方括号 |
| `--port` | `22` | SSH/SFTP 服务端口 |
| `--user` | `dev-lxh` | 远端用户 |
| `--identity` | 存在时使用 `~/.ssh/id_ed25519_rock5bplus` | Mac 私钥；`--identity ''` 使用 SSH 默认配置/agent |
| `--path` | 必填 | 远端绝对父目录；不展开 `~` |
| `--source` | 必填 | 本地文件或目录；相对路径基于当前工作目录 |
| `--dry-run` | 关闭 | 显示数量、容量及 SFTP 操作计划，不连接服务器 |

使用 SSH 密钥认证，批处理不弹出密码输入，不把密码写入程序。新服务器需要先通过普通 SSH 或 SFTP 核对并信任主机密钥。默认固定 IP 复用已信任的 `rock5bplus.local` 主机密钥。

## 范围与行为

- 递归读取普通文件、子目录和隐藏文件，保留文件内容、权限和时间；目录保留权限位，不保留目录时间。
- 显式创建符号链接，保留目标字符串，不跟随读取。远端 SFTP 服务不支持链接操作时，整体失败并保留 partial。
- 硬链接按独立普通文件上传，不保留硬链接关系；不保留 UID/GID 所有者、ACL 或扩展属性。
- 支持中文、空格、引号、反斜杠和字面通配符。换行、回车、NUL 路径会提前拒绝，避免拆分批处理命令。
- 设备节点、套接字、FIFO 等特殊文件会在上传前报错；不存在或不可读的本地源也会提前报错。
- 父目录已存在时，逐级 mkdir 可能显示 `remote mkdir ...: Failure`，工具会继续；真正的权限问题会使后续正式创建/上传操作失败并返回非零退出码。
- 源文件在上传期间仍可能变化；需要一致副本时，先停止对源目录的写入。Ctrl+C 停止传输，partial 可能保留。

## 构建与测试

源码在本目录 `main.go`，共享连接代码在 `../internal/remote`。在 `operation-cli` 执行：

```sh
./build.sh
shasum -a 256 -c bin/SHA256SUMS

# 可选：连接真实开发板验收，自动清理自己创建的测试目录
python3 tests/upload_integration.py
```

Go 1.24+ 用于构建，运行无需 Go。生成本目录 `rk5b+_upload-data`，备份到 `../bin/rk5b+_upload-data`。当前为 macOS ARM64 原生可执行文件，运行需要系统 `sftp`。

已实机验证目录/单文件、隐藏文件、空目录、符号链接、中文/空格/引号/字面通配符/反斜杠路径、只读预览和不存在源时的错误退出。测试只使用临时数据，没有上传真实 workspace。
