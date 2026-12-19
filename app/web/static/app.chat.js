/* ============================================================
   V4.0 对话与行为（4 标签） · 独立权限与审批中心（4 标签） · 复用视图片段
   ============================================================ */

let chatActiveTab = 'reply'
let permActiveTab = 'whitelist'

/* ---------- 复用的白名单列表编辑器 ---------- */
function buildWhitelistEditor(key, label, values, onAfter) {
  let items = [...(values[key] || [])]
  const list = h('div', { class: 'whitelist-list' })
  const count = h('span', { class: 'badge' }, String(items.length))
  const details = h('details', { class: 'whitelist-details' })
  const input = h('input', { type: 'text', class: 'wide', placeholder: '输入 QQ / 群号，可一次粘贴多个（逗号或空格分隔）' })
  const addBtn = h('button', { class: 'btn btn-ghost btn-sm', type: 'button' }, '添加')

  const refresh = () => {
    list.innerHTML = ''
    count.textContent = String(items.length)
    if (!items.length) list.append(h('div', { class: 'muted', style: 'padding:8px 0' }, '还没有条目，添加后会出现在这里。'))
    for (const item of items) {
      const row = h('div', { class: 'whitelist-row' },
        h('span', { class: 'whitelist-value' }, item),
        h('button', {
          class: 'btn btn-ghost btn-sm',
          type: 'button',
          onclick: async () => {
            const next = items.filter(x => x !== item)
            if (!await saveSettingUnified(key, next, { values, onAfter })) return
            items = next
            refresh()
          },
        }, '移除'))
      row.dataset.sortId = item
      list.append(row)
    }
  }
  const add = async () => {
    const nextItems = input.value.split(/[,，\s]+/).map(x => x.trim()).filter(Boolean)
    if (!nextItems.length) return
    const merged = [...items]
    for (const item of nextItems) if (!merged.includes(item)) merged.push(item)
    if (merged.length === items.length) return toast('已经在白名单里了', 'err')
    if (!await saveSettingUnified(key, merged, { values, onAfter })) return
    items = merged
    input.value = ''
    refresh()
    details.open = true
  }
  addBtn.addEventListener('click', add)
  input.addEventListener('keydown', e => { if (e.key === 'Enter') add() })

  const summary = h('summary', {},
    h('span', {}, label),
    count,
    renderScopeBadgeForKey(key, label, onAfter),
    h('span', { class: 'whitelist-toggle' }, '展开'))
  details.append(summary, h('div', { class: 'whitelist-body' }, list, h('div', { class: 'whitelist-add' }, input, addBtn)))
  details.open = items.length === 0
  const updateToggle = () => {
    const el = details.querySelector('.whitelist-toggle')
    if (el) el.textContent = details.open ? '收起' : '展开'
  }
  updateToggle()
  details.addEventListener('toggle', updateToggle)
  refresh()
  makeSortable(list, '.whitelist-row', async (order) => {
    if (!await saveSettingUnified(key, order, { values, onAfter })) { refresh(); return }
    items = [...order]
    refresh()
  })
  return details
}

/* ---------- 复用的唤醒词卡片（供「人格与生活」Tab 1 使用） ---------- */
async function buildWakeWordsCard(redraw) {
  const q = encodeURIComponent(currentAccount || '')
  const wake = await api('/api/persona/wake-words?account_id=' + q).catch(() => ({ ok: false }))
  if (!wake.ok) {
    return h('div', { class: 'card' },
      h('div', { class: 'card-title' }, '唤醒词（与当前人格卡同步）'),
      h('div', { class: 'hint' }, wake.error || '当前没有激活的人格卡。'))
  }
  let aliases = [...(wake.alias || [])]
  const nameInput = h('input', { type: 'text', class: 'wide', value: wake.name || '' })
  const aliasList = h('div', { class: 'whitelist-list' })
  const addInput = h('input', { type: 'text', class: 'wide', placeholder: '新增唤醒别名，如小名/简称' })

  const saveWake = async () => {
    const r = await api('/api/persona/wake-words?account_id=' + q, {
      method: 'POST',
      body: { name: nameInput.value.trim(), alias: aliases },
    }).catch(e => ({ ok: false, error: e.message }))
    if (!r.ok) { toast(r.error || '保存失败', 'err'); return false }
    aliases = [...(r.alias || [])]
    nameInput.value = r.name || nameInput.value
    renderAliases()
    toast('唤醒词已同步到人格卡', 'ok')
    return true
  }
  const renderAliases = () => {
    aliasList.innerHTML = ''
    if (!aliases.length) aliasList.append(h('div', { class: 'hint' }, '还没有别名，可在下方添加。'))
    aliases.forEach((a, i) => {
      const inp = h('input', { type: 'text', class: 'wide', value: a })
      inp.addEventListener('change', async () => { aliases[i] = inp.value.trim(); await saveWake() })
      aliasList.append(h('div', { class: 'perm-row' }, inp,
        h('button', { class: 'btn btn-ghost btn-sm', onclick: async () => { aliases.splice(i, 1); await saveWake() } }, '删除')))
    })
  }
  renderAliases()
  nameInput.addEventListener('change', async () => { if (!(await saveWake())) nameInput.value = wake.name || '' })
  const addBtn = h('button', {
    class: 'btn btn-primary btn-sm',
    onclick: async () => {
      const v2 = addInput.value.trim()
      if (!v2) return
      aliases.push(v2); addInput.value = ''; await saveWake()
    },
  }, '添加')
  addInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') addBtn.click() })

  return h('div', { class: 'card' },
    h('div', { class: 'card-title' }, '唤醒词（与当前人格卡自动同步）'),
    h('div', { class: 'hint', style: 'margin-bottom:8px' }, '群里提到主名字或任意别名即算唤醒；切换人格卡时自动切换对应唤醒词。'),
    settingRow({ label: '主名字', desc: '来自当前启用人格卡，不可为空', control: nameInput }),
    h('div', { class: 'card-subtitle', style: 'margin:10px 0 6px' }, '唤醒别名'),
    aliasList,
    h('div', { class: 'perm-row' }, addInput, addBtn))
}

/* ---------- 复用的关系演化卡片（供「人格与生活」Tab 2 使用） ---------- */
function buildRelationsSettingsView(v, redraw) {
  return h('div', { class: 'card' },
    h('div', { class: 'wb-card-head' },
      h('div', {},
        h('div', { class: 'card-title', style: 'margin:0' }, '好感、熟悉度与人格状态演化'),
        h('div', { class: 'hint', style: 'margin-top:3px' }, '熟悉度与好感度按人独立记录，此处定义演化规则与初始基线。')),
      sectionSyncButton(['关系'], '关系规则')),
    settingSwitchRow('persona.owner_full_affection', '主人默认满好感', '关闭后主人也按聊天内容动态增减', v, { def: true, onAfter: redraw }),
    settingSwitchRow('persona.owner_full_familiarity', '主人默认满熟悉度', '关闭后主人也按互动累积和衰减', v, { def: true, onAfter: redraw }),
    settingNumberRow('persona.familiarity_gain_per_reply', '每次回复增加熟悉度', '每互动一轮的增长量', v, { min: 0, max: 1, step: 0.005, def: 0.01, unit: '点', onAfter: redraw }),
    settingNumberRow('persona.familiarity_decay_per_day', '熟悉度每天自然衰减', '长时间不聊天时缓慢下降', v, { min: 0, max: 1, step: 0.005, def: 0.02, unit: '点', onAfter: redraw }),
    settingNumberRow('persona.affection_gain_per_reply', '单次好感变动幅度', '模型判断 up/down 时的单次变化', v, { min: 0, max: 1, step: 0.005, def: 0.01, unit: '点', onAfter: redraw }),
    settingNumberRow('persona.energy_converge_per_min', '精力每分钟回归速率', '无互动时向当前生活阶段精力值靠拢', v, { min: 0, max: 1, step: 0.005, def: 0.01, unit: '点', onAfter: redraw }),
    settingSwitchRow('persona.keyword_enabled', '启用人格关键词触发器', '聊天命中人格卡关键词规则时临时调整性格权重', v, { def: true, onAfter: redraw }),
    settingNumberRow('persona.raw_budget_chars', '手写区字数预算', '注入 system prompt 的手写补充段上限', v, { min: 0, max: 2000, def: 200, unit: '字', onAfter: redraw }),
  )
}

/* ---------- 复用的视觉与听觉媒体视图（供「语音与媒体」Tab 2 使用） ---------- */
async function buildMediaSettingsView(v, redraw) {
  const frag = document.createDocumentFragment()
  const mediaOn = v['media.enabled'] !== false
  const imgOn = mediaOn && v['media.image_enabled'] !== false
  const voiceOn = mediaOn && v['media.voice_enabled'] !== false
  const videoOn = mediaOn && v['media.video_enabled'] !== false
  const webResOn = v['resources.enabled'] !== false

  const imgMode = String(v['media.image_vision_mode'] || v['media.vision_mode'] || 'dsh')
  const vidMode = String(v['media.video_vision_mode'] || v['media.vision_mode'] || 'dsh')
  const asrMode = String(v['media.asr_mode'] || 'platform')

  const modeLabel = (m, kind) => {
    if (m === 'off') return '已关闭'
    if (m === 'custom') return '外部接口'
    if (m === 'local') return '本机脚本'
    if (m === 'chat') return '跟随聊天模型'
    return kind === 'video' ? '平台直看' : (kind === 'asr' ? '平台直听' : '平台直看')
  }

  const capPill = (title, stateText, active, sub) => h('div', { class: `media-cap-tile${active ? ' is-on' : ''}` },
    h('div', { class: 'media-cap-head' },
      h('span', { class: 'media-cap-name' }, title),
      h('span', { class: `badge${active ? '' : ' badge-muted'}` }, stateText)),
    h('div', { class: 'media-cap-sub' }, sub))

  // 顶部能力总览卡片
  frag.append(h('div', { class: 'card media-overview-card' },
    h('div', { class: 'wb-card-head' },
      h('div', { class: 'card-title', style: 'margin:0' },
        '多模态能力概览',
        h('span', { class: 'badge' }, '仅唤醒后看视频')),
      sectionSyncButton(['媒体'], '媒体理解')),
    h('div', { class: 'media-cap-grid' },
      capPill('图片 / 表情包', imgOn ? modeLabel(imgMode, 'image') : '已停用', imgOn && imgMode !== 'off', '支持识图与文字提取'),
      capPill('QQ 语音条', voiceOn ? modeLabel(asrMode, 'asr') : '已停用', voiceOn && asrMode !== 'off', '将语音消息转写为文字'),
      capPill('QQ 短视频', videoOn ? modeLabel(vidMode, 'video') : '已停用', videoOn && vidMode !== 'off', '被唤醒确认回复后观看画面与声音'),
      capPill('网页视频链接', webResOn ? '按需观看' : '已停用', webResOn, '支持 B 站 / YouTube / 抖音等，按需拉取观看'))))

  // 卡片 1：常用开关
  frag.append(h('div', { class: 'card' },
    h('div', { class: 'card-title' }, '媒体理解开关'),
    settingSwitchRow('media.enabled', '启用媒体理解（图片 / 语音条 / 短视频）', '关闭后所有 QQ 媒体消息均不解析', v, { def: true, onAfter: redraw }),
    settingSwitchRow('media.image_enabled', '识别图片与表情包', '解析图片内容与画面中的可见文字', v, { def: true, onAfter: redraw }),
    settingSwitchRow('media.voice_enabled', '转写 QQ 语音条', '将收到的语音消息转为文字', v, { def: true, onAfter: redraw }),
    settingSwitchRow('media.video_enabled', '观看 QQ 短视频', '仅在被唤醒并确认回复后，理解视频画面与声音', v, { def: true, onAfter: redraw }),
    settingSwitchRow('resources.enabled', '允许按需拉取网页视频（B 站 / YouTube / 抖音等）', '仅在被唤醒且用户明确要求看视频或总结视频时拉取', v, { def: true, onAfter: redraw }),
    settingSwitchRow('media.analyze_ambient', '未唤醒也解析群内图片/语音', '关闭时仅在需要回复时解析；视频始终只在被唤醒后读取', v, { def: false, onAfter: redraw }),
    settingNumberRow('media.max_mb', '媒体单文件体积上限', 'QQ 图片 / 语音 / 短视频下载上限', v, { min: 1, max: 200, def: 20, unit: 'MB', onAfter: redraw })))

  // 卡片 2：识别通道（默认全部走当前平台直连，本地模型保留在折叠区且默认关闭）
  let detectedModels = []
  const saveVisionSelection = async (kind, rawValue) => {
    let item = {}
    try { item = JSON.parse(rawValue) } catch { item = { mode: rawValue } }
    const mode = String(item.mode || 'dsh')
    const patch = {
      [`media.${kind}_vision_mode`]: mode,
      [`media.${kind}_vision_base_url`]: mode === 'custom' ? (item.base_url || '') : '',
      [`media.${kind}_vision_model`]: mode === 'custom' ? (item.model || '') : '',
    }
    await saveManyUnified(patch, {
      values: v,
      message: kind === 'image' ? '图片分析方式已更新' : '视频观看方式已更新',
      onAfter: redraw,
    })
  }

  const selectFillers = []
  const visionModeRow = (kind, label, desc, curMode, curBase, curModel) => {
    const sel = h('select', { class: 's-select' })
    const fill = (models) => {
      const options = [
        { mode: 'dsh', label: kind === 'video' ? '当前平台直接看视频（Antigravity）' : '当前平台直接看图（Antigravity / DSH）' },
        { mode: 'chat', label: '跟随聊天模型' },
      ]
      for (const m of (models || [])) {
        options.push({ mode: 'custom', base_url: m.base_url, model: m.model, label: `本地/外部：${m.label}` })
      }
      options.push({ mode: 'custom', base_url: '', model: '', label: '自定义外部/本地视觉接口（手动填写）' })
      options.push({ mode: 'off', label: kind === 'video' ? '不看视频' : '不分析图片' })

      const mMode = String(curMode || 'dsh')
      const mBase = String(curBase || '')
      const mModel = String(curModel || '')
      let matched = options.find(o => o.mode === mMode && (o.mode !== 'custom' || (o.base_url === mBase && o.model === mModel)))
      if (!matched && mMode === 'custom' && mModel) {
        matched = { mode: 'custom', base_url: mBase, model: mModel, label: `当前：${mModel}${mBase ? ` @ ${mBase}` : ''}` }
        options.splice(options.length - 2, 0, matched)
      }
      if (!matched && mMode === 'custom') matched = options.find(o => o.mode === 'custom' && !o.model)
      if (!matched) matched = options[0]

      sel.innerHTML = ''
      for (const o of options) sel.append(h('option', { value: JSON.stringify(o), selected: o === matched || null }, o.label))
      sel.value = JSON.stringify(matched)
    }
    fill(detectedModels)
    selectFillers.push(fill)
    sel.addEventListener('change', () => saveVisionSelection(kind, sel.value))
    return settingRow({ key: `media.${kind}_vision_mode`, label, desc, control: sel, onAfterReset: redraw })
  }

  const needCustomVision = imgMode === 'custom' || vidMode === 'custom'
  const needCustomAsr = asrMode === 'custom'
  const needLocalAsr = asrMode === 'local'

  const channelCard = h('div', { class: 'card' },
    h('div', { class: 'wb-card-head' },
      h('div', { class: 'card-title', style: 'margin:0' }, '多模态通道设置'),
      h('span', { class: 'badge' }, (needCustomVision || needCustomAsr || needLocalAsr) ? '含自定义/本地通道' : '全平台直连')),
    visionModeRow(
      'image',
      '图片分析方式',
      '默认使用当前平台（Antigravity / DSH），也可切换自定义接口',
      imgMode,
      v['media.image_vision_base_url'] || v['media.vision_base_url'] || '',
      v['media.image_vision_model'] || v['media.vision_model'] || '',
    ),
    visionModeRow(
      'video',
      '视频观看方式',
      '默认由当前平台直接观看视频画面与声音',
      vidMode,
      v['media.video_vision_base_url'] || v['media.vision_base_url'] || '',
      v['media.video_vision_model'] || v['media.vision_model'] || '',
    ),
    settingSelectRow('media.asr_mode', '语音识别方式', '默认使用当前平台直接识别，也可切换外部接口或本机脚本', [
      ['platform', '当前平台直接识别（Antigravity）'],
      ['custom', '外部 Whisper 兼容接口'],
      ['local', '本机 faster-whisper 脚本'],
      ['off', '不识别语音'],
    ], v, { def: 'platform', onAfter: redraw }),
    settingTextRow('media.asr_language', '语音识别主要语言', '中文填 zh，日语填 ja，英语填 en', v, { placeholder: 'zh', onAfter: redraw }))

  if (needCustomVision) {
    channelCard.append(
      settingTextRow('media.vision_base_url', '自定义视觉接口地址', 'OpenAI 兼容 /v1 接口（也可填本地 Ollama：http://127.0.0.1:11434/v1）', v, { placeholder: 'http://127.0.0.1:11434/v1', onAfter: redraw }),
      settingTextRow('media.vision_model', '自定义视觉模型名', '如 gpt-4o-mini / qwen2.5vl:3b-16k', v, { placeholder: 'qwen2.5vl:3b-16k', onAfter: redraw }),
      settingTextRow('media.vision_api_key', '自定义视觉 API Key', '本地 Ollama 留空', v, { secret: true, onAfter: redraw }))
  }
  if (needCustomAsr) {
    channelCard.append(
      settingTextRow('media.asr_base_url', 'Whisper 兼容接口地址', 'OpenAI /audio/transcriptions 兼容地址', v, { placeholder: 'https://api.example.com/v1', onAfter: redraw }),
      settingTextRow('media.asr_model', '语音识别模型名', '', v, { placeholder: 'whisper-1', onAfter: redraw }),
      settingTextRow('media.asr_api_key', '语音识别 API Key', '无鉴权留空', v, { secret: true, onAfter: redraw }))
  }
  if (needLocalAsr) {
    channelCard.append(
      settingTextRow('media.asr_local_python', '本机 faster-whisper Python', '本机 faster-whisper 环境的 python.exe', v, { placeholder: 'D:\\...\\python.exe', onAfter: redraw }),
      settingTextRow('media.asr_local_script', '本机语音识别脚本', '接收音频路径并输出文本的脚本', v, { placeholder: 'D:\\...\\asr_whisper.py', onAfter: redraw }))
  }

  // 折叠区：本地模型与高级设置
  const localBadge = h('span', { class: 'badge badge-muted' }, v['media.vision_auto'] === true ? '已开启探测' : '未开启')
  const refreshModelsAsync = async (force = false) => {
    try {
      const r = await api('/api/system/media/models', force ? { noCache: true } : {})
      detectedModels = (r && r.models) || []
      for (const f of selectFillers) f(detectedModels)
      localBadge.textContent = detectedModels.length ? `已发现 ${detectedModels.length} 个模型` : '未发现本地模型'
      return r
    } catch (e) {
      localBadge.textContent = '探测失败'
      return { ok: false, error: e.message }
    }
  }
  const detectBtn = h('button', {
    class: 'btn btn-ghost btn-sm',
    onclick: async () => {
      detectBtn.disabled = true
      const r = await refreshModelsAsync(true)
      detectBtn.disabled = false
      if (!r.ok) return toast(r.error || '检索失败', 'err')
      toast(`检索到 ${(r.models || []).length} 个本地视觉模型`, 'ok')
    },
  }, '检索本地视觉模型')

  const advBody = h('div', { style: 'padding-top:8px' },
    settingSwitchRow('media.vision_auto', '本地视觉模型探测（Ollama / LM Studio）', '开启后扫描本机可用的视觉模型并加入上方下拉列表', v, { def: false, onAfter: redraw }),
    h('div', { class: 'setting-row', style: 'display:flex;align-items:center;justify-content:space-between;gap:12px;padding:8px 0' },
      h('div', {},
        h('div', { style: 'font-size:12.5px;font-weight:500' }, '手动扫描本机视觉模型'),
        h('div', { class: 'hint' }, '扫描一次本机 Ollama / LM Studio 可用模型并更新下拉选项')),
      h('div', { style: 'display:flex;align-items:center;gap:8px' }, localBadge, detectBtn)),
    settingTextRow('media.ffmpeg_path', 'ffmpeg 路径', '用于合并网页视频音画轨、转换语音格式或抽帧，留空自动查找', v, { placeholder: 'ffmpeg', onAfter: redraw }),
    settingNumberRow('media.video_frames', '视频抽帧张数', '仅在抽帧模式下生效（1～6 张）', v, { min: 1, max: 6, def: 3, unit: '张', onAfter: redraw }))
  if (!needLocalAsr) {
    advBody.append(
      settingTextRow('media.asr_local_python', '本机 faster-whisper Python', '“语音识别方式”选择本机脚本时生效', v, { placeholder: 'D:\\...\\python.exe', onAfter: redraw }),
      settingTextRow('media.asr_local_script', '本机语音识别脚本', '接收音频路径并输出文本的脚本', v, { placeholder: 'D:\\...\\asr_whisper.py', onAfter: redraw }))
  }
  channelCard.append(h('details', { class: 'whitelist-details', style: 'margin-top:8px' },
    h('summary', {}, '本地模型与高级设置（Ollama / faster-whisper / ffmpeg）'),
    advBody))

  if (v['media.vision_auto'] === true) {
    refreshModelsAsync(false)
  }

  frag.append(channelCard)

  // 卡片 3：网络资源搜索与后台分发（补齐 resources.* 上限配置与最近任务查看）
  const jobsBox = h('div', { style: 'margin-top:8px;font-size:12px;color:var(--text-secondary)' }, '点击展开查看最近后台下载任务')
  const loadJobs = async () => {
    jobsBox.textContent = '加载中…'
    try {
      const r = await api('/api/resources/jobs' + accQuery(), { noCache: true })
      const list = (r && r.jobs) || []
      if (!list.length) {
        jobsBox.textContent = '暂无后台下载记录。'
        return
      }
      jobsBox.innerHTML = ''
      for (const j of list.slice(0, 10)) {
        jobsBox.append(h('div', { style: 'display:flex;align-items:center;justify-content:space-between;gap:8px;padding:6px 0;border-bottom:1px solid var(--border-subtle)' },
          h('div', { style: 'min-width:0;flex:1' },
            h('div', { style: 'font-weight:500;color:var(--text-primary);overflow:hidden;text-overflow:ellipsis;white-space:nowrap' }, j.title || j.file_name || j.url),
            h('div', { class: 'hint' }, `${j.delivery || j.kind} · ${j.size_mb ? j.size_mb + ' MB' : '—'}${j.error ? ' · ' + j.error : ''}`)),
          h('span', { class: 'tag ' + (j.status === 'done' ? 'ok' : (j.status === 'failed' ? 'err' : 'warn')) }, j.status)))
      }
    } catch (e) {
      jobsBox.textContent = '加载失败：' + e.message
    }
  }
  const jobsDetails = h('details', { class: 'whitelist-details', style: 'margin-top:8px' },
    h('summary', {}, '最近后台资源下载与分发记录'),
    h('div', { style: 'padding-top:6px' },
      h('button', { class: 'btn btn-ghost btn-sm', onclick: loadJobs }, '刷新任务记录'),
      jobsBox))
  jobsDetails.addEventListener('toggle', () => { if (jobsDetails.open) loadJobs() })

  frag.append(h('div', { class: 'card' },
    h('div', { class: 'card-title' }, '网络资源与视频分发上限'),
    settingNumberRow('resources.image_inline_mb', '图片直发上限', '小于该体积直接发图片段，超出自动转文件发送', v, { min: 0.5, max: 30, step: 0.5, def: 5, unit: 'MB', onAfter: redraw }),
    settingNumberRow('resources.video_inline_mb', '视频直发上限', '小于该体积直接发视频段，超出自动转文件发送', v, { min: 1, max: 100, def: 20, unit: 'MB', onAfter: redraw }),
    settingNumberRow('resources.guest_max_mb', '群友/非主人下载上限', '超出上限中止下载并改为发送原链接', v, { min: 1, max: 200, def: 50, unit: 'MB', onAfter: redraw }),
    settingNumberRow('resources.owner_max_mb', '主人下载上限', '主人拉取大文件或视频的体积上限', v, { min: 10, max: 500, def: 200, unit: 'MB', onAfter: redraw }),
    jobsDetails))

  return frag
}

/* ============================================================
   页面 4：对话与行为（4 个纯粹页签：回复与拆条 / 真实性与语种 / 互动行为 / 表情包与工具）
   ============================================================ */
async function renderChat() {
  const mySeq = _navSeq
  if (pendingSubTab && ['reply', 'truth', 'behavior', 'stickers'].includes(pendingSubTab)) {
    chatActiveTab = pendingSubTab
    pendingSubTab = ''
  }

  const q = () => encodeURIComponent(currentAccount || '')
  const v = (await api('/api/settings/values?account_id=' + q()).catch(() => ({ values: {} }))).values || {}
  if (mySeq !== _navSeq) return
  const main = $('#main')
  main.innerHTML = ''
  const wrap = h('div', { class: 'main-inner' })
  main.append(wrap)

  const syncGroupMap = {
    reply: [['回复', '输出'], '回复与拆条'],
    truth: [['真实', '聊天', '输出'], '真实性与语种'],
    behavior: [['行为'], '互动行为'],
    stickers: [['表情', '工具'], '表情包与工具'],
  }
  const [syncGroups, syncLabel] = syncGroupMap[chatActiveTab] || [['回复'], '对话设置']

  wrap.append(pageHead(
    '对话与行为',
    `控制什么时候回、怎么拆条、互动表情与表情包 · ${accountLabel()}`,
    sectionSyncButton(syncGroups, syncLabel),
    h('button', { class: 'btn btn-ghost btn-sm', onclick: () => go('permissions') }, '前往权限与审批 →'),
  ))

  wrap.append(segmentedTabs([
    ['reply', '① 回复触发与拆条'],
    ['truth', '② 真实性与语种输出'],
    ['behavior', '③ 互动行为（戳一戳 / 贴表情）'],
    ['stickers', '④ 表情包库与内置工具'],
  ], chatActiveTab, (next) => {
    chatActiveTab = next
    renderChat()
  }))

  /* --- Tab 1: 回复触发与拆条 --- */
  if (chatActiveTab === 'reply') {
    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'card-title' }, '基础回复触发'),
      settingSwitchRow('reply.enabled', '回复总开关', '关闭后只记入记忆库，不对外回复', v, { def: true, onAfter: renderChat }),
      settingSwitchRow('reply.owner_always', '主人必回', '主人在任何场合发消息都直接回复，不受群聊限流影响', v, { def: true, onAfter: renderChat }),
      settingSwitchRow('reply.private_always', '私聊必回', '关闭后私聊也要走群聊触发规则', v, { def: true, onAfter: renderChat }),
      settingSwitchRow('reply.poke_wake', '戳一戳算唤醒', '被人戳一戳时触发回复并告知模型', v, { def: true, onAfter: renderChat }),
      settingSwitchRow('reply.at_all_wake', '@所有人也算唤醒', '关闭时只 @全体成员 不会触发回复', v, { def: false, onAfter: renderChat }),
      settingSwitchRow('reply.recall_cancels', '撤回原消息取消思考', '对方撤回时立即终止生成并清理进度', v, { def: true, onAfter: renderChat }),
      settingNumberRow('reply.cooldown_sec', '消息防抖等待', '连发多条消息时等 N 秒合并只回最后一条', v, { min: 0, max: 300, step: 0.5, def: 2, unit: '秒', onAfter: renderChat }),
      settingNumberRow('reply.context_messages', '上下文参考消息数', '回复前附带最近多少条聊天记录；0=不带', v, { min: 0, max: 100, def: 20, unit: '条', onAfter: renderChat }),
      settingSelectRow('reply.long_task_mode', '长任务分段轮次', '达到单轮时间上限后的续跑方式', [
        ['off', '不开启'], ['manual', '手动轮次（等你确认继续）'], ['auto', '自动轮次（自动续跑）'],
      ], v, { def: 'manual', onAfter: renderChat }),
      settingNumberRow('reply.long_task_max_rounds', '自动续跑最大轮次', '仅在「自动轮次」模式生效', v, { min: 1, max: 10, def: 3, unit: '轮', onAfter: renderChat }),
      settingSwitchRow('reply.thinking_progress', '转发阶段进度说明', '在长任务处理期间转发模型真实生成的阶段进度说明', v, { def: false, onAfter: renderChat }),
    ))

    const groupMode = String(v['reply.group_mode'] || 'mention')
    const groupCard = h('div', { class: 'card' },
      h('div', { class: 'card-title' }, '群聊触发与频率控制'),
      settingSelectRow('reply.group_mode', '群聊回复模式', '默认仅回应 @ 与唤醒词，最不容易刷屏', [
        ['mention', '只回应 @ / 唤醒词'], ['smart', '判相关性决定'], ['random', '按概率随机'], ['always', '每条都回'], ['never', '从不主动回'],
      ], v, { def: 'mention', onAfter: renderChat }))
    if (groupMode === 'random') {
      groupCard.append(settingNumberRow('reply.probability', '随机回复概率', '0～1 之间，例如 0.15 表示约 15% 概率接话', v, { min: 0, max: 1, step: 0.05, def: 0.15, onAfter: renderChat }))
    }
    if (groupMode === 'smart') {
      groupCard.append(
        settingNumberRow('reply.relevance_threshold', '相关性阈值', '高于该分数才会主动接话（0～1）', v, { min: 0, max: 1, step: 0.05, def: 0.65, onAfter: renderChat }),
        settingSwitchRow('reply.defer_judge', '二次相关性判定', '模糊消息交给轻量模型再确认一次是否需要接话', v, { def: true, onAfter: renderChat }))
    }
    groupCard.append(
      settingSwitchRow('reply.ignore_other_bots', '忽略群里其他 Bot', '关闭后多个 Bot 可自然接话，受下方窗口上限约束', v, { def: false, onAfter: renderChat }),
      settingNumberRow('reply.group_rate_window_sec', '每人频率时间窗口', '同一群成员在该窗口内的计数周期', v, { min: 1, max: 3600, def: 60, unit: '秒', onAfter: renderChat }),
      settingNumberRow('reply.group_rate_max_msgs', '窗口内每人最多回', '0 = 不限制；按 Bot + 群 + 发送者独立计数', v, { min: 0, max: 500, def: 5, unit: '条', onAfter: renderChat }),
      settingNumberRow('reply.followup_sec', '唤醒后接话保持时间', '一次 @/唤醒词后短时间内无需再次 @', v, { min: 0, max: 120, def: 8, unit: '秒', onAfter: renderChat }),
      settingSwitchRow('reply.followup_sender_only', '接话窗口仅接唤醒者', '开启后窗口内其他群友只进上下文，不单独触发', v, { def: true, onAfter: renderChat }),
      settingSwitchRow('reply.ignore_stickers', '忽略纯表情消息', '只发表情包不触发回复', v, { def: true, onAfter: renderChat }),
      settingSwitchRow('reply.ignore_links_only', '忽略纯链接消息', '只发链接不触发回复', v, { def: true, onAfter: renderChat }),
      settingNumberRow('reply.ignore_min_chars', '过短消息忽略阈值', '少于此字数不主动接话', v, { min: 0, max: 20, def: 2, unit: '字', onAfter: renderChat }),
    )
    wrap.append(groupCard)

    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'card-title' }, '长回复拆条与发送节奏'),
      settingSwitchRow('output.split_enabled', '启用长回复自然拆条', '按句子/换行自然拆成多条，更像真人打字', v, { def: true, onAfter: renderChat }),
      settingNumberRow('output.split_chars', '私聊单条字数上限', '超过该字数开始拆条', v, { min: 10, max: 500, def: 42, unit: '字', onAfter: renderChat }),
      settingNumberRow('output.split_max', '私聊最多拆几条', '避免刷屏', v, { min: 1, max: 20, def: 4, unit: '条', onAfter: renderChat }),
      settingNumberRow('output.group_split_chars', '群聊单条字数上限', '只影响群聊，私聊不受影响', v, { min: 10, max: 500, def: 50, unit: '字', onAfter: renderChat }),
      settingNumberRow('output.group_split_max', '群聊最多拆几条', '防止群内刷屏', v, { min: 1, max: 20, def: 3, unit: '条', onAfter: renderChat }),
      settingNumberRow('output.part_delay_min', '拆条最小间隔', '', v, { min: 0, max: 5, step: 0.05, def: 0.25, unit: '秒', onAfter: renderChat }),
      settingNumberRow('output.part_delay_max', '拆条最大间隔', '', v, { min: 0, max: 5, step: 0.05, def: 0.7, unit: '秒', onAfter: renderChat }),
      settingSwitchRow('output.typing_delay', '模拟真人打字延迟', '按本条字数略微等待后再发出', v, { def: false, onAfter: renderChat }),
    ))

    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'card-title' }, 'QQ 斜杠指令速查'),
      h('div', { class: 'hint', style: 'margin-bottom:8px' }, '群聊不带 @ 对全部 Bot 生效；@ 单个 Bot 只对该 Bot 生效；仅主人/管理员可用。'),
      h('dl', { class: 'kv-grid' },
        h('dt', {}, '/reply on | off | status'), h('dd', {}, '开启/关闭或查看当前聊天的回复状态'),
        h('dt', {}, '/mode mention|smart|random|always|never'), h('dd', {}, '即时切换群聊触发模式'),
        h('dt', {}, '/approve <编号> · /reject <编号>'), h('dd', {}, '主人远程批准或拒绝待审批请求'),
        h('dt', {}, '/status · /help'), h('dd', {}, '查看当前状态与指令列表'))))
    return
  }

  /* --- Tab 2: 真实性与语种输出 --- */
  if (chatActiveTab === 'truth') {
    const langPick = (label, boolKey, targetKey) => {
      const sel = h('select', { class: 's-select' },
        ...[['off', '不转换（保持原文）'], ['zh', '汉语'], ['en', 'English'], ['ja', '日本語']].map(([val, txt]) => h('option', { value: val }, txt)))
      sel.value = v[boolKey] ? (v[targetKey] || 'zh') : 'off'
      sel.addEventListener('change', async () => {
        const val = sel.value
        await saveManyUnified({
          [boolKey]: val !== 'off',
          [targetKey]: val === 'off' ? (v[targetKey] || 'zh') : val,
        }, { values: v, message: '语种设置已更新', onAfter: renderChat })
      })
      return settingRow({ key: boolKey, label, desc: '两项独立配置；选「不转换」即保持模型原始语言', control: sel, onAfterReset: renderChat })
    }

    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'card-title' }, '真实性与工作防幻觉'),
      settingSwitchRow('truth.enabled', '真实性优先', '不知道就直说，不允许编造不存在的事实或执行结果', v, { def: true, onAfter: renderChat }),
      settingSelectRow('truth.work_mode', '工作话题严格模式', '工作/代码/文件类话题强制只讲可验证结果', [
        ['auto', '主人私聊自动识别'], ['always', '始终严格'], ['off', '关闭工作模式'],
      ], v, { def: 'auto', onAfter: renderChat }),
      settingSwitchRow('truth.strict_unknown', '无依据时明确说不确定', '', v, { def: true, onAfter: renderChat }),
      settingSwitchRow('truth.allow_roleplay', '允许社交玩笑与角色扮演', '保留人设语气，但不以编造事实撑人设', v, { def: true, onAfter: renderChat }),
      settingSwitchRow('truth.guard_actions', '拦截“假称已完成”', '无真实工具调用证据却声称已修改/删除时自动拦截纠正', v, { def: true, onAfter: renderChat }),
    ))

    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'card-title' }, '输出语种与内容清洗'),
      langPick('文字回复语种转换', 'chat.text_convert_language', 'chat.text_target_language'),
      langPick('语音合成语种转换', 'voice.language_convert', 'voice.target_language'),
      settingSwitchRow('output.clean_markdown', '自动去除 Markdown 符号', 'QQ 不渲染 **加粗** 等语法，清理后更自然', v, { def: true, onAfter: renderChat }),
      settingSwitchRow('output.sticker_enabled', '允许在输出中附带表情包', '关闭后不发手动或自动配图表情包', v, { def: true, onAfter: renderChat }),
    ))
    return
  }

  /* --- Tab 3: 互动行为（戳一戳 & 贴表情） --- */
  if (chatActiveTab === 'behavior') {
    const emojiOptions = [
      ['qq_smile', '微笑', '无语、礼貌性冷笑、阴阳怪气', '/static/emoji/qq/14.png'],
      ['qq_tease', '调皮', '开玩笑、逗人、不正经', '/static/emoji/qq/12.png'],
      ['qq_laugh', '笑哭', '爆笑、绷不住、觉得离谱', '/static/emoji/qq/182.png'],
      ['qq_eat_candy', '吃糖', '吃糖、甜、围观吃瓜式看戏', '/static/emoji/qq/324.png'],
      ['qq_cover', '捂脸', '没眼看、害羞、替人尴尬', '/static/emoji/qq/264.png'],
      ['qq_peek', '暗中观察', '潜水偷看、悄悄围观', '/static/emoji/qq/269.png'],
      ['qq_melon', '吃瓜', '看热闹、吃瓜围观', '/static/emoji/qq/271.png'],
      ['qq_like', '点赞', '认可、赞同、点个赞', '/static/emoji/qq/201.png'],
      ['qq_heart', '爱心', '喜欢、示好、比心', '/static/emoji/qq/66.png'],
      ['qq_broken', '心碎', '破防、难过、心碎', '/static/emoji/qq/67.png'],
      ['qq_angry', '发怒', '生气、警告、不爽', '/static/emoji/qq/11.png'],
      ['qq_roll', '嫌弃', '嫌弃、白眼、无语', '/static/emoji/qq/323.png'],
      ['qq_cry', '快哭了', '委屈、快哭了、破防边缘', '/static/emoji/qq/107.png'],
      ['qq_wronged', '委屈', '委屈、可怜巴巴', '/static/emoji/qq/106.png'],
      ['qq_shock', '惊恐', '震惊、害怕、被吓到', '/static/emoji/qq/26.png'],
      ['qq_cool', '酷', '耍帅、认可、酷', '/static/emoji/qq/16.png'],
      ['qq_thumb', '赞', '点赞、赞许', '/static/emoji/qq/76.png'],
      ['qq_clap', '鼓掌', '鼓掌、喝彩，也常用来反讽', '/static/emoji/qq/99.png'],
      ['qq_bow', '抱拳', '感谢、承让、告辞', '/static/emoji/qq/118.png'],
      ['qq_ok', 'OK', '收到、同意、没问题', '/static/emoji/qq/124.png'],
      ['qq_touchfish', '摸鱼', '摸鱼、偷懒、划水', '/static/emoji/qq/285.png'],
      ['qq_crack', '裂开', '裂开、崩溃、受不了', '/static/emoji/qq/357.png'],
      ['qq_doge', '汪汪', '狗头、自嘲、单身狗', '/static/emoji/qq/277.png'],
      ['qq_salute', '敬礼', '敬礼、收到、尊敬', '/static/emoji/qq/282.png'],
      ['qq_sweat', '流汗', '流汗、尴尬、无语', '/static/emoji/qq/27.png'],
      ['qq_sleep', '睡', '困、无聊、不想理', '/static/emoji/qq/8.png'],
      ['qq_sad', '难过', '失落、难过', '/static/emoji/qq/15.png'],
      ['qq_rose', '玫瑰', '感谢、示好、送花', '/static/emoji/qq/63.png'],
      ['qq_question', '疑问', '疑惑、不解、质疑', '/static/emoji/qq/32.png'],
      ['qq_shh', '嘘', '保密、安静、别声张', '/static/emoji/qq/33.png'],
      ['qq_goodbye', '再见', '无语到不想聊、生气告别', '/static/emoji/qq/39.png'],
      ['qq_awkward', '尴尬', '尴尬、社死、不好意思', '/static/emoji/qq/10.png'],
      ['qq_cute', '可爱', '可爱、撒娇、夸奖', '/static/emoji/qq/21.png'],
      ['lollipop', '棒棒糖', '哄人、给糖、甜头', '/static/emoji/qq/147.png'],
      ['candy', '🍬', '糖、哄人、甜头', ''],
      ['bolt', '⚡', '电、雷、吐槽、被击中', ''],
    ]
    const defaultHints = Object.fromEntries(emojiOptions.map(([id, , hint]) => [id, hint]))
    const allowed = new Set(v['behavior.emojis'] || [])
    let customHints = {}
    try { customHints = JSON.parse(v['behavior.emoji_hints'] || '{}') || {} } catch {}
    const hintText = (id) => customHints[id] || defaultHints[id] || '点击填写含义'
    const saveHints = () => saveSettingUnified('behavior.emoji_hints', JSON.stringify(customHints), { values: v })

    const editHint = (id, span) => {
      if (span.querySelector('input')) return
      const input = h('input', { type: 'text', value: customHints[id] || defaultHints[id] || '', style: 'width:180px;font-size:11px' })
      span.textContent = ''
      span.append(input)
      input.focus(); input.select()
      let done = false
      const finish = async (ok) => {
        if (done) return; done = true
        if (ok) {
          const val = input.value.trim()
          if (val) customHints[id] = val; else delete customHints[id]
          await saveHints()
        }
        span.textContent = hintText(id)
      }
      input.addEventListener('click', ev => ev.stopPropagation())
      input.addEventListener('keydown', ev => {
        ev.stopPropagation()
        if (ev.key === 'Enter') { ev.preventDefault(); finish(true) }
        if (ev.key === 'Escape') { ev.preventDefault(); finish(false) }
      })
      input.addEventListener('blur', () => finish(true))
    }

    const emojiBoxes = []
    const emojiAll = h('input', { type: 'checkbox' })
    const emojiGrid = h('div', { class: 'form-grid' })
    const syncEmojiAll = () => { emojiAll.checked = emojiOptions.every(([id]) => allowed.has(id)) }
    emojiAll.addEventListener('change', async () => {
      allowed.clear()
      if (emojiAll.checked) for (const [id] of emojiOptions) allowed.add(id)
      for (const cb of emojiBoxes) cb.checked = emojiAll.checked
      syncEmojiAll()
      await saveSettingUnified('behavior.emojis', [...allowed], { values: v })
    })
    for (const [id, face, , iconSrc] of emojiOptions) {
      const cb = h('input', { type: 'checkbox' }); cb.checked = allowed.has(id)
      cb.addEventListener('change', async () => {
        if (cb.checked) allowed.add(id); else allowed.delete(id)
        syncEmojiAll()
        await saveSettingUnified('behavior.emojis', [...allowed], { values: v })
      })
      emojiBoxes.push(cb)
      const hintSpan = h('span', { class: 'muted', style: 'margin-left:8px;font-size:10.5px;cursor:pointer;text-decoration:underline dotted', title: '点击自定义这个表情的含义（全局共用）' }, hintText(id))
      hintSpan.addEventListener('click', ev => { ev.preventDefault(); ev.stopPropagation(); editHint(id, hintSpan) })
      emojiGrid.append(h('label', { class: 'perm-row' }, cb,
        h('span', {}, iconSrc ? h('img', { src: iconSrc, style: 'width:22px;height:22px;vertical-align:middle;margin-right:5px' }) : null, face, hintSpan)))
    }
    syncEmojiAll()

    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'card-title' }, '戳一戳与群贴表情策略'),
      settingSwitchRow('behavior.enabled', '启用互动行为总开关', '戳一戳回戳与给群消息贴表情均受此开关控制', v, { def: true, onAfter: renderChat }),
      settingSwitchRow('behavior.poke_enabled', '被戳时回戳', '关闭后只正常文字回复，不戳回去', v, { def: true, onAfter: renderChat }),
      settingNumberRow('behavior.poke_back_rate', '回戳概率', '避免每次都机械回戳', v, { min: 0, max: 100, def: 35, unit: '%', onAfter: renderChat }),
      settingSwitchRow('behavior.poke_stranger', '允许回戳非主人/管理员', '', v, { def: true, onAfter: renderChat }),
      settingNumberRow('behavior.poke_cooldown_sec', '同一人回戳冷却', '', v, { min: 0, max: 3600, def: 60, unit: '秒', onAfter: renderChat }),
      settingSwitchRow('behavior.react_enabled', '给群消息贴 QQ 表情回应', '仅在群聊生效', v, { def: true, onAfter: renderChat }),
      settingNumberRow('behavior.react_reply_rate', '贴表情触发概率', '0 = 不提供选项，100 = 每轮都由模型决定是否贴', v, { min: 0, max: 100, def: 30, unit: '%', onAfter: renderChat }),
      settingNumberRow('behavior.react_cooldown_sec', '贴表情冷却', '', v, { min: 0, max: 3600, def: 10, unit: '秒', onAfter: renderChat }),
      settingNumberRow('behavior.max_per_hour', '每小时互动总上限', '', v, { min: 1, max: 200, def: 10, unit: '次', onAfter: renderChat }),
    ))
    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'wb-card-head' },
        h('div', { class: 'card-title', style: 'margin:0' }, '允许贴出的 QQ 表情', h('span', { class: 'badge' }, `${emojiOptions.length} 个`)),
        h('label', { style: 'display:flex;align-items:center;gap:6px;font-size:12px;cursor:pointer' }, emojiAll, '全选')),
      h('div', { class: 'hint', style: 'margin-bottom:8px' }, '点击每个表情后面的灰色含义文字可直接修改（所有 Bot 共用同一份含义词典）。'),
      emojiGrid))
    return
  }

  /* --- Tab 4: 表情包库与内置工具 --- */
  const st = await api('/api/stickers/status?account_id=' + q()).catch(() => ({}))
  let qtext = '', scope = '', renderSeq = 0
  const grid = h('div', { class: 'sticker-grid' })

  const openStickerEdit = (it) => {
    const mask = h('div', { class: 'modal-mask' })
    const name = h('input', { type: 'text', class: 'wide', maxlength: '12', value: it.name || '' })
    const tags = h('input', { type: 'text', class: 'wide', placeholder: '逗号分隔', value: (it.tags || []).join(', ') })
    const scopeSel = h('select')
    for (const [key, label] of Object.entries(st.scopes || {})) scopeSel.append(h('option', { value: key }, label))
    scopeSel.value = it.scope || 'owner_only'
    const enabled = h('input', { type: 'checkbox' }); enabled.checked = it.enabled !== false
    const description = h('textarea', { rows: '3' }); description.value = it.description || ''
    const text = h('textarea', { rows: '2' }); text.value = it.text || ''
    const emotion = h('input', { type: 'text', class: 'wide', maxlength: '20', value: it.emotion || '' })
    const meaning = h('textarea', { rows: '3' }); meaning.value = it.meaning || ''
    const useWhen = h('textarea', { rows: '2' }); useWhen.value = it.use_when || ''
    const avoidWhen = h('textarea', { rows: '2' }); avoidWhen.value = it.avoid_when || ''
    const manualHint = h('textarea', { rows: '2', placeholder: '人工描述会作为最高优先级' }); manualHint.value = it.analysis_hint || ''
    const preview = h('img', { src: '/api/stickers/image/' + it.md5 + '?account_id=' + q(), style: 'max-width:110px;max-height:110px;border-radius:8px;display:block;margin-bottom:10px' })
    const close = () => { mask.classList.remove('show'); setTimeout(() => mask.remove(), 160) }
    mask.addEventListener('click', (e) => { if (e.target === mask) close() })

    const analyzeBtn = h('button', {
      class: 'btn btn-ghost',
      onclick: async () => {
        analyzeBtn.disabled = true; analyzeBtn.textContent = '理解中…'
        try {
          const r = await api('/api/stickers/' + it.md5 + '/analyze?account_id=' + q(), { method: 'POST', body: { hint: manualHint.value } })
          if (!r.ok) toast(r.error || '理解失败', 'err')
          else {
            const x = r.item || {}
            description.value = x.description || ''; text.value = x.text || ''; emotion.value = x.emotion || ''
            meaning.value = x.meaning || ''; useWhen.value = x.use_when || ''; avoidWhen.value = x.avoid_when || ''
            tags.value = (x.tags || []).join(', ')
            toast('模型已重新理解，可修改后保存', 'ok')
          }
        } catch (e) { toast(e.message, 'err') }
        finally { analyzeBtn.disabled = false; analyzeBtn.textContent = '重新理解' }
      },
    }, '重新理解')

    const field = (lbl, ctl) => h('div', { class: 'form-row' }, h('label', {}, lbl), ctl)
    mask.append(h('div', { class: 'modal', style: 'width:min(660px,94vw)' },
      h('div', { class: 'modal-head' }, h('div', { class: 'modal-title' }, '编辑表情')),
      h('div', { class: 'modal-body', style: 'max-height:68vh;overflow:auto' },
        preview,
        h('div', { class: 'form-grid' }, field('名字', name), field('标签', tags), field('适用范围', scopeSel), field('启用', enabled)),
        field('画面描述', description), field('图中文字', text), field('主要情绪', emotion),
        field('含义', meaning), field('适合场景', useWhen), field('不适合场景', avoidWhen), field('人工描述（优先参考）', manualHint)),
      h('div', { class: 'modal-foot' },
        h('button', { class: 'btn btn-ghost', onclick: close }, '取消'),
        analyzeBtn,
        h('button', {
          class: 'btn btn-primary',
          onclick: async () => {
            const r = await api('/api/stickers/' + it.md5 + '/update', {
              method: 'POST',
              body: {
                account_id: currentAccount || '', name: name.value.trim(),
                tags: tags.value.split(/[,，]/).map(x => x.trim()).filter(Boolean),
                scope: scopeSel.value || 'owner_only', enabled: enabled.checked,
                description: description.value, text: text.value, analysis_hint: manualHint.value,
                emotion: emotion.value, meaning: meaning.value, use_when: useWhen.value, avoid_when: avoidWhen.value,
              },
            }).catch(e => ({ ok: false, error: e.message }))
            if (!r.ok) return toast(r.error || '保存失败', 'err')
            close(); loadGrid()
          },
        }, '保存'))))
    document.body.append(mask)
    requestAnimationFrame(() => mask.classList.add('show'))
  }

  let curItems = [], drawn = 0, observer = null, imgObserver = null, sentinel = null
  const stickerCard = (it) => {
    const img = h('img', { 'data-src': '/api/stickers/image/' + it.md5 + '?account_id=' + q(), alt: it.name || '', loading: 'lazy', decoding: 'async' })
    imgObserver?.observe(img)
    return h('div', { class: 'sticker-card' },
      img,
      h('div', { class: 'sticker-name' }, it.name || '未命名'),
      h('div', { class: 'muted' }, (it.tags || []).map(x => '#' + x).join(' ')),
      h('div', { class: 'sticker-meaning' }, it.meaning || it.description || '还没理解含义'),
      h('div', { class: 'sticker-actions' },
        h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openStickerEdit(it) }, '编辑'),
        h('button', { class: 'btn btn-ghost btn-sm', onclick: async () => { if (!confirm('删掉这张表情？')) return; await api('/api/stickers/' + it.md5 + '?account_id=' + q(), { method: 'DELETE' }); loadGrid() } }, '删除')))
  }
  const drawNext = (n = 24) => {
    const frag = document.createDocumentFragment()
    const end = Math.min(drawn + n, curItems.length)
    for (; drawn < end; drawn++) frag.append(stickerCard(curItems[drawn]))
    if (sentinel) grid.insertBefore(frag, sentinel); else grid.append(frag)
    if (drawn >= curItems.length && sentinel) { observer?.unobserve(sentinel); sentinel.remove(); sentinel = null }
    else if (sentinel) sentinel.textContent = `已显示 ${drawn}/${curItems.length}，继续下滑加载`
  }
  const loadGrid = async () => {
    const my = ++renderSeq
    observer?.disconnect(); imgObserver?.disconnect()
    sentinel = null; drawn = 0
    grid.innerHTML = '<div class="muted" style="padding:14px">加载表情库…</div>'
    const r = await api('/api/stickers?account_id=' + q() + '&q=' + encodeURIComponent(qtext) + '&scope=' + encodeURIComponent(scope)).catch(() => ({ items: [] }))
    if (my !== renderSeq) return
    curItems = r.items || []
    grid.innerHTML = ''
    if (!curItems.length) { grid.append(h('div', { class: 'muted' }, '还没有表情；可同步 QQ 收藏或手动上传。')); return }
    sentinel = h('div', { class: 'muted', style: 'padding:12px 4px;text-align:center;font-size:11px' }, '')
    grid.append(sentinel)
    imgObserver = new IntersectionObserver((entries) => {
      for (const e of entries) {
        if (e.isIntersecting && e.target.dataset.src && e.target.getAttribute('src') !== e.target.dataset.src) e.target.src = e.target.dataset.src
      }
    }, { root: null, rootMargin: '120px' })
    observer = new IntersectionObserver((entries) => { if (entries.some(e => e.isIntersecting)) drawNext(20) }, { root: grid, rootMargin: '60px' })
    observer.observe(sentinel)
    drawNext(24)
  }

  const search = h('input', { type: 'search', placeholder: '搜名字/标签', oninput: () => { qtext = search.value; clearTimeout(search._t); search._t = setTimeout(loadGrid, 180) } })
  const scopeSel = h('select', { onchange: () => { scope = scopeSel.value; loadGrid() } },
    h('option', { value: '' }, '全部范围'), h('option', { value: 'owner_only' }, '只主人私聊'), h('option', { value: 'private_safe' }, '私聊可用'), h('option', { value: 'group_safe' }, '群聊/私聊可用'), h('option', { value: 'shared' }, '全部可用'))
  const fileInput = h('input', { type: 'file', accept: 'image/*', style: 'display:none' })
  fileInput.addEventListener('change', async () => {
    const f = fileInput.files?.[0]; if (!f) return
    const fd = new FormData(); fd.append('file', f); fd.append('name', f.name.replace(/\.[^.]+$/, '').slice(0, 12)); fd.append('tags', ''); fd.append('scope', 'owner_only'); fd.append('account_id', currentAccount || '')
    const res = await fetch('/api/stickers/upload', { method: 'POST', headers: panelToken ? { 'X-Panel-Token': panelToken } : {}, body: fd })
    const r = await res.json().catch(() => ({ ok: false }))
    if (!r.ok) return toast(r.error || '上传失败', 'err')
    toast('已放进表情库', 'ok'); loadGrid()
  })

  wrap.append(h('div', { class: 'card' },
    h('div', { class: 'card-title' }, '表情包收集与自动配图'),
    settingSwitchRow('stickers.enabled', '启用表情包功能', '', v, { def: true, onAfter: renderChat }),
    settingSwitchRow('stickers.qq_sync', 'QQ 收藏双向同步', 'QQ 收藏与本账号本地表情库互补同步', v, { def: true, onAfter: renderChat }),
    settingSwitchRow('stickers.collect', '自动偷聊天里的表情包', '默认关闭；开启后按每小时上限自动收录', v, { def: false, onAfter: renderChat }),
    settingSwitchRow('stickers.auto_send', '回复后按概率自动配图', '', v, { def: true, onAfter: renderChat }),
    settingNumberRow('stickers.auto_private', '私聊自动配图概率', '', v, { min: 0, max: 100, def: 6, unit: '%', onAfter: renderChat }),
    settingNumberRow('stickers.auto_group', '群聊自动配图概率', '', v, { min: 0, max: 100, def: 12, unit: '%', onAfter: renderChat }),
    settingNumberRow('stickers.cooldown_sec', '同一聊天自动表情冷却', '0 = 不冷却', v, { min: 0, max: 3600, def: 0, unit: '秒', onAfter: renderChat })))

  wrap.append(h('div', { class: 'card sticker-library-card' },
    h('div', { class: 'wb-card-head' },
      h('div', { class: 'card-title', style: 'margin:0' }, '表情库', h('span', { class: 'badge' }, String(st.count || 0))),
      h('div', { style: 'display:flex;gap:6px;flex-wrap:wrap' },
        h('button', {
          class: 'btn btn-ghost btn-sm',
          onclick: async () => {
            if (!confirm('双向同步当前 QQ 收藏？')) return
            const r = await api('/api/stickers/sync_qq?account_id=' + q(), { method: 'POST' }).catch(e => ({ ok: false, error: e.message }))
            if (!r.ok) return toast(r.error || '同步失败', 'err')
            toast(`同步完成：入本地 ${r.added_local}，入 QQ ${r.added_qq}`, 'ok'); loadGrid()
          },
        }, '同步 QQ 收藏'),
        h('button', {
          class: 'btn btn-ghost btn-sm',
          onclick: async () => {
            if (!st.count) return toast('表情库是空的', 'err')
            if (!confirm('重新用视觉模型理解全部表情？耗时较长。')) return
            const r = await api('/api/stickers/analyze_all?account_id=' + q(), { method: 'POST' }).catch(e => ({ ok: false, error: e.message }))
            toast(r.ok ? '已启动后台批量理解任务' : (r.error || '启动失败'), r.ok ? 'ok' : 'err')
          },
        }, '批量 AI 理解'),
        h('button', { class: 'btn btn-primary btn-sm', onclick: () => fileInput.click() }, '上传表情'),
        fileInput)),
    h('div', { class: 'sticker-tools' }, search, scopeSel),
    grid))
  loadGrid()

  wrap.append(h('div', { class: 'card' },
    h('div', { class: 'card-title' }, '内置辅助工具（笔记 / 提醒 / 搜索）'),
    settingSwitchRow('tools.enabled', '启用 Novabot 内置工具调用', '允许模型调用本地笔记、定时提醒等内置函数', v, { def: true, onAfter: renderChat }),
    settingSwitchRow('tools.lazy_select', '按话题按需挂载工具', '减少无关工具占用的上下文 token', v, { def: true, onAfter: renderChat }),
    settingNumberRow('tools.max_per_call', '单轮最多调用工具数', '', v, { min: 1, max: 10, def: 5, unit: '个', onAfter: renderChat }),
    settingNumberRow('tools.timeout_sec', '单个工具超时上限', '', v, { min: 1, max: 600, def: 30, unit: '秒', onAfter: renderChat })))
}

/* ============================================================
   页面 5：独立一级「权限与审批」安全中心（4 标签按请求执行顺序排布）
   ============================================================ */
async function renderPermissionsCenter() {
  const mySeq = _navSeq
  if (pendingSubTab && ['whitelist', 'tiers', 'approval', 'privacy'].includes(pendingSubTab)) {
    permActiveTab = pendingSubTab
    pendingSubTab = ''
  }

  const [valsResp, permData, colStatus] = await Promise.all([
    api('/api/settings/values' + accQuery()).catch(() => ({ values: {} })),
    api('/api/permissions' + accQuery()).catch(() => ({})),
    api('/api/collab/status' + accQuery()).catch(() => ({})),
  ])
  if (mySeq !== _navSeq) return
  const main = $('#main')
  main.innerHTML = ''
  const wrap = h('div', { class: 'main-inner' })
  main.append(wrap)
  const v = valsResp.values || {}

  const syncMap = {
    whitelist: [['白名单', '聊天'], '白名单'],
    approval: [['审批'], '审批策略'],
    privacy: [['隐私'], '隐私隔离'],
  }
  const syncPair = syncMap[permActiveTab]

  wrap.append(pageHead(
    '权限与审批',
    `谁能找她 → 拥有什么能力 (caps) → 敏感动作怎么批 → 隐私防泄露 · ${accountLabel()}`,
    syncPair ? sectionSyncButton(syncPair[0], syncPair[1]) : null,
    h('button', { class: 'btn btn-secondary btn-sm', onclick: () => openSimulatorDrawer() }, '🧪 模拟本轮权限包'),
    h('button', { class: 'btn btn-ghost btn-sm', onclick: () => openApprovalsDrawer() }, `🔔 待审批队列 (${colStatus.pending_count || 0})`),
  ))

  wrap.append(segmentedTabs([
    ['whitelist', '① 主人与接入白名单'],
    ['tiers', '② 聊天权限档位 (caps)'],
    ['approval', '③ 操作审批策略', colStatus.pending_count || ''],
    ['privacy', '④ 隐私隔离边界'],
  ], permActiveTab, (next) => {
    permActiveTab = next
    renderPermissionsCenter()
  }))

  /* --- Tab 1: 主人与接入白名单 --- */
  if (permActiveTab === 'whitelist') {
    const ownerInp = h('input', { type: 'text', class: 'wide s-text', value: String(v['security.owner_qq'] || permData.owner_qq || ''), placeholder: '输入主人 QQ 号' })
    const saveOwnerBtn = h('button', {
      class: 'btn btn-primary btn-sm',
      onclick: async () => {
        const r = await api('/api/system/owner', { method: 'POST', body: { qq: ownerInp.value.trim(), account_id: currentAccount } }).catch(e => ({ ok: false, error: e.message }))
        if (!r.ok) return toast(r.error || '保存失败', 'err')
        toast(currentAccount ? '当前 Bot 主人 QQ 已更新' : '全局主人 QQ 已更新并同步到所有 Bot', 'ok')
        renderPermissionsCenter()
      },
    }, '保存')

    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'card-title' }, '主人身份识别'),
      settingRow({
        key: 'security.owner_qq',
        label: '主人 QQ 号',
        desc: currentAccount ? '仅修改当前 Bot 的主人 QQ；主人在任何聊天都拥有「主人权限」档' : '在「全部」视图保存将同步更新全局默认及所有 Bot 的主人 QQ',
        control: h('div', { style: 'display:flex;gap:8px;align-items:center' }, ownerInp, saveOwnerBtn),
        onAfterReset: renderPermissionsCenter,
      }),
      settingTextRow('chat.owner_title', '对主人的默认称呼', '人格卡未单独填称呼时使用，如：主人 / 老师 / 老板', v, { placeholder: '主人', onAfter: renderPermissionsCenter })))

    wrap.append(h('div', { class: 'card' },
      h('div', { class: 'card-title' }, '私聊与群聊接入白名单'),
      settingSelectRow('chat.private_access', '私聊接入策略', '决定哪些 QQ 可以私聊 Bot（主人与管理员始终允许）', [
        ['all', '所有人都回'], ['whitelist', '仅白名单 QQ'], ['owner', '只回主人'], ['off', '关闭全部私聊'],
      ], v, { def: 'all', onAfter: renderPermissionsCenter }),
      settingSelectRow('chat.group_access', '群聊接入策略', '决定哪些 QQ 群允许 Bot 接入回复', [
        ['all', '所有群'], ['whitelist', '仅白名单群'], ['off', '关闭全部群聊'],
      ], v, { def: 'all', onAfter: renderPermissionsCenter }),
      h('div', { style: 'margin-top:10px;display:flex;flex-direction:column;gap:8px' },
        buildWhitelistEditor('security.private_whitelist', '私聊白名单（QQ 号）', v, renderPermissionsCenter),
        buildWhitelistEditor('security.group_whitelist', '群白名单（群号）', v, renderPermissionsCenter))))
    return
  }

  /* --- Tab 2: 聊天权限档位 (PermissionService 唯一权限源) --- */
  if (permActiveTab === 'tiers') {
    const data = permData
    const profiles = data.profiles || {}
    const customTiers = data.custom_tiers || []
    const tierKeys = ['tier1', ...customTiers]
    let activeTier = 'owner'
    const tierTabs = h('div', { class: 'perm-tabs' })
    const editor = h('div', { class: 'card perm-editor' })
    const tierLabel = (key) => profiles[key]?.name || key

    const drawEditor = () => {
      tierTabs.innerHTML = ''
      for (const key of ['owner', 'admin', 'tier1', ...customTiers]) {
        tierTabs.append(h('button', {
          class: 'btn ' + (activeTier === key ? 'btn-primary' : 'btn-ghost') + ' btn-sm',
          onclick: () => { activeTier = key; drawEditor() },
        }, tierLabel(key)))
      }
      const p = profiles[activeTier] || {}
      const checks = {}
      editor.innerHTML = ''
      editor.append(h('div', { class: 'card-title' }, `${p.name || activeTier} (${activeTier})`))
      let nameInput = null
      if (customTiers.includes(activeTier)) {
        nameInput = h('input', { type: 'text', value: String(p.name || ''), style: 'width:220px' })
        editor.append(settingRow({ label: '自定义档位名称', control: nameInput, compact: true }))
      }
      for (const [cap, label] of Object.entries(data.cap_labels || {})) {
        const sw = h('div', { class: 'switch' + (p[cap] ? ' on' : '') })
        sw.addEventListener('click', () => sw.classList.toggle('on'))
        checks[cap] = sw
        editor.append(settingRow({ label, desc: `能力标识：caps.${cap}`, control: sw, compact: true }))
      }
      const actions = h('div', { class: 'plugin-actions', style: 'margin-top:12px' },
        h('button', {
          class: 'btn btn-primary btn-sm',
          onclick: async () => {
            const values = {}
            for (const [k, sw] of Object.entries(checks)) values[k] = sw.classList.contains('on')
            const r = await api('/api/permissions/profile' + accQuery(), {
              method: 'POST',
              body: { key: activeTier, values, name: nameInput ? nameInput.value.trim() : (p.name || '') },
            })
            if (!r.ok) return toast(r.error || '保存失败', 'err')
            toast('权限档已保存，下一轮立即生效', 'ok')
            renderPermissionsCenter()
          },
        }, '保存这一档'))
      if (customTiers.includes(activeTier)) {
        actions.append(h('button', {
          class: 'btn btn-ghost btn-sm',
          onclick: async () => {
            if (!confirm(`删除「${p.name || activeTier}」这个档位？`)) return
            const r = await api('/api/permissions/tier/delete' + accQuery(), { method: 'POST', body: { key: activeTier } })
            if (!r.ok) return toast(r.error || '删除失败', 'err')
            toast('档位已删除', 'ok'); activeTier = 'tier1'; renderPermissionsCenter()
          },
        }, '删除这个档位'))
      }
      editor.append(actions)
    }
    drawEditor()

    const tierName = h('input', { type: 'text', placeholder: '输入新档位名称，如：熟人只读档', style: 'width:220px' })
    const tierCard = h('div', { class: 'card' },
      h('div', { class: 'wb-card-head' },
        h('div', { class: 'card-title', style: 'margin:0' }, '自定义权限档管理'),
        h('div', { style: 'display:flex;gap:8px;align-items:center' }, tierName,
          h('button', {
            class: 'btn btn-primary btn-sm',
            onclick: async () => {
              const r = await api('/api/permissions/tier/add' + accQuery(), { method: 'POST', body: { name: tierName.value.trim() } })
              if (!r.ok) return toast(r.error || '添加失败', 'err')
              toast('自定义档位已添加', 'ok'); renderPermissionsCenter()
            },
          }, '新增档位'))),
      h('div', { class: 'hint' }, 'DSH 与反重力衍生联动均严格以本页布尔 cap 为唯一权限来源，未勾选的能力在底层 Hook 与接口层全部强拦截。'))

    const adminRows = h('div', { class: 'perm-chat-list' })
    for (const qq of (data.admins || [])) {
      adminRows.append(h('div', { class: 'perm-chat-row' },
        h('div', { class: 'perm-chat-name' }, qq, h('div', { class: 'muted', style: 'font-size:10px' }, '管理员档位')),
        h('button', {
          class: 'btn btn-ghost btn-sm',
          onclick: async () => {
            const r = await api('/api/permissions/admin' + accQuery(), { method: 'POST', body: { qq, enabled: false } })
            if (!r.ok) return toast(r.error || '移除失败', 'err')
            toast('已移出管理员', 'ok'); renderPermissionsCenter()
          },
        }, '移除')))
    }
    if (!(data.admins || []).length) adminRows.append(h('div', { class: 'muted' }, '暂无管理员'))
    const adminQq = h('input', { type: 'text', placeholder: 'QQ 号', style: 'width:150px' })
    const adminCard = h('div', { class: 'card' },
      h('div', { class: 'card-title' }, '管理员名单'),
      h('div', { class: 'hint', style: 'margin-bottom:8px' }, '管理员默认具备白名单通行权；实际读写删与命令能力严格以「管理员权限」档的勾选为准。'),
      adminRows,
      h('div', { class: 'perm-chat-row' }, adminQq, h('button', {
        class: 'btn btn-primary btn-sm',
        onclick: async () => {
          const r = await api('/api/permissions/admin' + accQuery(), { method: 'POST', body: { qq: adminQq.value.trim(), enabled: true } })
          if (!r.ok) return toast(r.error || '添加失败', 'err')
          toast('已添加管理员', 'ok'); renderPermissionsCenter()
        },
      }, '添加管理员')))

    const userRows = h('div', { class: 'perm-chat-list' })
    for (const [qq, tier] of Object.entries(data.users || {})) {
      const usel = h('select', {}, ...tierKeys.map(x => h('option', { value: x, selected: tier === x || null }, tierLabel(x))))
      usel.addEventListener('change', async () => {
        const r = await api('/api/permissions/user' + accQuery(), { method: 'POST', body: { qq, tier: usel.value } })
        toast(r.ok ? '用户档位已更新' : (r.error || '失败'), r.ok ? 'ok' : 'err')
      })
      userRows.append(h('div', { class: 'perm-chat-row' },
        h('div', { class: 'perm-chat-name' }, qq),
        h('div', { style: 'display:flex;gap:6px;align-items:center' }, usel,
          h('button', {
            class: 'btn btn-ghost btn-sm',
            onclick: async () => {
              await api('/api/permissions/user' + accQuery(), { method: 'POST', body: { qq, tier: '' } })
              toast('已删除绑定', 'ok'); renderPermissionsCenter()
            },
          }, '移除'))))
    }
    const newQq = h('input', { type: 'text', placeholder: 'QQ 号', style: 'width:140px' })
    const newTier = h('select', {}, ...tierKeys.map(x => h('option', { value: x }, tierLabel(x))))
    const userCard = h('div', { class: 'card' },
      h('div', { class: 'card-title' }, '按 QQ 账号绑定档位'),
      h('div', { class: 'hint', style: 'margin-bottom:8px' }, '权限跟 QQ 走，无论在私聊还是群聊均按此处绑定生效。'),
      userRows,
      h('div', { class: 'perm-chat-row' }, newQq, newTier, h('button', {
        class: 'btn btn-primary btn-sm',
        onclick: async () => {
          const r = await api('/api/permissions/user' + accQuery(), { method: 'POST', body: { qq: newQq.value.trim(), tier: newTier.value } })
          if (!r.ok) return toast(r.error || '保存失败', 'err')
          toast('账号权限已保存', 'ok'); renderPermissionsCenter()
        },
      }, '绑定档位')))

    const chatRows = h('div', { class: 'perm-chat-list' })
    for (const c of (data.chats || []).slice(0, 60)) {
      const sel = h('select', {},
        h('option', { value: '' }, '默认 (tier1)'),
        ...tierKeys.map(x => h('option', { value: x, selected: data.overrides?.[c.key] === x || null }, tierLabel(x))))
      sel.addEventListener('change', async () => {
        const r = await api('/api/permissions/override' + accQuery(), { method: 'POST', body: { key: c.key, tier: sel.value } })
        toast(r.ok ? '已更新' : (r.error || '失败'), r.ok ? 'ok' : 'err')
      })
      chatRows.append(h('div', { class: 'perm-chat-row' },
        h('div', { class: 'perm-chat-name' }, c.title || c.chat_id, h('div', { class: 'muted', style: 'font-size:10px' }, `${c.account_id} · ${c.chat_type}`)), sel))
    }
    const chatCard = h('div', { class: 'card' },
      h('div', { class: 'card-title' }, '按单个聊天/群聊覆盖档位', h('span', { class: 'badge' }, String(Object.keys(data.overrides || {}).length))),
      chatRows.children.length ? chatRows : h('div', { class: 'muted' }, '白名单内暂无聊天记录'))

    wrap.append(tierCard, tierTabs, editor, adminCard, userCard, chatCard)
    return
  }

  /* --- Tab 3: 统一操作审批策略 --- */
  if (permActiveTab === 'approval') {
    if (typeof buildUnifiedApprovalCard === 'function') {
      wrap.append(buildUnifiedApprovalCard(v, renderPermissionsCenter))
    }
    return
  }

  /* --- Tab 4: 隐私隔离边界 --- */
  wrap.append(h('div', { class: 'card' },
    h('div', { class: 'card-title' }, '跨会话隐私隔离与防泄露'),
    settingSwitchRow('privacy.enabled', '启用隐私隔离', '群聊与他人私聊读不到主人私聊内容，输出层同步防泄露检查', v, { def: true, onAfter: renderPermissionsCenter }),
    settingSwitchRow('privacy.cross_private', '允许同一个人跨私聊回忆', '默认关闭；仅限同一个人自己的私聊记忆', v, { def: false, onAfter: renderPermissionsCenter }),
    settingSwitchRow('privacy.profile_detail', '群聊允许带人物公开画像', '仅限昵称/别名/公开画像，绝不包含私聊原文', v, { def: true, onAfter: renderPermissionsCenter }),
    settingSwitchRow('privacy.documents', '普通对话允许带知识文档', '默认关闭；文档没有会话来源隔离', v, { def: false, onAfter: renderPermissionsCenter }),
    settingSwitchRow('privacy.block_contacts', '自动脱敏联系方式', '拦截手机号、邮箱等敏感联系信息外泄', v, { def: true, onAfter: renderPermissionsCenter }),
    settingSelectRow('privacy.leak_action', '检测到敏感泄露时的处理', '', [
      ['refuse', '拦截并改写为拒绝回答'], ['off', '仅写日志不拦截'],
    ], v, { def: 'refuse', onAfter: renderPermissionsCenter }),
  ))
}
