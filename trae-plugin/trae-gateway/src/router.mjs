// 站点路由：把「模型名」映射到「哪个站点 + 该站点上的模型 ID」。
// 规则优先级：显式站点前缀 → 别名 → config.modelRoutes → 站点目录匹配（倍率最低优先） → 默认站点。
import { siteKeys } from './config.mjs';
import { isLoggedIn } from './auth.mjs';
import { fetchModels } from './upstream.mjs';
import { learnLimit } from './compress.mjs';
import { usableCount, loadPool } from './pool.mjs';
import { warn } from './log.mjs';

const TTL_OK = 5 * 60 * 1000;
const TTL_ERR = 60 * 1000;
const catalogs = new Map(); // site → { at, ttl, models: Map, error }

/**
 * 目录拉取失败的报错归一化。
 * 上游（尤其 intl 站）经常返回一整页 openresty/apisix 的 500 HTML，
 * 原样塞进 catalog_error 会让控制台显示成一坨标签，也看不出到底是哪一步挂了。
 * 这里压成一行人类可读的原因，保留 HTTP 状态码与上游网关名。
 */
function 归一目录错误(site, e) {
  const raw = String(e?.message || e || '');
  const http = raw.match(/HTTP (\d{3})/);
  const gw = raw.match(/<center>([^<]{1,40})<\/center>/g);
  const 网关 = gw && gw.length ? gw[gw.length - 1].replace(/<\/?center>/g, '').trim() : '';
  if (http) {
    const parts = ['上游 HTTP ' + http[1]];
    if (网关) parts.push('（' + 网关 + '）');
    parts.push('，模型目录不可用');
    return parts.join('');
  }
  const clean = raw.replace(/<[^>]*>/g, ' ').replace(/\s+/g, ' ').trim();
  return (clean.length > 160 ? clean.slice(0, 160) + '…' : clean) || '未知错误';
}

/** 目录来源加一个人话说明，控制台可直接展示。 */
function 目录说明(source, hasError) {
  if (!hasError) return null;
  if (source === 'seed') return '上游目录接口不可用，当前使用内置清单兜底（兜底清单中的模型实测均可用）';
  if (source === 'upstream(cache)') return '上游目录刷新失败，继续沿用上一次成功拉到并生效的缓存目录';
  if (source === 'trae-seed') return 'Trae 目录拉取失败，使用内置清单兜底';
  if (source === 'none') return '无可用目录（未登录或站点全部被过滤）';
  return '目录拉取失败';
}


/** 把上游的倍率串（"x0.79 credits"）解析成数字；无法解析返回 Infinity（视为最贵）。 */
export function parseMultiplier(credits) {
  if (!credits) return Number.POSITIVE_INFINITY;
  const m = String(credits).match(/x\s*([\d.]+)/i);
  if (!m) return Number.POSITIVE_INFINITY;
  const n = Number(m[1]);
  return Number.isFinite(n) ? n : Number.POSITIVE_INFINITY;
}

/**
 * 模型白/黑名单（都支持 `*` 通配符，站点级 + 全局两处配置）：
 *   - allowModels 非空时，只保留命中的模型（白名单优先）
 *   - excludeModels 命中即剔除
 * 被剔除的模型不会出现在 /v1/models，也不允许被调用。
 */
export function isExcluded(cfg, site, id) {
  const 命中 = (p, v) => (p.endsWith('*') ? String(v).startsWith(p.slice(0, -1)) : p === v);
  const allow = [...(cfg.allowModels || []), ...(cfg.sites?.[site]?.allowModels || [])];
  if (allow.length && !allow.some((p) => 命中(p, id))) return true;
  const deny = [...(cfg.excludeModels || []), ...(cfg.sites?.[site]?.excludeModels || [])];
  return deny.some((p) => 命中(p, id));
}

/**
 * 说明某模型为何不可用，用于给出准确的错误提示；返回 null 表示可用。
 *
 * 为什么要单独说明：isExcluded 同时管 allowModels 白名单与 excludeModels 黑名单，
 * 但原先的错误信息一律说「在剔除名单里（excludeModels）」。
 * 当真正原因是白名单没命中时（excludeModels 其实是空的），
 * 用户会被引去改一个无关的配置项，白费时间。
 */
export function explainExcluded(cfg, site, id) {
  const 命中 = (p, v) => (p.endsWith('*') ? String(v).startsWith(p.slice(0, -1)) : p === v);
  const allow = [...(cfg.allowModels || []), ...(cfg.sites?.[site]?.allowModels || [])];
  if (allow.length && !allow.some((p) => 命中(p, id))) {
    return `不在 allowModels 白名单里（当前白名单：${allow.join('、')}）`;
  }
  const deny = [...(cfg.excludeModels || []), ...(cfg.sites?.[site]?.excludeModels || [])];
  if (deny.some((p) => 命中(p, id))) {
    return `命中 excludeModels 黑名单（当前黑名单：${deny.join('、')}）`;
  }
  return null;
}

/** 展开别名（支持链式，最多 5 层），解析不了就原样返回。 */
function expandAlias(cfg, name, depth = 0) {
  const alias = cfg.modelAliases?.[name];
  if (!alias || depth >= 5) return name;
  return expandAlias(cfg, String(alias), depth + 1);
}

/** 取站点模型目录（带缓存）。动态接口不可用时回落到站点内置清单（seedModels）。 */
export async function getCatalog(cfg, site, { force = false } = {}) {
  const cached = catalogs.get(site);
  if (!force && cached && Date.now() - cached.at < cached.ttl) return cached;

  // 这两个辅助函数必须声明在**所有分支之前**。
  // 原本它们声明在函数中段，而 Trae 分支（在更上面）也会调用 登记上限，
  // const 的暂时性死区让整个 Trae 分支一进来就抛
  //   Cannot access '登记上限' before initialization
  // 于是被 catch 吞掉、退回 seedModels —— 表现就是「Trae 目录永远是 13 个旧模型，
  // 而且每 60 秒重试一次、每次都失败」。网络从来没问题，是作用域问题。
  const 过滤 = (list) =>
    new Map(list.filter((m) => !isExcluded(cfg, site, m.id)).map((m) => [m.id, m]));
  /** 目录里带 maxInputTokens 的模型，顺手登记进「上下文上限」表供压缩用。 */
  const 登记上限 = (list) => {
    for (const m of list) {
      if (m?.id && m.contextWindow) learnLimit(site, m.id, m.contextWindow);
    }
  };

  // Trae 站点不走 auth.mjs 的登录体系（凭证是独立的 trae-credential.json），
  // 所以不能拿 isLoggedIn 判断，直接走专属的模型目录拉取。
  if (cfg.sites?.[site]?.kind === 'trae') {
    try {
      const { getTraeCredential } = await import('./trae-openai.mjs');
      const { fetchTraeModels, fetchTraeWorkModels } = await import('./trae.mjs');
      const cred = getTraeCredential(cfg, site);
      // 按 channel 选目录来源：work 通道的模型清单和 code 完全不同
      const raw = cfg.sites[site].channel === 'work'
        ? await fetchTraeWorkModels(cred)
        : await fetchTraeModels(cfg, cred);
      const list = raw.map((m) => ({
        id: m.id,
        name: m.name || m.id,
        contextWindow: m.context || 0,
        credits: m.feeLevel || undefined,
      }));
      登记上限(list);
      const entry = { at: Date.now(), ttl: TTL_OK, models: 过滤(list), error: null, source: 'trae' };
      catalogs.set(site, entry);
      return entry;
    } catch (e) {
      // 拉不到就用 seedModels 兜底（config.json 里配了一份）
      const seed = (cfg.sites[site].seedModels || []).map((m) => ({
        id: m.id, name: m.name || m.id, contextWindow: m.contextWindow || 0,
      }));
      const entry = {
        at: Date.now(),
        ttl: TTL_ERR,
        models: new Map(seed.map((m) => [m.id, m])),
        error: 归一目录错误(site, e),
        note: 目录说明('trae-seed', true),
        source: 'trae-seed',
      };
      catalogs.set(site, entry);
      return entry;
    }
  }

  if (!isLoggedIn(site)) {
    const entry = { at: Date.now(), ttl: TTL_ERR, models: new Map(), error: '未登录', source: 'none' };
    catalogs.set(site, entry);
    return entry;
  }
  try {
    const list = await fetchModels(cfg, site);
    登记上限(list);
    const entry = { at: Date.now(), ttl: TTL_OK, models: 过滤(list), error: null, source: 'upstream' };
    catalogs.set(site, entry);
    return entry;
  } catch (e) {
    const prev = catalogs.get(site);
    // 之前成功拉过动态目录 → 继续用缓存，避免被内置清单覆盖
    if (prev?.source?.startsWith('upstream') && prev.models.size) {
      const entry = { at: Date.now(), ttl: TTL_ERR, models: prev.models, error: 归一目录错误(site, e), note: 目录说明('upstream(cache)', true), source: 'upstream(cache)' };
      catalogs.set(site, entry);
      return entry;
    }
    // 动态目录不可用（如国际版控制台接口被网关限制）→ 用站点内置清单兜底
    const seed = cfg.sites[site]?.seedModels || [];
    登记上限(seed);
    const models = 过滤(seed.map((m) => ({ ...m, seed: true })));
    const entry = {
      at: Date.now(),
      ttl: models.size ? TTL_ERR : TTL_OK,
      models,
      error: 归一目录错误(site, e),
      note: 目录说明(models.size ? 'seed' : 'none', true),
      source: models.size ? 'seed' : 'none',
    };
    catalogs.set(site, entry);
    return entry;
  }
}

/** 解析 `站点/模型` 前缀；不是已知站点则返回 null。 */
function splitPrefix(cfg, raw) {
  const slash = raw.indexOf('/');
  if (slash <= 0) return null;
  const head = raw.slice(0, slash);
  if (cfg.sites?.[head] && cfg.sites[head].enabled !== false) return { site: head, model: raw.slice(slash + 1) };
  return null;
}

/**
 * 若 raw 形如 `站点/模型`、且该站点存在但已被禁用，返回站点名；否则返回 null。
 *
 * 为什么要单独识别：splitPrefix 对已禁用站点返回 null，
 * 于是 `站点/模型` 会被整体当成模型名继续往下走，
 * 最后报成「不在 allowModels 白名单里」——真正的原因是站点被禁用了，
 * 提示把人引向完全无关的配置项。
 */
function disabledSitePrefix(cfg, raw) {
  const s = String(raw);
  const slash = s.indexOf('/');
  if (slash <= 0) return null;
  const head = s.slice(0, slash);
  const site = cfg.sites?.[head];
  return site && site.enabled === false ? head : null;
}

/** 构造「站点已禁用」的错误。 */
function disabledSiteError(site, raw) {
  return Object.assign(
    new Error(`站点 ${site} 已禁用（config.json 的 sites.${site}.enabled = false），${raw} 不可用。如需启用请改为 true 并重启服务`),
    { status: 404 },
  );
}

/**
 * 该站点现在还有没有「可用账号」（启用 + 没冷却 + 没被判额度耗尽）。
 *
 * 为什么要参与选站排序：只按倍率排序时，一个**额度已经耗尽**的站点会因为倍率更低
 * 而被优先选中；降级重试也照这个顺序挑，于是从一个死站换到另一个死站。
 * 实测：请求首发 intl-cli 返回 429，降级目标被算成同样 429 的 cn-cli，
 * 而真正有额度的 intl-work（倍率未知 → Infinity，排在最后）根本没被考虑。
 *
 * 注意这是**排序优先级**而不是硬过滤：当所有候选都没有可用账号时，
 * 排序结果与改动前完全一致，仍然会发一次请求（额度可能已经重置了）。
 */
/**
 * 站点额度紧迫度：把「WorkBuddy 号池」和「Trae 单凭证额度包」统一成同一套排序键。
 *
 * 两者形态完全不同：
 *   - WorkBuddy 是一池账号，每个号有自己的余额和最早到期时间；
 *   - Trae 是一份凭证 + 若干额度包（新人福利 / 每月登录 / 免费包），
 *     各自有 limit / used / expiresAt。
 * 但选站要回答的是同一个问题：「哪个站的钱先用不会作废」。所以这里抹平成
 * { usable, earliestExpiry, remain }，交给同一个排序器。
 */
const 额度快照 = new Map(); // site → { usable, earliestExpiry, remain }

/** Trae 站点判定。 */
function isTraeSite(cfg, site) {
  return cfg?.sites?.[site]?.kind === 'trae';
}

/**
 * 预取各站点的额度紧迫度。
 *
 * 为什么必须「预取」而不是在比较器里现算：排序比较器是同步的、且会被调用
 * O(n log n) 次；额度查询是异步的还要走网络。只能先一次性收齐再排序。
 * 失败一律降级为「未知」，绝不让额度查询把选站搞挂。
 */
export async function 预取额度紧迫度(cfg, sites) {
  await Promise.all(sites.map(async (s) => {
    try {
      if (isTraeSite(cfg, s)) {
        const { traeUrgency } = await import('./trae.mjs');
        const u = await traeUrgency(cfg, s);
        额度快照.set(s, u);
      } else {
        const n = usableCount(s);
        // 号池站点的「最早到期」取池里最小的 creditsEarliestExpiry
        let earliest = 0;
        try {
          const { loadPool } = await import('./pool.mjs');
          const pool = loadPool(s);
          for (const a of pool.accounts || []) {
            const t = Number(a.creditsEarliestExpiry) || 0;
            if (a.enabled !== false && t > 0 && (earliest === 0 || t < earliest)) earliest = t;
          }
        } catch { /* 读不到就算了，只要 usable 正确 */ }
        额度快照.set(s, { usable: n > 0, earliestExpiry: earliest, remain: null });
      }
    } catch {
      额度快照.set(s, { usable: true, earliestExpiry: 0, remain: null });
    }
  }));
}

/**
 * 取某站点的额度快照。
 *
 * 优先用预取结果；没有预取时**同步兜底**读一次号池 —— 不能只返回「不紧迫」，
 * 因为 rankSiteCandidates 是纯函数，单测和直接调用都不会先走预取，
 * 那样到期优先就成了摆设（实测：cn-cli 11-28 应该排在 intl-cli 11-30 前面，
 * 但因为没预取，结果反了）。
 * Trae 站点没法同步查（要发网络），所以预取结果缺失时只能按「不紧迫」处理。
 */
function 取额度(site) {
  const hit = 额度快照.get(site);
  if (hit) return hit;
  try {
    const pool = loadPool(site);
    const accounts = (pool.accounts || []).filter((a) => a.enabled !== false);
    let earliest = 0;
    for (const a of accounts) {
      const t = Number(a.creditsEarliestExpiry) || 0;
      if (t > 0 && (earliest === 0 || t < earliest)) earliest = t;
    }
    const snap = {
      usable: usableCount(site) > 0,
      earliestExpiry: earliest,
      remain: null,
    };
    额度快照.set(site, snap);
    return snap;
  } catch {
    return { usable: true, earliestExpiry: 0, remain: null };
  }
}

function 有可用账号(site) {
  try {
    return 取额度(site).usable;
  } catch {
    // 读池失败不该影响路由，按「可能有」处理以保持原有行为
    return true;
  }
}

/**
 * 目录来源是否「可信」：只有从站点上游动态拉到的目录才算数。
 *
 * seed（内置兜底清单）**不能**当作「该站点确实提供这个模型」的证据 ——
 * 实测 intl-work 的 seed 里列着 deepseek-v4-pro / deepseek-v4.1-flash，
 * 真发过去上游一律回 400「request illegal」。拿 seed 当命中证据的直接后果是：
 * cn-cli 额度耗尽时选站会把请求改发到 intl-work，必然失败。
 *
 * Trae 站点要单独认：它的目录来源标记是 'trae'（实时拉到）和 'trae-seed'（拉取失败退回
 * 内置清单）。之前只认 upstream，导致 Trae 站点**永远**被判为不可信 —— 于是选站时
 * Trae 的命中一律被丢弃，裸模型名（如 glm-5.1）被静默丢给 defaultSite，
 * 用户拿到的是一条「reasoning effort not supported」之类的上游 400，
 * 完全看不出真正原因是「这模型根本不在这个站上」。
 */
function 目录可信(cat) {
  const src = String(cat?.source || '');
  // Trae 的 'trae' 是真·实时目录；'trae-seed' 虽然来自配置，但那份清单是照着
  // 实际可用的模型手抄的（不像 intl 的 seed 是猜的），可以当弱证据用。
  return src.startsWith('upstream') || src === 'trae' || src === 'trae-seed';
}

/**
 * 「站点 + 模型」短期黑名单：上游明确回 400 request illegal（该站点不认这个模型名）时登记，
 * 选站时直接跳过，避免同一组合被反复撞。10 分钟自动过期（配额/上架状态可能变化）。
 */
const badModelSite = new Map();
const BAD_MODEL_TTL = 10 * 60 * 1000;

export function markModelSiteBad(site, model) {
  badModelSite.set(`${site}\u0000${model}`, Date.now() + BAD_MODEL_TTL);
}

export function isModelSiteBad(site, model) {
  const key = `${site}\u0000${model}`;
  const until = badModelSite.get(key);
  if (!until) return false;
  if (until <= Date.now()) {
    badModelSite.delete(key);
    return false;
  }
  return true;
}

/**
 * 站点候选排序：① 还有可用账号的优先 ② 倍率低的优先（倍率未知视作最贵）
 * ③ 同级时偏向 config.defaultSite。
 *
 * 抽成纯函数有两个目的：消除「降级选站」与「目录匹配选站」两处重复的比较器，
 * 并且让这段最容易回归的排序逻辑能被单测覆盖（它依赖的 getCatalog 需要真实上游，
 * 直接测 computeFallback 是测不了的）。
 */
export function rankSiteCandidates(candidates, defaultSite) {
  const now = Date.now();
  // 到期紧迫度分桶（与 pool.pickAccount 同一套语义）：
  // 折算成「距今天数」，同一天归为一桶，避免「早到期 1 秒就永远排第一、
  // 其它号完全不参与」的老问题。
  const 紧迫桶 = (site) => {
    const t = Number(取额度(site).earliestExpiry) || 0;
    if (t <= 0) return Number.MAX_SAFE_INTEGER; // 无到期信息 → 最不紧迫
    return Math.max(0, Math.floor((t - now) / 86400000));
  };
  return [...candidates].sort(
    (a, b) =>
      Number(Boolean(b.usable)) - Number(Boolean(a.usable)) ||
      // 紧迫桶越小 = 越早到期 = 越该先用（升序）
      紧迫桶(a.site) - 紧迫桶(b.site) ||
      a.mult - b.mult ||
      (a.site === defaultSite ? -1 : 1),
  );
}

/**
 * 计算备用站点：除了「首选站点」以外，还有哪些站点**确实**拥有该模型。
 * 只保留「动态目录确认」的站点；全都没有时才退回 seed 命中（宁可试一次，也别直接放弃）。
 */
async function computeFallback(cfg, 首选站点, 目标模型) {
  // 同样要预取：computeFallback 会被 resolveTargetInner 之外的地方调用
  // （改派、降级重试），不预取就会退回「只按倍率选站」的老逻辑。
  await 预取额度紧迫度(cfg, siteKeys(cfg)).catch(() => {});
  const 备选 = [];
  for (const s of siteKeys(cfg)) {
    if (s === 首选站点) continue;
    if (isModelSiteBad(s, 目标模型)) continue;
    const cat = await getCatalog(cfg, s);
    const info = cat.models.get(目标模型);
    if (info) 备选.push({ site: s, mult: parseMultiplier(info.credits), usable: 有可用账号(s), trusted: 目录可信(cat) });
  }
  // 只认动态目录确认的站点：seed 命中不代表那边真能跑（实测 intl-work 的 seed 写着
  // deepseek-v4-pro，实际一律 400 request illegal）。降级目标本身不可信，就干脆不降级。
  const 排序 = rankSiteCandidates(备选.filter((c) => c.trusted), cfg.defaultSite);
  return 排序.length ? { site: 排序[0].site, model: 目标模型 } : null;
}

/**
 * 从候选里挑一个「还有可用账号」的站点；一个都没有时返回 null。
 *
 * 抽成纯函数是为了能单测 —— 真正的候选收集要访问上游目录，单测里拿不到。
 */
export function pickSiteWithAccounts(candidates, defaultSite) {
  const 可用 = candidates.filter((c) => c.usable);
  return 可用.length ? rankSiteCandidates(可用, defaultSite)[0].site : null;
}

/**
 * 额度感知改派：模型被「钉」在某个站点（显式前缀 / 别名 / 路由表），
 * 但那个站点现在一个可用账号都没有时，直接改派到另一个「有可用账号且确实提供该模型」的站点。
 *
 * 为什么不等请求打完再降级：
 *   - 那个站点必然失败（不是 429 就是 403），白白多付一次往返与一段报错日志；
 *   - 有些站点级拒绝根本不触发降级。实测：账号被风控后上游回 403「request illegal」，
 *     它既不是网关错误也不是额度错误，四条降级路径一条都不匹配，请求就直接失败了。
 *
 * 边界（保持保守，不改变既有行为）：
 *   - 首选站点只要还有**任意一个**可用账号，就原样返回 null，完全不介入；
 *   - 所有候选站点都没有可用账号时同样返回 null，照旧发出去试一次
 *     （额度可能已经重置，本地直接放弃反而更差）。
 */
async function 改派到有额度的站点(cfg, 站点, 模型) {
  if (有可用账号(站点)) return null;
  const 备选 = [];
  for (const s of siteKeys(cfg)) {
    if (s === 站点) continue;
    if (isModelSiteBad(s, 模型)) continue;
    const cat = await getCatalog(cfg, s);
    const info = cat.models.get(模型);
    if (!info) continue;
    // 动态目录确认过才算「该站点真的提供这个模型」；seed 命中只作为最后兜底
    备选.push({ site: s, mult: parseMultiplier(info.credits), usable: 有可用账号(s), trusted: 目录可信(cat) });
  }
  // 同上：宁可让原站点照旧发一次（429 是明确原因），也不要改派到一个 seed 谎报支持的站点
  return pickSiteWithAccounts(备选.filter((c) => c.trusted), cfg.defaultSite);
}

/**
 * 解析请求里的模型 → { site, model, requested, fallback? }。
 *
 * 外层做两件事：
 *   1) 额度感知改派（见 改派到有额度的站点）
 *   2) 确保目标站点的目录已加载 —— 目录里带 maxInputTokens，加载时会登记进压缩模块的
 *      上限表。少了这一步，走显式前缀（`cn-cli/xxx`）的请求可能整条路径都不碰目录，
 *      压缩就因为没有上限而完全不触发，表现为长上下文照样吃 400。
 */
export async function resolveTarget(cfg, requestedModel) {
  let target = await resolveTargetInner(cfg, requestedModel);

  const 改派站点 = await 改派到有额度的站点(cfg, target.site, target.model);
  if (改派站点) {
    warn(
      `[${target.site}] 该站点当前没有可用账号，直接改派到 ${改派站点}（模型 ${target.model}）`
      + `，不再先撞一次失败`,
    );
    target = { ...target, site: 改派站点, fallback: await computeFallback(cfg, 改派站点, target.model) };
  }

  try {
    await getCatalog(cfg, target.site);
  } catch {
    /* 目录拿不到不影响主流程，压缩会退化成「按比例收缩」 */
  }
  return target;
}

async function resolveTargetInner(cfg, requestedModel) {
  let raw = String(requestedModel || '').trim();
  const sites = siteKeys(cfg);

  // 预取每个站点的额度紧迫度，供 rankSiteCandidates 排序。
  // 放在这里（而不是外层）是因为 computeFallback / 改派 也走这条路径，
  // 少一处预取就会让「降级选站」继续按老逻辑只看倍率。
  await 预取额度紧迫度(cfg, sites).catch(() => { /* 查不到额度不影响路由 */ });

  if (!raw) raw = cfg.defaultModel;

  // 0) 特殊别名：客户端只配一个 `default` 模型，之后切换模型全在控制台完成
  if (raw.toLowerCase() === 'default' || raw.toLowerCase() === 'current') {
    raw = expandAlias(cfg, raw) === raw ? cfg.defaultModel : expandAlias(cfg, raw);
  }

  // 0.5) 站点存在但已禁用：明确报出真实原因，不要当成模型名继续往下走
  const 禁用站点 = disabledSitePrefix(cfg, raw);
  if (禁用站点) throw disabledSiteError(禁用站点, raw);

  // 1) 显式站点前缀：`站点/模型`。前缀后面也可能是个别名（如 intl-cli/claude），需要再展开
  const direct = splitPrefix(cfg, raw);
  if (direct) {
    const 展开 = expandAlias(cfg, direct.model);
    const 再前缀 = splitPrefix(cfg, 展开);
    const site = 再前缀 ? 再前缀.site : direct.site;
    const model = 再前缀 ? 再前缀.model : 展开;
    if (isExcluded(cfg, site, model)) {
      throw Object.assign(new Error(`模型 ${model} 在 ${site} 站点不可用：${explainExcluded(cfg, site, model)}`), { status: 404 });
    }
    return { site, model, requested: raw, fallback: await computeFallback(cfg, site, model) };
  }

  // 2) 别名映射（别名值本身也可以是 `站点/模型`）
  const model = expandAlias(cfg, raw);
  // 别名可能指向一个已禁用的站点，同样要报出真实原因
  const 别名禁用 = disabledSitePrefix(cfg, model);
  if (别名禁用) throw disabledSiteError(别名禁用, model);
  const viaAlias = splitPrefix(cfg, model);
  const 目标站点 = viaAlias ? viaAlias.site : null;
  const 目标模型 = viaAlias ? viaAlias.model : model;
  if (目标站点) {
    if (isExcluded(cfg, 目标站点, 目标模型)) {
      throw Object.assign(new Error(`模型 ${目标模型} 在 ${目标站点} 站点不可用：${explainExcluded(cfg, 目标站点, 目标模型)}`), { status: 404 });
    }
    return { site: 目标站点, model: 目标模型, requested: raw, fallback: await computeFallback(cfg, 目标站点, 目标模型) };
  }

  // 3) 显式路由表（用户刻意把某些模型钉到某个站点，例如为了走国际版）。
  //    只有在「目标站点拿到了真实的动态目录、且目录里明确没有这个模型」时才忽略该路由；
  //    内置清单（seed）本身不完整，不能用它否定路由表，否则会误判（把国际版能用但没列进
  //    清单的模型错误地打回国内版）。
  const route = cfg.modelRoutes?.[目标模型];
  if (route && cfg.sites?.[route]) {
    const routeCat = await getCatalog(cfg, route);
    const 目录可信 = String(routeCat.source || '').startsWith('upstream');
    if (目录可信 && !routeCat.models.has(目标模型)) {
      if (process.env.WB_ROUTE_DEBUG) {
        console.log(`[调试] 路由表把 ${目标模型} 钉到 ${route}，但该站点动态目录里没有它 → 忽略该路由，改为自动选站点`);
      }
    } else {
      if (isExcluded(cfg, route, 目标模型)) {
        throw Object.assign(new Error(`模型 ${目标模型} 在 ${route} 站点不可用：${explainExcluded(cfg, route, 目标模型)}`), { status: 404 });
      }
      // 备用站点：万一目标站点其实没有这个模型（内置清单不全，事先判断不出），
      // 上游会回 "service info not found"；或者目标站点网络抖动导致连接失败（504），
      // 届时据此自动降级重试一次。
      return {
        site: route,
        model: 目标模型,
        requested: raw,
        fallback: await computeFallback(cfg, route, 目标模型),
      };
    }
  }

  // 4) 目录匹配：多站点都有该模型时，优先选「还有可用账号」的，再选倍率最低的（未知倍率排最后）
  const hits = [];
  if (process.env.WB_ROUTE_DEBUG) console.log('[调试] 目标模型=' + 目标模型 + '　站点列表=' + sites.join(','));
  for (const s of sites) {
    if (isModelSiteBad(s, 目标模型)) continue;
    const cat = await getCatalog(cfg, s);
    const info = cat.models.get(目标模型);
    if (process.env.WB_ROUTE_DEBUG) console.log('[调试]   ' + s + ' 目录' + cat.models.size + '个(来源' + cat.source + ') 命中=' + (info ? '是' : '否') + (info ? ' 倍率=' + info.credits + '→' + parseMultiplier(info.credits) : ''));
    if (info) hits.push({ site: s, mult: parseMultiplier(info.credits), usable: 有可用账号(s), trusted: 目录可信(cat) });
  }
  if (process.env.WB_ROUTE_DEBUG) console.log('[调试] 命中集合=' + JSON.stringify(hits));
  {
    // 只用「动态目录确认」的站点：seed 命中不参与选站（否则会把请求送到谎报支持的站点）。
    // 一个可信命中都没有时，直接走第 5 步的默认站点兜底。
    const 可信命中 = hits.filter((h) => h.trusted);
    if (可信命中.length) {
      const 排序 = rankSiteCandidates(可信命中, cfg.defaultSite);
      if (process.env.WB_ROUTE_DEBUG) console.log('[调试] 排序后=' + JSON.stringify(排序) + ' → 选 ' + 排序[0].site);
      return { site: 排序[0].site, model: 目标模型, requested: raw };
    }
  }

  // 5) 兜底：默认站点。若该模型被全局剔除，直接报错而不是发一个注定失败的请求
  if (isExcluded(cfg, cfg.defaultSite, 目标模型)) {
    throw Object.assign(
      new Error(`模型 ${目标模型} 不可用：${explainExcluded(cfg, cfg.defaultSite, 目标模型)}（检查 config.json 的 allowModels / excludeModels）`),
      { status: 404 },
    );
  }

  // 5.5) 兜底之前先看一件事：这个模型在**别的站点**明确存在吗？
  //
  // 原实现会直接把它丢给 defaultSite，然后让上游回一个 400 —— 用户看到的是一条
  // 「reasoning effort not supported」之类的参数错误，完全看不出真正原因是
  // 「这个模型根本不在这个站」。这种静默降级是所有跨站模型踩坑的根因。
  //
  // 现在的行为分两种情况：
  //   - 别的站点（动态目录）确实有这个模型 → 直接路由过去，并打一条 warn 说明改派了；
  //   - 所有站点都没有 / 目录都不可信 → 保持原样交给 defaultSite 试一次
  //     （seed 清单本来就不完整，宁可试一次也别在本地直接判死）。
  {
    const 候选 = [];
    for (const s of sites) {
      if (s === cfg.defaultSite) continue;
      if (isModelSiteBad(s, 目标模型)) continue;
      let cat;
      try {
        cat = await getCatalog(cfg, s);
      } catch {
        continue;
      }
      if (cat.models.has(目标模型)) {
        候选.push({ site: s, mult: parseMultiplier(cat.models.get(目标模型).credits), usable: 有可用账号(s), trusted: 目录可信(cat) });
      }
    }
    const 可信 = 候选.filter((c) => c.trusted);
    if (可信.length) {
      const 选出 = rankSiteCandidates(可信, cfg.defaultSite)[0];
      warn(`模型 ${目标模型} 不在默认站点 ${cfg.defaultSite} 的目录里，但 ${选出.site} 确实提供它 → 直接路由过去（不再先撞一次 400）`);
      return { site: 选出.site, model: 目标模型, requested: raw, fallback: await computeFallback(cfg, 选出.site, 目标模型) };
    }
  }

  return { site: cfg.defaultSite, model: 目标模型, requested: raw };
}

/**
 * 合并所有站点目录，供 GET /v1/models 使用：
 *   - 每个裸模型 ID 输出一条（同名模型取倍率最低的站点），保证客户端（CCSM / Codex 等）
 *     拿到的是干净可用的名字
 *   - exposeSitePrefixed 为 true 时，额外输出 `站点/模型` 变体。
 *     为什么默认要开：裸 ID 只代表「某个站点」，客户端拿到它并不知道背后是哪一站，
 *     一旦那个站恰好不接受这个模型（参数不支持、账号等级不够），用户看到的是一条
 *     上游 400，根本分不清是名字写错还是路由错。带前缀的 ID 天生就能路由对。
 *     另外，**同名跨站模型**（如多个站都有 deepseek-v4-pro）必须把每个站都列出来，
 *     否则用户想指定「走便宜的那一站」时无从下手。
 */
export async function mergedModels(cfg) {
  const sites = siteKeys(cfg);
  const byId = new Map();
  for (const s of sites) {
    const cat = await getCatalog(cfg, s);
    for (const m of cat.models.values()) {
      const mult = parseMultiplier(m.credits);
      const cur = byId.get(m.id);
      if (!cur) {
        byId.set(m.id, { info: m, best: s, bestMult: mult, sites: [{ site: s, mult, info: m }] });
      } else {
        cur.sites.push({ site: s, mult, info: m });
        // 同倍率时优先默认站点
        if (mult < cur.bestMult || (mult === cur.bestMult && s === cfg.defaultSite)) {
          cur.best = s;
          cur.bestMult = mult;
        }
      }
    }
  }
  const out = [];
  for (const [id, v] of byId) {
    out.push({ id, site: v.best, info: v.info, mult: v.bestMult });
    if (!cfg.exposeSitePrefixed) continue;
    for (const alt of v.sites) {
      // 每个站点都输出一条带前缀的变体（含 best 本身）。
      // 只输出「非 best」的那些会让用户没法显式指定 best 站点 —— 而显式指定
      // 恰恰是排查「为什么这个模型跑在别的站」时唯一可靠的手段。
      out.push({
        id: `${alt.site}/${id}`,
        site: alt.site,
        info: alt.info || v.info,
        mult: alt.mult,
        aliasOf: id,
      });
    }
  }
  return out;
}
