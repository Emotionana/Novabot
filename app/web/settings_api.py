"""设置接口。

/api/settings/*

给界面读写参数用。参数定义在 app/params.py，这里只做转发和分组。
"""

from __future__ import annotations

import contextlib
import logging
import time

from fastapi import APIRouter, Request
from pydantic import BaseModel

log = logging.getLogger(__name__)

# 确保参数注册表被加载
import app.params  # noqa: F401,E402

router = APIRouter(prefix="/api/settings", tags=["settings"])

# 整机唯一参数：除了 param.scope == "global" 外，兼容历史附加项
GLOBAL_KEYS = {
    "runtime.master_enabled",
    "runtime.dry_run",
    "runtime.setup_done",
    "gateway.enabled",
    "gateway.backend_autostart",
    "gateway.backend_command",
    "gateway.backend_workdir",
    "gateway.backend_check_port",
    "platform.auto_detect",
    "platform.auto_connect",
    "platform.dsh_url",
    "platform.probe_interval_sec",
    "platform.token",
    "security.panel_remote",
    "security.panel_password",
    "security.rate_limit",
    "server.port",
    "server.host",
    "server.timezone",
    "server.log_level",
    "debug.token_log",
    "debug.decision_log",
    "debug.memory_log",
    "debug.log_retention_days",
    "behavior.emoji_hints",
    "memory.embedding_provider",
    "memory.embedding_base_url",
    "memory.embedding_model",
    "memory.embedding_api_key",
    "memory.embedding_dim",
    "memory.embedding_batch",
    "memory.embedding_timeout_sec",
}

# 账号专属身份字段：在「全部 Bot 同步修改」模式下绝不能抹除各号独立值
IDENTITY_KEYS = {
    "gateway.bot_qq",
    "gateway.onebot_url",
    "gateway.onebot_token",
    "persona.current",
    "voice.engine_url",
    "voice.default_engine",
}


def _is_global_key(key: str) -> bool:
    from ..settings import get_param

    p = get_param(key)
    return bool(key in GLOBAL_KEYS or (p is not None and getattr(p, "scope", "") == "global"))


class SetReq(BaseModel):
    key: str
    value: object = None
    account_id: str = ""
    apply_all: bool = False


class SetManyReq(BaseModel):
    values: dict = {}
    account_id: str = ""
    apply_all: bool = False


class UnifyReq(BaseModel):
    key: str = ""
    keys: list[str] = []
    account_id: str = ""


def _settings(request: Request, account_id: str = ""):
    from ..settings import Settings

    return Settings(request.app.state.db, account_id=account_id)


@router.get("/schema")
async def schema(request: Request):
    """所有参数的定义（给界面渲染用）。"""
    from ..settings import by_group

    groups = by_group()
    return {
        "ok": True,
        "groups": [
            {
                "name": name,
                "params": [p.to_dict() for p in params if not p.hidden],
                "basic_count": sum(1 for p in params if p.level == "basic" and not p.hidden),
                "advanced_count": sum(1 for p in params if p.level == "advanced" and not p.hidden),
            }
            for name, params in groups.items()
        ],
    }


@router.get("/values")
async def values(request: Request, account_id: str = "", level: str = ""):
    """当前值。"""
    s = _settings(request, account_id)
    lvl = level if level in ("basic", "advanced") else None
    return {"ok": True, "values": s.get_all(level=lvl)}


@router.get("/syncable")
async def syncable(request: Request, account_id: str = ""):
    """哪些分组可以安全同步到其他 bot。"""
    from ..settings_sync import _targets, available_groups

    db = request.app.state.db
    return {
        "ok": True,
        "groups": available_groups(),
        "targets": [{"id": i, "name": n} for i, n in _targets(db, account_id)],
    }


class SyncReq(BaseModel):
    account_id: str = ""
    groups: list[str] = []
    targets: list[str] = []


@router.post("/sync")
async def sync(req: SyncReq, request: Request):
    """把通用行为同步到其他启用的 bot；接口/端口/凭据不在白名单里。"""
    from ..settings_sync import sync_settings

    return sync_settings(request.app.state.db, req.account_id, req.groups, req.targets)


class BridgeTestReq(BaseModel):
    platform: str = "trae"
    endpoint: str = ""
    token: str = ""


@router.post("/bridge/test")
async def bridge_test(req: BridgeTestReq):
    """只探测桥接服务的 /health，不触发模型生成。"""
    endpoint = str(req.endpoint or "").strip().rstrip("/")
    if not endpoint:
        return {"ok": False, "error": "还没有填写桥接地址"}
    if not (endpoint.startswith("http://127.0.0.1") or endpoint.startswith("http://localhost")):
        return {"ok": False, "error": "目前只允许测试本机桥接地址"}
    if endpoint.endswith("/novabot/api/chat"):
        base = endpoint[: -len("/novabot/api/chat")]
    elif endpoint.endswith("/v1"):
        base = endpoint
        endpoint = endpoint + "/chat/completions"
    else:
        base = endpoint
    started = time.perf_counter()
    try:
        import httpx

        headers = {}
        if req.token:
            headers["Authorization"] = f"Bearer {req.token}"
            headers["X-Platform-Token"] = req.token
        async with httpx.AsyncClient(timeout=5.0) as client:
            target = base + "/health"
            if req.platform == "openai":
                target = base + "/models"
            r = await client.get(target, headers=headers)
        latency = round((time.perf_counter() - started) * 1000)
        text = r.text[:300].replace("\n", " ")
        if r.status_code >= 400:
            return {"ok": False, "status": r.status_code, "latency_ms": latency, "error": text}
        return {"ok": True, "status": r.status_code, "latency_ms": latency, "detail": text}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:300]}


@router.get("/trae/models")
async def trae_models(request: Request, account_id: str = ""):
    """从 TRAE 桥读取当前可用的模型/智能体列表。"""
    s = _settings(request, account_id)
    endpoint = str(s.get("llm.trae_bridge_endpoint") or "").strip().rstrip("/")
    token = str(s.get("llm.trae_bridge_token") or "").strip()
    if not endpoint:
        return {"ok": False, "error": "还没有填写 TRAE 桥地址", "models": []}
    if not (endpoint.startswith("http://127.0.0.1") or endpoint.startswith("http://localhost")):
        return {"ok": False, "error": "目前只允许检测本机 TRAE 桥", "models": []}
    base = endpoint[: -len("/novabot/api/chat")] if endpoint.endswith("/novabot/api/chat") else endpoint
    try:
        import httpx

        headers = {}
        if token:
            headers["Authorization"] = f"Bearer {token}"
            headers["X-Platform-Token"] = token
        async with httpx.AsyncClient(timeout=20.0) as client:
            r = await client.get(base + "/v1/models", headers=headers)
        if r.status_code >= 400:
            return {"ok": False, "error": r.text[:300], "models": []}
        data = r.json()
        unavailable = {
            "glm-5.3", "traecode/glm-5.3",
            "deepseek-v4.1-flash", "traecode/deepseek-v4.1-flash",
        }
        models = []
        for item in data.get("data") or []:
            model_id = str(item.get("id") or "").strip()
            if model_id and model_id not in unavailable:
                models.append({"id": model_id, "name": str(item.get("name") or model_id)})
        return {"ok": True, "models": models}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:300], "models": []}


@router.get("/dsh/models")
async def dsh_models(request: Request, account_id: str = ""):
    """自动发现 DSH 原生模型及 DSH 内接入的全部自定义 API 提供商与模型。"""
    from ..model_detect import discover_dsh_models

    s = _settings(request, account_id)
    ep = str(s.get("llm.agent_endpoint") or "").strip()
    token = str(s.get("llm.agent_token") or "").strip()
    return await discover_dsh_models(request.app.state.db, endpoint=ep, token=token)


@router.get("/antigravity/models")
async def antigravity_models(request: Request, account_id: str = "", force: bool = False):
    """动态调用 agy models 获取反重力当前可用模型列表。"""
    from ..model_detect import discover_antigravity_models

    s = _settings(request, account_id)
    cmd = str(s.get("llm.antigravity_command") or "").strip()
    return await discover_antigravity_models(command=cmd, force=bool(force))


class OpenAIModelsReq(BaseModel):
    base_url: str = ""
    api_key: str = ""
    account_id: str = ""


@router.post("/openai/models")
async def openai_models(req: OpenAIModelsReq, request: Request):
    """从 OpenAI 兼容 API 或本机 Ollama 拉取可用模型列表。"""
    from ..model_detect import discover_openai_models

    s = _settings(request, req.account_id)
    base_url = (req.base_url or "").strip() or str(s.get("llm.openai_bridge_base_url") or "").strip()
    api_key = (req.api_key or "").strip() or str(s.get("llm.openai_bridge_api_key") or "").strip()
    return await discover_openai_models(base_url, api_key)


def _clear_bot_overrides_for_keys(db, keys: list[str]) -> int:
    """在『全部 Bot 同步修改』时清理各账号上的旧覆盖，使其全部立即继承最新全局基准。"""
    import app.settings as settings_mod

    clean_keys = [k for k in keys if k and k not in IDENTITY_KEYS and not _is_global_key(k)]
    if not clean_keys:
        return 0
    placeholders = ",".join("?" for _ in clean_keys)
    removed = db.execute(
        f"DELETE FROM settings WHERE account_id <> '' AND key IN ({placeholders})",
        clean_keys,
    )
    settings_mod._VERSION += 1
    return int(removed or 0)


async def _apply_side_effects(request: Request, keys: list[str]) -> None:
    if "server.log_level" in keys:
        try:
            lvl = str(_settings(request, "").get("server.log_level") or "info").upper()
            logging.getLogger().setLevel(getattr(logging, lvl, logging.INFO))
        except Exception:  # noqa: BLE001
            pass
    if any(k in keys for k in ("voice.engine_url", "voice.default_engine", "voice.fallback_engine")):
        try:
            from .voice_api import _reload_all_voice_pools

            await _reload_all_voice_pools(request)
        except Exception:  # noqa: BLE001
            pass


@router.post("/set")
async def set_one(req: SetReq, request: Request):
    is_glob = _is_global_key(req.key)
    target_acc = "" if is_glob else req.account_id
    s = _settings(request, target_acc)
    try:
        v = s.set(req.key, req.value)
        cleared = 0
        if not is_glob and target_acc == "" and req.apply_all:
            cleared = _clear_bot_overrides_for_keys(request.app.state.db, [req.key])
        await _apply_side_effects(request, [req.key])
        return {"ok": True, "key": req.key, "value": v, "scope": "global" if is_glob else ("all_bots" if cleared or req.apply_all else (target_acc or "global_default")), "cleared_overrides": cleared}
    except KeyError:
        return {"ok": False, "error": f"未知参数：{req.key}"}
    except ValueError as e:
        return {"ok": False, "error": str(e)}


@router.post("/set_many")
async def set_many(req: SetManyReq, request: Request):
    global_values = {k: v for k, v in req.values.items() if _is_global_key(k)}
    local_values = {k: v for k, v in req.values.items() if not _is_global_key(k)}
    out = _settings(request, "").set_many(global_values) if global_values else {}
    cleared = 0
    if local_values:
        out.update(_settings(request, req.account_id).set_many(local_values))
        if req.account_id == "" and req.apply_all:
            cleared = _clear_bot_overrides_for_keys(request.app.state.db, list(local_values.keys()))
    await _apply_side_effects(request, list(req.values.keys()))
    return {"ok": True, "applied": out, "cleared_overrides": cleared}


@router.post("/reset")
async def reset(request: Request, key: str = "", account_id: str = ""):
    s = _settings(request, "" if (key and _is_global_key(key)) else account_id)
    if not key and account_id:
        # 重置整个 Bot 的独立覆盖时保留其 QQ/端口/人格等身份字段
        import app.settings as settings_mod

        placeholders = ",".join("?" for _ in IDENTITY_KEYS)
        request.app.state.db.execute(
            f"DELETE FROM settings WHERE account_id = ? AND key NOT IN ({placeholders})",
            [account_id, *sorted(IDENTITY_KEYS)],
        )
        settings_mod._VERSION += 1
        return {"ok": True}
    s.reset(key or None)
    return {"ok": True}


@router.get("/changed")
async def changed(request: Request, account_id: str = ""):
    """哪些参数在指定作用域被单独改过。"""
    from ..settings import all_params

    s = _settings(request, account_id)
    return {
        "ok": True,
        "changed": [k for k in all_params() if s.is_custom(k)],
    }


@router.get("/overrides_summary")
async def overrides_summary(request: Request, account_id: str = ""):
    """返回全局修改项、当前 Bot 独立覆盖项，以及各启用 Bot 之间的覆盖差异概览。"""
    import json

    from ..settings import SECRET_MASK, all_params

    db = request.app.state.db
    params = all_params()
    try:
        acc_rows = db.query("SELECT id, name FROM accounts WHERE enabled = 1 ORDER BY sort_order, id")
    except Exception:  # noqa: BLE001
        acc_rows = []
    acc_map = {str(r["id"]): str(r["name"] or r["id"]) for r in acc_rows}

    global_custom: list[str] = []
    account_custom: list[str] = []
    by_key: dict[str, list[dict]] = {}

    rows = db.query("SELECT account_id, key, value FROM settings")
    for r in rows:
        aid = str(r["account_id"] or "")
        key = str(r["key"] or "")
        p = params.get(key)
        if p is None:
            continue
        if aid == "":
            global_custom.append(key)
            continue
        if account_id and aid == account_id and not _is_global_key(key):
            account_custom.append(key)
        if aid in acc_map and key not in IDENTITY_KEYS and not _is_global_key(key):
            try:
                val = json.loads(r["value"])
            except Exception:  # noqa: BLE001
                val = p.default
            if p.secret and val:
                val = SECRET_MASK
            by_key.setdefault(key, []).append({
                "account_id": aid,
                "name": acc_map[aid],
                "value": val,
            })

    return {
        "ok": True,
        "accounts": [{"id": k, "name": v} for k, v in acc_map.items()],
        "global_keys": sorted(k for k in params if _is_global_key(k)),
        "identity_keys": sorted(IDENTITY_KEYS),
        "global_custom": sorted(set(global_custom)),
        "account_custom": sorted(set(account_custom)),
        "by_key": by_key,
    }


@router.post("/unify")
async def unify_overrides(req: UnifyReq, request: Request):
    """将指定参数的所有单 Bot 覆盖清除，使其统一继承全局默认值（可先从某个参考账号提取值写入全局）。"""
    db = request.app.state.db
    targets = [k for k in ([req.key] if req.key else []) + list(req.keys or []) if k]
    if not targets:
        return {"ok": False, "error": "未指定参数"}
    if req.account_id:
        src = _settings(request, req.account_id)
        glob = _settings(request, "")
        for k in targets:
            if not _is_global_key(k) and k not in IDENTITY_KEYS:
                with contextlib.suppress(Exception):
                    glob.set(k, src.get(k))
    cleared = _clear_bot_overrides_for_keys(db, targets)
    return {"ok": True, "cleared": cleared, "keys": targets}
