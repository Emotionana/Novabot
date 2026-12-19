"""参数定义。

按《后台配置对比与取舍.md》定的量：
  基础 30 项（界面平铺）
  高级 60 项（折叠）

分组：接入 / 模型 / 回复 / 人格 / 记忆 / 语音 / 工具 / 输出 / 安全 / 界面 / 调试
"""

from __future__ import annotations

from .settings import defparam

# ===========================================================================
# 接入
# ===========================================================================

defparam(
    "gateway.enabled", "启用接入", "bool", False,
    level="basic", group="接入", scope="global",
    desc="关掉之后不连任何平台，只在网页里用",
    restart=True,
)
defparam(
    "gateway.platform", "平台", "enum", "qq",
    level="basic", group="接入",
    desc="接哪个平台",
    options=[("qq", "QQ"), ("wechat", "微信"), ("web", "只有网页")],
)
defparam(
    "gateway.bot_qq", "机器人 QQ", "str", "",
    level="basic", group="接入",
    desc="机器人自己的号",
)
defparam(
    "gateway.onebot_url", "OneBot 地址", "str", "ws://127.0.0.1:3001",
    level="basic", group="接入",
    desc="SnowLuma 之类的 OneBot 服务地址",
    restart=True,
)
defparam(
    "gateway.onebot_token", "OneBot Token", "str", "",
    level="basic", group="接入",
    desc="连接用的 token，没有就留空",
    secret=True,
    restart=True,
)
defparam(
    "gateway.reconnect_sec", "重连间隔", "int", 5,
    group="接入", unit="秒",
    desc="断线后多久重连",
    min=1, max=300,
)
defparam(
    "gateway.heartbeat_sec", "心跳间隔", "int", 30,
    group="接入", unit="秒",
    desc="太久没心跳就认为断了",
    min=5, max=300,
)
defparam(
    "gateway.backend_autostart", "自动拉起连接插件", "bool", False,
    level="basic", group="接入", scope="global",
    desc="Novabot 启动时如果 OneBot 端口没监听，就自动运行下面配置的 SnowLuma/其他插件",
)
defparam(
    "gateway.backend_command", "连接插件命令", "str", "",
    level="advanced", group="接入", scope="global",
    desc="例如 \"D:\\dsh-plugins\\SnowLuma-v2.4.0-win-x64\\node.exe\" index.mjs；留空不自启",
)
defparam(
    "gateway.backend_workdir", "连接插件工作目录", "str", "",
    level="advanced", group="接入", scope="global",
    desc="SnowLuma 的安装目录，例如 D:\\dsh-plugins\\SnowLuma-v2.4.0-win-x64",
)
defparam(
    "gateway.backend_check_port", "插件端口检查", "int", 3001,
    level="advanced", group="接入", unit="端口", scope="global",
    desc="启动前先看这个端口；已经监听就不重复拉起",
    min=0, max=65535,
)
defparam(
    "gateway.msg_buffer", "消息缓冲", "int", 100,
    group="接入", unit="条",
    desc="连上之前先攒着多少条",
    min=0, max=1000,
)

# ===========================================================================
# 模型
# ===========================================================================

defparam(
    "llm.default", "聊天模型", "str", "",
    level="basic", group="模型",
    desc="在 config/local.toml 的 [llm.xxx] 里定义，这里填名字",
)
defparam(
    "llm.cheap", "廉价模型", "str", "",
    group="模型",
    desc="蒸馏、判情绪这种粗活用它，留空就用聊天模型",
)
defparam(
    "llm.max_tokens", "单次输出上限", "int", 300,
    level="basic", group="模型", unit="token",
    desc="太小会说不完，太大会啰嗦",
    min=50, max=8000,
)
defparam(
    "llm.temperature", "温度", "float", 1.0,
    group="模型",
    desc="越低越稳定，越高越随机",
    min=0, max=2, step=0.1,
)
defparam(
    "llm.top_p", "top_p", "float", 1.0,
    group="模型",
    desc="核采样，一般不用改",
    min=0, max=1, step=0.05,
)
defparam(
    "llm.timeout_sec", "超时", "int", 120,
    group="模型", unit="秒",
    desc="超过就放弃这次调用",
    min=10, max=600,
)
defparam(
    "llm.retry", "失败重试", "int", 2,
    group="模型", unit="次",
    desc="调用失败重试几次",
    min=0, max=5,
)
defparam(
    "llm.private_session_compact_turns", "私聊多少轮压缩", "int", 30,
    level="basic", group="模型", unit="轮",
    desc="只影响私聊 DSH 会话；0 关闭", min=0, max=500,
)
defparam(
    "llm.private_session_rotate_turns", "私聊多少轮换会话", "int", 0,
    level="basic", group="模型", unit="轮",
    desc="私聊默认 0，不自动换 DSH 会话；群聊单独设置", min=0, max=1000,
)
defparam(
    "llm.group_session_compact_turns", "群聊多少轮压缩", "int", 0,
    level="basic", group="模型", unit="轮",
    desc="只影响群聊 DSH 会话；0 关闭", min=0, max=500,
)
defparam(
    "llm.group_session_rotate_turns", "群聊多少轮换会话", "int", 20,
    level="basic", group="模型", unit="轮",
    desc="只影响群聊 DSH 会话；0 关闭", min=0, max=1000,
)
defparam(
    "llm.session_compact_turns", "多少轮自动压缩会话", "int", 30,
    level="basic", group="模型", unit="轮", hidden=True,
    desc="DSH 会话到这么多轮自动压缩；0 关闭。长期记忆仍由 Novabot 保存",
    min=0, max=500,
)
defparam(
    "llm.session_rotate_turns", "多少轮自动切换会话", "int", 60,
    level="basic", group="模型", unit="轮", hidden=True,
    desc="到这么多轮换一个新的 DSH 会话；0 关闭。每个私聊/群聊分别计数",
    min=0, max=1000,
)
defparam(
    "llm.history_turns", "带几轮历史", "int", 8,
    level="basic", group="模型", unit="轮",
    desc="太多既费钱又让模型分心",
    min=0, max=50,
)
defparam(
    "llm.history_chars", "历史总字数上限", "int", 4000,
    group="模型", unit="字",
    desc="超出就从最早的开始砍",
    min=100, max=10000,
)

defparam(
    "llm.agent_auto", "自动检测模型", "bool", True,
    level="basic", group="模型",
    desc="启动时和定时探测 DSH Agent 地址；发现可用就自动挂上",
)
defparam(
    "llm.agent_enabled", "用外部 Agent 平台", "bool", False,
    group="模型", level="basic",
    desc="开启后优先走 DSH / TRAE / CodeBuddy 的插件，而不是直连模型 API",
)
defparam(
    "llm.agent_type", "Agent 平台", "enum", "dsh",
    group="模型", level="basic",
    desc="决定协议名和会话映射前缀",
    options=[
        ("dsh", "DSH"),
        ("trae", "TRAE"),
        ("antigravity", "Antigravity"),
        ("codebuddy", "CodeBuddy"),
        ("custom", "自定义 HTTP"),
    ],
)
defparam(
    "llm.agent_endpoint", "Agent 地址", "str", "",
    group="模型", level="basic",
    desc="插件的 HTTP 地址，如 http://127.0.0.1:55784/novabot/api/chat",
)
defparam(
    "llm.agent_token", "Agent 令牌", "str", "",
    group="模型", level="basic",
    desc="插件要求鉴权时填；同时发 Authorization 和 X-Platform-Token",
    secret=True,
)
defparam(
    "llm.bridge_router_enabled", "启用多桥接", "bool", False,
    level="basic", group="平台",
    desc="关闭时完全沿用现有 DSH/Agent 单桥接路径",
)
defparam(
    "llm.bridge_default", "默认桥接平台", "enum", "dsh",
    level="basic", group="平台",
    options=[("dsh", "DSH"), ("trae", "TRAE"), ("openai", "OpenAI 兼容")],
    desc="没有场景覆盖时使用",
)
defparam(
    "llm.owner_private_bridge", "主人私聊桥接", "enum", "follow",
    level="basic", group="平台",
    options=[("follow", "跟随默认"), ("dsh", "DSH"), ("trae", "TRAE"), ("openai", "OpenAI 兼容")],
    desc="只覆盖主人私聊",
)
defparam(
    "llm.other_private_bridge", "其他人私聊桥接", "enum", "follow",
    level="basic", group="平台",
    options=[("follow", "跟随默认"), ("dsh", "DSH"), ("trae", "TRAE"), ("openai", "OpenAI 兼容")],
    desc="只覆盖其他人私聊",
)
defparam(
    "llm.group_bridge", "群聊桥接", "enum", "follow",
    level="basic", group="平台",
    options=[("follow", "跟随默认"), ("dsh", "DSH"), ("trae", "TRAE"), ("openai", "OpenAI 兼容")],
    desc="只覆盖群聊",
)
defparam(
    "llm.bridge_failover", "桥接故障切换", "bool", True,
    level="basic", group="平台",
    desc="只在连接/超时/HTTP 5xx 时切，不按回答内容切",
)
defparam(
    "llm.trae_bridge_endpoint", "TRAE 桥地址", "str", "",
    group="平台", level="basic",
    desc="TRAE 协议桥的 /novabot/api/chat 地址",
)
defparam(
    "llm.trae_bridge_token", "TRAE 桥令牌", "str", "",
    group="平台", level="basic", secret=True,
    desc="插件要求鉴权时填",
)
defparam(
    "llm.openai_bridge_base_url", "OpenAI 桥地址", "str", "",
    group="平台", level="basic",
    desc="OpenAI 兼容 base_url，如 http://127.0.0.1:9220/v1",
)
defparam(
    "llm.openai_bridge_model", "OpenAI 桥模型", "str", "",
    group="平台", level="basic",
    desc="OpenAI 兼容模型名",
)
defparam(
    "llm.openai_bridge_api_key", "OpenAI 桥密钥", "str", "",
    group="平台", level="basic", secret=True,
    desc="只保存在本机设置里",
)
defparam(
    "llm.dsh_model", "DSH 会话默认模型", "str", "deepseek-flash",
    level="basic", group="模型",
    desc="DSH / 自定义 provider 使用的模型 ID；例如 traecode/DeepSeek-V4-Pro",
)
defparam(
    "llm.dsh_provider", "DSH 提供方 ID", "str", "",
    level="basic", group="模型",
    desc="DSH 会话使用的自定义提供方，例如 trae；留空用 DSH 默认提供方",
)
defparam(
    "llm.trae_model", "TRAE 模型", "str", "traecode/DeepSeek-V4-Pro",
    level="basic", group="模型",
    desc="TRAE 桥使用的模型；填 /v1/models 里的 ID，例如 traecode/DeepSeek-V4-Pro",
)
defparam(
    "llm.trae_reasoning_effort", "TRAE 思考强度", "enum", "high",
    level="basic", group="模型",
    options=[("low", "Low"), ("high", "High"), ("max", "Max")],
    desc="TRAE 桥使用的推理挡位；与 DSH 分开设置",
)
_SCENE_DSH_MODEL_OPTIONS = [
    ("", "跟随默认模型"),
    ("deepseek-flash", "DSH · DeepSeek-V4.1-Flash"),
    ("deepseek-v4-pro", "DSH · DeepSeek-V4-Pro"),
    ("traecode/DeepSeek-V4-Pro", "TRAE · DeepSeek-V4-Pro"),
    ("traecode/DeepSeek-V4-Flash", "TRAE · DeepSeek-V4-Flash"),
    ("traecode/glm-5.2", "TRAE · GLM-5.2"),
]

_SCENE_DSH_EFFORT_OPTIONS = [
    ("", "跟随默认"),
    ("low", "Low"),
    ("high", "High"),
    ("max", "Max"),
]

defparam(
    "llm.owner_private_model", "主人私聊 DSH 模型", "str", "",
    level="basic", group="模型",
    options=_SCENE_DSH_MODEL_OPTIONS,
    desc="只对主人私聊生效；空值跟随当前默认 DSH 模型",
)
defparam(
    "llm.owner_private_reasoning_effort", "主人私聊 DSH 思考强度", "enum", "high",
    level="basic", group="模型",
    options=_SCENE_DSH_EFFORT_OPTIONS,
    desc="只对主人私聊生效；默认 High，不会被全局 Low 覆盖",
)
defparam(
    "llm.other_private_model", "其他人私聊 DSH 模型", "str", "",
    level="basic", group="模型",
    options=_SCENE_DSH_MODEL_OPTIONS,
    desc="只对非主人的普通私聊生效；空值跟随当前默认 DSH 模型",
)
defparam(
    "llm.other_private_reasoning_effort", "其他人私聊 DSH 思考强度", "enum", "",
    level="basic", group="模型",
    options=_SCENE_DSH_EFFORT_OPTIONS,
    desc="只对非主人的普通私聊生效；空值跟随当前默认思考强度",
)
defparam(
    "llm.group_model", "群聊 DSH 模型", "str", "",
    level="basic", group="模型",
    options=_SCENE_DSH_MODEL_OPTIONS,
    desc="只对群聊会话生效；空值跟随当前默认 DSH 模型",
)
defparam(
    "llm.group_reasoning_effort", "群聊 DSH 思考强度", "enum", "",
    level="basic", group="模型",
    options=_SCENE_DSH_EFFORT_OPTIONS,
    desc="只对群聊会话生效；空值跟随当前默认思考强度",
)
defparam(
    "llm.dsh_reasoning_effort", "Agent 推理挡位", "enum", "low",
    level="basic", group="模型",
    options=[("low", "Low"), ("high", "High"), ("max", "Max")],
    desc="DSH / TRAE 会话的推理挡位，默认 Low",
)
defparam(
    "llm.private_recent_context_messages", "私聊最近聊天条数", "int", 10,
    group="模型", level="basic", unit="条",
    desc="私聊每轮额外带最近多少条聊天记录；0 关闭，默认 10",
    min=0, max=40,
)
defparam(
    "llm.group_recent_context_messages", "群聊最近聊天条数", "int", 10,
    group="模型", level="basic", unit="条",
    desc="群聊每轮额外带最近多少条聊天记录；0 关闭，默认 10",
    min=0, max=40,
)
defparam(
    "llm.antigravity_reply_enabled", "最终回复交给反重力", "bool", False,
    group="模型", level="basic",
    desc="DSH 负责工作区、工具和会话；反重力只生成最终回复文本",
)
defparam(
    "llm.antigravity_model", "反重力模型", "str", "gemini-4-neon",
    group="模型", level="basic",
    desc="Antigravity 模型族；挡位由下面的 effort 决定",
)
defparam(
    "llm.antigravity_effort", "反重力默认挡位", "enum", "low",
    group="模型", level="basic",
    options=[("low", "Low"), ("medium", "Medium"), ("high", "High"), ("xhigh", "XHigh"), ("neon", "Neon"), ("carbon", "Carbon"), ("argon", "Argon")],
    desc="反重力全局默认思考强度；各场景可单独覆盖",
)
defparam(
    "llm.antigravity_owner_private_effort", "主人私聊反重力挡位", "enum", "medium",
    group="模型", level="basic",
    options=[("", "跟随默认"), ("low", "Low"), ("medium", "Medium"), ("high", "High"), ("xhigh", "XHigh"), ("neon", "Neon"), ("carbon", "Carbon"), ("argon", "Argon")],
    desc="主人私聊反重力思考强度；默认 medium，空值跟随反重力默认挡位",
)
defparam(
    "llm.antigravity_command", "agy 路径", "str",
    str(__import__("pathlib").Path.home() / ".gemini" / "bin" / ("agy.exe" if __import__("os").name == "nt" else "agy")),
    group="模型", level="advanced",
    desc="Antigravity CLI 的 agy.exe 绝对路径",
)
defparam(
    "llm.antigravity_app_data_dir", "反重力数据目录", "str", "antigravity",
    group="模型", level="advanced",
    desc="agy 的 app_data_dir；用 antigravity 才能和 IDE 共用会话",
)
defparam(
    "llm.antigravity_proxy", "反重力代理", "str", "",
    group="模型", level="advanced",
    desc="agy 访问 Gemini 使用的代理；留空则继承系统/环境变量（有代理时可填如 http://127.0.0.1:10808）",
)
defparam(
    "llm.antigravity_timeout_sec", "反重力超时", "int", 180,
    group="模型", level="advanced", unit="秒",
    desc="单轮 agy 调用的最长等待时间",
    min=10, max=1800,
)
defparam(
    "llm.agent_timeout_sec", "会话单轮时间上限", "int", 600,
    group="模型", level="basic", unit="秒",
    desc="DSH 单轮最多跑多久；超过必须回复进度，长任务分段做（默认 10 分钟）",
    min=10, max=3600,
)

defparam(
    "platform.auto_detect", "自动检测平台插件", "bool", True,
    group="平台", level="basic", scope="global",
    desc="定时探测 DSH 桥接插件；TRAE/CodeBuddy 的 MCP 活动从会话映射看",
)
defparam(
    "platform.auto_connect", "检测到就自动连接", "bool", True,
    group="平台", level="basic", scope="global",
    desc="DSH 桥接健康时自动启用 Agent、类型 DSH、写入地址",
)
defparam(
    "platform.dsh_url", "DSH 地址", "str", "http://127.0.0.1:55784",
    group="平台", level="basic", scope="global",
    desc="DSH Web 地址；桥接健康检查走 /novabot/api/health",
)
defparam(
    "platform.probe_interval_sec", "检测间隔", "int", 30,
    group="平台", level="basic", unit="秒", scope="global",
    desc="后台多久探测一次，0 表示只在启动/手动检测",
    min=0, max=600,
)

# ===========================================================================
# 联动（DSH 主底座 × 反重力衍生替代）
# ===========================================================================

defparam(
    "collab.enabled", "启用反重力衍生联动", "bool", False,
    group="联动", level="basic", order=1,
    desc="关闭时 100% 沿用常规 DSH；开启后按下方勾选让反重力按需替代对应环节",
)
defparam(
    "collab.takeover_reply", "替代最终回复生成", "bool", True,
    group="联动", level="basic", order=10,
    desc="DSH 处理会话与工具后，由反重力按人格卡生成最终聊天回复",
)
defparam(
    "collab.takeover_brain", "替代主对话思考与规划", "bool", False,
    group="联动", level="basic", order=11,
    desc="反重力作为主 Agent 思考并决定何时回调 DSH/Novabot 工具（开启时自动涵盖最终回复）",
)
defparam(
    "collab.takeover_read", "替代工作区文件读取", "bool", False,
    group="联动", level="basic", order=12,
    desc="在当前发送者拥有 read 权限时，允许反重力直接读取工作区文件做上下文分析",
)
defparam(
    "collab.takeover_write", "替代工作区文件修改/新建", "bool", False,
    group="联动", level="basic", order=13,
    desc="在拥有 write 权限时，允许反重力写入隔离 Staging 目录，经校验后合并回工作区",
)
defparam(
    "collab.takeover_web", "替代联网搜索", "bool", False,
    group="联动", level="basic", order=14,
    desc="在拥有 web 权限时，允许反重力执行实时搜索；关闭则仍走 DSH 搜索",
)
defparam(
    "collab.fallback_to_dsh", "反重力异常时自动回退 DSH", "bool", True,
    group="联动", level="basic", order=20,
    desc="反重力超时、代理不可用或配额耗尽时，本轮无缝回退给常规 DSH 完成回复",
)
_SCENE_ROUTE_OPTIONS = [
    ("dsh", "常规纯 DSH"),
    ("reply_only", "DSH + 反重力仅润色回复"),
    ("collab", "DSH + 反重力按勾选替代"),
    ("follow", "跟随勾选替代（兼容）"),
]

_SCENE_AGY_MODEL_OPTIONS = [
    ("", "跟随反重力默认模型"),
    ("gemini-4-neon", "Gemini 4 Neon"),
    ("gemini-4-carbon", "Gemini 4 Carbon"),
    ("gemini-helium", "Gemini Helium（轻量推荐）"),
    ("gemini-4-argon", "Gemini 4 Argon"),
    ("gemini-3.8-flash", "Gemini 3.8 Flash"),
    ("claude-opus-5-5", "Claude Opus 5.5"),
    ("claude-sonnet-5-5", "Claude Sonnet 5.5"),
    ("gemini-pro-orchestrator", "Gemini Pro Orchestrator"),
    ("gpt-oss-120b", "GPT-OSS 120B"),
]

_SCENE_AGY_EFFORT_OPTIONS = [
    ("", "跟随默认"),
    ("low", "Low"),
    ("medium", "Medium"),
    ("high", "High"),
    ("xhigh", "XHigh"),
    ("neon", "Neon"),
    ("carbon", "Carbon"),
    ("argon", "Argon"),
]

defparam(
    "collab.scene_owner_private", "主人私聊运行链路", "enum", "collab",
    group="联动", level="basic", order=30,
    options=_SCENE_ROUTE_OPTIONS,
    desc="仅在联动总开关开启时生效；主人私聊默认使用上方勾选的替代能力",
)
defparam(
    "collab.scene_other_private", "其他人私聊运行链路", "enum", "dsh",
    group="联动", level="basic", order=31,
    options=_SCENE_ROUTE_OPTIONS,
    desc="其他人私聊始终受该 QQ 在权限模块中的 cap 严格限制",
)
defparam(
    "collab.scene_group", "群聊运行链路", "enum", "dsh",
    group="联动", level="basic", order=32,
    options=_SCENE_ROUTE_OPTIONS,
    desc="群聊默认保持常规 DSH；无读写 cap 时自动走零文件挂载快车道",
)
defparam(
    "collab.owner_private_agy_model", "主人私聊反重力模型", "str", "",
    group="联动", level="basic", order=33,
    options=_SCENE_AGY_MODEL_OPTIONS,
    desc="主人私聊启用反重力时单独指定的模型；空值跟随反重力默认模型",
)
defparam(
    "collab.other_private_agy_model", "其他人私聊反重力模型", "str", "",
    group="联动", level="basic", order=34,
    options=_SCENE_AGY_MODEL_OPTIONS,
    desc="其他人私聊启用反重力时单独指定的模型；空值跟随反重力默认模型",
)
defparam(
    "collab.other_private_agy_effort", "其他人私聊反重力挡位", "enum", "",
    group="联动", level="basic", order=35,
    options=_SCENE_AGY_EFFORT_OPTIONS,
    desc="其他人私聊启用反重力时的思考强度；空值跟随反重力默认挡位",
)
defparam(
    "collab.group_agy_model", "群聊反重力模型", "str", "gemini-helium",
    group="联动", level="basic", order=36,
    options=_SCENE_AGY_MODEL_OPTIONS,
    desc="群聊启用反重力时单独指定的模型；默认 Gemini Helium，空值跟随反重力默认模型",
)
defparam(
    "collab.group_agy_effort", "群聊反重力挡位", "enum", "low",
    group="联动", level="basic", order=37,
    options=_SCENE_AGY_EFFORT_OPTIONS,
    desc="群聊启用反重力时的思考强度；默认 Low，空值跟随反重力默认挡位",
)
defparam(
    "collab.isolated_data_dir", "使用独立反重力数据目录", "bool", True,
    group="联动", level="advanced", order=40,
    desc="默认使用 novabot-agy 独立目录，避免群聊会话刷屏桌面 Antigravity IDE 及 SQLite 锁竞争",
)

# ===========================================================================
# 回复
# ===========================================================================

defparam(
    "reply.muted_chats", "关闭回复的聊天", "list", [],
    level="advanced", group="回复", hidden=True,
    desc="/reply off 关闭的聊天 id；/reply on 恢复",
)
defparam(
    "reply.enabled", "回复总开关", "bool", True,
    level="basic", group="回复",
    desc="关掉之后只记消息不回复",
)
defparam(
    "reply.private_always", "私聊必回", "bool", True,
    level="basic", group="回复",
    desc="关掉之后私聊也要按群里那套规则判",
)
defparam(
    "reply.group_mode", "群里怎么回", "enum", "mention",
    level="basic", group="回复",
    desc="默认只回应 @ 和唤醒词，最不容易烦人",
    options=[
        ("mention", "只回应 @ / 唤醒词"),
        ("smart", "判相关性决定"),
        ("random", "按概率随机"),
        ("always", "每条都回"),
        ("never", "从不主动回"),
    ],
)
defparam(
    "reply.poke_wake", "戳一戳也算唤醒", "bool", True,
    level="basic", group="回复",
    desc="有人戳 bot 时触发回复，并告诉模型对方戳了你",
)

defparam(
    "reply.thinking_progress", "DSH 中间说明", "bool", False,
    level="basic", group="回复",
    desc="只转发 DSH 自己产生的中间说明，不发固定“我理一下”文案",
)
defparam(
    "reply.thinking_tools", "中间说明", "bool", False,
    level="basic", group="回复",
    desc="仅在 DSH 有真实中间文本时转发，不再生成工具动作台词",
)
defparam(
    "reply.thinking_max", "最多进度条数", "int", 3,
    group="回复", unit="条",
    desc="包含工具进度，避免刷屏",
    min=1, max=5,
)
defparam(
    "reply.thinking_group", "群聊也显示", "bool", True,
    group="回复",
    desc="只在被 @、被叫到或戳一戳时显示，不打扰普通群聊",
)
defparam(
    "reply.recall_cancels", "撤回取消思考", "bool", True,
    level="basic", group="回复",
    desc="用户撤回原消息时，取消这次回复并删除进度",
)
defparam(
    "reply.progress_endpoint", "进度回调地址", "str", "",
    group="回复", hidden=True,
    desc="DSH 工具进度回调；留空用本机 19100 的默认地址",
)
defparam(
    "reply.owner_always", "主人必回", "bool", True,
    level="basic", group="回复",
    desc="主人在任何场合都回",
)
defparam(
    "reply.ignore_other_bots", "忽略其他 bot", "bool", False,
    level="basic", group="回复",
    desc="群里是否忽略其他 bot；关闭后由时间窗口和条数上限兜底",
)
defparam(
    "reply.min_gap_sec", "同一会话最小间隔", "float", 2.0,
    group="回复", unit="秒", hidden=True,
    desc="兼容旧配置；防抖实际使用 reply.cooldown_sec",
    min=0, max=600,
)
defparam(
    "reply.max_per_min", "每人每分钟上限", "int", 10,
    group="回复", unit="条", hidden=True,
    desc="旧参数；群聊频率限制改用 reply.group_rate_window_sec + reply.group_rate_max_msgs",
    min=0, max=100,
)
defparam(
    "reply.owner_max_per_min", "主人每分钟上限", "int", 0,
    group="回复", unit="条", hidden=True,
    desc="旧参数；群聊频率限制改用 reply.group_rate_window_sec + reply.group_rate_max_msgs",
    min=0, max=100,
)
defparam(
    "reply.group_rate_window_sec", "群聊每人时间窗口", "int", 60,
    level="basic", group="回复", unit="秒",
    desc="群里同一个人在这个时间窗口内最多能被回多少条",
    min=1, max=3600,
)
defparam(
    "reply.group_rate_max_msgs", "群聊每人最多", "int", 5,
    level="basic", group="回复", unit="条",
    desc="群里同一个人在时间窗口内的回复条数上限；0 = 不限",
    min=0, max=500,
)
defparam(
    "reply.at_all_wake", "被@所有人时也唤醒", "bool", False,
    level="basic", group="回复",
    desc="关闭时只@所有人不会唤醒；打开后才把@所有人当成叫自己",
)
defparam(
    "reply.context_messages", "上下文消息数", "int", 20,
    level="basic", group="回复", unit="条", min=0, max=100,
    desc="每次回复前带最近多少条消息，群聊包含群里其他人的发言；0 表示不带历史",
)
defparam(
    "reply.cooldown_sec", "防抖", "float", 2.0,
    group="回复", unit="秒",
    desc="收到消息后等这么久；期间又有要回的消息就只回最后一条，所有回复都生效",
    min=0, max=300,
)
defparam(
    "reply.long_task_mode", "长任务轮次", "enum", "manual",
    level="basic", group="回复",
    options=[("off", "不开启"), ("manual", "手动轮次"), ("auto", "自动轮次")],
    desc="到单轮时间上限就取消当前 DSH 任务并返回真实进度；手动轮次等你回复继续，自动轮次自动开下一轮",
)
defparam(
    "reply.long_task_max_rounds", "最多自动轮次", "int", 3,
    level="advanced", group="回复", unit="轮",
    desc="自动轮次最多跑几轮，防止无限续跑", min=1, max=10,
)
defparam(
    "reply.followup_sender_only", "接话窗口只接唤醒者", "bool", True,
    level="basic", group="回复",
    desc="开启后，唤醒后的窗口只回复唤醒者；其他人的消息只进入上下文，不触发回复",
)
defparam(
    "reply.followup_sec", "唤醒保持时间", "float", 8.0,
    group="回复", unit="秒",
    desc="一次唤醒词/点名/@ 后的持续时间；普通消息和回复都不续期",
    min=0, max=120,
)
defparam(
    "reply.ignore_stickers", "纯表情不回", "bool", True,
    group="回复",
    desc="只发表情包不回复",
)
defparam(
    "reply.ignore_min_chars", "少于多少字不回", "int", 2,
    group="回复", unit="字",
    desc="只发一两个字时不接",
    min=0, max=20,
)
defparam(
    "reply.ignore_links_only", "纯链接不回", "bool", True,
    group="回复",
    desc="只发链接不回复",
)
defparam(
    "reply.probability", "随机回复概率", "float", 0.0,
    group="回复", unit="%",
    desc="只在「按概率随机」模式下有效",
    min=0, max=1, step=0.05,
    requires="reply.group_mode",
)
defparam(
    "reply.blacklist_words", "屏蔽词", "list", [],
    group="回复",
    desc="消息里含这些词就不回",
)
defparam(
    "reply.relevance_threshold", "相关性阈值", "float", 0.5,
    group="回复",
    desc="只在「判相关性」模式下有效，越高越不容易被勾话",
    min=0, max=1, step=0.05,
    requires="reply.group_mode",
)
defparam(
    "reply.defer_judge", "判不出时问模型", "bool", True,
    group="回复",
    desc="规则判不出来时，花一次极小调用让模型判要不要接；关掉就当作不回",
    requires="reply.group_mode",
)

# ===========================================================================
# 行为
# ===========================================================================

defparam(
    "behavior.enabled", "启用互动行为", "bool", True,
    level="basic", group="行为",
    desc="总开关；开启后才会戳一戳和给群消息贴表情",
)
defparam(
    "behavior.poke_enabled", "被戳时回戳", "bool", True,
    level="basic", group="行为",
    desc="被戳后按概率戳回去；关闭则只正常回复",
)
defparam(
    "behavior.poke_back_rate", "回戳概率", "int", 35,
    level="basic", group="行为", unit="%", min=0, max=100,
    desc="被戳时随机回戳的概率；主人也按这个概率，避免每次都戳",
)
defparam(
    "behavior.poke_stranger", "允许戳陌生人", "bool", True,
    level="basic", group="行为",
    desc="关闭时只对主人和管理员回戳；打开后群成员也会被回戳",
)
defparam(
    "behavior.poke_cooldown_sec", "回戳冷却", "int", 60,
    level="basic", group="行为", unit="秒", min=0, max=3600,
    desc="同一个人短时间内最多被回戳一次",
)
defparam(
    "behavior.react_enabled", "给群消息贴表情", "bool", True,
    level="basic", group="行为",
    desc="回复群消息时，按模型判断/概率给原消息贴一个 QQ 表情回应",
)
defparam(
    "behavior.react_reply_rate", "贴表情触发概率", "int", 30,
    level="basic", group="行为", unit="%",
    desc="每轮回复前，给模型提供贴表情选项的概率；模型有合适表情才贴",
    min=0, max=100,
)
defparam(
    "behavior.react_cooldown_sec", "贴表情冷却", "int", 10,
    level="basic", group="行为", unit="秒", min=0, max=3600,
    desc="同一个群/同一个人两次贴表情的最短间隔",
)
defparam(
    "behavior.max_per_hour", "每小时互动上限", "int", 10,
    level="basic", group="行为", unit="次", min=1, max=200,
    desc="戳一戳和贴表情合计每小时上限，防止刷屏",
)
defparam(
    "behavior.emoji_hints", "表情含义注释", "str", "{}",
    level="advanced", group="行为", hidden=True,
    desc="JSON：表情名 -> 自定义含义；为空时使用默认网络含义",
)
defparam(
    "behavior.emojis", "允许的表情", "list", ['qq_smile', 'qq_tease', 'qq_laugh', 'qq_eat_candy', 'qq_cover', 'qq_peek', 'qq_melon', 'qq_like', 'qq_heart', 'qq_broken', 'qq_angry', 'qq_roll', 'qq_cry', 'qq_wronged', 'qq_shock', 'qq_cool', 'qq_thumb', 'qq_clap', 'qq_bow', 'qq_ok', 'qq_touchfish', 'qq_crack', 'qq_doge', 'qq_salute', 'qq_sweat', 'qq_sleep', 'qq_sad', 'qq_rose', 'qq_question', 'qq_shh', 'qq_goodbye', 'qq_awkward', 'qq_cute', 'lollipop', 'candy', 'bolt'],
    level="basic", group="行为",
    desc="允许用于消息回应的表情名称；模型只能从这里选",
)

# ===========================================================================
# 表情包
# ===========================================================================

defparam(
    "stickers.enabled", "启用表情包", "bool", True,
    level="basic", group="表情",
    desc="总开关；关掉后不发表情、不自动配图、不偷表情",
)
defparam(
    "stickers.qq_sync", "QQ 收藏同步", "bool", True,
    level="basic", group="表情",
    desc="默认开；QQ 收藏和本账号表情库双向互补，确认一侧删除后才删除另一侧",
)
defparam(
    "stickers.collect", "偷表情包", "bool", False,
    level="basic", group="表情",
    desc="收到聊天里的表情时自动收进本账号表情库；默认关",
)
defparam(
    "stickers.auto_send", "回复后自动配表情", "bool", True,
    level="basic", group="表情",
    desc="只在回复成功且本轮没有手动表情时，按概率补一张",
)
defparam(
    "stickers.auto_private", "私聊概率", "int", 6,
    level="advanced", group="表情", unit="%", min=0, max=100,
    desc="私聊回复后自动配表情的概率",
)
defparam(
    "stickers.auto_group", "群聊概率", "int", 12,
    level="advanced", group="表情", unit="%", min=0, max=100,
    desc="群聊回复后自动配表情的概率；按你的设定高于私聊",
)
defparam(
    "stickers.cooldown_sec", "同一聊天冷却", "int", 0,
    level="advanced", group="表情", unit="秒", min=0, max=3600,
    desc="0 = 不冷却；大于 0 时同一聊天两次自动表情的最短间隔",
)
defparam(
    "stickers.collect_per_hour", "每小时最多收", "int", 10,
    level="advanced", group="表情", min=1, max=100,
    desc="偷表情包的每小时上限",
)
defparam(
    "stickers.max_mb", "单张上限", "int", 5,
    level="advanced", group="表情", unit="MB", min=1, max=20,
    desc="表情图片最大体积",
)
defparam(
    "stickers.max_items", "库上限", "int", 1000,
    level="advanced", group="表情", min=50, max=5000,
    desc="每个账号表情库最多保存多少张",
)

# ===========================================================================
# 真实性
# ===========================================================================

defparam(
    "truth.enabled", "真实性优先", "bool", True,
    level="basic", group="真实",
    desc="事实、能力、动作、记忆不许装懂；不知道要说不知道",
)
defparam(
    "truth.work_mode", "工作模式", "enum", "auto",
    level="basic", group="真实",
    options=[("auto", "主人私聊自动识别"), ("always", "始终严格"), ("off", "关闭工作模式")],
    desc="工作/文件/系统话题只讲可验证结果；社交聊天仍可保留语气",
)
defparam(
    "truth.strict_unknown", "不知道就直说", "bool", True,
    level="advanced", group="真实",
    desc="没有记忆/资料/工具结果时明确说不确定",
)
defparam(
    "truth.allow_roleplay", "允许角色扮演和玩笑", "bool", True,
    level="advanced", group="真实",
    desc="可以保留人设语气；但不能用编造事实撑人设",
)
defparam(
    "truth.guard_actions", "拦截假称完成", "bool", True,
    level="advanced", group="真实",
    desc="工作模式没有工具证据却声称已删除/已修改时改成诚实说明",
)
defparam(
    "truth.work_keywords", "工作关键词", "list",
    ["工作", "项目", "代码", "文件", "目录", "删除", "修改", "创建", "发送", "上传", "下载",
     "运行", "命令", "配置", "接口", "数据库", "日志", "测试", "审批", "权限", "任务", "DSH"],
    level="advanced", group="真实",
    desc="自动识别工作模式的关键词",
)

# ===========================================================================
# 媒体
# ===========================================================================

defparam(
    "media.enabled", "读取图片/语音/视频", "bool", True,
    level="basic", group="媒体",
    desc="收到图片、表情包、语音、视频时，默认交由当前平台（Antigravity / DSH）理解",
)
defparam(
    "media.vision_auto", "本地视觉模型探测", "bool", False,
    level="basic", group="媒体",
    desc="开启后探测本机 Ollama / LM Studio 可用的视觉模型",
)
defparam(
    "media.analyze_ambient", "未唤醒也解析媒体", "bool", False,
    level="basic", group="媒体",
    desc="关闭时仅在准备回复时解析图片/语音；视频始终只在被唤醒确认回复后才读取",
)
defparam(
    "media.image_enabled", "读图片/表情包", "bool", True,
    level="basic", group="媒体",
    desc="图片和表情包交给当前平台看图；关闭后只当普通消息",
)
defparam(
    "media.voice_enabled", "读语音条", "bool", True,
    level="basic", group="媒体",
    desc="语音条默认使用当前平台识别，也可切换外部 Whisper 接口或本机脚本",
)
defparam(
    "media.video_enabled", "识别视频", "bool", True,
    level="basic", group="媒体",
    desc="仅在被唤醒确认回复后，优先由当前平台（Antigravity）直接看视频画面与声音",
)
defparam(
    "media.dsh_vision_provider", "DSH 视觉提供方", "str", "deepseek-account",
    level="advanced", group="媒体", hidden=True,
    desc="DSH 视觉使用的 provider；避免沿用当前 DSH 默认模型（可能不可用）",
)
defparam(
    "media.dsh_vision_model", "DSH 视觉模型", "str", "deepseek-flash",
    level="advanced", group="媒体", hidden=True,
    desc="DSH 视觉使用的模型；deepseek-flash 支持图片",
)
defparam(
    "media.vision_mode", "视觉模型", "enum", "dsh",
    level="basic", group="媒体",
    options=[("dsh", "当前平台直接看图"), ("chat", "跟聊天模型一样"), ("custom", "单独视觉接口"), ("off", "不读图")],
    desc="默认直接走当前平台（Antigravity / DSH）看图，不自动拉起本地视觉模型",
)
defparam(
    "media.image_vision_mode", "图片分析模型", "enum", "dsh",
    level="advanced", group="媒体", hidden=True,
    options=[("dsh", "当前平台直接看图"), ("chat", "跟聊天模型一样"), ("custom", "单独视觉接口"), ("off", "不读图")],
    desc="图片/表情包使用；留空或没有单独设置时跟随 media.vision_mode",
)
defparam(
    "media.image_vision_base_url", "图片接口地址", "str", "",
    level="advanced", group="媒体", hidden=True,
    desc="图片单独视觉接口地址；留空跟随回退接口",
)
defparam(
    "media.image_vision_model", "图片模型名", "str", "",
    level="advanced", group="媒体", hidden=True,
    desc="图片单独视觉模型名；留空跟随回退模型",
)
defparam(
    "media.image_vision_api_key", "图片接口密钥", "str", "",
    level="advanced", group="媒体", hidden=True, secret=True,
    desc="图片单独视觉接口密钥；留空表示不需要",
)
defparam(
    "media.video_vision_mode", "视频观看方式", "enum", "dsh",
    level="advanced", group="媒体", hidden=True,
    options=[("dsh", "当前平台直接看视频"), ("chat", "跟聊天模型一样"), ("custom", "单独视觉接口"), ("off", "不看视频")],
    desc="默认由当前平台（Antigravity）直接观看视频画面与声音",
)
defparam(
    "media.video_vision_base_url", "视频接口地址", "str", "",
    level="advanced", group="媒体", hidden=True,
    desc="视频抽帧单独视觉接口地址；留空跟随回退接口",
)
defparam(
    "media.video_vision_model", "视频模型名", "str", "",
    level="advanced", group="媒体", hidden=True,
    desc="视频抽帧单独视觉模型名；留空跟随回退模型",
)
defparam(
    "media.video_vision_api_key", "视频接口密钥", "str", "",
    level="advanced", group="媒体", hidden=True, secret=True,
    desc="视频抽帧单独视觉接口密钥；留空表示不需要",
)
defparam(
    "media.vision_base_url", "视觉接口地址", "str", "",
    level="advanced", group="媒体",
    desc="DSH 模式不用填；其他 OpenAI 兼容视觉接口的 base_url",
)
defparam(
    "media.vision_api_key", "视觉接口密钥", "str", "",
    level="advanced", group="媒体", secret=True,
    desc="单独视觉接口或回退接口的 API Key；DSH 模式可留空",
)
defparam(
    "media.vision_model", "视觉模型名", "str", "",
    level="advanced", group="媒体",
    desc="DSH 模式可留空；单独接口或回退模型的名称",
)
defparam(
    "media.asr_mode", "语音识别方式", "enum", "platform",
    level="basic", group="媒体",
    options=[
        ("platform", "当前平台直接识别"),
        ("custom", "外部语音接口（Whisper）"),
        ("local", "本机 faster-whisper"),
        ("off", "不识别语音"),
    ],
    desc="默认使用当前平台（Antigravity）识别语音，也可按需改选外部 Whisper 接口或本机脚本",
)
defparam(
    "media.asr_base_url", "语音识别接口", "str", "",
    level="advanced", group="媒体",
    desc="OpenAI Whisper 兼容 base_url（语音识别方式选外部接口时使用）",
)
defparam(
    "media.asr_api_key", "语音识别密钥", "str", "",
    level="advanced", group="媒体", secret=True,
    desc="Whisper 兼容接口的 API Key",
)
defparam(
    "media.asr_model", "语音识别模型", "str", "whisper-1",
    level="advanced", group="媒体",
    desc="Whisper 兼容接口的模型名",
)
defparam(
    "media.asr_language", "语音识别语言", "str", "zh",
    level="advanced", group="媒体",
    desc="识别语言，中文一般填 zh",
)
defparam(
    "media.asr_local_python", "本地语音识别 Python", "str", "",
    level="advanced", group="媒体",
    desc="本机 faster-whisper 的 python.exe；留空则不使用本地识别",
)
defparam(
    "media.asr_local_script", "本地语音识别脚本", "str", "",
    level="advanced", group="媒体",
    desc="接收音频路径并输出文字的脚本；配合上面的 Python 使用",
)
defparam(
    "media.ffmpeg_path", "ffmpeg 路径", "str", "ffmpeg",
    level="advanced", group="媒体",
    desc="读视频帧/音轨需要 ffmpeg；填绝对路径或 PATH 里的命令",
)
defparam(
    "media.video_frames", "视频抽帧数", "int", 3,
    level="advanced", group="媒体", min=1, max=6,
    desc="读视频时抽几张图交给视觉模型",
)
defparam(
    "media.max_mb", "单文件上限", "int", 20,
    level="advanced", group="媒体", unit="MB", min=1, max=200,
    desc="图片/语音/视频单个文件最大多少 MB",
)

# ===========================================================================
# 文件
# ===========================================================================

defparam(
    "files.enabled", "启用文件传输", "bool", True,
    level="basic", group="文件",
    desc="接收/发送文件；文件只能进 data/files，不能碰主人其他目录",
)
defparam(
    "files.receive_from", "允许谁发文件", "enum", "owner",
    level="basic", group="文件",
    options=[("owner", "只收主人"), ("whitelist", "白名单"), ("all", "所有人"), ("off", "不收")],
    desc="默认只收主人发的文件；群文件也按这个判断",
)
defparam(
    "files.send_to", "允许发给谁", "enum", "owner",
    level="basic", group="文件",
    options=[("owner", "只发主人"), ("whitelist", "白名单"), ("all", "任何人"), ("off", "不发")],
    desc="默认只允许发给主人私聊",
)
defparam(
    "files.require_approval", "发文件需要审批", "bool", True,
    level="basic", group="文件",
    desc="开启后模型/请求只能生成待审批，主人在面板确认后才真正上传",
)
defparam(
    "files.max_mb", "单文件上限", "int", 20,
    level="advanced", group="文件", unit="MB", min=1, max=200,
    desc="接收和发送都按这个上限",
)
defparam(
    "files.allowed_extensions", "允许的扩展名", "list",
    ["txt", "md", "pdf", "docx", "xlsx", "pptx", "csv", "json", "zip", "png", "jpg", "jpeg", "gif", "webp", "mp3", "wav", "mp4"],
    level="advanced", group="文件",
    desc="白名单；不在列表里的文件拒绝接收/发送",
)
defparam(
    "files.blocked_names", "禁止的文件名", "list",
    [".env", "id_rsa", "id_ed25519", "token", "password", "cookie", "wallet", ".ssh", ".git"],
    level="advanced", group="文件",
    desc="文件名/路径命中这些词直接拒绝",
)
defparam(
    "files.scan_secrets", "扫描敏感内容", "bool", True,
    level="advanced", group="文件",
    desc="发送前扫描私钥、API key、密码等；命中拒绝",
)

# ===========================================================================
# 隐私
# ===========================================================================

defparam(
    "privacy.enabled", "启用隐私隔离", "bool", True,
    level="basic", group="隐私", order=10,
    desc="群聊和别人的私聊不能读取主人私聊/其他私聊的记忆；默认开",
)
defparam(
    "privacy.cross_private", "允许同一个人跨私聊回忆", "bool", False,
    level="advanced", group="隐私", order=40,
    desc="默认关：A 的私聊不能读取 A 在另一个私聊里的内容；开了也只限同一个人自己的私聊",
)
defparam(
    "privacy.profile_detail", "群聊带人物资料", "bool", True,
    level="advanced", group="隐私", order=50,
    desc="允许查人物是谁、昵称、别名和公开画像；这些不是聊天原文",
)
defparam(
    "privacy.documents", "带知识文档", "bool", False,
    level="advanced", group="隐私", order=60,
    desc="知识文档没有会话来源，隐私模式下默认不进群聊/别人私聊",
)
defparam(
    "privacy.block_contacts", "脱敏联系方式", "bool", True,
    level="basic", group="隐私", order=20,
    desc="回复里明确出现手机号/邮箱等联系方式时，用……替换",
)
defparam(
    "privacy.leak_action", "检测到敏感内容", "enum", "refuse",
    level="basic", group="隐私", order=30,
    options=[("refuse", "自动脱敏"), ("off", "只记录不脱敏")],
    desc="回复里出现联系方式或保密词时用……替换，不整段拒答",
)
defparam(
    "privacy.secret_terms", "额外保密词", "list", [],
    level="advanced", group="隐私", order=70,
    desc="这些词/短语在回复里出现时会用……替换",
)

# ===========================================================================
# 聊天
# ===========================================================================

defparam(
    "chat.private_access", "私聊接入", "enum", "all",
    level="basic", group="聊天", order=10,
    options=[("all", "所有人都回"), ("whitelist", "仅白名单"), ("owner", "只回主人"), ("off", "关闭私聊")],
    desc="控制谁能私聊；白名单模式下主人始终允许",
)
defparam(
    "chat.group_access", "群聊接入", "enum", "all",
    level="basic", group="聊天", order=30,
    options=[("all", "所有群"), ("whitelist", "仅白名单群"), ("off", "关闭群聊")],
    desc="控制机器人进入哪些群；关闭后群消息不记录也不回",
)
defparam(
    "chat.owner_title", "主人称呼", "str", "主人",
    level="basic", group="聊天", order=50,
    desc="主人说话时，提示模型这样称呼对方，比如「老板」「哥哥」",
)
defparam(
    "chat.owner_aliases", "主人别名", "list", [],
    level="advanced", group="聊天", order=60,
    desc="主人可能被叫的其他称呼，逗号分隔；只影响提示，不改变主人 QQ 判断",
)

defparam(
    "chat.text_convert_language", "文字单独转换语种", "bool", False,
    level="basic", group="聊天", order=70, hidden=True,
    desc="只改聊天文字回复的语言；与语音的语种设置完全独立",
)
defparam(
    "chat.text_target_language", "文字目标语言", "enum", "zh",
    level="basic", group="聊天", order=71, hidden=True,
    desc="开启文字转语种后，文字回复使用这个语言；语音不受影响",
    options=[("zh", "汉语"), ("en", "English"), ("ja", "日本語")],
)

# ===========================================================================
# 模块
# ===========================================================================

defparam(
    "module.song_enabled", "启用翻唱模块", "bool", False,
    level="basic", group="模块",
    desc="打开后可以搜 B 站视频、提取音频；配好引擎/音色后可 RVC 翻唱",
)
defparam(
    "module.song_engine_url", "翻唱引擎地址", "str", "",
    level="basic", group="模块",
    desc="外部换声服务，POST 音频 + voice/pitch；留空只搜索和导入音色",
)
defparam(
    "module.song_engine_token", "翻唱引擎令牌", "str", "",
    level="advanced", group="模块", secret=True,
    desc="引擎要求鉴权时填，作为 Bearer 发送",
)
defparam(
    "module.song_default_voice", "默认音色", "str", "",
    level="basic", group="模块",
    desc="音色 id，可在翻唱模块里导入 .pth / .index / zip",
)
defparam(
    "module.song_pitch", "默认变调", "int", 0,
    level="basic", group="模块", unit="半音", min=-24, max=24,
    desc="女声原唱一般 0；男声原唱一般 +12",
)
defparam(
    "module.song_owner_only", "只允许主人使用", "bool", True,
    level="advanced", group="模块",
    desc="翻唱任务只接受主人发起的请求",
)
defparam(
    "module.song_timeout_sec", "翻唱超时", "int", 1200,
    level="advanced", group="模块", unit="秒", min=60, max=7200,
    desc="下载 + 换声的总超时",
)
defparam(
    "module.bili_cookie", "B 站 Cookie", "str", "",
    level="advanced", group="模块", secret=True,
    desc="可选；填 SESSDATA 等可提高搜索/取流成功率，不填也能匿名提取",
)

defparam(
    "module.netease_cookie", "网易云 Cookie", "str", "",
    level="advanced", group="模块", secret=True,
    desc="VIP/版权歌需要 MUSIC_U；留空只能搜免费歌",
)

# ===========================================================================
# 人格
# ===========================================================================

defparam(
    "persona.current", "当前人格", "str", "",
    level="basic", group="人格",
    desc="人格卡的 id，在人格页管理",
)
defparam(
    "persona.keyword_enabled", "启用关键词触发", "bool", True,
    level="basic", group="人格",
    desc="命中关键词时按百分比调整人格表现",
)
defparam(
    "persona.state_initial_mood", "初始心情", "float", 0.0,
    group="人格",
    desc="-1 到 1，0 是平静",
    min=-1, max=1, step=0.1,
)
defparam(
    "persona.state_initial_affection", "初始好感", "float", 0.5,
    group="人格",
    desc="对陌生人的默认好感",
    min=0, max=1, step=0.1,
)
defparam(
    "persona.state_initial_energy", "初始精力", "float", 0.7,
    group="人格",
    desc="精力低时话会变少",
    min=0, max=1, step=0.1,
)
defparam(
    "persona.state_decay_rate", "状态回落速度", "float", 0.001,
    group="人格",
    desc="每秒往基准值回落多少，越小越慢",
    min=0, max=0.1, step=0.0005,
)
defparam(
    "persona.raw_budget_chars", "手写区字数预算", "int", 200,
    group="人格", unit="字",
    desc="手写片段拼进 prompt 的总字数上限",
    min=0, max=2000,
)
defparam(
    "persona.owner_full_affection", "主人默认满好感", "bool", True,
    group="关系",
    desc="新主人关系默认好感 1.0；关闭后也按聊天内容变化",
)
defparam(
    "persona.owner_full_familiarity", "主人默认满熟悉度", "bool", True,
    group="关系",
    desc="新主人关系默认熟悉度 1.0；关闭后正常累积",
)
defparam(
    "persona.familiarity_gain_per_reply", "每次回复熟悉度", "float", 0.01,
    group="关系",
    desc="和某个人每聊一次增加多少熟悉度",
    min=0, max=1, step=0.005,
)
defparam(
    "persona.familiarity_decay_per_day", "熟悉度每天衰减", "float", 0.02,
    group="关系",
    desc="不聊天时每天自然下降多少",
    min=0, max=1, step=0.005,
)
defparam(
    "persona.affection_gain_per_reply", "单次好感变化", "float", 0.01,
    group="关系",
    desc="按聊天情绪增减好感；主人满好感时不受影响",
    min=0, max=1, step=0.005,
)
defparam(
    "persona.energy_converge_per_min", "精力每分钟回归", "float", 0.01,
    group="关系",
    desc="没有互动时，精力每分钟向当前生活阶段值靠近多少",
    min=0, max=1, step=0.005,
)
defparam(
    "persona.examples_limit", "带几组示例对话", "int", 2,
    group="人格", unit="组",
    desc="示例效果好但费 token",
    min=0, max=10,
)
defparam(
    "persona.examples_until_turn", "前几轮才带示例", "int", 10,
    group="人格", unit="轮",
    desc="聊久了就不再带示例，省 token",
    min=0, max=100,
)
defparam(
    "persona.switch_cooldown", "切换冷却", "int", 0,
    group="人格", unit="秒",
    desc="防止频繁切人格",
    min=0, max=3600,
)

# ===========================================================================
# 记忆
# ===========================================================================

defparam(
    "memory.enabled", "启用记忆", "bool", True,
    level="basic", group="记忆",
    desc="关掉之后不记也不查",
)
defparam(
    "memory.recall_chars", "上下文长度", "int", 300,
    level="basic", group="记忆", unit="字",
    desc="拼给模型的记忆最多多少字",
    min=50, max=3000,
)
defparam(
    "memory.recent_days", "最近取几天", "int", 7,
    level="basic", group="记忆", unit="天",
    desc="查「最近说了什么」的时间范围",
    min=1, max=90,
)
defparam(
    "memory.episode_retention_days", "原文明细保留", "int", 7,
    level="basic", group="记忆", unit="天",
    desc="超过就标记过期，不物理删",
    min=1, max=365,
)
defparam(
    "memory.distill_enabled", "自动蒸馏", "bool", True,
    level="basic", group="记忆",
    desc="定时把对话提炼成事实和摘要",
)
defparam(
    "memory.profile_chars", "单个人物画像字数", "int", 240,
    group="记忆", unit="字",
    desc="一个人最多带多少字的画像",
    min=50, max=1000,
)
defparam(
    "memory.recent_count", "最近取几条", "int", 5,
    group="记忆", unit="条",
    desc="「最近说了什么」取几条原话",
    min=1, max=30,
)
defparam(
    "memory.facts_limit", "带几条事实", "int", 6,
    group="记忆", unit="条",
    desc="关于这个人带几条已记住的事实",
    min=0, max=30,
)
defparam(
    "memory.fact_retention_days", "事实保留天数", "int", 180,
    group="记忆", unit="天",
    desc="tier 低于 2 的事实在库里留多久",
    min=7, max=3650,
)
defparam(
    "memory.tier1_half_life_days", "短期记忆半衰期（tier1）", "int", 7,
    group="记忆", level="basic", unit="天",
    desc="短期事实：多久不用，权重掉一半（永久档 tier0 不受影响）",
    min=1, max=365,
)
defparam(
    "memory.tier2_half_life_days", "中期记忆半衰期（tier2）", "int", 30,
    group="记忆", level="basic", unit="天",
    desc="中期事实：多久不用，权重掉一半",
    min=1, max=3650,
)
defparam(
    "memory.tier3_half_life_days", "长期记忆半衰期（tier3）", "int", 90,
    group="记忆", level="basic", unit="天",
    desc="长期事实：多久不用，权重掉一半",
    min=1, max=3650,
)
defparam(
    "memory.plasticity_per_hit", "命中延寿系数", "float", 0.5,
    group="记忆", level="basic",
    desc="每被命中一次，遗忘半衰期按 log 增加；0 表示不延寿",
    min=0, max=2, step=0.05,
)
defparam(
    "memory.plasticity_max", "最大延寿倍数", "float", 5.0,
    group="记忆", level="basic", unit="倍",
    desc="可塑性上限：命中再多，半衰期最多乘这个倍数",
    min=1, max=20, step=0.5,
)
defparam(
    "memory.distill_interval_sec", "蒸馏间隔", "int", 180,
    group="记忆", unit="秒",
    desc="多久检查一次有没有要蒸的",
    min=30, max=3600,
    restart=True,
)
defparam(
    "memory.distill_batch", "每次蒸几条", "int", 20,
    group="记忆", unit="条",
    desc="一次喂给模型多少条对话",
    min=1, max=100,
)
defparam(
    "memory.distill_min_chars", "少于多少字不蒸", "int", 10,
    group="记忆", unit="字",
    desc="「嗯」「哦」这种不进队列",
    min=0, max=100,
)
defparam(
    "memory.distill_min_age_sec", "至少多久前的才蒸", "int", 60,
    group="记忆", unit="秒",
    desc="留点时间让话说完，别半句就被蒸掉",
    min=0, max=3600,
)
defparam(
    "memory.emotion_enabled", "情绪判定", "bool", True,
    group="记忆",
    desc="给每条消息打情绪标签",
)
defparam(
    "memory.emotion_rule_threshold", "规则置信度阈值", "float", 0.6,
    group="记忆",
    desc="规则判到这个置信度以上就不调模型",
    min=0, max=1, step=0.05,
)
defparam(
    "memory.emotion_batch", "模型判定批量", "int", 20,
    group="记忆", unit="条",
    desc="一次判多少条，批量省 token",
    min=1, max=100,
)
defparam(
    "memory.emotion_window_days", "情绪基线窗口", "int", 30,
    group="记忆", unit="天",
    desc="用最近多少天算这个人的情绪常态",
    min=1, max=365,
)
defparam(
    "memory.graph_enabled", "联想图", "bool", True,
    group="记忆",
    desc="把人与事连成网，检索时能顺着想到别的",
)
defparam(
    "memory.walk_depth", "游走步数", "int", 2,
    group="记忆", unit="步",
    desc="从一条记忆往外走几步，超过 2 会带出噪音",
    min=1, max=4,
)
defparam(
    "memory.walk_decay", "每步衰减", "float", 0.6,
    group="记忆",
    desc="走一步权重打几折",
    min=0.1, max=1, step=0.05,
)
defparam(
    "memory.walk_min_weight", "剪枝阈值", "float", 0.15,
    group="记忆",
    desc="权重低于这个就不往下走了",
    min=0, max=0.5, step=0.05,
)
defparam(
    "memory.vector_enabled", "向量检索", "bool", True,
    group="记忆",
    desc="开启事实/摘要的向量召回",
)
defparam(
    "memory.embedding_provider", "Embedding 服务", "enum", "off",
    group="向量", level="basic", scope="global",
    desc="ollama：本地；openai：任意 OpenAI 兼容接口；off：本地哈希降级",
    options=[("ollama", "Ollama 本地"), ("openai", "OpenAI 兼容 API"), ("off", "关闭，使用本地哈希")],
    requires="memory.vector_enabled",
)
defparam(
    "memory.embedding_base_url", "Embedding 接口地址", "str", "http://127.0.0.1:11434/v1",
    group="向量", level="basic", scope="global",
    desc="Ollama 默认 http://127.0.0.1:11434/v1；云端填服务商 /v1 地址",
    requires="memory.vector_enabled",
)
defparam(
    "memory.embedding_model", "Embedding 模型", "str", "bge-m3:latest",
    group="向量", level="basic", scope="global",
    desc="Ollama 用 bge-m3:latest；云端按服务商模型名填写",
    requires="memory.vector_enabled",
)
defparam(
    "memory.embedding_api_key", "Embedding API Key", "str", "",
    group="向量", level="basic", scope="global",
    desc="Ollama 留空；云端填 key，只写不读",
    secret=True,
    requires="memory.vector_enabled",
)
defparam(
    "memory.embedding_dim", "向量维度", "int", 1024,
    group="向量", level="basic", scope="global",
    desc="bge-m3=1024；text-embedding-3-small=1536；换模型要重新索引",
    min=64, max=8192,
    requires="memory.vector_enabled",
)
defparam(
    "memory.embedding_batch", "Embedding 批量", "int", 16,
    group="向量", scope="global",
    desc="本地建议 8～16，云端 32～64",
    min=1, max=128,
    requires="memory.vector_enabled",
)
defparam(
    "memory.embedding_timeout_sec", "Embedding 超时", "int", 120,
    group="向量", unit="秒", scope="global",
    desc="本地首次加载模型可能较慢",
    min=5, max=600,
    requires="memory.vector_enabled",
)
defparam(
    "memory.vector_sim_threshold", "相似度建边阈值", "float", 0.85,
    group="记忆",
    desc="两条记忆相似到这个程度就自动连边",
    min=0.5, max=1, step=0.01,
    requires="memory.vector_enabled",
)
defparam(
    "memory.prune_enabled", "自动清理", "bool", True,
    group="记忆",
    desc="定期清掉没用的边和过期的向量",
)

# ===========================================================================
# 语音
# ===========================================================================

defparam(
    "voice.reply_budget_sec", "语音合成预算", "float", 10.0,
    group="语音", unit="秒",
    desc="超过这个时间就只发文字，别让整条回复等 TTS；0 表示不限",
    min=0, max=120, step=0.5,
)
defparam(
    "voice.enabled", "启用语音", "bool", False,
    level="basic", group="语音",
    desc="默认关，开了会占显存",
)
defparam(
    "voice.trigger_mode", "什么时候发语音", "enum", "never",
    level="basic", group="语音",
    desc="默认从不，需要时再开",
    options=[
        ("never", "从不"),
        ("asked", "对方要求时"),
        ("boss_only", "只对主人"),
        ("always", "每条都发"),
    ],
)
defparam(
    "voice.with_text", "文字和语音一起发", "bool", True,
    level="basic", group="语音", hidden=True,
    desc="发送语音时是否保留文字；关闭则只发语音",
)
defparam(
    "voice.reply_mode", "语音发送方式（旧）", "enum", "both",
    level="basic", group="语音", hidden=True,
    options=[
        ("both", "语音+文字一起发"),
        ("voice", "只发语音"),
        ("mixed", "多条里部分转语音"),
    ],
    desc="both 保留文字；voice 只发语音；mixed 只把其中一条转语音",
)
defparam(
    "voice.language_convert", "语音单独转换语种", "bool", False,
    level="basic", group="语音", hidden=True,
    desc="只改合成语音的语言，聊天文字仍按文字设置输出",
)
defparam(
    "voice.target_language", "语音目标语言", "enum", "zh",
    level="basic", group="语音", hidden=True,
    desc="开启语音转语种后，TTS 使用这个语言；文字不受影响",
    options=[("zh", "汉语"), ("en", "English"), ("ja", "日本語")],
)
defparam(
    "voice.convert_rate", "转换概率", "int", 100,
    level="basic", group="语音", unit="%", hidden=True,
    desc="满足触发条件后，这条回复转语音的概率；0 关闭，100 全部",
    min=0, max=100,
)
defparam(
    "voice.engine_url", "引擎地址（本账号）", "str", "",
    level="advanced", group="语音",
    desc="留空用引擎列表里的地址；每个账号可以填自己的 GPT-SoVITS 端口",
)
defparam(
    "voice.default_engine", "默认引擎", "str", "",
    level="basic", group="语音",
    desc="在 config 的 [voice.engines.xxx] 里定义",
)
defparam(
    "voice.min_chars", "至少多少字才发", "int", 6,
    level="basic", group="语音", unit="字",
    desc="太短的话合成出来很怪",
    min=1, max=100,
)
defparam(
    "voice.max_chars", "超过多少字截断", "int", 60,
    level="basic", group="语音", unit="字",
    desc="太长了合成慢，先截断",
    min=10, max=500,
)
defparam(
    "voice.sticky_max_sec", "参考音粘住上限", "int", 1800,
    group="语音", unit="秒",
    desc="同一条参考音最多连用多久。会话内不会每条都换，否则听着像几个人轮着说话。0 表示一直不换",
    min=0, max=86400,
)
defparam(
    "voice.sticky_on_emotion", "情绪变了就换", "bool", True,
    group="语音",
    desc="情绪明显变化时允许切到更合适的参考音",
)
defparam(
    "voice.fallback_engine", "回退引擎", "str", "",
    group="语音",
    desc="主引擎挂了用这个，注意音色会变",
)
defparam(
    "voice.allow_fallback", "允许回退", "bool", True,
    group="语音",
    desc="关掉的话主引擎挂了就发文字",
)
defparam(
    "voice.log_enabled", "记录合成日志", "bool", True,
    group="语音",
    desc="每次合成记一条，方便查哪条参考音效果好",
)

# ===========================================================================
# 工具
# ===========================================================================

defparam(
    "tools.enabled", "启用工具", "bool", False,
    level="basic", group="工具",
    desc="默认关：开了会多几百 token 的工具说明；关着只能聊天，不能记笔记/提醒",
)
defparam(
    "tools.enabled_list", "启用哪些", "list", [],
    level="basic", group="工具",
    desc="留空表示全部启用",
)
defparam(
    "tools.danger_confirm", "危险操作要确认", "bool", True,
    level="basic", group="工具",
    desc="删文件、执行命令这类操作先问一句",
)
defparam(
    "tools.max_per_call", "单次最多挂几个", "int", 5,
    group="工具", unit="个",
    desc="工具定义很占 token，别贪多",
    min=0, max=30,
)
defparam(
    "tools.lazy_select", "按需选工具", "bool", True,
    group="工具",
    desc="只在话题相关时才挂对应工具",
)
defparam(
    "tools.timeout_sec", "工具超时", "int", 30,
    group="工具", unit="秒",
    desc="单个工具最多跑多久",
    min=1, max=600,
)

# ===========================================================================
# 输出
# ===========================================================================

defparam(
    "output.split_enabled", "长回复拆条", "bool", True,
    level="basic", group="输出",
    desc="太长的话拆成几条发，像真人打字",
)
defparam(
    "output.clean_markdown", "去掉 Markdown", "bool", True,
    level="basic", group="输出",
    desc="QQ 不渲染 Markdown，留着反而难看",
)
defparam(
    "output.sticker_enabled", "允许发表情", "bool", True,
    level="basic", group="输出",
    desc="按情绪挑表情包",
)
defparam(
    "output.split_chars", "超过多少字拆", "int", 42,
    group="输出", unit="字", order=10,
    desc="一条消息多长之后开始拆",
    min=10, max=500,
)
defparam(
    "output.split_max", "最多拆几条", "int", 4,
    group="输出", unit="条", order=20,
    desc="拆太多像刷屏",
    min=1, max=20,
)
defparam(
    "output.group_split_chars", "群聊消息字数上限", "int", 50,
    level="basic", group="输出", unit="字", order=11,
    desc="群聊里一条消息超过这个字数就拆；私聊仍按「超过多少字拆」。内容特别长时优先保证条数上限，单条可能略超。",
    min=10, max=500,
)
defparam(
    "output.group_split_max", "群聊拆分条数上限", "int", 3,
    level="basic", group="输出", unit="条", order=21,
    desc="群聊最多拆几条，防止刷屏；私聊不受影响",
    min=1, max=20,
)
defparam(
    "output.part_delay_min", "拆条最小间隔", "float", 0.25,
    group="输出", unit="秒", min=0, max=5, step=0.05, order=30,
    desc="拆成多条时，第一条之后每条前至少等多久",
)
defparam(
    "output.part_delay_max", "拆条最大间隔", "float", 0.7,
    group="输出", unit="秒", min=0, max=5, step=0.05, order=40,
    desc="拆条间隔上限；会按每条长度随机，避免机械连发",
)
defparam(
    "output.filter_words", "屏蔽词", "list", [],
    group="输出",
    desc="回复里出现这些词就替换掉",
)
defparam(
    "output.typing_delay", "模拟打字延迟", "bool", False,
    group="输出",
    desc="按字数等一会儿再发，更像真人",
)

# ===========================================================================
# 安全
# ===========================================================================

defparam(
    "security.owner_qq", "主人 QQ", "str", "",
    level="basic", group="安全", hidden=True,
    desc="主人有全部权限；在运行安全里修改",
)
defparam(
    "security.private_whitelist", "私聊白名单（QQ）", "list", [],
    level="basic", group="聊天", order=20,
    desc="private_access=whitelist 时生效；主人始终允许",
)
defparam(
    "security.group_whitelist", "群白名单（群号）", "list", [],
    level="basic", group="聊天", order=40,
    desc="group_access=whitelist 时生效；留空表示不允许任何群",
)
defparam(
    "security.danger_confirm", "危险操作确认", "bool", True,
    level="basic", group="安全",
    desc="删文件、改配置这类操作前先问一句",
)
defparam(
    "security.approval_mode", "操作审批模式", "enum", "owner_auto",
    level="basic", group="安全", order=15,
    options=[
        ("novabot_auto", "Novabot 自动审批（权限合规直接放行）"),
        ("owner_auto", "主人自动放行，其他人需审批"),
        ("manual_all", "敏感操作全部手动审批"),
        ("deny_all_risky", "无人值守严格拦截"),
    ],
    desc="统一控制 DSH 命令/工具、反重力 Staging 合并及文件外发的审批行为",
)
defparam(
    "security.approval_scopes", "纳入审批管控的动作", "multiselect",
    ["shell", "delete", "file_send"],
    level="basic", group="安全", order=16,
    options=[
        ("shell", "运行终端命令 (shell)"),
        ("delete", "删除工作区文件 (delete)"),
        ("write", "修改/新建工作区文件 (write)"),
        ("file_send", "向外发送本地文件 (file_send)"),
    ],
    desc="仅在需要审批时拦截所选动作；未勾选但在权限 cap 内的动作直接放行",
)
defparam(
    "security.approval_qq_notify", "待审批同步推送主人私聊", "bool", False,
    level="basic", group="安全", order=17,
    desc="产生待审批请求时，给主人 QQ 私聊发通知，可回复 /approve <编号> 或 /reject <编号> 处理",
)
defparam(
    "security.approval_timeout_sec", "审批等待超时", "int", 120,
    level="advanced", group="安全", order=18, unit="秒",
    min=15, max=1800,
    desc="超过等待时间仍未批准则自动按拒绝/回滚处理，防止卡住会话",
)
defparam(
    "runtime.master_enabled", "总开关", "bool", True,
    level="basic", group="安全", hidden=True, scope="global",
    desc="关掉后不向 QQ 发送任何消息，连接和面板仍可用",
)
defparam(
    "runtime.dry_run", "全局试运行", "bool", False,
    level="basic", group="安全", hidden=True, scope="global",
    desc="只写日志，不真正发到 QQ",
)
defparam(
    "runtime.setup_done", "首次设置已完成", "bool", False,
    group="安全", hidden=True, scope="global",
    desc="首次设置向导是否已经完成",
)
defparam(
    "security.panel_remote", "允许远程访问面板", "bool", False,
    group="安全", scope="global",
    desc="关掉只能本机访问",
    restart=True,
)
defparam(
    "platform.token", "平台令牌", "str", "",
    group="安全", scope="global",
    desc="给 /api/platform/* 用的长期令牌，和面板密码分开；留空则退回面板密码",
    secret=True,
)
defparam(
    "security.panel_password", "面板密码", "str", "",
    group="安全", scope="global",
    desc="允许远程访问时必填",
    secret=True,
    restart=True,
)
defparam(
    "security.rate_limit", "远端请求限流", "int", 120,
    group="安全", unit="次/分", scope="global",
    desc="远程/非本机 IP 访问面板 API 每分钟最多调几次（0=不限；本机桌面面板不限流）",
    min=0, max=5000,
)

# ===========================================================================
# 主动私聊
# ===========================================================================

defparam(
    "proactive.enabled", "启用主动私聊", "bool", False,
    level="basic", group="生活",
    desc="关着就不会主动找人；开了也要满足下面的时间和频率条件",
)
defparam(
    "proactive.quiet_start", "安静时段开始", "int", 0,
    level="basic", group="生活", unit="点",
    desc="0~24；0/24 是同一时点；0~24 为全天静默，0~0/24~24 不静默",
    min=0, max=24,
)
defparam(
    "proactive.quiet_end", "安静时段结束", "int", 6,
    level="basic", group="生活", unit="点",
    desc="0~24；0 点和 24 点等价",
    min=0, max=24,
)
defparam(
    "proactive.min_silence_hours", "至少多久没说话", "float", 2.0,
    level="basic", group="生活", unit="小时",
    desc="刚聊完不打扰",
    min=0.5, max=720, step=0.5,
)
defparam(
    "proactive.max_per_day", "每人每天上限", "int", 6,
    level="basic", group="生活", unit="条",
    desc="同一个人一天最多主动几次",
    min=0, max=10,
)
defparam(
    "proactive.score_threshold", "分数门槛", "float", 0.45,
    group="生活",
    desc="低于这个分就不发；调高更挑剔，调低更频繁",
    min=0, max=1, step=0.01,
)
defparam(
    "proactive.tick_sec", "检查间隔", "int", 300,
    group="生活", unit="秒",
    desc="每隔多久算一次",
    min=60, max=3600, restart=True,
)
defparam(
    "proactive.min_messages", "最少消息数", "int", 30,
    group="生活", unit="条",
    desc="收到过这么多条才考虑主动，避免对陌生人搭话",
    min=1, max=10000,
)
defparam(
    "proactive.min_days", "最少认识天数", "int", 2,
    group="生活", unit="天",
    desc="认识太久之前的也不算",
    min=0, max=365,
)
defparam(
    "proactive.active_guard_min", "刚说话不打扰", "int", 10,
    group="生活", unit="分钟",
    desc="对方最近 N 分钟说过话就不插话",
    min=0, max=240,
)
defparam(
    "proactive.owner_enabled", "也找主人", "bool", True,
    group="生活",
    desc="关掉就只找非主人",
)
defparam(
    "proactive.owner_max_per_day", "主人每天上限", "int", 6,
    group="生活", unit="条",
    desc="主人单独的上限",
    min=0, max=20,
)
defparam(
    "proactive.global_max_per_day", "全局每天上限", "int", 15,
    group="生活", unit="条",
    desc="所有账号加起来一天最多发几条",
    min=0, max=100,
)
defparam(
    "proactive.slot_morning", "上午主动次数", "int", 1,
    level="basic", group="生活", unit="次",
    desc="08:00–11:00 每个人最多主动几次；0 = 这个时段不发",
    min=0, max=5,
)
defparam(
    "proactive.slot_noon", "中午主动次数", "int", 1,
    level="basic", group="生活", unit="次",
    desc="11:00–14:00 每个人最多主动几次；0 = 这个时段不发",
    min=0, max=5,
)
defparam(
    "proactive.slot_afternoon", "下午主动次数", "int", 2,
    level="basic", group="生活", unit="次",
    desc="14:00–18:00 每个人最多主动几次；0 = 这个时段不发",
    min=0, max=5,
)
defparam(
    "proactive.slot_evening", "晚上主动次数", "int", 2,
    level="basic", group="生活", unit="次",
    desc="18:00–23:00 每个人最多主动几次；0 = 这个时段不发",
    min=0, max=5,
)
defparam(
    "proactive.wait_reply_hours", "等回复多久", "int", 24,
    group="生活", unit="小时",
    desc="超过这个时间没回，算被无视并进入退避",
    min=1, max=240,
)
defparam(
    "proactive.interval_hours", "回复后再找间隔", "int", 1,
    group="生活", unit="小时",
    desc="对方回复后，至少隔这么久才可能再主动",
    min=0, max=720,
)
defparam(
    "proactive.backoff_base_days", "被无视后降频", "int", 2,
    group="生活", unit="次",
    desc="被无视后每天上限降低几次，最多降两档",
    min=1, max=4,
)
defparam(
    "proactive.max_chars", "消息长度上限", "int", 60,
    group="生活", unit="字",
    desc="太长显得像小作文",
    min=10, max=200,
)
defparam(
    "proactive.habit_days", "习惯统计天数", "int", 30,
    group="生活", unit="天",
    desc="用最近多少天的消息学作息",
    min=3, max=365,
)
defparam(
    "proactive.dry_run", "只算不发", "bool", False,
    group="生活",
    desc="调试用：算出该找谁、说什么，但不真的发出去",
)
defparam(
    "proactive.only_owner", "只找主人", "bool", False,
    group="生活",
    desc="开了就完全不碰其他人",
)
defparam(
    "proactive.tick_timeout_sec", "单轮扫描超时", "int", 420,
    group="生活", level="advanced", unit="秒",
    desc="单轮主动生活扫描与生成的最长耗时，超时后自动放弃本轮防止阻塞",
    min=60, max=3600,
)

# ===========================================================================
# 界面
# ===========================================================================

defparam(
    "server.port", "端口", "int", 19100,
    level="basic", group="界面", unit="", scope="global",
    desc="网页面板的端口",
    min=1024, max=65535,
    restart=True,
)
defparam(
    "server.host", "监听地址", "str", "127.0.0.1",
    group="界面", scope="global",
    desc="改成 0.0.0.0 才能局域网访问",
    restart=True,
)
defparam(
    "server.timezone", "时区", "str", "Asia/Shanghai",
    group="界面", scope="global",
    desc="时间显示和统计用，服务器在别的时区也不会错",
    restart=True,
)
defparam(
    "server.log_level", "日志级别", "enum", "info",
    group="界面", scope="global",
    desc="排查问题时调到 debug",
    options=[("debug", "debug"), ("info", "info"), ("warning", "warning"), ("error", "error")],
)

# ===========================================================================
# 调试
# ===========================================================================

defparam(
    "debug.token_log", "记录 token 用量", "bool", True,
    group="调试", scope="global",
    desc="每次模型调用记一条，能看出钱花在哪",
)
defparam(
    "debug.decision_log", "记录决策日志", "bool", False,
    group="调试", scope="global",
    desc="记下每条消息为什么回为什么不回",
)
defparam(
    "debug.memory_log", "记录检索结果", "bool", False,
    group="调试", scope="global",
    desc="记下每次检索取了哪几条，调记忆时用",
)
defparam(
    "debug.log_retention_days", "日志保留天数", "int", 7,
    group="调试", unit="天", scope="global",
    desc="超过就删",
    min=1, max=365,
)

# ===========================================================================
# B 站模块
#
# 全部 hidden：不占通用设置页，由「模块 → B站」自己渲染。
# 每个 key 都必须在 app/bilibili/config.py 里被字面量读一次，
# 否则 tests/test_params_wired.py 会拦下来。
# ===========================================================================

defparam(
    "bili.enabled", "启用 B 站模块", "bool", False,
    group="模块", hidden=True, order=100,
    desc="模块页的总开关；关掉时一个请求都不发",
)
defparam(
    "bili.dry_run", "演练模式", "bool", True,
    group="模块", hidden=True, order=101,
    desc="只生成草稿写日志，不真的点赞和发评论",
)
defparam(
    "bili.active_hours", "活跃时段", "str", "09:00-23:30",
    group="模块", hidden=True, order=102,
    desc="只有这个时段内才刷，支持跨零点（20:00-02:00）",
)
defparam(
    "bili.sessions_per_day", "每天会话数", "int", 3,
    group="模块", hidden=True, order=103, unit="次", min=1, max=8,
    desc="一天分几段刷，比每小时均匀动作更像人",
)
defparam(
    "bili.feed_sources", "视频来源", "multiselect", ["rcmd", "hot"],
    group="模块", hidden=True, order=104,
    desc="首页推荐需要登录；热门匿名可用",
    options=[("rcmd", "首页推荐"), ("hot", "热门"), ("follow", "关注动态"),
             ("search", "关键词搜索"), ("up", "指定 UP")],
)
defparam(
    "bili.search_keywords", "搜索关键词", "list", [],
    group="模块", hidden=True, order=105,
    desc="来源里勾了「关键词搜索」才用，逗号分隔",
)
defparam(
    "bili.follow_uids", "指定 UP 主", "list", [],
    group="模块", hidden=True, order=106,
    desc="来源里勾了「指定 UP」才用，填 UID",
)
defparam(
    "bili.block_tids", "屏蔽分区", "list", [],
    group="模块", hidden=True, order=107,
    desc="分区 tid，逗号分隔；这些分区的视频直接跳过",
)
defparam(
    "bili.block_keywords", "屏蔽关键词", "list",
    ["广告", "加群", "引流", "抽奖", "代练"],
    group="模块", hidden=True, order=108,
    desc="标题或简介命中就跳过",
)
defparam(
    "bili.watch_min_sec", "最短观看", "int", 45,
    group="模块", hidden=True, order=109, unit="秒", min=0, max=600,
    desc="停留少于这个时间不算看过，也不会点赞",
)
defparam(
    "bili.watch_max_sec", "单条最长停留", "int", 600,
    group="模块", hidden=True, order=110, unit="秒", min=30, max=3600,
    desc="再长的视频也只等这么久，避免占着不放",
)
defparam(
    "bili.report_progress", "上报观看进度", "bool", False,
    group="模块", hidden=True, order=111,
    desc="打开后观看历史会留记录，同时给这条视频记一次播放；默认关",
)
defparam(
    "bili.like_enabled", "自动点赞", "bool", True,
    group="模块", hidden=True, order=112,
    desc="看完再决定，不是见一个赞一个",
)
defparam(
    "bili.like_rate", "点赞概率", "float", 0.35,
    group="模块", hidden=True, order=113, min=0, max=1, step=0.05,
    desc="满足条件后仍按概率决定，降低机械感",
)
defparam(
    "bili.like_daily_max", "每天最多点赞", "int", 12,
    group="模块", hidden=True, order=114, unit="次", min=0, max=50,
    desc="硬上限，设置填再大也会被代码截断",
)
defparam(
    "bili.like_min_interval_sec", "点赞最小间隔", "int", 300,
    group="模块", hidden=True, order=115, unit="秒", min=0, max=7200,
    desc="两次点赞之间至少隔这么久",
)
defparam(
    "bili.comment_enabled", "自动评论", "bool", True,
    group="模块", hidden=True, order=116,
    desc="需要能写字的模型；只有 Agent 桥时不会自动评",
)
defparam(
    "bili.comment_daily_max", "每天最多评论", "int", 3,
    group="模块", hidden=True, order=117, unit="条", min=0, max=10,
    desc="少而稳，多了必被风控",
)
defparam(
    "bili.comment_min_interval_sec", "评论最小间隔", "int", 2700,
    group="模块", hidden=True, order=118, unit="秒", min=0, max=21600,
    desc="两条评论之间的冷却",
)
defparam(
    "bili.comment_min_age_sec", "视频最短发布时长", "int", 3600,
    group="模块", hidden=True, order=119, unit="秒", min=0, max=86400,
    desc="太新的不评，避免抢前排",
)
defparam(
    "bili.comment_style", "评论风格", "enum", "casual",
    group="模块", hidden=True, order=120,
    desc="影响提示词，不影响硬规则",
    options=[("casual", "口语短句"), ("tease", "吐槽"), ("question", "提问"),
             ("praise", "夸夸")],
)
defparam(
    "bili.reply_enabled", "自动回评论", "bool", True,
    group="模块", hidden=True, order=121,
    desc="别人回复它时，接着聊一句",
)
defparam(
    "bili.reply_daily_max", "每天最多回复", "int", 10,
    group="模块", hidden=True, order=122, unit="条", min=0, max=30,
    desc="含楼中楼，超额就停",
)
defparam(
    "bili.reply_delay_sec", "回复延迟", "int", 600,
    group="模块", hidden=True, order=123, unit="秒", min=0, max=86400,
    desc="收到回复后等一会儿再回，别秒回",
)
defparam(
    "bili.reply_max_rounds", "同一楼最多来回", "int", 3,
    group="模块", hidden=True, order=124, unit="轮", min=1, max=10,
    desc="防止和一个陌生人吵起来",
)
defparam(
    "bili.warmup_days", "养护期", "int", 3,
    group="模块", hidden=True, order=125, unit="天", min=0, max=30,
    desc="刚登录的号先只看不写，降低被风控的概率",
)
defparam(
    "bili.llm_model", "写评论用模型", "str", "",
    group="模块", hidden=True, order=126,
    desc="留空用 llm.cheap，再空用 llm.default",
)
defparam(
    "bili.dsh_model", "评论 DSH 模型", "enum", "",
    group="模块", hidden=True, order=130,
    desc="走 DSH 会话时用哪个模型；空=跟随设置里的 DSH 模型",
    options=[("", "跟随设置"), ("deepseek-flash", "DeepSeek-V4.1-Flash"),
             ("deepseek-v4-pro", "DeepSeek-V4-Pro")],
)
defparam(
    "bili.dsh_effort", "评论思考挡位", "enum", "",
    group="模块", hidden=True, order=131,
    desc="空=跟随设置；评论短，用 Low 就够",
    options=[("", "跟随设置"), ("low", "Low"), ("high", "High"), ("max", "Max")],
)
defparam(
    "bili.pause_until", "暂停到", "float", 0.0,
    group="模块", hidden=True, order=127, min=0,
    desc="熔断时间戳，由代码写，不用手改",
)
defparam(
    "bili.owner_only", "手动操作只允许主人", "bool", True,
    group="模块", hidden=True, order=128,
    desc="以后接聊天指令时用；网页面板本身只有本机能开",
)
defparam(
    "bili.retention_days", "记录保留", "int", 90,
    group="模块", hidden=True, order=129, unit="天", min=7, max=365,
    desc="「看过的视频」保留多久，超期自动清",
)

# ===========================================================================
# B 站直播模块
#
# 同样全部 hidden，只在「模块 → B 站直播」里渲染。
# 每个 key 都必须在 app/bililive/config.py 里被字面量读一次。
# ===========================================================================

defparam(
    "live.enabled", "启用直播模块", "bool", False,
    group="模块", hidden=True, order=200,
    desc="模块页的总开关；关掉时不连弹幕、不占音频设备",
)
defparam(
    "live.mode", "直播模式", "enum", "assist",
    group="模块", hidden=True, order=201,
    desc="辅助：主播自己推流，我只出声音；独立：我自己推流",
    options=[("assist", "辅助直播"), ("standalone", "独立直播")],
)
defparam(
    "live.room_id", "直播间号", "str", "",
    group="模块", hidden=True, order=202,
    desc="数字房间号或直播间链接，绑定后自动换成长号",
)
defparam(
    "live.auto_connect", "启动时自动连接", "bool", True,
    group="模块", hidden=True, order=203,
    desc="模块开着、绑定过房间，启动后自动连弹幕",
)
defparam(
    "live.dry_run", "演练模式", "bool", True,
    group="模块", hidden=True, order=204,
    desc="只显示「会说什么」，不出声、不推流",
)
defparam(
    "live.reply_rate", "回复概率", "float", 0.25,
    group="模块", hidden=True, order=210, min=0, max=1, step=0.05,
    desc="弹幕不是每条都回，按概率抽",
)
defparam(
    "live.reply_cooldown_sec", "同一人冷却", "int", 60,
    group="模块", hidden=True, order=211, unit="秒", min=0, max=3600,
    desc="同一个人两次被回之间至少隔这么久",
)
defparam(
    "live.reply_hourly_max", "每小时上限", "int", 60,
    group="模块", hidden=True, order=212, unit="条", min=0, max=300,
    desc="防止一直说个不停",
)
defparam(
    "live.reply_max_chars", "单条字数上限", "int", 40,
    group="模块", hidden=True, order=213, unit="字", min=10, max=120,
    desc="TTS 太长会被掐，也盖住主播",
)
defparam(
    "live.reply_delay_ms", "合并窗口", "int", 300,
    group="模块", hidden=True, order=214, unit="毫秒", min=0, max=2000,
    desc="一波弹幕进来先等这么久，只回最高分那条",
)
defparam(
    "live.at_always", "@ 必回", "bool", True,
    group="模块", hidden=True, order=215,
    desc="被 @ 时不看概率直接回",
)
defparam(
    "live.gift_thanks", "礼物必谢", "bool", True,
    group="模块", hidden=True, order=216,
    desc="礼物 / 上舰 / SC 优先回",
)
defparam(
    "live.block_words", "禁语", "list",
    ["政治", "台独", "港独", "六四", "法轮", "投资", "理财", "贷款",
     "加群", "微信", "QQ群", "代练", "刷单", "博彩", "赌博"],
    group="模块", hidden=True, order=217,
    desc="弹幕命中就不念；生成的内容命中也不发",
)
defparam(
    "live.audio_mode", "声音输出", "enum", "auto",
    group="模块", hidden=True, order=220,
    desc="虚拟声卡延迟最低；OBS 浏览器源零安装",
    options=[("auto", "自动"), ("cable", "虚拟声卡"), ("browser", "OBS 浏览器源"),
             ("obs_media", "OBS 媒体源")],
)
defparam(
    "live.audio_device", "输出设备", "str", "",
    group="模块", hidden=True, order=221,
    desc="留空用系统默认；虚拟声卡选 CABLE Input",
)
defparam(
    "live.audio_buffer_ms", "播放缓冲", "int", 120,
    group="模块", hidden=True, order=222, unit="毫秒", min=20, max=1000,
    desc="小一点更实时，太小会爆音",
)
defparam(
    "live.tts_voice", "音色", "str", "",
    group="模块", hidden=True, order=223,
    desc="留空跟随人格卡；填参考音 id",
)
defparam(
    "live.tts_speed", "语速", "float", 1.0,
    group="模块", hidden=True, order=224, min=0.5, max=2.0, step=0.05,
    desc="直播里稍快一点更自然",
)
defparam(
    "live.volume", "音量", "float", 1.0,
    group="模块", hidden=True, order=225, min=0, max=1.5, step=0.05,
    desc="相对音量，不改引擎参数",
)
defparam(
    "live.warmup_phrases", "预合成常用语", "list",
    ["欢迎来到直播间", "谢谢你的礼物", "嗯嗯，我在听", "晚安，早点休息"],
    group="模块", hidden=True, order=226,
    desc="启动时先合成好，之后命中就是 0 延迟",
)
defparam(
    "live.allow_interrupt", "允许打断", "enum", "gift",
    group="模块", hidden=True, order=227,
    desc="SC/上舰可以打断正在说的话",
    options=[("never", "不打断"), ("gift", "礼物/SC 可打断"), ("any", "都可以")],
)
defparam(
    "live.obs_ws_url", "OBS WebSocket", "str", "",
    group="模块", hidden=True, order=230,
    desc="可选：ws://127.0.0.1:4455，用来同步字幕/切场景",
)
defparam(
    "live.obs_ws_password", "OBS WebSocket 密码", "str", "",
    group="模块", hidden=True, order=231, secret=True,
    desc="obs-websocket 的密码",
)
defparam(
    "live.obs_text_source", "OBS 字幕源", "str", "",
    group="模块", hidden=True, order=232,
    desc="文本源的名称，每说一句就更新",
)
defparam(
    "live.stream_url", "推流地址", "str", "",
    group="模块", hidden=True, order=240, secret=True,
    desc="独立直播用；从直播姬/开播页复制",
)
defparam(
    "live.stream_key", "推流码", "str", "",
    group="模块", hidden=True, order=241, secret=True,
    desc="独立直播用；和推流地址一起复制",
)
defparam(
    "live.stream_bg", "直播画面", "str", "",
    group="模块", hidden=True, order=242,
    desc="背景图或循环视频路径；留空用纯色",
)
defparam(
    "live.stream_width", "画面宽", "int", 1920,
    group="模块", hidden=True, order=243, unit="px", min=640, max=2560,
    desc="独立直播分辨率",
)
defparam(
    "live.stream_height", "画面高", "int", 1080,
    group="模块", hidden=True, order=244, unit="px", min=360, max=1440,
    desc="独立直播分辨率",
)
defparam(
    "live.stream_fps", "帧率", "int", 30,
    group="模块", hidden=True, order=245, unit="fps", min=10, max=60,
    desc="静态画面 30 就够",
)
defparam(
    "live.stream_bitrate", "码率", "int", 2500,
    group="模块", hidden=True, order=246, unit="kbps", min=500, max=8000,
    desc="B 站建议 2500–4000",
)
defparam(
    "live.stream_subtitle", "烧字幕", "bool", True,
    group="模块", hidden=True, order=247,
    desc="独立直播时把说的话烧在画面上",
)
defparam(
    "live.llm_model", "回复用模型", "str", "",
    group="模块", hidden=True, order=250,
    desc="留空用 llm.cheap；只有 Agent 桥时不会自动生成",
)
defparam(
    "live.dsh_model", "回复 DSH 模型", "enum", "",
    group="模块", hidden=True, order=252,
    desc="走 DSH 会话时用哪个模型；空=跟随设置里的 DSH 模型",
    options=[("", "跟随设置"), ("deepseek-flash", "DeepSeek-V4.1-Flash"),
             ("deepseek-v4-pro", "DeepSeek-V4-Pro")],
)
defparam(
    "live.dsh_effort", "回复思考挡位", "enum", "",
    group="模块", hidden=True, order=253,
    desc="空=跟随设置；直播要快，建议 Low",
    options=[("", "跟随设置"), ("low", "Low"), ("high", "High"), ("max", "Max")],
)
defparam(
    "live.compact_turns", "直播会话多少轮压缩", "int", 20,
    group="模块", hidden=True, order=254, unit="轮", min=1, max=200,
    desc="直播固定用一个 DSH 会话，到这么多轮就压缩，不换会话",
)
defparam(
    "live.log_retention_days", "弹幕保留", "int", 7,
    group="模块", hidden=True, order=251, unit="天", min=1, max=30,
    desc="弹幕日志保留几天，超期清掉",
)

# ── 网络资源搜索与下载分发 ──────────────────────────────────────────────────
defparam(
    "resources.enabled", "启用网络资源搜索与下载分发", "bool", True,
    group="文件", level="basic", order=300,
    desc="允许 Bot 后台异步下载网上图片、视频、文件并通过网关智能分发（大文件自动走文件传输模块，不占会话）",
)
defparam(
    "resources.image_inline_mb", "图片直发上限", "float", 5.0,
    group="文件", level="basic", order=301, unit="MB", min=0.5, max=30.0,
    desc="小于等于此大小的图片直接走 QQ 图片消息发送；超过则转交文件传输模块",
)
defparam(
    "resources.video_inline_mb", "视频直发上限", "float", 20.0,
    group="文件", level="basic", order=302, unit="MB", min=1.0, max=100.0,
    desc="小于等于此大小的 MP4 视频直接走 QQ 视频消息发送；超过则转交文件传输模块",
)
defparam(
    "resources.guest_max_mb", "群友下载文件大小上限", "float", 50.0,
    group="文件", level="basic", order=303, unit="MB", min=1.0, max=500.0,
    desc="非主人（群友）触发下载的单个资源上限；超过此大小自动中止下载，直接发送原链接",
)
defparam(
    "resources.owner_max_mb", "主人下载文件大小上限", "float", 200.0,
    group="文件", level="advanced", order=304, unit="MB", min=10.0, max=2048.0,
    desc="主人触发下载的单个资源上限；超过则直接发送原链接",
)



