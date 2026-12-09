"""网关管理接口。

/api/gateway/*

账号增删、状态查询、手动重连。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from pydantic import BaseModel

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/gateway", tags=["gateway"])


class ResetSessionReq(BaseModel):
    account_id: str = ""
    chat_id: str = ""


class AddAccountReq(BaseModel):
    id: str
    bot_qq: str = ""
    url: str = ""
    listen: str = ""
    token: str = ""
    impl: str = "snowluma"
    reverse: bool = False


def _manager(request: Request):
    m = getattr(request.app.state, "gateway", None)
    if m is None:
        raise RuntimeError("网关没启用")
    return m


def _accounts_for_status(request: Request, m) -> list[dict]:
    """把已配置账号和正在运行的账号合并，未启动的也显示出来。"""
    runtime = {r["id"]: r for r in m.list_status()}
    try:
        from .accounts_api import AccountStore

        configured = AccountStore(request.app.state.db).list()
    except Exception:  # noqa: BLE001
        configured = []
    accounts = []
    for a in configured:
        row = runtime.pop(a["id"], None) or {
            "id": a["id"], "bot_qq": a.get("bot_qq") or "", "enabled": a.get("enabled", False),
            "connected": False, "received": 0, "sent": 0, "errors": 0,
            "last_message_at": 0, "last_error": "", "failures": 0, "dropped": 0,
        }
        row["name"] = a.get("name") or a["id"]
        row["auto_start"] = bool(a.get("auto_start"))
        row["url"] = a.get("url") or ""
        row["configured"] = bool(a.get("bot_qq") and (a.get("url") or a.get("onebot_port")))
        accounts.append(row)
    accounts.extend(runtime.values())
    return accounts


@router.get("/status")
async def status(request: Request):
    try:
        m = _manager(request)
    except RuntimeError:
        return {"ok": True, "enabled": False, "accounts": [], "summary": {}}
    return {
        "ok": True,
        # 注意：不是"网关对象存在"就算开，要看总开关真的开了没
        "enabled": bool(getattr(m, "active", False)),
        "accounts": _accounts_for_status(request, m),
        "summary": m.summary(),
    }


@router.post("/session/reset")
async def reset_session(req: ResetSessionReq, request: Request):
    m = _manager(request)
    accounts = [m.get(req.account_id)] if req.account_id else list(m.accounts.values())
    results = []
    for rt in accounts:
        if rt is None:
            continue
        llm = getattr(getattr(rt, "pipeline", None), "llm", None)
        reset = getattr(llm, "reset_session", None)
        if not callable(reset):
            results.append({"account_id": rt.id, "ok": False, "error": "当前模型不是 Agent/DSH"})
            continue
        epoch = reset(req.chat_id)
        results.append({"account_id": rt.id, "ok": True, "epoch": epoch, "chat_id": req.chat_id})
    return {"ok": bool(results), "results": results}


@router.get("/account/{acc_id}")
async def account_detail(request: Request, acc_id: str):
    m = _manager(request)
    rt = m.get(acc_id)
    if rt is None:
        return {"ok": False, "error": "没有这个账号"}
    return {"ok": True, "account": rt.status()}


@router.post("/account")
async def add_account(req: AddAccountReq, request: Request):
    m = _manager(request)
    try:
        rt = await m.add_account(req.id, req.model_dump())
        return {"ok": True, "account": rt.status()}
    except Exception as e:
        return {"ok": False, "error": str(e)[:200]}


@router.delete("/account/{acc_id}")
async def remove_account(request: Request, acc_id: str):
    m = _manager(request)
    try:
        await m.remove_account(acc_id)
        return {"ok": True}
    except Exception as e:
        return {"ok": False, "error": str(e)[:200]}


@router.post("/account/{acc_id}/retry")
async def retry(request: Request, acc_id: str):
    m = _manager(request)
    ok = await m.retry(acc_id)
    return {"ok": ok}


class CustomImplReq(BaseModel):
    id: str
    name: str = ""
    card_path: str = "sender.card"
    array_format: bool = True
    auth_mode: str = "both"  # header | query | both
    default_url: str = ""
    default_listen: str = ""
    default_reverse: bool = False
    heartbeat_sec: int = 30
    reconnect_sec: int = 5
    extra_headers: dict[str, str] = {}


@router.get("/impls")
async def impls(request: Request):
    """支持的 OneBot / 网关协议实现列表（内置 + 用户自定义）。"""
    from ..gateway.onebot import list_all_profiles

    db = getattr(request.app.state, "db", None)
    return {"ok": True, "impls": list_all_profiles(db)}


@router.post("/impls")
async def save_impl(req: CustomImplReq, request: Request):
    """新增或更新用户自定义网关协议配置，保存后立即生效。"""
    from ..gateway.onebot import list_all_profiles, save_custom_profile

    db = getattr(request.app.state, "db", None)
    try:
        item = save_custom_profile(db, req.id, req.model_dump())
        return {"ok": True, "impl": item, "impls": list_all_profiles(db)}
    except ValueError as e:
        return {"ok": False, "error": str(e)}


@router.delete("/impls/{impl_id}")
async def delete_impl(impl_id: str, request: Request):
    """删除用户自定义网关协议配置（内置协议不可删）。"""
    from ..gateway.onebot import delete_custom_profile, list_all_profiles

    db = getattr(request.app.state, "db", None)
    try:
        removed = delete_custom_profile(db, impl_id)
        if not removed:
            return {"ok": False, "error": "未找到该自定义协议"}
        return {"ok": True, "impls": list_all_profiles(db)}
    except ValueError as e:
        return {"ok": False, "error": str(e)}
