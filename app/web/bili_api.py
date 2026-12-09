"""B 站模块接口。

前缀 /api/modules/bili，和翻唱那种「模块一个页面」的结构一致。
所有接口都不返回 Cookie 原文，只返回昵称/UID/状态。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request
from pydantic import BaseModel

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/modules/bili", tags=["bili"])


class CookieIn(BaseModel):
    account_id: str = ""
    cookie: str = ""


class PauseIn(BaseModel):
    account_id: str = ""
    minutes: int = 60


def _hub(request: Request):
    return getattr(request.app.state, "bili", None)


def _fail(message: str) -> dict:
    return {"ok": False, "error": message}


@router.get("/status")
async def status(request: Request, account_id: str = ""):
    hub = _hub(request)
    if hub is None:
        return _fail("B 站模块没起来")
    try:
        return hub.status(account_id)
    except Exception as e:  # noqa: BLE001
        log.warning("读 B 站状态失败：%s", e)
        return _fail(f"读状态失败：{e}")


@router.get("/settings")
async def module_settings(request: Request, account_id: str = ""):
    from ..settings import Settings, all_params

    db = request.app.state.db
    s = Settings(db, account_id=account_id or "")
    items = []
    for key, param in all_params().items():
        if not key.startswith("bili."):
            continue
        item = param.to_dict()
        item["value"] = s.get(key)
        items.append(item)
    items.sort(key=lambda x: x.get("order") or 0)
    return {"ok": True, "items": items}


@router.post("/login/qr")
async def login_qr(request: Request, account_id: str = ""):
    hub = _hub(request)
    if hub is None:
        return _fail("B 站模块没起来")
    try:
        return await hub.auth(account_id).qr()
    except Exception as e:  # noqa: BLE001
        return _fail(str(e))


@router.get("/login/poll")
async def login_poll(request: Request, key: str, account_id: str = ""):
    hub = _hub(request)
    if hub is None:
        return _fail("B 站模块没起来")
    try:
        return await hub.auth(account_id).poll(key)
    except Exception as e:  # noqa: BLE001
        return _fail(str(e))


@router.post("/login/cookie")
async def login_cookie(req: CookieIn, request: Request):
    hub = _hub(request)
    if hub is None:
        return _fail("B 站模块没起来")
    try:
        return await hub.auth(req.account_id).save_cookie(req.cookie)
    except Exception as e:  # noqa: BLE001
        return _fail(str(e))


@router.post("/logout")
async def logout(request: Request, account_id: str = ""):
    hub = _hub(request)
    if hub is None:
        return _fail("B 站模块没起来")
    try:
        return hub.auth(account_id).logout()
    except Exception as e:  # noqa: BLE001
        return _fail(str(e))


@router.post("/check")
async def check(request: Request, account_id: str = ""):
    hub = _hub(request)
    if hub is None:
        return _fail("B 站模块没起来")
    try:
        return await hub.auth(account_id).check()
    except Exception as e:  # noqa: BLE001
        return _fail(str(e))


@router.get("/activity")
async def activity(request: Request, account_id: str = "", limit: int = 40):
    hub = _hub(request)
    if hub is None:
        return _fail("B 站模块没起来")
    try:
        return {
            "ok": True,
            "actions": hub.store.recent_actions(account_id, limit),
            "comments": hub.store.comments(account_id, limit=20),
        }
    except Exception as e:  # noqa: BLE001
        return _fail(str(e))


@router.get("/feed")
async def feed_preview(request: Request, account_id: str = "", limit: int = 8):
    """预览下一轮会刷什么。只读：不写 seen、不消费配额。"""
    hub = _hub(request)
    if hub is None:
        return _fail("B 站模块没起来")
    web = await hub.auth(account_id).client()
    if web is None:
        return _fail("还没登录 B 站账号")
    try:
        from ..bilibili.feed import Feed

        cfg = hub.config(account_id)
        feed = Feed(web, hub.store, account_id, cfg)
        items = await feed.gather()
        picked = Feed.plan(items, max(1, min(12, int(limit))))
        return {
            "ok": True,
            "candidates": len(items),
            "items": [
                {
                    "bvid": v.get("bvid"),
                    "title": v.get("title"),
                    "up_name": v.get("up_name"),
                    "tname": v.get("tname"),
                    "duration": v.get("duration"),
                    "pubdate": v.get("pubdate"),
                    "pic": v.get("pic"),
                }
                for v in picked
            ],
        }
    except Exception as e:  # noqa: BLE001
        return _fail(f"取推荐失败：{e}")
    finally:
        await web.close()


@router.post("/run")
async def run_now(request: Request, account_id: str = ""):
    """把下一次会话提前到现在（调试和首次使用用）。"""
    hub = _hub(request)
    if hub is None:
        return _fail("B 站模块没起来")
    worker = hub.workers.get(account_id)
    if worker is None:
        cfg = hub.config(account_id)
        if not cfg.enabled:
            return _fail("模块还没启用")
        if not hub.auth(account_id).logged_in():
            return _fail("还没登录 B 站账号")
        return _fail("worker 还没起来，等下一次同步（20 秒内）再试")
    worker.next_at = 0.0
    return {"ok": True, "message": "已提前，30 秒内开始下一轮"}


@router.get("/stats")
async def stats(request: Request, account_id: str = "", days: int = 7):
    """最近几天的配额消耗，给页面画小柱状图。"""
    hub = _hub(request)
    if hub is None:
        return _fail("B 站模块没起来")
    limit = max(1, min(30, int(days)))
    rows = request.app.state.db.query(
        "SELECT day, watches, likes, comments, replies, errors FROM bili_daily "
        "WHERE account_id = ? ORDER BY day DESC LIMIT ?",
        [account_id or "", limit],
    )
    return {"ok": True, "days": [dict(r) for r in rows]}


@router.post("/pause")
async def pause(req: PauseIn, request: Request):
    hub = _hub(request)
    if hub is None:
        return _fail("B 站模块没起来")
    try:
        return hub.pause(req.account_id, req.minutes)
    except Exception as e:  # noqa: BLE001
        return _fail(str(e))
