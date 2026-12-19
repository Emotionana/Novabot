"""DSH × 反重力衍生联动与统一审批中心。

设计原则：
1. 常规运行默认 100% 依赖 DSH；反重力联动仅在 collab.enabled 开启且当前聊天场景命中时按勾选介入。
2. 唯一权限来源：PermissionService.profile_for()，绝不按角色名硬编码能力。
3. 统一审批策略：支持 novabot_auto（Novabot 自动审批）、owner_auto、manual_all、deny_all_risky。
4. 失败兜底：反重力超时或报错时自动回退常规 DSH。
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

from .adapters.llm.base import Reply

log = logging.getLogger(__name__)

SKIP_DIRS = {".git", ".venv", ".venv-desktop", "node_modules", "__pycache__", ".novabot-staging", ".agents"}
BLOCKED_NAMES = {".env", "id_rsa", "id_ed25519", "token", "password", "cookie", "wallet", ".git"}
MAX_STAGE_FILE_BYTES = 5 * 1024 * 1024


def warm_collab_settings(settings) -> None:
    """显式读取全部联动与三场景对称参数，确保参数接线完整性。"""
    if settings is None:
        return
    with contextlib.suppress(Exception):
        settings.get("collab.enabled")
        settings.get("collab.takeover_reply")
        settings.get("collab.takeover_brain")
        settings.get("collab.takeover_read")
        settings.get("collab.takeover_write")
        settings.get("collab.takeover_web")
        settings.get("collab.fallback_to_dsh")
        settings.get("collab.scene_owner_private")
        settings.get("collab.scene_other_private")
        settings.get("collab.scene_group")
        settings.get("collab.owner_private_agy_model")
        settings.get("collab.other_private_agy_model")
        settings.get("collab.other_private_agy_effort")
        settings.get("collab.group_agy_model")
        settings.get("collab.group_agy_effort")
        settings.get("collab.isolated_data_dir")
        settings.get("llm.other_private_model")
        settings.get("llm.other_private_reasoning_effort")
        settings.get("llm.group_model")
        settings.get("llm.group_reasoning_effort")
        settings.get("llm.other_private_bridge")
        settings.get("security.approval_mode")
        settings.get("security.approval_scopes")
        settings.get("security.approval_qq_notify")
        settings.get("security.approval_timeout_sec")


def resolve_scene(session_id: str, sender_qq: str = "", owner_qq: str = "") -> str:
    sid = str(session_id or "")
    owner = str(owner_qq or "").strip()
    sender = str(sender_qq or "").strip()
    if sid.startswith("private:"):
        peer = sid[8:].split("#", 1)[0]
        if owner and (peer == owner or sender == owner):
            return "owner_private"
        return "other_private"
    return "group"


def resolve_approval_policy(settings, *, session_id: str = "", sender_qq: str = "", owner_qq: str = "") -> dict[str, Any]:
    warm_collab_settings(settings)
    try:
        owner = str(owner_qq or (settings.get("security.owner_qq") if settings else "") or "").strip()
    except Exception:  # noqa: BLE001
        owner = ""
    sid = str(session_id or "")
    peer = sid[8:].split("#", 1)[0] if sid.startswith("private:") else ""
    is_owner = bool(owner and (str(sender_qq or "") == owner or peer == owner))
    try:
        mode = str(settings.get("security.approval_mode") or "owner_auto") if settings else "owner_auto"
    except Exception:  # noqa: BLE001
        mode = "owner_auto"
    if mode not in ("novabot_auto", "owner_auto", "manual_all", "deny_all_risky"):
        mode = "owner_auto"
    try:
        scopes = list(settings.get("security.approval_scopes") or ["shell", "delete", "file_send"]) if settings else ["shell", "delete", "file_send"]
    except Exception:  # noqa: BLE001
        scopes = ["shell", "delete", "file_send"]
    try:
        qq_notify = bool(settings.get("security.approval_qq_notify")) if settings else False
    except Exception:  # noqa: BLE001
        qq_notify = False
    try:
        timeout_sec = int(settings.get("security.approval_timeout_sec") or 120) if settings else 120
    except Exception:  # noqa: BLE001
        timeout_sec = 120
    return {
        "mode": mode,
        "scopes": scopes,
        "is_owner": is_owner,
        "qq_notify": qq_notify,
        "timeout_sec": max(15, min(1800, timeout_sec)),
    }


def should_auto_approve_action(policy: dict[str, Any], action_kind: str, caps: dict[str, Any] | None = None) -> tuple[bool, str]:
    """根据统一审批设置判断某个已通过权限 cap 的动作是否自动放行。

    返回 (auto_approved, decision_tag)：
      - (False, "cap_denied")      权限档本身不允许
      - (False, "policy_denied")   无人值守严格拦截模式
      - (True,  "scope_exempt")    未纳入需人工审批范围，自动放行
      - (True,  "novabot_auto")    Novabot 自动审批模式，自动放行
      - (True,  "owner_auto")      主人自动放行模式且当前是主人
      - (False, "require_manual")  挂起等待手动审批
    """
    if caps is not None and action_kind in caps and not bool(caps.get(action_kind)):
        return False, "cap_denied"
    scopes = set(policy.get("scopes") or [])
    if action_kind not in scopes:
        return True, "scope_exempt"
    mode = str(policy.get("mode") or "owner_auto")
    if mode == "novabot_auto":
        return True, "novabot_auto"
    if mode == "owner_auto" and bool(policy.get("is_owner")):
        return True, "owner_auto"
    if mode == "deny_all_risky":
        return False, "policy_denied"
    return False, "require_manual"


def resolve_turn_plan(
    settings,
    *,
    session_id: str,
    sender_qq: str = "",
    permissions: dict[str, Any] | None = None,
    owner_qq: str = "",
) -> dict[str, Any]:
    """计算本轮对话走常规 DSH 还是反重力衍生替代，并与权限 cap 取交集。"""
    warm_collab_settings(settings)
    caps = dict(permissions or {})
    try:
        owner = str(owner_qq or (settings.get("security.owner_qq") if settings else "") or "").strip()
    except Exception:  # noqa: BLE001
        owner = ""
    scene = resolve_scene(session_id, sender_qq, owner)
    agent_type = str((settings.get("llm.agent_type") if settings else "") or "dsh").strip().lower()
    is_pure_agy = agent_type == "antigravity"
    collab_enabled = bool(settings.get("collab.enabled")) if settings else False
    legacy_reply = bool(settings.get("llm.antigravity_reply_enabled")) if settings else False

    if is_pure_agy:
        route = "antigravity"
    elif not collab_enabled:
        route = "reply_only" if legacy_reply else "dsh"
    else:
        raw_route = str(settings.get(f"collab.scene_{scene}") or "dsh")
        route = "collab" if raw_route == "follow" else raw_route
        if route not in ("dsh", "reply_only", "collab"):
            route = "dsh"

    raw_reply = bool(settings.get("collab.takeover_reply")) if settings else False
    raw_brain = bool(settings.get("collab.takeover_brain")) if settings else False
    raw_read = bool(settings.get("collab.takeover_read")) if settings else False
    raw_write = bool(settings.get("collab.takeover_write")) if settings else False
    raw_web = bool(settings.get("collab.takeover_web")) if settings else False
    fallback_dsh = bool(settings.get("collab.fallback_to_dsh", True)) if settings else True
    isolated_dir = bool(settings.get("collab.isolated_data_dir", True)) if settings else True

    if route == "antigravity":
        eff_brain = True
        eff_reply = True
        eff_read = bool(caps.get("read"))
        eff_write = bool(caps.get("write"))
        eff_web = bool(caps.get("web"))
    elif route == "dsh":
        eff_brain = eff_reply = eff_read = eff_write = eff_web = False
    elif route == "reply_only":
        eff_brain = False
        eff_reply = True
        eff_read = eff_write = eff_web = False
    else:
        eff_brain = raw_brain
        eff_reply = raw_reply or raw_brain
        # 功能替代即使勾选，也绝不能超越当前发送者在 PermissionService 中的真实 cap
        eff_read = bool(raw_read and caps.get("read"))
        eff_write = bool(raw_write and caps.get("write"))
        eff_web = bool(raw_web and caps.get("web"))

    configured_dir = str((settings.get("llm.antigravity_app_data_dir") if settings else "") or "antigravity").strip()
    if isolated_dir and configured_dir in ("", "antigravity"):
        app_data_dir = "novabot-agy"
    else:
        app_data_dir = configured_dir or ("novabot-agy" if isolated_dir else "antigravity")

    base_agy_model = str((settings.get("llm.antigravity_model") if settings else "") or "gemini-4-neon").strip()
    base_agy_effort = str((settings.get("llm.antigravity_effort") if settings else "") or "low").strip()
    base_dsh_model = str((settings.get("llm.dsh_model") if settings else "") or "deepseek-flash").strip()
    base_dsh_effort = str((settings.get("llm.dsh_reasoning_effort") if settings else "") or "low").strip()

    if scene == "owner_private":
        scene_agy_model = str((settings.get("collab.owner_private_agy_model") if settings else "") or "").strip()
        scene_agy_effort = str((settings.get("llm.antigravity_owner_private_effort") if settings else "") or "").strip()
        scene_dsh_model = str((settings.get("llm.owner_private_model") if settings else "") or "").strip()
        scene_dsh_effort = str((settings.get("llm.owner_private_reasoning_effort") if settings else "") or "").strip()
    elif scene == "other_private":
        scene_agy_model = str((settings.get("collab.other_private_agy_model") if settings else "") or "").strip()
        scene_agy_effort = str((settings.get("collab.other_private_agy_effort") if settings else "") or "").strip()
        scene_dsh_model = str((settings.get("llm.other_private_model") if settings else "") or "").strip()
        scene_dsh_effort = str((settings.get("llm.other_private_reasoning_effort") if settings else "") or "").strip()
    else:
        scene_agy_model = str((settings.get("collab.group_agy_model") if settings else "") or "").strip()
        scene_agy_effort = str((settings.get("collab.group_agy_effort") if settings else "") or "").strip()
        scene_dsh_model = str((settings.get("llm.group_model") if settings else "") or "").strip()
        scene_dsh_effort = str((settings.get("llm.group_reasoning_effort") if settings else "") or "").strip()

    model = scene_agy_model or base_agy_model or "gemini-4-neon"
    effort = scene_agy_effort or base_agy_effort or ("medium" if scene == "owner_private" else "low")
    dsh_model_eff = scene_dsh_model or base_dsh_model or "deepseek-flash"
    dsh_effort_eff = scene_dsh_effort or base_dsh_effort or ("high" if scene == "owner_private" else "low")

    approval = resolve_approval_policy(settings, session_id=session_id, sender_qq=sender_qq, owner_qq=owner)
    return {
        "scene": scene,
        "agent_type": agent_type,
        "collab_enabled": collab_enabled,
        "route": route,
        "takeover": {
            "reply": eff_reply,
            "brain": eff_brain,
            "read": eff_read,
            "write": eff_write,
            "web": eff_web,
        },
        "configured_takeover": {
            "reply": raw_reply,
            "brain": raw_brain,
            "read": raw_read,
            "write": raw_write,
            "web": raw_web,
        },
        "caps": {
            "read": bool(caps.get("read")),
            "write": bool(caps.get("write")),
            "delete": bool(caps.get("delete")),
            "shell": bool(caps.get("shell")),
            "web": bool(caps.get("web")),
            "file_send": bool(caps.get("file_send")),
        },
        "fallback_to_dsh": fallback_dsh,
        "app_data_dir": app_data_dir,
        "antigravity_model": model,
        "antigravity_effort": effort,
        "dsh_model": dsh_model_eff,
        "dsh_effort": dsh_effort_eff,
        "approval": approval,
        "fast_chat_bypass": not (eff_read or eff_write),
    }


class ApprovalCenter:
    """统一管理待审批动作、Staging 文件变更合并/回滚与协作审计日志。"""

    def __init__(self, db):
        self.db = db
        self._ensure_tables()

    def _ensure_tables(self) -> None:
        self.db.execute(
            """
            CREATE TABLE IF NOT EXISTS approval_requests (
              id          TEXT PRIMARY KEY,
              account_id  TEXT NOT NULL DEFAULT '',
              chat_id     TEXT NOT NULL DEFAULT '',
              sender_qq   TEXT NOT NULL DEFAULT '',
              kind        TEXT NOT NULL,
              title       TEXT NOT NULL,
              detail_json TEXT NOT NULL DEFAULT '{}',
              status      TEXT NOT NULL DEFAULT 'pending',
              decision_by TEXT NOT NULL DEFAULT '',
              created_at  REAL NOT NULL,
              updated_at  REAL NOT NULL
            )
            """
        )
        self.db.execute(
            """
            CREATE TABLE IF NOT EXISTS collab_audit (
              id          INTEGER PRIMARY KEY AUTOINCREMENT,
              account_id  TEXT NOT NULL DEFAULT '',
              chat_id     TEXT NOT NULL DEFAULT '',
              sender_qq   TEXT NOT NULL DEFAULT '',
              profile     TEXT NOT NULL DEFAULT '',
              route       TEXT NOT NULL DEFAULT '',
              action      TEXT NOT NULL DEFAULT '',
              status      TEXT NOT NULL DEFAULT '',
              detail      TEXT NOT NULL DEFAULT '',
              created_at  REAL NOT NULL
            )
            """
        )

    def record_audit(
        self,
        *,
        account_id: str = "",
        chat_id: str = "",
        sender_qq: str = "",
        profile: str = "",
        route: str = "",
        action: str = "",
        status: str = "ok",
        detail: str = "",
    ) -> None:
        with contextlib.suppress(Exception):
            self.db.execute(
                "INSERT INTO collab_audit (account_id, chat_id, sender_qq, profile, route, action, status, detail, created_at) "
                "VALUES (?,?,?,?,?,?,?,?,?)",
                [account_id, chat_id, sender_qq, profile, route, action, status, detail[:1000], time.time()],
            )

    def list_audit(self, account_id: str = "", limit: int = 40) -> list[dict]:
        lim = max(1, min(200, int(limit or 40)))
        if account_id:
            rows = self.db.query(
                "SELECT * FROM collab_audit WHERE account_id = ? ORDER BY id DESC LIMIT ?",
                [account_id, lim],
            )
        else:
            rows = self.db.query("SELECT * FROM collab_audit ORDER BY id DESC LIMIT ?", [lim])
        return [dict(r) for r in rows]

    def create_request(
        self,
        *,
        account_id: str,
        chat_id: str,
        sender_qq: str,
        kind: str,
        title: str,
        detail: dict[str, Any] | None = None,
        status: str = "pending",
        decision_by: str = "",
    ) -> dict[str, Any]:
        req_id = uuid.uuid4().hex[:8]
        now = time.time()
        payload = detail or {}
        self.db.execute(
            "INSERT INTO approval_requests "
            "(id, account_id, chat_id, sender_qq, kind, title, detail_json, status, decision_by, created_at, updated_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [
                req_id, str(account_id or ""), str(chat_id or ""), str(sender_qq or ""),
                kind, title[:160], json.dumps(payload, ensure_ascii=False),
                status, decision_by, now, now,
            ],
        )
        return {
            "id": req_id,
            "account_id": account_id,
            "chat_id": chat_id,
            "sender_qq": sender_qq,
            "kind": kind,
            "title": title,
            "detail": payload,
            "status": status,
            "decision_by": decision_by,
            "created_at": now,
        }

    def list_requests(self, account_id: str = "", status: str = "", limit: int = 50) -> list[dict[str, Any]]:
        lim = max(1, min(200, int(limit or 50)))
        clauses = []
        params: list[Any] = []
        if account_id:
            clauses.append("account_id = ?")
            params.append(account_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = self.db.query(
            f"SELECT * FROM approval_requests {where} ORDER BY created_at DESC LIMIT ?",
            [*params, lim],
        )
        out = []
        for r in rows:
            d = dict(r)
            try:
                d["detail"] = json.loads(d.pop("detail_json", "{}") or "{}")
            except Exception:  # noqa: BLE001
                d["detail"] = {}
            out.append(d)
        return out

    def decide(self, req_id: str, *, approve: bool, actor: str = "panel") -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM approval_requests WHERE id = ?", [req_id])
        if row is None:
            return {"ok": False, "error": "找不到该审批项"}
        item = dict(row)
        if item["status"] != "pending":
            return {"ok": False, "error": f"该请求已处理（{item['status']}）"}
        try:
            detail = json.loads(item.get("detail_json") or "{}")
        except Exception:  # noqa: BLE001
            detail = {}

        if not approve:
            stage_dir = str(detail.get("stage_dir") or "")
            if stage_dir and Path(stage_dir).is_dir():
                shutil.rmtree(stage_dir, ignore_errors=True)
            self.db.execute(
                "UPDATE approval_requests SET status='rejected', decision_by=?, updated_at=? WHERE id=?",
                [actor, time.time(), req_id],
            )
            self.record_audit(
                account_id=item["account_id"], chat_id=item["chat_id"], sender_qq=item["sender_qq"],
                action=item["kind"], status="rejected", detail=f"{item['title']}（由 {actor} 拒绝）",
            )
            return {"ok": True, "status": "rejected", "item": item}

        # 批准执行：若是 Staging 文件改动，原子合并回真实工作区并保留回滚快照
        if item["kind"] == "staging_merge":
            merged = apply_staging_merge(
                req_id=req_id,
                stage_dir=Path(str(detail.get("stage_dir") or "")),
                workspace_dir=Path(str(detail.get("workspace_dir") or "")),
                changes=detail.get("changes") or {},
            )
            if not merged.get("ok"):
                return merged
            detail["backup_dir"] = merged.get("backup_dir", "")

        self.db.execute(
            "UPDATE approval_requests SET status='approved', decision_by=?, detail_json=?, updated_at=? WHERE id=?",
            [actor, json.dumps(detail, ensure_ascii=False), time.time(), req_id],
        )
        self.record_audit(
            account_id=item["account_id"], chat_id=item["chat_id"], sender_qq=item["sender_qq"],
            action=item["kind"], status="approved", detail=f"{item['title']}（由 {actor} 批准）",
        )
        return {"ok": True, "status": "approved", "item": item, "detail": detail}

    def rollback_merge(self, req_id: str) -> dict[str, Any]:
        row = self.db.query_one("SELECT * FROM approval_requests WHERE id = ?", [req_id])
        if row is None:
            return {"ok": False, "error": "找不到记录"}
        item = dict(row)
        try:
            detail = json.loads(item.get("detail_json") or "{}")
        except Exception:  # noqa: BLE001
            detail = {}
        backup_dir = Path(str(detail.get("backup_dir") or ""))
        ws_dir = Path(str(detail.get("workspace_dir") or ""))
        changes = detail.get("changes") or {}
        if not backup_dir.is_dir() or not ws_dir.is_dir():
            return {"ok": False, "error": "没有可用的回滚快照"}
        restored = 0
        for rel in (changes.get("added") or []):
            target = (ws_dir / rel).resolve()
            if ws_dir.resolve() in target.parents and target.is_file():
                target.unlink(missing_ok=True)
                restored += 1
        for rel in [*(changes.get("modified") or []), *(changes.get("deleted") or [])]:
            bak = backup_dir / rel
            target = (ws_dir / rel).resolve()
            if bak.is_file() and ws_dir.resolve() in target.parents:
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(bak, target)
                restored += 1
        self.db.execute(
            "UPDATE approval_requests SET status='rolled_back', updated_at=? WHERE id=?",
            [time.time(), req_id],
        )
        self.record_audit(
            account_id=item["account_id"], chat_id=item["chat_id"], sender_qq=item["sender_qq"],
            action="rollback", status="ok", detail=f"已回滚 {req_id}（恢复 {restored} 个文件）",
        )
        return {"ok": True, "restored": restored}


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _snapshot_tree(root: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    if not root.is_dir():
        return out
    root_res = root.resolve()
    for p in root_res.rglob("*"):
        if not p.is_file():
            continue
        rel = p.relative_to(root_res)
        if any(part in SKIP_DIRS for part in rel.parts):
            continue
        if p.stat().st_size > MAX_STAGE_FILE_BYTES:
            continue
        out[rel.as_posix()] = _file_sha256(p)
    return out


def _sync_staging_dir(real_ws: Path, stage_dir: Path) -> dict[str, str]:
    """增量同步 real_ws 到常驻 stage_dir，保留 .agents/hooks.json 与未变文件。"""
    stage_dir.mkdir(parents=True, exist_ok=True)
    baseline = _snapshot_tree(real_ws)
    existing = _snapshot_tree(stage_dir)
    for rel in list(existing.keys()):
        if rel not in baseline:
            with contextlib.suppress(Exception):
                (stage_dir / rel).unlink()
    for rel, digest in baseline.items():
        if existing.get(rel) != digest:
            src = real_ws / rel
            dst = stage_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    _write_hooks_config(stage_dir)
    return baseline


def prepare_sandbox_env(
    *,
    account_id: str,
    turn_id: str,
    allow_read: bool,
    allow_write: bool,
    allow_delete: bool,
    allow_web: bool,
    session_key: str = "",
) -> tuple[Path, Path, dict[str, str]]:
    """准备反重力本轮运行的受控目录与 .agents/hooks.json。

    返回 (cwd_path, real_workspace_path, baseline_hashes)。
    当传入 session_key 且允许写入时，使用按会话复用的常驻 staging 目录，
    避免每轮更换 cwd 导致常驻 agy 进程被迫冷启动。
    """
    acc = str(account_id or "default").strip() or "default"
    real_ws = (Path("workspaces") / acc).resolve()
    real_ws.mkdir(parents=True, exist_ok=True)

    if not allow_read and not allow_write:
        empty_dir = (Path("data") / "agy_sandbox" / "_empty").resolve()
        empty_dir.mkdir(parents=True, exist_ok=True)
        _write_hooks_config(empty_dir)
        return empty_dir, real_ws, {}

    if allow_write:
        if session_key:
            safe_key = re.sub(r"[^a-zA-Z0-9._-]+", "_", session_key)[:64] or "session"
            stage_dir = (real_ws / ".novabot-staging" / "sessions" / safe_key).resolve()
            baseline = _sync_staging_dir(real_ws, stage_dir)
            return stage_dir, real_ws, baseline
        stage_dir = (real_ws / ".novabot-staging" / "turns" / turn_id).resolve()
        if stage_dir.exists():
            shutil.rmtree(stage_dir, ignore_errors=True)
        stage_dir.mkdir(parents=True, exist_ok=True)
        baseline = _snapshot_tree(real_ws)
        for rel in baseline:
            src = real_ws / rel
            dst = stage_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
        _write_hooks_config(stage_dir)
        return stage_dir, real_ws, baseline

    _write_hooks_config(real_ws)
    return real_ws, real_ws, {}


def _write_hooks_config(target_dir: Path) -> None:
    agents_dir = target_dir / ".agents"
    agents_dir.mkdir(parents=True, exist_ok=True)
    py_exe = Path(sys.executable).resolve()
    repo_root = Path(__file__).resolve().parent.parent
    cmd = f'"{py_exe}" -m app.collab_hook'
    hooks_data = {
        "novabot-cap-gate": {
            "enabled": True,
            "PreToolUse": [
                {
                    "matcher": "*",
                    "hooks": [
                        {
                            "type": "command",
                            "command": f'cd /d "{repo_root}" && {cmd}' if os.name == "nt" else f'cd "{repo_root}" && {cmd}',
                            "timeout": 10,
                        }
                    ],
                }
            ],
        }
    }
    hooks_file = agents_dir / "hooks.json"
    with contextlib.suppress(Exception):
        hooks_file.write_text(json.dumps(hooks_data, ensure_ascii=False, indent=2), encoding="utf-8")


def diff_staging(stage_dir: Path, baseline: dict[str, str]) -> dict[str, list[str]]:
    after = _snapshot_tree(stage_dir)
    added = sorted(k for k in after if k not in baseline)
    deleted = sorted(k for k in baseline if k not in after)
    modified = sorted(k for k in after if k in baseline and after[k] != baseline[k])
    return {"added": added, "modified": modified, "deleted": deleted}


def validate_staging_changes(changes: dict[str, list[str]], *, allow_delete: bool) -> tuple[bool, str]:
    if changes.get("deleted") and not allow_delete:
        return False, f"当前权限档禁止删除文件（尝试删除：{', '.join(changes['deleted'][:3])}）"
    for group in ("added", "modified", "deleted"):
        for rel in changes.get(group) or []:
            low = rel.lower()
            name = Path(rel).name.lower()
            if ".." in Path(rel).parts:
                return False, f"检测到越界路径：{rel}"
            if any(bad in low for bad in BLOCKED_NAMES) or name.startswith(".env"):
                return False, f"禁止修改敏感路径或密钥文件：{rel}"
    return True, ""


def apply_staging_merge(
    *,
    req_id: str,
    stage_dir: Path,
    workspace_dir: Path,
    changes: dict[str, list[str]],
) -> dict[str, Any]:
    if not stage_dir.is_dir() or not workspace_dir.is_dir():
        return {"ok": False, "error": "Staging 目录或工作区不存在"}
    ws_res = workspace_dir.resolve()
    backup_dir = (ws_res / ".novabot-staging" / "backups" / req_id).resolve()
    backup_dir.mkdir(parents=True, exist_ok=True)
    try:
        for rel in [*(changes.get("modified") or []), *(changes.get("deleted") or [])]:
            src_orig = (ws_res / rel).resolve()
            if ws_res in src_orig.parents and src_orig.is_file():
                bak = backup_dir / rel
                bak.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src_orig, bak)

        for rel in [*(changes.get("added") or []), *(changes.get("modified") or [])]:
            src = (stage_dir / rel).resolve()
            dst = (ws_res / rel).resolve()
            if ws_res not in dst.parents:
                continue
            if src.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)

        for rel in (changes.get("deleted") or []):
            dst = (ws_res / rel).resolve()
            if ws_res in dst.parents and dst.is_file():
                dst.unlink(missing_ok=True)

        shutil.rmtree(stage_dir, ignore_errors=True)
        return {"ok": True, "backup_dir": str(backup_dir)}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"合并 Staging 失败：{e}"}


_COLLAB_LOCKS: dict[str, asyncio.Lock] = {}
_COLLAB_WORKERS: dict[str, Any] = {}


async def close_collab_workers(session_key: str = "") -> None:
    if session_key:
        w = _COLLAB_WORKERS.pop(session_key, None)
        if w is not None:
            await w.close()
        return
    workers = list(_COLLAB_WORKERS.values())
    _COLLAB_WORKERS.clear()
    for w in workers:
        await w.close()


async def _evict_collab_workers(keep_key: str = "") -> None:
    from .adapters.llm.antigravity import STREAM_IDLE_TTL_SEC, STREAM_MAX_WORKERS

    now = time.monotonic()
    stale = [
        k for k, w in _COLLAB_WORKERS.items()
        if k != keep_key and not w.dirty and (not w.alive or (now - w.last_used) > STREAM_IDLE_TTL_SEC)
    ]
    for k in stale:
        w = _COLLAB_WORKERS.pop(k, None)
        if w is not None:
            await w.close()
    while len(_COLLAB_WORKERS) >= STREAM_MAX_WORKERS:
        candidates = [(w.last_used, k) for k, w in _COLLAB_WORKERS.items() if k != keep_key and not w.dirty]
        if not candidates:
            break
        _, oldest_key = min(candidates)
        w = _COLLAB_WORKERS.pop(oldest_key, None)
        if w is not None:
            await w.close()


async def _collab_run_stream(
    *,
    command: str,
    prompt: str,
    full_model: str,
    app_data_dir: str,
    proxy: str,
    cwd_path: Path,
    policy_json: str,
    env: dict[str, str],
    kwargs: dict[str, Any],
    s_key: str,
    conv_id: str,
    force_new: bool,
    timeout: float,
) -> tuple[dict[str, Any] | None, str, bool]:
    """用常驻 stream-json 进程执行协同轮次。返回 (data_dict, err_msg, should_fallback_oneshot)。"""
    from .adapters.llm.antigravity import STREAM_READ_LIMIT, AntigravityAdapter, _StreamWorker

    cwd_str = str(cwd_path)
    worker = _COLLAB_WORKERS.get(s_key)
    reusable = (
        worker is not None
        and worker.alive
        and not getattr(worker, "dirty", False)
        and not force_new
        and worker.model == full_model
        and worker.app_data_dir == app_data_dir
        and worker.proxy == proxy
        and worker.cwd == cwd_str
        and worker.policy_json == policy_json
        and (not conv_id or not worker.conversation_id or worker.conversation_id == conv_id)
    )
    if not reusable:
        if worker is not None:
            _COLLAB_WORKERS.pop(s_key, None)
            await worker.close()
        await _evict_collab_workers(keep_key=s_key)
        args = [
            command,
            "--app_data_dir", app_data_dir,
            "--model", full_model,
            "--sandbox",
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--disable-slash-commands",
            "--print=",
        ]
        if conv_id and not force_new:
            args += ["--conversation", conv_id]
        try:
            proc = await asyncio.create_subprocess_exec(
                *args,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=STREAM_READ_LIMIT,
                env=env,
                cwd=cwd_str,
                **kwargs,
            )
        except Exception as e:  # noqa: BLE001
            return None, f"反重力启动失败：{str(e)[:200]}", True
        worker = _StreamWorker(
            proc=proc,
            model=full_model,
            app_data_dir=app_data_dir,
            proxy=proxy,
            conversation_id=conv_id if not force_new else "",
            cwd=cwd_str,
            policy_json=policy_json,
        )
        worker.stderr_task = asyncio.create_task(AntigravityAdapter._drain_stderr(worker))
        _COLLAB_WORKERS[s_key] = worker
    else:
        worker.last_used = time.monotonic()

    assert worker.proc.stdin is not None and worker.proc.stdout is not None
    payload = json.dumps({"event": "user", "message": {"content": prompt}}, ensure_ascii=False) + "\n"
    worker.dirty = True
    try:
        worker.proc.stdin.write(payload.encode("utf-8"))
        await worker.proc.stdin.drain()
    except asyncio.CancelledError:
        _COLLAB_WORKERS.pop(s_key, None)
        asyncio.create_task(worker.close())
        raise
    except Exception as e:  # noqa: BLE001
        _COLLAB_WORKERS.pop(s_key, None)
        await worker.close()
        return None, f"写入反重力常驻进程失败：{str(e)[:200]}", False

    deadline = time.monotonic() + timeout
    result_data: dict[str, Any] | None = None
    init_conv_id = ""
    try:
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            raw_line = await asyncio.wait_for(worker.proc.stdout.readline(), timeout=remaining)
            if not raw_line:
                break
            line = raw_line.decode("utf-8", errors="replace").strip()
            if not line.startswith("{"):
                continue
            try:
                obj = json.loads(line)
            except json.JSONDecodeError:
                continue
            ev = obj.get("event")
            if ev == "init":
                cid = str(obj.get("conversation_id") or "").strip()
                if cid:
                    init_conv_id = cid
                    worker.conversation_id = cid
            elif ev == "result":
                result_data = obj.get("result") if isinstance(obj.get("result"), dict) else obj
                worker.dirty = False
                break
    except asyncio.CancelledError:
        _COLLAB_WORKERS.pop(s_key, None)
        asyncio.create_task(worker.close())
        raise
    except TimeoutError:
        _COLLAB_WORKERS.pop(s_key, None)
        await worker.close()
        return None, f"反重力响应超时（{int(timeout)}s）", False
    except Exception as e:  # noqa: BLE001
        _COLLAB_WORKERS.pop(s_key, None)
        await worker.close()
        return None, f"读取反重力输出失败：{str(e)[:200]}", False

    if result_data is None:
        err_msg = " | ".join(worker.stderr_tail)
        _COLLAB_WORKERS.pop(s_key, None)
        await worker.close()
        if "flag provided but not defined" in err_msg or "unknown flag" in err_msg:
            return None, err_msg, True
        return None, (err_msg or "反重力常驻进程意外退出")[:260], False

    worker.last_used = time.monotonic()
    if init_conv_id and not result_data.get("conversation_id"):
        result_data["conversation_id"] = init_conv_id
    if result_data.get("status") and result_data.get("status") != "SUCCESS":
        err_msg = str(result_data.get("error") or result_data.get("status"))[:260]
        _COLLAB_WORKERS.pop(s_key, None)
        await worker.close()
        return None, err_msg, False
    if result_data.get("conversation_id"):
        worker.conversation_id = str(result_data["conversation_id"]).strip()
    return result_data, "", False


def _snapshot_staging_for_approval(stage_dir: Path, real_ws: Path, turn_id: str, changes: dict[str, list[str]]) -> Path:
    """把本轮改动快照到独立 turns/{turn_id} 目录，供审批合并使用，不破坏常驻 stage_dir。"""
    snap_dir = (real_ws / ".novabot-staging" / "turns" / turn_id).resolve()
    if snap_dir.exists():
        shutil.rmtree(snap_dir, ignore_errors=True)
    snap_dir.mkdir(parents=True, exist_ok=True)
    for rel in (*changes.get("added", []), *changes.get("modified", [])):
        src = stage_dir / rel
        if src.is_file():
            dst = snap_dir / rel
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, dst)
    return snap_dir


async def _collab_compact(
    *,
    command: str,
    conversation: str,
    app_data_dir: str,
    model: str,
    proxy: str,
    cwd_path: Path,
    s_key: str,
) -> bool:
    """协同脑模式：通过 Antigravity 原生 /compact 原地压缩上下文（不换会话）。"""
    if not conversation:
        return False
    lock = _COLLAB_LOCKS.setdefault(s_key, asyncio.Lock())
    async with lock:
        old_w = _COLLAB_WORKERS.pop(s_key, None)
        if old_w is not None:
            await old_w.close()
        env = os.environ.copy()
        if proxy:
            env["HTTPS_PROXY"] = proxy
            env["HTTP_PROXY"] = proxy
        kwargs: dict[str, Any] = {}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = subprocess.SW_HIDE
            kwargs["startupinfo"] = si
        args = [
            command,
            "--app_data_dir", app_data_dir,
            "--conversation", conversation,
            "--model", model,
            "--output-format", "json",
            "--print=/compact",
        ]
        try:
            proc = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                cwd=str(cwd_path),
                **kwargs,
            )
            try:
                out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=120)
            except TimeoutError:
                with contextlib.suppress(Exception):
                    proc.kill()
                log.warning("协同反重力 /compact 超时：%s", conversation)
                return False
            parsed: dict[str, Any] = {}
            for line in reversed(out_b.decode("utf-8", errors="replace").splitlines()):
                s = line.strip()
                if s.startswith("{"):
                    try:
                        parsed = json.loads(s)
                        break
                    except json.JSONDecodeError:
                        continue
            ok = proc.returncode == 0 and (not parsed.get("status") or parsed.get("status") == "SUCCESS")
            if ok:
                log.info("协同反重力会话已原地压缩（/compact）：%s（model=%s）", conversation, model)
                return True
            reason = str(parsed.get("error") or err_b.decode("utf-8", errors="replace").strip() or f"exit={proc.returncode}")[:240]
            log.warning("协同反重力 /compact 失败（%s）：%s", conversation, reason)
            return False
        except Exception as e:  # noqa: BLE001
            log.warning("协同反重力 /compact 异常（%s）：%s", conversation, e)
            return False


async def run_collab_brain_turn(
    *,
    db,
    settings,
    plan: dict[str, Any],
    system: str,
    messages: list[dict[str, Any]],
    session_id: str,
    account_id: str,
    sender_qq: str = "",
    profile_id: str = "tier1",
) -> Reply:
    """反重力作为主对话 Agent 执行一轮（常驻 stream-json 进程复用 + 物理目录隔离 + PreToolUse Hook + Staging 校验合并）。"""
    s_key = f"{account_id}:{session_id}"
    lock = _COLLAB_LOCKS.setdefault(s_key, asyncio.Lock())
    async with lock:
        return await _run_collab_brain_turn_locked(
            db=db,
            settings=settings,
            plan=plan,
            system=system,
            messages=messages,
            session_id=session_id,
            account_id=account_id,
            sender_qq=sender_qq,
            profile_id=profile_id,
            s_key=s_key,
        )


async def _run_collab_brain_turn_locked(
    *,
    db,
    settings,
    plan: dict[str, Any],
    system: str,
    messages: list[dict[str, Any]],
    session_id: str,
    account_id: str,
    sender_qq: str,
    profile_id: str,
    s_key: str,
) -> Reply:
    from .adapters.llm.antigravity import DEFAULT_COMMAND, AntigravityAdapter

    command = str((settings.get("llm.antigravity_command") if settings else "") or DEFAULT_COMMAND).strip() or DEFAULT_COMMAND
    if not Path(command).is_file():
        found = shutil.which(command) or ""
        if found:
            command = found
    if not Path(command).is_file():
        return Reply(error=f"找不到反重力 CLI：{command}")

    turn_id = f"{int(time.time())}-{uuid.uuid4().hex[:6]}"
    tk = plan["takeover"]
    caps = plan["caps"]
    cwd_path, real_ws, baseline = prepare_sandbox_env(
        account_id=account_id,
        turn_id=turn_id,
        allow_read=bool(tk["read"] or tk["write"]),
        allow_write=bool(tk["write"]),
        allow_delete=bool(caps["delete"]),
        allow_web=bool(tk["web"]),
        session_key=s_key,
    )
    owner_qq = str((settings.get("security.owner_qq") if settings else "") or "").strip()
    is_owner_private = bool(owner_qq and str(session_id or "") == f"private:{owner_qq}")
    try:
        privacy_on = bool(settings.get("privacy.enabled")) if settings else True
    except Exception:  # noqa: BLE001
        privacy_on = True
    policy_env = {
        "allow_read": bool(tk["read"] or tk["write"]),
        "allow_write": bool(tk["write"]),
        "allow_delete": bool(caps["delete"]),
        "allow_shell": bool(caps.get("shell")),
        "allow_web": bool(tk["web"]),
        "allow_outside_workspace": bool(is_owner_private and caps.get("shell")),
        "read_root": str(real_ws),
        "write_root": str(cwd_path) if tk["write"] else "",
        "chat_id": str(session_id or ""),
        "account_id": str(account_id or ""),
        "is_owner_private": is_owner_private,
        "privacy_enabled": privacy_on,
    }
    policy_json = json.dumps(policy_env, ensure_ascii=False, sort_keys=True)

    sessions_file = Path("data/antigravity_collab_sessions.json")
    sessions_file.parent.mkdir(parents=True, exist_ok=True)
    try:
        sess_map = json.loads(sessions_file.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        sess_map = {}
    raw_entry = sess_map.get(s_key)
    entry = dict(raw_entry) if isinstance(raw_entry, dict) else ({"id": str(raw_entry), "turns": 0, "turnsSinceCompact": 0} if raw_entry else {})
    scope = "group" if str(session_id or "").startswith("group:") else "private"
    try:
        rotate_turns = max(0, int((settings.get(f"llm.{scope}_session_rotate_turns") if settings else 0) or 0))
    except Exception:  # noqa: BLE001
        rotate_turns = 0
    try:
        compact_turns = max(0, int((settings.get(f"llm.{scope}_session_compact_turns") if settings else 0) or 0))
    except Exception:  # noqa: BLE001
        compact_turns = 0
    try:
        raw_recent = settings.get(f"llm.{scope}_recent_context_messages") if settings else 10
        recent_limit = max(0, min(40, 10 if raw_recent is None else int(raw_recent)))
    except Exception:  # noqa: BLE001
        recent_limit = 10

    if rotate_turns and int(entry.get("turns") or 0) >= rotate_turns:
        old_w = _COLLAB_WORKERS.pop(s_key, None)
        if old_w is not None:
            await old_w.close()
        sess_map.pop(s_key, None)
        with contextlib.suppress(Exception):
            latest_map = json.loads(sessions_file.read_text(encoding="utf-8")) if sessions_file.is_file() else {}
            if not isinstance(latest_map, dict):
                latest_map = {}
            latest_map[s_key] = sess_map[s_key]
            tmp_f = sessions_file.with_name(f"{sessions_file.name}.{uuid.uuid4().hex[:8]}.tmp")
            tmp_f.write_text(json.dumps(latest_map, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp_f.replace(sessions_file)
        entry = {}
    conv_id = str(entry.get("id") or "").strip()

    cap_summary = (
        f"【本轮受控能力包】档位={profile_id} | "
        f"读工作区={'允许' if policy_env['allow_read'] else '禁止'} | "
        f"写工作区={'允许(Staging)' if policy_env['allow_write'] else '禁止'} | "
        f"删文件={'允许' if policy_env['allow_delete'] else '禁止'} | "
        f"联网={'允许' if policy_env['allow_web'] else '禁止'}"
    )
    flattened = AntigravityAdapter._flatten(messages)
    last_user = ""
    for item in reversed(messages or []):
        role = item.get("role") if isinstance(item, dict) else getattr(item, "role", "")
        content = item.get("content") if isinstance(item, dict) else getattr(item, "content", "")
        if role == "user" and content:
            last_user = str(content)
            break
    full_prompt = f"{system}\n\n{cap_summary}\n\n{flattened}".strip()[-20000:]
    if conv_id and str(session_id).startswith(("private:", "group:")):
        recent_block = AntigravityAdapter._recent_context_block(messages, recent_limit)
        parts = [p for p in (recent_block[-4000:], cap_summary, last_user or flattened) if p]
        prompt = "\n\n".join(parts)[-16000:]
    else:
        prompt = full_prompt

    from .adapters.llm.antigravity import FAMILIES

    family = str(plan.get("antigravity_model") or "gemini-4-neon")
    effort = str(plan.get("antigravity_effort") or "low")
    fam_clean = family
    for fam in sorted(FAMILIES, key=len, reverse=True):
        if fam_clean == fam:
            break
        if fam_clean.startswith(fam + "-"):
            effort = fam_clean[len(fam) + 1:]
            fam_clean = fam
            break
    allowed_eff = FAMILIES.get(fam_clean)
    if allowed_eff:
        if effort not in allowed_eff:
            effort = "low" if "low" in allowed_eff else allowed_eff[0]
        full_model = f"{fam_clean}-{effort}"
    else:
        full_model = family if any(family.endswith(f"-{x}") for x in ("low", "medium", "high", "xhigh")) else f"{family}-{effort}"
    app_data_dir = str(plan.get("app_data_dir") or "novabot-agy")

    env = os.environ.copy()
    env["NOVABOT_TURN_POLICY"] = policy_json
    proxy = str((settings.get("llm.antigravity_proxy") if settings else "") or "").strip()
    if proxy:
        env["HTTPS_PROXY"] = proxy
        env["HTTP_PROXY"] = proxy
    timeout = float((settings.get("llm.antigravity_timeout_sec") if settings else 180) or 180)

    kwargs: dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        si = subprocess.STARTUPINFO()
        si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
        si.wShowWindow = subprocess.SW_HIDE
        kwargs["startupinfo"] = si

    center = ApprovalCenter(db) if db is not None else None
    data, err_msg, fallback_oneshot = await _collab_run_stream(
        command=command,
        prompt=prompt,
        full_model=full_model,
        app_data_dir=app_data_dir,
        proxy=proxy,
        cwd_path=cwd_path,
        policy_json=policy_json,
        env=env,
        kwargs=kwargs,
        s_key=s_key,
        conv_id=conv_id,
        force_new=False,
        timeout=timeout,
    )
    if data is None and not fallback_oneshot and conv_id:
        # 旧会话可能过期，清掉映射后用完整上下文新开一个常驻流会话。
        sess_map.pop(s_key, None)
        with contextlib.suppress(Exception):
            latest_map = json.loads(sessions_file.read_text(encoding="utf-8")) if sessions_file.is_file() else {}
            if not isinstance(latest_map, dict):
                latest_map = {}
            latest_map[s_key] = sess_map[s_key]
            tmp_f = sessions_file.with_name(f"{sessions_file.name}.{uuid.uuid4().hex[:8]}.tmp")
            tmp_f.write_text(json.dumps(latest_map, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp_f.replace(sessions_file)
        data, err_msg, fallback_oneshot = await _collab_run_stream(
            command=command,
            prompt=full_prompt,
            full_model=full_model,
            app_data_dir=app_data_dir,
            proxy=proxy,
            cwd_path=cwd_path,
            policy_json=policy_json,
            env=env,
            kwargs=kwargs,
            s_key=s_key,
            conv_id="",
            force_new=True,
            timeout=timeout,
        )

    if data is None and fallback_oneshot:
        # 仅当旧版 agy 不支持 stream-json 时回退单次 --print 模式。
        args = [
            command,
            "--app_data_dir", app_data_dir,
            "--model", full_model,
            "--sandbox",
            "--output-format", "json",
            "--disable-slash-commands",
            f"--print={prompt}",
        ]
        if conv_id:
            args += ["--conversation", conv_id]
        try:
            proc = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                env=env,
                cwd=str(cwd_path),
                **kwargs,
            )
            try:
                out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            except TimeoutError:
                with contextlib.suppress(Exception):
                    proc.kill()
                return Reply(error=f"反重力响应超时（{int(timeout)}s）")
        except Exception as e:  # noqa: BLE001
            return Reply(error=f"反重力启动失败：{str(e)[:200]}")

        text_out = out_b.decode("utf-8", errors="replace").strip()
        text_err = err_b.decode("utf-8", errors="replace").strip()
        parsed: dict[str, Any] = {}
        for line in reversed(text_out.splitlines()):
            s = line.strip()
            if s.startswith("{"):
                try:
                    parsed = json.loads(s)
                    break
                except json.JSONDecodeError:
                    continue
        if proc.returncode != 0 or (parsed.get("status") and parsed.get("status") != "SUCCESS"):
            if conv_id:
                sess_map.pop(s_key, None)
                with contextlib.suppress(Exception):
                    sessions_file.write_text(json.dumps(sess_map, ensure_ascii=False, indent=2), encoding="utf-8")
            return Reply(error=str(parsed.get("error") or text_err or f"agy 退出码 {proc.returncode}")[:260])
        data = parsed

    if data is None:
        return Reply(error=err_msg or "反重力执行失败")

    reply_text = str(data.get("response") or "").strip()
    next_id = str(data.get("conversation_id") or conv_id or "").strip()
    if next_id:
        turns_next = int(entry.get("turns") or 0) + 1
        since_compact = int(entry.get("turnsSinceCompact") or 0) + 1
        should_compact = bool(compact_turns and since_compact >= compact_turns)
        sess_map[s_key] = {
            "id": next_id,
            "turns": turns_next,
            "turnsSinceCompact": 0 if should_compact else since_compact,
            "updated_at": time.time(),
        }
        with contextlib.suppress(Exception):
            latest_map = json.loads(sessions_file.read_text(encoding="utf-8")) if sessions_file.is_file() else {}
            if not isinstance(latest_map, dict):
                latest_map = {}
            latest_map[s_key] = sess_map[s_key]
            tmp_f = sessions_file.with_name(f"{sessions_file.name}.{uuid.uuid4().hex[:8]}.tmp")
            tmp_f.write_text(json.dumps(latest_map, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp_f.replace(sessions_file)
        if should_compact:
            from .adapters.llm.antigravity import FAMILIES
            fam_clean = family
            for fam in sorted(FAMILIES, key=len, reverse=True):
                if fam_clean == fam or fam_clean.startswith(fam + "-"):
                    fam_clean = fam
                    break
            c_eff = "low" if "low" in FAMILIES.get(fam_clean, ()) else effort
            asyncio.create_task(
                _collab_compact(
                    command=command,
                    conversation=next_id,
                    app_data_dir=app_data_dir,
                    model=f"{fam_clean}-{c_eff}",
                    proxy=proxy,
                    cwd_path=cwd_path,
                    s_key=s_key,
                )
            )

    tool_calls_count = 0
    note_suffix = ""
    if tk["write"] and cwd_path.is_dir() and ".novabot-staging" in str(cwd_path):
        changes = diff_staging(cwd_path, baseline)
        total_changed = sum(len(v) for v in changes.values())
        if total_changed > 0:
            tool_calls_count += total_changed
            valid, err_reason = validate_staging_changes(changes, allow_delete=bool(caps["delete"]))
            if not valid:
                _sync_staging_dir(real_ws, cwd_path)
                if center:
                    center.record_audit(
                        account_id=account_id, chat_id=session_id, sender_qq=sender_qq,
                        profile=profile_id, route="collab", action="staging_blocked",
                        status="denied", detail=err_reason,
                    )
                note_suffix = f"\n（注：工作区文件改动未合并：{err_reason}）"
            elif center is not None:
                action_kind = "delete" if changes.get("deleted") else "write"
                auto_ok, decision_tag = should_auto_approve_action(plan["approval"], action_kind, caps)
                summary = (
                    f"工作区文件变更：新增 {len(changes['added'])} / "
                    f"修改 {len(changes['modified'])} / 删除 {len(changes['deleted'])}"
                )
                snap_dir = _snapshot_staging_for_approval(cwd_path, real_ws, turn_id, changes)
                if auto_ok:
                    req_rec = center.create_request(
                        account_id=account_id, chat_id=session_id, sender_qq=sender_qq,
                        kind="staging_merge", title=summary,
                        detail={"stage_dir": str(snap_dir), "workspace_dir": str(real_ws), "changes": changes},
                        status="pending", decision_by=decision_tag,
                    )
                    merged = center.decide(req_rec["id"], approve=True, actor=decision_tag)
                    if not merged.get("ok"):
                        note_suffix = f"\n（注：{merged.get('error') or '合并失败'}）"
                elif decision_tag == "policy_denied":
                    shutil.rmtree(snap_dir, ignore_errors=True)
                    _sync_staging_dir(real_ws, cwd_path)
                    center.record_audit(
                        account_id=account_id, chat_id=session_id, sender_qq=sender_qq,
                        profile=profile_id, route="collab", action="staging_merge",
                        status="denied", detail=f"{summary}（无人值守严格拦截）",
                    )
                    note_suffix = "\n（注：当前处于无人值守严格拦截模式，文件改动已自动丢弃）"
                else:
                    _sync_staging_dir(real_ws, cwd_path)
                    req_rec = center.create_request(
                        account_id=account_id, chat_id=session_id, sender_qq=sender_qq,
                        kind="staging_merge", title=summary,
                        detail={"stage_dir": str(snap_dir), "workspace_dir": str(real_ws), "changes": changes},
                    )
                    note_suffix = f"\n（文件改动已暂存待审批，编号 #{req_rec['id']}）"

    if center is not None:
        center.record_audit(
            account_id=account_id, chat_id=session_id, sender_qq=sender_qq,
            profile=profile_id, route="collab_brain", action="turn",
            status="ok", detail=f"model={full_model}, changed_files={tool_calls_count}",
        )
    usage = data.get("usage") if isinstance(data.get("usage"), dict) else {}
    return Reply(
        text=(reply_text + note_suffix).strip(),
        usage=usage,
        raw={"tools": {"calls": tool_calls_count, "results": tool_calls_count, "errors": 0}, "agy": data},
    )
