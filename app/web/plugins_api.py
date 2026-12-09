"""本机 QQ 协议端检测与本地版本切换 API（不包含远程自动下载）。"""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel

from ..plugin_downloader import PluginDownloader

router = APIRouter(prefix="/api/plugins", tags=["plugins"])


def _svc(request: Request) -> PluginDownloader:
    svc = getattr(request.app.state, "plugin_downloader", None)
    if svc is None:
        from ..settings import Settings

        svc = PluginDownloader(request.app.state.db, Settings(request.app.state.db))
        request.app.state.plugin_downloader = svc
    return svc


class SwitchIn(BaseModel):
    tool: str = "snowluma"
    version: str


@router.get("")
async def catalog(request: Request):
    svc = _svc(request)
    return {"ok": True, "tools": svc.tools()}


@router.post("/switch")
async def switch(req: SwitchIn, request: Request):
    try:
        return await _svc(request).switch(req.tool, req.version)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)[:300]}
