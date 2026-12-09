# novabot-trae-bridge

把 Trae 的模型包装成 Novabot 的统一桥接协议：

```text
Novabot → POST /novabot/api/chat → TRAE bridge → WorkBuddy Gateway → trae.cn
```

本项目已经在 **Trae CN 3.4.15** 上实测成功：

```text
输入：只回复：桥接成功
输出：桥接成功
```

## 两个本地服务

```text
127.0.0.1:9231  trae-gateway   负责 Trae 登录凭证、chat_v3 私有协议
127.0.0.1:9230  novabot-trae-bridge 负责 Novabot /novabot/api/chat 协议
```

Novabot 只连接 9230，不直接接触 Trae 凭证。

## 启动

```powershell
cd D:\Novabot\trae-plugin
powershell -ExecutionPolicy Bypass -File .\start-trae.ps1
```

停止：

```powershell
powershell -ExecutionPolicy Bypass -File .\stop-trae.ps1
```

## 当前配置

```text
upstreamBaseUrl = http://127.0.0.1:9231/v1
upstreamApiKey  = novabot-trae-gateway
model           = traecode/DeepSeek-V4-Pro
listen          = 127.0.0.1:9230
apiKey          = novabot-trae-local
```

上游网关在：

```text
D:\Novabot\trae-plugin\trae-gateway
```

凭证在：

```text
D:\Novabot\trae-plugin\trae-gateway\trae-credential.json
```

这个文件是本地敏感文件，不要提交、不要发给别人。

## 实测请求

```powershell
$h = @{ Authorization = 'Bearer novabot-trae-local'; 'Content-Type' = 'application/json' }
$body = @{
  protocol = 1
  session_id = 'probe:1'
  account_id = 'probe'
  system = '你是测试助手'
  messages = @(@{ role = 'user'; content = '只回复：桥接成功' })
} | ConvertTo-Json -Depth 5

Invoke-RestMethod 'http://127.0.0.1:9230/novabot/api/chat' -Method Post -Headers $h -Body $body
```

返回：

```json
{"ok":true,"reply":"桥接成功"}
```

## 重要

```text
Novabot 的多桥接开关没有打开
没有把任何 bot 的主人私聊/群聊指向 TRAE
DSH 仍然是默认路径
```

本目录只是独立试验链路，不接入现有 bot。

## 能力边界

当前只做文本对话：

```text
文本 messages
OpenAI 兼容上游
session_id 回显
usage 回显
```

工具调用、图片、多模态还没有接。

## 凭证刷新

当前凭证是本地 Trae 登录态转换出来的 access token，有效期到 **2026-12-07**。  
到期前需要重新生成 `trae-credential.json`，或者用 trae-gateway 的登录流程重新授权。

## 风险

Trae 的私有协议可能随客户端版本变化；本代理按当前实测协议工作。  
仅用于本机个人试验，遵守 Trae 使用条款，账号风险自负。
