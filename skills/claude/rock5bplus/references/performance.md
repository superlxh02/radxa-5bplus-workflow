# 板端性能分析 CLI

`rk5b+_perf` 是给脚本和 AI 使用的确定性采集工具，封装 strace、ltrace、perf stat、perf record、tcpdump、dmesg、gdb。它不调用模型；采集、解析、中文结论全部在板端 runner 完成。Web 看板与它共用同一套 schema/runner。

## 何时使用

- 用户问“为什么慢 / 卡 / 启动慢 / 崩溃 / 网络异常 / 内核报错”，先考虑本工具，而不是凭日志猜。
- 需要附加已有进程，或跟随一个可执行文件启动。
- 需要把 pcap、perf.data、原始日志作为证据保留并下载。
- 看板适合人工浏览；CLI 适合脚本和 AI 迭代。两者结果字段一致。

## 基本流程

```sh
perf="$project_root/operation-cli/bin/rk5b+_perf"

"$perf" --host rock5bplus doctor
"$perf" --host rock5bplus ps
"$perf" --host rock5bplus tools
"$perf" --host rock5bplus schema strace

# 附加
"$perf" --host rock5bplus strace --pid 1234 --duration 10
"$perf" --host rock5bplus perf stat --pid 1234 --duration 10
"$perf" --host rock5bplus perf record --pid 1234 --duration 15
"$perf" --host rock5bplus gdb --pid 1234

# 跟随启动；-- 之后是目标 argv，不经过 shell
"$perf" --host rock5bplus perf record -- ./media-pipeline --workers 4

# 网络与内核
"$perf" --host rock5bplus tcpdump --interface any --filter 'tcp port 443' --duration 15
"$perf" --host rock5bplus dmesg --level warn --lines 500

# 任务
"$perf" --host rock5bplus jobs
"$perf" --host rock5bplus report <job-id>
"$perf" --host rock5bplus events <job-id>
"$perf" --host rock5bplus fetch --out /tmp/strace.txt <job-id> raw/strace.txt
```

连接参数可以放在子命令前或后；工具参数放在子命令后。`--pid` 与 `-- <command>` 互斥。

## AI 读取约定

- `--json`：输出 `schema: rkperf/v1` 的 summary。读取 `headline`、`metrics`、`findings`、`tables`、`nextCommands`，不要把中文 headline 解析成结构化字段。
- `--ndjson`：进度事件，最后一行是结果。
- `--detach`：只启动，返回 jobId；之后用 `jobs/report/events` 查询。
- `--raw`：显示板端原始证据路径；`fetch [--out 路径] <job-id> <附件>` 下载 pcap/perf.data/日志。
- 退出码：0 完成（有 findings 也为 0）、2 参数、3 目标/任务不存在、4 权限或忙、5 超时、6 工具不可用、7 内部。不要用输出文本判断成败，用退出码和 `status`。

## 工具范围

已开放：strace、ltrace、perf stat、perf record/report、tcpdump、dmesg、gdb（attach 与 launch）。

暂不开放：valgrind、AddressSanitizer、ThreadSanitizer。当前 BSP 的 `ld-linux` 被 strip，valgrind 3.25.1 无法启动；ASAN/TSAN 需要重新插桩编译，不能附加已有二进制。`tools` 会返回具体原因和替代路径，不要假装可用。

tcpdump 只使用板端 `/usr/local/libexec/rk5b-perf/tcpdump`（`cap_net_raw` 私有副本），需要先由 `panel/deploy/deploy.py` 安装；不要调用系统 `/usr/bin/tcpdump` 或自行 `setcap`。过滤器先由 `tcpdump -d` 校验。

## 安全与边界

- runner 以 dev-lxh 运行，不使用 sudo；板端写入限制在 `/home/dev-lxh`，任务状态在 `~/.local/state/rkperf`。
- 目标命令直接以 argv 执行，不拼 shell；不要通过本工具执行需要 root、管道或重定向的命令。
- 默认只允许附加属于 dev-lxh 的 PID，并校验 starttime；不要用 PID 猜测或跨用户附加。
- 一次只允许一个重采集任务（dmesg 可并发），单次默认 10 秒，最长 30 分钟；不要并发跑多个 perf record。
- 原始 pcap/raw 可能含敏感内容；下载后按用户数据对待，不提交到 Git。

## 结果怎么讲给用户

先给一句话结论，再列 1–3 条最重要的 findings 和证据，最后给下一步命令。没有异常也要明确说“本次采样范围内没有发现高置信度异常”，不要为了显得有产出而编造问题。perf 热点缺少 `-g` 符号时，明确说明需要重新编译，不要解读空火焰图。
