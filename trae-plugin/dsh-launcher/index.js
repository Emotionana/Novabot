import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { connect } from 'node:net'
import { homedir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

export const name = 'novabot-trae-launcher'

const __dirname = dirname(fileURLToPath(import.meta.url))
const ROOT = process.env.NOVABOT_TRAE_ROOT || resolve(__dirname, '..')
const DSH_NODE = join(homedir(), '.dsh', 'dsh-runtimes', 'dsh-primary-runtime', 'dependencies', 'node', 'bin', 'node.exe')
const NODE = process.env.NOVABOT_TRAE_NODE || (existsSync(DSH_NODE) ? DSH_NODE : 'node')
const children = []

function portOpen(port) {
  return new Promise((resolve) => {
    const socket = connect({ host: '127.0.0.1', port })
    const done = (v) => { try { socket.destroy() } catch {} ; resolve(v) }
    socket.setTimeout(500)
    socket.once('connect', () => done(true))
    socket.once('timeout', () => done(false))
    socket.once('error', () => done(false))
  })
}

async function start(name, dir, script, port) {
  if (await portOpen(port)) {
    console.log(`[novabot-trae-launcher] ${name} already on ${port}`)
    return
  }
  const child = spawn(NODE, [script], {
    cwd: dir,
    windowsHide: true,
    stdio: 'ignore',
  })
  children.push(child)
  child.on('exit', (code) => {
    const i = children.indexOf(child)
    if (i >= 0) children.splice(i, 1)
    console.log(`[novabot-trae-launcher] ${name} exited ${code}`)
  })
  console.log(`[novabot-trae-launcher] started ${name} on ${port} pid=${child.pid}`)
}

export function apply(ctx) {
  const startAll = async () => {
    await start('trae-gateway', `${ROOT}/trae-gateway`, 'server.mjs', 9231)
    await start('novabot-trae-bridge', `${ROOT}/novabot-trae-bridge`, 'index.js', 9230)
  }
  const stopAll = () => {
    for (const child of [...children]) {
      try { child.kill() } catch {}
    }
    children.length = 0
  }
  if (typeof ctx.effect === 'function') {
    ctx.effect(() => {
      startAll()
      return stopAll
    }, 'novabot: trae stack')
  } else {
    startAll()
    process.once('exit', stopAll)
  }
}
