// 对话活跃上报：推进成长任务进度。
//
// 上游接口：POST {billingBase}/v2/report，body 是一个 chat_request_send 事件数组。
// 依据 yreidev/workbuddy2api-panel 的 internal/upstream/report.go：
//   - conversationId 由客户端生成即可，服务端不校验是否真实存在
//   - 公共字段（eventFingerprint）补齐设备与版本信息，官方是把一批事件攒 2 秒再发，
//     这里立即发，因此 timestamp 往前推 2000ms 以对齐 reportDelay
//
// 用途：chat_5 这类「对话活跃 N 次」的任务靠它涨进度。只在任务未达标时才补发，
// 不无条件刷量——避免无意义请求，也降低被判定异常的概率。
import { ensureToken, getAuth } from './auth.mjs';
import { billingHeaders } from './headers.mjs';
import { PanelError } from './panel.mjs';

/** 官方上报服务攒 2 秒发一批（FIRE_DELAY），发送时按 now - timestamp 算 reportDelay。 */
export const EVENT_REPORT_DELAY = 2000;

/** 客户端版本：优先从站点 userAgent 里抽，抽不到给个稳定兜底。 */
function clientVersion(siteCfg) {
  const ua = String(siteCfg?.userAgent || '');
  const m = ua.match(/WorkBuddy\/([0-9.]+)/i) || ua.match(/CodeBuddy\/([0-9.]+)/i);
  return m ? m[1] : '1.0.0';
}

/** 由 uid 稳定派生的伪设备 id：同一账号每次相同。 */
function machineIdFor(uid) {
  const h = [];
  const s = 'machine:' + String(uid || '');
  let x = 0x811c9dc5;
  for (let i = 0; i < s.length; i += 1) {
    x ^= s.charCodeAt(i);
    x = (x * 0x01000193) >>> 0;
    h.push(x & 0xff);
    if (h.length >= 16) break;
  }
  while (h.length < 16) h.push((x >>> (h.length % 24)) & 0xff);
  const hex = h.map((b) => b.toString(16).padStart(2, '0')).join('');
  return hex.toUpperCase().slice(0, 8) + '-' + hex.slice(8, 12).toUpperCase() + '-' +
    hex.slice(12, 16).toUpperCase() + '-' + hex.slice(16, 20).toUpperCase() + '-' +
    hex.slice(20, 32).toUpperCase();
}

/** UUID v7 形状的会话 id。 */
export function newConversationId() {
  const now = Date.now();
  const t = now.toString(16).padStart(12, '0');
  const rnd = () => Math.floor(Math.random() * 0x10000).toString(16).padStart(4, '0');
  return `${t.slice(0, 8)}-${t.slice(8, 12)}-7${rnd().slice(1)}-${(0x8000 | (Math.random() * 0x3fff | 0)).toString(16)}-${rnd()}${rnd()}${rnd()}`;
}

/** 轮次 id：去掉连字符的 UUID v7（同官方）。 */
export function newRequestId() {
  return newConversationId().replace(/-/g, '');
}

/** 组装 eventFingerprint 公共字段。 */
function fingerprint(siteCfg, auth) {
  const ver = clientVersion(siteCfg);
  return {
    timestamp: Date.now() - EVENT_REPORT_DELAY,
    reportDelay: EVENT_REPORT_DELAY,
    timezone: 'Asia/Shanghai',
    userId: auth.uid || '',
    username: auth.nickname || '',
    userNickname: auth.nickname || '',
    product: 'SaaS',
    releaseDate: 1793093023713,
    commit: 'd46924219e79332f49c37ccebf27292f87001b19',
    ideName: 'WorkBuddy',
    ideType: 'WorkBuddy',
    ideVersion: ver,
    machineId: machineIdFor(auth.uid),
    sessionId: `cli-${String(auth.uid || '').slice(0, 8)}`,
    extName: 'workbuddy-desktop',
    extVersion: ver,
    os: 'darwin',
    arch: 'arm64',
    osVersion: '24.6.0',
    cpuModel: 'Apple M2',
    cpuCores: 8,
    memorySize: 16,
  };
}

/** 单条 chat_request_send 事件。 */
function buildEvent(siteCfg, auth, { conversationId, requestId, modelId, modelName, inputLength = 12 }) {
  const fp = fingerprint(siteCfg, auth);
  const now = fp.timestamp;
  const ev = {
    eventCode: 'chat_request_send',
    timestamp: now,
    reportDelay: EVENT_REPORT_DELAY,
    mode: 'craft',
    conversationId,
    requestId,
    inputLength,
    requestModelId: modelId || 'deepseek-v4-flash',
    requestModelName: modelName || modelId || 'DeepSeek V4 Flash',
    isPlan: false,
    isAutoExecuteTerminal: false,
    isAutoModify: false,
    codebaseEnable: false,
    maxToken: 0,
    maxSteps: 0,
    temperature: 0,
    maxRetries: 0,
    mentionContexts: [],
    knowledgeId: [],
    knowledgeName: [],
    codebaseId: '',
    mentionContextCount: 0,
    command: '',
    expertId: '',
    recommendId: '',
    skillId: '',
    skillCount: 0,
    totalCount: 0,
    fileUri: '',
    presentAt: now,
    traceId: '',
    rootRequestId: requestId,
    parentConversationId: conversationId,
    agentName: 'default',
    agentType: 'conversation',
    userId: auth.uid || '',
  };
  // 业务字段优先，公共字段只补没有的。
  for (const [k, v] of Object.entries(fp)) {
    if (!(k in ev)) ev[k] = v;
  }
  return ev;
}

/** 发一批上报事件。 */
export async function reportEvents(cfg, site, events) {
  const siteCfg = cfg.sites[site];
  const auth = getAuth(site);
  const ms = cfg.timeouts?.metaMs ?? 30000;
  const ac = new AbortController();
  const timer = setTimeout(() => ac.abort(), ms);
  let res;
  let text;
  try {
    res = await fetch(siteCfg.billingBase + '/v2/report', {
      method: 'POST',
      headers: billingHeaders(siteCfg, auth),
      body: JSON.stringify(events),
      signal: ac.signal,
    });
    text = await res.text();
  } catch (e) {
    clearTimeout(timer);
    const expired = e?.name === 'AbortError';
    throw new PanelError(`[${site}] 上报${expired ? '超时' : '失败'}：${e?.message || e}`, {
      status: expired ? 504 : 502,
      site,
    });
  } finally {
    clearTimeout(timer);
  }
  let json;
  try {
    json = JSON.parse(text);
  } catch {
    throw new PanelError(`[${site}] 上报返回无法解析（HTTP ${res.status}）`, { status: 502, site });
  }
  if (json.code !== 0) {
    throw new PanelError(`[${site}] 上报 code=${json.code}：${String(json.msg || '').slice(0, 160)}`, {
      status: 502,
      site,
      code: json.code,
    });
  }
  return { ok: true, count: events.length };
}

/** 上报 N 条对话活跃（每条独立 conversationId / requestId）。 */
export async function reportChats(cfg, site, count = 1, { modelId, modelName } = {}, accountId = null) {
  const n = Math.max(0, Math.min(20, Number(count) || 0));
  if (!n) return { ok: true, count: 0 };
  await ensureToken(cfg, site, { accountId });
  const siteCfg = cfg.sites[site];
  const auth = getAuth(site);
  const events = [];
  for (let i = 0; i < n; i += 1) {
    events.push(buildEvent(siteCfg, auth, {
      conversationId: newConversationId(),
      requestId: newRequestId(),
      modelId,
      modelName,
    }));
  }
  await reportEvents(cfg, site, events);
  return { ok: true, count: n };
}
