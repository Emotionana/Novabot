# Novabot

> **独立 QQ Bot 桌面应用（v0.2.0）**：Python 后端 + 独立桌面窗口 / Web 面板，支持多账号隔离、长期记忆与摘要蒸馏、情绪驱动语音、严格隐私与权限分级，以及 **DSH / 反重力 (Antigravity) / TRAE / OpenAI 兼容 API / Ollama** 多底座自由切换。

> 本仓库 / 发行包为干净的 **`0.2.0` 默认版本**：不含任何个人账号、聊天记录、人格卡、语音素材、API Key 或登录凭证。首次启动会自动建库并弹出「首次设置与安装辅助」向导，按引导选择底座即可开箱使用。

---

## 核心特性

- **多账号 QQ 接入与自定义网关协议（OneBot v11）**：支持 SnowLuma / NapCat / Lagrange / LLOneBot 及**用户自定义网关协议**（可配置 array/CQ 码格式、群名片路径、Header/Query 鉴权、附加请求头与正/反向 WS），自动检测本机已有协议端并支持自动拉起；每个 QQ 号拥有完全独立的连接、参数、人格卡、记忆、表情库、语音参考音、文件沙箱与权限。
- **自然群聊与互动**：支持消息防抖合并、群聊 `@` / 唤醒词 / 唤醒窗口连续对话、自然拆条、戳一戳、贴表情回应、QQ 收藏表情双向同步与语义挑选。
- **长期记忆与后台蒸馏**：原话（海马体）、事实与阶段摘要（新皮层）、人物画像与好感/熟悉度、情绪与基线、联想图、指代消解、向量检索与安全记忆编辑。
- **人格卡、作息与主动私聊**：可视化编辑身份/背景/性格/说话方式/边界/示例、触发关键词、手写区与一周生活作息；模型返回的实时情绪会自动反馈到后续对话语气与 TTS 参考音选择。
- **情绪驱动语音（TTS）与多模态媒体**：支持 GPT-SoVITS / CosyVoice / OpenAI 兼容 / 自定义 HTTP；支持图片/表情视觉识别、本地 Whisper 语音转写与视频抽帧理解。
- **严格隐私隔离与权限分级**：默认跨群、跨私聊、跨账号严格隔离对话记忆，输出防泄露兜底；支持主人/管理员/自定义档位、工具 Hook 物理拦截、文件沙箱与统一审批中心。
- **可插拔多底座 & 内置三套插件**：原生支持 **DSH 底座**、**反重力（Antigravity）独立底座**、**TRAE 桥接底座**、OpenAI 兼容 API（DeepSeek / 硅基流动 / OpenRouter 等）及本地 Ollama，并支持三场景路由与故障转移。
- **新设备零门槛安装辅助 & 帮助中心**：内置环境自检、缺失组件一键补装、初次询问底座并一键安装对应插件、全模块指引帮助窗（快捷键 `F1`）以及 **AI 一键自动安装协议**。
- **多目录隔离、插件自动更新与平滑升级**：同一台电脑可同时运行多个目录的 Novabot，端口自动顺延（`19100 → 19101`）绝不串库；启动新版时自动覆盖更新本机已安装的旧版底座插件（保留令牌），支持网页备份恢复与 `--migrate-from` 在线迁移旧版数据。
- **可选扩展模块（默认关闭）**：工作台（笔记 / 到点提醒 / 文档知识库）、安全文件传输、主动私聊、B 站自动互动、B 站直播伴侣、B 站翻唱。

---

## 快速开始（任选一种方式）

### 方式一：Windows 一键启动（最简单，推荐）

直接双击根目录的 **`启动Novabot.bat`**（或 `start.bat`）：
1. 自动优先查找本机 **Python 3.11–3.13**（若未安装会自动尝试 `winget` 安装 Python 3.12）；
2. 自动创建独立虚拟环境 `.venv` 并安装全部核心依赖（PyPI 超时自动切换国内清华镜像）；
3. 自动初始化 `config/local.toml` 并弹出桌面窗口（无 WebView2 或 Python 3.14+ 时自动以 Edge/Chrome 独立应用窗口打开）；
4. 首次打开自动弹出 **「首次设置与安装辅助」**：
   - 先询问你选择 **DSH 底座** 还是 **反重力底座**（也可选 TRAE 或普通 API）；
   - 如果所选底座插件尚未安装，直接弹窗询问并支持 **一键安装插件**；
   - 填入主人 QQ，随后按顶栏 **「帮助（`F1`）」→「新设备安装索引」** 完成账号接入与人格卡即可使用。

关闭直接关掉桌面窗口，或双击 **`停止Novabot.bat`**（仅停止当前目录实例，不会误杀其他版本）。

### 方式二：命令行交互式安装辅助（Windows / Linux / macOS）

```bash
python -m venv .venv

# Windows
.venv\Scripts\python.exe scripts/setup_env.py --interactive
.venv\Scripts\python.exe -m app.main

# Linux / macOS
.venv/bin/python scripts/setup_env.py --interactive
.venv/bin/python -m app.main
```

启动后在浏览器访问：<http://127.0.0.1:19100>

### 方式三：交给大模型 / AI 工具一键自动安装

把根目录的 [`AGENT_INSTALL.md`](AGENT_INSTALL.md) 交给任意具备终端/文件工具的 AI 助手（Antigravity / Claude Code / Codex / Cursor / DSH Agent 等），或在应用内点击顶栏 **「帮助 → AI 一键自动安装」** 一键复制定制提示词，AI 会自动完成环境补装、询问你的底座选择、一键装插件并验证服务连通。

---

## 内置底座插件（开箱即用）

发行包已内置三套脱敏插件，可在首次设置向导、帮助中心或命令行一键安装：

| 底座插件 | 内置目录 | 用途 | 命令行一键安装 |
|---|---|---|---|
| **DSH 插件** | `dsh-plugin/novabot/` | 将 DSH 接入为默认多 Agent 主底座（含工作区、会话与视觉桥接） | `python scripts/setup_env.py --install-plugin dsh` |
| **反重力插件** | `antigravity-plugin/novabot/` | Antigravity 独立主底座 / 联动插件（含 6 个记忆、人物、人格、联网资源 MCP 工具与规则） | `python scripts/setup_env.py --install-plugin antigravity` |
| **TRAE 插件** | `trae-plugin/` | TRAE 协议桥（9230）+ 代理网关（9231，MIT 协议，不含任何个人凭证）+ DSH 自动启动器 | `python scripts/setup_env.py --install-plugin trae` |

> 通用 MCP 客户端（TRAE / CodeBuddy / Cursor 等）也可以直接参考 [`mcp-config.example.json`](mcp-config.example.json) 接入 `python -m app.mcp_server`。

---

## 旧版本平滑升级（自动更新插件 + 保留全部数据）

- **已装插件自动覆盖更新**：下载并启动新版 Novabot 时，后台会自动检测本机曾安装过的 DSH / 反重力 / TRAE 插件（含失效联接或旧目录），无缝覆盖替换为当前新版并保留原有令牌。
- **多目录防串号**：不同目录的 Novabot 按路径隔离，旧版开着时新版自动顺延空闲端口（`19100 → 19101`），绝不串库或误杀旧进程。

- **网页一键迁移（推荐）**：在旧版「系统与参数总表 → 备份恢复」导出备份 `.zip`，在新版导入后重启即可（替换前会自动保留 `pre-restore` 回滚备份）。
- **命令行在线迁移**：
  ```bash
  .venv\Scripts\python.exe scripts/setup_env.py --migrate-from "D:\旧版本Novabot目录"
  ```
  使用 SQLite 在线热备份拷贝数据库，并同步迁移 `personas`、`stickers`、`permissions`、`modules`、`voice`、`files`、`media` 与 `config/local.toml`，不破坏旧目录。

---

## 目录结构

```text
app/                 应用核心（FastAPI 后端 + Web 面板）
├── gateway/         OneBot v11 多账号接入与桥接
├── core/            对话主流程、防抖合并、唤醒筛、拆条与计费
├── memory/          长期记忆、蒸馏摘要、画像、情绪、联想图与向量检索
├── persona/         人格卡、触发关键词、手写区与动态状态
├── adapters/        LLM / Agent 底座 / TTS 语音适配
├── bilibili/        B 站自动互动模块（默认关闭）
├── bililive/        B 站直播伴侣模块（默认关闭）
├── web/             Web API、帮助中心与静态前端
└── tools/           内置工具、笔记、提醒与资源下载
antigravity-plugin/  反重力（Antigravity）插件与一键安装脚本
dsh-plugin/          DSH 底座插件（dsh-novabot）
trae-plugin/         TRAE 协议桥、网关与 DSH 启动器（干净无凭证）
config/              默认预设（local.toml 首次自动初始化，不进版本库）
data/                运行时数据（仅内置 data/dict/ 情绪词典）
docs/                联动与协作架构说明
scripts/             新设备环境自检、插件安装、数据迁移与运维脚本
tests/               自动化测试套件（620+ 用例）
```

---

## 开发与测试

```bash
pip install -e ".[dev]"
ruff check app tests scripts
pytest -q
```

---

## 安全与隐私说明

- 默认仅监听 `127.0.0.1`；开放局域网或公网访问前，请务必在「设置 → 安全」中开启**面板密码**与**平台令牌**。
- `config/local.toml`、`data/*.db`、日志与 `trae-plugin/trae-gateway/` 登录凭证均已加入 `.gitignore`，切勿提交到公开仓库。

## 文档导航

- 新设备安装索引：[`INSTALL.md`](INSTALL.md)
- AI 底座一键自动安装协议：[`AGENT_INSTALL.md`](AGENT_INSTALL.md)
- DSH × 反重力协作架构：[`docs/antigravity-collab.md`](docs/antigravity-collab.md)
- 完整功能使用指南：[`使用指南.txt`](使用指南.txt)
- 通用 MCP 配置示例：[`mcp-config.example.json`](mcp-config.example.json)
- 应用内帮助窗口：启动后点击顶栏 **`帮助`** 按钮或按 **`F1`**

## 开源许可

MIT License，详见 [`LICENSE`](LICENSE)。
