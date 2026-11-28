/**
 * 仅开发模式生效的 ROCK PANEL mock API。
 *
 * 目的：没有 ROCK 5B+ 开发板时，用 `npm run dev` 就能完整预览所有界面。
 * - 生产构建不会包含本文件（apply: 'serve'，且 vite.config.ts 只在 dev 注入）；
 * - 真实后端联调：PANEL_API_PROXY=1 npm run dev（可配 PANEL_API_TARGET）；
 * - 首次打开默认视为已登录；PANEL_MOCK_LOGGED_OUT=1 可从登录页开始。
 *
 * 登录凭据：dev / dev（viewer），admin / admin（管理员）；仅本地 mock 使用。
 */
import type { Plugin } from 'vite'
import * as mock from './data'
import * as perf from './perf'

type Req = any
type Res = any

/* ------------------------------------------------------------------ */
/* 基础工具                                                            */
/* ------------------------------------------------------------------ */

function sendJson(res: Res, status: number, body: unknown): void {
  if (res.writableEnded || res.destroyed) return
  const payload = JSON.stringify(body)
  res.statusCode = status
  res.setHeader('Content-Type', 'application/json; charset=utf-8')
  res.setHeader('Cache-Control', 'no-store')
  res.setHeader('X-Mock-API', 'rock-panel')
  res.end(payload)
}

function readText(req: Req): Promise<string> {
  return new Promise((resolve, reject) => {
    const chunks: string[] = []
    let size = 0
    req.on('data', (chunk: any) => {
      size += chunk.length
      if (size > 32 * 1024 * 1024) {
        reject(new Error('mock 请求体超过 32 MiB'))
        req.destroy?.()
        return
      }
      chunks.push(String(chunk))
    })
    req.on('end', () => resolve(chunks.join('')))
    req.on('error', reject)
    req.on('aborted', () => resolve(chunks.join('')))
  })
}

async function readJson(req: Req): Promise<Record<string, any>> {
  const text = await readText(req)
  if (!text.trim()) return {}
  try {
    const value = JSON.parse(text)
    return value && typeof value === 'object' ? value : {}
  } catch {
    return {}
  }
}

function decode(value: string): string {
  try {
    return decodeURIComponent(value)
  } catch {
    return value
  }
}

function numberParam(params: URLSearchParams, key: string, fallback: number): number {
  const value = Number(params.get(key))
  return Number.isFinite(value) ? value : fallback
}

/** 把一段文本作为附件下载（mock 不保存真实文件内容）。 */
function sendAttachment(res: Res, filename: string, type: string, body: string): void {
  const bytes = new TextEncoder().encode(body)
  res.statusCode = 200
  res.setHeader('Content-Type', type)
  res.setHeader('Content-Length', String(bytes.byteLength))
  res.setHeader(
    'Content-Disposition',
    "attachment; filename=\"download.bin\"; filename*=UTF-8''" + encodeURIComponent(filename),
  )
  res.setHeader('Cache-Control', 'no-store')
  res.setHeader('X-Mock-API', 'rock-panel')
  res.end(bytes)
}

/* ------------------------------------------------------------------ */
/* 上传会话（内存态，重启 dev server 即清空）                            */
/* ------------------------------------------------------------------ */

interface MockUpload {
  id: string
  path: string
  size: number
  modified: string
  offset: number
  closed: boolean
}

const uploads = new Map<string, MockUpload>()
let uploadSeq = 0

function uniquePath(path: string): string {
  if (!mock.statFile(path)) return path
  const slash = path.lastIndexOf('/')
  const dir = slash >= 0 ? path.slice(0, slash) : ''
  const name = slash >= 0 ? path.slice(slash + 1) : path
  const dot = name.lastIndexOf('.')
  const stem = dot > 0 ? name.slice(0, dot) : name
  const ext = dot > 0 ? name.slice(dot) : ''
  for (let index = 1; index < 1000; index++) {
    const candidate = `${dir}/${stem} (${index})${ext}`
    if (!mock.statFile(candidate)) return candidate
  }
  return `${dir}/${stem}-${Date.now()}${ext}`
}

/* ------------------------------------------------------------------ */
/* SSE / NDJSON                                                        */
/* ------------------------------------------------------------------ */

function handleEvents(req: Req, res: Res, server: any): void {
  res.writeHead(200, {
    'Content-Type': 'text/event-stream; charset=utf-8',
    'Cache-Control': 'no-cache, no-transform',
    Connection: 'keep-alive',
    'X-Accel-Buffering': 'no',
    'X-Mock-API': 'rock-panel',
  })
  res.write('retry: 3000\n\n')
  const send = (): void => {
    if (res.writableEnded || res.destroyed) return
    try {
      res.write(`event: snapshot\ndata: ${JSON.stringify(mock.getSnapshot())}\n\n`)
    } catch {
      /* 客户端已断开 */
    }
  }
  send()
  const timer = setInterval(send, 2_000)
  res.on('close', () => clearInterval(timer))
  server?.httpServer?.on?.('close', () => clearInterval(timer))
}

function streamNdjson(req: Req, res: Res, frames: Array<Record<string, unknown>>): void {
  res.writeHead(200, {
    'Content-Type': 'application/x-ndjson; charset=utf-8',
    'Cache-Control': 'no-cache, no-transform',
    'X-Accel-Buffering': 'no',
    'X-Mock-API': 'rock-panel',
  })
  // 客户端上传的是 tar 构建上下文，mock 不需要内容，直接丢弃。
  req.resume()
  let index = 0
  let canceled = false
  res.on('close', () => {
    canceled = true
  })
  const tick = (): void => {
    if (canceled || res.writableEnded || res.destroyed) return
    if (index >= frames.length) {
      res.end()
      return
    }
    res.write(JSON.stringify(frames[index++]) + '\n')
    setTimeout(tick, index < 4 ? 220 : 160)
  }
  tick()
}

/* ------------------------------------------------------------------ */
/* 路由                                                                */
/* ------------------------------------------------------------------ */


function streamPerfEvents(res: Res, jobId: string): void {
  res.writeHead(200, {
    'Content-Type': 'text/event-stream; charset=utf-8',
    'Cache-Control': 'no-store',
    Connection: 'keep-alive',
    'X-Mock-API': 'rock-panel',
  })
  res.write(': connected\n\n')
  const timer = setInterval(() => {
    if (res.writableEnded || res.destroyed) {
      clearInterval(timer)
      return
    }
    const detail = perf.jobDetail(jobId)
    if (!detail) {
      clearInterval(timer)
      res.end()
      return
    }
    res.write(`event: event\ndata: ${JSON.stringify({ job: detail.job })}\n\n`)
    if (detail.job.status === 'succeeded' || detail.job.status === 'failed' || detail.job.status === 'cancelled') {
      res.write(`event: end\ndata: ${JSON.stringify({ job: detail.job })}\n\n`)
      clearInterval(timer)
      res.end()
    }
  }, 450)
  res.on('close', () => clearInterval(timer))
}

async function handle(req: Req, res: Res, next: () => void, server: any): Promise<void> {
  const rawUrl = String(req.url || '/')
  const url = new URL(rawUrl, 'http://mock.local')
  if (!url.pathname.startsWith('/api/v1/')) {
    next()
    return
  }
  const route = url.pathname.slice('/api/v1'.length).replace(/\/+$/, '') || '/'
  const method = String(req.method || 'GET').toUpperCase()
  const params = url.searchParams

  // 登录页只需要 session / login；其余接口在未登录时返回 401。
  const publicRoute = route === '/session' || route === '/login' || route === '/logout'
  if (!publicRoute && mock.isLoggedOut()) {
    sendJson(res, 401, { error: '未登录' })
    return
  }

  /* ---------------------------- 会话 ---------------------------- */

  if (route === '/session' && method === 'GET') {
    sendJson(res, 200, mock.sessionInfo())
    return
  }

  if (route === '/login' && method === 'POST') {
    const body = await readJson(req)
    const session = mock.authenticate(body)
    if (!session) {
      sendJson(res, 401, { error: '用户名或密码错误' })
      return
    }
    res.setHeader('Set-Cookie', 'rock_panel_mock=1; Path=/; HttpOnly; SameSite=Strict')
    sendJson(res, 200, session)
    return
  }

  if (route === '/logout' && method === 'POST') {
    mock.logoutMock()
    res.setHeader('Set-Cookie', 'rock_panel_mock=; Path=/; Max-Age=0; HttpOnly; SameSite=Strict')
    sendJson(res, 200, { ok: true, authenticated: false })
    return
  }

  /* ---------------------------- 监控 ---------------------------- */

  if (route === '/events' && method === 'GET') {
    handleEvents(req, res, server)
    return
  }

  if (route === '/snapshot' && method === 'GET') {
    sendJson(res, 200, mock.getSnapshot())
    return
  }

  if (route === '/storage' && method === 'GET') {
    sendJson(res, 200, mock.getStorage())
    return
  }

  if (route === '/processes' && method === 'GET') {
    sendJson(res, 200, mock.getProcesses(params))
    return
  }

  const threadsMatch = route.match(/^\/processes\/(\d+)\/threads$/)
  if (threadsMatch && method === 'GET') {
    sendJson(res, 200, mock.getThreads(Number(threadsMatch[1]), params))
    return
  }

  /* ---------------------------- 性能诊断 ---------------------------- */

  if ((route === '/perf/capabilities' || route === '/perf/tools') && method === 'GET') {
    sendJson(res, 200, perf.capabilities())
    return
  }

  if (route === '/perf/jobs' && method === 'GET') {
    sendJson(res, 200, perf.listJobs())
    return
  }

  if (route === '/perf/jobs' && method === 'POST') {
    const body = await readJson(req)
    sendJson(res, 201, perf.createJob(body))
    return
  }

  const perfArtifactMatch = route.match(/^\/perf\/jobs\/([^/]+)\/artifacts\/(.+)$/)
  if (perfArtifactMatch && method === 'GET') {
    const found = perf.artifact(decode(perfArtifactMatch[1]), decode(perfArtifactMatch[2]))
    if (!found) {
      sendJson(res, 404, { error: '任务或附件不存在' })
      return
    }
    sendAttachment(res, found.name, found.name.endsWith('.pcap') ? 'application/vnd.tcpdump.pcap' : 'text/plain; charset=utf-8', found.body)
    return
  }

  const perfEventsMatch = route.match(/^\/perf\/jobs\/([^/]+)\/events$/)
  if (perfEventsMatch && method === 'GET') {
    streamPerfEvents(res, decode(perfEventsMatch[1]))
    return
  }

  const perfStopMatch = route.match(/^\/perf\/jobs\/([^/]+)\/stop$/)
  if (perfStopMatch && method === 'POST') {
    const job = perf.stopJob(decode(perfStopMatch[1]))
    if (!job) {
      sendJson(res, 404, { error: '任务不存在' })
      return
    }
    sendJson(res, 200, { job })
    return
  }

  const perfJobMatch = route.match(/^\/perf\/jobs\/([^/]+)$/)
  if (perfJobMatch && method === 'GET') {
    const detail = perf.jobDetail(decode(perfJobMatch[1]))
    if (!detail) {
      sendJson(res, 404, { error: '任务不存在' })
      return
    }
    sendJson(res, 200, detail)
    return
  }

  if (perfJobMatch && method === 'DELETE') {
    if (!perf.removeJob(decode(perfJobMatch[1]))) {
      sendJson(res, 404, { error: '任务不存在' })
      return
    }
    res.statusCode = 204
    res.setHeader('X-Mock-API', 'rock-panel')
    res.end()
    return
  }

  /* ---------------------------- 温控 ---------------------------- */

  if (route === '/thermal/control' && method === 'GET') {
    sendJson(res, 200, mock.thermalControl())
    return
  }

  if (route === '/thermal/control' && method === 'POST') {
    const body = await readJson(req)
    const result = mock.thermalAction(String(body.action || ''), body.value)
    sendJson(res, 200, { ...result, ...mock.thermalControl() })
    return
  }

  /* ---------------------------- 文件 ---------------------------- */

  if (route === '/files/list' && method === 'GET') {
    sendJson(res, 200, mock.listFiles(params.get('path') || '/home/dev-lxh', params))
    return
  }

  if (route === '/files/stat' && method === 'GET') {
    const entry = mock.statFile(params.get('path') || '')
    if (!entry) {
      sendJson(res, 404, { error: '文件或目录不存在' })
      return
    }
    sendJson(res, 200, entry)
    return
  }

  if (route === '/files/tasks' && method === 'GET') {
    sendJson(res, 200, mock.fileTasks())
    return
  }

  if (route === '/files/mkdir' && method === 'POST') {
    const body = await readJson(req)
    if (!body.path) {
      sendJson(res, 400, { error: '缺少 path' })
      return
    }
    mock.mkdir(String(body.path))
    sendJson(res, 200, { ok: true, path: body.path })
    return
  }

  if (route === '/files/rename' && method === 'POST') {
    const body = await readJson(req)
    if (!body.path || !body.target) {
      sendJson(res, 400, { error: '缺少 path 或 target' })
      return
    }
    mock.renamePath(String(body.path), String(body.target))
    sendJson(res, 200, { ok: true, path: body.target })
    return
  }

  if (route === '/files/copy' && method === 'POST') {
    const body = await readJson(req)
    if (!body.path || !body.target) {
      sendJson(res, 400, { error: '缺少 path 或 target' })
      return
    }
    if (body.move) mock.renamePath(String(body.path), String(body.target))
    else mock.copyPath(String(body.path), String(body.target))
    sendJson(res, 200, { ok: true, path: body.target, moved: Boolean(body.move) })
    return
  }

  if (route === '/files/remove' && method === 'POST') {
    const body = await readJson(req)
    const paths = Array.isArray(body.paths) ? body.paths.map(String) : []
    if (!paths.length) {
      sendJson(res, 400, { error: '缺少 paths' })
      return
    }
    const removed = mock.removePaths(paths, body.recursive !== false)
    sendJson(res, 200, { ok: true, removed })
    return
  }

  if (route === '/files/chmod' && method === 'POST') {
    const body = await readJson(req)
    if (!body.path || !body.mode) {
      sendJson(res, 400, { error: '缺少 path 或 mode' })
      return
    }
    mock.chmodPath(String(body.path), String(body.mode))
    sendJson(res, 200, { ok: true, mode: body.mode })
    return
  }

  if (route === '/files/download' && method === 'GET') {
    const path = params.get('path') || ''
    const entry = mock.statFile(path)
    if (!entry) {
      sendJson(res, 404, { error: '文件不存在' })
      return
    }
    const body = [
      'ROCK PANEL mock 文件内容',
      '',
      `路径: ${entry.path}`,
      `类型: ${entry.type}`,
      `大小: ${entry.size} 字节`,
      `权限: ${entry.mode}`,
      `修改时间: ${entry.modified}`,
      '',
      '这是开发模式 mock 接口返回的占位内容，用于验证下载链路。',
    ].join('\n')
    sendAttachment(res, entry.name, 'application/octet-stream', body)
    return
  }

  if (route === '/files/archive' && method === 'GET') {
    let paths: string[] = []
    try {
      const parsed = JSON.parse(params.get('paths') || '[]')
      if (Array.isArray(parsed)) paths = parsed.map(String)
    } catch {
      /* 忽略非法 paths */
    }
    const format = (params.get('format') || 'zip').toLowerCase() === 'tar' ? 'tar.gz' : 'zip'
    const body = [
      `ROCK PANEL mock ${format.toUpperCase()} 归档`,
      '',
      ...paths.map((path) => `- ${path}`),
      '',
      '归档内容为占位文本，用于验证浏览器下载流程。',
    ].join('\n')
    sendAttachment(
      res,
      `rock-panel-${Date.now()}.${format}`,
      format === 'zip' ? 'application/zip' : 'application/gzip',
      body,
    )
    return
  }

  /* ------------------------- 文件上传会话 ------------------------- */

  if (route === '/files/upload/init' && method === 'POST') {
    const body = await readJson(req)
    const requested = String(body.path || '')
    if (!requested) {
      sendJson(res, 400, { error: '缺少 path' })
      return
    }
    const policy = typeof body.policy === 'string' ? body.policy : 'ask'
    const exists = Boolean(mock.statFile(requested))
    if (exists && policy === 'ask') {
      sendJson(res, 409, { error: '目标文件已存在', exists: true })
      return
    }
    if (exists && policy === 'skip') {
      sendJson(res, 200, { skipped: true, path: requested })
      return
    }
    const target = exists && policy === 'rename' ? uniquePath(requested) : requested
    if (exists && policy === 'overwrite') mock.removePaths([target], false)
    const upload: MockUpload = {
      id: 'up-' + Date.now().toString(36) + '-' + ++uploadSeq,
      path: target,
      size: Number(body.size) || 0,
      modified: typeof body.modified === 'string' ? body.modified : new Date().toISOString(),
      offset: 0,
      closed: false,
    }
    uploads.set(upload.id, upload)
    sendJson(res, 200, { id: upload.id, offset: 0, path: upload.path, size: upload.size })
    return
  }

  const uploadStatusMatch = route.match(/^\/files\/upload\/([^/]+)$/)
  if (uploadStatusMatch && (method === 'GET' || method === 'PUT' || method === 'DELETE')) {
    const id = decode(uploadStatusMatch[1])
    const upload = uploads.get(id)
    if (!upload) {
      sendJson(res, 404, { error: '上传会话不存在或已过期' })
      return
    }
    if (method === 'GET') {
      sendJson(res, 200, {
        id: upload.id,
        path: upload.path,
        size: upload.size,
        offset: upload.offset,
        closed: upload.closed,
      })
      return
    }
    if (method === 'DELETE') {
      const keep = params.get('keep') === '1'
      if (keep && upload.offset > 0) mock.upsertFile(upload.path, upload.offset, upload.modified)
      uploads.delete(id)
      sendJson(res, 200, { ok: true, kept: keep && upload.offset > 0 })
      return
    }
    // PUT：校验偏移，丢弃请求体但累计字节数。
    if (upload.closed) {
      sendJson(res, 409, { error: '上传会话已关闭' })
      return
    }
    const offset = numberParam(params, 'offset', -1)
    if (offset !== upload.offset) {
      sendJson(res, 409, { error: '上传偏移不匹配', offset: upload.offset })
      return
    }
    let received = 0
    req.on('data', (chunk: any) => {
      received += chunk.length
    })
    req.on('end', () => {
      upload.offset += received
      sendJson(res, 200, { offset: upload.offset })
    })
    req.on('error', () => {
      /* 中断时保留已确认的偏移 */
    })
    return
  }

  const uploadCommitMatch = route.match(/^\/files\/upload\/([^/]+)\/commit$/)
  if (uploadCommitMatch && method === 'POST') {
    const id = decode(uploadCommitMatch[1])
    const upload = uploads.get(id)
    if (!upload) {
      sendJson(res, 404, { error: '上传会话不存在或已过期' })
      return
    }
    upload.closed = true
    const entry = mock.upsertFile(upload.path, upload.offset, upload.modified)
    sendJson(res, 200, { ok: true, path: entry.path, size: entry.size })
    return
  }

  /* ---------------------------- Docker ---------------------------- */

  if (route === '/docker/containers' && method === 'GET') {
    sendJson(res, 200, mock.dockerContainers())
    return
  }

  if (route === '/docker/images' && method === 'GET') {
    sendJson(res, 200, mock.dockerImages())
    return
  }

  if (route === '/docker/networks' && method === 'GET') {
    sendJson(res, 200, mock.dockerNetworks())
    return
  }

  if (route === '/docker/volumes' && method === 'GET') {
    sendJson(res, 200, mock.dockerVolumes())
    return
  }

  if (route === '/docker/stats' && method === 'GET') {
    sendJson(res, 200, mock.dockerStats())
    return
  }

  if (route === '/docker/containers/create' && method === 'POST') {
    const body = await readJson(req)
    sendJson(res, 200, mock.dockerCreate(body))
    return
  }

  if (route === '/docker/images/pull' && method === 'POST') {
    const body = await readJson(req)
    sendJson(res, 200, mock.dockerPull(String(body.image || '')))
    return
  }

  if (route === '/docker/images/load' && method === 'POST') {
    streamNdjson(req, res, mock.dockerStreamFrames('load'))
    return
  }

  if (route === '/docker/build' && method === 'POST') {
    streamNdjson(req, res, mock.dockerStreamFrames('build'))
    return
  }

  const containerLogsMatch = route.match(/^\/docker\/containers\/([^/]+)\/logs$/)
  if (containerLogsMatch && method === 'GET') {
    sendJson(res, 200, mock.dockerLogs(decode(containerLogsMatch[1])))
    return
  }

  const containerInspectMatch = route.match(/^\/docker\/containers\/([^/]+)\/inspect$/)
  if (containerInspectMatch && method === 'GET') {
    sendJson(res, 200, mock.dockerInspect(decode(containerInspectMatch[1])))
    return
  }

  const containerActionMatch = route.match(/^\/docker\/containers\/([^/]+)\/(start|stop|restart|remove)$/)
  if (containerActionMatch && method === 'POST') {
    sendJson(res, 200, mock.dockerAction(decode(containerActionMatch[1]), containerActionMatch[2]))
    return
  }

  const imageDeleteMatch = route.match(/^\/docker\/images\/(.+)$/)
  if (imageDeleteMatch && method === 'DELETE') {
    sendJson(res, 200, mock.dockerRemoveImage(decode(imageDeleteMatch[1])))
    return
  }

  /* ---------------------------- 代理 ---------------------------- */

  if (route === '/proxy' && method === 'GET') {
    sendJson(res, 200, mock.proxyStatus())
    return
  }

  if (route === '/proxy/env' && method === 'GET') {
    sendJson(res, 200, mock.proxyEnv())
    return
  }

  if (route === '/proxy/nodes' && method === 'GET') {
    sendJson(res, 200, mock.proxyNodes())
    return
  }

  if (route === '/proxy/profiles' && method === 'GET') {
    sendJson(res, 200, mock.proxyProfiles())
    return
  }

  if (route === '/proxy/action' && method === 'POST') {
    const body = await readJson(req)
    sendJson(res, 200, mock.proxyActionSafe(String(body.action || ''), body.value))
    return
  }

  if (route === '/proxy/nodes/select' && method === 'POST') {
    const body = await readJson(req)
    sendJson(res, 200, mock.proxySelect(String(body.node || '')))
    return
  }

  if (route === '/proxy/nodes/delay' && method === 'POST') {
    const body = await readJson(req)
    sendJson(res, 200, mock.proxyDelay(String(body.node || '')))
    return
  }

  if (route === '/proxy/profiles/import' && method === 'POST') {
    const body = await readJson(req)
    sendJson(res, 200, mock.proxyImport(body))
    return
  }

  const profileActionMatch = route.match(/^\/proxy\/profiles\/([^/]+)\/(activate|update|delete)$/)
  if (profileActionMatch && method === 'POST') {
    sendJson(res, 200, mock.proxyProfileAction(decode(profileActionMatch[1]), profileActionMatch[2]))
    return
  }

  const profileRenameMatch = route.match(/^\/proxy\/profiles\/([^/]+)\/rename$/)
  if (profileRenameMatch && method === 'POST') {
    const body = await readJson(req)
    sendJson(res, 200, mock.proxyRename(decode(profileRenameMatch[1]), String(body.name || '')))
    return
  }

  const profileDeleteMatch = route.match(/^\/proxy\/profiles\/([^/]+)$/)
  if (profileDeleteMatch && method === 'DELETE') {
    sendJson(res, 200, mock.proxyProfileAction(decode(profileDeleteMatch[1]), 'delete'))
    return
  }

  sendJson(res, 404, {
    error: `mock 未实现的端点：${method} ${url.pathname}`,
    mock: true,
  })
}

/* ------------------------------------------------------------------ */
/* 插件                                                                */
/* ------------------------------------------------------------------ */

export function mockApiPlugin(): Plugin {
  return {
    name: 'rock-panel:mock-api',
    apply: 'serve',
    configureServer(server) {
      server.middlewares.use((req: any, res: any, next: () => void) => {
        if (!String(req.url || '').startsWith('/api/')) {
          next()
          return
        }
        handle(req, res, next, server).catch((error: unknown) => {
          if (!res.headersSent) {
            sendJson(res, 500, { error: 'mock 服务内部错误: ' + String(error) })
          } else if (!res.writableEnded) {
            res.end()
          }
        })
      })
    },
  }
}
