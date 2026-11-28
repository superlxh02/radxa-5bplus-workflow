---
name: rock5bplus
description: 管理 lxh 自己位于家庭局域网的 Radxa ROCK 5B+（RK3588），通过 Mac 进行 AI 远程开发闭环、SSH、测速、备份、SFTP 上传、Mihomo/Clash 管理与板级资料查询。用户提到自己的 radxa、rock5bplus、rk5b+ 或 192.168.50.100 时使用。
---

# 私人 ROCK 5B+ 开发板（Claude Code）

这是用户自己的开发板。开发板通过以太网连接家里的路由器，Mac 通过 Wi-Fi 连接同一路由器，以局域网 IP 互通；SSH/SFTP 不需要公网 IP 或端口转发。开发板自身的 Wi-Fi 保持 DHCP。

本份供 Claude Code 使用，显式调用 `/rock5bplus`。本地项目目录可以移动或改名；只有 skill 的分发位置固定，不能把安装目录或历史项目位置当成仓库根目录。

## 先定位本地项目

每个任务开始先定位并确认本次的 `project_root`，再读项目文件、调用 CLI、上传或备份。下例中的 `skill_dir` 使用本平台默认分发位置；若当前实际加载位置不同，取当前 `SKILL.md` 的父目录。

```sh
skill_dir="$HOME/.claude/skills/rock5bplus"
project_root="$(python3 "$skill_dir/scripts/locate-project.py")" || exit 1
```

定位器只读定位，既不弹窗也不克隆。返回非零后由 AI 进入下述询问流程，不能把命令失败当成任务已完成。顺序固定为：

1. 先检查当前工作目录；若它是项目子目录，向父级确认是否属于同一项目。
2. 当前目录不属于项目时，从 Mac / Linux 当前用户的 home 递归搜索，home 本身为深度 0，最多向下 10 层。不得自行增加深度或绕到 home 外继续默认搜索。`--search-root` 仅用于明确手动指定的范围，也最多 10 层。默认不读取位置缓存或环境变量中的旧项目路径来插队。
3. 在范围内没有找到、存在多个候选或搜索不完整时，停止写入，**必须调用 AI 客户端的询问弹窗工具**。当前客户端可用时用 `request_user_input_async`，其他客户端使用等价询问工具；不能只留一句普通聊天询问就当成流程完成。第一次弹窗询问“项目在本机的哪个路径？”，允许用户填写路径或明确选择“本地没有项目”。有候选时在弹窗中提供候选，供用户选择；搜索不完整不等于本地没有。
4. 用户提供路径后，用 `python3 "$skill_dir/scripts/locate-project.py" --root "<用户提供的路径>"` 验证。只有用户明确回答本地没有项目，才进入下面单独的克隆授权弹窗；找不到或未回答均不授权克隆。

项目目录以后与 GitHub 仓库名 `radxa-5bplus-workflow` 同步，但仍可移动。兼容当前旧目录名，名称只帮助识别，不替代结构验证：必须核对 `operation-cli/go.mod` 的模块、构建脚本、共享远程代码、两平台 skill 与 `readme.md` 等标记。不要自动挑第一个候选、新建历史路径或创建同名空仓库。

## 本地没有项目时的克隆流程

只有第一次弹窗明确得到“本地没有项目”，才**第二次单独调用询问弹窗工具**，询问：“是否同意从 https://github.com/superlxh02/radxa-5bplus-workflow 克隆到 `$HOME/.local/radxa-5bplus-workflow`？”选项以“不同意”为默认；拒绝、关闭弹窗或未回答均不执行。不能把两次询问合并，也不能把用户只是提供了路径理解为克隆授权。若客户端没有可用的询问弹窗工具，说明无法完成这一交互并停止克隆，不伪造同意。

只有该次克隆获得明确批准后，才执行固定 URL 的克隆。目标已存在时停止，不覆盖或清空。示例中的目标只是获批首次克隆的默认位置，不是后续定位的固定项目根：

```sh
clone_target="$HOME/.local/radxa-5bplus-workflow"
test ! -e "$clone_target" && test ! -L "$clone_target" || exit 1
mkdir -p "$HOME/.local"
git clone -- https://github.com/superlxh02/radxa-5bplus-workflow "$clone_target"
project_root="$(python3 "$skill_dir/scripts/locate-project.py" --root "$clone_target")" || exit 1
```

克隆成功后仍必须重新验证项目结构。该 GitHub 地址已确定；若仓库仍为空或缺少必要源码，说明“仓库尚未发布完整源码”，停止备份和后续操作，不要求用户另建仓库，也不自行生成项目文件冒充下载完成。源码完整时检查所需 CLI；二进制不进入 Git，首次克隆通常需要在已验证的项目中执行 `operation-cli/build.sh` 构建缺失命令，然后才调用工具。

`references/`、`scripts/` 相对当前 skill 所在目录读取；源码、CLI、配置、工作区与备份相对已确认的项目根读取。所有本地备份默认写到 `$project_root/backup` 下，普通数据备份明确传 `--dest "$project_root/backup/data"`。写入前再次确认项目结构仍存在；项目移动或路径报错时重新定位，不复用旧会话中的绝对路径。

## 当前写入边界

2026-10-25 用户约束：板端所有新增、修改、删除操作仅允许 `/home/dev-lxh` 及子目录；临时文件仅放 `/home/dev-lxh/tmp`。源码、构建、缓存、日志、报告、下载与解压都遵守此约束。读取既有系统工具和库允许。新开发任务不向 `/tmp`、`/var/tmp`、`/data`、`/etc`、`/usr/local` 写入，不使用 sudo、包安装或 systemd；旧文档中的这些位置是历史记录，不能据此继续写入。

## 任务入口

- 日常连接：`ssh rock5bplus`。固定有线地址 `192.168.50.100/24`，SSH/SFTP 端口 `22`，用户 `dev-lxh`，网关/DNS `192.168.50.1`。
- Mac 连接优先读取当前 `ssh rock5bplus` 的配置；用 `ssh -G rock5bplus` 核对实际 HostName、User、Port 与 IdentityFile，密钥位置不固定。显式 IP 连接可用 `ssh -o HostName=192.168.50.100 -o HostKeyAlias=rock5bplus.local rock5bplus`，保留别名配置与已信任的主机密钥。
- 实际系统是 **Arch Linux ARM + 可启动的 Rockchip BSP 6.1 内核**。官方 RadxaOS 的 apt/dpkg/rsetup 步骤不能直接照搬到这台 Arch 上。
- 根目录在 32GB SD；128GB eMMC 承载 `/home/dev-lxh`、Docker/containerd 数据。不要把数据盘当成空白刷机目标。
- 地址、设备号、挂载与内核会变；操作前按任务检查 `ip -br address`、`lsblk`、`findmnt`、`uname -r`，不要仅凭历史设备号确定写入目标。
- 按用户当前授权执行任务；仅打开本 skill 不代表授权擦除/重装/刷写。诊断先看日志，不将擦除 SPI/eMMC 作为常规检查步骤。

## 按任务读取参考资料

| 任务 | 文件 |
| --- | --- |
| 本地 / 板端编辑、源码同步、编译测试运行、任务重连与 AI 修复迭代 | [references/remote-dev.md](references/remote-dev.md) |
| 内网、SSH、账号来源、存储、已装环境、启动保护与历史修复 | [references/board.md](references/board.md) |
| 六个自制 CLI、参数、方向、默认路径、源码与构建 | [references/tools.md](references/tools.md) |
| 板端性能分析、trace、抓包、内核日志与崩溃栈 | [references/performance.md](references/performance.md) |
| 板端 Clash/Mihomo、订阅导入/更新、节点/模式、系统代理、LAN、自启动和 TUN | [references/clash.md](references/clash.md) |
| Homebrew rkdeveloptool、Maskrom、选存储、读取与刷机方法 | [references/rkdeveloptool.md](references/rkdeveloptool.md) |
| 5B+ 接口、原理图/CAD、GPIO、串口、供电与验证 | [references/hardware.md](references/hardware.md) |
| 安装、系统移植、U-Boot、设备树、内核/模块与镜像构建 | [references/development.md](references/development.md) |
| 官方页面分类、下载入口与源码仓库 | [references/official-index.md](references/official-index.md) |

只读当前任务相关的参考文件。官方索引是 2026-10-24 的站点地图快照，覆盖 ROCK 5B/5B+ 合并栏目；具体操作时打开原文，检查型号、板版本、分支和兼容性。

## 命令入口

自制二进制都在本次定位的 `$project_root/operation-cli/bin/`，执行时对完整路径加引号：

- `rk5b+_dev`：按项目同步源码，板端编译 / 测试 / 运行，回收日志、报告与产物；支持远端编辑后回传和断线重连。运行需要本地 / 板端 Python 3，沙箱模式需要板端 bwrap。
- `rk5b+_rk_rate`：Mac ↔ 板子 SSH 通道双向测速。
- `rk5b+_sync-data`：服务器 → Mac，显式指定 `--dest "$project_root/backup/data"`，备份至本次确认的项目。
- `rk5b+_upload-data`：Mac → 服务器，使用真正的 SFTP。
- `rk5b+_clash`：通过 SSH 操作板端 Mihomo；TUN 切换使用此命令，保留新 SSH 验证和自动回退。
- `rk5b+_perf`：面向 AI 的板端性能分析，封装 strace / ltrace / perf / tcpdump / dmesg / gdb；支持 `--json`、`--ndjson`、`--detach` 与原始证据下载。

开发命令使用前先读取 `references/remote-dev.md`，执行与任务策略一致的 `doctor`。普通开发默认沙箱；性能分析、benchmark、对比等任务默认不用沙箱。AI 从用户任务判断意图并传入 `--intent`，或显式选择 `--sandbox off`，不要假定 CLI 能读取聊天。`--sandbox on|off` 优先；普通开发不得因沙箱报错静默降级。

沙箱模式根只读、仅 home 可写。关闭沙箱时，写入边界依靠 home 存储约定与路径 / 环境检查，无法强制拦截任意程序向外写；先纠正项目硬编码的系统路径，仍禁止 sudo。两种模式均遵守上面的写入和临时目录约束。

共同支持 `--host`、`--port`、`--user`、`--identity`、`--help`，采用密钥认证。使用从 `project_root` 派生的完整路径，避免依赖调用环境的 PATH。Homebrew 刷机工具保持原名，运行时用 `command -v rkdeveloptool` 查找其实际位置。

## 更新交付

修改 CLI 后运行 `operation-cli/build.sh`，生成源码目录中的二进制并备份到 `bin`；同步根目录和工具自身 readme，二进制始终保留 `rk5b+_` 前缀。

本份独立源文件在已确认项目根下的 `skills/claude/rock5bplus`。修改后运行 `"$project_root/skills/sync-global.sh" --target claude`，仅发布到 `~/.claude/skills/rock5bplus`。另一平台的源文件单独维护，公共设备事实、目录限制和开发策略变更应同步更新两份；平台特定说明允许不同，不用其中一份覆盖另一份。现有 `official_information` 目录由用户维护，除非明确要求，不修改该目录。
