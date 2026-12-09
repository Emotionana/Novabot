// 配置与路径：所有文件（配置、凭证、日志）一律限定在本项目目录内，绝不读写项目外文件。
import fs from 'node:fs';
import path from 'node:path';
import crypto from 'node:crypto';
import { fileURLToPath } from 'node:url';

// 用 fileURLToPath + dirname 而不是 import.meta.dirname：
// 后者要 Node ≥ 20.11，会让 README 声明的「≥ 18」变成假的
// （Node 18 上 import.meta.dirname 是 undefined，path.resolve 直接抛 TypeError，
//   服务根本起不来）。等价的写法从 Node 12 起就能用。
export const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..');

// 配置目录：默认就是项目根目录。测试可通过 WB_CONFIG_DIR 环境变量或
// setConfigDir() 指向临时目录，避免单测污染仓库里的 config.json / auth.*.json / usage.json。
//
// 注意用「可变状态 + 取值函数」而不是把路径冻结成常量：
// 同一进程里可能先后加载多个测试文件，冻结的常量会让后设置的目录失效
// （曾出现测试文件把凭证写进仓库根目录的问题）。
let configDir = process.env.WB_CONFIG_DIR ? path.resolve(process.env.WB_CONFIG_DIR) : ROOT;

/** 当前配置目录。 */
export function getConfigDir() {
  return configDir;
}

/**
 * 重设配置目录（主要供测试隔离使用）。
 * 返回还原函数，便于在 after() 里恢复。
 */
export function setConfigDir(dir) {
  const prev = configDir;
  configDir = dir ? path.resolve(dir) : ROOT;
  return () => { configDir = prev; };
}

/**
 * 在指定目录下执行一段逻辑（同步或异步），执行前切换、结束后还原。
 *
 * 用途：测试里需要「本次调用一定读写我自己的临时目录」，
 * 且不能被同进程其他测试文件的目录切换干扰。
 * 用法：await withConfigDir(tmp, () => loadConfig())
 */
export async function withConfigDir(dir, fn) {
  const restore = setConfigDir(dir);
  try {
    return await fn();
  } finally {
    restore();
  }
}

export const paths = {
  get root() { return configDir; },
  get config() { return path.join(configDir, 'config.json'); },
  get legacyAuth() { return path.join(configDir, 'auth.json'); }, // 旧版单站点凭证（国内版），仍兼容读取
  get loginState() { return path.join(configDir, '.login-state.json'); },
};

/** 单个站点的凭证文件：auth.<site>.json */
export function authPathFor(site) {
  return path.join(configDir, `auth.${site}.json`);
}

// 上游站点预设：国内版与国际版协议同构，仅域名 / 身份头不同。
export const SITE_PRESETS = {
  // Trae Code（字节跳动）：模型走 IDE 私有协议，与 WorkBuddy 完全不同。
  // 实测单价约 WorkBuddy 的 1/10，是性价比最高的备用通道。
  // apiBase 只是占位（Trae 不走 /v1 路径），真正的端点写在 src/trae.mjs 里。
  'traecode': {
    label: 'Trae Code（字节 trae.cn）',
    enabled: true,
    kind: 'trae',                     // 告诉路由层：这个站点用 Trae 适配器
    apiBase: 'https://trae-api-cn.mchost.guru',
    authBase: 'https://api.trae.com.cn',
    origin: 'https://www.trae.cn',
    userAgent: 'TraeClient/TTNet Cronet/TTNetVersion:a61b3479 2026-08-04 QuicVersion:40cc763c 2025-07-01',
    credentialFile: 'trae-credential.json',
    // Trae 的模型目录要实时拉（含 context_window），这里给一份兜底清单，
    // 拉不到时 /v1/models 至少不会空着。以 src/trae.mjs 的 fetchTraeModels 为准。
    seedModels: [
      { id: 'Doubao-Seed-Code', name: 'Doubao Seed Code', contextWindow: 256000 },
      { id: 'DeepSeek-V4-Flash', name: 'DeepSeek V4 Flash', contextWindow: 116000 },
      { id: 'DeepSeek-V4-Pro', name: 'DeepSeek V4 Pro', contextWindow: 116000 },
      { id: 'glm-5.2', name: 'GLM-5.2', contextWindow: 116000 },
      { id: 'glm-5.1', name: 'GLM-5.1', contextWindow: 116000 },
      { id: 'glm-5', name: 'GLM-5', contextWindow: 116000 },
      { id: 'glm-4.7', name: 'GLM-4.7', contextWindow: 116000 },
      { id: 'glm-4.6', name: 'GLM-4.6', contextWindow: 116000 },
      { id: 'kimi-k2', name: 'Kimi K2', contextWindow: 116000 },
      { id: 'minimax-m3', name: 'MiniMax M3', contextWindow: 116000 },
      { id: 'minimax-m2.1', name: 'MiniMax M2.1', contextWindow: 116000 },
      { id: 'qwen-3.7-plus', name: 'Qwen 3.7 Plus', contextWindow: 200000 },
      { id: 'qwen3-coder', name: 'Qwen3 Coder', contextWindow: 116000 },
    ],
  },
  // Trae Work（字节）：云端沙箱通道，比 Code 慢且贵，但有 Code 没有的新模型：
  //   deepseek-v4.1-flash / glm-5.3 / kimi-k3 / qwen4-max / Doubao-Seed-2.1 系列
  // 每轮固定 ~22k prompt token 开销（沙箱环境描述），按需使用。
  'traework': {
    label: 'Trae Work（字节云端沙箱）',
    enabled: true,
    kind: 'trae',
    channel: 'work',                  // 走 openTraeWork（三步异步）
    prefix: 'traework',
    apiBase: 'https://work.trae.cn',
    authBase: 'https://api.trae.cn',
    origin: 'https://work.trae.cn',
    userAgent: 'Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) HeadlessChrome/156.0.0.0 Safari/537.36',
    credentialFile: 'trae-credential.json',   // 与 Code 通道共用同一份凭证
    seedModels: [
      { id: 'deepseek-v4.1-flash', name: 'DeepSeek V4.1 Flash', contextWindow: 200000 },
      { id: 'glm-5.3', name: 'GLM-5.3', contextWindow: 200000 },
      { id: 'glm-5.3-flash', name: 'GLM-5.3-Flash', contextWindow: 200000 },
      { id: 'glm-5.3-flashx', name: 'GLM-5.3-FlashX', contextWindow: 200000 },
      { id: 'kimi-k3', name: 'Kimi K3', contextWindow: 200000 },
      { id: 'kimi-k3.1-pro', name: 'Kimi K3.1 Pro', contextWindow: 200000 },
      { id: 'kimi-k3.1-pro-highspeed', name: 'Kimi K3.1 Pro Highspeed', contextWindow: 200000 },
      { id: 'minimax-m3', name: 'MiniMax M3', contextWindow: 200000 },
      { id: 'minimax-m3.1-flash', name: 'MiniMax M3.1 Flash', contextWindow: 200000 },
      { id: 'mimo-v2.6-flash', name: 'MiMo V2.6 Flash', contextWindow: 200000 },
      { id: 'mimo-v2.6-pro', name: 'MiMo V2.6 Pro', contextWindow: 200000 },
      { id: 'Doubao-Seed-2.1-Pro', name: 'Doubao Seed 2.1 Pro', contextWindow: 200000 },
      { id: 'Doubao-Seed-2.1-Turbo', name: 'Doubao Seed 2.1 Turbo', contextWindow: 200000 },
      { id: 'Doubao-Seed-Evolving', name: 'Doubao Seed Evolving', contextWindow: 200000 },
      { id: 'DeepSeek-V4-Pro-Official', name: 'DeepSeek V4 Pro Official', contextWindow: 200000 },
      { id: 'qwen3.8-max', name: 'Qwen3.8 Max', contextWindow: 200000 },
      { id: 'qwen4-max', name: 'Qwen4 Max', contextWindow: 200000 },
      { id: 'step-5-preview', name: 'Step-5 Preview', contextWindow: 200000 },
    ],
  },
  'cn-cli': {
    label: '国内版 CLI（copilot.tencent.com）',
    enabled: true,
    apiBase: 'https://copilot.tencent.com',
    billingBase: 'https://www.codebuddy.cn',
    origin: 'https://www.codebuddy.cn',
    userAgent: 'CLI/2.63.2 CodeBuddy/2.63.2',
    product: 'SaaS',
  },
  'intl-cli': {
    label: '国际版 CLI（codebuddy.ai）',
    enabled: true,
    apiBase: 'https://www.codebuddy.ai',
    billingBase: 'https://www.codebuddy.ai',
    origin: 'https://www.codebuddy.ai',
    userAgent: 'CLI/2.63.2 CodeBuddy/2.63.2',
    product: 'SaaS',
    // 国际版控制台目录接口不稳定（常 500），这里内置一份实测可用清单兜底。
    // 该清单只影响「裸模型名自动选站点」与 /v1/models 展示，不影响实际调用。
    seedModels: [
      { id: 'auto', name: 'Auto（上游自动路由）', contextWindow: 1048576 },
      { id: 'deepseek-v4.1-flash', name: 'DeepSeek-V4.1-Flash', contextWindow: 1048576 },
      { id: 'deepseek-v4-pro', name: 'DeepSeek-V4-Pro', contextWindow: 1048576 },
      { id: 'glm-5.3', name: 'GLM-5.3', contextWindow: 1048576 },
      { id: 'glm-5.3-flash', name: 'GLM-5.3-Flash', contextWindow: 1048576 },
      { id: 'glm-5.2', name: 'GLM-5.2', contextWindow: 1048576 },
      { id: 'kimi-k3-1', name: 'Kimi-K3', contextWindow: 1048576 },
      { id: 'kimi-k3.1-pro', name: 'Kimi-K3.1-Pro', contextWindow: 1048576 },
      { id: 'kimi-k3', name: 'Kimi-K3（旧名，仍可用）', contextWindow: 1048576 },
      { id: 'kimi-k2.8-preview', name: 'Kimi-K2.8-Preview', contextWindow: 1048576 },
      { id: 'minimax-m3.1-flash', name: 'MiniMax-M3.1-Flash', contextWindow: 1048576 },
      { id: 'minimax-m3', name: 'MiniMax-M3（旧名，仍可用）', contextWindow: 1048576 },
      { id: 'hy4std', name: 'Hy4', contextWindow: 1048576 },
      { id: 'hy4flash', name: 'Hy4-Flash', contextWindow: 1048576 },
    ],
  },
  'intl-work': {
    label: '国际版 WorkBuddy（workbuddy.ai）',
    enabled: true,
    apiBase: 'https://www.workbuddy.ai',
    billingBase: 'https://www.workbuddy.ai',
    origin: 'https://www.workbuddy.ai',
    userAgent: 'CLI/2.63.2 CodeBuddy/2.63.2',
    product: 'SaaS',
    // 这个站点拉不到动态目录（catalog_source 恒为 seed），所以内置清单就是它的全部目录。
    // 只放 `auto` 会踩两个坑：
    //   1) 配了 allowModels（如只留 glm-* / deepseek-v4*）时 auto 被过滤掉 → 目录变成 0 个模型，
    //      裸模型名既选不中它、它也不会被选为降级目标；
    //   2) 没有 contextWindow → 压缩模块拿不到上限 → 预压缩完全不生效，
    //      每个长请求都要先撞一次 400 再重试，白等 20~30 秒。
    // 下面是实测可用的清单（上限来自上游报的 "… > 1048576 maximum"）。
    seedModels: [
      { id: 'auto', name: 'Auto（上游自动路由）', contextWindow: 1048576 },
      { id: 'deepseek-v4.1-flash', name: 'DeepSeek-V4.1-Flash', contextWindow: 1048576 },
      { id: 'deepseek-v4-pro', name: 'DeepSeek-V4-Pro', contextWindow: 1048576 },
      { id: 'glm-5.3', name: 'GLM-5.3', contextWindow: 1048576 },
      { id: 'glm-5.3-flash', name: 'GLM-5.3-Flash', contextWindow: 1048576 },
      { id: 'glm-5.2', name: 'GLM-5.2', contextWindow: 1048576 },
      { id: 'kimi-k3-1', name: 'Kimi-K3', contextWindow: 1048576 },
      { id: 'kimi-k3.1-pro', name: 'Kimi-K3.1-Pro', contextWindow: 1048576 },
      { id: 'kimi-k3', name: 'Kimi-K3（旧名，仍可用）', contextWindow: 1048576 },
      { id: 'kimi-k2.8-preview', name: 'Kimi-K2.8-Preview', contextWindow: 1048576 },
      { id: 'minimax-m3.1-flash', name: 'MiniMax-M3.1-Flash', contextWindow: 1048576 },
      { id: 'minimax-m3', name: 'MiniMax-M3（旧名，仍可用）', contextWindow: 1048576 },
      { id: 'hy4std', name: 'Hy4', contextWindow: 1048576 },
      { id: 'hy4flash', name: 'Hy4-Flash', contextWindow: 1048576 },
    ],
  },
};

// 默认模型清单（config.json 缺失时的兜底；真实可用清单以 GET /v1/models 实时拉取为准）
export const DEFAULT_MODELS = [
  { id: 'hy3', name: 'Hy3' },
  { id: 'deepseek-v4.1-flash', name: 'DeepSeek-V4.1-Flash' },
  { id: 'deepseek-v4-pro', name: 'DeepSeek-V4-Pro' },
  { id: 'glm-5.3', name: 'GLM-5.3' },
  { id: 'kimi-k2.7', name: 'Kimi-K2.7-Code' },
  { id: 'auto', name: 'Auto（上游自动路由）' },
];

export function defaultConfig() {
  return {
    host: '127.0.0.1', // 仅本机可访问，不对局域网暴露
    port: 8788,
    apiKey: 'sk-wb-' + crypto.randomBytes(12).toString('hex'),
    defaultSite: 'cn-cli',
    defaultModel: 'deepseek-v4-pro',
    defaultMaxTokens: 16384,
    // 上游（尤其是国际版）要求 messages 首条必须是 system，客户端没给时用这句补上
    defaultSystemPrompt: 'You are a helpful AI assistant.',
    // 出站请求体里需要剔除的字段（一般留空）
    stripFields: [],
    // 上游对 system 消息做「客户端指纹」精确匹配，命中就回
    // 400 Illegal API invocation from an unapproved channel。
    // Claude Code、以及 Claude desktop 的 /code 面板会命中（其开场白被列入黑名单）；
    // 剥离后即可正常使用。设为 false 可关闭。
    stripClientFingerprint: true,
    // 模型白名单 / 黑名单（支持 `*` 通配符；站点级也能配 allowModels / excludeModels）
    // allowModels 非空时只保留命中的模型，excludeModels 命中即剔除。
    allowModels: [],
    excludeModels: [],
    // 是否在 /v1/models 里额外暴露 `站点/模型` 变体
    // 默认开启：同名的跨站模型只输出一条裸 ID 时，客户端拿到的是一个「指向某个站点」的
    // 裸名字，它自己并不知道这个站；一旦那个站不可用或该站不接受这个模型的参数，
    // 用户看到的是一条上游 400，很难自己判断到底是名字写错还是路由错了。
    // 暴露 `站点/模型` 变体后，客户端拿到的 ID 天生就能路由对，不会再静默落到别的站。
    exposeSitePrefixed: true,
    // 是否要求鉴权才能读 /v1/models
    // 默认 true：模型目录会完整暴露「这台机器跑着几个站点 / 各有什么模型 / context_window /
    // 谁更便宜」，对任何本机进程都是一份侦察地图，不值得为了省一次 Key 就公开。
    // 如果某个老客户端（CCSM / Codex 配置向导）不填 Key 就同步不了模型，再改成 false。
    modelsRequireKey: true,
    // context_window 低于这个比例就认为声明虚高，自动按上游实测值覆盖
    // （虚高的后果是客户端按 1M 去组织上下文，每轮先撞一次 400 再压缩重试，白等 20~30 秒）
    contextTrustedRatio: 0.5,
    // 积分到期窗口（天）：号池选号时优先使用「最早到期」的账号，避免快过期余额作废。
    // <=0 时关闭这个倾斜，退回「最久没用优先」的均摊策略。
    expiryWindowDays: 14,
    // 站点表：国内版 / 国际版可分别启停，也可自行新增
    sites: structuredClone(SITE_PRESETS),
    // 模型 → 站点 的显式路由（可选），例如 { "claude-4.5": "intl-cli" }
    modelRoutes: {},
    timeouts: {
      headerMs: 90000, // 上游首字节（响应头）超时
      idleMs: 300000, // 流中空闲超时
      metaMs: 30000, // 元数据接口（模型清单 / 额度查询）总时长超时
    },
    // 上游「连接级」失败的重试策略（国际版 codebuddy.ai 实测约有 17% 的连接抖动）
    upstreamRetry: { attempts: 3, backoffMs: [400, 1000] },
    // 上下文压缩：输入超过模型上限时自动裁剪，避免客户端收到裸的
    // "prompt is too long: N > M maximum"（实测 glm-5.1 上限 100000）
    context: {
      enabled: true,
      reserveForOutput: 4096, // 给模型回复预留的 token
      minKeepMessages: 4, // 至少保留最近 N 条消息（system 不计入）
      safetyRatio: 0.95, // 按上限的 95% 算，给 token 估算误差留余量
    },
    // 账号池：同一站点下多个账号，额度耗尽或请求失败时自动换号
    pool: {
      // 单次请求最多尝试几个账号（含第一个）。调大更抗耗尽，但会拖慢失败请求。
      maxAccountsPerRequest: 3,
      // 本站点账号全耗尽时，是否降级到备用站点（该站点也有这个模型时）
      switchSiteOnExhausted: true,
    },
    // 限流：服务只绑 127.0.0.1，所以要挡的不是远程攻击，而是
    //   1) 客户端 bug 导致的失控重试循环
    //   2) 重端点被反复触发（/console/api/probe 一次最多 60 次上游调用）
    // 默认值刻意放宽 —— 正常单用户使用（含编码 agent 的工具调用突发）远达不到。
    rateLimit: {
      enabled: true,
      windowMs: 10_000, // 滑动窗口长度
      max: 600, // 每窗口每来源 IP 的总请求上限（≈60 次/秒）
      probeMax: 3, // 其中 /probe 更严（它一次最多 60 次上游调用 + 至少 15 秒）
    },
    models: DEFAULT_MODELS,
    modelAliases: {},
  };
}

function deepMerge(base, over) {
  if (Array.isArray(base) || Array.isArray(over)) return over ?? base;
  if (typeof base !== 'object' || base === null || typeof over !== 'object' || over === null) {
    return over === undefined ? base : over;
  }
  const out = { ...base };
  for (const [k, v] of Object.entries(over)) out[k] = deepMerge(base[k], v);
  return out;
}

/** 旧版 `upstream` 字段 → sites['cn-cli']，保证老配置继续可用。 */
function migrateLegacy(raw) {
  if (!raw.upstream || raw.sites) return {};
  const u = raw.upstream;
  return {
    sites: {
      'cn-cli': {
        apiBase: u.apiBase,
        billingBase: u.billingBase,
        origin: u.origin,
        userAgent: u.userAgent,
      },
    },
  };
}

/* ============================================================
   配置校验
   ------------------------------------------------------------
   目的：config.json 是用户手改的文件，写错类型时原先会让服务以难懂的方式崩掉：
     timeouts: null            → openChat 抛 "Cannot read properties of null"
     port: null / "abc"        → listen 失败或监听意外端口
     sites: null               → 站点静默消失
     apiKey: ""                → 鉴权被完全跳过（已在 server.mjs 兜底警告）
   这里统一做「类型校验 + 回退默认值 + 记录问题」，保证：
     - 合法配置：行为与之前完全一致（不触发任何修复）
     - 非法配置：降级为安全默认值并可读地告知，而不是崩溃
   ============================================================ */

const isPlainObject = (v) => v !== null && typeof v === 'object' && !Array.isArray(v);
const isStr = (v) => typeof v === 'string';
const isBool = (v) => typeof v === 'boolean';

/** 有限正数（端口允许 0，表示随机端口）。 */
function isPort(v) {
  return Number.isInteger(v) && v >= 0 && v <= 65535;
}

function isPositiveMs(v) {
  return Number.isFinite(v) && v > 0;
}

/**
 * 校验并就地修复配置。返回问题描述数组（为空表示配置完全合法）。
 * 修复策略：能安全回退到默认值的回退，无法回退的删除该项。
 */
export function validateConfig(cfg, defaults = defaultConfig()) {
  const issues = [];
  const fix = (msg) => issues.push(msg);

  // ---- 监听地址 ----
  if (!isStr(cfg.host) || !cfg.host.trim()) {
    fix(`host 必须是字符串，已回退为 ${defaults.host}`);
    cfg.host = defaults.host;
  }
  if (!isPort(cfg.port)) {
    fix(`port 必须是 0-65535 的整数（当前 ${JSON.stringify(cfg.port)}），已回退为 ${defaults.port}`);
    cfg.port = defaults.port;
  }

  // ---- 密钥：可以是字符串，也可以是字符串数组。数组里每个都有效，方便同时给
  //      多个客户端（或演示环境）发不同的密钥，而不用来回改 + 重启。
  //      空串、类型错误、全空数组都视为"未配置"（由服务层决定是否放行并告警）。----
  if (Array.isArray(cfg.apiKey)) {
    const 清理后 = [];
    for (const k of cfg.apiKey) {
      if (!isStr(k) || !k.trim()) {
        fix('apiKey 数组里必须是非空字符串，已忽略其中一项');
        continue;
      }
      const t = k.trim();
      if (!清理后.includes(t)) 清理后.push(t);
    }
    cfg.apiKey = 清理后;
  } else if (!isStr(cfg.apiKey)) {
    fix('apiKey 必须是字符串或字符串数组，已回退为空（服务将不做鉴权）');
    cfg.apiKey = '';
  }

  // ---- 模型与站点 ----
  if (!isStr(cfg.defaultModel) || !cfg.defaultModel.trim()) {
    fix(`defaultModel 必须是非空字符串，已回退为 ${defaults.defaultModel}`);
    cfg.defaultModel = defaults.defaultModel;
  }
  if (!isStr(cfg.defaultSite) || !cfg.defaultSite.trim()) {
    fix(`defaultSite 必须是非空字符串，已回退为 ${defaults.defaultSite}`);
    cfg.defaultSite = defaults.defaultSite;
  }

  // ---- 数值字段 ----
  if (!Number.isInteger(cfg.defaultMaxTokens) || cfg.defaultMaxTokens <= 0) {
    fix(`defaultMaxTokens 必须是正整数，已回退为 ${defaults.defaultMaxTokens}`);
    cfg.defaultMaxTokens = defaults.defaultMaxTokens;
  }

  // ---- 提示词 ----
  if (cfg.defaultSystemPrompt !== undefined && !isStr(cfg.defaultSystemPrompt)) {
    fix('defaultSystemPrompt 必须是字符串，已回退为默认提示语');
    cfg.defaultSystemPrompt = defaults.defaultSystemPrompt;
  }

  // ---- 数组 / 对象字段 ----
  if (!Array.isArray(cfg.stripFields)) {
    fix('stripFields 必须是数组，已回退为 []');
    cfg.stripFields = [];
  } else if (cfg.stripFields.some((f) => !isStr(f))) {
    const kept = cfg.stripFields.filter(isStr);
    fix(`stripFields 含非字符串项，已剔除 ${cfg.stripFields.length - kept.length} 项`);
    cfg.stripFields = kept;
  }

  // ---- 客户端指纹剥离（布尔开关；写错类型时回退为默认的 true）----
  if (typeof cfg.stripClientFingerprint !== 'boolean') {
    if (cfg.stripClientFingerprint !== undefined) {
      fix(`stripClientFingerprint 必须是布尔值，已回退为 ${defaults.stripClientFingerprint}`);
    }
    cfg.stripClientFingerprint = defaults.stripClientFingerprint;
  }

  if (!isPlainObject(cfg.modelRoutes)) {
    fix('modelRoutes 必须是对象，已回退为 {}');
    cfg.modelRoutes = {};
  }
  if (!isPlainObject(cfg.modelAliases)) {
    fix('modelAliases 必须是对象，已回退为 {}');
    cfg.modelAliases = {};
  }
  if (!Array.isArray(cfg.models)) {
    fix('models 必须是数组，已回退为默认清单');
    cfg.models = defaults.models;
  }

  // ---- 模型白/黑名单与站点前缀暴露 ----
  for (const field of ['allowModels', 'excludeModels']) {
    if (!Array.isArray(cfg[field])) {
      fix(`${field} 必须是数组，已回退为 []`);
      cfg[field] = [];
    } else if (cfg[field].some((v) => !isStr(v))) {
      const kept = cfg[field].filter(isStr);
      fix(`${field} 含非字符串项，已剔除 ${cfg[field].length - kept.length} 项`);
      cfg[field] = kept;
    }
  }
  if (cfg.exposeSitePrefixed !== undefined && !isBool(cfg.exposeSitePrefixed)) {
    fix('exposeSitePrefixed 必须是布尔值，已回退为默认值');
    cfg.exposeSitePrefixed = Boolean(defaults.exposeSitePrefixed);
  }
  if (cfg.modelsRequireKey !== undefined && !isBool(cfg.modelsRequireKey)) {
    fix('modelsRequireKey 必须是布尔值，已回退为默认值');
    cfg.modelsRequireKey = Boolean(defaults.modelsRequireKey);
  }
  if (cfg.contextTrustedRatio !== undefined
    && (!Number.isFinite(cfg.contextTrustedRatio) || cfg.contextTrustedRatio < 0 || cfg.contextTrustedRatio > 1)) {
    fix('contextTrustedRatio 必须是 0~1 之间的小数，已回退为默认值');
    cfg.contextTrustedRatio = defaults.contextTrustedRatio;
  }

  // ---- 上游连接级重试策略 ----
  if (!isPlainObject(cfg.upstreamRetry)) {
    fix('upstreamRetry 必须是对象，已回退为默认值');
    cfg.upstreamRetry = structuredClone(defaults.upstreamRetry);
  } else {
    if (!Number.isInteger(cfg.upstreamRetry.attempts) || cfg.upstreamRetry.attempts <= 0) {
      fix(`upstreamRetry.attempts 必须是正整数，已回退为 ${defaults.upstreamRetry.attempts}`);
      cfg.upstreamRetry.attempts = defaults.upstreamRetry.attempts;
    }
    if (!Array.isArray(cfg.upstreamRetry.backoffMs)
      || cfg.upstreamRetry.backoffMs.some((v) => !Number.isFinite(v) || v < 0)) {
      fix('upstreamRetry.backoffMs 必须是非负数数组，已回退为默认值');
      cfg.upstreamRetry.backoffMs = [...defaults.upstreamRetry.backoffMs];
    }
  }

  // ---- 上下文压缩 ----
  if (!isPlainObject(cfg.context)) {
    fix('context 必须是对象，已回退为默认值');
    cfg.context = structuredClone(defaults.context);
  } else {
    if (typeof cfg.context.enabled !== 'boolean') cfg.context.enabled = defaults.context.enabled;
    if (!Number.isInteger(cfg.context.reserveForOutput) || cfg.context.reserveForOutput < 0) {
      fix(`context.reserveForOutput 必须是非负整数，已回退为 ${defaults.context.reserveForOutput}`);
      cfg.context.reserveForOutput = defaults.context.reserveForOutput;
    }
    if (!Number.isInteger(cfg.context.minKeepMessages) || cfg.context.minKeepMessages < 0) {
      fix(`context.minKeepMessages 必须是非负整数，已回退为 ${defaults.context.minKeepMessages}`);
      cfg.context.minKeepMessages = defaults.context.minKeepMessages;
    }
    if (!Number.isFinite(cfg.context.safetyRatio) || cfg.context.safetyRatio <= 0 || cfg.context.safetyRatio > 1) {
      fix(`context.safetyRatio 必须是 (0,1] 之间的小数，已回退为 ${defaults.context.safetyRatio}`);
      cfg.context.safetyRatio = defaults.context.safetyRatio;
    }
  }

  // ---- 账号池 ----
  if (!isPlainObject(cfg.pool)) {
    fix('pool 必须是对象，已回退为默认值');
    cfg.pool = structuredClone(defaults.pool);
  } else {
    if (!Number.isInteger(cfg.pool.maxAccountsPerRequest) || cfg.pool.maxAccountsPerRequest <= 0) {
      fix(`pool.maxAccountsPerRequest 必须是正整数，已回退为 ${defaults.pool.maxAccountsPerRequest}`);
      cfg.pool.maxAccountsPerRequest = defaults.pool.maxAccountsPerRequest;
    }
    if (typeof cfg.pool.switchSiteOnExhausted !== 'boolean') {
      cfg.pool.switchSiteOnExhausted = defaults.pool.switchSiteOnExhausted;
    }
  }

  // ---- 限流 ----
  if (!isPlainObject(cfg.rateLimit)) {
    fix('rateLimit 必须是对象，已回退为默认值');
    cfg.rateLimit = structuredClone(defaults.rateLimit);
  } else {
    if (typeof cfg.rateLimit.enabled !== 'boolean') {
      cfg.rateLimit.enabled = defaults.rateLimit.enabled;
    }
    for (const k of ['windowMs', 'max', 'probeMax']) {
      if (!Number.isInteger(cfg.rateLimit[k]) || cfg.rateLimit[k] <= 0) {
        fix(`rateLimit.${k} 必须是正整数，已回退为 ${defaults.rateLimit[k]}`);
        cfg.rateLimit[k] = defaults.rateLimit[k];
      }
    }
  }

  // ---- 超时（原先 timeouts:null 会让所有对话请求 500）----
  if (!isPlainObject(cfg.timeouts)) {
    fix('timeouts 必须是对象，已回退为默认值');
    cfg.timeouts = { ...defaults.timeouts };
  } else {
    for (const [k, dv] of Object.entries(defaults.timeouts)) {
      if (!isPositiveMs(cfg.timeouts[k])) {
        fix(`timeouts.${k} 必须是正数（当前 ${JSON.stringify(cfg.timeouts[k])}），已回退为 ${dv}`);
        cfg.timeouts[k] = dv;
      }
    }
  }

  // ---- 站点表（null / 非对象会让站点静默消失）----
  if (!isPlainObject(cfg.sites)) {
    fix('sites 必须是对象，已回退为内置站点预设');
    cfg.sites = structuredClone(defaults.sites);
  } else {
    for (const [key, site] of Object.entries(cfg.sites)) {
      if (!isPlainObject(site)) {
        fix(`sites.${key} 必须是对象，已移除该站点`);
        delete cfg.sites[key];
        continue;
      }
      // apiBase / origin 是构造上游请求与请求头的必需项
      for (const field of ['apiBase', 'origin']) {
        if (!isStr(site[field]) || !site[field].trim()) {
          fix(`sites.${key}.${field} 必须是非空字符串，已回退为默认值`);
          site[field] = defaults.sites[key]?.[field] ?? '';
        }
      }
      // billingBase 可选：并非所有站点都使用 CodeBuddy 的计费接口，
      // 预设里可能本就没有该字段，不能因为「缺失」就报问题；
      // 仅在「给了但值不合法」时修正。
      if (site.billingBase !== undefined && (!isStr(site.billingBase) || !site.billingBase.trim())) {
        const fallback = defaults.sites[key]?.billingBase;
        if (fallback) {
          fix(`sites.${key}.billingBase 必须是非空字符串，已回退为默认值`);
          site.billingBase = fallback;
        } else {
          fix(`sites.${key}.billingBase 必须是字符串，已移除该字段`);
          delete site.billingBase;
        }
      }
      if (site.enabled !== undefined && !isBool(site.enabled)) {
        fix(`sites.${key}.enabled 必须是布尔值，已回退为 true`);
        site.enabled = true;
      }
      if (site.seedModels !== undefined && !Array.isArray(site.seedModels)) {
        fix(`sites.${key}.seedModels 必须是数组，已回退为 []`);
        site.seedModels = [];
      }
    }
    // 站点全被移除时兜底回默认，避免服务无站点可用
    if (!Object.keys(cfg.sites).length) {
      fix('sites 校验后为空，已回退为内置站点预设');
      cfg.sites = structuredClone(defaults.sites);
    }
  }

  // ---- defaultSite 必须指向一个真实存在的站点 ----
  if (!cfg.sites[cfg.defaultSite] || cfg.sites[cfg.defaultSite].enabled === false) {
    const fallback = Object.keys(cfg.sites).find((k) => cfg.sites[k]?.enabled !== false);
    if (fallback) {
      fix(`defaultSite "${cfg.defaultSite}" 不存在或已禁用，已改用 "${fallback}"`);
      cfg.defaultSite = fallback;
    }
  }

  // ---- 别名/路由里引用的站点必须存在（否则会静默走到默认站点）----
  for (const [alias, target] of Object.entries(cfg.modelAliases)) {
    if (!isStr(target)) {
      fix(`modelAliases.${alias} 的值必须是字符串，已移除该别名`);
      delete cfg.modelAliases[alias];
    }
  }
  for (const [model, site] of Object.entries(cfg.modelRoutes)) {
    if (!isStr(site) || !cfg.sites[site]) {
      fix(`modelRoutes.${model} 指向不存在的站点 "${site}"，已移除该路由`);
      delete cfg.modelRoutes[model];
    }
  }

  return issues;
}

/** 读取配置并校验；返回 { cfg, issues }。 */
export function loadConfigChecked(opts) {
  const cfg = loadConfig();
  const issues = validateConfig(cfg);
  return { cfg, issues };
}

// 记录最近一次 loadConfig 发现的问题，供服务启动时提示。
// 之所以要单独存：loadConfig 内部已经把坏值修好了，外部再调一次 validateConfig
// 只会看到"已经合法"的配置，什么问题都报不出来。
let lastIssues = [];

/** 最近一次配置加载中发现的问题（已自动修复的项）。 */
export function getLastConfigIssues() {
  return lastIssues.slice();
}

/**
 * 读取 config.json；缺失时用默认配置落盘（含随机生成的本地 API Key）。
 *
 * @param {string} [dir] 可选：显式指定配置目录。
 *   传入时会临时切到该目录读取（读完还原），使调用不受进程内其他代码
 *   切换全局目录的影响——测试里应该用这个，而不是依赖 beforeEach 设置全局态。
 */
export function loadConfig(dir) {
  if (!dir) return loadConfigFrom(configDir);
  const restore = setConfigDir(dir);
  try {
    return loadConfigFrom(configDir);
  } finally {
    restore();
  }
}

function loadConfigFrom(dir) {
  const configFile = path.join(dir, 'config.json');
  if (!fs.existsSync(configFile)) {
    const cfg = defaultConfig();
    fs.writeFileSync(configFile, JSON.stringify(cfg, null, 2) + '\n', 'utf8');
    lastIssues = [];
    return cfg;
  }
  let raw;
  try {
    raw = JSON.parse(fs.readFileSync(configFile, 'utf8'));
  } catch (e) {
    // 配置不是合法 JSON：不静默重置用户文件（可能只是手改漏了个逗号），
    // 而是报错并让调用方决定，避免覆盖掉用户内容。
    const err = new Error(`config.json 不是合法 JSON：${e.message}`);
    err.code = 'INVALID_CONFIG_JSON';
    throw err;
  }
  const merged = deepMerge(defaultConfig(), migrateLegacy(raw));
  const cfg = deepMerge(merged, raw);
  delete cfg.upstream; // 已迁移到 sites
  lastIssues = validateConfig(cfg);
  return cfg;
}

export function saveConfig(cfg) {
  fs.writeFileSync(paths.config, JSON.stringify(cfg, null, 2) + '\n', 'utf8');
}

/** 已启用且在册的站点键列表。 */
export function siteKeys(cfg) {
  return Object.keys(cfg.sites || {}).filter((k) => cfg.sites[k]?.enabled !== false);
}

export function getSite(cfg, site) {
  const s = cfg.sites?.[site];
  if (!s) throw Object.assign(new Error(`未知站点：${site}（可用：${siteKeys(cfg).join(', ')}）`), { status: 400 });
  return s;
}

/**
 * 所有有效的 API 密钥。
 * `apiKey` 可以是字符串，也可以是字符串数组；数组形式下每个密钥都同样有效。
 * 空串 / 非字符串 / 全空数组一律返回空数组，调用方据此判断「未配置密钥」。
 */
export function authKeys(cfg) {
  const raw = cfg?.apiKey;
  const list = Array.isArray(raw) ? raw : [raw];
  const out = [];
  for (const k of list) {
    if (typeof k !== 'string') continue;
    const t = k.trim();
    if (t && !out.includes(t)) out.push(t);
  }
  return out;
}

/**
 * 「主密钥」—— 需要单个密钥的场景用它：本项目的脚本自己发请求时的
 * `Authorization` 头、控制台的掩码展示、启动横幅。
 * 配了多个时取第一个；未配置时返回空串。
 */
export function primaryKey(cfg) {
  return authKeys(cfg)[0] || '';
}
