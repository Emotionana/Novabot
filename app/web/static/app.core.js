/* ============================================================
   工具
   ============================================================ */
const $ = (s, r = document) => r.querySelector(s)
const $$ = (s, r = document) => [...r.querySelectorAll(s)]

let panelToken = ''
try { panelToken = localStorage.getItem('novabot-token') || '' } catch {}

function h(tag, attrs = {}, ...kids) {
  const n = document.createElement(tag)
  for (const [k, v] of Object.entries(attrs)) {
    if (v == null || v === false) continue
    if (k === 'class') n.className = v
    else if (k === 'html') n.innerHTML = v
    else if (k.startsWith('on') && typeof v === 'function') {
      n.addEventListener(k.slice(2).toLowerCase(), v)
    } else n.setAttribute(k, v)
  }
  for (const kid of kids.flat(9)) {
    if (kid == null || kid === false) continue
    n.append(kid.nodeType ? kid : document.createTextNode(String(kid)))
  }
  return n
}

/* 图标：内联 SVG，统一 24 网格 */
/* 通用拖动排序：条目留在原布局里滑动让位，不跟随鼠标漂浮 */
function makeSortable(container, itemSelector, onReorder, opts = {}) {
  if (!container || container.dataset.sortableBound === '1') return
  container.dataset.sortableBound = '1'
  let drag = null
  let suppressClick = false
  const all = () => [...container.querySelectorAll(itemSelector)]
  const itemOf = (target) => (target && target.closest ? target.closest(itemSelector) : null)

  const slide = (mutate) => {
    const moving = all().filter(el => el !== drag.item)
    const first = new Map(moving.map(el => [el, el.getBoundingClientRect()]))
    mutate()
    for (const el of moving) {
      const a = first.get(el)
      const b = el.getBoundingClientRect()
      const dx = a.left - b.left
      const dy = a.top - b.top
      if (!dx && !dy) continue
      el.style.transition = 'none'
      el.style.transform = `translate(${dx}px, ${dy}px)`
      void el.offsetWidth
      requestAnimationFrame(() => {
        el.style.transition = 'transform 150ms cubic-bezier(.2,.8,.2,1)'
        el.style.transform = ''
      })
      setTimeout(() => { el.style.transition = ''; el.style.transform = '' }, 220)
    }
  }

  const nearest = (x, y) => {
    let best = null
    let bestDist = Infinity
    for (const el of all()) {
      if (el === drag.item) continue
      const r = el.getBoundingClientRect()
      const dx = Math.max(r.left - x, 0, x - r.right)
      const dy = Math.max(r.top - y, 0, y - r.bottom)
      const d = dx * dx + dy * dy
      if (d < bestDist) { bestDist = d; best = el }
    }
    return best
  }

  container.addEventListener('pointerdown', (e) => {
    if (e.button !== 0) return
    const item = itemOf(e.target)
    if (!item || !container.contains(item) || item.parentElement !== container) return
    const control = e.target.closest && e.target.closest('button,input,textarea,select,a')
    if (control && control !== item) return
    drag = { item, x: e.clientX, y: e.clientY, moved: false, pointerId: e.pointerId }
    try { item.setPointerCapture(e.pointerId) } catch {}
  })

  container.addEventListener('pointermove', (e) => {
    if (!drag || e.pointerId !== drag.pointerId) return
    if (!drag.moved) {
      if (Math.hypot(e.clientX - drag.x, e.clientY - drag.y) < 5) return
      drag.moved = true
      suppressClick = true
      drag.item.classList.add('sortable-dragging')
      document.body.classList.add('sortable-active')
    }
    e.preventDefault()
    const target = nearest(e.clientX, e.clientY)
    if (!target || target === drag.item) return
    const r = target.getBoundingClientRect()
    const before = opts.horizontal
      ? e.clientX < r.left + r.width / 2
      : e.clientY < r.top + r.height / 2
    const desired = before ? target : target.nextSibling
    if (desired === drag.item) return
    slide(() => container.insertBefore(drag.item, desired))
  })

  const finish = () => {
    if (!drag) return
    const d = drag
    drag = null
    document.body.classList.remove('sortable-active')
    d.item.classList.remove('sortable-dragging')
    if (!d.moved) { suppressClick = false; return }
    try { onReorder(all().map(el => el.dataset.sortId || el.textContent.trim())) } catch (e) { console.warn('排序保存失败', e) }
    setTimeout(() => { suppressClick = false }, 80)
  }
  container.addEventListener('pointerup', finish)
  container.addEventListener('pointercancel', finish)
  container.addEventListener('click', (e) => {
    if (!suppressClick) return
    e.preventDefault(); e.stopPropagation()
  }, true)
}

const ICONS = {
  overview:  '<path d="M3 3h7v7H3zM14 3h7v7h-7zM3 14h7v7H3zM14 14h7v7h-7z"/>',
  workbench: '<rect x="3" y="4" width="18" height="16" rx="2"/><path d="M3 9h18M9 9v11"/>',
  people:    '<circle cx="9" cy="8" r="3.5"/><path d="M2.5 20c0-3.6 2.9-6.5 6.5-6.5s6.5 2.9 6.5 6.5"/><circle cx="17.5" cy="9" r="2.5"/><path d="M16 14.2c2.6.3 4.5 1.9 5 4.3"/>',
  memory:   '<path d="M4 5.5A2.5 2.5 0 0 1 6.5 3H20v18H6.5A2.5 2.5 0 0 1 4 18.5z"/><path d="M4 17.5h16"/>',
  trash:    '<path d="M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14"/><path d="M10 11v6M14 11v6"/>',
  persona:  '<path d="M12 3l2.2 5.6L20 10l-4.4 3.9L16.8 20 12 16.9 7.2 20l1.2-6.1L4 10l5.8-1.4z"/>',
  settings: '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M19 5l-2 2M7 17l-2 2"/>',
  voice:    '<path d="M12 3a3 3 0 0 0-3 3v6a3 3 0 0 0 6 0V6a3 3 0 0 0-3-3z"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3M8 21h8"/>',
  platform: '<path d="M10 13a5 5 0 0 0 7.5.5l2-2a5 5 0 0 0-7-7l-1.5 1.5"/><path d="M14 11a5 5 0 0 0-7.5-.5l-2 2a5 5 0 0 0 7 7L13 18"/>',
  modules:  '<path d="M4 4h6v6H4zM14 4h6v6h-6zM4 14h6v6H4zM14 14h6v6h-6z"/>',
  life: '<circle cx="12" cy="12" r="4"/><path d="M12 2v2M12 20v2M4.9 4.9l1.4 1.4M17.7 17.7l1.4 1.4M2 12h2M20 12h2M4.9 19.1l1.4-1.4M17.7 6.3l1.4-1.4"/>',
  proactive: '<path d="M12 3a7 7 0 0 0-7 7v4l-2 3h18l-2-3V10a7 7 0 0 0-7-7zM9.5 20.5a2.8 2.8 0 0 0 5 0"/>',
  backup: '<path d="M4 5h16v14H4zM8 5v6h8V5M8 15h8"/>',
  gateway: '<path d="M4 6h16v12H4zM8 10l2 2-2 2M12 14h4"/>',
  music:    '<path d="M9 18V5l10-2v13"/><circle cx="6" cy="18" r="3"/><circle cx="16" cy="16" r="3"/>',
  tv:       '<rect x="3" y="6" width="18" height="12" rx="2"/><path d="M8 3l4 3 4-3"/><path d="M10 21h4"/>',
  mic:      '<rect x="9" y="2" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3M8 21h8"/>',
  file:     '<path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/>',
  chat:     '<path d="M21 11.5a8.4 8.4 0 0 1-9 8.5 9 9 0 0 1-3.8-.9L3 21l1.9-5.1A8.4 8.4 0 0 1 12 3a8.4 8.4 0 0 1 9 8.5z"/>',
  shield:   '<path d="M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z"/>',
  sync:     '<path d="M17 2l4 4-4 4"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/><path d="M7 22l-4-4 4-4"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/>',
  search:   '<circle cx="11" cy="11" r="7"/><path d="M20 20l-4-4"/>',
  chevron:  '<path d="M9 6l6 6-6 6"/>',
  plus:     '<path d="M12 5v14M5 12h14"/>',
  refresh:  '<path d="M21 12a9 9 0 1 1-3-6.7"/><path d="M21 3v5h-5"/>',
  arrow:    '<path d="M19 12H5M12 19l-7-7 7-7"/>',
  info:     '<circle cx="12" cy="12" r="9"/><path d="M12 11v6M12 8h.01"/>',
  inbox:    '<path d="M3 12h5l2 3h4l2-3h5"/><path d="M5 5h14l2 7v7H3v-7z"/>',
  user:     '<circle cx="12" cy="8" r="4"/><path d="M4 21c0-4.4 3.6-8 8-8s8 3.6 8 8"/>',
}

function icon(name, cls = '') {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
  svg.setAttribute('viewBox', '0 0 24 24')
  svg.setAttribute('fill', 'none')
  svg.setAttribute('stroke', 'currentColor')
  svg.setAttribute('stroke-width', '1.6')
  svg.setAttribute('stroke-linecap', 'round')
  svg.setAttribute('stroke-linejoin', 'round')
  if (cls) svg.setAttribute('class', cls)
  svg.innerHTML = ICONS[name] || ''
  return svg
}

/* 提示 */
let toastTimer
function toast(msg, kind = '') {
  const t = $('#toast')
  if (!t) return
  const text = String(msg || '')
  t.className = 'toast show ' + kind
  t.textContent = ''
  t.append(document.createTextNode(text))
  t.onclick = () => { t.className = 'toast ' + kind }
  clearTimeout(toastTimer)
  const ms = kind === 'err' ? 6000 : (text.length > 36 ? 4200 : 2600)
  toastTimer = setTimeout(() => { t.className = 'toast ' + kind }, ms)
}

async function copyText(text) {
  const s = String(text || '')
  if (!s) return false
  try {
    if (navigator.clipboard && navigator.clipboard.writeText) {
      await navigator.clipboard.writeText(s)
      return true
    }
  } catch {}
  try {
    const ta = document.createElement('textarea')
    ta.value = s
    ta.style.position = 'fixed'
    ta.style.left = '-9999px'
    document.body.appendChild(ta)
    ta.select()
    const ok = document.execCommand('copy')
    ta.remove()
    return ok
  } catch {
    return false
  }
}

function showNoticeModal(title, message, kind = 'err', opts = {}) {
  const mask = h('div', { class: 'modal-mask modal-mask-top' })
  const onKey = (e) => { if (e.key === 'Escape') close() }
  const close = () => {
    document.removeEventListener('keydown', onKey)
    mask.classList.remove('show')
    setTimeout(() => mask.remove(), 160)
  }
  document.addEventListener('keydown', onKey)

  const badge = kind === 'err'
    ? h('span', { class: 'tag err' }, '错误 / Error')
    : (kind === 'warn' ? h('span', { class: 'tag warn' }, '注意 / Warning') : h('span', { class: 'tag ok' }, '完成 / Done'))

  const rawText = String(message || '')
  const errZh = opts.error_zh || ''
  const errEn = opts.error_en || ''
  const hintZh = opts.hint_zh || ''
  const hintEn = opts.hint_en || ''
  const copyPayload = rawText || [errZh, hintZh, errEn, hintEn].filter(Boolean).join('\n')

  const contentNode = (errZh || errEn)
    ? h('div', { class: 'bilingual-err-box' },
        errZh ? h('div', { class: 'bilingual-block' },
          h('div', { class: 'bilingual-lang' }, '中文说明'),
          h('div', { class: 'bilingual-text' }, errZh),
          hintZh ? h('div', { class: 'bilingual-hint' }, `建议：${hintZh}`) : null) : null,
        errEn ? h('div', { class: 'bilingual-block' },
          h('div', { class: 'bilingual-lang' }, 'English Details'),
          h('div', { class: 'bilingual-text' }, errEn),
          hintEn ? h('div', { class: 'bilingual-hint' }, `Suggestion: ${hintEn}`) : null) : null)
    : h('div', { class: 'bilingual-err-box' },
        h('div', { class: 'bilingual-text' }, rawText))

  const footBtns = [
    h('button', {
      class: 'btn btn-ghost btn-sm',
      onclick: async () => {
        const ok = await copyText(copyPayload)
        toast(ok ? '已复制详细内容 / Copied' : '复制失败，请手动框选复制', ok ? 'ok' : 'err')
      },
    }, '复制详情 / Copy'),
  ]
  if (opts.onAiFallback || opts.aiPrompt) {
    footBtns.push(h('button', {
      class: 'btn btn-secondary btn-sm',
      onclick: () => {
        close()
        if (typeof opts.onAiFallback === 'function') {
          opts.onAiFallback(opts.aiPrompt || '')
        } else if (typeof openHelpModal === 'function') {
          openHelpModal('agent', opts.aiPrompt || '')
        }
      },
    }, '⚡ 交给 AI 自动安装 / Fix with AI'))
  }
  footBtns.push(h('button', { class: 'btn btn-primary btn-sm', onclick: close }, '我知道了 / OK'))

  const modal = h('div', { class: 'modal modal-notice' },
    h('div', { class: 'modal-head' },
      h('div', { style: 'display:flex;align-items:center;gap:8px;min-width:0' },
        badge,
        h('div', { class: 'modal-title', style: 'overflow:hidden;text-overflow:ellipsis' }, title || '提示')),
      h('button', { class: 'btn btn-ghost btn-sm', onclick: close }, '关闭')),
    h('div', { class: 'modal-body' }, contentNode),
    h('div', { class: 'modal-foot' }, ...footBtns))
  mask.append(modal)
  mask.addEventListener('click', e => { if (e.target === mask) close() })
  document.body.append(mask)
  requestAnimationFrame(() => mask.classList.add('show'))
}

/* 请求（带静态 Schema 永存缓存 + 6 秒只读 GET 缓存 + 并发去重 + 写操作自动失效） */
const _apiCache = new Map()
const _apiInFlight = new Map()
const _API_IMMUTABLE = ['/api/settings/schema']
const _API_NOCACHE_PREFIX = [
  '/api/data/episodes',
  '/api/collab/approvals',
  '/api/proactive/preview',
  '/api/system/logs',
  '/api/help/env/job',
  '/api/modules/bili/login/poll',
  '/api/modules/live/events',
  '/api/plugins',
  '/api/resources/jobs',
]
const _API_GET_TTL_MS = 6000

function invalidateApiCache(prefix = '') {
  if (!prefix) {
    for (const k of [..._apiCache.keys()]) {
      if (!_API_IMMUTABLE.some(im => k.startsWith(im))) _apiCache.delete(k)
    }
    return
  }
  for (const k of [..._apiCache.keys()]) {
    if (k.startsWith(prefix)) _apiCache.delete(k)
  }
}

async function api(path, opts = {}) {
  const method = String(opts.method || 'GET').toUpperCase()
  const isGet = method === 'GET' && !opts.body
  const isImmutable = isGet && _API_IMMUTABLE.some(im => path === im || path.startsWith(im + '?'))
  const skipCache = Boolean(opts.noCache) || !isGet || (!isImmutable && _API_NOCACHE_PREFIX.some(p => path.startsWith(p)))

  if (!skipCache) {
    const hit = _apiCache.get(path)
    if (hit && (isImmutable || (Date.now() - hit.ts) < _API_GET_TTL_MS)) {
      return hit.data
    }
    const inflight = _apiInFlight.get(path)
    if (inflight) return inflight
  } else if (!isGet) {
    // 任何写操作立即清掉只读短缓存，确保紧接着的刷新拿到最新值
    invalidateApiCache()
  }

  const headers = { 'Content-Type': 'application/json', ...(opts.headers || {}) }
  if (panelToken) headers['X-Panel-Token'] = panelToken
  const fetchOpts = { ...opts, headers, body: opts.body ? JSON.stringify(opts.body) : undefined }
  delete fetchOpts.noCache

  const req = (async () => {
    const r = await fetch(path, fetchOpts)
    if (r.status === 401) {
      showLogin()
      throw new Error('需要面板密码')
    }
    if (!r.ok) {
      let msg = `HTTP ${r.status}`
      try {
        const errData = await r.json()
        const parts = [errData?.error, errData?.detail, errData?.reason].filter(Boolean)
        if (parts.length) msg = parts.join('：')
      } catch {}
      throw new Error(msg)
    }
    const data = await r.json()
    if (!skipCache) {
      _apiCache.set(path, { ts: Date.now(), data })
    }
    return data
  })()

  if (!skipCache) {
    _apiInFlight.set(path, req)
    req.finally(() => { if (_apiInFlight.get(path) === req) _apiInFlight.delete(path) })
  }
  return req
}

function showLogin() {
  let mask = $('#login-mask')
  if (!mask) {
    const input = h('input', {
      type: 'password', id: 'login-token', placeholder: '面板密码', style: 'width:100%',
    })
    input.addEventListener('keydown', e => { if (e.key === 'Enter') loginSubmit() })
    mask = h('div', { class: 'modal-mask', id: 'login-mask' },
      h('div', { class: 'modal' },
        h('div', { class: 'modal-head' }, h('div', { class: 'modal-title' }, '需要面板密码')),
        h('div', { class: 'modal-body' },
          h('div', { class: 'field-desc', style: 'margin-bottom:10px' },
            '服务端设置了面板密码。输入后只存在这台浏览器。'),
          input),
        h('div', { class: 'modal-foot' },
          h('button', { class: 'btn btn-primary', onclick: loginSubmit }, '进入')),
      ))
    document.body.append(mask)
  }
  mask.classList.add('show')
  setTimeout(() => $('#login-token')?.focus(), 50)
}

async function loginSubmit() {
  const token = ($('#login-token')?.value || '').trim()
  if (!token) return
  try {
    const r = await fetch('/api/info', { headers: { 'X-Panel-Token': token } })
    if (!r.ok) throw new Error('bad token')
    panelToken = token
    try { localStorage.setItem('novabot-token', token) } catch {}
    $('#login-mask')?.classList.remove('show')
    toast('已解锁', 'ok')
    try { await loadAccounts() } catch {}
    try { await checkStatus() } catch {}
    go(current)
  } catch (e) {
    toast('密码不对', 'err')
  }
}

/* 时间 */
function fmtTime(ts) {
  if (!ts) return '—'
  const d = new Date(ts * 1000)
  const diff = (Date.now() - d.getTime()) / 1000
  if (diff < 60) return '刚刚'
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`
  if (diff < 86400 * 30) return `${Math.floor(diff / 86400)} 天前`
  return d.toLocaleDateString('zh-CN', { month: 'short', day: 'numeric' })
}

/* 绝对时间（提醒/未来时间用） */
function fmtDateTime(ts) {
  if (!ts) return '—'
  const d = new Date(ts * 1000)
  return d.toLocaleString('zh-CN', {
    month: '2-digit', day: '2-digit', hour: '2-digit', minute: '2-digit',
  })
}

/* 数字格式化 */
function fmtNum(n) {
  if (n == null) return '—'
  if (n >= 10000) return (n / 10000).toFixed(1) + ' 万'
  return String(n)
}

/* 空态 */
function emptyState(title, desc, iconName = 'inbox') {
  return h('div', { class: 'empty' },
    h('div', { class: 'empty-icon' }, icon(iconName)),
    h('div', { class: 'empty-title' }, title),
    desc ? h('div', { class: 'empty-desc' }, desc) : null,
  )
}

/* ============================================================
   V4.0 统一作用域感知 · 分段页签 · 统一表单组件库
   ============================================================ */
let applyAllBots = true
try {
  const savedApply = localStorage.getItem('novabot-apply-all')
  if (savedApply !== null) applyAllBots = savedApply !== '0'
} catch {}

let overridesSummaryCache = {
  accounts: [],
  global_keys: new Set(),
  identity_keys: new Set(),
  global_custom: new Set(),
  account_custom: new Set(),
  by_key: {},
}

function setApplyAllBots(next) {
  applyAllBots = Boolean(next)
  try { localStorage.setItem('novabot-apply-all', applyAllBots ? '1' : '0') } catch {}
  if (typeof renderAccountSwitch === 'function') renderAccountSwitch()
}

async function refreshOverridesSummary(accountId = '') {
  try {
    const q = accountId ? '?account_id=' + encodeURIComponent(accountId) : ''
    const r = await api('/api/settings/overrides_summary' + q)
    if (!r || !r.ok) return overridesSummaryCache
    overridesSummaryCache = {
      accounts: r.accounts || [],
      global_keys: new Set(r.global_keys || []),
      identity_keys: new Set(r.identity_keys || []),
      global_custom: new Set(r.global_custom || []),
      account_custom: new Set(r.account_custom || []),
      by_key: r.by_key || {},
    }
    window.__customKeys = overridesSummaryCache.account_custom
  } catch {}
  return overridesSummaryCache
}

function isGlobalSettingKey(key) {
  return overridesSummaryCache.global_keys.has(key)
}

async function saveSettingUnified(key, value, opts = {}) {
  const acc = typeof currentAccount !== 'undefined' ? currentAccount : ''
  const useAll = !acc && applyAllBots && !isGlobalSettingKey(key)
  try {
    const r = await api('/api/settings/set', {
      method: 'POST',
      body: { key, value, account_id: acc, apply_all: useAll },
    })
    if (!r.ok) {
      toast(r.error || '保存失败', 'err')
      return false
    }
    if (opts.values) opts.values[key] = r.value
    if (typeof settingsCache !== 'undefined' && settingsCache?.values) {
      settingsCache.values[key] = r.value
    }
    if (r.scope === 'global') toast('系统全局设置已保存', 'ok')
    else if (r.cleared_overrides > 0) toast(`已同步应用到全部 Bot（统一 ${r.cleared_overrides} 项旧覆盖）`, 'ok')
    else if (useAll) toast('已应用到全部 Bot', 'ok')
    else toast('已保存', 'ok')
    await refreshOverridesSummary(acc)
    if (typeof refreshCollabTopbar === 'function') refreshCollabTopbar()
    if (typeof opts.onAfter === 'function') opts.onAfter(r)
    return true
  } catch (e) {
    toast('保存失败：' + e.message, 'err')
    return false
  }
}

async function saveManyUnified(patch, opts = {}) {
  const acc = typeof currentAccount !== 'undefined' ? currentAccount : ''
  const useAll = !acc && applyAllBots
  try {
    const r = await api('/api/settings/set_many', {
      method: 'POST',
      body: { values: patch, account_id: acc, apply_all: useAll },
    })
    if (!r.ok) {
      toast(r.error || '批量保存失败', 'err')
      return false
    }
    if (opts.values) Object.assign(opts.values, r.applied || patch)
    toast(useAll ? '预设已同步应用到全部 Bot' : (opts.message || '预设已应用'), 'ok')
    await refreshOverridesSummary(acc)
    if (typeof refreshCollabTopbar === 'function') refreshCollabTopbar()
    if (typeof opts.onAfter === 'function') opts.onAfter(r)
    return true
  } catch (e) {
    toast('批量保存失败：' + e.message, 'err')
    return false
  }
}

function openKeyDiffModal(key, label, onDone) {
  const list = overridesSummaryCache.by_key[key] || []
  const mask = h('div', { class: 'modal-mask' })
  const rows = h('div', { class: 'wb-list' })
  for (const item of list) {
    rows.append(h('div', { class: 'wb-row' },
      h('div', { class: 'wb-row-main' },
        h('div', { class: 'wb-row-title' }, item.name || item.account_id),
        h('div', { class: 'wb-row-sub mono-id' }, item.account_id)),
      h('span', { class: 'tag accent' }, typeof item.value === 'object' ? JSON.stringify(item.value) : String(item.value))))
  }
  const close = () => { mask.classList.remove('show'); setTimeout(() => mask.remove(), 160) }
  const modal = h('div', { class: 'modal', style: 'width:min(520px,92vw)' },
    h('div', { class: 'modal-head' },
      h('div', {},
        h('div', { class: 'modal-title' }, `多 Bot 覆盖差异 · ${label || key}`),
        h('div', { class: 'modal-subtitle' }, `参数 ${key} 在以下 Bot 上存在独立覆盖值，会优先于全局默认生效`))),
    h('div', { class: 'modal-body' },
      rows,
      h('div', { class: 'hint', style: 'margin-top:10px' }, '点击「一键统一为全局默认」将清除上述单号覆盖，让全部 Bot 统一跟随全局基准。')),
    h('div', { class: 'modal-foot' },
      h('button', { class: 'btn btn-ghost', onclick: close }, '关闭'),
      h('button', {
        class: 'btn btn-primary',
        onclick: async () => {
          const r = await api('/api/settings/unify', { method: 'POST', body: { key } }).catch(e => ({ ok: false, error: e.message }))
          if (!r.ok) return toast(r.error || '统一失败', 'err')
          toast('已清除单号差异，全部 Bot 统一跟随全局默认', 'ok')
          await refreshOverridesSummary(typeof currentAccount !== 'undefined' ? currentAccount : '')
          close()
          if (typeof onDone === 'function') onDone()
        },
      }, '一键统一为全局默认')))
  mask.append(modal)
  mask.addEventListener('click', e => { if (e.target === mask) close() })
  document.body.append(mask)
  requestAnimationFrame(() => mask.classList.add('show'))
}

function renderScopeBadgeForKey(key, label = '', onAfterReset = null) {
  if (!key) return null
  if (isGlobalSettingKey(key)) {
    return h('span', { class: 's-scope s-scope-global', title: '进程全局设置：对整个 Novabot 统一生效，不按 Bot 区分' }, '🌐 系统全局')
  }
  const acc = typeof currentAccount !== 'undefined' ? currentAccount : ''
  if (acc) {
    if (overridesSummaryCache.account_custom.has(key)) {
      return h('button', {
        type: 'button',
        class: 's-scope s-scope-override',
        title: '该项在当前 Bot 上有独立覆盖值，点击一键恢复跟随全局默认',
        onclick: async (e) => {
          e.stopPropagation()
          await api(`/api/settings/reset?key=${encodeURIComponent(key)}&account_id=${encodeURIComponent(acc)}`, { method: 'POST' })
          toast('已恢复跟随全局默认', 'ok')
          await refreshOverridesSummary(acc)
          if (typeof onAfterReset === 'function') onAfterReset()
          else if (typeof go === 'function') go(current)
        },
      }, '📌 本号独立 · 恢复默认')
    }
    return h('span', { class: 's-scope s-scope-inherit', title: '当前继承全局默认基准；修改后仅对当前 Bot 生效' }, '🔗 跟随全局')
  }
  const diffs = overridesSummaryCache.by_key[key] || []
  if (diffs.length) {
    return h('button', {
      type: 'button',
      class: 's-scope s-scope-diff',
      title: `有 ${diffs.length} 个 Bot 存在独立覆盖值，点击查看详情或一键统一`,
      onclick: (e) => {
        e.stopPropagation()
        openKeyDiffModal(key, label, onAfterReset || (() => go(current)))
      },
    }, `⚠️ ${diffs.length} 号独立值`)
  }
  return h('span', { class: 's-scope s-scope-synced', title: '全部已启用 Bot 均一致跟随全局默认' }, '✓ 全员一致')
}

function segmentedTabs(items, activeId, onChange) {
  return h('div', { class: 'seg-tabs', role: 'tablist' },
    ...items.map(([id, label, badge]) => h('button', {
      type: 'button',
      role: 'tab',
      class: 'seg-tab' + (activeId === id ? ' active' : ''),
      onclick: () => { if (activeId !== id) onChange(id) },
    }, label, badge != null && badge !== '' ? h('span', { class: 'seg-tab-badge' }, String(badge)) : null)))
}

function settingRow({ key = '', label, desc = '', control, unit = '', restart = false, onAfterReset = null, compact = false }) {
  const row = h('div', { class: 's-row' + (compact ? ' s-row-compact' : '') },
    h('div', { class: 's-row-info' },
      h('div', { class: 's-row-title' },
        label,
        restart ? h('span', { class: 'tag warn' }, '⚠ 重启生效') : null,
        key ? renderScopeBadgeForKey(key, label, onAfterReset) : null),
      desc ? h('div', { class: 's-row-desc' }, desc) : null),
    h('div', { class: 's-row-ctrl' },
      control,
      unit ? h('span', { class: 's-row-unit' }, unit) : null))
  return row
}

function settingSwitchRow(key, label, desc, values, opts = {}) {
  const on = values[key] === undefined ? Boolean(opts.def) : Boolean(values[key])
  const sw = h('div', { class: 'switch' + (on ? ' on' : ''), role: 'switch', tabindex: '0' })
  const toggle = async () => {
    const nv = !sw.classList.contains('on')
    sw.classList.toggle('on', nv)
    const ok = await saveSettingUnified(key, nv, { values, onAfter: opts.onAfter })
    if (!ok) sw.classList.toggle('on', !nv)
  }
  sw.addEventListener('click', toggle)
  sw.addEventListener('keydown', e => { if (e.key === ' ' || e.key === 'Enter') { e.preventDefault(); toggle() } })
  return settingRow({ key, label, desc, control: sw, restart: opts.restart, onAfterReset: opts.onAfter })
}

function settingSelectRow(key, label, desc, options, values, opts = {}) {
  const cur = String(values[key] ?? opts.def ?? '')
  const sel = h('select', { class: 's-select' },
    ...options.map(([v, txt]) => h('option', { value: v, selected: cur === String(v) || null }, txt)))
  sel.addEventListener('change', () => saveSettingUnified(key, sel.value, { values, onAfter: opts.onAfter }))
  return settingRow({ key, label, desc, control: sel, restart: opts.restart, onAfterReset: opts.onAfter })
}

function settingNumberRow(key, label, desc, values, opts = {}) {
  const min = opts.min ?? 0
  const max = opts.max ?? 99999
  const step = opts.step ?? 1
  const val = values[key] ?? opts.def ?? 0
  const inp = h('input', { type: 'number', class: 's-num', min, max, step, value: String(val) })
  inp.addEventListener('change', () => {
    const n = Number(inp.value)
    if (!Number.isFinite(n)) return toast('请输入有效数字', 'err')
    const clamped = Math.max(min, Math.min(max, n))
    inp.value = String(clamped)
    saveSettingUnified(key, clamped, { values, onAfter: opts.onAfter })
  })
  return settingRow({ key, label, desc, control: inp, unit: opts.unit || '', restart: opts.restart, onAfterReset: opts.onAfter })
}

function settingTextRow(key, label, desc, values, opts = {}) {
  const masked = opts.secret && values[key] === '••••••'
  const inp = h('input', {
    type: opts.secret ? 'password' : 'text',
    class: 'wide s-text',
    value: masked ? '' : String(values[key] ?? opts.def ?? ''),
    placeholder: masked ? '已设置，留空不改' : (opts.placeholder || ''),
  })
  inp.addEventListener('change', () => {
    if (opts.secret && !inp.value.trim() && masked) return
    saveSettingUnified(key, inp.value.trim(), { values, onAfter: opts.onAfter })
  })
  return settingRow({ key, label, desc, control: inp, restart: opts.restart, onAfterReset: opts.onAfter })
}

async function openSectionSyncModal(groups, label) {
  const acc = typeof currentAccount !== 'undefined' ? currentAccount : ''
  if (!acc) return toast('当前在「全部 Bot」视图下，开启顶部「修改同步全部 Bot」即可直接统一生效', '')
  const meta = await api('/api/settings/syncable?account_id=' + encodeURIComponent(acc)).catch(() => ({ targets: [] }))
  const targets = meta.targets || []
  if (!targets.length) return toast('没有其他已启用的 Bot 可同步', '')
  const selected = new Set(targets.map(t => t.id))
  const mask = h('div', { class: 'modal-mask' })
  const list = h('div', { class: 'wb-list' })
  for (const t of targets) {
    const cb = h('input', { type: 'checkbox' })
    cb.checked = true
    cb.addEventListener('change', () => { if (cb.checked) selected.add(t.id); else selected.delete(t.id) })
    list.append(h('label', { class: 'wb-row', style: 'cursor:pointer' },
      h('div', { style: 'display:flex;align-items:center;gap:10px' }, cb, h('span', { class: 'wb-row-title' }, t.name || t.id)),
      h('span', { class: 'mono-id' }, t.id)))
  }
  const close = () => { mask.classList.remove('show'); setTimeout(() => mask.remove(), 160) }
  const modal = h('div', { class: 'modal', style: 'width:min(480px,92vw)' },
    h('div', { class: 'modal-head' },
      h('div', {},
        h('div', { class: 'modal-title' }, `同步「${label}」到其他 Bot`),
        h('div', { class: 'modal-subtitle' }, '仅复制当前分区规则，绝不覆盖各 Bot 的 QQ、端口、凭据和人格卡'))),
    h('div', { class: 'modal-body' }, list),
    h('div', { class: 'modal-foot' },
      h('button', { class: 'btn btn-ghost', onclick: close }, '取消'),
      h('button', {
        class: 'btn btn-primary',
        onclick: async () => {
          const ids = [...selected]
          if (!ids.length) return toast('请至少选择一个目标 Bot', 'err')
          const r = await api('/api/settings/sync', {
            method: 'POST',
            body: { account_id: acc, groups, targets: ids },
          }).catch(e => ({ ok: false, error: e.message }))
          if (!r.ok) return toast(r.error || '同步失败', 'err')
          toast(`已同步 ${r.key_count || 0} 项设置到 ${ids.length} 个 Bot`, 'ok')
          await refreshOverridesSummary(acc)
          close()
        },
      }, '确认同步')))
  mask.append(modal)
  mask.addEventListener('click', e => { if (e.target === mask) close() })
  document.body.append(mask)
  requestAnimationFrame(() => mask.classList.add('show'))
}

function sectionSyncButton(groups, label) {
  const acc = typeof currentAccount !== 'undefined' ? currentAccount : ''
  if (!acc) return null
  return h('button', {
    type: 'button',
    class: 'btn btn-ghost btn-sm',
    title: `把当前 Bot 的「${label}」配置复制到其他 Bot`,
    onclick: () => openSectionSyncModal(groups, label),
  }, icon('sync'), ` 同步「${label}」到其他 Bot`)
}

