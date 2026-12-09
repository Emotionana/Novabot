# Novabot AI 底座 / Agent 自动安装执行协议

> 本文件面向具备工具调用能力的大模型底座与 AI 编程平台（Antigravity / Claude Code / Codex / Cursor / DSH Agent 等）。
> 当用户要求你「自动安装并配置 Novabot」时，请严格按以下步骤调用终端、文件与 HTTP 工具完成安装、配置和端到端验收。

---

## 目标与安全约束

1. **只修改当前 Novabot 工作目录**，不要修改无关系统全局配置，不要提交或打印任何真实 API Key / Token。
2. **绝不覆盖用户已有的 `data/novabot.db` 或已填好密钥的 `config/local.toml`**；仅在缺失时初始化或增量更新用户指定的字段。
3. 每完成一步用工具实测结果验证，不要假设命令成功。

---

## 标准执行步骤

### Step 1：检查目录与 Python 3.11+
- 确认当前目录包含 `pyproject.toml` 和 `app/main.py`。
- 检查 Python 版本：
  - Windows：`py -3 --version` 或 `python --version`
  - Linux/macOS：`python3 --version`
- 若缺失 Python 3.11+：
  - Windows 优先执行：`winget install --id Python.Python.3.12 -e --source winget --accept-package-agreements --accept-source-agreements`
  - 若无 `winget`，提示用户安装 Python 3.11+ 后继续。

### Step 2：创建虚拟环境并运行环境自检补装
```bash
# Windows
python -m venv .venv
.venv\Scripts\python.exe scripts/setup_env.py --auto --mirror --json
# 如用户需要视频下载、视频看图或直播推流，追加 --full：
# .venv\Scripts\python.exe scripts/setup_env.py --auto --full --mirror --json
```
- 解析输出的 JSON：确认 `environment.ready == true`。若部分包失败，读取 `install.results` 定位并重试。

### Step 3：初始化配置与写入用户偏好
- 若 `config/local.toml` 不存在，`setup_env.py --auto` 已从 `config/default.toml` 复制生成。
- 若用户提供了模型参数（如 OpenAI 兼容 `base_url` / `api_key` / `model`，或 Antigravity / DSH / Ollama），写入对应配置：
  - API 模型：写入 `config/local.toml` 的 `[llm]` / `[llm.<name>]` 或在服务启动后调用 `POST /api/settings/set`；
  - Agent 底座（Antigravity / DSH）：调用 `POST /api/settings/set` 开启 `llm.agent_enabled = true` 并设置 `llm.agent_type`。
- 若用户提供了主人 QQ，服务启动后调用 `POST /api/system/owner`（`{"qq": "<OWNER_QQ>"}`）。

### Step 4：启动后端并做端到端健康验证
1. 后台启动服务（确保 `19100` 端口可用）：
   ```bash
   .venv\Scripts\python.exe -m uvicorn app.main:app --host 127.0.0.1 --port 19100
   ```
2. 轮询并验证以下接口均返回 HTTP 200：
   - `GET http://127.0.0.1:19100/healthz` → `{"ok": true}`
   - `GET http://127.0.0.1:19100/api/help/guide` → 检查 `env.ready == true` 与 `checklist` 完成项
   - `GET http://127.0.0.1:19100/api/system/modules` → 确认核心模块状态为 `ok`
3. 若已配置模型，调用连通性自检（不发 QQ、不写记忆）：
   - `POST http://127.0.0.1:19100/api/system/model/test`（`{"prompt": "只回复四个字：模型已通"}`）
4. （可选）运行精简自检确认安装完整性：
   ```bash
   .venv\Scripts\python.exe -m pytest -q tests/test_audit_regressions.py
   ```

### Step 5：向用户汇报
汇报以下 4 项即可：
1. 本机环境与已补装组件清单；
2. 模型连通性测试结果；
3. 访问地址 `http://127.0.0.1:19100`（以及顶栏「帮助」窗口入口）；
4. 仍需用户本人完成的交互步骤（如扫码登录 QQ 协议端、填写自己的人格卡内容、在概览页关闭「试运行」）。
