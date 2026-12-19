"""按配置造模型适配器。

模型定义在 `config/local.toml` 的 `[llm.<名字>]` 里；
用哪个由参数的 `llm.default` 决定（空了退回 `config.llm.default`）。

为什么要这一层：
    配置（TOML）说的是"有哪些模型"，参数（settings 表）说的是"用哪个"。
    两件事分开，界面改"用哪个"不用重启，写错名字也能在启动日志里看到。
"""

from __future__ import annotations

import logging

from .openai_compat import create_adapter

log = logging.getLogger(__name__)

# 目前所有实现都走 OpenAI 兼容协议；写错 type 时明确报出来，不要静默
SUPPORTED_TYPES = {"", "openai_compat", "openai", "deepseek", "ollama", "vllm", "qwen", "moonshot",
                   "dsh", "trae", "codebuddy", "antigravity", "agent", "agent_http"}


def _build_bridge_router(settings, cfg):
    if settings is None:
        return None
    if not bool(_setting(settings, "llm.bridge_router_enabled", False)):
        return None
    from .agent import AgentAdapter
    from .router import BridgeRouter

    bridges = {}
    try:
        endpoint = str(settings.get("llm.agent_endpoint") or "").strip()
        if endpoint and bool(settings.get("llm.agent_enabled")):
            bridges["dsh"] = AgentAdapter(
                platform="dsh",
                endpoint=endpoint,
                token=str(settings.get("llm.agent_token") or ""),
                timeout=float(settings.get("llm.agent_timeout_sec") or 180),
                db=getattr(settings, "db", None),
                settings=settings,
                name="agent",
            )
    except Exception as e:  # noqa: BLE001
        log.warning("DSH 桥接初始化失败：%s", e)
    try:
        endpoint = str(settings.get("llm.trae_bridge_endpoint") or "").strip()
        if endpoint:
            bridges["trae"] = AgentAdapter(
                platform="trae",
                endpoint=endpoint,
                token=str(settings.get("llm.trae_bridge_token") or ""),
                timeout=float(settings.get("llm.agent_timeout_sec") or 180),
                db=getattr(settings, "db", None),
                settings=settings,
                name="agent",
            )
    except Exception as e:  # noqa: BLE001
        log.warning("TRAE 桥接初始化失败：%s", e)
    try:
        base = str(settings.get("llm.openai_bridge_base_url") or "").strip()
        model = str(settings.get("llm.openai_bridge_model") or "").strip()
        if base and model:
            from .openai_compat import OpenAICompatAdapter

            bridges["openai"] = OpenAICompatAdapter(
                name="openai_bridge",
                base_url=base,
                api_key=str(settings.get("llm.openai_bridge_api_key") or ""),
                model=model,
                timeout=float(_setting(settings, "llm.timeout_sec", 120)),
                max_retries=int(_setting(settings, "llm.retry", 2)),
            )
    except Exception as e:  # noqa: BLE001
        log.warning("OpenAI 桥接初始化失败：%s", e)
    if not bridges:
        return None
    default = str(settings.get("llm.bridge_default") or "dsh")
    failover = bool(settings.get("llm.bridge_failover", True))
    log.info("多桥接已启用：%s，默认 %s", ", ".join(bridges), default)
    return BridgeRouter(bridges, default=default, failover=failover)


def build_llm(cfg, settings=None, account_id: str = "", *, model_name: str = ""):
    """造一个适配器。没配或配错返回 None（调用方据此降级，不要抛）。"""
    models = getattr(getattr(cfg, "llm", None), "models", None) or {}
    # 若调用方显式指定了命名模型（如蒸馏/B站/直播专用模型），且已在 cfg.llm.models 定义，则优先使用它
    if model_name and model_name in models:
        name = model_name
    else:
        name = model_name or _setting(settings, "llm.default", "") or getattr(
            getattr(cfg, "llm", None), "default", ""
        )
        if settings is not None:
            router = _build_bridge_router(settings, cfg)
            if router is not None:
                return router
            try:
                agent_on = bool(settings.get("llm.agent_enabled"))
                agent_type = str(settings.get("llm.agent_type") or "dsh")
                endpoint = str(settings.get("llm.agent_endpoint") or "").strip()
                token = str(settings.get("llm.agent_token") or "")
                if agent_type == "trae":
                    endpoint = str(settings.get("llm.trae_bridge_endpoint") or "").strip() or endpoint
                    token = str(settings.get("llm.trae_bridge_token") or "") or token
                if agent_on and agent_type == "antigravity":
                    from .antigravity import AntigravityAdapter
                    return AntigravityAdapter(settings=settings, account_id=account_id)
                if agent_on and endpoint:
                    from .agent import AgentAdapter

                    return AgentAdapter(
                        platform=agent_type,
                        endpoint=endpoint,
                        token=token,
                        timeout=float(settings.get("llm.agent_timeout_sec") or 180),
                        db=getattr(settings, "db", None),
                        settings=settings,
                        name="agent",
                    )
            except Exception as e:  # noqa: BLE001
                log.warning("agent 配置读取失败：%s", e)

    if not name:
        log.info("没有指定模型（llm.default 为空），%s 不启用对话", account_id or "全局")
        return None

    spec = models.get(name)
    if not isinstance(spec, dict):
        log.warning("模型「%s」在 config/local.toml 里没定义，跳过（可选：%s）", name, ", ".join(models) or "无")
        return None

    kind = str(spec.get("type") or "").strip().lower()
    if kind in ("dsh", "trae", "codebuddy", "agent", "agent_http"):
        from .agent import AgentAdapter

        endpoint = str(spec.get("endpoint") or spec.get("base_url") or "").strip()
        if not endpoint:
            log.warning("模型「%s」是 agent 类型但没有 endpoint", name)
            return None
        return AgentAdapter(
            platform=kind if kind != "agent_http" else "custom",
            endpoint=endpoint, token=str(spec.get("api_key") or spec.get("token") or ""),
            timeout=float(spec.get("timeout") or 180), max_retries=int(spec.get("max_retries") or 1),
            db=getattr(settings, "db", None), settings=settings, name=name,
        )

    # 假模型：不需要 base_url / model，试用和端到端测试用
    if kind == "mock":
        from .mock import MockAdapter

        log.info("模型「%s」是假模型（mock），不会真的调用", name)
        return MockAdapter(reply=spec.get("reply") or None)

    if kind not in SUPPORTED_TYPES:
        log.warning("模型「%s」的 type=%s 暂不支持", name, kind)
        return None

    base_url = str(spec.get("base_url") or "").strip()
    model = str(spec.get("model") or "").strip()
    if not base_url or not model:
        log.warning("模型「%s」缺 base_url 或 model，跳过", name)
        return None

    timeout = spec.get("timeout")
    if timeout is None:
        timeout = _setting(settings, "llm.timeout_sec", 120)
    retries = spec.get("max_retries")
    if retries is None:
        retries = _setting(settings, "llm.retry", 2)

    log.info("模型「%s」就绪：%s @ %s（%s）", name, model, base_url, account_id or "全局")
    return create_adapter(name, {**spec, "timeout": timeout, "max_retries": retries})


def _setting(settings, key: str, default):
    """读参数；参数没注册时不要炸（测试和外部复用都可能没加载注册表）。"""
    if settings is None:
        return default
    try:
        value = settings.get(key)
    except KeyError:
        return default
    return default if value is None else value
