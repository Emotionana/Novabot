// OpenAI 兼容路由：/v1/models、/v1/chat/completions（流式 + 非流式，支持工具调用）
// 多站点：请求里的 model 可写裸 ID（自动选站点），也可写 `站点/模型` 显式指定。
import { openChat, openChatRotating, aggregateFrames, classifyFrame, upstreamErrorMessage, newId } from './upstream.mjs';
import { ensureToken } from './auth.mjs';
import { isQuotaError } from './pool.mjs';
import { resolveTarget, mergedModels, parseMultiplier, isExcluded, markModelSiteBad } from './router.mjs';
import { recordUsage, cachedTokensOf } from './usage.mjs';
import { startSSE, writeSSE, sendJson, sendError, estimateTokens } from './util.mjs';
import { requestLog, warn } from './log.mjs';
import { stableSessionId } from './trae.mjs';
import { learnedLimit } from './compress.mjs';

/** 帧白名单重建：剥掉上游噪声（空 content、空 tool_calls、未知字段），保证标准客户端可解析。 */
export function normalizeChunk(obj, publicModel) {
  const out = {};
  for (const k of ['id', 'object', 'created', 'model', 'system_fingerprint', 'service_tier']) {
    if (obj[k] !== undefined && obj[k] !== null) out[k] = obj[k];
  }
  if (!out.object) out.object = 'chat.completion.chunk';
  if (!out.id) out.id = newId();
  if (publicModel) out.model = publicModel;

  if (Array.isArray(obj.choices)) {
    out.choices = obj.choices.map((c) => {
      const delta = {};
      const d = c.delta || {};
      if (typeof d.role === 'string' && d.role) delta.role = d.role;
      if (typeof d.content === 'string' && d.content) delta.content = d.content;
      if (typeof d.reasoning_content === 'string' && d.reasoning_content) delta.reasoning_content = d.reasoning_content;
      if (typeof d.refusal === 'string' && d.refusal) delta.refusal = d.refusal;
      if (Array.isArray(d.tool_calls) && d.tool_calls.length) delta.tool_calls = d.tool_calls;
      return { index: c.index ?? 0, delta, finish_reason: c.finish_reason || null };
    });
  }
  out.usage = obj.usage !== undefined ? obj.usage : null;
  return out;
}

/**
 * 发起上游请求（含账号轮换）。账号层面的处理全在 openChatRotating 里：
 * 401 先原地刷 token，仍失败则换号；这里只负责把结果交给上层做站点降级。
 */
async function openWithRetry(cfg, site, body, signal, opts = {}) {
  // Trae 站点走完全不同的协议（IDE 私有接口），这里直接分派给专属适配器。
  // 其余站点（workbuddy 系）仍走 openChatRotating，账号轮换逻辑不受影响。
  if (cfg.sites?.[site]?.kind === 'trae') {
    const { openTraeChat } = await import('./trae-openai.mjs');
    return openTraeChat(cfg, site, body, { signal, root: opts.root });
  }
  const r = await openChatRotating(cfg, site, body, { signal, ...opts });
  return r.up;
}

/** 判断上游错误是否为「该站点没有这个模型」，据此触发站点降级。 */
export function isModelNotFound(status, text) {
  return status === 400 && /service info not found|model \[[^\]]+\] .*not found|no such model/i.test(String(text || ''));
}

/**
 * 判断上游是否在说「这个请求在我这儿不合法」——400 request illegal。
 *
 * 实测两种来源都长这样，措辞不含 model not found，原来的四条降级路径一条都匹配不上：
 *   ① 该站点不认这个模型名（换站点就能解决）；
 *   ② 账号/请求被风控拦截（workbuddy.ai 的 code 11128，中文提示「请求被拦截，请重新发送」，
 *      此时连 auto 都会被拦，换模型没用、换账号或换站点才有用）。
 * 两者在处置上一致：先换站点重试一次，别把 400 直接甩给客户端。
 */
export function isIllegalReject(status, text) {
  return status === 400 && /request illegal|illegal request|invalid model/i.test(String(text || ''));
}

/** 判断是否为「连接级失败」（网络抖动、连接被重置），同样触发站点降级。 */
export function isTransportFailure(e) {
  return e?.transport === true || e?.status === 504 || /ECONNRESET|UND_ERR_SOCKET|fetch failed|连接失败/i.test(String(e?.message || ''));
}

/**
 * 判断是否为「上游网关故障」：openresty / APISIX 在回源失败时直接返回的 HTTP 502/503/504。
 * 这类错误是「响应级」的——openChat 正常返回 { ok:false, status }，不抛异常，
 * 因此走不到上面 isTransportFailure 的异常分支；但同样属于站点级故障，必须触发降级。
 */
export function isGatewayError(status) {
  return status === 502 || status === 503 || status === 504;
}

/** 换个站点重试同一请求（用于降级）。换站点后账号池也换了一套，因此 exclude 重置。 */
async function openWithFallback(cfg, target, upstreamBody, signal, 原因) {
  const 目标站点 = target.fallback.site;
  warn(`[${target.site}] ${原因}，自动降级到备用站点 ${目标站点} 重试`);
  upstreamBody.model = target.fallback.model;
  try {
    // 注意：openWithRetry 直接返回 up 句柄本身（不是 { up } 包装）。
    // 这里曾写成 `const r = await openWithRetry(...); return { up: r.up, ... }`，
    // 于是 r.up 恒为 undefined，四条降级路径全都在上层的 `up.ok` 处抛
    // TypeError: Cannot read properties of undefined (reading 'ok')。
    const up = await openWithRetry(cfg, 目标站点, upstreamBody, signal);
    return { up, site: 目标站点, model: target.fallback.model };
  } catch (e) {
    // 备用站点自己也没连上。**不能把异常抛出去**：那会越过下面所有 `up.ok` 判断，
    // 变成 handleChatCompletions 未捕获的异常 → 客户端只看到一句「处理失败」，
    // 既不知道原站点为什么失败，也不知道备用站点为什么失败。
    // 这里造一个「失败形态」的 up（字段与上游返回的失败结构一致），
    // 让调用方照常走统一的 !up.ok 分支，错误信息里两个原因都在。
    const 备用原因 = e?.cause?.code || e?.message || String(e);
    warn(`[${目标站点}] 备用站点同样失败：${备用原因}`);
    return {
      up: {
        ok: false,
        status: e?.status || 504,
        text: `降级前：${原因}；备用站点 ${目标站点} 也失败：${备用原因}`,
        site: 目标站点,
      },
      site: 目标站点,
      model: target.fallback.model,
    };
  }
}

/**
 * 请求体本地校验：能在本地判掉的错误绝不打到上游。
 *
 * 为什么这是钱包问题而不只是体验问题：
 *   - 上游每次调用都是真金白银。traework 通道每轮固定 ~22k prompt token 的沙箱开销，
 *     即使 messages 是空的也照收。
 *   - messages 为空时原实现直接转发，上游不但不报错，还会热情地回一句
 *     「我能帮你什么」—— 用户以为请求成功了，其实白付了一次钱。
 *   - 未知模型名同理：本地不校验，请求照样发出去，上游回 "service info not found"。
 *
 * 返回 null 表示通过；返回 { status, message, code } 表示本地就该 400。
 */
export function validateChatBody(body) {
  if (!body || typeof body !== 'object' || Array.isArray(body)) {
    return { status: 400, message: '请求体必须是 JSON 对象', code: 'invalid_body' };
  }
  const { messages } = body;
  if (!Array.isArray(messages)) {
    return {
      status: 400,
      message: '缺少必填字段 messages（数组）。这个请求不会被发往上游，避免白付一次调用。',
      code: 'missing_messages',
    };
  }
  if (messages.length === 0) {
    return {
      status: 400,
      message: 'messages 是空数组。空对话没有任何内容可处理，本地直接拒绝，不消耗上游配额。',
      code: 'empty_messages',
    };
  }
  for (let i = 0; i < messages.length; i++) {
    const m = messages[i];
    if (!m || typeof m !== 'object' || Array.isArray(m)) {
      return { status: 400, message: `messages[${i}] 不是对象`, code: 'invalid_message' };
    }
    if (typeof m.role !== 'string' || !m.role) {
      return { status: 400, message: `messages[${i}] 缺少 role`, code: 'invalid_message_role' };
    }
  }
  // content 全空也算空对话（允许 tool_calls 单独存在，那是合法的工具回环）
  const 有内容 = messages.some((m) => {
    if (Array.isArray(m.content)) return m.content.length > 0;
    if (typeof m.content === 'string') return m.content.length > 0;
    return Boolean(m.tool_calls || m.tool_call_id || m.name);
  });
  if (!有内容) {
    return {
      status: 400,
      message: '所有 messages 的 content 都是空的。本地直接拒绝，不消耗上游配额。',
      code: 'empty_content',
    };
  }
  if (body.model !== undefined && (typeof body.model !== 'string' || !body.model.trim())) {
    return { status: 400, message: 'model 必须是非空字符串（留空时请直接不传这个字段）', code: 'invalid_model' };
  }
  return null;
}

/**
 * 把「本地能不能路由到这个模型」提前判掉。
 *
 * 只做**确定性的**否决：所有可信目录里都没有、且连默认站点的 seed 里也没有，
 * 这时请求发出去注定 400，不如本地直接报清楚。目录不可信（未登录 / 拉取失败）时
 * 一律放行 —— 宁可让上游试一次，也不能因为本地目录没拿到就误杀合法请求。
 */
async function 本地无此模型(cfg, requestedModel) {
  const raw = String(requestedModel || '').trim();
  if (!raw) return null;
  // 别名 / default / 显式前缀都交给 resolveTarget 判，这里只处理裸 id 的兜底情况
  if (raw.includes('/')) return null;
  if (cfg.modelRoutes?.[raw] || cfg.modelAliases?.[raw]) return null;
  if (raw.toLowerCase() === 'default' || raw.toLowerCase() === 'current') return null;

  const { getCatalog } = await import('./router.mjs');
  let 有可信目录 = false;
  for (const s of Object.keys(cfg.sites || {})) {
    if (cfg.sites[s]?.enabled === false) continue;
    let cat;
    try {
      cat = await getCatalog(cfg, s);
    } catch {
      continue;
    }
    const 可信 = String(cat.source || '').startsWith('upstream') || cat.source === 'trae';
    if (cat.models.has(raw)) return null; // 有人有 → 放行
    if (可信) 有可信目录 = true;
  }
  // 一个可信目录都没拿到 → 判断不了，放行
  if (!有可信目录) return null;
  return {
    status: 404,
    message: `模型 ${raw} 不存在：所有已登录站点的模型目录里都没有它。`
      + '请用 GET /v1/models 查看可用 ID（带站点前缀的形式一定路由正确）。本地直接拒绝，不消耗上游配额。',
    code: 'model_not_found',
  };
}

export async function handleChatCompletions(ctx) {
  const { cfg, res, body, signal } = ctx;

  // —— 本地校验：能在这拦下的，绝不打到上游 ——
  const 校验失败 = validateChatBody(body);
  if (校验失败) {
    warn(`本地拒绝（未发往上游）：${校验失败.code}  model=${body?.model || '(空)'}`);
    return sendError(res, 校验失败.status, 校验失败.message, 校验失败.code);
  }
  const 无此模型 = await 本地无此模型(cfg, body.model);
  if (无此模型) {
    warn(`本地拒绝（未发往上游）：${无此模型.code}  model=${body.model}`);
    return sendError(res, 无此模型.status, 无此模型.message, 无此模型.code);
  }

  const target = await resolveTarget(cfg, body.model);
  let { site, model } = target;
  const publicModel = target.requested;
  const wantsStream = body.stream === true;
  const started = Date.now();
  let ttfb = null;
  let tools = 0;
  let contentChars = 0;

  const upstreamBody = { ...body, model };
  const incomingSession = String(
    ctx.req?.headers?.['x-trae-session-id'] || ctx.req?.headers?.['x-dsh-session-id'] || ''
  ).trim();
  if (incomingSession && !upstreamBody.session_id) {
    upstreamBody.session_id = stableSessionId({ session_id: incomingSession });
  }
  if (upstreamBody.max_tokens === undefined && upstreamBody.max_completion_tokens === undefined) {
    upstreamBody.max_tokens = cfg.defaultMaxTokens;
  }

  let up;
  try {
    up = await openWithRetry(cfg, site, upstreamBody, signal);
  } catch (e) {
    // 连接级失败（国际版网络抖动）→ 换站点重试一次
    if (target.fallback && isTransportFailure(e) && !signal?.aborted) {
      const r = await openWithFallback(cfg, target, upstreamBody, signal, `连接失败（${e?.cause?.code || e?.message}）`);
      up = r.up;
      site = r.site;
      model = r.model;
    } else if (cfg.pool?.switchSiteOnExhausted && target.fallback && !signal?.aborted) {
      // 本站点所有账号都被判额度耗尽 → 换到还有额度的备用站点
      const r = await openWithFallback(cfg, target, upstreamBody, signal, '本站点账号额度不足');
      up = r.up;
      site = r.site;
      model = r.model;
    } else {
      throw e;
    }
  }

  // 站点降级：路由表把模型钉到了某站点，但那个站点其实没有这个模型时，
  // 自动换到真正拥有该模型的站点重试一次（配置里想强制走国际版，这里兜住例外情况）。
  // 400 request illegal 与「没有模型」同处理：该站点不认这个模型名，换站 + 拉黑该组合。
  if (!up.ok && target.fallback && site !== target.fallback.site && (isModelNotFound(up.status, up.text) || isIllegalReject(up.status, up.text))) {
    if (isIllegalReject(up.status, up.text)) markModelSiteBad(site, model);
    const r = await openWithFallback(
      cfg,
      target,
      upstreamBody,
      signal,
      isIllegalReject(up.status, up.text) ? `${site} 拒绝请求（400 request illegal：可能是该站不认 ${model}，也可能是账号被风控）` : `没有模型 ${model}`,
    );
    up = r.up;
    site = r.site;
    model = r.model;
  }
  // 站点降级：上游网关故障（openresty/APISIX 回源失败返回 502/503/504）→ 换备用站点重试一次。
  // 加 site !== fallback 的判断，避免上一段降级后再次对同一站点重试。
  if (!up.ok && target.fallback && site !== target.fallback.site && isGatewayError(up.status)) {
    const r = await openWithFallback(cfg, target, upstreamBody, signal, `上游网关 ${up.status}`);
    up = r.up;
    site = r.site;
    model = r.model;
  }
  // 站点降级：本站在额度层被挡住（429 限流 / 402 积分不足 / quota 文案）→ 换还有额度的备用站点。
  //
  // 为什么必须放在这里、而不是上面 catch 里的 switchSiteOnExhausted 分支：
  //   openChatRotating 对 HTTP 错误是 **return** 而不是 throw（只有连接级故障才抛），
  //   所以 429 这类「账号被打上耗尽标记」的情况根本进不了 catch，
  //   那条 switchSiteOnExhausted 分支实际上只能覆盖连接异常，覆盖不到它真正想覆盖的场景。
  if (!up.ok && target.fallback && site !== target.fallback.site && !signal?.aborted && isQuotaError(up.status, up.text)) {
    if (cfg.pool?.switchSiteOnExhausted !== false) {
      const r = await openWithFallback(cfg, target, upstreamBody, signal, `本站点额度受限（HTTP ${up.status}）`);
      up = r.up;
      site = r.site;
      model = r.model;
    }
  }
  if (!up.ok) {
    requestLog({ site, model, mode: wantsStream ? 'stream' : 'json', status: up.status, ms: Date.now() - started, note: 'upstream_reject' });
    return sendError(res, up.status, upstreamErrorMessage(up.status, up.text, site));
  }

  if (wantsStream) {
    startSSE(res, { 'X-Service': 'trae-gateway', 'X-Upstream-Site': site });

    // ── Trae 站点走独立分支 ─────────────────────────────────────
    // up.frames 的产出已经是结构化的 { type, text|reasoning|usage|call }，
    // 不能套 classifyFrame（那套是解析 workbuddy 的原始 SSE 字符串）。
    if (cfg.sites?.[site]?.kind === 'trae') {
      const { streamTraeAsOpenAI } = await import('./trae-openai.mjs');
      const id = newId('chatcmpl');
      let result = { usage: null, contentChars: 0 };
      let finished = false;
      try {
        result = await streamTraeAsOpenAI(up, {
          model: publicModel,
          id,
          emit: async (obj) => { await writeSSE(res, JSON.stringify(obj)); },
          signal,
          promptText: JSON.stringify({ messages: body.messages || [], tools: body.tools || null }),
        });
        finished = true;
        await writeSSE(res, '[DONE]');
      } catch (e) {
        try {
          await writeSSE(res, JSON.stringify({ error: { message: String(e?.message || e), type: 'upstream_error' } }));
        } catch { /* 连接已断 */ }
      } finally {
        up.close?.();
        if (!res.writableEnded) res.end();
        requestLog({
          site,
          model: publicModel,
          mode: 'stream',
          status: finished ? 200 : 499,
          ms: Date.now() - started,
          frames: result.contentChars || 0,
        });
        recordUsage({
          site,
          model: publicModel,
          mode: 'stream',
          status: finished ? 200 : 499,
          promptTokens: result.usage?.prompt_tokens ?? 0,
          completionTokens: result.usage?.completion_tokens ?? 0,
          credit: 0, // Trae 的计费在别处查，这里不猜
          ms: Date.now() - started,
          tools: 0,
          cachedTokens: 0,
          accountId: null,
        });
      }
      return;
    }

    let valid = 0;
    let finished = false;
    let upstreamUsage = null;
    try {
      for await (const payload of up.frames) {
        const parsed = classifyFrame(payload);
        if (parsed.kind === 'error') {
          await writeSSE(res, JSON.stringify({ error: { message: parsed.message, type: 'upstream_error' } }));
          break;
        }
        if (parsed.kind !== 'chunk') continue;
        if (parsed.obj.usage) upstreamUsage = parsed.obj.usage;
        if (parsed.obj.choices?.[0]?.delta?.tool_calls) tools++;
        if (ttfb === null) ttfb = Date.now() - started;
        valid++;
        if (parsed.obj.choices?.[0]?.delta?.content) contentChars += parsed.obj.choices[0].delta.content.length;
        await writeSSE(res, JSON.stringify(normalizeChunk(parsed.obj, publicModel)));
      }
      if (valid === 0) {
        await writeSSE(res, JSON.stringify({ error: { message: '上游返回空流', type: 'upstream_error' } }));
      }
      finished = true;
      await writeSSE(res, '[DONE]');
    } finally {
      up.close();
      if (!res.writableEnded) res.end();
      requestLog({
        site,
        model,
        mode: 'stream',
        status: finished ? 200 : 499,
        ttfb_ms: ttfb ?? '-',
        ms: Date.now() - started,
        frames: valid,
      });
      recordUsage({
        site,
        model,
        mode: 'stream',
        status: finished ? 200 : 499,
        promptTokens: upstreamUsage?.prompt_tokens ?? estimateTokens(JSON.stringify(body.messages || [])),
        completionTokens: upstreamUsage?.completion_tokens ?? estimateTokens('x'.repeat(contentChars)),
        cachedTokens: cachedTokensOf(upstreamUsage),
        credit: upstreamUsage?.credit ?? 0,
        ms: Date.now() - started,
        tools,
        accountId: up?.accountId || null,
      });
      // 空响应也拉黑：Trae 某些 site/model 组合会 HTTP 200 但一帧内容都不吐，
      // 客户端拿到的是一段空回答——"没报错，但模型什么都没说"。
      // 这种情况必须摘掉，否则每次都会选中同一个坏组合。
      if (finished && !contentChars && !tools) {
        markModelSiteBad(site, publicModel);
        warn(`[${site}] ${publicModel} 返回空内容（0 帧），已临时摘除该组合`);
      }
    }
    return;
  }

  // ── Trae 站点的非流式分支 ───────────────────────────────────
  // Trae 出来的帧形状和 workbuddy 不同（结构化对象而非原始字符串），
  // aggregateFrames 不认识，这里单独聚合。
  if (cfg.sites?.[site]?.kind === 'trae') {
    const { aggregateTraeAsOpenAI } = await import('./trae-openai.mjs');
    const id = newId('chatcmpl');
    let out;
    try {
      out = await aggregateTraeAsOpenAI(up, { model: publicModel, id, promptText: JSON.stringify({ messages: body.messages || [], tools: body.tools || null }) });
    } catch (e) {
      requestLog({ site, model: publicModel, mode: 'json', status: 502, ms: Date.now() - started, note: 'aggregate_failed' });
      return sendError(res, 502, String(e?.message || e));
    } finally {
      up.close?.();
    }

    // ── 空响应检测 ───────────────────────────────────────────
    //
    // 实测：traecode/deepseek-v4.1-flash 会返回 HTTP 200 但正文完全为空。
    // 原来这里直接 sendJson(200, out) 透传，于是「空回答」被当成正常结果
    // 交给客户端：用户看到模型什么都没说，日志里却是一片 status=200，
    // 完全查不出问题（这也是为什么"慢"和"没反应"会同时出现）。
    //
    // 现在显式识别：正文、tool_calls、reasoning 三者都没有 → 判定为空，
    // 拉黑该组合（10 分钟）并返回可读错误，让客户端重试时路由到别的站点。
    const 正文 = out?.choices?.[0]?.message;
    const 是空 = !(
      (typeof 正文?.content === 'string' && 正文.content.trim())
      || (Array.isArray(正文?.tool_calls) && 正文.tool_calls.length)
      || (typeof 正文?.reasoning_content === 'string' && 正文.reasoning_content.trim())
    );
    if (是空) {
      markModelSiteBad(site, publicModel);
      warn(`[${site}] ${publicModel} 返回空内容（HTTP 200 但正文为空），已临时摘除该组合`);
      requestLog({
        site,
        model: publicModel,
        mode: 'json',
        status: 502,
        ms: Date.now() - started,
        note: 'empty_upstream_content',
      });
      return sendError(
        res,
        502,
        `${site} 对模型 ${publicModel} 返回了空内容（上游 200 但正文为空）。该组合已临时摘除，请重试。`,
        'empty_upstream_content',
      );
    }

    requestLog({ site, model: publicModel, mode: 'json', status: 200, ms: Date.now() - started });
    recordUsage({
      site,
      model: publicModel,
      mode: 'json',
      status: 200,
      promptTokens: out.usage?.prompt_tokens ?? 0,
      completionTokens: out.usage?.completion_tokens ?? 0,
      credit: 0,
      ms: Date.now() - started,
      tools: (out.choices?.[0]?.message?.tool_calls || []).length,
      cachedTokens: 0,
      accountId: null,
    });
    return sendJson(res, 200, out);
  }

  // 非流式：聚合上游 SSE 后一次性返回
  let agg;
  try {
    agg = await aggregateFrames(up.frames);
  } catch (e) {
    requestLog({ site, model, mode: 'json', status: e.status || 502, ms: Date.now() - started, note: 'aggregate_failed' });
    return sendError(res, e.status || 502, e.message);
  } finally {
    up.close();
  }

  // 兜底：客户端 max_tokens 太小（思考型模型把预算全用在思考上）导致空回答时，放大预算重试一次
  const askedMax = Number(body.max_tokens ?? body.max_completion_tokens ?? 0);
  const emptyAnswer = !agg.content && agg.toolCallList.length === 0;
  if (emptyAnswer && (agg.finishReason === 'length' || agg.frames > 0) && askedMax > 0 && askedMax < 1024) {
    const bumped = { ...upstreamBody, max_tokens: Math.max(1024, askedMax * 4) };
    delete bumped.max_completion_tokens;
    warn(`[${site}] 空回答（finish=${agg.finishReason}，max_tokens=${askedMax}），放大到 ${bumped.max_tokens} 重试一次`);
    const up2 = await openWithRetry(cfg, site, bumped, signal);
    if (up2.ok) {
      try {
        agg = await aggregateFrames(up2.frames);
      } catch {
        /* 保留原结果 */
      } finally {
        up2.close();
      }
    } else {
      up2.close?.();
    }
  }

  if (agg.frames === 0) {
    requestLog({ site, model, mode: 'json', status: 502, ms: Date.now() - started, note: 'empty_stream' });
    return sendError(res, 502, '上游返回空响应');
  }

  const message = { role: agg.role || 'assistant' };
  if (agg.content) message.content = agg.content;
  else message.content = agg.toolCallList.length ? null : '';
  if (agg.reasoning) message.reasoning_content = agg.reasoning;
  if (agg.toolCallList.length) {
    message.tool_calls = agg.toolCallList.map((tc, i) => ({
      id: tc.id || `call_${i}_${Date.now().toString(36)}`,
      type: 'function',
      function: { name: tc.function.name, arguments: tc.function.arguments || '{}' },
    }));
  }

  const usage =
    agg.usage ||
    {
      prompt_tokens: estimateTokens(JSON.stringify(body.messages || [])),
      completion_tokens: estimateTokens(agg.content),
      total_tokens: estimateTokens(JSON.stringify(body.messages || [])) + estimateTokens(agg.content),
    };

  requestLog({
    site,
    model,
    mode: 'json',
    status: 200,
    ms: Date.now() - started,
    prompt: usage.prompt_tokens,
    completion: usage.completion_tokens,
    tools: agg.toolCallList.length || undefined,
  });

  recordUsage({
    site,
    model,
    mode: 'json',
    status: 200,
    promptTokens: usage.prompt_tokens,
    completionTokens: usage.completion_tokens,
    cachedTokens: cachedTokensOf(usage),
    credit: usage.credit ?? 0,
    ms: Date.now() - started,
    tools: agg.toolCallList.length,
    accountId: up?.accountId || null,
  });

  sendJson(res, 200, {
    id: agg.id || newId(),
    object: 'chat.completion',
    created: agg.created || Math.floor(Date.now() / 1000),
    model: publicModel,
    choices: [{ index: 0, message, finish_reason: agg.finishReason || 'stop' }],
    usage,
  });
}

export async function handleModels(ctx) {
  const { cfg, res } = ctx;
  const merged = await mergedModels(cfg);
  const data = [];
  const seen = new Set();
  const 虚高 = [];

  // 别名：先解析到真实模型，若目标已被白/黑名单剔除，就不要再列进目录
  // （否则客户端会照目录逐个探测，必然失败）
  for (const [alias, targetModel] of Object.entries(cfg.modelAliases || {})) {
    if (seen.has(alias)) continue;
    try {
      const t = await resolveTarget(cfg, alias);
      if (isExcluded(cfg, t.site, t.model)) continue;
    } catch {
      continue; // 解析不了（目标被剔除等）就不列出
    }
    seen.add(alias);
    data.push({ id: alias, object: 'model', created: 1700000000, owned_by: 'workbuddy', name: `${alias} → ${targetModel}` });
  }

  for (const m of merged) {
    if (seen.has(m.id)) continue;
    seen.add(m.id);
    const info = m.info || {};
    const item = {
      id: m.id,
      object: 'model',
      created: 1700000000,
      owned_by: m.site,
      name: info.name || m.id,
      site: m.site,
    };
    if (info.credits) {
      item.credits = info.credits; // 上游原始串，如 "x0.79 credits"
      const mult = parseMultiplier(info.credits);
      if (Number.isFinite(mult)) item.credits_multiplier = mult;
    }
    // context_window 一律按「已知下限」输出，绝不虚高。
    //
    // 为什么：客户端（含 DSH 自己）会拿这个值去决定「什么时候开始压缩上下文」。
    // 上游目录里写 1000000、实际只有 200000 时，客户端会按 1M 组织上下文，
    // 每轮先撞一次 400 prompt is too long，再被动压缩重试 —— 白等 20~30 秒。
    // 所以这里取三者的最小值：目录声明值、上游亲口纠错学到的真实上限、以及
    // 「已知真实上限明显更小」时的实际值。宁可让客户端早点压缩，也不要让它撞墙。
    const 声明值 = info.contextWindow || 0;
    const 实测上限 = learnedLimit(m.site, m.id);
    let 生效值 = 声明值;
    if (实测上限) {
      // 实测上限永远优先：它是上游亲口报的「maximum」。
      生效值 = 实测上限;
      if (声明值 && 实测上限 < 声明值) {
        虚高.push(`${m.site}/${m.id}：目录写 ${声明值}，实测上限 ${实测上限}`);
      }
    }
    if (生效值) item.context_window = 生效值;
    if (生效值 && 声明值 && 生效值 !== 声明值) item.context_window_declared = 声明值;
    if (info.maxTokens) item.max_output_tokens = info.maxTokens;
    if (info.supportsImages) item.supports_images = true;
    if (info.supportsToolCall) item.supports_tools = true;
    if (m.aliasOf) item.alias_of = m.aliasOf;
    data.push(item);
  }

  // 目录拉取失败（未登录/接口不可用）时用配置兜底，保证客户端至少能看到可用 ID
  if (!merged.length) {
    for (const m of cfg.models || []) {
      if (seen.has(m.id)) continue;
      seen.add(m.id);
      data.push({ id: m.id, object: 'model', created: 1700000000, owned_by: 'workbuddy', name: m.name || m.id, site: cfg.defaultSite });
    }
  }

  sendJson(res, 200, {
    object: 'list',
    data,
    source: merged.length ? 'upstream' : 'config',
    // 把「目录虚高」的模型一次性告诉调用方，省得靠肉眼比对配置
    ...(虚高.length ? { context_window_corrected: 虚高 } : {}),
  });
}
