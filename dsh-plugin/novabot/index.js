/**
 * Novabot DSH 单插件（Host-only bundle）
 *
 * - POST /novabot/api/chat：用 DSH 当前模型给 Novabot 回复
 * - 每轮自动 recall / remember（走 Novabot /api/platform/*）
 * - 按 bot 建 DSH 工作区：Novabot·<顶部标签名字>
 *
 * 只 inject DSH 确认存在的服务：llm / webServer / log。
 * 不碰 systemPrompt / hooks / tools，避免组件激活时被服务注入卡住。
 */
import { randomUUID } from 'node:crypto'
import { execFile } from 'node:child_process'
import { existsSync, mkdirSync, readFileSync, writeFile, writeFileSync } from 'node:fs'
import { homedir } from 'node:os'
import { dirname, join } from 'node:path'
import { fileURLToPath } from 'node:url'

export const name = 'novabot'
export const inject = ['llm', 'webServer']

const HERE = dirname(fileURLToPath(import.meta.url))
let ACTIVE_CFG = null
const DEFAULTS = {
  endpoint: 'http://127.0.0.1:19100',
  platformToken: '',
  token: '',
  accountId: '',
  botName: '',
  workspaceRoot: '',
  sharedWorkspace: false,
  agentPreset: '',
  model: { provider: '', model: '' },
}

function loadConfig() {
  const p = join(HERE, 'config.json')
  if (!existsSync(p)) return { ...DEFAULTS }
  try {
    const raw = JSON.parse(readFileSync(p, 'utf8'))
    return { ...DEFAULTS, ...raw, model: { ...DEFAULTS.model, ...(raw.model || {}) } }
  } catch {
    return { ...DEFAULTS }
  }
}

async function callNovabot(cfg, path, body, timeoutMs = 6000) {
  const ctl = new AbortController()
  const timer = setTimeout(() => ctl.abort(), timeoutMs)
  const headers = { 'Content-Type': 'application/json' }
  if (cfg.platformToken) headers['X-Platform-Token'] = cfg.platformToken
  try {
    const r = await fetch(cfg.endpoint.replace(/\/+$/, '') + path, {
      method: 'POST', headers, body: JSON.stringify(body), signal: ctl.signal,
    })
    if (!r.ok) return { ok: false, error: `HTTP ${r.status}` }
    return await r.json()
  } catch (e) {
    return { ok: false, error: String(e?.message || e) }
  } finally {
    clearTimeout(timer)
  }
}

function contentOf(m) {
  const c = m && m.content
  if (typeof c === 'string') return c
  if (Array.isArray(c)) return c.map((x) => (typeof x === 'string' ? x : x?.text || '')).join('')
  return ''
}

function lastUser(messages) {
  for (let i = messages.length - 1; i >= 0; i -= 1) {
    if (messages[i]?.role === 'user') return contentOf(messages[i])
  }
  return ''
}

function safeName(value) {
  return String(value || 'bot').replace(/[\\/:*?"<>|]+/g, '_').slice(0, 60) || 'bot'
}

async function ensureWorkspace(ctx, cfg, payload) {
  const reg = ctx.get?.('workspaceRegistry')
  if (!reg || typeof reg.create !== 'function') return null
  const botName = String(payload.bot_name || cfg.botName || 'Bot').trim() || 'Bot'
  const key = String(payload.account_id || botName)
  const root = String(cfg.workspaceRoot || '').trim() || join(homedir(), 'Novabot', 'workspaces')
  const shared = Boolean(cfg.sharedWorkspace) && root
  const dir = shared ? root : join(root, safeName(key))
  mkdirSync(dir, { recursive: true })
  const title = shared ? 'Novabot·共享工作区' : `Novabot·${botName}`
  const norm = (p) => String(p || '').replace(/[\\/]+$/, '').toLowerCase()
  let ws = null
  try { ws = (reg.list?.() || []).find((w) => norm(w.path) === norm(dir)) || null } catch {}
  if (!ws) {
    ws = await reg.create(dir, title)
    console.info(`建立 DSH 工作区「${title}」：${dir}`)
  } else if (ws.title !== title && typeof reg.rename === 'function') {
    try { await reg.rename(ws.id, title) } catch (e) { console.warn(`工作区改名失败：${e?.message || e}`) }
  }
  return ws
}

let _SESSION_MAP_CACHE = null
let _SESSION_SAVE_TIMER = null

function sessionMapFile() {
  return join(HERE, 'sessions.json')
}

function loadSessionMap() {
  if (_SESSION_MAP_CACHE) return _SESSION_MAP_CACHE
  try { _SESSION_MAP_CACHE = JSON.parse(readFileSync(sessionMapFile(), 'utf8')) } catch { _SESSION_MAP_CACHE = {} }
  return _SESSION_MAP_CACHE
}

function saveSessionMap(map) {
  _SESSION_MAP_CACHE = map
  if (_SESSION_SAVE_TIMER) clearTimeout(_SESSION_SAVE_TIMER)
  _SESSION_SAVE_TIMER = setTimeout(() => {
    _SESSION_SAVE_TIMER = null
    try { writeFile(sessionMapFile(), JSON.stringify(_SESSION_MAP_CACHE, null, 2), 'utf8', () => {}) } catch (e) { console.warn(`保存 DSH 会话映射失败：${e?.message || e}`) }
  }, 250)
  if (typeof _SESSION_SAVE_TIMER?.unref === 'function') _SESSION_SAVE_TIMER.unref()
}

function sessionTitle(payload, botName) {
  const sid = String(payload.session_id || 'chat')
  let tail = sid
  if (sid.startsWith('private:')) tail = `私聊 ${sid.slice(8)}`
  else if (sid.startsWith('group:')) tail = `群 ${sid.slice(6)}`
  else if (sid.startsWith('internal:')) tail = `内部 ${sid.slice(9)}`
  return `Novabot·${botName} · ${tail}`
}

function sessionPolicy(payload) {
  const policy = payload?.session_policy || {}
  return {
    compactTurns: Math.max(0, Number(policy.compact_turns) || 0),
    rotateTurns: Math.max(0, Number(policy.rotate_turns) || 0),
  }
}

function sessionMapKey(payload, cfg) {
  return `${payload.account_id || cfg.accountId || 'bot'}:${payload.session_id || 'chat'}`
}

async function applySessionSelection(ctl, sessionId, sel) {
  if (!ctl || typeof ctl.selectModel !== 'function' || !sel?.provider || !sel?.model) return;
  try {
    await ctl.selectModel({
      sessionId,
      provider: String(sel.provider),
      model: String(sel.model),
      ...(sel.reasoningEffort ? { reasoningEffort: String(sel.reasoningEffort) } : {}),
    });
  } catch (e) {
    console.warn(`DSH 会话模型/挡位设置失败：${e?.message || e}`);
  }
}

async function ensureSession(ctx, cfg, payload, ws, sel, forceNew = false) {
  const ctl = ctx.get?.('sessionController')
  if (!ctl || typeof ctl.create !== 'function' || !ws?.id) return null
  const key = sessionMapKey(payload, cfg)
  const map = loadSessionMap()
  const entry = map[key] || {}
  const policy = sessionPolicy(payload)
  const old = entry.sessionId
  const rotate = Boolean(old) && policy.rotateTurns > 0 && Number(entry.turns || 0) >= policy.rotateTurns
  if (rotate) console.info(`DSH 会话轮数到 ${policy.rotateTurns}，切换新会话：${key}`)
  if (old && !rotate && !forceNew) {
    try {
      const r = await ctl.resolveAgent(old)
      if (r?.agent) {
        await applySessionSelection(ctl, String(old), sel)
        return { agent: r.agent, sessionId: String(old), isNew: false, key }
      }
    } catch (e) { console.warn(`恢复 DSH 会话失败，换新的：${e?.message || e}`) }
  }
  const agentOptions = (sel?.provider && sel?.model)
    ? { provider: String(sel.provider), model: String(sel.model), ...(sel.reasoningEffort ? { reasoningEffort: String(sel.reasoningEffort) } : {}) }
    : null
  const created = await ctl.create({
    workspaceId: ws.id,
    ...(cfg.agentPreset ? { agentPreset: cfg.agentPreset } : {}),
    ...(agentOptions ? { agentOptions } : {}),
  })
  const sid = String(created.sessionId || '')
  if (!sid) return null
  const botName = String(payload.bot_name || cfg.botName || 'Bot').trim() || 'Bot'
  try { if (typeof ctl.rename === 'function') await ctl.rename({ sessionId: sid, title: sessionTitle(payload, botName) }) } catch (e) { console.warn(`DSH 会话改名失败：${e?.message || e}`) }
  const r = await ctl.resolveAgent(sid)
  if (!r?.agent) return null
  await applySessionSelection(ctl, sid, sel)
  map[key] = {
    sessionId: sid, title: sessionTitle(payload, botName),
    turns: 0, turnsSinceCompact: 0, createdAt: Date.now(), updatedAt: Date.now(),
  }
  saveSessionMap(map)
  return { agent: r.agent, sessionId: sid, isNew: true, key }
}

function invalidateSession(payload, cfg) {
  try {
    const key = sessionMapKey(payload, cfg)
    const map = loadSessionMap()
    if (map[key]) {
      delete map[key]
      saveSessionMap(map)
      console.warn(`DSH 会话映射已清除，下次请求建新会话：${key}`)
    }
  } catch (e) {
    console.warn(`清除 DSH 会话映射失败：${e?.message || e}`)
  }
}

function isSessionError(error) {
  const text = String(error?.message || error || '').toLowerCase()
  return ['session', '会话', 'archiv', '归档', 'not found', '不存在', 'closed',
          '已关闭', 'disposed', 'invalid', '无效', 'blocked'].some((x) => text.includes(x))
}

function bumpSessionTurns(payload, session) {
  if (!session?.key) return
  const map = loadSessionMap()
  const entry = map[session.key]
  if (!entry) return
  entry.turns = Number(entry.turns || 0) + 1
  entry.turnsSinceCompact = Number(entry.turnsSinceCompact || 0) + 1
  entry.updatedAt = Date.now()
  saveSessionMap(map)
}

async function maybeCompact(ctx, payload, session) {
  const policy = sessionPolicy(payload)
  if (!session?.key || policy.compactTurns <= 0) return
  const map = loadSessionMap()
  const entry = map[session.key]
  if (!entry || Number(entry.turnsSinceCompact || 0) < policy.compactTurns) return
  const lastTry = Number(entry.lastCompactAttempt || 0)
  if (Date.now() - lastTry < 60_000) return
  const compaction = ctx.get?.('compaction')
  if (!compaction || typeof compaction.compactNow !== 'function') {
    console.warn('DSH 没有 compaction 服务，跳过自动压缩（仍会按轮数切换会话）')
    return
  }
  entry.lastCompactAttempt = Date.now()
  saveSessionMap(map)
  try {
    const controller = new AbortController()
    const result = await compaction.compactNow(session.agent, controller.signal, `novabot-${Date.now()}`)
    entry.turnsSinceCompact = 0
    entry.lastCompactAt = Date.now()
    saveSessionMap(map)
    console.info(`DSH 会话已自动压缩：${session.key}${result ? `（${result.shadowedTokenCount} tokens）` : ''}`)
  } catch (e) {
    console.warn(`DSH 自动压缩失败，下轮再试：${e?.message || e}`)
  }
}

function messageOf(role, text, source) {
  return { id: randomUUID(), role, content: [{ type: 'text', text }], source }
}

async function mirrorTurn(ctx, session, payload, out, sel) {
  if (!session?.agent?.session || !out.trim()) return
  try {
    const sess = session.agent.session
    const events = typeof sess.snapshotEvents === 'function' ? sess.snapshotEvents() : []
    let lastTurn = 0
    for (const e of events) {
      if (e?.type === 'turn/start' && Number(e.data?.turn) > lastTurn) lastTurn = Number(e.data.turn)
    }
    const turn = lastTurn + 1
    const userText = lastUser((Array.isArray(payload.messages) ? payload.messages : [])) || ''
    const user = messageOf('user', userText, { kind: 'novabot', speaker: { role: 'none' } })
    const assistant = messageOf('assistant', out.trim(), {
      kind: 'model', provider: sel.provider, model: sel.model,
    })
    sess.append('turn/start', { turn })
    sess.append('step/start', { turn, step: 1 })
    sess.append('user/message', user, { surfaceOp: 'append' })
    sess.append('assistant/message', { turn, step: 1, message: assistant, stream: [] })
    sess.append('step/end', { turn, step: 1 })
    sess.append('turn/end', { turn, reason: { kind: 'completed' } })
    const sessions = ctx.get?.('sessions')
    if (sessions && typeof sessions.flush === 'function') await sessions.flush(sess)
    console.info(`DSH 会话已记录：${session.sessionId}`)
  } catch (e) {
    console.warn(`DSH 会话记录失败（不影响聊天）：${e?.message || e}`)
  }
}

function json(res, status, body) {
  try {
    res.writeHead(status, { 'content-type': 'application/json; charset=utf-8' })
    res.end(JSON.stringify(body))
  } catch {}
}

async function readBody(req) {
  let text = ''
  try {
    for await (const chunk of req) text += chunk
  } catch {}
  try { return JSON.parse(text || '{}') } catch { return {} }
}

function authOk(req, cfg) {
  if (!cfg.token) return true
  const auth = String(req.headers.authorization || '')
  const token = String(req.headers['x-platform-token'] || '')
  return auth === `Bearer ${cfg.token}` || token === cfg.token
}

const TURN_WAITERS = new Map()
const SESSION_ROUTES = new Map()
const SESSION_CONTEXTS = new Map()
const SESSION_LOCKS = new Map()
const SESSION_POLICIES = new Map()
const APPROVAL_PERMISSIONS = new Map()
const ACTIVE_BY_NB = new Map()

function assistantText(message, allowToolCall = false) {
  if (!message || !Array.isArray(message.content)) return ''
  if (!allowToolCall && message.content.some((b) => b && (b.type === 'tool-call' || b.type === 'tool_use'))) return ''
  return message.content
    .filter((b) => b && b.type === 'text' && typeof b.text === 'string')
    .map((b) => b.text).join('\n').trim()
}

function postProgress(progress, payload) {
  fetch(progress.url, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      token: progress.token,
      turn_id: progress.turn_id,
      ...payload,
    }),
  }).catch(() => {})
}

function sendToolProgress(progress, event) {
  if (!progress?.url || !progress?.token) return
  const type = String(event?.type || '')
  if (!['tool/call', 'tool/start', 'tool/result', 'tool/end'].includes(type)) return
  const data = event?.data || {}
  const tool = String(data.name || data.tool?.name || data.call?.name || '')
  postProgress(progress, { type, tool })
}

function sendAssistantProgress(progress, event) {
  if (!progress?.url || !progress?.token) return
  if (String(event?.type || '') !== 'assistant/message') return
  const message = event?.data?.message
  const blocks = Array.isArray(message?.content) ? message.content : []
  // 只转发“带工具调用的中间说明”，不把最终回答提前发出去，也不发原始 reasoning
  const hasTool = blocks.some((b) => b && (b.type === 'tool-call' || b.type === 'tool_use'))
  if (!hasTool) return
  const text = blocks.filter((b) => b?.type === 'text').map((b) => b.text || '').join('\n').trim()
  if (!text) return
  postProgress(progress, { type: 'assistant/commentary', text: text.slice(0, 240) })
}

function forwardLateReply(key, event) {
  const route = SESSION_ROUTES.get(key)
  if (!route?.timedOut) return
  if (event?.type !== 'assistant/message') return
  const text = assistantText(event?.data?.message)
  if (!text) return
  const body = text.trim()
  console.info(`DSH 超时后收到回复：${route.chatId || '-'}（${body.length} 字）`)
  if (!body || body === route.forwardedText) return
  route.forwardedText = body
  // 超时后不再 cancel DSH 回合，因此后续每一条 DSH 回复都继续回传，
  // 不把 timedOut 置回 false，否则只有第一条能发出去。
  if (!ACTIVE_CFG) return
  callNovabot(ACTIVE_CFG, '/api/platform/agent_message', {
    platform: 'dsh', session_id: route.chatId, account_id: route.accountId, text: body,
  }, 20000).then((r) => {
    if (!r?.ok) console.warn(`后台任务结果回传失败：${r?.error || 'unknown'}`)
    else console.info(`后台任务结果已回传 QQ：${route.chatId || '-'}`)
  }).catch(() => {})
}

function startLateWatcher(agent, route, startIndex) {
  if (!agent?.session || typeof agent.session.snapshotEvents !== 'function') return
  if (!route.lateSeen) route.lateSeen = new Set()
  const started = Date.now()
  const timer = setInterval(() => {
    if (!ACTIVE_CFG || Date.now() - started > 30 * 60 * 1000) {
      clearInterval(timer)
      return
    }
    let events = []
    try { events = agent.session.snapshotEvents() || [] } catch (e) { return }
    for (let i = startIndex; i < events.length; i++) {
      const ev = events[i]
      if (ev?.type !== 'assistant/message') continue
      const text = assistantText(ev?.data?.message)
      const body = String(text || '').trim()
      if (!body || route.lateSeen.has(body)) continue
      route.lateSeen.add(body)
      callNovabot(ACTIVE_CFG, '/api/platform/agent_message', {
        platform: 'dsh', session_id: route.chatId, account_id: route.accountId, text: body,
      }, 20000).then((r) => {
        if (!r?.ok) console.warn(`后台任务结果回传失败：${r?.error || 'unknown'}`)
        else console.info(`后台任务结果已回传 QQ：${route.chatId || '-'}`)
      }).catch(() => {})
    }
    if (events.slice(startIndex).some((e) => e?.type === 'turn/end')) clearInterval(timer)
  }, 2000)
  route.lateTimer = timer
}

function onSessionEvent(session, event) {
  if (!session || !event) return
  const key = String(session.id || '')
  const waiter = TURN_WAITERS.get(key)
  if (!waiter) { forwardLateReply(key, event); return }
  const pushLine = (line) => {
    const text = String(line || '').trim()
    if (text && waiter.lines[waiter.lines.length - 1] !== text) {
      waiter.lines.push(text.slice(0, 400))
      waiter.lines = waiter.lines.slice(-12)
    }
  }
  sendToolProgress(waiter.progress, event)
  sendAssistantProgress(waiter.progress, event)
  if (event.type === 'tool/call' || event.type === 'tool/start') {
    waiter.tools.calls += 1
    const data = event.data || {}
    waiter.lastTool = String(data.name || data.tool?.name || data.call?.name || waiter.lastTool || '')
    const args = data.arguments || data.args || data.input || {}
    let argText = ''
    try { argText = typeof args === 'string' ? args : Object.keys(args || {}).slice(0, 4).join(', ') } catch {}
    pushLine(`调用工具 ${waiter.lastTool || 'unknown'}${argText ? `（${argText}）` : ''}`)
    return
  }
  if (event.type === 'tool/result' || event.type === 'tool/end') {
    waiter.tools.results += 1
    const failed = Boolean(event.data?.isError || event.data?.error || event.data?.result?.isError || event.data?.result?.error)
    if (failed) waiter.tools.errors += 1
    const name = String(event.data?.name || waiter.lastTool || '工具')
    let doneText = ''
    try {
      const out = event.data?.result?.content || event.data?.result || event.data?.output
      doneText = typeof out === 'string' ? out : JSON.stringify(out || '')
    } catch {}
    pushLine(`${name} ${failed ? '失败' : '完成'}${doneText ? `：${doneText.slice(0, 100)}` : ''}`)
    return
  }
  if (event.type === 'turn/start') {
    if (waiter.turn == null) {
      waiter.turn = Number(event.data?.turn)
      waiter.started = true
    }
    return
  }
  if (event.type === 'assistant/message') {
    const turn = Number(event.data?.turn)
    if (waiter.turn == null || waiter.turn === turn) waiter.text = assistantText(event.data?.message) || waiter.text
    return
  }
  if (event.type === 'turn/end') {
    const turn = Number(event.data?.turn)
    if (waiter.turn != null && turn !== waiter.turn) return
    const done = event.data?.reason?.kind === 'completed'
    TURN_WAITERS.delete(key)
    clearTimeout(waiter.timer)
    if (done) waiter.resolve({ text: waiter.text || '', tools: waiter.tools, notes: waiter.lines, timed_out: false })
    else {
      const detail = String(event.data?.reason?.error?.message || event.data?.reason?.failure?.message || event.data?.reason?.kind || '')
      waiter.error = `DSH 这一轮没有正常结束${detail ? `：${detail.slice(0, 160)}` : ''}`
      waiter.resolve({ text: waiter.text || '', tools: waiter.tools, notes: waiter.lines, error: waiter.error, timed_out: false })
    }
  }
}

function withSessionLock(key, fn) {
  const prev = SESSION_LOCKS.get(key) || Promise.resolve()
  const next = prev.then(fn, fn)
  SESSION_LOCKS.set(key, next.finally(() => {
    if (SESSION_LOCKS.get(key) === next) SESSION_LOCKS.delete(key)
  }))
  return next
}

function installSystemContext(agent, system) {
  const key = String(agent?.session?.id || agent?.id || '')
  if (!key || !system) return false
  const prior = SESSION_CONTEXTS.get(key)
  if (prior) { prior.system = system; return true }
  try {
    const disposer = agent.ctx?.systemPrompt?.context?.({
      name: 'novabot-context',
      order: 900,
      text: () => {
        const state = SESSION_CONTEXTS.get(key)
        return state?.system || ''
      },
    })
    SESSION_CONTEXTS.set(key, { system, disposer })
    return true
  } catch (e) {
    console.warn(`Novabot 会话上下文注入失败：${e?.message || e}`)
    return false
  }
}

const TOOL_GROUPS = {
  read: ['read', 'read_file', 'view_file', 'cat', 'glob', 'grep', 'ls', 'list_dir', 'find'],
  write: ['write', 'write_file', 'create_file', 'edit', 'edit_file', 'apply_patch', 'str_replace'],
  delete: ['delete', 'delete_file', 'remove', 'rm', 'move_file', 'mv'],
  shell: ['bash', 'shell', 'exec', 'run_command', 'terminal', 'powershell', 'pwsh', 'cmd', 'run'],
}

function deniedToolsFor(permissions) {
  const p = permissions && typeof permissions === 'object'
    ? permissions
    : { read: true, write: false, delete: false, shell: false }
  // QQ 没有交互式回答入口；这类工具会一直等到超时。
  const deny = ['ask_user_question']
  for (const [cap, names] of Object.entries(TOOL_GROUPS)) {
    if (!p[cap]) deny.push(...names)
  }
  // DSH 的 delete 没有独立工具；没有 shell 权限或 delete 权限时都禁用 pwsh
  if (!p.shell || !p.delete) deny.push('pwsh')
  return [...new Set(deny)]
}

function applyToolPolicy(agent, permissions) {
  const sessionId = String(agent?.session?.id || agent?.id || '')
  if (!sessionId || !agent?.ctx?.tools?.restrict) return
  const deny = deniedToolsFor(permissions)
  const key = sessionId
  const prior = SESSION_POLICIES.get(key)
  if (prior && prior.signature === deny.join(',')) return
  if (!deny.length) {
    try { if (prior?.dispose) prior.dispose() } catch (e) {}
    SESSION_POLICIES.delete(key)
    return
  }
  try {
    if (prior?.dispose) {
      try { prior.dispose() } catch (e) {}
    }
    const dispose = agent.ctx.tools.restrict({ deny })
    SESSION_POLICIES.set(key, { signature: deny.join(','), dispose })
  } catch (e) {
    console.warn(`Novabot 工具权限应用失败：${e?.message || e}`)
  }
}

async function runAgentTurn(ctx, cfg, payload, ws, system, userText, forceNew = false, enableTimeout = true, sel = null) {
  const dshSession = await ensureSession(ctx, cfg, payload, ws, sel, forceNew)
  if (!dshSession?.agent) throw new Error('DSH 会话没有可用 agent')
  await maybeCompact(ctx, payload, dshSession)
  const agent = dshSession.agent
  applyToolPolicy(agent, payload.permissions)
  const key = String(agent.session?.id || dshSession.sessionId)
  const nbKey = sessionMapKey(payload, cfg)
  SESSION_ROUTES.set(key, {
    accountId: String(payload.account_id || cfg.accountId || ''),
    chatId: String(payload.session_id || ''),
    timedOut: false,
    forwardedText: '',
  })
  APPROVAL_PERMISSIONS.set(key, {
    caps: payload.permissions || null,
    policy: payload.approval_policy || null,
  })
  ACTIVE_BY_NB.set(nbKey, agent)
  const injected = installSystemContext(agent, system)
  return withSessionLock(key, () => new Promise((resolve, reject) => {
    const waiter = { turn: null, text: '', started: false, resolve, reject, error: '', timer: null, lastTool: '', tools: { calls: 0, results: 0, errors: 0 }, progress: payload.progress || null, lines: [] }
    const timeoutSec = Math.max(10, Math.min(3600, Number(payload.agent_timeout_sec) || Math.round((Number(cfg.agentTimeoutMs) || 600_000) / 1000)))
    if (enableTimeout) waiter.timer = setTimeout(() => {
      TURN_WAITERS.delete(key)
      // 超时只回一段状态，不取消 DSH 回合。
      // 后台继续跑，完成后由 forwardLateReply 把 DSH 自己生成的回复发回 QQ。
      waiter.error = ''
      const route = SESSION_ROUTES.get(key)
      if (route) {
        route.timedOut = true
        let base = 0
        try { base = (agent.session?.snapshotEvents?.() || []).length } catch (e) {}
        startLateWatcher(agent, route, base)
      }
      const minutes = Math.max(1, Math.round(timeoutSec / 60))
      waiter.resolve({
        text: `这个任务超过 ${minutes} 分钟了，后台继续跑；完成后我把结果发给你。`,
        tools: waiter.tools,
        notes: waiter.lines,
        timed_out: true,
      })
    }, timeoutSec * 1000)
    TURN_WAITERS.set(key, waiter)
    const content = injected
      ? userText
      : `【Novabot 规则】\n${system || ''}\n\n【当前消息】\n${userText}`
    const message = {
      id: randomUUID(), role: 'user',
      content: [{ type: 'text', text: content }],
      source: { kind: 'novabot', speaker: { role: 'none' } },
    }
    try {
      agent.followup(message)
    } catch (e) {
      TURN_WAITERS.delete(key)
      clearTimeout(waiter.timer)
      waiter.error = String(e?.message || e)
      waiter.resolve({ text: waiter.text || '', tools: waiter.tools, notes: waiter.lines, error: waiter.error, timed_out: false })
    }
  })).finally(() => ACTIVE_BY_NB.delete(nbKey))
}

function agyReplyMapPath() {
  return join(HERE, 'antigravity_reply_sessions.json')
}

function loadAgyReplyMap() {
  try { return JSON.parse(readFileSync(agyReplyMapPath(), 'utf8')) } catch { return {} }
}

function saveAgyReplyMap(data) {
  try { writeFileSync(agyReplyMapPath(), JSON.stringify(data, null, 2), 'utf8') } catch {}
}

function agyReplyKey(payload) {
  return `${payload.account_id || 'bot'}:${payload.session_id || 'chat'}`
}

function agyFullModel(payload) {
  const model = String(payload.antigravity_model || 'gemini-4-neon').trim()
  const effort = String(payload.antigravity_effort || 'low').trim()
  if (!effort) return model
  const levels = ['low', 'medium', 'high', 'xhigh']
  if (levels.some((x) => model.endsWith(`-${x}`))) return model
  return `${model}-${effort}`
}

function antigravityFinalReply(payload, system, dshOut, workspace, userText, notes) {
  return new Promise((resolve) => {
    if (!payload?.antigravity_reply || !String(dshOut || '').trim()) return resolve(dshOut)
    const defaultAgy = process.platform === 'win32' ? 'agy.exe' : 'agy'
    const command = String(payload.antigravity_command || join(homedir(), '.gemini', 'bin', defaultAgy))
    const appDataDir = String(payload.antigravity_app_data_dir || 'antigravity')
    const key = agyReplyKey(payload)
    const sessions = loadAgyReplyMap()
    const conversation = String(sessions[key] || '')
    const title = `Novabot·${payload.bot_name || payload.account_id || 'bot'} · ${String(payload.session_id || '').startsWith('private:') ? `私聊 ${String(payload.session_id).slice(8)}` : (String(payload.session_id || '').startsWith('group:') ? `群 ${String(payload.session_id).slice(6)}` : '最终回复')}`
    const toolNotes = (Array.isArray(notes) ? notes : []).map((x) => String(x || '')).filter(Boolean).join('\n')
    const resultBlock = toolNotes
      ? `【DSH 本轮工具结果】\n${toolNotes.slice(-12000)}`
      : '【DSH 本轮没有调用工具，直接根据用户消息回复】'
    const prompt = conversation
      ? [
          '你是聊天回复生成器。不要复述或改写任何 DSH 原文，只根据事实自己生成回复。',
          '不调用工具，不解释，只输出要发给对方的聊天文本。',
          '沿用本会话已建立的人格、语气和称呼。',
          `【用户消息】\n${String(userText || '').slice(-4000)}`,
          resultBlock,
          '只输出最终聊天回复。',
        ].join('\n')
      : [
          `【${title}】`,
          '严格沿用下面的人格、语气和称呼。',
          '【人格与规则】',
          String(system || '').slice(-12000),
          `【用户消息】\n${String(userText || '').slice(-4000)}`,
          resultBlock,
          '只输出最终聊天回复。',
        ].join('\n')
    const args = [
      '--app_data_dir', appDataDir,
      '--model', agyFullModel(payload),
      '--output-format', 'json',
      `--print=${prompt.slice(0, 20000)}`,
    ]
    if (conversation) args.push('--conversation', conversation)
    const env = { ...process.env }
    if (payload.antigravity_proxy) {
      env.HTTPS_PROXY = String(payload.antigravity_proxy)
      env.HTTP_PROXY = String(payload.antigravity_proxy)
    }
    const timeout = Math.max(10, Math.min(1800, Number(payload.antigravity_timeout_sec) || 180)) * 1000
    execFile(command, args, {
      timeout, maxBuffer: 20 * 1024 * 1024, windowsHide: true, env,
      cwd: String(workspace || payload.antigravity_workspace || process.cwd()),
    }, (err, stdout, stderr) => {
      if (err) {
        console.warn(`反重力最终回复失败，回退 DSH：${String(err.message || err).slice(0, 200)}`)
        return resolve(dshOut)
      }
      let data = {}
      for (const line of String(stdout || '').trim().split(/\r?\n/).reverse()) {
        if (!line.trim().startsWith('{')) continue
        try { data = JSON.parse(line); break } catch {}
      }
      const text = String(data.response || '').trim()
      if (!text) {
        console.warn(`反重力最终回复为空，回退 DSH：${String(stderr || '').slice(0, 160)}`)
        return resolve(dshOut)
      }
      const nextId = String(data.conversation_id || conversation || '').trim()
      if (nextId) {
        const current = loadAgyReplyMap()
        current[key] = nextId
        saveAgyReplyMap(current)
      }
      resolve(text)
    })
  })
}

async function askDsh(ctx, cfg, payload) {
  if (payload.steer) {
    const agent = ACTIVE_BY_NB.get(sessionMapKey(payload, cfg))
    if (!agent) return { reply: '', tools: { calls: 0, results: 0, errors: 0 }, accepted: false, busy: false }
    try {
      const text = lastUser((Array.isArray(payload.messages) ? payload.messages : []).map((m) => ({
        role: m?.role, content: contentOf(m),
      }))) || String(payload.text || '')
      const message = {
        id: randomUUID(), role: 'user',
        content: [{ type: 'text', text }],
        source: { kind: 'novabot', speaker: { role: 'none' } },
      }
      agent.steer(message)
      return { reply: '', tools: { calls: 0, results: 0, errors: 0 }, accepted: true, busy: true }
    } catch (e) {
      return { reply: '', tools: { calls: 0, results: 0, errors: 0 }, accepted: false, busy: true, error: String(e?.message || e) }
    }
  }
  const stateless = Boolean(payload.stateless)
  let ws = null
  if (!stateless) {
    try { ws = await ensureWorkspace(ctx, cfg, payload) } catch (e) { console.warn(`DSH 工作区没建起来：${e?.message || e}`) }
  }

  const llm = ctx.llm
  if (!llm || typeof llm.stream !== 'function') throw new Error('DSH 没有 llm 服务')
  const modelSvc = ctx.get?.('agentDefaultModel')
  const defaultSel = modelSvc && typeof modelSvc.currentSelection === 'function' ? modelSvc.currentSelection() : null
  let sel = null
  if (payload.model?.model) {
    sel = {
      ...(defaultSel || {}),
      ...(payload.model.provider ? { provider: String(payload.model.provider) } : {}),
      model: String(payload.model.model),
      ...(payload.model.reasoningEffort ? { reasoningEffort: (['low', 'high', 'max'].includes(String(payload.model.reasoningEffort)) ? String(payload.model.reasoningEffort) : 'low') } : {}),
    }
  } else if (cfg.model?.provider && cfg.model?.model) sel = cfg.model
  else sel = defaultSel
  if (!sel?.provider || !sel?.model) throw new Error('拿不到 DSH 默认模型')

  let dshSession = null
  if (!stateless) {
    try { dshSession = await ensureSession(ctx, cfg, payload, ws, sel) } catch (e) { console.warn(`DSH 会话没建起来：${e?.message || e}`) }
  }

  const messages = (Array.isArray(payload.messages) ? payload.messages : [])
    .filter((m) => m && (m.role === 'user' || m.role === 'assistant'))
    .map((m) => ({
      role: m.role,
      id: randomUUID(),
      content: [{ type: 'text', text: contentOf(m) }],
      source: { kind: 'novabot', speaker: { role: 'none' } },
    }))
  if (!messages.length) throw new Error('没有 messages')

  const userText = lastUser(messages)
  const sessionId = String(payload.session_id || '')
  let system = String(payload.system || '')
  // 最近聊天也随请求带一份：压缩后或会话丢失时仍能接上最近的话。
  // 条数直接复用会话的 compact_turns 设置（不额外新增参数）。
  if (!stateless && messages.length > 1) {
    const rawRecent = payload.recent_context_messages
    const recentLimit = rawRecent === undefined
      ? 10
      : Math.max(0, Math.min(40, Number(rawRecent) || 0))
    if (recentLimit > 0) {
      const recent = messages.slice(0, -1).slice(-recentLimit)
      if (recent.length) {
        const lines = recent.map((m) => {
          const who = m.role === 'assistant' ? '我' : '对方'
          return `${who}：${contentOf(m).slice(0, 500)}`
        })
        system = `【最近聊天】\n${lines.join('\n')}\n\n${system}`
      }
    }
  }
  if (userText && !stateless) {
    const r = await callNovabot(cfg, '/api/platform/recall', {
      platform: 'dsh', session_id: sessionId, sender: payload.sender || 'dsh',
      text: userText, account_id: payload.account_id || cfg.accountId, max_chars: 300,
    })
    if (r.ok && r.memory) system = `【记忆】\n${r.memory}\n\n${system}`
  }
  if (!stateless && payload.permissions?.web !== false && (String(sessionId).startsWith('private:') || String(sessionId).startsWith('group:'))) {
    const epBase = cfg.endpoint.replace(/\/+$/, '')
    const accForRes = String(payload.account_id || cfg.accountId || '')
    const senderForRes = String(payload.sender || '')
    system = `${system}\n\n【网络资源搜索与后台分发】\n` +
      `当用户需要你搜网上的图片、视频、文件或链接并发送到当前 QQ 时，可调用：\n` +
      `- POST ${epBase}/api/resources/search {"query":"关键词","kind":"web|image|video|file","limit":6}\n` +
      `- POST ${epBase}/api/resources/fetch {"url":"公开URL","chat_id":"${sessionId}","account_id":"${accForRes}","sender_qq":"${senderForRes}","kind":"auto","title":"标题"}\n` +
      `- POST ${epBase}/api/resources/watch {"url":"视频链接","question":"用户问题","chat_id":"${sessionId}","account_id":"${accForRes}","sender_qq":"${senderForRes}"}（仅在被唤醒且用户明确要求看视频或总结视频时调用）\n` +
      `提交后立刻回复已开始后台下载即可（图片<=5MB/视频<=20MB直发，大文件走文件传输模块不占会话，群友超50MB自动改发链接）。`
  }

  let out = ''
  let notes = []
  let tools = { calls: 0, results: 0, errors: 0 }
  const useAgent = Boolean(dshSession?.agent && userText)
  if (useAgent) {
    const mode = ['off', 'manual', 'auto'].includes(String(payload.long_task_mode))
      ? String(payload.long_task_mode) : 'manual'
    const maxRounds = Math.max(1, Math.min(10, Number(payload.long_task_max_rounds) || 3))
    let turn
    let round = 0
    while (true) {
      round += 1
      const text = round === 1 ? userText : '继续上一段任务，从上次中断处接着做，不要重复已经完成的步骤。'
      try {
        turn = await runAgentTurn(ctx, cfg, payload, ws, system, text, false, mode !== 'off', sel)
        if (turn.error) throw new Error(turn.error)
      } catch (e) {
        if (!isSessionError(e)) throw e
        console.warn(`DSH 会话不可用，切换新会话重试：${e?.message || e}`)
        invalidateSession(payload, cfg)
        turn = await runAgentTurn(ctx, cfg, payload, ws, system, text, true, mode !== 'off', sel)
        if (turn.error) throw new Error(turn.error)
      }
      if (!turn.timed_out || mode !== 'auto' || round >= maxRounds) break
      // 本轮已取消；等 agent 真正空闲后自动开下一轮同一会话。
      try {
        await Promise.race([
          dshSession.agent.whenIdle?.(),
          new Promise((resolve) => setTimeout(resolve, 1500)),
        ])
      } catch {}
    }
    out = turn.text
    if (mode === 'auto' && round > 1 && turn.timed_out) out += `\n（已自动跑 ${round} 轮，达到轮次上限，可以让我继续下一段）`
    tools = turn.tools || tools
    notes = Array.isArray(turn.notes) ? turn.notes : notes
    bumpSessionTurns(payload, dshSession)
  } else {
    for await (const chunk of llm.stream({
      provider: sel.provider,
      model: sel.model,
      system,
      messages,
      maxTokens: Number(payload.max_tokens) || 600,
      temperature: payload.temperature == null ? 0.3 : Number(payload.temperature),
    })) {
      if (!chunk) continue
      if (chunk.type === 'text-delta') out += chunk.text
      if (chunk.type === 'finish' && chunk.reason?.kind === 'error') {
        const f = chunk.reason.failure || {}
        throw new Error(f.message || f.code || '模型报错')
      }
    }
    await mirrorTurn(ctx, dshSession, payload, out, sel)
  }

  if (payload.antigravity_reply && (out.trim() || notes.length)) {
    out = await antigravityFinalReply(payload, system, out, ws?.path, userText, notes)
  }
  if (userText && !stateless) {
    callNovabot(cfg, '/api/platform/remember', {
      platform: 'dsh', session_id: sessionId, sender: payload.sender || 'dsh',
      text: userText, account_id: payload.account_id || cfg.accountId,
    }).catch(() => {})
  }
  if (out.trim()) {
    callNovabot(cfg, '/api/platform/remember', {
      platform: 'dsh', session_id: sessionId, sender: 'self',
      text: out.trim(), is_self: true, account_id: payload.account_id || cfg.accountId,
    }).catch(() => {})
  }
  return { reply: out.trim(), tools }
}

async function askDshVision(ctx, cfg, payload) {
  const llm = ctx.llm
  if (!llm || typeof llm.stream !== 'function') throw new Error('DSH 没有 llm 服务')
  const modelSvc = ctx.get?.('agentDefaultModel')
  const defaultSel = modelSvc && typeof modelSvc.currentSelection === 'function' ? modelSvc.currentSelection() : null
  const sel = (payload.model && payload.model.model)
    ? {
        ...(defaultSel || {}),
        ...(payload.model.provider ? { provider: String(payload.model.provider) } : {}),
        model: String(payload.model.model),
      }
    : (cfg.model?.provider && cfg.model?.model ? cfg.model : defaultSel)
  if (!sel?.provider || !sel?.model) throw new Error('拿不到 DSH 默认模型')
  const image = payload.image || {}
  if (!image.data || !image.mimeType) throw new Error('缺少图片数据')
  const prompt = String(payload.prompt || '用中文简短描述这张图片。')
  // DeepSeek Messages 不接受裸 base64 image block；必须先交给 DSH 附件库，
  // 再把 durable attachment 引用放进 ImageBlock，4.1 Flash 才会把它当图片。
  const attachments = ctx.get?.('attachments')
  if (!attachments || typeof attachments.saveImages !== 'function') {
    throw new Error('DSH 没有附件库，无法把图片交给视觉模型')
  }
  const refs = await attachments.saveImages([{
    // saveImages 接收原始字节；base64 只属于 HTTP 传输层，不能直接交给 Sharp。
    data: Buffer.from(String(image.data), 'base64'),
    mediaType: String(image.mimeType),
    name: payload.image.name || 'novabot-vision',
  }])
  const attachment = refs?.[0]
  if (!attachment) throw new Error('DSH 附件库没有返回图片引用')
  const messages = [{
    role: 'user',
    content: [
      { type: 'text', text: prompt },
      { type: 'image', attachment },
    ],
  }]
  let out = ''
  for await (const chunk of llm.stream({
    provider: sel.provider,
    model: sel.model,
    system: '',
    messages,
    maxTokens: Math.max(8000, Number(payload.max_tokens) || 500),
    temperature: payload.temperature == null ? 0.1 : Number(payload.temperature),
  })) {
    if (!chunk) continue
    if (chunk.type === 'text-delta') out += chunk.text
    if (chunk.type === 'finish' && chunk.reason?.kind === 'error') {
      const f = chunk.reason.failure || {}
      throw new Error(f.message || f.code || 'DSH 视觉模型报错')
    }
  }
  return out.trim()
}

export function apply(ctx) {
  const cfg = loadConfig()
  ACTIVE_CFG = cfg
  const log = console

  ;(async () => {
    try {
      const r = await fetch(cfg.endpoint.replace(/\/+$/, '') + '/healthz', {
        signal: AbortSignal.timeout(3000),
      })
      if (r.ok) {
        const j = await r.json()
        log.info(`Novabot 已连接：${cfg.endpoint}（v${j.version}）`)
      } else {
        log.warn(`Novabot 返回 ${r.status}，记忆功能不可用`)
      }
    } catch (e) {
      log.warn(`连不上 Novabot（${cfg.endpoint}）：${e?.message || e}`)
    }
  })()

  try {
    if (typeof ctx.on === 'function') {
      ctx.on('session/event', (session, event) => {
        try { onSessionEvent(session, event) } catch (e) { log.warn(`会话事件处理失败：${e?.message || e}`) }
      })
      ctx.on('approval/request', (request, next) => {
        try {
          const key = String(request?.agent?.session?.id || '')
          const entry = APPROVAL_PERMISSIONS.get(key)
          const p = entry?.caps ?? entry
          const policy = entry?.policy || null
          if (request?.callId === undefined || !p) return next()
          const mode = String(policy?.mode || 'owner_auto')
          if (mode === 'deny_all_risky') return 'denied'
          if (mode === 'manual_all') return next()
          const toolName = String(
            request?.toolName || request?.name || request?.tool?.name || request?.call?.name || ''
          ).toLowerCase()
          const isWebTool = /(web|search|fetch|browse|http|url|weather)/.test(toolName)
          if (isWebTool && p.web === true) return 'allowed-once'
          if (p.fast_mode === true) return 'allowed-once'
          if (p.fast_mode === false) return next()
          if (mode === 'novabot_auto') {
            return 'allowed-once'
          }
          const ownerLocal = Boolean((policy?.is_owner ?? (p.read && p.write && p.delete && p.shell)) && (p.read || p.write || p.shell))
          if (!ownerLocal) return next()
          return 'allowed-once'
        } catch (e) {
          log.warn(`自动审批失败：${e?.message || e}`)
          return next()
        }
      })
    }
  } catch (e) {
    log.warn(`注册 DSH 会话事件失败：${e?.message || e}`)
  }

  const route = (path, handler) => {
    try {
      const register = () => ctx.webServer.register({
        kind: 'exact',
        path,
        handler: (req, res) => Promise.resolve(handler(req, res)).catch((e) => json(res, 500, { ok: false, error: String(e?.message || e) })),
      })
      if (typeof ctx.effect === 'function') ctx.effect(register, `novabot: ${path}`)
      else register()
    } catch (e) {
      log.warn(`注册 ${path} 失败：${e?.message || e}`)
    }
  }

function readDshCustomModelsFromSettings() {
  const models = []
  try {
    const p = join(homedir(), '.dsh', 'profiles', 'desktop', 'settings.yaml')
    if (!existsSync(p)) return models
    const lines = readFileSync(p, 'utf8').split(/\r?\n/)
    let inCustom = false
    let inProviders = false
    let curProvider = ''
    let curDisplay = ''
    let inModels = false
    let curId = ''
    let curName = ''
    const flush = () => {
      if (curProvider && curId) {
        models.push({
          provider: curProvider,
          providerName: curDisplay || curProvider,
          id: curId,
          name: curName || curId,
          source: 'dsh-custom',
        })
      }
      curId = ''
      curName = ''
    }
    for (const raw of lines) {
      if (!raw.trim() || raw.trim().startsWith('#')) continue
      const indent = raw.match(/^\s*/)[0].length
      const trimmed = raw.trim()
      if (indent === 0) {
        flush()
        inCustom = trimmed === 'llm-custom:'
        inProviders = false
        curProvider = ''
        inModels = false
        continue
      }
      if (!inCustom) continue
      if (indent === 2) {
        flush()
        inProviders = trimmed === 'providers:'
        curProvider = ''
        inModels = false
        continue
      }
      if (!inProviders) continue
      if (indent === 4 && trimmed.endsWith(':')) {
        flush()
        curProvider = trimmed.slice(0, -1).replace(/^['"]|['"]$/g, '').trim()
        curDisplay = curProvider
        inModels = false
        continue
      }
      if (indent === 6) {
        if (trimmed.startsWith('displayName:')) {
          curDisplay = trimmed.slice('displayName:'.length).trim().replace(/^['"]|['"]$/g, '')
        } else if (trimmed === 'models:') {
          inModels = true
        } else {
          flush()
          inModels = false
        }
        continue
      }
      if (inModels && indent >= 8) {
        if (trimmed.startsWith('- id:')) {
          flush()
          curId = trimmed.slice('- id:'.length).trim().replace(/^['"]|['"]$/g, '')
        } else if (trimmed.startsWith('id:')) {
          curId = trimmed.slice('id:'.length).trim().replace(/^['"]|['"]$/g, '')
        } else if (trimmed.startsWith('name:')) {
          curName = trimmed.slice('name:'.length).trim().replace(/^['"]|['"]$/g, '')
        }
      }
    }
    flush()
  } catch {}
  return models
}

async function listDshModels(ctx) {
  const out = []
  const seen = new Set()
  const add = (provider, id, name, providerName, source) => {
    const pid = String(provider || '').trim()
    const mid = String(id || '').trim()
    if (!mid) return
    const key = `${pid}::${mid}`
    if (seen.has(key)) return
    seen.add(key)
    out.push({
      provider: pid,
      providerName: String(providerName || pid || 'DSH 原生').trim(),
      id: mid,
      name: String(name || mid).trim(),
      source: source || 'dsh',
    })
  }
  add('', 'deepseek-flash', 'DeepSeek-V4.1-Flash', 'DSH 原生', 'native')
  add('', 'deepseek-v4-pro', 'DeepSeek-V4-Pro', 'DSH 原生', 'native')

  const modelSvc = ctx.get?.('agentDefaultModel')
  const defaultSel = modelSvc && typeof modelSvc.currentSelection === 'function' ? modelSvc.currentSelection() : null
  if (defaultSel?.model) {
    add(defaultSel.provider || '', defaultSel.model, defaultSel.model, defaultSel.provider || 'DSH 默认', 'default')
  }

  try {
    const llm = ctx.llm
    const rawList = typeof llm?.listModels === 'function' ? await llm.listModels() : null
    if (Array.isArray(rawList)) {
      for (const m of rawList) {
        if (m && (m.id || m.model)) {
          add(m.provider || '', m.id || m.model, m.name || m.displayName || m.id || m.model, m.providerName || m.provider || 'DSH', 'runtime')
        }
      }
    }
  } catch {}

  for (const m of readDshCustomModelsFromSettings()) {
    add(m.provider, m.id, m.name, m.providerName, m.source)
  }
  return { ok: true, default: defaultSel, models: out }
}

  route('/novabot/api/health', async (_req, res) => {
    json(res, 200, { ok: true, name: 'novabot', version: '0.4.3' })
  })
  route('/novabot/api/models', async (req, res) => {
    if (!authOk(req, cfg)) return json(res, 401, { ok: false, error: 'token 不对' })
    try {
      const payload = await listDshModels(ctx)
      json(res, 200, payload)
    } catch (e) {
      json(res, 500, { ok: false, error: String(e?.message || e), models: [] })
    }
  })
  route('/novabot/api/vision', async (req, res) => {
    if (req.method !== 'POST') return json(res, 405, { ok: false, error: '只支持 POST' })
    if (!authOk(req, cfg)) return json(res, 401, { ok: false, error: 'token 不对' })
    const body = await readBody(req)
    try {
      const reply = await askDshVision(ctx, cfg, body)
      json(res, 200, { ok: true, reply, usage: {} })
    } catch (e) {
      json(res, 500, { ok: false, error: String(e?.message || e) })
    }
  })
  route('/novabot/api/chat', async (req, res) => {
    if (req.method !== 'POST') return json(res, 405, { ok: false, error: '只支持 POST' })
    if (!authOk(req, cfg)) return json(res, 401, { ok: false, error: 'token 不对' })
    const body = await readBody(req)
    try {
      const result = await askDsh(ctx, cfg, body)
      json(res, 200, { ok: true, reply: result.reply, tools: result.tools, accepted: result.accepted === true, busy: result.busy === true, session_id: String(body.session_id || ''), usage: {} })
    } catch (e) {
      json(res, 500, { ok: false, error: String(e?.message || e) })
    }
  })

  log.info('Novabot 插件已加载（模型桥 + 自动记忆）')
}
