/* ============================================================
   B 站模块页
   独立文件：只在「模块」页里插一张卡，点开进自己的页面。
   ============================================================ */

let biliPollTimer = null

function biliStopPoll() {
  if (biliPollTimer) { clearInterval(biliPollTimer); biliPollTimer = null }
}

function biliApiPath(path, accountId) {
  const sep = path.includes('?') ? '&' : '?'
  return accountId ? path + sep + 'account_id=' + encodeURIComponent(accountId) : path
}

function biliCall(path, accountId, opts = {}) {
  return api(biliApiPath(path, accountId), opts)
}

function biliSwitch(checked, onChange, title) {
  const sw = h('div', { class: 'switch' + (checked ? ' on' : ''), title: title || '' })
  sw.addEventListener('click', () => {
    const next = !sw.classList.contains('on')
    sw.classList.toggle('on', next)
    Promise.resolve(onChange(next)).catch(() => sw.classList.toggle('on', !next))
  })
  return sw
}

function biliTag(text, kind) {
  return h('span', { class: 'tag' + (kind ? ' ' + kind : '') }, text)
}

function biliHM(ts) {
  if (!ts) return '—'
  return new Date(ts * 1000).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit' })
}

function biliClock(sec) {
  const s = Math.max(0, Number(sec) || 0)
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`
}

function biliKindName(kind) {
  return ({
    watch: '观看', like: '点赞', comment: '评论', reply: '回复',
    draft: '草稿', error: '错误', check: '检查',
  })[kind] || kind || '动作'
}

/* ---------- 模块卡片 ---------- */

function biliModuleCard(accountId) {
  const tagEl = h('span', { class: 'tag' }, '…')
  const stateEl = h('span', { class: 'module-state' }, '读取中…')
  const sw = h('div', { class: 'switch', title: '点击启用 B 站模块' })

  const refresh = async () => {
    const st = await biliCall('/api/modules/bili/status', accountId).catch(() => null)
    if (!st || st.ok === false) {
      tagEl.textContent = '不可用'
      tagEl.className = 'tag warn'
      stateEl.textContent = (st && st.error) || '模块没起来'
      return
    }
    sw.classList.toggle('on', !!st.enabled)
    const logged = !!st.logged_in
    tagEl.textContent = !st.enabled ? '关闭' : (logged ? '已登录' : '待登录')
    tagEl.className = 'tag' + (st.enabled && logged ? ' ok' : (st.enabled ? ' warn' : ''))
    const t = st.today || {}
    stateEl.textContent = logged
      ? `@${st.uname || st.mid} · 今日 看${t.watches || 0} 赞${t.likes || 0} 评${t.comments || 0} 回${t.replies || 0}`
      : (st.enabled ? '还没登录 B 站账号' : '默认关闭，打开后才会登录和刷视频')
  }

  sw.addEventListener('click', async () => {
    const next = !sw.classList.contains('on')
    sw.classList.toggle('on', next)
    const r = await api('/api/settings/set', {
      method: 'POST',
      body: { key: 'bili.enabled', value: next, account_id: accountId || '' },
    }).catch(e => ({ ok: false, error: e.message }))
    if (!r.ok) {
      sw.classList.toggle('on', !next)
      return toast(r.error || '保存失败', 'err')
    }
    toast(next ? 'B 站模块已启用' : 'B 站模块已关闭', 'ok')
    refresh()
  })

  const card = h('div', { class: 'module-card' },
    h('div', { class: 'module-card-head' },
      h('div', { class: 'module-icon bili' }, icon('tv')),
      h('div', { class: 'module-title-wrap' },
        h('div', { class: 'module-name' }, 'B 站'),
        h('div', { class: 'module-id' }, 'bili · 刷视频 / 点赞 / 评论')),
      tagEl),
    h('div', { class: 'module-desc' },
      '用它自己的号刷首页、看视频、偶尔点赞、留一条评论，别人回复它时接着聊。默认演练，先看草稿再决定。'),
    h('div', { class: 'module-tags' },
      h('span', { class: 'tag' }, 'B站'),
      h('span', { class: 'tag' }, '点赞'),
      h('span', { class: 'tag' }, '评论'),
      h('span', { class: 'tag' }, '关注动态')),
    h('div', { class: 'module-foot' },
      stateEl,
      h('div', { style: 'display:flex;align-items:center;gap:8px' },
        sw,
        h('button', {
          class: 'btn btn-primary btn-sm',
          onclick: () => renderBiliPage(accountId),
        }, '打开'))),
  )

  refresh()
  return card
}

/* ---------- 页面 ---------- */

const BILI_SECTIONS = [
  { title: '怎么刷', keys: ['bili.dry_run', 'bili.active_hours', 'bili.sessions_per_day', 'bili.feed_sources'] },
  { title: '看什么', keys: ['bili.search_keywords', 'bili.follow_uids', 'bili.watch_min_sec', 'bili.watch_max_sec', 'bili.report_progress'] },
  { title: '互动', keys: ['bili.like_enabled', 'bili.like_rate', 'bili.like_daily_max', 'bili.like_min_interval_sec', 'bili.comment_enabled', 'bili.comment_style', 'bili.comment_daily_max', 'bili.comment_min_interval_sec', 'bili.comment_min_age_sec', 'bili.reply_enabled', 'bili.reply_delay_sec', 'bili.reply_daily_max', 'bili.reply_max_rounds'] },
  { title: '过滤', keys: ['bili.block_tids', 'bili.block_keywords'] },
  { title: '进阶', keys: ['bili.llm_model', 'bili.dsh_model', 'bili.dsh_effort', 'bili.warmup_days', 'bili.retention_days'] },
]

async function renderBiliPage(accountId) {
  biliStopPoll()
  const main = $('#main')
  main.innerHTML = ''
  const wrap = h('div', { class: 'main-inner' })
  main.append(wrap)

  const st = await biliCall('/api/modules/bili/status', accountId)
    .catch(e => ({ ok: false, error: e.message }))
  const settings = await biliCall('/api/modules/bili/settings', accountId)
    .catch(() => ({ ok: false, items: [] }))

  wrap.append(pageHead('B 站', '扫码登录 · 刷视频 · 点赞 · 评论 · 回评论',
    h('button', { class: 'btn btn-ghost btn-sm', onclick: () => { biliStopPoll(); go('modules') } },
      icon('arrow'), '返回模块')))

  if (st.ok === false) {
    wrap.append(h('div', { class: 'song-warning' }, icon('info'),
      h('div', {}, h('b', {}, '模块没起来。'), ' ', st.error || '看服务端日志')))
    return
  }

  wrap.append(biliStatusCard(st, accountId))
  wrap.append(biliLoginCard(st, accountId))
  wrap.append(biliSettingsCard(settings.items || [], accountId))
  if (!st.has_llm) {
    wrap.append(h('div', { class: 'song-warning' }, icon('info'),
      h('div', {}, h('b', {}, '自动评论还差一个模型。'),
        ' 在「进阶」里选 DSH 模型（现在默认 DeepSeek-V4.1-Flash / Low），',
        ' 或配 llm.cheap / 本模块的「写评论用模型」。选好之前不会自动评论；看视频和点赞不受影响。')))
  }
  wrap.append(biliPreviewCard(accountId))
  wrap.append(biliStatsCard(accountId))
  wrap.append(biliActivityCard(st, accountId))
}

/* ---------- 7 天统计 ---------- */

async function biliStatsCard(accountId) {
  const body = h('div', { style: 'margin-top:8px' })
  const card = h('div', { class: 'card', style: 'padding:15px 16px' },
    h('div', { class: 'card-title', style: 'margin:0' }, '最近 7 天'), body)

  const r = await biliCall('/api/modules/bili/stats?days=7', accountId)
    .catch(() => null)
  const days = (r && r.days) || []
  if (!days.length) {
    body.append(h('div', { class: 'muted', style: 'font-size:12px' }, '还没有记录。'))
    return card
  }

  const max = Math.max(1, ...days.map(d => (d.watches || 0) + (d.likes || 0) * 3 + (d.comments || 0) * 5))
  for (const d of days.slice().reverse()) {
    const total = (d.watches || 0) + (d.likes || 0) * 3 + (d.comments || 0) * 5
    const pct = Math.max(2, Math.round(total / max * 100))
    body.append(h('div', {
      style: 'display:flex;align-items:center;gap:8px;padding:3px 0;font-size:11px',
    },
      h('span', { class: 'muted', style: 'flex:0 0 44px' }, String(d.day || '').slice(5)),
      h('div', {
        style: `flex:1;height:6px;border-radius:3px;background:var(--bg-hover);overflow:hidden`,
      }, h('div', {
        style: `width:${pct}%;height:100%;background:var(--accent);border-radius:3px`,
      })),
      h('span', { class: 'muted', style: 'flex:0 0 auto' },
        `看${d.watches || 0} 赞${d.likes || 0} 评${d.comments || 0} 回${d.replies || 0}`)))
  }
  return card
}

/* ---------- 预览下一轮 ---------- */

function biliPreviewCard(accountId) {
  const list = h('div', { style: 'margin-top:10px' })
  const btn = h('button', {
    class: 'btn btn-ghost btn-sm',
    onclick: async () => {
      list.innerHTML = ''
      list.append(h('div', { class: 'muted', style: 'font-size:12px' }, '取推荐中…'))
      const r = await biliCall('/api/modules/bili/feed?limit=8', accountId)
        .catch(e => ({ ok: false, error: e.message }))
      list.innerHTML = ''
      if (!r.ok) {
        list.append(h('div', { class: 'muted', style: 'font-size:12px' }, r.error || '取推荐失败'))
        return
      }
      if (!(r.items || []).length) {
        list.append(h('div', { class: 'muted', style: 'font-size:12px' },
          '没有候选：可能都看过了，或来源/屏蔽词太严。'))
        return
      }
      list.append(h('div', { class: 'muted', style: 'font-size:11px;margin-bottom:6px' },
        `候选 ${r.candidates || 0} 条，下一轮大概刷这 ${r.items.length} 条：`))
      for (const v of r.items) {
        list.append(h('div', {
          style: 'display:flex;gap:8px;align-items:baseline;padding:5px 0;border-bottom:1px solid var(--border-subtle)',
        },
          h('span', { class: 'tag', style: 'flex:0 0 auto' }, biliClock(v.duration)),
          h('a', {
            href: 'https://www.bilibili.com/video/' + encodeURIComponent(v.bvid || ''),
            target: '_blank', rel: 'noreferrer',
            style: 'font-size:12px;flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap',
          }, v.title || v.bvid),
          h('span', { class: 'muted', style: 'font-size:11px;flex:0 0 auto' },
            v.up_name || '')))
      }
    },
  }, '预览会刷什么')

  return h('div', { class: 'card', style: 'padding:15px 16px' },
    h('div', { class: 'card-title', style: 'margin:0' }, '下一轮', btn),
    list)
}

function biliStatusCard(st, accountId) {
  const t = st.today || {}
  const limits = st.limits || {}
  const dot = h('div', { class: 'song-status-dot' + (st.logged_in ? ' on' : '') })
  let note = '关闭状态，不发请求'
  if (st.enabled && !st.logged_in) note = '已启用，等登录'
  else if (st.enabled && st.paused) note = '已熔断，稍后自动恢复'
  else if (st.enabled && st.warmup_left_sec > 0) note = `养护期，还要 ${Math.ceil(st.warmup_left_sec / 86400)} 天`
  else if (st.enabled && !st.active_now) note = '不在活跃时段'
  else if (st.enabled) note = st.running ? '正在按节律刷' : '待命'
  const nowSec = Date.now() / 1000
  if (st.enabled && st.next_at && st.next_at > nowSec + 30) {
    note += ' · 下一轮 ' + biliHM(st.next_at)
  }

  const actions = h('div', { class: 'song-status-actions' },
    h('button', {
      class: 'btn btn-ghost btn-sm',
      onclick: async () => {
        const r = await biliCall('/api/modules/bili/run', accountId,
          { method: 'POST', body: {} })
        toast(r.ok ? (r.message || '已触发') : (r.error || '触发失败'), r.ok ? 'ok' : 'err')
      },
    }, '立即刷一轮'),
    st.paused ? h('button', {
      class: 'btn btn-primary btn-sm',
      onclick: async () => {
        const r = await biliCall('/api/modules/bili/pause', accountId,
          { method: 'POST', body: { account_id: accountId || '', minutes: 0 } })
        if (!r.ok) return toast(r.error || '操作失败', 'err')
        toast('已恢复', 'ok'); renderBiliPage(accountId)
      },
    }, '恢复运行') : h('button', {
      class: 'btn btn-ghost btn-sm',
      onclick: async () => {
        const r = await biliCall('/api/modules/bili/pause', accountId,
          { method: 'POST', body: { account_id: accountId || '', minutes: 60 } })
        if (!r.ok) return toast(r.error || '操作失败', 'err')
        toast('暂停 1 小时', 'ok'); renderBiliPage(accountId)
      },
    }, '暂停 1 小时'),
    h('button', {
      class: 'btn btn-ghost btn-sm',
      onclick: () => renderBiliPage(accountId),
    }, '刷新'))

  return h('div', { class: 'card song-status' },
    h('div', { class: 'song-status-main' }, dot,
      h('div', {},
        h('div', { class: 'song-status-title' },
          st.logged_in ? `@${st.uname || st.mid}` : '未登录'),
        h('div', { class: 'muted' },
          `${note} · 今日 看 ${t.watches || 0} · 赞 ${t.likes || 0}/${limits.likes || '—'} · 评 ${t.comments || 0}/${limits.comments || '—'} · 回 ${t.replies || 0}/${limits.replies || '—'}`))),
    actions)
}

function biliLoginCard(st, accountId) {
  const box = h('div', { class: 'card', style: 'padding:15px 16px' })
  const title = h('div', { class: 'card-title', style: 'margin:0 0 10px' },
    'B 站账号', h('span', { class: 'badge' }, st.logged_in ? '已登录' : '未登录'))
  const body = h('div', {})

  if (st.logged_in) {
    body.append(h('div', { style: 'display:flex;align-items:center;gap:10px;flex-wrap:wrap' },
      st.face ? h('img', {
        src: st.face, referrerpolicy: 'no-referrer', alt: '',
        style: 'width:38px;height:38px;border-radius:50%;object-fit:cover',
      }) : null,
      h('div', { style: 'flex:1;min-width:160px' },
        h('div', { style: 'font-weight:600' }, st.uname || '未命名'),
        h('div', { class: 'muted' }, `UID ${st.mid || '—'} · Cookie ${st.credential_status === 'ok' ? '正常' : st.credential_status}`)),
      h('div', { style: 'display:flex;gap:8px;flex-wrap:wrap' },
        h('button', {
          class: 'btn btn-ghost btn-sm',
          onclick: async () => {
            const r = await biliCall('/api/modules/bili/check', accountId, { method: 'POST', body: {} })
            toast(r.ok ? (r.status === 'ok' ? '登录正常' : '登录已过期，请重新扫码') : (r.error || '检查失败'),
              r.ok && r.status === 'ok' ? 'ok' : 'err')
            renderBiliPage(accountId)
          },
        }, '检查登录'),
        h('button', {
          class: 'btn btn-ghost btn-sm',
          onclick: () => biliStartQr(body, accountId),
        }, '重新登录'),
        h('button', {
          class: 'btn btn-ghost btn-sm',
          onclick: async () => {
            if (!confirm('退出后不再刷，直到重新扫码。继续？')) return
            const r = await biliCall('/api/modules/bili/logout', accountId, { method: 'POST', body: {} })
            if (!r.ok) return toast(r.error || '退出失败', 'err')
            toast('已退出', 'ok'); renderBiliPage(accountId)
          },
        }, '退出登录'))))
    body.append(h('div', { class: 'hint', style: 'margin-top:10px' },
      'Cookie 只存在本机数据库，不会回传到页面。过期就重新扫码。'))
  } else {
    body.append(h('div', { class: 'muted', style: 'margin-bottom:10px' },
      '用手机 B 站 App 扫下面的二维码；扫码后这个号就是 bot 的 B 站身份。'))
    body.append(h('button', {
      class: 'btn btn-primary', onclick: () => biliStartQr(body, accountId),
    }, '扫码登录'))
    body.append(h('div', { style: 'margin-top:14px;border-top:1px solid var(--border-subtle);padding-top:12px' },
      h('div', { class: 'muted', style: 'margin-bottom:6px' }, '扫码不方便？直接从浏览器复制 Cookie 粘贴：'),
      (() => {
        const input = h('textarea', {
          rows: 3, placeholder: 'SESSDATA=...; bili_jct=...; DedeUserID=...',
          style: 'width:100%;font-family:var(--font-mono);font-size:11px',
        })
        return h('div', {},
          input,
          h('button', {
            class: 'btn btn-ghost btn-sm', style: 'margin-top:8px',
            onclick: async () => {
              const text = (input.value || '').trim()
              if (!text) return toast('先粘贴 Cookie', 'err')
              const r = await biliCall('/api/modules/bili/login/cookie', accountId,
                { method: 'POST', body: { account_id: accountId || '', cookie: text } })
              if (!r.ok) return toast(r.error || 'Cookie 无效', 'err')
              toast(`已登录 @${r.uname || r.mid}`, 'ok'); renderBiliPage(accountId)
            },
          }, '用这个 Cookie 登录'))
      })()))
  }

  box.append(title, body)
  return box
}

async function biliStartQr(container, accountId) {
  biliStopPoll()
  const r = await biliCall('/api/modules/bili/login/qr', accountId,
    { method: 'POST', body: {} }).catch(e => ({ ok: false, error: e.message }))
  if (!r.ok) return toast(r.error || '生成二维码失败', 'err')

  const stage = h('div', { class: 'muted', style: 'margin-top:8px' }, '等待扫码…')
  const holder = h('div', { style: 'display:flex;gap:16px;align-items:flex-start;flex-wrap:wrap' },
    r.svg
      ? h('img', { src: r.svg, alt: 'B 站登录二维码', style: 'width:170px;height:170px;background:#fff;border-radius:10px;padding:6px' })
      : h('div', { class: 'muted' },
        '服务端没装 segno，画不了二维码。用这个链接在 B 站 App 里打开：',
        h('div', { style: 'margin-top:6px;word-break:break-all;font-size:11px' }, r.url || '')),
    h('div', {},
      h('div', { style: 'font-weight:600;margin-bottom:6px' }, '用 B 站 App 扫码'),
      stage,
      h('button', {
        class: 'btn btn-ghost btn-sm', style: 'margin-top:10px',
        onclick: () => { biliStopPoll(); renderBiliPage(accountId) },
      }, '取消')))

  container.innerHTML = ''
  container.append(holder)

  let tries = 0
  biliPollTimer = setInterval(async () => {
    tries += 1
    if (tries > 100) { biliStopPoll(); stage.textContent = '二维码超时，重新点一次扫码'; return }
    const s = await biliCall('/api/modules/bili/login/poll?key=' + encodeURIComponent(r.key), accountId)
      .catch(() => null)
    if (!s) return
    if (s.stage === 'wait') { stage.textContent = '等待扫码…'; return }
    if (s.stage === 'scaned') { stage.textContent = '已扫码，等你在手机上确认'; return }
    if (s.stage === 'expired') {
      biliStopPoll(); stage.textContent = '二维码已失效，重新点一次扫码'; return
    }
    if (s.stage === 'ok') {
      biliStopPoll()
      toast(`已登录 @${s.uname || s.mid}`, 'ok')
      renderBiliPage(accountId)
      return
    }
    if (s.ok === false) { biliStopPoll(); stage.textContent = s.error || '登录失败' }
  }, 2000)
}

/* ---------- 参数 ---------- */

function biliSettingRow(item, accountId) {
  const key = item.key
  const label = h('div', { style: 'font-size:13px' }, item.label || key)
  const desc = item.desc
    ? h('div', { class: 'muted', style: 'font-size:11px;margin-top:2px' }, item.desc)
    : null

  const save = async (value) => {
    const r = await api('/api/settings/set', {
      method: 'POST',
      body: { key, value, account_id: accountId || '' },
    }).catch(e => ({ ok: false, error: e.message }))
    if (!r.ok) return toast(r.error || '保存失败', 'err')
    toast('已保存', 'ok')
  }

  let control
  if (item.kind === 'bool') {
    control = biliSwitch(!!item.value, save)
  } else if (item.kind === 'enum') {
    const sel = h('select', {})
    for (const [val, name] of item.options || []) {
      sel.append(h('option', { value: val, selected: val === item.value || null }, name))
    }
    sel.addEventListener('change', () => save(sel.value))
    control = sel
  } else if (item.kind === 'multiselect') {
    const box = h('div', { style: 'display:flex;gap:10px;flex-wrap:wrap' })
    const chosen = new Set(item.value || [])
    for (const [val, name] of item.options || []) {
      const cb = h('input', { type: 'checkbox', checked: chosen.has(val) || null })
      cb.addEventListener('change', () => {
        const next = [...box.querySelectorAll('input')]
          .filter(x => x.checked).map(x => x.dataset.val)
        save(next)
      })
      cb.dataset.val = val
      box.append(h('label', { style: 'display:flex;align-items:center;gap:5px;font-size:12px' }, cb, name))
    }
    control = box
  } else if (item.kind === 'list') {
    const input = h('input', {
      type: 'text', value: (item.value || []).join(', '),
      placeholder: '逗号分隔', style: 'width:100%',
    })
    input.addEventListener('change', () => {
      const list = input.value.split(/[,，]/).map(x => x.trim()).filter(Boolean)
      save(list)
    })
    control = input
  } else if (item.kind === 'int' || item.kind === 'float') {
    const input = h('input', {
      type: 'number', value: item.value,
      min: item.min != null ? item.min : null,
      max: item.max != null ? item.max : null,
      step: item.step != null ? item.step : (item.kind === 'int' ? 1 : 0.05),
      style: 'width:110px',
    })
    input.addEventListener('change', () => save(Number(input.value)))
    control = h('div', { style: 'display:flex;align-items:center;gap:6px' }, input,
      item.unit ? h('span', { class: 'muted', style: 'font-size:11px' }, item.unit) : null)
  } else {
    const input = h('input', { type: 'text', value: item.value || '', style: 'width:100%' })
    input.addEventListener('change', () => save(input.value))
    control = input
  }

  return h('div', {
    style: 'display:flex;align-items:flex-start;justify-content:space-between;gap:14px;padding:8px 0;border-bottom:1px solid var(--border-subtle)',
  }, h('div', { style: 'min-width:0;flex:1' }, label, desc), h('div', { style: 'flex:0 0 auto' }, control))
}

function biliSettingsCard(items, accountId) {
  const map = new Map(items.map(x => [x.key, x]))
  const card = h('div', { class: 'card', style: 'padding:4px 16px 14px' })
  card.append(h('div', { class: 'card-title', style: 'margin:12px 0 2px' }, '设置',
    h('span', { class: 'badge' }, '本账号')))

  for (const section of BILI_SECTIONS) {
    const rows = section.keys.map(k => map.get(k)).filter(Boolean)
    if (!rows.length) continue
    card.append(h('div', { style: 'font-size:12px;font-weight:600;color:var(--text-tertiary);margin:14px 0 2px' }, section.title))
    for (const item of rows) card.append(biliSettingRow(item, accountId))
  }
  return card
}

/* ---------- 最近动作 ---------- */

function biliActivityCard(st, accountId) {
  const card = h('div', { class: 'card', style: 'padding:15px 16px' })
  card.append(h('div', { class: 'card-title', style: 'margin:0 0 8px' }, '最近动作',
    h('span', { class: 'badge' }, String((st.actions || []).length)),
    h('button', {
      class: 'btn btn-ghost btn-sm', style: 'margin-left:auto',
      onclick: () => renderBiliPage(accountId),
    }, '刷新')))

  const rows = st.actions || []
  if (!rows.length) {
    card.append(h('div', { class: 'muted', style: 'font-size:12px' },
      '还没有动作。开关打开、登录、到了活跃时段才会开始。'))
    return card
  }

  for (const a of rows.slice(0, 20)) {
    const ok = a.ok ? 'ok' : 'err'
    const label = biliKindName(a.kind)
    const text = a.kind === 'draft'
      ? (a.payload || '')
      : (a.message || '')
    card.append(h('div', {
      style: 'display:flex;gap:10px;align-items:baseline;padding:6px 0;border-bottom:1px solid var(--border-subtle)',
    },
      h('span', { class: 'muted', style: 'font-size:11px;flex:0 0 74px' }, fmtTime(a.created_at)),
      h('span', { class: 'tag ' + (a.ok ? '' : 'warn'), style: 'flex:0 0 auto' }, label),
      h('span', { style: 'font-size:12px;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1' },
        a.bvid ? `${a.bvid} ` : '', text),
      h('span', { class: 'muted', style: 'font-size:11px;flex:0 0 auto' }, ok === 'ok' ? '成功' : `失败 ${a.code || ''}`)))
  }
  return card
}
