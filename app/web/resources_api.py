"""网络资源搜索、异步下载与网关智能分发 API。

  POST /api/resources/search  多引擎搜索网页/图片/视频/文件链接
  POST /api/resources/fetch   提交后台异步下载与发送任务（大文件走文件传输模块，不占会话）
  GET  /api/resources/jobs    查询后台下载任务状态
"""

from __future__ import annotations

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from ..permissions import PermissionService
from ..resource_service import ResourceService
from ..settings import Settings

router = APIRouter(prefix="/api/resources", tags=["resources"])


class SearchReq(BaseModel):
    query: str
    kind: str = "web"  # web | image | video | file
    limit: int = Field(default=6, ge=1, le=12)
    account_id: str = ""


class FetchReq(BaseModel):
    url: str
    chat_id: str
    account_id: str = ""
    sender_qq: str = ""
    kind: str = "auto"  # auto | link | image | video | file
    title: str = ""
    caption: str = ""
    file_name: str = ""


def _svc(request: Request, account_id: str = "") -> tuple[ResourceService, Settings]:
    db = request.app.state.db
    st = Settings(db, account_id=account_id)
    gw = getattr(request.app.state, "gateway", None)
    return ResourceService(db, st, gw), st


@router.post("/search")
async def search_resources(req: SearchReq, request: Request):
    svc, _ = _svc(request, req.account_id)
    return await svc.search_web(req.query, kind=req.kind, limit=req.limit)


@router.post("/fetch")
async def fetch_resource(req: FetchReq, request: Request):
    db = request.app.state.db
    acc_id = str(req.account_id or "").strip()
    if not acc_id:
        gw = getattr(request.app.state, "gateway", None)
        online = gw.online_accounts() if gw is not None else []
        acc_id = online[0] if online else "default"
    svc, st = _svc(request, acc_id)
    owner_qq = str(st.get("security.owner_qq") or "").strip()
    sender = str(req.sender_qq or "").strip()
    # 必须显式提供且匹配 owner_qq 才算主人；未传 sender_qq 时严禁默认当主人放行
    is_owner = bool(owner_qq and sender and sender == owner_qq)

    # 权限检查：无论是否传 sender_qq 都走权限档校验（必须允许 caps.web）
    sim = PermissionService(db, st).simulate(
        sender_qq=sender or "0", chat_id=req.chat_id, account_id=acc_id, owner_qq=owner_qq
    )
    if not sim.get("caps", {}).get("web", True):
        return {"ok": False, "error": "当前权限档未开放联网搜索与资源获取（caps.web=false）"}

    return svc.enqueue_fetch(
        account_id=acc_id,
        chat_id=req.chat_id,
        url=req.url,
        kind=req.kind,
        title=req.title,
        caption=req.caption,
        is_owner=is_owner,
        file_name=req.file_name,
    )


@router.get("/jobs")
def list_jobs(request: Request, account_id: str = "", limit: int = 30):
    svc, _ = _svc(request, account_id)
    return {"ok": True, "jobs": svc.list_jobs(account_id=account_id, limit=limit)}
