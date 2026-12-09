"""直播模块接口。

前缀 /api/modules/live。所有接口都不返回 Cookie、推流码原文。
"""

from __future__ import annotations

import logging

from fastapi import APIRouter, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/modules/live", tags=["live"])


class BindIn(BaseModel):
    account_id: str = ""
    room: str = ""


class SayIn(BaseModel):
    account_id: str = ""
    text: str = ""


class MuteIn(BaseModel):
    account_id: str = ""
    on: bool = True


class SimulateIn(BaseModel):
    account_id: str = ""
    kind: str = "danmaku"
    uname: str = "测试观众"
    text: str = "主播好"
    reply: str = ""


def _hub(request: Request):
    return getattr(request.app.state, "live", None)


def _fail(message: str) -> dict:
    return {"ok": False, "error": message}


@router.get("/status")
async def status(request: Request, account_id: str = ""):
    hub = _hub(request)
    if hub is None:
        return _fail("直播模块没起来")
    try:
        return hub.status(account_id)
    except Exception as e:  # noqa: BLE001
        log.warning("读直播状态失败：%s", e)
        return _fail(f"读状态失败：{e}")


@router.get("/settings")
async def module_settings(request: Request, account_id: str = ""):
    from ..settings import Settings, all_params

    db = request.app.state.db
    s = Settings(db, account_id=account_id or "")
    items = []
    for key, param in all_params().items():
        if not key.startswith("live."):
            continue
        item = param.to_dict()
        value = s.get(key)
        if param.secret and value:
            from ..settings import SECRET_MASK

            value = SECRET_MASK
        item["value"] = value
        items.append(item)
    items.sort(key=lambda x: x.get("order") or 0)
    return {"ok": True, "items": items}


@router.post("/bind")
async def bind(req: BindIn, request: Request):
    hub = _hub(request)
    if hub is None:
        return _fail("直播模块没起来")
    try:
        return await hub.bind(req.account_id, req.room)
    except Exception as e:  # noqa: BLE001
        return _fail(str(e))


@router.post("/connect")
async def connect(request: Request, account_id: str = ""):
    hub = _hub(request)
    if hub is None:
        return _fail("直播模块没起来")
    try:
        return await hub.connect(account_id)
    except Exception as e:  # noqa: BLE001
        return _fail(str(e))


@router.post("/disconnect")
async def disconnect(request: Request, account_id: str = ""):
    hub = _hub(request)
    if hub is None:
        return _fail("直播模块没起来")
    try:
        return await hub.disconnect(account_id)
    except Exception as e:  # noqa: BLE001
        return _fail(str(e))


@router.get("/events")
async def events(request: Request, account_id: str = "", limit: int = 50):
    hub = _hub(request)
    if hub is None:
        return _fail("直播模块没起来")
    account_id = account_id or ""
    session = hub.sessions.get(account_id)
    if session is not None:
        return {"ok": True, "live": True,
                "events": list(session.events)[:max(1, min(80, limit))],
                "counts": dict(session.counts)}
    return {
        "ok": True,
        "live": False,
        "events": hub.store.recent_danmaku(account_id, limit),
        "counts": {},
    }


@router.post("/say")
async def say(req: SayIn, request: Request):
    hub = _hub(request)
    if hub is None:
        return _fail("直播模块没起来")
    try:
        return await hub.say(req.account_id, req.text)
    except Exception as e:  # noqa: BLE001
        return _fail(str(e))


@router.post("/simulate")
async def simulate(req: SimulateIn, request: Request):
    """没有真弹幕时试跑回复链路：给一段文字当弹幕，或直接让它念一句。"""
    hub = _hub(request)
    if hub is None:
        return _fail("直播模块没起来")
    try:
        return await hub.simulate(
            req.account_id, kind=req.kind, uname=req.uname,
            text=req.text, reply=req.reply,
        )
    except Exception as e:  # noqa: BLE001
        return _fail(str(e))


@router.get("/stats")
async def stats(request: Request, account_id: str = "", days: int = 7):
    hub = _hub(request)
    if hub is None:
        return _fail("直播模块没起来")
    try:
        return {"ok": True, "days": hub.stats(account_id, days),
                "today": hub.today_stats(account_id)}
    except Exception as e:  # noqa: BLE001
        return _fail(str(e))


@router.post("/mute")
async def mute(req: MuteIn, request: Request):
    hub = _hub(request)
    if hub is None:
        return _fail("直播模块没起来")
    try:
        return hub.set_mute(req.account_id, req.on)
    except Exception as e:  # noqa: BLE001
        return _fail(str(e))


@router.post("/stream/start")
async def stream_start(request: Request, account_id: str = ""):
    hub = _hub(request)
    if hub is None:
        return _fail("直播模块没起来")
    try:
        return await hub.start_stream(account_id)
    except Exception as e:  # noqa: BLE001
        return _fail(str(e))


@router.post("/stream/stop")
async def stream_stop(request: Request, account_id: str = ""):
    hub = _hub(request)
    if hub is None:
        return _fail("直播模块没起来")
    try:
        return await hub.stop_stream(account_id)
    except Exception as e:  # noqa: BLE001
        return _fail(str(e))


@router.get("/audio/devices")
async def audio_devices(request: Request):
    hub = _hub(request)
    if hub is None:
        return _fail("直播模块没起来")
    return {"ok": True, "items": hub.devices()}


@router.websocket("/audio-ws")
async def audio_ws(ws: WebSocket, token: str = ""):
    """OBS 浏览器源的音频流：16bit 32k 单声道 PCM，20ms 一块。"""
    hub = getattr(ws.app.state, "live", None)
    if hub is None or not token or token != hub.audio.token:
        await ws.close(code=4401)
        return
    await ws.accept()
    hub.audio.add_client(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    except Exception:  # noqa: BLE001
        pass
    finally:
        hub.audio.remove_client(ws)
