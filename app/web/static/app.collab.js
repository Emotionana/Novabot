/* ============================================================
   V4.0 DSH 主底座 × 反重力衍生联动 · 三场景对称策略矩阵 · 审批与试聊抽屉 · Ctrl+K 快搜
   ============================================================ */

let activeDrawer = null

const AGY_MODEL_FAMILIES = {
  'gemini-4-neon': ['low', 'medium', 'high', 'xhigh'],
  'gemini-4-carbon': ['low', 'medium', 'high'],
  'gemini-helium': ['low', 'medium', 'high', 'xhigh'],
  'gemini-4-hydrogen': ['low', 'medium', 'high', 'xhigh'],
  'gemini-4-argon': ['low', 'medium', 'high'],
  'gemini-3.8-flash': ['low', 'medium', 'high'],
  'claude-opus-5-5': ['low', 'medium', 'high'],
  'claude-sonnet-5-5': ['low', 'medium', 'high'],
  'gemini-pro-orchestrator': ['neon', 'carbon', 'argon'],
  'gpt-oss-120b': ['medium'],
}

const AGY_MODEL_OPTIONS = [
  ['gemini-4-neon', 'Gemini 4 Neon'],
  ['gemini-4-carbon', 'Gemini 4 Carbon'],
  ['gemini-helium', 'Gemini Helium（轻量推荐）'],
  ['gemini-4-argon', 'Gemini 4 Argon'],
  ['gemini-3.8-flash', 'Gemini 3.8 Flash'],
  ['claude-opus-5-5', 'Claude Opus 5.5'],
  ['claude-sonnet-5-5', 'Claude Sonnet 5.5'],
  ['gemini-pro-orchestrator', 'Gemini Pro Orchestrator'],
  ['gpt-oss-120b', 'GPT-OSS 120B'],
]

const DSH_BASE_MODELS = [
  ['deepseek-flash', 'DSH · DeepSeek-V4.1-Flash'],
  ['deepseek-v4-pro', 'DSH · DeepSeek-V4-Pro'],
]

const TRAE_DEFAULT_MODELS = [
  ['traecode/DeepSeek-V4-Pro', 'TRAE · DeepSeek-V4-Pro'],
  ['traecode/DeepSeek-V4-Flash', 'TRAE · DeepSeek-V4-Flash'],
  ['traecode/glm-5.2', 'TRAE · GLM-5.2'],
  ['traecode/Doubao-Seed-Code', 'TRAE · Doubao-Seed-Code'],
]

function closeSideDrawer() {
  const mask = $('#side-drawer-mask')
  if (!mask) return
  mask.classList.remove('show')
  activeDrawer = null
}

function openSideDrawer(title, subtitle, contentBuilder) {
  let mask = $('#side-drawer-mask')
  if (!mask) {
    mask = h('div', { class: 'drawer-mask', id: 'side-drawer-mask' })
    mask.addEventListener('click', (e) => { if (e.target === mask) closeSideDrawer() })
    document.body.append(mask)
  }
  mask.innerHTML = ''
  const body = h('div', { class: 'drawer-body' },
    h('div', { class: 'skeleton', style: 'width:160px;margin-bottom:10px' }),
    h('div', { class: 'skeleton', style: 'width:240px;height:11px' }),
  )
  const panel = h('aside', { class: 'drawer-panel' },
    h('div', { class: 'drawer-head' },
      h('div', {},
        h('div', { class: 'drawer-title' }, title),
        subtitle ? h('div', { class: 'drawer-sub' }, subtitle) : null,
      ),
      h('button', { class: 'btn btn-ghost btn-sm', onclick: closeSideDrawer }, '关闭'),
    ),
    body,
  )
  mask.append(panel)
  requestAnimationFrame(() => mask.classList.add('show'))
  Promise.resolve(contentBuilder(body)).catch((e) => {
    body.innerHTML = ''
    body.append(emptyState('加载失败', e?.message || String(e), 'info'))
  })
}

/* ---------- 顶栏待审批角标轮询 ---------- */
async function refreshCollabTopbar() {
  try {
    const st = await api('/api/collab/status' + accQuery())
    const badge = $('#approval-count')
    const btn = $('#approval-btn')
    if (badge && btn) {
      const n = Number(st.pending_count || 0)
      badge.textContent = n > 0 ? String(n) : ''
      badge.hidden = n <= 0
      btn.classList.toggle('has-pending', n > 0)
    }
  } catch {}
}

/* ---------- 1. 待审批与 Staging 回滚抽屉 ---------- */
function openApprovalsDrawer() {
  activeDrawer = 'approvals'
  openSideDrawer('操作审批与变更审计', `管理待放行请求、Staging 文件合并与 Novabot 自动审批 · ${accountLabel()}`, async (body) => {
    const draw = async () => {
      const [res, valsResp] = await Promise.all([
        api('/api/collab/approvals' + accQuery()),
        api('/api/settings/values' + accQuery()).catch(() => ({ values: {} })),
      ])
      const vals = valsResp.values || {}
      const mode = String(vals['security.approval_mode'] || 'owner_auto')
      body.innerHTML = ''

      const modeSel = h('select', { style: 'flex:1;min-width:180px' },
        h('option', { value: 'novabot_auto', selected: mode === 'novabot_auto' || null }, '⚡ Novabot 自动审批（合规直接放行）'),
        h('option', { value: 'owner_auto', selected: mode === 'owner_auto' || null }, '👑 主人自动放行，其他人需审批'),
        h('option', { value: 'manual_all', selected: mode === 'manual_all' || null }, '🛡️ 敏感操作全部手动审批'),
        h('option', { value: 'deny_all_risky', selected: mode === 'deny_all_risky' || null }, '🔒 无人值守严格拦截'),
      )
      modeSel.addEventListener('change', async () => {
        if (await saveSettingUnified('security.approval_mode', modeSel.value, { values: vals })) draw()
      })
      body.append(h('div', { class: 'card collab-QuickBar' },
        h('div', { class: 'perm-row', style: 'border:0;padding:0' },
          h('span', { style: 'font-weight:600;color:var(--text-primary)' }, '当前审批策略'),
          modeSel,
        ),
        h('div', { class: 'hint', style: 'margin-top:6px' },
          mode === 'novabot_auto'
            ? '已开启 Novabot 自动审批：只要发送者通过权限模块的 cap 校验且未越出沙箱，命令、Staging 合并与出站文件将自动批准放行。'
            : '所有权限基础仍以「权限与审批」中的档位 cap 为唯一准绳。'),
      ))

      const pending = res.pending || []
      const pendingCard = h('div', { class: 'card' },
        h('div', { class: 'wb-card-head' },
          h('div', { class: 'card-title', style: 'margin:0' }, '待审批请求',
            h('span', { class: 'badge' }, `${pending.length} 项`)),
          h('button', { class: 'btn btn-ghost btn-sm', onclick: draw }, '刷新'),
        ),
      )
      if (!pending.length) {
        pendingCard.append(h('div', { class: 'wb-empty' }, '当前没有挂起的审批请求。'))
      } else {
        for (const item of pending) {
          const changes = item.detail?.changes || null
          const diffBox = changes ? h('div', { class: 'staging-diff-summary' },
            ...(changes.added || []).map(f => h('span', { class: 'tag ok' }, `+ ${f}`)),
            ...(changes.modified || []).map(f => h('span', { class: 'tag accent' }, `~ ${f}`)),
            ...(changes.deleted || []).map(f => h('span', { class: 'tag err' }, `- ${f}`)),
          ) : null
          pendingCard.append(h('div', { class: 'approval-item' },
            h('div', { class: 'approval-item-head' },
              h('span', { class: 'tag warn' }, item.kind === 'file_send' ? '外发文件' : 'Staging 文件变更'),
              h('span', { class: 'mono-id' }, `#${item.id}`),
              h('span', { class: 'wb-time', style: 'margin-left:auto' }, fmtTime(item.created_at)),
            ),
            h('div', { class: 'approval-item-title' }, item.title),
            h('div', { class: 'approval-item-meta' }, `会话：${item.chat_id || '—'} · 发送者：${item.sender_qq || '—'}`),
            diffBox,
            h('div', { class: 'approval-item-actions' },
              h('button', {
                class: 'btn btn-primary btn-sm',
                onclick: async () => {
                  const r = await api(`/api/collab/approvals/${item.id}/decide`, {
                    method: 'POST',
                    body: { approve: true, kind: item.kind, account_id: item.account_id || currentAccount },
                  })
                  if (!r.ok) return toast(r.error || '批准失败', 'err')
                  toast('已批准并执行', 'ok')
                  refreshCollabTopbar()
                  draw()
                },
              }, '批准执行'),
              h('button', {
                class: 'btn btn-ghost btn-sm',
                onclick: async () => {
                  const r = await api(`/api/collab/approvals/${item.id}/decide`, {
                    method: 'POST',
                    body: { approve: false, kind: item.kind, account_id: item.account_id || currentAccount },
                  })
                  if (!r.ok) return toast(r.error || '操作失败', 'err')
                  toast('已拒绝并清理', 'ok')
                  refreshCollabTopbar()
                  draw()
                },
              }, '拒绝丢弃'),
            ),
          ))
        }
      }
      body.append(pendingCard)

      const history = res.history || []
      if (history.length) {
        const histCard = h('div', { class: 'card' },
          h('div', { class: 'card-title' }, '最近已处理的变更快照'))
        for (const hItem of history.slice(0, 10)) {
          const canRollback = hItem.kind === 'staging_merge' && hItem.status === 'approved' && hItem.detail?.backup_dir
          histCard.append(h('div', { class: 'wb-row' },
            h('div', { class: 'wb-row-main' },
              h('div', { class: 'wb-row-title' }, hItem.title, ' ',
                h('span', { class: 'tag ' + (hItem.status === 'approved' ? 'ok' : '') }, hItem.status)),
              h('div', { class: 'wb-row-sub' }, `#${hItem.id} · 决策来源：${hItem.decision_by || '—'} · ${fmtTime(hItem.updated_at)}`)),
            canRollback ? h('button', {
              class: 'btn btn-ghost btn-sm',
              onclick: async () => {
                if (!confirm(`确定回滚 #${hItem.id} 的工作区文件改动吗？`)) return
                const r = await api(`/api/collab/approvals/${hItem.id}/rollback`, { method: 'POST', body: {} })
                if (!r.ok) return toast(r.error || '回滚失败', 'err')
                toast(`已回滚 ${r.restored || 0} 个文件`, 'ok')
                draw()
              },
            }, '一键回滚') : null,
          ))
        }
        body.append(histCard)
      }

      const audit = res.audit || []
      const auditCard = h('div', { class: 'card' },
        h('div', { class: 'card-title' }, '联动与权限审计日志'))
      if (!audit.length) {
        auditCard.append(h('div', { class: 'wb-empty' }, '暂无审计记录'))
      } else {
        for (const a of audit.slice(0, 15)) {
          auditCard.append(h('div', { class: 'wb-row' },
            h('div', { class: 'wb-row-main' },
              h('div', { class: 'wb-row-title' },
                h('span', { class: 'tag ' + (a.status === 'ok' || a.status === 'approved' ? 'ok' : 'warn') }, a.action || a.route),
                ' ', a.detail || ''),
              h('div', { class: 'wb-row-sub' }, `${a.chat_id || '—'} · QQ ${a.sender_qq || '—'} · 档位 ${a.profile || '—'} · ${fmtTime(a.created_at)}`)),
          ))
        }
      }
      body.append(auditCard)
    }
    await draw()
  })
}

/* ---------- 2. 权限能力包模拟 & 面板干跑试聊抽屉 ---------- */
function openSimulatorDrawer(presetQq = '', presetChat = '') {
  activeDrawer = 'simulator'
  openSideDrawer('权限能力包模拟 & 三场景链路试聊', `实时检验 PermissionService 唯一权限与三场景模型/联动分流 · ${accountLabel()}`, async (body) => {
    const valsResp = await api('/api/settings/values' + accQuery()).catch(() => ({ values: {} }))
    const ownerQq = String((valsResp.values || {})['security.owner_qq'] || '')
    const qqInput = h('input', { type: 'text', value: presetQq || ownerQq || '10001', placeholder: '发送者 QQ 号' })
    const chatTypeSel = h('select', {},
      h('option', { value: 'private' }, '私聊会话 (private:)'),
      h('option', { value: 'group', selected: presetChat.startsWith('group:') || null }, '群聊会话 (group:)'),
    )
    const groupInput = h('input', {
      type: 'text',
      value: presetChat.startsWith('group:') ? presetChat.slice(6) : '10000',
      placeholder: '群号（群聊时用）',
    })
    const msgInput = h('textarea', {
      placeholder: '输入一句测试消息（点「仅模拟权限与路由」秒出结果；点「干跑试聊」真实调一次模型但不发到 QQ）',
      style: 'min-height:66px',
    })
    msgInput.value = '帮我看看现在工作区里有什么，顺便打个招呼'
    const resultBox = h('div', { style: 'display:flex;flex-direction:column;gap:10px;margin-top:12px' })

    const runSim = async (executeLlm = false) => {
      const sender = qqInput.value.trim() || '10001'
      const cid = chatTypeSel.value === 'group'
        ? `group:${groupInput.value.trim() || '10000'}`
        : `private:${sender}`
      resultBox.innerHTML = ''
      resultBox.append(h('div', { class: 'card' },
        h('div', { class: 'muted' }, executeLlm ? '正在干跑调用模型（不发 QQ、不污染记忆）…' : '正在计算本轮能力包与三场景模型…')))
      try {
        const r = await api('/api/collab/dry_chat', {
          method: 'POST',
          body: {
            account_id: currentAccount,
            sender_qq: sender,
            chat_id: cid,
            text: msgInput.value.trim() || '你好',
            execute_llm: executeLlm,
          },
        })
        resultBox.innerHTML = ''
        const perm = r.permission || {}
        const plan = r.plan || {}
        const tk = plan.takeover || {}
        const routeName = plan.route === 'antigravity'
          ? '🚀 纯反重力主底座（独立模式，不依赖 DSH）'
          : (plan.route === 'dsh'
            ? '🛠️ 常规纯 DSH（100% 依赖 DSH）'
            : (plan.route === 'reply_only' ? '✨ DSH 主跑 + 反重力仅润色终稿' : '🌟 DSH 底座 + 反重力按勾选替代'))

        resultBox.append(h('div', { class: 'card' },
          h('div', { class: 'card-title' }, '① 权限档与三场景路由判定结果',
            h('span', { class: 'tag ok' }, `${perm.profile_name || perm.profile} (${perm.profile})`)),
          h('div', { class: 'sim-reason' }, perm.reason || ''),
          h('dl', { class: 'kv-grid', style: 'margin-top:10px' },
            h('dt', {}, '命中场景'), h('dd', {}, plan.scene === 'owner_private' ? '👑 主人私聊' : (plan.scene === 'other_private' ? '💬 其他人私聊' : '👥 群聊')),
            h('dt', {}, '实际运行链路'), h('dd', {}, h('b', {}, routeName)),
            h('dt', {}, '生效 DSH 模型'), h('dd', {}, plan.route === 'antigravity' ? '本轮不调用 DSH（纯反重力主底座）' : `${plan.dsh_model || 'deepseek-flash'} · 强度 ${plan.dsh_effort || 'low'}`),
            h('dt', {}, '生效反重力模型'), h('dd', {}, plan.route === 'dsh' ? '本轮不调用反重力' : `${plan.antigravity_model || 'gemini-4-neon'} · 强度 ${plan.antigravity_effort || 'low'}`),
            h('dt', {}, '反重力工作目录姿态'), h('dd', {},
              perm.workspace_mode === 'staging_rw' ? '📝 Staging 暂存隔离可写'
                : (perm.workspace_mode === 'readonly' ? '📖 真实工作区只读挂载' : '🔒 空目录物理隔离（零项目文件暴露）')),
            h('dt', {}, '反重力本轮接管项'), h('dd', {},
              plan.route === 'antigravity'
                ? '独立主底座全权执行（受权限档 caps 约束）'
                : (Object.entries({ '主对话思考': tk.brain, '最终回复': tk.reply, '读文件': tk.read, '写Staging': tk.write, '联网检索': tk.web })
                  .filter(([, v]) => v).map(([k]) => k).join('、') || '无（全部由常规 DSH 原生执行）')),
            h('dt', {}, '允许的能力 (caps)'), h('dd', {}, (perm.allowed_labels || []).join('、') || '无'),
          ),
          h('details', { class: 'whitelist-details', style: 'margin-top:10px' },
            h('summary', {}, '查看下发给引擎的完整能力包 JSON'),
            h('pre', { class: 'mcp-code', style: 'margin-top:6px' }, JSON.stringify({
              actor: perm.actor, account_id: perm.account_id, chat_id: perm.chat_id,
              profile: perm.profile, caps: perm.caps, takeover: plan.takeover, approval: plan.approval,
            }, null, 2))),
        ))

        if (executeLlm) {
          resultBox.append(h('div', { class: 'card' },
            h('div', { class: 'card-title' }, '② 干跑试聊输出',
              r.ms ? h('span', { class: 'badge' }, `${r.ms} ms`) : null),
            r.error ? h('div', { class: 'song-error' }, `调用报错：${r.error}`) : null,
            r.reply ? h('div', { class: 'sim-bubbles' },
              ...(r.parts?.length ? r.parts : [r.reply]).map((p, idx) =>
                h('div', { class: 'sim-bubble' },
                  h('span', { class: 'sim-bubble-idx' }, `第 ${idx + 1} 条`), p)))
              : (!r.error ? h('div', { class: 'muted' }, '未返回内容') : null),
          ))
        }
      } catch (e) {
        resultBox.innerHTML = ''
        resultBox.append(h('div', { class: 'card' }, h('div', { class: 'song-error' }, e.message)))
      }
    }

    const quickFill = h('div', { style: 'display:flex;gap:6px;flex-wrap:wrap;margin-bottom:8px' },
      ownerQq ? h('button', {
        class: 'btn btn-ghost btn-sm',
        onclick: () => { qqInput.value = ownerQq; chatTypeSel.value = 'private'; runSim(false) },
      }, '模拟主人私聊') : null,
      h('button', {
        class: 'btn btn-ghost btn-sm',
        onclick: () => { qqInput.value = '66666666'; chatTypeSel.value = 'private'; runSim(false) },
      }, '模拟其他人私聊'),
      h('button', {
        class: 'btn btn-ghost btn-sm',
        onclick: () => { qqInput.value = '88888888'; chatTypeSel.value = 'group'; runSim(false) },
      }, '模拟普通群友'),
    )

    body.innerHTML = ''
    body.append(
      h('div', { class: 'card' },
        h('div', { class: 'card-title' }, '模拟输入条件'),
        quickFill,
        h('div', { class: 'form-grid' },
          h('div', { class: 'form-row' }, h('label', {}, '发送者 QQ'), qqInput),
          h('div', { class: 'form-row' }, h('label', {}, '聊天类型'), chatTypeSel),
        ),
        h('div', { class: 'form-row' }, h('label', {}, '群号（群聊场景生效）'), groupInput),
        h('div', { class: 'form-row' }, h('label', {}, '试聊文本'), msgInput),
        h('div', { style: 'display:flex;gap:8px;flex-wrap:wrap' },
          h('button', { class: 'btn btn-secondary', onclick: () => runSim(false) }, '仅模拟权限与路由'),
          h('button', { class: 'btn btn-primary', onclick: () => runSim(true) }, '发送干跑试聊（不发 QQ）'),
        ),
      ),
      resultBox,
    )
    await runSim(false)
  })
}

/* ---------- 3. Ctrl+K 全局命令与参数快速搜索弹窗 ---------- */
const GROUP_TO_ROUTE = {
  '模型': ['platform', 'engines'],
  '平台': ['platform', 'bridges'],
  '联动': ['platform', 'scenes'],
  '回复': ['chat', 'reply'],
  '输出': ['chat', 'truth'],
  '真实': ['chat', 'truth'],
  '行为': ['chat', 'behavior'],
  '表情': ['chat', 'stickers'],
  '工具': ['chat', 'stickers'],
  '聊天': ['permissions', 'whitelist'],
  '隐私': ['permissions', 'privacy'],
  '安全': ['permissions', 'approval'],
  '人格': ['persona', 'cards'],
  '关系': ['persona', 'relations'],
  '生活': ['persona', 'life'],
  '语音': ['voice', 'tts'],
  '媒体': ['voice', 'media'],
  '记忆': ['memory', 'config'],
  '向量': ['memory', 'config'],
  '接入': ['gateway', 'accounts'],
  '模块': ['gateway', 'modules'],
  '文件': ['gateway', 'modules'],
  '界面': ['settings', 'system'],
  '调试': ['settings', 'system'],
}

async function openCommandPalette() {
  if ($('#cmdk-mask')) {
    $('#cmdk-input')?.focus()
    return
  }
  let schemaGroups = []
  try {
    const s = await api('/api/settings/schema')
    schemaGroups = s.groups || []
  } catch {}

  const items = []
  for (const p of (typeof PAGES !== 'undefined' ? PAGES : [])) {
    items.push({
      kind: '页面',
      title: p.name,
      sub: p.desc || `打开「${p.name}」页面`,
      run: () => go(p.id),
    })
  }
  items.push(
    { kind: '快捷工具', title: '打开待审批与审计抽屉', sub: '批准/拒绝文件外发与工作区 Staging 合并', run: () => openApprovalsDrawer() },
    { kind: '快捷工具', title: '打开权限能力包模拟与干跑试聊', sub: '输入 QQ 号即时计算本轮 caps 与三场景路由', run: () => openSimulatorDrawer() },
  )
  for (const g of schemaGroups) {
    for (const param of (g.params || [])) {
      items.push({
        kind: `参数 · ${g.name}`,
        title: param.label,
        sub: `${param.key} · ${param.desc || ''}`,
        run: () => {
          const mapped = GROUP_TO_ROUTE[g.name]
          if (mapped && mapped[0] !== 'settings') {
            go(mapped[0], mapped[1])
            return
          }
          go('settings', 'expert')
          setTimeout(() => {
            const inp = $('#expert-search-input')
            if (inp) { inp.value = param.label; inp.dispatchEvent(new Event('input')) }
          }, 180)
        },
      })
    }
  }

  const mask = h('div', { class: 'modal-mask show', id: 'cmdk-mask' })
  const input = h('input', {
    type: 'text',
    id: 'cmdk-input',
    class: 'cmdk-input',
    placeholder: '搜索页面、三场景策略、权限或任意参数…（Esc 关闭，Enter 跳转）',
    autocomplete: 'off',
  })
  const list = h('div', { class: 'cmdk-list' })
  let filtered = items.slice(0, 14)
  let activeIdx = 0

  const close = () => mask.remove()
  const paint = () => {
    list.innerHTML = ''
    if (!filtered.length) {
      list.append(h('div', { class: 'wb-empty' }, '没有匹配的页面或参数'))
      return
    }
    filtered.forEach((it, idx) => {
      const row = h('button', {
        class: 'cmdk-item' + (idx === activeIdx ? ' active' : ''),
        type: 'button',
        onclick: () => { close(); it.run() },
      },
        h('div', { class: 'cmdk-item-main' },
          h('span', { class: 'cmdk-item-title' }, it.title),
          h('span', { class: 'cmdk-item-sub' }, it.sub)),
        h('span', { class: 'tag' }, it.kind),
      )
      list.append(row)
    })
  }
  input.addEventListener('input', () => {
    const q = input.value.trim().toLowerCase()
    filtered = (!q ? items : items.filter(x => `${x.title} ${x.sub} ${x.kind}`.toLowerCase().includes(q))).slice(0, 18)
    activeIdx = 0
    paint()
  })
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Escape') { e.preventDefault(); close() }
    else if (e.key === 'ArrowDown') { e.preventDefault(); activeIdx = Math.min(filtered.length - 1, activeIdx + 1); paint() }
    else if (e.key === 'ArrowUp') { e.preventDefault(); activeIdx = Math.max(0, activeIdx - 1); paint() }
    else if (e.key === 'Enter' && filtered[activeIdx]) { e.preventDefault(); const fn = filtered[activeIdx].run; close(); fn() }
  })
  mask.addEventListener('click', (e) => { if (e.target === mask) close() })
  mask.append(h('div', { class: 'modal cmdk-modal' }, input, list))
  document.body.append(mask)
  paint()
  setTimeout(() => input.focus(), 20)
}

window.addEventListener('keydown', (e) => {
  if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') {
    e.preventDefault()
    openCommandPalette()
  }
})

const TRAE_CHANNEL_PREFIXES = ['traecode/', 'traework/', 'cn-cli/', 'intl-cli/', 'intl-work/']
const isTraeModelId = (id) => TRAE_CHANNEL_PREFIXES.some(p => String(id || '').startsWith(p))
const formatTraeCatalog = (models) => {
  const seen = new Set()
  const out = []
  for (const m of (models || [])) {
    const id = String(m?.id || '').trim()
    if (!id || seen.has(id)) continue
    seen.add(id)
    const label = String(m.label || (m.name && m.name !== id ? `TRAE · ${m.name}` : `TRAE · ${id}`))
    out.push([id, label])
  }
  return out
}

/* ---------- 4. 模型与联动 Tab 1：双底座与默认模型配置 ---------- */
function buildBaseEnginesTab(values, dsh, onRefresh) {
  const curAgentType = String(values['llm.agent_type'] || 'dsh').toLowerCase()
  const isPureAgy = curAgentType === 'antigravity'
  const collabOn = !isPureAgy && Boolean(values['collab.enabled'])
  const curEngineMode = isPureAgy ? 'antigravity' : (collabOn ? 'collab' : 'dsh')

  const curModel = String(values['llm.dsh_model'] || 'deepseek-flash')
  const curProvider = String(values['llm.dsh_provider'] || '')
  let dshTraeProvider = (curProvider === 'trae' || curProvider === 'newapi') ? curProvider : 'newapi'
  let channel = 'native'
  if (curProvider === 'newapi' || curProvider === 'trae' || (!curProvider && isTraeModelId(curModel))) {
    channel = 'trae'
  } else if (curProvider && curProvider !== 'deepseek-account') {
    channel = 'custom'
  }

  const modelSel = h('select', { class: 's-select' })
  let traeCatalog = [...TRAE_DEFAULT_MODELS]
  let dshCustomCatalog = [] // [{ provider, provider_name, id, name }]

  const fillDshModels = () => {
    modelSel.innerHTML = ''
    const cur = String(values['llm.dsh_model'] || '')
    const curP = String(values['llm.dsh_provider'] || '')
    if (channel === 'custom') {
      const list = dshCustomCatalog.map(m => ({
        val: `${m.provider}::${m.id}`,
        label: `[${m.provider_name || m.provider || 'DSH'}] ${m.name || m.id}`,
        selected: m.id === cur && (!curP || m.provider === curP),
      }))
      if (cur && !list.some(x => x.selected)) {
        list.unshift({ val: `${curP}::${cur}`, label: curP ? `[${curP}] ${cur}` : cur, selected: true })
      }
      if (!list.length) {
        modelSel.append(h('option', { value: '::deepseek-flash' }, '未检测到 DSH 自定义 API 模型（可点右上角「刷新模型」）'))
        return
      }
      for (const item of list) {
        modelSel.append(h('option', { value: item.val, selected: item.selected || null }, item.label))
      }
      return
    }
    const list = channel === 'trae' ? [...traeCatalog] : [...DSH_BASE_MODELS]
    if (cur && !list.some(([id]) => id === cur) && ((channel === 'trae') === isTraeModelId(cur))) {
      list.unshift([cur, cur])
    }
    for (const [id, name] of list) {
      modelSel.append(h('option', { value: id, selected: id === cur || null }, name))
    }
  }
  fillDshModels()
  modelSel.addEventListener('change', async () => {
    const raw = modelSel.value
    if (channel === 'custom' && raw.includes('::')) {
      const idx = raw.indexOf('::')
      const prov = raw.slice(0, idx)
      const chosen = raw.slice(idx + 2)
      await saveManyUnified({ 'llm.dsh_model': chosen, 'llm.dsh_provider': prov }, { values, message: `DSH 默认模型已更新 (${prov || 'DSH'} · ${chosen})`, onAfter: onRefresh })
      return
    }
    const prov = channel === 'trae' ? dshTraeProvider : ''
    await saveManyUnified({ 'llm.dsh_model': raw, 'llm.dsh_provider': prov }, { values, message: 'DSH 默认模型已更新', onAfter: onRefresh })
  })

  async function refreshDshCatalog(showToast = false) {
    const [rDsh, rTrae] = await Promise.all([
      api('/api/settings/dsh/models' + accQuery()).catch(() => null),
      api('/api/settings/trae/models' + accQuery()).catch(() => null),
    ])
    if (rDsh?.ok && Array.isArray(rDsh.models)) {
      dshCustomCatalog = rDsh.models.filter(m => m && m.id)
      if (rDsh.trae_provider) dshTraeProvider = String(rDsh.trae_provider)
      const customCount = dshCustomCatalog.filter(m => m.provider).length
      chCustomBtn.textContent = customCount > 0 ? `DSH 已接 API (${customCount})` : 'DSH 全部已接模型'
    }
    if (rTrae?.ok && (rTrae.models || []).length) {
      traeCatalog = formatTraeCatalog(rTrae.models)
      chTraeBtn.textContent = `经 DSH 调用 TRAE (${traeCatalog.length})`
    }
    fillDshModels()
    if (showToast) {
      const tCount = rTrae?.ok ? (rTrae.models || []).length : 0
      toast(`已刷新模型目录（DSH/自定义 ${dshCustomCatalog.length} 个 · TRAE ${tCount} 个）`, 'ok')
    }
  }

  const setActiveChannelPill = (next) => {
    channel = next
    chNativeBtn.classList.toggle('active', next === 'native')
    chCustomBtn.classList.toggle('active', next === 'custom')
    chTraeBtn.classList.toggle('active', next === 'trae')
  }

  const chNativeBtn = h('button', {
    type: 'button',
    class: 'channel-pill' + (channel === 'native' ? ' active' : ''),
    onclick: async () => {
      if (channel === 'native') return
      setActiveChannelPill('native')
      fillDshModels()
      await saveManyUnified({ 'llm.dsh_provider': '', 'llm.dsh_model': modelSel.value || 'deepseek-flash' }, { values, message: '已切换为 DSH 原生通道', onAfter: onRefresh })
    },
  }, 'DSH 原生 DeepSeek')
  const chCustomBtn = h('button', {
    type: 'button',
    class: 'channel-pill' + (channel === 'custom' ? ' active' : ''),
    onclick: async () => {
      setActiveChannelPill('custom')
      if (!dshCustomCatalog.length) await refreshDshCatalog(false)
      fillDshModels()
      const raw = modelSel.value || ''
      if (raw.includes('::')) {
        const idx = raw.indexOf('::')
        await saveManyUnified({ 'llm.dsh_provider': raw.slice(0, idx), 'llm.dsh_model': raw.slice(idx + 2) }, { values, message: '已切换为 DSH 已接自定义 API 模型', onAfter: onRefresh })
      }
    },
  }, 'DSH 全部已接模型')
  const chTraeBtn = h('button', {
    type: 'button',
    class: 'channel-pill' + (channel === 'trae' ? ' active' : ''),
    onclick: async () => {
      if (channel === 'trae') return
      setActiveChannelPill('trae')
      fillDshModels()
      await saveManyUnified({ 'llm.dsh_provider': dshTraeProvider, 'llm.dsh_model': modelSel.value || 'traecode/DeepSeek-V4-Pro' }, { values, message: `已切换为 DSH→TRAE 通道 (${dshTraeProvider})`, onAfter: onRefresh })
    },
  }, '经 DSH 调用 TRAE')

  if (!isPureAgy) {
    setTimeout(() => refreshDshCatalog(false), 40)
  }

  const dshAdvHead = h('div', { class: 'collapse-head', style: 'margin-top:8px' }, icon('chevron'), h('span', {}, 'DSH 端点、自动探测与令牌设置'))
  const dshAdvBody = h('div', { class: 'collapse-body' },
    settingSwitchRow('platform.auto_detect', '自动探测 DSH 插件', '后台定时发现本机 DeepSeek Harness 桥接端口', values, { onAfter: onRefresh }),
    settingSwitchRow('platform.auto_connect', '探测到即自动连接', '健康时自动挂载 DSH 桥接端点', values, { onAfter: onRefresh }),
    settingTextRow('llm.agent_endpoint', 'DSH 桥接地址', '通常由自动探测填入，如 http://127.0.0.1:65062/novabot/api/chat', values, { placeholder: 'http://127.0.0.1:65062/novabot/api/chat', onAfter: onRefresh }),
    settingTextRow('llm.agent_token', 'DSH 鉴权令牌', '未开启鉴权则留空', values, { secret: true, onAfter: onRefresh }),
    settingNumberRow('platform.probe_interval_sec', '探测间隔', '0 表示只在启动和手动点击时探测', values, { min: 0, max: 600, unit: '秒', onAfter: onRefresh }),
  )
  dshAdvHead.addEventListener('click', () => { dshAdvHead.classList.toggle('open'); dshAdvBody.classList.toggle('open') })

  const dshStatusText = isPureAgy ? (dsh.healthy ? '备用在线' : '未启用（纯反重力模式）') : (dsh.status === 'connected' ? '已自动连接' : (dsh.healthy ? '在线' : '离线'))
  const dshCard = h('div', { class: 'card' + (isPureAgy ? ' is-standby' : '') },
    h('div', { class: 'wb-card-head' },
      h('div', {},
        h('div', { class: 'card-title', style: 'margin:0;font-size:14px;color:var(--text-primary);font-weight:650' },
          h('span', { class: 'engine-title-text' }, isPureAgy ? '🛠️ DSH 备用底座' : '🛠️ DSH 主底座（默认核心）'),
          h('span', { class: 'tag ' + (dsh.healthy ? 'ok' : (isPureAgy ? '' : 'warn')) }, dshStatusText)),
        h('div', { class: 'page-desc', style: 'margin-top:3px' }, isPureAgy ? '当前运行在纯反重力独立模式，无需启动 DSH；切回 DSH 或混合联动时才会使用。' : '常规对话、工作区、视觉看图与兜底执行的核心底座。')),
      h('div', { style: 'display:flex;gap:6px;flex-wrap:wrap' },
        h('button', {
          class: 'btn btn-ghost btn-sm',
          onclick: () => refreshDshCatalog(true),
        }, '刷新模型'),
        h('button', {
          class: 'btn btn-ghost btn-sm',
          onclick: async () => {
            await api('/api/platform/detect', { method: 'POST', body: {} })
            await refreshDshCatalog(false)
            toast('已重新探测 DSH 与模型目录', 'ok'); onRefresh()
          },
        }, '重新探测'))),
    settingRow({
      key: 'llm.dsh_provider',
      label: '模型来源通道',
      desc: '可切换 DSH 原生、DSH 内自动检测到的全部自定义 API 提供商，或经 DSH newapi 路由调用 TRAE 模型',
      control: h('div', { class: 'channel-pills' }, chNativeBtn, chCustomBtn, chTraeBtn),
      onAfterReset: onRefresh,
    }),
    settingRow({
      key: 'llm.dsh_model',
      label: 'DSH 默认主模型',
      desc: '未设置单场景覆盖时，所有私聊与群聊默认使用此模型',
      control: modelSel,
      onAfterReset: onRefresh,
    }),
    settingSelectRow('llm.dsh_reasoning_effort', 'DSH 默认思考强度', '未设置单场景覆盖时的推理挡位', [
      ['low', 'Low（快·省额度）'], ['high', 'High（均衡）'], ['max', 'Max（深度思考）'],
    ], values, { onAfter: onRefresh }),
    settingNumberRow('llm.agent_timeout_sec', '单轮最长耗时上限', '超过则取消并返回阶段进度，防止长任务卡死', values, { min: 10, max: 3600, unit: '秒', def: 600, onAfter: onRefresh }),
    dshAdvHead,
    dshAdvBody,
  )

  // 右卡：反重力 Antigravity 底座（支持独立主底座或协同衍生）
  const curAgyModel = String(values['llm.antigravity_model'] || 'gemini-4-neon')
  const agyEffortSel = h('select', { class: 's-select' })
  const agyModelSel = h('select', { class: 's-select' })

  const fillAgyModels = () => {
    const cur = String(values['llm.antigravity_model'] || curAgyModel)
    agyModelSel.innerHTML = ''
    const opts = [...AGY_MODEL_OPTIONS]
    if (cur && !opts.some(([id]) => id === cur)) opts.unshift([cur, cur])
    for (const [id, lbl] of opts) {
      agyModelSel.append(h('option', { value: id, selected: id === cur || null }, lbl))
    }
  }
  const fillAgyEfforts = (family) => {
    const valid = AGY_MODEL_FAMILIES[family] || ['low', 'medium', 'high', 'xhigh']
    const cur = String(values['llm.antigravity_effort'] || valid[0])
    agyEffortSel.innerHTML = ''
    for (const e of valid) {
      agyEffortSel.append(h('option', { value: e, selected: e === cur || null }, e.toUpperCase()))
    }
  }
  fillAgyModels()
  fillAgyEfforts(curAgyModel)

  async function refreshAgyCatalog(force = false) {
    const sep = accQuery() ? '&' : '?'
    const r = await api('/api/settings/antigravity/models' + accQuery() + (force ? `${sep}force=1` : '')).catch(() => null)
    if (r?.ok && r.families && Array.isArray(r.options) && r.options.length) {
      for (const [k, effs] of Object.entries(r.families)) {
        AGY_MODEL_FAMILIES[k] = effs
      }
      const existing = new Set(AGY_MODEL_OPTIONS.map(([id]) => id))
      for (const [id, lbl] of r.options) {
        if (!existing.has(id)) {
          AGY_MODEL_OPTIONS.push([id, lbl])
          existing.add(id)
        }
      }
      fillAgyModels()
      fillAgyEfforts(agyModelSel.value || curAgyModel)
      if (force) {
        toast(`已从 ${r.source === 'agy_cli' ? 'agy models' : '内置预设'} 刷新 ${r.options.length} 个反重力模型族`, 'ok')
      }
    } else if (force) {
      toast('未检测到 agy CLI，继续使用内置模型列表', 'warn')
    }
  }
  setTimeout(() => refreshAgyCatalog(false), 60)
  agyModelSel.addEventListener('change', async () => {
    const fam = agyModelSel.value
    fillAgyEfforts(fam)
    const valid = AGY_MODEL_FAMILIES[fam] || ['low', 'medium', 'high']
    const curEff = String(values['llm.antigravity_effort'] || 'low')
    const patch = { 'llm.antigravity_model': fam }
    if (!valid.includes(curEff)) patch['llm.antigravity_effort'] = valid[0]
    await saveManyUnified(patch, { values, message: '反重力默认模型已更新', onAfter: onRefresh })
  })
  agyEffortSel.addEventListener('change', () => saveSettingUnified('llm.antigravity_effort', agyEffortSel.value, { values, onAfter: onRefresh }))

  const agyAdvHead = h('div', { class: 'collapse-head', style: 'margin-top:8px' }, icon('chevron'), h('span', {}, '反重力 CLI 路径、代理与沙箱目录'))
  const agyAdvBody = h('div', { class: 'collapse-body' },
    settingSwitchRow('collab.isolated_data_dir', '使用独立数据目录（novabot-agy）', '避免机器人会话刷屏你的桌面 Antigravity IDE 侧栏及 SQLite 锁竞争', values, { def: true, onAfter: onRefresh }),
    settingTextRow('llm.antigravity_command', 'agy CLI 路径', 'Antigravity 命令行程序绝对路径', values, { placeholder: '%USERPROFILE%\\.gemini\\bin\\agy.exe', onAfter: onRefresh }),
    settingTextRow('llm.antigravity_proxy', '网络代理', 'agy 访问模型所用代理；留空继承系统环境变量', values, { placeholder: 'http://127.0.0.1:10808', onAfter: onRefresh }),
    settingNumberRow('llm.antigravity_timeout_sec', '单轮超时', '超时后若开启回退则自动转交 DSH', values, { min: 10, max: 1800, unit: '秒', def: 180, onAfter: onRefresh }),
  )
  agyAdvHead.addEventListener('click', () => { agyAdvHead.classList.toggle('open'); agyAdvBody.classList.toggle('open') })

  const agyCard = h('div', { class: 'card' + ((collabOn || isPureAgy) ? ' collab-hero-card' : '') },
    h('div', { class: 'wb-card-head' },
      h('div', {},
        h('div', { class: 'card-title', style: 'margin:0;font-size:14px;color:var(--text-primary);font-weight:650' },
          h('span', { class: 'engine-title-text' }, isPureAgy ? '🚀 反重力主底座（独立模式）' : '🌟 反重力引擎'),
          h('span', { class: 'tag ' + ((collabOn || isPureAgy) ? 'ok' : '') },
            isPureAgy ? '独立主底座运行中' : (collabOn ? '协同联动已开启' : '未启用（走纯 DSH）'))),
        h('div', { class: 'page-desc', style: 'margin-top:3px' },
          isPureAgy
            ? '完全不依赖 DSH；完整保留群管、白名单、表情/贴表情、好感度、文件收发与权限，按 Bot 绑定反重力工作区。'
            : '既可在上方切换为独立主底座，也可开启衍生联动在三场景矩阵中按需混用。')),
      h('button', {
        class: 'btn btn-ghost btn-sm',
        onclick: () => refreshAgyCatalog(true),
      }, '刷新模型')),
    !isPureAgy ? settingSwitchRow('collab.enabled', '启用反重力衍生联动（总开关）', '关闭时 100% 沿用常规 DSH，完全不触发反重力调用', values, {
      def: false,
      onAfter: async (r) => {
        if (r && r.value === false) await saveSettingUnified('llm.antigravity_reply_enabled', false, { values })
        onRefresh()
      },
    }) : null,
    !isPureAgy ? settingSwitchRow('collab.fallback_to_dsh', '异常或超时自动回退 DSH', '反重力配额受限或代理波动时，无缝回退常规 DSH 确保不漏回', values, { def: true, onAfter: onRefresh }) : null,
    settingRow({
      key: 'llm.antigravity_model',
      label: '反重力默认模型族',
      desc: '各场景未单独指定反重力模型时默认使用',
      control: agyModelSel,
      onAfterReset: onRefresh,
    }),
    settingRow({
      key: 'llm.antigravity_effort',
      label: '反重力默认思考强度',
      desc: '各场景未单独指定反重力挡位时默认使用',
      control: agyEffortSel,
      onAfterReset: onRefresh,
    }),
    agyAdvHead,
    agyAdvBody,
  )

  const modeChoices = [
    {
      id: 'dsh',
      title: '🛠️ 纯 DSH 主底座',
      desc: '轻量直连快模型（如 DeepSeek Flash），不触发反重力调用。',
      patch: {
        'llm.agent_enabled': true,
        'llm.agent_type': 'dsh',
        'collab.enabled': false,
        'llm.antigravity_reply_enabled': false,
      },
      msg: '已切换为纯 DSH 主底座',
    },
    {
      id: 'antigravity',
      title: '🚀 纯反重力主底座（独立）',
      desc: '完全不依赖 DSH！完整保留群管/白名单/表情/贴表情/好感/文件收发/权限，按 Bot 在反重力左侧建工作区，常驻流式零冷启动。',
      patch: {
        'llm.agent_enabled': true,
        'llm.agent_type': 'antigravity',
        'collab.enabled': false,
        'llm.antigravity_reply_enabled': false,
        'collab.isolated_data_dir': false,
        'llm.antigravity_app_data_dir': 'antigravity',
      },
      msg: '已切换为纯反重力主底座（独立模式，无需重启实时生效）',
    },
    {
      id: 'collab',
      title: '⚡ DSH × 反重力协同混用',
      desc: '常规走 DSH，在「功能接管」与「三场景矩阵」中按需由反重力接管。',
      patch: {
        'llm.agent_enabled': true,
        'llm.agent_type': 'dsh',
        'collab.enabled': true,
      },
      msg: '已切换为 DSH × 反重力协同混用模式',
    },
  ]
  const modeCard = h('div', { class: 'card', style: 'margin-bottom:14px' },
    h('div', { class: 'wb-card-head', style: 'margin-bottom:10px' },
      h('div', {},
        h('div', { class: 'card-title', style: 'margin:0;font-size:14px;color:var(--text-primary);font-weight:650' }, '🎯 主底座模式选择'),
        h('div', { class: 'page-desc', style: 'margin-top:3px' }, '群管、白名单、表情收发、贴表情、好感度、文件收发与权限均由 Novabot 核心统一提供，切到任意底座 100% 原样可用。'))),
    h('div', { class: 'mode-choice-grid' },
      ...modeChoices.map(mc => h('button', {
        type: 'button',
        class: 'mode-choice-card' + (curEngineMode === mc.id ? ' active' : ''),
        onclick: async () => {
          if (curEngineMode === mc.id) return
          await saveManyUnified(mc.patch, { values, message: mc.msg, onAfter: onRefresh })
        },
      },
        h('div', { class: 'mode-choice-title' },
          h('span', {}, mc.title),
          curEngineMode === mc.id ? h('span', { class: 'tag ok' }, '当前') : null),
        h('div', { class: 'mode-choice-desc' }, mc.desc)))))

  return h('div', {}, modeCard, h('div', { class: 'engine-split' }, dshCard, agyCard))
}

/* ---------- 5. 模型与联动 Tab 2：反重力功能替代勾选矩阵 ---------- */
function buildTakeoverTab(values, onRefresh) {
  const isPureAgy = String(values['llm.agent_type'] || 'dsh').toLowerCase() === 'antigravity'
  const collabOn = !isPureAgy && Boolean(values['collab.enabled'])
  if (isPureAgy) {
    return h('div', { class: 'card collab-hero-card' },
      h('div', { class: 'wb-card-head' },
        h('div', {},
          h('div', { class: 'card-title', style: 'margin:0;font-size:14px;color:var(--text-primary);font-weight:650' },
            '🚀 当前已处于「纯反重力独立主底座」模式',
            h('span', { class: 'tag ok' }, '无需配置 DSH 功能替代')),
          h('div', { class: 'page-desc', style: 'margin-top:3px' },
            '所有私聊与群聊会话均直接由反重力（Antigravity）主底座处理，不依赖 DSH，因此本页的「DSH × 反重力部分替代勾选」不再生效。'))),
      h('div', { class: 'collab-base-banner', style: 'margin-top:10px' },
        h('b', {}, '提示：'),
        '如需为「主人私聊 / 其他人私聊 / 群聊」分别指定反重力模型、思考强度或会话窗口，请直接前往「③ 三场景分布策略表」；如需改为 DSH 与反重力混用，可点击下方按钮切回协同模式。'),
      h('div', { style: 'margin-top:12px;display:flex;gap:8px;flex-wrap:wrap' },
        h('button', {
          class: 'btn btn-primary btn-sm',
          onclick: () => { platformActiveTab = 'scenes'; onRefresh() },
        }, '前往「③ 三场景分布策略表」'),
        h('button', {
          class: 'btn btn-ghost btn-sm',
          onclick: () => saveManyUnified({
            'llm.agent_enabled': true,
            'llm.agent_type': 'dsh',
            'collab.enabled': true,
          }, { values, message: '已切换为 DSH × 反重力协同混用模式', onAfter: onRefresh }),
        }, '切换为 DSH × 反重力协同混用')),
    )
  }
  const TAKEOVER_ITEMS = [
    {
      key: 'collab.takeover_reply',
      title: '① 替代最终回复生成（人设语气润色）',
      desc: 'DSH 照常处理会话、记忆与工具，最后一步交给反重力按人格卡生成自然回复。',
      capTag: '基础聊天可用',
    },
    {
      key: 'collab.takeover_brain',
      title: '② 替代主对话思考与规划（主 Agent 接管）',
      desc: '反重力直接作为本轮主脑推理对话，需要环境动作时按需回调 DSH / Novabot（勾选后自动包含①，不跑两遍模型）。',
      capTag: '动态票据鉴权',
    },
    {
      key: 'collab.takeover_read',
      title: '③ 替代工作区文件读取（长上下文分析）',
      desc: '发挥大上下文读取当前 Bot 工作区代码与文档；未勾选则读文件仍完全走 DSH。',
      capTag: '硬约束：caps.read = true',
    },
    {
      key: 'collab.takeover_write',
      title: '④ 替代工作区文件新建与修改（Staging 暂存）',
      desc: '反重力只写 .novabot-staging 隔离暂存区，回合结束校验越界与删除权限后再合并回工作区。',
      capTag: '硬约束：caps.write / caps.delete',
    },
    {
      key: 'collab.takeover_web',
      title: '⑤ 替代联网搜索（实时网页检索）',
      desc: '允许反重力执行实时联网查询；不勾选时由 PreToolUse Hook 拦截联网，继续走 DSH 搜索。',
      capTag: '硬约束：caps.web = true',
    },
  ]

  const takeoverGrid = h('div', { class: 'takeover-grid' })
  for (const item of TAKEOVER_ITEMS) {
    const checked = Boolean(values[item.key])
    const sw = h('div', { class: 'switch' + (checked ? ' on' : '') })
    const cardEl = h('div', { class: 'takeover-card' + (checked ? ' active' : '') + (!collabOn ? ' is-disabled' : '') })
    const toggle = async () => {
      if (!collabOn) return toast('请先在「底座与模型连接」或下方一键预设开启反重力衍生联动', '')
      const nv = !sw.classList.contains('on')
      sw.classList.toggle('on', nv)
      cardEl.classList.toggle('active', nv)
      if (!await saveSettingUnified(item.key, nv, { values, onAfter: onRefresh })) {
        sw.classList.toggle('on', !nv)
        cardEl.classList.toggle('active', !nv)
      }
    }
    cardEl.addEventListener('click', (e) => { if (!e.target.closest('a,select,input,button')) toggle() })
    cardEl.append(
      h('div', { class: 'takeover-card-head' },
        h('div', { class: 'takeover-card-title' }, item.title, ' ', renderScopeBadgeForKey(item.key, item.title, onRefresh)),
        sw),
      h('div', { class: 'takeover-card-desc' }, item.desc),
      h('div', { class: 'takeover-card-foot' },
        h('span', { class: 'tag accent' }, item.capTag),
        h('span', { class: 'muted', style: 'font-size:11px' }, checked ? '由反重力接管' : '保持常规 DSH')))
    takeoverGrid.append(cardEl)
  }

  const presetRow = h('div', { class: 'collab-presets' },
    h('span', { class: 'muted', style: 'font-size:11.5px' }, '一键预设：'),
    h('button', {
      class: 'btn btn-ghost btn-sm',
      onclick: () => saveManyUnified({
        'collab.enabled': true, 'llm.antigravity_reply_enabled': true,
        'collab.takeover_reply': true, 'collab.takeover_brain': false,
        'collab.takeover_read': false, 'collab.takeover_write': false, 'collab.takeover_web': false,
      }, { values, onAfter: onRefresh }),
    }, '✨ 仅接管最终回复'),
    h('button', {
      class: 'btn btn-ghost btn-sm',
      onclick: () => saveManyUnified({
        'collab.enabled': true,
        'collab.takeover_reply': true, 'collab.takeover_brain': true,
        'collab.takeover_read': true, 'collab.takeover_write': false, 'collab.takeover_web': true,
      }, { values, onAfter: onRefresh }),
    }, '📖 主对话 + 读文件分析'),
    h('button', {
      class: 'btn btn-ghost btn-sm',
      onclick: () => saveManyUnified({
        'collab.enabled': true,
        'collab.takeover_reply': true, 'collab.takeover_brain': true,
        'collab.takeover_read': true, 'collab.takeover_write': true, 'collab.takeover_web': true,
      }, { values, onAfter: onRefresh }),
    }, '🛠️ 完整 Staging 代码协作'),
    h('button', {
      class: 'btn btn-ghost btn-sm',
      onclick: () => saveManyUnified({
        'collab.enabled': false, 'llm.antigravity_reply_enabled': false,
      }, { values, onAfter: onRefresh }),
    }, '↩ 全部交回常规 DSH'),
  )

  return h('div', { class: 'card' },
    h('div', { class: 'wb-card-head' },
      h('div', {},
        h('div', { class: 'card-title', style: 'margin:0;font-size:14px;color:var(--text-primary);font-weight:650' },
          '反重力功能替代矩阵',
          h('span', { class: 'tag ' + (collabOn ? 'ok' : '') }, collabOn ? '联动已开启' : '未启用（点击预设可一键开启）')),
        h('div', { class: 'page-desc', style: 'margin-top:3px' }, '仅在三场景策略中选为「DSH + 反重力按勾选替代」的场景按以下勾选生效；所有文件与联网能力均受权限档 cap 硬约束。'))),
    presetRow,
    h('div', { style: 'margin-top:10px' }, takeoverGrid),
    h('div', { class: 'collab-base-banner' },
      h('b', {}, '始终保留在 DSH + Novabot 底座：'),
      '图片/视频视觉识别、受控终端命令执行（DSH Shell）、QQ 群管/白名单/表情包/文件收发、长期记忆与唯一权限源 PermissionService。'),
  )
}

/* ---------- 6. 模型与联动 Tab 3：完全对称的「三场景六维分布策略表」 ---------- */
function buildSceneStrategyMatrixTab(values, onRefresh) {
  const isPureAgy = String(values['llm.agent_type'] || 'dsh').toLowerCase() === 'antigravity'
  const collabOn = !isPureAgy && Boolean(values['collab.enabled'])
  const baseDshModel = String(values['llm.dsh_model'] || 'deepseek-flash')
  const baseDshEffort = String(values['llm.dsh_reasoning_effort'] || 'low')
  const baseAgyModel = String(values['llm.antigravity_model'] || 'gemini-4-neon')
  const baseAgyEffort = String(values['llm.antigravity_effort'] || 'low')

  const SCENES = [
    {
      id: 'owner_private',
      title: '👑 主人私聊',
      sub: '主人本人发来私聊消息时生效',
      routeKey: 'collab.scene_owner_private',
      dshModelKey: 'llm.owner_private_model',
      dshEffortKey: 'llm.owner_private_reasoning_effort',
      agyModelKey: 'collab.owner_private_agy_model',
      agyEffortKey: 'llm.antigravity_owner_private_effort',
      sessionScope: 'private',
    },
    {
      id: 'other_private',
      title: '💬 其他人私聊',
      sub: '非主人的私聊，受权限档位 cap 约束',
      routeKey: 'collab.scene_other_private',
      dshModelKey: 'llm.other_private_model',
      dshEffortKey: 'llm.other_private_reasoning_effort',
      agyModelKey: 'collab.other_private_agy_model',
      agyEffortKey: 'collab.other_private_agy_effort',
      sessionScope: 'private',
    },
    {
      id: 'group',
      title: '👥 群聊会话',
      sub: isPureAgy ? '群消息，受权限档位 cap 与群会话窗口约束' : '群消息，无读写 cap 时自动走零挂载快车道',
      routeKey: 'collab.scene_group',
      dshModelKey: 'llm.group_model',
      dshEffortKey: 'llm.group_reasoning_effort',
      agyModelKey: 'collab.group_agy_model',
      agyEffortKey: 'collab.group_agy_effort',
      sessionScope: 'group',
    },
  ]

  const normRoute = (raw) => {
    const r = String(raw || 'dsh')
    return r === 'follow' ? 'collab' : r
  }

  const dshModelSelects = []
  const agyModelSelects = []
  const buildDshModelOptions = (extraTrae = [], extraDshCustom = []) => {
    const seen = new Set()
    const all = [['', `跟随默认 (${baseDshModel})`]]
    const pushOpt = (id, label) => {
      if (!id || seen.has(id)) return
      seen.add(id)
      all.push([id, label])
    }
    for (const [id, label] of DSH_BASE_MODELS) pushOpt(id, label)
    for (const [id, label] of (extraTrae.length ? extraTrae : TRAE_DEFAULT_MODELS)) pushOpt(id, label)
    for (const m of extraDshCustom) {
      if (m && m.id && m.provider) {
        pushOpt(m.id, `[${m.provider_name || m.provider}] ${m.name || m.id}`)
      }
    }
    return all
  }

  const formatAgyEffortLabel = (e) => {
    const map = { low: 'Low', medium: 'Medium', high: 'High', xhigh: 'XHigh', neon: 'Neon', carbon: 'Carbon', argon: 'Argon' }
    return map[e] || String(e).toUpperCase()
  }

  const buildAgyEffortOptions = (sceneModelRaw) => {
    const effFamily = String(sceneModelRaw || baseAgyModel || 'gemini-4-neon').trim()
    const valid = AGY_MODEL_FAMILIES[effFamily] || ['low', 'medium', 'high', 'xhigh']
    return [
      ['', `跟随反重力默认 (${formatAgyEffortLabel(baseAgyEffort)})`],
      ...valid.map(e => [e, formatAgyEffortLabel(e)]),
    ]
  }

  const makeMatrixSelect = (key, options, { dimmed = false, note = '', onChanged = null } = {}) => {
    let cur = String(values[key] ?? '')
    if (key.startsWith('collab.scene_') && cur === 'follow') cur = 'collab'
    const opts = [...options]
    if (cur && !opts.some(([v]) => v === cur)) opts.push([cur, cur])
    const sel = h('select', {}, ...opts.map(([v, txt]) => h('option', { value: v, selected: v === cur || null }, txt)))
    const syncTitle = () => {
      const opt = sel.options[sel.selectedIndex]
      sel.title = opt ? opt.textContent : ''
    }
    syncTitle()
    sel.addEventListener('change', async () => {
      syncTitle()
      await saveSettingUnified(key, sel.value, { values, onAfter: onChanged || onRefresh })
    })
    const td = h('td', { class: dimmed ? 'matrix-cell-dim' : '' },
      sel,
      h('div', { style: 'margin-top:5px;display:flex;align-items:center;gap:5px;flex-wrap:wrap' },
        renderScopeBadgeForKey(key, key, onRefresh)),
      note ? h('div', { class: 'matrix-cell-note' }, note) : null)
    return { td, sel }
  }

  const ROUTE_OPTS = [
    ['dsh', '常规纯 DSH'],
    ['reply_only', 'DSH + 反重力仅润色回复'],
    ['collab', 'DSH + 反重力按勾选替代'],
  ]
  const DSH_EFFORT_OPTS = [
    ['', `跟随默认 (${baseDshEffort.toUpperCase()})`],
    ['low', 'Low'],
    ['high', 'High'],
    ['max', 'Max'],
  ]
  const AGY_MODEL_OPTS = [
    ['', `跟随反重力默认 (${baseAgyModel})`],
    ...AGY_MODEL_OPTIONS,
  ]

  const dimCell = (title, sub) => h('td', { class: 'matrix-dim-cell' },
    h('div', { class: 'matrix-dim-title' }, title),
    h('div', { class: 'matrix-dim-sub' }, sub))

  // Row 1: 执行链路（仅非纯反重力模式展示）
  const rowRoute = h('tr', {},
    dimCell('① 执行链路模式', '决定该场景是否启用反重力衍生层'),
    ...SCENES.map(sc => {
      const { td } = makeMatrixSelect(sc.routeKey, ROUTE_OPTS, {
        dimmed: !collabOn,
        note: !collabOn ? '反重力总开关关闭，当前统一走纯 DSH' : '',
        onChanged: onRefresh,
      })
      return td
    }))

  // Row 2: DSH 模型覆盖（仅非纯反重力模式展示）
  const rowDshModel = h('tr', {},
    dimCell('② DSH 模型覆盖', '可为不同场景指定独立主模型'),
    ...SCENES.map(sc => {
      const { td, sel } = makeMatrixSelect(sc.dshModelKey, buildDshModelOptions())
      dshModelSelects.push({ key: sc.dshModelKey, sel })
      return td
    }))

  // Row 3: DSH 思考强度（仅非纯反重力模式展示）
  const rowDshEffort = h('tr', {},
    dimCell('③ DSH 思考强度', 'Low / High / Max 推理挡位'),
    ...SCENES.map(sc => makeMatrixSelect(sc.dshEffortKey, DSH_EFFORT_OPTS).td))

  // Row 4 / ①: 反重力模型覆盖
  const rowAgyModel = h('tr', {},
    dimCell(
      isPureAgy ? '① 反重力模型覆盖' : '④ 反重力模型覆盖',
      isPureAgy ? '为各场景单独指定反重力模型族，留空跟随默认' : '仅该场景启用反重力润色或协作时生效',
    ),
    ...SCENES.map(sc => {
      const active = isPureAgy || (collabOn && normRoute(values[sc.routeKey]) !== 'dsh')
      const { td, sel } = makeMatrixSelect(sc.agyModelKey, AGY_MODEL_OPTS, {
        dimmed: !active,
        note: active ? '' : '当前场景走纯 DSH（不调用反重力）',
        onChanged: onRefresh,
      })
      agyModelSelects.push({ key: sc.agyModelKey, sel })
      return td
    }))

  // Row 5 / ②: 反重力思考强度
  const rowAgyEffort = h('tr', {},
    dimCell(
      isPureAgy ? '② 反重力思考强度' : '⑤ 反重力思考强度',
      isPureAgy ? '按该场景生效模型族自动匹配可用挡位' : '仅该场景启用反重力润色或协作时生效',
    ),
    ...SCENES.map(sc => {
      const active = isPureAgy || (collabOn && normRoute(values[sc.routeKey]) !== 'dsh')
      const effOpts = buildAgyEffortOptions(values[sc.agyModelKey])
      return makeMatrixSelect(sc.agyEffortKey, effOpts, {
        dimmed: !active,
        note: active ? '' : '当前场景走纯 DSH（不调用反重力）',
      }).td
    }))

  // Row 6 / ③: 会话压缩、轮换与上下文条数
  const makeSessionCell = (scope, hintText) => {
    const cKey = `llm.${scope}_session_compact_turns`
    const rKey = `llm.${scope}_session_rotate_turns`
    const mKey = `llm.${scope}_recent_context_messages`
    const mkNum = (k, def, max) => {
      const inp = h('input', { type: 'number', min: '0', max: String(max), value: String(Number(values[k] ?? def)) })
      inp.addEventListener('change', () => saveSettingUnified(k, Math.max(0, Math.min(max, Number(inp.value) || 0)), { values, onAfter: onRefresh }))
      return inp
    }
    return h('td', {},
      h('div', { class: 'matrix-num-pair' },
        h('label', { class: 'matrix-num-item' }, '自动压缩（轮）', mkNum(cKey, scope === 'private' ? 30 : 0, 500)),
        h('label', { class: 'matrix-num-item' }, '自动换会话（轮）', mkNum(rKey, scope === 'private' ? 0 : 20, 1000))),
      h('label', { class: 'matrix-num-item', style: 'margin-top:6px' }, '额外带最近消息（条，0=关）', mkNum(mKey, 10, 40)),
      hintText ? h('div', { class: 'matrix-cell-note' }, hintText) : null)
  }

  const rowSession = h('tr', {},
    dimCell(isPureAgy ? '③ 会话与上下文窗口' : '⑥ 会话与上下文窗口', '自动压缩、换会话轮数与最近聊天条数'),
    makeSessionCell('private', '与「其他人私聊」共用私聊会话轮数策略'),
    makeSessionCell('private', '与「主人私聊」同步修改（私聊统一策略）'),
    makeSessionCell('group', '仅对群聊会话生效，防止长群聊上下文膨胀'))

  // 异步补全 DSH 自定义 API、TRAE 全量模型以及反重力 agy 实时模型到三场景策略表
  setTimeout(async () => {
    const [rDsh, rTrae, rAgy] = await Promise.all([
      isPureAgy ? Promise.resolve(null) : api('/api/settings/dsh/models' + accQuery()).catch(() => null),
      isPureAgy ? Promise.resolve(null) : api('/api/settings/trae/models' + accQuery()).catch(() => null),
      api('/api/settings/antigravity/models' + accQuery()).catch(() => null),
    ])
    if (!isPureAgy && dshModelSelects.length) {
      const traeOpts = (rTrae?.ok && (rTrae.models || []).length) ? formatTraeCatalog(rTrae.models) : []
      const customList = (rDsh?.ok && Array.isArray(rDsh.models)) ? rDsh.models : []
      if (traeOpts.length || customList.length) {
        const opts = buildDshModelOptions(traeOpts, customList)
        for (const { key, sel } of dshModelSelects) {
          const cur = String(values[key] ?? '')
          const full = [...opts]
          if (cur && !full.some(([v]) => v === cur)) full.push([cur, cur])
          sel.innerHTML = ''
          for (const [v, txt] of full) sel.append(h('option', { value: v, selected: v === cur || null }, txt))
          const opt = sel.options[sel.selectedIndex]
          sel.title = opt ? opt.textContent : ''
        }
      }
    }
    if (rAgy?.ok && rAgy.families && Array.isArray(rAgy.options) && rAgy.options.length) {
      for (const [k, effs] of Object.entries(rAgy.families)) AGY_MODEL_FAMILIES[k] = effs
      const existing = new Set(AGY_MODEL_OPTIONS.map(([id]) => id))
      for (const [id, lbl] of rAgy.options) {
        if (!existing.has(id)) {
          AGY_MODEL_OPTIONS.push([id, lbl])
          existing.add(id)
        }
      }
      const nextAgyOpts = [['', `跟随反重力默认 (${baseAgyModel})`], ...AGY_MODEL_OPTIONS]
      for (const { key, sel } of agyModelSelects) {
        const cur = String(values[key] ?? '')
        const full = [...nextAgyOpts]
        if (cur && !full.some(([v]) => v === cur)) full.push([cur, cur])
        sel.innerHTML = ''
        for (const [v, txt] of full) sel.append(h('option', { value: v, selected: v === cur || null }, txt))
        const opt = sel.options[sel.selectedIndex]
        sel.title = opt ? opt.textContent : ''
      }
    }
  }, 60)

  const matrixRows = isPureAgy
    ? [rowAgyModel, rowAgyEffort, rowSession]
    : [rowRoute, rowDshModel, rowDshEffort, rowAgyModel, rowAgyEffort, rowSession]

  const table = h('div', { class: 'matrix-wrap' },
    h('table', { class: 'matrix-table' },
      h('thead', {}, h('tr', {},
        h('th', { class: 'matrix-dim-cell' }, '策略维度', h('span', { class: 'matrix-th-sub' }, isPureAgy ? '纯反重力主底座 · 3 场景对称' : '行维度 · 3 场景完全对称')),
        ...SCENES.map(sc => h('th', {}, sc.title, h('span', { class: 'matrix-th-sub' }, sc.sub))))),
      h('tbody', {}, ...matrixRows)))

  // 通用模型生成参数折叠区
  const genHead = h('div', { class: 'collapse-head', style: 'margin-top:12px' }, icon('chevron'), h('span', {}, '通用生成参数（输出上限 / 温度 / 历史轮数 / 廉价模型）'))
  const genBody = h('div', { class: 'collapse-body' },
    settingNumberRow('llm.max_tokens', '单次输出上限', '太小会说不完，太大会啰嗦', values, { min: 50, max: 8000, unit: 'token', def: 300, onAfter: onRefresh }),
    settingNumberRow('llm.temperature', '采样温度', '越低越稳定，越高越随机', values, { min: 0, max: 2, step: 0.1, def: 1.0, onAfter: onRefresh }),
    settingNumberRow('llm.history_turns', '带几轮历史', '直连 API 模式下的历史轮数', values, { min: 0, max: 50, unit: '轮', def: 8, onAfter: onRefresh }),
    settingNumberRow('llm.timeout_sec', '模型调用超时', '单次 HTTP 模型请求等待上限', values, { min: 10, max: 600, unit: '秒', def: 120, onAfter: onRefresh }),
    settingNumberRow('llm.retry', '失败重试次数', '模型请求出错后的重试次数', values, { min: 0, max: 5, unit: '次', def: 2, onAfter: onRefresh }),
    settingTextRow('llm.cheap', '廉价辅助模型', '用于记忆蒸馏与情绪判断；留空复用主聊天模型', values, { placeholder: '留空使用主模型', onAfter: onRefresh }),
  )
  genHead.addEventListener('click', () => { genHead.classList.toggle('open'); genBody.classList.toggle('open') })

  return h('div', { class: 'card' },
    h('div', { class: 'wb-card-head' },
      h('div', {},
        h('div', { class: 'card-title', style: 'margin:0;font-size:14px;color:var(--text-primary);font-weight:650' },
          isPureAgy ? '三场景反重力分布策略矩阵' : '三场景完全对称分布策略矩阵',
          isPureAgy ? h('span', { class: 'tag ok' }, '🚀 纯反重力主底座') : null),
        h('div', { class: 'page-desc', style: 'margin-top:3px' },
          isPureAgy
            ? `当前为纯反重力（Antigravity）独立主底座，基准默认：${baseAgyModel} (${formatAgyEffortLabel(baseAgyEffort)})。三列可独立覆盖反重力模型、思考强度与会话窗口。`
            : `基准默认：DSH=${baseDshModel} (${baseDshEffort}) · 反重力=${baseAgyModel} (${baseAgyEffort})。三列均可独立覆盖链路、模型、思考强度与会话窗口。`)),
      h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openSimulatorDrawer() }, '🧪 检验三场景生效结果')),
    table,
    isPureAgy ? h('div', { class: 'collab-base-banner', style: 'margin-top:10px' },
      h('b', {}, '纯反重力模式说明：'),
      '当前已隐藏 DSH 专属链路与模型覆写行；切回「纯 DSH」或「DSH × 反重力协同」后自动恢复显示。') : null,
    genHead,
    genBody,
  )
}

/* ---------- 7. 统一操作审批策略卡片（含 Novabot 自动审批，供「权限与审批」中心使用） ---------- */
function buildUnifiedApprovalCard(values, onRefresh) {
  const curMode = String(values['security.approval_mode'] || 'owner_auto')
  const MODES = [
    ['novabot_auto', '⚡ Novabot 自动审批', '凡通过聊天权限档 cap 校验且在工作区安全边界内的动作，由 Novabot 直接自动放行（含 DSH 工具审批、Staging 合并与合规文件外发）'],
    ['owner_auto', '👑 主人自动放行，其他人需审批', '主人本人触发自动秒过；管理员或其他被授予权限的用户触发敏感动作时挂起待批（推荐默认）'],
    ['manual_all', '🛡️ 敏感操作全部手动审批', '无论谁触发受控范围内的动作，一律进入顶栏「待审批抽屉」确认后才执行'],
    ['deny_all_risky', '🔒 无人值守严格拦截', '临时锁死：凡命中受控范围的高危写删、命令与外发文件一律直接安全拒绝'],
  ]

  const modeGrid = h('div', { class: 'approval-mode-grid' })
  for (const [id, title, desc] of MODES) {
    const active = curMode === id
    modeGrid.append(h('button', {
      type: 'button',
      class: 'approval-mode-card' + (active ? ' active' : ''),
      onclick: async () => {
        const patch = { 'security.approval_mode': id }
        if (id === 'novabot_auto') patch['files.require_approval'] = false
        await saveManyUnified(patch, { values, message: '审批策略已更新', onAfter: onRefresh })
      },
    },
      h('div', { class: 'approval-mode-title' },
        title,
        active ? h('span', { class: 'tag ok', style: 'margin-left:auto' }, '当前生效') : null),
      h('div', { class: 'approval-mode-desc' }, desc)))
  }

  const scopes = new Set(Array.isArray(values['security.approval_scopes']) ? values['security.approval_scopes'] : ['shell', 'delete', 'file_send'])
  const SCOPE_OPTS = [
    ['shell', '运行终端命令 (shell)'],
    ['delete', '删除工作区文件 (delete)'],
    ['write', '修改/新建工作区文件 (write / Staging 合并)'],
    ['file_send', '向外发送本地出站文件 (file_send)'],
  ]
  const scopeRow = h('div', { class: 'approval-scopes-row' })
  for (const [id, label] of SCOPE_OPTS) {
    const cb = h('input', { type: 'checkbox' })
    cb.checked = scopes.has(id)
    cb.addEventListener('change', () => {
      if (cb.checked) scopes.add(id); else scopes.delete(id)
      saveSettingUnified('security.approval_scopes', [...scopes], { values, onAfter: onRefresh })
    })
    scopeRow.append(h('label', { class: 'approval-scope-chip' }, cb, h('span', {}, label)))
  }

  return h('div', { class: 'card' },
    h('div', { class: 'wb-card-head' },
      h('div', {},
        h('div', { class: 'card-title', style: 'margin:0;font-size:14px;color:var(--text-primary);font-weight:650' },
          '统一操作审批策略（含 Novabot 自动审批）', ' ',
          renderScopeBadgeForKey('security.approval_mode', '操作审批模式', onRefresh)),
        h('div', { class: 'page-desc', style: 'margin-top:3px' }, '统一管控 DSH 命令审批请求、反重力 Staging 文件合并与文件模块外发审批。')),
      h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openApprovalsDrawer() }, '打开审批与回滚抽屉')),
    modeGrid,
    h('div', { class: 'card-subtitle', style: 'margin:14px 0 6px;font-weight:600;font-size:12px' },
      '纳入审批管控的动作范围 ', renderScopeBadgeForKey('security.approval_scopes', '纳入审批管控的动作', onRefresh)),
    scopeRow,
    settingSwitchRow('security.approval_qq_notify', '待审批时同步推送主人 QQ 私聊通知', '开启后手机 QQ 可直接回复 /approve <编号> 或 /reject <编号> 远程批复', values, { onAfter: onRefresh }),
    settingNumberRow('security.approval_timeout_sec', '审批等待超时', '超时未批复自动按拒绝/回滚处理', values, { min: 15, max: 1800, unit: '秒', def: 120, onAfter: onRefresh }),
  )
}
