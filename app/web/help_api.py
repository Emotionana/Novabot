"""帮助中心、新设备安装索引与一键 AI 自动安装提示词接口。

路由前缀：/api/help
"""

from __future__ import annotations

import contextlib
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from pydantic import BaseModel

from ..env_check import (
    ROOT,
    get_install_job,
    inspect_base_plugins,
    inspect_environment,
    install_base_plugin,
    start_install_job,
)

router = APIRouter(prefix="/api/help", tags=["help"])


MODULE_GUIDES: list[dict] = [
    {
        "id": "overview",
        "group": "监控与日常",
        "title": "运行概览",
        "page": "overview",
        "sub_tab": "",
        "summary": "全局总开关、试运行（Dry-run）开关、链路状态、今日消息/Token 统计与主动搭话速览。",
        "how_to_enable": "默认常驻。新设备首次配置完成后，在此关闭「试运行」才会真正向 QQ 发送消息。",
        "tips": [
            "顶栏「全部」视图可统一看整体状态；切换具体 Bot 标签可单独管理该账号。",
            "顶栏「快搜 (Ctrl+K)」可直达任意页面和 400+ 系统参数。",
        ],
        "keywords": "总开关 试运行 统计 概览 监控",
    },
    {
        "id": "workbench",
        "group": "监控与日常",
        "title": "工作台（笔记 · 提醒 · 知识库 · 巡检）",
        "page": "workbench",
        "sub_tab": "",
        "summary": "管理主人私人笔记、定时到点提醒（后台每 30 秒自动触发）、文档知识库（MD/TXT/PDF/DOCX）以及全模块健康巡检。",
        "how_to_enable": "网页端随时可用；若要让 Bot 在聊天里自主记笔记/设提醒，请在「对话与行为」或参数表开启 tools.enabled。",
        "tips": [
            "导入文档到知识库后，聊天提问会自动按关键词召回片段并附带来源行号。",
            "定时提醒到点直接由后台服务发回原会话，不消耗模型 Token。",
        ],
        "keywords": "笔记 提醒 知识库 文档 PDF Word 巡检 工具",
    },
    {
        "id": "platform",
        "group": "智能与安全",
        "title": "模型与联动",
        "page": "platform",
        "sub_tab": "",
        "summary": "配置聊天模型底座（DSH 原生及 DSH 内全部自定义 API / 反重力 Antigravity CLI / TRAE 桥接 / OpenAI 兼容 API / Ollama），支持三场景路由与故障转移。",
        "how_to_enable": "选定底座后可直接点「刷新模型 / 自动拉取模型」实时发现可用模型（支持读取 DSH 自定义 API、调用 agy models、拉取 OpenAI /models 或 Ollama /api/tags），再点连通性测试即可。",
        "tips": [
            "DSH 卡片切换到「DSH 全部已接模型」即可直接选用你在 DSH 里接入的任意第三方 API 模型。",
            "反重力卡片会自动调用 agy models 同步你账号下最新可用模型；OpenAI 兼容与 Ollama 支持一键拉取模型下拉选择。",
        ],
        "keywords": "模型 LLM API DeepSeek Ollama Antigravity DSH TRAE 联动 桥接 刷新模型 自动检测 agy",
    },
    {
        "id": "chat",
        "group": "智能与安全",
        "title": "对话、防抖、互动与表情包",
        "page": "chat",
        "sub_tab": "",
        "summary": "控制私聊/群聊回复策略、消息防抖合并、群聊唤醒窗口、自然拆条、戳一戳/贴表情回应，以及每账号独立表情包库与 QQ 收藏双向同步。",
        "how_to_enable": "按账号生效；群聊防抖由 reply.cooldown_sec 控制，唤醒续聊由 reply.followup_sec 控制。",
        "tips": [
            "表情包支持视觉模型自动理解含义与情绪，打上「不随机」标签后不会在随机配图里误发。",
            "群聊被 @ 或叫名字后进入唤醒窗口，回复完成会刷新窗口时间，方便连续追问。",
        ],
        "keywords": "聊天 防抖 合并 唤醒 拆条 戳一戳 表情包 QQ收藏同步",
    },
    {
        "id": "permissions",
        "group": "智能与安全",
        "title": "权限分级、审批与隐私隔离",
        "page": "permissions",
        "sub_tab": "",
        "summary": "配置主人 QQ、私聊/群聊白名单、能力档位（读/写/删除/终端/联网/发文件/群管等）、统一审批策略与跨会话隐私隔离边界。",
        "how_to_enable": "默认开启隐私隔离（privacy.enabled=true），修改权限档位与名单后实时热生效，无需重启。",
        "tips": [
            "跨群、跨私聊、跨账号的对话记忆默认严格隔离，防止把主人私聊内容泄露到群聊。",
            "可点顶栏「试聊模拟」预览任意 QQ 在任意群/私聊下命中的权限档位与路由策略。",
        ],
        "keywords": "权限 隐私 隔离 白名单 主人 审批 沙箱 安全",
    },
    {
        "id": "persona",
        "group": "角色与记忆",
        "title": "人格卡、生活作息与主动私聊",
        "page": "persona",
        "sub_tab": "",
        "summary": "创建和编辑账号专属人格卡（身份/背景/说话方式/示例/触发关键词/动态状态），配置一周作息表与按作息/活跃度打分的主动私聊。",
        "how_to_enable": "在「人格卡」新建并设为当前人格；「生活与主动」里可按账号单独开启 proactive.enabled 并设置安静时段与每日上限。",
        "tips": [
            "动态心情/精力/耐心状态会实时注入提示词，也会随模型返回的情感参数演化。",
            "主动私聊内置防打扰退避、多时段配额与重复检测，建议先点「预览」再开启自动发送。",
        ],
        "keywords": "人格 角色 唤醒词 关系 好感 作息 生活 主动私聊 搭话",
    },
    {
        "id": "voice",
        "group": "角色与记忆",
        "title": "语音合成 (TTS) 与多模态媒体",
        "page": "voice",
        "sub_tab": "",
        "summary": "接入 GPT-SoVITS / CosyVoice / OpenAI 兼容 / 自定义 HTTP 语音引擎，按情绪与字数自动挑选参考音；配置看图视觉模型、本地 Whisper 语音转写与视频抽帧。",
        "how_to_enable": "在「语音引擎」添加引擎地址与参考音并开启 voice.enabled；修改引擎参数会热重载全部账号。",
        "tips": [
            "给不同参考音标上情绪标签（开心/委屈/生气/温柔等），模型返回的实时情绪会自动切换到对应语气参考音。",
            "看图与视频理解支持单独指定视觉模型（含本地 Ollama 视觉模型）；在帮助中心一键补装的便携版 ffmpeg（imageio-ffmpeg）会自动被视频抽帧与语音转写识别，无需手动配置 PATH。",
        ],
        "keywords": "语音 TTS GPT-SoVITS CosyVoice 参考音 视觉 看图 OCR 视频 ASR Whisper",
    },
    {
        "id": "memory",
        "group": "角色与记忆",
        "title": "长期记忆、蒸馏摘要与人物画像",
        "page": "memory",
        "sub_tab": "",
        "summary": "海马体原话、新皮层长期事实与阶段摘要、人物画像与好感熟悉度、杏仁核情绪与基线、联想图谱以及本地/Ollama 向量检索。",
        "how_to_enable": "记忆默认开启；后台蒸馏由 memory.distill_enabled 控制（有积压时自动缩短间隔追赶），向量检索支持 BGE-M3 等嵌入模型。",
        "tips": [
            "开启顶部「编辑保险」后可直接修改或软删错误记忆，同时自动清理或更新对应向量。",
            "每小时维护会自动刷新人物情绪基线、清理过期记忆与失效向量。",
        ],
        "keywords": "记忆 摘要 蒸馏 事实 人物 画像 情绪 向量 embedding",
    },
    {
        "id": "gateway",
        "group": "通道与系统",
        "title": "QQ 账号接入、自定义网关协议与扩展模块",
        "page": "gateway",
        "sub_tab": "",
        "summary": "多账号 OneBot v11 连接管理、自定义网关协议配置（消息格式 / 群名片路径 / Token 鉴权方式 / 附加请求头 / 正反向 WS）、本机 SnowLuma/NapCat 检测与自动拉起、安全文件传输沙箱、B 站自动互动、B 站直播伴侣与 B 站翻唱。",
        "how_to_enable": "自行启动 QQ 协议端后添加机器人账号并打开「接入总开关」；若使用第三方/自建协议，可在「网关协议配置」点击「+ 新增自定义协议」。",
        "tips": [
            "支持自定义任意网关协议的 array/CQ 码格式、card_path、Header/Query 鉴权与默认连接/监听地址，新增和编辑账号均可直接切换。",
            "已安装或正在运行的 SnowLuma（含 Lite 版）与 NapCatQQ 会自动被检测发现，无论是否改过文件夹名或装在自定义目录。",
            "文件传输限定在 data/files/{inbox,outbox} 沙箱内，自动扫描密钥/敏感文件名并支持审批外发；视频下载建议在帮助窗口补装 yt-dlp。",
        ],
        "keywords": "QQ 账号 OneBot 自定义协议 网关 SnowLuma NapCat 文件传输 沙箱 B站 直播 翻唱",
    },
    {
        "id": "settings",
        "group": "通道与系统",
        "title": "系统安全、备份恢复与全量参数总表",
        "page": "settings",
        "sub_tab": "",
        "summary": "外观主题、面板密码与远程访问保护、API 限流、一键整机备份与安全暂存恢复，以及 400+ 参数的全局/账号级分层浏览与修改。",
        "how_to_enable": "面板默认仅监听 127.0.0.1；若需局域网/远程访问，请先设置面板密码再打开远程开关。",
        "tips": [
            "导入备份不会在运行中覆盖正在打开的数据库，而是暂存到 data/.restore 并在下次重启前安全替换且保留 pre-restore 回滚副本。",
            "支持导出与排查全部参数覆盖，全局修改与单账号覆盖互不干扰。",
        ],
        "keywords": "设置 参数 主题 备份 恢复 密码 安全 限流 远程",
    },
]


FAQS: list[dict] = [
    {
        "q": "新电脑第一次双击启动失败、卡在安装依赖或提示找不到 Python / Python 3.14+ 不兼容怎么办？",
        "a": "新版「启动Novabot.bat」会自动优先选 Python 3.11–3.13；缺失 Python 或在 3.14/3.15 装依赖失败时会自动尝试用 winget 安装最稳定的 Python 3.12 并重建 .venv，PyPI 超时自动切清华镜像。若运行在 3.14/3.15，桌面端也会自动用 Edge 独立应用窗口打开，且帮助中心「环境自检」提供一键安装 Python 3.12 按钮。",
    },
    {
        "q": "怎么自动检测 DSH 里接的其他 API、反重力最新模型，或自己已有的 SnowLuma / NapCat？",
        "a": "在「模型与联动」页：DSH 卡片可切「DSH 全部已接模型」并点「刷新模型」自动识别你在 DSH 配置的所有自定义 API；反重力卡片点「刷新模型」会实时调用 agy models；OpenAI 兼容 / Ollama 桥接可点「自动拉取模型」。QQ 协议端方面，Novabot 会自动扫描正在运行的进程、已配置工作目录和常见目录，完整识别 SnowLuma（含 Lite）与 NapCatQQ。",
    },
    {
        "q": "以后下载了新版本怎么平滑更新，旧插件和数据会怎么处理？",
        "a": "① 旧插件自动覆盖升级：启动新版 Novabot 时，后台会自动检测本机已安装过的 DSH / 反重力 / TRAE 插件（含失效或指向旧目录的联接），自动无缝覆盖更新到当前新版并保留原有令牌，无需卸载重装；② 多目录端口隔离：旧版开着时新版会自动避让到 19101，绝不串库；③ 数据迁移支持网页「备份恢复」导出导入，或运行 .venv\\Scripts\\python.exe scripts\\setup_env.py --migrate-from \"旧Novabot路径\" 在线安全迁移。",
    },
    {
        "q": "为什么连上 QQ 后机器人只记消息不回复？",
        "a": "请依次检查三项：①「运行概览」里的「总开关」已开且「试运行 (Dry-run)」已关闭；②「模型与联动」点击连通性测试返回成功；③ 群聊需 @ 机器人、叫人格卡里的名字/唤醒词，或检查群/私聊白名单与权限配置。",
    },
    {
        "q": "干净版 0.2.1 安装后能直接用吗？需要手动建数据库或改代码吗？",
        "a": "可以直接使用。首次启动会自动创建空数据库并加载默认预设，保留内置情绪词典，不携带任何他人账号或隐私数据。点击「一键自动安装并连接插件」或按「新设备安装索引」选好反重力 / DSH / API 底座并填入主人 QQ 即可直接聊天。",
    },
    {
        "q": "DSH 插件、反重力插件和 TRAE 插件怎么安装？支持自定义网关协议吗？",
        "a": "三套插件均已内置在发布包中（dsh-plugin/、antigravity-plugin/、trae-plugin/）。打开顶栏「帮助 → 新设备安装索引」或首次弹窗选好底座即可一键安装（支持中文/空格路径与自动清理失效旧联接）；之后更新 Novabot 会自动覆盖同步已安装的插件。QQ 网关协议可在「账号与扩展 → 网关协议配置」点击「+ 新增自定义协议」自由定义格式、名片路径与鉴权方式。",
    },
    {
        "q": "为什么记忆摘要没更新，或者语音语气没随情绪变化？",
        "a": "请确认 memory.distill_enabled 开启且有可用模型（有积压时后台会每 3 秒自动追赶）；语音方面请给不同参考音填好对应情绪标签并开启 voice.enabled，模型返回情绪后会自动切参考音。",
    },
    {
        "q": "跨群或陌生人会不会套出主人的私聊隐私？",
        "a": "默认开启隐私隔离（privacy.enabled=true）与权限分级。不同群、私聊和账号的记忆互不串话，且输出前会对敏感词和隐私联系人做全量脱敏，外部工具调用受 Hook 强制校验。",
    },
]


def build_agent_prompt(
    *,
    model_mode: str = "auto",
    include_qq: bool = True,
    include_media: bool = True,
    include_voice: bool = False,
    include_live: bool = False,
    use_mirror: bool = True,
    owner_qq: str = "",
    workdir: str = "",
) -> str:
    """生成一段结构化、可直接交给任意大模型底座/AI 编程工具执行的一键自动安装提示词。"""
    root_dir = (workdir or "").strip() or str(ROOT)
    model_desc = {
        "openai": "OpenAI 兼容 API（如 DeepSeek / 硅基流动 / OpenRouter，请在写入前向我确认或读取我提供的 base_url、api_key、model）",
        "antigravity": "Antigravity CLI（agy）独立主底座，开启 llm.agent_enabled=true 且 llm.agent_type='antigravity'",
        "dsh": "DSH Agent 底座，自动调用 /api/system/model/detect 探测并绑定本机 DSH",
        "trae": "TRAE 桥接底座，初始化 trae-plugin 并连接到 http://127.0.0.1:9230/novabot/api/chat",
        "ollama": "本机 Ollama（http://127.0.0.1:11434/v1），先探测 /api/tags 已安装模型并设为默认",
        "auto": "自动探测本机可用底座（优先探测 Antigravity / DSH / TRAE / Ollama；若都未安装则引导我填写 OpenAI 兼容 API）",
    }.get(model_mode, "自动探测本机可用模型底座")

    extras = []
    if include_media:
        extras.append("音视频/媒体工具（ffmpeg 便携版 + yt-dlp）")
    if include_live:
        extras.append("B 站直播音频扩展（sounddevice + imageio-ffmpeg）")
    if include_voice:
        extras.append("语音合成检查（确认 GPT-SoVITS / TTS 接口是否已运行并引导绑定）")
    if include_qq:
        extras.append("QQ OneBot 接入检查（确认 SnowLuma/NapCat 插件状态与账号引导）")

    full_flag = " --full" if (include_media or include_live) else ""
    mirror_flag = " --mirror" if use_mirror else ""
    owner_line = (
        f"- 主人 QQ：`{owner_qq.strip()}`（服务启动后调用 `POST /api/system/owner` 写入）"
        if owner_qq.strip()
        else "- 主人 QQ：如尚未配置，请在完成环境安装与服务启动后向我询问或引导我在面板「首次设置」填入"
    )

    return "\n".join([
        f"请帮我在当前设备全自动安装、检查并启动 Novabot（项目目录：`{root_dir}`）。请直接调用你的终端/文件/HTTP 工具逐步执行并验证每一步，不要只给文字教程。",
        "",
        "## 执行协议（先读项目根目录 `AGENT_INSTALL.md`）",
        "1. **环境检查与自动补装**：",
        f"   - 进入目录 `{root_dir}`，确认存在 `pyproject.toml` 与 `app/main.py`。",
        "   - 检查 Python 3.11–3.13；若缺失（或仅有 3.14/3.15 且装依赖失败）且为 Windows，自动执行 `winget install --id Python.Python.3.12 -e --source winget --accept-package-agreements --accept-source-agreements`。",
        "   - 若 `.venv` 不存在则执行 `python -m venv .venv`。",
        f"   - 执行 `.venv\\Scripts\\python.exe scripts/setup_env.py --auto{full_flag}{mirror_flag} --json`（Linux/macOS 用 `.venv/bin/python`），直到返回 JSON 中 `environment.ready == true`。",
        "2. **底座选择与插件一键安装（重要）**：",
        "   - 先向我确认主对话底座选择：**DSH 底座** 还是 **反重力（Antigravity）独立底座**（以及是否额外需要 **TRAE 桥接插件** 或直连 OpenAI 兼容 API）。",
        f"   - 当前预设目标：{model_desc}。",
        "   - 读取 `scripts/setup_env.py --check --json` 返回的 `environment.plugins.by_id`：",
        "     - 若我选的 **DSH / 反重力 / TRAE** 对应插件 `installed == false`，**必须先询问我是否需要一键安装该底座插件**；",
        "     - 我确认后，执行 `.venv\\Scripts\\python.exe scripts/setup_env.py --install-plugin <dsh|antigravity|trae> --json` 完成一键安装（支持自动清理旧版悬空联接并覆盖更新，后续启动新版也会自动覆盖已装插件），并按返回提示提醒我是否需要重启对应客户端。",
        "   - 若我使用自定义 OneBot/WS 网关协议，可调用 `POST /api/gateway/impls` 写入自定义协议配置。",
        "3. **安全配置原则**：",
        "   - 绝不覆盖已有数据库 `data/novabot.db` 或已有密钥；仅在缺失时初始化 `config/local.toml`。",
        owner_line,
        f"   - 附加组件：{'；'.join(extras) if extras else '仅核心对话与记忆环境'}。",
        "4. **启动与端到端验证**：",
        "   - 启动 Novabot 后端：`uvicorn app.main:app --host 127.0.0.1 --port 19100`（若存在其他目录的 Novabot 占着 19100，请自动避让到 19101）。",
        "   - 依次校验 `GET http://127.0.0.1:19100/healthz`、`GET http://127.0.0.1:19100/api/help/guide`、`GET http://127.0.0.1:19100/api/system/modules` 均返回 200 且无缺失核心模块。",
        "   - 若模型已配置，调用 `POST http://127.0.0.1:19100/api/system/model/test` 验证真实回复链路。",
        "5. **最终汇报**：",
        "   - 简洁列出：已安装/已就绪的环境与底座插件清单、模型连通测试结果、面板打开地址 `http://127.0.0.1:19100`（可点顶栏「帮助」查看全模块指引），以及需要我本人扫码或确认的最后一步。",
    ])


class InstallIn(BaseModel):
    targets: list[str] = []
    use_mirror: bool = True


class PromptIn(BaseModel):
    model_mode: str = "auto"
    include_qq: bool = True
    include_media: bool = True
    include_voice: bool = False
    include_live: bool = False
    use_mirror: bool = True
    owner_qq: str = ""
    workdir: str = ""


class SelectBaseIn(BaseModel):
    base: str = "dsh"  # dsh | antigravity | trae | api
    account_id: str = ""


class PluginInstallIn(BaseModel):
    plugin: str  # dsh | antigravity | trae
    endpoint: str = ""


def _detect_current_base(db, account_id: str = "") -> str:
    if db is None:
        return ""
    try:
        from ..settings import Settings

        st = Settings(db, account_id=account_id or "")
        if bool(st.get("llm.agent_enabled")):
            atype = str(st.get("llm.agent_type") or "dsh").strip().lower()
            if atype in ("dsh", "antigravity", "trae"):
                return atype
            return "dsh"
        if str(st.get("llm.default") or "").strip():
            return "api"
    except Exception:  # noqa: BLE001
        return ""
    return ""


@router.get("/guide")
def help_guide(request: Request, account_id: str = ""):
    db = getattr(request.app.state, "db", None)
    env = inspect_environment(db=db, account_id=account_id)
    return {
        "ok": True,
        "env": env,
        "plugins": env.get("plugins") or inspect_base_plugins(),
        "current_base": _detect_current_base(db, account_id),
        "checklist": env.get("checklist") or [],
        "modules": MODULE_GUIDES,
        "faqs": FAQS,
        "default_prompt": build_agent_prompt(),
        "install_job": get_install_job(),
    }


@router.post("/select-base")
def help_select_base(req: SelectBaseIn, request: Request):
    base = str(req.base or "").strip().lower()
    if base not in ("dsh", "antigravity", "trae", "api"):
        return {"ok": False, "error": f"不支持的底座类型：{req.base}"}
    db = getattr(request.app.state, "db", None)
    if db is not None:
        from ..settings import Settings

        st = Settings(db, account_id=req.account_id or "")
        if base == "dsh":
            st.set("llm.agent_enabled", True)
            st.set("llm.agent_type", "dsh")
            st.set("llm.agent_auto", True)
            if not str(st.get("llm.agent_endpoint") or "").strip():
                st.set("llm.agent_endpoint", "http://127.0.0.1:55784/novabot/api/chat")
        elif base == "antigravity":
            from ..env_check import _find_agy_exe

            st.set("llm.agent_enabled", True)
            st.set("llm.agent_type", "antigravity")
            st.set("llm.agent_auto", False)
            st.set("collab.enabled", False)
            st.set("llm.antigravity_reply_enabled", False)
            st.set("collab.isolated_data_dir", False)
            agy_exe = _find_agy_exe(Path.home())
            if agy_exe and not str(st.get("llm.antigravity_command") or "").strip():
                st.set("llm.antigravity_command", agy_exe)
        elif base == "trae":
            st.set("llm.agent_enabled", True)
            st.set("llm.agent_type", "trae")
            st.set("llm.agent_auto", False)
            if not str(st.get("llm.trae_bridge_endpoint") or "").strip():
                st.set("llm.trae_bridge_endpoint", "http://127.0.0.1:9230/novabot/api/chat")
            if not str(st.get("llm.trae_bridge_token") or "").strip():
                st.set("llm.trae_bridge_token", "novabot-trae-local")
            if not str(st.get("llm.agent_endpoint") or "").strip():
                st.set("llm.agent_endpoint", "http://127.0.0.1:9230/novabot/api/chat")
            if not str(st.get("llm.agent_token") or "").strip():
                st.set("llm.agent_token", "novabot-trae-local")
        else:
            st.set("llm.agent_enabled", False)
            if str(st.get("llm.agent_type") or "").strip().lower() == "antigravity":
                st.set("llm.agent_type", "dsh")

    plugins = inspect_base_plugins()
    pinfo = (plugins.get("by_id") or {}).get(base)
    needs_plugin = bool(pinfo and not pinfo.get("installed"))
    return {
        "ok": True,
        "base": base,
        "plugin": pinfo,
        "plugin_installed": bool(pinfo and pinfo.get("installed")),
        "needs_plugin_install": needs_plugin,
        "plugins": plugins,
    }


@router.post("/plugins/install")
def help_install_plugin(req: PluginInstallIn, request: Request):
    ep = (req.endpoint or "").strip()
    if not ep:
        ep = str(request.base_url).rstrip("/")
    db = getattr(request.app.state, "db", None)
    ptoken = ""
    if db is not None:
        from ..settings import Settings

        ptoken = str(Settings(db).get("platform.token") or "").strip()
    try:
        res = install_base_plugin(req.plugin, endpoint=ep, platform_token=ptoken)
    except Exception as e:  # noqa: BLE001
        res = {"ok": False, "error": f"插件安装异常：{e}"}
    try:
        plugins = inspect_base_plugins()
    except Exception:  # noqa: BLE001
        plugins = {"items": [], "by_id": {}}
    return {**res, "plugins": plugins}


@router.post("/plugins/auto-setup")
async def help_auto_setup_plugins(request: Request, account_id: str = ""):
    """一键检测本机已装底座客户端，自动安装并对接全部可用插件，再立即探活并自动连上最优主底座。"""
    from ..env_check import auto_setup_plugins
    from ..platform_probe import probe
    from ..settings import Settings

    ep = str(request.base_url).rstrip("/")
    db = getattr(request.app.state, "db", None)
    ptoken = str(Settings(db).get("platform.token") or "").strip() if db is not None else ""

    res = auto_setup_plugins(endpoint=ep, platform_token=ptoken)
    auto_selected_base = ""
    probe_result: dict[str, Any] = {}

    if db is not None:
        st = Settings(db, account_id=account_id or "")
        agy_cmd = str(res.get("agy_command") or "").strip()
        if agy_cmd and not str(st.get("llm.antigravity_command") or "").strip():
            st.set("llm.antigravity_command", agy_cmd)
        try:
            probe_result = await probe(db, Settings(db))
            request.app.state.platform_probe = probe_result
        except Exception:  # noqa: BLE001
            probe_result = {}

        # 若尚未选定有效底座，自动择优绑定（优先已安装反重力，其次在线 DSH）
        cur_base = _detect_current_base(db, account_id)
        dsh_healthy = bool((probe_result.get("dsh") or {}).get("healthy"))
        installed_list = res.get("installed") or []
        if not cur_base or (cur_base == "dsh" and not dsh_healthy and "antigravity" in installed_list):
            if "antigravity" in installed_list:
                st.set("llm.agent_enabled", True)
                st.set("llm.agent_type", "antigravity")
                st.set("llm.agent_auto", False)
                st.set("collab.enabled", False)
                st.set("llm.antigravity_reply_enabled", False)
                st.set("collab.isolated_data_dir", False)
                auto_selected_base = "antigravity"
            elif dsh_healthy or "dsh" in installed_list:
                st.set("llm.agent_enabled", True)
                st.set("llm.agent_type", "dsh")
                st.set("llm.agent_auto", True)
                auto_selected_base = "dsh"

        # 顺手热更新在线网关账号模型
        gw = getattr(request.app.state, "gateway", None)
        if gw is not None:
            for rt in list(getattr(gw, "accounts", {}).values()):
                with contextlib.suppress(Exception):
                    await gw._ensure_llm(rt)

    env = inspect_environment(db=db, account_id=account_id)
    installed_names = res.get("installed") or []
    summary = (
        f"已自动安装并连接：{', '.join(installed_names)}"
        + (f"；已自动切换主底座为 {auto_selected_base}" if auto_selected_base else "")
        if installed_names
        else "未检测到本机已安装的 Antigravity / DSH / TRAE 客户端；可直接使用 OpenAI 兼容 API 底座"
    )
    return {
        **res,
        "summary": summary,
        "auto_selected_base": auto_selected_base,
        "current_base": _detect_current_base(db, account_id),
        "probe": probe_result,
        "env": env,
        "checklist": env.get("checklist") or [],
    }


@router.post("/env/install")
async def help_env_install(req: InstallIn, request: Request):
    db = getattr(request.app.state, "db", None)
    raw = [str(x).strip() for x in (req.targets or []) if str(x).strip()]
    targets: list[str] = []
    if not raw or "auto_missing" in raw or "auto_full" in raw:
        include_optional = "auto_full" in raw
        env = inspect_environment(db=db)
        for it in env["items"]:
            if not it.get("installable") or not it.get("install_target"):
                continue
            if (it["required"] or it["id"] in ("local_toml", "desktop") or include_optional) and it["install_target"] not in targets:
                targets.append(it["install_target"])
    else:
        targets = raw

    if not targets:
        return {"ok": True, "already_ready": True, "message": "所选环境已全部就绪，无需补装", "job": get_install_job()}
    return start_install_job(targets, use_mirror=req.use_mirror)


@router.get("/env/job")
def help_env_job(request: Request, account_id: str = ""):
    job = get_install_job()
    db = getattr(request.app.state, "db", None)
    env = inspect_environment(db=db, account_id=account_id) if job.get("status") in ("done", "error", "idle") else None
    return {"ok": True, "job": job, "env": env}


@router.post("/agent_prompt")
def help_agent_prompt(req: PromptIn):
    prompt = build_agent_prompt(
        model_mode=req.model_mode,
        include_qq=req.include_qq,
        include_media=req.include_media,
        include_voice=req.include_voice,
        include_live=req.include_live,
        use_mirror=req.use_mirror,
        owner_qq=req.owner_qq,
        workdir=req.workdir,
    )
    return {"ok": True, "prompt": prompt}
