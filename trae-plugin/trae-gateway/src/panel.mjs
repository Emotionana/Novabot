// 签到 / 成长任务：对齐官方桌面端 AuthService 与成长中心接口。
//
// 接口来源（对 yreidev/workbuddy2api-panel 的 internal/upstream/client.go 与 tasks.go 核对）：
//   POST /v2/billing/meter/checkin-activity-status   查签到状态（活动是否开启、今天是否签过、连登天数）
//   POST /v2/billing/meter/daily-checkin             执行签到
//   GET  /v2/activity/growth/tasks                   成长任务列表（含进度与领取状态）
//   POST /v2/activity/growth/tasks/<task_code>/claim 领奖（task_code 在路径里）
//
// 两个域都带 /v2；认证沿用站点已有的 Bearer token 与计费头，不额外引入设备令牌。
import { ensureToken, getAuth } from './auth.mjs';
import { billingHeaders } from './headers.mjs';

export class PanelError extends Error {
  constructor(message, extra = {}) {
    super(message);
    this.name = 'PanelError';
    Object.assign(this, extra);
  }
}

/** 带超时的 fetch，失败统一转成可读错误。 */
async function call(cfg, site, path, { method = 'GET', body = null, timeoutMs } = {}) {
  const siteCfg = cfg.sites[site];
  const ms = timeoutMs ?? cfg.timeouts?.metaMs ?? 30000;
  const auth = getAuth(site);
  const ac = new AbortController();
  const timer = setTimeout(() => ac.abort(), ms);
  let res;
  let text;
  try {
    res = await fetch(siteCfg.billingBase + path, {
      method,
      headers: billingHeaders(siteCfg, auth),
      body: body === null ? undefined : JSON.stringify(body),
      signal: ac.signal,
    });
    text = await res.text();
  } catch (e) {
    clearTimeout(timer);
    const expired = e?.name === 'AbortError';
    throw new PanelError(
      `[${site}] ${expired ? `请求超时（${ms}ms）` : `请求失败：${e?.message || e}`}`,
      { status: expired ? 504 : 502, site },
    );
  } finally {
    clearTimeout(timer);
  }
  let json;
  try {
    json = JSON.parse(text);
  } catch {
    throw new PanelError(`[${site}] 返回无法解析（HTTP ${res.status}）`, { status: 502, site });
  }
  if (json.code !== 0) {
    throw new PanelError(`[${site}] code=${json.code}：${String(json.msg || '').slice(0, 160)}`, {
      status: 502,
      site,
      code: json.code,
    });
  }
  return json.data ?? {};
}

/** 该站点是否支持签到（需要 billingBase）。 */
export function supportsPanel(cfg, site) {
  return Boolean(cfg.sites?.[site]?.billingBase);
}

/** 查签到状态。 */
export async function checkinStatus(cfg, site, accountId = null) {
  await ensureToken(cfg, site, { accountId });
  const d = await call(cfg, site, '/v2/billing/meter/checkin-activity-status', { method: 'POST', body: {} });
  return {
    active: d.active === true,
    today_checked_in: d.today_checked_in === true,
    streak_days: Number(d.streak_days) || 0,
    daily_credit: Number(d.daily_credit) || 0,
    today_credit: Number(d.today_credit) || 0,
    next_streak_day: Number(d.next_streak_day) || 0,
    streak_bonus_days: Number(d.streak_bonus_days) || 0,
    streak_bonus_credit: Number(d.streak_bonus_credit) || 0,
    checkin_dates: Array.isArray(d.checkin_dates) ? d.checkin_dates : [],
  };
}

/** 执行签到。今天已签过时按「未执行」返回，不当作失败。 */
export async function doCheckin(cfg, site, accountId = null) {
  const st = await checkinStatus(cfg, site, accountId);
  if (!st.active) return { checked: false, reason: '签到活动未开启', status: st };
  if (st.today_checked_in) return { checked: false, reason: '今天已签到', status: st };
  const d = await call(cfg, site, '/v2/billing/meter/daily-checkin', { method: 'POST', body: {} });
  const after = await checkinStatus(cfg, site, accountId).catch(() => null);
  return {
    checked: true,
    credit: Number(d.credit) || Number(st.daily_credit) || 0,
    status: after || st,
  };
}

/** 成长任务列表。 */
export async function growthTasks(cfg, site, accountId = null) {
  await ensureToken(cfg, site, { accountId });
  const d = await call(cfg, site, '/v2/activity/growth/tasks', { method: 'GET' });
  const list = Array.isArray(d.tasks) ? d.tasks : [];
  // 双协议：国服用 task_code/accept_status/progress；国际服用 code/status，且无进度字段。
  // 统一成一套对外形状，前端不用关心站点。
  return list.map((t) => {
    const rawStatus = t.accept_status || t.status || '';
    // 国服：claimed / accepted（待办）/ available
    // 国际版：done / available / claimed
    const done = rawStatus === 'claimed' || rawStatus === 'done' || rawStatus === 'completed';
    const cur = Number(t.progress?.current) || 0;
    const tgt = Number(t.progress?.target) || 0;
    return {
      task_code: t.task_code || t.code || '',
      title: t.title || '',
      desc: t.task_desc || t.description || '',
      task_type: t.task_type || '',
      level_name: t.level_name || '',
      reward_credit: Number(t.reward_credit) || 0,
      reward_energy: Number(t.reward_energy) || 0,
      reward_buddy: t.reward_buddy === true,
      accept_status: done ? 'claimed' : rawStatus,
      status_raw: rawStatus,
      current: cur,
      target: tgt,
      // 国际版不返回进度，用「已完成 / 待完成」二元表达
      binary: tgt === 0,
      jump_url: t.jump_url || t.url || '',
      icon_url: t.icon_url || '',
    };
  });
}

/** 领取单个任务奖励。 */
export async function claimTask(cfg, site, taskCode, accountId = null) {
  if (!taskCode || !/^[A-Za-z0-9_.-]+$/.test(taskCode)) {
    throw new PanelError('task_code 非法', { status: 400, site });
  }
  await ensureToken(cfg, site, { accountId });
  const d = await call(cfg, site, `/v2/activity/growth/tasks/${encodeURIComponent(taskCode)}/claim`, {
    method: 'POST',
    body: {},
  });
  return { claimed: true, task_code: taskCode, credit: Number(d.credit) || 0, raw: d };
}

// ────────────────────────────────────────────────────────────
// 以下为成长中心扩展能力：连登、抽奖、热力图、猫猫旅行、Buddy。
// 接口在 webJSON 域（Referer 指向 /profile/growth-center），与 billing 域不同。
// 实测（2026-11，cn-cli）：补偿与新手礼包接口在国服返回 404，属国际版专属，故不实现。
// ────────────────────────────────────────────────────────────

/** 成长中心域请求：带页面 Referer，与 billing 头不同。 */
async function growthCall(cfg, site, path, { method = 'GET', body = null, timeoutMs } = {}) {
  const siteCfg = cfg.sites[site];
  const ms = timeoutMs ?? cfg.timeouts?.metaMs ?? 30000;
  const auth = getAuth(site);
  const ac = new AbortController();
  const timer = setTimeout(() => ac.abort(), ms);
  let res;
  let text;
  try {
    res = await fetch(siteCfg.billingBase + '/v2' + path, {
      method,
      headers: {
        ...billingHeaders(siteCfg, auth),
        Referer: siteCfg.origin + '/profile/growth-center',
        'X-Requested-With': 'XMLHttpRequest',
      },
      body: body === null ? undefined : JSON.stringify(body),
      signal: ac.signal,
    });
    text = await res.text();
  } catch (e) {
    clearTimeout(timer);
    const expired = e?.name === 'AbortError';
    throw new PanelError(`[${site}] ${expired ? `请求超时（${ms}ms）` : `请求失败：${e?.message || e}`}`, {
      status: expired ? 504 : 502,
      site,
    });
  } finally {
    clearTimeout(timer);
  }
  let json;
  try {
    json = JSON.parse(text);
  } catch {
    throw new PanelError(`[${site}] 返回无法解析（HTTP ${res.status}）`, { status: 502, site });
  }
  if (json.code !== 0) {
    throw new PanelError(`[${site}] code=${json.code}：${String(json.msg || '').slice(0, 160)}`, {
      status: 502,
      site,
      code: json.code,
    });
  }
  return json.data ?? {};
}

/** 一次性 client_token：上游用于防重放，按时间戳 + 随机数生成。 */
function clientToken(tag) {
  const rnd = Math.random().toString(36).slice(2, 11);
  return `${tag}-${Date.now()}-${rnd}`;
}

/** 连登完整状态（天数、累计、各档位兑换情况）。 */
export async function streakStatus(cfg, site, accountId = null) {
  await ensureToken(cfg, site, { accountId });
  const d = await growthCall(cfg, site, '/activity/growth/streak');
  const s = d.streak || {};
  const rs = d.redemption_status || {};
  // 国服 tiers 在顶层；国际版塞在 redemption_status.tiers 里，奖赏还多了 energy/cards/chances。
  const tiers = Array.isArray(d.tiers) ? d.tiers
    : Array.isArray(rs.tiers) ? rs.tiers : [];
  // 连登天数必须从签到接口取：growth/streak 返回的 streak.days 恒为 0，
  // 直接透传会让控制台显示「连登 0 天」，并让所有档位都判定为未解锁而永远
  // 无法兑换（unlocked = days >= 档位天数）。这里先试签到接口的 streak_days，
  // 拿不到才退回原字段；raw_days 保留上游原值便于排查。
  const rawDays = Number(s.days) || 0;
  let days = rawDays;
  try {
    const ck = await checkinStatus(cfg, site, accountId);
    const real = Number(ck.streak_days);
    if (Number.isFinite(real) && real > 0) days = real;
  } catch { /* 签到接口不可用时保留原值 */ }

  return {
    days,
    raw_days: rawDays,
    // 国服 month_total；国际版 month_total_days
    month_total: Number(s.month_total ?? s.month_total_days) || 0,
    next_tier: s.next_tier || '',
    next_tier_remaining: Number(s.next_tier_remaining) || 0,
    makeup_cards: d.makeup_cards || null,
    tiers: tiers.map((t) => ({
      tier: t.tier || '',
      days: Number(t.days) || 0,
      credit: Number(t.credit) || 0,
      energy: Number(t.energy) || 0,
      cards: Number(t.cards) || 0,
      chances: Number(t.chances) || 0,
    })),
    redemption_status: rs,
    raw: d,
  };
}

/** 兑换连登档位（tier: 7d / 14d / 28d）。未解锁时上游返回 403。 */
export async function redeemStreak(cfg, site, tier, accountId = null) {
  if (!/^(7d|14d|28d)$/.test(String(tier || ''))) {
    throw new PanelError('tier 必须是 7d / 14d / 28d', { status: 400, site });
  }
  await ensureToken(cfg, site, { accountId });
  await growthCall(cfg, site, '/activity/growth/redeem', {
    method: 'POST',
    body: { tier, client_token: clientToken('redeem-' + tier) },
  });
  return { redeemed: true, tier };
}

/**
 * 次数为 0 时算出「下一次从哪拿得到抽奖次数」。
 *
 * 抽奖次数没有任何直接购买/签到入口，唯一来源是连登兑换的档位奖励（各档
 * chances 字段）。次数为 0 时用户唯一能做的是等某档解锁再兑换，所以这里
 * 查一次连登状态，挑出「未兑换且奖励含 chances」的最近一档，连同还差多少
 * 天一起返回，让前端能解释灰按钮的成因，而不是干巴巴写「暂无次数」。
 *
 * 失败一律返回 null——这只是给 UI 的附加信息，不该让查抽奖本身失败。
 */
async function nextChanceFrom(cfg, site, accountId) {
  try {
    const st = await streakStatus(cfg, site, accountId);
    const rs = st.redemption_status || {};

    // 真实连登天数必须从签到接口取：growth/streak 返回的 days 恒为 0，
    // 直接用它算「还差几天」会得出还差整整 28 天这种离谱数字。
    // allStreak 里踩过同一个坑，这里同样先试 checkinStatus、失败再退回 st.days。
    let days = null;
    try {
      const ck = await checkinStatus(cfg, site, accountId);
      days = Number(ck.streak_days);
      if (!Number.isFinite(days)) days = null;
    } catch { /* 拿不到就用 st.days 兜底 */ }
    if (days == null) days = Number(st.days) || 0;

    const candidates = (st.tiers || [])
      .filter((t) => (Number(t.chances) || 0) > 0)
      .filter((t) => Number(rs[`tier_${t.tier}_count`] || 0) <= 0)
      .sort((a, b) => a.days - b.days);
    if (!candidates.length) return null;
    const t = candidates[0];
    const remaining = Math.max(0, t.days - days);
    return { tier: t.tier, remaining, chances: Number(t.chances) || 0, days };
  } catch {
    return null;
  }
}

/** 抽奖：先查剩余次数，再抽一次。 */
export async function lottery(cfg, site, { draw = false, accountId = null } = {}) {
  await ensureToken(cfg, site, { accountId });
  const sum = await growthCall(cfg, site, '/activity/growth/lottery/summary');
  const chances = Number(sum.chances) || 0;
  const enabled = sum.module?.enabled === true;
  if (!draw) {
    // 仅在确实没有次数时才多打一次连登接口，有次数时不为这点提示付额外请求。
    const next = chances <= 0 ? await nextChanceFrom(cfg, site, accountId) : null;
    return { chances, enabled, drawn: false, next_chance: next };
  }
  if (!enabled) throw new PanelError('抽奖活动未开启', { status: 400, site });
  if (chances <= 0) throw new PanelError('没有抽奖次数', { status: 400, site });
  const prize = await growthCall(cfg, site, '/activity/growth/lottery/draw', {
    method: 'POST',
    body: { client_token: clientToken('draw') },
  });
  const after = await growthCall(cfg, site, '/activity/growth/lottery/summary').catch(() => null);
  return { chances: Number(after?.chances) || 0, enabled, drawn: true, prize };
}

/** 签到热力图（近一年每日签到情况）。 */
export async function heatmap(cfg, site, accountId = null) {
  await ensureToken(cfg, site, { accountId });
  const d = await growthCall(cfg, site, '/activity/growth/heatmap');
  return { cells: Array.isArray(d.cells) ? d.cells : [] };
}

/** 猫猫旅行状态。 */
export async function travelStatus(cfg, site, accountId = null) {
  await ensureToken(cfg, site, { accountId });
  const d = await growthCall(cfg, site, '/activity/growth/buddy/travel/status');
  // 可选目的地必须从 travel/config 取：travel/status 在旅行途中不返回 locations
  // （daily_limit_reached=true 时恒为 undefined），拿它当来源会让「派出」永远
  // 报「没有可选目的地」。config 里的列表与旅行状态无关，任何时刻都能拿到。
  let locations = Array.isArray(d.locations) ? d.locations : [];
  if (!locations.length) {
    try {
      const c = await growthCall(cfg, site, '/activity/growth/buddy/travel/config');
      if (Array.isArray(c.locations)) locations = c.locations;
    } catch { /* config 不可用时保留 status 里的值 */ }
  }
  return {
    state: d.state || 'unknown',
    buddy_id: d.buddy_id ?? null,
    // 归一化：只保留前端选目的地需要的字段，避免把 preview_photos 等大字段
    // 逐账号塞进 /panel/all 的响应里。
    locations: locations.map((l) => ({
      id: Number(l.id),
      code: l.code || '',
      name: l.name || '',
      duration_hours_min: Number(l.duration_hours_min) || 0,
      duration_hours_max: Number(l.duration_hours_max) || 0,
      reward_credit_min: Number(l.reward_credit_min) || 0,
      reward_credit_max: Number(l.reward_credit_max) || 0,
    })),
    raw: d,
  };
}

/** 猫猫旅行：出发 / 领取到站奖励。 */
export async function travelAction(cfg, site, action, locationId = null, accountId = null) {
  await ensureToken(cfg, site, { accountId });
  if (action === 'depart') {
    if (!Number.isInteger(locationId)) throw new PanelError('depart 需要 location_id', { status: 400, site });
    await growthCall(cfg, site, '/activity/growth/buddy/travel/depart', {
      method: 'POST',
      body: { location_id: locationId },
    });
    return { departed: true, location_id: locationId };
  }
  if (action === 'claim') {
    const d = await growthCall(cfg, site, '/activity/growth/buddy/travel/claim', { method: 'POST', body: {} });
    return { claimed: true, credit: Number(d.credit) || 0 };
  }
  throw new PanelError('action 必须是 depart 或 claim', { status: 400, site });
}

/** Buddy（AI 伙伴）信息。 */
export async function buddyInfo(cfg, site, accountId = null) {
  await ensureToken(cfg, site, { accountId });
  const d = await growthCall(cfg, site, '/activity/growth/buddy/info');
  const b = d.buddy || {};
  return {
    has_buddy: Boolean(d.buddy),
    instance_id: b.instance_id ?? null,
    name: b.name || '',
    level: Number(b.level) || 0,
    energy: Number(b.energy) || 0,
    raw: d,
  };
}

/** 解锁 Buddy：同意协议 → 领养第一只。 */
export async function unlockBuddy(cfg, site, accountId = null) {
  await ensureToken(cfg, site, { accountId });
  await growthCall(cfg, site, '/activity/growth/buddy/agreement', { method: 'POST', body: { agree: true } });
  await growthCall(cfg, site, '/activity/growth/buddy/first', { method: 'POST', body: {} });
  return { unlocked: true };
}
