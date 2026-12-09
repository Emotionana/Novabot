// 自动任务：后台定时推进成长任务进度。
//
// 设计原则（与「只做安全操作」一致）：
//   1. 只补「依赖对话活跃」的缺口，不伪造领养/授权/支付类事件
//   2. 每轮先读任务列表，只有 current < target 才补，且每次最多补到 target
//   3. 补完等一个结算窗口再复查，不重复刷
//   4. 全程有上限（每轮最多 N 条），可随时关闭
//
// 任务与上报的对应关系来自 yreidev/workbuddy2api-panel 的 docs/tasks.md：
//   chat_5              对话活跃上报 ×5
//   Model_chat_GLM5.2   用 glm-5.2 真实对话一次
//   其余（first_buddy / create_canvas / RichMeow_Chat / Buddy_App / ...）是行为事件链，
//   不是单纯的上报能推的，这里不碰。
import { growthTasks, claimTask } from './panel.mjs';
import { reportChats } from './report.mjs';
import { listAccounts, isUsable } from './pool.mjs';

/** 哪些任务靠对话上报推进，以及上报时该带的模型。 */
const REPORTABLE = {
  chat_5: { modelId: 'deepseek-v4-flash', modelName: 'DeepSeek V4 Flash' },
  'Model_chat_GLM5.2': { modelId: 'glm-5.2', modelName: 'GLM-5.2' },
  RichMeow_Chat: { modelId: 'deepseek-v4-flash', modelName: 'DeepSeek V4 Flash' },
  skill_1: { modelId: 'deepseek-v4-flash', modelName: 'DeepSeek V4 Flash' },
};

const MAX_PER_ROUND = 10;

/**
 * 跑一轮：补进度 → 等结算 → 复查 → 领奖。
 * @returns 本轮做了什么
 */
export async function autoRound(cfg, site, { maxReport = MAX_PER_ROUND, settleMs = 4000, accountId = null } = {}) {
  const out = { site, at: new Date().toISOString(), account: accountId, reported: [], claimed: [], errors: [] };
  let tasks;
  try {
    tasks = await growthTasks(cfg, site, accountId);
  } catch (e) {
    out.errors.push('读取任务失败：' + e.message);
    return out;
  }

  // 1) 补进度
  for (const t of tasks) {
    const plan = REPORTABLE[t.task_code];
    if (!plan) continue;
    if (t.accept_status === 'claimed') continue;
    const need = Math.max(0, (t.target || 0) - (t.current || 0));
    if (!need) continue;
    const n = Math.min(need, maxReport);
    try {
      await reportChats(cfg, site, n, plan, accountId);
      out.reported.push({ task: t.task_code, count: n });
    } catch (e) {
      out.errors.push(`上报 ${t.task_code} 失败：${e.message}`);
    }
  }

  // 2) 等结算再复查
  if (out.reported.length) {
    await new Promise((r) => setTimeout(r, settleMs));
  }

  // 3) 复查 + 领奖
  let after;
  try {
    after = await growthTasks(cfg, site, accountId);
  } catch (e) {
    out.errors.push('复查失败：' + e.message);
    return out;
  }
  for (const t of after) {
    if (t.accept_status === 'claimed') continue;
    if (!(t.target > 0 && t.current >= t.target)) continue;
    try {
      const r = await claimTask(cfg, site, t.task_code, accountId);
      out.claimed.push({ task: t.task_code, credit: r.credit || 0 });
    } catch (e) {
      out.errors.push(`领取 ${t.task_code} 失败：${e.message}`);
    }
  }
  return out;
}

/**
 * 对池内**所有可用账号**各跑一轮（原版只跑 pickAccount 选中的那一个）。
 *
 * 上游 yreidev / misakano7545 都是这么做的。5 个号的池子如果只跑 1 个，
 * 剩下 4 个的成长任务永远没人推进。
 *
 * 账号之间强制延迟 800ms（对齐上游 activityAccountDelay），避免触发风控。
 * 单个账号失败不影响其余账号，结果里逐号列出。
 */
export async function autoRoundAll(cfg, site, { delayMs = 800, ...opts } = {}) {
  const accounts = (listAccounts(site) || []).filter((a) => a && a.enabled !== false && isUsable(a));
  const out = { site, at: new Date().toISOString(), total: accounts.length, reported: [], claimed: [], errors: [], perAccount: [] };

  for (let i = 0; i < accounts.length; i++) {
    const a = accounts[i];
    let r;
    try {
      r = await autoRound(cfg, site, { ...opts, accountId: a.id });
    } catch (e) {
      r = { reported: [], claimed: [], errors: [String(e?.message || e)] };
    }
    out.perAccount.push({
      account: a.id,
      label: a.label || a.nickname || (a.uid ? a.uid.slice(0, 8) : a.id),
      reported: r.reported || [],
      claimed: r.claimed || [],
      errors: r.errors || [],
    });
    for (const x of r.reported || []) out.reported.push({ account: a.id, ...x });
    for (const x of r.claimed || []) out.claimed.push({ account: a.id, ...x });
    for (const x of r.errors || []) out.errors.push(`${a.label || a.id}: ${x}`);
    if (i < accounts.length - 1) await new Promise((res) => setTimeout(res, delayMs));
  }
  return out;
}

/** 后台定时器：每 intervalMs 跑一轮。返回 stop()。 */
export function startAutoTask(cfg, site, { intervalMs = 30 * 60 * 1000, onRound, scope = 'all', beforeRound } = {}) {
  let timer = null;
  let stopped = false;
  let last = null;

  const tick = async () => {
    if (stopped) return;
    try {
      // 每轮先执行 beforeRound（如批量补签），失败不影响主任务
      if (typeof beforeRound === 'function') {
        try { await beforeRound(); } catch { /* 已在回调内记日志 */ }
      }
      last = scope === 'all'
        ? await autoRoundAll(cfg, site)
        : await autoRound(cfg, site);
      if (typeof onRound === 'function') onRound(last);
    } catch (e) {
      last = { at: new Date().toISOString(), errors: [String(e?.message || e)] };
      if (typeof onRound === 'function') onRound(last);
    }
    if (!stopped) timer = setTimeout(tick, intervalMs);
    if (typeof timer?.unref === 'function') timer.unref();
  };

  timer = setTimeout(tick, 5000); // 启动 5 秒后跑第一轮，避开启动高峰
  if (typeof timer?.unref === 'function') timer.unref();

  return {
    stop() {
      stopped = true;
      if (timer) clearTimeout(timer);
      timer = null;
    },
    get last() {
      return last;
    },
  };
}
