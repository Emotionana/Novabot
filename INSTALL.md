# Novabot 新设备安装索引

> 适用于刚下载或解压干净版 Novabot 的新电脑。按本索引 5 步即可跑通，不熟悉命令行的用户也可以直接交给大模型自动安装（见 [AGENT_INSTALL.md](AGENT_INSTALL.md)）。

---

## 第一步：一键启动与自动安装环境

### Windows（推荐）
直接双击根目录的 **`启动Novabot.bat`**（或 `start.bat`），脚本会自动完成以下全部工作：
1. 检测本机 Python 3.11+；如未安装，自动尝试通过 Windows `winget` 安装 Python 3.12。
2. 自动创建项目独立虚拟环境 `.venv`。
3. 自动安装全部核心依赖包与桌面窗口库（官方源超时自动切换清华国内镜像）。
4. 自动在缺失时从 `config/default.toml` 初始化 `config/local.toml`。
5. 启动 Novabot 后端并打开桌面窗口（若系统缺少 WebView2，会自动改用默认浏览器打开 `http://127.0.0.1:19100`）。

### 命令行 / Linux / macOS
```bash
python3 -m venv .venv
# Windows: .venv\Scripts\activate
# Linux/macOS: source .venv/bin/activate
python scripts/setup_env.py --auto --full
python -m app.main
```

打开浏览器访问：<http://127.0.0.1:19100>

---

## 第二步：首次设置向导 —— 选择底座与一键装插件

首次打开空库时会自动弹出 **「首次设置与安装辅助」** 向导，也可以随时点击顶栏右上角 **`帮助`** 按钮（或按 `F1`）打开帮助窗口：
- **选择主对话底座**：先选择用 **DSH 底座** 还是 **反重力（Antigravity）独立底座**（也可以选 **TRAE 桥接底座** 或直连 **OpenAI 兼容 API / Ollama**）。
- **底座插件自动检测与一键安装**：
  - 发布包已内置三套脱敏插件：`dsh-plugin/novabot/`（DSH）、`antigravity-plugin/novabot/`（反重力）、`trae-plugin/`（TRAE）。
  - 选中 DSH / 反重力 / TRAE 底座时，若检测到本机尚未安装对应插件，向导会**直接弹窗询问是否一键安装**，点确认即可自动配置好并提示是否需要重启对应客户端。
- **新设备安装索引**：查看 5 步完成进度与环境自检，缺失可选组件（如 `ffmpeg`、`yt-dlp`、直播扩展）可点「一键补装」。
- **模块与功能指引**：浏览全部 10 大板块说明，点击即可直达对应配置页。
- **AI 一键自动安装**：选择你的模型与需求，一键复制提示词粘贴给大模型底座，自动完成配置。

命令行用户也可以直接运行交互式安装辅助：
```bash
.venv\Scripts\python.exe scripts/setup_env.py --interactive
```

---

## 第三步：连接大模型底座（四选一）

进入左侧 **「模型与联动」** 或编辑 `config/local.toml`：
1. **OpenAI 兼容 API（最通用：DeepSeek / 硅基流动 / OpenRouter / 自建中转）**：填写 `base_url`、`api_key`、`model`，点击「测试模型连通性」。
2. **本地 Ollama**：填 `http://127.0.0.1:11434/v1` 与本地模型名，零费用离线运行。
3. **Antigravity CLI（`agy`）**：在「模型与联动」选择 `antigravity` 类型并选择模型档位。
4. **DSH Agent 底座**：点击「自动检测 DSH」，或填入 DSH 地址与 Token。

---

## 第四步：添加 QQ 账号与接入协议端

进入左侧 **「账号与扩展」**：
1. 在「协议插件下载」中一键下载 SnowLuma / NapCat（或使用自己已有的 OneBot v11 协议端）。
2. 启动协议端并扫码登录机器人 QQ，记下 WebSocket 地址（例如 `ws://127.0.0.1:3001`）和 Token。
3. 在「账号管理」新建账号，填入机器人 QQ、OneBot 地址和 Token，打开「接入总开关」。

---

## 第五步：创建人格卡并关闭试运行

1. 进入左侧 **「人格与生活」** → 新建人格卡，填写名称、身份背景、说话风格与群聊唤醒词，并设为当前账号默认人格。
2. 进入 **「权限与审批」** → 确认主人 QQ、私聊/群聊白名单与隐私边界（默认开启隐私隔离）。
3. 先用顶栏 **「试聊模拟」** 测试回复效果与权限边界；确认满意后，在 **「运行概览」** 关闭 **「试运行（Dry-run）」**，即可正式收发 QQ 消息。

---

## 常用运维与自检命令

```bash
# 查看环境、底座插件与缺失项
.venv\Scripts\python.exe scripts/setup_env.py --check

# 交互式安装向导（询问选 DSH / 反重力底座，未装插件询问一键安装）
.venv\Scripts\python.exe scripts/setup_env.py --interactive

# 单独一键安装底座插件（支持 dsh / antigravity / trae）
.venv\Scripts\python.exe scripts/setup_env.py --install-plugin antigravity

# 自动补装全部缺失依赖（含 ffmpeg / yt-dlp / 直播音频扩展）
.venv\Scripts\python.exe scripts/setup_env.py --auto --full --mirror

# 模块数据库健康自检
.venv\Scripts\python.exe -m scripts.check_modules

# 安全停止（Windows 也可双击 停止Novabot.bat）
stop.bat
```

## 旧版本平滑升级到新版本（保留全部数据）

不同目录的 Novabot 默认互相隔离：即使旧版正在 `19100` 端口运行，启动新版也会自动避让到下一个空闲端口（如 `19101`），绝不会串库或互相覆盖。

- **方式一（网页一键备份恢复，推荐）**：
  1. 在旧版面板进入「系统与参数总表 → 备份恢复」点 **创建备份** 并下载 `.zip`；
  2. 解压并启动新版 Novabot，进入「备份恢复」导入该 `.zip`，重启新版即可无缝继承全部数据。
- **方式二（命令行一键在线迁移）**：
  ```bash
  .venv\Scripts\python.exe scripts\setup_env.py --migrate-from "D:\旧版本Novabot目录"
  ```
  自动使用 SQLite 在线备份安全拷贝数据库、人格卡、表情包、权限、语音参考音、文件沙箱与 `config/local.toml`，不破坏旧目录。

## 想让 AI 助手全自动帮你装？
打开 [AGENT_INSTALL.md](AGENT_INSTALL.md)，或在网页顶栏点 **「帮助 → AI 一键自动安装」** 复制提示词直接发给大模型底座。
