export type Page = 'overview'|'cpu'|'processes'|'storage'|'network'|'files'|'docker'|'thermal'|'proxy'|'perf'
export interface Core {id:number;model:string;usage:number;frequencyMHz:number;minMHz:number;maxMHz:number;policy:string;governor:string;online:boolean}
export interface Snapshot {sampleTime:string;device?:{model:string;gpu:string;distro:string;kernel:string};hostname:string;uptime:number;cpu:{model:string;architecture:string;usage:number;cores:Core[];load:number[];user:number;system:number;iowait:number;idle:number};memory:{total:number;available:number;used:number;cached:number;swapTotal:number;swapUsed:number};storage:any[];network:any[];thermal:{sensors:any[];pwmPercent:number|null;fanState:number|null;fanMax:number|null;rpm:number|null;startThreshold:number|null;policy:string};capabilities:Record<string,any>;history:{time:string;cpu:number;rxBps:number;txBps:number;temperature:number}[]}
export interface Process {pid:number;ppid:number;name:string;user:string;uid:number;cpu:number;memory:number;threads:number;category:string;startTime:number}
export interface RemoteFile {name:string;path:string;type:'directory'|'file'|'symlink';size:number;modified:string;mode:string;uid:number;gid:number;link?:string}
export interface LocalFile {file:File;relative:string}
export interface UploadBatch {id:string;name:string;total:number;done:number;count:number;completed:number;status:string;current:string;currentId:string;error:string;speed:number;started:number}

export type PerfSeverity = 'critical' | 'warning' | 'info' | 'good'
export type PerfToolMode = 'attach' | 'launch' | 'capture' | 'snapshot'
export interface PerfFieldOption { value: string; label: string }
export interface PerfField {
  key: string
  label: string
  help: string
  type: 'number' | 'bool' | 'enum' | 'string'
  default: string | number | boolean
  min?: number
  max?: number
  unit?: string
  advanced?: boolean
  options?: PerfFieldOption[]
}
export interface PerfTool {
  id: string
  name: string
  shortName: string
  category: string
  description: string
  modes: string[]
  available: boolean
  reason: string
  version: string
  command: string
  modeLabels: Record<string, string>
  why: string
  fields: PerfField[]
}
export interface PerfNotSupported { id: string; name: string; reason: string; alternative: string }
export interface PerfCapabilities {
  schema: string
  host?: Record<string, any>
  tools: PerfTool[]
  notSupported: PerfNotSupported[]
  limits?: Record<string, any>
}
export interface PerfMetric { label: string; value: string | number; unit?: string; help?: string; raw?: any }
export interface PerfFinding {
  severity: PerfSeverity
  confidence: 'high' | 'medium' | 'low'
  title: string
  detail: string
  evidence: string[]
  suggestion: string
}
export interface PerfTimelineEvent {
  t: number
  lane: string
  label: string
  kind: 'ok' | 'warning' | 'critical' | 'error' | 'slow'
  dur?: number
  detail?: string
}
export interface PerfArtifact { name: string; label?: string; size: number }
export interface PerfFlameNode { name: string; value: number; children?: PerfFlameNode[] }
export interface PerfSummary {
  schema: string
  jobId: string
  tool: string
  toolName: string
  mode: PerfToolMode
  target: { mode: PerfToolMode; pid?: number; name?: string; command?: string }
  headline: string
  metrics: PerfMetric[]
  findings: PerfFinding[]
  timeline: PerfTimelineEvent[]
  tables: Record<string, any[]>
  nextCommands: string[]
  status?: string
  finishedAt?: string
  durationMs?: number
  artifacts?: PerfArtifact[]
  raw?: Record<string, string>
  notes?: string[]
  flame?: PerfFlameNode | null
  exitCode?: number
}
export interface PerfJob {
  jobId: string
  tool: string
  mode: PerfToolMode
  status: 'queued' | 'running' | 'succeeded' | 'failed' | 'cancelled'
  createdAt: string
  startedAt?: string
  finishedAt?: string
  workerPid?: number
  headline?: string
  target?: { mode: PerfToolMode; pid?: number; command?: string }
  durationMs?: number
  error?: string
}
export interface PerfJobDetail { job: PerfJob; summary: PerfSummary | null }
