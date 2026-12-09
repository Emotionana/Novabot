# TRAE 独立桥接试验

这个目录**不接入现有 bot**，只用于验证 Trae 模型能不能被本地代理调用。

```text
9231  workbuddy-gateway   Trae 登录态 + chat_v3
9230  novabot-trae-bridge Novabot 协议
```

## 启动

```powershell
cd trae-plugin
powershell -ExecutionPolicy Bypass -File .\start-trae.ps1
```

## 测试

```powershell
cd trae-plugin
powershell -ExecutionPolicy Bypass -File .\test.ps1
```

## 停止

```powershell
powershell -ExecutionPolicy Bypass -File .\stop-trae.ps1
```

## Novabot 设置

不要开启：

```text
llm.bridge_router_enabled = false
llm.owner_private_bridge = follow
llm.group_bridge = follow
```

现有 bot 仍走 DSH。只有需要试验时，才手动把 bridge 地址填到面板。

## 文件

```text
novabot-trae-bridge/     Novabot 协议桥
trae-gateway/            Trae chat_v3 代理
trae-gateway/trae-credential.json  本地凭证，勿提交
```
