// 全号编排（multi-account orchestration）。
//
// 背景：panel.mjs 里每个函数都带 accountId 参数，但控制台 HTTP 层从来没传，
// 所以所有面板动作永远只作用于 pickAccount() 选中的「当前那一个号」。
// 5 个号的池子，签到/领奖/连登兑换实际只跑 1 个，其余 4 个每天白扔。
//
// 上游 yreidev / misakano7545 的做法都是 for 池里每个账号 逐个执行，本文件补齐这一层。
//
// 安全约定：
//   1. 账号之间强制延迟（默认 800ms，对齐上游 travelAccountDelay），避免触发风控
//   2. 只做「官方客户端本来就会做」的动作：签到、领已达标奖励、兑换已解锁档位、抽奖
//   3. 不伪造授权/支付/订阅类事件（关注公众号、连接器授权等一律跳过）
//   4. 每个动作独立 try/catch，单号失败不影响其余账号
import { listAccounts, isUsable } from './pool.mjs';
import {
  checkinStatus, doCheckin, growthTasks, claimTask,
  streakStatus, redeemStreak, lottery,
  travelStatus, travelAction, buddyInfo,
} from './panel.mjs';

/** 账号间延迟（毫秒）：对齐上游 travelAccountDelay / activityAccountDelay。 */
const ACCOUNT_DELAY = Number(process.env.WB_PANEL_ALL_DELAY ?? 800);

/** 睡眠。 */
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/**
 * 需要人工操作、脚本不该碰的任务白名单（上游同样跳过）。
 *
 * - wb_wechat_oa_subscribe_task：关注公众号，真实订阅行为
 * - Expert_lighthouse / Expert_Philanthropy：连接器授权、真实捐款
 */
const MANUAL_ONLY = new Set([
  'wb_wechat_oa_subscribe_task',
  'Expert_lighthouse',
  'Expert_Philanthropy',
]);

/** 档位与天数的固定映射（上游 redemption_status 缺 days 字段时兜底）。 */
const TIERS_DAYS = { '7d': 7, '14d': 14, '28d': 28 };

/** 连登档位按天数从高到低尝试，避免小档位先消耗掉兑换机会。 */
const TIER_ORDER = ['28d', '14d', '7d'];

/** 派出地点固定 4（古镇客栈）：上游实测四个地点收益/时长区间相同，无最优解。 */
const TRAVEL_LOCATION_ID = 4;

/**
 * 挑选本轮要操作的账号。
 *
 * includeDisabled=false（默认）时只跑可用号；但「额度耗尽」的号也可能已经重置，
 * 所以签到这种纯读取型的动作允许 fallback 到全部号（见 allCheckin 的 includeUnusable）。
 *
 * @returns {{id:string,label:string,uid:string,enabled:boolean,usable:boolean}[]}
 */
export function targetAccounts(site, { includeDisabled = false, includeUnusable = false } = {}) {
  const out = [];
  for (const a of listAccounts(site) || []) {
    if (!a) continue;
    const enabled = a.enabled !== false;
    const usable = isUsable(a);
    if (!enabled && !includeDisabled) continue;
    if (!usable && !includeUnusable) continue;
    out.push({
      id: a.id,
      label: a.label || a.nickname || (a.uid ? a.uid.slice(0, 8) : a.id),
      uid: a.uid || '',
      enabled,
      usable,
    });
  }
  return out;
}

/** 给结果列表加一条。 */
function push(list, account, ok, data) {
  list.push({ account: account.id, label: account.label, uid: account.uid, ok, ...data });
}

/** 账号间节流。 */
async function pace(i, total) {
  if (i < total - 1) await sleep(ACCOUNT_DELAY);
}

// ────────────────────────────────────────────────────────────
// 1) 全号签到
// ────────────────────────────────────────────────────────────

/**
 * 对池里所有账号执行签到。
 *
 * 签到是纯正向收益（每天一次，重复调用上游返回「今天已签到」不算失败），
 * 所以默认允许对「暂时不可用」的号也试一次——额度重置后它们可能已经好了。
 */
export async function allCheckin(cfg, site, { includeUnusable = true } = {}) {
  const accounts = targetAccounts(site, { includeUnusable });
  const out = { site, at: new Date().toISOString(), total: accounts.length, checked: 0, credit: 0, results: [] };

  for (let i = 0; i < accounts.length; i++) {
    const a = accounts[i];
    try {
      const r = await doCheckin(cfg, site, a.id);
      if (r.checked) {
        out.checked++;
        out.credit += Number(r.credit) || 0;
        push(out.results, a, true, { checked: true, credit: Number(r.credit) || 0, streak: r.status?.streak_days ?? null });
      } else {
        push(out.results, a, true, { checked: false, reason: r.reason || '无需签到', streak: r.status?.streak_days ?? null });
      }
    } catch (e) {
      push(out.results, a, false, { error: String((e && e.message) || e).slice(0, 160) });
    }
    await pace(i, accounts.length);
  }
  return out;
}

// ────────────────────────────────────────────────────────────
// 2) 全号连登兑换 + 抽奖
// ────────────────────────────────────────────────────────────

/**
 * 对池里所有账号执行「已解锁的连登档位兑换 → 有次数就抽奖」。
 *
 * 上游行为对齐 streak.go：兑换是幂等的（未解锁返回 403/409，跳过即可），
 * 抽奖次数只能从兑换获得，所以必须在兑换之后立刻抽。
 *
 * 判定逻辑（实测 2026-11，cn-cli）：
 *   - `/activity/growth/streak` 返回的 `days` 恒为 0，**不能**用它判档位。
 *     真实连登天数来自签到接口的 `streak_days`。
 *   - 档位状态在 `redemption_status.tier_<tier>_status`：
 *     claimed（已兑换）/ locked（天数不够）/ 其他表示可兑换。
 *   - 剩余可兑换天数在 `redemption_status.remaining_days`。
 */
export async function allStreak(cfg, site, { draw = true, maxDrawPerAccount = 10 } = {}) {
  const accounts = targetAccounts(site);
  const out = { site, at: new Date().toISOString(), total: accounts.length, redeemed: 0, drawn: 0, results: [] };

  for (let i = 0; i < accounts.length; i++) {
    const a = accounts[i];
    const item = { redeemed: [], drawn: 0, prizes: [], days: null, remaining_days: null, chances: null, next_chance: null, errors: [] };
    try {
      // 真实连登天数：签到接口的 streak_days（growth/streak 的 days 恒为 0）
      try {
        const ck = await checkinStatus(cfg, site, a.id);
        item.days = ck.streak_days;
      } catch { /* 拿不到就用 remaining_days 兜底 */ }

      const st = await streakStatus(cfg, site, a.id);
      if (item.days == null) item.days = st.days;

      const rs = st.redemption_status || {};
      item.remaining_days = Number(rs.remaining_days) || null;

      for (const tier of TIER_ORDER) {
        const key = `tier_${tier}_status`;
        const status = String(rs[key] || '').toLowerCase();
        // 已兑换 / 未解锁 → 跳过；只有明确非 claimed/locked 才尝试
        if (status === 'claimed' || status === 'locked') continue;

        const need = TIERS_DAYS[tier] || 0;
        const have = item.days ?? item.remaining_days ?? 0;
        if (have < need) continue;

        try {
          await redeemStreak(cfg, site, tier, a.id);
          item.redeemed.push(tier);
          out.redeemed++;
        } catch (e) {
          const msg = String((e && e.message) || e);
          // 403 天数不足 / 409 本月已兑换：都是正常业务状态，不算错误
          if (!/天数不足|403|409|已兑换|forbidden/i.test(msg)) {
            item.errors.push(`兑换 ${tier}: ${msg.slice(0, 80)}`);
          }
        }
      }

      // 先只读一次抽奖状态，拿到真实剩余次数。
      //
      // 原实现只在 draw 循环内部给 item.chances 赋值，而次数为 0 时第一次
      // lottery(draw:true) 就抛「没有抽奖次数」直接 break，item.chances 于
      // 是永远停在初始值 null —— 前端读到的就是 chances: null，无法区分
      // 「真的没次数」和「压根没查」。这里先查一次 summary（不抽奖），把
      // 真实次数和「下一次从哪能拿到」都填好，再决定要不要抽。
      try {
        const q = await lottery(cfg, site, { draw: false, accountId: a.id });
        item.chances = Number(q.chances) || 0;
        item.next_chance = q.next_chance || null;
      } catch (e) {
        item.errors.push(`查抽奖次数: ${String((e && e.message) || e).slice(0, 80)}`);
      }

      if (draw && item.chances > 0) {
        for (let n = 0; n < maxDrawPerAccount; n++) {
          let r;
          try {
            r = await lottery(cfg, site, { draw: true, accountId: a.id });
          } catch (e) {
            const msg = String((e && e.message) || e);
            if (/没有抽奖次数|未开启|次数不足/.test(msg)) {
              item.chances = 0;
              break;
            }
            item.errors.push(`抽奖: ${msg.slice(0, 80)}`);
            break;
          }
          item.drawn++;
          out.drawn++;
          if (r.prize) item.prizes.push(r.prize);
          item.chances = Number(r.chances) || 0;
          if (!item.chances) break;
        }
      }
      push(out.results, a, item.errors.length === 0, item);
    } catch (e) {
      push(out.results, a, false, { ...item, errors: [...item.errors, String((e && e.message) || e).slice(0, 160)] });
    }
    await pace(i, accounts.length);
  }
  return out;
}

// ────────────────────────────────────────────────────────────
// 3) 全号领奖（只领已达标、不刷进度）
// ────────────────────────────────────────────────────────────

/**
 * 对池里所有账号领取「已达标但还没领」的任务奖励。
 *
 * 这是上游 ClaimOnly 语义：不消耗对话配额、不发任何动作请求，
 * 只把已经白送的积分领回来。白名单外的任务跳过（需人工）。
 */
export async function allClaim(cfg, site, { includeUnusable = false } = {}) {
  const accounts = targetAccounts(site, { includeUnusable });
  const out = { site, at: new Date().toISOString(), total: accounts.length, claimed: 0, credit: 0, results: [] };

  for (let i = 0; i < accounts.length; i++) {
    const a = accounts[i];
    const item = { claimed: [], skipped: [], credit: 0, errors: [] };
    try {
      const tasks = await growthTasks(cfg, site, a.id);
      for (const t of tasks) {
        if (t.accept_status === 'claimed') continue;
        if (MANUAL_ONLY.has(t.task_code)) {
          item.skipped.push(t.task_code);
          continue;
        }
        const reached = t.target > 0 ? t.current >= t.target : t.accept_status !== 'accepted';
        if (!reached) continue;
        try {
          const r = await claimTask(cfg, site, t.task_code, a.id);
          item.claimed.push(t.task_code);
          item.credit += Number(r.credit) || 0;
          out.claimed++;
          out.credit += Number(r.credit) || 0;
        } catch (e) {
          item.errors.push(`${t.task_code}: ${String((e && e.message) || e).slice(0, 80)}`);
        }
      }
      push(out.results, a, item.errors.length === 0, item);
    } catch (e) {
      push(out.results, a, false, { ...item, errors: [...item.errors, String((e && e.message) || e).slice(0, 160)] });
    }
    await pace(i, accounts.length);
  }
  return out;
}

// ────────────────────────────────────────────────────────────
// 4) 全号猫猫旅行巡检
// ────────────────────────────────────────────────────────────

/**
 * 对池里所有账号推进一次旅行状态机（对齐上游 travel.go）。
 *
 * 状态机：
 *   无猫      → 跳过（领养要消耗 first_buddy 任务，交给人工或任务系统）
 *   idle      → depart(location 4)
 *   arrived   → claim → 然后 depart 下一趟
 *   traveling → 跳过
 */
export async function allTravel(cfg, site, { includeUnusable = false, locationId = null } = {}) {
  const accounts = targetAccounts(site, { includeUnusable });
  const out = { site, at: new Date().toISOString(), total: accounts.length, departed: 0, claimed: 0, credit: 0, results: [] };

  for (let i = 0; i < accounts.length; i++) {
    const a = accounts[i];
    const item = { state: null, has_buddy: null, departed: false, departed_to: null, claimed: false, credit: 0, errors: [] };
    try {
      const b = await buddyInfo(cfg, site, a.id);
      item.has_buddy = b.has_buddy;
      if (!b.has_buddy) {
        push(out.results, a, true, { ...item, skipped: '未领养 Buddy' });
        await pace(i, accounts.length);
        continue;
      }

      const st = await travelStatus(cfg, site, a.id);
      item.state = st.state;

      if (st.state === 'arrived') {
        try {
          const r = await travelAction(cfg, site, 'claim', null, a.id);
          item.claimed = true;
          item.credit = Number(r.credit) || 0;
          out.claimed++;
          out.credit += item.credit;
        } catch (e) {
          item.errors.push('领奖: ' + String((e && e.message) || e).slice(0, 80));
        }
      }

      if (st.state === 'idle' || item.claimed) {
        try {
          // 目的地由前端选择（全号操作里的下拉框）；没传就用默认值，
          // 保持老行为，避免脚本化调用突然报「depart 需要 location_id」。
          await travelAction(cfg, site, 'depart', Number.isInteger(locationId) ? locationId : TRAVEL_LOCATION_ID, a.id);
          item.departed = true;
          item.departed_to = Number.isInteger(locationId) ? locationId : TRAVEL_LOCATION_ID;
          out.departed++;
        } catch (e) {
          item.errors.push('派出: ' + String((e && e.message) || e).slice(0, 80));
        }
      }

      push(out.results, a, item.errors.length === 0, item);
    } catch (e) {
      push(out.results, a, false, { ...item, errors: [...item.errors, String((e && e.message) || e).slice(0, 160)] });
    }
    await pace(i, accounts.length);
  }
  return out;
}

// ────────────────────────────────────────────────────────────
// 5) 只读总览：一次拿到所有账号的健康快照
// ────────────────────────────────────────────────────────────

/**
 * 所有账号的只读总览：签到状态、未完成任务、连登天数。
 *
 * 控制台原来只能看到「当前账号」的状态，看不到池子里其他人的。
 * 这个函数不写任何东西，纯读，可以随便调。
 */
export async function allSnapshot(cfg, site) {
  const accounts = targetAccounts(site, { includeUnusable: true, includeDisabled: true });
  const out = { site, at: new Date().toISOString(), total: accounts.length, accounts: [] };

  for (let i = 0; i < accounts.length; i++) {
    const a = accounts[i];
    const item = {
      id: a.id, label: a.label, uid: a.uid, enabled: a.enabled, usable: a.usable,
      checkin: null, streak_days: null, tasks_pending: [], errors: [],
    };
    try {
      const c = await checkinStatus(cfg, site, a.id);
      item.checkin = { today: c.today_checked_in, streak: c.streak_days, credit: c.today_credit };
      item.streak_days = c.streak_days;
    } catch (e) {
      item.errors.push('签到状态: ' + String((e && e.message) || e).slice(0, 80));
    }
    try {
      const tasks = await growthTasks(cfg, site, a.id);
      item.tasks_pending = tasks
        .filter((t) => t.accept_status !== 'claimed')
        .map((t) => ({ code: t.task_code, current: t.current, target: t.target, manual: MANUAL_ONLY.has(t.task_code) }));
    } catch (e) {
      item.errors.push('任务: ' + String((e && e.message) || e).slice(0, 80));
    }
    item.ok = item.errors.length === 0;
    out.accounts.push(item);
    await pace(i, accounts.length);
  }
  out.summary = {
    checked_in_today: out.accounts.filter((x) => x.checkin && x.checkin.today).length,
    missing_checkin: out.accounts.filter((x) => x.checkin && !x.checkin.today).length,
    with_pending_tasks: out.accounts.filter((x) => x.tasks_pending.some((t) => !t.manual)).length,
  };
  return out;
}
