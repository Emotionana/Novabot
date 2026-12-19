# Novabot（Antigravity 核心版插件 v1.1.0）

配合 Novabot「纯反重力主底座（独立模式）」或「DSH × 反重力联动」使用的 Antigravity 插件包：

- **7 个零依赖 MCP 工具**：`novabot_recall`、`novabot_remember`、`novabot_persona`、`novabot_people`、`novabot_web_search`、`novabot_send_resource`、`novabot_watch_video`（仅在被唤醒且用户明确要求看/总结视频时拉取并原生观看画面与声音）
- **工作区规则**：`rules/AGENTS.md`

## 一键安装与自动更新（推荐）

方式一（Web 界面）：打开 Novabot 顶部 **「帮助」→「新设备安装索引」**（或运行概览提示条），点击 **「⚡ 一键检测并安装/更新插件」** 即可自动安装并保留已有平台令牌；若遇环境异常会弹出中英文双语报错并可一键转交 AI 自动修复。

方式二（命令行）：在 Novabot 根目录执行：

```powershell
.venv\Scripts\python.exe antigravity-plugin\novabot\install.py
```

脚本会自动把本插件安装到当前用户的 `~/.gemini/config/plugins/novabot`，并按本机实际路径写入 `mcp_config.json` 与 `rules/AGENTS.md`。安装后重启或重载 Antigravity 插件即可生效。
