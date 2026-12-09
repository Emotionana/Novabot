# Novabot

一个跑在自己电脑上的 QQ 机器人：Python 后端 + Web 面板，支持多账号、长期记忆、人格卡和可插拔模型。

> 这是干净的 `0.2.0` 默认发行版：不包含任何账号、聊天记录、人格卡、语音素材、表情包、API Key 或本机配置。
> 第一次启动会自动创建空数据库并保留全部原始默认预设，按「首次设置」向导填入自己的信息即可使用。

## 功能

- **QQ 接入**：OneBot v11（SnowLuma / NapCat / Lagrange / LLOneBot 等），支持连接插件自动拉起
- **多账号隔离**：每个号独立连接、参数、人格、记忆、表情包、文件沙箱、语音参考音与权限
- **长期记忆**：原话、事实、摘要、人物画像、情绪、联想图、指代消解、向量检索与记忆编辑
- **人格卡**：身份 / 背景 / 性格 / 说话方式 / 边界 / 示例，支持触发关键词、手写区、头像与动态状态
- **生活模块**：模拟作息与当前活动注入聊天，支持自定义作息日程、安静时段与频率
- **可插拔模型**：OpenAI 兼容接口、本地 Ollama、假模型；支持 DSH Agent / 多平台桥接与反重力联动
- **媒体与表情包**：图片/视频/语音条本地识别、QQ 收藏表情同步、自动打标与语义挑选
- **语音**：GPT-SoVITS / CosyVoice / OpenAI 兼容 / 自定义 HTTP，支持按情绪/长度自动选参考音与多种输出模式
- **工作台与工具**：笔记、提醒、文档知识库问答、文件传输沙箱与审批、自然语言动作
- **扩展模块**（默认关闭）：主动私聊、AI 秘书工具、B 站模块、B 站直播模块、B 站翻唱
- **对外接口与内置插件**：DSH 插件（`dsh-plugin/novabot`）、反重力插件（`antigravity-plugin/novabot`）、TRAE 桥接插件（`trae-plugin`）、MCP（`app.mcp_server`）、HTTP 平台接口；首次设置向导支持选择底座并在缺失时一键安装插件
- **安全与隐私**：默认只监听 `127.0.0.1`，支持面板密码、CSRF/Host 校验、一键备份恢复与隐私边界隔离

## 环境要求

- Python 3.11+
- Windows / Linux / macOS；桌面窗口目前仅 Windows（需要 WebView2）
- SQLite（Python 自带，建议启用 FTS5）

## 快速开始

```bash
python -m venv .venv

# Windows
.venv\Scripts\activate
# Linux / macOS
source .venv/bin/activate

pip install -e .
# 跑测试再装：pip install -e ".[dev]"
```

复制一份本地配置（`local.toml` 不会进版本库）：

```bash
# Windows
copy config\default.toml config\local.toml
# Linux / macOS
cp config/default.toml config/local.toml
```

在 `config/local.toml` 里至少配一个模型：

```toml
[llm]
default = "deepseek"

[llm.deepseek]
type = "openai_compat"
base_url = "https://api.deepseek.com"
api_key = "sk-..."
model = "deepseek-chat"
```

不想先花 API 费用，可以先用假模型把界面跑起来：

```toml
[llm]
default = "mock"

[llm.mock]
type = "mock"
```

启动：

```bash
python -m app.main
# 或
python -m uvicorn app.main:app --host 127.0.0.1 --port 19100
```

打开 <http://127.0.0.1:19100>，按「首次设置」填入主人 QQ，再在「接入」页添加一个 QQ 号。

Windows 也可以双击 `启动Novabot.bat` 打开桌面窗口，双击 `停止Novabot.bat` 停止。
第一次双击会自动创建 `.venv` 并安装依赖（需要 Python 3.11+ 和网络），之后再启动就直接复用。

## 接入 QQ

1. 启动一个 OneBot v11 实现（SnowLuma / NapCat / Lagrange / LLOneBot），让它监听 WebSocket
2. 在网页「接入」页添加账号，填机器人 QQ、OneBot 地址和 Token
3. 也可以在 `config/local.toml` 里写：

```toml
[gateway]
enabled = true

[gateway.accounts.mybot]
bot_qq = "你的机器人QQ"
onebot_url = "ws://127.0.0.1:3001"
onebot_token = ""
```

## 数据与隐私

- 运行时数据都在 `data/`：`novabot.db`（SQLite）、日志、上传文件、表情、语音参考音
- `config/local.toml` 和 `data/` 默认不进版本库（见 `.gitignore`）
- 发行包不附带数据库；第一次启动时自动建表
- 面板默认只监听 `127.0.0.1`；开到局域网或公网前，请先设置面板密码和平台令牌
- 不要把 `config/local.toml`、数据库、日志或包含真人信息的截图提交到公开仓库

## 目录

```text
app/                 应用本体
├── gateway/         OneBot v11 接入与桥接
├── core/            对话主流程、注意筛、拆条、计费
├── memory/          记忆、画像、情绪、联想图、蒸馏
├── persona/         人格卡、关键词、手写区、运行状态
├── adapters/        模型 / 平台 / TTS 适配
├── bilibili/        B 站扩展模块（默认关闭）
├── bililive/        B 站直播扩展模块（默认关闭）
├── web/             Web 后端与静态页面
└── tools/           工具、笔记、提醒
antigravity-plugin/  反重力（Antigravity）插件与一键安装脚本
assets/              应用图标
config/              默认配置（local.toml 自行创建）
data/                运行时数据（dict/ 为内置词典）
docs/                协作与设计文档
dsh-plugin/          DSH 插件
scripts/             环境安装辅助与运维脚本
tests/               测试
trae-plugin/         TRAE 协议桥、网关与 DSH 启动器（不含个人凭证）
```

## 测试

```bash
pytest -q
ruff check app tests scripts
```

冒烟脚本见 `使用指南.txt`。

## 文档

- 新设备安装索引：`INSTALL.md`
- 大模型 / AI 平台一键自动安装协议：`AGENT_INSTALL.md`
- 使用指南：`使用指南.txt`
- MCP 示例：`mcp-config.example.json`
- 应用内帮助窗口：打开面板后点击顶栏 **`帮助`** 按钮（或按 `F1`）

## 许可

MIT，见 `LICENSE`。
