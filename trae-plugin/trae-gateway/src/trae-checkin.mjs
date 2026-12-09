// Trae 签到与积分查询。
//
// 接口来源：L0NE-6/Trae-AutoCheckin（抗 9074 限流版）实测确认的端点
//   POST https://api.trae.cn/trae/api/v2/ug/checkin_credits/status   查签到状态
//   POST https://api.trae.cn/trae/api/v2/ug/checkin_credits/claim    领当日积分
//   POST https://api.trae.cn/trae/api/v2/pay/user_current_entitlement_list  查积分包
//
// 关键约束（都是别人踩过的坑，写在注释里避免以后又踩）：
//   1. 设备头必须齐（x-device-type / x-os-version / x-app-version），缺一个就 9074；
//   2. x-device-id 只发小写一个，同时发大小写两个会被风控判成异常客户端；
//   3. 9074 绝大多数是「设备号不是客户端真实注册的那串十进制数字」，
//      本网关凭证里的 deviceId 是 UUID，直接拿去签到会被拒 —— 见 deviceIdForCheckin 的说明；
//   4. 每账号每轮只发 1 次 claim，9074 是时间窗口排队，连发会延长惩罚窗口。
import { warn } from './log.mjs';

const UG = 'https://api.trae.cn';
const EP_STATUS = `${UG}/trae/api/v2/ug/checkin_credits/status`;
const EP_CLAIM = `${UG}/trae/api/v2/ug/checkin_credits/claim`;
const EP_ENTITLE = `${UG}/trae/api/v2/pay/user_current_entitlement_list`;

const IDE_VERSION = '1.107.1';
const REQ_BODY = '{"req_source":1}';

// 业务码
const CODE_OK = 0;
const CODE_ALREADY = [9004, 9095];   // 今日已签
const CODE_RATE = 9074;              // 排队限流

/**
 * 签到用的设备头。deviceId 为空时也会发，但服务端会回 9004 —— 这说明设备号是硬要求。
 */
function ugHeaders(token, deviceId) {
  const h = {
    'Authorization': `Cloud-IDE-JWT ${token}`,
    'X-User-Region': 'CN',
    'Content-Type': 'application/json',
    'User-Agent': `Trae/${IDE_VERSION}`,
    'x-device-type': 'Windows',
    'x-os-version': '10.0.19045',
    'x-app-version': IDE_VERSION,
  };
  if (deviceId) h['x-device-id'] = deviceId;
  return h;
}

/** 服务端认的是客户端注册过的那串十进制数字（12~20 位），不是 UUID。 */
export function isCheckinDeviceId(d) {
  return /^\d{12,20}$/.test(String(d || '').trim());
}

/**
 * 取可用于签到的设备号。
 * 优先级：凭证里显式记录的 checkinDeviceId > 任何看起来是十进制的字段。
 * 都拿不到就返回 ''，调用方应据此判定「无法签到」而不是发一个注定 9074 的号。
 */
export function deviceIdForCheckin(credData) {
  const explicit = credData?.Result?.CheckinDeviceID || credData?.checkinDeviceId;
  if (isCheckinDeviceId(explicit)) return String(explicit).trim();
  // 有些部署把真实设备号存在 device.dcDeviceId 或顶层
  for (const v of [credData?.device?.dcDeviceId, credData?.dcDeviceId, credData?.device?.realDeviceId]) {
    if (isCheckinDeviceId(v)) return String(v).trim();
  }
  return '';
}

async function postJSON(url, headers, { timeoutMs = 20000 } = {}) {
  const ac = new AbortController();
  const t = setTimeout(() => ac.abort(), timeoutMs);
  try {
    const r = await fetch(url, {
      method: 'POST', headers, body: REQ_BODY, signal: ac.signal,
    });
    const text = await r.text();
    let body = null;
    try { body = JSON.parse(text); } catch { /* 非 JSON，下面按原文返回 */ }
    return { http: r.status, body, text };
  } finally {
    clearTimeout(t);
  }
}

/**
 * 查签到状态。返回 { ok, checkedIn, credits, extraCredits, enable, code, message }。
 * 这个接口不挑设备号，UUID 也能查 —— 实测可用。
 */
export async function checkinStatus(token, deviceId) {
  const { http, body, text } = await postJSON(EP_STATUS, ugHeaders(token, deviceId));
  if (!body) return { ok: false, http, code: '?', message: text.slice(0, 120) };
  return {
    ok: body.code === CODE_OK,
    http,
    code: body.code,
    message: body.message,
    checkedIn: body.checked_in === true || body.did_checked_in === true,
    credits: body.credits ?? null,
    extraCredits: body.extra_credits ?? null,
    enable: body.enable === true,
  };
}

/**
 * 领当日积分。只发一次，不内部重试 —— 9074 连发会延长惩罚窗口。
 * 返回 { ok, code, message, points, already, rateLimited }。
 */
export async function claimCheckin(token, deviceId) {
  const { http, body, text } = await postJSON(EP_CLAIM, ugHeaders(token, deviceId));
  if (!body) return { ok: false, http, code: '?', message: text.slice(0, 120) };
  const code = body.code;
  return {
    ok: code === CODE_OK,
    http,
    code,
    message: body.message,
    points: body?.data?.points ?? null,
    already: CODE_ALREADY.includes(code),
    rateLimited: code === CODE_RATE || http === 429,
  };
}

/**
 * 查积分总览：总额 / 已用 / 余额。
 * 该接口把 pack_list 放根级，usage_summary 也在根级，两种包装都认。
 */
export async function creditsSummary(token, deviceId) {
  const { http, body, text } = await postJSON(EP_ENTITLE, ugHeaders(token, deviceId));
  if (!body) return { ok: false, http, message: text.slice(0, 120) };
  const us = body.usage_summary || {};
  const packs = body.user_entitlement_pack_list || body?.data?.user_entitlement_pack_list || [];
  return {
    ok: true,
    http,
    total: body.total_balance ?? null,
    totalAmount: us.total_amount ?? null,
    consumed: us.consumed_amount ?? null,
    ratio: us.consumption_ratio ?? null,
    packs: packs.map((p) => ({
      name: p?.entitlement_base_info?.product_extra?.package_extra?.package_name
        || p?.display_desc || '',
      credits: p?.entitlement_base_info?.product_extra?.package_extra?.quota?.credits_limit ?? null,
      endTime: p?.entitlement_base_info?.end_time ?? null,
    })),
  };
}

/**
 * 对一个凭证跑一次签到。设计成「可安全重复调用」：
 * 已签过返回 already=true 且不发 claim；设备号缺失直接跳过并说明原因。
 * @param {{token:string, deviceId?:string}} cred
 */
export async function doCheckin(cred, { deviceId = '' } = {}) {
  const token = cred?.token;
  if (!token) return { ok: false, skipped: true, reason: '凭证缺少 Token' };

  const did = deviceIdForCheckin(cred) || deviceId || cred?.deviceId || '';

  const before = await checkinStatus(token, did);
  if (before.checkedIn) {
    return { ok: true, already: true, checkedIn: true, status: before, message: '今日已签到' };
  }
  if (!did) {
    return {
      ok: false, skipped: true, checkedIn: false, status: before,
      reason: '缺少客户端真实设备号（12~20 位十进制），服务端会回 9074。'
        + '请在 trae-credential.json 的 Result.CheckinDeviceID 里填入 Trae 客户端 storage.json 中'
        + ' iCubeAuthInfo://icube-dc 后面那串数字。',
    };
  }

  const r = await claimCheckin(token, did);
  if (r.ok) {
    if (r.points) warn(`Trae 签到成功 +${r.points} 积分`);
    return { ok: true, checkedIn: true, points: r.points, status: before };
  }
  if (r.already) return { ok: true, already: true, checkedIn: true, status: before, message: r.message };
  if (r.rateLimited) {
    return {
      ok: false, checkedIn: false, rateLimited: true, code: r.code, status: before,
      reason: `排队限流（code=${r.code}）。设备号可能是假的，或当前是整点高峰；等下轮再试，不要连发。`,
    };
  }
  return { ok: false, checkedIn: false, code: r.code, message: r.message, status: before };
}
