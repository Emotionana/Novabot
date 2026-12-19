/* ============================================================
   概览
   ============================================================ */
async function renderOverview() {
  const mySeq = _navSeq
  // 第一阶段：只等最轻最快的 4 个核心状态接口（~15ms），立刻出首屏
  const [info, gw, col, safety] = await Promise.all([
    api('/api/info' + accQuery()),
    api('/api/gateway/status').catch(() => ({ enabled: false })),
    api('/api/collab/status' + accQuery()).catch(() => null),
    api('/api/system/safety').catch(() => ({ master_enabled: true, dry_run: false })),
  ])
  if (mySeq !== _navSeq) return
  const main = $('#main')
  main.innerHTML = ''

  const wrap = h('div', { class: 'main-inner' })
  main.append(wrap)

  wrap.append(pageHead(
    '运行概览',
    `v${info.version} · ${accountLabel()}`,
    h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openSimulatorDrawer() }, '🧪 权限模拟与试聊'),
    h('button', { class: 'btn btn-secondary btn-sm', onclick: () => go('platform') }, '模型与联动'),
  ))

  // 顶部全局运行总控条（整机生效）
  const masterSw = h('div', { class: 'switch' + (safety.master_enabled !== false ? ' on' : '') })
  masterSw.addEventListener('click', async () => {
    const nv = !masterSw.classList.contains('on')
    masterSw.classList.toggle('on', nv)
    await saveSettingUnified('runtime.master_enabled', nv, { onAfter: () => { checkStatus(); renderOverview() } })
  })
  const drySw = h('div', { class: 'switch' + (safety.dry_run ? ' on' : '') })
  drySw.addEventListener('click', async () => {
    const nv = !drySw.classList.contains('on')
    drySw.classList.toggle('on', nv)
    await saveSettingUnified('runtime.dry_run', nv, { onAfter: () => { checkStatus(); renderOverview() } })
  })
  wrap.append(h('div', { class: 'global-control-bar' },
    h('div', { class: 'global-control-group' },
      h('span', { class: 's-scope s-scope-global' }, '🌐 系统全局总控'),
      h('div', { class: 'global-ctrl-item' }, masterSw, h('span', {}, safety.master_enabled !== false ? '消息发送总开关：开' : '消息发送总开关：已暂停')),
      h('div', { class: 'global-ctrl-item' }, drySw, h('span', {}, safety.dry_run ? '全局试运行：开（不真发）' : '全局试运行：关'))),
    h('div', { class: 'global-control-group' },
      h('button', { class: 'btn btn-ghost btn-sm', onclick: () => go('permissions', 'approval') }, '审批策略'),
      h('button', { class: 'btn btn-ghost btn-sm', onclick: () => go('settings', 'system') }, '系统外观与备份'))))

  const dshHealthy = Boolean(col?.dsh?.healthy)
  const collabOn = Boolean(col?.collab_enabled)
  const isPureAgy = Boolean(col?.is_pure_antigravity || info?.is_pure_antigravity || col?.owner_plan?.agent_type === 'antigravity')
  const agyInstalled = Boolean(col?.antigravity?.installed)
  const agyModel = col?.antigravity?.model || 'gemini-4-neon'
  const agyEffort = String(col?.antigravity?.effort || 'low').toUpperCase()
  const apprMode = col?.approval?.mode || 'owner_auto'
  const apprLabel = apprMode === 'novabot_auto' ? 'Novabot 自动审批' : (apprMode === 'owner_auto' ? '主人自动放行' : (apprMode === 'manual_all' ? '全部手动审批' : '严格拦截'))

  // 首次上手与插件更新快捷横幅（异步检测，全部就绪且无更新时自动不显示）
  const onboardingSlot = h('div', {})
  wrap.append(onboardingSlot)
  api('/api/help/guide' + accQuery()).then((gd) => {
    if (mySeq !== _navSeq || !onboardingSlot.isConnected || !gd || !gd.ok) return
    const list = gd.checklist || []
    const doneCnt = list.filter(x => x.done).length
    const pItems = (gd.plugins && gd.plugins.items) || []
    const needsUpd = pItems.filter(p => p.needs_update)
    const missingForDetected = pItems.filter(p => p.runtime_detected && !p.installed)
    if (doneCnt >= list.length && !needsUpd.length && !missingForDetected.length) return

    const autoBtn = h('button', {
      class: 'btn btn-primary btn-sm',
      onclick: async () => {
        autoBtn.disabled = true
        autoBtn.textContent = '正在检测并安装…'
        const r = await api('/api/help/plugins/auto-setup' + accQuery(), { method: 'POST', body: {} })
          .catch(e => ({ ok: false, error: e.message }))
        autoBtn.disabled = false
        autoBtn.textContent = '⚡ 一键检测并安装/更新插件'
        const errs = (r && r.errors) || {}
        const errKeys = Object.keys(errs)
        if (!r || (!r.ok && errKeys.length)) {
          const detail = errKeys.map(k => `[${k}] ${errs[k]}`).join('\n\n') || (r && r.error) || '自动安装失败'
          showNoticeModal('部分插件自动安装失败 / Plugin Auto-Setup Error', detail, 'err', {
            aiPrompt: `请帮我排查并完成 Novabot 插件自动安装与连接。\n报错详情：\n${detail}`,
          })
          return
        }
        toast((r && r.summary) || '插件已自动安装并连接', 'ok')
        invalidateApiCache()
        renderOverview()
      },
    }, '⚡ 一键检测并安装/更新插件')

    const subText = needsUpd.length
      ? `检测到 ${needsUpd.map(p => p.id.toUpperCase()).join(' / ')} 插件有新版本可用，可一键覆盖更新。`
      : (missingForDetected.length
        ? `检测到本机已安装 ${missingForDetected.map(p => p.id.toUpperCase()).join(' / ')}，可一键自动装好插件并连通。`
        : `新设备上手进度 ${doneCnt}/${list.length}，点击一键安装插件或打开安装向导快速完成配置。`)

    onboardingSlot.innerHTML = ''
    onboardingSlot.append(h('div', { class: 'onboarding-banner' },
      h('div', {},
        h('div', { class: 'onboarding-banner-title' },
          needsUpd.length ? '🔄 检测到底座插件新版本' : '🚀 首次使用与插件快速就绪',
          h('span', { class: 'badge' }, `${doneCnt}/${list.length}`)),
        h('div', { class: 'onboarding-banner-sub' }, subText)),
      h('div', { class: 'onboarding-actions' },
        autoBtn,
        h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openHelpModal('install') }, '打开安装索引'),
        h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openHelpModal('agent') }, 'AI 一键安装'))))
  }).catch(() => {})

  // 四节点实时架构链路态势条（根据当前主底座动态适配，纯反重力模式下不再误报“等待 DSH 插件”）
  const engineNode3 = isPureAgy
    ? h('div', { class: 'arch-node is-primary', style: 'cursor:pointer', onclick: () => go('platform') },
        h('div', { class: 'arch-node-head' }, '③ 反重力独立主底座',
          h('span', { class: 'tag ' + (agyInstalled ? 'ok' : 'warn') }, agyInstalled ? '已就绪' : '未检测到 CLI')),
        h('div', { class: 'arch-node-desc' }, `模型：${agyModel} (${agyEffort}) · 独立对话、MCP 与原生多模态`))
    : h('div', { class: 'arch-node is-primary', style: 'cursor:pointer', onclick: () => go('platform') },
        h('div', { class: 'arch-node-head' }, '③ DSH 默认主底座',
          h('span', { class: 'tag ' + (dshHealthy ? 'ok' : 'warn') }, dshHealthy ? '在线连接' : '等待插件')),
        h('div', { class: 'arch-node-desc' }, '常规会话、工作区、视觉理解与兜底执行'))

  const engineNode4 = isPureAgy
    ? h('div', { class: 'arch-node', style: 'cursor:pointer', onclick: () => go('voice') },
        h('div', { class: 'arch-node-head' }, '④ 多模态与备用底座',
          h('span', { class: 'tag ok' }, '平台原生')),
        h('div', { class: 'arch-node-desc' }, `看图 / 听语音 / 唤醒看视频 · DSH 备用：${dshHealthy ? '在线' : '未启用'}`))
    : h('div', { class: 'arch-node', style: 'cursor:pointer', onclick: () => go('platform') },
        h('div', { class: 'arch-node-head' }, '④ 反重力衍生层',
          h('span', { class: 'tag ' + (collabOn ? 'accent' : '') }, collabOn ? '按勾选启用' : '未启用（走 DSH）')),
        h('div', { class: 'arch-node-desc' }, collabOn ? `模型：${agyModel}` : '可选按功能替代思考/回复/受控读写'))

  wrap.append(h('div', { class: 'arch-topology' },
    h('div', { class: 'arch-node', style: 'cursor:pointer', onclick: () => go('gateway') },
      h('div', { class: 'arch-node-head' }, '① QQ 接入网关',
        h('span', { class: 'tag ' + ((gw.summary?.online || 0) > 0 ? 'ok' : '') }, `${gw.summary?.online ?? 0} 在线`)),
      h('div', { class: 'arch-node-desc' }, info.gateway_enabled ? 'OneBot 事件流与多账号隔离运行中' : '接入总开关未启用')),
    h('div', { class: 'arch-node', style: 'cursor:pointer', onclick: () => openApprovalsDrawer() },
      h('div', { class: 'arch-node-head' }, '② 权限与审批核',
        h('span', { class: 'tag ' + (col?.pending_count ? 'warn' : 'ok') }, col?.pending_count ? `${col.pending_count} 待批` : apprLabel)),
      h('div', { class: 'arch-node-desc' }, 'PermissionService 唯一权限来源 · 每轮重算 caps')),
    engineNode3,
    engineNode4,
  ))

  // 第二阶段分段槽位：先放占位，统计与生活状态异步到达后无感填入
  const statGrid = h('div', { class: 'stat-grid' },
    stat('今日消息', '…', ''),
    stat('总记录', '…', ''),
    stat('人物', '…', ''),
    stat('事实', '…', ''),
    stat('数据库', '…', ''),
    stat('在线账号', gw.summary?.online ?? 0, '个'),
  )
  wrap.append(statGrid)

  const runModeTag = isPureAgy
    ? h('span', { class: 'tag ok' }, '纯反重力独立主底座')
    : (collabOn ? h('span', { class: 'tag ok' }, 'DSH × 反重力协同') : h('span', { class: 'tag' }, '常规 DSH / API'))

  const cfgCard = h('div', { class: 'card', style: 'margin:0' },
    h('div', { class: 'card-title' }, '当前生效配置'),
    h('dl', { class: 'kv-grid' },
      h('dt', {}, '数据库'), h('dd', {}, info.db || '—'),
      h('dt', {}, '主模型底座'), h('dd', {}, info.llm_default || h('span', { class: 'tag' }, '未配置')),
      h('dt', {}, '当前人格'), h('dd', {}, info.persona_default || h('span', { class: 'tag' }, '未配置')),
      h('dt', {}, '语音合成'), h('dd', {}, tagOf(info.voice_enabled, '开', '关')),
      h('dt', {}, '运行模式'), h('dd', {}, runModeTag),
    ))

  const proSlot = h('div', { class: 'card', style: 'margin:0' },
    h('div', { class: 'card-title' }, '主动搭话与生活状态'),
    h('div', { class: 'muted', style: 'font-size:12px' }, '加载状态中…'))
  wrap.append(h('div', { class: 'overview-two-col' }, cfgCard, proSlot))

  const distSlot = h('div', {})
  wrap.append(distSlot)

  // 异步回填：统计与数据分布（避免全表 COUNT 阻塞首屏）
  api('/api/data/stats' + accQuery()).then((stats) => {
    if (mySeq !== _navSeq || !statGrid.isConnected) return
    const t = stats.tables || {}
    const total = Object.values(t).reduce((a, b) => a + b, 0)
    statGrid.innerHTML = ''
    statGrid.append(
      stat('今日消息', stats.today_episodes ?? 0, '条'),
      stat('总记录', total, '条'),
      stat('人物', t.people ?? 0, '个'),
      stat('事实', t.facts ?? 0, '条'),
      stat('数据库', stats.db_size || '—', ''),
      stat('在线账号', gw.summary?.online ?? 0, '个'),
    )
    const rows = Object.entries(t).filter(([, v]) => v > 0).sort((a, b) => b[1] - a[1])
    if (rows.length) {
      distSlot.innerHTML = ''
      distSlot.append(h('div', { class: 'card' },
        h('div', { class: 'card-title' }, '数据分布'),
        h('div', { class: 'table-wrap' },
          h('table', {},
            h('thead', {}, h('tr', {},
              h('th', {}, '表'), h('th', { class: 'num' }, '行数'))),
            h('tbody', {}, ...rows.map(([k, v]) => h('tr', {},
              h('td', {}, k), h('td', { class: 'num' }, v))))))))
    }
  }).catch(() => {})

  // 异步回填：生活卡片
  api('/api/proactive/status' + accQuery()).catch(() => null).then((pro) => {
    if (mySeq !== _navSeq || !proSlot.isConnected) return
    const proEl = proactiveCard(pro)
    proEl.style.margin = '0'
    proSlot.replaceWith(proEl)
  })
}

function stat(label, value, unit) {
  const isTextVal = typeof value === 'string' && value.length >= 6
  return h('div', { class: 'stat' },
    h('div', { class: 'stat-label' }, label),
    h('div', { class: 'stat-value' + (isTextVal ? ' stat-value-text' : ''), title: typeof value === 'string' ? value : '' },
      typeof value === 'number' ? fmtNum(value) : value,
      unit ? h('span', { class: 'stat-unit' }, unit) : null))
}

function tagOf(on, yes, no) {
  return h('span', { class: 'tag ' + (on ? 'ok' : '') }, on ? yes : no)
}

function proactiveCard(pro) {
  const card = h('div', { class: 'card' },
    h('div', { class: 'card-title' }, '主动搭话与生活状态'))
  if (!pro || !pro.ok) {
    card.append(h('div', { class: 'proactive-hint' }, '接口没响应'))
    return card
  }

  const accounts = pro.accounts || []
  const candidates = accounts
    .flatMap(a => (a.candidates || []).map(c => ({ ...c, account_id: a.id })))
    .sort((a, b) => b.score - a.score)
  const top = candidates[0]

  card.append(h('div', { class: 'proactive-head' },
    h('span', { class: 'tag ' + (pro.enabled ? 'ok' : '') }, pro.enabled ? '开' : '关'),
    h('span', { class: 'proactive-meta' }, `今日已发 ${pro.today_sent || 0} 条`),
    h('span', { class: 'proactive-meta' },
      accounts.length ? `在线 ${accounts.length} 个账号` : '没有在线账号'),
  ))

  if (!pro.enabled) {
    card.append(h('div', { class: 'proactive-hint' },
      '关着。建议先开「只算不发」跑一天，看候选和理由，再真发。'))
  } else if (!top) {
    card.append(h('div', { class: 'proactive-hint' },
      '现在没有合适的候选人（安静时段 / 沉默不够 / 今日上限 / 退避中）。'))
  } else {
    card.append(h('div', { class: 'proactive-cand' },
      h('b', {}, top.name),
      h('span', { class: 'proactive-score' }, Number(top.score).toFixed(2)),
      h('div', { class: 'proactive-reason' }, top.reason || ''),
    ))
  }

  const previewBox = h('div', { class: 'proactive-preview' })
  const previewBtn = h('button', {
    class: 'btn btn-ghost btn-sm',
    onclick: async () => {
      previewBtn.disabled = true
      previewBox.textContent = '算一下…'
      try {
        const r = await api('/api/proactive/preview', { method: 'POST', body: {} })
        const d = (r.decisions || [])[0]
        if (!d) previewBox.textContent = '没有候选'
        else if (d.status === 'preview') previewBox.textContent = `「${d.name}」→ ${d.message}`
        else previewBox.textContent = `不发：${d.reason || d.status}`
      } catch (e) {
        previewBox.textContent = '预览失败：' + e.message
      } finally {
        previewBtn.disabled = false
      }
    },
  }, '预览一下')

  card.append(h('div', { class: 'proactive-actions' },
    previewBtn,
    h('button', { class: 'btn btn-ghost btn-sm', onclick: () => go('proactive') }, '打开生活'),
    previewBox,
  ))
  return card
}

function openReminderEditModal(r) {
  const mask = h('div', { class: 'modal-mask' })
  const text = h('input', { type: 'text', class: 'wide', value: r.text })
  const d = new Date(r.due_at * 1000)
  const pad = n => String(n).padStart(2, '0')
  const when = h('input', {
    type: 'text', class: 'wide',
    value: `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`,
    placeholder: '10分钟后 / 明天 09:30',
  })
  const modal = h('div', { class: 'modal' },
    h('div', { class: 'modal-head' }, h('div', { class: 'modal-title' }, '修改提醒')),
    h('div', { class: 'modal-body' },
      h('div', { class: 'form-row' }, h('label', {}, '内容'), text),
      h('div', { class: 'form-row' }, h('label', {}, '时间'), when)),
    h('div', { class: 'modal-foot' },
      h('button', { class: 'btn btn-ghost', onclick: () => close() }, '取消'),
      h('button', {
        class: 'btn btn-primary',
        onclick: async () => {
          try {
            const r2 = await api(`/api/tools/reminders/${r.id}`, {
              method: 'PATCH', body: { text: text.value.trim(), when: when.value.trim() },
            })
            if (!r2.ok) return toast(r2.error || '保存失败', 'err')
            close(); toast('已改到 ' + r2.due, 'ok'); go('workbench')
          } catch (e) { toast('保存失败：' + e.message, 'err') }
        },
      }, '保存')),
  )
  mask.append(modal)
  document.body.append(mask)
  requestAnimationFrame(() => mask.classList.add('show'))
  function close() {
    mask.classList.remove('show')
    setTimeout(() => mask.remove(), 180)
  }
  mask.addEventListener('click', e => { if (e.target === mask) close() })
}

async function openDocPreview(id, title) {
  try {
    const r = await api(`/api/knowledge/docs/${id}`)
    if (!r.ok) return toast(r.error || '读不到文档', 'err')
    const mask = h('div', { class: 'modal-mask' })
    const body = h('div', {
      class: 'modal-body',
      style: 'max-height:56vh;overflow:auto;white-space:pre-wrap;font-size:12.5px;line-height:1.65',
    }, r.doc.text || '')
    const modal = h('div', { class: 'modal' },
      h('div', { class: 'modal-head' }, h('div', { class: 'modal-title' }, title || r.doc.title)),
      body,
      h('div', { class: 'modal-foot' },
        h('button', { class: 'btn btn-ghost', onclick: () => close() }, '关闭')),
    )
    mask.append(modal)
    document.body.append(mask)
    requestAnimationFrame(() => mask.classList.add('show'))
    function close() {
      mask.classList.remove('show')
      setTimeout(() => mask.remove(), 180)
    }
    mask.addEventListener('click', e => { if (e.target === mask) close() })
  } catch (e) { toast('读取失败：' + e.message, 'err') }
}

function openNoteEditModal(n) {
  const mask = h('div', { class: 'modal-mask' })
  const title = h('input', { type: 'text', class: 'wide', value: n.title || '' })
  const body = h('textarea', { style: 'min-height:120px' })
  body.value = n.body || ''
  const modal = h('div', { class: 'modal' },
    h('div', { class: 'modal-head' }, h('div', { class: 'modal-title' }, '编辑笔记')),
    h('div', { class: 'modal-body' },
      h('div', { class: 'form-row' }, h('label', {}, '标题'), title),
      h('div', { class: 'form-row' }, h('label', {}, '内容'), body)),
    h('div', { class: 'modal-foot' },
      h('button', { class: 'btn btn-ghost', onclick: () => close() }, '取消'),
      h('button', {
        class: 'btn btn-primary',
        onclick: async () => {
          try {
            const r = await api(`/api/tools/notes/${n.id}`, {
              method: 'PATCH', body: { title: title.value.trim(), body: body.value.trim() },
            })
            if (!r.ok) return toast(r.error || '保存失败', 'err')
            close(); toast('已保存', 'ok'); go('workbench')
          } catch (e) { toast('保存失败：' + e.message, 'err') }
        },
      }, '保存')),
  )
  mask.append(modal)
  document.body.append(mask)
  requestAnimationFrame(() => mask.classList.add('show'))
  function close() {
    mask.classList.remove('show')
    setTimeout(() => mask.remove(), 180)
  }
  mask.addEventListener('click', e => { if (e.target === mask) close() })
}

/* ============================================================
   工作台
   ============================================================ */
const MODULE_TARGETS = {
  hippocampus: { group: '记忆' }, cortex: { group: '记忆' },
  amygdala: { group: '记忆' }, graph: { group: '记忆' },
  profile: { group: '记忆' }, recall: { group: '记忆' },
  coref: { group: '记忆' }, distill: { group: '记忆' },
  vector: { group: '记忆' },
  persona: { page: 'persona' },
  voice: { page: 'voice' },
  knowledge: { page: 'workbench' },
  llm: { group: '模型' },
  tokens: { group: '模型' },
  gateway: { group: '接入' },
  proactive: { group: '生活' },
  tools: { group: '工具' },
  asr: { group: '语音' },
}

function gotoModule(m) {
  const target = MODULE_TARGETS[m.id] || MODULE_TARGETS[m.id.toLowerCase()]
  if (!target) return toast('这个模块没有可调参数', '')
  if (target.page) return go(target.page)
  try { localStorage.setItem('novabot-settings-group', target.group) } catch {}
  go('settings', 'expert')
}

async function renderWorkbench() {
  const mySeq = _navSeq
  const [notesRes, remRes, modRes, callRes, docRes] = await Promise.all([
    api('/api/tools/notes?limit=50' + accQuery('&')).catch(() => ({ notes: [] })),
    api('/api/tools/reminders?limit=50' + accQuery('&')).catch(() => ({ reminders: [] })),
    api('/api/system/modules' + accQuery()).catch(() => ({ modules: [], summary: {} })),
    api('/api/tools/calls?limit=50' + accQuery('&')).catch(() => ({ calls: [] })),
    api('/api/knowledge/docs' + accQuery()).catch(() => ({ docs: [] })),
  ])
  if (mySeq !== _navSeq) return
  const main = $('#main')
  main.innerHTML = ''
  const wrap = h('div', { class: 'main-inner' })
  main.append(wrap)
  const notes = notesRes.notes || []
  const reminders = remRes.reminders || []
  const modules = modRes.modules || []
  const calls = callRes.calls || []
  const docs = docRes.docs || []
  const pending = reminders.filter(r => r.status === 'pending')
  const okModules = modules.filter(m => m.status === 'ok').length

  wrap.append(pageHead('工作台', `笔记、提醒和模块状态 · ${accountLabel()}`))

  wrap.append(h('div', { class: 'stat-grid' },
    stat('笔记', notes.length, '条'),
    stat('待提醒', pending.length, '条'),
    stat('文档', docs.length, '篇'),
    stat('工具调用', calls.length, '次'),
    stat('模块正常', `${okModules}/${modules.length}`, ''),
  ))

  // 左侧：笔记
  const noteList = h('div', { class: 'wb-list' })
  const noteSearch = h('input', {
    type: 'text', class: 'wide', placeholder: '搜索笔记',
    oninput: () => {
      const q = noteSearch.value.trim().toLowerCase()
      for (const row of noteList.children) {
        if (row.dataset.text === undefined) continue
        row.style.display = !q || row.dataset.text.includes(q) ? '' : 'none'
      }
    },
  })
  const noteTitle = h('input', { type: 'text', class: 'wide', placeholder: '标题（可空）' })
  const noteBody = h('textarea', { placeholder: '笔记内容', style: 'min-height:84px' })
  const editor = h('div', { class: 'wb-editor' }, noteTitle, noteBody,
    h('div', { style: 'display:flex;gap:8px;justify-content:flex-end' },
      h('button', {
        class: 'btn btn-ghost btn-sm',
        onclick: () => { editor.style.display = 'none' },
      }, '取消'),
      h('button', {
        class: 'btn btn-primary btn-sm',
        onclick: async () => {
          const body = noteBody.value.trim()
          if (!body) return toast('内容不能为空', 'err')
          try {
            const r = await api('/api/tools/notes', {
              method: 'POST',
              body: { title: noteTitle.value.trim(), body, account_id: currentAccount },
            })
            if (!r.ok) return toast(r.error || '保存失败', 'err')
            toast('已记下', 'ok')
            go('workbench')
          } catch (e) { toast('保存失败：' + e.message, 'err') }
        },
      }, '保存'),
    ))
  editor.style.display = 'none'

  const newBtn = h('button', {
    class: 'btn btn-ghost btn-sm',
    onclick: () => {
      editor.style.display = editor.style.display === 'none' ? 'grid' : 'none'
      if (editor.style.display === 'grid') noteBody.focus()
    },
  }, '新建笔记')

  for (const n of notes) {
    const row = h('div', { class: 'wb-row' },
      h('div', { class: 'wb-row-main' },
        h('div', { class: 'wb-row-title' }, n.title || '（无标题）'),
        h('div', { class: 'wb-row-sub' }, n.body || ''),
      ),
      h('div', { class: 'wb-row-side' },
        h('span', { class: 'wb-time' }, fmtTime(n.created_at)),
        h('button', {
          class: 'btn btn-ghost btn-sm',
          onclick: () => openNoteEditModal(n),
        }, '编辑'),
        h('button', {
          class: 'btn btn-ghost btn-sm',
          onclick: async () => {
            if (!confirm('删除这条笔记？')) return
            await api(`/api/tools/notes/${n.id}`, { method: 'DELETE' })
            toast('已删除', 'ok')
            go('workbench')
          },
        }, '删除'),
      ),
    )
    row.dataset.text = `${n.title || ''} ${n.body || ''}`.toLowerCase()
    noteList.append(row)
  }
  if (!notes.length) noteList.append(h('div', { class: 'wb-empty' }, '还没有笔记。点「新建笔记」写第一条。'))

  const notesCard = h('div', { class: 'card' },
    h('div', { class: 'wb-card-head' },
      h('div', { class: 'card-title' }, '笔记'),
      newBtn,
    ),
    noteSearch,
    editor,
    noteList,
  )

  // 右侧：提醒
  const remList = h('div', { class: 'wb-list' })
  const remText = h('input', { type: 'text', class: 'wide', placeholder: '提醒内容' })
  const remWhen = h('input', { type: 'text', class: 'wide', placeholder: '10分钟后 / 明天 09:30' })
  const remPresets = h('div', { class: 'wb-presets' },
    ...['10分钟后', '1小时后', '明天 09:00'].map(x => h('button', {
      class: 'btn btn-ghost btn-sm', type: 'button',
      onclick: () => { remWhen.value = x; remWhen.focus() },
    }, x)))
  const remForm = h('div', { class: 'wb-editor' },
    remText, remWhen, remPresets,
    h('div', { style: 'display:flex;justify-content:flex-end' },
      h('button', {
        class: 'btn btn-primary btn-sm',
        onclick: async () => {
          try {
            const r = await api('/api/tools/reminders', {
              method: 'POST',
              body: {
                text: remText.value.trim(),
                when: remWhen.value.trim(),
                account_id: currentAccount,
              },
            })
            if (!r.ok) return toast(r.error || '添加失败', 'err')
            toast('好，' + r.due + ' 提醒你', 'ok')
            go('workbench')
          } catch (e) { toast('添加失败：' + e.message, 'err') }
        },
      }, '添加'),
    ))
  remForm.style.display = 'none'

  const remBtn = h('button', {
    class: 'btn btn-ghost btn-sm',
    onclick: () => {
      remForm.style.display = remForm.style.display === 'none' ? 'grid' : 'none'
      if (remForm.style.display === 'grid') remText.focus()
    },
  }, '加提醒')

  for (const r of reminders.slice(0, 20)) {
    const tag = r.status === 'pending' ? h('span', { class: 'tag accent' }, '待提醒')
      : r.status === 'sent' ? h('span', { class: 'tag ok' }, '已发送')
      : h('span', { class: 'tag' }, r.status)
    remList.append(h('div', { class: 'wb-row' },
      h('div', { class: 'wb-row-main' },
        h('div', { class: 'wb-row-title' }, r.text),
        h('div', { class: 'wb-row-sub' }, fmtDateTime(r.due_at)),
      ),
      h('div', { class: 'wb-row-side' }, tag,
        r.status === 'pending' ? h('button', {
          class: 'btn btn-ghost btn-sm',
          onclick: async () => {
            await api(`/api/tools/reminders/${r.id}`, { method: 'DELETE' })
            toast('已取消', 'ok')
            go('workbench')
          },
        }, '取消') : null,
      ),
    ))
  }
  if (!reminders.length) remList.append(h('div', { class: 'wb-empty' }, '没有提醒。加一条试试。'))

  const remCard = h('div', { class: 'card' },
    h('div', { class: 'wb-card-head' },
      h('div', { class: 'card-title' }, '提醒'),
      remBtn,
    ),
    remForm,
    remList,
  )

  wrap.append(h('div', { class: 'wb-grid' }, notesCard, remCard))

  // 文档知识库
  const docList = h('div', { class: 'wb-list' })
  const docResults = h('div', { class: 'wb-list' })
  docResults.style.display = 'none'
  let docTimer = 0
  const docSearch = h('input', {
    type: 'search', class: 'wb-search', placeholder: '搜文档内容',
    oninput: () => {
      clearTimeout(docTimer)
      docTimer = setTimeout(async () => {
        const q = docSearch.value.trim()
        if (!q) {
          docResults.style.display = 'none'
          docList.style.display = ''
          return
        }
        docList.style.display = 'none'
        docResults.style.display = ''
        docResults.innerHTML = ''
        try {
          const r = await api('/api/knowledge/search?q=' + encodeURIComponent(q) + accQuery('&'))
          const hits = r.hits || []
          if (!hits.length) {
            docResults.append(h('div', { class: 'wb-empty' }, `没搜到「${q}」`))
            return
          }
          for (const hit of hits) {
            docResults.append(h('div', { class: 'wb-row' },
              h('div', { class: 'wb-row-main' },
                h('div', { class: 'wb-row-title' }, `《${hit.title}》`),
                h('div', { class: 'wb-row-sub' }, String(hit.text || '').slice(0, 180)),
              ),
              h('div', { class: 'wb-row-side' },
                h('span', { class: 'wb-time' }, `${hit.source || ''} 第${hit.line_start}-${hit.line_end}行`)),
            ))
          }
        } catch (e) {
          docResults.append(h('div', { class: 'wb-empty' }, '搜索失败：' + e.message))
        }
      }, 250)
    },
  })
  const docTitle = h('input', { type: 'text', class: 'wide', placeholder: '文档标题' })
  const docSource = h('input', { type: 'text', class: 'wide', placeholder: '来源（文件名/链接，可空）' })
  const docText = h('textarea', { placeholder: '粘贴 .md / .txt 内容，或选文件（pdf/docx 直接导入）', style: 'min-height:96px' })
  const docFile = h('input', {
    type: 'file', accept: '.md,.markdown,.txt,.pdf,.docx',
    onchange: async () => {
      const f = docFile.files?.[0]
      if (!f) return
      const ext = (f.name.split('.').pop() || '').toLowerCase()
      if (ext === 'pdf' || ext === 'docx') {
        const fd = new FormData()
        fd.append('file', f)
        fd.append('account_id', currentAccount)
        try {
          const r = await fetch('/api/knowledge/import_file', {
            method: 'POST', body: fd,
            headers: panelToken ? { 'X-Panel-Token': panelToken } : {},
          })
          if (r.status === 401) { showLogin(); return }
          const data = await r.json()
          if (!data.ok) return toast(data.error || '导入失败', 'err')
          toast(`已导入 ${data.chunks} 片`, 'ok')
          go('workbench')
        } catch (e) { toast('导入失败：' + e.message, 'err') }
        return
      }
      docText.value = await f.text()
      if (!docTitle.value) docTitle.value = f.name.replace(/\.(md|markdown|txt)$/i, '')
      if (!docSource.value) docSource.value = f.name
    },
  })
  const docForm = h('div', { class: 'wb-editor' }, docFile, docTitle, docSource, docText,
    h('div', { style: 'display:flex;justify-content:flex-end' },
      h('button', {
        class: 'btn btn-primary btn-sm',
        onclick: async () => {
          const text = docText.value.trim()
          if (!text) return toast('内容不能为空', 'err')
          try {
            const r = await api('/api/knowledge/import', {
              method: 'POST',
              body: {
                title: docTitle.value.trim(),
                source: docSource.value.trim(),
                text,
                account_id: currentAccount,
              },
            })
            if (!r.ok) return toast(r.error || '导入失败', 'err')
            toast(`已导入 ${r.chunks} 片`, 'ok')
            go('workbench')
          } catch (e) { toast('导入失败：' + e.message, 'err') }
        },
      }, '导入'),
    ))
  docForm.style.display = 'none'
  const docBtn = h('button', {
    class: 'btn btn-ghost btn-sm',
    onclick: () => {
      docForm.style.display = docForm.style.display === 'none' ? 'grid' : 'none'
      if (docForm.style.display === 'grid') docTitle.focus()
    },
  }, '导入文档')

  for (const d of docs) {
    docList.append(h('div', { class: 'wb-row' },
      h('div', { class: 'wb-row-main' },
        h('div', {
          class: 'wb-row-title', style: 'cursor:pointer',
          onclick: () => openDocPreview(d.id, d.title),
        }, d.title),
        h('div', { class: 'wb-row-sub' },
          `${d.source || '未标来源'} · ${d.chunks} 片 · ${fmtDateTime(d.created_at)}`),
      ),
      h('div', { class: 'wb-row-side' },
        h('button', {
          class: 'btn btn-ghost btn-sm',
          onclick: async () => {
            if (!confirm(`删除文档「${d.title}」？`)) return
            await api(`/api/knowledge/docs/${d.id}`, { method: 'DELETE' })
            toast('已删除', 'ok')
            go('workbench')
          },
        }, '删除'),
      ),
    ))
  }
  if (!docs.length) docList.append(h('div', { class: 'wb-empty' }, '还没有文档。粘贴一篇 md/txt 试试，回答会带来源。'))

  wrap.append(h('div', { class: 'card' },
    h('div', { class: 'wb-card-head' },
      h('div', { class: 'card-title' }, '文档知识库'),
      h('div', { class: 'wb-head-actions' }, docSearch, docBtn),
    ),
    docForm,
    docResults,
    docList,
  ))

  // 模块状态：默认只显示不是 ok 的，点按钮看全部
  const tone = { ok: 'ok', warn: 'warn', missing: 'err', off: '' }
  let showAllModules = false
  const modBody = h('tbody')
  const paintModules = () => {
    modBody.innerHTML = ''
    const list = showAllModules ? modules : modules.filter(m => m.status === 'warn' || m.status === 'missing')
    if (!list.length) {
      modBody.append(h('tr', {}, h('td', { colspan: '3', style: 'color:var(--text-tertiary)' },
        '没有需要处理的模块')))
      return
    }
    for (const m of list) {
      modBody.append(h('tr', {
        class: 'module-row',
        title: '打开这个模块的设置',
        onclick: () => gotoModule(m),
      },
        h('td', {}, m.name),
        h('td', {}, h('span', { class: 'tag ' + tone[m.status] }, m.status)),
        h('td', { style: 'color:var(--text-tertiary)' }, m.detail || '',
          h('span', { class: 'module-arrow' }, ' →')),
      ))
    }
  }
  paintModules()
  const modToggle = h('button', {
    class: 'btn btn-ghost btn-sm',
    onclick: () => {
      showAllModules = !showAllModules
      modToggle.textContent = showAllModules ? '只看异常' : '显示全部'
      paintModules()
    },
  }, '显示全部')

  wrap.append(h('div', { class: 'card' },
    h('div', { class: 'wb-card-head' },
      h('div', { class: 'card-title' }, '模块状态'),
      modToggle,
    ),
    h('div', { class: 'table-wrap' },
      h('table', {},
        h('thead', {}, h('tr', {}, h('th', {}, '模块'), h('th', {}, '状态'), h('th', {}, '说明'))),
        modBody,
      )),
  ))
}

/* ============================================================
   人物
   ============================================================ */

let _avatarObserver = null
function _ensureAvatarObserver() {
  if (_avatarObserver || typeof IntersectionObserver === 'undefined') return _avatarObserver
  _avatarObserver = new IntersectionObserver((entries) => {
    for (const e of entries) {
      if (!e.isIntersecting) continue
      const img = e.target
      const src = img.dataset.src
      if (src) {
        img.src = src
        delete img.dataset.src
      }
      _avatarObserver.unobserve(img)
    }
  }, { rootMargin: '120px' })
  return _avatarObserver
}

function personAvatar(p, size = 'md') {
  const name = String(p.name || p.qq || '?').trim()
  const initial = (name.slice(0, 1) || '?').toUpperCase()
  const box = h('div', { class: `avatar avatar-${size}`, 'aria-hidden': 'true' },
    h('span', { class: 'avatar-initial' }, initial))
  const qq = String(p.qq || '')
  const url = p.avatar || (/^\d+$/.test(qq) ? `https://q1.qlogo.cn/g?b=qq&nk=${qq}&s=100` : '')
  if (url) {
    const img = h('img', { 'data-src': url, alt: '', loading: 'lazy', decoding: 'async', referrerpolicy: 'no-referrer' })
    img.addEventListener('error', () => { img.style.display = 'none' })
    box.append(img)
    const obs = _ensureAvatarObserver()
    if (obs) obs.observe(img)
    else img.src = url
  }
  return box
}

function personTitle(p) {
  return h('div', { class: 'person-title' },
    h('span', { class: 'person-name' }, p.name || p.qq || '未命名'),
    p.is_owner ? h('span', { class: 'tag accent' }, '主人') : null)
}

async function renderPeople(container = null) {
  const wrap = container || (() => {
    const main = $('#main')
    main.innerHTML = ''
    const w = h('div', { class: 'main-inner' })
    main.append(w)
    return w
  })()

  let sort = 'recent'
  let layout = 'list'
  try {
    sort = localStorage.getItem('novabot-people-sort') || 'recent'
    layout = localStorage.getItem('novabot-people-layout') || 'list'
  } catch {}
  if (!['recent', 'messages', 'affection', 'familiarity', 'name', 'first'].includes(sort)) sort = 'recent'
  if (!['list', 'two', 'three'].includes(layout)) layout = 'list'

  if (!container) wrap.append(pageHead('人物', '记住的每个人 · 头像 / 排序 / 三种视图'))

  const search = h('input', {
    type: 'search', class: 'people-search', autocomplete: 'off',
    placeholder: '搜名字、别名或 QQ',
  })
  const sortSel = h('select', { class: 'people-sort', 'aria-label': '人物排序' },
    h('option', { value: 'recent' }, '最近出现'),
    h('option', { value: 'messages' }, '消息最多'),
    h('option', { value: 'affection' }, '好感最高'),
    h('option', { value: 'familiarity' }, '熟悉度最高'),
    h('option', { value: 'name' }, '称呼排序'),
    h('option', { value: 'first' }, '最早认识'))
  sortSel.value = sort

  const layoutBar = h('div', { class: 'people-layout', role: 'group', 'aria-label': '人物视图' })
  const layouts = [['list', '单列'], ['two', '双列'], ['three', '三列']]
  const layoutBtns = {}
  for (const [id, label] of layouts) {
    const b = h('button', {
      type: 'button', class: 'people-layout-btn' + (layout === id ? ' on' : ''),
      title: id === 'list' ? '单列列表' : (id === 'two' ? '双列宽卡片' : '三列卡片'),
      onclick: () => {
        layout = id
        try { localStorage.setItem('novabot-people-layout', id) } catch {}
        for (const [k, el] of Object.entries(layoutBtns)) el.classList.toggle('on', k === id)
        if (peopleCache.length) render(peopleCache, totalCache)
      },
    }, label)
    layoutBtns[id] = b
    layoutBar.append(b)
  }

  const count = h('span', { class: 'people-count' }, '')
  wrap.append(h('div', { class: 'card people-toolbar' },
    h('div', { class: 'people-search-box' }, icon('search'), search),
    h('div', { class: 'people-tools' }, sortSel, layoutBar, count),
  ))

  const box = h('div', {})
  wrap.append(box)
  let peopleCache = []
  let totalCache = 0
  let hasMore = false
  let reqSeq = 0
  let loadingMore = false
  let timer
  const PAGE_SIZE = 40

  const empty = (q) => emptyState(
    q ? '没搜到' : '还没有记录到人',
    q ? '换个名字或 QQ 试试' : '收到消息、蒸馏人物之后，这里会出现头像和画像',
    'user')

  const ownerBadge = (p) => p.is_owner ? h('span', { class: 'tag accent' }, '主人') : null

  const personLine = (p) => h('div', { class: 'person-line' },
    personAvatar(p, 'sm'),
    h('div', { class: 'person-line-body' },
      h('div', { class: 'person-line-name' }, p.name || p.qq || '未命名', ownerBadge(p)),
      h('div', { class: 'person-line-sub' }, p.style || '—')));

  function renderList(ps) {
    return h('div', { class: 'card people-list-card' },
      h('div', { class: 'table-wrap' },
        h('table', { class: 'people-table' },
          h('thead', {}, h('tr', {},
            h('th', {}, '称呼'), h('th', {}, 'QQ'), h('th', {}, '熟悉度'), h('th', {}, '好感'),
            h('th', { class: 'num' }, '消息'), h('th', { class: 'num' }, '最后出现'))),
          h('tbody', {}, ...ps.map(p => h('tr', {
            class: 'clickable', onclick: () => showPerson(p.qq),
          },
            h('td', {}, personLine(p)),
            h('td', { class: 'num person-qq' }, p.qq),
            h('td', { class: 'num' }, relPct(p.familiarity)),
            h('td', { class: 'num' }, relPct(p.affection)),
            h('td', { class: 'num' }, fmtNum(p.msg_count || 0)),
            h('td', { class: 'num' }, fmtTime(p.last_seen)),
          ))))))
  }

  function personRow(p) {
    return h('div', { class: 'person-card person-row clickable', onclick: () => showPerson(p.qq) },
      personAvatar(p, 'md'),
      h('div', { class: 'person-row-body' },
        personTitle(p),
        h('div', { class: 'person-row-style' }, p.style || p.persona || '还没有说话方式记录'),
      ),
      h('div', { class: 'person-row-side' },
        h('div', { class: 'person-stat' }, h('b', {}, relPct(p.familiarity)), h('span', {}, '熟悉度')),
        h('div', { class: 'person-stat' }, h('b', {}, relPct(p.affection)), h('span', {}, '好感')),
        h('div', { class: 'person-stat' }, h('b', {}, fmtNum(p.msg_count || 0)), h('span', {}, '条消息')),
        h('div', { class: 'person-stat' }, fmtTime(p.last_seen)),
      ),
    )
  }

  function personTile(p) {
    return h('div', { class: 'person-card person-tile clickable', onclick: () => showPerson(p.qq) },
      h('div', { class: 'person-tile-head' },
        personAvatar(p, 'lg'),
        h('div', { class: 'person-tile-title' }, personTitle(p), h('div', { class: 'person-qq' }, 'QQ ' + p.qq))),
      h('div', { class: 'person-tile-style' }, p.style || p.persona || '还没有说话方式记录'),
      h('div', { class: 'person-tile-foot' },
        h('span', {}, `熟悉 ${relPct(p.familiarity)} · 好感 ${relPct(p.affection)}`),
        h('span', {}, `${fmtNum(p.msg_count || 0)} 条消息`),
        h('span', {}, fmtTime(p.last_seen))),
    )
  }

  function render(ps, total) {
    peopleCache = ps
    totalCache = total
    box.innerHTML = ''
    count.textContent = `已加载 ${ps.length} / ${total}`
    if (!ps.length) { box.append(empty(search.value.trim())); return }
    if (layout === 'two') {
      box.append(h('div', { class: 'people-grid people-grid-two' }, ...ps.map(personRow)))
    } else if (layout === 'three') {
      box.append(h('div', { class: 'people-grid people-grid-three' }, ...ps.map(personTile)))
    } else {
      box.append(renderList(ps))
    }
    if (hasMore) {
      const moreBtn = h('button', {
        type: 'button',
        class: 'btn btn-ghost btn-sm',
        onclick: () => load(true),
      }, `加载更多（剩余 ${Math.max(0, total - ps.length)} 人）`)
      box.append(h('div', { class: 'people-more-bar' }, moreBtn))
    }
  }

  async function load(append = false) {
    if (append && (loadingMore || !hasMore)) return
    const my = ++reqSeq
    loadingMore = append
    const offset = append ? peopleCache.length : 0
    if (!append) {
      box.innerHTML = ''
      box.append(h('div', { class: 'empty' }, h('div', { class: 'skeleton', style: 'width:180px' })))
    }
    try {
      const q = search.value.trim()
      const r = await api(`/api/data/people?limit=${PAGE_SIZE}&offset=${offset}&sort=${encodeURIComponent(sort)}&q=${encodeURIComponent(q)}` + accQuery('&'))
      if (my !== reqSeq) return
      const next = append ? [...peopleCache, ...(r.people || [])] : (r.people || [])
      hasMore = Boolean(r.has_more)
      render(next, r.total || next.length)
    } catch (e) {
      if (my !== reqSeq) return
      if (!append) {
        box.innerHTML = ''
        box.append(h('div', { class: 'card' },
          emptyState('人物档案加载失败', e.message || '请稍后重试', 'info'),
          h('div', { style: 'display:flex;justify-content:center;margin-top:8px' },
            h('button', { class: 'btn btn-primary btn-sm', onclick: () => load(false) }, '重新加载'))))
      } else {
        toast('加载更多失败：' + e.message, 'err')
      }
    } finally {
      loadingMore = false
    }
  }

  search.addEventListener('input', () => {
    clearTimeout(timer)
    timer = setTimeout(() => load(false), 260)
  })
  sortSel.addEventListener('change', () => {
    sort = sortSel.value
    try { localStorage.setItem('novabot-people-sort', sort) } catch {}
    load(false)
  })
  await load(false)
}

const relPct = (v) => Math.round(Math.max(0, Math.min(1, Number(v || 0))) * 100) + '%'

async function showPerson(qq) {
  const r = await api('/api/data/person/' + qq + accQuery())
  if (!r.ok) return toast(r.error || '读不到', 'err')
  const p = r.person

  const main = $('#main')
  main.innerHTML = ''
  const wrap = h('div', { class: 'main-inner' })
  main.append(wrap)

  wrap.append(pageHead(p.name || p.qq, `QQ ${p.qq}`,
    h('button', { class: 'btn btn-ghost', onclick: () => go('people') },
      icon('arrow'), '返回')))

  const savePersonField = async (body) => {
    const r = await api('/api/data/person/' + qq + '/edit', {
      method: 'POST', headers: { 'X-Novabot-Edit': '1' },
      body: { account_id: currentAccount || '', ...body },
    }).catch(e => ({ ok: false, error: e.message }))
    if (!r.ok) {
      toast(r.error || '保存失败', 'err')
      return false
    }
    showPerson(qq)
    return true
  }
  const inlineTextField = (value, field) => {
    const dd = h('dd', { class: 'memory-editable', title: '点击编辑' }, value || '—')
    dd.addEventListener('click', () => {
      const input = h('input', { type: 'text', class: 'wide', style: 'min-width:240px' })
      input.value = value || ''
      dd.replaceWith(input)
      input.focus()
      let done = false
      const cancel = () => {
        if (done) return
        done = true
        input.replaceWith(dd)
      }
      const commit = async () => {
        if (done) return
        done = true
        const next = input.value.trim()
        if (next === String(value || '')) { input.replaceWith(dd); return }
        const saved = await savePersonField({ [field]: next })
        if (!saved) input.replaceWith(dd)
      }
      input.addEventListener('blur', commit)
      input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') { e.preventDefault(); input.blur() }
        if (e.key === 'Escape') cancel()
      })
    })
    return dd
  }
  const inlinePercentField = (value, field, locked, lockText) => {
    const pct = Math.round(Math.max(0, Math.min(1, Number(value || 0))) * 100)
    if (locked) return h('dd', { class: 'muted' }, pct + '% · ' + lockText)
    const dd = h('dd', { class: 'memory-editable', title: '点击编辑' }, pct + '%')
    dd.addEventListener('click', () => {
      const input = h('input', { type: 'number', min: '0', max: '100', step: '1', style: 'width:100px' })
      input.value = String(pct)
      dd.replaceWith(input)
      input.focus()
      let done = false
      const cancel = () => {
        if (done) return
        done = true
        input.replaceWith(dd)
      }
      const commit = async () => {
        if (done) return
        done = true
        const next = Math.max(0, Math.min(100, Number(input.value) || 0)) / 100
        if (Math.abs(next - Number(value || 0)) < 0.001) { input.replaceWith(dd); return }
        const saved = await savePersonField({ [field]: next })
        if (!saved) input.replaceWith(dd)
      }
      input.addEventListener('blur', commit)
      input.addEventListener('keydown', (e) => {
        if (e.key === 'Enter') { e.preventDefault(); input.blur() }
        if (e.key === 'Escape') cancel()
      })
    })
    return dd
  }

  wrap.append(h('div', { class: 'card' },
    h('div', { class: 'person-detail-head' }, personAvatar(p, 'xl'),
      h('div', { class: 'card-title' }, '画像')),
    h('dl', { class: 'kv-grid' },
      h('dt', {}, '说话方式'), inlineTextField(p.style, 'style'),
      h('dt', {}, '性格'), inlineTextField(p.persona, 'persona'),
      h('dt', {}, '怎么应付'), inlineTextField(p.handle, 'handle'),
      h('dt', {}, '消息数'), h('dd', {}, String(p.msg_count || 0)),
      h('dt', {}, '熟悉度'), inlinePercentField(
        r.relation ? r.relation.familiarity : 0, 'familiarity',
        r.relation_locked && r.relation_locked.familiarity,
        '主人默认满熟悉度',
      ),
      h('dt', {}, '好感'), inlinePercentField(
        r.relation ? r.relation.affection : 0.5, 'affection',
        r.relation_locked && r.relation_locked.affection,
        '主人默认满好感',
      ),
      h('dt', {}, '最后出现'), h('dd', {}, fmtTime(p.last_seen)),
      h('dt', {}, ''), h('dd', { class: 'muted' }, '点击字段可直接编辑'),
    )))

  if ((r.group_names || []).length) {
    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'card-title' }, '群聊名片', h('span', { class: 'badge' }, String(r.group_names.length))),
      h('div', { class: 'group-name-list' },
        ...r.group_names.map(g => h('div', { class: 'group-name-row' },
          h('div', { class: 'group-name-main' },
            h('div', { class: 'group-name-title' }, g.title ? `群 ${g.title}` : `群 ${g.group_id}`),
            h('div', { class: 'group-name-card' }, g.card)),
          h('div', { class: 'group-name-time' }, fmtTime(g.last_seen)))))))
  }

  if ((r.facts || []).length) {
    const editHeaders = { 'X-Novabot-Edit': '1' }
    const factTiers = [[0, '永久'], [3, '重要 / 长期'], [2, '一般 / 中期'], [1, '临时 / 短期']]
    const editableFact = (f, tr) => {
      let text = f.text || ''
      const view = h('div', {
        class: 'memory-clamp memory-editable', title: '点击编辑',
        role: 'button', tabindex: '0',
      }, text || '（空）')
      const begin = () => {
        const input = h('textarea', { class: 'memory-edit-input', rows: '2' })
        input.value = text
        let closed = false
        const restore = () => { if (closed) return; closed = true; input.replaceWith(view) }
        const commit = async () => {
          if (closed) return
          const value = input.value.trim()
          if (!value) { toast('内容不能为空', 'err'); input.focus(); return }
          if (value === text) { restore(); return }
          closed = true
          try {
            await api(`/api/data/facts/${f.id}` + accQuery(), {
              method: 'PATCH', headers: editHeaders,
              body: { text: value, account_id: p.account_id || currentAccount || '' },
            })
            text = value
            view.textContent = value
            input.replaceWith(view)
            toast('已保存', 'ok')
          } catch (e) {
            closed = false
            input.focus()
            toast('保存失败：' + e.message, 'err')
          }
        }
        input.addEventListener('keydown', (ev) => {
          if (ev.key === 'Escape') { ev.preventDefault(); restore() }
          else if (ev.key === 'Enter' && !ev.shiftKey) { ev.preventDefault(); commit() }
        })
        input.addEventListener('blur', () => setTimeout(commit, 120))
        view.replaceWith(input)
        input.focus()
        input.select()
      }
      view.addEventListener('click', begin)
      view.addEventListener('keydown', (ev) => {
        if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); begin() }
      })
      return h('td', {}, view)
    }
    const tierCell = (f) => {
      const sel = h('select', { class: 'memory-tier-select' },
        ...factTiers.map(([value, label]) => h('option', { value: String(value) }, label)))
      sel.value = String(f.tier)
      sel.addEventListener('change', async () => {
        const old = f.tier
        const tier = Number(sel.value)
        sel.disabled = true
        try {
          await api(`/api/data/facts/${f.id}` + accQuery(), {
            method: 'PATCH', headers: editHeaders,
            body: { tier, account_id: p.account_id || currentAccount || '' },
          })
          f.tier = tier
          toast('重要度已更新', 'ok')
        } catch (e) {
          sel.value = String(old)
          toast('重要度保存失败：' + e.message, 'err')
        } finally {
          sel.disabled = false
        }
      })
      return h('td', {}, sel)
    }
    const deleteCell = (f, tr) => {
      const btn = h('button', {
        class: 'btn btn-ghost memory-delete', title: '删除这条记忆', 'aria-label': '删除',
      }, icon('trash'))
      btn.addEventListener('click', async () => {
        if (!confirm('删除这条记忆？删除后不会再被检索到。')) return
        btn.disabled = true
        try {
          await api(`/api/data/facts/${f.id}` + accQuery(), {
            method: 'DELETE', headers: editHeaders,
          })
          tr.remove()
          toast('已删除', 'ok')
        } catch (e) {
          btn.disabled = false
          toast('删除失败：' + e.message, 'err')
        }
      })
      return h('td', {}, h('div', { class: 'memory-actions' }, btn))
    }
    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'card-title' }, '记得的事',
        h('span', { class: 'badge' }, String(r.facts.length))),
      h('div', { class: 'hint' }, '点内容修改；重要度可调；垃圾桶删除。'),
      h('div', { class: 'table-wrap' },
        h('table', {},
          h('thead', {}, h('tr', {},
            h('th', {}, '内容'), h('th', {}, '重要度'), h('th', {}, '状态'),
            h('th', { class: 'num' }, '记于'), h('th', {}, ''))),
          h('tbody', {}, ...r.facts.map(f => {
            const tr = h('tr', {})
            tr.append(editableFact(f, tr), tierCell(f),
              h('td', {}, f.valid_until
                ? h('span', { class: 'tag' }, '已过期')
                : h('span', { class: 'tag ok' }, '有效')),
              h('td', { class: 'num' }, fmtTime(f.recorded_at)),
              deleteCell(f, tr))
            return tr
          }))))))
  }

  if ((r.emotions || []).length) {
    const total = r.emotions.reduce((a, e) => a + e.count, 0)
    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'card-title' }, '情绪分布'),
      h('dl', { class: 'kv-grid' },
        ...r.emotions.flatMap(e => [
          h('dt', {}, e.emotion),
          h('dd', {}, `${e.count} 次（${(e.count / total * 100).toFixed(0)}%）`),
        ]))))
  }

  if ((r.recent || []).length) {
    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'card-title' }, '最近说过'),
      h('div', { class: 'table-wrap' },
        h('table', {},
          h('tbody', {}, ...r.recent.map(e => h('tr', {},
            h('td', {}, e.text || ''),
            h('td', { class: 'num', style: 'width:110px' }, fmtTime(e.event_at)),
          )))))))
  }
}

/* ============================================================
   记忆
   ============================================================ */
let memoryTopTab = 'browse'

async function renderMemory() {
  const mySeq = _navSeq
  if (pendingSubTab && ['browse', 'people', 'config'].includes(pendingSubTab)) {
    memoryTopTab = pendingSubTab
    pendingSubTab = ''
  }
  const main = $('#main')
  main.innerHTML = ''
  const wrap = h('div', { class: 'main-inner' })
  main.append(wrap)

  wrap.append(pageHead('记忆与人物', `海马体原话、长期事实、人物画像与向量引擎 · ${accountLabel()}`,
    sectionSyncButton(['记忆'], '记忆策略')))

  wrap.append(segmentedTabs([
    ['browse', '① 记忆库浏览与检索'],
    ['people', '② 人物档案与好感'],
    ['config', '③ 记忆衰减与向量引擎'],
  ], memoryTopTab, (next) => {
    memoryTopTab = next
    renderMemory()
  }))

  if (memoryTopTab === 'people') {
    await renderPeople(wrap)
    return
  }
  if (memoryTopTab === 'config') {
    const v = (await api('/api/settings/values' + accQuery()).catch(() => ({ values: {} }))).values || {}
    if (mySeq !== _navSeq) return
    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'card-title' }, '海马体记忆与蒸馏策略'),
      settingSwitchRow('memory.enabled', '启用记忆系统', '关闭后不再写入或检索长期记忆', v, { def: true, onAfter: renderMemory }),
      settingSwitchRow('memory.distill_enabled', '启用后台自动蒸馏', '定时从原始对话提炼长期事实与摘要', v, { def: true, onAfter: renderMemory }),
      settingNumberRow('memory.recall_chars', '单轮检索注入上限', '拼进 prompt 的记忆字数预算', v, { min: 100, max: 3000, def: 300, unit: '字', onAfter: renderMemory }),
      settingNumberRow('memory.tier1_half_life_days', '短期记忆半衰期 (T1)', '', v, { min: 1, max: 365, def: 7, unit: '天', onAfter: renderMemory }),
      settingNumberRow('memory.tier2_half_life_days', '中期记忆半衰期 (T2)', '', v, { min: 1, max: 730, def: 30, unit: '天', onAfter: renderMemory }),
      settingNumberRow('memory.tier3_half_life_days', '长期记忆半衰期 (T3)', '', v, { min: 1, max: 3650, def: 90, unit: '天', onAfter: renderMemory }),
      settingSwitchRow('memory.emotion_enabled', '启用情绪判定', '', v, { def: true, onAfter: renderMemory }),
      settingSwitchRow('memory.graph_enabled', '启用关系联想图', '', v, { def: true, onAfter: renderMemory }),
      settingSwitchRow('memory.vector_enabled', '启用语义向量检索', '', v, { def: true, onAfter: renderMemory })))
    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'card-title' }, '全局 Embedding 向量引擎（整机共用）'),
      settingSelectRow('memory.embedding_provider', 'Embedding 服务类型', '', [
        ['ollama', 'Ollama 本地'], ['openai', 'OpenAI 兼容 API'], ['off', '关闭（本地哈希降级）'],
      ], v, { def: 'off', onAfter: renderMemory }),
      settingTextRow('memory.embedding_base_url', 'Embedding 接口地址', '', v, { placeholder: 'http://127.0.0.1:11434/v1', onAfter: renderMemory }),
      settingTextRow('memory.embedding_model', 'Embedding 模型名', '', v, { placeholder: 'bge-m3:latest', onAfter: renderMemory }),
      settingTextRow('memory.embedding_api_key', 'Embedding API Key', '本地 Ollama 留空', v, { secret: true, onAfter: renderMemory }),
      settingNumberRow('memory.embedding_dim', '向量维度', 'bge-m3=1024', v, { min: 64, max: 8192, def: 1024, onAfter: renderMemory })))
    return
  }

  const ov = await api('/api/data/overview' + accQuery()).catch(() => ({ counts: {} }))
  const counts = ov.counts || {}
  const SECTIONS = [
    ['overview', '概览', ''],
    ['episodes', '对话', counts.episodes],
    ['facts', '事实', counts.facts],
    ['gists', '摘要', counts.gists],
    ['people', '人物', counts.people],
    ['documents', '知识', counts.documents],
  ]
  let section = 'episodes'
  try { section = localStorage.getItem('novabot-memory-section') || 'episodes' } catch {}
  if (!SECTIONS.some(s => s[0] === section)) section = 'episodes'
  let q = ''
  let timer = null
  let seq = 0
  let unlocked = false

  const safetyToggle = h('input', { type: 'checkbox' })
  const safetyState = h('span', { class: 'memory-safety-state' }, '已锁定')
  safetyToggle.addEventListener('change', () => {
    unlocked = safetyToggle.checked
    safetyState.textContent = unlocked ? '已解锁，可编辑/删除' : '已锁定，只读'
    safetyState.classList.toggle('on', unlocked)
    renderSection(section)
  })
  wrap.append(h('div', { class: 'card memory-safety' },
    h('div', { class: 'memory-safety-main' },
      h('div', { class: 'card-title' }, '编辑保险'),
      h('div', { class: 'muted' }, '默认锁定。打开后才能点文字改、点垃圾桶删；刷新页面会重新锁定。')),
    h('label', { class: 'memory-safety-switch' }, safetyToggle, safetyState)))

  wrap.append(h('div', { class: 'card memory-privacy' },
    h('div', { class: 'memory-privacy-head' },
      h('div', {},
        h('div', { class: 'card-title' }, '隐私边界'),
        h('div', { class: 'page-desc', style: 'margin:4px 0 0' },
          '群聊和别人的私聊只读自己的记忆；输出层会拦截其他会话内容。')),
      h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openGroupSettingsModal(['隐私'], '隐私参数') }, '隐私设置'))))

  const statGrid = h('div', { class: 'stat-grid memory-stat-grid' })
  const goSection = (id) => {
    q = ''
    search.value = ''
    show(id)
  }
  for (const [id, label, n] of SECTIONS.slice(1)) {
    statGrid.append(h('button', {
      class: 'stat memory-stat', type: 'button', onclick: () => goSection(id),
    },
      h('div', { class: 'stat-label' }, label),
      h('div', { class: 'stat-value' }, fmtNum(n || 0)),
    ))
  }
  wrap.append(statGrid)

  const search = h('input', {
    type: 'search', class: 'wide memory-search-input',
    placeholder: '搜对话、事实、摘要、人物、知识……',
    autocomplete: 'off',
  })
  wrap.append(h('div', { class: 'card memory-search-card' },
    h('span', { class: 'memory-search-icon' }, icon('search')),
    search,
    h('span', { class: 'memory-search-hint' }, '实时搜索'),
  ))

  const tabs = h('div', { class: 'memory-tabs' })
  const chips = {}
  for (const [id, label, n] of SECTIONS) {
    const chip = h('button', {
      class: 'memory-tab' + (id === section ? ' on' : ''), type: 'button',
      onclick: () => { q = ''; search.value = ''; show(id) },
    }, label, n ? h('span', { class: 'memory-tab-count' }, fmtNum(n)) : null)
    chips[id] = chip
    tabs.append(chip)
  }
  wrap.append(tabs)

  const content = h('div', { class: 'memory-content' })
  wrap.append(content)

  const setActive = (id) => {
    for (const [k, chip] of Object.entries(chips)) chip.classList.toggle('on', k === id)
  }

  const loading = () => {
    content.innerHTML = ''
    content.append(h('div', { class: 'memory-loading' }, '加载中…'))
  }

  const table = (headers, rows) => h('div', { class: 'table-wrap memory-table' },
    h('table', {},
      h('thead', {}, h('tr', {}, ...headers.map(x => h('th', {}, x)))),
      h('tbody', {}, ...rows.map(cells => h('tr', {}, ...cells.map(cell =>
        h('td', {}, cell)))))))

  const editHeaders = { 'X-Novabot-Edit': '1' }
  const editBase = { episodes: 'episodes', facts: 'facts', gists: 'gists' }
  const editableCell = (kind, row) => {
    const text = row.text || ''
    if (!unlocked) return h('div', { class: 'memory-clamp' }, text || '（空）')
    const view = h('div', { class: 'memory-clamp memory-editable', title: '点击编辑', role: 'button', tabindex: '0' }, text || '（空）')
    const begin = () => {
      const input = h('textarea', { class: 'memory-edit-input', rows: '2' }, text)
      input.value = text
      let closed = false
      const restore = () => { if (closed) return; closed = true; input.replaceWith(view) }
      const commit = async () => {
        if (closed) return
        const value = input.value.trim()
        if (!value) { toast('内容不能为空', 'err'); input.focus(); return }
        if (value === text) { restore(); return }
        closed = true
        try {
          await api(`/api/data/${editBase[kind]}/${row.id}` + accQuery(), {
            method: 'PATCH', headers: editHeaders,
            body: { text: value, account_id: currentAccount || '' },
          })
          view.textContent = value
          view.classList.remove('memory-editable-error')
          input.replaceWith(view)
          toast('已保存', 'ok')
        } catch (e) {
          closed = false
          input.focus()
          toast('保存失败：' + e.message, 'err')
        }
      }
      input.addEventListener('keydown', (ev) => {
        if (ev.key === 'Escape') { ev.preventDefault(); restore() }
        else if (ev.key === 'Enter' && !ev.shiftKey) { ev.preventDefault(); commit() }
      })
      input.addEventListener('blur', () => setTimeout(commit, 120))
      view.replaceWith(input)
      input.focus()
      input.select()
    }
    view.addEventListener('click', begin)
    view.addEventListener('keydown', (ev) => { if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); begin() } })
    return view
  }

  const deleteCell = (kind, row) => {
    if (!unlocked) return null
    const btn = h('button', {
      class: 'btn btn-ghost memory-delete', title: '删除这条记录', 'aria-label': '删除',
    }, icon('trash'))
    btn.addEventListener('click', async () => {
      if (!confirm('删除这条记录？删除后记忆检索里不会再出现。')) return
      btn.disabled = true
      try {
        await api(`/api/data/${editBase[kind]}/${row.id}` + accQuery(), {
          method: 'DELETE', headers: editHeaders,
        })
        const tr = btn.closest('tr')
        if (tr) tr.remove()
        toast('已删除', 'ok')
      } catch (e) {
        btn.disabled = false
        toast('删除失败：' + e.message, 'err')
      }
    })
    return h('div', { class: 'memory-actions' }, btn)
  }

  const empty = (text) => h('div', { class: 'memory-empty' }, text)

  const tierTag = (tier) => {
    const n = Number(tier)
    if (n === 0) return h('span', { class: 'tag ok' }, '永久')
    if (n === 1) return h('span', { class: 'tag' }, '短期')
    if (n === 2) return h('span', { class: 'tag' }, '中期')
    return h('span', { class: 'tag ok' }, '长期')
  }

  const item = (who, text, at, extra) => h('div', { class: 'memory-item' },
    h('div', { class: 'memory-item-head' },
      h('span', { class: 'memory-who' }, who || '未知'),
      h('span', { class: 'memory-item-meta' }, extra || '', at ? fmtTime(at) : '')),
    h('div', { class: 'memory-item-text' }, text || '（空）'))

  const overview = () => {
    content.innerHTML = ''
    const recent = h('div', { class: 'memory-overview-grid' })
    if ((ov.recent_episodes || []).length) {
      recent.append(h('div', { class: 'memory-overview-col' },
        h('div', { class: 'memory-col-title' }, '最近对话',
          h('button', { class: 'btn btn-ghost btn-sm', onclick: () => goSection('episodes') }, '全部')),
        ...ov.recent_episodes.map(e => item(e.sender_nick || e.sender_qq, e.text, e.event_at))))
    }
    if ((ov.recent_facts || []).length) {
      recent.append(h('div', { class: 'memory-overview-col' },
        h('div', { class: 'memory-col-title' }, '最近事实',
          h('button', { class: 'btn btn-ghost btn-sm', onclick: () => goSection('facts') }, '全部')),
        ...ov.recent_facts.map(f => item(f.subject_name || f.subject_id, f.text, f.recorded_at, tierTag(f.tier)))))
    }
    if (!recent.children.length) {
      recent.append(empty('还没有记忆。收到消息、蒸馏或导入文档后会分区出现。'))
    }
    content.append(h('div', { class: 'card memory-overview' },
      h('div', { class: 'card-title' }, '记忆概览', h('span', { class: 'badge' }, ov.db_size || '')),
      recent))
    content.append(h('div', { class: 'card memory-tip' },
      h('div', { class: 'card-title' }, '分区说明'),
      h('div', { class: 'memory-tip-row' }, h('b', {}, '对话'), '原始消息，按时间倒序；蒸馏后仍保留。'),
      h('div', { class: 'memory-tip-row' }, h('b', {}, '事实'), '从对话提炼的长期事实，T0 永久、T1 短期（7天）、T2 中期（30天）、T3 长期（90天）。'),
      h('div', { class: 'memory-tip-row' }, h('b', {}, '摘要'), '按时间段压缩的 gist，层级越高越概括。'),
      h('div', { class: 'memory-tip-row' }, h('b', {}, '人物'), '每个人的画像、别名、消息数和最后出现时间。'),
      h('div', { class: 'memory-tip-row' }, h('b', {}, '知识'), '导入的 md/txt/pdf/docx 文档知识库。'),
    ))
  }

  const renderChatLogView = async (mySeq) => {
    const rChats = await api('/api/data/chats?limit=100' + accQuery('&')).catch(() => ({ chats: [] }))
    if (mySeq !== seq) return
    const allChats = rChats.chats || []
    if (!allChats.length) {
      content.innerHTML = ''
      content.append(h('div', { class: 'card' }, empty('还没有聊天记录。收到或发送消息后会按会话出现在这里。')))
      return
    }

    let typeFilter = 'all'
    let sideQuery = ''
    let activeChat = allChats[0]
    let chatMsgs = []
    let hasMoreMsgs = false
    let inChatQuery = ''
    let msgSeq = 0

    const sideSearch = h('input', { type: 'search', placeholder: '搜群聊 / 联系人…', autocomplete: 'off' })
    const filterBtns = {}
    const filterRow = h('div', { class: 'chatlog-side-filters' },
      ...[['all', '全部'], ['private', '私聊'], ['group', '群聊']].map(([fid, flbl]) => {
        const b = h('button', {
          type: 'button',
          class: 'btn btn-sm ' + (typeFilter === fid ? 'btn-primary' : 'btn-ghost'),
          onclick: () => {
            typeFilter = fid
            for (const [k, el] of Object.entries(filterBtns)) el.className = 'btn btn-sm ' + (k === fid ? 'btn-primary' : 'btn-ghost')
            paintSideList()
          },
        }, flbl)
        filterBtns[fid] = b
        return b
      }))
    const sideList = h('div', { class: 'chatlog-side-list' })
    const mainHead = h('div', { class: 'chatlog-main-head' })
    const stream = h('div', { class: 'chatlog-stream' })
    const inSearch = h('input', {
      type: 'search',
      placeholder: '搜本会话记录…',
      style: 'width:190px',
      autocomplete: 'off',
    })

    let avatarBust = Math.floor(Date.now() / 1000)
    const buildAvatar = ({ qq = '', groupId = '', avatarUrl = '', fallback = '?', cls = 'chatlog-msg-av', title = '' }) => {
      const box = h('div', { class: cls, title: title || '' }, h('span', { class: 'chatlog-av-txt' }, fallback))
      const qStr = String(qq || '').trim()
      const gStr = String(groupId || '').trim()
      const customUrl = String(avatarUrl || '').trim()
      const qqUrl = /^\d+$/.test(qStr)
        ? `https://q1.qlogo.cn/g?b=qq&nk=${qStr}&s=100&t=${avatarBust}`
        : (/^\d+$/.test(gStr) ? `https://p.qlogo.cn/gh/${gStr}/${gStr}/100/?t=${avatarBust}` : '')
      const url = customUrl || qqUrl
      if (url) {
        const img = h('img', { 'data-src': url, alt: '', loading: 'lazy', decoding: 'async', referrerpolicy: 'no-referrer' })
        img.addEventListener('error', () => {
          if (customUrl && qqUrl && img.src !== qqUrl) {
            img.src = qqUrl
            return
          }
          img.style.display = 'none'
        })
        box.append(img)
        const obs = _ensureAvatarObserver()
        if (obs) obs.observe(img)
        else img.src = url
      }
      return box
    }

    const chatPeerQQ = (c) => c.peer_qq || (String(c.chat_id || '').startsWith('private:') ? String(c.chat_id).slice(8).split('#')[0] : '')
    const chatGroupId = (c) => c.group_id || (String(c.chat_id || '').startsWith('group:') ? String(c.chat_id).slice(6).split('#')[0] : '')

    const paintSideList = () => {
      sideList.innerHTML = ''
      const ql = sideQuery.trim().toLowerCase()
      const filtered = allChats.filter(c => {
        if (typeFilter === 'private' && c.chat_type !== 'private') return false
        if (typeFilter === 'group' && c.chat_type !== 'group') return false
        if (ql && !`${c.title} ${c.chat_id} ${c.account_name}`.toLowerCase().includes(ql)) return false
        return true
      })
      if (!filtered.length) {
        sideList.append(h('div', { class: 'muted', style: 'padding:16px;text-align:center;font-size:12px' }, '没有匹配的会话'))
        return
      }
      for (const c of filtered) {
        const isAct = activeChat && activeChat.chat_id === c.chat_id && activeChat.account_id === c.account_id
        const avTxt = c.chat_type === 'group' ? '群' : String(c.title || '?').slice(0, 1).toUpperCase()
        const avEl = buildAvatar({
          qq: c.chat_type === 'private' ? chatPeerQQ(c) : '',
          groupId: c.chat_type === 'group' ? chatGroupId(c) : '',
          fallback: avTxt,
          cls: 'chatlog-chat-avatar',
        })
        sideList.append(h('button', {
          type: 'button',
          class: 'chatlog-chat-item' + (isAct ? ' active' : ''),
          onclick: () => {
            activeChat = c
            inChatQuery = ''
            inSearch.value = ''
            paintSideList()
            loadMessages(false)
          },
        },
          avEl,
          h('div', { class: 'chatlog-chat-body' },
            h('div', { class: 'chatlog-chat-top' },
              h('span', { class: 'chatlog-chat-name', title: c.title }, c.title),
              h('span', { class: 'chatlog-chat-time' }, fmtTime(c.last_seen))),
            h('div', { class: 'chatlog-chat-sub' },
              `${!currentAccount && c.account_name ? `[${c.account_name}] ` : ''}${fmtNum(c.msg_count)} 条消息`))))
      }
    }

    const paintMessages = (scrollMode = 'bottom', prevHeight = 0) => {
      mainHead.innerHTML = ''
      const headAv = buildAvatar({
        qq: activeChat.chat_type === 'private' ? chatPeerQQ(activeChat) : '',
        groupId: activeChat.chat_type === 'group' ? chatGroupId(activeChat) : '',
        fallback: activeChat.chat_type === 'group' ? '群' : String(activeChat.title || '?').slice(0, 1).toUpperCase(),
        cls: 'chatlog-chat-avatar',
      })
      mainHead.append(
        h('div', { class: 'chatlog-main-head-left' },
          headAv,
          h('div', { style: 'min-width:0' },
            h('div', { class: 'chatlog-main-title' },
              activeChat.title,
              !currentAccount && activeChat.account_name ? h('span', { class: 'tag', style: 'margin-left:6px' }, activeChat.account_name) : null),
            h('div', { class: 'chatlog-main-meta' }, `${activeChat.chat_id} · 共 ${fmtNum(activeChat.msg_count)} 条`))),
        inSearch)

      stream.innerHTML = ''
      if (hasMoreMsgs) {
        stream.append(h('button', {
          type: 'button',
          class: 'btn btn-ghost btn-sm chatlog-load-more',
          onclick: () => loadMessages(true),
        }, '↑ 加载更早的聊天记录'))
      }
      if (!chatMsgs.length) {
        stream.append(h('div', { class: 'muted', style: 'margin:auto;font-size:12.5px' },
          inChatQuery ? `在本会话中没搜到「${inChatQuery}」` : '这个会话还没有可显示的聊天记录'))
        return
      }
      let lastAt = 0
      for (const m of chatMsgs) {
        const at = Number(m.at || 0)
        if (!lastAt || Math.abs(at - lastAt) >= 300) {
          stream.append(h('div', { class: 'chatlog-time-sep' }, fmtDateTime(at)))
        }
        lastAt = at
        const isSelf = Boolean(m.is_self || m.sender_qq === 'self')
        const selfName = m.account_name || activeChat.account_name || 'Bot'
        const senderLabel = isSelf ? selfName : (m.sender || m.sender_qq || '未知')
        const avTxt = isSelf ? String(selfName || '我').slice(0, 1).toUpperCase() : String(senderLabel || '?').slice(0, 1).toUpperCase()
        const avQQ = isSelf ? (m.account_qq || activeChat.account_qq || '') : (m.sender_qq || '')
        const avUrl = isSelf ? (m.account_avatar || activeChat.account_avatar || '') : ''
        const msgAv = buildAvatar({ qq: avQQ, avatarUrl: avUrl, fallback: avTxt, cls: 'chatlog-msg-av', title: senderLabel })
        const bubble = h('div', { class: 'chatlog-bubble' }, m.text || '（空消息）')

        const actionBtns = unlocked ? h('span', { class: 'chatlog-msg-actions' },
          h('button', {
            type: 'button',
            onclick: async () => {
              const next = prompt('修改这条聊天记录：', m.text || '')
              if (next === null || !next.trim() || next.trim() === m.text) return
              try {
                await api(`/api/data/episodes/${m.id}` + accQuery(), {
                  method: 'PATCH',
                  headers: editHeaders,
                  body: { text: next.trim(), account_id: m.account_id || currentAccount || '' },
                })
                m.text = next.trim()
                bubble.textContent = m.text
                toast('已修改', 'ok')
              } catch (e) { toast('修改失败：' + e.message, 'err') }
            },
          }, '编辑'),
          h('button', {
            type: 'button',
            onclick: async () => {
              if (!confirm('删除这条聊天记录？')) return
              try {
                await api(`/api/data/episodes/${m.id}` + accQuery(), { method: 'DELETE', headers: editHeaders })
                chatMsgs = chatMsgs.filter(x => x.id !== m.id)
                paintMessages('keep')
                toast('已删除', 'ok')
              } catch (e) { toast('删除失败：' + e.message, 'err') }
            },
          }, '删除')) : null

        stream.append(h('div', { class: 'chatlog-msg ' + (isSelf ? 'self' : 'other') },
          msgAv,
          h('div', { class: 'chatlog-msg-col' },
            h('div', { class: 'chatlog-msg-sender' },
              h('span', {}, senderLabel),
              actionBtns),
            bubble)))
      }
      if (scrollMode === 'bottom') {
        requestAnimationFrame(() => { stream.scrollTop = stream.scrollHeight })
      } else if (scrollMode === 'prepend' && prevHeight) {
        requestAnimationFrame(() => { stream.scrollTop = stream.scrollHeight - prevHeight })
      }
    }

    const loadMessages = async (loadOlder = false) => {
      if (!activeChat) return
      const my = ++msgSeq
      const prevHeight = stream.scrollHeight
      const beforeId = (loadOlder && chatMsgs.length) ? chatMsgs[0].id : 0
      if (!loadOlder) {
        stream.innerHTML = '<div class="muted" style="margin:auto">加载聊天记录…</div>'
      }
      try {
        const accParam = activeChat.account_id ? `&account_id=${encodeURIComponent(activeChat.account_id)}` : accQuery('&')
        const url = `/api/data/episodes?chat_id=${encodeURIComponent(activeChat.chat_id)}&limit=50${beforeId ? '&before_id=' + beforeId : ''}${inChatQuery ? '&q=' + encodeURIComponent(inChatQuery) : ''}${accParam}`
        const r = await api(url)
        if (my !== msgSeq) return
        const batch = [...(r.episodes || [])].reverse() // 时间从旧到新排列（最新在底部）
        hasMoreMsgs = Boolean(r.has_more)
        chatMsgs = loadOlder ? [...batch, ...chatMsgs] : batch
        paintMessages(loadOlder ? 'prepend' : 'bottom', prevHeight)
      } catch (e) {
        if (my !== msgSeq) return
        stream.innerHTML = `<div class="muted" style="margin:auto">加载失败：${e.message}</div>`
      }
    }

    sideSearch.addEventListener('input', () => { sideQuery = sideSearch.value; paintSideList() })
    let inTimer = null
    inSearch.addEventListener('input', () => {
      clearTimeout(inTimer)
      inTimer = setTimeout(() => { inChatQuery = inSearch.value.trim(); loadMessages(false) }, 240)
    })

    const refreshMetaBtn = h('button', {
      type: 'button',
      class: 'btn btn-ghost btn-sm',
      title: '重新拉取最新群名、称呼与头像',
      onclick: async () => {
        refreshMetaBtn.disabled = true
        try {
          avatarBust = Math.floor(Date.now() / 1000)
          const rFresh = await api('/api/data/chats?limit=100&refresh=1' + accQuery('&'), { noCache: true })
          const nextChats = rFresh.chats || []
          if (nextChats.length) {
            allChats.splice(0, allChats.length, ...nextChats)
            const matched = allChats.find(c => c.chat_id === activeChat.chat_id && c.account_id === activeChat.account_id)
            if (matched) activeChat = matched
          }
          paintSideList()
          await loadMessages(false)
          toast('已刷新名称与头像', 'ok')
        } catch (e) {
          toast('刷新失败：' + e.message, 'err')
        } finally {
          refreshMetaBtn.disabled = false
        }
      },
    }, '刷新')
    filterRow.append(refreshMetaBtn)

    content.innerHTML = ''
    content.append(h('div', { class: 'chatlog-shell' },
      h('div', { class: 'chatlog-sidebar' },
        h('div', { class: 'chatlog-side-head' }, sideSearch, filterRow),
        sideList),
      h('div', { class: 'chatlog-main' }, mainHead, stream)))

    paintSideList()
    await loadMessages(false)
  }

  const renderFacts = (r) => {
    if (!(r.facts || []).length) return empty('这个分区还没有提炼出事实。')
    return table(unlocked ? ['关于', '事实', '层级', '记录时间', '操作'] : ['关于', '事实', '层级', '记录时间'], r.facts.map(f => [
      h('div', {}, h('span', { class: 'strong' }, f.subject_name || f.subject_id || '—'),
        f.subject_name ? h('span', { class: 'muted memory-mono' }, ' ' + f.subject_id) : null),
      editableCell('facts', f),
      tierTag(f.tier),
      h('span', { class: 'num' }, fmtTime(f.recorded_at)),
      deleteCell('facts', f),
    ].filter(x => x != null)))
  }

  const renderGists = (r) => {
    if (!(r.gists || []).length) return empty('这个分区还没有摘要。')
    return table(unlocked ? ['层级', '摘要', '时间段', '操作'] : ['层级', '摘要', '时间段'], r.gists.map(g => [
      h('span', { class: 'tag' }, 'L' + (g.level || 1)),
      editableCell('gists', g),
      h('span', { class: 'num' }, `${fmtTime(g.period_from)} → ${fmtTime(g.period_to)}`),
      deleteCell('gists', g),
    ].filter(x => x != null)))
  }

  const renderPeopleTable = (r) => {
    if (!(r.people || []).length) return empty('这个分区还没有人物。')
    return table(['名字', 'QQ', '消息', '最后出现'], r.people.map(p => [
      h('div', {}, h('span', { class: 'strong' }, p.name || p.alias || '未命名'),
        p.alias && p.name ? h('span', { class: 'muted' }, ' · ' + p.alias) : null),
      h('span', { class: 'memory-mono' }, p.qq),
      h('span', { class: 'num' }, fmtNum(p.msg_count || 0)),
      h('span', { class: 'num' }, fmtTime(p.last_seen)),
    ]))
  }

  const renderDocs = (r) => {
    if (!(r.docs || []).length) return empty('还没有导入知识文档。')
    return table(['标题', '来源', '更新时间'], r.docs.map(d => [
      h('span', { class: 'strong' }, d.title || '无标题'),
      h('span', { class: 'muted memory-clamp' }, d.source || '—'),
      h('span', { class: 'num' }, fmtTime(d.updated_at || d.created_at)),
    ]))
  }

  const loaders = {
    facts: () => api('/api/data/facts?limit=100' + accQuery('&')),
    gists: () => api('/api/data/gists?limit=100' + accQuery('&')),
    people: () => api('/api/data/people?limit=60' + accQuery('&')),
    documents: () => api('/api/knowledge/docs' + accQuery()),
  }
  const renderers = {
    facts: renderFacts,
    gists: renderGists,
    people: renderPeopleTable,
    documents: renderDocs,
  }

  async function renderSection(id) {
    const my = ++seq
    setActive(id)
    if (id === 'overview') { overview(); return }
    if (id === 'episodes') {
      loading()
      try { await renderChatLogView(my) } catch (e) {
        if (my === seq) { content.innerHTML = ''; content.append(empty('聊天记录加载失败：' + e.message)) }
      }
      return
    }
    loading()
    try {
      const r = await loaders[id]()
      if (my !== seq) return
      content.innerHTML = ''
      content.append(h('div', { class: 'card memory-section' },
        h('div', { class: 'card-title' }, SECTIONS.find(s => s[0] === id)?.[1] || '',
          h('span', { class: 'badge' }, fmtNum((r[id] || r.docs || []).length))),
        renderers[id](r)))
    } catch (e) {
      if (my !== seq) return
      content.innerHTML = ''
      content.append(empty('加载失败：' + e.message))
    }
  }

  async function renderSearch(query) {
    const my = ++seq
    setActive('')
    loading()
    try {
      const r = await api('/api/data/search?q=' + encodeURIComponent(query) + '&limit=20' + accQuery('&'))
      if (my !== seq) return
      content.innerHTML = ''
      const total = r.total || 0
      content.append(h('div', { class: 'memory-search-head' },
        h('span', {}, `搜索「${query}」`),
        h('span', { class: 'badge' }, `${total} 条`)))
      if (!total) {
        content.append(empty('没有匹配的记忆。换个关键词试试。'))
        return
      }
      const group = (title, items, render) => {
        if (!(items || []).length) return
        content.append(h('div', { class: 'card memory-search-group' },
          h('div', { class: 'card-title' }, title, h('span', { class: 'badge' }, String(items.length))),
          ...items.map(render)))
      }
      group('对话', r.episodes, e => item(e.sender_nick || e.sender_qq, e.text, e.event_at))
      group('事实', r.facts, f => item(f.subject_name || f.subject_id, f.text, f.recorded_at, tierTag(f.tier)))
      group('摘要', r.gists, g => item('L' + (g.level || 1), g.text, g.period_to))
      group('人物', r.people, p => item(p.name || p.qq, p.style || '', p.last_seen))
      group('知识', r.documents, d => item(d.title || '无标题', d.source || '', d.created_at))
    } catch (e) {
      if (my !== seq) return
      content.innerHTML = ''
      content.append(empty('搜索失败：' + e.message))
    }
  }

  function show(id) {
    section = id
    try { localStorage.setItem('novabot-memory-section', id) } catch {}
    if (q) renderSearch(q)
    else renderSection(id)
  }

  search.addEventListener('input', () => {
    clearTimeout(timer)
    timer = setTimeout(() => {
      q = search.value.trim()
      if (q) renderSearch(q)
      else renderSection(section)
    }, 260)
  })
  search.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { search.value = ''; q = ''; renderSection(section) }
  })

  show(section)
}
/* ============================================================
   接入
   ============================================================ */
function fmtBytes(n) {
  n = Number(n) || 0
  if (n >= 1024 * 1024 * 1024) return (n / 1024 / 1024 / 1024).toFixed(1) + ' GB'
  if (n >= 1024 * 1024) return (n / 1024 / 1024).toFixed(1) + ' MB'
  if (n >= 1024) return (n / 1024).toFixed(0) + ' KB'
  return n + ' B'
}

async function pluginDownloaderCard() {
  const cat = await api('/api/plugins').catch(() => ({ tools: [] }))
  let tools = cat.tools || []
  const toolSel = h('select', {})
  const status = h('div', { class: 'plugin-status muted' }, '')
  const installedBox = h('div', { class: 'plugin-installed' })

  const rebuildToolOptions = () => {
    const prev = toolSel.value || (tools[0] && tools[0].id) || 'snowluma'
    toolSel.innerHTML = ''
    for (const t of tools) {
      toolSel.append(h('option', { value: t.id, selected: t.id === prev || null },
        `${t.name}${t.installed?.length ? ' · 检测到 ' + t.installed.length + ' 处安装' : ' · 未检测到'}`))
    }
  }

  const switchVersion = async (version) => {
    if (!confirm(`切换到 SnowLuma v${version}？\n会重启底座，已连接的 QQ 账号会短暂离线。`)) return
    status.textContent = `正在切换到 v${version}…`
    const r = await api('/api/plugins/switch', { method: 'POST', body: { tool: 'snowluma', version } })
      .catch(e => ({ ok: false, error: e.message }))
    if (!r.ok) {
      status.textContent = r.error || '切换失败'
      return toast(r.error || '切换失败', 'err')
    }
    toast(`已切换到 v${version}`, 'ok')
    setTimeout(() => renderGateway(), 1200)
  }

  const renderInstalled = () => {
    installedBox.innerHTML = ''
    const info = tools.find(x => x.id === toolSel.value)
    const versions = info?.versions || []
    installedBox.append(h('div', { class: 'plugin-installed-title' }, '本机检测到的安装目录'))
    if (!versions.length) {
      installedBox.append(h('div', { class: 'muted' }, '未检测到已安装目录。请自行安装并启动 SnowLuma / NapCatQQ / Lagrange 等 OneBot v11 协议端，然后在下方添加账号填好 WebSocket 地址即可连接。'))
      status.textContent = ''
      return
    }
    for (const v of versions) {
      const current = Boolean(v.current)
      installedBox.append(h('div', { class: 'plugin-installed-row' },
        h('span', { class: 'plugin-version' }, v.version === 'local' ? '本地版' : ('v' + v.version)),
        h('span', { class: 'muted' }, v.path),
        current
          ? h('span', { class: 'tag ok' }, '当前配置')
          : (toolSel.value === 'snowluma'
            ? h('button', { class: 'btn btn-ghost btn-sm', onclick: () => switchVersion(v.version) }, '切换')
            : h('span', { class: 'tag' }, '已发现'))))
    }
    status.textContent = `共发现 ${versions.length} 个本地目录`
  }

  toolSel.addEventListener('change', renderInstalled)

  const rescanBtn = h('button', {
    class: 'btn btn-ghost btn-sm',
    onclick: async () => {
      rescanBtn.disabled = true
      status.textContent = '正在扫描本机目录与运行进程…'
      try {
        const next = await api('/api/plugins').catch(() => ({ tools: [] }))
        tools = next.tools || []
        rebuildToolOptions()
        renderInstalled()
        toast('已完成本机 QQ 协议端扫描', 'ok')
      } finally {
        rescanBtn.disabled = false
      }
    },
  }, '重新扫描')

  rebuildToolOptions()
  renderInstalled()
  return h('div', { class: 'card plugin-download' },
    h('div', { class: 'wb-card-head' },
      h('div', {},
        h('div', { class: 'card-title', style: 'margin:0' }, '本机 QQ 协议端检测与切换'),
        h('div', { class: 'page-desc', style: 'margin-top:3px' }, '请自行下载并启动 SnowLuma / NapCatQQ / Lagrange / LLOneBot 等 OneBot v11 协议端；Novabot 会自动识别本机已有安装目录与运行进程。')),
      rescanBtn),
    h('div', { class: 'plugin-grid', style: 'margin-bottom:8px' },
      h('label', {}, '协议端类型', toolSel)),
    installedBox,
    status,
  )
}

let gatewayTopTab = 'accounts'

async function renderGateway() {
  const mySeq = _navSeq
  if (pendingSubTab && ['accounts', 'modules'].includes(pendingSubTab)) {
    gatewayTopTab = pendingSubTab
    pendingSubTab = ''
  }
  const main = $('#main')
  main.innerHTML = ''
  const wrap = h('div', { class: 'main-inner' })
  main.append(wrap)

  wrap.append(pageHead('账号与扩展', `QQ 协议接入、多账号管理与扩展功能工坊 · ${accountLabel()}`,
    h('button', { class: 'btn btn-primary btn-sm', onclick: () => openAccountModal() }, '＋ 新增 QQ 账号'),
    h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openAccountsModal() }, '账号管理与排序')))

  wrap.append(segmentedTabs([
    ['accounts', '① QQ 账号与协议端'],
    ['modules', '② 扩展工坊（翻唱 / B站 / 直播 / 沙箱文件）'],
  ], gatewayTopTab, (next) => {
    gatewayTopTab = next
    renderGateway()
  }))

  if (gatewayTopTab === 'modules') {
    await renderModules(wrap)
    return
  }

  const [st, impls, valsResp] = await Promise.all([
    api('/api/gateway/status').catch(() => ({ enabled: false, accounts: [] })),
    api('/api/gateway/impls').catch(() => ({ impls: [] })),
    api('/api/settings/values' + accQuery()).catch(() => ({ values: {} })),
  ])
  if (mySeq !== _navSeq) return
  const v = valsResp.values || {}
  const gwCard = h('div', { class: 'card' },
    h('div', { class: 'card-title' }, '全局协议接入与自启配置'),
    settingSwitchRow('gateway.enabled', '启用 QQ / 平台接入总开关', '关闭后不连接任何 OneBot 端口（重启生效）', v, { restart: true, onAfter: renderGateway }),
    settingSwitchRow('gateway.backend_autostart', '自动拉起连接插件（SnowLuma 等）', '启动时若检测端口未监听则自动启动下方命令', v, { onAfter: renderGateway }))
  if (v['gateway.backend_autostart']) {
    gwCard.append(
      settingTextRow('gateway.backend_command', '自启命令', '例如 SnowLuma / NapCat 启动脚本路径', v, { placeholder: '如 start.bat 或可执行文件路径', onAfter: renderGateway }),
      settingTextRow('gateway.backend_workdir', '自启工作目录', '留空则默认在命令所在目录运行', v, { placeholder: '留空自动推断', onAfter: renderGateway }),
      settingNumberRow('gateway.backend_check_port', '端口监听检测', '启动前检查该端口，已在监听则跳过重复拉起', v, { min: 0, max: 65535, def: 6700, onAfter: renderGateway }))
  }
  wrap.append(gwCard)
  wrap.append(await pluginDownloaderCard())

  if (!st.enabled) {
    wrap.append(h('div', { class: 'notice' },
      icon('info'),
      h('div', {}, '接入总开关关着。打开上方「启用 QQ / 平台接入总开关」并重启服务后即可添加账号。')))
    return
  }

  const accounts = st.accounts || []
  if (!accounts.length) {
    wrap.append(emptyState('还没有接任何账号',
      '点右上角「+ 加账号」新建；也可以在 config/local.toml 里写 [gateway.accounts]，首次启动会自动导入', 'chat'))
  } else {
    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'card-title' }, '账号', h('span', { class: 'badge' }, String(accounts.length))),
      h('div', { class: 'table-wrap' },
        h('table', {},
          h('thead', {}, h('tr', {},
            h('th', {}, '名称'), h('th', {}, 'QQ'), h('th', {}, '状态'),
            h('th', { class: 'num' }, '收'), h('th', { class: 'num' }, '发'),
            h('th', { class: 'num' }, '最后消息'), h('th', {}, '操作'))),
          h('tbody', {}, ...accounts.map(a => h('tr', {},
            h('td', {}, h('div', { class: 'strong' }, a.name || a.id), h('div', { class: 'muted', style: 'font-size:10.5px;font-family:var(--font-mono)' }, a.id)),
            h('td', { class: 'num' }, a.bot_qq || '—'),
            h('td', {}, a.connected
              ? h('span', { class: 'tag ok' }, '已连接')
              : (!a.enabled ? h('span', { class: 'tag' }, '未启用') : (a.auto_start ? h('span', { class: 'tag warn' }, '重连中') : h('span', { class: 'tag' }, '未连接')))),
            h('td', { class: 'num' }, a.received),
            h('td', { class: 'num' }, a.sent),
            h('td', { class: 'num' }, fmtTime(a.last_message_at)),
            h('td', {}, h('button', { class: 'btn btn-ghost btn-sm', disabled: !a.configured || a.connected || null, onclick: async () => { const r = await api(`/api/accounts/${a.id}/connect`, { method: 'POST', body: {} }); if (!r.ok) return toast(r.error || '连接失败', 'err'); toast('正在连接…', 'ok'); go('gateway') } }, a.connected ? '已连接' : (a.configured ? '连接' : '未配置'))),
          )))))))
  }

  // 网关协议配置（内置 + 用户自定义）
  const openCustomImplModal = (existing = null) => {
    const prof = (existing && existing.profile) || {}
    const isEdit = Boolean(existing)
    const mask = h('div', { class: 'modal-mask' })
    const close = () => { mask.classList.remove('show'); setTimeout(() => mask.remove(), 160) }

    const idInp = h('input', {
      type: 'text', class: 'wide',
      value: existing ? existing.id : '',
      placeholder: '例如：my-onebot / milky / custom',
      disabled: isEdit || null,
    })
    const nameInp = h('input', { type: 'text', class: 'wide', value: existing ? existing.name : '', placeholder: '显示名称，如：自建 OneBot 桥接' })
    const fmtSel = h('select', { class: 'wide' },
      h('option', { value: 'array', selected: prof.array_format !== false || null }, 'array 消息段数组（OneBot v11 推荐）'),
      h('option', { value: 'cq', selected: prof.array_format === false || null }, 'CQ 码字符串（兼容旧版 go-cqhttp）'))
    const authSel = h('select', { class: 'wide' },
      h('option', { value: 'both', selected: (prof.auth_mode || 'both') === 'both' || null }, 'Header + Query 双向（最兼容）'),
      h('option', { value: 'header', selected: prof.auth_mode === 'header' || null }, '仅 Authorization: Bearer 头'),
      h('option', { value: 'query', selected: prof.auth_mode === 'query' || null }, '仅 URL Query (?access_token=)'))
    const cardInp = h('input', { type: 'text', class: 'wide', value: prof.card_path || 'sender.card', placeholder: 'sender.card 或 card' })
    const urlInp = h('input', { type: 'text', class: 'wide', value: prof.default_url || '', placeholder: 'ws://127.0.0.1:3001' })
    const listenInp = h('input', { type: 'text', class: 'wide', value: prof.default_listen || '', placeholder: 'ws://127.0.0.1:6700' })
    const revCb = h('input', { type: 'checkbox' }); revCb.checked = Boolean(prof.default_reverse)
    const hbInp = h('input', { type: 'number', class: 'wide', value: String(prof.heartbeat_sec || 30), min: 5, max: 300 })
    const rcInp = h('input', { type: 'number', class: 'wide', value: String(prof.reconnect_sec || 5), min: 1, max: 120 })
    const hdrInp = h('textarea', { class: 'wide', rows: 3, placeholder: '{"X-Custom-Header": "value"}' })
    hdrInp.value = prof.extra_headers && Object.keys(prof.extra_headers).length ? JSON.stringify(prof.extra_headers, null, 2) : ''

    const modal = h('div', { class: 'modal', style: 'width:min(560px,94vw)' },
      h('div', { class: 'modal-head' },
        h('div', { class: 'modal-title' }, isEdit ? `编辑网关协议 · ${existing.id}` : '新增自定义网关协议'),
        h('button', { class: 'btn btn-ghost btn-sm', onclick: close }, '关闭')),
      h('div', { class: 'modal-body', style: 'max-height:72vh;overflow:auto;display:flex;flex-direction:column;gap:10px' },
        h('div', { class: 'form-grid' },
          h('div', { class: 'form-row' }, h('label', {}, '协议 ID（小写字母/数字/-/_）'), idInp),
          h('div', { class: 'form-row' }, h('label', {}, '显示名称'), nameInp)),
        h('div', { class: 'form-grid' },
          h('div', { class: 'form-row' }, h('label', {}, '消息格式'), fmtSel),
          h('div', { class: 'form-row' }, h('label', {}, 'Token 鉴权方式'), authSel)),
        h('div', { class: 'form-row' }, h('label', {}, '群名片字段路径 (card_path)'), cardInp,
          h('div', { class: 'hint' }, '支持点分路径，例如 sender.card（大多数 OneBot v11）或 card（LLOneBot）')),
        h('div', { class: 'form-grid' },
          h('div', { class: 'form-row' }, h('label', {}, '默认连接地址 (我们连协议端)'), urlInp),
          h('div', { class: 'form-row' }, h('label', {}, '默认监听地址 (正向 WS)'), listenInp)),
        h('label', { class: 'perm-row' }, revCb, h('span', {}, '默认使用正向 WS（协议端连 Novabot）')),
        h('div', { class: 'form-grid' },
          h('div', { class: 'form-row' }, h('label', {}, '心跳间隔（秒）'), hbInp),
          h('div', { class: 'form-row' }, h('label', {}, '重连间隔（秒）'), rcInp)),
        h('div', { class: 'form-row' }, h('label', {}, '附加请求头 JSON（可选）'), hdrInp)),
      h('div', { class: 'modal-foot' },
        h('button', { class: 'btn btn-ghost', onclick: close }, '取消'),
        h('button', {
          class: 'btn btn-primary',
          onclick: async () => {
            const id = idInp.value.trim().toLowerCase()
            if (!id) return toast('请填写协议 ID', 'err')
            let extraHeaders = {}
            if (hdrInp.value.trim()) {
              try {
                extraHeaders = JSON.parse(hdrInp.value.trim())
                if (!extraHeaders || typeof extraHeaders !== 'object' || Array.isArray(extraHeaders)) {
                  return toast('附加请求头必须是 JSON 对象', 'err')
                }
              } catch (e) {
                return toast('附加请求头 JSON 格式错误：' + e.message, 'err')
              }
            }
            const r = await api('/api/gateway/impls', {
              method: 'POST',
              body: {
                id,
                name: nameInp.value.trim() || id,
                array_format: fmtSel.value === 'array',
                auth_mode: authSel.value,
                card_path: cardInp.value.trim() || 'sender.card',
                default_url: urlInp.value.trim(),
                default_listen: listenInp.value.trim(),
                default_reverse: revCb.checked,
                heartbeat_sec: Number(hbInp.value) || 30,
                reconnect_sec: Number(rcInp.value) || 5,
                extra_headers: extraHeaders,
              },
            }).catch(e => ({ ok: false, error: e.message }))
            if (!r || !r.ok) return toast((r && r.error) || '保存协议失败', 'err')
            toast('网关协议已保存', 'ok')
            close()
            renderGateway()
          },
        }, '保存协议')))
    mask.append(modal)
    mask.addEventListener('click', e => { if (e.target === mask) close() })
    document.body.append(mask)
    requestAnimationFrame(() => mask.classList.add('show'))
  }

  const authLabel = (m) => ({ header: 'Header', query: 'Query', both: 'Header+Query' }[m || 'header'] || m || 'Header')
  wrap.append(h('div', { class: 'card' },
    h('div', { class: 'wb-card-head' },
      h('div', {},
        h('div', { class: 'card-title', style: 'margin:0' }, '网关协议配置（内置 + 用户自定义）'),
        h('div', { class: 'page-desc', style: 'margin-top:3px' }, '支持自定义 OneBot v11 / 任意 WS 网关协议的消息格式、名片路径、Token 鉴权方式、默认地址与心跳参数；新增后可在账号创建与编辑中直接选用。')),
      h('button', { class: 'btn btn-primary btn-sm', onclick: () => openCustomImplModal(null) }, '+ 新增自定义协议')),
    h('div', { class: 'table-wrap' },
      h('table', {},
        h('thead', {}, h('tr', {},
          h('th', {}, '名称'), h('th', {}, '协议 ID'), h('th', {}, '格式 / 名片'),
          h('th', {}, '鉴权方式'), h('th', {}, '默认地址'), h('th', {}, '操作'))),
        h('tbody', {}, ...(impls.impls || []).map(i => {
          const p = i.profile || {}
          const canEdit = !i.builtin || i.id === 'custom'
          const canDel = !i.builtin
          return h('tr', {},
            h('td', { class: 'strong' }, i.name, i.custom ? h('span', { class: 'tag ok', style: 'margin-left:6px' }, '自定义') : null),
            h('td', { class: 'muted', style: 'font-family:var(--font-mono);font-size:11.5px' }, i.id),
            h('td', { class: 'muted' }, `${p.array_format !== false ? 'array' : 'CQ 码'} · ${p.card_path || 'sender.card'}`),
            h('td', { class: 'muted' }, authLabel(p.auth_mode)),
            h('td', { class: 'muted', style: 'font-family:var(--font-mono);font-size:11px' }, p.default_url || p.default_listen || '—'),
            h('td', {},
              canEdit ? h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openCustomImplModal(i) }, '编辑') : h('span', { class: 'muted', style: 'font-size:11px' }, '内置'),
              canDel ? h('button', {
                class: 'btn btn-ghost btn-sm',
                style: 'margin-left:4px;color:var(--danger)',
                onclick: async () => {
                  if (!confirm(`确定删除自定义协议「${i.name} (${i.id})」吗？`)) return
                  const r = await api(`/api/gateway/impls/${encodeURIComponent(i.id)}`, { method: 'DELETE' }).catch(e => ({ ok: false, error: e.message }))
                  if (!r || !r.ok) return toast((r && r.error) || '删除失败', 'err')
                  toast('已删除自定义协议', 'ok')
                  renderGateway()
                },
              }, '删除') : null))
        }))))))
}

/* ============================================================
   设置
   ============================================================ */
let settingsCache = null

async function renderProactive(container = null) {
  const reloadSelf = () => {
    if (container && container.isConnected) {
      container.innerHTML = ''
      renderProactive(container)
    } else {
      renderProactive()
    }
  }
  const wrap = container || (() => {
    const main = $('#main')
    main.innerHTML = ''
    const w = h('div', { class: 'main-inner' })
    main.append(w)
    return w
  })()
  const [pro, vals, life, sched] = await Promise.all([
    api('/api/proactive/status' + accQuery()).catch(() => ({ ok: false, error: '生活接口没响应' })),
    api('/api/settings/values' + accQuery()).catch(() => ({ values: {} })),
    api('/api/life/status' + accQuery()).catch(() => ({ ok: false })),
    api('/api/life/schedule' + accQuery()).catch(() => ({ ok: false })),
  ])
  const v = vals.values || {}
  const acc = currentAccount
  const mine = (pro.accounts || []).find(x => x.id === acc) || (pro.accounts || [])[0] || {}
  const enabled = Boolean(v['proactive.enabled'])
  const candidates = mine.candidates || []
  const top = candidates[0]

  async function saveVal(key, value, reload = false) {
    const r = await api('/api/settings/set', { method: 'POST', body: { key, value, account_id: acc } }).catch(e => ({ ok: false, error: e.message }))
    if (!r.ok) return toast(r.error || '保存失败', 'err')
    toast('已保存', 'ok')
    if (reload) reloadSelf()
  }
  const toggle = (key, label, desc, checked) => {
    const cb = h('input', { type: 'checkbox' }); cb.checked = Boolean(checked)
    cb.addEventListener('change', () => saveVal(key, cb.checked, true))
    return h('label', { class: 'perm-row' }, cb, h('span', {}, label), h('span', { class: 'muted', style: 'margin-left:auto;font-size:10px' }, desc))
  }
  const number = (key, label, desc, step = 1, unit = '') => {
    const input = h('input', { type: 'number', class: 'wide', step, value: v[key] ?? '', style: 'width:110px' })
    input.addEventListener('change', () => {
      const n = Number(input.value)
      if (input.value === '' || !Number.isFinite(n)) return toast('请输入数字', 'err')
      saveVal(key, n)
    })
    return h('div', { class: 'perm-row' }, h('span', {}, label), h('span', { class: 'muted', style: 'margin-left:auto;font-size:10px' }, desc),
      input, unit ? h('span', { class: 'muted' }, unit) : null)
  }

  if (!container) wrap.append(pageHead('生活', `按作息、记忆和习惯主动私聊 · ${accountLabel()}`,
    h('button', { class: 'btn btn-ghost btn-sm', onclick: () => renderProactive() }, '刷新')))

  if (life && life.ok) {
    const now = life.now || {}
    const phaseNames = { sleep: '睡觉', wake: '起床', morning: '上午', lunch: '午饭', afternoon: '下午', evening: '晚饭', leisure: '自由时间', winddown: '睡前' }
    const energy = Math.round(Number(now.energy || 0) * 100)
    const nextText = life.next?.at
      ? new Date(Number(life.next.at) * 1000).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
      : ''
    wrap.append(h('div', { class: 'card life-card' },
      h('div', { class: 'card-title' }, '此刻生活', h('span', { class: 'tag ok' }, phaseNames[now.phase] || now.phase || '')),
      h('div', { class: 'life-now-activity' }, now.activity || '在过自己的时间'),
      h('div', { class: 'life-now-meta' },
        h('span', {}, `精力 ${energy}%`),
        h('span', {}, `心情 ${now.mood || '平静'}`),
        h('span', {}, nextText ? `下一个节点 ${nextText}` : '准备休息')),
      h('div', { class: 'life-energy' }, h('i', { style: `width:${Math.max(0, Math.min(100, energy))}%` }))))
    const phases = life.phases || []
    if (phases.length) {
      const timeline = h('div', { class: 'card' },
        h('div', { class: 'card-title' }, '今日作息', h('span', { class: 'badge' }, life.weekend ? '周末' : '工作日')))
      for (const p of phases) {
        timeline.append(h('div', { class: 'life-phase' + (p.key === now.phase ? ' current' : '') },
          h('span', { class: 'life-phase-time' }, `${p.start}–${p.end}`),
          h('span', { class: 'life-phase-activity' }, p.activity || ''),
          h('span', { class: 'life-phase-mood' }, p.mood || '')))
      }
      wrap.append(timeline)
    }
  }

  if (sched && sched.ok && Array.isArray(sched.days)) {
    const days = sched.days
    let selected = Number(sched.today ?? 0)
    if (!(selected >= 0 && selected < 7)) selected = 0
    const dayTabs = h('div', { class: 'life-day-tabs' })
    const editor = h('div', { class: 'life-schedule-editor' })
    const drawDay = () => {
      dayTabs.innerHTML = ''
      for (const d of days) {
        dayTabs.append(h('button', {
          class: 'btn btn-sm ' + (d.weekday === selected ? 'btn-primary' : 'btn-ghost'),
          onclick: () => { selected = d.weekday; drawDay() },
        }, d.name))
      }
      const day = days[selected]
      const slots = JSON.parse(JSON.stringify(day.slots || []))
      const mins = (v) => {
        const m = String(v || '').match(/^(\d{1,2}):(\d{2})$/)
        return m ? Number(m[1]) * 60 + Number(m[2]) : NaN
      }
      const clock = (n) => n >= 24 * 60 ? '24:00' : `${String(Math.floor(n / 60)).padStart(2, '0')}:${String(n % 60).padStart(2, '0')}`
      editor.innerHTML = ''
      editor.append(h('div', { class: 'life-schedule-head' },
        h('span', {}, `${day.name} · ${day.custom ? '自定义' : '模板'}`),
        h('span', { class: 'muted' }, '时间从 00:00 到 24:00 首尾相接')))
      const rows = h('div', { class: 'life-schedule-rows' })
      const drawRows = () => {
        rows.innerHTML = ''
        slots.forEach((slot, idx) => {
          const start = h('input', { type: 'text', class: 'wide', value: slot.start || '00:00', placeholder: 'HH:MM', autocomplete: 'off' })
          start.addEventListener('change', () => { slot.start = start.value.trim() })
          const end = h('input', { type: 'text', class: 'wide', value: slot.end || '24:00', placeholder: 'HH:MM', autocomplete: 'off' })
          end.addEventListener('change', () => { slot.end = end.value.trim() })
          const activity = h('input', { type: 'text', class: 'wide', value: slot.activity || '', placeholder: '在做什么' })
          activity.addEventListener('change', () => { slot.activity = activity.value })
          const energy = h('input', { type: 'number', min: '0', max: '1', step: '0.05', value: slot.energy ?? 0.6 })
          energy.addEventListener('change', () => { slot.energy = Number(energy.value) })
          const mood = h('input', { type: 'text', value: slot.mood || '平静', placeholder: '心情' })
          mood.addEventListener('change', () => { slot.mood = mood.value })
          const canChat = h('input', { type: 'checkbox' })
          canChat.checked = slot.can_chat !== false
          canChat.addEventListener('change', () => { slot.can_chat = canChat.checked })
          rows.append(h('div', { class: 'life-schedule-row' },
            start, h('span', { class: 'life-schedule-dash' }, '–'), end,
            activity, energy, mood,
            h('label', { class: 'life-schedule-check' }, canChat, h('span', {}, '可聊')),
            h('button', { class: 'btn btn-ghost btn-sm', onclick: () => { slots.splice(idx, 1); drawRows() } }, '删')))
        })
      }
      drawRows()
      const add = h('button', { class: 'btn btn-ghost btn-sm', onclick: () => {
        const last = slots[slots.length - 1]
        if (!last) return
        const a = mins(last.start)
        const b = mins(last.end)
        if (!Number.isFinite(a) || !Number.isFinite(b) || b - a < 30) return toast('最后一段至少要 30 分钟', 'err')
        const mid = Math.floor((a + b) / 2 / 5) * 5
        last.end = clock(mid)
        slots.push({ start: clock(mid), end: clock(b), activity: '自由时间', energy: 0.6, mood: '平静', can_chat: true })
        drawRows()
      } }, '添加时段')
      const save = h('button', { class: 'btn btn-primary btn-sm', onclick: async () => {
        save.disabled = true
        const r = await api('/api/life/schedule', { method: 'POST', body: { account_id: acc, weekday: selected, slots } })
          .catch(e => ({ ok: false, error: e.message }))
        save.disabled = false
        if (!r.ok) return toast(r.error || '保存失败', 'err')
        toast('作息已保存', 'ok'); reloadSelf()
      } }, '保存这一天')
      const reset = h('button', { class: 'btn btn-ghost btn-sm', onclick: async () => {
        if (!confirm(`把${day.name}恢复成默认模板？`)) return
        const r = await api('/api/life/schedule', { method: 'POST', body: { account_id: acc, weekday: selected, reset: true } })
          .catch(e => ({ ok: false, error: e.message }))
        if (!r.ok) return toast(r.error || '重置失败', 'err')
        toast('已恢复模板', 'ok'); reloadSelf()
      } }, '恢复模板')
      editor.append(rows, h('div', { class: 'life-schedule-actions' }, add, save, reset))
    }
    drawDay()
    wrap.append(h('div', { class: 'card life-schedule-card' },
      h('div', { class: 'card-title' }, '一周作息', h('span', { class: 'tag' }, '每天单独')),
      h('div', { class: 'hint' }, '按周一到周日分别安排；保存后今天的时间轴会按新安排重建。'),
      dayTabs, editor))
  }

  const candidateCount = h('span', { class: 'proactive-meta' }, '候选计算中…')
  const candidateSlot = h('div', { class: 'proactive-hint' }, '候选在后台计算，不影响页面打开。')
  const stateCard = h('div', { class: 'card' },
    h('div', { class: 'card-title' }, '现在会不会主动找',
      h('span', { class: 'tag ' + (enabled ? 'ok' : '') }, enabled ? '开' : '关')),
    h('div', { class: 'proactive-head' },
      h('span', { class: 'proactive-meta' }, `今日已发 ${mine.today_sent ?? 0} 条`),
      h('span', { class: 'proactive-meta' }, pro.quiet_now ? '当前是安静时段' : '当前可发'),
      candidateCount),
    h('div', { class: 'hint' }, '生活只走私聊；会参考作息、最近聊天、事实、没聊完的话题、沉默时长和回复习惯。'),
    candidateSlot,
  )
  const previewBox = h('div', { class: 'proactive-preview' })
  const previewBtn = h('button', { class: 'btn btn-ghost btn-sm', onclick: async () => {
    previewBtn.disabled = true; previewBox.textContent = '算一下…'
    try {
      const r = await api('/api/proactive/preview', { method: 'POST', body: { account_id: acc } })
      const d = (r.decisions || [])[0]
      if (!d) previewBox.textContent = '没有候选'
      else if (d.status === 'preview') previewBox.textContent = `【${d.name || d.qq}】→ ${d.message || ''}`
      else previewBox.textContent = `不发：${d.reason || d.status || ''}`
    } catch (e) { previewBox.textContent = '预览失败：' + e.message }
    finally { previewBtn.disabled = false }
  } }, '预览一条')
  stateCard.append(h('div', { class: 'proactive-actions' }, previewBtn, previewBox))
  wrap.append(stateCard)
  const loadCandidates = async () => {
    const target = acc || mine.id || ''
    if (!target) {
      candidateSlot.textContent = '没有在线账号，无法计算候选。'
      candidateCount.textContent = '候选 —'
      return
    }
    const r = await api('/api/proactive/status?account_id=' + encodeURIComponent(target) + '&with_candidates=1')
      .catch(() => ({ ok: false, accounts: [] }))
    const item = (r.accounts || [])[0] || {}
    const cs = item.candidates || []
    candidateCount.textContent = `候选 ${cs.length} 人`
    candidateSlot.innerHTML = ''
    if (!cs.length) {
      candidateSlot.append(h('div', { class: 'proactive-hint' }, '当前没有候选：可能还没聊够、沉默不够、今天到上限，或还在退避。'))
      return
    }
    for (const c of cs.slice(0, 5)) {
      candidateSlot.append(h('div', { class: 'proactive-cand' },
        h('b', {}, c.name || c.qq),
        h('span', { class: 'proactive-score' }, Number(c.score || 0).toFixed(2)),
        h('div', { class: 'proactive-reason' }, c.reason || '')))
    }
  }
  setTimeout(loadCandidates, 30)

  wrap.append(h('div', { class: 'card' },
    h('div', { class: 'card-title' }, '开关'),
    toggle('proactive.enabled', '启用生活主动', '关着时完全不会主动发', enabled),
    toggle('proactive.owner_enabled', '也主动找主人', '主人的私聊也算候选', v['proactive.owner_enabled']),
    toggle('proactive.only_owner', '只找主人', '关闭其他人的候选', v['proactive.only_owner']),
    toggle('proactive.dry_run', '只预览不发送', '用于观察一段时间', v['proactive.dry_run']),
    h('div', { class: 'hint' }, '建议先开「只预览不发送」跑一天，看日志和候选，再真正发送。')))

  wrap.append(h('div', { class: 'card' },
    h('div', { class: 'card-title' }, '频率'),
    number('proactive.owner_max_per_day', '主人每天最多', '单独给主人的上限', 1, '条/天'),
    number('proactive.max_per_day', '其他人每天最多', '每个普通联系人', 1, '条/天'),
    number('proactive.global_max_per_day', '全局每天最多', '所有联系人合计', 1, '条/天'),
    number('proactive.slot_morning', '上午 08–11 点', '每人这个时段最多主动几次', 1, '次'),
    number('proactive.slot_noon', '中午 11–14 点', '每人这个时段最多主动几次', 1, '次'),
    number('proactive.slot_afternoon', '下午 14–18 点', '每人这个时段最多主动几次', 1, '次'),
    number('proactive.slot_evening', '晚上 18–23 点', '每人这个时段最多主动几次', 1, '次'),
    number('proactive.min_silence_hours', '至少安静', '对方多久没说话才考虑', 0.5, '小时'),
    number('proactive.interval_hours', '回复后再找间隔', '对方回复后至少隔多久', 0.5, '小时'),
    number('proactive.wait_reply_hours', '多久没回算无视', '超过这个时间进入退避', 1, '小时'),
    number('proactive.active_guard_min', '刚聊过不打扰', '最后一次消息后保护时间', 1, '分钟')))

  wrap.append(h('div', { class: 'card' },
    h('div', { class: 'card-title' }, '时间与门槛'),
    number('proactive.quiet_start', '安静开始', '0~24；0/24 同一时点；0~24 全天静默，0~0/24~24 不静默', 1, '点'),
    number('proactive.quiet_end', '安静结束', '0~24，0 和 24 等价', 1, '点'),
    number('proactive.min_messages', '至少聊过', '低于这个数不主动', 1, '条'),
    number('proactive.min_days', '认识至少', '新联系人先观察', 1, '天'),
    number('proactive.score_threshold', '候选分阈值', '越高越挑人', 0.05, '分'),
    number('proactive.max_chars', '单条长度', '主动消息最多多长', 1, '字'),
    number('proactive.backoff_base_days', '被忽略退避基数', '对方没回时自动加长间隔的天数基数', 0.5, '天'),
    number('proactive.habit_days', '习惯统计天数', '用最近多少天的聊天记录学习对方作息', 1, '天'),
    number('proactive.tick_sec', '后台扫描周期', '每隔多少秒检查一次主动候选', 30, '秒'),
    h('div', { class: 'hint' }, '主动时段按账号时区：08–11、11–14、14–18、18–23；每个时段单独限额，23–08 安静。')))

  const logs = await api('/api/proactive/logs?limit=40').catch(() => ({ logs: [] }))
  const mineLogs = (logs.logs || []).filter(x => !acc || (x.account_id || '') === acc).slice(0, 15)
  const logCard = h('div', { class: 'card' }, h('div', { class: 'card-title' }, '最近主动记录', h('span', { class: 'badge' }, String(mineLogs.length))))
  if (!mineLogs.length) logCard.append(h('div', { class: 'muted' }, '还没有主动记录。'))
  for (const r of mineLogs) {
    logCard.append(h('div', { class: 'perm-chat-row' },
      h('div', { class: 'perm-chat-name' }, `${r.person_name || r.person_qq} · ${r.status}`,
        h('div', { class: 'muted', style: 'font-size:10px' }, new Date((r.sent_at || 0) * 1000).toLocaleString())),
      h('div', { class: 'muted', style: 'max-width:60%;font-size:11px' }, r.message || r.error || '')))
  }
  wrap.append(logCard)
}

async function renderBackup(container = null) {
  const wrap = container || (() => {
    const main = $('#main')
    main.innerHTML = ''
    const w = h('div', { class: 'main-inner' })
    main.append(w)
    return w
  })()
  let items = []
  const listBox = h('div', { class: 'wb-list' })
  const refresh = async () => {
    const r = await api('/api/system/backups').catch(() => ({ items: [] }))
    items = r.items || []
    countBadge.textContent = String(items.length)
    listBox.innerHTML = ''
    if (!items.length) listBox.append(h('div', { class: 'muted' }, '还没有备份。'))
    for (const it of items) {
      const row = h('div', { class: 'wb-row' },
        h('div', { class: 'wb-row-main' },
          h('div', { class: 'wb-row-title' }, it.name),
          h('div', { class: 'muted' }, `${fmtBytes(it.size)} · ${new Date((it.created_at || 0) * 1000).toLocaleString()}`)),
        h('div', { class: 'page-actions' },
          h('button', { class: 'btn btn-ghost btn-sm', onclick: () => download(it.name) }, '下载'),
          h('button', { class: 'btn btn-ghost btn-sm', onclick: async () => {
            if (!confirm('删除这个备份？')) return
            const r = await api('/api/system/backups/' + encodeURIComponent(it.name), { method: 'DELETE' })
            if (!r.ok) return toast(r.error || '删除失败', 'err')
            toast('已删除', 'ok'); refresh()
          } }, '删除')))
      listBox.append(row)
    }
  }
  async function download(name) {
    const res = await fetch('/api/system/backups/' + encodeURIComponent(name), {
      headers: panelToken ? { 'X-Panel-Token': panelToken } : {},
    })
    if (!res.ok) return toast('下载失败', 'err')
    const blob = await res.blob()
    const a = document.createElement('a')
    a.href = URL.createObjectURL(blob); a.download = name; a.click()
    setTimeout(() => URL.revokeObjectURL(a.href), 3000)
  }
  const createBtn = h('button', { class: 'btn btn-primary btn-sm', onclick: async () => {
    createBtn.disabled = true
    try {
      const r = await api('/api/system/backups', { method: 'POST', body: {} }).catch(e => ({ ok: false, error: e.message }))
      if (!r.ok) return toast(r.error || '备份失败', 'err')
      toast('备份完成：' + r.name, 'ok'); refresh()
    } finally { createBtn.disabled = false }
  } }, '立即备份')
  const upload = h('input', { type: 'file', accept: '.zip,application/zip', style: 'display:none' })
  upload.addEventListener('change', async () => {
    const f = upload.files?.[0]; if (!f) return
    if (!confirm('导入备份？会先解到暂存区，重启 Novabot 后替换当前数据。')) { upload.value = ''; return }
    const fd = new FormData(); fd.append('file', f)
    const res = await fetch('/api/system/backups/restore', {
      method: 'POST', headers: panelToken ? { 'X-Panel-Token': panelToken } : {}, body: fd,
    })
    const r = await res.json().catch(() => ({ ok: false, error: '上传失败' }))
    upload.value = ''
    if (!r.ok) return toast(r.error || '恢复失败', 'err')
    toast('已暂存；重启 Novabot 后生效', 'ok')
  })
  const countBadge = h('span', { class: 'badge' }, String(items.length))
  if (!container) {
    wrap.append(pageHead('备份与恢复', '配置、记忆、人格、表情、权限和会话数据打成一个包',
      createBtn, h('button', { class: 'btn btn-ghost btn-sm', onclick: () => upload.click() }, '导入备份'), upload))
  } else {
    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'wb-card-head' },
        h('div', {},
          h('div', { class: 'card-title', style: 'margin:0' }, '整机数据快照打包与恢复', h('span', { class: 's-scope s-scope-global' }, '🌐 系统全局')),
          h('div', { class: 'hint', style: 'margin-top:3px' }, '包含全部 Bot 的配置、记忆、人格、表情、权限与会话数据。')),
        h('div', { style: 'display:flex;gap:8px' }, createBtn, h('button', { class: 'btn btn-ghost btn-sm', onclick: () => upload.click() }, '导入备份'), upload))))
  }
  wrap.append(h('div', { class: 'card' },
    h('div', { class: 'card-title' }, '备份文件', countBadge),
    h('div', { class: 'hint' }, '备份放在 data/backups。导入只暂存，重启后才替换；替换前会自动留一份 pre-restore 备份。'),
    listBox))
  await refresh()
}

async function openSetupWizard() {
  const [safety, vals, gw, guide] = await Promise.all([
    api('/api/system/safety').catch(() => ({})),
    api('/api/settings/values').catch(() => ({ values: {} })),
    api('/api/gateway/status').catch(() => ({ accounts: [] })),
    api('/api/help/guide').catch(() => ({})),
  ])
  const v = vals.values || {}
  const mask = h('div', { class: 'modal-mask' })
  const owner = h('input', { type: 'text', class: 'wide', value: v['security.owner_qq'] || '', placeholder: '你的 QQ 号' })
  const dry = h('input', { type: 'checkbox' }); dry.checked = Boolean(safety.dry_run)
  const master = h('input', { type: 'checkbox' }); master.checked = safety.master_enabled !== false
  let selectedBase = (guide && guide.current_base) || 'dsh'
  let pluginMap = (guide && guide.plugins && guide.plugins.by_id) || {}

  const baseChoices = [
    { id: 'dsh', label: 'DSH 底座', desc: '默认多 Agent 桌面底座（含视觉/工具生态）' },
    { id: 'antigravity', label: '反重力底座 (Antigravity)', desc: '纯反重力独立主底座，无需 DSH' },
    { id: 'trae', label: 'TRAE 桥接底座', desc: '本地 TRAE 协议桥与代理网关' },
    { id: 'api', label: '普通 API / Ollama', desc: '直连 OpenAI 兼容接口（无需底座插件）' },
  ]
  const baseGrid = h('div', { style: 'display:grid;grid-template-columns:1fr 1fr;gap:8px;margin-top:6px' })
  const pluginPromptBox = h('div', {})
  const pluginNoticeBox = h('div', {})
  const pluginBox = h('div', { style: 'margin-top:10px' })
  let wizardNotice = null
  let installingPlugin = ''
  let dismissedPromptFor = ''

  function drawWizardNotice() {
    pluginNoticeBox.innerHTML = ''
    if (!wizardNotice) return
    pluginNoticeBox.append(h('div', {
      class: 'help-notice-banner ' + (wizardNotice.kind === 'err' ? 'is-err' : 'is-ok'),
    },
    h('div', { style: 'flex:1' }, (wizardNotice.kind === 'err' ? '⚠ ' : '✓ ') + wizardNotice.text),
    h('button', {
      type: 'button',
      class: 'btn btn-ghost btn-sm',
      style: 'padding:2px 6px;min-height:auto',
      onclick: () => { wizardNotice = null; drawWizardNotice() },
    }, '×')))
  }

  function drawPluginPrompt() {
    pluginPromptBox.innerHTML = ''
    const curP = pluginMap[selectedBase]
    if (!curP || curP.installed || dismissedPromptFor === selectedBase) return
    const labelObj = baseChoices.find(x => x.id === selectedBase)
    const baseLabel = (labelObj && labelObj.label) || selectedBase
    const busy = installingPlugin === selectedBase
    pluginPromptBox.append(h('div', {
      class: 'help-notice-banner',
      style: 'border-color:var(--accent-border);background:color-mix(in srgb, var(--accent) 7%, var(--bg-surface));align-items:center;flex-wrap:wrap',
    },
    h('div', { style: 'flex:1;min-width:220px' },
      h('strong', {}, `检测到「${baseLabel}」尚未安装插件`),
      h('div', { class: 'hint', style: 'margin-top:2px' }, curP.detail || '点击右侧按钮即可一键安装。')),
    h('div', { style: 'display:flex;gap:6px;flex-wrap:wrap' },
      h('button', {
        type: 'button',
        class: 'btn btn-primary btn-sm',
        disabled: Boolean(installingPlugin) || null,
        onclick: () => installWizardPlugin(selectedBase, curP.name),
      }, busy ? '安装中…' : '立即一键安装'),
      h('button', {
        type: 'button',
        class: 'btn btn-ghost btn-sm',
        disabled: Boolean(installingPlugin) || null,
        onclick: () => { dismissedPromptFor = selectedBase; drawPluginPrompt() },
      }, '暂不安装'))))
  }

  async function installWizardPlugin(pid, pname) {
    if (installingPlugin) return { ok: false, error: '已有插件正在安装，请稍候…' }
    installingPlugin = pid
    drawPluginPrompt()
    drawBasePicker()
    try {
      const r = await api('/api/help/plugins/install', { method: 'POST', body: { plugin: pid } }).catch(e => ({ ok: false, error: e.message }))
      if (r && r.plugins && r.plugins.by_id) pluginMap = r.plugins.by_id
      if (!r || !r.ok) {
        const errMsg = (r && r.error) || `${pname} 安装失败`
        wizardNotice = { kind: 'err', text: errMsg }
        toast(errMsg, 'err')
        if (typeof showNoticeModal === 'function') {
          showNoticeModal(`无法安装 ${pname}`, errMsg, 'err')
        }
      } else {
        const okMsg = r.message || `${pname} 安装完成`
        wizardNotice = { kind: 'ok', text: okMsg }
        dismissedPromptFor = ''
        toast(okMsg, 'ok')
      }
      return r || { ok: false, error: '安装失败' }
    } finally {
      installingPlugin = ''
      drawWizardNotice()
      drawPluginPrompt()
      drawBasePicker()
    }
  }

  function drawBasePicker() {
    baseGrid.innerHTML = ''
    for (const b of baseChoices) {
      const pinfo = pluginMap[b.id]
      const active = selectedBase === b.id
      const statusTxt = pinfo ? (pinfo.installed ? ' · 插件已装' : ' · 插件未装') : ''
      baseGrid.append(h('button', {
        type: 'button',
        class: 'btn ' + (active ? 'btn-primary' : 'btn-ghost'),
        style: 'height:auto;padding:8px 10px;text-align:left;display:flex;flex-direction:column;align-items:flex-start;gap:2px',
        disabled: Boolean(installingPlugin) || null,
        onclick: () => {
          selectedBase = b.id
          dismissedPromptFor = ''
          drawBasePicker()
          drawPluginPrompt()
        },
      },
      h('span', { style: 'font-weight:600' }, (active ? '✓ ' : '') + b.label + statusTxt),
      h('span', { style: 'font-size:11px;opacity:.85;font-weight:400' }, b.desc)))
    }

    pluginBox.innerHTML = ''
    const allPlugins = ['dsh', 'antigravity', 'trae'].map(k => pluginMap[k]).filter(Boolean)
    if (allPlugins.length) {
      const list = h('div', { style: 'display:flex;flex-direction:column;gap:6px' })
      for (const p of allPlugins) {
        const highlight = p.id === selectedBase && !p.installed
        const busy = installingPlugin === p.id
        list.append(h('div', {
          style: 'display:flex;align-items:center;gap:8px;padding:6px 8px;border-radius:8px;border:1px solid var(--border);' + (highlight ? 'background:var(--surface-2);' : ''),
        },
        h('span', { class: 'tag ' + (p.installed ? 'ok' : 'warn') }, p.installed ? '已安装' : '未安装'),
        h('div', { style: 'flex:1;min-width:0' },
          h('div', { style: 'font-size:12px;font-weight:600' }, p.name),
          h('div', { class: 'hint', style: 'font-size:11px' }, p.detail)),
        !p.installed ? h('button', {
          type: 'button',
          class: 'btn btn-primary btn-sm',
          disabled: Boolean(installingPlugin) || null,
          onclick: () => installWizardPlugin(p.id, p.name),
        }, busy ? '安装中…' : '一键安装') : null))
      }
      pluginBox.append(list)
    }
  }
  drawBasePicker()
  drawPluginPrompt()

  const close = () => { mask.classList.remove('show'); setTimeout(() => mask.remove(), 160) }
  const modal = h('div', { class: 'modal', style: 'width:min(660px,94vw)' },
    h('div', { class: 'modal-head' }, h('div', { class: 'modal-title' }, '首次设置与安装辅助'), h('button', { class: 'btn btn-ghost btn-sm', onclick: close }, '稍后')),
    h('div', { class: 'modal-body', style: 'max-height:74vh;overflow:auto' },
      h('div', { class: 'card-title' }, '1. 选择主对话底座（DSH / 反重力 / TRAE / API）'),
      h('div', { class: 'hint' }, '请选择你打算使用的底座；若对应插件尚未安装，可点击立即一键安装。'),
      baseGrid,
      pluginPromptBox,
      pluginNoticeBox,
      pluginBox,
      h('div', { class: 'card-title', style: 'margin-top:16px' }, '2. 主人'),
      h('div', { class: 'persona-field' }, h('label', {}, '主人 QQ'), owner),
      h('div', { class: 'hint' }, '主人拥有完整权限；群聊权限仍按账号权限表。'),
      h('div', { class: 'card-title', style: 'margin-top:16px' }, '3. 安全与接入'),
      h('label', { class: 'perm-row' }, master, h('span', {}, '总开关'), h('span', { class: 'muted', style: 'margin-left:auto' }, '关闭后不向 QQ 发任何消息')),
      h('label', { class: 'perm-row' }, dry, h('span', {}, '先试运行'), h('span', { class: 'muted', style: 'margin-left:auto' }, '只写日志，不真实发送')),
      h('div', { class: 'muted', style: 'margin-top:6px' }, `当前账号 ${(gw.accounts || []).length} 个；可在「帮助 → 新设备安装索引」随时补装环境与插件。`),
      h('div', { style: 'display:flex;gap:8px;margin-top:10px;flex-wrap:wrap' },
        h('button', { class: 'btn btn-ghost btn-sm', onclick: () => { close(); if (typeof openHelpModal === 'function') openHelpModal('install') } }, '打开新设备安装索引'),
        h('button', { class: 'btn btn-ghost btn-sm', onclick: () => { close(); if (typeof openHelpModal === 'function') openHelpModal('agent') } }, '复制 AI 自动安装提示词')),
      h('div', { class: 'proactive-actions', style: 'margin-top:20px' },
        h('button', { class: 'btn btn-primary', onclick: async () => {
          if (installingPlugin) return toast('插件正在安装中，请稍候…', 'err')
          const set = async (key, value) => api('/api/settings/set', { method: 'POST', body: { key, value, account_id: '' } })
          const ownerVal = owner.value.trim()
          const rBase = await api('/api/help/select-base', { method: 'POST', body: { base: selectedBase, account_id: '' } }).catch(e => ({ ok: false, error: e.message }))
          if (!rBase || !rBase.ok) return toast((rBase && rBase.error) || '保存底座失败', 'err')
          const r1 = ownerVal
            ? await api('/api/system/owner', { method: 'POST', body: { qq: ownerVal } }).catch(e => ({ ok: false, error: e.message }))
            : { ok: true }
          const r2 = await set('runtime.master_enabled', master.checked)
          const r3 = await set('runtime.dry_run', dry.checked)
          const r4 = await set('runtime.setup_done', true)
          if (![r1, r2, r3, r4].every(x => x && x.ok)) return toast((r1 && r1.error) || '保存失败', 'err')
          close(); toast('首次设置已保存', 'ok'); go('overview')
        } }, '完成'),
        h('button', { class: 'btn btn-ghost', onclick: async () => {
          await api('/api/settings/set', { method: 'POST', body: { key: 'runtime.setup_done', value: true, account_id: '' } }).catch(() => null)
          close()
        } }, '以后再说'))))
  mask.append(modal)
  mask.addEventListener('click', e => { if (e.target === mask) close() })
  document.body.append(mask)
  requestAnimationFrame(() => mask.classList.add('show'))
}

function bridgeSettingsCard(values, refresh) {
  const bridgeOn = values['llm.bridge_router_enabled'] === true
  const bridgeSave = async (key, value) => {
    const r = await api('/api/settings/set', {
      method: 'POST',
      body: { key, value, account_id: currentAccount },
    }).catch(e => ({ ok: false, error: e.message }))
    if (!r.ok) { toast(r.error || '保存失败', 'err'); return false }
    values[key] = r.value
    return true
  }
  const bridgeTag = (ok) => h('span', { class: 'tag ' + (ok ? 'ok' : 'warn') }, ok ? '已配置' : '未填写')
  const bridgeSelect = (key, label, options) => {
    const sel = h('select', { class: 'wide', style: 'max-width:260px' },
      ...options.map(([value, text]) => h('option', { value, selected: String(values[key] ?? '') === value }, text)))
    sel.addEventListener('change', async () => { if (await bridgeSave(key, sel.value)) refresh() })
    return h('label', { class: 'perm-row' }, h('span', { style: 'min-width:140px' }, label), sel)
  }
  const bridgeInput = (key, label, placeholder = '', secret = false) => {
    const current = String(values[key] ?? '')
    const inp = h('input', {
      type: secret ? 'password' : 'text', class: 'wide',
      value: secret ? '' : current,
      placeholder: secret && current ? '已设置，留空不改' : placeholder,
    })
    inp.addEventListener('change', () => {
      if (secret && !inp.value.trim()) return
      bridgeSave(key, inp.value.trim())
    })
    return h('div', { class: 'persona-field' }, h('label', {}, label), inp)
  }
  const bridgeTest = async (platform, note) => {
    const endpoint = String(values[platform === 'trae' ? 'llm.trae_bridge_endpoint' : 'llm.openai_bridge_base_url'] || '').trim()
    const token = String(values[platform === 'trae' ? 'llm.trae_bridge_token' : 'llm.openai_bridge_api_key'] || '').trim()
    if (note) { note.textContent = '测试中…'; note.style.color = '' }
    const r = await api('/api/settings/bridge/test', { method: 'POST', body: { platform, endpoint, token } })
      .catch(e => ({ ok: false, error: e.message }))
    if (note) {
      note.textContent = r.ok ? `连接成功 · ${r.latency_ms}ms` : `失败：${r.error || r.detail || '无响应'}`
      note.style.color = r.ok ? 'var(--ok)' : 'var(--err)'
    }
  }
  const bridgeRow = (name, desc, control, ok, testPlatform = '') => {
    const note = h('span', { class: 'muted', style: 'font-size:10px;text-align:right;line-height:1.5' }, '')
    return h('div', {
      class: 'perm-row', style: 'align-items:flex-start;gap:14px;padding:12px 0;border-top:1px solid var(--line)',
    },
      h('div', { style: 'min-width:170px' },
        h('div', { style: 'font-weight:600' }, name),
        h('div', { class: 'muted', style: 'font-size:11px;line-height:1.6;margin-top:4px' }, desc)),
      h('div', { style: 'flex:1;min-width:240px' }, control),
      h('div', { style: 'display:flex;flex-direction:column;align-items:flex-end;gap:6px;min-width:150px' },
        bridgeTag(ok),
        testPlatform ? h('button', { class: 'btn btn-ghost btn-sm', onclick: () => bridgeTest(testPlatform, note) }, '测试连接') : null,
        testPlatform ? note : null))
  }

  const bridgeCard = h('div', { class: 'card' },
    h('div', { class: 'card-title' }, '桥接平台',
      h('span', { class: 'tag ' + (bridgeOn ? 'ok' : 'warn') }, bridgeOn ? '多桥接已启用' : '未启用')),
    h('div', { class: 'hint', style: 'margin-bottom:8px' },
      bridgeOn
        ? '注意：已启用多桥接，下面的选择会影响现有 bot。'
        : '当前现有 bot 继续走 DSH。这里只保存待用配置，不会自动接管 bot。'),
    h('label', { class: 'perm-row', style: 'padding:10px 0' },
      (() => {
        const cb = h('input', { type: 'checkbox' }); cb.checked = bridgeOn
        cb.addEventListener('change', async () => {
          if (cb.checked && !confirm('启用多桥接后，现有 bot 会按这里的选择切换平台。确认启用？')) { cb.checked = false; return }
          if (await bridgeSave('llm.bridge_router_enabled', cb.checked)) refresh()
        })
        return cb
      })(),
      h('span', { style: 'font-weight:600' }, '启用多桥接'),
      h('span', { class: 'muted', style: 'margin-left:auto;font-size:11px' }, '关闭时完全沿用现有 DSH 单桥接路径')),
    bridgeRow('DSH', '现有默认；地址来自设置 → 模型 → Agent 地址',
      h('div', { class: 'muted' }, String(values['llm.agent_endpoint'] || '未配置')),
      Boolean(values['llm.agent_enabled'] && values['llm.agent_endpoint'])),
    bridgeRow('TRAE', '独立试验桥 / trae-gateway；支持自动发现本机全部 traecode / traework 模型',
      (() => {
        const pickerWrap = h('div', { style: 'margin-top:6px;display:flex;gap:6px;align-items:center;flex-wrap:wrap' })
        const traePickSel = h('select', { class: 'wide', style: 'max-width:260px;display:none' })
        traePickSel.addEventListener('change', async () => {
          if (!traePickSel.value) return
          if (await bridgeSave('llm.trae_model', traePickSel.value)) {
            toast(`已选择 TRAE 模型：${traePickSel.value}`, 'ok')
            refresh()
          }
        })
        const fetchTraeBtn = h('button', {
          type: 'button',
          class: 'btn btn-ghost btn-sm',
          onclick: async () => {
            fetchTraeBtn.disabled = true
            fetchTraeBtn.textContent = '检测中…'
            try {
              const r = await api('/api/settings/trae/models' + accQuery()).catch(e => ({ ok: false, error: e.message }))
              if (!r || !r.ok || !(r.models || []).length) {
                toast((r && r.error) || '未检测到运行中的本机 TRAE 桥或 trae-gateway', 'err')
                return
              }
              traePickSel.innerHTML = ''
              traePickSel.append(h('option', { value: '' }, `选择检测到的 TRAE 模型（共 ${r.models.length} 个）`))
              for (const m of r.models) {
                traePickSel.append(h('option', { value: m.id, selected: m.id === String(values['llm.trae_model'] || '') || null }, m.label || m.name || m.id))
              }
              traePickSel.style.display = ''
              toast(`已检测到 ${r.models.length} 个 TRAE 可用模型`, 'ok')
            } finally {
              fetchTraeBtn.disabled = false
              fetchTraeBtn.textContent = '自动拉取模型'
            }
          },
        }, '自动拉取模型')
        pickerWrap.append(
          h('button', {
            type: 'button',
            class: 'btn btn-ghost btn-sm',
            onclick: async () => {
              await bridgeSave('llm.trae_bridge_endpoint', 'http://127.0.0.1:9230/novabot/api/chat')
              await bridgeSave('llm.trae_bridge_token', 'novabot-trae-local')
              refresh()
            },
          }, '填入本机试验桥（不启用）'),
          fetchTraeBtn,
          traePickSel,
        )
        return h('div', {},
          bridgeInput('llm.trae_bridge_endpoint', 'TRAE 桥地址', 'http://127.0.0.1:9230/novabot/api/chat'),
          bridgeInput('llm.trae_model', 'TRAE 模型名', 'traecode/DeepSeek-V4-Pro 或 traework/glm-5.3'),
          bridgeInput('llm.trae_bridge_token', 'TRAE 桥令牌', '', true),
          pickerWrap)
      })(),
      Boolean(values['llm.trae_bridge_endpoint']), 'trae'),
    bridgeRow('OpenAI 兼容', '任何 OpenAI 兼容 API 或本地 Ollama；支持自动拉取可用模型列表',
      (() => {
        const pickerWrap = h('div', { style: 'margin-top:6px;display:flex;gap:6px;align-items:center;flex-wrap:wrap' })
        const modelPickSel = h('select', { class: 'wide', style: 'max-width:240px;display:none' })
        modelPickSel.addEventListener('change', async () => {
          if (!modelPickSel.value) return
          if (await bridgeSave('llm.openai_bridge_model', modelPickSel.value)) {
            toast(`已选择模型：${modelPickSel.value}`, 'ok')
            refresh()
          }
        })
        const fetchBtn = h('button', {
          type: 'button',
          class: 'btn btn-ghost btn-sm',
          onclick: async () => {
            fetchBtn.disabled = true
            fetchBtn.textContent = '拉取中…'
            try {
              const r = await api('/api/settings/openai/models', {
                method: 'POST',
                body: {
                  base_url: String(values['llm.openai_bridge_base_url'] || '').trim(),
                  api_key: String(values['llm.openai_bridge_api_key'] || '').trim(),
                  account_id: currentAccount,
                },
              }).catch(e => ({ ok: false, error: e.message }))
              if (!r || !r.ok || !(r.models || []).length) {
                toast((r && r.error) || '未拉取到可用模型', 'err')
                return
              }
              modelPickSel.innerHTML = ''
              modelPickSel.append(h('option', { value: '' }, `选择检测到的模型（共 ${r.models.length} 个）`))
              for (const m of r.models) {
                modelPickSel.append(h('option', { value: m.id, selected: m.id === String(values['llm.openai_bridge_model'] || '') || null }, m.name || m.id))
              }
              modelPickSel.style.display = ''
              toast(`已从 ${r.source === 'ollama' ? 'Ollama' : 'OpenAI 兼容 API'} 检测到 ${r.models.length} 个模型`, 'ok')
            } finally {
              fetchBtn.disabled = false
              fetchBtn.textContent = '自动拉取模型'
            }
          },
        }, '自动拉取模型')
        pickerWrap.append(fetchBtn, modelPickSel)
        return h('div', {},
          bridgeInput('llm.openai_bridge_base_url', 'base_url', 'https://api.deepseek.com/v1 或 http://127.0.0.1:11434/v1'),
          bridgeInput('llm.openai_bridge_model', '模型名', 'gpt-4o / deepseek-chat'),
          bridgeInput('llm.openai_bridge_api_key', 'API Key', '', true),
          pickerWrap)
      })(),
      Boolean(values['llm.openai_bridge_base_url'] && values['llm.openai_bridge_model']), 'openai'),
    h('div', { class: 'card-subtitle', style: 'margin:14px 0 4px' }, '选择平台'),
    bridgeSelect('llm.bridge_default', '默认平台', [['dsh', 'DSH'], ['trae', 'TRAE'], ['openai', 'OpenAI 兼容']]),
    bridgeSelect('llm.owner_private_bridge', '主人私聊', [['follow', '跟随默认'], ['dsh', 'DSH'], ['trae', 'TRAE'], ['openai', 'OpenAI 兼容']]),
    bridgeSelect('llm.group_bridge', '群聊', [['follow', '跟随默认'], ['dsh', 'DSH'], ['trae', 'TRAE'], ['openai', 'OpenAI 兼容']]),
    h('label', { class: 'perm-row' },
      (() => {
        const cb = h('input', { type: 'checkbox' }); cb.checked = values['llm.bridge_failover'] !== false
        cb.addEventListener('change', () => bridgeSave('llm.bridge_failover', cb.checked))
        return cb
      })(),
      h('span', {}, '故障切换'),
      h('span', { class: 'muted', style: 'margin-left:auto;font-size:11px' }, '只切连接/超时/5xx，不按回答内容切')))

  return bridgeCard
}

function modelSettingsCard(values, refresh) {
  const save = async (key, value) => {
    const r = await api('/api/settings/set', { method: 'POST', body: { key, value, account_id: currentAccount } })
      .catch(e => ({ ok: false, error: e.message }))
    if (!r.ok) { toast(r.error || '保存失败', 'err'); return false }
    values[key] = r.value
    return true
  }
  const platform = String(values['llm.agent_type'] || 'dsh')
  const platformSel = h('select', { class: 'wide', style: 'max-width:260px' },
    ...[['dsh', 'DSH'], ['trae', 'TRAE'], ['antigravity', 'Antigravity']].map(([v, label]) => h('option', { value: v, selected: platform === v }, label)))
  platformSel.addEventListener('change', async () => {
    const next = platformSel.value
    await save('llm.agent_type', next)
    await save('llm.agent_enabled', true)
    if (next === 'trae') {
      await save('llm.bridge_router_enabled', true)
      await save('llm.bridge_default', 'trae')
      await save('llm.owner_private_bridge', 'follow')
      await save('llm.group_bridge', 'follow')
      if (!values['llm.trae_bridge_endpoint']) await save('llm.trae_bridge_endpoint', 'http://127.0.0.1:9230/novabot/api/chat')
    } else {
      await save('llm.bridge_router_enabled', false)
    }
    refresh()
  })
  const select = (key, label, options) => {
    const el = h('select', { class: 'wide', style: 'max-width:300px' },
      ...options.map(([v, text]) => h('option', { value: v, selected: String(values[key] ?? '') === v }, text)))
    el.addEventListener('change', () => save(key, el.value))
    return h('label', { class: 'perm-row' }, h('span', { style: 'min-width:120px' }, label), el)
  }
  const input = (key, label, placeholder = '', secret = false) => {
    const current = String(values[key] ?? '')
    const el = h('input', {
      type: secret ? 'password' : 'text', class: 'wide',
      value: secret ? '' : current,
      placeholder: secret && current ? '已设置，留空不改' : placeholder,
    })
    el.addEventListener('change', () => {
      if (secret && !el.value.trim()) return
      save(key, el.value.trim())
    })
    return h('div', { class: 'persona-field' }, h('label', {}, label), el)
  }
  const dshCard = () => {
    const current = String(values['llm.dsh_model'] || 'deepseek-flash')
    const provider = String(values['llm.dsh_provider'] || '')
    const isTrae = provider === 'newapi' || current.startsWith('traecode/') || current.startsWith('traework/')
    const nativeSel = h('select', { class: 'wide', style: 'max-width:340px' })
    const traeSel = h('select', { class: 'wide', style: 'max-width:340px' })
    const nativeModels = [
      ['deepseek-flash', 'DeepSeek-V4.1-Flash'],
      ['deepseek-v4-pro', 'DeepSeek-V4-Pro'],
    ]
    const traeModels = [
      ['traecode/DeepSeek-V4-Pro', 'Trae Code · DeepSeek-V4-Pro'],
      ['traecode/glm-5.2', 'Trae Code · GLM-5.2'],
      ['traecode/DeepSeek-V4-Flash', 'Trae Code · DeepSeek-V4-Flash'],
    ]
    const fillTrae = (models) => {
      const unavailable = new Set(['glm-5.3', 'traecode/glm-5.3', 'deepseek-v4.1-flash', 'traecode/deepseek-v4.1-flash'])
      const byName = new Map()
      for (const [id, name] of models) {
        if (unavailable.has(String(id))) continue
        const key = String(name || id)
        const prev = byName.get(key)
        if (!prev || String(id).startsWith('traecode/') || String(id).startsWith('traework/')) byName.set(key, [id, name])
      }
      let list = [...byName.values()]
      if (!list.some(([id]) => id === current) && current && (current.startsWith('traecode/') || current.startsWith('traework/'))) {
        list = [[current, current], ...list]
      }
      traeSel.innerHTML = ''
      traeSel.append(h('option', { value: '', selected: !isTrae }, '未选择 TRAE 模型'))
      for (const [id, name] of list) {
        const prefix = String(id).startsWith('traework/') ? 'Work · ' : (String(id).startsWith('traecode/') ? 'Code · ' : '')
        traeSel.append(h('option', { value: id, selected: isTrae && current === id }, prefix + name))
      }
    }
    nativeSel.append(h('option', { value: '', selected: isTrae }, '未选择 DSH 原生模型'))
    for (const [id, name] of nativeModels) nativeSel.append(h('option', { value: id, selected: !isTrae && current === id }, name))
    fillTrae(traeModels)
    setTimeout(async () => {
      const r = await api('/api/settings/trae/models' + (currentAccount ? '?account_id=' + encodeURIComponent(currentAccount) : ''))
        .catch(() => null)
      if (r?.ok && (r.models || []).length) {
        fillTrae((r.models || []).map(x => [x.id, x.name || x.id]))
      }
    }, 30)
    nativeSel.addEventListener('change', async () => {
      if (!nativeSel.value) return
      await save('llm.dsh_model', nativeSel.value)
      await save('llm.dsh_provider', '')
      refresh()
    })
    traeSel.addEventListener('change', async () => {
      if (!traeSel.value) return
      await save('llm.dsh_model', traeSel.value)
      await save('llm.dsh_provider', 'newapi')
      refresh()
    })
    return h('div', {},
      h('div', { class: 'card-subtitle', style: 'margin:12px 0 4px' }, 'DSH 原生模型'),
      h('div', { class: 'hint' }, '直接走 DSH 默认 DeepSeek 提供方。'),
      h('div', { class: 'perm-row' }, h('span', { style: 'min-width:120px' }, '模型'), nativeSel),
      h('div', { class: 'card-subtitle', style: 'margin:14px 0 4px' }, 'TRAE 模型'),
      h('div', { class: 'hint' }, '经 DSH 的 newapi 路由调用 Trae Code，仍然保留 DSH 工具/文件能力。'),
      h('div', { class: 'perm-row' }, h('span', { style: 'min-width:120px' }, '模型'), traeSel),
      select('llm.dsh_reasoning_effort', '思考强度', [['low', 'Low'], ['high', 'High'], ['max', 'Max']]),
      h('div', { class: 'card-subtitle', style: 'margin:14px 0 4px' }, '主人私聊覆盖'),
      h('div', { class: 'hint' }, '只对主人私聊生效；留空则跟随上面的全局模型/强度。'),
      select('llm.owner_private_model', '主人私聊模型', [
        ['', '跟随 DSH 模型'], ['deepseek-flash', 'DSH · DeepSeek-V4.1-Flash'],
        ['deepseek-v4-pro', 'DSH · DeepSeek-V4-Pro'],
      ]),
      select('llm.owner_private_reasoning_effort', '主人私聊思考强度', [
        ['', '跟随全局'], ['low', 'Low'], ['high', 'High'], ['max', 'Max'],
      ]),
      select('llm.antigravity_model', '最终回复模型', [
        ['gemini-4-neon', 'Gemini 4 Neon'], ['gemini-helium', 'Gemini Helium（轻量推荐）'],
        ['gemini-4-carbon', 'Gemini 4 Carbon'], ['gemini-4-argon', 'Gemini 4 Argon'],
        ['gemini-3.8-flash', 'Gemini 3.8 Flash'],
      ]),
      select('llm.antigravity_effort', '最终回复挡位', [['low', 'Low'], ['medium', 'Medium'], ['high', 'High'], ['xhigh', 'XHigh']]),
      (() => {
        const cb = h('input', { type: 'checkbox' }); cb.checked = values['llm.antigravity_reply_enabled'] === true
        cb.addEventListener('change', () => save('llm.antigravity_reply_enabled', cb.checked))
        return h('label', { class: 'perm-row' }, cb, h('span', {}, '最终回复交给反重力'),
          h('span', { class: 'muted' }, '更多功能替代勾选与分场景路由请前往「平台与联动」'),
          h('button', { type: 'button', class: 'btn btn-ghost btn-sm', style: 'margin-left:auto', onclick: () => go('platform') }, '打开联动面板 →'))
      })(),
      input('llm.agent_endpoint', 'DSH 地址', 'http://127.0.0.1:<端口>/novabot/api/chat'),
      input('llm.agent_token', 'DSH 令牌', '', true))
  }
  const antigravityCard = () => {
    const families = {
      'gemini-4-neon': ['low', 'medium', 'high', 'xhigh'],
      'gemini-helium': ['low', 'medium', 'high', 'xhigh'],
      'gemini-4-hydrogen': ['low', 'medium', 'high', 'xhigh'],
      'gemini-4-carbon': ['low', 'medium', 'high'],
      'gemini-4-argon': ['low', 'medium', 'high'],
      'gemini-3.8-flash': ['low', 'medium', 'high'],
      'gemini-pro-orchestrator': ['neon', 'carbon', 'argon'],
      'claude-opus-5-5': ['low', 'medium', 'high'],
      'claude-sonnet-5-5': ['low', 'medium', 'high'],
      'gpt-oss-120b': ['medium'],
    }
    const familySel = h('select', { class: 'wide', style: 'max-width:300px' })
    const effortSel = h('select', { class: 'wide', style: 'max-width:180px' })
    const ownerSel = h('select', { class: 'wide', style: 'max-width:180px' })
    const fillEfforts = () => {
      const family = familySel.value
      const opts = families[family] || ['low', 'medium', 'high']
      const current = String(values['llm.antigravity_effort'] || 'low')
      effortSel.innerHTML = ''
      for (const e of opts) effortSel.append(h('option', { value: e, selected: e === current }, e))
      const owner = String(values['llm.antigravity_owner_private_effort'] || 'high')
      ownerSel.innerHTML = ''
      for (const e of opts) ownerSel.append(h('option', { value: e, selected: e === owner }, e))
    }
    for (const family of Object.keys(families)) {
      familySel.append(h('option', { value: family, selected: family === String(values['llm.antigravity_model'] || 'gemini-4-neon') }, family))
    }
    fillEfforts()
    familySel.addEventListener('change', async () => { await save('llm.antigravity_model', familySel.value); fillEfforts() })
    effortSel.addEventListener('change', () => save('llm.antigravity_effort', effortSel.value))
    ownerSel.addEventListener('change', () => save('llm.antigravity_owner_private_effort', ownerSel.value))
    return h('div', {},
      h('div', { class: 'card-subtitle', style: 'margin:12px 0 4px' }, 'Gemini / Antigravity'),
      h('div', { class: 'perm-row' }, h('span', { style: 'min-width:120px' }, '模型'), familySel),
      h('div', { class: 'perm-row' }, h('span', { style: 'min-width:120px' }, '默认挡位'), effortSel,
        h('span', { class: 'muted' }, '群聊和其他人私聊')),
      h('div', { class: 'perm-row' }, h('span', { style: 'min-width:120px' }, '主人私聊挡位'), ownerSel,
        h('span', { class: 'muted' }, '默认 high')),
      input('llm.antigravity_command', 'agy 路径', '%USERPROFILE%\\.gemini\\bin\\agy.exe'),
      input('llm.antigravity_app_data_dir', '数据目录', 'antigravity'),
      input('llm.antigravity_proxy', '代理', 'http://127.0.0.1:10808'),
      input('llm.antigravity_timeout_sec', '单轮超时（秒）', '180'))
  }
  const traeCard = () => {
    const defaultModels = [
      ['traecode/DeepSeek-V4-Pro', 'TRAE · DeepSeek-V4-Pro'],
      ['traecode/DeepSeek-V4-Flash', 'TRAE · DeepSeek-V4-Flash'],
      ['traecode/glm-5.2', 'TRAE · GLM-5.2'],
      ['traecode/Doubao-Seed-Code', 'TRAE · Doubao-Seed-Code'],
    ]
    const modelSel = h('select', { class: 'wide', style: 'max-width:320px' })
    const fill = (models) => {
      // 上游目录同时返回原始 ID 和 traecode/ 前缀别名，按名称去重。
      const unavailable = new Set(['glm-5.3', 'traecode/glm-5.3', 'deepseek-v4.1-flash', 'traecode/deepseek-v4.1-flash'])
      const byName = new Map()
      for (const [id, name] of models) {
        if (unavailable.has(String(id))) continue
        const key = String(name || id)
        const prev = byName.get(key)
        if (!prev || String(id).startsWith('traecode/') || String(id).startsWith('traework/')) byName.set(key, [id, name])
      }
      models = [...byName.values()]
      modelSel.innerHTML = ''
      const current = String(values['llm.trae_model'] || 'traecode/DeepSeek-V4-Pro')
      if (!models.some(([id]) => id === current)) models = [[current, current], ...models]
      for (const [id, name] of models) modelSel.append(h('option', { value: id, selected: id === current }, name))
      return models.length
    }
    fill(defaultModels)
    modelSel.addEventListener('change', () => save('llm.trae_model', modelSel.value))
    const detectNote = h('span', { class: 'muted', style: 'font-size:11px' }, '')
    const detect = h('button', { class: 'btn btn-ghost btn-sm' }, '检测 TRAE 智能体')
    detect.addEventListener('click', async () => {
      detect.disabled = true; detectNote.textContent = '检测中…'
      const r = await api('/api/settings/trae/models' + (currentAccount ? '?account_id=' + encodeURIComponent(currentAccount) : ''))
        .catch(e => ({ ok: false, error: e.message }))
      detect.disabled = false
      if (!r.ok) { detectNote.textContent = r.error || '检测失败'; return }
      const models = (r.models || []).map(x => [x.id, x.name || x.id])
      const count = fill(models)
      detectNote.textContent = `已检测到 ${count} 个模型`
    })
    const wrap = h('div', {},
      h('div', { style: 'display:flex;gap:8px;align-items:center;flex-wrap:wrap;margin-bottom:6px' },
        h('span', { style: 'min-width:120px' }, '模型'),
        modelSel, detect, detectNote),
      select('llm.trae_reasoning_effort', '思考强度', [['low', 'Low'], ['high', 'High'], ['max', 'Max']]),
      input('llm.trae_bridge_endpoint', 'TRAE 桥地址', 'http://127.0.0.1:9230/novabot/api/chat'),
      input('llm.trae_bridge_token', 'TRAE 桥令牌', '', true),
      h('div', { class: 'hint' }, '模型列表从 TRAE 桥的 /v1/models 自动读取；选好后下一轮对话生效。'))
    setTimeout(async () => {
      const r = await api('/api/settings/trae/models' + (currentAccount ? '?account_id=' + encodeURIComponent(currentAccount) : ''))
        .catch(() => null)
      if (r?.ok && (r.models || []).length) {
        const count = fill((r.models || []).map(x => [x.id, x.name || x.id]))
        detectNote.textContent = `自动检测到 ${count} 个模型`
      }
    }, 30)
    return wrap
  }
  const body = h('div', {})
  body.append(platform === 'trae' ? traeCard() : (platform === 'antigravity' ? antigravityCard() : dshCard()))
  const enabled = h('input', { type: 'checkbox' }); enabled.checked = values['llm.agent_enabled'] !== false
  enabled.addEventListener('change', () => save('llm.agent_enabled', enabled.checked))
  const test = h('button', { class: 'btn btn-ghost btn-sm' }, '测试模型')
  test.addEventListener('click', async () => {
    test.disabled = true
    const r = await api('/api/system/model/test', { method: 'POST', body: { account_id: currentAccount || '' } })
      .catch(e => ({ ok: false, error: e.message }))
    test.disabled = false
    if (!r.ok) return toast(r.error || '模型测试失败', 'err')
    toast(`模型回复：${r.reply || '空'}（${r.ms || 0}ms）`, 'ok')
  })
  return h('div', { class: 'card', id: 'model-settings-card' },
    h('div', { class: 'card-title' }, '模型',
      h('span', { class: 'tag ' + (platform === 'dsh' ? '' : 'ok') }, platform === 'trae' ? 'TRAE' : (platform === 'antigravity' ? 'Antigravity' : 'DSH'))),
    h('div', { class: 'hint' }, '选择 Agent 平台后，下面就是这个平台自己的模型、思考强度和连接设置。'),
    h('label', { class: 'perm-row' }, h('span', { style: 'min-width:120px' }, 'Agent 平台'), platformSel,
      h('span', { class: 'muted', style: 'margin-left:auto;font-size:11px' }, '切换后会启用并应用对应平台设置')),
    h('label', { class: 'perm-row' }, enabled, h('span', {}, '启用模型')),
    body,
    h('div', { class: 'proactive-actions' }, test,
      h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openGroupSettingsModal(['模型'], '模型高级参数') }, '高级模型参数')))
}

let settingsTopTab = 'system'

async function renderSettings() {
  const mySeq = _navSeq
  if (pendingSubTab && ['system', 'backup', 'expert'].includes(pendingSubTab)) {
    settingsTopTab = pendingSubTab
    pendingSubTab = ''
  }
  const main = $('#main')
  main.innerHTML = ''
  const wrap = h('div', { class: 'main-inner' })
  main.append(wrap)

  wrap.append(pageHead(
    '系统与参数总表',
    '外观主题、全局安全与备份（整机生效），以及全量参数注册表专家视图',
    h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openSetupWizard() }, '重新走首次向导'),
  ))

  wrap.append(segmentedTabs([
    ['system', '① 系统外观与全局安全'],
    ['backup', '② 备份与恢复'],
    ['expert', '③ 全量参数总表（专家视图）'],
  ], settingsTopTab, (next) => {
    settingsTopTab = next
    renderSettings()
  }))

  if (settingsTopTab === 'backup') {
    await renderBackup(wrap)
    return
  }

  const [schema, valuesResp, safety] = await Promise.all([
    api('/api/settings/schema'),
    api('/api/settings/values' + accQuery()),
    api('/api/system/safety').catch(() => ({})),
  ])
  if (mySeq !== _navSeq) return
  const values = valuesResp.values || {}
  settingsCache = { schema, values }

  if (settingsTopTab === 'system') {
    const cur = document.documentElement.dataset.theme || 'light'
    const themeGallery = h('div', { class: 'theme-gallery' },
      ...NOVABOT_THEMES.map(t => h('button', {
        type: 'button',
        class: 'theme-card' + (t.id === cur ? ' on' : ''),
        'data-theme-id': t.id,
        onclick: () => setTheme(t.id),
      },
        h('div', { class: 'theme-preview', style: `background:${t.bg}` },
          h('div', { class: 'theme-preview-side', style: `background:${t.side};border-right:1px solid ${t.border}` },
            h('span', { class: 'theme-preview-dot', style: `background:${t.accent}` }),
            h('span', { class: 'theme-preview-line', style: `background:${t.accent};opacity:.75;width:72%` }),
            h('span', { class: 'theme-preview-line', style: `background:${t.ink};opacity:.22;width:58%` }),
            h('span', { class: 'theme-preview-line', style: `background:${t.ink};opacity:.18;width:64%` }),
          ),
          h('div', { class: 'theme-preview-main' },
            h('div', { class: 'theme-preview-top', style: `border-bottom:1px solid ${t.border}` },
              h('span', { class: 'theme-preview-pill', style: `background:${t.grad}` }),
              h('span', { class: 'theme-preview-line', style: `background:${t.ink};opacity:.18;width:36%` }),
            ),
            h('div', { class: 'theme-preview-cards' },
              h('div', { class: 'theme-preview-card', style: `background:${t.surface};border:1px solid ${t.border}` },
                h('span', { class: 'theme-preview-bar', style: `background:${t.grad}` }),
                h('span', { class: 'theme-preview-line', style: `background:${t.ink};opacity:.32;width:70%` }),
                h('span', { class: 'theme-preview-line', style: `background:${t.ink};opacity:.15;width:48%` }),
              ),
              h('div', { class: 'theme-preview-card', style: `background:${t.surface};border:1px solid ${t.border}` },
                h('span', { class: 'theme-preview-line', style: `background:${t.accent};opacity:.55;width:50%` }),
                h('span', { class: 'theme-preview-line', style: `background:${t.ink};opacity:.22;width:78%` }),
              ),
            ),
          ),
        ),
        h('div', { class: 'theme-card-meta' },
          h('div', { class: 'theme-card-head' },
            h('span', { class: 'theme-card-dot', style: `background:${t.grad}` }),
            h('span', { class: 'theme-card-name' }, t.name),
            h('span', { class: 'theme-card-mode' }, t.mode),
          ),
          h('div', { class: 'theme-card-desc' }, t.desc),
        ),
      )))

    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'card-title' }, '界面外观主题',
        h('span', { class: 's-scope s-scope-global' }, '🌐 本机界面'),
        h('span', { class: 'badge' }, '4 浅色 · 4 深色 · 左下角随时切换')),
      h('div', { class: 'hint', style: 'margin-bottom:12px' }, '每套主题均配备专属氛围光晕、着色侧栏与高对比卡片层次；点击任意预览卡立即生效。'),
      themeGallery))

    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'card-title' }, '全局运行开关与访问安全',
        h('span', { class: 'tag ' + (safety.master_enabled !== false ? 'ok' : 'warn') }, safety.master_enabled !== false ? '总开关开' : '总开关关'),
        safety.dry_run ? h('span', { class: 'tag warn' }, '试运行') : null),
      h('div', { class: 'hint', style: 'margin-bottom:6px' }, '以下全部为进程级全局设置，无论顶栏选中哪个 Bot 均对整个 Novabot 生效；如需修改主人 QQ 请前往「权限与审批」。'),
      settingSwitchRow('runtime.master_enabled', '消息发送总开关', '关闭后所有 Bot 停止向 QQ 发送消息，面板和连接保持可用', { ...values, 'runtime.master_enabled': safety.master_enabled !== false }, { onAfter: () => { checkStatus(); renderSettings() } }),
      settingSwitchRow('runtime.dry_run', '全局试运行模式', '只生成回复写入日志，不真正发到 QQ', { ...values, 'runtime.dry_run': Boolean(safety.dry_run) }, { onAfter: () => { checkStatus(); renderSettings() } }),
      settingSwitchRow('security.panel_remote', '允许远程访问管理面板', '关闭时仅限 127.0.0.1 本机访问', values, { restart: true, onAfter: renderSettings }),
      settingTextRow('security.panel_password', '面板访问密码', '开启远程访问时必填', values, { secret: true, restart: true, onAfter: renderSettings }),
      settingTextRow('platform.token', '外部平台接入令牌', '给 /api/platform/* 用的长期令牌，留空则复用面板密码', values, { secret: true, onAfter: renderSettings }),
      settingNumberRow('security.rate_limit', '远程 API 请求限流', '非本机远端 IP 每分钟上限（0 = 不限）', values, { min: 0, max: 5000, unit: '次/分', def: 120, onAfter: renderSettings })))

    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'card-title' }, '服务监听与日志维护'),
      settingNumberRow('server.port', '面板监听端口', '', values, { min: 1024, max: 65535, def: 19100, restart: true, onAfter: renderSettings }),
      settingTextRow('server.host', '监听地址', '局域网访问请填 0.0.0.0', values, { placeholder: '127.0.0.1', restart: true, onAfter: renderSettings }),
      settingTextRow('server.timezone', '系统时区', '', values, { placeholder: 'Asia/Shanghai', restart: true, onAfter: renderSettings }),
      settingSelectRow('server.log_level', '日志级别', '排查问题可切至 debug', [
        ['debug', 'debug'], ['info', 'info'], ['warning', 'warning'], ['error', 'error'],
      ], values, { def: 'info', onAfter: renderSettings }),
      settingNumberRow('debug.log_retention_days', '历史日志保留天数', '启动时自动清理超过该天数的日志文件', values, { min: 1, max: 365, def: 7, unit: '天', onAfter: renderSettings }),
      settingSwitchRow('debug.token_log', '记录 Token 用量日志', '', values, { def: true, onAfter: renderSettings }),
      settingSwitchRow('debug.decision_log', '记录回复决策日志', '', values, { def: false, onAfter: renderSettings }),
      settingSwitchRow('debug.memory_log', '记录记忆检索日志', '', values, { def: false, onAfter: renderSettings })))
    return
  }

  /* --- Tab 3: 全量参数总表（专家视图：全部 21+ 分组完整呈现，不阉割隐藏） --- */
  let scopeFilter = 'all' // all | override | diff | global
  const search = h('input', {
    type: 'search',
    id: 'expert-search-input',
    placeholder: '搜索全部 200+ 参数（名称 / 说明 / key，如 collab / dsh / split）',
    autocomplete: 'off',
  })

  const clearBotBtn = currentAccount ? h('button', {
    class: 'btn btn-ghost btn-sm',
    title: '清除当前 Bot 所有非身份参数的独立覆盖，全部恢复跟随全局默认',
    onclick: async () => {
      if (!confirm(`确定清除「${accountLabel()}」的全部独立参数覆盖（保留 QQ、端口、凭据和人格卡绑定），统一恢复跟随全局默认吗？`)) return
      await api('/api/settings/reset?account_id=' + encodeURIComponent(currentAccount), { method: 'POST' })
      toast('已清除当前 Bot 的独立覆盖，全部恢复继承全局', 'ok')
      await refreshOverridesSummary(currentAccount)
      renderSettings()
    },
  }, `清除本号全部独立覆盖 (${overridesSummaryCache.account_custom.size})`) : null

  const filterBtns = {}
  const filterSpecs = [
    ['all', '全部参数'],
    ['override', currentAccount ? `📌 本号覆盖 (${overridesSummaryCache.account_custom.size})` : '📌 已自定义全局'],
    ['diff', `⚠️ 多 Bot 差异 (${Object.keys(overridesSummaryCache.by_key || {}).length})`],
    ['global', '🌐 仅系统全局'],
  ]
  const filterBar = h('div', { style: 'display:flex;gap:6px;flex-wrap:wrap;align-items:center' },
    ...filterSpecs.map(([id, label]) => {
      const b = h('button', {
        type: 'button',
        class: 'btn btn-sm ' + (scopeFilter === id ? 'btn-primary' : 'btn-ghost'),
        onclick: () => {
          scopeFilter = id
          for (const [k, el] of Object.entries(filterBtns)) el.className = 'btn btn-sm ' + (k === id ? 'btn-primary' : 'btn-ghost')
          applyExpertFilter()
        },
      }, label)
      filterBtns[id] = b
      return b
    }),
    clearBotBtn)

  wrap.append(h('div', { class: 'card' },
    h('div', { class: 'expert-toolbar' }, search),
    filterBar))

  const visibleGroups = schema.groups || []
  const tabs = h('div', { class: 'settings-tabs' })
  let selected = ''
  try { selected = localStorage.getItem('novabot-settings-group') || '' } catch {}
  if (!visibleGroups.some(g => g.name === selected)) selected = visibleGroups[0]?.name || ''

  const listWrap = h('div', {})

  const applyExpertFilter = () => {
    const q = search.value.trim().toLowerCase()
    const filteringAll = Boolean(q || scopeFilter !== 'all')
    for (const card of listWrap.querySelectorAll('.settings-group')) {
      const groupHit = (card.dataset.group || '').toLowerCase().includes(q)
      const isSelected = card.dataset.group === selected
      let visible = 0
      for (const f of card.querySelectorAll('.field')) {
        const key = f.dataset.key || ''
        let scopeOk = true
        if (scopeFilter === 'override') {
          scopeOk = currentAccount ? overridesSummaryCache.account_custom.has(key) : overridesSummaryCache.global_custom.has(key)
        } else if (scopeFilter === 'diff') {
          scopeOk = Boolean((overridesSummaryCache.by_key[key] || []).length)
        } else if (scopeFilter === 'global') {
          scopeOk = isGlobalSettingKey(key)
        }
        const textOk = !q || groupHit || (f.dataset.search || '').includes(q)
        const hit = scopeOk && textOk
        f.style.display = hit ? '' : 'none'
        if (hit) visible += 1
      }
      card.style.display = (!filteringAll && !isSelected) ? 'none' : (visible > 0 ? '' : 'none')
      if (filteringAll && visible > 0) {
        for (const head of card.querySelectorAll('.collapse-head')) {
          head.classList.add('open')
          const body = head.nextElementSibling
          if (body && body.classList.contains('collapse-body')) body.classList.add('open')
        }
      }
    }
  }

  const showGroup = (name) => {
    selected = name
    try { localStorage.setItem('novabot-settings-group', name) } catch {}
    for (const chip of tabs.querySelectorAll('.settings-tab')) chip.classList.toggle('on', chip.dataset.group === name)
    applyExpertFilter()
  }

  for (const g of visibleGroups) {
    tabs.append(h('button', {
      class: 'settings-tab' + (g.name === selected ? ' on' : ''),
      'data-group': g.name,
      onclick: () => { search.value = ''; scopeFilter = 'all'; showGroup(g.name) },
    }, g.name, h('span', { class: 'muted', style: 'font-size:10px;margin-left:4px' }, String(g.params.length))))
    const card = h('div', { class: 'card settings-group' },
      h('div', { class: 'card-title' }, g.name,
        h('span', { class: 'badge' }, `${g.basic_count} 基础 · ${g.advanced_count} 高级`)),
      ...renderGroupBody(g, values))
    card.dataset.group = g.name
    listWrap.append(card)
  }

  search.addEventListener('input', applyExpertFilter)
  wrap.append(tabs, listWrap)
  showGroup(selected)
}

function renderGroupBody(g, values) {
  const basic = g.params.filter(p => p.level === 'basic')
  const adv = g.params.filter(p => p.level === 'advanced')
  const out = []

  for (const p of basic) out.push(renderField(p, values))

  if (adv.length) {
    const head = h('div', { class: 'collapse-head' },
      icon('chevron'),
      h('span', {}, `高级选项（${adv.length} 项）`))
    const body = h('div', { class: 'collapse-body' },
      ...adv.map(p => renderField(p, values)))
    head.addEventListener('click', () => {
      head.classList.toggle('open')
      body.classList.toggle('open')
    })
    out.push(head, body)
  }
  return out
}

function renderField(p, values) {
  const val = values[p.key]
  let ctl

  if (p.kind === 'bool') {
    const sw = h('div', { class: 'switch' + (val ? ' on' : '') })
    sw.addEventListener('click', () => {
      const nv = !sw.classList.contains('on')
      sw.classList.toggle('on', nv)
      save(p.key, nv)
    })
    ctl = sw
  } else if (p.kind === 'enum' || (p.kind === 'str' && Array.isArray(p.options) && p.options.length)) {
    const sel = h('select', {})
    const opts = [...(p.options || [])]
    if (val && !opts.some(([v]) => v === val)) opts.push([val, String(val)])
    for (const [v, label] of opts) {
      sel.append(h('option', { value: v, selected: v === val || null }, label))
    }
    sel.addEventListener('change', () => save(p.key, sel.value))
    ctl = sel
  } else if (p.kind === 'int' || p.kind === 'float') {
    const inp = h('input', {
      type: 'number',
      value: val ?? p.default,
      min: p.min ?? null,
      max: p.max ?? null,
      step: p.step ?? (p.kind === 'int' ? 1 : 0.01),
    })
    inp.addEventListener('change', () => save(p.key, Number(inp.value)))
    ctl = inp
  } else if (p.kind === 'multiselect') {
    const curSet = new Set(Array.isArray(val) ? val : [])
    const wrapChecks = h('div', { class: 'approval-scopes-row' })
    for (const [v, label] of (p.options || [])) {
      const cb = h('input', { type: 'checkbox' })
      cb.checked = curSet.has(v)
      cb.addEventListener('change', () => {
        if (cb.checked) curSet.add(v); else curSet.delete(v)
        save(p.key, [...curSet])
      })
      wrapChecks.append(h('label', { class: 'approval-scope-chip' }, cb, h('span', {}, label)))
    }
    ctl = wrapChecks
  } else if (p.kind === 'list') {
    const tags = (Array.isArray(val) ? val : String(val || '').split(/[,，;；\s]+/))
      .map(x => String(x).trim()).filter(Boolean)
    const summary = h('div', { class: 'list-editor-summary' })
    const scroll = h('div', { class: 'list-editor-scroll' })
    const count = h('span', { class: 'list-editor-count' }, '')
    const toggle = h('button', { type: 'button', class: 'btn btn-ghost btn-sm list-editor-toggle' }, '展开')
    const body = h('div', { class: 'list-editor-body' })
    const inp = h('input', {
      type: 'text',
      placeholder: p.key.includes('whitelist') ? '输入 QQ / 群号，回车添加' : (p.key.includes('aliases') ? '输入别名，回车添加' : '输入后回车添加'),
      autocomplete: 'off',
    })
    const addBtn = h('button', { type: 'button', class: 'btn btn-ghost btn-sm' }, '添加')
    let expanded = false

    const sync = () => save(p.key, [...tags])
    const draw = () => {
      count.textContent = `${tags.length} 项`
      toggle.textContent = expanded ? '收起' : (tags.length ? '展开' : '添加')
      body.hidden = !expanded
      summary.hidden = expanded
      summary.innerHTML = ''
      if (!tags.length) {
        summary.append(h('span', { class: 'list-editor-empty' }, '还没有配置'))
      } else {
        for (const x of tags.slice(0, 4)) summary.append(h('span', { class: 'tag' }, x))
        if (tags.length > 4) summary.append(h('span', { class: 'tag' }, `+${tags.length - 4}`))
      }
      scroll.innerHTML = ''
      for (let i = 0; i < tags.length; i += 1) {
        scroll.append(h('div', { class: 'list-editor-row' },
          h('span', { class: 'list-editor-value', title: tags[i] }, tags[i]),
          h('button', {
            type: 'button', class: 'tag-chip-x', title: '移除',
            onclick: () => { tags.splice(i, 1); draw(); sync() },
          }, '×')))
      }
      if (!tags.length) scroll.append(h('div', { class: 'list-editor-empty' }, '列表为空'))
    }
    const add = () => {
      const raw = inp.value.trim()
      if (!raw) return
      for (const x of raw.split(/[,，;；\s]+/)) {
        const v = x.trim()
        if (v && !tags.includes(v)) tags.push(v)
      }
      inp.value = ''
      draw(); sync()
      if (!expanded) { expanded = true; draw() }
      inp.focus()
    }
    const setExpanded = (next) => {
      expanded = next
      draw()
      if (expanded) inp.focus()
    }
    toggle.addEventListener('click', () => setExpanded(!expanded))
    addBtn.addEventListener('click', add)
    inp.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ',' || e.key === '，') { e.preventDefault(); add() }
      else if (e.key === 'Backspace' && !inp.value && tags.length) { tags.pop(); draw(); sync() }
    })
    body.append(scroll, h('div', { class: 'list-editor-add' }, inp, addBtn))
    draw()
    ctl = h('div', { class: 'list-editor' },
      h('div', { class: 'list-editor-head' }, count, toggle),
      summary, body)
  } else {
    const inp = h('input', {
      type: p.secret ? 'password' : 'text',
      class: 'wide',
      value: p.secret ? '' : (val ?? ''),
      placeholder: p.secret ? (val ? '已设置（留空保持不变）' : '未设置') : (p.default != null ? String(p.default) : ''),
    })
    inp.addEventListener('change', () => {
      if (p.secret && !inp.value) return
      save(p.key, inp.value)
    })
    ctl = inp
  }

  const field = h('div', { class: 'field' },
    h('div', { class: 'field-info' },
      h('div', { class: 'field-name' },
        p.label,
        p.restart ? h('span', { class: 'tag warn' }, '⚠ 重启生效') : null,
        renderScopeBadgeForKey(p.key, p.label, () => go(current))),
      p.desc ? h('div', { class: 'field-desc' }, p.desc) : null),
    h('div', { class: 'field-control' },
      ctl,
      p.unit ? h('span', { class: 'muted', style: 'font-size:11.5px;color:var(--text-tertiary)' }, p.unit) : null))
  if (p.kind === 'list' || p.kind === 'multiselect') field.classList.add('field-list')
  field.dataset.key = p.key
  field.dataset.search = `${p.key} ${p.label} ${p.desc || ''}`.toLowerCase()
  return field
}

function filterSettings(q) {
  q = (q || '').trim().toLowerCase()
  const selected = window.__settingsSelected ? window.__settingsSelected() : ''
  for (const card of $$('.settings-group')) {
    const groupHit = (card.dataset.group || '').toLowerCase().includes(q)
    const selectedCard = card.dataset.group === selected
    let visible = 0
    for (const f of card.querySelectorAll('.field')) {
      const hit = !q || groupHit || (f.dataset.search || '').includes(q)
      f.style.display = hit ? '' : 'none'
      if (hit) visible += 1
    }
    card.style.display = (!q && !selectedCard) ? 'none' : ((!q || visible) ? '' : 'none')
    if (q) {
      for (const head of card.querySelectorAll('.collapse-head')) {
        head.classList.add('open')
        const body = head.nextElementSibling
        if (body && body.classList.contains('collapse-body')) body.classList.add('open')
      }
    }
  }
}

const NOVABOT_THEMES = [
  { id: 'light',    name: '晴空靛蓝', mode: '浅色', desc: '深海岩蓝侧栏 · 亮白锐利工作台', bg: '#ecf1f8', side: '#162036', surface: '#ffffff', border: '#c4d0e2', ink: '#0f172a', accent: '#2563eb', grad: 'linear-gradient(135deg,#2563eb,#4f46e5)' },
  { id: 'mist',     name: '青瓷薄荷', mode: '浅色', desc: '深松青黛侧栏 · 清爽瓷白画布',   bg: '#ebf3f2', side: '#112f30', surface: '#ffffff', border: '#bad2ce', ink: '#0f172a', accent: '#0d9488', grad: 'linear-gradient(135deg,#0d9488,#0284c7)' },
  { id: 'rose',     name: '绯樱霞光', mode: '浅色', desc: '莓果梅红侧栏 · 净白柔樱卡片',   bg: '#f6eff2', side: '#381629', surface: '#ffffff', border: '#dec3cf', ink: '#18181b', accent: '#e11d48', grad: 'linear-gradient(135deg,#e11d48,#db2777)' },
  { id: 'amber',    name: '琥珀暖阳', mode: '浅色', desc: '深胡桃木侧栏 · 暖石精装白卡',   bg: '#f4efe7', side: '#2b1d12', surface: '#ffffff', border: '#d9cbb8', ink: '#1c1917', accent: '#d97706', grad: 'linear-gradient(135deg,#d97706,#ea580c)' },
  { id: 'dark',     name: '星曜紫夜', mode: '深色', desc: '深炭石板分层 · 亮白高对比电紫', bg: '#10141f', side: '#090c14', surface: '#1b2234', border: '#33415c', ink: '#f8fafc', accent: '#6366f1', grad: 'linear-gradient(135deg,#6366f1,#8b5cf6)' },
  { id: 'midnight', name: '深海极光', mode: '深色', desc: '深渊海蓝分层 · 冰青极光高亮',   bg: '#0c1424', side: '#060c18', surface: '#16233b', border: '#2d456b', ink: '#f8fafc', accent: '#0ea5e9', grad: 'linear-gradient(135deg,#0284c7,#38bdf8)' },
  { id: 'forest',   name: '森屿翡翠', mode: '深色', desc: '中性墨石分层 · 翡翠高亮双色',   bg: '#111716', side: '#080e0c', surface: '#1c2623', border: '#314741', ink: '#f8fafc', accent: '#10b981', grad: 'linear-gradient(135deg,#059669,#14b8a6)' },
  { id: 'crimson',  name: '绯夜霓虹', mode: '深色', desc: '中性暗炭分层 · 烈焰绯红点缀',   bg: '#151216', side: '#0c090d', surface: '#231d24', border: '#463847', ink: '#ffffff', accent: '#f43f5e', grad: 'linear-gradient(135deg,#e11d48,#fb7185)' },
]

function setTheme(id) {
  document.documentElement.dataset.theme = id
  try { localStorage.setItem('novabot-theme', id) } catch {}
  $$('.theme-chip, .theme-card, .theme-pop-item').forEach(c => c.classList.toggle('on', c.dataset.themeId === id))
  const found = NOVABOT_THEMES.find(t => t.id === id)
  toast(`主题已切换：${found ? found.name : id}`, 'ok')
}

function openThemePopover(anchor) {
  const existing = $('#theme-popover')
  if (existing) { existing.remove(); return }
  const cur = document.documentElement.dataset.theme || 'light'
  const pop = h('div', { class: 'theme-popover', id: 'theme-popover' },
    h('div', { class: 'theme-pop-head' },
      h('span', {}, '快速切换主题'),
      h('span', { class: 'muted', style: 'font-size:11px' }, '8 套配色')),
    h('div', { class: 'theme-pop-grid' },
      ...NOVABOT_THEMES.map(t => h('button', {
        type: 'button',
        class: 'theme-pop-item' + (t.id === cur ? ' on' : ''),
        'data-theme-id': t.id,
        onclick: () => { setTheme(t.id) },
      },
        h('span', { class: 'theme-pop-swatch', style: `background:linear-gradient(135deg,${t.side} 0 44%,${t.accent} 48% 100%)` }),
        h('span', { class: 'theme-pop-meta' },
          h('span', { class: 'theme-pop-name' }, t.name),
          h('span', { class: 'theme-pop-mode' }, t.mode))))))
  document.body.append(pop)
  const onOut = (e) => {
    if (!pop.contains(e.target) && (!anchor || !anchor.contains(e.target))) {
      pop.remove()
      document.removeEventListener('mousedown', onOut)
    }
  }
  setTimeout(() => document.addEventListener('mousedown', onOut), 0)
}

async function save(key, value) {
  return saveSettingUnified(key, value)
}

/* ============================================================
   语音
   ============================================================ */

let voiceAudio = null
function ensureVoiceAudio() {
  if (!voiceAudio) voiceAudio = h('audio', { controls: true, style: 'width:100%;margin-top:10px' })
  return voiceAudio
}

async function voicePlayPreview(payload, label, metaBox) {
  const headers = { 'Content-Type': 'application/json' }
  if (panelToken) headers['X-Panel-Token'] = panelToken
  const r = await fetch('/api/voice/preview', {
    method: 'POST', headers, body: JSON.stringify(payload),
  })
  if (r.status === 401) { showLogin(); return }
  if (!r.ok) {
    let msg = `HTTP ${r.status}`
    try { msg = (await r.json()).error || msg } catch {}
    toast(msg, 'err')
    return
  }
  const decoded = (name) => {
    const v = r.headers.get(name) || ''
    try { return decodeURIComponent(v) } catch { return v }
  }
  const blob = await r.blob()
  const audio = ensureVoiceAudio()
  if (audio.dataset.url) URL.revokeObjectURL(audio.dataset.url)
  const url = URL.createObjectURL(blob)
  audio.dataset.url = url
  audio.src = url
  await audio.play().catch(() => {})
  if (metaBox) {
    metaBox.textContent = `${label || '试听'} · 参考音 ${decoded('X-Voice-Ref') || '—'} · 引擎 ${decoded('X-Voice-Engine') || '—'} · ${decoded('X-Voice-Duration') || '?'}s · ${decoded('X-Voice-Reason') || ''}`
  }
}

function openEngineModal(engine, types) {
  const isNew = !engine
  const e = engine || {}
  const mask = h('div', { class: 'modal-mask' })
  const id = h('input', { type: 'text', class: 'wide', value: e.id || '', placeholder: '小写 id，如 fish' })
  const name = h('input', { type: 'text', class: 'wide', value: e.name || '', placeholder: '显示名' })
  const type = h('select', {})
  for (const t of types) type.append(h('option', { value: t.id, selected: (e.type || 'gptsovits') === t.id || null }, t.name))
  const url = h('input', { type: 'text', class: 'wide', value: e.url || '', placeholder: 'http://127.0.0.1:8000' })
  const key = h('input', { type: 'password', class: 'wide', value: '', placeholder: e.api_key_set ? '已设置，留空不改' : '没有就留空' })
  const model = h('input', { type: 'text', class: 'wide', value: e.model || '', placeholder: '模型名（OpenAI 兼容用）' })
  const voice = h('input', { type: 'text', class: 'wide', value: e.voice || '', placeholder: '音色/voice（OpenAI 兼容用）' })
  const timeout = h('input', { type: 'number', class: 'wide', value: e.timeout || 120, min: 5, max: 600 })
  const defaults = h('textarea', { style: 'min-height:64px', placeholder: 'JSON，如 {"top_k":5,"seed":-1}' })
  defaults.value = JSON.stringify(e.defaults || {}, null, 2)
  const enabled = h('div', { class: 'switch' + (e.enabled !== false ? ' on' : '') })
  enabled.addEventListener('click', () => enabled.classList.toggle('on'))

  const body = h('div', { class: 'modal-body' },
    h('div', { class: 'form-grid' },
      h('div', { class: 'form-row' }, h('label', {}, 'id'), id),
      h('div', { class: 'form-row' }, h('label', {}, '显示名'), name)),
    h('div', { class: 'form-row' }, h('label', {}, '类型'), type),
    h('div', { class: 'form-row' }, h('label', {}, '服务地址'), url),
    h('div', { class: 'form-grid' },
      h('div', { class: 'form-row' }, h('label', {}, 'API Key'), key),
      h('div', { class: 'form-row' }, h('label', {}, '超时（秒）'), timeout)),
    h('div', { class: 'form-grid' },
      h('div', { class: 'form-row' }, h('label', {}, '模型'), model),
      h('div', { class: 'form-row' }, h('label', {}, '音色'), voice)),
    h('div', { class: 'form-row' }, h('label', {}, '默认参数 JSON'), defaults),
    h('div', { class: 'hint' },
      '自定义 HTTP：defaults 里写 {"method":"POST","body":"{\\"text\\":\\"{text}\\"}"}；OpenAI 兼容填模型/音色。'),
    h('div', { class: 'form-row' }, h('label', { style: 'display:flex;align-items:center;gap:8px' }, enabled, '启用')),
  )
  const modal = h('div', { class: 'modal' },
    h('div', { class: 'modal-head' }, h('div', { class: 'modal-title' }, isNew ? '新增语音引擎' : '编辑语音引擎')),
    body,
    h('div', { class: 'modal-foot' },
      h('button', { class: 'btn btn-ghost', onclick: () => close() }, '取消'),
      h('button', {
        class: 'btn btn-primary',
        onclick: async () => {
          let parsed = {}
          try { parsed = JSON.parse(defaults.value || '{}') } catch { return toast('默认参数不是合法 JSON', 'err') }
          const payload = {
            id: id.value.trim() || ('eng-' + Date.now().toString(36)),
            name: name.value.trim(), type: type.value, url: url.value.trim(),
            api_key: key.value, model: model.value.trim(), voice: voice.value.trim(),
            timeout: Number(timeout.value) || 120, defaults: parsed,
            enabled: enabled.classList.contains('on'),
          }
          try {
            const r = await api('/api/voice/engines', { method: 'POST', body: payload })
            if (!r.ok) return toast(r.error || '保存失败', 'err')
            close(); toast('已保存', 'ok'); go('voice')
          } catch (err) { toast('保存失败：' + err.message, 'err') }
        },
      }, '保存')),
  )
  mask.append(modal)
  document.body.append(mask)
  requestAnimationFrame(() => mask.classList.add('show'))
  function close() {
    mask.classList.remove('show')
    setTimeout(() => mask.remove(), 180)
  }
  mask.addEventListener('click', ev => { if (ev.target === mask) close() })
}

function openRefModal(ref, engines) {
  const isNew = !ref
  const r0 = ref || {}
  const mask = h('div', { class: 'modal-mask' })
  const id = h('input', { type: 'text', class: 'wide', value: r0.id || '', placeholder: 'ref 唯一 id' })
  const name = h('input', { type: 'text', class: 'wide', value: r0.name || '', placeholder: '平静陈述 / 短促 / 冷淡' })
  const engine = h('select', {})
  for (const e of engines) {
    const label = (e.name && e.name !== e.id) ? e.name : ((engines.find(x => x.id === e.type) || {}).name || e.type || e.id)
    engine.append(h('option', { value: e.id, selected: (r0.engine || '') === e.id || null }, label))
  }
  if (!engines.length) engine.append(h('option', { value: '' }, '先加一个引擎'))
  const audio = h('input', { type: 'text', class: 'wide', value: r0.audio_path || '', placeholder: 'C:\\path\\to\\ref.wav' })
  const prompt = h('input', { type: 'text', class: 'wide', value: r0.prompt_text || '', placeholder: '参考音频里说的那句话' })
  const minChars = h('input', { type: 'number', value: r0.min_chars ?? 0, min: 0, max: 9999 })
  const maxChars = h('input', { type: 'number', value: r0.max_chars ?? 9999, min: 0, max: 9999 })
  const weight = h('input', { type: 'number', value: r0.weight ?? 1, min: 0, max: 10, step: 0.1 })
  const emotions = h('input', { type: 'text', class: 'wide', value: (r0.emotions || []).join(', '), placeholder: 'joy, anger, sadness（可空）' })
  const params = h('textarea', { style: 'min-height:56px', placeholder: 'JSON，如 {"seed":-1,"top_k":5,"speed":1.05}' })
  params.value = JSON.stringify(r0.params || {}, null, 2)
  const condition = h('textarea', { style: 'min-height:56px', placeholder: 'JSON 条件，如 {"state.mood":"<-0.3"}；可空' })
  condition.value = r0.condition ? JSON.stringify(r0.condition, null, 2) : ''
  const enabled = h('div', { class: 'switch' + (r0.enabled !== false ? ' on' : '') })
  enabled.addEventListener('click', () => enabled.classList.toggle('on'))

  const body = h('div', { class: 'modal-body' },
    h('div', { class: 'form-grid' },
      h('div', { class: 'form-row' }, h('label', {}, 'id'), id),
      h('div', { class: 'form-row' }, h('label', {}, '显示名'), name)),
    h('div', { class: 'form-row' }, h('label', {}, '引擎'), engine),
    h('div', { class: 'form-row' }, h('label', {}, '参考音频路径'), audio),
    h('div', { class: 'form-row' }, h('label', {}, '参考文本'), prompt),
    h('div', { class: 'form-grid form-grid-3' },
      h('div', { class: 'form-row' }, h('label', {}, '最短字数'), minChars),
      h('div', { class: 'form-row' }, h('label', {}, '最长字数'), maxChars),
      h('div', { class: 'form-row' }, h('label', {}, '权重'), weight)),
    h('div', { class: 'form-row' }, h('label', {}, '情绪标签'), emotions),
    h('div', { class: 'form-row' }, h('label', {}, '合成参数 JSON'), params),
    h('div', { class: 'hint' }, '参数按引擎能力自动过滤；不同引擎不支持的字段会被丢掉，不会报错。'),
    h('div', { class: 'form-row' }, h('label', {}, '选择条件 JSON'), condition),
    h('div', { class: 'form-row' }, h('label', { style: 'display:flex;align-items:center;gap:8px' }, enabled, '启用')),
  )
  const modal = h('div', { class: 'modal' },
    h('div', { class: 'modal-head' }, h('div', { class: 'modal-title' }, isNew ? '新增参考音' : '编辑参考音')),
    body,
    h('div', { class: 'modal-foot' },
      h('button', { class: 'btn btn-ghost', onclick: () => close() }, '取消'),
      h('button', {
        class: 'btn btn-primary',
        onclick: async () => {
          let p = {}, c = null
          try { p = JSON.parse(params.value || '{}') } catch { return toast('合成参数不是合法 JSON', 'err') }
          if (condition.value.trim()) {
            try { c = JSON.parse(condition.value) } catch { return toast('选择条件不是合法 JSON', 'err') }
          }
          if (!audio.value.trim()) return toast('参考音频路径不能为空', 'err')
          const payload = {
            id: id.value.trim() || ('ref-' + Date.now().toString(36)), account_id: currentAccount,
            name: name.value.trim() || id.value.trim(),
            engine: engine.value, audio_path: audio.value.trim(),
            prompt_text: prompt.value.trim(),
            min_chars: Number(minChars.value) || 0,
            max_chars: Number(maxChars.value) || 9999,
            weight: Number(weight.value) || 1,
            emotions: emotions.value.split(',').map(x => x.trim()).filter(Boolean),
            params: p, condition: c,
            enabled: enabled.classList.contains('on'),
          }
          try {
            const r = await api('/api/voice/refs', { method: 'POST', body: payload })
            if (!r.ok) return toast(r.error || '保存失败', 'err')
            close(); toast('已保存', 'ok'); go('voice')
          } catch (err) { toast('保存失败：' + err.message, 'err') }
        },
      }, '保存')),
  )
  mask.append(modal)
  document.body.append(mask)
  requestAnimationFrame(() => mask.classList.add('show'))
  function close() {
    mask.classList.remove('show')
    setTimeout(() => mask.remove(), 180)
  }
  mask.addEventListener('click', ev => { if (ev.target === mask) close() })
}

let voiceTopTab = 'tts'

async function renderVoice() {
  const mySeq = _navSeq
  if (pendingSubTab && ['tts', 'media'].includes(pendingSubTab)) {
    voiceTopTab = pendingSubTab
    pendingSubTab = ''
  }
  const main = $('#main')
  main.innerHTML = ''
  const wrap = h('div', { class: 'main-inner' })
  main.append(wrap)
  wrap.append(pageHead(
    '语音与媒体',
    `TTS 语音合成引擎与参考音库 · 图片/视频视觉看图与 Whisper 语音转写 · ${accountLabel()}`,
    sectionSyncButton(voiceTopTab === 'tts' ? ['语音'] : ['媒体'], voiceTopTab === 'tts' ? '语音策略' : '媒体理解'),
  ))

  wrap.append(segmentedTabs([
    ['tts', '① 语音合成 (TTS 引擎与参考音)'],
    ['media', '② 视觉与听觉理解 (看图 / 视频 / Whisper)'],
  ], voiceTopTab, (next) => {
    voiceTopTab = next
    renderVoice()
  }))

  const vq = currentAccount ? ('?account_id=' + encodeURIComponent(currentAccount)) : ''
  const [status, eng, refs, valsResp] = await Promise.all([
    api('/api/voice/status' + vq).catch(() => ({})),
    api('/api/voice/engines' + vq).catch(() => ({ engines: [], types: [] })),
    api('/api/voice/refs' + vq).catch(() => ({ refs: [] })),
    api('/api/settings/values' + vq).catch(() => ({ values: {} })),
  ])
  if (mySeq !== _navSeq) return
  const v = valsResp.values || {}

  if (voiceTopTab === 'media') {
    if (typeof buildMediaSettingsView === 'function') {
      wrap.append(await buildMediaSettingsView(v, renderVoice))
    }
    return
  }

  const engines = eng.engines || []
  const types = eng.types || []
  const refList = refs.refs || []
  const audio = ensureVoiceAudio()
  const meta = h('div', { class: 'muted', style: 'font-size:12px;margin-top:6px' }, '')

  wrap.append(h('div', { class: 'stat-grid' },
    stat('语音', status.enabled ? '开' : '关'),
    stat('引擎', engines.length),
    stat('参考音', refList.length),
    stat('最近合成', (status.logs || []).length),
  ))

  wrap.append(h('div', { class: 'card' },
    h('div', { class: 'card-title' }, '语音发送策略'),
    settingSwitchRow('voice.enabled', '启用语音回复', '关闭后不触发 TTS 语音合成', v, { def: false, onAfter: renderVoice }),
    settingSelectRow('voice.trigger_mode', '触发条件', '默认从不，按需开启', [
      ['never', '从不'], ['asked', '对方明确要求时'], ['boss_only', '只对主人'], ['always', '每条都发'],
    ], v, { def: 'never', onAfter: renderVoice }),
    settingSwitchRow('voice.with_text', '文字和语音一起发', '关闭则只发语音；开启则附带原文字', v, { def: true, onAfter: renderVoice }),
    settingNumberRow('voice.convert_rate', '发语音概率', '满足触发条件后按概率决定是否附带语音', v, { min: 0, max: 100, def: 100, unit: '%', onAfter: renderVoice }),
    settingNumberRow('voice.reply_budget_sec', '单次合成超时预算', '超时自动回退纯文字，不卡住对话', v, { min: 0, max: 120, step: 0.5, def: 10, unit: '秒', onAfter: renderVoice })))


  const engBody = h('div', { class: 'wb-list' })
  const addEng = h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openEngineModal(null, types) }, '加引擎')
  for (const e of engines) {
    const typeName = (types.find(t => t.id === e.type) || {}).name || e.type
    const displayName = (e.name && e.name !== e.id) ? e.name : typeName
    engBody.append(h('div', { class: 'wb-row voice-row' },
      h('div', { class: 'wb-row-main' },
        h('div', { class: 'wb-row-title' }, displayName,
          h('span', { class: 'tag ' + (e.enabled ? 'ok' : '') }, e.enabled ? '启用' : '停用')),
        h('div', { class: 'wb-row-sub' }, `${typeName} · ${e.url || '未填地址'}`)),
      h('div', { class: 'wb-row-side' },
        h('button', {
          class: 'btn btn-ghost btn-sm',
          onclick: async () => {
            const r = await api(`/api/voice/engines/${e.id}/health${vq}`, { method: 'POST', body: {} })
            toast(r.ok ? (r.healthy ? '连接正常' : '连不上') : (r.error || '测试失败'), r.healthy ? 'ok' : 'err')
          },
        }, '测试'),
        h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openEngineModal(e, types) }, '编辑'),
        h('button', {
          class: 'btn btn-ghost btn-sm',
          onclick: async () => {
            if (!confirm(`删除引擎「${e.name || e.id}」？`)) return
            const r = await api(`/api/voice/engines/${e.id}${vq}`, { method: 'DELETE' })
            if (!r.ok) return toast(r.error || '删除失败', 'err')
            toast('已删除', 'ok'); go('voice')
          },
        }, '删除'),
      )))
  }
  if (!engines.length) engBody.append(h('div', { class: 'wb-empty' }, '还没有引擎。加一个 GPT-SoVITS / CosyVoice / OpenAI 兼容 / 自定义 HTTP。'))
  wrap.append(h('div', { class: 'card' },
    h('div', { class: 'wb-card-head' }, h('div', { class: 'card-title' }, '引擎'), addEng),
    engBody))

  const refBody = h('div', { class: 'wb-list' })
  const addRef = h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openRefModal(null, engines) }, '加参考音')
  for (const r of refList) {
    refBody.append(h('div', { class: 'wb-row voice-row' },
      h('div', { class: 'wb-row-main' },
        h('div', { class: 'wb-row-title' }, r.name || r.id,
          r.enabled ? h('span', { class: 'tag ok' }, '启用') : h('span', { class: 'tag' }, '停用')),
        h('div', { class: 'wb-row-sub' },
          `${(engines.find(x => x.id === r.engine) || {}).name || r.engine || '默认'} · ${r.min_chars}-${r.max_chars} 字 · 权重 ${r.weight}` +
          ((r.emotions || []).length ? ` · ${r.emotions.join('/')}` : '')),
        h('div', { class: 'wb-row-sub voice-path' }, r.audio_path || '')),
      h('div', { class: 'wb-row-side' },
        h('button', {
          class: 'btn btn-ghost btn-sm',
          onclick: () => voicePlayPreview({ text: '你好，这是一段语音试听。', ref_id: r.id, chat_id: 'preview', account_id: currentAccount },
            r.name || r.id, meta),
        }, '试听'),
        h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openRefModal(r, engines) }, '编辑'),
        h('button', {
          class: 'btn btn-ghost btn-sm',
          onclick: async () => {
            if (!confirm(`删除参考音「${r.name || r.id}」？`)) return
            const res = await api(`/api/voice/refs/${r.id}${vq}`, { method: 'DELETE' })
            if (!res.ok) return toast(res.error || '删除失败', 'err')
            toast('已删除', 'ok'); go('voice')
          },
        }, '删除'),
      )))
  }
  if (!refList.length) refBody.append(h('div', { class: 'wb-empty' }, '还没有参考音。每条参考音可以绑不同引擎和参数。'))
  wrap.append(h('div', { class: 'card' },
    h('div', { class: 'wb-card-head' }, h('div', { class: 'card-title' }, '参考音'), addRef),
    refBody))

  const text = h('input', { type: 'text', class: 'wide', value: '你好，我是 Novabot。' })
  const emotion = h('input', { type: 'text', class: 'wide', placeholder: '留空自动；可填 joy / anger / sadness / neutral' })
  const refSel = h('select', {})
  refSel.append(h('option', { value: '' }, '自动（按情绪/长度/人格）'))
  for (const r of refList) refSel.append(h('option', { value: r.id }, r.name || r.id))
  const play = h('button', {
    class: 'btn btn-primary',
    onclick: () => voicePlayPreview({
      text: text.value.trim(), chat_id: 'debug', ref_id: refSel.value, account_id: currentAccount,
      emotion: emotion.value.trim() || null,
    }, '调试试听', meta),
  }, '试听')
  wrap.append(h('div', { class: 'card' },
    h('div', { class: 'card-title' }, '调试台'),
    h('div', { class: 'wb-editor voice-debug' },
      text,
      h('div', { class: 'form-grid' }, emotion, refSel),
      play),
    audio, meta))

  if ((status.logs || []).length) {
    const logs = h('div', { class: 'wb-list' })
    for (const l of status.logs.slice(0, 6)) {
      logs.append(h('div', { class: 'wb-row voice-row' },
        h('div', { class: 'wb-row-main' },
          h('div', { class: 'wb-row-title' }, `${l.ok ? '✓' : '✗'} ${l.engine || '—'} · ${l.ref_id || '—'}`),
          h('div', { class: 'wb-row-sub' }, `${l.text || ''} · ${Number(l.duration || 0).toFixed(1)}s` + (l.error ? ` · ${l.error}` : ''))),
        h('div', { class: 'wb-row-side' }, h('span', { class: 'wb-time' }, fmtTime(l.created_at)))))
    }
    wrap.append(h('div', { class: 'card' }, h('div', { class: 'card-title' }, '最近合成'), logs))
  }
}

/* ============================================================
   人格卡
   ============================================================ */

function parseTraits(text) {
  return text.split('\n').map(x => x.trim()).filter(Boolean).map(line => {
    const [name, weight, trigger] = line.split('|').map(x => (x || '').trim())
    return { name, weight: Number(weight) || 0.5, trigger: trigger || '' }
  }).filter(x => x.name)
}

function parseExamples(text) {
  return text.split(/\n-{3,}\n/).map(block => {
    const user = (block.match(/用户[:：]\s*(.*)/) || [])[1] || ''
    const assistant = (block.match(/助手[:：]\s*(.*)/) || [])[1] || ''
    return { user: user.trim(), assistant: assistant.trim() }
  }).filter(x => x.user || x.assistant)
}

function cleanPersonaText(value) {
  return String(value || '')
    .replace(/^---[\s\S]*?---\s*/, '')
    .replace(/^#{1,6}\s*/gm, '')
    .replace(/[*_`>#-]{1,}/g, ' ')
    .replace(/\s+/g, ' ')
    .trim()
}

let currentPersonaId = ''

function personaTagEditor(initial, placeholder) {
  const tags = (Array.isArray(initial) ? initial : String(initial || '').split(/[,，;；\n]+/))
    .map(x => String(x).trim()).filter(Boolean)
  const box = h('div', { class: 'tag-editor wide persona-tags' })
  const input = h('input', { type: 'text', placeholder, autocomplete: 'off' })
  const draw = () => {
    for (const el of box.querySelectorAll('.tag-chip')) el.remove()
    for (let i = 0; i < tags.length; i += 1) {
      const chip = h('span', { class: 'tag-chip' }, tags[i],
        h('button', { type: 'button', class: 'tag-chip-x', title: '移除', onclick: () => { tags.splice(i, 1); draw() } }, '×'))
      chip.dataset.sortId = tags[i]
      box.insertBefore(chip, input)
    }
  }
  const add = () => {
    for (const part of input.value.split(/[,，;；\n]+/)) {
      const v = part.trim()
      if (v && !tags.includes(v)) tags.push(v)
    }
    input.value = ''
    draw()
  }
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ',' || e.key === '，') { e.preventDefault(); add() }
    else if (e.key === 'Backspace' && !input.value && tags.length) { tags.pop(); draw() }
  })
  input.addEventListener('blur', add)
  box.append(input)
  draw()
  makeSortable(box, '.tag-chip', (order) => {
    tags.splice(0, tags.length, ...order)
  }, { horizontal: true })
  return { el: box, get: () => { add(); return [...tags] } }
}

function personaTraitsEditor(initial) {
  const rows = h('div', { class: 'persona-edit-rows' })
  const addRow = (t = {}) => {
    const name = h('input', { type: 'text', value: t.name || '', placeholder: '性格，比如 傲娇' })
    const weight = h('input', { type: 'number', value: t.weight ?? 0.5, min: 0, max: 1, step: 0.05 })
    const trigger = h('input', { type: 'text', value: t.trigger || '', placeholder: '触发场景，可空' })
    const row = h('div', { class: 'persona-edit-row' },
      name, weight, trigger,
      h('button', { type: 'button', class: 'btn btn-ghost btn-sm', onclick: () => row.remove() }, '移除'))
    rows.append(row)
  }
  for (const t of (initial || [])) addRow(t)
  if (!rows.children.length) addRow()
  const add = h('button', { type: 'button', class: 'btn btn-ghost btn-sm', onclick: () => addRow() }, '＋ 加一条性格')
  const get = () => [...rows.querySelectorAll('.persona-edit-row')].map(row => {
    const [name, weight, trigger] = row.querySelectorAll('input')
    return { name: name.value.trim(), weight: Number(weight.value) || 0, trigger: trigger.value.trim() }
  }).filter(x => x.name)
  return { el: h('div', {}, rows, h('div', { class: 'persona-add-row' }, add)), get }
}

function personaExamplesEditor(initial) {
  const rows = h('div', { class: 'persona-edit-rows' })
  const addRow = (e = {}) => {
    const user = h('textarea', { rows: 2, placeholder: '对方说……' }); user.value = e.user || ''
    const assistant = h('textarea', { rows: 2, placeholder: '你回……' }); assistant.value = e.assistant || ''
    const row = h('div', { class: 'persona-example-row' },
      h('div', { class: 'persona-example-col' },
        h('div', { class: 'persona-mini-label' }, '对方'), user),
      h('div', { class: 'persona-example-col' },
        h('div', { class: 'persona-mini-label' }, '你'), assistant),
      h('button', { type: 'button', class: 'btn btn-ghost btn-sm', onclick: () => row.remove() }, '移除'))
    rows.append(row)
  }
  for (const e of (initial || [])) addRow(e)
  if (!rows.children.length) addRow()
  const add = h('button', { type: 'button', class: 'btn btn-ghost btn-sm', onclick: () => addRow() }, '＋ 加一组示例')
  const get = () => [...rows.querySelectorAll('.persona-example-row')].map(row => {
    const [user, assistant] = row.querySelectorAll('textarea')
    return { user: user.value.trim(), assistant: assistant.value.trim() }
  }).filter(x => x.user || x.assistant)
  return { el: h('div', {}, rows, h('div', { class: 'persona-add-row' }, add)), get }
}

function personaCounter(el) {
  const hint = h('div', { class: 'hint persona-counter' }, '')
  const update = () => { hint.textContent = `${el.value.length} 字` }
  el.addEventListener('input', update)
  update()
  return hint
}

function openPersonaModal(card) {
  const isNew = !card
  const c = card || {}
  const id = h('input', { type: 'text', class: 'wide', value: c.id || '', placeholder: '唯一 id，如 nova' })
  if (!isNew) { id.readOnly = true; id.title = 'id 创建后不可改' }
  const name = h('input', { type: 'text', class: 'wide', value: c.name || '', placeholder: '人格卡名字' })
  const ownerTitle = h('input', { type: 'text', class: 'wide', value: c.owner_title || '', placeholder: '对主人的称呼，例如：老师、老板' })
  const alias = personaTagEditor(c.alias || [], '别名，回车添加')
  const tags = personaTagEditor(c.tags || [], '标签，回车添加')
  const identity = h('textarea', { rows: 3, placeholder: '一句话说明「你是谁」：身份、自我认知、和用户的关系' })
  identity.value = c.identity || ''
  const background = h('textarea', { rows: 4, placeholder: '背景故事、经历、世界观；可空' })
  background.value = c.background || ''
  const traits = personaTraitsEditor(c.traits || [])
  const samples = personaExamplesEditor(c.examples || [])

  const speech = c.speech || {}
  const length = h('select', {})
  for (const [v, label] of [['short', '短句'], ['medium', '中等'], ['long', '长句']]) {
    length.append(h('option', { value: v, selected: (speech.length || 'medium') === v || null }, label))
  }
  const punctuation = h('input', { type: 'text', class: 'wide', value: speech.punctuation || '', placeholder: '比如：少用句号，多用问号' })
  const habits = personaTagEditor(speech.habits || [], '口头禅 / 说话习惯，回车添加')
  const forbidden = personaTagEditor(speech.forbidden || [], '绝不能说的话，回车添加')
  const sass = h('input', { type: 'number', value: speech.sass ?? 0.5, min: 0, max: 1, step: 0.05 })
  const boundaries = h('textarea', { rows: 4, placeholder: '一行一条边界，比如：不承认自己是 AI' })
  boundaries.value = (c.boundaries || []).join('\n')

  const activate = h('div', { class: 'switch' + (c.id === currentPersonaId || isNew ? ' on' : '') })
  activate.addEventListener('click', () => activate.classList.toggle('on'))

  let avatarState = c.avatar || ''
  const previewAvatar = h('div', { class: 'persona-avatar persona-avatar-lg' })
  const previewName = h('div', { class: 'persona-preview-name' }, c.name || '新人格卡')
  const previewSub = h('div', { class: 'persona-preview-sub' }, isNew ? '新建人格卡' : (c.id || ''))
  const previewDesc = h('div', { class: 'persona-preview-desc' }, cleanPersonaText(c.identity || c.background || '还没有填写身份和背景').slice(0, 180))
  const previewAvatarImage = () => {
    previewAvatar.innerHTML = ''
    const url = personaAvatarUrl(id.value.trim(), avatarState)
    if (url) {
      previewAvatar.classList.add('has-image')
      previewAvatar.append(h('img', { src: url, alt: name.value.trim() || '头像' }))
    } else {
      previewAvatar.classList.remove('has-image')
      previewAvatar.textContent = (name.value.trim() || '?').slice(0, 1)
    }
  }
  const syncPreview = () => {
    previewAvatarImage()
    previewName.textContent = name.value.trim() || '新人格卡'
    previewSub.textContent = (id.value.trim() || '未命名 id') + (isNew ? ' · 新建' : '')
    previewDesc.textContent = cleanPersonaText(identity.value || background.value || '还没有填写身份和背景').slice(0, 180)
  }
  previewAvatarImage()
  const avatarInput = h('input', { type: 'file', accept: 'image/*', style: 'display:none' })
  const avatarButton = h('button', { class: 'btn btn-ghost btn-sm', onclick: () => avatarInput.click() }, '换头像')
  avatarInput.addEventListener('change', async () => {
    const file = avatarInput.files?.[0]
    if (!file) return
    let cid = id.value.trim()
    if (!cid) {
      cid = 'persona-' + Math.random().toString(16).slice(2, 10)
      id.value = cid
    }
    const fd = new FormData(); fd.append('file', file)
    const res = await fetch(`/api/persona/cards/${encodeURIComponent(cid)}/avatar`, {
      method: 'POST', headers: panelToken ? { 'X-Panel-Token': panelToken } : {}, body: fd,
    })
    const r = await res.json().catch(() => ({ ok: false, error: '上传失败' }))
    if (!r.ok) return toast(r.error || '上传失败', 'err')
    avatarState = r.avatar || ''
    syncPreview()
    toast('头像已更新', 'ok')
  })

  name.addEventListener('input', syncPreview)
  id.addEventListener('input', syncPreview)
  identity.addEventListener('input', syncPreview)
  background.addEventListener('input', syncPreview)

  const field = (label, ctl, hint) => h('div', { class: 'persona-field' },
    h('label', {}, label), ctl, hint || null)
  const section = (title, desc, ...children) => h('section', { class: 'persona-section' },
    h('div', { class: 'persona-section-head' },
      h('h3', {}, title),
      desc ? h('p', {}, desc) : null),
    ...children)

  const body = h('div', { class: 'modal-body persona-modal-body' },
    h('div', { class: 'persona-preview' },
      h('div', { class: 'persona-preview-avatar' }, previewAvatar, avatarButton, avatarInput),
      h('div', { class: 'persona-preview-copy' }, previewName, previewSub, previewDesc)),
    section('基本资料', '名字是显示名；id 是内部唯一标识，创建后不改。',
      h('div', { class: 'persona-form-grid' },
        field('名字', name), field('ID', id)),
      field('别名', alias.el, '别人怎么叫你；可空'),
      field('标签', tags.el, '用于分类，比如：原神 / 傲娇 / 工作助手')),
    section('身份与背景', '这两段会直接进入 system prompt，写得越具体越稳定。',
      field('身份 / 自我认知', identity, personaCounter(identity)),
      field('对主人的称呼', ownerTitle, '只影响怎么称呼；主人身份仍由主人 QQ 判断'),
      field('背景', background, personaCounter(background))),
    section('性格', '一行一个性格；权重 0-1 表示强度，触发场景可空。',
      traits.el),
    section('说话方式', '控制模型输出风格；数值不需要精确，先调到感觉对。',
      h('div', { class: 'persona-form-grid' },
        field('句子长度', length), field('标点习惯', punctuation)),
      h('div', { class: 'persona-form-grid' },
        field('毒舌程度 0-1', sass)),
      field('口头禅 / 习惯', habits.el),
      field('禁用词 / 禁说', forbidden.el)),
    section('边界', '一行一条「绝对不能做」的事。', field('边界', boundaries)),
    section('示例对话', '给模型看「对方说 → 你怎么回」，比抽象描述更有效。', samples.el),
    h('div', { class: 'persona-activate-row' },
      h('label', { class: 'persona-switch-label' }, activate, '保存后启用这张人格卡')),
  )

  const modal = h('div', { class: 'modal persona-modal' },
    h('div', { class: 'modal-head' },
      h('div', {},
        h('div', { class: 'modal-title' }, isNew ? '新建人格卡' : '编辑人格卡'),
        h('div', { class: 'modal-subtitle' }, isNew ? '填完保存即可启用' : '修改会立即影响下一轮对话'))),
    body,
    h('div', { class: 'modal-foot persona-modal-foot' },
      h('button', { class: 'btn btn-ghost', onclick: () => close() }, '取消'),
      h('button', {
        class: 'btn btn-primary',
        onclick: async () => {
          if (!name.value.trim()) return toast('名字不能为空', 'err')
          const payload = {
            id: id.value.trim(), name: name.value.trim(), owner_title: ownerTitle.value.trim(),
            alias: alias.get(), identity: identity.value.trim(), background: background.value.trim(),
            traits: traits.get(),
            speech: {
              length: length.value, punctuation: punctuation.value.trim(),
              habits: habits.get(), forbidden: forbidden.get(),
              sass: Number(sass.value) || 0,
            },
            boundaries: boundaries.value.split('\n').map(x => x.trim()).filter(Boolean),
            examples: samples.get(), tags: tags.get(), avatar: avatarState,
            account_id: isNew ? currentAccount : (c.account_id ?? ''),
            activate: activate.classList.contains('on'),
          }
          try {
            const r = await api('/api/persona/cards', { method: 'POST', body: payload })
            if (!r.ok) return toast(r.error || '保存失败', 'err')
            close(); toast('已保存', 'ok'); go('persona')
          } catch (e) { toast('保存失败：' + e.message, 'err') }
        },
      }, '保存人格卡')),
  )
  const mask = h('div', { class: 'modal-mask' }, modal)
  document.body.append(mask)
  requestAnimationFrame(() => mask.classList.add('show'))
  function close() {
    mask.classList.remove('show')
    setTimeout(() => mask.remove(), 180)
  }
  mask.addEventListener('click', e => { if (e.target === mask) close() })
  syncPreview()
}

function openKeywordsModal(card) {
  let rules = []
  let editing = ''
  const mask = h('div', { class: 'modal-mask' })
  const list = h('div', { class: 'wb-list' })
  const id = h('input', { type: 'text', class: 'wide', placeholder: '留空自动' })
  const keywords = h('input', { type: 'text', class: 'wide', placeholder: '关键词，逗号分隔' })
  const mode = h('select', {})
  for (const [v, label] of [['any', '任一命中'], ['all', '全部命中'], ['regex', '正则']]) {
    mode.append(h('option', { value: v }, label))
  }
  const effects = h('textarea', { placeholder: '一行一个：target|delta|duration\n如 trait.傲娇|-0.4|300' })
  const chance = h('input', { type: 'number', value: 1, min: 0, max: 1, step: 0.05 })
  const cooldown = h('input', { type: 'number', value: 0, min: 0 })
  const priority = h('input', { type: 'number', value: 0 })
  const note = h('input', { type: 'text', class: 'wide', placeholder: '备注，可空' })
  const enabled = h('div', { class: 'switch on' })
  enabled.addEventListener('click', () => enabled.classList.toggle('on'))

  async function load() {
    const r = await api(`/api/persona/cards/${card.id}/keywords`).catch(() => ({ rules: [] }))
    rules = r.rules || []
    list.innerHTML = ''
    if (!rules.length) list.append(h('div', { class: 'wb-empty' }, '还没有关键词规则。'))
    for (const rule of rules) {
      list.append(h('div', { class: 'wb-row' },
        h('div', { class: 'wb-row-main' },
          h('div', { class: 'wb-row-title' }, (rule.keywords || []).join(' / '),
            h('span', { class: 'tag' }, rule.enabled ? '启用' : '停用')),
          h('div', { class: 'wb-row-sub' },
            `优先级 ${rule.priority} · 概率 ${rule.chance} · 冷却 ${rule.cooldown}s · ${rule.match_mode}`)),
        h('div', { class: 'wb-row-side' },
          h('button', {
            class: 'btn btn-ghost btn-sm',
            onclick: () => {
              editing = rule.id
              id.value = rule.id
              keywords.value = (rule.keywords || []).join(', ')
              mode.value = rule.match_mode || 'any'
              effects.value = (rule.effects || []).map(e => `${e.target}|${e.delta}|${e.duration || 0}`).join('\n')
              chance.value = rule.chance ?? 1
              cooldown.value = rule.cooldown || 0
              priority.value = rule.priority || 0
              note.value = rule.note || ''
              enabled.classList.toggle('on', !!rule.enabled)
            },
          }, '编辑'),
          h('button', {
            class: 'btn btn-ghost btn-sm',
            onclick: async () => {
              if (!confirm('删除这条关键词规则？')) return
              await api(`/api/persona/keywords/${rule.id}`, { method: 'DELETE' })
              load()
            },
          }, '删除'))))
    }
  }

  const form = h('div', { class: 'wb-editor' },
    h('div', { class: 'form-grid' },
      h('div', { class: 'form-row' }, h('label', {}, 'id'), id),
      h('div', { class: 'form-row' }, h('label', {}, '匹配方式'), mode)),
    h('div', { class: 'form-row' }, h('label', {}, '关键词'), keywords),
    h('div', { class: 'form-row' }, h('label', {}, '效果'), effects),
    h('div', { class: 'form-grid form-grid-3' },
      h('div', { class: 'form-row' }, h('label', {}, '概率'), chance),
      h('div', { class: 'form-row' }, h('label', {}, '冷却秒'), cooldown),
      h('div', { class: 'form-row' }, h('label', {}, '优先级'), priority)),
    h('div', { class: 'form-row' }, h('label', {}, '备注'), note),
    h('div', { class: 'form-row' }, h('label', { style: 'display:flex;align-items:center;gap:8px' }, enabled, '启用')),
    h('button', {
      class: 'btn btn-primary btn-sm',
      onclick: async () => {
        const kws = keywords.value.split(/[,，]/).map(x => x.trim()).filter(Boolean)
        if (!kws.length) return toast('关键词不能为空', 'err')
        const eff = effects.value.split('\n').map(x => x.trim()).filter(Boolean).map(line => {
          const [target, delta, duration] = line.split('|').map(x => (x || '').trim())
          return { target, delta: Number(delta) || 0, duration: Number(duration) || 0 }
        }).filter(x => x.target)
        const r = await api(`/api/persona/cards/${card.id}/keywords`, {
          method: 'POST',
          body: {
            id: editing, keywords: kws, match_mode: mode.value, effects: eff,
            chance: Number(chance.value) || 1, cooldown: Number(cooldown.value) || 0,
            priority: Number(priority.value) || 0,
            once_per_chat: false, enabled: enabled.classList.contains('on'),
            note: note.value.trim(),
          },
        })
        if (!r.ok) return toast(r.error || '保存失败', 'err')
        toast('已保存', 'ok'); editing = ''; id.value = ''; keywords.value = ''; effects.value = ''
        load()
      },
    }, '保存规则'))

  const modal = h('div', { class: 'modal persona-modal' },
    h('div', { class: 'modal-head' }, h('div', { class: 'modal-title' }, `关键词 · ${card.name || card.id}`)),
    h('div', { class: 'modal-body' }, list, h('div', { class: 'card-title', style: 'margin-top:14px' }, '新增 / 编辑'), form),
    h('div', { class: 'modal-foot' }, h('button', { class: 'btn btn-ghost', onclick: () => close() }, '关闭')),
  )
  mask.append(modal)
  document.body.append(mask)
  requestAnimationFrame(() => mask.classList.add('show'))
  function close() { mask.classList.remove('show'); setTimeout(() => mask.remove(), 180) }
  mask.addEventListener('click', e => { if (e.target === mask) close() })
  load()
}

function openBlocksModal(card) {
  const mask = h('div', { class: 'modal-mask' })
  const list = h('div', { class: 'wb-list' })
  const id = h('input', { type: 'number', value: 0, style: 'display:none' })
  const title = h('input', { type: 'text', class: 'wide', placeholder: '段标题' })
  const kind = h('select', {})
  for (const [v, label] of [['style', '说话方式'], ['taboo', '禁忌'], ['lore', '背景设定'], ['example', '示例'], ['other', '其他']]) {
    kind.append(h('option', { value: v }, label))
  }
  const content = h('textarea', { style: 'min-height:90px', placeholder: '手写内容' })
  const order = h('input', { type: 'number', value: 0 })
  const weight = h('input', { type: 'number', value: 1, min: 0, max: 10, step: 0.1 })
  const note = h('input', { type: 'text', class: 'wide', placeholder: '备注，可空' })
  const enabled = h('div', { class: 'switch on' })
  enabled.addEventListener('click', () => enabled.classList.toggle('on'))

  async function load() {
    const r = await api(`/api/persona/cards/${card.id}/blocks`).catch(() => ({ blocks: [] }))
    const blocks = r.blocks || []
    list.innerHTML = ''
    if (!blocks.length) list.append(h('div', { class: 'wb-empty' }, '还没有手写区。'))
    for (const b of blocks) {
      list.append(h('div', { class: 'wb-row' },
        h('div', { class: 'wb-row-main' },
          h('div', { class: 'wb-row-title' }, b.title,
            h('span', { class: 'tag' }, b.kind + (b.enabled ? ' · 启用' : ' · 停用'))),
          h('div', { class: 'wb-row-sub' }, String(b.content || '').slice(0, 160))),
        h('div', { class: 'wb-row-side' },
          h('button', {
            class: 'btn btn-ghost btn-sm',
            onclick: () => {
              id.value = b.id; title.value = b.title; kind.value = b.kind || 'other'
              content.value = b.content || ''; order.value = b.sort_order || 0
              weight.value = b.weight ?? 1; note.value = b.note || ''
              enabled.classList.toggle('on', !!b.enabled)
            },
          }, '编辑'),
          h('button', {
            class: 'btn btn-ghost btn-sm',
            onclick: async () => {
              if (!confirm('删除这段手写区？')) return
              await api(`/api/persona/blocks/${b.id}`, { method: 'DELETE' })
              load()
            },
          }, '删除'))))
    }
  }

  const form = h('div', { class: 'wb-editor' },
    h('div', { class: 'form-grid' },
      h('div', { class: 'form-row' }, h('label', {}, '标题'), title),
      h('div', { class: 'form-row' }, h('label', {}, '类型'), kind)),
    h('div', { class: 'form-row' }, h('label', {}, '内容'), content),
    h('div', { class: 'form-grid form-grid-3' },
      h('div', { class: 'form-row' }, h('label', {}, '排序'), order),
      h('div', { class: 'form-row' }, h('label', {}, '权重'), weight),
      h('div', { class: 'form-row' }, h('label', { style: 'display:flex;align-items:center;gap:8px' }, enabled, '启用'))),
    h('div', { class: 'form-row' }, h('label', {}, '备注'), note),
    h('button', {
      class: 'btn btn-primary btn-sm',
      onclick: async () => {
        if (!title.value.trim() || !content.value.trim()) return toast('标题和内容不能为空', 'err')
        const r = await api(`/api/persona/cards/${card.id}/blocks`, {
          method: 'POST',
          body: {
            id: Number(id.value) || 0, title: title.value.trim(), kind: kind.value,
            content: content.value.trim(), sort_order: Number(order.value) || 0,
            weight: Number(weight.value) || 1, enabled: enabled.classList.contains('on'),
            note: note.value.trim(),
          },
        })
        if (!r.ok) return toast(r.error || '保存失败', 'err')
        toast('已保存', 'ok'); id.value = 0; title.value = ''; content.value = ''
        load()
      },
    }, '保存手写区'))

  const modal = h('div', { class: 'modal persona-modal' },
    h('div', { class: 'modal-head' }, h('div', { class: 'modal-title' }, `手写区 · ${card.name || card.id}`)),
    h('div', { class: 'modal-body' }, list, h('div', { class: 'card-title', style: 'margin-top:14px' }, '新增 / 编辑'), form),
    h('div', { class: 'modal-foot' }, h('button', { class: 'btn btn-ghost', onclick: () => close() }, '关闭')),
  )
  mask.append(modal)
  document.body.append(mask)
  requestAnimationFrame(() => mask.classList.add('show'))
  function close() { mask.classList.remove('show'); setTimeout(() => mask.remove(), 180) }
  mask.addEventListener('click', e => { if (e.target === mask) close() })
  load()
}

function personaAvatarUrl(cardId, avatar) {
  return avatar && cardId ? `/api/persona/cards/${encodeURIComponent(cardId)}/avatar?v=${encodeURIComponent(avatar)}` : ''
}

function personaMonogram(name, size = '', avatarUrl = '') {
  const box = h('div', { class: 'persona-avatar ' + size })
  if (avatarUrl) {
    box.classList.add('has-image')
    box.append(h('img', { src: avatarUrl, alt: name || '', loading: 'lazy' }))
  } else {
    box.textContent = String(name || '?').trim().slice(0, 1).toUpperCase() || '?'
  }
  return box
}

function personaTagChips(tags, limit = 4) {
  const list = (tags || []).slice(0, limit)
  return h('div', { class: 'persona-chip-row' },
    ...list.map(t => h('span', { class: 'tag' }, t)),
    (tags || []).length > limit ? h('span', { class: 'tag' }, '+' + ((tags || []).length - limit)) : null)
}

async function openPersonaImportModal() {
  if (!currentAccount) return toast('先选择一个具体 bot，再导入人格卡', 'err')
  const data = await api('/api/persona/library').catch(() => ({ cards: [] }))
  const stubs = data.cards || []
  // 卡库列表只返回摘要（id/名字/身份/标签），别名、口头禅、性格、示例都在详情里。
  // 不补全就打开编辑器，会看到一片空白；此时保存等于把这些字段清空。
  const cards = await Promise.all(stubs.map(async (c) => {
    try {
      const r = await api(`/api/persona/cards/${encodeURIComponent(c.id)}`)
      return r.ok && r.card ? r.card : c
    } catch { return c }
  }))
  const body = h('div', { class: 'modal-body', style: 'max-height:70vh;overflow:auto' })
  if (!cards.length) {
    body.append(h('div', { class: 'muted' }, '人格卡库是空的。之前的其他人格卡会出现在这里。'))
  } else {
    const grid = h('div', { class: 'persona-grid' })
    for (const c of cards) {
      const importBtn = h('button', { class: 'btn btn-primary btn-sm' }, '导入到当前 bot')
      importBtn.addEventListener('click', async () => {
        importBtn.disabled = true
        const r = await api(`/api/persona/cards/${encodeURIComponent(c.id)}/import?account_id=${encodeURIComponent(currentAccount)}`, { method: 'POST', body: {} })
          .catch(e => ({ ok: false, error: e.message }))
        if (!r.ok) { importBtn.disabled = false; return toast(r.error || '导入失败', 'err') }
        close()
        toast(`已导入「${r.name || c.name || c.id}」`, 'ok')
        go('persona')
      })
      const aliasLine = (c.alias || []).length
        ? h('div', { class: 'persona-card-id' }, '别名：' + c.alias.join(' / '))
        : null
      const habitLine = (c.speech?.habits || []).length
        ? h('div', { class: 'persona-card-id' }, '口头禅：' + c.speech.habits.slice(0, 6).join(' · '))
        : null
      grid.append(h('div', { class: 'persona-card' },
        h('div', { class: 'persona-card-head' },
          personaMonogram(c.name, '', personaAvatarUrl(c.id, c.avatar)),
          h('div', { class: 'persona-card-title-wrap' },
            h('div', { class: 'persona-card-name' }, c.name || c.id),
            h('div', { class: 'persona-card-id' }, c.id))),
        aliasLine,
        h('div', { class: 'persona-card-desc' },
          cleanPersonaText(c.identity || c.background || '还没有填写身份和背景').slice(0, 110)),
        habitLine,
        personaTagChips(c.tags),
        h('div', { class: 'persona-card-actions' },
          importBtn,
          h('button', { class: 'btn btn-ghost btn-sm', onclick: () => { close(); openPersonaModal(c) } }, '编辑'))))
    }
    body.append(grid)
  }
  const modal = h('div', { class: 'modal', style: 'width:min(760px,92vw)' },
    h('div', { class: 'modal-head' },
      h('div', {}, h('div', { class: 'modal-title' }, '人格卡库'),
        h('div', { class: 'modal-subtitle' }, '导入会复制成当前 bot 自己的卡，不改动原卡')),
      h('button', { class: 'btn btn-ghost btn-sm', onclick: () => close() }, '关闭')),
    body)
  const mask = h('div', { class: 'modal-mask' }, modal)
  function close() { mask.classList.remove('show'); setTimeout(() => mask.remove(), 160) }
  mask.addEventListener('click', e => { if (e.target === mask) close() })
  document.body.append(mask)
  requestAnimationFrame(() => mask.classList.add('show'))
}

let personaTopTab = 'cards'

async function renderPersona() {
  const mySeq = _navSeq
  if (pendingSubTab && ['cards', 'relations', 'life'].includes(pendingSubTab)) {
    personaTopTab = pendingSubTab
    pendingSubTab = ''
  }
  const main = $('#main')
  main.innerHTML = ''
  const wrap = h('div', { class: 'main-inner' })
  main.append(wrap)

  const add = h('button', { class: 'btn btn-primary btn-sm', onclick: () => openPersonaModal(null) }, '新建人格卡')
  const importBtn = h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openPersonaImportModal() }, '导入人格卡')
  wrap.append(pageHead(
    '人格与生活',
    `人格卡与唤醒词 · 关系好感演化 · 一周作息与主动私聊 · ${accountLabel()}`,
    personaTopTab === 'cards' ? importBtn : null,
    personaTopTab === 'cards' ? add : null,
    personaTopTab === 'life' ? sectionSyncButton(['生活'], '生活主动') : null,
  ))

  wrap.append(segmentedTabs([
    ['cards', '① 人格卡与唤醒词'],
    ['relations', '② 关系与状态演化'],
    ['life', '③ 日常作息与主动私聊'],
  ], personaTopTab, (next) => {
    personaTopTab = next
    renderPersona()
  }))

  if (personaTopTab === 'relations') {
    const v = (await api('/api/settings/values' + accQuery()).catch(() => ({ values: {} }))).values || {}
    if (mySeq !== _navSeq) return
    if (typeof buildRelationsSettingsView === 'function') {
      wrap.append(buildRelationsSettingsView(v, renderPersona))
    }
    return
  }
  if (personaTopTab === 'life') {
    await renderProactive(wrap)
    return
  }

  if (typeof buildWakeWordsCard === 'function') {
    wrap.append(await buildWakeWordsCard(renderPersona))
  }

  const data = await api('/api/persona/cards' + accQuery()).catch(() => ({ cards: [], current: '' }))
  const stubs = data.cards || []
  const cards = await Promise.all(stubs.map(async (c) => {
    try {
      const r = await api(`/api/persona/cards/${c.id}`)
      return r.ok ? r.card : c
    } catch { return c }
  }))
  const current = data.current || ''
  currentPersonaId = current

  if (!cards.length) {
    wrap.append(h('div', { class: 'card' },
      emptyState('还没有人格卡', '人格卡是静态骨架：身份、性格、说话方式、边界、示例。', 'persona'),
      h('div', { style: 'margin-top:10px' }, add)))
    return
  }

  const active = cards.find(c => c.id === current)
  const heroActions = (c) => h('div', { class: 'persona-hero-actions' },
    h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openPersonaModal(c) }, '编辑'),
    h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openKeywordsModal(c) }, '关键词'),
    h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openBlocksModal(c) }, '手写区'))

  if (active) {
    wrap.append(h('div', { class: 'card persona-hero' },
      h('div', { class: 'persona-hero-main' },
        personaMonogram(active.name, 'persona-avatar-lg', personaAvatarUrl(active.id, active.avatar)),
        h('div', { class: 'persona-hero-copy' },
          h('div', { class: 'persona-hero-kicker' }, '当前启用'),
          h('div', { class: 'persona-hero-name' }, active.name || active.id),
          active.alias?.length ? h('div', { class: 'persona-hero-alias' }, active.alias.join(' · ')) : null,
          h('div', { class: 'persona-hero-desc' }, cleanPersonaText(active.identity || active.background || '还没有填写身份和背景').slice(0, 160)),
          personaTagChips(active.tags, 6))),
      heroActions(active)))
  }

  const others = cards.filter(c => c.id !== current)
  const cardEl = (c) => h('div', { class: 'persona-card' + (c.id === current ? ' active' : '') },
    h('div', { class: 'persona-card-head' },
      personaMonogram(c.name, '', personaAvatarUrl(c.id, c.avatar)),
      h('div', { class: 'persona-card-title-wrap' },
        h('div', { class: 'persona-card-name' }, c.name || c.id),
        h('div', { class: 'persona-card-id' }, c.id)),
      c.id === current ? h('span', { class: 'tag ok' }, '当前') : null),
    h('div', { class: 'persona-card-desc' },
      cleanPersonaText(c.identity || c.background || '还没有填写身份和背景').slice(0, 110)),
    personaTagChips(c.tags),
    h('div', { class: 'persona-card-meta' }, `更新于 ${fmtTime(c.updated_at)}`),
    h('div', { class: 'persona-card-actions' },
      h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openPersonaModal(c) }, '编辑'),
      h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openKeywordsModal(c) }, '关键词'),
      h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openBlocksModal(c) }, '手写区'),
      c.id !== current ? h('button', {
        class: 'btn btn-ghost btn-sm',
        onclick: async () => {
          const r = await api(`/api/persona/cards/${c.id}/activate` + accQuery(), { method: 'POST', body: {} })
          if (!r.ok) return toast(r.error || '启用失败', 'err')
          toast('已启用', 'ok'); go('persona')
        },
      }, '启用') : null,
      h('button', {
        class: 'btn btn-ghost btn-sm persona-delete',
        onclick: async () => {
          if (!confirm(`删除人格卡「${c.name || c.id}」？`)) return
          const r = await api(`/api/persona/cards/${c.id}`, { method: 'DELETE' })
          if (!r.ok) return toast(r.error || '删除失败', 'err')
          toast('已删除', 'ok'); go('persona')
        },
      }, '删除')))

  if (!active && cards.length) {
    wrap.append(h('div', { class: 'card-title persona-grid-title' }, '人格卡', h('span', { class: 'badge' }, String(cards.length))))
    wrap.append(h('div', { class: 'persona-grid' }, ...cards.map(cardEl)))
  } else if (others.length) {
    wrap.append(h('div', { class: 'card-title persona-grid-title' }, '其他人格卡', h('span', { class: 'badge' }, String(others.length))))
    wrap.append(h('div', { class: 'persona-grid' }, ...others.map(cardEl)))
  }

  wrap.append(h('div', { class: 'hint', style: 'margin-top:12px' },
    '人格卡只写静态骨架；关键词负责临时变化，手写区补说话方式 / 禁忌 / 背景。启用后下一轮对话生效。'))
}
/* ============================================================
   模块（额外功能）
   ============================================================ */

function moduleTag(text, kind = '') {
  return h('span', { class: 'tag module-tag ' + kind }, text)
}

async function renderModules(container = null) {
  const wrap = container || (() => {
    const main = $('#main')
    main.innerHTML = ''
    const w = h('div', { class: 'main-inner' })
    main.append(w)
    return w
  })()
  let view = 'list'

  const moduleSwitch = (key, checked) => {
    const sw = h('div', { class: 'switch' + (checked ? ' on' : ''), title: checked ? '已启用，点击关闭' : '已关闭，点击启用' })
    sw.addEventListener('click', async () => {
      const next = !sw.classList.contains('on')
      sw.classList.toggle('on', next)
      const r = await api('/api/settings/set', {
        method: 'POST',
        body: { key, value: next, account_id: currentAccount },
      }).catch(e => ({ ok: false, error: e.message }))
      if (!r.ok) {
        sw.classList.toggle('on', !next)
        return toast(r.error || '保存失败', 'err')
      }
      toast(next ? '模块已启用' : '模块已关闭', 'ok')
      showList()
    })
    return sw
  }

  async function showList() {
    view = 'list'
    if (!container) wrap.innerHTML = ''
    else {
      for (const el of [...wrap.children]) {
        if (!el.classList.contains('page-head') && !el.classList.contains('seg-tabs')) el.remove()
      }
    }
    const [mods, song, files] = await Promise.all([
      api('/api/modules' + (currentAccount ? '?account_id=' + encodeURIComponent(currentAccount) : '')).catch(() => ({ modules: [] })),
      api('/api/modules/song/status' + (currentAccount ? '?account_id=' + encodeURIComponent(currentAccount) : '')).catch(() => ({})),
      api('/api/files/status' + accountQuery()).catch(() => ({})),
    ])
    if (!container) {
      wrap.append(pageHead('模块', '翻唱、B 站和文件传输',
        h('button', { class: 'btn btn-ghost btn-sm', onclick: showList }, '刷新'),
        h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openGroupSettingsModal(['模块', '文件'], '模块参数') }, '模块参数')))
    }

    wrap.append(h('div', { class: 'stat-grid' },
      stat('可用模块', 4),
      stat('翻唱', song.ready ? '就绪' : (song.extract_ready ? '可提取' : (song.enabled ? '待配置' : '关'))),
      stat('文件', files.enabled ? '可用' : '关闭'),
    ))

    const grid = h('div', { class: 'modules-grid' })
    const songCard = h('div', { class: 'module-card' },
      h('div', { class: 'module-card-head' },
        h('div', { class: 'module-icon music' }, icon('music')),
        h('div', { class: 'module-title-wrap' }, h('div', { class: 'module-name' }, 'B站翻唱'),
          h('div', { class: 'module-id' }, 'song · 音频工坊')),
        moduleTag(song.ready ? '就绪' : (song.extract_ready ? '可提取' : (song.enabled ? '待配置' : '关闭')), song.ready || song.extract_ready ? 'ok' : '')),
      h('div', { class: 'module-desc' }, '从 B 站找视频、提取音频；再接外部 RVC 引擎做翻唱。'),
      h('div', { class: 'module-tags' }, ...['B站', '音频提取', 'RVC'].map(x => h('span', { class: 'tag' }, x))),
      h('div', { class: 'module-foot' },
        h('span', { class: 'module-state' }, song.message || ''),
        h('div', { style: 'display:flex;align-items:center;gap:8px' },
          moduleSwitch('module.song_enabled', song.enabled),
          h('button', { class: 'btn btn-primary btn-sm', onclick: showSong }, '打开'))),
    )
    grid.append(songCard)

    if (typeof biliModuleCard === 'function') {
      try {
        const biliCard = biliModuleCard(currentAccount)
        if (biliCard) grid.append(biliCard)
      } catch (e) { console.warn('B 站模块卡片渲染失败', e) }
    }

    if (typeof liveModuleCard === 'function') {
      try {
        const liveCard = liveModuleCard(currentAccount)
        if (liveCard) grid.append(liveCard)
      } catch (e) { console.warn('直播模块卡片渲染失败', e) }
    }

      grid.append(h('div', { class: 'module-card' },
      h('div', { class: 'module-card-head' },
        h('div', { class: 'module-icon soon' }, icon('file')),
        h('div', { class: 'module-title-wrap' }, h('div', { class: 'module-name' }, '文件传输'),
          h('div', { class: 'module-id' }, 'files · 沙箱 / 审批')),
        moduleTag(files.pending ? `${files.pending} 待审批` : (files.enabled ? '可用' : '关闭'), files.pending ? 'warn' : (files.enabled ? 'ok' : ''))),
      h('div', { class: 'module-desc' }, '只允许 data/files 沙箱；默认只和主人收发，发文件还要审批。'),
      h('div', { class: 'module-tags' }, h('span', { class: 'tag' }, '沙箱'), h('span', { class: 'tag' }, '审批'), h('span', { class: 'tag' }, '敏感扫描')),
      h('div', { class: 'module-foot' }, h('span', { class: 'module-state' }, files.enabled ? `收：${files.receive_from} · 发：${files.send_to}` : '文件模块关闭'),
        h('div', { style: 'display:flex;align-items:center;gap:8px' },
          moduleSwitch('files.enabled', files.enabled),
          h('button', { class: 'btn btn-primary btn-sm', onclick: showFiles }, '打开')))))

    wrap.append(grid)

  }

  const clearSub = () => {
    if (!container) wrap.innerHTML = ''
    else {
      for (const el of [...wrap.children]) {
        if (!el.classList.contains('page-head') && !el.classList.contains('seg-tabs')) el.remove()
      }
    }
  }

  async function showSong() {
    view = 'song'
    clearSub()
    const sq = currentAccount ? ('?account_id=' + encodeURIComponent(currentAccount)) : ''
    const status = await api('/api/modules/song/status' + sq).catch(() => ({ ok: false }))
    wrap.append(pageHead('B站翻唱', 'B 站搜视频 → 提取音频 → 换声 → 试听/下载 · 外部 RVC 引擎', h('button', {
      class: 'btn btn-ghost btn-sm', onclick: showList,
    }, icon('arrow'), '返回模块')))

    wrap.append(h('div', { class: 'card song-status' },
      h('div', { class: 'song-status-main' },
        h('div', { class: 'song-status-dot' + (status.ready || status.extract_ready ? ' on' : '') }),
        h('div', {},
          h('div', { class: 'song-status-title' }, status.ready ? '可以开始翻唱' : (status.extract_ready ? '可以提取 B 站音频' : '还不能开始')),
          h('div', { class: 'muted' }, status.message || '状态未知'))),
      h('div', { class: 'song-status-actions' },
        status.enabled ? null : h('button', {
          class: 'btn btn-primary btn-sm',
          onclick: async () => {
            const r = await api('/api/settings/set', { method: 'POST', body: { key: 'module.song_enabled', value: true, account_id: currentAccount } })
            if (!r.ok) return toast(r.error || '启用失败', 'err')
            toast('翻唱模块已启用', 'ok'); showSong()
          },
        }, '启用模块'),
        status.engine_configured ? h('span', { class: 'tag ok' }, '引擎已配置') : h('span', { class: 'tag warn' }, '引擎未配置'),
        h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openGroupSettingsModal(['模块'], '模块参数') }, '模块设置'))))

    const results = h('div', { class: 'song-results' })
    const search = h('input', { type: 'search', class: 'wide', placeholder: '搜 B 站视频 / 歌名，比如「起风了」', autocomplete: 'off' })
    let selected = null
    let jobsTimer = null

    const renderResults = (songs) => {
      results.innerHTML = ''
      if (!songs.length) { results.append(h('div', { class: 'muted song-empty' }, '没有结果；换个关键词试试')); return }
      for (const s of songs) {
        const row = h('button', {
          type: 'button', class: 'song-result' + (selected?.id === s.id ? ' on' : ''),
          onclick: () => {
            selected = s
            for (const el of results.querySelectorAll('.song-result')) el.classList.remove('on')
            row.classList.add('on')
            h('div', {})
            const nameEl = document.querySelector('.song-selected-name')
            if (nameEl) nameEl.textContent = `${s.name} · ${s.artists}`
          },
        },
          h('span', { class: 'song-result-name' }, s.name),
          h('span', { class: 'song-result-meta' }, `${s.artists || '未知歌手'} · ${Math.floor((s.duration_sec || 0) / 60)}:${String((s.duration_sec || 0) % 60).padStart(2, '0')}`),
          s.vip ? h('span', { class: 'tag warn' }, 'VIP') : null)
        results.append(row)
      }
    }

    const doSearch = async () => {
      const q = search.value.trim()
      if (!q) return
      results.innerHTML = '<div class="muted song-empty">搜索中…</div>'
      const r = await api('/api/modules/song/search?q=' + encodeURIComponent(q) + '&limit=10' + (currentAccount ? '&account_id=' + encodeURIComponent(currentAccount) : ''))
      if (!r.ok) { results.innerHTML = ''; results.append(h('div', { class: 'muted song-empty' }, r.error || '搜索失败')); return }
      renderResults(r.songs || [])
    }
    search.addEventListener('keydown', e => { if (e.key === 'Enter') doSearch() })

    wrap.append(h('div', { class: 'card song-panel' },
      h('div', { class: 'song-search-row' }, search, h('button', { class: 'btn btn-primary', onclick: doSearch }, '搜索')),
      results))

    if (!status.engine_configured) {
      wrap.append(h('div', { class: 'song-warning' },
        icon('info'),
        h('div', {}, h('b', {}, '还差换声引擎。'), ' 设置 → 模块 → 翻唱引擎地址。引擎协议：POST multipart，audio 文件 + voice / voice_path / index_path / pitch / acapella；返回 audio/*、audio_url、audio_base64 或 path。可以先搜歌和导入音色。')))
    }

    const voiceSel = h('select', {})
    for (const v of status.voices || []) {
      voiceSel.append(h('option', { value: v.id, selected: v.id === status.default_voice || null }, v.id + (v.has_index ? ' · 带 index' : '')))
    }
    if (!(status.voices || []).length) voiceSel.append(h('option', { value: '' }, '还没有音色'))
    const pitch = h('input', { type: 'number', value: status.default_pitch || 0, min: -24, max: 24, step: 1 })
    const acapella = h('div', { class: 'switch' })
    acapella.addEventListener('click', () => acapella.classList.toggle('on'))
    const start = h('button', {
      class: 'btn btn-primary', disabled: !status.ready || null,
      onclick: async () => {
        if (!selected) return toast('先搜一首歌并选中', 'err')
        if (!voiceSel.value) return toast('先导入一个音色', 'err')
        const r = await api('/api/modules/song/jobs', { method: 'POST', body: {
          song_id: selected.id, song: selected.name, voice: voiceSel.value, account_id: currentAccount,
          pitch: Number(pitch.value) || 0, acapella: acapella.classList.contains('on'),
        } })
        if (!r.ok) return toast(r.error || '提交失败', 'err')
        toast('已经提交，开始下载/换声', 'ok')
        poll(r.job.id)
      },
    }, '开始翻唱')
    const extract = h('button', {
      class: 'btn btn-ghost', disabled: !status.extract_ready || null,
      onclick: async () => {
        if (!selected) return toast('先搜一个 B 站视频并选中', 'err')
        const r = await api('/api/modules/song/jobs', { method: 'POST', body: {
          song_id: selected.id, song: selected.name, extract_only: true, account_id: currentAccount,
        } })
        if (!r.ok) return toast(r.error || '提交失败', 'err')
        toast('开始下载 B 站音频', 'ok'); poll(r.job.id)
      },
    }, '只提取音频')
    const selectedName = h('span', { class: 'song-selected-name muted' }, '还没有选歌')

    wrap.append(h('div', { class: 'card song-controls' },
      h('div', { class: 'song-selected' }, '已选：', selectedName),
      h('div', { class: 'song-control-grid' },
        h('label', {}, '音色', voiceSel),
        h('label', {}, '变调（半音）', pitch),
        h('label', { class: 'song-switch-label' }, '清唱', acapella)),
      h('div', { class: 'song-control-foot' }, extract, start, h('span', { class: 'muted' }, '成功后会出现在下面的结果里'))))

    const jobBox = h('div', { class: 'song-job' })
    let audioUrl = ''
    const poll = async (jobId) => {
      clearTimeout(jobsTimer)
      const r = await api('/api/modules/song/jobs/' + jobId + (currentAccount ? '?account_id=' + encodeURIComponent(currentAccount) : ''))
      if (!r.ok) { jobBox.innerHTML = ''; jobBox.append(h('div', { class: 'muted' }, r.error || '任务不存在')); return }
      const j = r.job
      jobBox.innerHTML = ''
      jobBox.append(h('div', { class: 'card song-job-card' },
        h('div', { class: 'song-job-head' },
          h('div', { class: 'card-title' }, j.extract_only ? '音频提取' : '翻唱任务'),
          h('span', { class: 'tag ' + (j.status === 'done' ? 'ok' : (j.status === 'error' ? 'err' : 'warn')) }, j.stage || j.status)),
        h('div', { class: 'muted' }, `${j.song || ''} · ${j.voice || ''} · ${j.pitch > 0 ? '+' : ''}${j.pitch} 半音`),
        j.error ? h('div', { class: 'song-error' }, j.error) : null,
        j.status === 'done' && j.file ? h('div', { class: 'song-result-play' },
          h('a', { class: 'btn btn-ghost btn-sm', href: '/api/modules/song/files/' + encodeURIComponent(j.file) + (currentAccount ? '?account_id=' + encodeURIComponent(currentAccount) : ''), download: j.file }, j.extract_only ? '下载 m4a' : '下载 wav'),
          h('span', { class: 'muted' }, j.file)) : null))
      if (j.status === 'done' && j.file) {
        if (audioUrl) URL.revokeObjectURL(audioUrl)
        try {
          const res = await fetch('/api/modules/song/files/' + encodeURIComponent(j.file) + (currentAccount ? '?account_id=' + encodeURIComponent(currentAccount) : ''), { headers: panelToken ? { 'X-Panel-Token': panelToken } : {} })
          if (res.ok) {
            audioUrl = URL.createObjectURL(await res.blob())
            jobBox.append(h('audio', { controls: true, src: audioUrl, style: 'width:100%;margin-top:10px' }))
          }
        } catch {}
      }
      if (j.status === 'queued' || j.status === 'downloading' || j.status === 'converting') jobsTimer = setTimeout(() => poll(jobId), 1200)
    }

    const fileInput = h('input', { type: 'file', accept: '.pth,.index,.zip', style: 'display:none' })
    const uploadBtn = h('button', { class: 'btn btn-ghost btn-sm', onclick: () => fileInput.click() }, '导入音色')
    fileInput.addEventListener('change', async () => {
      const file = fileInput.files?.[0]
      if (!file) return
      const fd = new FormData(); fd.append('file', file); fd.append('name', file.name); fd.append('account_id', currentAccount)
      const res = await fetch('/api/modules/song/voices', {
        method: 'POST', headers: panelToken ? { 'X-Panel-Token': panelToken } : {}, body: fd,
      })
      const r = await res.json().catch(() => ({ ok: false, error: '上传失败' }))
      if (!r.ok) return toast(r.error || '导入失败', 'err')
      toast('音色已导入', 'ok'); showSong()
    })
    const voiceBox = h('div', { class: 'song-voices' })
    for (const v of status.voices || []) {
      voiceBox.append(h('div', { class: 'song-voice' },
        h('span', { class: 'song-voice-name' }, v.id),
        h('span', { class: 'tag' }, v.has_index ? 'index' : 'pth'),
        h('button', { class: 'btn btn-ghost btn-sm', onclick: async () => {
          if (!confirm('删除音色「' + v.id + '」？')) return
          const r = await api('/api/modules/song/voices/' + encodeURIComponent(v.id) + (currentAccount ? '?account_id=' + encodeURIComponent(currentAccount) : ''), { method: 'DELETE' })
          if (!r.ok) return toast(r.error || '删除失败', 'err'); showSong()
        } }, '删除')))
    }
    if (!(status.voices || []).length) voiceBox.append(h('div', { class: 'muted' }, '还没有音色'))
    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'wb-card-head' }, h('div', { class: 'card-title' }, '音色库', h('span', { class: 'badge' }, String((status.voices || []).length))), uploadBtn),
      voiceBox, fileInput,
      h('div', { class: 'hint' }, '只存本机；导入你自己有权使用的 RVC 模型。')))

    wrap.append(jobBox)
    if ((status.history || []).length) {
      wrap.append(h('div', { class: 'card' },
        h('div', { class: 'card-title' }, '最近翻唱'),
        ...status.history.map(hitem => h('div', { class: 'song-history' },
          h('span', {}, hitem.song || ''),
          h('span', { class: 'muted' }, `${hitem.voice || ''} · ${fmtTime(hitem.at)}`),
          h('a', { class: 'btn btn-ghost btn-sm', href: '/api/modules/song/files/' + encodeURIComponent(hitem.file) + (currentAccount ? '?account_id=' + encodeURIComponent(currentAccount) : ''), download: hitem.file }, '下载')))))
    }
  }

  async function showFiles() {
    const permLabel = (v) => ({ owner: '只主人', whitelist: '白名单', all: '所有人', off: '关闭' }[v] || v || '—')
    view = 'files'
    clearSub()
    const st = await api('/api/files/status' + accountQuery()).catch(() => ({}))
    wrap.append(pageHead('文件传输', '沙箱收发 · 默认只和主人 · 发文件需审批', h('button', {
      class: 'btn btn-ghost btn-sm', onclick: showList,
    }, icon('arrow'), '返回模块')))

    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'card-title' }, '权限', h('span', { class: 'tag ' + (st.enabled ? 'ok' : '') }, st.enabled ? '已启用' : '关闭')),
      h('div', { class: 'kv-grid' },
        h('dt', {}, '接收'), h('dd', {}, permLabel(st.receive_from)),
        h('dt', {}, '发送'), h('dd', {}, permLabel(st.send_to)),
        h('dt', {}, '审批'), h('dd', {}, st.require_approval ? '需要主人确认' : '直接发送'),
        h('dt', {}, '上限'), h('dd', {}, `${st.max_mb || 20} MB`)),
      h('div', { class: 'hint' }, '文件只能放在 data/files 的 inbox/outbox，不能填电脑其他路径。敏感文件名和密钥内容会在上传/发送前被拒绝。'),
      h('div', { class: 'song-control-foot' },
        h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openGroupSettingsModal(['文件'], '文件参数') }, '文件权限设置'))))

    const fileInput = h('input', { type: 'file', style: 'display:none' })
    fileInput.addEventListener('change', async () => {
      const file = fileInput.files?.[0]
      if (!file) return
      const fd = new FormData(); fd.append('file', file); fd.append('account_id', currentAccount)
      const res = await fetch('/api/files/upload', {
        method: 'POST', headers: panelToken ? { 'X-Panel-Token': panelToken } : {}, body: fd,
      })
      const r = await res.json().catch(() => ({ ok: false, error: '上传失败' }))
      if (!r.ok) return toast(r.error || '上传失败', 'err')
      toast('已放进 outbox', 'ok'); showFiles()
    })
    const outbox = h('div', { class: 'file-list' })
    const files = (await api('/api/files/list?box=outbox&' + (currentAccount ? 'account_id=' + encodeURIComponent(currentAccount) : '')).catch(() => ({ files: [] }))).files || []
    for (const f of files) {
      outbox.append(h('div', { class: 'file-row' },
        h('div', { class: 'file-name' }, f.name),
        h('div', { class: 'file-meta' }, fmtBytes(f.size)),
        h('button', { class: 'btn btn-ghost btn-sm', onclick: async () => {
          const r = await api('/api/files/request', { method: 'POST', body: { name: f.name, account_id: currentAccount || '' } })
          if (!r.ok) return toast(r.error || '提交失败', 'err')
          toast(r.message || '已提交审批', 'ok'); showFiles()
        } }, '请求发送')))
    }
    if (!files.length) outbox.append(h('div', { class: 'muted' }, 'outbox 还是空的'))
    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'wb-card-head' }, h('div', { class: 'card-title' }, '出站箱'), h('button', { class: 'btn btn-ghost btn-sm', onclick: () => fileInput.click() }, '上传文件')),
      outbox, fileInput))

    const pending = (await api('/api/files/pending' + accountQuery()).catch(() => ({ pending: [] }))).pending || []
    const pbox = h('div', { class: 'file-list' })
    for (const r of pending) {
      pbox.append(h('div', { class: 'file-row' },
        h('div', { class: 'file-name' }, r.name),
        h('div', { class: 'file-meta' }, r.chat_id),
        h('button', { class: 'btn btn-primary btn-sm', onclick: async () => {
          const x = await api('/api/files/pending/' + encodeURIComponent(r.id) + '/approve' + accountQuery(), { method: 'POST' })
          if (!x.ok) return toast(x.error || '发送失败', 'err')
          toast('已发送', 'ok'); showFiles()
        } }, '批准并发送'),
        h('button', { class: 'btn btn-ghost btn-sm', onclick: async () => {
          await api('/api/files/pending/' + encodeURIComponent(r.id) + '/reject' + accountQuery(), { method: 'POST' }); showFiles()
        } }, '拒绝')))
    }
    if (!pending.length) pbox.append(h('div', { class: 'muted' }, '没有待审批文件'))
    wrap.append(h('div', { class: 'card' }, h('div', { class: 'card-title' }, '待审批', h('span', { class: 'badge' }, String(pending.length))), pbox))
  }

  await showList()
}

/* ============================================================
   平台（DSH / TRAE / CodeBuddy）
   ============================================================ */

async function openGroupSettingsModal(groups, title = '参数') {
  const [schema, valuesResp] = await Promise.all([
    api('/api/settings/schema').catch(() => ({ groups: [] })),
    api('/api/settings/values' + accQuery()).catch(() => ({ values: {} })),
  ])
  const values = valuesResp.values || {}
  const wanted = groups ? schema.groups.filter(g => groups.includes(g.name)) : schema.groups
  const mask = h('div', { class: 'modal-mask' })
  const body = h('div', { class: 'modal-body', style: 'max-height:66vh;overflow:auto' })
  for (const g of wanted) {
    body.append(h('div', { class: 'card-title', style: 'margin-top:12px' }, g.name,
      h('span', { class: 'badge' }, `${g.basic_count} 基础 · ${g.advanced_count} 高级`)))
    body.append(...renderGroupBody(g, values))
  }
  if (!wanted.length) body.append(h('div', { class: 'muted' }, '没有可显示的参数'))
  const modal = h('div', { class: 'modal', style: 'width:min(720px,92vw)' },
    h('div', { class: 'modal-head' },
      h('div', { class: 'modal-title' }, title),
      h('div', { style: 'display:flex;gap:6px;align-items:center;margin-left:auto' },
        h('button', { class: 'btn btn-ghost btn-sm', onclick: () => close() }, '关闭'))),
    body)
  mask.append(modal)
  function close() {
    mask.classList.remove('show')
    setTimeout(() => mask.remove(), 160)
  }
  mask.addEventListener('click', ev => { if (ev.target === mask) close() })
  document.body.append(mask)
  requestAnimationFrame(() => mask.classList.add('show'))
}

function goSettingsGroup(group) {
  try { localStorage.setItem('novabot-settings-group', group) } catch {}
  go('settings')
}

let platformActiveTab = 'engines'

async function renderPlatform() {
  const mySeq = _navSeq
  if (pendingSubTab && ['engines', 'takeover', 'scenes', 'bridges'].includes(pendingSubTab)) {
    platformActiveTab = pendingSubTab
    pendingSubTab = ''
  }

  const [vals, sess, detected] = await Promise.all([
    api('/api/settings/values' + accQuery()).catch(() => ({ values: {} })),
    api('/api/platform/sessions?limit=50').catch(() => ({ sessions: [] })),
    api('/api/platform/detect').catch(() => null),
  ])
  if (mySeq !== _navSeq) return
  const main = $('#main')
  main.innerHTML = ''
  const wrap = h('div', { class: 'main-inner' })
  main.append(wrap)
  const v = vals.values || {}
  const sessions = sess.sessions || []
  const dsh = (detected && detected.dsh) || {}
  const isPureAgy = String(v['llm.agent_type'] || 'dsh').toLowerCase() === 'antigravity'
  const collabOn = !isPureAgy && Boolean(v['collab.enabled'])

  wrap.append(pageHead(
    '模型与联动',
    isPureAgy
      ? `纯反重力主底座、三场景模型策略与会话窗口 · ${accountLabel()}`
      : `DSH 主底座、反重力功能替代与三场景对称策略表 · ${accountLabel()}`,
    h('button', {
      class: 'btn btn-ghost btn-sm',
      onclick: async () => {
        const r = await api('/api/system/model/test', { method: 'POST', body: { account_id: currentAccount || '' } })
        if (!r.ok) return toast(r.error || '模型测试失败', 'err')
        toast(`模型回复：${r.reply || '空'}（${r.ms || 0}ms）`, 'ok')
      },
    }, '测试当前模型'),
    sectionSyncButton(['会话', '联动'], '模型与联动'),
    h('button', { class: 'btn btn-secondary btn-sm', onclick: () => openSimulatorDrawer() }, '🧪 模拟三场景路由'),
  ))

  wrap.append(h('div', { class: 'stat-grid' },
    ...(isPureAgy ? [
      stat('当前主底座', '反重力（独立）'),
      stat('反重力默认模型', String(v['llm.antigravity_model'] || 'gemini-4-neon')),
      stat('默认思考强度', String(v['llm.antigravity_effort'] || 'low').toUpperCase()),
      stat('外部映射会话', sessions.length, '个'),
    ] : [
      stat('DSH 主底座', dsh.healthy ? '在线' : '离线'),
      stat('DSH 默认模型', String(v['llm.dsh_model'] || 'deepseek-flash').replace(/^traecode\//, '')),
      stat('反重力衍生', collabOn ? '已开启' : '未启用'),
      stat('外部映射会话', sessions.length, '个'),
    ]),
  ))

  wrap.append(segmentedTabs([
    ['engines', '① 底座与默认模型'],
    ['takeover', '② 反重力功能替代'],
    ['scenes', '③ 三场景分布策略表'],
    ['bridges', '④ 备用桥接与会话映射', sessions.length || ''],
  ], platformActiveTab, (next) => {
    platformActiveTab = next
    renderPlatform()
  }))

  if (platformActiveTab === 'engines') {
    wrap.append(buildBaseEnginesTab(v, dsh, renderPlatform))
  } else if (platformActiveTab === 'takeover') {
    wrap.append(buildTakeoverTab(v, renderPlatform))
  } else if (platformActiveTab === 'scenes') {
    wrap.append(buildSceneStrategyMatrixTab(v, renderPlatform))
  } else {
    const mcp = `{"mcpServers":{"novabot":{"command":"<NOVABOT_ROOT>\\\\.venv\\\\Scripts\\\\python.exe","args":["-m","app.mcp_server"],"env":{"NOVABOT_DATABASE__PATH":"<NOVABOT_ROOT>\\\\data\\\\novabot.db"}}}}`
    wrap.append(bridgeSettingsCard(v, renderPlatform))
    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'wb-card-head' },
        h('div', { class: 'card-title', style: 'margin:0' }, 'TRAE / CodeBuddy（MCP 记忆接入）'),
        h('div', { style: 'display:flex;align-items:center;gap:6px' },
          h('span', { class: 'tag' }, `活动会话 ${(detected?.trae?.sessions || 0) + (detected?.codebuddy?.sessions || 0)}`),
          h('button', { class: 'btn btn-ghost btn-sm', onclick: async () => { const ok = await copyText(mcp); toast(ok ? '已复制 MCP 配置' : '复制失败', ok ? 'ok' : 'err') } }, '复制配置'))),
      h('div', { class: 'page-desc', style: 'margin:4px 0 8px' }, '供支持 MCP 的外部 IDE 直连查询 Novabot 记忆与人格设定。'),
      h('pre', { class: 'mcp-code' }, mcp)))

    const table = h('div', { class: 'table-wrap' })
    if (!sessions.length) {
      table.append(h('div', { class: 'wb-empty' }, '还没有外部会话映射。Agent 第一次回复或 MCP 调用后会出现在这里。'))
    } else {
      table.append(h('table', { class: 'sessions-table' },
        h('thead', {}, h('tr', {}, h('th', {}, '平台'), h('th', {}, '外部会话'), h('th', {}, '映射到'), h('th', { class: 'num' }, '最后活跃'))),
        h('tbody', {}, ...sessions.map(s => h('tr', {},
          h('td', {}, h('span', { class: 'tag' }, s.platform)),
          h('td', { class: 'muted session-mono', title: s.session_id || '' }, s.session_id),
          h('td', { class: 'muted session-mono', title: s.chat_id || '' }, s.chat_id),
          h('td', { class: 'num', style: 'white-space:nowrap' }, fmtTime(s.last_active)),
        )))))
    }
    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'wb-card-head' }, h('div', { class: 'card-title', style: 'margin:0' }, '外部会话映射'),
        h('button', { class: 'btn btn-ghost btn-sm', onclick: renderPlatform }, '刷新')),
      table))
  }
}
