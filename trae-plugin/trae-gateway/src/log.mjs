// 极简日志：统一时间戳，并在内存里保留最近 N 条，供控制台实时查看。
//
// 时间戳一律用【本地时间】。原先用的 toISOString() 返回的是 UTC，
// 在东八区会让日志比系统时间慢 8 小时，控制台上看起来像坏了一样。
// 需要机器可读的绝对时间请另外用 ISO 字符串，不要复用这个格式化函数。
import fs from 'node:fs';
import path from 'node:path';
import { recordUpstreamSample, formatAlert } from './healthwatch.mjs';

const pad = (n) => String(n).padStart(2, '0');

/** 本地时间格式化：YYYY-MM-DD HH:mm:ss。d 省略时取当前时间。 */
export function stamp(d = new Date()) {
  return (
    `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}` +
    ` ${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}`
  );
}

const ts = () => stamp();

const BUFFER_MAX = 500;
const buffer = []; // { seq, time, level, text }

// ── 按天落盘的运行日志 ────────────────────────────────────────
//
// 为什么要在 Node 侧自己写一份：网关原来的 stdout 被 App 层重定向成单个
// server.log，跑十几天就 1.8MB 并且一直增长，想查「昨天那次报错」得在整个
// 文件里翻。这里按 logs/YYYY-MM-DD.log 切分，每天一个文件，跨天自动换。
//
// 只保留最近 N 天（默认 7），启动时和每次换天时清一次，避免无限堆积。
// 写盘失败绝不抛异常——日志系统自己把主流程搞挂是最蠢的事。
const LOG_DIR = process.env.WB_LOG_DIR || '';
const LOG_KEEP_DAYS = Number(process.env.WB_LOG_KEEP_DAYS) || 7;
let 当前日志日 = '';
let 日志流 = null;
let 日志目录已确认 = false;

// LOG_DIR 是常量，另用一组可变状态承载 configureFileLogging 的结果
let 动态目录 = '';
let 动态保留 = LOG_KEEP_DAYS;
function 设置目录(dir, keepDays) {
  动态目录 = String(dir);
  动态保留 = Number(keepDays) > 0 ? Number(keepDays) : LOG_KEEP_DAYS;
  日志目录已确认 = false;
  当前日志日 = '';
  if (日志流) { try { 日志流.end(); } catch { /* ignore */ } 日志流 = null; }
}

/** 当前生效的日志目录（没有就是空串，表示不落盘）。 */
function 生效目录() {
  return 动态目录 || LOG_DIR;
}

/** 初始化日志目录（第一次调用时）。 */
function ensureLogDir() {
  const dir = 生效目录();
  if (日志目录已确认) return Boolean(dir);
  日志目录已确认 = true;
  if (!dir) return false;
  try {
    fs.mkdirSync(dir, { recursive: true });
    return true;
  } catch {
    return false;
  }
}

/** 清理超过保留天数的旧日志。 */
function pruneLogs() {
  if (!ensureLogDir()) return;
  try {
    const files = fs.readdirSync(生效目录()).filter((f) => /^\d{4}-\d{2}-\d{2}\.log$/.test(f)).sort();
    const keep = 动态保留 || LOG_KEEP_DAYS;
    const cut = files.slice(0, Math.max(0, files.length - keep));
    for (const f of cut) {
      try { fs.unlinkSync(path.join(生效目录(), f)); } catch { /* 单个删不掉不影响 */ }
    }
  } catch { /* 目录读不了就算了 */ }
}

/** 取今天该写的日志文件路径。 */
function logFileFor(d = new Date()) {
  return path.join(生效目录(), `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}.log`);
}

/** 把一行写进当日日志文件；跨天自动切文件。 */
function writeToFile(line) {
  if (!ensureLogDir()) return;
  const today = `${new Date().getFullYear()}-${pad(new Date().getMonth() + 1)}-${pad(new Date().getDate())}`;
  try {
    if (today !== 当前日志日) {
      // 换天：关掉旧流、开新流、顺手清理过期文件
      if (日志流) { try { 日志流.end(); } catch { /* ignore */ } 日志流 = null; }
      当前日志日 = today;
      日志流 = fs.createWriteStream(logFileFor(), { flags: 'a' });
      日志流.on('error', () => { 日志流 = null; }); // 写不进去就静默放弃，别崩
      pruneLogs();
    }
    if (日志流) 日志流.write(line + '\n');
  } catch {
    /* 落盘失败不影响主流程 */
  }
}

/** 让外部（server.mjs）告诉日志模块把文件写到哪。 */
export function configureFileLogging(dir, { keepDays = 7 } = {}) {
  if (!dir) return;
  // 用变量而非 const，方便运行期切换（测试用）
  try {
    // eslint-disable-next-line no-global-assign
    日志目录已确认 = false;
    // 这里用可写副本的技巧：把 dir 存到一个模块级变量里
    设置目录(dir, keepDays);
  } catch { /* ignore */ }
}

function push(level, text) {
  buffer.push({ seq: buffer.length ? buffer[buffer.length - 1].seq + 1 : 1, time: ts(), level, text });
  if (buffer.length > BUFFER_MAX) buffer.splice(0, buffer.length - BUFFER_MAX);
  writeToFile(`[${ts()}] ${level === 'req' ? '' : level.toUpperCase() + ' '}${text}`);
}

function fmt(args) {
  return args
    .map((a) => {
      if (typeof a === 'string') return a;
      if (a instanceof Error) return a.stack || a.message;
      try {
        return JSON.stringify(a);
      } catch {
        return String(a);
      }
    })
    .join(' ');
}

// ── stdout 闸门 ──────────────────────────────────────────────
// App 层把 Node 的 stdout 重定向进单个 server.log，那个文件没有任何轮转能力
// （跑几天就 2MB 且一直长，WARN 刷屏全堆在里面）。业务日志已经由 writeToFile
// 按天落到 logs/YYYY-MM-DD.log，stdout 这一份纯属重复且不可控，所以默认关掉。
//   WB_STDOUT=1  打开（前台调试用）
//   WB_STDOUT=0  关闭（默认，App 常驻）
// 进程崩溃栈由 server.mjs 的 uncaughtException 处理器单独处理，不受这里影响。
const STDOUT_ENABLED = !/^(0|false|off|no)$/i.test(String(process.env.WB_STDOUT ?? '0'));
function emit(...parts) {
  if (!STDOUT_ENABLED) return;
  try {
    console.log(...parts);
  } catch {
    /* stdout 断了也不影响主流程 */
  }
}

/** 是否把日志同时打到 stdout（前台调试时才需要）。 */
export function stdoutEnabled() {
  return STDOUT_ENABLED;
}

export function log(...args) {
  const text = fmt(args);
  emit(`[${ts()}]`, ...args);
  push('info', text);
}

export function warn(...args) {
  const text = fmt(args);
  emit(`[${ts()}] WARN`, ...args);
  push('warn', text);
}

export function error(...args) {
  const text = fmt(args);
  emit(`[${ts()}] ERROR`, ...args);
  push('error', text);
}

// 单行请求日志：模型 / 模式 / 状态 / 耗时 / 首字节
export function requestLog(fields) {
  const parts = Object.entries(fields)
    .filter(([, v]) => v !== undefined && v !== null && v !== '')
    .map(([k, v]) => `${k}=${v}`);
  const text = parts.join(' ');
  emit(`[${ts()}] ${text}`);
  push(fields.status && fields.status >= 400 ? 'warn' : 'req', text);

  // ── 上游劣化滑窗告警 ────────────────────────────────────────
  // 只看带 site 的请求日志（即真正打到上游的那些）。
  // 为什么要挂在这儿：所有协议入口最后都会走 requestLog，
  // 在这一层收集 ttfb/status 是唯一能做到「一处覆盖三个协议」的地方。
  //
  // 触发条件：5 分钟窗内 ttfb>=8s 占比 >= 30%，或 5xx 占比 >= 10%。
  // 这类故障的特征是「全 200 但每个请求几十秒」——不告警就完全看不见。
  const 站点 = fields.site;
  if (站点) {
    // 流式取 ttfb_ms，非流式没有 ttfb 就用总耗时近似
    const t = Number(fields.ttfb_ms);
    const 耗时 = Number.isFinite(t) && t >= 0 ? t : Number(fields.ms) || 0;
    try {
      const alert = recordUpstreamSample(站点, {
        ttfb: 耗时,
        status: fields.status,
        // model 是自动降级的粒度依据：只按 site 摘会误伤同站的好模型
        model: fields.model,
      });
      if (alert) {
        warn(formatAlert(alert));
        // 自动降级。为什么用动态 import：router.mjs 会 import 本文件的 warn，
        // 静态 import 就是一个循环依赖，ESM 初始化顺序会变得脆弱（很容易出现
        // 「Cannot access X before initialization」—— 今天刚在 Trae 目录那里踩过一次）。
        // 动态 import 把这个边只在真正需要时才建立。
        if (alert.degrade?.degraded && alert.model) {
          import('./router.mjs').then((m) => {
            if (typeof m.markModelSiteBad === 'function') {
              m.markModelSiteBad(alert.site, alert.model);
            }
          }).catch(() => { /* 降级失败不影响主流程 */ });
        }
      }
    } catch {
      /* 监控自身绝不能影响主流程 */
    }
  }
}

/** 取最近的日志（seq 之后的），供 /console/logs 长轮询。 */
export function recentLogs(afterSeq = 0) {
  const list = buffer.filter((l) => l.seq > afterSeq);
  return { lastSeq: buffer.length ? buffer[buffer.length - 1].seq : 0, list };
}
