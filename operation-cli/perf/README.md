# rk5b+_perf

板端性能分析 CLI，封装 strace、ltrace、perf stat、perf record、tcpdump、dmesg 和 gdb。采集、解析与中文结论都在板端 runner 完成，本机二进制只负责上传 runner、发起任务和取回结果。

看板「性能诊断」页使用同一套 runner 和 `rkperf/v1` 结果，因此 CLI 的任务可以在看板中查看，看板启动的任务也可以用 `report` 读取。

## 前置条件

- Mac 已配置 `ssh rock5bplus`，默认连接 `dev-lxh@192.168.50.100:22`；也可用 `--host` 指定别名或地址。
- 板端 `dev-lxh` 可运行 Python 3，且已安装所需工具。先执行 `doctor` 检查。
- tcpdump 需要先运行 `panel/deploy/deploy.py`，安装 `/usr/local/libexec/rk5b-perf/tcpdump` 和 `cap_net_raw`。未安装时 `doctor` 会显示不可用，任务不会改用系统 `/usr/bin/tcpdump`。
- 本机二进制由仓库构建脚本生成：

```sh
cd <project_root>
./operation-cli/build.sh
./operation-cli/bin/rk5b+_perf doctor
```

首次运行会把内嵌的 runner 按摘要上传到板端 `~/.local/lib/rkperf/<hash>/`。任务状态在 `~/.local/state/rkperf/jobs/`，SSH 断开不影响已经启动的板端任务。

## 命令

| 命令 | 用途 |
| --- | --- |
| `doctor` | 检查板端工具、权限和私有 tcpdump |
| `ps` | 列出当前用户可以附加的进程 |
| `tools` | 查看七个工具的可用状态、版本和不可用原因 |
| `schema [工具]` | 输出工具参数的中文名称、说明、类型和默认值 |
| `strace` | 跟踪系统调用、错误返回和慢调用 |
| `ltrace` | 跟踪动态库函数调用 |
| `perf stat` | 统计 CPU 周期、指令、上下文切换和缺页 |
| `perf record` | 按频率采样调用栈，生成热点函数和火焰图 |
| `tcpdump` | 抓取网络包，生成会话和重传摘要 |
| `dmesg` | 读取内核环形缓冲区，按 OOM、存储、温度、USB 和崩溃分类 |
| `gdb` | 附加或跟随启动，抓取线程栈和寄存器 |
| `jobs` | 列出最近任务 |
| `report <job-id>` | 重新输出已完成任务的中文报告 |
| `events <job-id>` | 查看任务进度事件 |
| `fetch [--out 路径] <job-id> <附件>` | 下载 pcap、perf.data、日志等原始证据 |
| `stop <job-id>` | 请求停止运行中的任务 |
| `rm <job-id>` | 删除任务及其附件 |

全局参数 `--json`、`--ndjson`、`--raw`、`--no-color`、`--detach`、`--timeout`、`--host`、`--port`、`--user`、`--identity` 和 `--runner-dir` 可以放在子命令前或后；`--` 之后的参数不再按全局参数解析。

## 附加进程与跟随启动

strace、ltrace、perf stat、perf record 和 gdb 支持两种模式：

- `--pid <PID>`：附加到已有进程。
- `-- <命令> [参数]`：启动目标程序并跟随采集。参数按 argv 执行，不经过 shell。

两种模式不能同时使用。附加模式会校验 PID 属于当前用户，并校验 `/proc/<pid>/stat` 的 starttime，避免 PID 复用后附加到错误进程。

```sh
# 附加
rk5b+_perf strace --pid 1234 --duration 10

# 跟随启动
rk5b+_perf perf record -- ./media-pipeline --workers 4

# 只启动，不等待；之后用 jobs / report 查询
rk5b+_perf strace --detach --pid 1234
```

tcpdump 只抓取实时流量，dmesg 只读取当前内核日志，两者不使用 PID。

## 工具参数

### strace

```sh
rk5b+_perf strace --pid 1234 --duration 10 \
  --syscalls network --follow-forks --slow-ms 20
```

- `--syscalls all|network|file|process|memory|ipc|signal`：只保留一类系统调用。
- `--follow-forks`：跟随 fork/clone 产生的子进程和线程，默认开启。
- `--string-len`：参数字符串截断长度，默认 256。
- `--slow-ms`：慢调用阈值，默认 20ms。

结果按调用次数、失败返回、真实错误和慢调用聚合。`ENOENT`、`EAGAIN`、`EINTR` 等常见返回值会单独标记为“查找未命中/可重试”，不和真实错误混在一起。

### ltrace

```sh
rk5b+_perf ltrace --pid 1234 --duration 10 --library libc.so.6
```

- `--library`：只追踪指定动态库；留空表示全部。
- `--follow-forks`、`--string-len`、`--slow-ms` 与 strace 含义相同。

### perf stat

```sh
rk5b+_perf perf stat --pid 1234 --duration 10 --events basic
rk5b+_perf perf stat --pid 1234 --duration 10 --events sched --interval 1
```

- `--events basic`：CPU 周期、指令、任务时钟等基础计数器。
- `--events sched`：上下文切换、CPU 迁移等调度事件。
- `--interval`：采样刷新间隔，单位秒；0 表示结束时只输出一次。

RK3588 上 `cycles` 等硬件事件可用，`task-clock`、`cpu-clock` 等部分软件事件可能没有采样数据；结果会说明实际使用的事件，不会把空样本解释成“没有性能问题”。

### perf record

```sh
rk5b+_perf perf record --pid 1234 --duration 10 \
  --event cycles --frequency 99 --call-graph --top 20
```

- `--event cycles|instructions|branch-misses`：采样事件。
- `--frequency`：采样频率，默认 99 Hz。频率越高，开销越大。
- `--call-graph`：采集调用栈，默认开启；火焰图依赖该选项。
- `--top`：热点函数数量，默认 20。

目标程序需要带 `-g` 编译，调用栈才能落到函数名。没有符号时结果会明确提示，不会生成无法解释的火焰图。

### tcpdump

```sh
rk5b+_perf tcpdump --interface any \
  --filter 'tcp port 443' --duration 15 --packets 2000
```

- `--interface`：网卡名；`any` 表示所有接口。
- `--filter`：BPF 过滤器，执行前由私有 tcpdump 的 `-d` 校验。
- `--packets`：最多抓取报文数，默认 2000。
- `--snaplen`：每包抓取字节数，默认 128。

结果包含报文数、流量、会话、RST、疑似重传和 500ms 分桶时间线；pcap 作为附件保留。原始 pcap 可能包含敏感内容，下载后按用户数据处理。

### dmesg

```sh
rk5b+_perf dmesg --lines 500 --level warn --grep usb
```

- `--lines`：读取最近多少行，默认 200。
- `--level all|warn|err`：过滤级别。
- `--grep`：关键词过滤；留空不过滤。

结果按 OOM、存储、温度/降频、USB、崩溃和其他错误/警告分类。`dmesg` 读取的是当前环形缓冲区，重启后旧日志会消失。

### gdb

```sh
rk5b+_perf gdb --pid 1234 --threads all --depth 20
rk5b+_perf gdb --duration 10 -- ./app --once
```

- `--threads all|current`：抓取全部线程或当前线程。
- `--depth`：每个线程的最大栈深度，默认 20。
- `--registers`：包含寄存器快照，默认开启。

附加模式会在采集结束后 detach，尽量不影响目标进程。启动模式会先运行目标程序，再抓取线程栈；如果程序在采集窗口内没有退出，gdb 到时终止，目标进程可能一起结束。采集结束收到的 SIGINT 会标记为“采集结束”，不和崩溃信号混在一起。

## 输出

默认输出中文报告：

- 一句话结论；
- 目标、模式和耗时；
- 指标；
- 问题项（findings）：严重程度、置信度、说明、证据和建议；
- 时间线、Top 表、火焰图数据（按工具）；
- 原始证据路径；
- 下一步命令。

`--json` 输出 `schema: rkperf/v1` 的 summary。读取 `headline`、`metrics`、`findings`、`tables` 和 `nextCommands`；不要把中文 headline 再拆成结构化字段。

`--ndjson` 先输出进度事件，最后一行是结果。`--detach` 只返回 jobId，之后用 `jobs`、`report`、`events` 查询。`--raw` 显示板端原始证据路径和附件清单。

任务状态为 `queued`、`running`、`succeeded`、`failed` 或 `cancelled`。判断成败用退出码和任务状态，不要只匹配报告文本。

## 退出码

| 退出码 | 含义 |
| --- | --- |
| `0` | 任务完成；即使问题项（findings）中有异常也返回 0 |
| `2` | 参数错误 |
| `3` | 目标进程或任务不存在 |
| `4` | 权限不足或任务忙 |
| `5` | 超时 |
| `6` | 工具或能力不可用 |
| `7` | 内部错误 |

## 任务管理

```sh
rk5b+_perf jobs
rk5b+_perf report <job-id>
rk5b+_perf events <job-id>
rk5b+_perf fetch --out capture.pcap <job-id> raw/capture.pcap
rk5b+_perf stop <job-id>
rk5b+_perf rm <job-id>
```

板端任务目录默认保留 7 天、最多 50 个任务、总计 2 GiB。一次只运行一个重采集任务，dmesg 可以并发；单任务最长 30 分钟。单次默认时长 10 秒，按问题调整，不要长时间常驻采集。

## 当前限制

已开放：strace、ltrace、perf stat、perf record、tcpdump、dmesg、gdb（附加与跟随启动）。

暂不开放：valgrind、AddressSanitizer、ThreadSanitizer。当前 BSP 的 `ld-linux` 被 strip，valgrind 3.25.1 无法启动；ASAN/TSAN 需要对目标重新插桩编译，不能直接附加已有二进制。`tools` 会返回具体原因，任务不会假装成功。

perf 火焰图依赖 `-g` 符号；tcpdump 依赖部署时安装的私有副本和 `cap_net_raw`。缺少这些条件时，先修工具链或部署，不要用普通用户权限绕过。
