// 凭证保活：确保号池里每个账号的 refresh_token（RT）不会自然失效。
//
// ── 为什么需要这个模块 ───────────────────────────────────────────
//
// 1) 账号登录走 Keycloak，refreshToken 是 `typ: Offline` 的离线令牌。
//    正常情况下只要 RT 还有效，就能无限次换新的 AT，全程不需要短信验证。
//    这对「接码平台注册的号」尤其关键——号码被回收后，只要 RT 活着，
//    账号就能一直用；RT 一死，就必须重新收短信，号就废了。
//
// 2) 但 RT 本身也会过期。实测规律：
//      首次登录  RT = iat + 60 天
//      刷新一次  RT = now + 30 天（滑动窗口，只有 30 天！）
//    所以真正要盯的是 RT 的 exp，不是 AT 的。
//
// 3) 网关原有的刷新逻辑（auth.mjs 的 ensureToken）只在 **AT 到期前 5 分钟**才触发，
//    而 AT 有效期有 28 天。也就是说：28 天里连一个刷新请求都不会发，
//    RT 完全没有在被续期。窗口只开 5 分钟，一旦那 5 分钟里网关没开、
//    或者该账号正处于冷却/额度耗尽状态，就续不上，30 天后账号直接掉。
//
// 4) 更糟的是 autoRoundAll 的筛选条件是 `isUsable(a)`，
//    冷却中或额度耗尽的账号会被过滤掉，根本不会被触碰 —— 越是有问题的号
//    越得不到续期，正好是最容易掉线的那批。
//
// ── 本模块的做法 ──────────────────────────────────────────────
//
//   · 看 RT 的 exp，剩余寿命低于阈值（默认 7 天）就强制刷新
//   · 不看 AT、不看 isUsable —— 冷却中的号、额度耗尽的号也照样续
//   · 是否禁用（enabled === false）仍然尊重：用户主动关掉的号不去动它
//   · 单号失败不影响其余号；失败原因写进结果，由调用方记日志
//
// 刷新请求本身不消耗积分（走 /v2/plugin/auth/token/refresh，不是模型接口）。
import { listAccounts, getAccount } from './pool.mjs';
import { refreshToken, jwtClaims } from './auth.mjs';

/** RT 剩余寿命低于这个天数就强制续期。 */
const DEFAULT_THRESHOLD_DAYS = 7;

/** 账号之间的小延迟，避免一次性打太多刷新请求。 */
const ACCOUNT_DELAY_MS = 500;

/** 整轮巡检的默认总超时：单个 refreshToken 已有 20 秒请求超时，这里防的是「连起来跑不完」。 */
const DEFAULT_TOTAL_TIMEOUT_MS = 120000;

const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

/**
 * 给一个 Promise 套总超时。
 *
 * 为什么需要：keepaliveSite 是串行循环，每个号 refreshToken 自带 20 秒请求超时，
 * 5 个号全部超时就是 100 秒；再叠上三个站点，一轮巡检最坏能挂几分钟。
 * 后台定时任务本身不阻塞主流程，但卡太久会让「启动那次」和「12 小时那次」重叠，
 * 两个巡检同时打刷新接口没有意义，还可能互相干扰。
 *
 * 超时后不取消已经发出的请求（fetch 有自己的 AbortController），
 * 只是让调用方不再等它 —— 保证定时任务本身永远能按时收尾。
 */
function withTimeout(promise, ms, label = '操作') {
  if (!ms || ms <= 0) return promise;
  let timer = null;
  const guard = new Promise((_, reject) => {
    timer = setTimeout(() => reject(new Error(`${label}超时（${ms}ms）`)), ms);
    if (typeof timer?.unref === 'function') timer.unref();
  });
  return Promise.race([promise, guard]).finally(() => {
    if (timer) clearTimeout(timer);
  });
}

/**
 * 读一个账号 RT 的到期时间（毫秒时间戳）。
 * 解析不出来就返回 0，表示「未知」——未知的也应当去刷一次，宁可多发一个请求。
 */
export function rtExpiryOf(account) {
  if (!account || !account.refreshToken) return 0;
  const c = jwtClaims(account.refreshToken);
  const exp = Number(c?.exp);
  return Number.isFinite(exp) && exp > 0 ? exp * 1000 : 0;
}

/** RT 的类型：正常应是 Offline。不是 Offline 的号风险更高，需要单独提示。 */
export function rtTypeOf(account) {
  if (!account || !account.refreshToken) return null;
  const c = jwtClaims(account.refreshToken);
  return c?.typ || null;
}

/**
 * 检查一个账号是否需要续期。
 * @returns {{need:boolean, reason:string, rtExp:number, daysLeft:number|null}}
 */
export function keepaliveCheck(account, { thresholdDays = DEFAULT_THRESHOLD_DAYS, now = Date.now() } = {}) {
  const rtExp = rtExpiryOf(account);
  const type = rtTypeOf(account);
  if (!account?.refreshToken) {
    return { need: false, reason: '没有 refresh_token（需重新登录）', rtExp: 0, daysLeft: null, type };
  }
  if (!rtExp) {
    // 解析不出 exp：按「需要刷」处理，刷一次就知道能不能活
    return { need: true, reason: 'RT 到期时间无法解析，尝试刷新', rtExp: 0, daysLeft: null, type };
  }
  const daysLeft = (rtExp - now) / 86400000;
  if (daysLeft <= 0) {
    return { need: true, reason: `RT 已过期 ${Math.abs(Math.round(daysLeft))} 天，尝试刷新`, rtExp, daysLeft, type };
  }
  if (daysLeft <= thresholdDays) {
    return { need: true, reason: `RT 仅剩 ${daysLeft.toFixed(1)} 天`, rtExp, daysLeft, type };
  }
  return { need: false, reason: `RT 还剩 ${daysLeft.toFixed(1)} 天`, rtExp, daysLeft, type };
}

/**
 * 对某个站点执行一轮保活。
 *
 * @param {object} cfg
 * @param {string} site
 * @param {object} opts
 * @param {number} opts.thresholdDays  RT 剩余多少天以内就续（默认 7）
 * @param {boolean} opts.includeDisabled  是否连被禁用的号一起续（默认 false）
 * @param {boolean} opts.dryRun  只体检不实际刷新
 * @returns {Promise<object>} 每个账号的处理结果 + 汇总
 */
export async function keepaliveSite(cfg, site, {
  thresholdDays = DEFAULT_THRESHOLD_DAYS,
  includeDisabled = false,
  dryRun = false,
  totalTimeoutMs = DEFAULT_TOTAL_TIMEOUT_MS,
} = {}) {
  const accounts = (listAccounts(site) || []).filter((a) => a && a.refreshToken);
  const out = {
    site,
    at: new Date().toISOString(),
    thresholdDays,
    total: accounts.length,
    refreshed: 0,
    failed: 0,
    skipped: 0,
    results: [],
  };

  const 起始 = Date.now();
  for (let i = 0; i < accounts.length; i++) {
    const a = accounts[i];
    // 整体超时保护：已经跑太久就收尾，剩下的记成「未处理」，而不是干等着
    if (totalTimeoutMs > 0 && Date.now() - 起始 > totalTimeoutMs) {
      out.results.push({
        account: a.id,
        label: a.label || a.uid?.slice(0, 8) || a.id,
        rtType: null,
        daysLeft: null,
        reason: `整轮巡检已超时（${totalTimeoutMs}ms），本轮未处理`,
        refreshed: false,
        error: null,
        skipped: true,
        timeoutSkipped: true,
      });
      out.skipped++;
      continue;
    }
    const chk = keepaliveCheck(a, { thresholdDays });
    const row = {
      account: a.id,
      label: a.label || a.uid?.slice(0, 8) || a.id,
      rtType: chk.type,
      daysLeft: chk.daysLeft == null ? null : Number(chk.daysLeft.toFixed(1)),
      reason: chk.reason,
      refreshed: false,
      error: null,
      skipped: false,
    };

    // 用户主动禁用的号不去动它（但那类号本来就该由用户决定要不要留）
    if (a.enabled === false && !includeDisabled) {
      row.skipped = true;
      row.reason = '账号已禁用，跳过';
      out.skipped++;
      out.results.push(row);
      continue;
    }

    if (!chk.need) {
      out.skipped++;
      out.results.push(row);
      continue;
    }

    if (dryRun) {
      row.reason = `[体检] ${chk.reason}（未实际刷新）`;
      out.results.push(row);
      continue;
    }

    try {
      // 单个号的刷新也套一层超时：refreshToken 内部自己的 20 秒请求超时
      // 管的是「TCP/fetch 卡住」，但整条链路（ensureToken 前置逻辑 + 刷新 +
      // 写回池）理论上仍可能更久，这里再兜一道，保证循环一定往前走。
      await withTimeout(refreshToken(cfg, site, a.id), 25000, `${a.label || a.id} 续期`);
      const fresh = getAccount(site, a.id);
      const newExp = rtExpiryOf(fresh);
      row.refreshed = true;
      row.newDaysLeft = newExp ? Number(((newExp - Date.now()) / 86400000).toFixed(1)) : null;
      out.refreshed++;
    } catch (e) {
      row.error = String(e?.message || e).slice(0, 200);
      out.failed++;
    }
    out.results.push(row);
    if (i < accounts.length - 1) await sleep(ACCOUNT_DELAY_MS);
  }

  return out;
}

/**
 * 对所有站点执行保活（后台定时任务用）。
 * 单个站点失败不影响其余站点。
 */
export async function keepaliveAll(cfg, sites, opts = {}) {
  const out = { at: new Date().toISOString(), sites: {}, refreshed: 0, failed: 0 };
  for (const site of sites) {
    try {
      const r = await keepaliveSite(cfg, site, opts);
      out.sites[site] = r;
      out.refreshed += r.refreshed;
      out.failed += r.failed;
    } catch (e) {
      out.sites[site] = { site, error: String(e?.message || e).slice(0, 200) };
      out.failed++;
    }
  }
  return out;
}

// ────────────────────────────────────────────────────────────
// Trae 站点的凭证保活
// ────────────────────────────────────────────────────────────
//
// Trae 不走号池（凭证是独立的 trae-credential.json），所以上面那套
// listAccounts / rtExpiryOf 完全用不上，需要单独一份逻辑。
//
// Trae 的时间线实测：
//   AccessToken  14 天（2026-11-20 → 2026-12-04）
//   RefreshToken 176 天（→ 2027-05-15）
//
// 只要 RT 活着，AT 可以无限续；RT 一死就必须重新扫码（需要短信）。
// 所以判断依据同样是 RT，不是 AT。
//
// 刷新时会做 ECDSA DeviceProof 签名，算法见 trae.mjs 的 TraeCredential.refresh()。
// 刷新不消耗积分（走 oauth/ExchangeToken，不是模型接口）。

/**
 * 检查 Trae 站点凭证状况。
 * @returns {{site, hasCred, atDaysLeft, rtDaysLeft, needsRefresh, reason}}
 */
export async function keepaliveTraeSite(cfg, site, { thresholdDays = DEFAULT_THRESHOLD_DAYS, dryRun = false } = {}) {
  const { getTraeCredential, resetTraeCredential } = await import('./trae-openai.mjs');
  const out = {
    site,
    kind: 'trae',
    hasCred: false,
    atDaysLeft: null,
    rtDaysLeft: null,
    needsRefresh: false,
    refreshed: false,
    reason: '',
    error: null,
  };
  let cred;
  try {
    cred = getTraeCredential(cfg, site);
  } catch (e) {
    out.error = `凭证读取失败：${String(e?.message || e).slice(0, 160)}`;
    return out;
  }
  if (!cred?.token) {
    out.error = '没有 accessToken（需重新登录 Trae）';
    return out;
  }
  out.hasCred = true;

  const now = Date.now();
  const atExp = cred.tokenExpiry();
  out.atDaysLeft = atExp ? Number(((atExp - now) / 86400000).toFixed(1)) : null;

  // RT 的到期时间在 Result.RefreshExpireAt（毫秒时间戳），不是 JWT 里的 exp
  const rtExp = Number(cred.data?.Result?.RefreshExpireAt) || 0;
  out.rtDaysLeft = rtExp ? Number(((rtExp - now) / 86400000).toFixed(1)) : null;

  // 判断依据：RT 剩余寿命为主，AT 快过期也顺手刷
  if (!rtExp) {
    out.needsRefresh = true;
    out.reason = 'RT 到期时间未知，尝试刷新一次确认';
  } else if (out.rtDaysLeft <= 0) {
    out.needsRefresh = true;
    out.reason = `RT 已过期 ${Math.abs(Math.round(out.rtDaysLeft))} 天，尝试刷新`;
  } else if (out.rtDaysLeft <= thresholdDays) {
    out.needsRefresh = true;
    out.reason = `RT 仅剩 ${out.rtDaysLeft} 天`;
  } else if (out.atDaysLeft != null && out.atDaysLeft <= 3) {
    out.needsRefresh = true;
    out.reason = `AT 仅剩 ${out.atDaysLeft} 天，提前续期`;
  } else {
    out.reason = `RT 还剩 ${out.rtDaysLeft} 天，AT 还剩 ${out.atDaysLeft ?? '?'} 天`;
    return out;
  }

  if (dryRun) {
    out.reason = `[体检] ${out.reason}（未实际刷新）`;
    return out;
  }

  try {
    await cred.refresh();
    resetTraeCredential(site);
    const fresh = getTraeCredential(cfg, site);
    const newAt = fresh.tokenExpiry();
    const newRt = Number(fresh.data?.Result?.RefreshExpireAt) || 0;
    out.refreshed = true;
    out.atDaysLeft = newAt ? Number(((newAt - Date.now()) / 86400000).toFixed(1)) : null;
    out.rtDaysLeft = newRt ? Number(((newRt - Date.now()) / 86400000).toFixed(1)) : null;
  } catch (e) {
    out.error = `刷新失败：${String(e?.message || e).slice(0, 200)}`;
  }
  return out;
}

/**
 * keepaliveSite 的统一入口：按站点类型分派。
 *
 * 原来 keepaliveSite 只处理号池站点，现在把 Trae 也纳进来，
 * 调用方（server.mjs 的巡检、控制台的 /keepalive 接口）不用改。
 */
export async function keepaliveAny(cfg, site, opts = {}) {
  if (cfg.sites?.[site]?.kind === 'trae') {
    return keepaliveTraeSite(cfg, site, opts);
  }
  return keepaliveSite(cfg, site, opts);
}
