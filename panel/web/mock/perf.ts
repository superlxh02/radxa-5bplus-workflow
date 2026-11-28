/**
 * 性能诊断 mock 数据。
 *
 * 只在 `npm run dev` 的 mock 插件里使用，不进入生产构建。
 * 结构与板端 rkperf runner 的 `rkperf/v1` 返回保持一致，前端可以用同一套
 * 渲染路径预览：能力表、向导、任务状态、findings、时间线、火焰图与附件。
 */
import type {
  PerfCapabilities,
  PerfField,
  PerfJob,
  PerfJobDetail,
  PerfSummary,
  PerfTool,
  PerfToolMode,
} from '../src/types'

const HOST = {
  hostname: 'rock-5b-plus',
  kernel: '6.1.75-rockchip',
  arch: 'aarch64',
  python: '3.13.1',
}

const fields = {
  strace: [
    { key: 'syscalls', label: '跟踪范围', help: '只跟踪指定系统调用，减少干扰；留空表示全部。', type: 'enum', default: 'all', options: [
      { value: 'all', label: '全部系统调用' },
      { value: 'io', label: '文件与 IO（open/read/write/fsync）' },
      { value: 'net', label: '网络（socket/connect/send/recv）' },
      { value: 'sched', label: '调度与同步（futex/clone/epoll）' },
    ] },
    { key: 'duration', label: '采集时长', help: '到时间后自动停止；附加模式会安全 detach。', type: 'number', default: 10, min: 1, max: 300, unit: '秒' },
    { key: 'followForks', label: '跟随子进程', help: '跟踪 fork/vfork 产生的子进程与线程。', type: 'bool', default: true },
    { key: 'stringLen', label: '字符串长度', help: '每条参数最多显示多少字符。', type: 'number', default: 128, min: 16, max: 4096, advanced: true },
    { key: 'slowMs', label: '慢调用阈值', help: '超过该耗时的调用进入“慢调用”表。', type: 'number', default: 20, min: 1, max: 5000, unit: 'ms', advanced: true },
  ],
  ltrace: [
    { key: 'library', label: '限定库', help: '只跟踪指定共享库，例如 libc.so.6；留空表示全部。', type: 'string', default: 'libc.so.6' },
    { key: 'duration', label: '采集时长', help: '到时间后自动停止。', type: 'number', default: 10, min: 1, max: 300, unit: '秒' },
    { key: 'followForks', label: '跟随子进程', help: '跟踪 fork 出来的子进程。', type: 'bool', default: true },
    { key: 'slowMs', label: '慢调用阈值', help: '超过该耗时的库函数调用进入慢调用表。', type: 'number', default: 5, min: 1, max: 5000, unit: 'ms', advanced: true },
  ],
  'perf-stat': [
    { key: 'events', label: '统计事件', help: '默认统计 CPU 周期、指令、上下文切换与缺页。', type: 'enum', default: 'default', options: [
      { value: 'default', label: 'CPU 周期 + 指令 + 调度' },
      { value: 'cycles', label: '仅 CPU 周期' },
      { value: 'sched', label: '调度与上下文切换' },
      { value: 'cache', label: '缓存命中与缺失' },
    ] },
    { key: 'duration', label: '采集时长', help: '统计窗口长度。', type: 'number', default: 10, min: 1, max: 600, unit: '秒' },
    { key: 'interval', label: '分段打印间隔', help: '每隔多久输出一段统计，便于看趋势。', type: 'number', default: 1000, min: 100, max: 60000, unit: 'ms', advanced: true },
  ],
  'perf-record': [
    { key: 'event', label: '采样事件', help: '板端建议使用 cycles；cpu-clock 在部分 BSP 内核无样本。', type: 'enum', default: 'cycles', options: [
      { value: 'cycles', label: 'CPU 周期（推荐）' },
      { value: 'instructions', label: '指令数' },
      { value: 'branch-misses', label: '分支预测失败' },
      { value: 'task-clock', label: '任务时钟' },
    ] },
    { key: 'duration', label: '采样时长', help: '太短会样本不足，建议 10–30 秒。', type: 'number', default: 10, min: 1, max: 300, unit: '秒' },
    { key: 'frequency', label: '采样频率', help: '每秒采样次数；板端过高会增加开销。', type: 'number', default: 99, min: 1, max: 999, unit: 'Hz' },
    { key: 'callGraph', label: '记录调用栈', help: '生成火焰图与调用链所需；需要程序带 -g 符号。', type: 'bool', default: true },
    { key: 'topN', label: '热点数量', help: '结果表保留前 N 个热点符号。', type: 'number', default: 20, min: 5, max: 100, advanced: true },
  ],
  tcpdump: [
    { key: 'interface', label: '网卡', help: '选择抓包接口；any 会合并所有接口。', type: 'enum', default: 'any', options: [
      { value: 'any', label: '全部接口（any）' },
      { value: 'end0', label: '有线网卡 end0' },
      { value: 'wlan0', label: '无线网卡 wlan0' },
      { value: 'lo', label: '本地回环 lo' },
    ] },
    { key: 'filter', label: 'BPF 过滤器', help: '例如 tcp port 8080 或 host 192.168.50.10；保存前会校验语法。', type: 'string', default: 'tcp' },
    { key: 'duration', label: '抓包时长', help: '到时间后自动停止并生成 pcap。', type: 'number', default: 15, min: 1, max: 300, unit: '秒' },
    { key: 'packets', label: '最大包数', help: '达到包数后提前停止，避免占满存储。', type: 'number', default: 20000, min: 100, max: 500000, advanced: true },
    { key: 'snaplen', label: '截断长度', help: '每个包最多保存多少字节；0 表示完整包。', type: 'number', default: 0, min: 0, max: 262144, unit: '字节', advanced: true },
  ],
  dmesg: [
    { key: 'lines', label: '读取行数', help: '从环形缓冲区末尾读取最近多少行。', type: 'number', default: 500, min: 20, max: 5000 },
    { key: 'level', label: '日志级别', help: '只保留指定级别及更严重的消息。', type: 'enum', default: 'all', options: [
      { value: 'all', label: '全部级别' },
      { value: 'err', label: '错误及以上' },
      { value: 'warn', label: '警告及以上' },
    ] },
    { key: 'grep', label: '关键词', help: '只保留包含该关键词的行；留空表示不过滤。', type: 'string', default: '' },
  ],
  gdb: [
    { key: 'duration', label: '附加时长', help: '抓取线程栈后自动 detach；不会暂停程序太久。', type: 'number', default: 5, min: 1, max: 60, unit: '秒' },
    { key: 'threads', label: '线程范围', help: '抓取全部线程还是当前线程。', type: 'enum', default: 'all', options: [
      { value: 'all', label: '全部线程' },
      { value: 'current', label: '当前线程' },
    ] },
    { key: 'depth', label: '栈深度', help: '每个线程最多打印多少层栈帧。', type: 'number', default: 20, min: 3, max: 128, advanced: true },
    { key: 'registers', label: '寄存器', help: '同时抓取通用寄存器，用于定位崩溃地址。', type: 'bool', default: true, advanced: true },
  ],
} satisfies Record<string, PerfField[]>

function tool(id: string, name: string, shortName: string, category: string, description: string, why: string, modes: string[], modeLabels: Record<string, string>): PerfTool {
  return {
    id, name, shortName, category, description, why, modes,
    modeLabels,
    fields: fields[id as keyof typeof fields] || [],
    available: true,
    reason: '',
    version: id === 'gdb' ? '18.1' : id === 'perf-stat' || id === 'perf-record' ? '7.2.11-1' : id === 'tcpdump' ? '4.99.7（私有副本）' : id === 'ltrace' ? '0.7.91' : id === 'dmesg' ? 'util-linux 2.40' : '7.2',
    command: id === 'tcpdump' ? '/usr/local/libexec/rk5b-perf/tcpdump' : `/usr/bin/${id.split('-')[0]}`,
  }
}

const TOOLS: PerfTool[] = [
  tool('strace', '系统调用跟踪', 'strace', '系统调用', '记录系统调用、参数、返回值和耗时。用来查错误码、文件/网络访问，以及进程在等什么。', '进程报错、卡住，或怀疑文件/网络访问有问题时用。', ['attach', 'launch'], { attach: '附加到运行中的进程', launch: '启动新程序并跟踪' }),
  tool('ltrace', '库函数跟踪', 'ltrace', '用户态', '记录动态库函数的调用顺序、参数和耗时。用来查库函数是否变慢或调用异常。', '系统调用正常，但怀疑某个库函数慢或调用异常时用。', ['attach', 'launch'], { attach: '附加到运行中的进程', launch: '启动新程序并跟踪' }),
  tool('perf-stat', '性能计数器', 'perf stat', 'CPU', '统计 CPU 时间、周期、指令和上下文切换等事件。用 IPC 等指标判断计算效率。', '判断程序是计算慢还是等待多，以及 IPC 是否异常时用。', ['attach', 'launch'], { attach: '附加到运行中的进程', launch: '启动新程序并统计' }),
  tool('perf-record', '采样与火焰图', 'perf record', 'CPU', '按频率采样调用栈，生成热点函数排行和火焰图。目标程序最好带 -g 编译。', '想确认 CPU 时间花在哪个函数时用。', ['attach', 'launch'], { attach: '附加到运行中的进程', launch: '启动新程序并采样' }),
  tool('tcpdump', '网络抓包', 'tcpdump', '网络', '在指定网卡抓取报文并保存为 pcap，同时汇总会话、协议和异常标志。', '接口通但业务失败，怀疑丢包、重传或 RST 时用。', ['capture'], { capture: '抓取实时网络流量' }),
  tool('dmesg', '内核日志', 'dmesg', '内核', '读取内核环形缓冲区，归类 OOM、I/O 错误、热降频、USB 复位等事件。', '应用没有明显报错，但系统卡顿、掉盘或重启时用。', ['snapshot'], { snapshot: '读取当前内核日志' }),
  tool('gdb', '线程栈快照', 'gdb', '进程', '附加到进程或启动程序，读取线程、调用栈和寄存器，定位崩溃或卡死位置。', '程序崩溃、卡死或死锁，需要看当前调用栈时用。', ['attach', 'launch'], { attach: '附加到运行中的进程', launch: '启动新程序并抓栈' }),
]

const NOT_SUPPORTED = [
  { id: 'valgrind', name: 'Valgrind', reason: '板端 glibc 的 ld-linux 被 strip，valgrind 3.25.1 启动时找不到 strlen 重定向。', alternative: '先用 gdb 定位崩溃或卡死；需要 Valgrind 时改用容器内的完整 glibc。' },
  { id: 'asan', name: 'AddressSanitizer', reason: '需要给目标程序重新编译并链接 libasan，不能对已有二进制直接附加。', alternative: '在开发构建中加 -fsanitize=address -g，直接运行程序查看输出。' },
  { id: 'tsan', name: 'ThreadSanitizer', reason: '需要给目标程序重新编译并链接 libtsan，不能对已有二进制直接附加。', alternative: '在开发构建中加 -fsanitize=thread -g，复现并发路径后查看报告。' },
]

export function capabilities(): PerfCapabilities {
  return {
    schema: 'rkperf/v1',
    host: HOST,
    tools: TOOLS,
    notSupported: NOT_SUPPORTED,
    limits: { maxDurationSec: 1800, maxRawBytes: 67108864, maxPcapBytes: 536870912, maxEvents: 200000, retentionDays: 7, maxJobs: 50, maxBytes: 2147483648 },
  }
}

const now = () => new Date().toISOString()

const jobs: PerfJob[] = [
  {
    jobId: 'demo-perf-0001', tool: 'perf-record', mode: 'attach', status: 'succeeded',
    createdAt: '2026-11-28T10:42:11+08:00', startedAt: '2026-11-28T10:42:12+08:00', finishedAt: '2026-11-28T10:42:22+08:00',
    headline: 'CPU 时间主要花在 memcpy，调用集中在媒体解码线程',
    target: { mode: 'attach', pid: 2481, command: './media-pipeline --workers 4' }, durationMs: 10020,
  },
  {
    jobId: 'demo-strace-0002', tool: 'strace', mode: 'launch', status: 'succeeded',
    createdAt: '2026-11-28T10:31:04+08:00', startedAt: '2026-11-28T10:31:04+08:00', finishedAt: '2026-11-28T10:31:14+08:00',
    headline: '启动阶段主要在读取配置和加载动态库，未发现网络阻塞',
    target: { mode: 'launch', command: './media-pipeline --workers 4' }, durationMs: 10000,
  },
  {
    jobId: 'demo-failed-0003', tool: 'tcpdump', mode: 'capture', status: 'failed',
    createdAt: '2026-11-28T10:18:33+08:00', startedAt: '2026-11-28T10:18:33+08:00', finishedAt: '2026-11-28T10:18:34+08:00',
    headline: '过滤器语法错误，tcpdump 在启动阶段拒绝执行',
    target: { mode: 'capture' }, durationMs: 900,
    error: 'tcpdump: syntax error in filter expression: “tcp port 443tcp”；请改为 tcp port 443 后重试。',
  },
]

const flame = {
  name: '全部样本 11,842', value: 11842,
  children: [
    { name: 'libc memcpy', value: 2820, children: [
      { name: 'copy_user_enhanced_fast_string', value: 1690 },
      { name: '__memcpy_generic', value: 930 },
      { name: 'unaligned copy', value: 200 },
    ] },
    { name: 'media_decode', value: 3110, children: [
      { name: 'h264_frame', value: 1740, children: [{ name: 'yuv_convert', value: 980 }, { name: 'deblock', value: 760 }] },
      { name: 'audio_resample', value: 870 },
      { name: 'packet_queue', value: 500 },
    ] },
    { name: 'libpipeline', value: 2740, children: [
      { name: 'ring_push', value: 1320 },
      { name: 'ring_pop', value: 910 },
      { name: 'stats_update', value: 510 },
    ] },
    { name: 'libc malloc', value: 1210, children: [{ name: 'arena_get', value: 690 }, { name: 'free', value: 520 }] },
    { name: 'kernel', value: 1962, children: [{ name: 'copy_to_user', value: 1210 }, { name: 'schedule', value: 752 }] },
  ],
}

const perfRecordSummary: PerfSummary = {
  schema: 'rkperf/v1', jobId: 'demo-perf-0001', tool: 'perf-record', toolName: '采样与火焰图', mode: 'attach',
  target: { mode: 'attach', pid: 2481, name: 'media-pipeline', command: './media-pipeline --workers 4' },
  headline: 'CPU 时间主要花在 memcpy，调用集中在媒体解码线程',
  metrics: [
    { label: '采样时长', value: 10.0, unit: 's' },
    { label: '样本数', value: 11842 },
    { label: '热点符号', value: 'memcpy' },
    { label: '用户态占比', value: 61.2, unit: '%' },
  ],
  findings: [
    { severity: 'warning', confidence: 'high', title: 'memcpy 占 23.8% 样本，热点集中在大块内存拷贝', detail: '2,820 个样本落在 libc memcpy；其中 1,690 个来自 copy_user_enhanced_fast_string，说明拷贝长度较大或跨页频繁。', evidence: ['libc memcpy 2,820 samples', 'copy_user_enhanced_fast_string 1,690 samples', '媒体解码链路贡献 3,110 samples'], suggestion: '检查 4 KiB 以下的零散拷贝，优先复用缓冲区；把跨页拷贝改为大块顺序拷贝后再复测。' },
    { severity: 'info', confidence: 'medium', title: '没有发现明显的锁竞争或 futex 等待', detail: 'sched 与 futex 相关样本低于 3%，当前瓶颈更像内存带宽与用户态拷贝，而不是线程互斥。', evidence: ['futex 142 samples (1.2%)', 'schedule 752 samples (6.4%)'], suggestion: '先优化拷贝路径；如果吞吐仍不达标，再用 perf stat 查看缓存缺失与内存带宽。' },
    { severity: 'good', confidence: 'high', title: '采样覆盖完整，符号可用', detail: '10 秒内收到 11,842 个样本，调用栈深度完整；目标程序带 -g 编译，热点能落到函数级。', evidence: ['采样频率 99 Hz', '调用栈完整率 98.7%'], suggestion: '可以复制下方命令继续分析，或导出 Trace 后在浏览器中查看。' },
  ],
  timeline: [
    { t: 0.2, lane: 'memcpy', label: '大块拷贝', kind: 'warning', dur: 2.4, detail: '2,820 samples；主要来自媒体缓冲区' },
    { t: 2.9, lane: 'memcpy', label: '大块拷贝', kind: 'warning', dur: 1.9, detail: '1,690 samples 落在 copy_user_enhanced_fast_string' },
    { t: 0.5, lane: 'decode', label: 'H.264 解码', kind: 'ok', dur: 3.6, detail: 'h264_frame / yuv_convert' },
    { t: 4.3, lane: 'decode', label: '音频重采样', kind: 'ok', dur: 1.2 },
    { t: 1.1, lane: 'pipeline', label: '环形队列', kind: 'slow', dur: 2.8, detail: 'ring_push/ring_pop 合计 2,230 samples' },
    { t: 5.6, lane: 'syscall', label: 'copy_to_user', kind: 'slow', dur: 1.4, detail: '内核态拷贝 1,210 samples' },
    { t: 7.2, lane: 'sched', label: '调度', kind: 'ok', dur: 0.8 },
  ],
  tables: {
    topSymbols: [
      { symbol: 'memcpy', share: 23.8, samples: 2820, dso: 'libc.so.6' },
      { symbol: 'h264_frame', share: 14.7, samples: 1740, dso: 'libmedia.so' },
      { symbol: 'copy_user_enhanced_fast_string', share: 14.3, samples: 1690, dso: 'libc.so.6' },
      { symbol: 'ring_push', share: 11.1, samples: 1320, dso: 'libpipeline.so' },
      { symbol: 'copy_to_user', share: 10.2, samples: 1210, dso: '[kernel]' },
      { symbol: 'ring_pop', share: 7.7, samples: 910, dso: 'libpipeline.so' },
    ],
    topThreads: [
      { thread: 'media-decode-0', samples: 3120, share: 26.3 },
      { thread: 'media-decode-1', samples: 2740, share: 23.1 },
      { thread: 'pipeline-io', samples: 1980, share: 16.7 },
      { thread: 'main', samples: 1210, share: 10.2 },
    ],
  },
  nextCommands: [
    'rk5b+_perf perf report demo-perf-0001 --sort symbol',
    'rk5b+_perf perf record --pid 2481 --event cycles --duration 30 --call-graph',
  ],
  status: 'succeeded', finishedAt: '2026-11-28T10:42:22+08:00', durationMs: 10020,
  artifacts: [
    { name: 'perf.data', label: 'perf 采样数据', size: 5242880 },
    { name: 'worker.log', label: '执行日志', size: 18420 },
  ],
  raw: { perfData: 'raw/perf.data', report: 'raw/perf-report.txt' },
  notes: ['目标程序需要用 -g 编译，否则热点只能落到库或地址。', '板端 perf_event_paranoid=2，附加到其他用户进程可能被拒绝。'],
  flame,
}

const straceSummary: PerfSummary = {
  schema: 'rkperf/v1', jobId: 'demo-strace-0002', tool: 'strace', toolName: '系统调用跟踪', mode: 'launch',
  target: { mode: 'launch', command: './media-pipeline --workers 4' },
  headline: '启动阶段主要在读取配置和加载动态库，未发现网络阻塞',
  metrics: [
    { label: '系统调用', value: 24318 },
    { label: '错误调用', value: 511, unit: '次' },
    { label: '错误率', value: 2.1, unit: '%' },
    { label: '慢调用', value: 34, unit: '次' },
  ],
  findings: [
    { severity: 'warning', confidence: 'high', title: 'epoll_pwait 出现 34 次超过 20 ms 的等待', detail: '最长一次 186 ms，集中在启动后第 2–4 秒；更像是工作线程等待首帧，而不是死锁。', evidence: ['epoll_pwait max 186.4 ms', 'futex 最长 41.2 ms', '34 slow calls'], suggestion: '先确认为什么首帧到达慢；若只是启动预热，可以调高慢调用阈值，避免噪声。' },
    { severity: 'info', confidence: 'high', title: '有 511 次 ENOENT，主要是可选配置探测', detail: 'openat 的 ENOENT 集中在 /etc/media-pipeline/*.conf 与字体目录，属于正常的候选路径探测。', evidence: ['ENOENT 478 次', 'EAGAIN 21 次', 'EACCES 12 次'], suggestion: '可选配置较多时可以先检查目录是否存在，减少无效 openat。' },
  ],
  timeline: [
    { t: 0.1, lane: 'openat', label: '读取配置', kind: 'ok', dur: 0.3 },
    { t: 0.6, lane: 'mmap', label: '加载动态库', kind: 'slow', dur: 0.9, detail: 'libmedia.so 约 18 MiB' },
    { t: 2.1, lane: 'epoll_pwait', label: '等待首帧', kind: 'warning', dur: 1.86, detail: 'max 186.4 ms' },
    { t: 3.4, lane: 'ioctl', label: '查询 DRM', kind: 'ok', dur: 0.2 },
    { t: 4.1, lane: 'epoll_pwait', label: '等待首帧', kind: 'warning', dur: 1.2 },
    { t: 6.0, lane: 'futex', label: '线程同步', kind: 'ok', dur: 0.4 },
  ],
  tables: {
    topSyscalls: [
      { name: 'epoll_pwait', calls: 4210, errors: 0, totalMs: 4860.2, maxMs: 186.4, avgMs: 1.15 },
      { name: 'read', calls: 6110, errors: 3, totalMs: 820.4, maxMs: 18.2, avgMs: 0.13 },
      { name: 'openat', calls: 1980, errors: 478, totalMs: 142.8, maxMs: 9.1, avgMs: 0.07 },
      { name: 'futex', calls: 890, errors: 21, totalMs: 210.5, maxMs: 41.2, avgMs: 0.24 },
      { name: 'mmap', calls: 312, errors: 0, totalMs: 96.3, maxMs: 22.4, avgMs: 0.31 },
    ],
  },
  nextCommands: ['rk5b+_perf strace --pid 2481 --duration 10 --slow-ms 50'],
  status: 'succeeded', finishedAt: '2026-11-28T10:31:14+08:00', durationMs: 10000,
  artifacts: [{ name: 'strace.txt', label: '原始调用记录', size: 1843200 }],
  raw: { strace: 'raw/strace.txt' },
  notes: ['错误率高不一定是故障；ENOENT 常见于可选配置探测。'],
}

const summaries: Record<string, PerfSummary> = {
  'demo-perf-0001': perfRecordSummary,
  'demo-strace-0002': straceSummary,
}

let seq = 10
function nextId(): string {
  seq += 1
  return `demo-${Date.now().toString(36)}-${seq}`
}

function summaryFor(job: PerfJob): PerfSummary {
  const tool = TOOLS.find(item => item.id === job.tool)
  return {
    schema: 'rkperf/v1',
    jobId: job.jobId,
    tool: job.tool,
    toolName: tool?.name || job.tool,
    mode: job.mode,
    target: job.target || { mode: job.mode },
    headline: job.headline || '分析完成，结果已按可读性整理',
    metrics: [
      { label: '采集时长', value: (job.durationMs || 10000) / 1000, unit: 's' },
      { label: '任务状态', value: '已完成' },
    ],
    findings: [{
      severity: 'info', confidence: 'high', title: '任务已完成，暂无高置信度异常',
      detail: '本次采集没有命中当前规则库中的高置信度问题；可以展开原始证据做进一步判断。',
      evidence: ['规则库版本 rkperf/v1'], suggestion: '如果需要更细的结论，增加采集时长或缩小过滤范围后重跑。',
    }],
    timeline: [],
    tables: {},
    nextCommands: [`rk5b+_perf jobs report ${job.jobId}`],
    status: 'succeeded',
    finishedAt: job.finishedAt,
    durationMs: job.durationMs,
    artifacts: [{ name: 'worker.log', label: '执行日志', size: 12000 }],
    raw: {},
    notes: [],
    flame: null,
  }
}

function tick(): void {
  const nowMs = Date.now()
  for (const job of jobs) {
    if (job.status !== 'queued') continue
    const created = Date.parse(job.createdAt)
    if (!Number.isFinite(created) || nowMs - created < 1400) continue
    job.status = 'succeeded'
    job.startedAt = job.createdAt
    job.finishedAt = new Date().toISOString()
    job.durationMs = 10000
    job.headline = job.tool === 'perf-record'
      ? '采样完成：热点函数集中在内存拷贝与解码路径'
      : '分析完成，已生成可读摘要'
  }
}

export function listJobs(): { jobs: PerfJob[] } {
  tick()
  return { jobs: jobs.map(job => ({ ...job })) }
}

export function createJob(body: Record<string, any>): PerfJob {
  const found = TOOLS.find(item => item.id === body.tool) || TOOLS[0]
  const mode = (found.modes.includes(body.mode) ? body.mode : found.modes[0]) as PerfToolMode
  const target: PerfJob['target'] = { mode }
  if (mode === 'attach') target.pid = Number(body.pid) || 0
  if (mode === 'launch') target.command = String(body.command || '')
  const job: PerfJob = {
    jobId: nextId(), tool: found.id, mode, status: 'queued', createdAt: now(),
    headline: '正在采集数据…', target,
  }
  jobs.unshift(job)
  return { ...job }
}

export function jobDetail(jobId: string): PerfJobDetail | null {
  tick()
  const job = jobs.find(item => item.jobId === jobId)
  if (!job) return null
  return { job: { ...job }, summary: job.status === 'succeeded' ? (summaries[jobId] || summaryFor(job)) : null }
}

export function stopJob(jobId: string): PerfJob | null {
  const job = jobs.find(item => item.jobId === jobId)
  if (!job) return null
  if (job.status === 'queued' || job.status === 'running') {
    job.status = 'cancelled'
    job.finishedAt = now()
    job.headline = '任务已停止'
  }
  return { ...job }
}

export function removeJob(jobId: string): boolean {
  const at = jobs.findIndex(item => item.jobId === jobId)
  if (at < 0) return false
  jobs.splice(at, 1)
  return true
}

export function artifact(jobId: string, name: string): { name: string; body: string } | null {
  const job = jobs.find(item => item.jobId === jobId)
  if (!job) return null
  if (name.endsWith('.pcap')) return { name, body: 'mock pcap\n' }
  if (name.endsWith('.json')) return { name, body: JSON.stringify(summaries[jobId] || summaryFor(job), null, 2) }
  return { name, body: `# ${name}\njob=${jobId}\ntool=${job.tool}\nmode=${job.mode}\nmock artifact\n` }
}
