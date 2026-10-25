# AI 驱动的远程开发

在本地写代码或通过 Remote-SSH 直接写板端代码，使用同一个开发命令完成同步、板端构建 / 测试 / 运行与结果回收。先执行当前 skill 的定位流程：当前目录优先，其次 home 最多 10 层；无结果、多候选或搜索不完整时调用询问弹窗。用户明确本地没有后，还需第二次独立弹窗批准，才可从固定 GitHub URL 克隆；空仓库或结构缺失时停止，不构造源码。首次克隆应先验证项目，再构建缺失 CLI。完整配置与参数见已确认项目的 `operation-cli/dev/readme.md`。

## 存储约束

用户要求板端所有新增、修改、删除仅在 `/home/dev-lxh` 内，临时文件仅在 `/home/dev-lxh/tmp`。不能向 `/tmp`、`/var/tmp`、`/data`、`/etc`、`/usr/local` 写入，不使用 sudo、包安装或 systemd 来实现开发任务。读取现有系统工具和库允许。

`/home/dev-lxh` 当前位于 eMMC；新任务先用 `doctor` 验证它仍与 `/` 不同设备。普通开发默认使用 `bwrap` 将根只读、仅开放 home 可写，遮蔽宿主 `/run` 和 `/tmp`；命令临时目录和工具缓存指向 home。普通开发遇到沙箱检查失败时修复原因，不静默降级；性能任务按下述策略直接在板端执行。

| 用途 | 板端路径 |
| --- | --- |
| 源码 | `.rkdev.json` 的 `remote_dir`，必须在 home 内 |
| 版本化 agent | `/home/dev-lxh/.local/share/rkdev/agents/<摘要>` |
| 项目状态 | `/home/dev-lxh/.local/state/rkdev/<项目名>` |
| 任务工作区 / 日志 / 报告 / 制品 | 状态目录的 `runs/<任务ID>` |
| 临时文件 | `/home/dev-lxh/tmp` 下的受控子目录 |

`board.md` 和旧运维说明里的 `/data`、`/root`、系统服务位置是历史部署记录，不是新开发流的写入目标。不要因为旧工具可操作这些位置而绕过当前约束。

## 执行策略

配置 `sandbox` 可取 `auto`、`on`、`off`，默认 `auto`；`intent` 默认空字符串。执行命令和 `doctor` 均可传 `--sandbox auto|on|off`、`--intent '用户任务描述'`。显式 `on` / `off` 优先；`auto` 检查任务意图和执行命令中的 `性能分析`、`性能测试`、`基准测试`、`对比`、`benchmark`、`profiling`、`performance`、`compare`，匹配时默认关闭沙箱，普通开发保持沙箱。

AI 应从用户请求判断性能分析或对比意图，把原意传入 `--intent`，或明确使用 `--sandbox off`，不能假定 CLI 能看到聊天。性能模式是用户授权的正常选择，用普通账号直接执行以避免沙箱对板端测量的影响；需要在性能任务中使用沙箱时指定 `--sandbox on`。

```sh
"$project_root/operation-cli/bin/rk5b+_dev" cycle --intent '性能分析与benchmark对比' --config <配置路径>
"$project_root/operation-cli/bin/rk5b+_dev" doctor --sandbox on --config <配置路径>
```

两种模式均保留项目锁、超时、日志和 home 内受管的临时目录 / 缓存。关闭沙箱时，写入边界依靠 home 存储约定与路径 / 环境检查，无法强制拦截任意程序向外写；执行前纠正项目中硬编码的系统路径，仍禁止 sudo。任务元数据 `execution_policy` 记录 `enabled`、`reason`、`matched_keywords`，交付性能结果时应说明实际模式。

## 入口与模式

CLI：`"$project_root/operation-cli/bin/rk5b+_dev"`。运行需要本地和板端 Python 3，沙箱模式需要板端 `bwrap`；不需要新常驻服务。每个项目的源码根提供 `.rkdev.json`，明确 `name`、`remote_dir`、`commands.build/test/run`、`timeout`、`artifacts`、追加排除规则和项目环境变量，按需要配置 `sandbox` 与 `intent`。

```sh
cd "$project_root"
"$project_root/operation-cli/bin/rk5b+_dev" doctor --config "$project_root/workspace/remote-demo/.rkdev.json"
"$project_root/operation-cli/bin/rk5b+_dev" cycle --config "$project_root/workspace/remote-demo/.rkdev.json"
```

- 本地编辑：默认 `cycle` 先 `push`，在板端任务工作区依次 build、test、run，最后 collect。失败也回收日志并返回非零退出码。
- 板端编辑：在配置的 `remote_dir` 修改代码，使用 `cycle --mode remote` 跳过上传；验证后 `pull` 回本地。不要在 `runs/<id>/work` 中进行需要回传的源码开发。
- 同一轮只选一个主要编辑端。`push` 检查远端自共同基线后的改动，`pull` 三方比较并保留不同文件上的本地改动；双方同文件改动冲突时停止。不能通过删除 `.rkdev/state.json` 或覆盖远端来跳过冲突。
- 回传后把 `pull` 返回的 `local_digest` 与已通过任务的 `result.json.source_digest` 比较。若保留了本地改动或远端在验证后又改动，最终组合可能从未被测试；安全合并后执行本地模式 `cycle` 验证最终组合。`matches_remote` 只表示与当前远端一致，不能证明与已验证快照一致。
- Git 正常用于提交和合并，CLI 只读取版本信息，不自动提交。源码清单摘要标识实际验证内容，包括未提交改动。源码同步拒绝符号链接和特殊文件，构建目录与缓存通过排除规则隔离；产物通过声明的 `artifacts` 回传。

新项目先在源码根运行 `rk5b+_dev init --name <项目名> --template cpp|rust|custom`。这只生成配置，不创建或覆盖业务源码。已有板端项目如 `/home/dev-lxh/workspace/faio` 可以作为 `remote_dir`；先检查内容并 `pull`，避免首次本地推送覆盖已有开发成果。

## 执行与重连

`cycle --detach` 返回任务 ID 后即可结束当前连接。任务持久化到 home，独立于 SSH 执行，使用以下子命令重连：

```sh
"$project_root/operation-cli/bin/rk5b+_dev" status <任务ID> --config <配置路径>
"$project_root/operation-cli/bin/rk5b+_dev" logs <任务ID> --config <配置路径>
"$project_root/operation-cli/bin/rk5b+_dev" wait <任务ID> --config <配置路径>
"$project_root/operation-cli/bin/rk5b+_dev" collect <任务ID> --config <配置路径>
```

显式 `cancel <任务ID>` 请求取消并终止任务进程组；中断本地等待不会自动杀死远程任务。项目锁阻止推送与另一任务同时改变项目状态。任务有总超时，失败 / 取消 / 超时均保存原始阶段结果，不显示成成功。

`run_id` 唯一标识任务。`queued` / `running` 是进行中状态，终态为 `passed`、`failed`、`timeout` 或 `cancelled`；只有 `passed` 表示请求的全部阶段通过，仍需核对本轮验收是否覆盖用户需求。

本地 `.rkdev/runs/<任务ID>` 保存回传结果；`.rkdev/tmp` 保存本地临时传输数据，不用系统临时目录；CLI 自身构建缓存允许在项目 `operation-cli/.build`。结果包含 `request.json`、`result.json`、`task.log`、`source-manifest.json`、声明的产物及校验值。读取失败阶段、退出码、测试输出与产物摘要，不能只看 SSH 成功或收集成功。

## AI 决策与迭代

用户授权开发任务后，AI 按项目配置自主执行并验证，无需为正常同步、构建和测试重复询问。先判断普通开发或性能任务，传入对应 `intent` / `sandbox`，确认验收命令确实覆盖用户要求，再运行相同策略的 `doctor` 和 `cycle`。构建通过仍要看测试、运行结果或实际硬件 / 服务验收。

失败后读取报告定位，修改源码或配置，再运行同样的验收。默认最多自动修复 3 轮；出现连续相同的外部阻断，或需要超出当前授权的动作时，保留失败结果并向用户说明具体阻断。不要为通过检查删测试、隐藏错误、静默改变执行策略或强制覆盖源码。用户给出的迭代要求优先。

CLI 本身不调用模型。Mac 上的 AI 控制端关闭后，已启动板端任务继续；新的自动修复迭代需要控制端恢复，或将 AI 控制进程放到另一台常在线主机。只有最终交付源码与通过的验证快照一致，才可称交付版本通过；否则准确说明板端版本通过、保留的本地改动尚未联合验证。交付时给出真实终态、任务 ID、源码摘要、本地报告路径，以及仍未覆盖的验收范围。
