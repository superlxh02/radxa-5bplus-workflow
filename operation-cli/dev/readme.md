# rk5b+_dev：板端开发闭环

在 Mac 编辑或直接在板端编辑，统一执行源码同步、板端编译、测试、运行和结果回收。Go 启动器内嵌 Python 客户端、板端 agent 与共享校验代码；运行需要 Mac 和板端均有 Python 3，沙箱模式需要板端可用的 bubblewrap (`bwrap`)。构建启动器需要 Go，运行不需要 Go。

验证状态：2026-10-25 已通过真实 ROCK 5B+ 的 C++ 编译 / CTest / 运行闭环，以及 11 项流程集成检查。验收记录见文末；既有检查不代表本次新增性能模式已完成实机性能验收。

CLI 不调用大模型。AI 使用这些命令读取真实结果、修改代码并重试；板端执行器在 SSH 断开后继续运行。若 Mac 关闭，已启动的板端任务继续，后续 AI 修复要等控制端恢复，或由另一个常在线控制端接续。

## 存储边界

板端所有新增文件、修改和删除必须仅在 `/home/dev-lxh` 下。临时文件仅放 `/home/dev-lxh/tmp`，不使用系统盘临时目录。`doctor` 检查 home 与根分区不是同一个设备，并按所选执行策略检查沙箱能力。

| 内容 | 位置 |
| --- | --- |
| 项目源码 | 配置的 `remote_dir`，例如 `/home/dev-lxh/workspace/rkdev-remote-demo` |
| 按代码摘要部署的 agent | `/home/dev-lxh/.local/share/rkdev/agents/<摘要>` |
| 项目状态与任务 | `/home/dev-lxh/.local/state/rkdev/<项目名>` |
| 单次任务工作区 | 上述目录的 `runs/<任务ID>/work` |
| 临时传输、命令临时文件 | `/home/dev-lxh/tmp` 下的受控子目录 |
| 本地同步基线、任务报告与临时文件 | 本地源码根 `.rkdev`，临时文件在 `.rkdev/tmp` |

普通开发的构建、测试和运行命令默认由 `bwrap` 执行：根文件系统只读，只有 `/home/dev-lxh` 开放写入。`/tmp` 与 `/dev/shm` 被只读空目录遮蔽，宿主 `/run` 的服务套接字也不可见。若 `/etc/resolv.conf` 指向 `/run` 下的普通文件，执行器将其复制到 home 内的任务临时目录，并在沙箱的原路径提供只读副本，保留 DNS 解析。实现见 [`agent.py`](agent.py) 的 `runtime_mask`。

性能任务可按下述策略使用普通账号直接执行。两种模式的临时目录和工具缓存环境均指向 home 下的目录；依赖可以读取既有系统工具和库，不使用 sudo、系统包安装或新增系统服务。

关闭沙箱时，写入边界依靠 home 存储约定与路径 / 环境检查，无法强制拦截任意程序向外写；执行前纠正项目中硬编码的系统路径，仍禁止 sudo。不要通过软链接、绝对制品路径或环境变量改写绕过存储约束。

现有面板和 Mihomo 的 `/data` 部署属于历史运维配置，本工具不迁移、不修改这些服务。

## 第一次使用

从项目根运行已提供的 C++ / CTest 示例：

```sh
./operation-cli/bin/rk5b+_dev doctor --config workspace/remote-demo/.rkdev.json
./operation-cli/bin/rk5b+_dev cycle --config workspace/remote-demo/.rkdev.json
```

在自己的源码目录生成配置：

```sh
"$project_root/operation-cli/bin/rk5b+_dev" init --name my-project --template cpp
```

`project_root` 是通过当前工作区或已加载 skill 的定位器确认的仓库根目录，不能写死为某个历史绝对路径；执行 `init` 时当前目录仍是自己的源码目录。

`init` 只生成 `.rkdev.json`，不重写现有源文件、不自动提交 Git；已有配置时拒绝覆盖。模板可选 `cpp`、`rust` 或 `custom`，生成后检查项目实际构建、测试和运行命令。现有项目可以指定 `--remote-dir /home/dev-lxh/workspace/faio`；第一次同步发现远端已有不同内容时，应先检查并使用 `pull` 导入，不能直接覆盖。

## 项目配置

配置文件所在目录是本地源码根。默认读取当前目录 `.rkdev.json`，也可在子命令后指定 `--config <路径>`。

```json
{
  "version": 1,
  "name": "remote-demo",
  "remote_dir": "/home/dev-lxh/workspace/rkdev-remote-demo",
  "commands": {
    "build": [
      "cmake -S . -B build -G Ninja",
      "cmake --build build --parallel 2"
    ],
    "test": ["ctest --test-dir build --output-on-failure --no-tests=error"],
    "run": ["./build/remote-demo"]
  },
  "timeout": 300,
  "sandbox": "auto",
  "intent": "",
  "env": {},
  "artifacts": ["build/remote-demo"],
  "exclude": []
}
```

`timeout` 为单次任务总秒数。命令按数组顺序执行，任一失败即停止后续阶段并保存结果。`env` 用于如编译选项等项目变量，不能覆盖受管的 home / 临时目录与缓存变量。`artifacts` 是任务工作区内的相对路径或 glob，不允许逃逸工作区。

## 普通开发与性能任务

`sandbox` 可取 `auto`、`on`、`off`，默认 `auto`；`intent` 默认空字符串。执行命令和 `doctor` 支持 `--sandbox auto|on|off` 与 `--intent '用户任务描述'`，显式 `on` / `off` 优先于自动判定。`auto` 检查任务意图和执行命令中的性能分析、性能测试、基准测试、对比、benchmark、profiling、performance、compare；匹配时默认不用沙箱，普通开发默认使用沙箱。

```sh
./operation-cli/bin/rk5b+_dev cycle --intent '性能分析与benchmark对比' --config workspace/remote-demo/.rkdev.json
./operation-cli/bin/rk5b+_dev doctor --sandbox on --config workspace/remote-demo/.rkdev.json
```

AI 应从用户任务判断是否进行性能分析或对比，并把原意传给 `--intent`，或明确选用 `--sandbox off`，CLI 无法读取聊天。性能模式直接在板端普通账号下执行，以避免沙箱对测量的影响；需要强制沙箱时使用 `--sandbox on`。这是正常的任务策略，普通开发不能因沙箱报错静默改成直接执行。

两种策略均保留总超时、项目锁、日志、受管临时目录和缓存。任务元数据 `execution_policy` 的 `enabled`、`reason`、`matched_keywords` 记录实际策略；性能报告应注明该模式。对新策略的说明不替代性能实测。

源码默认排除 `.git`、`.rkdev`、常见构建目录、依赖缓存和凭据目录；`exclude` 用于追加项目排除规则。需要回传的编译产物应声明到 `artifacts`，不要把构建目录作为源码同步。当前源码同步拒绝符号链接和特殊文件，遇到时修正源码布局或显式排除对应路径。

## 两种编辑方式

本地编辑时，`cycle` 默认执行 `push → build → test → run → collect`。推送按文件摘要传输变化文件和明确的删除列表，远端自上次共同基线发生改动时拒绝覆盖。单独的 `push` 用于只同步源码。

板端编辑时，先打开配置的 `remote_dir`，验证使用：

```sh
./operation-cli/bin/rk5b+_dev cycle --mode remote --config workspace/remote-demo/.rkdev.json
./operation-cli/bin/rk5b+_dev pull --config workspace/remote-demo/.rkdev.json
```

`--mode remote` 跳过上传，复制远端当前源码到独立任务工作区后验证。`pull` 三方比较上次共同基线、本地源码和远端源码；保留本地不冲突的改动，合并远端不同文件的改动。同一个文件两边修改且内容不同会停止，不自动做文本合并。处理冲突后再运行，不删除基线强行推进。

`pull` 返回最终本地源码的 `local_digest` 与 `matches_remote`。交付前将 `local_digest` 与已通过任务的 `result.json.source_digest` 比较；不同表示最终组合尚未通过该次验证，应安全合并后执行本地模式 `cycle`。即使两端现在相同，若远端在上次测试后改动过，也需要验证新版本。

Git 用于正常开发中的版本管理。任务记录可取得的提交信息和源码清单摘要；即使工作树未提交，仍能通过摘要识别本次实际验证内容。工具不自动创建提交或推送到外部仓库。

## 任务、日志与结果

| 命令 | 行为 |
| --- | --- |
| `doctor` | 检查连接、存储边界、工具与当前执行策略所需能力 |
| `push` / `pull` | 同步源码并检查共同基线和冲突 |
| `build` | 在独立任务中构建并回收结果 |
| `test` | 构建后测试并回收结果 |
| `run` / `cycle` | 构建、测试、运行并回收结果 |
| `start` | 启动任务并返回任务 ID |
| `status [任务ID]` | 查看项目任务或指定任务状态 |
| `logs <任务ID>` | 读取任务日志 |
| `wait <任务ID>` | 等待任务终态 |
| `cancel <任务ID>` | 请求取消，终止本任务进程组 |
| `collect <任务ID>` | 回收报告、日志和声明的产物 |

连接参数放在子命令之前，例如 `rk5b+_dev --host rock5bplus --port 22 --user dev-lxh cycle --config ...`。默认走现有 `rock5bplus` SSH 别名，密钥认证并严格校验已信任的主机密钥。

需要脱离当前 SSH 等待时使用：

```sh
./operation-cli/bin/rk5b+_dev cycle --detach --config workspace/remote-demo/.rkdev.json
./operation-cli/bin/rk5b+_dev status <任务ID> --config workspace/remote-demo/.rkdev.json
./operation-cli/bin/rk5b+_dev logs <任务ID> --config workspace/remote-demo/.rkdev.json
./operation-cli/bin/rk5b+_dev wait <任务ID> --config workspace/remote-demo/.rkdev.json
./operation-cli/bin/rk5b+_dev collect <任务ID> --config workspace/remote-demo/.rkdev.json
```

任务持有项目锁，推送和另一任务不会同时修改其状态。中断本地等待不等于取消板端任务；需要停止时调用 `cancel`。失败、超时和取消保留结果，`cycle` 也会尝试回收失败日志并以非零退出码返回。

任务由 `run_id` 唯一标识；状态从 `queued` / `running` 进入终态 `passed`、`failed`、`timeout` 或 `cancelled`，只有 `passed` 表示本轮所请求阶段全部通过。`exit_code` 保留最近执行命令的原始退出码，各阶段的 `commands` 也记录各自退出码；取消与超时仍应结合任务终态判断。

任务目录包含 `request.json`、`result.json`、`task.log`、`source-manifest.json` 和 `artifacts`。结果记录阶段状态及退出码、源码摘要、板端和工具链信息；产物附 SHA-256。本地收集到 `.rkdev/runs/<任务ID>`，回收时校验路径和制品摘要。`work` 是板端构建工作区，不整目录下载到 Mac。

## AI 迭代与完成条件

AI 先明确项目验收命令和普通开发 / 性能任务意图，给 `doctor` 与 `cycle` 传入一致的 `intent` / `sandbox` 策略。失败时读取 `result.json` 中的失败阶段和 `task.log`，修复源码或配置后重新运行；默认最多自动修复 3 轮，遇到重复的外部阻断时报告具体原因，不无限重试，也不因沙箱报错静默改策略。

只有本轮要求的构建、测试、运行检查全部通过，回传结果完整且所需源码已同步，才报告完成。已启动任务、编译成功或收集日志成功都不能替代业务验收。任务 ID、源码摘要与本地报告路径应出现在交付结果中。

## 验收记录与使用边界

2026-10-25 实机 C++ 示例任务 `20261025T034615Z_0a4d455fcdbf` 已完成 GCC 编译、CTest 输出检查、运行与二进制回传。报告位于示例源码根的 `.rkdev/runs/20261025T034615Z_0a4d455fcdbf`。

流程集成覆盖初次 / 零变更上传、远端改动防覆盖、三方回传与同文件冲突、板端编辑模式、失败退出码 7 与日志回收、总超时、断线后查询 / 项目锁 / 取消，以及临时目录和符号链接逃逸限制。运行方式：

```sh
cd "$project_root/operation-cli"
./build.sh
python3 tests/dev_integration.py
shasum -a 256 -c bin/SHA256SUMS
```

集成测试只创建和清理自己在 `/home/dev-lxh/tmp` 下的唯一测试项目，以及对应 home 内任务状态；不会操作已有业务项目。结果保存在项目根 `.rkdev/reports/dev-integration.json`。

每个任务使用独立源码快照，默认重新构建；需要加速时可使用 home 内的编译缓存。任务快照、日志与制品保留在 home，由用户按任务目录主动清理。库项目可用 `test` 只执行构建与测试；`cycle` 要求实际配置 `run`。源码清单最多 100,000 个文件、请求头最多 64 MiB，不同步空目录；目录改成文件的推送会在修改前拒绝，需先处理源目录中排除文件并分步调整。

此轮验证覆盖 C++ 示例与通用执行器；Rust 模板已提供，用户实际 Rust 项目和 faio 的业务验收需要各自配置后运行。
