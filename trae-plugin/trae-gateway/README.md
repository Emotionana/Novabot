# WorkBuddy 网关 · workbuddy-gateway

**把 WorkBuddy / CodeBuddy（腾讯）和 Trae（字节）的账号额度，封装成本机上人人可用的 OpenAI + Anthropic 兼容 API。**

零依赖，`node server.mjs` 就能跑；只监听 `127.0.0.1`，凭证全部落到本目录内，不读任何客户端本地文件。

![Node](https://img.shields.io/badge/Node.js-%E2%89%A5%2018-3c873a)
![Dependencies](https://img.shields.io/badge/dependencies-0-brightgreen)
![Tests](https://img.shields.io/badge/tests-36%20passing-brightgreen)
![License](https://img.shields.io/badge/license-MIT-blue)

---

## 这东西解决什么问题

订阅制的 AI IDE（TraeWork / CodeBuddy / TRAE / Trae Code）把额度锁在自己的界面里：
你付了钱，但只能在那一个客户端里用 —— 想拿同一个额度去喂 Cursor、Cherry Studio、
Claude Code、Codex CLI、或者自己写的脚本，是没有官方出口的。

这个网关做的事就一件：**在本机起一个标准的 LLM API 端点，把你的账号额度挂上去。**
客户端以为自己在调 OpenAI 或 Anthropic，实际上请求被转成了上游 IDE 的私有协议，
回答再被翻译回来。全程不出本机，不需要 Docker、Redis、Python。

```
Cursor / Cherry Studio / Claude Code / Codex CLI / 自己的脚本
                          │  OpenAI 或 Anthropic 格式
                          ▼
              ┌───────────────────────┐
              │  workbuddy-gateway    │  127.0.0.1:8788
              │  路由 · 号池 · 压缩    │
              └───────────┬───────────┘
                          │  各站点私有协议（SSE）
        ┌─────────────────┼─────────────────┬──────────────┐
        ▼                 ▼                 ▼              ▼
  CodeBuddy 国内版   CodeBuddy 国际版   WorkBuddy 国际   Trae Code / Work
  copilot.tencent    codebuddy.ai      workbuddy.ai    trae.cn（字节）
```

## 功能特性

### 协议兼容层

| 能力 | 说明 |
|---|---|
| **OpenAI Chat Completions** | `POST /v1/chat/completions`，流式 + 非流式，完整工具调用（function calling） |
| **OpenAI Responses API** | `POST /v1/responses`，给只认 `wire_api: responses` 的 Codex CLI / 桌面端用，双向协议转换 |
| **Anthropic Messages** | `POST /v1/messages` 与 `/v1/messages/count_tokens`，Claude Code 直接可用 |
| **模型目录** | `GET /v1/models`，合并各站点实时目录 + 兜底清单，带 `context_window` 与积分倍率 |
| **自动协议嗅探** | 同一端口同时服务三种协议，客户端填哪个 base URL 都能用 |

### 账号与路由

| 能力 | 说明 |
|---|---|
| **五个站点开箱可用** | CodeBuddy 国内版 / 国际版、WorkBuddy 国际版、Trae Code、Trae Work，可单独启停 |
| **账号池** | 同一站点挂多个账号；额度耗尽、401、限流时自动换号（单请求最多尝试 3 个） |
| **跨站兜底** | 本站号全部耗尽、而备用站也有同名模型时自动切换过去 |
| **会话粘性** | 同一段对话尽量固定在同一账号上，避免多账号上下文割裂 |
| **模型路由** | 显式 `站点/模型` 前缀 → 别名 → 自定义 `modelRoutes` → 目录匹配（优先便宜的）→ 默认站点，五级优先级 |
| **模型过滤** | `allowModels` / `excludeModels` 支持 `*` 通配，站点级也能各配一份 |

### 稳定性

| 能力 | 说明 |
|---|---|
| **上下文压缩** | 输入超模型上限时按比例裁剪历史（保留最近 4 条 + system），客户端不再收到裸的 `prompt is too long` |
| **虚高上下文校正** | 上游宣称的 `context_window` 明显高于实测值时自动按实测覆盖，避免每轮先撞一次 400 |
| **分段超时** | 首字节 90s、流中空闲 300s、元数据接口 30s，三种独立超时（挂起不再永久卡死） |
| **连接级重试** | 国际版实测约 17% 连接抖动，失败按 400ms / 1000ms 退避重试 |
| **上游劣化告警** | 滑动窗口统计失败率，劣化时在控制台与日志里点名是哪个站点 |
| **凭证保活** | 后台定时刷新 refresh_token，号池里的账号不会自然过期掉线 |
| **客户端断开即中止** | 客户端关掉窗口，上游请求立刻取消，不白烧额度 |

### 与上游博弈的细节

上游会对「非官方客户端」做识别。网关内置三层处理，全部可在配置里关掉：

| 处理 | 开关 | 做什么 |
|---|---|---|
| 剥离客户端指纹 | `stripClientFingerprint` | 上游按**字面片段**拉黑 Claude Code 等客户端的开场白，命中即 400 `Illegal API invocation from an unapproved channel`。这里把指纹句剥离并用默认提示词兜底，指令本身不动 |
| 改写被拉黑片段 | `rewriteBannedPhrases` | 只调词序（同义、字数不变）即可通过，客户端原本的指令与能力完整保留 |
| 请求体归一 | 无（始终开启） | 强制流式、首条补 system、`developer` → `system`、`tool_choice` 对象压成字符串、坏 tools 元素修正 |

### 控制台与管理

一个页面搞定日常运维：**状态总览、站点启停、模型切换、号池管理（登录/禁用/删除/额度到期）、
实时日志、用量曲线、端点自检、一键停服**。

| 能力 | 说明 |
|---|---|
| **网页控制台** | `http://127.0.0.1:8788/console`，无需额外前端构建 |
| **账号登录** | 内置 OAuth 设备授权流程，控制台里点一下、浏览器里授权即可入池 |
| **用量统计** | 按天 / 站点 / 模型统计调用数、token（含 prompt 缓存命中）、credit 消耗 |
| **余额采样** | 定时采样各账号余额，14 天到期窗口内优先用「最早过期」的号，避免额度作废 |
| **签到 / 成长任务** | 可选的定时签到、任务进度上报模块，默认按配置开关 |
| **全号编排** | 面板动作可对所有账号批量执行，而不是只作用于当前选中的一个 |

### 安全设计

服务只绑 `127.0.0.1`，所以威胁模型不是「远程攻击」，而是**你浏览器里的任意网页**和**本机上的其他进程**：

| 防护 | 做法 |
|---|---|
| **API Key 鉴权** | `config.json` 的 `apiKey`，支持数组（一次给多个客户端发不同 key）；响应与日志里只出现掩码 |
| **控制台来源校验** | `/console` 与控制台 API 只接受本机 `Origin`（空 / 回环），跨站请求 403 |
| **DNS rebinding 防护** | 校验 `Host`，非回环 Host 直接拒 |
| **点击劫持防护** | 控制台响应带 `X-Frame-Options: DENY` 与 `frame-ancestors 'none'` |
| **模型目录默认要鉴权** | `modelsRequireKey` 默认 `true` —— 模型清单会暴露「这台机器有几个站、什么模型、谁更便宜」 |
| **限流（纵深防御）** | 滑窗 10s / 600 次；重端点 `/console/api/probe` 单独 3 次。挡的是客户端失控重试，不是远程攻击 |
| **凭证隔离** | 配置、凭证、日志一律限定在本项目目录内，不读写目录外文件；`.gitignore` 覆盖所有凭证文件 |

## 快速开始

**要求**：Node.js ≥ 18（无 npm install，无原生依赖，无 node_modules）

```bash
git clone https://github.com/zhouzhicheng2573-dot/workbuddy-gateway.git
cd workbuddy-gateway

cp config.example.json config.json
#   编辑 config.json，把 apiKey 改成你自己的串（仅本机使用，随便一串即可）

node server.mjs
#   → http://127.0.0.1:8788
```

1. 浏览器打开 <http://127.0.0.1:8788/console>
2. 在「账号登录」里选站点 → 点登录 → 浏览器里完成授权 → 账号自动入池
3. 客户端按下面这张表填：

| 客户端 | Base URL | 协议 |
|---|---|---|
| Cursor / Cherry Studio / 任意 OpenAI 兼容客户端 | `http://127.0.0.1:8788/v1` | OpenAI |
| Claude Code / 任意 Anthropic 兼容客户端 | `http://127.0.0.1:8788` | Anthropic |
| Codex CLI（`wire_api = "responses"`） | `http://127.0.0.1:8788/v1` | Responses |
| 自己的脚本 | `http://127.0.0.1:8788/v1` | 任选 |

**API Key** 填 `config.json` 里的 `apiKey`；**模型** 填 `/v1/models` 返回的任意 ID
（也可写 `站点/模型` 显式指定站点，例如 `traecode/glm-5.2`）。

## 接口一览

| 方法 | 路径 | 鉴权 | 说明 |
|---|---|---|---|
| GET | `/` | 否 | 服务信息（不含任何密钥 / 站点细节） |
| GET | `/health` `/healthz` | 否 | 存活探针（外壳程序每秒探一次，不占配额的） |
| GET | `/v1/models` | 默认要 | 模型目录（`modelsRequireKey`） |
| POST | `/v1/chat/completions` | 是 | OpenAI Chat（流式 / 非流式 + 工具调用） |
| POST | `/v1/responses` | 是 | OpenAI Responses（Codex） |
| POST | `/v1/messages` | 是 | Anthropic Messages |
| POST | `/v1/messages/count_tokens` | 是 | Anthropic token 估算 |
| GET | `/status` | 是 | 站点、号池、用量的机器可读快照 |
| GET | `/console` | 本机来源 | 网页控制台 |
| * | `/console/api/*` | 会话 token / apiKey | 控制台后端 |

## 配置要点

`config.json` 由 `config.example.json` 拷贝而来，关键项：

```jsonc
{
  "host": "127.0.0.1",        // 只给本机用；改成 0.0.0.0 前请先确认内网可信
  "port": 8788,
  "apiKey": "sk-wb-xxxx",     // 字符串或字符串数组
  "defaultSite": "cn-cli",
  "defaultModel": "deepseek-v4-pro",
  "modelsRequireKey": true,   // /v1/models 是否要求鉴权
  "sites": { "cn-cli": { "enabled": true }, ... },
  "pool": {
    "maxAccountsPerRequest": 3,   // 单请求最多试几个账号
    "switchSiteOnExhausted": true // 本站耗尽时降级到备用站
  },
  "context": { "enabled": true, "reserveForOutput": 4096, "minKeepMessages": 4 },
  "timeouts": { "headerMs": 90000, "idleMs": 300000, "metaMs": 30000 },
  "rateLimit": { "enabled": true, "windowMs": 10000, "max": 600, "probeMax": 3 }
}
```

配置写错不会让服务起不来：加载时逐项校验并自动修复，修复项会在启动日志与控制台里列出来。

## 目录结构

```
server.mjs              HTTP 服务、路由分发、鉴权、限流、CORS/来源校验
config.example.json     配置模板
src/
  config.mjs            配置加载 + 校验自修复；所有路径限定在本项目目录内
  router.mjs            模型名 → 站点/模型 的五级路由
  upstream.mjs          CodeBuddy/WorkBuddy 上游客户端：请求体归一、SSE、模型与额度
  openai.mjs            /v1/chat/completions 与 /v1/models
  responses.mjs         /v1/responses（Codex）协议转换
  anthropic.mjs         /v1/messages 与 count_tokens；Trae 的 Claude 型模型
  trae.mjs              Trae Code 通道（chat_v3 私有协议）
  trae-openai.mjs       Trae 帧 → OpenAI 帧
  auth.mjs              多站点凭证管理
  pool.mjs              账号池：选号、换号、冷却、禁用、额度到期倾斜
  sticky.mjs            会话粘性
  compress.mjs          上下文压缩 / 裁剪
  ratelimit.mjs         滑动窗口限流
  usage.mjs             用量统计
  log.mjs               内存环形日志 + 掩码
  device-login.mjs      OAuth 设备授权
  console-api.mjs       控制台后端 API
  keepalive.mjs         refresh_token 保活
  healthwatch.mjs       上游劣化滑窗告警
  panel*.mjs            签到 / 成长任务 / 全号编排
  autotask.mjs          自动任务推进
  report.mjs            对话活跃上报
console/index.html      网页控制台（单文件，无构建）
test/                   36 个测试：协议转换、配置自修复、服务安全
docs/                   部署 / 客户端接入 / 排障 / 模型与额度
```

## 测试

```bash
npm test
```

36 个用例，三个方向：

- `test/protocol.test.mjs` — 请求体归一（stream 强制、system 补齐、stripFields、tool_choice 归一）、
  流帧分类与聚合（含工具调用分片合并、错误帧不返回半截内容）
- `test/config.test.mjs` — 默认值不变量（只监听回环、模型目录要鉴权）、坏配置自修复
- `test/server.test.mjs` — 起真实子进程做黑盒：存活探针、鉴权门、模型目录默认策略、
  控制台来源校验与 DNS rebinding 防护

## 已知边界

- **仅本机**：默认只监听 `127.0.0.1`。要给局域网用，自己改 `host` 并务必保留 `apiKey`。
- **上游协议会变**：各站点的私有协议随时可能调整，站点适配层是唯一会随之失修的模块。
- **额度归账号所有**：网关不绕过任何计费，用的就是你账号里的额度。

## 致谢

本项目建立在 [yuan240324/workbuddy-openai-proxy](https://github.com/yuan240324/workbuddy-openai-proxy)
之上（MIT）：协议转换、号池、上下文压缩、控制台、安全设计等基础来自它。
本仓库在其上做了扩展：额外接入 Trae Code / Trae Work 两个通道、会话粘性、凭证保活、
上游劣化告警、全号编排与签到模块、以及按 v1.5 行为重写的测试套件。

## 许可证

[MIT](LICENSE)。上游版权归 yuan240324，扩展部分版权归 墨鱼 / zhouzhicheng2573-dot。

仅供个人学习与自用。请遵守你所使用服务的用户协议，账号风险自负。