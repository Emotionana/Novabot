# 反重力独立主底座与 DSH × 反重力协同架构（v0.2.1）

> 定位：Novabot 同时支持 **「纯反重力独立主底座（免 DSH）」** 与 **「DSH 主底座 × 反重力衍生联动」** 两种运行形态。
> - 纯反重力模式下（`llm.agent_type = "antigravity"`），所有私聊、群聊、工作区、7 个 MCP 工具及原生图片/语音/视频理解均由 Antigravity（`agy`）直接完成，轻量群聊与多模态默认采用 **Gemini Helium**，无需启动 DSH。
> - 混合联动模式下，通过前端「功能替代勾选矩阵」与「分场景路由」按需启用反重力接管，任何异常均自动无感回退至常规 DSH。

## 1. 角色与边界

| 组件 | 职责 |
|---|---|
| **DSH（默认主底座）** | 默认主对话、工作区与会话持久化、视觉看图（`/novabot/api/vision`）、受控命令/工具执行、反重力异常时的自动兜底 |
| **Novabot 主控（权限与业务核）** | 唯一权限来源 `PermissionService.profile_for()`、记忆召回/写入、审批中心（含 `Novabot 自动审批`）、Staging 文件校验合并、隐私与真实性守卫、QQ 收发 |
| **反重力 `agy`（按需替代层）** | 仅在开启衍生联动且命中当前聊天场景时，按用户勾选接管：**最终回复生成 / 主对话思考 / 受控读文件 / Staging 写文件 / 联网检索** |

反重力不直接持有 DSH token、裸 shell 或主人凭据；进程默认运行在独立数据目录 `~/.gemini/novabot-agy`，不污染桌面 Antigravity IDE 会话，也不争抢 SQLite 锁。

## 2. 唯一权限来源

所有能力判定唯一读取：

```text
app/permissions.py
PermissionService.profile_for(msg, owner_qq)
```

档位解析顺序（不按角色名硬编码能力，只认档位内的布尔 `cap`）：

```text
1. sender_qq == owner_qq        → owner 档
2. sender_qq 在 admins 列表     → admin 档（默认 read/write/delete/shell 全关）
3. sender_qq 有专属用户档位     → 对应自定义档 / 固定档
4. 当前聊天有 override          → 对应会话覆盖档
5. 否则                         → default_tier（tier1）
```

每轮消息重新计算能力包，权限修改后**下一轮立即生效**。

## 3. 功能替代勾选矩阵（按需替代 DSH）

开启 `collab.enabled` 后，由以下 5 个独立开关决定反重力接管哪些环节（未勾选项继续由常规 DSH 执行，且每一项均受本轮 `caps` 物理硬约束）：

| 勾选项 | 参数 Key | 实际行为与硬约束 |
|---|---|---|
| 替代最终回复生成 | `collab.takeover_reply` | DSH 跑会话与工具，反重力按人格生成最终回复文本 |
| 替代主对话思考与规划 | `collab.takeover_brain` | 反重力作为主 Agent 直接对话，按需经受控桥调用 DSH / Novabot 能力 |
| 替代工作区文件读取 | `collab.takeover_read` | 仅当 `caps.read == true` 时挂载工作区只读视图；否则挂空隔离目录且由 `PreToolUse` Hook 硬拒 |
| 替代工作区文件修改/新建 | `collab.takeover_write` | 仅当 `caps.write == true` 时写入 `.novabot-staging/<turn_id>`，校验越界、敏感文件与 `caps.delete` 后合并 |
| 替代联网搜索 | `collab.takeover_web` | 仅当 `caps.web == true` 时允许检索；否则由 `PreToolUse` Hook 拦截 |

多模态与权限说明：反重力原生支持图片识图、语音转写、QQ 短视频直看（仅被唤醒确认回复后触发）以及网页视频按需直看（`novabot_watch_video`）；QQ 群管/头像/白名单/表情包/文件收发、长期记忆与统一权限/审批核由 Novabot 主控统一管理。

## 4. 分场景路由

不同聊天场景可独立配置走常规 DSH 还是衍生联动：

- **主人私聊**（`collab.scene_owner_private`）：支持独立高阶模型与 `High / XHigh` 思考强度，默认可启用完整勾选替代。
- **其他人私聊**（`collab.scene_other_private`）：可选 `跟随默认 / 常规纯 DSH / 仅反重力回复润色 / 启用反重力联动`。
- **群聊**（`collab.scene_group`）：可选 `常规纯 DSH`（省配额、低延迟）或 `仅回复润色 / 联动`；当本轮 `caps` 无本地读写权限时自动走零文件挂载快车道。

## 5. 统一操作审批与 Novabot 自动审批

由 `security.approval_mode` 与 `security.approval_scopes`（`shell / delete / write / file_send`）统一管控 DSH 工具审批、反重力 Staging 文件合并与本地文件外发：

1. **`novabot_auto`（Novabot 自动审批）**：凡通过 `PermissionService` 当前 `cap` 校验、路径未越出工作区且未命中敏感黑名单（`.env` / 私钥 / `.git`）的操作，由 Novabot 直接自动批准放行（含自动响应 DSH `approval/request`、自动合并 Staging、自动放行合规出站文件），全程写入审计记录。
2. **`owner_auto`（默认推荐）**：主人合规操作自动秒过；其他高权账号触发受控动作时挂起待批。
3. **`manual_all`**：所有受控敏感操作均进入面板顶栏「待审批抽屉」（可选同步通知主人 QQ 私聊 `/approve <id>`）。
4. **`deny_all_risky`**：无人值守期间一键拒绝所有高风险写删与命令执行。

## 6. 沙箱、回滚与故障兜底

- **物理层 + Hook 层双重限制**：通过独立空目录隔离、Staging 暂存目录与 `.agents/hooks.json` `PreToolUse` 钩子拦截越权工具调用，绝不依赖纯 Prompt 约束。
- **Staging Diff 与一键回滚**：合并前保存原文件备份快照，可在前端查看变更摘要并一键回滚。
- **DSH 兜底（`collab.fallback_to_dsh`）**：反重力超时、报错或配额受限时，本轮自动回退常规 DSH 回复，保证机器人在线稳定。
