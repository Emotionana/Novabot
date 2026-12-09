// 本地反代服务入口：把 WorkBuddy（CodeBuddy）账号能力暴露为
//   - OpenAI 兼容：/v1/models、/v1/chat/completions
//   - Anthropic 兼容：/v1/messages、/v1/messages/count_tokens
//   - 控制台：/console（本机网页控制台）
// 仅供本机（默认 127.0.0.1）使用，不读写本项目目录以外的任何文件。
import http from 'node:http';
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { loadConfig, getLastConfigIssues, paths, siteKeys, authKeys, primaryKey, ROOT, getConfigDir } from './src/config.mjs';
import { getAuth, isLoggedIn } from './src/auth.mjs';
import { handleChatCompletions, handleModels } from './src/openai.mjs';
import { handleResponses } from './src/responses.mjs';
import { handleMessages, handleCountTokens } from './src/anthropic.mjs';
import { queryCredit, supportsCreditQuery } from './src/upstream.mjs';
import { listAccounts, recordCreditInfo } from './src/pool.mjs';
import { handleConsoleApi } from './src/console-api.mjs';
import { startAutoTask } from './src/autotask.mjs';
import { keepaliveSite, keepaliveAny, keepaliveCheck, rtExpiryOf, rtTypeOf } from './src/keepalive.mjs';
import { allSnapshot, allCheckin, allStreak } from './src/panel-all.mjs';
import { flushUsage } from './src/usage.mjs';
import { flushPool } from './src/pool.mjs';
import { createRateLimiter } from './src/ratelimit.mjs';
import { readJsonBody, sendJson, sendError } from './src/util.mjs';
import { log, warn, error, configureFileLogging } from './src/log.mjs';
import { healthSnapshot, resetHealth } from './src/healthwatch.mjs';
import { stickyStats, resetSticky } from './src/sticky.mjs';
import { execFile } from 'node:child_process';

/**
 * 推一条真机系统通知（Android）。
 *
 * 网关以 App 的 uid 跑在手机上，但 Node 进程没有 NotificationManager，
 * 只能走 `cmd notification post`（Android 11+ 的 shell 能力，实测可用）。
 * 失败静默——通知是锦上添花，不能因为它把巡检搞挂。
 */
function notify(title, text) {
  const arg = String(text || '').replace(/["`$\\]/g, ' ').slice(0, 400);
  const t = String(title || 'WorkBuddy').replace(/["`$\\]/g, ' ').slice(0, 60);
  try {
    execFile('cmd', ['notification', 'post', '-S', 'bigtext', '-t', t, 'wb_expiry', arg],
      { timeout: 8000 }, () => {});
  } catch { /* 没有 cmd 或权限不足时静默 */ }
}

// 配置读不出来时要给出可读提示，而不是抛一串裸栈。
// 尤其是 JSON 语法错误——用户手改 config.json 很容易漏个逗号。
let cfg;
let configIssues = [];
try {
  cfg = loadConfig();
  // loadConfig 内部已完成校验与降级，并记录了发现的问题（getLastConfigIssues）
  configIssues = getLastConfigIssues();
} catch (e) {
  error('读取 config.json 失败，服务无法启动：');
  error(`  ${e.message}`);
  if (e.code === 'INVALID_CONFIG_JSON') {
    error(`  文件位置：${paths.config}`);
    error('  常见原因：手改时漏了逗号、多了逗号，或用了单引号（JSON 只认双引号）。');
    error('  可以用 node -e "JSON.parse(require(\'fs\').readFileSync(\'config.json\',\'utf8\'))" 检查语法。');
    error('  修好后重新启动；若想回到默认配置，可先备份再删除该文件。');
  }
  process.exit(1);
}

// 控制台会话 token：注入到控制台页面里，避免把 apiKey 暴露在浏览器中。
//
// ── 为什么要持久化 ──
//
// 原来每次启动都 randomBytes，于是**重启一次就把所有已打开的控制台页面踢下线**：
// 页面里嵌的是旧 token，之后每隔 20 秒轮询一次 /state、/logs、/panel 全部 401，
// 用户看到的是「积分中心报错」「加载失败」—— 完全看不出真正原因只是「网关重启了」。
//
// 改成持久化：首次启动生成并写盘（正式运行时 token 不变）。这不降低安全性，因为：
//   · token 本身不是认证凭据，它只证明「这个浏览器读过 /console 页面」；
//   · 页面本身只允许本机 Origin 打开（consoleOriginAllowed），跨域读不到；
//   · 文件权限 600，与 config.json 同级别保护。
//
// 一个副作用：多次重启后 sessionStorage 里那个「15 秒内不重复刷新」的时间锁
// 不再被反复触发，页面不会反复自刷。
const CONSOLE_TOKEN = loadOrCreateConsoleToken();

/**
 * 读取已保存的控制台 token；没有就生成一个并落盘。
 *
 * 读写失败一律降级为「本次进程内有效」，绝不能因为 token 文件写不了就启动不了。
 */
function loadOrCreateConsoleToken() {
  // 用配置目录而不是 ROOT：测试把 WB_CONFIG_DIR 指到临时目录时，
  // 会话令牌不该再落进仓库根（否则 `npm test` 会污染工作区）。
  const tokenFile = path.join(getConfigDir(), 'console-token.json');
  try {
    const raw = fs.readFileSync(tokenFile, 'utf8');
    const j = JSON.parse(raw);
    const t = String(j?.token || '');
    // 长度校验：防止文件被截断/手改成了废值
    if (/^[0-9a-f]{32}$/.test(t)) return t;
  } catch {
    /* 文件不存在或损坏 → 走下面的生成分支 */
  }
  const t = crypto.randomBytes(16).toString('hex');
  try {
    const tmp = tokenFile + '.tmp';
    fs.writeFileSync(tmp, JSON.stringify({ token: t, created_at: new Date().toISOString() }, null, 2) + '\n', { mode: 0o600 });
    // 先写 tmp 再 rename：避免写到一半崩了留下损坏文件
    fs.renameSync(tmp, tokenFile);
    try { fs.chmodSync(tokenFile, 0o600); } catch { /* 有些文件系统不支持 */ }
  } catch (e) {
    // 写不了就算了，本次进程内照常用
    warn('控制台 token 无法持久化（' + String(e?.message || e).slice(0, 80) + '），本次启动后失效');
  }
  return t;
}
const CONSOLE_DIR = path.join(ROOT, 'console');

// ---- 限流 ----
// 服务只绑 127.0.0.1，所以要挡的不是远程攻击，而是：
//   - 客户端 bug 造成的失控重试循环
//   - 重端点被反复触发（/console/api/probe 一次最多 60 次上游调用 + 至少 15 秒）
// 放在**鉴权与路由之前**：这样未授权的请求也能被廉价拒掉，
// 而不是先做完鉴权才发现对方在刷。
// 默认值刻意放宽，正常单用户使用（含编码 agent 的工具调用突发）远达不到。
const 限流配置 = cfg.rateLimit || {};
const 限流开启 = 限流配置.enabled !== false;
const 全局限流 = 限流开启
  ? createRateLimiter({ windowMs: 限流配置.windowMs, max: 限流配置.max })
  : null;
// /probe 单独一档，阈值更严
const 探测限流 = 限流开启 ? createRateLimiter({ windowMs: 限流配置.windowMs, max: 限流配置.probeMax }) : null;

/**
 * 请求来源标识（限流分桶键）。
 *
 * 原来的实现只取 remoteAddress。服务只绑 127.0.0.1，于是**所有**请求
 * （DSH、Codex、浏览器控制台、临时脚本）的 remoteAddress 都是同一个回环地址，
 * 全部挤进同一个 600/10s 的桶里 —— 同时跑几个客户端就会互相把对方限流掉，
 * 而且日志里分不清是谁在刷。
 *
 * 现在的分桶顺序：
 *   1) 带 apiKey 的请求 → 按「key 指纹 + UA 指纹」分桶，一个客户端一个桶
 *   2) 控制台会话     → 按「console + UA 指纹」分桶（控制台不该挤占 API 桶）
 *   3) 都没有           → 退回 IP（保留「未授权洪泛」的防护，绑 0.0.0.0 时仍有效）
 *
 * 为什么用**指纹**而不是原值：限流键会进 Map、也可能进日志。apiKey 是唯一鉴权凭证，
 * 明文写进内存键里没有额外价值，反而扩大暴露面。用 sha256 前 12 位足够区分。
 */
function 指纹(s) {
  if (!s) return '';
  return crypto.createHash('sha256').update(String(s)).digest('hex').slice(0, 12);
}

function 来源标识(req) {
  const ua = 指纹(req.headers['user-agent'] || '');
  // clientKey 已经处理了 Authorization: Bearer / X-Api-Key 的解析
  let key = '';
  try { key = clientKey(req) || ''; } catch { key = ''; }
  if (key) return `key:${指纹(key)}:ua:${ua || '-'}`;
  const consoleTok = req.headers['x-console-token'];
  if (consoleTok) return `console:${ua || '-'}`;
  return `ip:${req.socket?.remoteAddress || 'unknown'}`;
}

function consoleAuthorized(req) {
  if ((req.headers['x-console-token'] || '') === CONSOLE_TOKEN) return true;
  return authorized(req); // 也允许直接用 apiKey 调控制台接口（方便脚本）
}

/**
 * 本机来源校验（用于 /console 页面与控制台接口）。
 *
 * 为什么需要：服务虽只监听 127.0.0.1，但本机服务对「用户浏览器里打开的任意网页」同样可达。
 * 跨站页面发起 fetch('http://127.0.0.1:8788/console') 时，源是恶意页面、目标是本机，
 * 若响应带 ACAO:* 且页面无需鉴权，对方就能读走内联在 HTML 里的会话 token，
 * 进而调用控制台接口（切模型 / 删凭证 / 停服）。因此这里必须校验来源。
 *
 * 判定规则：
 *   - 无 Origin（curl / ask.mjs / stop.mjs 等本机工具，以及同源导航）→ 放行
 *   - Origin 的 host 属于本机回环地址（localhost / 127.x / [::1]）→ 放行
 *   - 其他一律拒绝
 * 同时校验 Host 头，抵御 DNS rebinding（恶意域名重绑定到 127.0.0.1 时 Host 仍是外部域名）。
 */
const LOOPBACK_HOSTNAMES = new Set(['localhost', '127.0.0.1', '[::1]', '::1']);

function isLoopbackHostname(hostname) {
  const h = String(hostname || '').toLowerCase().replace(/\.$/, '');
  if (LOOPBACK_HOSTNAMES.has(h)) return true;
  // 127.0.0.0/8 整个网段都视作本机
  return /^127\.\d{1,3}\.\d{1,3}\.\d{1,3}$/.test(h);
}

/** 请求的 Host 是否指向本机（挡 DNS rebinding）。 */
function hostIsLocal(req) {
  const host = req.headers.host || '';
  if (!host) return true; // HTTP/1.0 等无 Host 的场景，交由 Origin 判定
  try {
    const { hostname } = new URL(`http://${host}`);
    return isLoopbackHostname(hostname);
  } catch {
    return false;
  }
}

/** 控制台来源是否可信。 */
function consoleOriginAllowed(req) {
  if (!hostIsLocal(req)) return false;
  const origin = req.headers.origin;
  if (!origin) return true; // 同源导航 / 本机工具：不带 Origin
  try {
    const { hostname } = new URL(origin);
    return isLoopbackHostname(hostname);
  } catch {
    return false;
  }
}

/** 汇总各站点登录状态。 */
function siteState(cfgIn) {
  return siteKeys(cfgIn).map((site) => {
    const a = getAuth(site);
    return {
      site,
      label: cfgIn.sites[site].label,
      apiBase: cfgIn.sites[site].apiBase,
      logged_in: isLoggedIn(site),
      uid: a.uid ? String(a.uid).slice(0, 8) + '…' : null,
      nickname: a.nickname || null,
      token_expires_at: a.expiresAt ? new Date(a.expiresAt).toISOString() : null,
    };
  });
}

function clientKey(req) {
  const auth = req.headers.authorization || '';
  if (auth.toLowerCase().startsWith('bearer ')) return auth.slice(7).trim();
  return (req.headers['x-api-key'] || '').toString().trim() || auth.trim();
}

function authorized(req) {
  // 注意：密钥为空时必须视为「未配置密钥」而不是「放行」。
  // 原本的 !cfg.apiKey 会让被误清空的配置变成完全无鉴权，这里显式判定。
  // apiKey 可以是字符串或字符串数组，数组里每个都有效（见 config.mjs 的 authKeys）。
  const keys = authKeys(cfg);
  if (!keys.length) return true; // 未配置密钥则不校验（仅建议本机场景）
  return keys.includes(clientKey(req));
}

const server = http.createServer(async (req, res) => {
  const started = Date.now();
  const url = new URL(req.url, `http://${req.headers.host || '127.0.0.1'}`);
  const pathname = url.pathname.replace(/\/+$/, '') || '/';

  const isConsolePath = pathname === '/console' || pathname === '/console/' || pathname.startsWith('/console/api/');

  // 控制台相关路径：绝不设置 ACAO:*，否则任意网页都能跨域读走页面内的会话 token
  // （页面无需鉴权即可访问，token 明文中内联在 HTML 里）。同时禁止被 iframe 嵌入。
  if (isConsolePath) {
    res.setHeader('Vary', 'Origin');
    if (consoleOriginAllowed(req)) {
      const origin = req.headers.origin;
      if (origin) {
        res.setHeader('Access-Control-Allow-Origin', origin);
        res.setHeader('Access-Control-Allow-Headers', 'Content-Type, X-Console-Token, Authorization, X-Api-Key');
        res.setHeader('Access-Control-Allow-Methods', 'GET,POST,OPTIONS');
      }
    } else {
      warn(`拒绝来自非本机来源的控制台请求：${req.method} ${pathname} origin=${req.headers.origin || '-'} host=${req.headers.host || '-'}`);
      return sendError(res, 403, '控制台仅允许本机访问', 'console_forbidden');
    }
    res.setHeader('X-Frame-Options', 'DENY');
    res.setHeader('Content-Security-Policy', "frame-ancestors 'none'");
  } else {
    // 对话接口需要跨域（浏览器内的客户端），保持原有宽松策略
    res.setHeader('Access-Control-Allow-Origin', '*');
    res.setHeader('Access-Control-Allow-Headers', '*');
    res.setHeader('Access-Control-Allow-Methods', 'GET,POST,OPTIONS');
  }
  if (req.method === 'OPTIONS') {
    res.writeHead(204);
    return res.end();
  }

  // ---- 存活探针 ----
  // 放在限流/鉴权之前：外壳 App 每秒探测一次状态，不能消耗配额，
  // 更不能因为探测本身触发 429 而被判定成「没起来」。
  if (pathname === '/healthz') {
    res.writeHead(200, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' });
    return res.end(JSON.stringify({ ok: true, pid: process.pid, uptime: Math.round(process.uptime()) }));
  }

  // ---- 限流 ----
  // 位置：OPTIONS 之后（预检不计入）、鉴权与路由之前（未授权洪泛也能被廉价拒掉）。
  // 两级：全局一档；/console/api/probe 另有一档更严的阈值。
  if (全局限流) {
    const ip = 来源标识(req);
    const 全局结果 = 全局限流.hit(ip);
    const 是重端点 = pathname.startsWith('/console/api/probe');
    const 重端点结果 = 是重端点 && 探测限流 ? 探测限流.hit(ip) : null;
    if (全局结果.limited || 重端点结果?.limited) {
      const 等待毫秒 = Math.max(全局结果.retryAfterMs || 0, 重端点结果?.retryAfterMs || 0);
      res.setHeader('Retry-After', String(Math.max(1, Math.ceil(等待毫秒 / 1000))));
      warn(
        `请求过于频繁已限流：${req.method} ${pathname} ip=${ip}`
        + `${重端点结果?.limited ? '（重端点额度用尽）' : ''}`,
      );
      return sendError(res, 429, '请求过于频繁，请稍后再试', 'rate_limited');
    }
  }

  const ac = new AbortController();
  res.on('close', () => {
    if (!res.writableEnded) ac.abort(new Error('client closed'));
  });

  try {
    // 无需鉴权：健康检查
    if (pathname === '/health' || pathname === '/healthz') {
      const sites = siteState(cfg);
      return sendJson(res, 200, {
        status: sites.some((s) => s.logged_in) ? 'ok' : 'not_logged_in',
        service: 'trae-gateway',
        sites,
        logged_in: sites.some((s) => s.logged_in),
      });
    }

    // 浏览器自动发起的「图标 / 爬虫声明」请求：直接 204 掉。
    // 这类请求不带 Authorization，落到鉴权失败分支会每分钟刷一堆 WARN 噪音，
    // 而它们对功能没有任何影响（控制台是纯页面，不依赖 favicon）。
    if (req.method === 'GET' && (pathname === '/favicon.ico' || pathname === '/apple-touch-icon.png'
      || pathname === '/apple-touch-icon-precomposed.png' || pathname === '/robots.txt')) {
      res.writeHead(204, { 'Cache-Control': 'public, max-age=86400' });
      return res.end();
    }

    // 控制台页面（本机可达；页面内注入会话 token，不含 apiKey）
    if ((pathname === '/console' || pathname === '/console/') && req.method === 'GET') {
      const file = path.join(CONSOLE_DIR, 'index.html');
      if (!fs.existsSync(file)) return sendError(res, 500, '控制台文件缺失：console/index.html');
      let html = fs.readFileSync(file, 'utf8');
      html = html.replace('<head>', `<head>\n<script>window.__WB_TOKEN__=${JSON.stringify(CONSOLE_TOKEN)};</script>`);
      res.writeHead(200, { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' });
      return res.end(html);
    }

    // 控制台壁纸（用户自定义，可选；不存在时页面自动退回渐变底）
    if ((pathname === '/console/wallpaper' || pathname === '/console/wallpaper.jpg') && req.method === 'GET') {
      const file = path.join(ROOT, 'wallpaper.jpg');
      if (!fs.existsSync(file)) return sendError(res, 404, '未设置壁纸', 'no_wallpaper');
      const buf = fs.readFileSync(file);
      res.writeHead(200, {
        'Content-Type': 'image/jpeg',
        'Content-Length': buf.length,
        'Cache-Control': 'no-store',
      });
      return res.end(buf);
    }

    // 控制台 API（用会话 token 或 apiKey 鉴权）
    if (pathname.startsWith('/console/api/')) {
      if (!consoleAuthorized(req)) {
        warn(`控制台接口鉴权失败：${req.method} ${pathname}`);
        return sendError(res, 401, '控制台会话失效：请刷新页面重开 /console', 'invalid_console_token');
      }
      const body = req.method === 'POST' ? await readJsonBody(req) : null;
      return await handleConsoleApi({ cfg, req, res, url, body });
    }

    // 只读「发现类」接口：放行免鉴权。
    // 原因：不少客户端（如 CCSM / Codex 配置向导）会裸探基础地址与模型目录来做「同步模型」，
    // 不带 Authorization。这里只返回模型名与服务信息，不含任何密钥 / token，
    // 且服务只监听本机，因此免鉴权是安全的。
    //
    // 但「不含密钥」不等于「没有信息量」：模型目录会完整暴露这台机器跑着几个站点、
    // 每个站点有哪些模型、context_window 多大、谁更便宜。这对本机任何进程
    // （包括用户浏览器里打开的普通网页，只要能发同源请求）都是一份侦察地图。
    // 因此这里给一个可配置的开关：
    //   config.json 的 modelsRequireKey（默认 true：目录本身就是侦察信息）
    //   设为 false 时，裸探模型目录放行，兼容不填 Key 的老客户端。
    if (req.method === 'GET' && pathname.endsWith('/models')) {
      if (cfg.modelsRequireKey && !authorized(req)) {
        warn(`模型目录请求未授权：${req.method} ${pathname} key=${clientKey(req).slice(0, 6)}…`);
        return sendError(res, 401, '模型目录需要 API Key：请携带 Authorization: Bearer <apiKey>', 'invalid_api_key');
      }
      res.setHeader('X-Service', 'trae-gateway');
      return await handleModels({ cfg, req, res });
    }

    if (req.method === 'GET' && (pathname === '/' || pathname === '/v1' || pathname === '/v1/')) {
      res.setHeader('X-Service', 'trae-gateway');
      if (pathname !== '/') {
        // 基础地址被当成模型目录请求时，直接给一份 OpenAI 风格的模型列表
        return await handleModels({ cfg, req, res });
      }
      // 这个响应是**完全不鉴权**的（任何本机进程都能读），所以只能给最没有信息量的东西。
      // 绝对不要在这里写 config 路径：那等于直接告诉对方「去哪个文件里拿完整 apiKey 和全部凭证」，
      // 比模型目录泄露严重一个数量级。站点头与默认模型同样属于侦察信息，只在带 Key 时给。
      const ok = authorized(req);
      const body = {
        service: 'trae-gateway',
        console: `http://${cfg.host}:${cfg.port}/console`,
        endpoints: ['/v1/models', '/v1/chat/completions', '/v1/responses', '/v1/messages', '/v1/messages/count_tokens', '/status', '/health', '/console'],
      };
      if (ok) {
        body.sites = siteKeys(cfg);
        body.default_site = cfg.defaultSite;
        body.default_model = cfg.defaultModel;
        body.config = paths.config;
      } else {
        body.hint = '带上 Authorization: Bearer <apiKey> 可获得站点与默认模型信息';
      }
      return sendJson(res, 200, body);
    }

    if (!authorized(req)) {
      warn(`未授权的请求被拒绝：${req.method} ${pathname} key=${clientKey(req).slice(0, 6)}…`);
      return sendError(res, 401, 'API Key 不正确：请在请求头携带 Authorization: Bearer <config.json 里的 apiKey>', 'invalid_api_key');
    }

    // 各站点登录态 + 剩余积分（国际版计费口径不同，查询失败只返回错误信息）
    if (pathname === '/status') {
      const only = url.searchParams.get('site');
      const keys = siteKeys(cfg).filter((s) => !only || s === only);
      const out = [];
      for (const site of keys) {
        const a = getAuth(site);
        let credit = null;
        // 没有配置 billingBase 的站点不走计费接口，
        // 这里直接跳过，避免把「不适用」误报成查询失败。
        const creditSupported = supportsCreditQuery(cfg, site);
        if (isLoggedIn(site) && creditSupported) {
          try {
            credit = await queryCredit(cfg, site);
          } catch (e) {
            credit = { error: e.message };
          }
        }
        out.push({
          site,
          label: cfg.sites[site].label,
          apiBase: cfg.sites[site].apiBase,
          logged_in: isLoggedIn(site),
          uid: a.uid ? String(a.uid).slice(0, 8) + '…' : null,
          nickname: a.nickname || null,
          domain: a.domain || null,
          token_expires_at: a.expiresAt ? new Date(a.expiresAt).toISOString() : null,
          credit,
          credit_supported: creditSupported,
        });
      }
      return sendJson(res, 200, { sites: out, default_site: cfg.defaultSite });
    }

    // 优雅停止（供 stop.cmd / stop.mjs 调用；需要本地 API Key，避免被误触）
    if (pathname === '/admin/shutdown' && req.method === 'POST') {
      log('收到停止指令，服务即将退出');
      sendJson(res, 200, { ok: true, message: 'shutting down' });
      setTimeout(() => process.exit(0), 150);
      return;
    }

    // 路径容错：不同客户端拼接方式不同（如 TraeWork 会拼成 /v1/messages/chat/completions），
    // 这里按「路径中是否包含某段完整路径段」来判断，只要语义明确就命中对应处理器。
    //
    // 注意：用路径段（按 '/' 切分）匹配而不是裸 includes 子串，避免
    //   - 任意含 "messages" 子串的路径（如 /v1/mymessagesfoo）被误判
    //   - 仅后缀相似的路径（如 /v1/models2）被误判
    // 同时必须保留 TraeWork 那种「/v1/messages/chat/completions」的拼接容错，
    // 因此判定顺序为：responses → count_tokens → chat → messages（后者最宽，放最后）。
    //
    // 注：GET /v1/models 已在上面「免鉴权发现类接口」处提前处理，此处不再重复判断。
    const segs = pathname.split('/').filter(Boolean);
    const hasSeg = (...want) => {
      // 在 segments 里找连续匹配 want 的位置
      for (let i = 0; i + want.length <= segs.length; i++) {
        let ok = true;
        for (let j = 0; j < want.length; j++) {
          if (segs[i + j] !== want[j]) { ok = false; break; }
        }
        if (ok) return true;
      }
      return false;
    };
    const isCountTokens =
      req.method === 'POST' && (hasSeg('count_tokens') || hasSeg('count-tokens'));
    const isChat = req.method === 'POST' && hasSeg('chat', 'completions');
    const isMessages = req.method === 'POST' && hasSeg('messages');
    // Responses 协议（Codex 专用）：新增分支，不影响上面几条既有判断
    const isResponses = req.method === 'POST' && hasSeg('responses');

    if (isChat || isMessages) log(`→ ${req.method} ${pathname}${clientKey(req) ? '' : '（无 Key）'}`);

    if (isResponses) {
      const body = await readJsonBody(req);
      return await handleResponses({ cfg, req, res, body, signal: ac.signal, pathname });
    }

    if (isCountTokens) {
      const body = await readJsonBody(req);
      return handleCountTokens({ cfg, req, res, body });
    }

    if (isChat) {
      const body = await readJsonBody(req);
      return await handleChatCompletions({ cfg, req, res, body, signal: ac.signal, pathname });
    }

    if (isMessages) {
      const body = await readJsonBody(req);
      return await handleMessages({ cfg, req, res, body, signal: ac.signal, pathname });
    }

    warn(`收到未知路径请求：${req.method} ${pathname}（可选路径见 GET /）`);
    return sendError(
      res,
      404,
      `未知路径 ${req.method} ${pathname}。可用：/v1/chat/completions（OpenAI 格式）、/v1/responses（Codex 格式）、/v1/messages（Anthropic 格式）、/v1/models`,
      'not_found',
    );
  } catch (e) {
    const status = e.status || 500;
    if (ac.signal.aborted) {
      // 客户端已经断开，上游请求是被我们主动中止的 ——
      // 上面 res.on('close') 里 abort 的原因就是「client closed」，
      // 所以报错尾部的 client closed 不是上游的问题，是"没人等了"。
      //
      // 这既不是服务故障，也没人在等结果。之前按 status>=500 记成
      // ERROR「处理失败」，会把人引向错误方向（看起来像程序坏了）。
      // 客户端超时/取消时这条很常见，降级为 WARN 并写清真实原因。
      warn(`${req.method} ${pathname} 客户端已断开，上游请求已中止（不是服务故障）`);
    } else if (status >= 500) {
      error(`${req.method} ${pathname} 处理失败：`, e.stack || e.message);
    }
    // 响应已断开就别再写了（对端已销毁，写入没有意义）
    if (!res.headersSent && !res.writableEnded && !res.destroyed) sendError(res, status, e.message || 'internal error');
    else if (!res.writableEnded && !res.destroyed) res.end();
  } finally {
    if (pathname !== '/health') {
      // 记录非健康检查请求的耗时（流式请求由各自 handler 记录明细）
      void started;
    }
  }
});

server.keepAliveTimeout = 120000;
server.requestTimeout = 0; // 流式长连接不设总时长上限

/** 把配置校验问题打出来（启动成功与否都要能看到）。 */
function reportConfigIssues() {
  if (!configIssues.length) return;
  warn(`config.json 有 ${configIssues.length} 处问题已自动回退（原值可能被忽略）：`);
  for (const msg of configIssues) warn(`  · ${msg}`);
}

// 端口被占用等情况要给出可操作的提示，而不是抛一串裸栈
server.on('error', (e) => {
  error(`服务启动失败：${e.code || e.message}`);
  if (e.code === 'EADDRINUSE') {
    error(`  端口 ${cfg.port} 已被占用。可能已经有一个实例在运行：`);
    error('    · 查看状态：node status.mjs');
    error('    · 停止旧实例：node stop.mjs   或双击 stop.cmd');
    error(`    · 或改 config.json 里的 port 换一个端口`);
  } else if (e.code === 'EACCES') {
    error(`  没有权限监听 ${cfg.host}:${cfg.port}（1024 以下端口通常需要管理员权限）`);
  }
  reportConfigIssues();
  process.exit(1);
});

let autoTaskStopper = null;
let expiryStopper = null;
let keepaliveStopper = null;

server.listen(cfg.port, cfg.host, () => {
  // 按天落盘的运行日志：logs/YYYY-MM-DD.log，保留最近 7 天。
  // 原来的 stdout 被 App 重定向成单个 server.log，跑十几天就 1.8MB 且一直长，
  // 想查「昨天那次报错」得在整个文件里翻。这里自己管切分，跨天自动换文件。
  try {
    configureFileLogging(path.join(paths.root, 'logs'), { keepDays: 7 });
  } catch { /* 落盘不可用不影响服务 */ }
  log('WorkBuddy 反代已启动（国内版 + 国际版多站点）');
  log(`  控制台：http://${cfg.host}:${cfg.port}/console   ← 建议用桌面快捷方式打开`);
  log(`  监听地址：http://${cfg.host}:${cfg.port}   （仅本机可达）`);
  const keys = authKeys(cfg);
  if (!keys.length) {
    warn('  config.json 未配置 apiKey，服务当前不做鉴权（任何本机程序均可调用）。建议补一个随机密钥。');
  } else {
    // 不打印完整密钥，避免被日志文件/控制台历史泄露
    const first = primaryKey(cfg);
    const extra = keys.length > 1 ? `（另有 ${keys.length - 1} 个密钥同样有效）` : '';
    log(`  API Key：${first.slice(0, 6)}…${first.slice(-4)}${extra}（完整值见 config.json）`);
  }
  log(`  默认站点/模型：${cfg.defaultSite} / ${cfg.defaultModel}    配置文件：${paths.config}`);
  reportConfigIssues();
  for (const s of siteState(cfg)) {
    log(`  站点 ${s.site.padEnd(9)} ${s.logged_in ? `已登录 uid=${s.uid}` : '未登录'}   ${s.apiBase}`);
  }
  log('  未登录的站点可在控制台「账号登录」里点一下，或运行：node login.mjs --site <站点名>');
  log(`  OpenAI 客户端：Base URL = http://${cfg.host}:${cfg.port}/v1`);
  // 后台自动任务（签到 / 全号任务推进 / 连登兑换）：配置 autoTask 控制。
  //
  // 原版只对 pickAccount() 选中的「当前账号」跑一轮，5 个号的池子剩 4 个没人管。
  // 这里改成遍历池内所有可用账号，并对漏签的号补签——签到是纯正向收益，
  // 一个号一天 100 credit，漏一个就是白扔。
  const at = cfg.autoTask || {};
  if (at.enabled) {
    const atSite = at.site || cfg.defaultSite;
    const mins = Number(at.intervalMinutes) > 0 ? Number(at.intervalMinutes) : 30;
    autoTaskStopper = startAutoTask(cfg, atSite, {
      intervalMs: mins * 60 * 1000,
      // 每轮先补签，再推进成长任务
      beforeRound: async () => {
        try {
          const r = await allCheckin(cfg, atSite);
          if (r.checked > 0) log(`  自动任务：补签 ${r.checked}/${r.total} 个账号，+${r.credit} credit`);
          return r;
        } catch (e) {
          warn(`  自动任务：批量签到失败 ${String(e?.message || e).slice(0, 120)}`);
          return null;
        }
      },
      scope: at.scope || 'all',
      onRound: (r) => {
        const parts = [];
        if (r.total != null) parts.push(`账号 ${r.total} 个`);
        if (r.reported?.length) parts.push('上报 ' + r.reported.length + ' 条');
        if (r.claimed?.length) parts.push('领取 ' + r.claimed.map((x) => x.task || x).join(','));
        if (r.errors?.length) parts.push(`错误 ${r.errors.length} 项`);
        log(`  自动任务：已执行（站点 ${atSite}）${parts.length ? ' ' + parts.join(' | ') : ' 无待办'}`);
        for (const e of (r.errors || []).slice(0, 5)) warn(`     · ${e}`);
      },
    });
    log(`  自动任务：已开启（站点 ${atSite}，每 ${mins} 分钟一轮，范围 ${at.scope || 'all'}）`);
  } else {
    log('  自动任务：未开启（config.json 里 autoTask.enabled=false）');
  }

  // 积分到期巡检：启动后 30 秒拉一次各号余额，把「最早到期时间」写进号池，
  // 之后每 6 小时刷新一次。号池据此做「快过期优先」的路由倾斜（pool.pickAccount）。
  //
  // 为什么值得单独做：上游一个号下有几十个独立小包，各包到期时间不同。
  // 如果不看到期时间，就会在几个号之间平均摊，导致某些号的快过期额度在总量还
  // 很充足时静静作废（实测 5 个号 22424 credit 里，13230 在 14 天内到期）。
  const expiryRefresh = async () => {
    const wd = Number(cfg.expiryWindowDays) > 0 ? Number(cfg.expiryWindowDays) : 14;
    const alerts = [];
    // 整轮巡检的硬上限：3 个站点 × 5 个号 × 30 秒查余额超时 = 最坏 450 秒。
    // 加上这个守卫后，即使全部卡死也保证 8 分钟内收尾，不会和下一轮重叠。
    const 巡检起始 = Date.now();
    const 总时限 = 8 * 60 * 1000;
    for (const s of siteKeys(cfg)) {
      if (!isLoggedIn(s) || !supportsCreditQuery(cfg, s)) continue;
      let soonSum = 0;
      let totalSum = 0;
      let n = 0;
      let nearest = 0;   // 最近到期的那一份还有几天
      for (const a of listAccounts(s) || []) {
        if (a.enabled === false) continue;
        if (Date.now() - 巡检起始 > 总时限) {
          warn(`  积分到期巡检：已达整轮时限（${Math.round(总时限 / 1000)}s），剩余账号本轮跳过`);
          break;
        }
        try {
          const c = await queryCredit(cfg, s, a.id);
          recordCreditInfo(s, a.id, c);
          totalSum += Number(c.remain) || 0;
          soonSum += Number(c.soonAmount) || 0;
          if (c.earliestExpiry && (!nearest || c.earliestExpiry < nearest)) nearest = c.earliestExpiry;
          n++;
        } catch { /* 单个号查失败不影响其余 */ }
      }
      if (n > 0) {
        const pct = totalSum > 0 ? Math.round((soonSum / totalSum) * 100) : 0;
        const days = nearest ? Math.max(0, Math.round((nearest - Date.now()) / 86400000)) : null;
        const line = `积分到期巡检：${s} ${n} 个号，总 ${totalSum} credit，${wd} 天内到期 ${soonSum}（${pct}%）` +
                     (days != null ? `，最快 ${days} 天后过期` : '');
        if (soonSum > 0 && pct >= 30) {
          warn(`  ${line}  ← 建议加大用量`);
          alerts.push({ site: s, soonSum, totalSum, pct, days });
        } else {
          log(`  ${line}`);
        }
      }
    }
    // 真机通知：有账号 30% 以上余额快过期时推一条，避免只在日志里躺着没人看
    if (alerts.length) {
      const body = alerts
        .map((a) => `${a.site}: ${a.soonSum} credit（${a.pct}%）${a.days != null ? `，${a.days} 天后开始过期` : ''}`)
        .join('；');
      const totalSoon = alerts.reduce((s, a) => s + (Number(a.soonSum) || 0), 0);
      // 1) 日志（一定能看到）
      warn(`  积分预警：${totalSoon} credit 将在 ${wd} 天内过期 —— ${body}`);
      // 2) 落盘告警文件，供外部（控制台/定时任务/脚本）读取，不依赖日志翻找
      try {
        fs.writeFileSync(path.join(paths.root, 'expiry-alert.json'), JSON.stringify({
          at: new Date().toISOString(),
          windowDays: wd,
          totalSoon,
          alerts,
        }, null, 2));
      } catch { /* 写不了就算了，日志还在 */ }
      // 3) 尽力推系统通知（ColorOS 会丢弃 shell 通道的通知，仅作兜底）
      notify(`积分快过期：${totalSoon} credit`, body);
    }
  };
  setTimeout(() => { expiryRefresh().catch(() => {}); }, 30000);
  expiryStopper = setInterval(() => { expiryRefresh().catch(() => {}); }, 6 * 3600 * 1000);
  if (typeof expiryStopper?.unref === 'function') expiryStopper.unref();

  // ── 凭证保活 ──────────────────────────────────────────────
  //
  // 为什么需要：账号走 Keycloak，refreshToken 是 offline 令牌，只要 RT 活着
  // 就能无限续期、全程不需要短信。但 RT 每次刷新只顺延 30 天，而网关原有的
  // 刷新逻辑只在「AT 到期前 5 分钟」才触发（AT 有 28 天），中间 28 天完全不管。
  // 那 5 分钟窗口一错过（网关没开 / 账号在冷却 / 被 filter 掉），30 天后账号就掉。
  //
  // 这里改成独立巡检：RT 剩余寿命 < 7 天就强制续，不看 AT、不看 isUsable，
  // 冷却中或额度耗尽的号也照样续——它们恰恰是最容易掉线的那批。
  // 刷新走 /v2/plugin/auth/token/refresh，不消耗积分（已实测）。
  const kaThreshold = Number(cfg.keepaliveThresholdDays) > 0 ? Number(cfg.keepaliveThresholdDays) : 7;
  const keepaliveRun = async () => {
    for (const s of siteKeys(cfg)) {
      // 登录判断要区分站点类型：
      //   · trae 站点不走 auth.mjs（凭证是独立的 trae-credential.json），
      //     用 isLoggedIn 判断会永远 false，等于把 Trae 排除在巡检之外。
      //   · 其余站点仍需已登录才巡检。
      const isTrae = cfg.sites?.[s]?.kind === 'trae';
      if (!isTrae && !isLoggedIn(s)) continue;
      try {
        // 每个站点整轮最多 2 分钟：5 个号 × 25 秒单号超时 = 125 秒，刚好卡住上限。
        // 超时后 keepaliveSite 会把没跑完的号标成「本轮未处理」，不会无限拖。
        //
        // keepaliveAny 会按站点类型分派：trae 站点走独立的凭证刷新（ECDSA 签名），
        // 其余站点走号池的 RT 巡检 —— 调用方不用关心区别。
        const r = await keepaliveAny(cfg, s, { thresholdDays: kaThreshold, totalTimeoutMs: 120000 });
        if (r.kind === 'trae') {
          // Trae 只有一份凭证，输出形状和号池不同
          if (r.error) warn(`  凭证保活：${s} ${r.error}`);
          else if (r.refreshed) log(`  凭证保活：${s} 已续期（AT 剩 ${r.atDaysLeft} 天 / RT 剩 ${r.rtDaysLeft} 天）`);
          else log(`  凭证保活：${s} ${r.reason}`);
          continue;
        }
        if (r.refreshed > 0) {
          const names = r.results.filter((x) => x.refreshed).map((x) => x.label).join(',');
          log(`  凭证保活：${s} 续期 ${r.refreshed}/${r.total} 个号（${names}）`);
        } else {
          log(`  凭证保活：${s} ${r.total} 个号均在安全期，无需续期`);
        }
        if (r.failed > 0) {
          for (const x of r.results.filter((y) => y.error).slice(0, 5)) {
            warn(`     · ${x.label} 续期失败：${x.error}`);
          }
        }
      } catch (e) {
        warn(`  凭证保活：${s} 执行失败 ${String(e?.message || e).slice(0, 120)}`);
      }
    }
  };
  // 启动 45 秒后跑第一次（避开启动高峰），之后每 12 小时一次。
  // 12 小时 << 7 天阈值，即使连续错过几次也不会真的掉。
  setTimeout(() => { keepaliveRun().catch(() => {}); }, 45000);
  keepaliveStopper = setInterval(() => { keepaliveRun().catch(() => {}); }, 12 * 3600 * 1000);
  if (typeof keepaliveStopper?.unref === 'function') keepaliveStopper.unref();
});

process.on('SIGINT', () => {
  log('收到退出信号，正在保存用量统计并关闭服务');
  try { autoTaskStopper?.stop(); } catch {}
  try { if (expiryStopper) clearInterval(expiryStopper); } catch {}
  try { if (keepaliveStopper) clearInterval(keepaliveStopper); } catch {}
  flushUsage();
  flushPool();
  server.close(() => process.exit(0));
});
// SIGTERM 处理器——让 App 界面那颗「停止」按钮真的能停。
//
// 为什么需要它：App 的「停止」按钮实际执行的是
//   pkill -f 'server.mjs'
// 它只给 node 发 SIGTERM。node 死了，但 GatewayService 是前台服务
// （isForeground=true / startRequested=true），会立刻把 node 重新拉起来，
// 所以用户看到的是「点了停止但没停」。
//
// 这里在退出前先把整个 App 杀掉（am force-stop），跟控制台那个
// 「强制停止」得到的效果完全一致。
//
// 为什么先 spawn 再退：am 命令需要几百毫秒才执行完，
// 如果先 process.exit 会把子进程一起带走。detached+unref 让它脱离父进程。
process.on('SIGTERM', () => {
  log('收到 SIGTERM（App「停止」按钮），执行硬停止');
  try { autoTaskStopper?.stop(); } catch {}
  try { if (expiryStopper) clearInterval(expiryStopper); } catch {}
  try { if (keepaliveStopper) clearInterval(keepaliveStopper); } catch {}
  try { flushUsage(); } catch {}
  try { flushPool(); } catch {}
  try {
    // su 不可用时退化到直接执行（某些环境 am 对自身包名不需要 root）
    const child = execFile('su', ['-c', 'am force-stop com.shizi.wbgateway'], { timeout: 5000 }, () => {});
    child.on('error', () => {
      try { execFile('am', ['force-stop', 'com.shizi.wbgateway'], { timeout: 5000 }, () => {}); } catch {}
    });
    child.unref?.();
  } catch {
    try { execFile('am', ['force-stop', 'com.shizi.wbgateway'], { timeout: 5000 }, () => {}); } catch {}
  }
  // 给 am 一点时间发出命令，然后退出。
  // 即使这里退出了，am 已经在 system_server 里排队，照样生效。
  setTimeout(() => process.exit(0), 600);
});

process.on('unhandledRejection', (e) => error('未处理的 Promise 异常：', e));

/**
 * 同步异常兜底。
 *
 * unhandledRejection 只能接住 Promise 链里的异常；任何**同步**抛出（fs 同步调用、
 * decodeURIComponent、某个第三方库内部 throw）都会让 Node 当场退出进程 ——
 * 网关跑在手机上，没人会去重启 App，一次意外崩就是整台服务静默停摆。
 *
 * 这里不退出：记日志 + 继续跑。服务本身是「一轮请求一轮状态」，单次异常不该
 * 拖垮整个进程；真到了不可恢复的地步，进程也活不成，日志里会留下完整栈。
 * 加个防刷屏节流：同一个进程里同一类错误最多每分钟记一条，避免死循环刷爆日志。
 */
let lastUncaughtAt = 0;
let lastUncaughtMsg = '';
process.on('uncaughtException', (e) => {
  const msg = String(e?.message || e);
  const now = Date.now();
  // 同一条消息 60 秒内只记一次（防止异常在事件循环里反复抛）
  if (msg === lastUncaughtMsg && now - lastUncaughtAt < 60000) return;
  lastUncaughtAt = now;
  lastUncaughtMsg = msg;
  error('未捕获的同步异常（已忽略，进程继续运行）：', e);
});
