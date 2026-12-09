import { createServer } from 'node:http'
import { readFileSync, existsSync } from 'node:fs'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

const HERE = dirname(fileURLToPath(import.meta.url))
const DEFAULTS = {
  listen: '127.0.0.1:9230',
  apiKey: 'novabot-trae-local',
  upstreamBaseUrl: 'http://127.0.0.1:9231/v1',
  upstreamApiKey: 'novabot-trae-gateway',
  model: 'traecode/DeepSeek-V4-Pro',
}

function loadConfig() {
  const p = join(HERE, 'config.json')
  if (!existsSync(p)) return { ...DEFAULTS }
  try {
    return { ...DEFAULTS, ...JSON.parse(readFileSync(p, 'utf8')) }
  } catch {
    return { ...DEFAULTS }
  }
}

function contentOf(m) {
  const c = m && m.content
  if (typeof c === 'string') return c
  if (Array.isArray(c)) return c.map(x => typeof x === 'string' ? x : x?.text || '').join('')
  return ''
}

function json(res, code, body) {
  res.writeHead(code, { 'Content-Type': 'application/json; charset=utf-8' })
  res.end(JSON.stringify(body))
}

async function readBody(req) {
  let size = 0
  const chunks = []
  for await (const chunk of req) {
    size += chunk.length
    if (size > 4 * 1024 * 1024) throw new Error('request too large')
    chunks.push(chunk)
  }
  return Buffer.concat(chunks).toString('utf8')
}

async function fetchUpstreamModels(cfg) {
  const r = await fetch(cfg.upstreamBaseUrl.replace(/\/+$/, '') + '/models', {
    headers: { ...(cfg.upstreamApiKey ? { Authorization: `Bearer ${cfg.upstreamApiKey}` } : {}) },
    signal: AbortSignal.timeout(15000),
  })
  if (!r.ok) throw new Error(`models HTTP ${r.status}`)
  return await r.json()
}

async function callUpstream(cfg, body) {
  const r = await fetch(cfg.upstreamBaseUrl.replace(/\/+$/, '') + '/chat/completions', {
    method: 'POST',
    headers: {
      'Content-Type': 'application/json',
      ...(cfg.upstreamApiKey ? { Authorization: `Bearer ${cfg.upstreamApiKey}` } : {}),
    },
    body: JSON.stringify(body),
    signal: AbortSignal.timeout(180000),
  })
  const text = await r.text()
  if (!r.ok) throw new Error(`upstream HTTP ${r.status}: ${text.slice(0, 300)}`)
  return JSON.parse(text)
}

export function createBridge(cfg = loadConfig()) {
  return createServer(async (req, res) => {
    try {
      const url = new URL(req.url || '/', 'http://localhost')
      if (req.method === 'GET' && (url.pathname === '/health' || url.pathname === '/v1/status')) {
        return json(res, 200, { ok: true, service: 'novabot-trae-bridge', upstream: cfg.upstreamBaseUrl })
      }
      if (req.method === 'GET' && url.pathname === '/v1/models') {
        try {
          const upstream = await fetchUpstreamModels(cfg)
          if (Array.isArray(upstream?.data) && upstream.data.length) return json(res, 200, upstream)
        } catch (e) {
          // 上游不可用时仍返回配置里的默认模型，避免设置面板直接空白。
          console.log('[novabot-trae-bridge] models fallback:', String(e?.message || e).slice(0, 120))
        }
        return json(res, 200, { object: 'list', data: [{ id: cfg.model || 'auto', object: 'model' }] })
      }
      if (req.method !== 'POST') return json(res, 405, { ok: false, error: 'method not allowed' })

      if (cfg.apiKey) {
        const auth = String(req.headers.authorization || '').replace(/^Bearer\s+/i, '')
        const platform = String(req.headers['x-platform-token'] || '')
        if (auth !== cfg.apiKey && platform !== cfg.apiKey) {
          return json(res, 401, { ok: false, error: 'unauthorized' })
        }
      }

      const raw = await readBody(req)
      const payload = JSON.parse(raw || '{}')
      if (url.pathname !== '/novabot/api/chat') {
        return json(res, 404, { ok: false, error: 'not found' })
      }

      const messages = []
      if (payload.system) messages.push({ role: 'system', content: String(payload.system) })
      for (const m of Array.isArray(payload.messages) ? payload.messages : []) {
        const role = ['system', 'user', 'assistant', 'tool'].includes(m?.role) ? m.role : 'user'
        messages.push({ role, content: contentOf(m) })
      }
      const model = String(payload?.model?.model || cfg.model || 'auto')
      const upstream = await callUpstream(cfg, {
        model,
        messages,
        stream: false,
        max_tokens: Number(payload.max_tokens || 800),
      })
      const choice = upstream?.choices?.[0]?.message || {}
      const reply = contentOf(choice)
      return json(res, 200, {
        ok: true,
        reply,
        session_id: String(payload.session_id || ''),
        usage: upstream?.usage || {},
      })
    } catch (e) {
      return json(res, 502, { ok: false, error: String(e?.message || e).slice(0, 500) })
    }
  })
}

const isMain = process.argv[1] && fileURLToPath(import.meta.url) === process.argv[1]
if (isMain) {
  const cfg = loadConfig()
  const [host, portText] = String(cfg.listen || DEFAULTS.listen).split(':')
  const port = Number(portText || 9230)
  createBridge(cfg).listen(port, host, () => {
    console.log(`[novabot-trae-bridge] http://${host}:${port} -> ${cfg.upstreamBaseUrl}`)
  })
}
