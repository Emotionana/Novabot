// 控制台后端 API：状态总览 / 模型清单 / 一键切换默认模型 / 日志 / 用量 / 探测 / 登录 / 停服
// 仅本机可用（服务只监听 127.0.0.1），鉴权用控制台会话 token 或 config.json 的 apiKey。
import fs from 'node:fs';
import { spawn } from 'node:child_process';
import path from 'node:path';
import { ROOT, siteKeys, saveConfig, paths, authPathFor, authKeys, primaryKey } from './config.mjs';
import { getAuth, isLoggedIn, accountSnapshot } from './auth.mjs';
import {
  poolPathFor,
  loadPool,
  savePool,
  addAccount,
  getAccount,
  removeAccount,
  setAccountEnabled,
  setAccountLabel,
  resetAccountState,
  markExhausted,
  recordCreditInfo,
  setAccountGroup,
  listGroups,
} from './pool.mjs';
import { getCatalog, mergedModels, parseMultiplier } from './router.mjs';
import { openChat, queryCredit, classifyFrame, upstreamErrorMessage, supportsCreditQuery } from './upstream.mjs';
import { startLogin, pollLogin } from './device-login.mjs';
import { checkinStatus as traeCheckinStatus, doCheckin as traeDoCheckin } from './trae-checkin.mjs';
import { usageSnapshot, resetUsage, flushUsage, recordBalance } from './usage.mjs';
import { recentLogs, warn } from './log.mjs';
import { sendJson } from './util.mjs';
import { checkinStatus, doCheckin, growthTasks, claimTask, supportsPanel,
         streakStatus, redeemStreak, lottery, heatmap,
         travelStatus, travelAction, buddyInfo, unlockBuddy } from './panel.mjs';
import { reportChats } from './report.mjs';
import { autoRound, autoRoundAll } from './autotask.mjs';
import { allCheckin, allStreak, allClaim, allTravel, allSnapshot } from './panel-all.mjs';
import { keepaliveSite, keepaliveAny, keepaliveCheck } from './keepalive.mjs';
import { healthSnapshot, resetHealth } from './healthwatch.mjs';
import { stickyStats, resetSticky } from './sticky.mjs';
import { listAccounts } from './pool.mjs';

const startedAt = Date.now();
/**
 * 进行中的登录会话：site → { state, authUrl, at, label }
 *
 * 这个 Map 只会在 /login/poll 返回 done 时删条目。用户如果关掉页面、换了站点、
 * 或者干脆放弃了，那条记录就永久留在内存里 —— 典型的「只写不删的 Map」，
 * 正是 ratelimit.mjs 里自己点名批评过的那类问题（CWE-770）。
 * 条目很小，但一个 Web 服务不该有随时间无限增长的结构。
 *
 * 这里补两道清理：
 *   1) 写入前惰性清扫：超过 LOGIN_STATE_TTL_MS 的一律丢弃（正常路径）
 *   2) 硬上限：超过 LOGIN_STATES_MAX 条时淘汰最旧的（异常路径，例如被脚本刷）
 * 不做 setInterval：定时器会拖住进程优雅退出（server.mjs 靠 SIGINT 停机）。
 */
const loginStates = new Map(); // site → { state, authUrl, at, label }
const LOGIN_STATE_TTL_MS = 15 * 60 * 1000; // 15 分钟足够完成一次扫码
const LOGIN_STATES_MAX = 64;

function 清理过期登录态(now = Date.now()) {
  for (const [site, st] of loginStates) {
    if (!st || !st.at || now - st.at > LOGIN_STATE_TTL_MS) loginStates.delete(site);
  }
  if (loginStates.size <= LOGIN_STATES_MAX) return;
  // 仍然超限 → 按 at 从旧到新淘汰
  const 按时间 = [...loginStates.entries()].sort((a, b) => (a[1]?.at || 0) - (b[1]?.at || 0));
  for (const [site] of 按时间.slice(0, loginStates.size - LOGIN_STATES_MAX)) loginStates.delete(site);
}

/**
 * 全部账号的积分到期总览。
 *
 * 上游一个账号下有几十个独立小包（裂变包），各包到期时间不同；计费按包扣、
 * 优先扣最早到期的，但号池选号如果完全不看到期时间，就会在几个号之间平均摊，
 * 导致某些号的快过期余额在总量还很充足时静默作废。
 *
 * 这里逐号查余额接口，把「最早到期 / 窗口内到期金额 / 逐包明细」汇总出来，
 * 同时把结果写回号池条目（recordCreditInfo），供 pickAccount 做路由倾斜。
 */
async function creditsOverview(cfg, site) {
  const windowDays = Number(cfg.expiryWindowDays) > 0 ? Number(cfg.expiryWindowDays) : 14;
  const nowMs = Date.now();
  const accounts = accountSnapshot(site);
  const rows = [];
  let total = 0;
  let soonTotal = 0;

  for (const a of accounts) {
    const row = {
      account: a.id,
      label: a.label,
      uid: a.uid,
      enabled: a.enabled !== false,
      total: 0,
      earliestExpiry: 0,
      earliestDays: null,
      soonAmount: 0,
      soonWindowDays: windowDays,
      packages: 0,
      error: null,
    };
    try {
      const c = await queryCredit(cfg, site, a.id);
      row.total = c.remain || 0;
      row.earliestExpiry = c.earliestExpiry || 0;
      row.earliestDays = c.earliestExpiry ? Math.max(0, Math.round((c.earliestExpiry - nowMs) / 86400000)) : null;
      row.soonAmount = c.soonAmount || 0;
      row.packages = (c.detail || []).filter((d) => d.remain > 0).length;
      // 落盘：供 pickAccount 的「快过期优先」用
      recordCreditInfo(site, a.id, c);
      total += row.total;
      soonTotal += row.soonAmount;
    } catch (e) {
      row.error = String(e.message || e).slice(0, 160);
    }
    rows.push(row);
  }

  // 按「最早到期」升序：最紧迫的排最前面
  const byUrgency = [...rows].sort((x, y) => {
    const xe = x.earliestExpiry || Number.POSITIVE_INFINITY;
    const ye = y.earliestExpiry || Number.POSITIVE_INFINITY;
    return xe - ye;
  });

  return {
    site,
    windowDays,
    total,
    soonTotal,
    soonRatio: total > 0 ? Number((soonTotal / total).toFixed(4)) : 0,
    accounts: byUrgency,
    // 给控制台一句话结论
    hint: soonTotal > 0
      ? `${windowDays} 天内将有 ${soonTotal} credit 到期（占总余额 ${total > 0 ? Math.round((soonTotal / total) * 100) : 0}%）`
      : `${windowDays} 天内没有即将到期的积分`,
  };
}

/**
 * 解析 ?account= 参数。
 *
 * 面板底层函数（checkinStatus / doCheckin / claimTask / streakStatus / ...）
 * 全都支持 accountId，但原版 HTTP 层从来没传过，导致所有面板动作只作用于
 * pickAccount() 选中的「当前账号」——5 个号的池子实际只跑 1 个。
 *
 * 这里统一解析：接受账号 id（acc_xxxx）或 uid，未知值原样返回交给底层报错，
 * 空串/null 返回 null 表示「沿用当前账号」。
 */
function resolveAccountId(site, raw) {
  const v = raw == null ? '' : String(raw).trim();
  if (!v) return null;
  if (getAccount(site, v)) return v;                       // 直接是 id
  for (const a of accountSnapshot(site) || []) {           // 按 uid 找
    if (a && a.uid && String(a.uid) === v) return a.id;
  }
  return v; // 交给底层抛「账号不存在」，保留可读错误
}

/**
 * 从 package.json 读版本号。
 *
 * 原先这里是硬编码的 '1.1.0'，结果 package.json 升到 1.2.0 后控制台还显示旧版本，
 * 排查问题时对着版本号看会误导。改成单一来源，不再两处维护。
 * 读不到时返回 'unknown' 而不是抛错——控制台不该因为读不到版本号就打不开。
 */
let cachedVersion = null;
function pkgVersion() {
  if (cachedVersion) return cachedVersion;
  try {
    const p = JSON.parse(fs.readFileSync(path.join(ROOT, 'package.json'), 'utf8'));
    cachedVersion = p.version || 'unknown';
  } catch {
    cachedVersion = 'unknown';
  }
  return cachedVersion;
}

function maskKey(k) {
  if (!k) return '';
  return k.length <= 10 ? '***' : k.slice(0, 6) + '…' + k.slice(-4);
}

async function siteSummary(cfg, site) {
  const a = getAuth(site);
  const s = cfg.sites[site];
  const cat = await getCatalog(cfg, site);
  const accounts = accountSnapshot(site);
  return {
    site,
    label: s.label,
    // kind: 'trae' 表示走 Cloud-IDE-JWT + ug 风控那套；
    // 其余（WorkBuddy/CodeBuddy 系）走 Keycloak OAuth + /v2/billing/*。
    // 前端据此决定签到/任务该打哪个接口。
    kind: s.kind || 'workbuddy',
    apiBase: s.apiBase,
    enabled: s.enabled !== false,
    logged_in: isLoggedIn(site),
    uid: a.uid || null,
    nickname: a.nickname || null,
    domain: a.domain || null,
    token_expires_at: a.expiresAt ? new Date(a.expiresAt).toISOString() : null,
    model_count: cat.models.size,
    catalog_source: cat.source || null,
    catalog_error: cat.error || null,
    catalog_note: cat.note || null,
    // 号池概览：控制台据此显示「3 个账号，2 个可用」
    account_count: accounts.length,
    account_usable: accounts.filter((x) => x.usable).length,
    accounts,
  };
}

/** 探测单个模型是否可用（不消耗或极少消耗额度）。 */
async function probeModel(cfg, site, model) {
  const t0 = Date.now();
  try {
    const up = await openChat(cfg, site, {
      model,
      stream: true,
      max_tokens: 1,
      messages: [{ role: 'user', content: 'ping' }],
    }, {});
    if (!up.ok) {
      return { model, site, status: up.status, ok: false, msg: upstreamErrorMessage(up.status, up.text, site), ms: Date.now() - t0 };
    }
    let first = null;
    try {
      for await (const payload of up.frames) {
        const parsed = classifyFrame(payload);
        first = parsed;
        break;
      }
    } finally {
      up.close();
    }
    if (first?.kind === 'error') return { model, site, status: 502, ok: false, msg: first.message, ms: Date.now() - t0 };
    return { model, site, status: 200, ok: true, msg: '可用', ms: Date.now() - t0 };
  } catch (e) {
    return { model, site, status: 0, ok: false, msg: e.message, ms: Date.now() - t0 };
  }
}

export async function handleConsoleApi(ctx) {
  const { cfg, req, res, url } = ctx;
  const p = url.pathname.replace(/^\/console\/api/, '') || '/';
  const method = req.method;

  // ---- 状态总览 ----
  if (p === '/state' && method === 'GET') {
    const sites = [];
    for (const s of siteKeys(cfg)) {
      const info = await siteSummary(cfg, s);
      // 没有配置 billingBase 的站点不走计费接口，
      // 跳过查询而不是报错，前端会显示「—」。
      if (info.logged_in && supportsCreditQuery(cfg, s)) {
        try {
          const credit = await queryCredit(cfg, s);
          info.credit = credit.remain;
          info.credit_detail = credit.detail;
          if (typeof credit.remain === 'number') recordBalance(s, credit.remain);
        } catch (e) {
          info.credit_error = e.message.slice(0, 160);
        }
      }
      sites.push(info);
    }
    return sendJson(res, 200, {
      version: pkgVersion(),
      uptime_ms: Date.now() - startedAt,
      node: process.version,
      platform: process.platform,
      default_site: cfg.defaultSite,
      default_model: cfg.defaultModel,
      api_key_masked: maskKey(primaryKey(cfg)),
      api_key_count: authKeys(cfg).length,
      base_url: `http://${cfg.host}:${cfg.port}/v1`,
      full_url: `http://${cfg.host}:${cfg.port}/v1/chat/completions`,
      sites,
    });
  }

  // ---- 完整 API 密钥（敏感，一次性按需取） ----
  // 为什么不在 /state 里直接给：/state 是控制台首屏一次性拉的大 JSON，
  // 里面有站点、号池、余额等一大堆非敏感信息，但它同时会被浏览器扩展 /
  // 页面脚本 / 任何拿到会话 token 的东西读到。把唯一的鉴权凭证混在里面，
  // 等于给「读一次 state」赋了「拿到全部模型调用权」的副作用。
  // 所以拆成独立接口：必须 POST（不可被 img/link 预取）、no-store、每次都写审计日志。
  if (p === '/reveal-key' && method === 'POST') {
    const key = primaryKey(cfg);
    warn(`控制台请求显示完整 API Key（来源 ${req.headers['user-agent'] || '未知'}）`);
    res.setHeader('Cache-Control', 'no-store, no-cache, must-revalidate, private');
    res.setHeader('Pragma', 'no-cache');
    return sendJson(res, 200, { api_key: key, api_key_masked: maskKey(key) });
  }

  // ---- 模型清单（含 default 虚拟模型） ----
  if (p === '/models' && method === 'GET') {
    const merged = await mergedModels(cfg);
    const list = merged.map((m) => ({
      id: m.id,
      site: m.site,
      name: m.info?.name || m.id,
      credits: m.info?.credits || null,
      multiplier: Number.isFinite(m.mult) ? m.mult : null,
      context: m.info?.contextWindow || null,
      max_output: m.info?.maxTokens || null,
      alias_of: m.aliasOf || null,
      free: m.mult === 0,
    }));
    // 未登录站点的内置清单也列出来，方便用户知道有哪些可登
    for (const s of siteKeys(cfg)) {
      if (isLoggedIn(s)) continue;
      for (const m of cfg.sites[s].seedModels || []) {
        if (!list.some((x) => x.id === m.id && x.site === s)) {
          list.push({ id: `${s}/${m.id}`, site: s, name: `${m.name}（${s} 未登录）`, credits: null, multiplier: null, pending_login: true });
        }
      }
    }
    return sendJson(res, 200, {
      default_model: cfg.defaultModel,
      default_site: cfg.defaultSite,
      aliases: cfg.modelAliases || {},
      model_routes: cfg.modelRoutes || {},
      data: list,
    });
  }

  // ---- 一键切换默认模型（Trae 侧只配 model=default） ----
  if (p === '/default-model' && method === 'POST') {
    const body = ctx.body || {};
    const model = String(body.model || '').trim();
    if (!model) return sendJson(res, 400, { error: '缺少 model' });
    cfg.defaultModel = model;
    if (body.site) cfg.defaultSite = String(body.site);
    saveConfig(cfg);
    return sendJson(res, 200, { ok: true, default_model: cfg.defaultModel, default_site: cfg.defaultSite });
  }

  // ---- 站点启停 ----
  if (p === '/site' && method === 'POST') {
    const body = ctx.body || {};
    const site = String(body.site || '');
    if (!cfg.sites[site]) return sendJson(res, 400, { error: `未知站点 ${site}` });
    if (typeof body.enabled === 'boolean') cfg.sites[site].enabled = body.enabled;
    if (body.label) cfg.sites[site].label = String(body.label);
    if (Array.isArray(body.seedModels)) cfg.sites[site].seedModels = body.seedModels;
    saveConfig(cfg);
    return sendJson(res, 200, { ok: true, site: cfg.sites[site] });
  }

  // ---- 别名管理 ----
  if (p === '/aliases' && method === 'POST') {
    const body = ctx.body || {};
    const aliases = body.aliases;
    if (!aliases || typeof aliases !== 'object') return sendJson(res, 400, { error: '缺少 aliases 对象' });
    cfg.modelAliases = aliases;
    saveConfig(cfg);
    return sendJson(res, 200, { ok: true, aliases: cfg.modelAliases });
  }

  // ---- 号池：列出某站点所有账号（含各自余额） ----
  if (p === '/pool' && method === 'GET') {
    const site = String(url.searchParams.get('site') || cfg.defaultSite);
    if (!cfg.sites[site]) return sendJson(res, 400, { error: `未知站点 ${site}` });
    const withCredit = url.searchParams.get('credit') !== '0';
    const accounts = accountSnapshot(site);

    // Trae 站点的余额来自专属接口（不是 WorkBuddy 的 billingBase），单独处理，
    // 否则控制台里 Trae 号会一直显示「无额度信息」。
    if (withCredit && cfg.sites?.[site]?.kind === 'trae') {
      try {
        const { traeUsageSummary } = await import('./trae-openai.mjs');
        const r = await traeUsageSummary(cfg, site);
        if (r.quota) {
          for (const a of accounts) {
            a.credit = r.quota.balance;
            a.credit_total = r.quota.total;
            a.credit_consumed = r.quota.consumed;
            a.credit_unit = 'credits';
          }
          recordBalance(`${site}/trae`, r.quota.balance);
        }
        if (r.error) for (const a of accounts) a.credit_error = r.error;
      } catch (e) {
        for (const a of accounts) a.credit_error = String(e?.message || e).slice(0, 160);
      }
      return sendJson(res, 200, { site, accounts, supports_credit: true });
    }

    if (withCredit && supportsCreditQuery(cfg, site)) {
      // 逐个查余额。串行执行——并发打上游容易被限流。
      for (const a of accounts) {
        if (!a.enabled) continue;
        try {
          const c = await queryCredit(cfg, site, a.id);
          a.credit = c.remain;
          a.credit_detail = c.detail;
          // 到期信息落盘：号池选号据此做「快过期优先」（见 pool.pickAccount）
          a.credit_earliest_expiry = c.earliestExpiry || 0;
          a.credit_soon_amount = c.soonAmount || 0;
          a.credit_soon_window_days = c.soonWindowDays || 0;
          recordCreditInfo(site, a.id, c);
          if (typeof c.remain === 'number') recordBalance(`${site}/${a.label}`, c.remain);
          // 余额为 0 且活动仍开启 → 直接标记耗尽，下次请求就会跳过它
          if (c.remain <= 0) markExhausted(site, a.id, '余额为 0');
        } catch (e) {
          a.credit_error = e.message.slice(0, 160);
        }
      }
    }
    return sendJson(res, 200, { site, accounts, supports_credit: supportsCreditQuery(cfg, site) });
  }

  // ---- 号池：启用/禁用、重置状态、删除、改标签 ----
  if (p === '/pool/account' && method === 'POST') {
    const body = ctx.body || {};
    const site = String(body.site || cfg.defaultSite);
    const id = String(body.id || '');
    if (!cfg.sites[site]) return sendJson(res, 400, { error: `未知站点 ${site}` });
    if (!getAccount(site, id)) return sendJson(res, 404, { error: `账号不存在：${id}` });

    if (typeof body.enabled === 'boolean') setAccountEnabled(site, id, body.enabled);
    if (body.reset) resetAccountState(site, id);
    if (typeof body.label === 'string' && body.label.trim()) setAccountLabel(site, id, body.label.trim());
    return sendJson(res, 200, { ok: true, account: accountSnapshot(site).find((a) => a.id === id) || null });
  }

  if (p === '/pool/account/remove' && method === 'POST') {
    const body = ctx.body || {};
    const site = String(body.site || cfg.defaultSite);
    const id = String(body.id || '');
    if (!cfg.sites[site]) return sendJson(res, 400, { error: `未知站点 ${site}` });
    const ok = removeAccount(site, id);
    if (!ok) return sendJson(res, 404, { error: `账号不存在：${id}` });
    return sendJson(res, 200, { ok: true, remaining: accountSnapshot(site).length });
  }

  // ---- 日志 ----
  if (p === '/logs' && method === 'GET') {
    const after = Number(url.searchParams.get('after') || 0);
    return sendJson(res, 200, recentLogs(after));
  }

  // ---- 用量统计 ----
  if (p === '/usage' && method === 'GET') {
    const days = Number(url.searchParams.get('days') || 7);
    return sendJson(res, 200, usageSnapshot(days));
  }
  if (p === '/usage/reset' && method === 'POST') {
    resetUsage();
    return sendJson(res, 200, { ok: true });
  }

  // ---- 模型探测（顺序执行，避免打爆上游） ----
  if (p === '/probe' && method === 'POST') {
    const body = ctx.body || {};
    const targets = Array.isArray(body.targets) ? body.targets.slice(0, 60) : [];
    const results = [];
    for (const t of targets) {
      const site = String(t.site || cfg.defaultSite);
      const model = String(t.model || '');
      if (!model || !cfg.sites[site]) continue;
      results.push(await probeModel(cfg, site, model));
      await new Promise((r) => setTimeout(r, 250));
    }
    return sendJson(res, 200, { ok: true, count: results.length, results });
  }

  // ---- 账号登录（设备授权） ----
  if (p === '/login/start' && method === 'POST') {
    const body = ctx.body || {};
    const site = String(body.site || cfg.defaultSite);
    if (!cfg.sites[site]) return sendJson(res, 400, { error: `未知站点 ${site}` });

    // TRAE 站点（kind==='trae'）没有 /v2/plugin/auth/* 设备授权接口，
    // 打过去只会拿到 404 或前台 HTML。这里提前返回「需要粘贴凭证」，
    // 让前端走 promptTokenLogin 分支，而不是抛一个看不懂的上游错误。
    // 必须放在 site 声明之后，否则会踩 TDZ（Cannot access 'site' before initialization）。
    if (cfg.sites[site].kind === 'trae') {
      return sendJson(res, 400, {
        error: {
          message: `[${site}] TRAE 站点不支持网页授权，需要粘贴凭证`,
          type: 'need_token',
          code: 'need_token',
        },
        needToken: true,
        need_token: true,
        hint:
          '取法：在电脑浏览器登录 www.trae.cn（或用 Trae IDE 登录后）→ F12 → Application → Local Storage ' +
          '→ 找到 trae-credential / auth 相关条目，整段 JSON 复制过来；' +
          '至少要有 Result.Token 与 Result.RefreshToken，' +
          '并且要带上 device（privateKey/publicKey/deviceId），否则刷新 token 会失败。',
      });
    }

    const r = await startLogin(cfg, site);
    清理过期登录态(); // 先清扫，避免 map 只增不减
    loginStates.set(site, {
      ...r,
      at: Date.now(),
      label: body.label ? String(body.label).slice(0, 40) : null,
    });
    return sendJson(res, 200, r);
  }

  if (p === '/login/poll' && method === 'GET') {
    const site = String(url.searchParams.get('site') || cfg.defaultSite);
    const st = loginStates.get(site);
    if (!st) return sendJson(res, 400, { error: '请先点击「开始登录」' });
    // 超时未完成 → 视为失效，顺手删掉（否则用户关页面后这条永远留着）
    if (st.at && Date.now() - st.at > LOGIN_STATE_TTL_MS) {
      loginStates.delete(site);
      return sendJson(res, 400, { error: '登录会话已超时（超过 15 分钟），请重新开始登录' });
    }
    const r = await pollLogin(cfg, site, st.state, { label: st.label || null });
    if (r.done) {
      loginStates.delete(site);
      return sendJson(res, 200, {
        done: true,
        account_id: r.auth.id,
        label: r.auth.label,
        uid: r.auth.uid,
        nickname: r.auth.nickname,
        expires_at: r.auth.expiresAt,
        account_count: accountSnapshot(site).length,
      });
    }
    return sendJson(res, 200, { done: false, msg: r.msg });
  }

  // ---- 粘贴凭证登录（TRAE 专用旁路）----
  // TRAE 没有设备授权接口，只能手工把凭证搬进来。
  // 接受两种输入：完整 trae-credential.json，或裸 JWT 字符串。
  if (p === '/login/token' && method === 'POST') {
    const body = ctx.body || {};
    const site = String(body.site || '');
    if (!cfg.sites[site]) return sendJson(res, 400, { error: `未知站点 ${site}` });
    if (cfg.sites[site].kind !== 'trae') {
      return sendJson(res, 400, { error: `[${site}] 该站点用网页授权即可，不需要粘贴凭证` });
    }
    const raw = String(body.token || '').trim();
    if (!raw) return sendJson(res, 400, { error: '凭证内容为空' });

    let cred = null;
    if (raw.startsWith('{')) {
      try {
        cred = JSON.parse(raw);
      } catch (e) {
        return sendJson(res, 400, { error: `凭证 JSON 解析失败：${e.message}` });
      }
    } else {
      cred = { Result: { Token: raw } };
    }

    const token = cred?.Result?.Token || cred?.Token || cred?.token || '';
    if (!token) {
      return sendJson(res, 400, {
        error: '没找到 Result.Token —— 请确认复制的是完整的 trae-credential.json',
      });
    }
    const refreshToken = cred?.Result?.RefreshToken || cred?.RefreshToken || cred?.refreshToken || '';

    // 从 JWT payload 读 uid / 过期时间（payload 是第二段，base64url）
    let uid = cred?.user?.UserID ? String(cred.user.UserID) : null;
    let nickname = cred?.user?.ScreenName || null;
    let expiresAt = null;
    try {
      const p2 = token.split('.')[1];
      const pad = p2 + '='.repeat((4 - (p2.length % 4)) % 4);
      const payload = JSON.parse(Buffer.from(pad.replace(/-/g, '+').replace(/_/g, '/'), 'base64').toString('utf8'));
      if (!uid && payload?.data?.id) uid = String(payload.data.id);
      if (payload?.exp) expiresAt = payload.exp * 1000;
    } catch { /* JWT 解不开就留空 */ }

    // 拿不到 uid 就不能建号：addAccount 靠 uid 判断「同一个号重新登录」，
    // uid 为空会直接多插一条脏账号（之前实测踩过，池子里出现 uid=null 的幽灵号）。
    if (!uid) {
      return sendJson(res, 400, {
        error:
          '凭证里读不出用户 ID（uid）。请确认粘贴的是完整的 trae-credential.json，' +
          '且其中 Result.Token 是 TRAE 的登录 JWT（三段式、以 eyJ 开头）。',
      });
    }

    // device 密钥：刷新 token 必需，缺了等于拿到一个 30 天后必然失效的号
    const device = cred?.device
      ? {
          deviceId: cred.device.deviceId || '',
          machineId: cred.device.machineId || cred.device.deviceId || '',
          privateKey: cred.device.privateKey || '',
          publicKey: cred.device.publicKey || '',
        }
      : null;
    const hasDeviceKey = !!(device && device.privateKey && device.deviceId);

    const saved = addAccount(
      site,
      {
        site,
        accessToken: token,
        refreshToken,
        expiresAt,
        domain: cred?.domain || cfg.sites[site].origin || undefined,
        uid,
        nickname,
      },
      { label: body.label ? String(body.label).slice(0, 40) : null },
    );
    // 签到设备号必须是 12~20 位纯数字（见 trae-checkin.mjs 的 isCheckinDeviceId），
    // 绝不能拿 device.deviceId（UUID）顶替 —— 那会让签到稳定返回 9074。
    const checkinId = [
      cred?.Result?.CheckinDeviceID,
      cred?.checkinDeviceId,
      cred?.device?.dcDeviceId,
      cred?.dcDeviceId,
    ].find((v) => /^\d{12,20}$/.test(String(v || '').trim()));

    if (device || checkinId) {
      // 一次性落盘：addAccount 已写过一次，这里改内存对象不会持久化；
      // 而 setAccountEnabled 会重新 loadPool 再写，同样会把 device 丢掉。
      const pool = loadPool(site);
      const acc = pool.accounts.find((x) => x.id === saved.id);
      if (acc) {
        if (device) acc.device = device;
        if (checkinId) acc.checkinDeviceId = String(checkinId).trim();
        acc.enabled = true;
        savePool(site, pool);
      }
    }

    // traecode/traework 共用同一份凭证文件，顺手同步一份过去，
    // 否则「在一个站点加了号，另一个站点还是空的」。
    const other = site === 'traecode' ? 'traework' : 'traecode';
    if (cfg.sites[other]?.kind === 'trae') {
      try {
        const o = addAccount(
          other,
          { site: other, accessToken: token, refreshToken, expiresAt, domain: cred?.domain, uid, nickname },
          { label: body.label ? String(body.label).slice(0, 40) : null },
        );
        if (device || checkinId) {
          const pool2 = loadPool(other);
          const acc2 = pool2.accounts.find((x) => x.id === o.id);
          if (acc2) {
            if (device) acc2.device = device;
            if (checkinId) acc2.checkinDeviceId = String(checkinId).trim();
            acc2.enabled = true;
            savePool(other, pool2);
          }
        }
      } catch { /* 同步失败不影响本站点 */ }
    }

    warn(
      `[${site}] 已通过粘贴凭证添加账号 ${saved.id}（uid=${uid || '?'}，device密钥=${
        hasDeviceKey ? '有' : '缺'
      }）`,
    );
    return sendJson(res, 200, {
      ok: true,
      site,
      account: saved.id,
      label: saved.label,
      uid,
      expires_at: expiresAt,
      has_device_key: hasDeviceKey,
      warning: hasDeviceKey
        ? null
        : '没带 device 私钥，能用到 access token 过期为止，之后无法自动刷新，需要重新粘贴。',
      account_count: accountSnapshot(site).length,
    });
  }

  /**
   * 登出。带 id 时只删该账号；不带 id 时——为兼容旧行为——删掉该站点账号池，
   * 但保留账号记录（置为未登录）会更让人困惑，所以这里明确按「删账号」处理。
   */
  if (p === '/login/logout' && method === 'POST') {
    const body = ctx.body || {};
    const site = String(body.site || '');
    if (!cfg.sites[site]) return sendJson(res, 400, { error: `未知站点 ${site}` });
    const id = body.id ? String(body.id) : null;
    if (id) {
      if (!getAccount(site, id)) return sendJson(res, 404, { error: `账号不存在：${id}` });
      removeAccount(site, id);
      return sendJson(res, 200, { ok: true, site, removed: id, remaining: accountSnapshot(site).length });
    }
    // 没指定账号 → 清空整个站点（旧版语义）
    try {
      fs.rmSync(poolPathFor(site), { force: true });
      fs.rmSync(authPathFor(site), { force: true });
      if (site === 'cn-cli') fs.rmSync(paths.legacyAuth, { force: true });
    } catch (e) {
      return sendJson(res, 500, { error: e.message });
    }
    return sendJson(res, 200, { ok: true, site, remaining: 0 });
  }

  // ---- 服务控制 ----
  if (p === '/service/stop' && method === 'POST') {
    sendJson(res, 200, { ok: true, message: 'shutting down' });
    flushUsage();
    setTimeout(() => process.exit(0), 200);
    return;
  }

  // ---- 硬停止（真能停） ----
  // 为什么需要这一条：process.exit(0) 会被 App 的 libnode 宿主拦截，PID 不变；
  // App 自己的「停止」按钮只执行 pkill server.mjs，杀的是 node 子进程，
  // 而 GatewayService 是前台服务（isForeground=true），会把 node 重新拉起来。
  // 唯一真正有效的是 am force-stop：它杀整个进程组并把 App 标记为 stopped。
  if (p === '/service/hardstop' && method === 'POST') {
    sendJson(res, 200, { ok: true, message: 'force-stopping app' });
    flushUsage();
    // 先让响应发出去，再动手；否则前端拿不到 200 就被断连了
    setTimeout(() => {
      try {
        // 优先 root（su），退而求其次用 shizuku 的 rish
        const child = spawn('su', ['-c', 'am force-stop com.shizi.wbgateway'], {
          detached: true, stdio: 'ignore',
        });
        child.on('error', () => {
          // su 不可用时试 rish（Shizuku）
          try {
            spawn('sh', ['-c', 'am force-stop com.shizi.wbgateway'], {
              detached: true, stdio: 'ignore',
            }).unref();
          } catch { /* 都不行就靠外层 pkill 兜底 */ }
        });
        child.unref();
      } catch { /* 忽略：下面还有 pkill 兜底 */ }
      // 兜底：即使 am 失败，也把 node 杀掉；前端会轮询确认端口是否释放
      setTimeout(() => { try { process.exit(0); } catch {} }, 800);
    }, 250);
    return;
  }

  // ---- 签到 / 成长任务 ----
  // 站点不支持（无 billingBase）时明确回 501，前端据此隐藏入口。
  if (p === '/panel/status' && method === 'GET') {
    const site = url.searchParams.get('site') || cfg.defaultSite;
    if (!cfg.sites?.[site]) return sendJson(res, 400, { error: `未知站点：${site}` });
    if (!supportsPanel(cfg, site)) return sendJson(res, 501, { error: `[${site}] 该站点不支持签到/任务接口` });
    const accountId = resolveAccountId(site, url.searchParams.get('account'));
    try {
      const [checkin, tasks] = await Promise.all([
        checkinStatus(cfg, site, accountId).catch((e) => ({ error: e.message })),
        growthTasks(cfg, site, accountId).catch((e) => ({ error: e.message })),
      ]);
      return sendJson(res, 200, { site, account: accountId || null, checkin, tasks });
    } catch (e) {
      return sendJson(res, 502, { error: e.message });
    }
  }

  if (p === '/panel/checkin' && method === 'POST') {
    const site = url.searchParams.get('site') || cfg.defaultSite;
    if (!supportsPanel(cfg, site)) return sendJson(res, 501, { error: `[${site}] 不支持签到` });
    const accountId = resolveAccountId(site, url.searchParams.get('account'));
    try {
      const r = await doCheckin(cfg, site, accountId);
      return sendJson(res, 200, { ok: true, site, account: accountId || null, ...r });
    } catch (e) {
      return sendJson(res, 502, { error: e.message });
    }
  }

  if (p === '/panel/claim' && method === 'POST') {
    const site = url.searchParams.get('site') || cfg.defaultSite;
    const code = url.searchParams.get('task') || '';
    if (!supportsPanel(cfg, site)) return sendJson(res, 501, { error: `[${site}] 不支持任务领取` });
    const accountId = resolveAccountId(site, url.searchParams.get('account'));
    try {
      const r = await claimTask(cfg, site, code, accountId);
      return sendJson(res, 200, { ok: true, site, account: accountId || null, ...r });
    } catch (e) {
      return sendJson(res, e.status || 502, { error: e.message });
    }
  }

  // ---- 成长中心扩展：连登 / 抽奖 / 热力图 / 猫猫旅行 / Buddy ----
  // 统一走 /panel/growth?what=xxx，减少路由膨胀；写操作走 POST。
  // account=<id|uid> 可选：指定操作哪个账号，缺省用 pickAccount() 选中的「当前账号」。
  if (p === '/panel/growth') {
    const site = url.searchParams.get('site') || cfg.defaultSite;
    const what = url.searchParams.get('what') || 'streak';
    const accountId = resolveAccountId(site, url.searchParams.get('account'));
    if (!supportsPanel(cfg, site)) return sendJson(res, 501, { error: `[${site}] 不支持成长中心接口` });
    const readOnly = method === 'GET';
    try {
      let data;
      switch (what) {
        case 'streak':
          data = await streakStatus(cfg, site, accountId);
          break;
        case 'streak/redeem':
          if (readOnly) return sendJson(res, 405, { error: '需要 POST' });
          data = await redeemStreak(cfg, site, url.searchParams.get('tier'), accountId);
          break;
        case 'lottery':
          data = await lottery(cfg, site, { draw: method === 'POST', accountId });
          break;
        case 'heatmap':
          data = await heatmap(cfg, site, accountId);
          break;
        case 'travel':
          data = await travelStatus(cfg, site, accountId);
          break;
        case 'travel/depart':
          if (readOnly) return sendJson(res, 405, { error: '需要 POST' });
          data = await travelAction(cfg, site, 'depart', Number(url.searchParams.get('location')), accountId);
          break;
        case 'travel/claim':
          if (readOnly) return sendJson(res, 405, { error: '需要 POST' });
          data = await travelAction(cfg, site, 'claim', null, accountId);
          break;
        case 'buddy':
          data = await buddyInfo(cfg, site, accountId);
          break;
        case 'buddy/unlock':
          if (readOnly) return sendJson(res, 405, { error: '需要 POST' });
          data = await unlockBuddy(cfg, site, accountId);
          break;
        default:
          return sendJson(res, 400, { error: `未知 what：${what}` });
      }
      return sendJson(res, 200, { site, what, account: accountId || null, ...data });
    } catch (e) {
      return sendJson(res, e.status || 502, { error: e.message });
    }
  }

  // ---- 对话活跃上报：推进依赖对话的任务进度 ----
  if (p === '/panel/report' && method === 'POST') {
    const site = url.searchParams.get('site') || cfg.defaultSite;
    if (!supportsPanel(cfg, site)) return sendJson(res, 501, { error: `[${site}] 不支持上报` });
    const n = Number(url.searchParams.get('count') || 1);
    const modelId = url.searchParams.get('model') || undefined;
    try {
      const r = await reportChats(cfg, site, n, { modelId });
      return sendJson(res, 200, { ok: true, site, ...r });
    } catch (e) {
      return sendJson(res, e.status || 502, { error: e.message });
    }
  }

  // ---- 自动任务：手动跑一轮（后台定时器由 server 侧启动） ----
  // scope=all 时遍历池内所有账号；缺省只跑当前账号（兼容旧行为）。
  if (p === '/panel/auto' && method === 'POST') {
    const site = url.searchParams.get('site') || cfg.defaultSite;
    const scope = url.searchParams.get('scope') || 'one';
    if (!supportsPanel(cfg, site)) return sendJson(res, 501, { error: `[${site}] 不支持自动任务` });
    try {
      const r = scope === 'all'
        ? await autoRoundAll(cfg, site)
        : await autoRound(cfg, site, { accountId: resolveAccountId(site, url.searchParams.get('account')) });
      return sendJson(res, 200, { ok: true, site, scope, ...r });
    } catch (e) {
      return sendJson(res, e.status || 502, { error: e.message });
    }
  }

  // ---- 全号编排（多账号）：一次操作池内所有账号 ----
  //
  // 原版所有面板接口都只作用于 pickAccount() 选中的「当前账号」，
  // 5 个号的池子实际只跑 1 个。这一组接口补齐「对所有账号执行」的能力。
  // 统一 POST（都是写操作），内部按 800ms 账号间隔节流，避免触发上游风控。
  //
  //   POST /console/api/panel/all?what=snapshot   只读总览（不写任何东西）
  //   POST /console/api/panel/all?what=checkin    全号签到
  //   POST /console/api/panel/all?what=streak     全号连登兑换 + 抽奖
  //   POST /console/api/panel/all?what=claim      全号领取已达标奖励
  //   POST /console/api/panel/all?what=travel     全号猫猫旅行巡检
  if (p === '/panel/all' && method === 'POST') {
    const site = url.searchParams.get('site') || cfg.defaultSite;
    const what = url.searchParams.get('what') || 'snapshot';
    if (!supportsPanel(cfg, site)) return sendJson(res, 501, { error: `[${site}] 不支持成长中心接口` });
    const includeUnusable = url.searchParams.get('unusable') === '1';
    try {
      let data;
      switch (what) {
        case 'snapshot':
          data = await allSnapshot(cfg, site);
          break;
        case 'checkin':
          data = await allCheckin(cfg, site, { includeUnusable: includeUnusable || true });
          break;
        case 'streak':
          data = await allStreak(cfg, site, { draw: url.searchParams.get('draw') !== '0' });
          break;
        case 'claim':
          data = await allClaim(cfg, site, { includeUnusable });
          break;
        case 'travel': {
          // 目的地由前端下拉框选择；不传则沿用 panel-all 里的默认值。
          const loc = Number(url.searchParams.get('location'));
          data = await allTravel(cfg, site, {
            includeUnusable,
            locationId: Number.isInteger(loc) && loc > 0 ? loc : null,
          });
          break;
        }
        case 'credits':
          data = await creditsOverview(cfg, site);
          break;
        default:
          return sendJson(res, 400, { error: `未知 what：${what}` });
      }
      return sendJson(res, 200, { ok: true, site, what, ...data });
    } catch (e) {
      return sendJson(res, e.status || 502, { error: e.message });
    }
  }

  // ---- 凭证保活：体检 / 手动续期 ----
  //
  // GET  /console/api/keepalive?site=   → 只体检，列出每个号 RT 剩余寿命，不刷新
  // POST /console/api/keepalive?site=   → 实际续期（RT 剩余 < threshold 天才刷）
  //
  // refresh_token 每次刷新只顺延 30 天，而网关原来只在 AT 到期前 5 分钟才动，
  // 中间 28 天完全不管，错过那 5 分钟账号就掉。这里给个能随时看、随时手动补的入口。
  if (p === '/keepalive') {
    const site = url.searchParams.get('site') || cfg.defaultSite;
    if (!cfg.sites?.[site]) return sendJson(res, 400, { error: `未知站点：${site}` });
    const thresholdDays = Number(url.searchParams.get('days')) > 0
      ? Number(url.searchParams.get('days'))
      : (Number(cfg.keepaliveThresholdDays) > 0 ? Number(cfg.keepaliveThresholdDays) : 7);
    const dryRun = method === 'GET';
    // Trae 站点只有一份凭证，结构不同，走 keepaliveAny 的统一分派
    if (cfg.sites?.[site]?.kind === 'trae') {
      try {
        const r = await keepaliveAny(cfg, site, { thresholdDays, dryRun });
        return sendJson(res, 200, {
          ok: true, site, mode: dryRun ? 'check' : 'refresh',
          kind: 'trae',
          total: r.hasCred ? 1 : 0,
          needRefresh: r.needsRefresh ? 1 : 0,
          accounts: [{
            account: site,
            label: 'Trae 凭证',
            rtType: 'Offline',
            daysLeft: r.rtDaysLeft,
            needRefresh: r.needsRefresh,
            refreshed: r.refreshed,
            reason: r.error || r.reason,
          }],
          atDaysLeft: r.atDaysLeft,
          rtDaysLeft: r.rtDaysLeft,
        });
      } catch (e) {
        return sendJson(res, 502, { error: e.message });
      }
    }
    try {
      if (dryRun) {
        // 体检模式：只读，不写任何东西
        const rows = (listAccounts(site) || []).filter((a) => a && a.refreshToken).map((a) => {
          const chk = keepaliveCheck(a, { thresholdDays });
          return {
            account: a.id,
            label: a.label || (a.uid ? a.uid.slice(0, 8) : a.id),
            enabled: a.enabled !== false,
            rtType: chk.type,
            daysLeft: chk.daysLeft == null ? null : Number(chk.daysLeft.toFixed(1)),
            needRefresh: chk.need,
            reason: chk.reason,
          };
        }).sort((x, y) => (x.daysLeft ?? 9e9) - (y.daysLeft ?? 9e9));
        return sendJson(res, 200, {
          ok: true, site, mode: 'check', thresholdDays,
          total: rows.length,
          needRefresh: rows.filter((r) => r.needRefresh).length,
          accounts: rows,
        });
      }
      const r = await keepaliveSite(cfg, site, {
        thresholdDays,
        includeDisabled: url.searchParams.get('disabled') === '1',
      });
      return sendJson(res, 200, { ok: true, site, mode: 'refresh', ...r });
    } catch (e) {
      return sendJson(res, e.status || 502, { error: e.message });
    }
  }

  // ---- 运行态诊断：上游健康 / 会话粘性 / 选号策略 ----
  //
  // GET  /console/api/diagnostics  一次看全：上游滑窗健康、会话粘性分布、当前策略与分组
  // POST /console/api/diagnostics?reset=health|sticky  重置对应统计
  if (p === '/diagnostics') {
    if (method === 'POST') {
      const what = url.searchParams.get('reset') || '';
      const cleared = {};
      if (what === 'health') { resetHealth(); cleared.health = true; }
      if (what === 'sticky') { cleared.sticky = resetSticky(); }
      if (!Object.keys(cleared).length) {
        return sendJson(res, 400, { error: 'reset 需要 health 或 sticky' });
      }
      return sendJson(res, 200, { ok: true, cleared });
    }
    const site = url.searchParams.get('site') || cfg.defaultSite;
    return sendJson(res, 200, {
      ok: true,
      site,
      // 上游劣化滑窗：慢请求占比 / 5xx 占比 / TTFB 分位
      upstream: healthSnapshot(),
      // 会话粘性：哪个号被多少个会话绑着（用于确认缓存是否真的复用）
      sticky: stickyStats(),
      // 当前选号策略（热生效，改 config 不用重启）
      strategy: cfg.pool?.selectionStrategy || 'expiry',
      // 密钥分组：哪个 apiKey 只能用哪些组
      apiKeyGroups: cfg.apiKeyGroups || {},
      // 号池里出现过的全部组
      groups: listGroups(site),
      // Trae 站点的用量（其它站点没有这个字段）
      ...(cfg.sites?.[site]?.kind === 'trae'
        ? await (async () => {
          try {
            const { traeUsageSummary } = await import('./trae-openai.mjs');
            return { trae: await traeUsageSummary(cfg, site) };
          } catch (e) {
            return { trae: { error: String(e?.message || e).slice(0, 160) } };
          }
        })()
        : {}),
    });
  }

  // ---- Trae 积分用量 ----
  // GET /console/api/trae/quota?site=traecode
  // 返回：当前余额、累计消耗、本进程内的采样统计
  //
  // 为什么单独开一个接口而不是塞进 /usage：
  //   Trae 的计费单位和 WorkBuddy 的 credit 完全不同，混在一起数字没意义。
  if (p === '/trae/quota') {
    const site = url.searchParams.get('site') || 'traecode';
    if (cfg.sites?.[site]?.kind !== 'trae') {
      return sendJson(res, 400, { error: `${site} 不是 Trae 站点` });
    }
    try {
      const { traeUsageSummary } = await import('./trae-openai.mjs');
      const r = await traeUsageSummary(cfg, site);
      return sendJson(res, 200, { ok: true, ...r });
    } catch (e) {
      return sendJson(res, 502, { error: String(e?.message || e) });
    }
  }

  // GET|POST /console/api/trae/checkin?site=traecode[&account=<id>]
  // TRAE 的签到接口和 WorkBuddy 完全不同（走 ug 风控 + 设备号 + Cloud-IDE-JWT），
  // 不能复用 /panel/checkin（那条被 supportsPanel 按 billingBase 拦掉）。
  // 这里直接对接 src/trae-checkin.mjs。
  if (p === '/trae/checkin') {
    const site = url.searchParams.get('site') || 'traecode';
    if (cfg.sites?.[site]?.kind !== 'trae') {
      return sendJson(res, 400, { error: `[${site}] 不是 TRAE 站点` });
    }
    const accountId = resolveAccountId(site, url.searchParams.get('account'));
    // getAccount(site, null) 恒为 null（内部是 id === id 精确匹配），
    // 所以没指定 account 时必须自己从池里挑，否则永远报「没有可用账号」。
    const acc = accountId
      ? getAccount(site, accountId)
      : (loadPool(site).accounts.find((a) => a.enabled !== false && a.accessToken) || null);
    if (!acc || !acc.accessToken) {
      return sendJson(res, 404, { error: `[${site}] 没有可用账号，请先添加凭证` });
    }

    // doCheckin 需要 { token, deviceId, Result:{CheckinDeviceID} } 这几种形状，
    // 池子里的账号结构并不完全一致，这里补齐成它认的格式。
    const cred = {
      token: acc.accessToken,
      deviceId: acc.device?.deviceId || '',
      checkinDeviceId: acc.checkinDeviceId || '',
      Result: { CheckinDeviceID: acc.checkinDeviceId || acc.Result?.CheckinDeviceID || '' },
      device: acc.device || null,
    };

    try {
      if (method === 'GET') {
        const status = await traeCheckinStatus(cred.token, cred.Result.CheckinDeviceID);
        return sendJson(res, 200, { ok: true, site, account: acc.id, status });
      }
      if (method !== 'POST') return sendJson(res, 405, { error: '只支持 GET / POST' });
      const r = await traeDoCheckin(cred);
      return sendJson(res, r.ok ? 200 : (r.skipped ? 400 : 502), { site, account: acc.id, ...r });
    } catch (e) {
      return sendJson(res, 502, { error: String(e?.message || e) });
    }
  }

  // ---- 账号分组：给某个号贴组标签 ----
  // POST /console/api/pool/group?site=&id=&group=fast
  if (p === '/pool/group' && method === 'POST') {
    const site = url.searchParams.get('site') || cfg.defaultSite;
    const id = url.searchParams.get('id') || '';
    const group = url.searchParams.get('group') || '';
    if (!id) return sendJson(res, 400, { error: '缺少 id' });
    try {
      const r = setAccountGroup(site, id, group);
      if (!r) return sendJson(res, 404, { error: `账号不存在：${id}` });
      return sendJson(res, 200, { ok: true, site, account: id, group: group || null, groups: listGroups(site) });
    } catch (e) {
      return sendJson(res, 500, { error: e.message });
    }
  }

  return sendJson(res, 404, { error: `未知控制台接口 ${method} ${p}` });
}
