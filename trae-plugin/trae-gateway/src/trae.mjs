// Trae Code 通道 provider：把 OpenAI 格式的请求转成 Trae 的 chat_v3 协议，
// 再把 Trae 的 SSE 帧转回 OpenAI 帧。
//
// ── 为什么接 Code 而不是 Work ──────────────────────────────────
//
// 实测对比（同一账号、同一模型、同样一句话）：
//   Code：0.02-0.08 credit，2-5 秒，一次 POST 直接流式
//   Work：0.41 credit，48 秒，三步异步（建会话→订阅事件→查扣费）
// Work 贵 10 倍、慢 10 倍 —— 因为它启动的是远程沙箱环境（事件流里有 platform_timing
// 和 sandbox_name），你付的是沙箱钱。日常用只接 Code。
//
// ── Trae 协议要点（实测 + 源码 yreidev/workbuddy2api-panel）────────
//
// 请求：
//   POST https://trae-api-cn.mchost.guru/api/agent/v3/llm_utils_chat
//   必填：model / config_name / function:"chat_v3" / stream:true / session_id
//   消息：content 必须是数组 [{type:"text",text:"..."}]，传字符串会 400
//
// 响应（text/event-stream，event: 行 + data: 行）：
//   event:metadata      → 会话元信息，忽略
//   event:timing_cost   → 计时统计，忽略
//   event:output        → { response, reasoning_content }  ← 文本增量在这
//   event:extra_info    → 推理快照，忽略
//   event:token_usage   → { prompt_tokens, completion_tokens, ... }  ← usage 在这
//   data:[DONE]         → 结束
//
// 注意 output 帧里 response 和 reasoning_content 是**分开的两个字段**，
// 且同一帧可能只有其中一个非空。推理过程（reasoning_content）不能混进正文。
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { conversationKey } from './sticky.mjs';

const CODE_BASE = 'https://trae-api-cn.mchost.guru';
const TRAE_WORK_BASE = 'https://work.trae.cn';
const AUTH_BASE = 'https://api.trae.com.cn';
const TRAE_VERSION = '3.4.20';
const TRAE_VERSION_CODE = '20260212';
const CLIENT_ID = 'ono9krqynydwx5';
const APP_ID = '6eefa01c-1036-4c7e-9ca5-d891f63bfcd8';

export class TraeError extends Error {
  constructor(message, extra = {}) {
    super(message);
    this.name = 'TraeError';
    Object.assign(this, extra);
  }
}

/**
 * Trae 凭证管理。
 *
 * 凭证文件结构（和 trae-credential.json 一致）：
 *   { Result: { Token, RefreshToken, RefreshExpireAt, BoundDeviceID },
 *     user: { UserID, ScreenName }, device: { deviceId, machineId, privateKey, publicKey } }
 *
 * 设备私钥用于 DeviceProof 签名，刷新 token 时必需。
 */
export class TraeCredential {
  constructor(file, deviceKeyFile = null) {
    this.file = file;
    this.deviceKeyFile = deviceKeyFile;
    this.data = null;
    this.load();
  }

  load() {
    try {
      this.data = JSON.parse(fs.readFileSync(this.file, 'utf8'));
    } catch (e) {
      throw new TraeError(`Trae 凭证读取失败：${e.message}`, { status: 401 });
    }
    // 设备密钥可能在独立文件里（.trae-login-state.json）
    if (this.deviceKeyFile && !this.data.device) {
      try {
        const st = JSON.parse(fs.readFileSync(this.deviceKeyFile, 'utf8'));
        this.data.device = {
          deviceId: st.deviceId || this.data.Result?.BoundDeviceID || '',
          machineId: st.machineId || st.deviceId || '',
          privateKey: st.privateKey || '',
          publicKey: st.publicKey || '',
        };
      } catch { /* 没有就留空，刷新时会报错 */ }
    }
    return this.data;
  }

  save() {
    try {
      fs.writeFileSync(this.file, JSON.stringify(this.data, null, 2), { mode: 0o600 });
    } catch { /* 写不了不影响请求 */ }
  }

  get token() { return this.data?.Result?.Token || ''; }
  get refreshToken() { return this.data?.Result?.RefreshToken || ''; }
  get uid() { return this.data?.user?.UserID || ''; }
  get deviceId() { return this.data?.device?.deviceId || ''; }
  get machineId() { return this.data?.device?.machineId || ''; }

  /** 从 JWT 里读到期时间（毫秒）。解析失败返回 0。 */
  tokenExpiry() {
    const t = this.token;
    if (!t || t.split('.').length < 2) return 0;
    try {
      const p = t.split('.')[1].replace(/-/g, '+').replace(/_/g, '/');
      const obj = JSON.parse(Buffer.from(p, 'base64').toString('utf8'));
      return Number(obj.exp) * 1000 || 0;
    } catch {
      return 0;
    }
  }

  /** 是否需要刷新：到期前 10 分钟就刷。 */
  needsRefresh(now = Date.now()) {
    const exp = this.tokenExpiry();
    return !exp || now > exp - 10 * 60 * 1000;
  }

  /**
   * 用 RefreshToken 换新 AccessToken。
   *
   * DeviceProof 签名算法（源码 trae_device.go:65-77）：
   *   payload = "POST\n{path}\n{ClientID}\n{RefreshToken}\n{timestamp}\n{nonce}"
   *   sig     = ECDSA_SIGN_ASN1_P256(privateKey, SHA256(payload))  → base64
   *
   * 少了这个签名会 401。
   */
  async refresh() {
    const rt = this.refreshToken;
    if (!rt) throw new TraeError('Trae 缺少 refresh_token，需要重新登录', { status: 401 });
    const privateKey = this.data?.device?.privateKey;
    if (!privateKey) throw new TraeError('Trae 缺少设备私钥，无法签名刷新请求', { status: 401 });

    const PROOF_PATH = '/trae/api/v3/oauth/ExchangeToken';
    const timestamp = Math.floor(Date.now() / 1000);
    const nonce = crypto.randomUUID();
    const payload = ['POST', PROOF_PATH, CLIENT_ID, rt, String(timestamp), nonce].join('\n');
    const signer = crypto.createSign('SHA256');
    signer.update(payload);
    signer.end();
    const signature = signer.sign(privateKey, 'base64');

    const deviceInfo = {
      DeviceID: this.deviceId,
      MachineID: this.machineId,
      PlatformCode: 'IDE_PC',
      DeviceType: 'PC',
      DeviceName: '',
      DeviceModel: '',
      ClientVersion: TRAE_VERSION,
      DeviceBrand: '',
      DeviceCPU: '',
      OSInfo: 'linux',
      OSVersion: 'Linux',
      DevicePublicKey: this.data?.device?.publicKey || '',
    };

    const body = {
      ClientID: CLIENT_ID,
      ClientSecret: '',
      RefreshToken: rt,
      DeviceInfo: deviceInfo,
      IDEVersion: TRAE_VERSION,
      DeviceProof: { Signature: signature, Timestamp: timestamp, Nonce: nonce },
    };

    const res = await fetch(AUTH_BASE + PROOF_PATH, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        'Accept': 'application/json',
        'User-Agent': `TraeClient/TTNet Cronet/TTNetVersion:a61b3479 2026-08-04 QuicVersion:40cc763c 2025-07-01`,
        'X-Ide-Version': TRAE_VERSION,
        'X-Ide-Version-Code': TRAE_VERSION_CODE,
        'X-Ide-Version-Type': 'stable',
        'X-Device-Type': 'linux',
        'X-OS-Version': 'Linux',
        'Request-Traffic-Type': 'prod',
        'X-Machine-Id': this.machineId,
        'X-Device-Id': this.deviceId,
        'X-Cloudide-Token': this.token,
      },
      body: JSON.stringify(body),
    });
    const text = await res.text();
    let json = null;
    try { json = JSON.parse(text); } catch { /* 保留原文 */ }
    const tok = json?.Result?.Token;
    if (res.status !== 200 || !tok) {
      throw new TraeError(
        `Trae token 刷新失败（HTTP ${res.status}）：${text.slice(0, 200)}`,
        { status: res.status === 401 ? 401 : 502 },
      );
    }
    this.data.Result.Token = tok;
    if (json.Result.RefreshToken) this.data.Result.RefreshToken = json.Result.RefreshToken;
    if (json.Result.RefreshExpireAt) this.data.Result.RefreshExpireAt = json.Result.RefreshExpireAt;
    if (json.Result.TokenExpireAt) this.data.Result.TokenExpireAt = json.Result.TokenExpireAt;
    this.save();
    return tok;
  }

  /** 拿一个可用的 token（快过期就先刷）。 */
  async ensureToken() {
    if (this.needsRefresh()) await this.refresh();
    return this.token;
  }
}

/** Trae Code 请求头（源码 trae.go:96-107）。 */
function codeHeaders(cred, stream = true) {
  return {
    'Content-Type': 'application/json',
    'Accept': stream ? 'text/event-stream' : 'application/json',
    'User-Agent': `TraeClient/TTNet Cronet/TTNetVersion:a61b3479 2026-08-04 QuicVersion:40cc763c 2025-07-01`,
    'X-Cloudide-Token': cred.token,
    'X-Ide-Token': cred.token,
    'X-Uid': cred.uid,
    'X-App-Id': APP_ID,
    'X-App-Version': 'default',
    'X-Ide-Version': TRAE_VERSION,
    'X-Ide-Version-Code': TRAE_VERSION_CODE,
    'X-Ide-Version-Type': 'stable',
    'X-Device-Type': 'linux',
    'X-OS-Version': 'Linux',
    'Request-Traffic-Type': 'prod',
    'X-Machine-Id': cred.machineId,
    'X-Device-Id': cred.deviceId,
  };
}

/**
 * 拉取 Trae Code 的模型目录。
 * 返回 [{ id, name, context, tools }]。
 */
export async function fetchTraeModels(cfg, cred, { timeoutMs = 20000 } = {}) {
  await cred.ensureToken();
  const body = {
    function: 'chat_v3',
    config_names: null,
    need_prompt: false,
    current_config_info: null,
    poly_prompt: true,
    mode_type: null,
    agent_type: null,
  };
  const ac = new AbortController();
  const timer = setTimeout(() => ac.abort(), timeoutMs);
  let res;
  let text;
  try {
    res = await fetch(`${CODE_BASE}/api/ide/v1/get_detail_param`, {
      method: 'POST',
      headers: codeHeaders(cred, false),
      body: JSON.stringify(body),
      signal: ac.signal,
    });
    text = await res.text();
  } catch (e) {
    clearTimeout(timer);
    throw new TraeError(`Trae 模型目录请求失败：${e.message}`, { status: 502 });
  } finally {
    clearTimeout(timer);
  }
  if (res.status !== 200) {
    throw new TraeError(`Trae 模型目录 HTTP ${res.status}：${text.slice(0, 200)}`, { status: res.status });
  }
  let json;
  try { json = JSON.parse(text); } catch {
    throw new TraeError('Trae 模型目录返回无法解析', { status: 502 });
  }

  // 响应结构（实测）：
  //   { config_info_list: [ { config_name, display_name, context_window_tokens:{dev},
  //                           is_custom_model, is_beta, ... } ], ... }
  // 注意：模型字段是 display_name（不在 display_config 里），
  //       is_custom_model 也挂在顶层 —— 早先按 display_config 找会漏掉全部模型。
  const out = [];
  const seen = new Set();
  const list = Array.isArray(json?.config_info_list) ? json.config_info_list : [];

  // 这些是内部辅助模型（摘要 / 标题生成 / 输入优化 / 应用补丁），不是对话模型
  const INTERNAL = new Set([
    'summary', 'fast_apply', 'fast_apply_new', 'title_generation',
    'input_optimization', 'check_relevance',
  ]);

  for (const node of list) {
    if (!node || typeof node !== 'object') continue;
    const id = node.config_name;
    if (typeof id !== 'string' || !id) continue;
    if (seen.has(id)) continue;

    // 过滤规则（按实测校准）：
    //   · custom_model_*  → 用户自建/系统自定义，绝大多数是占位或第三方接入，跳过
    //     **但** custom_model_tokenpony_* 是官方预置的模型接入（tokenpony 是内部代号），
    //     里面有 glm-5.3 / deepseek-v4.1-flash / qwen3.8-max 这几个真模型，
    //     不能一刀切掉，否则会漏掉 WorkBuddy 没有的 v4.1-flash。
    //   · 内部辅助模型    → summary / title_generation 之类，不是对话模型
    //   · config_switch=false → 明确被关掉
    //
    // 注意：**不能**按 is_invisible_to_user 过滤！
    // 实测 DeepSeek-V4-Flash / glm-5.2 等主力模型的这个字段都是 true，
    // 按它过滤会把 45 个模型砍到 11 个，把最常用的那几个全丢掉。
    if (id.startsWith('custom_model_') && !/^custom_model_tokenpony_/.test(id)) continue;
    if (INTERNAL.has(id)) continue;
    if (node.config_switch === false) continue;

    // tokenpony_ 前缀的模型对外暴露时去掉前缀，用干净的模型名
    // （custom_model_tokenpony_deepseek_v4_1_flash → deepseek-v4.1-flash）
    const publicId = cleanCustomId(id);

    seen.add(publicId);
    out.push({
      id: publicId,
      // 保留原始 config_name，发请求时必须用这个
      configName: id,
      name: node.display_name || prettyName(publicId),
      context: Number(node.context_window_tokens?.dev ?? node.context_window ?? 0) || 0,
      tools: true,
      // fee_model_level 是相对计费档位（1 最便宜），供上层做成本路由
      feeLevel: Number(node.fee_model_level) || 0,
      maxTokens: Number(node.max_tokens) || 0,
      // 保留原生对象：Work 通道要 config_source，Code 通道有时需要 config_name 之外的字段
      native: node,
    });
  }
  return out;
}

/**
 * 把 custom_model_tokenpony_xxx 还原成对外可用的模型名。
 *
 *   custom_model_tokenpony_glm_5_3              → glm-5.3
 *   custom_model_tokenpony_deepseek_v4_1_flash  → deepseek-v4.1-flash
 *   custom_model_tokenpony_qwen3_8_max          → qwen3.8-max
 *
 * 规则：去掉前缀 → 下划线转连字符，但版本号里的「数字_数字」要还原成「数字.数字」。
 * 例：glm_5_3 → glm-5.3（最后一个下划线变点），deepseek_v4_1_flash → deepseek-v4.1-flash
 */
function cleanCustomId(id) {
  const s = String(id).replace(/^custom_model_tokenpony_/, '');
  // 先把「数字_数字」还原成「数字.数字」（版本号），剩下的下划线转连字符
  return s.replace(/(\d)_(\d)/g, '$1.$2').replace(/_/g, '-');
}

/** 没有 display_name 时，把 config_name 收拾成人能看的样子。 */
function prettyName(id) {
  return String(id)
    .replace(/[-_]/g, ' ')
    .replace(/\b(\w)/g, (m, c) => c.toUpperCase());
}

/**
 * 把 OpenAI 请求体转成 Trae chat_v3 的请求体。
 *
 * 转换点：
 *   · messages[].content 字符串 → [{type:"text", text}]
 *   · role "developer" → "system"（Trae 不认 developer）
 *   · tool_calls 里的 function → function_call（Trae 的字段名）
 *   · tools[].function.parameters 对象 → JSON 字符串
 *   · 补上 config_name / function / session_id
 */
/** 从会话指纹派生的稳定 UUID；同一轮对话复用同一个 Trae session。 */
export function stableSessionId(openaiBody) {
  const key = conversationKey(openaiBody);
  if (!key) return crypto.randomUUID();
  const b = crypto.createHash('sha256').update(key).digest();
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = b.toString('hex');
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20, 32)}`;
}

export function toTraeBody(openaiBody, modelId, sessionId) {
  const messages = (Array.isArray(openaiBody.messages) ? openaiBody.messages : []).map((m) => {
    const msg = { ...m };
    if (msg.role === 'developer') msg.role = 'system';
    // content 必须转成数组
    if (typeof msg.content === 'string') {
      msg.content = [{ type: 'text', text: msg.content }];
    } else if (!Array.isArray(msg.content)) {
      msg.content = [];
    } else {
      // 只保留 text 类型（Trae 对其它类型的支持未验证）
      msg.content = msg.content
        .map((p) => (typeof p === 'string' ? { type: 'text', text: p } : p))
        .filter((p) => p && typeof p === 'object');
    }
    // tool_calls 里的 function 改名
    if (Array.isArray(msg.tool_calls)) {
      msg.tool_calls = msg.tool_calls.map((call) => {
        const c = { ...call };
        if (c.function && !c.function_call) {
          c.function_call = c.function;
          delete c.function;
        }
        return c;
      });
    }
    return msg;
  });

  const body = {
    model: modelId,
    config_name: modelId,
    function: 'chat_v3',
    stream: true,
    session_id: sessionId || crypto.randomUUID(),
    messages,
  };

  // 采样参数原样透传（上限类字段名不同）
  if (openaiBody.temperature !== undefined) body.temperature = openaiBody.temperature;
  if (openaiBody.top_p !== undefined) body.top_p = openaiBody.top_p;
  const maxTok = openaiBody.max_tokens ?? openaiBody.max_completion_tokens;
  if (maxTok !== undefined) body.max_tokens = maxTok;

  // tools：parameters 要序列化成字符串
  if (Array.isArray(openaiBody.tools) && openaiBody.tools.length) {
    body.tools = openaiBody.tools.map((t) => {
      const tool = { ...t };
      if (tool.function && tool.function.parameters && typeof tool.function.parameters === 'object') {
        tool.function = { ...tool.function, parameters: JSON.stringify(tool.function.parameters) };
      }
      return tool;
    });
  }
  // tool_choice：Trae 只认字符串或 none
  if (openaiBody.tool_choice !== undefined) {
    const tc = openaiBody.tool_choice;
    if (tc === 'none') { /* 不传 */ } else if (typeof tc === 'string') body.tool_choice = tc;
    else if (tc?.function?.name) body.tool_choice = tc.function.name;
  }

  return body;
}

/**
 * 模型名规范化：Trae 对大小写敏感，必须和目录里的 config_name 完全一致。
 *
 * 实测：传 "deepseek-v4-flash" 返回 4001 param is invalid，
 *       传 "DeepSeek-V4-Flash" 正常 —— 所以必须做这层映射。
 *
 * 目录结果缓存在 cred 对象上（10 分钟），避免每次请求都拉一遍目录。
 */
async function resolveModelId(cfg, cred, raw) {
  const want = String(raw || '').trim();
  if (!want) throw new TraeError('缺少 model 参数', { status: 400 });
  const now = Date.now();
  const ttl = 10 * 60 * 1000;
  // 缓存挂在 cred 上，随凭证一起失效
  if (!cred._modelCache || now - cred._modelCacheAt > ttl) {
    try {
      cred._modelCache = await fetchTraeModels(cfg, cred);
      cred._modelCacheAt = now;
    } catch {
      cred._modelCache = null; // 拉不到就不做规范化，按原样发
    }
  }
  const list = cred._modelCache || [];
  if (!list.length) return want;

  // 匹配时用「对外 id」，发请求时用「原始 config_name」。
  // 像 custom_model_tokenpony_deepseek_v4_1_flash 这种，对外叫 deepseek-v4.1-flash，
  // 但上游只认完整的 config_name —— 两者不能混。
  const pickOf = (m) => m.configName || m.id;

  const exact = list.find((m) => m.id === want);
  if (exact) return pickOf(exact);

  const ci = list.find((m) => m.id.toLowerCase() === want.toLowerCase());
  if (ci) return pickOf(ci);

  // 也允许直接用原始 config_name 请求
  const byRaw = list.find((m) => (m.configName && m.configName === want));
  if (byRaw) return pickOf(byRaw);

  const stripped = want.replace(/^trae[-_]?/i, '');
  const ci2 = list.find((m) => m.id.toLowerCase() === stripped.toLowerCase());
  if (ci2) return pickOf(ci2);

  // 都不命中就原样发（让上游报错，比本地猜更准）
  return want;
}

/**
 * 打开一次 Trae 流式对话。
 * 返回 { ok, status, frames(异步迭代), text?, error? }。
 */
export async function openTrae(cfg, cred, openaiBody, { signal } = {}) {
  await cred.ensureToken();
  const raw = String(openaiBody.model || '').replace(/^trae(cod|work)?:/, '');
  // Trae 对模型名大小写敏感：传 deepseek-v4-flash 会 400，必须是目录里的
  // DeepSeek-V4-Flash。这里做一次大小写无关的规范化（有目录缓存就用缓存）。
  const modelId = await resolveModelId(cfg, cred, raw);
  const body = toTraeBody(openaiBody, modelId, openaiBody.session_id || stableSessionId(openaiBody));

  const ac = new AbortController();
  const onAbort = () => ac.abort();
  if (signal) signal.addEventListener('abort', onAbort, { once: true });

  // 首字节超时只在「等响应头」这段生效，收到响应后必须立刻清掉 ——
  // 否则这个 abort 会在流式读取中途把整个连接掐断，下游就只收到一个空帧。
  const timeoutMs = cfg.timeouts?.headerMs ?? 90000;
  let timer = setTimeout(() => ac.abort(new Error('trae header timeout')), timeoutMs);

  let res;
  try {
    res = await fetch(`${CODE_BASE}/api/agent/v3/llm_utils_chat`, {
      method: 'POST',
      headers: codeHeaders(cred, true),
      body: JSON.stringify(body),
      signal: ac.signal,
    });
  } catch (e) {
    if (timer) clearTimeout(timer);
    if (signal) signal.removeEventListener('abort', onAbort);
    throw new TraeError(`Trae 请求失败：${e.message}`, { status: 502 });
  }
  // 拿到响应头了就撤掉首字节超时，后面的流不受它影响
  if (timer) { clearTimeout(timer); timer = null; }

  if (!res.ok) {
    const t = await res.text();
    if (signal) signal.removeEventListener('abort', onAbort);
    return { ok: false, status: res.status, text: t, model: modelId };
  }

  return {
    ok: true,
    status: res.status,
    model: modelId,
    frames: parseTraeStream(res.body, () => {
      if (signal) signal.removeEventListener('abort', onAbort);
    }),
    close() {
      try { ac.abort(); } catch { /* ignore */ }
    },
  };
}

/**
 * 解析 Trae 的 SSE 流，产出统一形状的帧。
 *
 * 输出帧类型：
 *   { type:'text',    text }          正文增量
 *   { type:'reasoning', text }        思考增量（不进正文）
 *   { type:'usage',   usage }         token 统计
 *   { type:'tool',    call }          工具调用
 *   { type:'done' }                   结束
 *
 * Trae 的 event: 行与 data: 行是分开的两行，必须配对解析 ——
 * 只认 data 会丢掉事件类型，output 和 token_usage 就分不清了。
 */
export async function* parseTraeStream(body, onClose) {
  const reader = body.getReader();
  const dec = new TextDecoder();
  let buf = '';
  let lastEvent = '';
  let finished = false;

  // 逐行处理：抽成闭包，避免把 yield 写进内层 for 里导致生成器状态混乱
  function* handleLine(rawLine) {
    const line = rawLine.replace(/\r$/, '');
    if (!line.trim()) { lastEvent = ''; return; }
    if (line.startsWith('event:')) {
      lastEvent = line.slice(6).trim();
      return;
    }
    if (!line.startsWith('data:')) return;
    const data = line.slice(5).trim();
    if (!data) return;
    if (data === '[DONE]') {
      if (!finished) { finished = true; yield { type: 'done' }; }
      return;
    }

    let j;
    try { j = JSON.parse(data); } catch { return; }

    const ev = lastEvent;
    if (ev === 'output') {
      // response = 正文；reasoning_content = 思考过程，两者互斥出现
      if (typeof j.reasoning_content === 'string' && j.reasoning_content) {
        yield { type: 'reasoning', text: j.reasoning_content };
      }
      if (typeof j.response === 'string' && j.response) {
        yield { type: 'text', text: j.response };
      }
      if (Array.isArray(j.tool_calls) && j.tool_calls.length) {
        for (const c of j.tool_calls) yield { type: 'tool', call: c };
      }
      return;
    }
    if (ev === 'token_usage') {
      yield {
        type: 'usage',
        usage: {
          prompt_tokens: Number(j.prompt_tokens) || 0,
          completion_tokens: Number(j.completion_tokens) || 0,
          total_tokens: Number(j.total_tokens) || 0,
          reasoning_tokens: Number(j.reasoning_tokens) || 0,
        },
      };
      return;
    }
    // metadata / timing_cost / extra_info 等丢弃
  }

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      const lines = buf.split('\n');
      buf = lines.pop() || '';
      for (const line of lines) {
        yield* handleLine(line);
      }
    }
    // 收尾：把缓冲里剩的最后一行也处理掉
    if (buf) yield* handleLine(buf);
  } finally {
    try { reader.releaseLock(); } catch { /* ignore */ }
    if (typeof onClose === 'function') onClose();
  }
  if (!finished) yield { type: 'done' };
}

export const TRAE_CODE_BASE = CODE_BASE;
export const TRAE_AUTH_BASE = AUTH_BASE;

// ────────────────────────────────────────────────────────────
// 积分余额与用量追踪
// ────────────────────────────────────────────────────────────
//
// 为什么不每个请求都查余额：实测单次查询 415ms，挂到请求路径上会让延迟翻倍。
//
// 做法是「延迟异步采样」：
//   1. 每次对话前记下时间戳
//   2. 请求结束后**不阻塞**，起一个后台任务等 2 秒（上游计费有延迟）再查余额
//   3. 和上次记录的余额做差，得到这次对话的消耗
//   4. 差值记进一个滑动窗口，用于统计「平均单价」
//
// 代价：消耗数字晚 2-3 秒才出现，且并发请求时差值会混在一起。
// 对「知道自己花了多少」这个需求足够了，不值得为它牺牲响应速度。

const TRAE_PAY_BASE = 'https://api.trae.cn';

/** 上次查到的余额快照 { balance, at }。 */
let lastBalance = null;

/**
 * 查 Trae 账号额度。
 *
 * 返回：{ balance, consumed, total, at }
 *   balance  = 当前可用积分
 *   consumed = 累计已消耗
 *   total    = 总额度
 */
export async function fetchTraeQuota(cred, { timeoutMs = 15000 } = {}) {
  await cred.ensureToken();
  const ac = new AbortController();
  const timer = setTimeout(() => ac.abort(), timeoutMs);
  try {
    const res = await fetch(`${TRAE_PAY_BASE}/trae/api/v2/pay/web_user_ent_usage`, {
      method: 'POST',
      headers: {
        'Accept': '*/*',
        'Authorization': `Cloud-IDE-JWT ${cred.token}`,
        'Content-Type': 'application/json',
        'Origin': 'https://work.trae.cn',
        'Referer': 'https://work.trae.cn/',
        'Sec-Fetch-Site': 'same-site',
        'Sec-Fetch-Mode': 'cors',
        'Sec-Fetch-Dest': 'empty',
        'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/156.0.0.0 Safari/537.36',
        'Accept-Language': 'zh-CN,zh;q=0.9',
      },
      body: JSON.stringify({ require_usage: true }),
      signal: ac.signal,
    });
    if (res.status !== 200) {
      throw new TraeError(`余额查询 HTTP ${res.status}`, { status: res.status });
    }
    const j = await res.json();
    const out = {
      balance: Number(j.total_balance) || 0,
      consumed: Number(j.usage_summary?.consumed_amount) || 0,
      total: Number(j.usage_summary?.total_amount) || 0,
      at: Date.now(),
      // 额度包明细：Trae 不像 WorkBuddy 有号池，它是「一份凭证 + 若干额度包」。
      // 每个包有自己的到期时间和剩余量，选站时必须看「哪个包最先到期」，
      // 否则快过期的包会在余额还充足时静默作废（用户白花钱）。
      packs: 解析额度包(j),
      earliestExpiry: 最早到期(j),
    };
    lastBalance = out;
    lastQuota = out;
    return out;
  } finally {
    clearTimeout(timer);
  }
}

/** 最近一次已知的余额（没查过就是 null）。 */
export function getLastBalance() {
  return lastBalance;
}

/**
 * 最近一次完整的额度快照（含额度包明细）。
 * 与 getLastBalance 分开是因为老调用方只想要 balance 一个数字，
 * 而选站逻辑要的是「哪个包最先到期」。
 */
let lastQuota = null;
export function getLastQuota() {
  return lastQuota;
}

/** 进程内缓存的额度包（避免每个请求都打一次上游）。 */
const QUOTA_TTL_MS = 5 * 60 * 1000;
const quotaCache = new Map(); // site → { at, data }

/**
 * 同步可读的「最近一次已知额度」快照。
 *
 * 为什么需要单独一份：router 的 rankSiteCandidates 是**同步纯函数**，
 * 它没法 await 一个网络请求，但选站又必须知道「这个站的额度多久到期」。
 * 折中方案：异步路径（resolveTarget）先跑一次预取把结果写进这里，
 * 同步排序时直接读。读不到就按「不紧迫」处理，不影响可用性判断。
 */
const syncedUrgency = new Map(); // site → { usable, earliestExpiry, remain }
export function syncUrgency(site, u) {
  syncedUrgency.set(site, u);
}
export function readUrgency(site) {
  return syncedUrgency.get(site) || null;
}

/**
 * 取某站点 Trae 的额度快照（带 5 分钟缓存）。
 *
 * 为什么需要缓存：选站逻辑每个请求都要判断「这个站值不值得先用」，
 * 每次都打上游会把额度接口打成瓶颈。5 分钟足够，因为到期是按天计的。
 */
export async function getTraeQuotaCached(cfg, site, { force = false } = {}) {
  const hit = quotaCache.get(site);
  if (!force && hit && Date.now() - hit.at < QUOTA_TTL_MS) return hit.data;
  try {
    const { getTraeCredential } = await import('./trae-openai.mjs');
    const cred = getTraeCredential(cfg, site);
    const data = await fetchTraeQuota(cred);
    quotaCache.set(site, { at: Date.now(), data });
    return data;
  } catch (e) {
    // 查不到不代表没额度，返回 null 让调用方保持原有行为
    return hit?.data || null;
  }
}

/**
 * 解析额度包列表 → 规整成 { name, limit, used, remain, expiresAt }[]。
 *
 * 上游结构：user_entitlement_pack_list[]，每项 entitlement_base_info 里
 * 有 quota.credits_limit、start_time / end_time（秒），顶层有 usage.credits_amount。
 * 这几个字段都可能缺，全部容错。
 */
function 解析额度包(j) {
  const list = Array.isArray(j?.user_entitlement_pack_list) ? j.user_entitlement_pack_list : [];
  const out = [];
  for (const p of list) {
    const b = p?.entitlement_base_info || {};
    const q = b.quota || {};
    const limit = Number(q.credits_limit) || 0;
    if (limit <= 0) continue; // 0 额度的占位包没意义
    const used = Number(p?.usage?.credits_amount) || 0;
    const endAt = Number(b.end_time) || Number(p?.expire_time) || 0;
    out.push({
      name: p?.group_name || p?.display_desc || b?.product_extra?.package_extra?.package_name || '额度包',
      limit,
      used: Number(used.toFixed(4)),
      remain: Number(Math.max(0, limit - used).toFixed(4)),
      expiresAt: endAt ? endAt * 1000 : 0, // 上游是秒，统一成毫秒
      status: p?.status,
    });
  }
  // 先到期的排前面，方便调用方直接取 [0]
  out.sort((a, b) => (a.expiresAt || Number.MAX_SAFE_INTEGER) - (b.expiresAt || Number.MAX_SAFE_INTEGER));
  return out;
}

/**
 * 最早到期的那个**还有剩余**的包的到期时间（毫秒）。
 *
 * 只算还有剩余的：已经花光的包再早到期也不紧迫。
 * 全部花光 / 没有任何带到期信息的包 → 返回 0（表示「不紧迫」）。
 */
function 最早到期(j) {
  const packs = 解析额度包(j).filter((p) => p.remain > 0 && p.expiresAt > 0);
  return packs.length ? packs[0].expiresAt : 0;
}

/**
 * Trae 站点的「额度紧迫度」，供选站排序用。
 *
 * 返回 { usable, earliestExpiry, remain, reason }
 *   usable         还有余额可用吗
 *   earliestExpiry 最早到期的「有剩余」额度包（毫秒），0 = 未知/不紧迫
 *   remain         总剩余
 *
 * 设计成和 pool.usableCount 同构，让 router 能用同一套排序键处理两类站点。
 */
export async function traeUrgency(cfg, site) {
  const q = await getTraeQuotaCached(cfg, site);
  if (!q) {
    // 查不到不等于不可用：保持「可用 / 不紧迫」，绝不因为额度接口抖动就封站
    return { usable: true, earliestExpiry: 0, remain: null, reason: '额度未知，按可用处理' };
  }
  const usable = Number(q.balance) > 0.01;
  const out = {
    usable,
    earliestExpiry: Number(q.earliestExpiry) || 0,
    remain: Number(q.balance) || 0,
    reason: usable ? `余额 ${q.balance}` : '余额已耗尽',
  };
  // 写一份给同步排序用（rankSiteCandidates 没法 await）
  syncedUrgency.set(site, out);
  return out;
}

/** 本次进程内累计的 Trae 消耗（来自延迟采样）。 */
const traeSpend = { total: 0, samples: 0, lastAt: 0 };

/**
 * 异步记录一次对话的消耗。
 *
 * 在对话**开始前**调用一次 begin，**结束后**调用 settle，
 * settle 会起一个不阻塞的定时器，2 秒后查余额并算差值。
 *
 * 为什么在 begin 时就查：需要拿到「这次对话之前」的余额作为基准。
 * 但那样每个请求还是要多 415ms……
 *
 * 折中方案：**不查 begin 余额**，而是用上一次 settle 留下的余额当基准。
 * 第一次没有基准时跳过（这一次的消耗记不到，可接受）。
 */
export function trackTraeSpend(cred, { delayMs = 2200, onSample = null } = {}) {
  const baseline = lastBalance?.balance;
  const baselineAt = lastBalance?.at || 0;

  const t = setTimeout(async () => {
    try {
      const q = await fetchTraeQuota(cred);
      const delta = baseline != null ? Number((baseline - q.balance).toFixed(4)) : 0;
      // 差值可能是负数（并发请求交错、或上游有返点），只记正数
      const spent = delta > 0 ? delta : 0;
      traeSpend.total += spent;
      traeSpend.samples += 1;
      traeSpend.lastAt = Date.now();
      if (typeof onSample === 'function') {
        onSample({ spent, balance: q.balance, consumed: q.consumed, baseline, baselineAt });
      }
    } catch { /* 采样失败不影响主流程 */ }
  }, delayMs);
  if (typeof t.unref === 'function') t.unref();
  return t;
}

/** 当前进程内 Trae 的消耗统计。 */
export function traeSpendStats() {
  return {
    totalSpent: Number(traeSpend.total.toFixed(4)),
    samples: traeSpend.samples,
    avgPerCall: traeSpend.samples > 0 ? Number((traeSpend.total / traeSpend.samples).toFixed(4)) : 0,
    lastAt: traeSpend.lastAt || null,
    lastBalance: lastBalance ? lastBalance.balance : null,
    lastConsumed: lastBalance ? lastBalance.consumed : null,
  };
}

// ────────────────────────────────────────────────────────────
// Trae Work 通道
// ────────────────────────────────────────────────────────────
//
// 与 Code 通道的根本区别：
//   Code：一次 POST，直接流式返回，便宜快（~0.03 credit / 2 秒）
//   Work：三步异步，起云端沙箱，贵慢（~0.4 credit / 48 秒）
//
// 为什么还是要接：Work 有 Code 没有的模型 ——
//   deepseek-v4.1-flash、glm-5.3、kimi-k3、qwen4-max、Doubao-Seed-2.1 系列
//
// 三步流程（源码 trae.go workChat）：
//   1. POST /api/remote/v1/chat_sessions   → { chat_session_id, message_id }
//   2. GET  /api/remote/v1/chat_sessions/{sid}/events?reply_to_message_id={mid}
//   3. （可选）POST 查单条扣费
//
// ── 文本提取的坑 ─────────────────────────────────────────────
//
// plan_item 事件里的 thought 字段是「当前全文快照」，**不是增量**。
// 实测同一个 plan_item 会重复推送多次，thought 从 "Hi! How can"
// 逐步变成 "Hi! How can I help you today?" —— 每次都是完整内容。
//
// 所以必须用「替换」而不是「累加」：收到新快照就和上次比，
// 只把新增的部分吐给下游。按 id 记录每个 plan_item 的上次快照。

/** Work 通道请求头。 */
function workHeaders(cred, stream = false) {
  const h = {
    'Accept': stream ? 'text/event-stream' : '*/*',
    'Authorization': `Cloud-IDE-JWT ${cred.token}`,
    'User-Agent': 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/156.0.0.0 Safari/537.36',
    'Sec-Ch-Ua': '"Not:A-Brand";v="8", "Chromium";v="156", "Google Chrome";v="156"',
    'Sec-Ch-Ua-Mobile': '?0',
    'Sec-Ch-Ua-Platform': '"Linux"',
    'Sec-Fetch-Dest': 'empty',
    'Sec-Fetch-Mode': 'cors',
    'Sec-Fetch-Site': 'same-origin',
    'Accept-Language': 'zh-CN,zh;q=0.9',
    'X-Trae-Client-Type': 'web',
    'X-Trae-User-Timezone': 'Asia/Taipei',
    'X-Preferenced-Language': 'zh-cn',
    'Referer': 'https://work.trae.cn/',
    'Origin': 'https://work.trae.cn',
  };
  if (!stream) h['Content-Type'] = 'application/json';
  return h;
}

/** 拉 Work 通道的模型目录。 */
export async function fetchTraeWorkModels(cred, { timeoutMs = 20000 } = {}) {
  await cred.ensureToken();
  const ac = new AbortController();
  const timer = setTimeout(() => ac.abort(), timeoutMs);
  let res; let text;
  try {
    res = await fetch(`${TRAE_WORK_BASE}/api/remote/v1/models?functions=solo_work_remote&show_custom_model=false`, {
      headers: workHeaders(cred, false),
      signal: ac.signal,
    });
    text = await res.text();
  } catch (e) {
    throw new TraeError(`Trae Work 模型目录失败：${e.message}`, { status: 502 });
  } finally {
    clearTimeout(timer);
  }
  if (res.status !== 200) {
    throw new TraeError(`Trae Work 模型目录 HTTP ${res.status}：${text.slice(0, 200)}`, { status: res.status });
  }
  let json;
  try { json = JSON.parse(text); } catch {
    throw new TraeError('Trae Work 模型目录返回无法解析', { status: 502 });
  }
  const out = [];
  const seen = new Set();
  const walk = (n) => {
    if (!n || typeof n !== 'object') return;
    if (Array.isArray(n)) { n.forEach(walk); return; }
    const id = n.name;
    if (typeof id === 'string' && id && !id.startsWith('custom_model_') && !seen.has(id)) {
      seen.add(id);
      out.push({
        id,
        name: n.display_name || id,
        context: Number(n.context_window_tokens?.dev ?? 0) || 0,
        tools: true,
        native: n,
      });
      return;
    }
    for (const v of Object.values(n)) if (v && typeof v === 'object') walk(v);
  };
  walk(json);
  return out;
}

/**
 * 打开一次 Work 通道对话。
 *
 * 返回 { ok, status, frames, close, model, sessionId, messageId }。
 * frames 产出与 Code 通道相同的形状（text / usage / done）。
 */
export async function openTraeWork(cfg, cred, openaiBody, { signal } = {}) {
  await cred.ensureToken();
  const raw = String(openaiBody.model || '').replace(/^traework:/, '');

  // 模型对象必须完整（含 config_source），Work 通道比 Code 更挑
  const models = await fetchTraeWorkModels(cred);
  const model = models.find((m) => m.id === raw)
    || models.find((m) => m.id.toLowerCase() === raw.toLowerCase());
  if (!model) {
    return { ok: false, status: 400, text: `Trae Work 没有模型 ${raw}`, model: raw };
  }

  const configSource = Number(model.native?.config_source) || 0;
  if (configSource <= 0) {
    return { ok: false, status: 400, text: `模型 ${raw} 缺少 config_source`, model: raw };
  }

  // 把 OpenAI 的 messages 拼成 Work 要的纯文本 query
  const msgs = Array.isArray(openaiBody.messages) ? openaiBody.messages : [];
  let query = '';
  for (const m of msgs) {
    let c = '';
    if (typeof m.content === 'string') c = m.content;
    else if (Array.isArray(m.content)) c = m.content.map((p) => p.text || '').join('');
    if (c) query += `${m.role}: ${c}\n`;
  }

  // query 必须是「文本块数组」的 JSON 字符串
  const encodedQuery = JSON.stringify([{ type: 'text', data: { content: query } }]);

  const customModel = {
    config_name: model.id,
    model_name: model.id,
    display_model_name: model.name,
    config_source: configSource,
    is_preset: configSource === 1,
    use_remote_service: model.native?.client_connect !== true,
  };
  for (const k of ['provider', 'ak', 'base_url', 'custom_model_id', 'custom_model_type', 'multimodal', 'prompt_max_tokens']) {
    if (model.native?.[k] !== undefined) customModel[k] = model.native[k];
  }

  const session = crypto.randomUUID();
  const initial = {
    chat_session_id: '',
    content: [],
    query: encodedQuery,
    model_name: model.id,
    agent_type: 'solo_work_remote',
    agent_id: 'solo_work_remote',
    model_selection_strategy: 'manual',
    custom_model: customModel,
    common_params: JSON.stringify({ biz_session_id: session, solo_chat_mode: 'work' }),
  };

  // ── 第 1 步：建会话 ──
  const ac = new AbortController();
  const onAbort = () => ac.abort();
  if (signal) signal.addEventListener('abort', onAbort, { once: true });
  let timer = setTimeout(() => ac.abort(new Error('work create timeout')), 30000);

  let res; let text;
  try {
    res = await fetch(`${TRAE_WORK_BASE}/api/remote/v1/chat_sessions`, {
      method: 'POST',
      headers: workHeaders(cred, false),
      body: JSON.stringify({
        mode: 'work',
        environment_id: 'default',
        initial_message: initial,
        env: 'remote',
        auto_create_project: false,
        origin: 'web',
        __hit_shared_artifact_and_workroom: true,
        __hit_my_space: true,
      }),
      signal: ac.signal,
    });
    text = await res.text();
  } catch (e) {
    if (timer) clearTimeout(timer);
    if (signal) signal.removeEventListener('abort', onAbort);
    return { ok: false, status: 502, text: `建会话失败：${e.message}`, model: model.id };
  }
  if (timer) { clearTimeout(timer); timer = null; }

  if (res.status !== 200) {
    if (signal) signal.removeEventListener('abort', onAbort);
    return { ok: false, status: res.status, text: `建会话 HTTP ${res.status}：${text.slice(0, 300)}`, model: model.id };
  }
  let created;
  try { created = JSON.parse(text); } catch {
    if (signal) signal.removeEventListener('abort', onAbort);
    return { ok: false, status: 502, text: '建会话返回无法解析', model: model.id };
  }
  const sid = created?.data?.chat_session_id;
  const mid = created?.data?.message_id;
  if (!sid || !mid) {
    if (signal) signal.removeEventListener('abort', onAbort);
    return { ok: false, status: 502, text: `建会话缺少 id：${text.slice(0, 300)}`, model: model.id };
  }

  // ── 第 2 步：订阅事件流 ──
  // 沙箱启动通常要 10-40 秒，给足超时
  timer = setTimeout(() => ac.abort(new Error('work stream timeout')), 180000);
  let evRes;
  try {
    evRes = await fetch(
      `${TRAE_WORK_BASE}/api/remote/v1/chat_sessions/${encodeURIComponent(sid)}/events?reply_to_message_id=${encodeURIComponent(mid)}`,
      { headers: workHeaders(cred, true), signal: ac.signal },
    );
  } catch (e) {
    if (timer) clearTimeout(timer);
    if (signal) signal.removeEventListener('abort', onAbort);
    return { ok: false, status: 502, text: `订阅事件失败：${e.message}`, model: model.id };
  }
  if (timer) { clearTimeout(timer); timer = null; }

  if (evRes.status !== 200) {
    const t = await evRes.text();
    if (signal) signal.removeEventListener('abort', onAbort);
    return { ok: false, status: evRes.status, text: `订阅 HTTP ${evRes.status}：${t.slice(0, 300)}`, model: model.id };
  }

  return {
    ok: true,
    status: 200,
    model: model.id,
    sessionId: sid,
    messageId: mid,
    frames: parseWorkStream(evRes.body, () => {
      if (signal) signal.removeEventListener('abort', onAbort);
    }),
    close() { try { ac.abort(); } catch { /* ignore */ } },
  };
}

/**
 * 解析 Work 通道的事件流。
 *
 * 与 Code 的关键差异：
 *   · 文本在 plan_item.thought 里（不是 output.response）
 *   · thought 是「全文快照」不是增量 → 必须按 id 记录上次快照，只吐差异
 *   · usage 在 token_usage 事件里，字段名和 Code 一样
 *   · 没有 reasoning_content 可用（Work 的思考不单独暴露）
 */
export async function* parseWorkStream(body, onClose) {
  const reader = body.getReader();
  const dec = new TextDecoder();
  let buf = '';
  let lastEvent = '';
  let finished = false;
  // plan_item id → 上次发出的完整文本，用于算增量
  const snapshots = new Map();

  function* handleLine(rawLine) {
    const line = rawLine.replace(/\r$/, '');
    if (!line.trim()) { lastEvent = ''; return; }
    if (line.startsWith('id:')) return;         // 事件 id 行，忽略
    if (line.startsWith('event:')) {
      lastEvent = line.slice(6).trim();
      return;
    }
    if (!line.startsWith('data:')) return;
    const data = line.slice(5).trim();
    if (!data) return;

    let j;
    try { j = JSON.parse(data); } catch { return; }

    if (lastEvent === 'plan_item') {
      const id = String(j.id || j.task_id || 'default');
      const full = String(j.thought || '');
      const prev = snapshots.get(id) || '';
      if (full && full !== prev) {
        // 只吐新增部分。若新快照不以旧快照开头（上游重写了内容），就整段重发
        const piece = full.startsWith(prev) ? full.slice(prev.length) : full;
        snapshots.set(id, full);
        if (piece) return { type: 'text', text: piece };
      }
      return;
    }

    if (lastEvent === 'error') {
      return { type: 'error', message: String(j.message || j.code || 'unknown') };
    }

    if (lastEvent === 'token_usage') {
      return {
        type: 'usage',
        usage: {
          prompt_tokens: Number(j.prompt_tokens) || 0,
          completion_tokens: Number(j.completion_tokens) || 0,
          total_tokens: Number(j.total_tokens) || 0,
          reasoning_tokens: Number(j.reasoning_tokens) || 0,
        },
      };
    }

    if (lastEvent === 'done') {
      if (!finished) { finished = true; return { type: 'done' }; }
    }
  }

  try {
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      buf += dec.decode(value, { stream: true });
      const lines = buf.split('\n');
      buf = lines.pop() || '';
      for (const line of lines) {
        const f = yield* handleLine(line);
        if (f) yield f;
      }
    }
    if (buf) {
      const f = yield* handleLine(buf);
      if (f) yield f;
    }
  } finally {
    try { reader.releaseLock(); } catch { /* ignore */ }
    if (typeof onClose === 'function') onClose();
  }
  if (!finished) yield { type: 'done' };
}
