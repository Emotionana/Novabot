/* ============================================================
   B 站直播模块页（L1：弹幕长连）
   独立文件：只往「模块」页插一张卡，点开进自己的页面。
   ============================================================ */

let liveTimer = null

function liveStopTimer() {
  if (liveTimer) { clearTimeout(liveTimer); liveTimer = null }
}

function liveCall(path, accountId, opts = {}) {
  const sep = path.includes('?') ? '&' : '?'
  const url = accountId ? path + sep + 'account_id=' + encodeURIComponent(accountId) : path
  return api(url, opts)
}

function liveSwitch(checked, onChange) {
  const sw = h('div', { class: 'switch' + (checked ? ' on' : '') })
  sw.addEventListener('click', () => {
    const next = !sw.classList.contains('on')
    sw.classList.toggle('on', next)
    Promise.resolve(onChange(next)).catch(() => sw.classList.toggle('on', !next))
  })
  return sw
}

function liveHM(ts) {
  if (!ts) return '—'
  return new Date(ts * 1000).toLocaleTimeString('zh-CN', { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

function liveKind(kind) {
  return ({
    danmaku: '弹幕', gift: '礼物', sc: 'SC', guard: '上舰',
    enter: '进房', follow: '关注', share: '分享',
  })[kind] || kind
}

/* ---------- 模块卡片 ---------- */

function liveModuleCard(accountId) {
  const tagEl = h('span', { class: 'tag' }, '…')
  const stateEl = h('span', { class: 'module-state' }, '读取中…')
  const sw = h('div', { class: 'switch' })

  const refresh = async () => {
    const st = await liveCall('/api/modules/live/status', accountId).catch(() => null)
    if (!st || st.ok === false) {
      tagEl.textContent = '不可用'
      tagEl.className = 'tag warn'
      stateEl.textContent = (st && st.error) || '模块没起来'
      return
    }
    sw.classList.toggle('on', !!st.enabled)
    const connected = !!st.connected
    tagEl.textContent = !st.enabled ? '关闭' : (connected ? '已连接' : (st.bound ? '待连接' : '待绑定'))
    tagEl.className = 'tag' + (st.enabled && connected ? ' ok' : (st.enabled ? ' warn' : ''))
    stateEl.textContent = st.bound
      ? `房间 ${st.room_id}${st.room.title ? ' · ' + st.room.title : ''} · 弹幕 ${st.danmaku_count || 0}`
      : (st.enabled ? '还没绑定直播间' : '默认关闭，打开后才会连弹幕')
  }

  sw.addEventListener('click', async () => {
    const next = !sw.classList.contains('on')
    sw.classList.toggle('on', next)
    const r = await api('/api/settings/set', {
      method: 'POST',
      body: { key: 'live.enabled', value: next, account_id: accountId || '' },
    }).catch(e => ({ ok: false, error: e.message }))
    if (!r.ok) {
      sw.classList.toggle('on', !next)
      return toast(r.error || '保存失败', 'err')
    }
    toast(next ? '直播模块已启用' : '直播模块已关闭', 'ok')
    refresh()
  })

  const card = h('div', { class: 'module-card' },
    h('div', { class: 'module-card-head' },
      h('div', { class: 'module-icon live' }, icon('mic')),
      h('div', { class: 'module-title-wrap' },
        h('div', { class: 'module-name' }, 'B 站直播'),
        h('div', { class: 'module-id' }, 'live · 弹幕语音 / 推流')),
      tagEl),
    h('div', { class: 'module-desc' },
      '听弹幕，用自己的声音回；可以辅助主播推流，也可以自己开播。默认演练。'),
    h('div', { class: 'module-tags' },
      h('span', { class: 'tag' }, '弹幕'),
      h('span', { class: 'tag' }, '语音'),
      h('span', { class: 'tag' }, 'TTS'),
      h('span', { class: 'tag' }, 'OBS')),
    h('div', { class: 'module-foot' },
      stateEl,
      h('div', { style: 'display:flex;align-items:center;gap:8px' },
        sw,
        h('button', {
          class: 'btn btn-primary btn-sm',
          onclick: () => renderLivePage(accountId),
        }, '打开'))),
  )

  refresh()
  return card
}

/* ---------- 页面 ---------- */

const LIVE_SECTIONS = [
  { title: '模式', keys: ['live.mode', 'live.dry_run', 'live.auto_connect'] },
  { title: '说多少', keys: ['live.reply_rate', 'live.reply_delay_ms', 'live.reply_cooldown_sec', 'live.reply_hourly_max', 'live.reply_max_chars', 'live.at_always', 'live.gift_thanks', 'live.block_words'] },
  { title: '声音', keys: ['live.audio_mode', 'live.audio_device', 'live.audio_buffer_ms', 'live.tts_voice', 'live.tts_speed', 'live.volume', 'live.warmup_phrases', 'live.allow_interrupt'] },
  { title: 'OBS 与推流（后续阶段）', keys: ['live.obs_ws_url', 'live.obs_ws_password', 'live.obs_text_source', 'live.stream_url', 'live.stream_key', 'live.stream_bg', 'live.stream_width', 'live.stream_height', 'live.stream_fps', 'live.stream_bitrate', 'live.stream_subtitle'] },
  { title: '进阶', keys: ['live.llm_model', 'live.dsh_model', 'live.dsh_effort', 'live.compact_turns', 'live.log_retention_days'] },
]

async function renderLivePage(accountId) {
  liveStopTimer()
  const main = $('#main')
  main.innerHTML = ''
  const wrap = h('div', { class: 'main-inner' })
  main.append(wrap)

  const st = await liveCall('/api/modules/live/status', accountId)
    .catch(e => ({ ok: false, error: e.message }))
  const settings = await liveCall('/api/modules/live/settings', accountId)
    .catch(() => ({ ok: false, items: [] }))

  wrap.append(pageHead('B 站直播', '弹幕长连 · 实时语音 · 辅助 / 独立开播',
    h('button', {
      class: 'btn btn-ghost btn-sm',
      onclick: () => { liveStopTimer(); go('modules') },
    }, icon('arrow'), '返回模块')))

  if (st.ok === false) {
    wrap.append(h('div', { class: 'song-warning' }, icon('info'),
      h('div', {}, h('b', {}, '模块没起来。'), ' ', st.error || '看服务端日志')))
    return
  }

  wrap.append(h('div', { class: 'song-warning' }, icon('info'),
    h('div', {},
      h('b', {}, '两条红线：'),
      '无人直播违反平台规范；AI 语音需要在直播间标题或简介里标注。')))

  wrap.append(liveStatusCard(st, accountId))
  wrap.append(liveRoomCard(st, accountId))
  wrap.append(liveAudioCard(st, accountId))
  wrap.append(liveStreamCard(st, accountId))
  wrap.append(liveReplyCard(st, accountId))
  wrap.append(liveEventsCard(st, accountId))
  wrap.append(liveSettingsCard(settings.items || [], accountId))
}

/* ---------- 独立推流 ---------- */

function liveStreamCard(st, accountId) {
  const s = st.stream || {}
  const modeOk = st.mode === 'standalone'
  const title = h('div', { class: 'card-title', style: 'margin:0 0 6px' }, '直播画面',
    h('span', { class: 'badge ' + (s.running ? 'ok' : '') },
      s.running ? '推流中' : (modeOk ? '未推流' : '辅助模式')))

  const state = h('div', { class: 'muted', style: 'font-size:12px' })
  const renderState = (info) => {
    if (info.running) {
      state.textContent = `已推 ${Math.floor((info.uptime_sec || 0) / 60)} 分 ` +
        `${(info.uptime_sec || 0) % 60} 秒 · 重启 ${info.restarts || 0} 次` +
        ` · 音频 ${((info.bytes || 0) / 1024 / 1024).toFixed(1)}MB` +
        (info.error ? ` · ${info.error}` : '')
    } else if (!info.ffmpeg) {
      state.textContent = '没有 ffmpeg：装 ffmpeg 或 pip install imageio-ffmpeg'
    } else if (!modeOk) {
      state.textContent = '当前是辅助直播。要自己推流，把「直播模式」切成独立直播。'
    } else if (!st.stream_configured) {
      state.textContent = '还没填推流地址/推流码，去下面「OBS 与推流」里填。'
    } else {
      state.textContent = s.error ? `上次失败：${s.error}` : '待推流'
    }
  }
  renderState(s)

  const startBtn = h('button', {
    class: 'btn btn-primary btn-sm',
    onclick: async () => {
      const r = await liveCall('/api/modules/live/stream/start', accountId,
        { method: 'POST', body: {} }).catch(e => ({ ok: false, error: e.message }))
      if (!r.ok) return toast(r.error || '开始失败', 'err')
      toast('开始推流', 'ok')
      setTimeout(() => renderLivePage(accountId), 1200)
    },
  }, '开始推流')

  const stopBtn = h('button', {
    class: 'btn btn-ghost btn-sm',
    onclick: async () => {
      const r = await liveCall('/api/modules/live/stream/stop', accountId,
        { method: 'POST', body: {} }).catch(e => ({ ok: false, error: e.message }))
      if (!r.ok) return toast(r.error || '停止失败', 'err')
      toast('已停止推流', 'ok')
      setTimeout(() => renderLivePage(accountId), 800)
    },
  }, '停止推流')

  return h('div', { class: 'card', style: 'padding:15px 16px' },
    title,
    state,
    h('div', { style: 'display:flex;gap:8px;margin-top:10px;flex-wrap:wrap' },
      s.running ? stopBtn : (modeOk ? startBtn : null),
      h('button', {
        class: 'btn btn-ghost btn-sm',
        onclick: () => renderLivePage(accountId),
      }, '刷新')),
    s.running && s.subtitle
      ? h('div', { class: 'muted', style: 'font-size:11px;margin-top:6px' }, `画面字幕：「${s.subtitle}」`)
      : null)
}

/* ---------- 实时回复 ---------- */

function liveReplyCard(st, accountId) {
  const r = st.reply || {}
  const llmReady = !!(r.llm || st.has_llm)
  const p50 = r.p50_ms ? (r.p50_ms / 1000).toFixed(1) + 's' : '—'
  const p95 = r.p95_ms ? (r.p95_ms / 1000).toFixed(1) + 's' : '—'

  const head = h('div', { class: 'card-title', style: 'margin:0 0 6px' }, '实时回复',
    h('span', { class: 'badge ' + (llmReady ? 'ok' : '') }, llmReady ? '模型就绪' : '模板模式'))

  const warm = st.warmup && st.warmup.total
    ? ` · 预热 ${st.warmup.done || 0}/${st.warmup.total}`
    : ''
  const stats = h('div', { class: 'muted', style: 'font-size:12px' },
    `队列 ${r.queued || 0} · 已回 ${r.replied || 0} · 跳过 ${r.skipped || 0}` +
    `${r.drafts ? ` · 草稿 ${r.drafts}` : ''}` +
    `${r.barged ? ` · 打断 ${r.barged}` : ''}` +
    ` · 首字 P50 ${p50} / P95 ${p95}${warm}`)

  const obs = st.obs && st.obs.configured
    ? h('div', { class: 'muted', style: 'font-size:11px;margin-top:4px' },
      st.obs.connected
        ? `OBS 字幕源「${st.obs.source}」已连接 · 已同步 ${st.obs.sent || 0} 次`
        : `OBS 字幕源「${st.obs.source}」未连接${st.obs.error ? '：' + st.obs.error : ''}`)
    : null

  const t = st.today || {}
  const todayLine = h('div', { class: 'muted', style: 'font-size:11px;margin-top:4px' },
    `今日 ${t.sessions || 0} 场 · 弹幕 ${t.danmaku || 0} · 回复 ${t.replies || 0}` +
    ` · 说话 ${Math.round(t.spoken_sec || 0)}s`)

  const last = r.last_reply
    ? h('div', { style: 'font-size:12px;margin-top:6px' }, `上次说：「${r.last_reply}」`)
    : null

  const rows = h('div', { style: 'margin-top:8px;max-height:180px;overflow:auto' })
  const list = (st.replies || []).filter(x => x.status !== 'seen')
  if (!list.length) {
    rows.append(h('div', { class: 'muted', style: 'font-size:12px' },
      st.connected ? '还没有回复。' : '连接后才会开始回弹幕。'))
  } else {
    for (const item of list.slice(0, 12)) {
      const lat = item.latency_ms ? (item.latency_ms / 1000).toFixed(1) + 's' : '—'
      rows.append(h('div', {
        style: 'display:flex;gap:8px;align-items:baseline;padding:4px 0;border-bottom:1px solid var(--border-subtle)',
      },
        h('span', { class: 'muted', style: 'font-size:11px;flex:0 0 66px' }, liveHM(item.created_at)),
        h('span', { class: 'tag', style: 'flex:0 0 auto' }, item.status === 'draft' ? '草稿' : '回复'),
        h('span', { style: 'font-size:12px;flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap' },
          item.text || ''),
        h('span', { class: 'muted', style: 'font-size:11px;flex:0 0 auto' }, lat)))
    }
  }

  const warn = !llmReady
    ? h('div', { class: 'muted', style: 'font-size:11px;margin-top:6px;color:var(--warning,#b87823)' },
      '没有可用的写回复模型：只会用模板谢礼物。配 llm.cheap、或在「进阶」里选 DSH 模型后才会聊天。')
    : null

  const sim = h('div', { style: 'display:flex;gap:8px;margin-top:10px;flex-wrap:wrap' },
    (() => {
      const input = h('input', {
        type: 'text', placeholder: '模拟一条弹幕，比如「主播会唱歌吗」', style: 'flex:1;min-width:140px',
      })
      input.dataset.role = 'sim'
      const reply = h('button', {
        class: 'btn btn-ghost btn-sm',
        onclick: async () => {
          const text = (input.value || '').trim()
          if (!text) return toast('先写一条弹幕', 'err')
          const r = await liveCall('/api/modules/live/simulate', accountId, {
            method: 'POST',
            body: { account_id: accountId || '', kind: 'danmaku', uname: '测试观众', text },
          }).catch(e => ({ ok: false, error: e.message }))
          if (!r.ok) return toast(r.error || '模拟失败', 'err')
          toast(r.reply ? `会回：「${r.reply}」` : `跳过：${r.reason || '没内容'}`,
            r.reply ? 'ok' : 'err')
          renderLivePage(accountId)
        },
      }, '让它回')
      const speak = h('button', {
        class: 'btn btn-ghost btn-sm',
        onclick: async () => {
          const text = (input.value || '').trim()
          if (!text) return toast('先写一句话', 'err')
          const r = await liveCall('/api/modules/live/simulate', accountId, {
            method: 'POST',
            body: { account_id: accountId || '', reply: text },
          }).catch(e => ({ ok: false, error: e.message }))
          if (!r.ok) return toast(r.error || '说话失败', 'err')
          toast(`念了 ${(r.ms / 1000).toFixed(1)}s`, 'ok')
        },
      }, '直接念')
      return h('div', { style: 'display:flex;gap:8px;flex:1;min-width:0' }, input, reply, speak)
    })())

  return h('div', { class: 'card', style: 'padding:15px 16px' },
    head, stats, todayLine, obs, last, warn, sim, rows)
}

/* ---------- 声音 ---------- */

function liveAudioCard(st, accountId) {
  const audio = st.audio || {}
  const info = h('div', { class: 'muted', style: 'font-size:12px;margin-top:8px' })
  const renderInfo = (a) => {
    const mode = ({ cable: '本机声卡', browser: 'OBS 浏览器源', '': '未启用' })[a.mode] || a.mode || '未启用'
    info.textContent = `出口：${mode}` +
      (a.device ? ` · 设备 ${a.device}` : '') +
      ` · 队列 ${a.queued_ms || 0}ms` +
      (a.clients ? ` · 浏览器源 ${a.clients} 个连接` : '') +
      (a.error ? ` · ${a.error}` : '')
  }
  renderInfo(audio)

  const select = h('select', { style: 'min-width:160px' })
  const fillDevices = async () => {
    const r = await liveCall('/api/modules/live/audio/devices', accountId).catch(() => null)
    select.innerHTML = ''
    select.append(h('option', { value: '' }, '系统默认'))
    for (const d of (r && r.items) || []) {
      select.append(h('option', {
        value: String(d.index),
        selected: String(d.index) === String(audio.device || '') || null,
      }, d.name + (d.default ? '（默认）' : '')))
    }
  }
  fillDevices()
  select.addEventListener('change', async () => {
    const r = await api('/api/settings/set', {
      method: 'POST',
      body: { key: 'live.audio_device', value: select.value, account_id: accountId || '' },
    }).catch(e => ({ ok: false, error: e.message }))
    if (!r.ok) return toast(r.error || '保存失败', 'err')
    toast('已切换设备，下次说话生效', 'ok')
  })

  const input = h('input', {
    type: 'text', placeholder: '让它说一句，比如「大家好，我在」', style: 'flex:1;min-width:0',
  })
  const say = h('button', {
    class: 'btn btn-primary btn-sm',
    onclick: async () => {
      const text = (input.value || '').trim()
      if (!text) return toast('先写点什么', 'err')
      say.disabled = true
      const r = await liveCall('/api/modules/live/say', accountId,
        { method: 'POST', body: { account_id: accountId || '', text } })
        .catch(e => ({ ok: false, error: e.message }))
      say.disabled = false
      if (!r.ok) return toast(r.error || '说话失败', 'err')
      toast(`说了 ${(r.ms / 1000).toFixed(1)}s${r.cached ? '（缓存）' : `（合成 ${r.synth_ms}ms）`}`, 'ok')
      const fresh = await liveCall('/api/modules/live/status', accountId).catch(() => null)
      if (fresh && fresh.audio) renderInfo(fresh.audio)
    },
  }, '说')

  const page = audio.page || ''
  const copy = h('button', {
    class: 'btn btn-ghost btn-sm',
    onclick: async () => {
      const url = location.origin + page
      try { await navigator.clipboard.writeText(url); toast('已复制', 'ok') }
      catch { toast(url, 'ok') }
    },
  }, '复制地址')

  const browserHint = h('div', { class: 'muted', style: 'font-size:11px;margin-top:6px' },
    'OBS 里加「浏览器」源，地址填下面这个；勾选「通过 OBS 控制音频」，点一下页面里的「启用声音」。')

  return h('div', { class: 'card', style: 'padding:15px 16px' },
    h('div', { class: 'card-title', style: 'margin:0 0 6px' }, '声音',
      h('span', { class: 'badge' }, st.tts_ready ? 'TTS 就绪' : 'TTS 未就绪')),
    h('div', { style: 'display:flex;gap:8px;align-items:center;flex-wrap:wrap' },
      h('span', { class: 'muted', style: 'font-size:12px' }, '设备'),
      select,
      h('button', {
        class: 'btn btn-ghost btn-sm',
        onclick: async () => { await fillDevices(); toast('设备已刷新', 'ok') },
      }, '刷新')),
    h('div', { style: 'display:flex;gap:8px;align-items:center;margin-top:10px;flex-wrap:wrap' },
      input, say),
    info,
    page ? h('div', { style: 'margin-top:10px;display:flex;gap:8px;align-items:center;flex-wrap:wrap' },
      h('span', { class: 'muted', style: 'font-size:11px;word-break:break-all' }, page),
      copy) : null,
    browserHint)
}

function liveStatusCard(st, accountId) {
  const dot = h('div', { class: 'song-status-dot' + (st.connected ? ' on' : '') })
  let note = '关闭状态，不连弹幕'
  if (st.muted) note = '已静音（还在听弹幕，不出声）'
  else if (st.enabled && !st.logged_in) note = '已启用，等 B 站登录'
  else if (st.enabled && !st.bound) note = '已启用，等绑定直播间'
  else if (st.enabled && st.connected) note = `已连接 · 收到 ${st.danmaku_count || 0} 条`
  else if (st.enabled) note = '待连接'

  const actions = h('div', { class: 'song-status-actions' },
    h('button', {
      class: 'btn btn-ghost btn-sm',
      onclick: async () => {
        const r = await liveCall('/api/modules/live/mute', accountId,
          { method: 'POST', body: { account_id: accountId || '', on: !st.muted } })
          .catch(e => ({ ok: false, error: e.message }))
        if (!r.ok) return toast(r.error || '操作失败', 'err')
        toast(r.muted ? '已静音' : '取消静音', 'ok')
        renderLivePage(accountId)
      },
    }, st.muted ? '取消静音' : '静音'),
    st.connected ? h('button', {
      class: 'btn btn-ghost btn-sm',
      onclick: async () => {
        const r = await liveCall('/api/modules/live/disconnect', accountId, { method: 'POST', body: {} })
        if (!r.ok) return toast(r.error || '断开失败', 'err')
        toast('已断开', 'ok'); renderLivePage(accountId)
      },
    }, '断开') : h('button', {
      class: 'btn btn-primary btn-sm',
      onclick: async () => {
        const r = await liveCall('/api/modules/live/connect', accountId, { method: 'POST', body: {} })
        if (!r.ok) return toast(r.error || '连接失败', 'err')
        toast('连接中…', 'ok'); setTimeout(() => renderLivePage(accountId), 1200)
      },
    }, '连接弹幕'),
    h('button', { class: 'btn btn-ghost btn-sm', onclick: () => renderLivePage(accountId) }, '刷新'))

  return h('div', { class: 'card song-status' },
    h('div', { class: 'song-status-main' }, dot,
      h('div', {},
        h('div', { class: 'song-status-title' },
          st.bound ? `房间 ${st.room_id}${st.room.uname ? ' · ' + st.room.uname : ''}` : '未绑定直播间'),
        h('div', { class: 'muted' },
          `${note}${st.online ? ' · 人气 ' + st.online : ''} · 礼物 ${(st.counts || {}).gift || 0} · SC ${(st.counts || {}).sc || 0}`))),
    actions)
}

function liveRoomCard(st, accountId) {
  const input = h('input', {
    type: 'text', placeholder: '房间号或直播间链接', value: st.room_id || '',
    style: 'flex:1;min-width:0',
  })
  const bind = h('button', {
    class: 'btn btn-primary btn-sm',
    onclick: async () => {
      const room = (input.value || '').trim()
      if (!room) return toast('先填房间号', 'err')
      const r = await liveCall('/api/modules/live/bind', accountId,
        { method: 'POST', body: { account_id: accountId || '', room } })
      if (!r.ok) return toast(r.error || '绑定失败', 'err')
      toast(`已绑定房间 ${r.room_id}`, 'ok'); renderLivePage(accountId)
    },
  }, '绑定')

  const info = st.bound
    ? h('div', { class: 'muted', style: 'font-size:12px;margin-top:8px' },
      `房间 ${st.room.room_id}${st.room.uid ? ' · UID ' + st.room.uid : ''}` +
      `${st.room.title ? ' · ' + st.room.title : ''} · ${st.room.is_live ? '直播中' : '未开播'}`)
    : h('div', { class: 'muted', style: 'font-size:12px;margin-top:8px' },
      '填自己的直播间号；没登录 B 站的话先去「模块 → B 站」扫码。')

  return h('div', { class: 'card', style: 'padding:15px 16px' },
    h('div', { class: 'card-title', style: 'margin:0 0 10px' }, '直播间'),
    h('div', { style: 'display:flex;gap:8px;align-items:center' }, input, bind),
    info)
}

function liveEventsCard(st, accountId) {
  const box = h('div', { style: 'margin-top:10px;max-height:320px;overflow:auto' })
  const counts = h('span', { class: 'badge' }, String(st.danmaku_count || 0))

  const render = (events) => {
    box.innerHTML = ''
    if (!events.length) {
      box.append(h('div', { class: 'muted', style: 'font-size:12px' },
        st.connected ? '已连接，等弹幕…' : '还没连接。'))
      return
    }
    for (const e of events) {
      box.append(h('div', {
        style: 'display:flex;gap:8px;align-items:baseline;padding:5px 0;border-bottom:1px solid var(--border-subtle)',
      },
        h('span', { class: 'muted', style: 'font-size:11px;flex:0 0 66px' }, liveHM(e.at)),
        h('span', { class: 'tag', style: 'flex:0 0 auto' }, liveKind(e.kind)),
        h('span', { style: 'font-size:12px;flex:0 0 auto;color:var(--text-secondary)' }, e.uname || ''),
        h('span', { style: 'font-size:12px;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1' },
          e.text || '')))
    }
  }

  const refresh = async () => {
    const r = await liveCall('/api/modules/live/events?limit=40', accountId).catch(() => null)
    if (!r || !r.ok) return
    counts.textContent = String((r.events || []).length)
    render(r.events || [])
  }

  render(st.events || [])
  const tick = async () => {
    if (!document.body.contains(box)) return
    await refresh()
    liveTimer = setTimeout(tick, 3000)
  }
  liveTimer = setTimeout(tick, 3000)

  return h('div', { class: 'card', style: 'padding:15px 16px' },
    h('div', { class: 'card-title', style: 'margin:0' }, '弹幕', counts,
      h('button', {
        class: 'btn btn-ghost btn-sm', style: 'margin-left:auto',
        onclick: async () => { liveStopTimer(); await refresh(); if (document.body.contains(box)) liveTimer = setTimeout(tick, 3000) },
      }, '刷新')),
    box)
}

/* ---------- 设置 ---------- */

function liveSettingRow(item, accountId) {
  const save = async (value) => {
    const r = await api('/api/settings/set', {
      method: 'POST',
      body: { key: item.key, value, account_id: accountId || '' },
    }).catch(e => ({ ok: false, error: e.message }))
    if (!r.ok) return toast(r.error || '保存失败', 'err')
    toast('已保存', 'ok')
  }

  const label = h('div', { style: 'font-size:13px' }, item.label || item.key)
  const desc = item.desc
    ? h('div', { class: 'muted', style: 'font-size:11px;margin-top:2px' }, item.desc)
    : null

  let control
  if (item.kind === 'bool') {
    control = liveSwitch(!!item.value, save)
  } else if (item.kind === 'enum') {
    const sel = h('select', {})
    for (const [val, name] of item.options || []) {
      sel.append(h('option', { value: val, selected: val === item.value || null }, name))
    }
    sel.addEventListener('change', () => save(sel.value))
    control = sel
  } else if (item.kind === 'list') {
    const input = h('input', {
      type: 'text', value: (item.value || []).join(', '),
      placeholder: '逗号分隔', style: 'width:100%',
    })
    input.addEventListener('change', () => {
      save(input.value.split(/[,，]/).map(x => x.trim()).filter(Boolean))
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
    const input = h('input', {
      type: item.secret ? 'password' : 'text', value: item.value || '', style: 'width:100%',
    })
    input.addEventListener('change', () => save(input.value))
    control = input
  }

  return h('div', {
    style: 'display:flex;align-items:flex-start;justify-content:space-between;gap:14px;padding:8px 0;border-bottom:1px solid var(--border-subtle)',
  }, h('div', { style: 'min-width:0;flex:1' }, label, desc), h('div', { style: 'flex:0 0 auto' }, control))
}

function liveSettingsCard(items, accountId) {
  const map = new Map(items.map(x => [x.key, x]))
  const card = h('div', { class: 'card', style: 'padding:4px 16px 14px' })
  card.append(h('div', { class: 'card-title', style: 'margin:12px 0 2px' }, '设置',
    h('span', { class: 'badge' }, '本账号')))
  for (const section of LIVE_SECTIONS) {
    const rows = section.keys.map(k => map.get(k)).filter(Boolean)
    if (!rows.length) continue
    card.append(h('div', {
      style: 'font-size:12px;font-weight:600;color:var(--text-tertiary);margin:14px 0 2px',
    }, section.title))
    for (const item of rows) card.append(liveSettingRow(item, accountId))
  }
  return card
}
