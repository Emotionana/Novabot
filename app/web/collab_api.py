"""DSH × 反重力衍生联动、统一审批抽屉与干跑试聊 API。"""

from __future__ import annotations

import shutil
import time
from pathlib import Path

from fastapi import APIRouter, Request
from pydantic import BaseModel

from ..collab_service import (
    ApprovalCenter,
    resolve_approval_policy,
    resolve_turn_plan,
)
from ..file_service import FileService
from ..permissions import PermissionService
from ..settings import Settings

router = APIRouter(prefix="/api/collab", tags=["collab"])


def _center(request: Request) -> ApprovalCenter:
    return ApprovalCenter(request.app.state.db)


class DecideIn(BaseModel):
    approve: bool = True
    kind: str = "collab"
    account_id: str = ""


class DryChatIn(BaseModel):
    account_id: str = ""
    sender_qq: str = ""
    chat_id: str = "private:10001"
    text: str = "你好，测试一下当前链路"
    execute_llm: bool = False


@router.get("/status")
async def collab_status(request: Request, account_id: str = ""):
    """返回 DSH 主底座状态 + 反重力 CLI 可用性 + 当前账号衍生联动与审批摘要。"""
    db = request.app.state.db
    acc_eff = str(account_id or "").strip()
    if not acc_eff:
        row = db.query_one("SELECT id FROM accounts WHERE enabled = 1 ORDER BY sort_order, id LIMIT 1")
        if row and row["id"]:
            acc_eff = str(row["id"])
    st = Settings(db, account_id=acc_eff)
    owner = str(st.get("security.owner_qq") or "")
    import os as _os

    default_cmd = str(Path.home() / ".gemini" / "bin" / ("agy.exe" if _os.name == "nt" else "agy"))
    cmd = str(st.get("llm.antigravity_command") or default_cmd).strip()
    agy_found = Path(cmd).is_file() or bool(shutil.which(cmd))

    probe_cached = getattr(request.app.state, "platform_probe", None) or {}
    dsh = probe_cached.get("dsh") or {"healthy": False, "status": "offline", "url": str(st.get("platform.dsh_url") or "")}

    perm_svc = PermissionService(db, st)
    owner_sim = perm_svc.simulate(sender_qq=owner or "owner", chat_id=f"private:{owner or '0'}", account_id=account_id, owner_qq=owner or "owner")
    group_sim = perm_svc.simulate(sender_qq="999999", chat_id="group:10000", account_id=account_id, owner_qq=owner)

    owner_plan = resolve_turn_plan(
        st, session_id=f"private:{owner or '0'}", sender_qq=owner,
        permissions=owner_sim["caps"], owner_qq=owner,
    )
    group_plan = resolve_turn_plan(
        st, session_id="group:10000", sender_qq="999999",
        permissions=group_sim["caps"], owner_qq=owner,
    )
    approval = resolve_approval_policy(st, session_id=f"private:{owner or '0'}", sender_qq=owner, owner_qq=owner)

    center = _center(request)
    pending_collab = center.list_requests(account_id=account_id, status="pending", limit=50)
    pending_files = FileService(db, st, account_id).pending()

    agent_on = bool(st.get("llm.agent_enabled"))
    agent_type = str(st.get("llm.agent_type") or "dsh").strip().lower()
    is_pure_agy = bool(agent_on and agent_type == "antigravity")
    return {
        "ok": True,
        "agent_enabled": agent_on,
        "agent_type": agent_type if agent_on else "api",
        "is_pure_antigravity": is_pure_agy,
        "dsh": dsh,
        "antigravity": {
            "installed": agy_found,
            "command": cmd,
            "model": str(st.get("llm.antigravity_model") or "gemini-4-neon"),
            "effort": str(st.get("llm.antigravity_effort") or "low"),
            "owner_effort": str(st.get("llm.antigravity_owner_private_effort") or "medium"),
            "app_data_dir": owner_plan["app_data_dir"],
        },
        "collab_enabled": bool(st.get("collab.enabled")),
        "owner_plan": owner_plan,
        "group_plan": group_plan,
        "approval": approval,
        "pending_count": len(pending_collab) + len(pending_files),
    }


@router.get("/approvals")
def list_approvals(request: Request, account_id: str = "", include_history: bool = True):
    """汇总待审批动作（Staging 文件改动 / 命令请求 + 出站箱文件外发）及最近历史。"""
    db = request.app.state.db
    center = _center(request)
    pending_collab = center.list_requests(account_id=account_id, status="pending", limit=50)

    # 合并文件模块的待审批项，统一在顶栏抽屉处理
    file_items: list[dict] = []
    acc_ids = [account_id] if account_id else [
        str(r["id"]) for r in db.query("SELECT id FROM accounts WHERE id != 'default'")
    ] or ["default"]
    seen_file_ids: set[str] = set()
    for acc in acc_ids:
        fsvc = FileService(db, Settings(db, account_id=acc), acc)
        for f in fsvc.pending():
            fid = str(f.get("id") or "")
            if not fid or fid in seen_file_ids:
                continue
            seen_file_ids.add(fid)
            file_items.append({
                "id": fid,
                "source": "file",
                "account_id": f.get("account_id") or acc,
                "chat_id": f.get("chat_id") or "",
                "sender_qq": f.get("sender") or "",
                "kind": "file_send",
                "title": f"发送文件：{f.get('name') or ''}",
                "detail": {"path": f.get("path") or "", "name": f.get("name") or ""},
                "status": "pending",
                "created_at": f.get("created_at") or time.time(),
            })

    for c in pending_collab:
        c["source"] = "collab"

    pending = sorted([*pending_collab, *file_items], key=lambda x: float(x.get("created_at") or 0), reverse=True)
    history = []
    if include_history:
        history = [
            x for x in center.list_requests(account_id=account_id, limit=30)
            if x.get("status") != "pending"
        ]
    audit = center.list_audit(account_id=account_id, limit=30)
    return {
        "ok": True,
        "pending_count": len(pending),
        "pending": pending,
        "history": history,
        "audit": audit,
    }


@router.post("/approvals/{req_id}/decide")
async def decide_approval(req_id: str, req: DecideIn, request: Request):
    db = request.app.state.db
    if req.kind == "file_send":
        fsvc = FileService(db, Settings(db, account_id=req.account_id), req.account_id)
        if not req.approve:
            return fsvc.reject(req_id)
        approved = fsvc.approve(req_id)
        if not approved.get("ok"):
            return approved
        gw = getattr(request.app.state, "gateway", None)
        if gw is not None:
            try:
                await gw.send_file_to_chat(
                    approved["account_id"], approved["chat_id"], approved["path"], approved["name"]
                )
                fsvc.mark_sent(req_id)
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "error": f"已批准但发送失败：{e}"}
        return {"ok": True, "status": "approved"}

    return _center(request).decide(req_id, approve=req.approve, actor="panel")


@router.post("/approvals/{req_id}/rollback")
def rollback_approval(req_id: str, request: Request):
    return _center(request).rollback_merge(req_id)


@router.post("/dry_chat")
async def dry_chat(req: DryChatIn, request: Request):
    """面板内干跑试聊与权限/联动模拟：不发真 QQ、不污染聊天记忆。"""
    from .. import config
    from ..adapters.llm.factory import build_llm

    db = request.app.state.db
    acc = req.account_id
    if not acc:
        row = db.query_one("SELECT id FROM accounts WHERE enabled = 1 AND id != 'default' ORDER BY sort_order, id LIMIT 1")
        acc = str(row["id"]) if row else ""
    st = Settings(db, account_id=acc)
    owner = str(st.get("security.owner_qq") or "")
    sender = str(req.sender_qq or owner or "10001").strip()
    chat_id = str(req.chat_id or f"private:{sender}").strip()

    perm_svc = PermissionService(db, st)
    sim = perm_svc.simulate(sender_qq=sender, chat_id=chat_id, account_id=acc, owner_qq=owner)
    plan = resolve_turn_plan(st, session_id=chat_id, sender_qq=sender, permissions=sim["caps"], owner_qq=owner)

    out = {
        "ok": True,
        "account_id": acc,
        "permission": sim,
        "plan": plan,
        "executed": False,
        "reply": "",
        "parts": [],
        "ms": 0,
        "error": "",
    }
    if not req.execute_llm:
        return out

    started = time.perf_counter()
    llm = build_llm(config.get(), st, acc)
    if llm is None:
        out["error"] = "当前未配置可用模型或 DSH 未连接"
        return out

    persona_prompt = ""
    persona = getattr(request.app.state, "platform_provider", None)
    if persona is not None:
        try:
            persona_prompt = persona.persona_prompt(
                chat_id=chat_id, sender_qq=sender, text=req.text, account_id=acc
            )
        except Exception:  # noqa: BLE001
            persona_prompt = ""
    system = "\n\n".join(x for x in [persona_prompt, perm_svc.prompt(sim["profile"])] if x)
    try:
        reply = await llm.chat(
            system=system,
            messages=[{"role": "user", "content": req.text}],
            permissions=sim["caps"],
            sender_qq=sender,
            profile_id=sim["profile"],
            session_id=chat_id,
            account_id=acc,
            stateless=True,
            max_tokens=int(st.get("llm.max_tokens") or 300),
        )
        out["executed"] = True
        out["ms"] = round((time.perf_counter() - started) * 1000)
        out["reply"] = (reply.text or "").strip()
        out["error"] = reply.error or ""
        if out["reply"]:
            from ..core.splitter import split_natural

            out["parts"] = split_natural(
                out["reply"],
                max_chars=int(st.get("output.group_split_chars" if chat_id.startswith("group:") else "output.split_chars") or 42),
                max_parts=int(st.get("output.group_split_max" if chat_id.startswith("group:") else "output.split_max") or 4),
                clean_md=bool(st.get("output.clean_markdown")),
            )
    except Exception as e:  # noqa: BLE001
        out["error"] = str(e)[:260]
    finally:
        closer = getattr(llm, "close", None)
        if callable(closer):
            try:
                res = closer()
                if hasattr(res, "__await__"):
                    await res
            except Exception:  # noqa: BLE001
                pass
    return out
