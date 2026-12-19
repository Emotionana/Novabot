# TRAE 桥接与网关插件（v0.2.1）

提供本地 TRAE 模型协议桥接与代理网关，可直接作为 Novabot 的 TRAE 主底座，或经 DSH 自动启动器注册为 DSH 提供商。

```text
9231  trae-gateway         Trae 登录态 + OpenAI 兼容网关
9230  novabot-trae-bridge  Novabot Agent 协议桥接
```

## 一键安装与初始化（推荐）

在 Novabot 面板点击顶栏 **「帮助」→「新设备安装索引」→「⚡ 一键检测并安装/更新插件」**（或单独点 TRAE 插件的「一键安装」），也可在命令行运行：

```powershell
.venv\Scripts\python.exe scripts\setup_env.py --install-plugin trae
```

## 启动、测试与停止

在 `<NOVABOT_ROOT>/trae-plugin` 目录执行：

```powershell
# 启动（首次运行请按控制台提示完成 TRAE 登录）
powershell -ExecutionPolicy Bypass -File .\start-trae.ps1

# 连通性测试
powershell -ExecutionPolicy Bypass -File .\test.ps1

# 停止
powershell -ExecutionPolicy Bypass -File .\stop-trae.ps1
```

## 目录说明

```text
novabot-trae-bridge/     Novabot 协议桥（默认监听 127.0.0.1:9230）
trae-gateway/            TRAE OpenAI 兼容代理网关（默认监听 127.0.0.1:9231）
dsh-launcher/            DSH 自动启动器插件（自动拉起网关并同步模型）
```

> 本地凭证与运行日志（`trae-credential.json`、`auth.*.json`、`config.json`、`logs/`）均已加入 `.gitignore`，请勿提交至公开仓库。
