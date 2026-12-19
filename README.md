# Novabot

> **独立 QQ Bot 桌面应用（v0.2.1）**：Python 后端 + 独立桌面窗口 / Web 面板，支持多账号隔离、长期记忆与摘要蒸馏、情绪驱动语音、原生多模态看图/听语音/看视频、严格隐私与权限分级，以及 **反重力（Antigravity）/ DSH / TRAE / OpenAI 兼容 API / Ollama** 多底座自由切换。

> 本仓库与发行包均为脱敏后的干净 **`0.2.1` 默认版本**：不含任何个人账号、聊天记录、人格卡、语音素材、API Key 或登录凭证。首次启动自动建库并弹出「首次设置与插件自动安装」引导，开箱即用。

---

## v0.2.1 核心亮点

- **平台原生多模态（图片 / 语音 / QQ 短视频 / 网页视频直看）**：
  - Antigravity 底座默认直接用原生多模态看图、听语音、看视频（轻量化场景与多模态默认升级为 **Gemini Helium**），不再依赖或自动拉起本地 Ollama / Whisper；同时在「本地模型与高级设置」折叠区完整保留本地模型入口（默认关闭）。
  - **仅唤醒后看视频**：QQ 短视频仅在被唤醒并确认回复后才读取，旁观/未唤醒消息绝不消耗观看调用。
  - **网页视频拉取直看（`novabot_watch_video`）**：支持 B 站 / YouTube / 抖音等网页视频及公开直链（自动定位内置 `ffmpeg` 合并 DASH 音画轨），仅在被唤醒且用户明确要求看视频或总结视频时拉取并交给模型原生观看画面与声音。
- **插件一键自动检测、安装、升级与双语容错**：
  - 内置三套最新脱敏插件：**反重力插件（v1.1.0，7 个 MCP 工具）**、**DSH 插件（v0.4.3）**、**TRAE 桥接与网关插件（v0.2.1）**。
  - 运行概览与帮助中心提供 **「⚡ 一键检测并安装/更新插件」**，自动识别本机已装客户端、比对版本号、安装或覆盖更新并保留已有令牌，随即自动探活连通最优主底座。
  - 若自动安装遇到权限或环境异常，弹出清晰且不被遮挡的 **中英文双语详细报错窗**（支持一键复制报错 + 一键转交 **AI 自动安装** 处理）。
- **全面重做美化界面与体验升级**：
  - 「运行概览」与「模型与联动」完全适配纯反重力独立主底座，动态展示真实链路拓扑（纯反重力模式下不再误报「等待 DSH 插件」）。
  - 桌面端开启全局文本自由选中复制（`text_select=True`），全站弹窗层级规范防遮挡、修复 6 套浅/深主题暗色对比度、记忆 T1/T3 层级显示、网络资源下载上限与任务监控、实时轮询去缓存与数十项前后端细节 Bug。

---

## 核心特性

- **多账号 QQ 接入与自定义网关协议（OneBot v11）**：支持 SnowLuma / NapCat / Lagrange / LLOneBot 及用户自定义网关协议，自动检测本机协议端并支持自动拉起；每个 QQ 号拥有完全独立的连接、参数、人格卡、记忆、表情库、语音参考音、文件沙箱与权限。
- **自然群聊与互动**：支持消息防抖合并、群聊 `@` / 唤醒词 / 唤醒窗口连续对话、自然拆条、戳一戳、贴表情回应、QQ 收藏表情双向同步与语义挑选。
- **长期记忆与后台蒸馏**：原话（海马体）、事实与阶段摘要（新皮层，T0 永久 / T1 短期 / T2 中期 / T3 长期）、人物画像与好感/熟悉度、情绪与基线、联想图、指代消解、L2 归一化余弦向量检索与安全记忆编辑。
- **人格卡、作息与主动私聊**：可视化编辑身份/背景/性格/说话方式/边界/示例、触发关键词、手写区与一周生活作息；模型实时情绪自动反馈到语气与 TTS 参考音选择。
- **情绪驱动语音（TTS）与网络资源分发**：支持 GPT-SoVITS / CosyVoice / OpenAI 兼容 / 自定义 HTTP；支持多引擎免 Key 搜索、图片/视频直发与大文件安全校验后台传输。
- **严格隐私隔离与权限分级**：默认跨群、跨私聊、跨账号严格隔离对话记忆，输出防泄露兜底；支持主人/管理员/自定义档位、工具 Hook 物理拦截、文件沙箱与统一审批中心。
- **多目录隔离与平滑升级**：多目录独立运行，端口自动顺延（`19100 → 19101`）绝不串库；支持网页备份恢复（含 Windows 延迟打开库安全替换）与 `--migrate-from` 在线迁移。
- **可选扩展模块（默认关闭）**：工作台（笔记 / 到点提醒 / 文档知识库）、安全文件传输、主动私聊、B 站自动互动、B 站直播伴侣、B 站翻唱。

---

## 快速开始（任选一种方式）

### 方式一：Windows 一键启动（推荐）

直接双击根目录的 **`启动Novabot.bat`**（或 `start.bat`）：
1. 自动优先查找本机 **Python 3.11–3.13**（缺失时自动尝试通过 `winget` 安装 Python 3.12）；
2. 自动创建独立虚拟环境 `.venv` 并安装全部核心依赖（PyPI 超时自动切换国内清华镜像）；
3. 自动初始化 `config/local.toml` 并弹出桌面窗口（支持全文自由选中复制；无 WebView2 或 Python 3.14+ 时自动以 Edge/Chrome 独立应用窗口打开）；
4. 首次打开点击顶部横幅或 **「帮助（`F1`）」→「⚡ 一键检测并安装/更新插件」**，填好主人 QQ 与账号即可开聊。

关闭直接关掉桌面窗口，或双击 **`停止Novabot.bat`**（仅停止当前目录实例，不会误杀其他版本）。

### 方式二：命令行启动（Windows / Linux / macOS）

```bash
python -m venv .venv

# Windows
.venv\Scripts\python.exe scripts/setup_env.py --interactive
.venv\Scripts\python.exe -m app.main

# Linux / macOS
.venv/bin/python scripts/setup_env.py --interactive
.venv/bin/python -m app.main
```

启动后访问：<http://127.0.0.1:19100>

### 方式三：交给大模型 / AI 工具一键自动安装

把根目录的 [`AGENT_INSTALL.md`](AGENT_INSTALL.md) 交给任意具备终端与文件工具的 AI 助手（Antigravity / Claude Code / Codex / Cursor / DSH Agent 等），或在应用内点击顶栏 **「帮助 → AI 一键自动安装」** 一键复制定制提示词即可全自动装好并验通。

---

## 内置底座插件（v0.2.1 已全面升级）

| 底座插件 | 版本 | 内置目录 | 用途 | 命令行一键安装 |
|---|---|---|---|---|
| **反重力插件** | `v1.1.0` | `antigravity-plugin/novabot/` | Antigravity 独立主底座 / 联动插件（7 个 MCP 工具：记忆、人物、人格、搜索、资源分发、**视频原生直看**） | `python scripts/setup_env.py --install-plugin antigravity` |
| **DSH 插件** | `v0.4.3` | `dsh-plugin/novabot/` | DSH 多 Agent 底座插件（工作区、会话、视觉桥接、权限联动与网络资源/视频接口） | `python scripts/setup_env.py --install-plugin dsh` |
| **TRAE 插件** | `v0.2.1` | `trae-plugin/` | TRAE 协议桥（9230）+ 代理网关（9231，MIT 协议，无个人凭证）+ DSH 启动器 | `python scripts/setup_env.py --install-plugin trae` |

> 通用 MCP 客户端（TRAE / CodeBuddy / Cursor 等）也可参考 [`mcp-config.example.json`](mcp-config.example.json) 接入 `python -m app.mcp_server`。

---

## 旧版本平滑升级

- **已装插件自动覆盖更新**：启动新版 Novabot 时，后台自动检测并覆盖升级本机已安装的旧版 DSH / 反重力 / TRAE 插件，保留已有令牌与配置。
- **网页一键备份与恢复**：在「系统与参数总表 → 备份恢复」导出 `.zip` 并在新版导入重启即可（自动保留 `pre-restore` 回滚快照）。
- **命令行在线迁移**：
  ```bash
  .venv\Scripts\python.exe scripts/setup_env.py --migrate-from "D:\旧版本Novabot目录"
  ```

---

## 开发与测试

```bash
pip install -e ".[dev]"
ruff check app tests desktop.py
pytest -q
```

---

## 安全与隐私说明

- 默认仅监听 `127.0.0.1`；开放局域网或公网访问前，请在「系统与参数总表 → 全局安全」设置**面板密码**与**平台令牌**（MCP 工具会自动凭 `X-Platform-Token` 鉴权，不再与面板密码冲突）。
- `config/local.toml`、`data/*.db`、日志、会话缓存与 `trae-plugin/trae-gateway/` 登录凭证均已加入 `.gitignore`，切勿提交至公开仓库。

## 文档导航

- 新设备安装索引：[`INSTALL.md`](INSTALL.md)
- AI 底座一键自动安装协议：[`AGENT_INSTALL.md`](AGENT_INSTALL.md)
- 反重力独立主底座与 DSH 协作架构：[`docs/antigravity-collab.md`](docs/antigravity-collab.md)
- 完整功能使用指南：[`使用指南.txt`](使用指南.txt)
- 通用 MCP 配置示例：[`mcp-config.example.json`](mcp-config.example.json)

## 开源许可

MIT License，详见 [`LICENSE`](LICENSE)。
