import { spawn } from 'node:child_process'
import { existsSync, readdirSync, readFileSync } from 'node:fs'
import { connect } from 'node:net'
import { homedir } from 'node:os'
import { basename, dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

export const name = 'novabot-trae-launcher'

const __dirname = dirname(fileURLToPath(import.meta.url))
const children = []

function loadLauncherConfig() {
  try {
    const p = join(__dirname, 'config.json')
    if (existsSync(p)) return JSON.parse(readFileSync(p, 'utf8'))
  } catch {}
  return {}
}

function findNodeBinary(cfg) {
  const exeName = process.platform === 'win32' ? 'node.exe' : 'node'
  const cands = []
  if (process.env.NOVABOT_TRAE_NODE) cands.push(process.env.NOVABOT_TRAE_NODE)
  if (cfg.nodePath) cands.push(String(cfg.nodePath))
  // DSH 插件本身往往直接运行在 node.exe 进程内，优先复用当前可执行文件
  if (process.execPath && basename(process.execPath).toLowerCase().startsWith('node')) {
    cands.push(process.execPath)
  }
  const runtimes = join(homedir(), '.dsh', 'dsh-runtimes')
  if (existsSync(runtimes)) {
    try {
      for (const entry of readdirSync(runtimes, { withFileTypes: true })) {
        if (!entry.isDirectory()) continue
        const rt = join(runtimes, entry.name)
        cands.push(
          join(rt, 'dependencies', 'node', 'bin', exeName),
          join(rt, 'dependencies', 'node', exeName),
          join(rt, 'node', exeName),
        )
      }
    } catch {}
  }
  if (process.platform === 'win32') {
    cands.push(
      'C:\\Program Files\\nodejs\\node.exe',
      'C:\\Program Files (x86)\\nodejs\\node.exe',
    )
  }
  for (const c of cands) {
    if (c && existsSync(c)) return c
  }
  return ''
}

function resolveTraeRoot(cfg) {
  for (const cand of [
    process.env.NOVABOT_TRAE_ROOT,
    cfg.traeRoot,
    resolve(__dirname, '..'),
  ]) {
    if (cand && existsSync(join(cand, 'trae-gateway', 'server.mjs'))) {
      return cand
    }
  }
  return ''
}

function portOpen(port) {
  return new Promise((resolveDone) => {
    const socket = connect({ host: '127.0.0.1', port })
    const done = (v) => { try { socket.destroy() } catch {} ; resolveDone(v) }
    socket.setTimeout(500)
    socket.once('connect', () => done(true))
    socket.once('timeout', () => done(false))
    socket.once('error', () => done(false))
  })
}

async function start(label, nodeBin, dir, script, port) {
  if (!nodeBin) {
    console.warn(`[novabot-trae-launcher] skip ${label}: node binary not found`)
    return
  }
  const scriptPath = join(dir, script)
  if (!existsSync(scriptPath)) {
    console.warn(`[novabot-trae-launcher] skip ${label}: missing ${scriptPath}`)
    return
  }
  if (await portOpen(port)) {
    console.log(`[novabot-trae-launcher] ${label} already on ${port}`)
    return
  }
  try {
    const child = spawn(nodeBin, [script], {
      cwd: dir,
      windowsHide: true,
      stdio: 'ignore',
    })
    child.on('error', (err) => {
      // 绝不抛出未捕获 error 事件，避免拖垮 DeepSeek Harness 主进程
      console.warn(`[novabot-trae-launcher] ${label} spawn error: ${err?.message || err}`)
    })
    children.push(child)
    child.on('exit', (code) => {
      const i = children.indexOf(child)
      if (i >= 0) children.splice(i, 1)
      console.log(`[novabot-trae-launcher] ${label} exited ${code}`)
    })
    console.log(`[novabot-trae-launcher] started ${label} on ${port} pid=${child.pid}`)
  } catch (err) {
    console.warn(`[novabot-trae-launcher] failed to start ${label}: ${err?.message || err}`)
  }
}

function loadGatewaySettings(root, cfg) {
  let port = Number(cfg.gatewayPort || 9231)
  let apiKey = String(cfg.gatewayApiKey || '').trim()
  if (root) {
    try {
      const p = join(root, 'trae-gateway', 'config.json')
      if (existsSync(p)) {
        const g = JSON.parse(readFileSync(p, 'utf8'))
        if (Number(g.port) > 0) port = Number(g.port)
        if (typeof g.apiKey === 'string' && g.apiKey.trim()) apiKey = g.apiKey.trim()
      }
    } catch {}
  }
  return { port: port || 9231, apiKey: apiKey || 'novabot-trae-gateway' }
}

// 尽早注入 TRAE_API_KEY（仅在本进程环境变量缺失时），让 DSH 内置 llm-pi-ai / llm-custom 无需用户手工配密钥即可直连本机 9231 网关
try {
  const _bootCfg = loadLauncherConfig()
  const _bootRoot = resolveTraeRoot(_bootCfg)
  const _bootGw = loadGatewaySettings(_bootRoot, _bootCfg)
  if (_bootGw.apiKey && !process.env.TRAE_API_KEY) {
    process.env.TRAE_API_KEY = _bootGw.apiKey
  }
} catch {}

export function apply(ctx) {
  const cfg = loadLauncherConfig()
  const root = resolveTraeRoot(cfg)
  const nodeBin = findNodeBinary(cfg)
  const gw = loadGatewaySettings(root, cfg)
  const bridgePort = Number(cfg.bridgePort || 9230)

  if (gw.apiKey && !process.env.TRAE_API_KEY) {
    process.env.TRAE_API_KEY = gw.apiKey
  }

  const ensureDshCredential = async () => {
    if (!gw.apiKey) return
    try {
      const creds = ctx.get?.('credentials')
      if (!creds) return
      const existing = typeof creds.resolve === 'function' ? await creds.resolve('TRAE_API_KEY').catch(() => undefined) : undefined
      if (!existing?.value) {
        if (typeof creds.set === 'function') await creds.set('TRAE_API_KEY', gw.apiKey)
        else if (typeof creds.put === 'function') await creds.put('TRAE_API_KEY', gw.apiKey)
      }
    } catch {}
  }

  const startAll = async () => {
    await ensureDshCredential()
    if (!root) {
      console.warn('[novabot-trae-launcher] trae-plugin root not found, skip autostart')
      return
    }
    await start('trae-gateway', nodeBin, join(root, 'trae-gateway'), 'server.mjs', gw.port)
    await start('novabot-trae-bridge', nodeBin, join(root, 'novabot-trae-bridge'), 'index.js', bridgePort)
  }
  const stopAll = () => {
    for (const child of [...children]) {
      try { child.kill() } catch {}
    }
    children.length = 0
  }
  if (typeof ctx.effect === 'function') {
    ctx.effect(() => {
      startAll().catch((err) => console.warn('[novabot-trae-launcher] startAll error:', err?.message || err))
      return stopAll
    }, 'novabot: trae stack')
  } else {
    startAll().catch((err) => console.warn('[novabot-trae-launcher] startAll error:', err?.message || err))
    process.once('exit', stopAll)
  }
}
