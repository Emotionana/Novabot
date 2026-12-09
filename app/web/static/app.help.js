/* ============================================================
   帮助中心弹窗：新设备安装索引 / 全模块指引 / AI 一键自动安装 / FAQ
   ============================================================ */

async function _copyTextSafe(text) {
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

let _helpModalEl = null
let _helpPollTimer = null

function closeHelpModal() {
  if (_helpPollTimer) {
    clearInterval(_helpPollTimer)
    _helpPollTimer = null
  }
  if (_helpModalEl) {
    const el = _helpModalEl
    _helpModalEl = null
    el.classList.remove('show')
    setTimeout(() => el.remove(), 160)
  }
}

async function openHelpModal(initialTab = 'install') {
  if (_helpModalEl) {
    closeHelpModal()
  }

  const mask = h('div', { class: 'modal-mask help-modal-mask' })
  _helpModalEl = mask

  const body = h('div', { class: 'modal-body help-body' },
    h('div', { class: 'empty' },
      h('div', { class: 'skeleton', style: 'width:180px' }),
      h('div', { class: 'skeleton', style: 'width:300px;height:11px' })))

  let activeTab = initialTab || 'install'
  let data = null
  let moduleQuery = ''
  const promptOpts = {
    model_mode: 'auto',
    include_qq: true,
    include_media: true,
    include_voice: false,
    include_live: false,
    use_mirror: true,
    owner_qq: '',
  }
  let generatedPrompt = ''

  const tabs = [
    { id: 'install', label: '新设备安装索引' },
    { id: 'modules', label: '模块与功能指引' },
    { id: 'agent',   label: 'AI 一键自动安装' },
    { id: 'faq',     label: '常见问题' },
  ]
  const tabBar = h('div', { class: 'help-tabs' })

  const modal = h('div', { class: 'modal help-modal' },
    h('div', { class: 'modal-head' },
      h('div', { style: 'display:flex;align-items:center;gap:10px' },
        h('div', { class: 'modal-title' }, 'Novabot 帮助中心'),
        h('span', { class: 'tag' }, '安装索引 · 模块指引 · AI 自动装')),
      h('div', { style: 'display:flex;align-items:center;gap:6px' },
        h('button', {
          class: 'btn btn-ghost btn-sm',
          onclick: async () => { await loadGuide(); renderActive() },
        }, '刷新自检'),
        h('button', { class: 'btn btn-ghost btn-sm', onclick: closeHelpModal }, '关闭'))),
    tabBar,
    body)

  mask.append(modal)
  mask.addEventListener('click', e => { if (e.target === mask) closeHelpModal() })
  document.body.append(mask)
  requestAnimationFrame(() => mask.classList.add('show'))

  async function loadGuide() {
    data = await api('/api/help/guide' + accountQuery()).catch(e => ({ ok: false, error: e.message }))
    if (data && data.ok && !generatedPrompt) {
      generatedPrompt = data.default_prompt || ''
    }
    if (data && data.install_job && data.install_job.status === 'running') {
      ensurePolling()
    }
  }

  function ensurePolling() {
    if (_helpPollTimer) return
    _helpPollTimer = setInterval(async () => {
      if (!_helpModalEl) {
        clearInterval(_helpPollTimer)
        _helpPollTimer = null
        return
      }
      try {
        const r = await api('/api/help/env/job' + accountQuery())
        if (!r || !r.ok) return
        if (data) {
          data.install_job = r.job
          if (r.env) {
            data.env = r.env
            data.checklist = r.env.checklist || data.checklist
          }
        }
        if (activeTab === 'install') renderActive()
        if (!r.job || r.job.status !== 'running') {
          clearInterval(_helpPollTimer)
          _helpPollTimer = null
          if (r.job && r.job.status === 'done') toast('环境补装完成', 'ok')
          else if (r.job && r.job.status === 'error') toast(r.job.error || '部分组件安装失败', 'err')
        }
      } catch {}
    }, 1500)
  }

  async function triggerInstall(targets) {
    const r = await api('/api/help/env/install', {
      method: 'POST',
      body: { targets, use_mirror: true },
    }).catch(e => ({ ok: false, error: e.message }))
    if (!r.ok) return toast(r.error || '启动安装失败', 'err')
    if (r.already_ready) return toast(r.message || '环境已就绪', 'ok')
    if (data) data.install_job = r.job
    toast('已开始后台安装，请稍候…', 'ok')
    ensurePolling()
    renderActive()
  }

  function renderTabs() {
    tabBar.innerHTML = ''
    for (const t of tabs) {
      tabBar.append(h('button', {
        class: 'help-tab' + (activeTab === t.id ? ' active' : ''),
        onclick: () => { activeTab = t.id; renderTabs(); renderActive() },
      }, t.label))
    }
  }

  function renderInstallTab() {
    const env = data.env || {}
    const checklist = data.checklist || []
    const doneCnt = checklist.filter(x => x.done).length
    const job = data.install_job || {}
    const running = job.status === 'running'

    const wrap = h('div', { class: 'help-section' })

    // 1. 5 步上手清单
    const stepList = h('div', { class: 'help-steps' })
    for (const s of checklist) {
      stepList.append(h('div', { class: 'help-step' + (s.done ? ' done' : '') },
        h('div', { class: 'help-step-num' }, s.done ? '✓' : String(s.step)),
        h('div', { class: 'help-step-info' },
          h('div', { class: 'help-step-title' }, s.title),
          h('div', { class: 'hint' }, s.desc)),
        s.page ? h('button', {
          class: 'btn btn-sm ' + (s.done ? 'btn-ghost' : 'btn-primary'),
          onclick: () => { closeHelpModal(); go(s.page, s.sub_tab || '') },
        }, s.action_label || '前往') : h('span', { class: 'tag ' + (s.done ? 'ok' : 'warn') }, s.done ? '已完成' : '待处理')))
    }

    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'help-card-head' },
        h('div', {},
          h('div', { class: 'card-title', style: 'margin:0' }, `新设备上手进度（${doneCnt}/${checklist.length}）`),
          h('div', { class: 'hint', style: 'margin-top:3px' }, '新电脑按顺序完成以下 5 步即可正常运行；想省事可直接切到「AI 一键自动安装」交给大模型执行。')),
        h('button', {
          class: 'btn btn-primary btn-sm',
          onclick: () => { activeTab = 'agent'; renderTabs(); renderActive() },
        }, '交给 AI 自动装')),
      stepList))

    // 2. 环境自检与一键补装
    const sum = env.summary || {}
    const envRows = h('div', { class: 'help-env-list' })
    for (const it of (env.items || [])) {
      const badgeCls = it.status === 'ok' ? 'ok' : (it.status === 'missing' ? 'err' : 'warn')
      const badgeTxt = it.status === 'ok' ? '就绪' : (it.status === 'missing' ? '缺失' : '可选')
      envRows.append(h('div', { class: 'help-env-row' },
        h('span', { class: 'tag ' + badgeCls }, badgeTxt),
        h('div', { class: 'help-env-main' },
          h('div', { class: 'help-env-name' }, it.name),
          h('div', { class: 'hint' }, it.detail),
          it.status !== 'ok' && it.hint ? h('div', { class: 'help-env-hint' }, it.hint) : null),
        it.installable ? h('button', {
          class: 'btn btn-ghost btn-sm',
          disabled: running,
          onclick: () => triggerInstall([it.install_target]),
        }, running ? '安装中…' : '一键安装') : null))
    }

    const logBox = (job.logs && job.logs.length)
      ? h('pre', { class: 'help-log-box' }, job.logs.join('\n'))
      : null

    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'help-card-head' },
        h('div', {},
          h('div', { class: 'card-title', style: 'margin:0' },
            `本机环境自检（核心 ${sum.required_ok ?? 0}/${sum.required_total ?? 0} · 可选 ${sum.optional_ok ?? 0}/${sum.optional_total ?? 0}）`),
          h('div', { class: 'hint', style: 'margin-top:3px' },
            `${env.os || ''} ${env.os_release || ''} · Python ${env.python || ''} · 目录 ${env.root || ''}`)),
        h('div', { style: 'display:flex;gap:6px;flex-wrap:wrap' },
          h('button', {
            class: 'btn btn-primary btn-sm',
            disabled: running,
            onclick: () => triggerInstall(['auto_missing']),
          }, running ? '正在安装…' : '一键补装核心'),
          h('button', {
            class: 'btn btn-ghost btn-sm',
            disabled: running,
            onclick: () => triggerInstall(['auto_full']),
          }, '补装全部可选工具'))),
      envRows,
      logBox))

    return wrap
  }

  function renderModulesTab() {
    const wrap = h('div', { class: 'help-section' })
    const search = h('input', {
      type: 'search',
      class: 'wide',
      value: moduleQuery,
      placeholder: '搜索模块或功能关键词（例如：语音、隐私、摘要、表情包、防抖、B站、备份）…',
    })
    const grid = h('div', { class: 'help-mod-grid' })

    function draw() {
      grid.innerHTML = ''
      const q = (moduleQuery || '').trim().toLowerCase()
      const list = (data.modules || []).filter(m => {
        if (!q) return true
        const hay = `${m.title} ${m.group} ${m.summary} ${m.how_to_enable} ${m.keywords} ${(m.tips || []).join(' ')}`.toLowerCase()
        return hay.includes(q)
      })
      if (!list.length) {
        grid.append(h('div', { class: 'muted', style: 'padding:20px;text-align:center' }, '没有匹配的模块，换个关键词试试'))
        return
      }
      for (const m of list) {
        grid.append(h('div', { class: 'help-mod-card' },
          h('div', { class: 'help-mod-head' },
            h('div', {},
              h('span', { class: 'help-mod-group' }, m.group),
              h('div', { class: 'help-mod-title' }, m.title)),
            h('button', {
              class: 'btn btn-ghost btn-sm',
              onclick: () => { closeHelpModal(); go(m.page, m.sub_tab || '') },
            }, '打开 →')),
          h('div', { class: 'help-mod-desc' }, m.summary),
          h('div', { class: 'help-mod-how' }, h('strong', {}, '如何开启：'), m.how_to_enable),
          (m.tips && m.tips.length)
            ? h('ul', { class: 'help-mod-tips' }, ...m.tips.map(t => h('li', {}, t)))
            : null))
      }
    }

    search.addEventListener('input', () => { moduleQuery = search.value; draw() })
    draw()
    wrap.append(h('div', { style: 'margin-bottom:12px' }, search), grid)
    return wrap
  }

  function renderAgentTab() {
    const wrap = h('div', { class: 'help-section' })
    const ta = h('textarea', {
      class: 'wide help-prompt-box',
      rows: 15,
      readonly: true,
    })
    ta.value = generatedPrompt || (data && data.default_prompt) || ''

    async function rebuildPrompt() {
      const r = await api('/api/help/agent_prompt', {
        method: 'POST',
        body: promptOpts,
      }).catch(() => null)
      if (r && r.ok) {
        generatedPrompt = r.prompt || ''
        ta.value = generatedPrompt
      }
    }

    const modeSel = h('select', { class: 'wide', style: 'max-width:260px' },
      ...([
        ['auto', '自动探测本机可用底座（推荐）'],
        ['openai', 'OpenAI 兼容 API（DeepSeek / 硅基流动等）'],
        ['antigravity', 'Antigravity CLI（agy）'],
        ['dsh', 'DSH Agent 底座'],
        ['ollama', '本机 Ollama 离线模型'],
      ].map(([val, txt]) => h('option', { value: val, selected: promptOpts.model_mode === val }, txt))))
    modeSel.addEventListener('change', () => { promptOpts.model_mode = modeSel.value; rebuildPrompt() })

    const ownerInp = h('input', {
      type: 'text',
      class: 'wide',
      style: 'max-width:220px',
      value: promptOpts.owner_qq,
      placeholder: '选填：你的主人 QQ 号',
    })
    ownerInp.addEventListener('change', () => { promptOpts.owner_qq = ownerInp.value.trim(); rebuildPrompt() })

    const mkCheck = (key, label) => {
      const cb = h('input', { type: 'checkbox' })
      cb.checked = Boolean(promptOpts[key])
      cb.addEventListener('change', () => { promptOpts[key] = cb.checked; rebuildPrompt() })
      return h('label', { class: 'help-check-pill' }, cb, h('span', {}, label))
    }

    const cliCmd = promptOpts.include_media || promptOpts.include_live
      ? 'python scripts/setup_env.py --auto --full --mirror'
      : 'python scripts/setup_env.py --auto --mirror'

    wrap.append(
      h('div', { class: 'card' },
        h('div', { class: 'card-title' }, '大模型底座 / AI 平台一键自动安装'),
        h('div', { class: 'hint', style: 'margin-bottom:12px' },
          '把下方提示词直接复制发给任意带终端/文件工具的大模型底座（Antigravity / Claude Code / Codex / Cursor / DSH Agent），AI 会按根目录 AGENT_INSTALL.md 协议自动检测环境、补装缺失依赖、配置底座并跑通健康检查。'),
        h('div', { class: 'help-agent-controls' },
          h('label', { class: 'perm-row' }, h('span', { style: 'min-width:110px' }, '目标模型底座'), modeSel),
          h('label', { class: 'perm-row' }, h('span', { style: 'min-width:110px' }, '主人 QQ（可选）'), ownerInp),
          h('div', { class: 'help-check-row' },
            mkCheck('include_qq', '检查 QQ / OneBot 接入'),
            mkCheck('include_media', '补装媒体工具 (ffmpeg + yt-dlp)'),
            mkCheck('include_voice', '检查语音合成 (TTS)'),
            mkCheck('include_live', '补装 B 站直播音频扩展'),
            mkCheck('use_mirror', '使用清华国内镜像加速'))),
        ta,
        h('div', { style: 'display:flex;gap:8px;margin-top:12px;flex-wrap:wrap' },
          h('button', {
            class: 'btn btn-primary',
            onclick: async () => {
              const ok = await _copyTextSafe(ta.value)
              toast(ok ? '已复制 AI 自动安装提示词，直接粘贴给大模型即可' : '复制失败，请手动全选文本框复制', ok ? 'ok' : 'err')
            },
          }, '一键复制 AI 自动安装提示词'),
          h('button', {
            class: 'btn btn-ghost',
            onclick: async () => {
              const ok = await _copyTextSafe(cliCmd)
              toast(ok ? `已复制命令行：${cliCmd}` : '复制失败', ok ? 'ok' : 'err')
            },
          }, '复制命令行一键补装'))))
    return wrap
  }

  function renderFaqTab() {
    const wrap = h('div', { class: 'help-section' })
    for (const item of (data.faqs || [])) {
      wrap.append(h('div', { class: 'card help-faq-card' },
        h('div', { class: 'help-faq-q' }, item.q),
        h('div', { class: 'help-faq-a' }, item.a)))
    }
    return wrap
  }

  function renderActive() {
    body.innerHTML = ''
    if (!data || !data.ok) {
      body.append(emptyState('加载帮助信息失败', (data && data.error) || '请确认 Novabot 后端正在运行', 'info'))
      return
    }
    if (activeTab === 'install') body.append(renderInstallTab())
    else if (activeTab === 'modules') body.append(renderModulesTab())
    else if (activeTab === 'agent') body.append(renderAgentTab())
    else body.append(renderFaqTab())
  }

  renderTabs()
  await loadGuide()
  renderActive()
}

// 快捷键 F1 或 Ctrl+/ 直接打开帮助窗口
document.addEventListener('keydown', e => {
  if (e.key === 'F1' || ((e.ctrlKey || e.metaKey) && e.key === '/')) {
    e.preventDefault()
    if (_helpModalEl) closeHelpModal()
    else openHelpModal('install')
  } else if (e.key === 'Escape' && _helpModalEl) {
    closeHelpModal()
  }
})
