// 用量统计：按天 / 按站点 / 按模型累计调用次数、token（含 prompt 缓存命中）与 credit 消耗，落盘到 usage.json。
// 只在本项目目录内读写；写入做了节流，避免每次请求都打盘。
import fs from 'node:fs';
import path from 'node:path';
import { paths } from './config.mjs';
import { warn } from './log.mjs';

// 与 config.json 同目录（跟随 setConfigDir / WB_CONFIG_DIR 变化，不冻结路径）
const file = () => path.join(paths.root, 'usage.json');
const SAVE_DELAY_MS = 3000;

// 缓存命中部分的计价比例：上游对 prompt 缓存命中按约 1/10 单价计费。
// 仅用于「等效全价 token」估算，不参与 credit 记账（credit 用上游返回的真值）。
const CACHE_HIT_PRICE_RATIO = 0.1;

let data = { days: {}, balance: {} };
let dirty = false;
let timer = null;
let loadedFrom = null;

/**
 * 「今天」的键（YYYY-MM-DD）。
 * 必须用本地日期：toISOString() 给的是 UTC 日期，东八区下一天的边界会落在早上 8 点，
 * 凌晨 0~8 点的用量会被记进前一天，「用量统计」的日切就错位了。
 */
function todayKey(d = new Date()) {
  const p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

/** 空白的一天（新增字段记得同步这里，老 usage.json 才不会缺字段）。 */
function emptyDay() {
  return { calls: 0, errors: 0, promptTokens: 0, completionTokens: 0, cachedTokens: 0, credit: 0, models: {} };
}

/**
 * 确保已从当前配置目录加载过 usage.json。
 * 之所以做成惰性 + 记住来源路径：配置目录可能在运行期被切换（测试隔离），
 * 冻结在模块加载时会导致写到旧目录。
 */
function ensureLoaded() {
  const f = file();
  if (loadedFrom === f) return;
  loadedFrom = f;
  try {
    if (fs.existsSync(f)) data = JSON.parse(fs.readFileSync(f, 'utf8'));
    else data = { days: {}, balance: {} };
  } catch (e) {
    warn('usage.json 读取失败，重新开始统计：', e.message);
    data = { days: {}, balance: {} };
  }
  if (!data.days) data.days = {};
  if (!data.balance) data.balance = {};
  // 老数据补齐缓存字段，避免累加出现 NaN
  for (const d of Object.values(data.days)) {
    if (typeof d.cachedTokens !== 'number') d.cachedTokens = 0;
    for (const m of Object.values(d.models || {})) {
      if (typeof m.cachedTokens !== 'number') m.cachedTokens = 0;
    }
  }
}

function saveNow() {
  dirty = false;
  try {
    fs.writeFileSync(file(), JSON.stringify(data, null, 2) + '\n', 'utf8');
  } catch (e) {
    warn('usage.json 写入失败：', e.message);
  }
}

function scheduleSave() {
  dirty = true;
  if (timer) return;
  timer = setTimeout(() => {
    timer = null;
    if (dirty) saveNow();
  }, SAVE_DELAY_MS);
  timer.unref?.();
}

export function flushUsage() {
  if (timer) clearTimeout(timer);
  timer = null;
  if (dirty) saveNow();
}

function dayOf(key = todayKey()) {
  ensureLoaded();
  if (!data.days[key]) data.days[key] = emptyDay();
  const d = data.days[key];
  if (typeof d.cachedTokens !== 'number') d.cachedTokens = 0;
  return d;
}

/**
 * 从上游 usage 里取缓存命中 token 数。
 * 各家字段名不统一，按实测优先级探测：
 *   prompt_cache_hit_tokens           ← cn-cli / DeepSeek 系（实测返回）
 *   prompt_cache_hit_tokens（camel）  ← 个别中转的自定义写法
 *   prompt_tokens_details.cached_tokens  ← OpenAI 新格式
 *   input_tokens_details.cached_tokens   ← Responses 格式
 *   cache_read_input_tokens           ← Anthropic 系
 *   cached_tokens / cachedTokens      ← 自定义中转
 * 都没有就返回 0（表示本次没有缓存命中信息）。
 */
export function cachedFromUsage(usage) {
  if (!usage || typeof usage !== 'object') return 0;
  const pick = (v) => (typeof v === 'number' && Number.isFinite(v) && v > 0 ? Math.floor(v) : 0);
  const hit = Math.max(
    pick(usage.prompt_cache_hit_tokens),
    pick(usage.promptCacheHitTokens),
    pick(usage.prompt_tokens_details?.cached_tokens),
    pick(usage.prompt_tokens_details?.cache_hit_tokens),
    pick(usage.input_tokens_details?.cached_tokens),
    pick(usage.cache_read_input_tokens),
    pick(usage.cache_read_tokens),
    pick(usage.cached_tokens),
    pick(usage.cachedTokens)
  );
  // 命中数不可能超过 prompt 总量，脏数据截断掉
  const total = pick(usage.prompt_tokens) || pick(usage.input_tokens);
  return total ? Math.min(hit, total) : hit;
}

/** 别名：语义更直白的写法，新代码用这个。 */
export const cachedTokensOf = cachedFromUsage;

/** 命中率（0~1，四位小数）；没有 prompt 就没有分母，返回 0。 */
function hitRate(cached, prompt) {
  if (!prompt || prompt <= 0) return 0;
  return +(Math.min(cached, prompt) / prompt).toFixed(4);
}

/** 缓存命中的 prompt 若按全价计费，会多花多少等效 token（按 1/10 计价估算）。 */
function savedTokens(cached) {
  if (!cached || cached <= 0) return 0;
  return Math.round(cached * (1 - CACHE_HIT_PRICE_RATIO));
}

/** 给一条汇总补上缓存派生字段（命中率 / 等效全价 token）。 */
function withCache(s) {
  const cached = s.cachedTokens || 0;
  return {
    ...s,
    cachedTokens: cached,
    cacheHitRate: hitRate(cached, s.promptTokens || 0),
    cacheSavedTokens: savedTokens(cached),
  };
}

/**
 * 记录一次调用。
 * cachedTokens 传上游返回的 prompt 缓存命中数（用 cachedFromUsage(usage) 取），
 * 不传或取不到就是 0。
 */
export function recordUsage({
  site, model, mode, status,
  promptTokens = 0, completionTokens = 0, credit = 0, ms = 0, tools = 0,
  cachedTokens = 0, accountId = null,
}) {
  const day = dayOf();
  const ok = status >= 200 && status < 400;
  // 缓存命中部分是 prompt 的子集：上游按 cache 单价计费（实测约全价的 1/10）。
  // 单独累计，才能算出真实命中率与省下的钱。
  const cached = Math.max(0, Math.min(cachedTokens || 0, promptTokens || 0));
  day.calls += 1;
  if (!ok) day.errors += 1;
  day.promptTokens += promptTokens || 0;
  day.completionTokens += completionTokens || 0;
  day.credit += credit || 0;
  day.cachedTokens = (day.cachedTokens || 0) + cached;
  const key = `${site}/${model}`;
  if (!day.models[key]) day.models[key] = { site, model, calls: 0, errors: 0, promptTokens: 0, completionTokens: 0, credit: 0, ms: 0, tools: 0, cachedTokens: 0 };
  const m = day.models[key];
  m.calls += 1;
  if (!ok) m.errors += 1;
  m.promptTokens += promptTokens || 0;
  m.completionTokens += completionTokens || 0;
  m.credit += credit || 0;
  m.ms += ms || 0;
  m.tools += tools || 0;
  m.cachedTokens = (m.cachedTokens || 0) + cached;

  // ── 按账号分账 ────────────────────────────────────────────
  // 为什么要记：号池里每个账号的积分是独立到期的小包，控制台只能看到「总共花了多少」，
  // 看不到「哪个号花了多少」。没有这一层，就没法判断路由倾斜是否真的按预期在消耗
  // （比如「快过期优先」是不是真的把流量导到了最早到期的那个号）。
  // 记在 day.accounts[accountId] 下，同时把账号维度也压进 model 条目里，
  // 这样前端既能看「某模型花了多少」，也能看「某账号在某模型上花了多少」。
  if (accountId) {
    if (!day.accounts) day.accounts = {};
    const akey = accountId;
    if (!day.accounts[akey]) {
      day.accounts[akey] = {
        account: accountId, calls: 0, errors: 0,
        promptTokens: 0, completionTokens: 0, cachedTokens: 0, credit: 0, models: {},
      };
    }
    const am = day.accounts[akey];
    am.calls += 1;
    if (!ok) am.errors += 1;
    am.promptTokens += promptTokens || 0;
    am.completionTokens += completionTokens || 0;
    am.credit += credit || 0;
    am.cachedTokens += cached;
    // 账号 × 模型 二层明细
    if (!am.models[model]) am.models[model] = { model, calls: 0, credit: 0, promptTokens: 0, completionTokens: 0 };
    const amm = am.models[model];
    amm.calls += 1;
    amm.credit += credit || 0;
    amm.promptTokens += promptTokens || 0;
    amm.completionTokens += completionTokens || 0;
    // 模型条目也带上账号分布，前端可按模型下钻
    if (!m.byAccount) m.byAccount = {};
    m.byAccount[akey] = (m.byAccount[akey] || 0) + (credit || 0);
  }

  scheduleSave();
}

/** 记录一次余额快照（用于画余额趋势）。 */
export function recordBalance(site, remain) {
  if (typeof remain !== 'number' || !Number.isFinite(remain)) return;
  ensureLoaded();
  const list = data.balance[site] || (data.balance[site] = []);
  const last = list[list.length - 1];
  const now = Date.now();
  // 值没变化就没必要记（去掉无意义的重复点）
  if (last && last.v === remain) return;
  // 节流：60 秒内不重复采样，避免控制台轮询（20s 一次）把数组刷满
  if (last && now - last.t < 60_000) return;
  list.push({ t: now, v: remain });
  if (list.length > 500) list.splice(0, list.length - 500);
  scheduleSave();
}

/** 汇总：今天 / 最近 N 天 / 按模型排行 / 按账号分账 / 余额趋势（均带缓存命中字段）。 */
export function usageSnapshot(days = 7) {
  ensureLoaded();
  const today = todayKey();
  const t = data.days[today] || emptyDay();
  const keys = Object.keys(data.days).sort().slice(-days);
  const recent = keys.map((k) => withCache({ date: k, ...data.days[k], models: undefined, accounts: undefined }));
  const totals = { calls: 0, errors: 0, promptTokens: 0, completionTokens: 0, cachedTokens: 0, credit: 0 };
  const byModel = new Map();
  const byAccount = new Map();
  // 逐日 × 逐模型 × 逐账号 的明细，供前端画「每天哪个模型花了多少」
  const dailyByModel = [];

  for (const k of Object.keys(data.days).sort()) {
    const d = data.days[k];
    totals.calls += d.calls;
    totals.errors += d.errors;
    totals.promptTokens += d.promptTokens;
    totals.completionTokens += d.completionTokens;
    totals.cachedTokens += d.cachedTokens || 0;
    totals.credit += d.credit;

    // 每日模型明细（只保留最近 N 天，避免数组无限长）
    if (keys.includes(k)) {
      dailyByModel.push({
        date: k,
        credit: d.credit || 0,
        calls: d.calls || 0,
        models: Object.values(d.models || {})
          .map((m) => ({ model: m.model, site: m.site, credit: m.credit || 0, calls: m.calls || 0 }))
          .sort((a, b) => b.credit - a.credit),
      });
    }

    for (const [mid, m] of Object.entries(d.models || {})) {
      const cur = byModel.get(mid) || { id: mid, site: m.site, model: m.model, calls: 0, errors: 0, promptTokens: 0, completionTokens: 0, cachedTokens: 0, credit: 0 };
      cur.calls += m.calls;
      cur.errors += m.errors;
      cur.promptTokens += m.promptTokens;
      cur.completionTokens += m.completionTokens;
      cur.cachedTokens += m.cachedTokens || 0;
      cur.credit += m.credit;
      byModel.set(mid, cur);
    }

    // 账号维度的累计（跨天）
    for (const [aid, a] of Object.entries(d.accounts || {})) {
      const cur = byAccount.get(aid) || {
        account: aid, calls: 0, errors: 0,
        promptTokens: 0, completionTokens: 0, cachedTokens: 0, credit: 0, models: new Map(),
      };
      cur.calls += a.calls || 0;
      cur.errors += a.errors || 0;
      cur.promptTokens += a.promptTokens || 0;
      cur.completionTokens += a.completionTokens || 0;
      cur.cachedTokens += a.cachedTokens || 0;
      cur.credit += a.credit || 0;
      for (const [mname, mm] of Object.entries(a.models || {})) {
        const mc = cur.models.get(mname) || { model: mname, calls: 0, credit: 0 };
        mc.calls += mm.calls || 0;
        mc.credit += mm.credit || 0;
        cur.models.set(mname, mc);
      }
      byAccount.set(aid, cur);
    }
  }

  // 今日账号分账（今天单独一份，前端默认展示这个）
  const todayAccounts = Object.values(t.accounts || {})
    .map((a) => withCache({
      ...a,
      models: Object.values(a.models || {}).sort((x, y) => y.credit - x.credit),
    }))
    .sort((a, b) => b.credit - a.credit || b.calls - a.calls);

  return {
    today: withCache({ date: today, ...t, models: undefined, accounts: undefined }),
    todayByModel: Object.values(t.models || {}).map(withCache).sort((a, b) => b.calls - a.calls),
    // 今日按账号分账：哪个号花了多少、用了哪些模型
    todayByAccount: todayAccounts,
    // 最近 N 天每天 × 每模型的花费
    dailyByModel,
    recent,
    totals: withCache(totals),
    byModel: [...byModel.values()].sort((a, b) => b.credit - a.credit || b.calls - a.calls).map(withCache),
    // 累计按账号分账
    byAccount: [...byAccount.values()]
      .map((a) => withCache({
        ...a,
        models: [...a.models.values()].sort((x, y) => y.credit - x.credit),
      }))
      .sort((a, b) => b.credit - a.credit || b.calls - a.calls),
    balance: data.balance,
    since: Object.keys(data.days).sort()[0] || today,
  };
}

export function resetUsage() {
  data = { days: {}, balance: {} };
  dirty = true;
  loadedFrom = file(); // 标记为已加载，避免下次调用又把旧文件读回来
  saveNow();
}