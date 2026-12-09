// Trae Code 站点的 OpenAI 协议适配。
//
// 职责：把网关收到的 OpenAI 请求交给 Trae，再把 Trae 的帧翻译回 OpenAI 的帧，
// 让客户端完全感知不到上游是字节的私有协议。
//
// ── 帧对照表 ──────────────────────────────────────────────────
//
// Trae（event + data）           → OpenAI（data: {...}）
// ─────────────────────────────────────────────────────────────
// output.response               → choices[0].delta.content
// output.reasoning_content      → choices[0].delta.reasoning_content
// output.tool_calls             → choices[0].delta.tool_calls
// token_usage                   → choices[0].finish_reason="stop" 之前挂 usage
// done                          → data: [DONE]
//
// ── 刻意不转发的东西 ──────────────────────────────────────────
//
//   · metadata / timing_cost / session_title_message 等：客户端不需要
//   · 推理过程（reasoning_content）：默认**不**塞进 content，
//     因为很多客户端会把 content 直接显示给用户，混进思考过程会污染输出。
//     需要的话客户端读 delta.reasoning_content（DSH 支持这个字段）。
import crypto from 'node:crypto';
import { estimateTokens } from './util.mjs';
import { TraeCredential, openTrae, openTraeWork, TraeError, trackTraeSpend, fetchTraeQuota, traeSpendStats } from './trae.mjs';
import { ROOT } from './config.mjs';
import { loadPool, updateTokens, markSuccess, markFailure } from './pool.mjs';

/** 站点 → TraeCredential 的实例缓存（避免每请求都读盘）。 */
const credCache = new Map();

/**
 * 取该站点的 Trae 凭证。
 * 凭证文件路径来自 config.sites[site].credentialFile，设备密钥默认同目录的
 * .trae-login-state.json（登录脚本生成的）。
 */
export function getTraeCredential(cfg, site, { root = null, force = false } = {}) {
  if (!force && credCache.has(site)) return credCache.get(site);
  const siteCfg = cfg.sites?.[site];
  if (!siteCfg) throw new TraeError(`未知站点 ${site}`, { status: 400 });
  // 凭证放在网关根目录（config.mjs 的 ROOT），而不是进程 cwd ——
  // App 启动时 cwd 未必是网关目录，按 cwd 找会读不到文件。
  const baseDir = root || ROOT;
  const file = siteCfg.credentialFile || 'trae-credential.json';
  const cred = new TraeCredential(
    file.startsWith('/') ? file : `${baseDir}/${file}`,
    `${baseDir}/.trae-login-state.json`,
  );

  // 把号池里的账号挂到凭证对象上，这样：
  //   · 控制台的「禁用 / 重置状态 / 改标签」能真正生效
  //   · markSuccess / markFailure 能写回同一个账号
  //   · 余额刷新能落到 creditsTotal / creditsEarliestExpiry 上参与路由
  try {
    const pool = loadPool(site);
    const acc = (pool.accounts || [])[0];
    if (acc) {
      cred.poolAccount = acc;
      cred.poolAccountId = acc.id;
      // 凭证文件与号池可能不同步（比如手工改过 token）——以凭证文件为准，把差异写回号池
      if (acc.accessToken !== cred.token || acc.refreshToken !== cred.refreshToken) {
        updateTokens(site, acc.id, {
          accessToken: cred.token,
          refreshToken: cred.refreshToken,
          expiresAt: cred.tokenExpiry(),
          domain: cred.data?.user?.Region ? 'www.trae.cn' : acc.domain,
        });
      }
    }
  } catch { /* 号池异常不影响请求 */ }

  credCache.set(site, cred);
  return cred;
}

/** 清掉缓存（凭证换了之后调用）。 */
export function resetTraeCredential(site) {
  if (site) credCache.delete(site);
  else credCache.clear();
}

/** 上游没给 usage 时的本地估算：
 *  DSH 的上下文压缩依赖 provider 上报的 prompt 大小，
 *  Trae 通道常常不返回 usage，缺了它 DSH 就永远不压缩、一路盲飞涨到超限。
 *  这里用请求体 + 产出文本兜底估算，保证 usage 字段恒存在。 */
export function estimateUsage({ promptText, completionText, reasoningText, completionChars }) {
  const prompt = estimateTokens(promptText);
  let completion = estimateTokens(completionText) + estimateTokens(reasoningText);
  if (completionChars) completion = Math.max(completion, Math.ceil(completionChars / 3));
  return {
    prompt_tokens: prompt,
    completion_tokens: completion,
    total_tokens: prompt + completion,
    workbuddy_estimated: true,
  };
}

/** 把 usage 映射成 OpenAI 的 usage 形状。 */
function toOpenAIUsage(u) {
  if (!u) return null;
  const prompt = Number(u.prompt_tokens) || 0;
  const completion = Number(u.completion_tokens) || 0;
  return {
    prompt_tokens: prompt,
    completion_tokens: completion,
    total_tokens: Number(u.total_tokens) || prompt + completion,
    // 推理 token 是 Trae 特有的，放进 details 里不破坏标准字段
    completion_tokens_details: Number(u.reasoning_tokens)
      ? { reasoning_tokens: Number(u.reasoning_tokens) }
      : undefined,
  };
}

/**
 * 处理一次 OpenAI 流式请求（非流式也走这里，最后再聚合）。
 *
 * @returns {object} 与 upstream.openChat 同形状，便于 server.mjs 复用现有错误处理
 */
export async function openTraeChat(cfg, site, body, { signal, root = null } = {}) {
  const cred = getTraeCredential(cfg, site, { root });
  const siteCfg = cfg.sites?.[site] || {};
  // 站点上挂 channel 字段决定走哪条通道：code（快而便宜）/ work（慢而贵，但有新模型）
  const channel = siteCfg.channel || 'code';
  const stripPrefix = new RegExp(`^(${siteCfg.prefix || 'trae'}|traecode|traework):`);
  const openaiBody = { ...body, model: String(body.model || '').replace(stripPrefix, '') };
  let r;
  const accId = cred.poolAccountId || null;
  try {
    r = channel === 'work'
      ? await openTraeWork(cfg, cred, openaiBody, { signal })
      : await openTrae(cfg, cred, openaiBody, { signal });
  } catch (e) {
    if (accId) { try { markFailure(site, accId, { status: e.status || 502, message: e.message }); } catch { /* ignore */ } }
    return {
      ok: false,
      status: e.status || 502,
      text: e.message,
      site,
      accountId: accId,
    };
  }
  if (!r.ok) {
    if (accId) { try { markFailure(site, accId, { status: r.status, message: String(r.text || '').slice(0, 160) }); } catch { /* ignore */ } }
    return { ok: false, status: r.status, text: r.text, site, accountId: accId, model: r.model };
  }
  // 成功：清掉失败计数、更新 lastUsedAt，控制台能看到「最近使用」
  if (accId) { try { markSuccess(site, accId); } catch { /* ignore */ } }
  // 延迟采样这次对话的积分消耗（不阻塞请求，2 秒后查余额算差值）
  trackTraeSpend(cred);

  return {
    ok: true,
    status: 200,
    site,
    model: r.model,
    // 统一成 openChat 的 frames 形状：异步迭代器，产 { type, text/usage/call }
    frames: r.frames,
    close: r.close,
    accountId: accId,
  };
}

/** 供控制台展示的 Trae 用量汇总。 */
export async function traeUsageSummary(cfg, site) {
  const cred = getTraeCredential(cfg, site);
  let quota = null;
  let error = null;
  try {
    quota = await fetchTraeQuota(cred);
  } catch (e) {
    error = String(e?.message || e).slice(0, 160);
  }
  return {
    site,
    quota,
    error,
    spend: traeSpendStats(),
    // ── 额度归属说明 ──
    //
    // 实测：traecode 和 traework 读出来的是**同一份**余额
    // （balance 和 consumed 逐位相同）。也就是说 Code 和 Work 两个通道
    // 花的是同一个额度池，不是各自一份。
    //
    // 不标出来的后果：面板上两个站各显示同样的数字，看着像有双倍可用，
    // 于是路由/人工决定会把重活派给 Work，实际是在同一个池子里重复记账。
    // 这里显式给出共享信息 + 去重后的真实总额。
    sharing: traeSharingInfo(cfg, site, quota),
  };
}

/**
 * 计算某 Trae 站点与其他 Trae 站点的额度共享关系。
 *
 * 判定依据：同一份凭证文件 = 同一个账号 = 同一个额度池。
 * 不靠「数字碰巧相等」来判断（那会误伤），而是看凭证来源是否相同。
 */
function traeSharingInfo(cfg, site, quota) {
  try {
    const sites = Object.keys(cfg?.sites || {}).filter((s) => cfg.sites[s]?.kind === 'trae');
    if (sites.length <= 1) {
      return { shared: false, group: [site], note: '唯一 Trae 站点，无共享' };
    }
    const credPath = (s) => {
      try {
        const c = getTraeCredential(cfg, s);
        return String(c?.path || c?.file || cfg.sites[s]?.credentialFile || '');
      } catch { return ''; }
    };
    const myPath = credPath(site);
    let same = sites;
    if (myPath) {
      const filtered = sites.filter((s) => credPath(s) === myPath);
      if (filtered.length > 1) same = filtered;
    }
    if (same.length <= 1) {
      return { shared: false, group: [site], note: '本站点使用独立凭证' };
    }
    return {
      shared: true,
      group: same,
      pool_balance: quota ? Number(quota.balance) || 0 : null,
      note: same.join(' / ') + ' 共用同一份额度（同一账号），不要把它们相加',
    };
  } catch (e) {
    return { shared: null, group: [site], note: '共享关系判定失败：' + String(e?.message || e).slice(0, 80) };
  }
}

/**
 * 把 openTraeChat 的帧流转成 OpenAI SSE（直接写进 res）。
 *
 * @param {object} opts
 * @param {string} opts.model   客户端请求的模型名（回显用）
 * @param {string} opts.id      响应 id
 * @param {Function} opts.emit  写入一个 SSE 帧的函数（由调用方提供，负责 res.write）
 */
export async function streamTraeAsOpenAI(up, { model, id, emit, signal, promptText }) {
  const created = Math.floor(Date.now() / 1000);
  let sentRole = false;
  let usage = null;
  let contentChars = 0;

  const frame = (delta, finish = null, extra = {}) => ({
    id,
    object: 'chat.completion.chunk',
    created,
    model,
    choices: [{ index: 0, delta, finish_reason: finish, logprobs: null }],
    ...extra,
  });

  for await (const f of up.frames) {
    if (signal?.aborted) break;
    if (f.type === 'text') {
      if (!sentRole) {
        emit(frame({ role: 'assistant', content: '' }));
        sentRole = true;
      }
      contentChars += f.text.length;
      emit(frame({ content: f.text }));
    } else if (f.type === 'reasoning') {
      // 思考过程单独走 reasoning_content，不混进正文
      if (!sentRole) {
        emit(frame({ role: 'assistant', content: '' }));
        sentRole = true;
      }
      emit(frame({ reasoning_content: f.text }));
    } else if (f.type === 'tool') {
      if (!sentRole) {
        emit(frame({ role: 'assistant', content: '' }));
        sentRole = true;
      }
      const call = f.call || {};
      emit(frame({
        tool_calls: [{
          index: 0,
          id: call.id || `call_${crypto.randomBytes(6).toString('hex')}`,
          type: 'function',
          function: {
            name: call.function?.name || call.function_call?.name || '',
            arguments: call.function?.arguments || call.function_call?.arguments || '',
          },
        }],
      }));
    } else if (f.type === 'usage') {
      usage = toOpenAIUsage(f.usage);
    } else if (f.type === 'done') {
      break;
    }
  }

  if (!sentRole) {
    // 上游一个内容帧都没给（可能空回复），至少补一个 role 帧，避免客户端解析异常
    emit(frame({ role: 'assistant', content: '' }));
  }
  // 最后一个内容帧：带 finish_reason 和 usage
  const last = frame({}, 'stop');
  if (!usage) usage = estimateUsage({ promptText, completionText: '', reasoningText: '', completionChars: contentChars });
  if (usage) last.usage = usage;
  emit(last);

  return { usage, contentChars, model };
}

/**
 * 非流式：把帧流聚合成一个标准 chat.completion。
 */
export async function aggregateTraeAsOpenAI(up, { model, id, promptText }) {
  const created = Math.floor(Date.now() / 1000);
  let content = '';
  let reasoning = '';
  let usage = null;
  const toolCalls = [];

  for await (const f of up.frames) {
    if (f.type === 'text') content += f.text;
    else if (f.type === 'reasoning') reasoning += f.text;
    else if (f.type === 'usage') usage = toOpenAIUsage(f.usage);
    else if (f.type === 'tool') {
      const c = f.call || {};
      toolCalls.push({
        id: c.id || `call_${crypto.randomBytes(6).toString('hex')}`,
        type: 'function',
        function: {
          name: c.function?.name || c.function_call?.name || '',
          arguments: c.function?.arguments || c.function_call?.arguments || '',
        },
      });
    } else if (f.type === 'done') break;
  }

  const message = { role: 'assistant', content };
  if (reasoning) message.reasoning_content = reasoning;
  if (toolCalls.length) message.tool_calls = toolCalls;

  const out = {
    id,
    object: 'chat.completion',
    created,
    model,
    choices: [{
      index: 0,
      message,
      finish_reason: toolCalls.length ? 'tool_calls' : 'stop',
      logprobs: null,
    }],
  };
  if (!usage) usage = estimateUsage({ promptText, completionText: content, reasoningText: reasoning, hasTool: toolCalls.length > 0 });
  if (usage) out.usage = usage;
  return out;
}

// ── Anthropic 协议适配 ───────────────────────────────────────────────
// 为什么必须有：anthropic.mjs 用 classifyFrame 解析 workbuddy 的**原始 SSE 字符串**，
// 而 Trae 的 up.frames 直接产出**结构化帧** {type:'text'|'reasoning'|'tool'|'usage'|'done'}。
// classifyFrame 对结构化对象一个都认不出 → 所有帧被当成非 chunk 丢弃 → HTTP 200 但正文为空。
// DSH 默认走 /v1/messages（Anthropic 协议），所以只要路由落到 trae 站点，
// 表现就是「不报错、模型什么都不说」——最难排查的那类空回答。

/** tool_use 的 arguments 是 JSON 字符串，安全解析成对象。 */
function safeParseArgs(s) {
  if (!s) return {};
  if (typeof s === 'object') return s;
  try {
    const v = JSON.parse(String(s));
    return v && typeof v === 'object' && !Array.isArray(v) ? v : {};
  } catch {
    return {};
  }
}

/**
 * 非流式：把 Trae 帧流聚合成一条 Anthropic message。
 */
export async function aggregateTraeAsAnthropic(up, { model, promptText }) {
  const oaId = `chatcmpl-${crypto.randomBytes(8).toString('hex')}`;
  const oa = await aggregateTraeAsOpenAI(up, { model, id: oaId, promptText });
  const msg = oa.choices?.[0]?.message || { content: '' };
  const content = [];
  if (typeof msg.content === 'string' && msg.content) content.push({ type: 'text', text: msg.content });
  for (const tc of msg.tool_calls || []) {
    content.push({
      type: 'tool_use',
      id: tc.id || `toolu_${crypto.randomBytes(8).toString('hex')}`,
      name: tc.function?.name || '',
      input: safeParseArgs(tc.function?.arguments),
    });
  }
  const 有工具 = (msg.tool_calls || []).length > 0;
  if (!content.length) {
    // 上游 HTTP 200 但一帧内容都没有：必须显式报错，绝不能返回空消息。
    // 返回空会让客户端以为「模型答完了但什么都没说」，永远触发不了降级——
    // 这正是 DSH 报 "returned a completed response with no content" 的来源。
    const err = new Error(`${model} 返回空内容（上游 200 但正文为空）。该组合已临时摘除，请重试。`);
    err.type = 'empty_upstream_content';
    err.status = 502;
    throw err;
  }
  return {
    id: `msg_${crypto.randomBytes(12).toString('hex')}`,
    type: 'message',
    role: 'assistant',
    model,
    content,
    stop_reason: 有工具 ? 'tool_use' : 'end_turn',
    stop_sequence: null,
    usage: {
      input_tokens: oa.usage?.prompt_tokens ?? 0,
      output_tokens: oa.usage?.completion_tokens ?? 0,
    },
  };
}

/**
 * 流式：把 Trae 帧流翻译成 Anthropic SSE 事件序列。
 * emit(eventName, dataObject) 由调用方注入（anthropic.mjs 里是 writeSSEEvent）。
 */
export async function streamTraeAsAnthropic(up, { model, emit, signal, promptText }) {
  const msgId = `msg_${crypto.randomBytes(12).toString('hex')}`;
  let usage = null;
  let contentChars = 0;
  let nextBlock = 0;
  let textIndex = -1;
  let 有工具 = false;

  await emit('message_start', {
    type: 'message_start',
    message: {
      id: msgId,
      type: 'message',
      role: 'assistant',
      model,
      content: [],
      stop_reason: null,
      stop_sequence: null,
      usage: { input_tokens: estimateTokens(promptText || ''), output_tokens: 0 },
    },
  });

  const 开文本块 = async () => {
    if (textIndex >= 0) return textIndex;
    textIndex = nextBlock++;
    await emit('content_block_start', {
      type: 'content_block_start',
      index: textIndex,
      content_block: { type: 'text', text: '' },
    });
    return textIndex;
  };

  const 关文本块 = async () => {
    if (textIndex < 0) return;
    await emit('content_block_stop', { type: 'content_block_stop', index: textIndex });
    textIndex = -1;
  };

  for await (const f of up.frames) {
    if (signal?.aborted) break;
    if (f.type === 'text') {
      const i = await 开文本块();
      contentChars += f.text.length;
      await emit('content_block_delta', {
        type: 'content_block_delta',
        index: i,
        delta: { type: 'text_delta', text: f.text },
      });
    } else if (f.type === 'tool') {
      const call = f.call || {};
      const name = call.function?.name || call.function_call?.name || '';
      const args = call.function?.arguments || call.function_call?.arguments || '';
      await 关文本块();
      const idx = nextBlock++;
      有工具 = true;
      await emit('content_block_start', {
        type: 'content_block_start',
        index: idx,
        content_block: {
          type: 'tool_use',
          id: call.id || `toolu_${crypto.randomBytes(8).toString('hex')}`,
          name,
          input: {},
        },
      });
      if (args) {
        await emit('content_block_delta', {
          type: 'content_block_delta',
          index: idx,
          delta: { type: 'input_json_delta', partial_json: args },
        });
      }
      await emit('content_block_stop', { type: 'content_block_stop', index: idx });
    } else if (f.type === 'usage') {
      usage = toOpenAIUsage(f.usage);
    } else if (f.type === 'done') {
      break;
    }
    // reasoning 帧丢弃：与 anthropic.mjs 现有行为一致（不向客户端暴露思考过程）
  }

  await 关文本块();
  if (contentChars === 0 && !有工具) {
    const err = new Error(`${model} 返回空内容（上游 200 但正文为空）。该组合已临时摘除，请重试。`);
    err.type = 'empty_upstream_content';
    err.status = 502;
    throw err;
  }
  if (!usage) usage = estimateUsage({ promptText, completionText: '', reasoningText: '', completionChars: contentChars });
  await emit('message_delta', {
    type: 'message_delta',
    delta: { stop_reason: 有工具 ? 'tool_use' : 'end_turn', stop_sequence: null },
    usage: { output_tokens: usage?.completion_tokens ?? 0 },
  });
  await emit('message_stop', { type: 'message_stop' });
  return { usage, contentChars, model, hadTool: 有工具 };
}