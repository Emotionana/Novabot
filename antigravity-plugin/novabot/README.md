# Novabot（Antigravity 核心版插件）

配合 Novabot「纯反重力主底座（独立模式）」或「DSH × 反重力联动」使用的 Antigravity 插件包：

- **MCP 工具**：`novabot_recall`、`novabot_remember`、`novabot_persona`、`novabot_people`、`novabot_web_search`、`novabot_send_resource`
- **工作区规则**：`rules/AGENTS.md`

## 一键安装（推荐）

方式一（Web 界面）：打开 Novabot 顶部 **「帮助」→「新设备安装索引」**，选择 **反重力底座** 后点击 **「一键安装插件」**。

方式二（命令行）：在 Novabot 根目录执行：

```powershell
.venv\Scripts\python.exe antigravity-plugin\novabot\install.py
```

脚本会自动把本插件安装到当前用户的 `~/.gemini/config/plugins/novabot`，并按本机实际路径写入 `mcp_config.json` 与 `rules/AGENTS.md`。安装后重启或重载 Antigravity 插件即可生效。
