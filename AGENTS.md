# ROCK 5B+ 开发约定

本项目管理自己的 ROCK 5B+，默认通过 `ssh rock5bplus` 以 `dev-lxh` 连接。板端是 Arch Linux ARM + 现有 BSP 内核。Codex 的设备知识入口是 `skills/gpt/rock5bplus/SKILL.md`；进行远程开发时读取其 `references/remote-dev.md`。Claude Code 使用独立的 `skills/claude/rock5bplus/SKILL.md` 及对应参考资料。

## 定位本地项目

本地仓库可以移动、改名，不能记住某个绝对路径作为固定根目录。每次先试当前工作目录；在项目子目录时可向上确认同一项目根。找不到再从 Mac / Linux 当前用户的 home 向下递归最多 10 层，home 计第 0 层，第 10 层允许检查，第 11 层不进入。使用当前已加载 skill 的 `scripts/locate-project.py`，不让环境变量或旧缓存位置优先于此顺序。固定安装目录只用于找到 skill 自身，不能当作项目根。

仓库为 `https://github.com/superlxh02/radxa-5bplus-workflow`，目录名以后与 `radxa-5bplus-workflow` 同步，仍需验证 `operation-cli/go.mod`、`operation-cli/build.sh`、`operation-cli/internal/remote`、两平台 skill 与 `readme.md`，兼容现有旧目录名称。

10 层范围内没有找到，或出现多个候选、权限 / 数量限制导致无法确定时，停止写入，并使用当前客户端的询问弹窗工具询问用户项目路径；用户提供后用 `--root` 验证。只有用户明确表示本地没有项目，才另开一次询问弹窗，询问是否同意从上述 GitHub 仓库克隆到 `~/.local/radxa-5bplus-workflow`。明确同意之前不创建目标、不克隆；未回答不代表同意。当前 Codex 可用 `request_user_input_async`，其他客户端使用可用的等价工具；无弹窗工具时说明情况并等待用户回答。

获准克隆后不覆盖已有目标，克隆完成重新验证项目结构；仓库为空或缺少源码时报告尚未发布并停止备份，不自行拼出空项目。如果预编译 CLI 不在仓库中，先按 `operation-cli/build.sh` 构建，再执行用户任务。定位脚本只返回位置或 `action=ask_path`，不代替 AI 弹窗，也不自行联网或克隆。

后文 `project_root` 均指本轮已确认的真实根目录。工具用 `"$project_root/operation-cli/bin/..."`；本地备份使用 `"$project_root/backup/data"`，写入前再次确认根目录标记。相对 skill 的参考资料从 skill 自身目录读取，相对仓库的路径从 `project_root` 推导。

## 写入位置

- 板端所有新增、修改、删除操作只允许 `/home/dev-lxh` 及其子目录；临时文件只放 `/home/dev-lxh/tmp`。这包括源码、编译输出、缓存、日志、报告、下载与解压文件。
- 现有工具与系统库可以读取；不要为任务向 `/tmp`、`/var/tmp`、`/data`、`/etc`、`/usr/local` 写入，不调用 sudo、不安装系统包、不写 systemd unit。文档中的旧 `/data` 部署和 `/root` 备份是历史记录。
- 普通开发默认使用 `rk5b+_dev` 的沙箱；性能分析、benchmark、对比等任务默认直接在板端执行。AI 要从用户任务判断意图，并通过 `--intent '用户任务描述'` 传给 CLI，或明确选择 `--sandbox off`；CLI 无法读取聊天。显式 `--sandbox on|off` 优先于自动策略。普通开发不得因沙箱报错静默降级，性能模式是正常执行选择。检查目标真实路径，拒绝符号链接绕出允许目录。
- 关闭沙箱时，写入边界依靠 home 存储约定与路径 / 环境检查，无法强制拦截任意程序向外写；执行前纠正项目中硬编码的系统路径，仍禁止 sudo。
- Mac 上源码留在当前项目，任务状态放源码根的 `.rkdev`，任务临时文件放 `.rkdev/tmp`；CLI 自身构建缓存允许放在 `operation-cli/.build`；不将凭据、`.private`、备份、运行结果与构建缓存提交到 Git。

## 开发与验证

定位并进入 `project_root` 后，使用 `operation-cli/bin/rk5b+_dev`；每个开发项目在源码根提供 `.rkdev.json`。同一轮明确选择本地编辑或板端编辑，避免同时改同一文件。

```sh
./operation-cli/bin/rk5b+_dev doctor --config workspace/remote-demo/.rkdev.json
./operation-cli/bin/rk5b+_dev cycle --config workspace/remote-demo/.rkdev.json
```

配置支持 `sandbox: "auto"|"on"|"off"`（默认 `auto`）与 `intent`（默认空字符串）。执行命令和 `doctor` 支持同名 `--sandbox`、`--intent` 参数；自动策略检查任务意图与执行命令中的 `性能分析`、`性能测试`、`基准测试`、`对比`、`benchmark`、`profiling`、`performance`、`compare`。例如性能任务使用 `cycle --intent '性能分析与benchmark对比' --config ...`，需要沙箱时显式加 `--sandbox on`。任务元数据 `execution_policy` 的 `enabled`、`reason`、`matched_keywords` 记录实际选择。

本地模式会先同步，再在板端独立任务工作区构建、测试和运行，最后回收结果。板端模式使用 `cycle --mode remote`，验证后用 `pull` 回传源码。同步出现冲突先检查两边改动；不要删除同步状态或强制覆盖来绕过冲突。

回传后检查 `pull.local_digest` 与已通过任务的 `result.json.source_digest`。保留本地改动、远端在验证后继续修改或配置变化，都可能让最终源码与已验证快照不同；此时安全合并后运行本地模式 `cycle`，验证最终组合，再报告完成。`matches_remote` 仅说明本地与当前远端一致，不能替代与任务快照的比较。

任务必须由真实退出码和项目验收条件判定。查看 `result.json`、`task.log`、测试输出和产物校验值；编译成功不等于测试或运行通过。失败时先读取失败阶段与日志，修复代码或配置后重新运行；同一任务默认最多自动修复 3 轮，连续相同外部阻断或需要新增授权时报告具体原因。用户另有迭代要求时按用户要求执行。

断开 SSH 或本地等待中断后用任务 ID 查询 `status`、`logs`、`wait`；需要停止时显式 `cancel`。报告保留失败和超时结果，不把日志回收成功当成开发任务成功。CLI 本身不调用模型，AI 按这些约定驱动迭代。

## 工具维护

修改 CLI 后运行 `operation-cli/build.sh`，运行与改动相关的单元测试和受控实机验收；板端测试数据也必须位于 `/home/dev-lxh`。更新工具自己的 README 与根 README。GPT / Codex 与 Claude Code 的 skill 分别在 `skills/gpt/rock5bplus`、`skills/claude/rock5bplus` 独立维护，均为真实文件。公共策略改动同时维护两份，平台特定说明允许不同，不相互复制覆盖。验证后运行 `skills/sync-global.sh --target gpt|claude|all`，只将所选目录发布到对应平台；默认 `all`。两套 `radxa5bplus-ops` 仅保留为历史未完成模板，不发布。不要修改用户维护的 `official_information`。
