/**
 * ROCK 5B+ 前端开发预览用的假数据。
 *
 * 目标不是逐字节还原后端，而是让每个界面（总览、CPU、进程、存储、网络、
 * 文件、Docker、温控、代理）都有可信的 ROCK 5B+ 数据可渲染。字段取
 * src/types.ts 与各组件实际读取字段的并集，多数字段是超集，方便前端后续演进。
 */

const GIB = 1024 ** 3
const MIB = 1024 ** 2

function jitter(base: number, spread: number): number {
  return Math.max(0, base + (Math.random() * 2 - 1) * spread)
}
function round(value: number, digits = 1): number {
  const factor = 10 ** digits
  return Math.round(value * factor) / factor
}
function nowIso(): string {
  return new Date().toISOString()
}
function minutesAgoIso(minutes: number): string {
  return new Date(Date.now() - minutes * 60_000).toISOString()
}

/* ------------------------------------------------------------------ */
/* 认证                                                                */
/* ------------------------------------------------------------------ */

export interface MockSession {
  authenticated: boolean
  /** 前端 0.3.0 直接把 user 当字符串展示，接口契约也是字符串。 */
  user?: string
  role?: string
  version: string
  csrf?: string
}

const VERSION = '0.3.0'
const CSRF = 'mock-csrf'

/** 默认视为已登录，方便打开即看面板；PANEL_MOCK_LOGGED_OUT=1 可从登录页开始。 */
function envLoggedOut(): boolean {
  // 运行期读取，避免 Vite 在打包配置/插件时把 process.env 静态替换为空对象。
  const runtime = (globalThis as { process?: { env?: Record<string, string | undefined> } }).process
  return runtime?.env?.PANEL_MOCK_LOGGED_OUT === '1'
}
let loggedOut = false
let sessionTouched = false
let currentUser = { username: 'admin', name: 'admin', role: 'admin' }

export function sessionInfo(): MockSession {
  if (loggedOut || (!sessionTouched && envLoggedOut())) {
    return { authenticated: false, version: VERSION }
  }
  return {
    authenticated: true,
    user: currentUser.username,
    role: currentUser.role,
    version: VERSION,
    csrf: CSRF,
  }
}

export function isLoggedOut(): boolean {
  return loggedOut
}

/**
 * 兼容两种登录请求：
 * - 新版表单 {username,password}：dev/dev → viewer，admin/admin → admin；
 * - 现有界面只提交 {password}：仍按同一组凭据校验，方便直接演示登录页。
 * 其余组合返回 null（由插件回 401）。
 */
export function authenticate(body: Record<string, unknown>): MockSession | null {
  const username = typeof body.username === 'string' ? body.username.trim() : ''
  const password = typeof body.password === 'string' ? body.password : ''
  let user: { username: string; name: string; role: string } | null = null
  if (username === 'dev' && password === 'dev') {
    user = { username: 'dev', name: 'dev-lxh', role: 'viewer' }
  } else if (username === 'admin' && password === 'admin') {
    user = { username: 'admin', name: 'admin', role: 'admin' }
  } else if (!username && password === 'dev') {
    user = { username: 'dev', name: 'dev-lxh', role: 'viewer' }
  } else if (!username && password === 'admin') {
    user = { username: 'admin', name: 'admin', role: 'admin' }
  }
  if (!user) return null
  loggedOut = false
  sessionTouched = true
  currentUser = user
  return { authenticated: true, user: user.username, role: user.role, version: VERSION, csrf: CSRF }
}

export function logoutMock(): void {
  loggedOut = true
  sessionTouched = false
}

/* ------------------------------------------------------------------ */
/* 快照 / 历史                                                         */
/* ------------------------------------------------------------------ */

export interface HistoryPoint {
  time: string
  cpu: number
  rxBps: number
  txBps: number
  temperature: number
}

const history: HistoryPoint[] = []

function makeHistoryPoint(time: string, index: number): HistoryPoint {
  const wave = Math.sin(index / 9)
  return {
    time,
    cpu: round(jitter(18 + wave * 7, 3.5)),
    rxBps: Math.round(jitter(1_750_000 + wave * 620_000, 280_000)),
    txBps: Math.round(jitter(520_000 + wave * 180_000, 120_000)),
    temperature: round(jitter(48.2 + wave * 1.6, 0.8)),
  }
}

for (let index = 0; index < 60; index++) {
  history.push(
    makeHistoryPoint(new Date(Date.now() - (59 - index) * 5_000).toISOString(), index),
  )
}

function core(
  id: number,
  model: string,
  policy: string,
  minMHz: number,
  maxMHz: number,
  frequencyMHz: number,
): Record<string, unknown> {
  return {
    id,
    model,
    usage: round(jitter(16 + (id % 4) * 4, 9)),
    frequencyMHz: Math.round(jitter(frequencyMHz, 90)),
    minMHz,
    maxMHz,
    policy,
    governor: 'schedutil',
    online: true,
  }
}

function snapshotStorage() {
  return [
    {
      id: 'nvme0n1',
      name: 'NVMe SSD',
      kind: 'nvme',
      device: '/dev/nvme0n1',
      model: 'Samsung SSD 980 PRO 500GB',
      manufacturer: 'Samsung',
      serial: 'S5GXNX0T412583',
      firmware: '5B2QGXA7',
      interface: 'PCIe 4.0 x4',
      busMode: 'PCIe 3.0 x4 · 8.0 GT/s',
      capacity: 512_110_190_592,
      total: Math.round(468.6 * GIB),
      used: Math.round(212.4 * GIB),
      mount: '/home/dev-lxh',
      spaceAvailable: true,
      readBps: Math.round(jitter(6_400_000, 2_100_000)),
      writeBps: Math.round(jitter(1_850_000, 720_000)),
      readBytes: 486_233_112_576,
      writtenBytes: 128_774_881_280,
      logicalBlockBytes: 512,
      physicalBlockBytes: 4096,
      removable: false,
      readOnly: false,
      rotational: false,
      partitions: [
        {
          device: '/dev/nvme0n1p1',
          name: 'nvme0n1p1',
          label: 'data',
          filesystem: 'ext4',
          uuid: '9f2a7c31-4e0b-4f8a-9d3e-6b1c5a7e2f10',
          capacity: 512_110_190_592,
          available: Math.round(256.2 * GIB),
          spaceAvailable: true,
          readOnly: false,
          mounts: ['/home/dev-lxh'],
        },
      ],
    },
    {
      id: 'mmcblk0',
      name: 'microSD 系统盘',
      kind: 'sd',
      device: '/dev/mmcblk0',
      model: 'SanDisk Extreme microSDXC 64GB',
      manufacturer: 'SanDisk',
      serial: '0x8f2a4c19',
      firmware: '8.00',
      interface: 'SDIO 3.0',
      busMode: 'UHS-I SDR104 · 104 MB/s',
      capacity: 63_864_160_256,
      total: Math.round(58.2 * GIB),
      used: Math.round(21.7 * GIB),
      mount: '/',
      spaceAvailable: true,
      readBps: Math.round(jitter(420_000, 180_000)),
      writeBps: Math.round(jitter(96_000, 60_000)),
      readBytes: 22_413_328_384,
      writtenBytes: 9_331_425_280,
      logicalBlockBytes: 512,
      physicalBlockBytes: 512,
      removable: true,
      readOnly: false,
      rotational: false,
      partitions: [
        {
          device: '/dev/mmcblk0p1',
          name: 'mmcblk0p1',
          label: 'BOOT',
          filesystem: 'vfat',
          uuid: '1A2B-3C4D',
          capacity: 134_217_728,
          available: 118_000_000,
          spaceAvailable: true,
          readOnly: false,
          mounts: ['/boot'],
        },
        {
          device: '/dev/mmcblk0p2',
          name: 'mmcblk0p2',
          label: 'ROOT',
          filesystem: 'ext4',
          uuid: 'b7f3d1e8-2c48-4b3a-8f71-0d9c6a4e5b22',
          capacity: 63_729_942_528,
          available: Math.round(36.5 * GIB),
          spaceAvailable: true,
          readOnly: false,
          mounts: ['/'],
        },
      ],
    },
  ]
}

export function getSnapshot(): Record<string, unknown> {
  const point = makeHistoryPoint(nowIso(), history.length)
  history.push(point)
  while (history.length > 60) history.shift()

  const cores = [
    ...Array.from({ length: 4 }, (_, index) =>
      core(index, 'Cortex-A55', 'policy0', 408, 1_800, 1_608),
    ),
    ...Array.from({ length: 4 }, (_, index) =>
      core(index + 4, 'Cortex-A76', 'policy4', 408, 2_256, 2_256),
    ),
  ]
  const usage = round(
    cores.reduce((sum, item) => sum + Number(item.usage), 0) / cores.length,
    1,
  )
  const idle = round(Math.max(1, 100 - usage - 2.1 - 0.8), 1)
  const totalMemory = Math.round(7.7 * GIB)
  const availableMemory = Math.round(jitter(5.35, 0.12) * GIB)

  return {
    sampleTime: nowIso(),
    device: {
      model: 'Radxa ROCK 5B+',
      gpu: 'Mali-G610 MP4',
      distro: 'Arch Linux ARM',
      kernel: '6.1.75-rockchip-g4867586ad5ce-dirty',
    },
    hostname: 'rock-5b-plus',
    uptime: 3 * 86_400 + 7 * 3_600 + 21 * 60 + 14,
    cpu: {
      model: 'Rockchip RK3588',
      architecture: 'aarch64',
      usage,
      cores,
      load: [round(jitter(0.42, 0.12), 2), round(jitter(0.51, 0.1), 2), round(jitter(0.48, 0.08), 2)],
      user: round(Math.max(0, usage * 0.62), 1),
      system: round(Math.max(0, usage * 0.24), 1),
      iowait: round(jitter(0.8, 0.4), 1),
      idle,
    },
    memory: {
      total: totalMemory,
      available: availableMemory,
      used: totalMemory - availableMemory,
      cached: Math.round(2.94 * GIB),
      swapTotal: Math.round(2 * GIB),
      swapUsed: Math.round(0.18 * GIB),
    },
    storage: snapshotStorage(),
    network: [
      {
        name: 'eth0',
        address: '192.168.50.100',
        mac: '4a:3f:19:8c:2b:70',
        up: true,
        physical: true,
        speedMbps: 1000,
        mtu: 1500,
        duplex: 'full',
        carrier: true,
        rxBps: Math.round(jitter(1_840_000, 420_000)),
        txBps: Math.round(jitter(610_000, 180_000)),
      },
      {
        name: 'wlan0',
        address: '',
        mac: '88:1b:9e:04:6d:31',
        up: false,
        physical: true,
        speedMbps: 0,
        mtu: 1500,
        duplex: 'unknown',
        carrier: false,
        rxBps: 0,
        txBps: 0,
      },
      {
        name: 'docker0',
        address: '172.17.0.1',
        mac: '02:42:9c:11:4a:8f',
        up: true,
        physical: false,
        speedMbps: 0,
        mtu: 1500,
        duplex: 'unknown',
        carrier: true,
        rxBps: Math.round(jitter(48_000, 24_000)),
        txBps: Math.round(jitter(36_000, 18_000)),
      },
      {
        name: 'tailscale0',
        address: '100.64.12.37',
        mac: '',
        up: true,
        physical: false,
        speedMbps: 0,
        mtu: 1280,
        duplex: 'unknown',
        carrier: true,
        rxBps: Math.round(jitter(12_000, 8_000)),
        txBps: Math.round(jitter(9_000, 6_000)),
      },
    ],
    thermal: {
      sensors: [
        { name: 'soc-thermal', type: 'SoC', temperature: round(jitter(48.6, 1.3)) },
        { name: 'bigcore0-thermal', type: 'A76 大核', temperature: round(jitter(49.4, 1.4)) },
        { name: 'bigcore1-thermal', type: 'A76 大核', temperature: round(jitter(49.1, 1.2)) },
        { name: 'littlecore-thermal', type: 'A55 小核', temperature: round(jitter(46.8, 1.1)) },
        { name: 'center-thermal', type: '中心', temperature: round(jitter(47.5, 1.0)) },
        { name: 'gpu-thermal', type: 'GPU', temperature: round(jitter(47.2, 1.2)) },
        { name: 'npu-thermal', type: 'NPU', temperature: round(jitter(46.3, 0.9)) },
        { name: 'ddr-thermal', type: 'DDR', temperature: round(jitter(45.9, 0.8)) },
      ],
      pwmPercent: Math.round(jitter(34, 5)),
      fanState: 1,
      fanMax: 4,
      rpm: Math.round(jitter(1_180, 60)),
      startThreshold: thermalThreshold,
      policy: 'step_wise',
    },
    capabilities: {
      docker: { available: true },
      files: { sftp: true, root: '/home/dev-lxh', archive: ['zip', 'tar'] },
      thermal: { sensors: true, fan: true, writable: true },
      proxy: { available: true, manualSelect: true },
      network: { interfaces: true },
    },
    history: [...history],
  }
}

export function getStorage(): Record<string, unknown> {
  return { available: true, items: snapshotStorage() }
}

/* ------------------------------------------------------------------ */
/* 进程                                                                */
/* ------------------------------------------------------------------ */

type Category = 'system' | 'kernel' | 'container' | 'managed' | 'user'

interface MockProcess {
  pid: number
  ppid: number
  name: string
  user: string
  uid: number
  cpu: number
  memory: number
  threads: number
  category: Category
  startTime: number
}

const processSeed: Array<[string, string, number, number, number, Category, number]> = [
  // name, user, uid, cpu, memoryMiB, category, threads
  ['systemd', 'root', 0, 0.1, 12, 'system', 1],
  ['kworker/u16:3', 'root', 0, 0.2, 0, 'kernel', 1],
  ['ksoftirqd/4', 'root', 0, 0.1, 0, 'kernel', 1],
  ['mihomo', 'dev-lxh', 1000, 2.8, 148, 'managed', 14],
  ['dockerd', 'root', 0, 1.5, 182, 'system', 21],
  ['containerd', 'root', 0, 0.7, 96, 'system', 12],
  ['rock-panel', 'dev-lxh', 1000, 1.9, 64, 'managed', 9],
  ['jellyfin', 'dev-lxh', 1000, 4.6, 386, 'container', 26],
  ['immich-server', 'dev-lxh', 1000, 6.2, 512, 'container', 31],
  ['postgres', 'systemd-coredump', 999, 2.4, 274, 'container', 18],
  ['samba', 'root', 0, 0.6, 48, 'system', 6],
  ['sshd', 'root', 0, 0.2, 9, 'system', 1],
  ['node', 'dev-lxh', 1000, 3.1, 158, 'user', 11],
  ['code-server', 'dev-lxh', 1000, 5.4, 642, 'user', 23],
  ['python3', 'dev-lxh', 1000, 1.2, 88, 'user', 4],
  ['rsyslogd', 'root', 0, 0.2, 14, 'system', 3],
  ['NetworkManager', 'root', 0, 0.4, 28, 'system', 3],
  ['cron', 'root', 0, 0.1, 4, 'system', 1],
  ['watchtower', 'root', 0, 0.3, 22, 'container', 5],
  ['nginx', 'www-data', 33, 0.5, 18, 'container', 2],
  ['bash', 'dev-lxh', 1000, 0.1, 6, 'user', 1],
  ['htop', 'dev-lxh', 1000, 0.9, 11, 'user', 2],
  ['vnstatd', 'root', 0, 0.1, 5, 'system', 1],
  ['haveged', 'root', 0, 0.1, 3, 'system', 1],
]

const processes: MockProcess[] = processSeed.map(
  ([name, user, uid, cpu, memoryMiB, category, threads], index) => ({
    pid: index === 0 ? 1 : 420 + index * 37,
    ppid: index === 0 ? 0 : index < 4 ? 2 : 420,
    name,
    user,
    uid,
    cpu: round(jitter(cpu, Math.max(0.15, cpu * 0.25)), 1),
    memory: Math.round(memoryMiB * MIB),
    threads,
    category,
    startTime: Math.floor(Date.now() / 1000) - 86_400 * 3 - index * 137,
  }),
)

export function getProcesses(params: URLSearchParams): Record<string, unknown> {
  const query = (params.get('q') || '').trim().toLowerCase()
  const showAll = params.get('all') === '1'
  const sort = params.get('sort') || 'cpu'
  const order = params.get('order') === 'asc' ? 1 : -1
  const offset = Math.max(0, Number(params.get('offset') || 0) || 0)
  const limit = Math.max(1, Math.min(500, Number(params.get('limit') || 100) || 100))

  let filtered = processes.map((item) => ({
    ...item,
    cpu: round(jitter(item.cpu, Math.max(0.1, item.cpu * 0.3)), 1),
  }))
  if (!showAll) filtered = filtered.filter((item) => !['kernel', 'system'].includes(item.category))
  if (query) {
    filtered = filtered.filter(
      (item) =>
        item.name.toLowerCase().includes(query) ||
        String(item.pid).includes(query) ||
        item.user.toLowerCase().includes(query),
    )
  }
  const key = ['name', 'cpu', 'memory', 'pid', 'threads'].includes(sort) ? sort : 'cpu'
  filtered.sort((left, right) => {
    const a = left[key as keyof MockProcess]
    const b = right[key as keyof MockProcess]
    if (typeof a === 'string' && typeof b === 'string') return a.localeCompare(b) * order
    return (Number(a) - Number(b)) * order
  })
  const total = filtered.length
  return {
    items: filtered.slice(offset, offset + limit),
    total,
    filtered: total,
    offset,
    limit,
    sampledAt: nowIso(),
  }
}

export function getThreads(pid: number, params: URLSearchParams): Record<string, unknown> {
  const process = processes.find((item) => item.pid === pid)
  const offset = Math.max(0, Number(params.get('offset') || 0) || 0)
  const limit = Math.max(1, Math.min(512, Number(params.get('limit') || 256) || 256))
  if (!process) return { items: [], total: 0, offset, limit }
  const names = [process.name, 'worker', 'io', 'timer', 'js', 'gc', 'net', 'render']
  const items = Array.from({ length: process.threads }, (_, index) => ({
    tid: process.pid + index,
    name: `${names[index % names.length]}${index === 0 ? '' : '/' + index}`,
    cpu: round(jitter(index === 0 ? process.cpu * 0.6 : 0.2, 0.35), 1),
    state: index % 7 === 6 ? 'S' : 'R',
    priority: 20,
  }))
  return { items: items.slice(offset, offset + limit), total: items.length, offset, limit }
}

/* ------------------------------------------------------------------ */
/* 文件系统                                                            */
/* ------------------------------------------------------------------ */

export interface RemoteFileEntry {
  name: string
  path: string
  type: 'directory' | 'file' | 'symlink'
  size: number
  modified: string
  mode: string
  uid: number
  gid: number
  link?: string
  [key: string]: unknown
}

function file(
  dir: string,
  name: string,
  size: number,
  mode: string,
  modified = minutesAgoIso(Math.round(Math.random() * 5_000)),
): RemoteFileEntry {
  return {
    name,
    path: (dir === '/' ? '' : dir) + '/' + name,
    type: /^d/.test(mode) ? 'directory' : /^l/.test(mode) ? 'symlink' : 'file',
    size,
    modified,
    mode,
    uid: 1000,
    gid: 1000,
  }
}

function directory(dir: string, name: string, modified = minutesAgoIso(140)): RemoteFileEntry {
  return { ...file(dir, name, 4096, 'drwxr-xr-x', modified), type: 'directory' }
}

function symlink(dir: string, name: string, target: string): RemoteFileEntry {
  return { ...file(dir, name, 0, 'lrwxrwxrwx'), type: 'symlink', link: target }
}

const dirs = new Map<string, RemoteFileEntry[]>()

function addDir(path: string, entries: RemoteFileEntry[]): void {
  dirs.set(path, entries)
}

addDir('/', [
  directory('/', 'home'),
  directory('/', 'mnt'),
  directory('/', 'srv'),
  directory('/', 'opt'),
  directory('/', 'boot'),
  directory('/', 'etc'),
  directory('/', 'var'),
  directory('/', 'usr'),
  directory('/', 'tmp'),
  directory('/', 'root'),
])
addDir('/home', [directory('/home', 'dev-lxh')])
addDir('/home/dev-lxh', [
  directory('/home/dev-lxh', 'projects', minutesAgoIso(95)),
  directory('/home/dev-lxh', 'downloads', minutesAgoIso(320)),
  directory('/home/dev-lxh', 'docker', minutesAgoIso(760)),
  directory('/home/dev-lxh', 'backups', minutesAgoIso(1_460)),
  directory('/home/dev-lxh', '文档', minutesAgoIso(34)),
  directory('/home/dev-lxh', '图片', minutesAgoIso(2_100)),
  directory('/home/dev-lxh', '视频', minutesAgoIso(4_320)),
  directory('/home/dev-lxh', '脚本', minutesAgoIso(180)),
  file('/home/dev-lxh', 'readme.txt', 2_846, '-rw-r--r--', minutesAgoIso(610)),
  file('/home/dev-lxh', 'notes.md', 18_432, '-rw-r--r--', minutesAgoIso(48)),
  file('/home/dev-lxh', 'docker-compose.yml', 5_972, '-rw-r--r--', minutesAgoIso(230)),
  file('/home/dev-lxh', 'mihomo-config.yaml', 24_818, '-rw-r--r--', minutesAgoIso(410)),
  file('/home/dev-lxh', '部署清单.md', 7_208, '-rw-r--r--', minutesAgoIso(72)),
  file('/home/dev-lxh', '温度测试记录.csv', 45_322, '-rw-r--r--', minutesAgoIso(1_320)),
  file('/home/dev-lxh', 'rock-5b-plus-系统报告.pdf', 1_284_512, '-rw-r--r--', minutesAgoIso(2_640)),
  file('/home/dev-lxh', 'backup-2026-11-25.tar.zst', 6_742_116_352, '-rw-r--r--', minutesAgoIso(2_880)),
  file('/home/dev-lxh', '.bashrc', 2_379, '-rw-r--r--', minutesAgoIso(8_640)),
  file('/home/dev-lxh', '.zshrc', 1_684, '-rw-r--r--', minutesAgoIso(8_640)),
  directory('/home/dev-lxh', '.ssh', minutesAgoIso(9_000)),
  directory('/home/dev-lxh', '.config', minutesAgoIso(5_000)),
  symlink('/home/dev-lxh', 'current-release', 'projects/rock-panel/releases/v0.3.0'),
])
addDir('/home/dev-lxh/projects', [
  directory('/home/dev-lxh/projects', 'rock-panel', minutesAgoIso(6)),
  directory('/home/dev-lxh/projects', 'operation-cli', minutesAgoIso(88)),
  directory('/home/dev-lxh/projects', 'kernel-notes', minutesAgoIso(1_900)),
  file('/home/dev-lxh/projects', 'README.md', 3_120, '-rw-r--r--', minutesAgoIso(150)),
])
addDir('/home/dev-lxh/projects/rock-panel', [
  directory('/home/dev-lxh/projects/rock-panel', 'panel', minutesAgoIso(6)),
  directory('/home/dev-lxh/projects/rock-panel', 'releases', minutesAgoIso(44)),
  file('/home/dev-lxh/projects/rock-panel', 'go.mod', 428, '-rw-r--r--', minutesAgoIso(300)),
  file('/home/dev-lxh/projects/rock-panel', 'README.md', 8_902, '-rw-r--r--', minutesAgoIso(60)),
  file('/home/dev-lxh/projects/rock-panel', 'Makefile', 2_048, '-rw-r--r--', minutesAgoIso(340)),
])
addDir('/home/dev-lxh/downloads', [
  file('/home/dev-lxh/downloads', 'immich-backup-2026-11-24.tar.gz', 2_146_238_464, '-rw-r--r--'),
  file('/home/dev-lxh/downloads', 'archlinux-arm-rootfs.tar.xz', 486_539_264, '-rw-r--r--'),
  file('/home/dev-lxh/downloads', 'mihomo-linux-arm64-v1.19.2.gz', 18_874_368, '-rw-r--r--'),
  file('/home/dev-lxh/downloads', '面板截图.png', 742_912, '-rw-r--r--', minutesAgoIso(520)),
  file('/home/dev-lxh/downloads', 'RK3588 数据手册.pdf', 24_117_248, '-rw-r--r--', minutesAgoIso(3_200)),
])
addDir('/home/dev-lxh/docker', [
  directory('/home/dev-lxh/docker', 'jellyfin', minutesAgoIso(9_000)),
  directory('/home/dev-lxh/docker', 'immich', minutesAgoIso(9_000)),
  directory('/home/dev-lxh/docker', 'mihomo', minutesAgoIso(400)),
  file('/home/dev-lxh/docker', 'compose.yml', 4_310, '-rw-r--r--'),
])
addDir('/home/dev-lxh/backups', [
  file('/home/dev-lxh/backups', 'rock-panel-0.2.0.tar.zst', 42_949_672, '-rw-r--r--', minutesAgoIso(1_460)),
  file('/home/dev-lxh/backups', 'immich-db-2026-11-20.sql.gz', 862_912, '-rw-r--r--', minutesAgoIso(4_400)),
])
addDir('/home/dev-lxh/文档', [
  file('/home/dev-lxh/文档', '开发板接线说明.md', 6_144, '-rw-r--r--', minutesAgoIso(310)),
  file('/home/dev-lxh/文档', '温控调优记录.md', 9_847, '-rw-r--r--', minutesAgoIso(96)),
  file('/home/dev-lxh/文档', 'NVMe 性能测试结果.txt', 3_411, '-rw-r--r--', minutesAgoIso(1_120)),
])
addDir('/home/dev-lxh/图片', [
  file('/home/dev-lxh/图片', '机箱散热布局.jpg', 2_884_112, '-rw-r--r--', minutesAgoIso(2_100)),
  file('/home/dev-lxh/图片', 'eMMC 与 SD 对比.png', 1_247_390, '-rw-r--r--', minutesAgoIso(2_600)),
])
addDir('/home/dev-lxh/视频', [
  file('/home/dev-lxh/视频', '开机自检演示.mp4', 38_472_192, '-rw-r--r--', minutesAgoIso(4_320)),
])
addDir('/home/dev-lxh/脚本', [
  file('/home/dev-lxh/脚本', 'backup.sh', 2_204, '-rwxr-xr-x', minutesAgoIso(180)),
  file('/home/dev-lxh/脚本', '温度采样.py', 4_318, '-rw-r--r--', minutesAgoIso(240)),
  file('/home/dev-lxh/脚本', 'docker-prune.sh', 812, '-rwxr-xr-x', minutesAgoIso(700)),
])
addDir('/home/dev-lxh/.ssh', [
  file('/home/dev-lxh/.ssh', 'authorized_keys', 742, '-rw-------', minutesAgoIso(9_000)),
  file('/home/dev-lxh/.ssh', 'known_hosts', 1_422, '-rw-r--r--', minutesAgoIso(30)),
])
addDir('/home/dev-lxh/.config', [directory('/home/dev-lxh/.config', 'mihomo', minutesAgoIso(410))])
addDir('/home/dev-lxh/.config/mihomo', [
  file('/home/dev-lxh/.config/mihomo', 'config.yaml', 24_818, '-rw-r--r--', minutesAgoIso(410)),
  file('/home/dev-lxh/.config/mihomo', 'cache.db', 1_748_992, '-rw-r--r--', minutesAgoIso(12)),
])
addDir('/mnt', [directory('/mnt', 'nvme', minutesAgoIso(1_440))])
addDir('/mnt/nvme', [
  directory('/mnt/nvme', 'media', minutesAgoIso(1_440)),
  directory('/mnt/nvme', 'models', minutesAgoIso(3_200)),
  file('/mnt/nvme', 'nas-index.db', 18_874_368, '-rw-r--r--', minutesAgoIso(200)),
])

function parentOf(path: string): string {
  if (path === '/' || !path) return '/'
  const parts = path.split('/').filter(Boolean)
  parts.pop()
  return parts.length ? '/' + parts.join('/') : '/'
}

function baseName(path: string): string {
  return path.split('/').filter(Boolean).pop() || '/'
}

function cloneEntry(entry: RemoteFileEntry): RemoteFileEntry {
  return { ...entry }
}

export function listFiles(path: string, params: URLSearchParams): Record<string, unknown> {
  const target = path && path !== '' ? ('/' + path.split('/').filter(Boolean).join('/')) : '/'
  const showHidden = params.get('hidden') === '1'
  const sort = params.get('sort') || 'name'
  const order = params.get('order') === 'desc' ? -1 : 1
  const offset = Math.max(0, Number(params.get('offset') || 0) || 0)
  const limit = Math.max(1, Math.min(1000, Number(params.get('limit') || 200) || 200))
  const entries = (dirs.get(target) || []).map(cloneEntry)
  let items = entries
  if (!showHidden) items = items.filter((entry) => !entry.name.startsWith('.'))
  items.sort((left, right) => {
    if (left.type === 'directory' && right.type !== 'directory') return -1
    if (right.type === 'directory' && left.type !== 'directory') return 1
    let result = 0
    if (sort === 'size') result = left.size - right.size
    else if (sort === 'modified') result = Date.parse(left.modified) - Date.parse(right.modified)
    else result = left.name.localeCompare(right.name, 'zh-CN')
    return result * order
  })
  return {
    path: target,
    parent: parentOf(target),
    items: items.slice(offset, offset + limit),
    total: items.length,
    limited: false,
    offset,
    limit,
  }
}

export function statFile(path: string): RemoteFileEntry | null {
  const target = '/' + path.split('/').filter(Boolean).join('/')
  for (const entries of dirs.values()) {
    const found = entries.find((entry) => entry.path === target)
    if (found) return cloneEntry(found)
  }
  return null
}

/** 上传提交后把文件写进 mock 目录，刷新列表即可看到。 */
export function upsertFile(path: string, size: number, modified: string): RemoteFileEntry {
  const target = '/' + path.split('/').filter(Boolean).join('/')
  const parent = parentOf(target)
  if (!dirs.has(parent)) addDir(parent, [])
  const siblings = dirs.get(parent)!
  const index = siblings.findIndex((entry) => entry.path === target)
  const entry: RemoteFileEntry = {
    name: baseName(target),
    path: target,
    type: 'file',
    size,
    modified: modified || nowIso(),
    mode: '-rw-r--r--',
    uid: 1000,
    gid: 1000,
  }
  if (index >= 0) siblings[index] = entry
  else siblings.push(entry)
  return entry
}

function removeEntry(path: string, recursive: boolean): boolean {
  const parent = parentOf(path)
  const entries = dirs.get(parent)
  if (entries) {
    const index = entries.findIndex((entry) => entry.path === path)
    if (index >= 0) {
      const [removed] = entries.splice(index, 1)
      if (recursive && removed.type === 'directory') {
        for (const key of [...dirs.keys()]) {
          if (key === path || key.startsWith(path + '/')) dirs.delete(key)
        }
      }
      return true
    }
  }
  // 允许直接删除目录本身（即使它不在父目录列表中）
  if (dirs.has(path)) {
    for (const key of [...dirs.keys()]) {
      if (key === path || key.startsWith(path + '/')) dirs.delete(key)
    }
    return true
  }
  return false
}

export function mkdir(path: string): void {
  const target = '/' + path.split('/').filter(Boolean).join('/')
  const parent = parentOf(target)
  if (!dirs.has(parent)) addDir(parent, [])
  const siblings = dirs.get(parent)!
  if (!siblings.some((entry) => entry.path === target)) {
    siblings.push(directory(parent, baseName(target), nowIso()))
  }
  if (!dirs.has(target)) addDir(target, [])
}

export function renamePath(path: string, target: string): void {
  const source = statFile(path)
  if (!source) return
  const oldParent = parentOf(path)
  const newParent = parentOf(target)
  const siblings = dirs.get(oldParent)
  if (siblings) {
    const index = siblings.findIndex((entry) => entry.path === path)
    if (index >= 0) siblings.splice(index, 1)
  }
  if (!dirs.has(newParent)) addDir(newParent, [])
  dirs.get(newParent)!.push({
    ...source,
    name: baseName(target),
    path: '/' + target.split('/').filter(Boolean).join('/'),
    modified: nowIso(),
  })
  if (source.type === 'directory' && dirs.has(path)) {
    const children = dirs.get(path)!
    dirs.delete(path)
    addDir(target, children.map((entry) => ({
      ...entry,
      path: target + entry.path.slice(path.length),
    })))
  }
}

export function copyPath(path: string, target: string): void {
  const source = statFile(path)
  if (!source) return
  const newParent = parentOf(target)
  if (!dirs.has(newParent)) addDir(newParent, [])
  dirs.get(newParent)!.push({
    ...source,
    name: baseName(target),
    path: '/' + target.split('/').filter(Boolean).join('/'),
    modified: nowIso(),
  })
}

export function removePaths(paths: string[], recursive: boolean): number {
  let removed = 0
  for (const path of paths) if (removeEntry(path, recursive)) removed++
  return removed
}

function octalToMode(octal: string): string {
  const digits = String(octal).replace(/[^0-7]/g, '').slice(-3).padStart(3, '0')
  let body = ''
  for (let index = 0; index < 3; index++) {
    const value = Number(digits[index] || '0')
    for (let bit = 0; bit < 3; bit++) {
      body += (value >> (2 - bit)) & 1 ? 'rwx'[bit] : '-'
    }
  }
  return body
}

export function chmodPath(path: string, mode: string): void {
  const entry = statFile(path)
  if (!entry) return
  const target = entry.path
  const body = octalToMode(mode)
  for (const entries of dirs.values()) {
    const found = entries.find((item) => item.path === target)
    if (found) {
      const current = found.mode
      found.mode = (current.startsWith('d') ? 'd' : current.startsWith('l') ? 'l' : '-') + body
    }
  }
}

export function fileTasks(): Record<string, unknown> {
  return {
    items: [
      {
        id: 'task-download-1042',
        direction: 'download',
        name: 'rock-5b-plus-系统报告.pdf',
        source: '/home/dev-lxh/rock-5b-plus-系统报告.pdf',
        target: '浏览器下载目录',
        status: 'completed',
        transferred: 1_284_512,
        total: 1_284_512,
        speed: 0,
        error: '',
        started: Date.now() - 420_000,
        finished: Date.now() - 419_500,
      },
      {
        id: 'task-archive-1043',
        direction: 'download',
        name: '文档.zip',
        source: '/home/dev-lxh/文档',
        target: '浏览器下载目录',
        status: 'running',
        transferred: 2_306_048,
        total: 9_847_000,
        speed: 786_432,
        error: '',
        started: Date.now() - 12_000,
      },
    ],
  }
}

/* ------------------------------------------------------------------ */
/* 温控                                                                */
/* ------------------------------------------------------------------ */

let thermalThreshold = 45

export function thermalControl(): Record<string, unknown> {
  return {
    available: true,
    canThreshold: true,
    canRestore: true,
    canBoost: true,
    minThreshold: 40,
    maxThreshold: 60,
    startThreshold: thermalThreshold,
    defaultThreshold: 45,
    message: '',
    error: '',
    pwmPercent: 34,
    fanState: 1,
    fanMax: 4,
    rpm: 1_180,
    policy: 'step_wise',
  }
}

export function thermalAction(action: string, value: unknown): Record<string, unknown> {
  if (action === 'threshold' && typeof value === 'number') {
    thermalThreshold = Math.max(40, Math.min(60, Math.round(value)))
    return { ok: true, startThreshold: thermalThreshold, message: `风扇启动阈值已设为 ${thermalThreshold} °C` }
  }
  if (action === 'restore') {
    thermalThreshold = 45
    return { ok: true, startThreshold: thermalThreshold, message: '已恢复已验证默认阈值 45 °C' }
  }
  if (action === 'boost') {
    return { ok: true, startThreshold: 40, message: '临时增强散热已启用，60 秒后自动恢复' }
  }
  return { ok: true, message: 'mock 温控操作已接受' }
}

/* ------------------------------------------------------------------ */
/* Docker                                                              */
/* ------------------------------------------------------------------ */

interface MockContainer {
  id: string
  name: string
  image: string
  state: 'running' | 'exited' | 'created' | 'paused'
  status: string
  cpu: number
  memory: number
  ports: Array<{ IP?: string; PrivatePort: number; PublicPort?: number; Type: string }>
  created: number
  labels: Record<string, string>
}

const containers: MockContainer[] = [
  {
    id: 'a1c4f0d92b7e',
    name: 'rock-panel',
    image: 'ghcr.io/superlxh02/rock-panel:0.3.0',
    state: 'running',
    status: 'Up 3 days (healthy)',
    cpu: 1.9,
    memory: 67_108_864,
    ports: [{ IP: '0.0.0.0', PrivatePort: 8080, PublicPort: 8080, Type: 'tcp' }],
    created: Math.floor(Date.now() / 1000) - 3 * 86_400,
    labels: { 'com.docker.compose.project': 'rock-panel' },
  },
  {
    id: 'b7e2054c9a11',
    name: 'mihomo',
    image: 'metacubex/mihomo:v1.19.2',
    state: 'running',
    status: 'Up 3 days',
    cpu: 2.8,
    memory: 155_189_248,
    ports: [
      { IP: '127.0.0.1', PrivatePort: 7890, PublicPort: 7890, Type: 'tcp' },
      { IP: '127.0.0.1', PrivatePort: 9090, PublicPort: 9090, Type: 'tcp' },
      { IP: '0.0.0.0', PrivatePort: 7891, PublicPort: 7891, Type: 'udp' },
    ],
    created: Math.floor(Date.now() / 1000) - 3 * 86_400,
    labels: { 'com.docker.compose.project': 'proxy' },
  },
  {
    id: 'c3d81a6f4e02',
    name: 'jellyfin',
    image: 'lscr.io/linuxserver/jellyfin:10.10.7',
    state: 'running',
    status: 'Up 2 days',
    cpu: 4.6,
    memory: 404_750_336,
    ports: [{ IP: '0.0.0.0', PrivatePort: 8096, PublicPort: 8096, Type: 'tcp' }],
    created: Math.floor(Date.now() / 1000) - 2 * 86_400,
    labels: { 'com.docker.compose.project': 'media' },
  },
  {
    id: 'd9a0472bce35',
    name: 'immich-server',
    image: 'ghcr.io/immich-app/immich-server:v1.122.3',
    state: 'running',
    status: 'Up 2 days (healthy)',
    cpu: 6.2,
    memory: 536_870_912,
    ports: [{ IP: '0.0.0.0', PrivatePort: 2283, PublicPort: 2283, Type: 'tcp' }],
    created: Math.floor(Date.now() / 1000) - 2 * 86_400,
    labels: { 'com.docker.compose.project': 'immich' },
  },
  {
    id: 'e5f16c8a3d70',
    name: 'immich-postgres',
    image: 'ghcr.io/immich-app/postgres:14-vectorchord0.4.3',
    state: 'running',
    status: 'Up 2 days (healthy)',
    cpu: 2.4,
    memory: 287_309_824,
    ports: [{ PrivatePort: 5432, Type: 'tcp' }],
    created: Math.floor(Date.now() / 1000) - 2 * 86_400,
    labels: { 'com.docker.compose.project': 'immich' },
  },
  {
    id: 'f2b7390dc4a8',
    name: 'samba',
    image: 'dperson/samba:latest',
    state: 'running',
    status: 'Up 3 days',
    cpu: 0.6,
    memory: 50_331_648,
    ports: [
      { IP: '0.0.0.0', PrivatePort: 139, PublicPort: 139, Type: 'tcp' },
      { IP: '0.0.0.0', PrivatePort: 445, PublicPort: 445, Type: 'tcp' },
    ],
    created: Math.floor(Date.now() / 1000) - 3 * 86_400,
    labels: { 'com.docker.compose.project': 'nas' },
  },
  {
    id: '0712ab9e5c6f',
    name: 'nginx-proxy',
    image: 'nginx:1.27-alpine',
    state: 'exited',
    status: 'Exited (0) 6 hours ago',
    cpu: 0,
    memory: 0,
    ports: [{ IP: '0.0.0.0', PrivatePort: 80, PublicPort: 80, Type: 'tcp' }],
    created: Math.floor(Date.now() / 1000) - 6 * 86_400,
    labels: { 'com.docker.compose.project': 'edge' },
  },
  {
    id: '18e4c7a2b093',
    name: 'watchtower',
    image: 'containrrr/watchtower:1.7.1',
    state: 'exited',
    status: 'Exited (0) 2 days ago',
    cpu: 0,
    memory: 0,
    ports: [],
    created: Math.floor(Date.now() / 1000) - 7 * 86_400,
    labels: {},
  },
]

function containerView(item: MockContainer): Record<string, unknown> {
  return {
    id: item.id,
    name: item.name,
    image: item.image,
    state: item.state,
    status: item.status,
    cpu: item.state === 'running' ? round(jitter(item.cpu, 0.6), 1) : 0,
    cpuAvailable: true,
    memory: item.state === 'running' ? Math.round(jitter(item.memory, item.memory * 0.03)) : 0,
    ports: item.ports,
    created: item.created,
    labels: item.labels,
  }
}

export function dockerContainers(): Record<string, unknown> {
  return { available: true, items: containers.map(containerView) }
}

interface MockImage {
  id: string
  tags: string[]
  size: number
  created: number
}

const images: MockImage[] = [
  { id: 'sha256:7c2f18ab94d3e1f0c6a5b', tags: ['ghcr.io/superlxh02/rock-panel:0.3.0'], size: 48_234_496, created: Math.floor(Date.now() / 1000) - 3 * 86_400 },
  { id: 'sha256:2a4e91b7c0d8f3e5a6b2c', tags: ['metacubex/mihomo:v1.19.2'], size: 39_845_888, created: Math.floor(Date.now() / 1000) - 9 * 86_400 },
  { id: 'sha256:9b1d04f28a7c6e3b5d0a1', tags: ['lscr.io/linuxserver/jellyfin:10.10.7'], size: 812_547_072, created: Math.floor(Date.now() / 1000) - 14 * 86_400 },
  { id: 'sha256:5e8c32a0b7d49f1c6e2a4', tags: ['ghcr.io/immich-app/immich-server:v1.122.3'], size: 1_486_143_488, created: Math.floor(Date.now() / 1000) - 6 * 86_400 },
  { id: 'sha256:3f7a01c9e5b28d4a6c0f9', tags: ['ghcr.io/immich-app/postgres:14-vectorchord0.4.3'], size: 402_653_184, created: Math.floor(Date.now() / 1000) - 6 * 86_400 },
  { id: 'sha256:8d2b6f4a1c09e7b3d5a82', tags: ['dperson/samba:latest'], size: 92_274_688, created: Math.floor(Date.now() / 1000) - 20 * 86_400 },
  { id: 'sha256:6c0f9a3b8e21d4c7b5a06', tags: ['nginx:1.27-alpine'], size: 51_380_224, created: Math.floor(Date.now() / 1000) - 11 * 86_400 },
  { id: 'sha256:1a9d5c7e3b0f82a6d4c19', tags: ['containrrr/watchtower:1.7.1'], size: 19_922_944, created: Math.floor(Date.now() / 1000) - 18 * 86_400 },
]

export function dockerImages(): Record<string, unknown> {
  return {
    available: true,
    items: images.map((item) => ({
      id: item.id,
      tags: [...item.tags],
      size: item.size,
      created: item.created,
      containers: containers.filter((container) => container.image === item.tags[0]).length,
    })),
  }
}

export function dockerNetworks(): Record<string, unknown> {
  return {
    available: true,
    items: [
      { id: 'net-bridge', name: 'bridge', driver: 'bridge', scope: 'local', internal: false, containers: 4 },
      { id: 'net-host', name: 'host', driver: 'host', scope: 'local', internal: false, containers: 1 },
      { id: 'net-rock', name: 'rock-panel_default', driver: 'bridge', scope: 'local', internal: false, containers: 2 },
      { id: 'net-immich', name: 'immich_default', driver: 'bridge', scope: 'local', internal: false, containers: 3 },
    ],
  }
}

export function dockerVolumes(): Record<string, unknown> {
  return {
    available: true,
    items: [
      { name: 'rock-panel-data', driver: 'local', mountpoint: '/var/lib/docker/volumes/rock-panel-data/_data', size: 18_874_368 },
      { name: 'immich_upload', driver: 'local', mountpoint: '/var/lib/docker/volumes/immich_upload/_data', size: 128_849_018_880 },
      { name: 'jellyfin_config', driver: 'local', mountpoint: '/var/lib/docker/volumes/jellyfin_config/_data', size: 52_428_800 },
      { name: 'mihomo_config', driver: 'local', mountpoint: '/var/lib/docker/volumes/mihomo_config/_data', size: 2_097_152 },
    ],
  }
}

export function dockerLogs(id: string): Record<string, unknown> {
  const container = containers.find((item) => item.id === id || item.name === id)
  const name = container?.name || 'container'
  const lines = [
    `2026-11-27T14:02:11.402Z  ${name}  | starting ${name}`,
    `2026-11-27T14:02:11.615Z  ${name}  | loaded configuration`,
    `2026-11-27T14:02:12.028Z  ${name}  | listening on 0.0.0.0:${container?.ports[0]?.PrivatePort || 8080}`,
    `2026-11-27T14:03:44.910Z  ${name}  | healthcheck ok`,
    `2026-11-27T14:12:07.233Z  ${name}  | GET / 200 4ms`,
    `2026-11-27T14:13:52.118Z  ${name}  | GET /api/health 200 2ms`,
    `2026-11-27T14:20:31.774Z  ${name}  | scheduled task finished in 128ms`,
  ]
  return {
    id: container?.id || id,
    name,
    logs: lines.join('\n'),
    available: true,
    tail: 200,
  }
}

export function dockerInspect(id: string): Record<string, unknown> {
  const container = containers.find((item) => item.id === id || item.name === id)
  if (!container) return { error: '容器不存在', available: false }
  return {
    Id: container.id,
    Name: '/' + container.name,
    Created: new Date(container.created * 1000).toISOString(),
    Path: '/usr/bin/tini',
    Args: ['--', '/app/entrypoint.sh'],
    State: {
      Status: container.state,
      Running: container.state === 'running',
      Paused: false,
      Restarting: false,
      OOMKilled: false,
      Dead: false,
      Pid: container.state === 'running' ? 12_000 + container.id.charCodeAt(0) : 0,
      ExitCode: container.state === 'exited' ? 0 : 0,
      Error: '',
      StartedAt: new Date(container.created * 1000).toISOString(),
      FinishedAt: container.state === 'exited' ? minutesAgoIso(360) : '0001-01-01T00:00:00Z',
    },
    Config: {
      Hostname: container.id.slice(0, 12),
      Image: container.image,
      Env: ['PATH=/usr/local/bin:/usr/bin:/bin', 'TZ=Asia/Shanghai', 'PUID=1000', 'PGID=1000'],
      Cmd: ['/app/entrypoint.sh'],
      Labels: container.labels,
      ExposedPorts: Object.fromEntries(container.ports.map((port) => [`${port.PrivatePort}/${port.Type}`, {}])),
    },
    HostConfig: {
      NetworkMode: 'bridge',
      RestartPolicy: { Name: 'unless-stopped', MaximumRetryCount: 0 },
      PortBindings: Object.fromEntries(
        container.ports.map((port) => [
          `${port.PrivatePort}/${port.Type}`,
          [{ HostIp: port.IP || '', HostPort: String(port.PublicPort || '') }],
        ]),
      ),
      Memory: 0,
      NanoCpus: 0,
      Privileged: false,
      ReadonlyRootfs: false,
      LogConfig: { Type: 'local', Config: { 'max-size': '10m', 'max-file': '2' } },
    },
    NetworkSettings: {
      Networks: {
        bridge: {
          IPAddress: '172.17.0.' + (10 + container.id.charCodeAt(1) % 200),
          Gateway: '172.17.0.1',
          MacAddress: '02:42:ac:11:00:0a',
        },
      },
    },
  }
}

export function dockerAction(id: string, action: string): Record<string, unknown> {
  const index = containers.findIndex((item) => item.id === id || item.name === id)
  if (index < 0) return { ok: false, error: '容器不存在' }
  const container = containers[index]
  if (action === 'start') {
    container.state = 'running'
    container.status = 'Up 1 second'
    container.cpu = 0.4
    container.memory = 24 * MIB
  } else if (action === 'stop') {
    container.state = 'exited'
    container.status = 'Exited (0) 1 second ago'
    container.cpu = 0
    container.memory = 0
  } else if (action === 'restart') {
    container.state = 'running'
    container.status = 'Up 1 second'
  } else if (action === 'remove' || action === 'delete') {
    containers.splice(index, 1)
  }
  return { ok: true, action, id, containers: dockerContainers() }
}

export function dockerPull(image: string): Record<string, unknown> {
  if (!image) return { ok: false, error: '镜像名称不能为空' }
  const tag = image.includes(':') ? image : image + ':latest'
  if (!images.some((item) => item.tags.includes(tag))) {
    images.unshift({
      id: 'sha256:mock' + Math.random().toString(16).slice(2, 12),
      tags: [tag],
      size: 64 * MIB + Math.round(Math.random() * 256 * MIB),
      created: Math.floor(Date.now() / 1000),
    })
  }
  return { ok: true, image: tag, images: dockerImages() }
}

export function dockerRemoveImage(id: string): Record<string, unknown> {
  const index = images.findIndex((item) => item.id === id)
  if (index >= 0) images.splice(index, 1)
  return { ok: true, id }
}

export function dockerCreate(body: Record<string, unknown>): Record<string, unknown> {
  const config = (body.config && typeof body.config === 'object' ? body.config : {}) as Record<string, unknown>
  const name = String(body.name || 'mock-container-' + (containers.length + 1))
  const id = Math.random().toString(16).slice(2, 14).padEnd(12, '0')
  const start = body.start !== false
  containers.unshift({
    id,
    name,
    image: String(config.Image || 'nginx:1.27-alpine'),
    state: start ? 'running' : 'created',
    status: start ? 'Up 1 second' : 'Created',
    cpu: start ? 0.2 : 0,
    memory: start ? 16 * MIB : 0,
    ports: [],
    created: Math.floor(Date.now() / 1000),
    labels: {},
  })
  return { ok: true, id, name, started: start, containers: dockerContainers() }
}

export function dockerStats(): Record<string, unknown> {
  return {
    available: true,
    items: containers.map((item) => ({
      id: item.id,
      name: item.name,
      cpu: item.state === 'running' ? round(jitter(item.cpu, 0.5), 1) : 0,
      memory: item.memory,
      memoryLimit: Math.round(7.7 * GIB),
      networkRx: Math.round(jitter(24_000, 12_000)),
      networkTx: Math.round(jitter(18_000, 9_000)),
      blockRead: Math.round(jitter(8_000, 4_000)),
      blockWrite: Math.round(jitter(4_000, 2_000)),
      pids: item.state === 'running' ? 12 : 0,
    })),
    statsAt: nowIso(),
  }
}

/* ------------------------------------------------------------------ */
/* Clash / Mihomo                                                      */
/* ------------------------------------------------------------------ */

const proxy = {
  available: true,
  running: true,
  version: 'Mihomo v1.19.2',
  mode: 'rule',
  systemProxy: true,
  lan: true,
  autostart: true,
  tun: false,
  selected: '🇯🇵 东京 · 03',
}

const nodeSeed: Array<[string, string, number, boolean]> = [
  ['🇯🇵 东京 · 01', 'Vmess', 38, true],
  ['🇯🇵 东京 · 02', 'Trojan', 42, true],
  ['🇯🇵 东京 · 03', 'Shadowsocks', 56, true],
  ['🇸🇬 新加坡 · 01', 'Hysteria2', 72, true],
  ['🇭🇰 香港 · 01', 'Vmess', 28, true],
  ['🇭🇰 香港 · 02', 'Trojan', 31, true],
  ['🇺🇸 洛杉矶 · 01', 'Shadowsocks', 188, true],
  ['🇩🇪 法兰克福 · 01', 'Vless', 246, false],
]

function truthy(value: unknown): boolean {
  return value === true || value === 1 || value === '1' || value === 'true'
}

export function proxyStatus(): Record<string, unknown> {
  return { ...proxy }
}

/** GET /proxy/env：系统代理开启时写入板端 shell 的环境变量。 */
export function proxyEnv(): Record<string, unknown> {
  if (!proxy.systemProxy) return { enabled: false }
  const lines = [
    'export http_proxy=http://127.0.0.1:7890',
    'export https_proxy=http://127.0.0.1:7890',
    'export all_proxy=socks5h://127.0.0.1:7890',
    'export no_proxy=localhost,127.0.0.1,::1,192.168.50.0/24',
    'export NO_PROXY=localhost,127.0.0.1,::1,192.168.50.0/24',
  ]
  return {
    enabled: true,
    path: '/etc/profile.d/rk5b-clash-proxy.sh',
    text: lines.join('\n') + '\n',
  }
}

export function proxyNodes(): Record<string, unknown> {
  return {
    available: true,
    running: proxy.running,
    items: nodeSeed.map(([name, type, delay, alive]) => ({
      name,
      type,
      delay,
      alive,
      selectable: proxy.running,
      selected: name === proxy.selected,
      udp: type !== 'Vmess',
      history: [delay, delay + 6, delay - 4],
    })),
    selected: proxy.selected,
    manualAvailable: true,
    note: '选择当前主要代理出口；规则模式保留订阅中的分流规则。',
    updatedAt: nowIso(),
  }
}

const profiles = {
  items: [
    {
      id: 'profile-tokyo',
      name: '机场订阅 · 东京',
      kind: 'url',
      source: 'https://sub.example.com/api/v1/client/subscribe?token=mock',
      sourceHost: 'sub.example.com',
      nodeCount: 8,
      usage: {
        upload: 18_874_368_000,
        download: 128_849_018_880,
        total: 536_870_912_000,
        expire: Math.floor(Date.now() / 1000) + 20 * 86_400,
      },
      updatedAt: minutesAgoIso(1_460),
      createdAt: minutesAgoIso(60 * 24 * 40),
    },
    {
      id: 'profile-hk',
      name: '备用订阅 · 香港',
      kind: 'url',
      source: 'https://hk.example.net/clash.yaml',
      sourceHost: 'hk.example.net',
      nodeCount: 12,
      usage: {
        upload: 4_294_967_296,
        download: 42_949_672_960,
        total: 214_748_364_800,
        expire: Math.floor(Date.now() / 1000) + 52 * 86_400,
      },
      updatedAt: minutesAgoIso(4_400),
      createdAt: minutesAgoIso(60 * 24 * 12),
    },
    {
      id: 'profile-local',
      name: '本地 YAML · 自建节点',
      kind: 'file',
      source: '',
      sourceHost: '',
      nodeCount: 4,
      usage: null,
      updatedAt: minutesAgoIso(9_000),
      createdAt: minutesAgoIso(60 * 24 * 30),
    },
  ],
  activeId: 'profile-tokyo',
  maxProfiles: 20,
  updatedAt: nowIso(),
}

function profilesPayload(): Record<string, unknown> {
  return JSON.parse(JSON.stringify(profiles)) as Record<string, unknown>
}

export function proxyProfiles(): Record<string, unknown> {
  return profilesPayload()
}

export function proxyAction(action: string, value: unknown): Record<string, unknown> {
  if (action === 'start') proxy.running = true
  else if (action === 'stop') proxy.running = false
  else if (action === 'restart') proxy.running = true
  else if (action === 'mode' && typeof value === 'string') proxy.mode = value
  else if (action === 'system-proxy') proxy.systemProxy = truthy(value)
  else if (action === 'lan') proxy.lan = truthy(value)
  else if (action === 'autostart') proxy.autostart = truthy(value)
  else if (action === 'tun') proxy.tun = truthy(value)
  return { ok: true, ...proxyStatus() }
}

export function proxyActionSafe(action: string, value: unknown): Record<string, unknown> {
  const result = proxyAction(action, value)
  return { ...result, status: proxyStatus() }
}

export function proxySelect(name: string): Record<string, unknown> {
  if (typeof name === 'string' && name) proxy.selected = name
  return proxyNodes()
}

export function proxyDelay(name: string): Record<string, unknown> {
  const node = nodeSeed.find(([nodeName]) => nodeName === name)
  const base = node ? node[2] : 80
  const delay = Math.round(jitter(base, Math.max(3, base * 0.08)))
  return { ok: true, node: name, delay, testedAt: nowIso() }
}

interface MockProfile {
  id: string
  name: string
  kind: string
  source: string
  sourceHost: string
  nodeCount: number
  usage: Record<string, number> | null
  updatedAt: string
  createdAt: string
}

export function proxyImport(body: Record<string, unknown>): Record<string, unknown> {
  const name = typeof body.name === 'string' && body.name.trim() ? body.name.trim() : '新订阅'
  const isUrl = typeof body.url === 'string' && body.url.length > 0
  const id = 'profile-mock-' + Math.random().toString(36).slice(2, 8)
  let sourceHost = ''
  if (isUrl) {
    try {
      sourceHost = new URL(String(body.url)).hostname
    } catch {
      sourceHost = 'subscription.local'
    }
  }
  profiles.items.unshift({
    id,
    name,
    kind: isUrl ? 'url' : 'file',
    source: isUrl ? String(body.url) : '',
    sourceHost,
    nodeCount: isUrl ? 8 : 3,
    usage: isUrl
      ? {
          upload: 0,
          download: 0,
          total: 107_374_182_400,
          expire: Math.floor(Date.now() / 1000) + 30 * 86_400,
        }
      : null,
    updatedAt: nowIso(),
    createdAt: nowIso(),
  })
  return profilesPayload()
}

export function proxyProfileAction(id: string, kind: string): Record<string, unknown> {
  const index = profiles.items.findIndex((item) => item.id === id)
  if (index < 0) return profilesPayload()
  if (kind === 'activate') {
    profiles.activeId = id
    proxy.selected = nodeSeed[0][0]
    profiles.items[index].updatedAt = nowIso()
  } else if (kind === 'delete') {
    if (profiles.activeId === id) return { ...profilesPayload(), error: '当前启用的档案不会被删除' }
    profiles.items.splice(index, 1)
  } else if (kind === 'update') {
    profiles.items[index].updatedAt = nowIso()
    profiles.items[index].nodeCount = 8
  }
  return profilesPayload()
}

export function proxyRename(id: string, name: string): Record<string, unknown> {
  const profile = profiles.items.find((item) => item.id === id)
  if (profile && typeof name === 'string' && name.trim()) profile.name = name.trim()
  return profilesPayload()
}

/** 供 Docker 流式接口使用：镜像导入 / 构建的 NDJSON 帧。 */
export function dockerStreamFrames(kind: 'load' | 'build'): Array<Record<string, unknown>> {
  if (kind === 'load') {
    return [
      { stream: 'Loaded image: mock/offline-import:latest\n' },
      { status: 'Loading layer', progress: '1/4', progressDetail: { current: 25, total: 100 } },
      { status: 'Loading layer', progress: '2/4', progressDetail: { current: 50, total: 100 } },
      { status: 'Loading layer', progress: '3/4', progressDetail: { current: 75, total: 100 } },
      { status: 'Loading layer', progress: '4/4', progressDetail: { current: 100, total: 100 } },
      { aux: { ID: 'sha256:0f1e2d3c4b5a69788796a5b4c3d2e1f0' } },
      { stream: '镜像导入完成（mock）\n' },
      { type: 'complete', ok: true },
    ]
  }
  return [
    { stream: 'Sending build context to Docker daemon  4.096kB\n' },
    { stream: 'Step 1/6 : FROM alpine:3.20\n' },
    { status: 'Pulling from library/alpine', progress: '[=====>   ]', progressDetail: { current: 42, total: 100 } },
    { stream: ' ---> 0f1e2d3c4b5a\n' },
    { stream: 'Step 2/6 : RUN apk add --no-cache tini\n' },
    { status: 'Running in 6a5b4c3d2e1f', progress: '[========>]', progressDetail: { current: 68, total: 100 } },
    { stream: 'Step 3/6 : COPY entrypoint.sh /entrypoint.sh\n' },
    { stream: 'Step 4/6 : EXPOSE 8080\n' },
    { stream: 'Step 5/6 : HEALTHCHECK CMD wget -qO- http://127.0.0.1:8080/health || exit 1\n' },
    { stream: 'Step 6/6 : ENTRYPOINT ["/entrypoint.sh"]\n' },
    { aux: { ID: 'sha256:9a8b7c6d5e4f3a2b1c0d9e8f7a6b5c4d' } },
    { stream: 'Successfully built 9a8b7c6d5e4f\n' },
    { stream: 'Successfully tagged mock/build-preview:latest\n' },
    { type: 'complete', ok: true },
  ]
}
