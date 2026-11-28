<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { APIError, del, get, post } from './api'
import type {
  PerfCapabilities, PerfField, PerfFinding, PerfJob, PerfJobDetail,
  PerfNotSupported, PerfSummary, PerfTool,
} from './types'
import Icon from './Icon.vue'
import PerfFlame from './PerfFlame.vue'
import PerfTimeline from './PerfTimeline.vue'

const props = defineProps<{ readOnly: boolean }>()
const emit = defineEmits<{ notify: [message: string, error?: boolean] }>()

const tools = ref<PerfTool[]>([])
const notSupported = ref<PerfNotSupported[]>([])
const capabilitiesLoading = ref(true)
const capabilitiesError = ref('')
const selectedToolId = ref('')
const mode = ref('')
const pid = ref('')
const command = ref('')
const options = ref<Record<string, string | number | boolean>>({})
const advancedOpen = ref(false)
const processes = ref<{ pid: number; name: string; user: string; cpu: number }[]>([])
const jobs = ref<PerfJob[]>([])
const jobsLoading = ref(false)
const selectedJobId = ref('')
const detail = ref<PerfJobDetail | null>(null)
const detailLoading = ref(false)
const submitting = ref(false)

let source: EventSource | null = null
let pollTimer: number | undefined
let detailTimer: number | undefined

const selectedTool = computed(() => tools.value.find(tool => tool.id === selectedToolId.value) || null)
const activeJob = computed(() => detail.value?.job || jobs.value.find(job => job.jobId === selectedJobId.value) || null)
const summary = computed<PerfSummary | null>(() => detail.value?.summary || null)
const availableCount = computed(() => tools.value.filter(tool => tool.available).length)
const running = computed(() => activeJob.value?.status === 'queued' || activeJob.value?.status === 'running')
const basicFields = computed(() => (selectedTool.value?.fields || []).filter(field => !field.advanced))
const advancedFields = computed(() => (selectedTool.value?.fields || []).filter(field => field.advanced))
const hasAdvanced = computed(() => advancedFields.value.length > 0)
const visibleFields = computed(() => advancedOpen.value ? [...basicFields.value, ...advancedFields.value] : basicFields.value)
const needsPid = computed(() => mode.value === 'attach')
const needsCommand = computed(() => mode.value === 'launch')
const canUseTarget = computed(() => !!selectedTool.value && selectedTool.value.modes.includes(mode.value))
const targetReady = computed(() => {
  if (!canUseTarget.value) return false
  if (needsPid.value) return /^\d+$/.test(pid.value.trim()) && Number(pid.value) > 0
  if (needsCommand.value) return command.value.trim().length > 0
  return true
})
const canRun = computed(() => !!selectedTool.value?.available && !props.readOnly && !submitting.value && targetReady.value)
const processChoices = computed(() => processes.value.slice(0, 8))
const commandArgs = computed(() => command.value.trim() ? command.value.trim().split(/\s+/) : [])
const resultKinds: Record<string, string> = {
  'perf-record': 'CPU 火焰图与热点函数',
  'perf-stat': '计数器与派生指标',
  strace: '系统调用明细',
  ltrace: '库函数调用',
  tcpdump: '网络会话',
  dmesg: '内核消息分类',
  gdb: '线程栈与寄存器',
}
const resultKind = computed(() => resultKinds[activeJob.value?.tool || ''] || '分析报告')
const tableOrder: Record<string, string[]> = {
  'perf-record': ['topSymbols', 'topThreads', 'threads'],
  'perf-stat': ['perfCounters', 'counters', 'topEvents'],
  strace: ['topSyscalls', 'topErrors'],
  ltrace: ['topFunctions', 'topErrors'],
  tcpdump: ['conversations', 'sessions', 'topErrors'],
  dmesg: ['categories', 'topEvents'],
  gdb: ['threads', 'topThreads'],
}
const visibleTables = computed(() => {
  const tables = summary.value?.tables || {}
  const tool = activeJob.value?.tool || ''
  const ordered = tableOrder[tool] || []
  const keys = [...ordered, ...Object.keys(tables).filter(key => !ordered.includes(key))]
  return keys
    .filter(key => Array.isArray(tables[key]) && tables[key].length > 0)
    .map(key => ({ key, rows: tables[key] }))
})
const showFlame = computed(() => activeJob.value?.tool === 'perf-record' && !!summary.value?.flame)
const showTimeline = computed(() => ['strace', 'ltrace', 'tcpdump', 'dmesg'].includes(activeJob.value?.tool || '') && !!summary.value?.timeline?.length)

const toolIcons: Record<string, string> = {
  strace: 'terminal', ltrace: 'terminal', 'perf-stat': 'gauge',
  'perf-record': 'layers', tcpdump: 'network', dmesg: 'file', gdb: 'shield',
}
const tableLabels: Record<string, string> = {
  topSyscalls: '系统调用排行', topFunctions: '库函数排行', topEvents: '热点事件',
  topSymbols: '热点函数', sessions: '网络会话', topErrors: '高频错误',
  topThreads: '线程栈', categories: '内核消息分类', samples: '采样明细',
  conversations: '网络会话', threads: '线程栈', perfCounters: '性能计数器', counters: '计数器',
}
const columnLabels: Record<string, string> = {
  name: '名称', count: '次数', calls: '调用', errors: '失败返回', errorRate: '错误率',
  totalMs: '总耗时', maxMs: '最大耗时', avgMs: '平均耗时', p95Ms: 'P95 耗时',
  share: '占比', detail: '说明', pid: 'PID', tid: 'TID', thread: '线程',
  bytes: '流量', packets: '包数', src: '来源', dst: '目的', proto: '协议',
  retrans: '重传', rst: 'RST', zeroWindow: '零窗口', frames: '帧数',
  samples: '样本', symbol: '函数', dso: '模块', overhead: '占比', category: '分类', signal: '信号',
  conversation: '会话', resets: '重置', lwp: 'LWP', id: '线程', top: '栈顶函数',
}

function messageOf(error: unknown) {
  return error instanceof APIError ? error.message : error instanceof Error ? error.message : String(error)
}

function notifyError(error: unknown) {
  emit('notify', messageOf(error), true)
}

function defaultsFor(tool: PerfTool) {
  const next: Record<string, string | number | boolean> = {}
  for (const field of tool.fields) next[field.key] = field.default
  return next
}

function chooseTool(tool: PerfTool) {
  selectedToolId.value = tool.id
  mode.value = tool.modes[0] || ''
  options.value = defaultsFor(tool)
  advancedOpen.value = false
}

watch(selectedToolId, id => {
  const tool = tools.value.find(item => item.id === id)
  if (!tool) return
  if (!tool.modes.includes(mode.value)) mode.value = tool.modes[0] || ''
  options.value = defaultsFor(tool)
  advancedOpen.value = false
  if (!jobs.value.length) return
  const matching = jobs.value.find(job => job.tool === id)
  if (matching) {
    if (matching.jobId !== selectedJobId.value) selectJob(matching)
  } else if (activeJob.value && activeJob.value.tool !== id) {
    stopWatching()
    selectedJobId.value = ''
    detail.value = null
  }
})

function fieldValue(field: PerfField) {
  return options.value[field.key] ?? field.default
}

function setBool(field: PerfField, value: boolean) {
  options.value = { ...options.value, [field.key]: value }
}

async function loadCapabilities() {
  capabilitiesLoading.value = true
  capabilitiesError.value = ''
  try {
    const data = await get<PerfCapabilities>('/perf/capabilities')
    tools.value = data.tools || []
    notSupported.value = data.notSupported || []
    if (!tools.value.length) capabilitiesError.value = '执行端没有返回任何性能工具'
    if (!selectedToolId.value) {
      const first = tools.value.find(tool => tool.id === 'perf-record' && tool.available)
        || tools.value.find(tool => tool.available)
        || tools.value[0]
      if (first) chooseTool(first)
    }
  } catch (error) {
    capabilitiesError.value = messageOf(error)
  } finally {
    capabilitiesLoading.value = false
  }
}

async function loadProcesses() {
  try {
    const data = await get<{ items: { pid: number; name: string; user: string; cpu: number }[] }>('/processes?limit=200&sort=cpu&order=desc')
    processes.value = data.items || []
  } catch {
    processes.value = []
  }
}

async function loadJobs() {
  jobsLoading.value = true
  try {
    const data = await get<{ jobs: PerfJob[] }>('/perf/jobs')
    jobs.value = data.jobs || []
    if (!selectedJobId.value && jobs.value.length) {
      const first = jobs.value.find(job => job.status === 'succeeded') || jobs.value[0]
      selectedJobId.value = first.jobId
      if (!selectedToolId.value) {
        const tool = tools.value.find(item => item.id === first.tool && item.available)
        if (tool) chooseTool(tool)
      }
      await loadDetail(first.jobId)
      if (running.value) watchJob(first.jobId)
    }
  } catch (error) {
    notifyError(error)
  } finally {
    jobsLoading.value = false
  }
}

async function submit() {
  if (!canRun.value || !selectedTool.value) return
  submitting.value = true
  try {
    const payload: Record<string, unknown> = {
      tool: selectedTool.value.id,
      mode: mode.value,
      options: { ...options.value },
    }
    if (needsPid.value) payload.pid = Number(pid.value)
    if (needsCommand.value) payload.command = command.value.trim()
    const job = await post<PerfJob>('/perf/jobs', payload)
    emit('notify', `已提交 ${selectedTool.value.name} 分析任务`)
    selectedJobId.value = job.jobId
    await loadJobs()
    await loadDetail(job.jobId)
    watchJob(job.jobId)
  } catch (error) {
    notifyError(error)
  } finally {
    submitting.value = false
  }
}

async function loadDetail(jobId = selectedJobId.value) {
  if (!jobId) return
  detailLoading.value = true
  try {
    detail.value = await get<PerfJobDetail>(`/perf/jobs/${encodeURIComponent(jobId)}`)
    if (!running.value) stopWatching()
  } catch (error) {
    notifyError(error)
  } finally {
    detailLoading.value = false
  }
}

function selectJob(job: PerfJob) {
  selectedJobId.value = job.jobId
  const tool = tools.value.find(item => item.id === job.tool)
  if (tool && tool.id !== selectedToolId.value) selectedToolId.value = tool.id
  stopWatching()
  void loadDetail(job.jobId).then(() => watchJob(job.jobId))
}

function selectJobFromEvent(event: Event) {
  const id = (event.target as HTMLSelectElement).value
  const job = jobs.value.find(item => item.jobId === id)
  if (job) selectJob(job)
}

function scheduleDetail(jobId: string) {
  if (detailTimer !== undefined) return
  detailTimer = window.setTimeout(() => {
    detailTimer = undefined
    void loadDetail(jobId)
  }, 350)
}

function stopWatching() {
  source?.close()
  source = null
  if (pollTimer !== undefined) {
    window.clearInterval(pollTimer)
    pollTimer = undefined
  }
  if (detailTimer !== undefined) {
    window.clearTimeout(detailTimer)
    detailTimer = undefined
  }
}

function startPolling(jobId: string) {
  if (pollTimer !== undefined) return
  pollTimer = window.setInterval(() => {
    void loadDetail(jobId).then(() => {
      if (!running.value) stopWatching()
    })
  }, 1200)
}

function watchJob(jobId: string) {
  stopWatching()
  if (!jobId) return
  const job = jobs.value.find(item => item.jobId === jobId) || detail.value?.job
  if (job && !['queued', 'running'].includes(job.status)) return
  try {
    source = new EventSource(`/api/v1/perf/jobs/${encodeURIComponent(jobId)}/events`)
    source.addEventListener('event', () => scheduleDetail(jobId))
    source.addEventListener('end', () => {
      void loadDetail(jobId)
      stopWatching()
    })
    source.onerror = () => {
      source?.close()
      source = null
      startPolling(jobId)
    }
  } catch {
    startPolling(jobId)
  }
}

async function stopJob() {
  const job = activeJob.value
  if (!job || props.readOnly) return
  try {
    await post(`/perf/jobs/${encodeURIComponent(job.jobId)}/stop`, {})
    emit('notify', '已请求停止分析任务')
    await loadDetail(job.jobId)
  } catch (error) {
    notifyError(error)
  }
}

async function removeJob(job: PerfJob) {
  if (props.readOnly) return
  if (!window.confirm(`删除任务 ${job.jobId} 的结果与原始文件？`)) return
  try {
    await del(`/perf/jobs/${encodeURIComponent(job.jobId)}`)
    if (selectedJobId.value === job.jobId) {
      stopWatching()
      selectedJobId.value = ''
      detail.value = null
    }
    emit('notify', '任务已删除')
    await loadJobs()
  } catch (error) {
    notifyError(error)
  }
}

function artifactURL(name: string) {
  return `/api/v1/perf/jobs/${encodeURIComponent(selectedJobId.value)}/artifacts/${name.split('/').map(encodeURIComponent).join('/')}`
}

function artifactLabel(name: string) {
  const base = name.split('/').pop() || name
  const labels: Record<string, string> = {
    'strace.txt': 'strace 原始记录', 'ltrace.txt': 'ltrace 原始记录',
    'dmesg.txt': '内核日志原文', 'perf.data': 'perf 采样数据', 'capture.pcap': '网络抓包',
    'perf-stat.stderr.txt': 'perf stat 原始输出', 'perf-stat-retry.stderr.txt': 'perf stat 兜底输出',
    'perf-record.stderr.txt': 'perf record 原始输出', 'perf-report.txt': 'perf 热点报告',
    'perf-script.txt': 'perf 调用栈', 'gdb.txt': 'gdb 栈与寄存器',
    'worker.log': '执行日志',
  }
  return labels[base] || base
}

function formatBytes(value: number) {
  if (!Number.isFinite(value) || value < 0) return '—'
  if (value < 1024) return `${value} B`
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`
  if (value < 1024 * 1024 * 1024) return `${(value / 1024 / 1024).toFixed(1)} MB`
  return `${(value / 1024 / 1024 / 1024).toFixed(2)} GB`
}

function formatDuration(ms?: number) {
  if (ms === undefined || ms === null || !Number.isFinite(ms)) return '—'
  if (ms < 1000) return `${Math.round(ms)} ms`
  return `${(ms / 1000).toFixed(ms < 10000 ? 1 : 0)} s`
}

function formatTime(value?: string) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleString('zh-CN', { hour12: false })
}

function timeOnly(value?: string) {
  if (!value) return '—'
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return value
  return date.toLocaleTimeString('zh-CN', { hour12: false })
}

function statusLabel(status?: string) {
  return ({ queued: '排队中', running: '运行中', succeeded: '已完成', failed: '失败', cancelled: '已取消' } as Record<string, string>)[status || ''] || status || '未知'
}

function jobToolName(job: PerfJob) {
  return tools.value.find(tool => tool.id === job.tool)?.shortName || job.tool
}

function jobTarget(job: PerfJob) {
  if (job.target?.pid) return `PID ${job.target.pid}`
  if (job.target?.command) return job.target.command.length > 36 ? job.target.command.slice(0, 34) + '…' : job.target.command
  return job.mode === 'capture' ? '网络抓包' : '内核日志'
}

function severityLabel(severity: string) {
  return ({ critical: '严重', warning: '警告', info: '提示', good: '正常' } as Record<string, string>)[severity] || severity
}

function confidenceLabel(confidence: string) {
  return ({ high: '证据明确', medium: '较可信', low: '推断' } as Record<string, string>)[confidence] || confidence
}

function tableName(key: string) {
  return tableLabels[key] || key
}

function tableHint(key: string) {
  if (key === 'topSyscalls') return '按调用次数排序；失败返回包含 ENOENT 等预期探测。'
  if (key === 'topSymbols') return '按样本占比排序，最多 20 行。'
  if (key === 'threads' || key === 'topThreads') return '按线程汇总，最多 40 行。'
  if (key === 'conversations' || key === 'sessions') return '按流量排序，最多 20 行。'
  if (key === 'categories') return '按异常类型汇总，最多 20 行。'
  return '按样本或耗时排序，最多 20 行。'
}

function tableKeys(rows: any[]) {
  const keys = new Set<string>()
  for (const row of rows.slice(0, 6)) Object.keys(row || {}).forEach(key => keys.add(key))
  return [...keys]
}

function tableCell(value: any, key: string) {
  if (value === undefined || value === null || value === '') return '—'
  if (key === 'bytes') return formatBytes(Number(value))
  if (key === 'share' || key === 'errorRate' || key === 'overhead') return `${Number(value).toFixed(1)}%`
  if (key === 'totalMs' || key === 'maxMs' || key === 'avgMs' || key === 'p95Ms') {
    const ms = Number(value)
    if (ms >= 1000) return `${(ms / 1000).toFixed(2)} s`
    if (key === 'avgMs' && ms > 0 && ms < 1) return `${ms.toFixed(3)} ms`
    return `${ms.toFixed(1)} ms`
  }
  if (typeof value === 'number') return Number.isInteger(value) ? String(value) : value.toFixed(2)
  if (typeof value === 'boolean') return value ? '是' : '否'
  if (Array.isArray(value)) return value.join(' · ')
  return String(value)
}

function tableColumn(key: string) {
  return columnLabels[key] || key
}

function targetText(job?: PerfJob | null) {
  if (!job) return '—'
  if (job.target?.pid) return `PID ${job.target.pid}`
  if (job.target?.command) return job.target.command
  return job.mode === 'capture' ? '网络抓包' : '内核日志快照'
}

function exportTrace() {
  if (!summary.value) return
  const events = summary.value.timeline.map((event, index) => ({
    name: event.label,
    cat: event.lane,
    ph: event.dur && event.dur > 0 ? 'X' : 'i',
    ts: Math.round(event.t * 1_000_000),
    dur: Math.round((event.dur || 0) * 1_000_000),
    pid: 1,
    tid: Math.max(0, index % 16),
    args: { detail: event.detail || '', kind: event.kind },
  }))
  const trace = {
    displayTimeUnit: 'ms',
    traceEvents: [
      { name: 'process_name', ph: 'M', pid: 1, tid: 0, args: { name: `rkperf ${summary.value.toolName}` } },
      ...events,
    ],
  }
  const blob = new Blob([JSON.stringify(trace, null, 2)], { type: 'application/json' })
  const url = URL.createObjectURL(blob)
  const link = document.createElement('a')
  link.href = url
  link.download = `rkperf-${summary.value.jobId}-trace.json`
  link.click()
  URL.revokeObjectURL(url)
  emit('notify', 'Chrome Trace 已导出')
}

async function copyText(text: string) {
  try {
    await navigator.clipboard.writeText(text)
    emit('notify', '命令已复制')
  } catch {
    emit('notify', '浏览器拒绝写入剪贴板', true)
  }
}

onMounted(() => {
  void loadCapabilities()
  void loadProcesses()
  void loadJobs()
})
onBeforeUnmount(stopWatching)
</script>

<template>
  <div class="perf-page" :class="{ 'is-readonly': readOnly }">
    <div v-if="readOnly" class="notice read-only-note">
      <Icon name="shield" :size="14" />
      只读账号可以查看任务和报告，不能启动、停止或删除任务。
    </div>

    <section class="card config-card">
      <div class="section-head">
        <div>
          <h2>分析配置</h2>
          <p>选择工具并指定目标，运行后在下方查看报告。</p>
        </div>
        <div class="section-status">
          <span class="live-dot" :class="{ off: !!capabilitiesError }" />
          <span v-if="capabilitiesError">连接失败</span>
          <span v-else>{{ availableCount }} / {{ tools.length }} 工具可用</span>
          <span class="version mono">rkperf/v1</span>
          <button class="btn sm" :disabled="capabilitiesLoading" @click="loadCapabilities">
            <Icon name="refresh" :size="14" />{{ capabilitiesLoading ? '检测中' : '重新检测' }}
          </button>
        </div>
      </div>

      <div class="config-body">
        <div class="tool-row">
          <label class="field tool-select-field">
            <span>分析工具</span>
            <div class="select-with-icon">
              <Icon :name="toolIcons[selectedToolId] || 'terminal'" :size="16" />
              <select v-model="selectedToolId" class="select tool-select" :disabled="capabilitiesLoading || !tools.length">
                <option v-for="tool in tools" :key="tool.id" :value="tool.id" :disabled="!tool.available">
                  {{ tool.name }}{{ tool.available ? '' : '（不可用）' }}
                </option>
              </select>
            </div>
          </label>
          <div v-if="selectedTool" class="tool-brief">
            <b>{{ selectedTool.name }}</b>
            <span>{{ selectedTool.why }}</span>
          </div>
          <div v-if="selectedTool" class="tool-command">
            <code>{{ selectedTool.command }}</code>
            <span class="tool-state" :class="selectedTool.available ? 'ok' : 'off'">{{ selectedTool.available ? '可用' : '不可用' }}</span>
          </div>
        </div>

        <div v-if="capabilitiesError" class="inline-warn">
          <Icon name="shield" :size="15" />
          <span>{{ capabilitiesError }}</span>
          <button class="btn sm" @click="loadCapabilities">重试</button>
        </div>
        <div v-else-if="selectedTool && !selectedTool.available" class="inline-warn">
          <Icon name="shield" :size="15" />
          <span>{{ selectedTool.reason }}</span>
        </div>

        <div v-if="selectedTool" class="form-body">
          <div class="form-grid">
            <section class="form-block">
              <div class="block-head">
                <h3>目标</h3>
                <p v-if="needsPid">输入 PID，或从下面选择一个正在运行的进程。只附加属于 dev-lxh 的进程。</p>
                <p v-else-if="needsCommand">输入要启动的程序和参数。命令不经过 shell，管道、重定向和 <code>&amp;&amp;</code> 不会执行。</p>
                <p v-else>这个工具直接读取板端状态，不需要指定进程。</p>
              </div>

              <div v-if="needsPid" class="target-block">
                <label class="field pid-field">
                  <span>进程 PID <code>--pid</code></span>
                  <input v-model="pid" class="input mono" inputmode="numeric" list="rkperf-pids" placeholder="例如 2481" :disabled="readOnly" />
                  <small>执行端会校验进程属主和启动时间，避免 PID 被复用。</small>
                </label>
                <datalist id="rkperf-pids">
                  <option v-for="p in processes" :key="p.pid" :value="String(p.pid)">{{ p.name }} · {{ p.user }}</option>
                </datalist>
                <div v-if="processChoices.length" class="process-chips">
                  <span class="chips-label">CPU 活跃</span>
                  <button v-for="p in processChoices" :key="p.pid" type="button" class="process-chip" @click="pid = String(p.pid)">
                    <b>{{ p.name }}</b><span class="mono">{{ p.pid }}</span><i>{{ p.cpu.toFixed(0) }}%</i>
                  </button>
                </div>
              </div>

              <div v-else-if="needsCommand" class="target-block">
                <label class="field">
                  <span>启动命令 <code>-- command args…</code></span>
                  <textarea v-model="command" class="input mono command-input" rows="3" placeholder="./benchmark --threads 4" :disabled="readOnly" />
                  <small>命令按空白拆分后直接执行。需要 shell 特性时，请写一个脚本再启动。</small>
                </label>
                <div v-if="commandArgs.length" class="argv-preview">
                  <span class="chips-label">参数</span>
                  <code v-for="(arg, index) in commandArgs" :key="index">{{ arg }}</code>
                </div>
              </div>

              <div v-else class="passive-target">
                <Icon name="clock" :size="16" />
                <div>
                  <b>{{ mode === 'capture' ? '抓取实时网络流量' : '读取当前内核日志' }}</b>
                  <span>{{ mode === 'capture' ? '在右侧选择网卡、过滤器和时长。' : '直接读取环形缓冲区，不会清空日志。' }}</span>
                </div>
              </div>
            </section>

            <section class="form-block">
              <div class="block-head">
                <h3>参数</h3>
                <p>中文名对应工具原始参数；默认值已按常见场景设好。</p>
              </div>

              <div v-if="selectedTool.modes.length > 1" class="mode-row">
                <span class="mode-label">方式</span>
                <div class="seg mode-seg">
                  <button v-for="item in selectedTool.modes" :key="item" type="button" :class="{ active: mode === item }" @click="mode = item">
                    {{ selectedTool.modeLabels[item] || item }}
                  </button>
                </div>
              </div>

              <div class="field-grid">
                <label v-for="field in visibleFields" :key="field.key" class="field">
                  <span>{{ field.label }} <code>{{ field.key }}</code></span>
                  <select v-if="field.type === 'enum'" v-model="options[field.key]" class="select" :disabled="readOnly">
                    <option v-for="option in field.options" :key="option.value" :value="option.value">{{ option.label }}</option>
                  </select>
                  <button v-else-if="field.type === 'bool'" type="button" class="switch-row" role="switch" :aria-checked="!!fieldValue(field)" :disabled="readOnly" @click="setBool(field, !fieldValue(field))">
                    <span class="switch" :class="{ on: fieldValue(field) }"><i /></span>
                    <span>{{ fieldValue(field) ? '开启' : '关闭' }}</span>
                  </button>
                  <div v-else-if="field.type === 'number'" class="number-wrap">
                    <input v-model.number="options[field.key]" class="input mono" type="number" :min="field.min" :max="field.max" :disabled="readOnly" />
                    <span v-if="field.unit">{{ field.unit }}</span>
                  </div>
                  <input v-else v-model="options[field.key]" class="input mono" type="text" :disabled="readOnly" />
                  <small>{{ field.help }}</small>
                </label>
              </div>
              <button v-if="hasAdvanced" type="button" class="advanced-toggle" @click="advancedOpen = !advancedOpen">
                <Icon name="chevron" :size="13" :class="{ rotated: advancedOpen }" />
                {{ advancedOpen ? '收起高级参数' : `高级参数（${advancedFields.length}）` }}
              </button>
            </section>
          </div>

          <div class="run-bar">
            <div class="run-note">
              <code>{{ selectedTool.command }}</code>
              <span>{{ targetReady ? '参数有效，运行后生成中文报告。' : needsPid ? '填写 PID 后可运行。' : needsCommand ? '填写启动命令后可运行。' : '确认参数后可以运行。' }}</span>
            </div>
            <button class="btn primary run-btn" :disabled="!canRun" @click="submit">
              <Icon name="play" :size="14" />{{ submitting ? '提交中…' : '开始分析' }}
            </button>
          </div>
          <p v-if="readOnly" class="deny-hint">只读账号不能启动任务。</p>
        </div>
        <div v-else class="empty">正在读取工具清单…</div>

        <details v-if="notSupported.length" class="unsupported">
          <summary>另有 {{ notSupported.length }} 个工具未开放</summary>
          <div v-for="item in notSupported" :key="item.id" class="unsupported-item">
            <b>{{ item.name }}</b>
            <span>{{ item.reason }}</span>
            <span v-if="item.alternative" class="alternative">{{ item.alternative }}</span>
          </div>
        </details>
      </div>
    </section>

    <section class="result-section">
      <div class="section-head result-title-row">
        <div>
          <h2>分析结果</h2>
          <p v-if="activeJob">{{ resultKind }} · {{ jobToolName(activeJob) }}</p>
          <p v-else>运行一次分析后，这里会按工具展示对应结果。</p>
        </div>
        <div class="result-controls">
          <select v-if="jobs.length" class="select job-select" :value="selectedJobId" aria-label="选择任务" @change="selectJobFromEvent">
            <option value="" disabled>选择任务</option>
            <option v-for="job in jobs" :key="job.jobId" :value="job.jobId">
              {{ jobToolName(job) }} · {{ statusLabel(job.status) }} · {{ job.jobId }}
            </option>
          </select>
          <button class="icon-button" :disabled="jobsLoading" title="刷新任务" aria-label="刷新任务" @click="loadJobs">
            <Icon name="refresh" :size="15" />
          </button>
        </div>
      </div>

      <div v-if="detailLoading && !detail" class="card empty">正在读取任务结果…</div>

      <div v-else-if="activeJob" class="result-body">
        <div class="result-head">
          <div class="result-id">
            <span class="result-label">任务结果 <span class="mono">{{ activeJob.jobId }}</span></span>
            <h3>{{ summary?.headline || activeJob.headline || statusLabel(activeJob.status) }}</h3>
            <div class="result-meta">
              <span class="tag" :class="activeJob.status">{{ statusLabel(activeJob.status) }}</span>
              <span>{{ jobToolName(activeJob) }}</span>
              <span>{{ targetText(activeJob) }}</span>
              <span>{{ formatDuration(summary?.durationMs ?? activeJob.durationMs) }}</span>
              <span class="mono">{{ formatTime(activeJob.finishedAt || activeJob.createdAt) }}</span>
            </div>
          </div>
          <div class="result-actions">
            <button v-if="running" class="btn danger sm" :disabled="readOnly" @click="stopJob"><Icon name="power" :size="13" />停止</button>
            <button v-if="summary" class="btn sm" @click="exportTrace"><Icon name="download" :size="13" />导出 Trace</button>
            <button v-if="!readOnly" class="btn ghost sm" @click="removeJob(activeJob)"><Icon name="trash" :size="13" />删除</button>
          </div>
        </div>

        <div v-if="activeJob.error" class="result-error">{{ activeJob.error }}</div>
        <div v-if="running && !summary" class="running-state">
          <span class="pulse" />
          <div><b>正在采集</b><span>任务在板端运行，完成后自动刷新。</span></div>
        </div>

        <template v-if="summary">
          <div class="metric-strip">
            <div v-for="metric in summary.metrics" :key="metric.label" class="metric-cell">
              <span class="metric-label">{{ metric.label }}</span>
              <b>{{ metric.value }}<small v-if="metric.unit">{{ metric.unit }}</small></b>
              <span v-if="metric.help" class="metric-help">{{ metric.help }}</span>
            </div>
          </div>

          <div class="result-grid">
            <section class="card conclusion-card">
              <div class="card-head"><div><h3>结论</h3><p>按严重程度排列，没有异常也会说明。</p></div><span class="head-count">{{ summary.findings.length }} 条</span></div>
              <div v-if="!summary.findings.length" class="empty compact">这次没有发现需要处理的问题。</div>
              <div v-else class="finding-list">
                <article v-for="(finding, index) in summary.findings" :key="index" class="finding" :class="finding.severity">
                  <div class="finding-head">
                    <span class="severity">{{ severityLabel(finding.severity) }}</span>
                    <b>{{ finding.title }}</b>
                    <span class="confidence">{{ confidenceLabel(finding.confidence) }}</span>
                  </div>
                  <p>{{ finding.detail }}</p>
                  <details v-if="finding.evidence?.length">
                    <summary>查看证据 <span class="mono">{{ finding.evidence.length }} 条</span></summary>
                    <pre v-for="(line, i) in finding.evidence" :key="i">{{ line }}</pre>
                  </details>
                  <p v-if="finding.suggestion" class="suggestion"><Icon name="arrow-right" :size="12" />{{ finding.suggestion }}</p>
                </article>
              </div>
            </section>

            <section class="card evidence-card">
              <div class="card-head"><div><h3>原始文件</h3><p>用于复核，不直接展示内容。</p></div><span class="head-count">{{ summary.artifacts?.length || 0 }} 个</span></div>
              <div v-if="summary.artifacts?.length" class="artifact-list">
                <a v-for="artifact in summary.artifacts" :key="artifact.name" class="artifact" :href="artifactURL(artifact.name)" download>
                  <Icon name="download" :size="14" />
                  <span><b>{{ artifactLabel(artifact.name) }}</b><i class="mono">{{ artifact.name }}</i></span>
                  <span class="mono">{{ formatBytes(artifact.size) }}</span>
                </a>
              </div>
              <div v-else class="empty compact">这次没有生成原始文件。</div>
              <div v-if="summary.raw" class="raw-links">
                <span class="raw-title">执行端路径</span>
                <code v-for="(path, name) in summary.raw" :key="name">{{ name }}: {{ path }}</code>
              </div>
              <div v-if="summary.notes?.length" class="notes">
                <span v-for="(note, index) in summary.notes" :key="index">{{ note }}</span>
              </div>
            </section>
          </div>

          <section v-if="showFlame" class="card viz-card">
            <div class="card-head"><div><h3>CPU 火焰图</h3><p>宽度代表样本占比，点击帧进入下一层。</p></div><span class="head-count mono">perf record -g</span></div>
            <PerfFlame :root="summary.flame || null" />
          </section>

          <section v-if="showTimeline" class="card viz-card">
            <div class="card-head"><div><h3>时间线</h3><p>慢调用、异常和关键事件。</p></div><span class="head-count">{{ summary.timeline.length }} 事件</span></div>
            <PerfTimeline :events="summary.timeline" />
          </section>

          <section v-if="visibleTables.length" class="tables-grid">
            <section v-for="table in visibleTables" :key="table.key" class="card table-card">
              <div class="card-head"><div><h3>{{ tableName(table.key) }}</h3><p>{{ tableHint(table.key) }}</p></div><span class="head-count">{{ table.rows.length }} 行</span></div>
              <div class="table-wrap">
                <table class="data-table">
                  <thead><tr><th v-for="column in tableKeys(table.rows)" :key="column">{{ tableColumn(column) }}</th></tr></thead>
                  <tbody>
                    <tr v-for="(row, index) in table.rows.slice(0, 40)" :key="index">
                      <td v-for="column in tableKeys(table.rows)" :key="column" :class="{ mono: typeof row[column] === 'number' }">{{ tableCell(row[column], column) }}</td>
                    </tr>
                  </tbody>
                </table>
              </div>
            </section>
          </section>

          <div v-if="activeJob.tool === 'perf-stat' && !visibleTables.length" class="tool-note">
            perf stat 只输出计数和派生指标，不采样调用栈，所以没有火焰图。
          </div>
          <div v-else-if="activeJob.tool === 'gdb' && !visibleTables.length" class="tool-note">
            这次没有解析到线程栈，可以查看下方原始文件。
          </div>

          <section v-if="summary.nextCommands?.length" class="card next-card">
            <div class="card-head"><div><h3>接下来</h3><p>复制到终端继续查。</p></div><span class="head-count mono">rk5b+_perf</span></div>
            <div class="command-list">
              <div v-for="(cmd, index) in summary.nextCommands" :key="index" class="command-row">
                <code>{{ cmd }}</code>
                <button class="btn ghost sm" @click="copyText(cmd)"><Icon name="copy" :size="12" />复制</button>
              </div>
            </div>
          </section>
        </template>
      </div>

      <div v-else class="result-placeholder">
        <Icon name="terminal" :size="18" />
        <div>
          <b>{{ selectedTool ? `还没有 ${selectedTool.name} 的结果` : '还没有结果' }}</b>
          <span>{{ selectedTool ? `在上方配置目标并运行一次，结果会按 ${selectedTool.shortName} 的类型显示。` : '选好工具和参数后开始，报告会显示在这里。' }}</span>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.perf-page { display: flex; flex-direction: column; gap: 16px; font-size: 13px; color: var(--ink); }
.read-only-note { align-items: flex-start; font-size: 12.5px; line-height: 1.55; }

/* 两个模块共用的标题行 */
.section-head { display: flex; align-items: flex-start; justify-content: space-between; gap: 20px; }
.section-head h2 { margin: 0; font-size: 19px; font-weight: 600; letter-spacing: -.01em; }
.section-head p { margin: 4px 0 0; font-size: 12.5px; color: var(--muted); line-height: 1.55; }
.section-status { display: flex; align-items: center; justify-content: flex-end; gap: 10px; flex-wrap: wrap; flex: none; font-size: 12px; color: var(--muted); }
.section-status .btn { height: 30px; padding: 0 10px; font-size: 12px; }
.live-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--ok); box-shadow: 0 0 0 3px #2e7d4f1f; flex: none; }
.live-dot.off { background: var(--danger); box-shadow: 0 0 0 3px #b33a2b1f; }
.version { color: var(--faint); font-size: 11.5px; }

/* 模块一：工具选择 + 配置 */
.config-card { overflow: hidden; }
.config-card > .section-head { padding: 16px 20px 14px; border-bottom: 1px solid var(--line-soft); }
.config-body { padding: 0 20px 16px; }
.tool-row { display: flex; align-items: flex-end; gap: 24px; flex-wrap: wrap; padding: 14px 0 12px; }
.tool-select-field { width: 300px; flex: none; }
.tool-select-field > span { font-size: 12px; color: var(--muted); }
.select-with-icon { position: relative; }
.select-with-icon > svg { position: absolute; left: 11px; top: 50%; transform: translateY(-50%); color: var(--accent); pointer-events: none; z-index: 1; }
.tool-select { height: 36px; padding-left: 36px; font-size: 13px; }
.tool-brief { flex: 1; min-width: 240px; display: flex; flex-direction: column; gap: 2px; padding-bottom: 2px; }
.tool-brief b { font-size: 13.5px; font-weight: 600; }
.tool-brief span { font-size: 12.5px; color: var(--muted); line-height: 1.55; }
.tool-command { display: flex; align-items: center; gap: 9px; padding-bottom: 4px; }
.tool-command code { font-family: var(--mono); font-size: 11.5px; color: var(--faint); }
.tool-state { flex: none; font-size: 11.5px; color: var(--ok); border: 1px solid #c8dfd0; background: var(--ok-soft); padding: 2px 7px; border-radius: 2px; }
.tool-state.off { color: var(--warn); border-color: #ead8bc; background: var(--warn-soft); }

.inline-warn { display: flex; gap: 9px; align-items: flex-start; border: 1px solid #ead8bc; background: #fbf6ed; color: var(--warn); font-size: 12px; line-height: 1.55; padding: 9px 11px; border-radius: 3px; margin: 2px 0 12px; }
.inline-warn svg { flex: none; margin-top: 1px; }
.inline-warn span { flex: 1; min-width: 180px; }

.form-body { border-top: 1px solid var(--line-soft); }
.form-grid { display: grid; grid-template-columns: minmax(0, 1fr) minmax(0, 1.05fr); gap: 0 30px; }
.form-block { min-width: 0; padding: 15px 0 5px; }
.form-block + .form-block { border-left: 1px solid var(--line-soft); padding-left: 30px; }
.block-head { margin-bottom: 11px; }
.block-head h3 { margin: 0 0 3px; font-size: 14px; font-weight: 600; }
.block-head p { margin: 0; max-width: 680px; color: var(--muted); font-size: 12.5px; line-height: 1.55; }
.block-head code { font-family: var(--mono); font-size: 11px; }

.mode-row { display: flex; align-items: center; gap: 12px; margin-bottom: 12px; flex-wrap: wrap; }
.mode-label { color: var(--muted); font-size: 12.5px; flex: none; }
.seg { display: inline-flex; max-width: 100%; flex-wrap: wrap; border: 1px solid var(--line); border-radius: var(--r-ctl); overflow: hidden; background: var(--surface); }
.seg button { padding: 6px 12px; font-size: 12.5px; color: var(--muted); background: transparent; border: 0; border-right: 1px solid var(--line); cursor: pointer; }
.seg button:last-child { border-right: 0; }
.seg button.active { background: var(--accent-soft); color: var(--accent-deep); font-weight: 560; }

.target-block { display: flex; flex-direction: column; gap: 9px; }
.field { display: flex; flex-direction: column; gap: 5px; min-width: 0; }
.field > span { font-size: 12.5px; color: var(--ink-2); display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.field code { font-family: var(--mono); font-size: 10.5px; color: var(--faint); font-weight: 400; }
.field small { font-size: 12px; color: var(--muted); line-height: 1.55; }
.input, .select { width: 100%; }
.input { font-size: 13px; }
.pid-field .input { max-width: 340px; }
.command-input { resize: vertical; min-height: 74px; line-height: 1.6; padding: 8px 10px; background: var(--surface); border: 1px solid var(--line); border-radius: var(--r-ctl); font-size: 12.5px; }
.process-chips { display: flex; flex-wrap: wrap; gap: 5px; align-items: center; }
.chips-label { font-size: 11.5px; color: var(--faint); margin-right: 2px; }
.process-chip { border: 1px solid var(--line); background: #fff; border-radius: 3px; padding: 3px 7px; display: inline-flex; gap: 5px; align-items: center; font-size: 12px; cursor: pointer; color: var(--ink-2); transition: border-color .12s ease-out; }
.process-chip:hover { border-color: var(--accent); color: var(--accent); }
.process-chip b { max-width: 92px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-weight: 560; }
.process-chip span { color: var(--faint); font-size: 10.5px; }
.process-chip i { font-style: normal; color: var(--signal); font-family: var(--mono); font-size: 10.5px; }
.argv-preview { display: flex; flex-wrap: wrap; gap: 5px; align-items: center; }
.argv-preview code { border: 1px solid var(--line-soft); background: #fafbf9; padding: 3px 6px; border-radius: 2px; font-size: 11px; color: var(--ink-2); max-width: 200px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.passive-target { display: flex; gap: 9px; align-items: flex-start; color: var(--muted); font-size: 12.5px; line-height: 1.55; }
.passive-target svg { flex: none; margin-top: 2px; color: var(--accent); }
.passive-target div { display: flex; flex-direction: column; gap: 2px; }
.passive-target b { color: var(--ink-2); font-size: 13px; font-weight: 560; }
.field-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px 16px; }
.number-wrap { position: relative; }
.number-wrap .input { padding-right: 48px; }
.number-wrap > span { position: absolute; right: 9px; top: 50%; transform: translateY(-50%); font-size: 11px; color: var(--faint); font-family: var(--mono); pointer-events: none; }
.switch-row { display: flex; align-items: center; gap: 8px; border: 0; background: transparent; padding: 0; cursor: pointer; font-size: 12.5px; color: var(--ink-2); min-height: 34px; }
.switch { width: 34px; height: 19px; background: #d8ded9; border-radius: 10px; padding: 2px; display: block; transition: background .14s ease-out; }
.switch i { display: block; width: 15px; height: 15px; border-radius: 50%; background: #fff; transition: transform .14s ease-out; box-shadow: 0 1px 2px #0002; }
.switch.on { background: var(--accent); }
.switch.on i { transform: translateX(15px); }
.advanced-toggle { margin-top: 9px; border: 0; background: transparent; color: var(--accent); font-size: 12px; display: inline-flex; align-items: center; gap: 4px; cursor: pointer; padding: 1px 0; }
.advanced-toggle svg { transition: transform .14s ease-out; }
.advanced-toggle svg.rotated { transform: rotate(180deg); }

.run-bar { display: flex; align-items: center; justify-content: space-between; gap: 14px; border-top: 1px solid var(--line); margin: 8px -20px 0; padding: 13px 20px; background: #fafbf8; }
.run-note { display: flex; flex-direction: column; gap: 2px; min-width: 0; font-size: 12px; color: var(--muted); line-height: 1.45; }
.run-note code { color: var(--ink-2); font-family: var(--mono); font-size: 12px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.run-btn { min-width: 128px; justify-content: center; flex: none; }
.deny-hint { font-size: 12px; color: var(--muted); margin: 7px 0 9px; }

.unsupported { margin-top: 12px; border-top: 1px solid var(--line-soft); padding-top: 9px; }
.unsupported summary { cursor: pointer; color: var(--muted); font-size: 12px; list-style: none; }
.unsupported summary::-webkit-details-marker { display: none; }
.unsupported summary::before { content: '＋'; margin-right: 5px; color: var(--faint); font-family: var(--mono); }
.unsupported[open] summary::before { content: '－'; }
.unsupported-item { padding: 7px 2px 0; display: flex; flex-direction: column; gap: 2px; }
.unsupported-item b { font-size: 12.5px; color: var(--ink-2); }
.unsupported-item span { font-size: 12px; line-height: 1.55; color: var(--muted); }
.unsupported-item .alternative { color: var(--faint); }

/* 模块二：按工具切换的结果 */
.result-section { display: flex; flex-direction: column; }
.result-title-row { padding: 2px 0 12px; border-bottom: 1px solid var(--line); align-items: flex-end; }
.result-controls { display: flex; align-items: center; gap: 8px; flex: none; }
.job-select { width: 310px; height: 34px; font-size: 12.5px; }
.result-body { display: flex; flex-direction: column; gap: 12px; padding-top: 14px; }
.result-head { display: flex; justify-content: space-between; align-items: flex-start; gap: 18px; }
.result-id { min-width: 0; }
.result-label { display: flex; align-items: center; gap: 8px; color: var(--muted); font-size: 12px; }
.result-label .mono { color: var(--faint); font-size: 11px; }
.result-id h3 { margin: 5px 0 6px; font-size: 21px; font-weight: 600; letter-spacing: -.015em; max-width: 900px; }
.result-meta { display: flex; flex-wrap: wrap; align-items: center; gap: 5px 14px; font-size: 12px; color: var(--muted); }
.result-actions { display: flex; gap: 6px; flex-wrap: wrap; justify-content: flex-end; flex: none; }
.tag.succeeded { color: var(--ok); border-color: transparent; background: var(--ok-soft); }
.tag.failed { color: var(--danger); border-color: transparent; background: var(--danger-soft); }
.tag.running { color: var(--signal); border-color: transparent; background: var(--warn-soft); }
.result-error { border: 1px solid #e6c8c2; background: #fbf3f1; color: var(--danger); padding: 10px 12px; border-radius: 3px; font-size: 12.5px; line-height: 1.55; }
.running-state { display: flex; gap: 10px; align-items: center; background: #fbf6ee; border: 1px solid #ead8bd; padding: 12px 13px; border-radius: 3px; }
.running-state .pulse { width: 7px; height: 7px; border-radius: 50%; background: var(--signal); flex: none; animation: pulse 1.8s infinite; }
.running-state div { display: flex; flex-direction: column; gap: 2px; }
.running-state b { font-size: 13px; }
.running-state span { font-size: 12px; color: var(--muted); }
@keyframes pulse { 50% { opacity: .35; } }

.metric-strip { display: grid; grid-template-columns: repeat(auto-fit, minmax(156px, 1fr)); border: 1px solid var(--line); background: var(--surface); border-radius: var(--r-card); overflow: hidden; }
.metric-cell { padding: 12px 15px; border-right: 1px solid var(--line-soft); display: flex; flex-direction: column; gap: 4px; min-width: 0; }
.metric-cell:last-child { border-right: 0; }
.metric-label { font-size: 12px; color: var(--muted); }
.metric-cell b { font-family: var(--mono); font-size: 23px; font-weight: 500; letter-spacing: -.03em; overflow-wrap: anywhere; }
.metric-cell b small { font-size: 11.5px; color: var(--muted); margin-left: 3px; font-weight: 400; }
.metric-help { font-size: 11.5px; color: var(--faint); line-height: 1.4; }

.result-grid { display: grid; grid-template-columns: minmax(0, 1.45fr) minmax(300px, .85fr); gap: 12px; align-items: start; }
.conclusion-card .card-head, .evidence-card .card-head, .viz-card .card-head, .table-card .card-head, .next-card .card-head { padding: 12px 15px; min-height: 48px; }
.card-head h3 { margin: 0; font-size: 14px; font-weight: 600; }
.card-head p { margin: 3px 0 0; font-size: 12px; color: var(--muted); line-height: 1.45; }
.head-count { font-size: 11.5px; color: var(--faint); flex: none; }

.finding-list { padding: 0 12px 12px; display: flex; flex-direction: column; gap: 7px; }
.finding { border: 1px solid var(--line-soft); border-left: 2px solid var(--accent); border-radius: 2px; padding: 10px 11px; background: #fbfcfb; }
.finding.critical { border-left-color: var(--danger); }
.finding.warning { border-left-color: var(--warn); }
.finding.info { border-left-color: var(--data-3); }
.finding.good { border-left-color: var(--ok); }
.finding-head { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
.finding-head b { font-size: 13px; font-weight: 600; flex: 1; min-width: 170px; }
.severity { font-size: 11px; border: 1px solid currentColor; border-radius: 2px; padding: 0 5px; color: var(--accent); flex: none; }
.finding.critical .severity { color: var(--danger); }
.finding.warning .severity { color: var(--warn); }
.finding.info .severity { color: var(--data-3); }
.finding.good .severity { color: var(--ok); }
.confidence { font-size: 11px; color: var(--faint); flex: none; }
.finding p { margin: 6px 0 0; font-size: 13px; line-height: 1.65; color: var(--ink-2); }
.finding details { margin-top: 6px; }
.finding summary { font-size: 11.5px; color: var(--muted); cursor: pointer; }
.finding summary span { margin-left: 5px; color: var(--faint); }
.finding pre { margin: 6px 0 0; padding: 7px 8px; background: #f2f4f1; border: 1px solid var(--line-soft); font-family: var(--mono); font-size: 11px; line-height: 1.5; overflow: auto; max-height: 140px; color: var(--ink-2); }
.finding .suggestion { display: flex; gap: 4px; align-items: flex-start; color: var(--accent); font-size: 12px; }
.finding .suggestion svg { flex: none; margin-top: 2px; }

.artifact-list { padding: 0 12px 8px; display: flex; flex-direction: column; gap: 2px; }
.artifact { display: flex; align-items: center; gap: 8px; padding: 7px 5px; border-bottom: 1px solid var(--line-soft); text-decoration: none; color: inherit; }
.artifact:last-child { border-bottom: 0; }
.artifact:hover { background: #f6f8f5; }
.artifact > span { display: flex; flex-direction: column; gap: 1px; flex: 1; min-width: 0; }
.artifact b { font-size: 13px; font-weight: 560; }
.artifact i { font-style: normal; font-size: 11px; color: var(--faint); overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.artifact > .mono { font-size: 11.5px; color: var(--muted); flex: none; }
.raw-links { margin: 4px 14px 11px; padding-top: 8px; border-top: 1px solid var(--line-soft); display: flex; flex-direction: column; gap: 2px; }
.raw-title { font-size: 11.5px; color: var(--faint); margin-bottom: 1px; }
.raw-links code { font-family: var(--mono); font-size: 11px; color: var(--muted); overflow-wrap: anywhere; }
.notes { margin: 0 14px 11px; display: flex; flex-direction: column; gap: 5px; }
.notes span { font-size: 12px; color: var(--warn); background: #fbf6ed; border: 1px solid #ecdfca; padding: 6px 8px; border-radius: 2px; line-height: 1.5; }

.viz-card { overflow: hidden; }
.tables-grid { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 12px; }
.tables-grid > :only-child { grid-column: 1 / -1; }
.table-card { min-width: 0; overflow: hidden; }
.table-wrap { overflow: auto; }
.table-card .data-table { font-size: 13px; }
.table-card .data-table th { font-size: 12px; }
.table-card .data-table td, .table-card .data-table th { padding: 8px 10px; white-space: nowrap; }
.tool-note { border: 1px solid var(--line); background: var(--surface); border-radius: var(--r-card); padding: 14px 16px; font-size: 12.5px; color: var(--muted); line-height: 1.55; }

.next-card .card-head { padding-bottom: 5px; }
.command-list { padding: 0 12px 12px; display: flex; flex-direction: column; gap: 4px; }
.command-row { display: flex; gap: 8px; align-items: center; border: 1px solid var(--line-soft); background: #fafbf9; border-radius: 2px; padding: 6px 7px 6px 9px; }
.command-row code { flex: 1; font-family: var(--mono); font-size: 11.5px; overflow-wrap: anywhere; }

.result-placeholder { display: flex; align-items: flex-start; gap: 10px; padding: 26px 20px; border: 1px solid var(--line); border-radius: var(--r-card); background: var(--surface); color: var(--muted); }
.result-placeholder svg { flex: none; margin-top: 1px; color: var(--faint); }
.result-placeholder div { display: flex; flex-direction: column; gap: 3px; }
.result-placeholder b { color: var(--ink-2); font-size: 13px; font-weight: 560; }
.result-placeholder span { font-size: 12.5px; line-height: 1.55; }
.empty.compact { padding: 18px 14px; font-size: 12.5px; }

.seg button:focus-visible, .advanced-toggle:focus-visible, .process-chip:focus-visible, .job-select:focus-visible, .tool-select:focus-visible { outline: 2px solid var(--accent); outline-offset: 1px; }
.btn:active:not(:disabled) { transform: scale(.99); }
@media (prefers-reduced-motion: reduce) { .switch, .switch i, .advanced-toggle svg, .btn, .process-chip { transition: none; } .running-state .pulse { animation: none; } }

@media (max-width: 1100px) {
  .form-grid { grid-template-columns: 1fr; }
  .form-block + .form-block { border-left: 0; padding-left: 0; border-top: 1px solid var(--line-soft); margin-top: 4px; }
  .result-grid { grid-template-columns: 1fr; }
  .tables-grid { grid-template-columns: 1fr; }
}
@media (max-width: 820px) {
  .section-head { flex-direction: column; gap: 9px; }
  .section-status { justify-content: flex-start; }
  .config-card > .section-head { padding: 14px 16px 12px; }
  .config-body { padding: 0 16px 14px; }
  .tool-row { gap: 12px; }
  .tool-select-field { width: 100%; }
  .tool-brief { min-width: 0; }
  .tool-command { width: 100%; }
  .result-title-row { flex-direction: column; align-items: flex-start; gap: 10px; }
  .result-controls { width: 100%; }
  .job-select { flex: 1; width: auto; min-width: 0; }
  .result-head { flex-direction: column; }
  .result-actions { justify-content: flex-start; }
  .run-bar { flex-direction: column; align-items: stretch; gap: 9px; }
  .run-btn { width: 100%; }
}
@media (max-width: 620px) {
  .field-grid { grid-template-columns: 1fr; }
  .metric-strip { grid-template-columns: repeat(2, minmax(0, 1fr)); }
  .metric-cell:nth-child(2n) { border-right: 0; }
  .metric-cell:nth-child(-n+2) { border-bottom: 1px solid var(--line-soft); }
  .result-id h3 { font-size: 19px; }
  .section-head h2 { font-size: 18px; }
}
</style>
