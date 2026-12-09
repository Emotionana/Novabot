// 会话粘性：把同一个对话尽量固定在同一个账号上。
//
// ── 为什么必须做这件事 ───────────────────────────────────────────
//
// 上游（腾讯 CodeBuddy）的 prompt cache 是**按账号隔离**的。
// misakano7545 在 2026-11-20 专门做了一次探针实验，结论写在提交里：
//   「probe(crossacct): 判定上游前缀缓存是否跨账号共享（结论：按账号隔离）」
//
// 也就是说：A 号算过的前缀缓存，B 号完全用不上。
//
// 而网关的选号是做负载均衡的（快过期优先 + 最久没用轮转）。后果是：
//   · 同一段 10 万 token 的上下文，第 1 轮落 A 号 → A 号缓存住
//   · 第 2 轮轮转到 B 号 → B 号缓存为空 → 10 万 token 全额重新计费
//   · 第 3 轮轮到 C 号 → 又一次全额
//
// 实测代价：正常情况下缓存命中率能到 95%（缓存价约全价 1/10），
// 一旦会话在多号之间乱跳，命中率直接掉到接近 0，同样的对话 credit 消耗
// 能翻 5-10 倍。这在号池有 5 个号时是灾难性的——因为你本来就「用不完」，
// 却在用最贵的方式在用。
//
// ── 本模块的做法 ──────────────────────────────────────────────
//
//   1. 从请求里算出一个「会话指纹」：优先用客户端明确给的 conversation_id /
//      session_id / metadata.user_id，否则用「system 提示 + 首条 user 消息」的
//      哈希——多轮对话里这两样是稳定的，正好能当会话标识。
//   2. 查绑定表，命中且该账号仍可用 → 直接用同一个号。
//   3. 没命中或绑定的号已经不可用（冷却/耗尽/被删） → 正常走 pickAccount，
//      选完把结果记进绑定表。
//   4. TTL 滚动续期：每次命中都刷新过期时间，会话活着就一直粘着；
//      超过 TTL 没动静就自然淘汰，不会无限占内存（有硬上限）。
//   5. exclude 非空（即「这号刚失败，换个」）时**不查粘性**，
//      否则会一直往那个坏号上撞。
//   6. 失败自动解绑：调用方换号重试时传 exclude，粘性记录会被清掉。
import crypto from 'node:crypto';

/** 会话 → 账号 的绑定。默认 30 分钟没动静就淘汰。 */
const DEFAULT_TTL_MS = 30 * 60 * 1000;

/** 绑定表硬上限，防止异常流量把内存撑爆（CWE-770）。 */
const MAX_BINDINGS = 2000;

/** convId → { accountId, at } */
const bindings = new Map();

/**
 * 从请求体里算会话指纹。
 *
 * 优先级：
 *   1. 客户端显式给的 conversation_id / conversationId / session_id
 *   2. metadata.user_id（Anthropic 协议的会话标识常放这儿）
 *   3. previous_response_id（Responses 协议的多轮标识）
 *   4. 兜底：system 内容 + 第一条 user 消息 的哈希
 *
 * 第 4 条是关键：大多数客户端不传 conversation_id，但多轮对话里
 * 「系统提示 + 开场白」是稳定的，足够区分不同会话。
 *
 * @returns {string|null} 会话指纹；算不出来（比如空请求）返回 null
 */
export function conversationKey(body) {
  if (!body || typeof body !== 'object') return null;

  // 1) 显式会话 id
  for (const k of ['conversation_id', 'conversationId', 'session_id', 'sessionId', 'chat_id']) {
    const v = body[k];
    if (typeof v === 'string' && v.length > 0 && v.length < 200) return 'c:' + v;
  }

  // 2) Anthropic 的 metadata.user_id
  const meta = body.metadata;
  if (meta && typeof meta === 'object') {
    const uid = meta.user_id || meta.session_id;
    if (typeof uid === 'string' && uid.length > 0 && uid.length < 200) return 'm:' + uid;
  }

  // 3) Responses 协议的上一轮 id
  if (typeof body.previous_response_id === 'string' && body.previous_response_id) {
    return 'r:' + body.previous_response_id;
  }

  // 4) 兜底：system + 首条 user 消息
  const parts = [];
  const sys = body.system;
  if (typeof sys === 'string') parts.push(sys);
  else if (Array.isArray(sys)) {
    for (const s of sys) if (s && typeof s.text === 'string') parts.push(s.text);
  }

  const msgs = Array.isArray(body.messages) ? body.messages : null;
  if (msgs && msgs.length) {
    // 只取第一条 user：多轮对话里它不变，正好当会话指纹
    const first = msgs.find((m) => m && m.role === 'user') || msgs[0];
    if (first) {
      const c = first.content;
      if (typeof c === 'string') parts.push(c);
      else if (Array.isArray(c)) {
        for (const part of c) if (part && typeof part.text === 'string') parts.push(part.text);
      }
    }
  } else if (typeof body.input === 'string') {
    // Responses 协议用 input
    parts.push(body.input);
  } else if (Array.isArray(body.input) && body.input.length) {
    const first = body.input[0];
    if (first && typeof first.content === 'string') parts.push(first.content);
    else if (first && typeof first.text === 'string') parts.push(first.text);
  }

  const joined = parts.join('\u0000');
  if (!joined) return null;
  // 截断后再哈希：超长 system 不影响会话区分，但会拖慢哈希
  return 'h:' + crypto.createHash('sha1').update(joined.slice(0, 8192)).digest('hex').slice(0, 16);
}

/** 惰性清扫过期绑定（每次查表顺带做，不用 setInterval）。 */
function sweep(now) {
  if (bindings.size < MAX_BINDINGS) {
    // 没到上限也要清，否则老会话会一直挂着
    for (const [k, v] of bindings) {
      if (now - v.at > DEFAULT_TTL_MS) bindings.delete(k);
    }
    return;
  }
  // 到上限：先清过期的，还不够就按时间淘汰最老的
  for (const [k, v] of bindings) {
    if (now - v.at > DEFAULT_TTL_MS) bindings.delete(k);
  }
  if (bindings.size >= MAX_BINDINGS) {
    const sorted = [...bindings.entries()].sort((a, b) => a[1].at - b[1].at);
    const drop = Math.ceil(sorted.length * 0.2);
    for (let i = 0; i < drop; i++) bindings.delete(sorted[i][0]);
  }
}

/**
 * 取出某会话绑定的账号 id。
 * @returns {string|null} 命中且未过期返回 accountId，否则 null
 */
export function getSticky(convKey, { now = Date.now(), ttlMs = DEFAULT_TTL_MS } = {}) {
  if (!convKey) return null;
  const hit = bindings.get(convKey);
  if (!hit) return null;
  if (now - hit.at > ttlMs) {
    bindings.delete(convKey);
    return null;
  }
  // 滚动续期：会话还活着就一直粘着
  hit.at = now;
  return hit.accountId;
}

/** 把会话绑定到某个账号。 */
export function setSticky(convKey, accountId, { now = Date.now() } = {}) {
  if (!convKey || !accountId) return;
  sweep(now);
  bindings.set(convKey, { accountId, at: now });
}

/** 解绑（该账号失败、或调用方要求换号时调用）。 */
export function clearSticky(convKey) {
  if (convKey) bindings.delete(convKey);
}

/**
 * 按账号解绑所有会话。
 * 某个号刚失败 / 被判耗尽时调用，免得后面还有会话继续往它身上撞。
 */
export function clearStickyByAccount(accountId) {
  if (!accountId) return 0;
  let n = 0;
  for (const [k, v] of bindings) {
    if (v.accountId === accountId) {
      bindings.delete(k);
      n++;
    }
  }
  return n;
}

/** 统计信息（控制台展示用）。 */
export function stickyStats() {
  const now = Date.now();
  let alive = 0;
  const byAccount = new Map();
  for (const [, v] of bindings) {
    if (now - v.at <= DEFAULT_TTL_MS) {
      alive++;
      byAccount.set(v.accountId, (byAccount.get(v.accountId) || 0) + 1);
    }
  }
  return {
    total: bindings.size,
    alive,
    ttlMs: DEFAULT_TTL_MS,
    byAccount: [...byAccount.entries()]
      .map(([account, count]) => ({ account, count }))
      .sort((a, b) => b.count - a.count),
  };
}

/** 清空全部绑定（控制台手动重置用）。 */
export function resetSticky() {
  const n = bindings.size;
  bindings.clear();
  return n;
}
