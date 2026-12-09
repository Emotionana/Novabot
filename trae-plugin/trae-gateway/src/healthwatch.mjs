// 上游劣化滑窗告警。
//
// ── 要解决的问题 ──────────────────────────────────────────────
//
// 网关的每条请求日志都是 `status=200`，看起来一切正常。但实际日志里躺着这种：
//
//   site=cn-cli model=deepseek-v4.1-flash status=200 ttfb_ms=43963 ms=46941
//
// **全 200、没有任何错误、但每个请求要 43 秒。** 这是最难受的一类故障：
// 客户端没报错、网关没报错、日志也没有 WARN，只是「突然变得极慢」，
// 而没有任何机制会把这件事告诉人。
//
// ── 做法 ────────────────────────────────────────────────────
//
// 维护一个 5 分钟滑动窗口，每次请求记一条 {at, ttfb, status}。判断两个信号：
//
//   1. **慢占比**：窗口内 ttfb >= 8s 的请求占比 >= 30%
//   2. **错误占比**：窗口内 5xx 的请求占比 >= 10%
//
// 任一成立 → 打一条聚合 WARN（同一条告警 5 分钟内不重复刷屏），
// 并在告警里带上：窗口内请求数、慢请求数、5xx 数、P50/P95 TTFB，
// 让人一眼看出「是普遍变慢还是个别尖刺」。
//
// 窗口用定长数组 + 惰性淘汰，不用 setInterval（定时器会拖住进程退出）。
const DEFAULT_WINDOW_MS = 5 * 60 * 1000;
const DEFAULT_SLOW_TTBF_MS = 8000;
const DEFAULT_SLOW_RATIO = 0.3;
const DEFAULT_5XX_RATIO = 0.1;
const DEFAULT_MIN_SAMPLES = 5; // 样本太少不告警，避免刚启动就误报
const ALERT_COOLDOWN_MS = 5 * 60 * 1000;
const MAX_SAMPLES = 5000; // 硬上限，防内存膨胀

/** 每个站点一条独立的窗口。 */
const windows = new Map(); // site → { samples: [{at,ttfb,status,model}], lastAlertAt }

/**
 * 告警冷却：按 **site+model** 计，不能按站点计。
 *
 * 站点级冷却会串味：cn-cli 的 test-model-x 慢到触发告警并进入 5 分钟冷却后，
 * 同站点的 good-model-y 请求也会被判定为「冷却期内」，于是拿到 silenced 分支、
 * 把它的劣化计数也推上去 —— 实测好模型被误摘了两次。
 * 冷却本来就该是「同一条告警别刷屏」，那么粒度就必须和告警本身一致。
 */
const alertCooldown = new Map(); // "site\u0000model" → 上次告警时刻

// ── 自动降级（只告警不改路由 → 顺手把坏组合摘掉）─────────────────
//
// 原来这套监控**只报警不动手**：打一行 WARN 就结束了，选站逻辑完全不知道
// 这个 site/model 正在劣化，下一个请求照样往同一个坑里跳。
//
// 现在补上「自动摘除」：按 **site+model** 维度统计（不能按整站，那会误伤
// 同站的好模型），连续出现劣化就调用 router.markModelSiteBad()。
// 那个黑名单本来就有（10 分钟自动过期），只是之前只有「上游回 400」会触发，
// 慢请求和 5xx 从来没进去过。
//
// 阈值故意比告警更严（要求连续 2 次触发才摘）：
//   · 告警是给人看的，多报无妨；
//   · 自动降级会改变路由行为，误摘一个好模型比漏摘更糟。
const AUTO_DEGRADE_MIN_HITS = 2;

/** 每个 site+model 连续触发劣化的次数。 */
const degradeHits = new Map(); // "site\u0000model" → { hits, lastAt }

/** 记录一次自动降级，返回是否这次真的摘了。 */
function maybeAutoDegrade(site, model, now) {
  if (!model) return null;
  const key = site + "\u0000" + model;
  const st = degradeHits.get(key) || { hits: 0, lastAt: 0 };
  // 距离上次触发超过一个窗口 → 视为另一次独立事件，重新计数
  if (now - st.lastAt > DEFAULT_WINDOW_MS) st.hits = 0;
  st.hits += 1;
  st.lastAt = now;
  degradeHits.set(key, st);
  // 硬上限：这个 Map 也只能有界
  if (alertCooldown.size > 500) {
    for (const [k, t] of alertCooldown) {
      if (now - t > DEFAULT_WINDOW_MS) alertCooldown.delete(k);
    }
  }
  if (degradeHits.size > 500) {
    for (const [k, v] of degradeHits) {
      if (now - v.lastAt > DEFAULT_WINDOW_MS) degradeHits.delete(k);
    }
  }
  if (st.hits < AUTO_DEGRADE_MIN_HITS) return { degraded: false, hits: st.hits };
  st.hits = 0; // 摘除后清零，下次要重新累积
  return { degraded: true, hits: AUTO_DEGRADE_MIN_HITS };
}

function winFor(site) {
  let w = windows.get(site);
  if (!w) {
    w = { samples: [], lastAlertAt: 0 };
    windows.set(site, w);
  }
  return w;
}

/** 淘汰窗口外的旧样本。 */
function prune(w, now, windowMs) {
  const cutoff = now - windowMs;
  // 样本按时间升序追加，从头部删到第一个还在窗口内的
  let i = 0;
  while (i < w.samples.length && w.samples[i].at < cutoff) i++;
  if (i > 0) w.samples.splice(0, i);
  // 硬上限：保留最近的
  if (w.samples.length > MAX_SAMPLES) w.samples.splice(0, w.samples.length - MAX_SAMPLES);
}

/** 取分位数（样本需已按 ttfb 排序）。 */
function quantile(sorted, q) {
  if (!sorted.length) return 0;
  const idx = Math.min(sorted.length - 1, Math.max(0, Math.floor(sorted.length * q)));
  return sorted[idx];
}

/**
 * 记录一次请求的结果。
 *
 * @param {string} site
 * @param {object} info
 * @param {number} info.ttfb 首字节耗时（毫秒）；非流式可传总耗时
 * @param {number} info.status HTTP 状态码
 * @returns {object|null} 触发告警时返回告警对象，否则 null
 */
export function recordUpstreamSample(site, {
  ttfb = 0,
  status = 200,
  model = null,
  windowMs = DEFAULT_WINDOW_MS,
  slowTtfbMs = DEFAULT_SLOW_TTBF_MS,
  slowRatio = DEFAULT_SLOW_RATIO,
  errRatio = DEFAULT_5XX_RATIO,
  minSamples = DEFAULT_MIN_SAMPLES,
} = {}) {
  const now = Date.now();
  const w = winFor(site);
  w.samples.push({
    at: now,
    ttfb: Math.max(0, Number(ttfb) || 0),
    status: Number(status) || 0,
    model: model ? String(model) : null,
  });
  prune(w, now, windowMs);

  // ── 只统计「同一个 model」的样本 ──────────────────────────────
  //
  // 这是自动降级能否成立的关键。窗口是按站点累加的，如果直接用整站样本算占比，
  // 会出现严重的串味：cn-cli 上 deepseek-v4.1-flash 慢到 100%，
  // 同一窗口里 glm-5.3 的 5 个 200ms 快请求会被那批慢样本淹没
  // ——实测「先 5 次慢模型再 10 次好模型」，好模型的 slowRate 被算成 83%，
  // 于是好模型也被判定劣化、被摘掉。那样自动降级就成了随机误杀。
  //
  // 告警粒度本来就该是「哪个 site/model 出问题」，统计粒度必须一致。
  // 注意：model 为空（老调用方没传）时退回整站统计，保持向后兼容。
  const 样本 = model ? w.samples.filter((x) => x.model === String(model)) : w.samples;
  const total = 样本.length;
  if (total < minSamples) return null;

  const slow = 样本.filter((s) => s.ttfb >= slowTtfbMs).length;
  const errs = 样本.filter((s) => s.status >= 500).length;
  const slowRate = slow / total;
  const errRate = errs / total;

  const slowHit = slowRate >= slowRatio;
  const errHit = errRate >= errRatio;

  // ── 自动降级要在冷却**之前**判断 ─────────────────────────────
  //
  // 原来把 maybeAutoDegrade 放在告警冷却之后，结果是致命的：
  // 冷却期 5 分钟，期间告警函数直接 return null，于是降级计数**永远累不到 2**，
  // 自动降级等于没接（实测：8 个慢请求只产生 1 次告警、0 次降级）。
  //
  // 冷却的本意是「别刷屏」，它只该限制**打日志**，不该限制**安全动作**。
  // 现在：先算降级（每轮都算），再决定要不要打日志。
  // 只对**硬故障**（5xx）降级，不因「慢」降级。
  //
  // 这是一次真实翻车换来的经验：
  // 网关上 cn-cli 的 deepseek-v4.1-flash 在 96 万 token 下每轮要 15~20 秒，
  // 慢占比 100% → 触发降级 → 重路由到 traecode → traecode 返回 200 但**正文为空**。
  // 于是用户从「慢但有答案」变成「很快但没答案」—— 自动降级把请求推给了更差的站点。
  //
  // 「慢」是质量信号，该告警给人看、让人自己决定（例如降低上下文或换模型）；
  // 「5xx」是硬故障，该自动避开。两者不能用同一个动作处理。
  const degrade = errHit ? maybeAutoDegrade(site, model, now) : null;

  if (!slowHit && !errHit) return null;

  // 冷却：同一条告警（同 site+model）5 分钟内不重复
  const coolKey = `${site}\u0000${model || ''}`;
  const lastAlert = alertCooldown.get(coolKey) || 0;
  if (now - lastAlert < ALERT_COOLDOWN_MS) {
    // 冷却期内不发告警，但**只要算出了降级进度就必须带出去**。
    //
    // 之前只放行 degrade.degraded=true 的那一次，导致一个问题：
    // 降级计数会被清零后重新累积（摘除后 hits 归零），下一次需要再攒 2 次；
    // 而这两次都落在冷却期里、都 return null，调用方永远拿不到，
    // 于是「第二次劣化」实际上永远不会被摘（实测 #7/#9 返回 null，hits 白算）。
    // 现在只要 degrade 非空就返回，让计数进度如实传递。
    if (degrade) {
      return { site, model: model ? String(model) : null, silenced: true, degrade };
    }
    return null;
  }
  alertCooldown.set(coolKey, now);
  w.lastAlertAt = now; // 保留站点级时间戳，healthSnapshot 仍在用

  const sortedTtfb = 样本.map((s) => s.ttfb).sort((a, b) => a - b);
  return {
    site,
    windowMs,
    total,
    slow,
    slowRate: Number(slowRate.toFixed(3)),
    errs,
    errRate: Number(errRate.toFixed(3)),
    p50: quantile(sortedTtfb, 0.5),
    p95: quantile(sortedTtfb, 0.95),
    max: sortedTtfb[sortedTtfb.length - 1] || 0,
    reasons: [
      slowHit ? `慢请求占比 ${(slowRate * 100).toFixed(0)}%（阈值 ${(slowRatio * 100).toFixed(0)}%）` : null,
      errHit ? `5xx 占比 ${(errRate * 100).toFixed(0)}%（阈值 ${(errRatio * 100).toFixed(0)}%）` : null,
    ].filter(Boolean),
    // 自动降级建议：调用方据此决定要不要 markModelSiteBad。
    // 这里只**计算**不执行，是为了让 healthwatch 保持纯统计模块、不反向依赖 router
    // （任何方向的循环依赖都会让 ESM 初始化顺序变得脆弱）。
    degrade,
    model: model ? String(model) : null,
  };
}

/** 把告警对象拼成一行可读文本。 */
export function formatAlert(a) {
  if (!a || typeof a !== 'object') return '上游劣化（告警数据异常）';

  const 目标 = a.model ? `${a.site}/${a.model}` : (a.site || '未知站点');
  const 降级 = a.degrade?.degraded
    ? '；已临时摘除该组合（10 分钟内不再选中）'
    : (a.degrade?.hits ? `；再劣化 ${AUTO_DEGRADE_MIN_HITS - a.degrade.hits} 次将自动摘除` : '');

  // silenced 是「冷却期内只带降级结果、不带统计数据」的轻量对象。
  // 它没有 total / reasons / p50 等字段 —— 之前直接拼 `a.reasons.join()` 会抛
  // TypeError（Cannot read properties of undefined），而调用方是 requestLog，
  // 一个监控函数把主流程的日志打崩是完全不可接受的。这里显式分支。
  if (a.silenced || !Array.isArray(a.reasons)) {
    if (a.degrade?.degraded) {
      return `上游劣化 ${目标}：已临时摘除该组合（10 分钟内不再选中）`;
    }
    return `上游劣化 ${目标}：劣化计数 ${a.degrade?.hits ?? '-'} / ${AUTO_DEGRADE_MIN_HITS}`;
  }

  const mins = Math.round(a.windowMs / 60000);
  return (
    `上游劣化 ${目标}（近 ${mins} 分钟 ${a.total} 个请求）：${a.reasons.join('，')} — `
    + `TTFB p50=${a.p50}ms p95=${a.p95}ms max=${a.max}ms${降级}`
  );
}

/** 当前窗口快照（控制台展示用，不影响告警状态）。 */
export function healthSnapshot() {
  const now = Date.now();
  const out = [];
  for (const [site, w] of windows) {
    prune(w, now, DEFAULT_WINDOW_MS);
    const total = w.samples.length;
    if (!total) {
      out.push({ site, total: 0 });
      continue;
    }
    const sorted = w.samples.map((s) => s.ttfb).sort((a, b) => a - b);
    out.push({
      site,
      total,
      slow: w.samples.filter((s) => s.ttfb >= DEFAULT_SLOW_TTBF_MS).length,
      errs: w.samples.filter((s) => s.status >= 500).length,
      p50: quantile(sorted, 0.5),
      p95: quantile(sorted, 0.95),
      max: sorted[sorted.length - 1] || 0,
      lastAlertAt: w.lastAlertAt || 0,
    });
  }
  return out;
}

/** 清空全部窗口（测试 / 控制台手动重置用）。 */
export function resetHealth() {
  windows.clear();
}
