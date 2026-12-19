"""Antigravity CLI（agy）适配器：把 Gemini 模型接进 Novabot。

Antigravity IDE 本身没有 OpenAI 兼容接口，但它的 CLI 支持：

    agy --model gemini-4-neon-high --print="..." --output-format json

这里用 agy 的 conversation_id 维护每个 QQ 会话的上下文。
图片/视频先由 Novabot 的媒体理解（DSH 视觉）转成文字，再交给 agy。
"""

from __future__ import annotations

import asyncio
import collections
import contextlib
import json
import logging
import os
import shutil
import sqlite3
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path

from .base import BaseAdapter, Capabilities, Reply

log = logging.getLogger(__name__)

STREAM_IDLE_TTL_SEC = 600.0
STREAM_MAX_WORKERS = 8
STREAM_READ_LIMIT = 4 * 1024 * 1024
VISION_MAX_TURNS = 12
VISION_IDLE_TTL_SEC = 300.0
VISION_DEFAULT_MODEL = "gemini-helium-low"

_VISION_LOCKS: dict[int, asyncio.Lock] = {}
_VISION_WORKERS: dict[int, tuple[_StreamWorker, int]] = {}


async def close_vision_workers() -> None:
    """关闭全部常驻视觉/语音/看视频 agy 进程。"""
    items = list(_VISION_WORKERS.values())
    _VISION_WORKERS.clear()
    for worker, _ in items:
        await worker.close()


@dataclass
class _StreamWorker:
    proc: asyncio.subprocess.Process
    model: str
    app_data_dir: str
    proxy: str
    conversation_id: str = ""
    cwd: str = ""
    policy_json: str = ""
    dirty: bool = False
    last_used: float = field(default_factory=time.monotonic)
    stderr_tail: collections.deque[str] = field(default_factory=lambda: collections.deque(maxlen=20))
    stderr_task: asyncio.Task | None = None

    @property
    def alive(self) -> bool:
        return self.proc.returncode is None

    async def close(self) -> None:
        if self.proc.stdin is not None:
            with contextlib.suppress(Exception):
                self.proc.stdin.close()
        if self.proc.returncode is None:
            try:
                await asyncio.wait_for(self.proc.wait(), timeout=2.0)
            except Exception:  # noqa: BLE001
                with contextlib.suppress(Exception):
                    self.proc.kill()
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(self.proc.wait(), timeout=2.0)
        if self.stderr_task is not None and not self.stderr_task.done():
            self.stderr_task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await asyncio.wait_for(self.stderr_task, timeout=1.0)

FAMILIES: dict[str, tuple[str, ...]] = {
    "gemini-4-neon": ("low", "medium", "high", "xhigh"),
    "gemini-helium": ("low", "medium", "high", "xhigh"),
    "gemini-4-hydrogen": ("low", "medium", "high", "xhigh"),
    "gemini-4-carbon": ("low", "medium", "high"),
    "gemini-4-argon": ("low", "medium", "high"),
    "gemini-3.8-flash": ("low", "medium", "high"),
    "gemini-pro-orchestrator": ("neon", "carbon", "argon"),
    "claude-opus-5-5": ("low", "medium", "high"),
    "claude-sonnet-5-5": ("low", "medium", "high"),
    "gpt-oss-120b": ("medium",),
}

DEFAULT_COMMAND = str(Path.home() / ".gemini" / "bin" / ("agy.exe" if os.name == "nt" else "agy"))


def _clean(value: object) -> str:
    return str(value or "").strip()


class AntigravityAdapter(BaseAdapter):
    def __init__(
        self,
        *,
        settings,
        account_id: str = "",
        name: str = "antigravity",
        command: str = "",
    ):
        self.settings = settings
        self.account_id = account_id
        self.name = name
        self.command = command or _clean(self._get("llm.antigravity_command")) or DEFAULT_COMMAND
        self._locks: dict[str, asyncio.Lock] = {}
        self._workers: dict[str, _StreamWorker] = {}
        self._sessions_path = Path("data/antigravity_sessions.json")
        self._projects_path = Path("data/antigravity_projects.json")
        self._sessions_path.parent.mkdir(parents=True, exist_ok=True)
        if self.settings is not None:
            # 显式读取，参数接线检查需要看到这些 key。
            self.settings.get("llm.antigravity_model")
            self.settings.get("llm.antigravity_effort")
            self.settings.get("llm.antigravity_owner_private_effort")
            self.settings.get("llm.antigravity_command")
            self.settings.get("llm.antigravity_app_data_dir")
            self.settings.get("llm.antigravity_proxy")
            self.settings.get("llm.antigravity_timeout_sec")
            self.settings.get("llm.private_session_compact_turns")
            self.settings.get("llm.private_session_rotate_turns")
            self.settings.get("llm.private_recent_context_messages")
            self.settings.get("llm.group_session_compact_turns")
            self.settings.get("llm.group_session_rotate_turns")
            self.settings.get("llm.group_recent_context_messages")

    def _get(self, key: str, default=None):
        try:
            return self.settings.get(key)
        except Exception:  # noqa: BLE001
            return default

    def capabilities(self) -> Capabilities:
        return Capabilities(tools=False, images=False, streaming=False, max_context=32768)

    def _app_data_dir(self) -> str:
        isolated = self._get("collab.isolated_data_dir", None)
        configured = _clean(self._get("llm.antigravity_app_data_dir", ""))
        if isolated is True:
            return configured if configured and configured != "antigravity" else "novabot-agy"
        if isolated is False:
            return configured or "antigravity"
        return configured or "antigravity"

    def _family_effort(self, session_id: str) -> tuple[str, str]:
        owner = _clean(self._get("security.owner_qq"))
        sid = str(session_id or "")
        private = sid.startswith("private:")
        is_owner_private = bool(private and owner and sid == f"private:{owner}")
        is_group = sid.startswith("group:")

        base_family = _clean(self._get("llm.antigravity_model", "gemini-4-neon")) or "gemini-4-neon"
        base_effort = _clean(self._get("llm.antigravity_effort", "low")) or "low"
        if is_owner_private:
            family = _clean(self._get("collab.owner_private_agy_model")) or base_family
            effort = _clean(self._get("llm.antigravity_owner_private_effort")) or base_effort or "medium"
        elif is_group:
            family = _clean(self._get("collab.group_agy_model")) or base_family
            effort = _clean(self._get("collab.group_agy_effort")) or base_effort
        else:
            family = _clean(self._get("collab.other_private_agy_model")) or base_family
            effort = _clean(self._get("collab.other_private_agy_effort")) or base_effort

        # 兼容用户填了带档位的完整 ID，统一拆成 family + effort。
        for fam in sorted(FAMILIES, key=len, reverse=True):
            if family == fam:
                break
            if family.startswith(fam + "-"):
                effort = family[len(fam) + 1:]
                family = fam
                break
        allowed = FAMILIES.get(family, ("low", "medium", "high"))
        if effort not in allowed:
            effort = "medium" if is_owner_private and "medium" in allowed else ("low" if "low" in allowed else allowed[0])
        return family, effort

    def _session_key(self, session_id: str) -> str:
        return f"{self.account_id}:{session_id}"

    def _load_sessions(self) -> dict:
        try:
            return json.loads(self._sessions_path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            return {}

    def _save_sessions(self, data: dict) -> None:
        try:
            tmp = self._sessions_path.with_name(f"{self._sessions_path.name}.{uuid.uuid4().hex[:8]}.tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self._sessions_path)
        except Exception as e:  # noqa: BLE001
            log.warning("保存 Antigravity 会话失败：%s", e)

    @staticmethod
    def _entry(value) -> dict:
        if isinstance(value, dict):
            return dict(value)
        if isinstance(value, str) and value:
            return {"id": value, "turns": 0, "turnsSinceCompact": 0}
        return {}

    def _scope(self, session_id: str) -> str:
        return "group" if str(session_id or "").startswith("group:") else "private"

    def _turns_config(self, session_id: str, name: str) -> int:
        try:
            return max(0, int(self._get(f"llm.{self._scope(session_id)}_session_{name}", 0) or 0))
        except Exception:  # noqa: BLE001
            return 0

    def _recent_context_limit(self, session_id: str) -> int:
        try:
            raw = self._get(f"llm.{self._scope(session_id)}_recent_context_messages", 10)
            val = 10 if raw is None else int(raw)
            return max(0, min(40, val))
        except Exception:  # noqa: BLE001
            return 10

    @staticmethod
    def _recent_context_block(messages, limit: int) -> str:
        """提取除去最后一条用户消息外的最近 N 条聊天记录，供复用会话或压缩后无缝衔接。"""
        if limit <= 0 or not messages:
            return ""
        items: list[tuple[str, str]] = []
        for m in messages:
            if isinstance(m, dict):
                role = str(m.get("role") or "")
                content = str(m.get("content") or "")
            else:
                role = str(getattr(m, "role", ""))
                content = str(getattr(m, "content", ""))
            if role in ("user", "assistant") and content:
                items.append((role, content))
        if len(items) <= 1:
            return ""
        recent = items[:-1][-limit:]
        lines = [
            f"{'我' if role == 'assistant' else '对方'}：{content[:500]}"
            for role, content in recent
        ]
        return "【最近聊天】\n" + "\n".join(lines) if lines else ""

    async def _compact(self, conversation: str, *, session_key: str = "", model: str = "") -> bool:
        """通过 Antigravity 原生 /compact 斜杠命令原地压缩上下文窗口（不换会话）。"""
        if not conversation:
            return False
        command = self._resolve_command()
        if not Path(command).is_file():
            return False

        async def _do_compact() -> bool:
            if session_key:
                old_w = self._workers.pop(session_key, None)
                if old_w is not None:
                    await old_w.close()
            app_data_dir = self._app_data_dir()
            compact_model = _clean(model) or "gemini-helium-low"
            env, kwargs = self._subprocess_env_kwargs()
            args = [
                command,
                "--app_data_dir", app_data_dir,
                "--conversation", conversation,
                "--model", compact_model,
                "--output-format", "json",
                "--print=/compact",
            ]
            try:
                proc = await asyncio.create_subprocess_exec(
                    *args,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    env=env,
                    cwd=str(self._workspace()),
                    **kwargs,
                )
                try:
                    out, err = await asyncio.wait_for(proc.communicate(), timeout=120)
                except TimeoutError:
                    with contextlib.suppress(Exception):
                        proc.kill()
                    log.warning("Antigravity /compact 超时：%s", conversation)
                    return False
                text_out = out.decode("utf-8", errors="replace").strip()
                text_err = err.decode("utf-8", errors="replace").strip()
                data = {}
                for line in reversed(text_out.splitlines()):
                    line = line.strip()
                    if not line.startswith("{"):
                        continue
                    try:
                        data = json.loads(line)
                        break
                    except json.JSONDecodeError:
                        continue
                ok = proc.returncode == 0 and (not data.get("status") or data.get("status") == "SUCCESS")
                if ok:
                    log.info("Antigravity 会话已原地压缩（/compact）：%s（model=%s）", conversation, compact_model)
                    return True
                reason = str(data.get("error") or text_err or f"exit={proc.returncode}")[:240]
                log.warning("Antigravity /compact 失败（%s）：%s", conversation, reason)
                return False
            except Exception as e:  # noqa: BLE001
                log.warning("Antigravity /compact 异常（%s）：%s", conversation, e)
                return False

        if session_key:
            lock = self._locks.setdefault(session_key, asyncio.Lock())
            async with lock:
                return await _do_compact()
        return await _do_compact()

    def reset_session(self, session_id: str = "") -> int:
        sessions = self._load_sessions()
        if session_id:
            key = self._session_key(session_id)
            worker = self._workers.pop(key, None)
            if worker is not None:
                with contextlib.suppress(RuntimeError):
                    asyncio.get_running_loop().create_task(worker.close())
            if key in sessions:
                sessions.pop(key, None)
                self._save_sessions(sessions)
                return 1
            return 0
        for worker in list(self._workers.values()):
            with contextlib.suppress(RuntimeError):
                asyncio.get_running_loop().create_task(worker.close())
        self._workers.clear()
        removed = len(sessions)
        self._save_sessions({})
        return removed

    async def aclose(self) -> None:
        workers = list(self._workers.values())
        self._workers.clear()
        for worker in workers:
            await worker.close()

    async def close(self) -> None:
        await self.aclose()

    @staticmethod
    def _flatten(messages) -> str:
        lines: list[str] = []
        for m in messages or []:
            if isinstance(m, dict):
                role = str(m.get("role") or "user")
                content = str(m.get("content") or "")
            else:
                role = str(getattr(m, "role", "user"))
                content = str(getattr(m, "content", ""))
            if not content:
                continue
            who = "助手" if role == "assistant" else ("系统" if role == "system" else "对方")
            lines.append(f"{who}：{content}")
        return "\n".join(lines)

    def _bot_name(self) -> str:
        db = getattr(self.settings, "db", None) if self.settings is not None else None
        if db is not None:
            try:
                row = db.query_one("SELECT name FROM accounts WHERE id = ?", [self.account_id])
                if row and row["name"]:
                    return str(row["name"])
            except Exception:  # noqa: BLE001
                pass
        return "Antigravity"

    def _session_title(self, session_id: str) -> str:
        sid = str(session_id or "chat")
        if sid.startswith("private:"):
            tail = f"私聊 {sid[8:]}"
        elif sid.startswith("group:"):
            tail = f"群 {sid[6:]}"
        elif sid.startswith("internal"):
            tail = "内部"
        else:
            tail = sid
        return f"Novabot·{self._bot_name()} · {tail}"

    def _set_title(self, conversation: str, session_id: str) -> None:
        if not conversation:
            return
        app_data_dir = self._app_data_dir()
        db_path = Path.home() / ".gemini" / app_data_dir / "conversation_summaries.db"
        if not db_path.is_file():
            return
        title = self._session_title(session_id)
        try:
            con = sqlite3.connect(str(db_path), timeout=3)
            try:
                con.execute(
                    "UPDATE conversation_summaries SET title=?, preview=? WHERE conversation_id=?",
                    [title, title, conversation],
                )
                con.commit()
            finally:
                con.close()
        except Exception as e:  # noqa: BLE001
            log.debug("设置 Antigravity 会话标题失败：%s", e)

    def _load_projects(self) -> dict[str, str]:
        try:
            data = json.loads(self._projects_path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except Exception:  # noqa: BLE001
            return {}

    def _save_projects(self, data: dict[str, str]) -> None:
        try:
            tmp = self._projects_path.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(self._projects_path)
        except Exception as e:  # noqa: BLE001
            log.warning("保存 Antigravity 项目映射失败：%s", e)

    def _project_key(self) -> str:
        return f"{self._app_data_dir()}:{self.account_id or 'default'}"

    @staticmethod
    def _norm_uri_path(uri: str) -> str:
        from urllib.parse import unquote
        s = unquote(str(uri or "")).strip().lower()
        if s.startswith("file:///"):
            s = s[8:]
        return s.replace("\\", "/").rstrip("/")

    def _discover_gui_project_id(self) -> str:
        """从 Antigravity 摘要库只读自动发现左侧栏可见的真实工作区 Project ID。

        优先匹配当前 Bot 的专属目录（workspaces/<account_id>）；若用户尚未在左侧栏单独添加该 Bot 目录，
        自动回落到 Novabot 主目录（D:/Novabot）的可见 Project，确保会话立刻显示在左侧栏而不是落入隐藏的 CLI 项目。
        """
        app_data_dir = self._app_data_dir()
        db_path = Path.home() / ".gemini" / app_data_dir / "conversation_summaries.db"
        if not db_path.is_file():
            return ""
        bot_path = str(self._workspace()).replace("\\", "/").lower().rstrip("/")
        root_path = str(Path.cwd().resolve()).replace("\\", "/").lower().rstrip("/")
        bot_match = ""
        root_match = ""
        try:
            con = sqlite3.connect(str(db_path), timeout=2)
            try:
                rows = con.execute(
                    "SELECT project_id, workspace_uris FROM conversation_summaries "
                    "WHERE project_id IS NOT NULL AND length(project_id) > 0 "
                    "AND project_id <> 'default-cli-project' "
                    "ORDER BY last_modified_time DESC LIMIT 200"
                ).fetchall()
            finally:
                con.close()
            for pid, uris_raw in rows:
                pid_s = _clean(pid)
                raw = str(uris_raw or "")
                # 桌面端左侧栏真实添加的工作区 URI 带 URL 编码盘符（如 file:///d%3A/...）
                is_gui_proj = "%3a" in raw.lower()
                if not is_gui_proj:
                    continue
                try:
                    uris = json.loads(raw)
                except Exception:  # noqa: BLE001
                    uris = []
                for u in uris if isinstance(uris, list) else []:
                    norm = self._norm_uri_path(str(u))
                    if norm == bot_path and not bot_match:
                        bot_match = pid_s
                    elif norm == root_path and not root_match:
                        root_match = pid_s
                if bot_match:
                    break
        except Exception as e:  # noqa: BLE001
            log.debug("自动发现 Antigravity 左侧工作区失败：%s", e)
        return bot_match or root_match

    def _is_conversation_archived_or_missing(self, conversation: str) -> bool:
        """只读检查 Antigravity 会话是否已被用户归档或删除。"""
        cid = _clean(conversation)
        if not cid:
            return False
        app_data_dir = self._app_data_dir()
        db_path = Path.home() / ".gemini" / app_data_dir / "conversation_summaries.db"
        if not db_path.is_file():
            return False
        try:
            con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True, timeout=1)
            try:
                # 1) 若摘要表非空但已查不到该会话，说明已被删除
                row = con.execute(
                    "SELECT 1 FROM conversation_summaries WHERE conversation_id = ? LIMIT 1",
                    (cid,),
                ).fetchone()
                if row is None:
                    any_row = con.execute("SELECT 1 FROM conversation_summaries LIMIT 1").fetchone()
                    if any_row is not None:
                        return True
                # 2) 检查 FTS 元数据行（chunk_index = -1）的 archived 标记
                fts_row = con.execute(
                    "SELECT archived FROM conversations_fts "
                    "WHERE conversation_id = ? AND chunk_index = -1 "
                    "ORDER BY rowid DESC LIMIT 1",
                    (cid,),
                ).fetchone()
                if fts_row is not None and int(fts_row[0] or 0) == 1:
                    return True
            finally:
                con.close()
        except Exception as e:  # noqa: BLE001
            log.debug("检查 Antigravity 会话归档状态失败：%s", e)
        return False

    def _project_args(self) -> list[str]:
        pid = _clean(self._load_projects().get(self._project_key()))
        if not pid:
            pid = self._discover_gui_project_id()
        if pid:
            return ["--project", pid]
        return []

    async def _set_title_later(self, conversation: str, session_id: str) -> None:
        # agy 结束进程后还会异步写一次 summary；等它写完再在后台线程改名，
        # 避免 SQLite 锁阻塞 asyncio 事件循环。
        await asyncio.sleep(2)
        await asyncio.to_thread(self._set_title, conversation, session_id)

    def _workspace(self) -> Path:
        path = Path("workspaces") / (self.account_id or "antigravity")
        path.mkdir(parents=True, exist_ok=True)
        return path.resolve()

    def _resolve_command(self) -> str:
        command = self.command
        if not Path(command).is_file():
            found = shutil.which(command)
            if found:
                command = found
        return command

    def _subprocess_env_kwargs(self, policy_json: str = "") -> tuple[dict[str, str], dict]:
        env = os.environ.copy()
        proxy = _clean(self._get("llm.antigravity_proxy"))
        if proxy:
            env["HTTPS_PROXY"] = proxy
            env["HTTP_PROXY"] = proxy
        if policy_json:
            env["NOVABOT_TURN_POLICY"] = policy_json
        kwargs: dict = {}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
            startupinfo = subprocess.STARTUPINFO()
            startupinfo.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startupinfo.wShowWindow = subprocess.SW_HIDE
            kwargs["startupinfo"] = startupinfo
        return env, kwargs

    def _prepare_policy(
        self, permissions: dict | None, *, chat_id: str = "", account_id: str = "",
    ) -> tuple[Path, str, bool, bool]:
        """按 Novabot PermissionService 档位准备本轮工作目录、PreToolUse Hook 与策略 JSON。

        返回 (cwd_path, policy_json, sandbox, fast_mode)。
        """
        ws = self._workspace()
        if not isinstance(permissions, dict) or not permissions:
            return ws, "", False, False
        allow_read = bool(permissions.get("read", False) or permissions.get("write", False))
        allow_write = bool(permissions.get("write", False))
        allow_delete = bool(permissions.get("delete", False))
        allow_web = bool(permissions.get("web", True))
        allow_shell = bool(permissions.get("shell", False))
        fast_mode = bool(permissions.get("fast_mode", False))
        is_owner_profile = str(permissions.get("id") or "").strip().lower() == "owner"
        is_owner_private = bool(is_owner_profile and str(chat_id or "").startswith("private:"))
        privacy_enabled = bool(self._get("privacy.enabled", True))
        allow_outside_workspace = bool(allow_shell or is_owner_profile)
        if not allow_read and not allow_write:
            cwd_path = (Path("data") / "agy_sandbox" / "_empty").resolve()
            cwd_path.mkdir(parents=True, exist_ok=True)
        else:
            cwd_path = ws
        try:
            from ...collab_service import _write_hooks_config
            _write_hooks_config(cwd_path)
        except Exception:  # noqa: BLE001
            pass
        policy = {
            "allow_read": allow_read,
            "allow_write": allow_write,
            "allow_delete": allow_delete,
            "allow_web": allow_web,
            "allow_shell": allow_shell,
            "allow_outside_workspace": allow_outside_workspace,
            "fast_mode": fast_mode,
            "chat_id": str(chat_id or ""),
            "account_id": str(account_id or self.account_id or ""),
            "is_owner_private": is_owner_private,
            "privacy_enabled": privacy_enabled,
            "read_root": str(ws),
            "write_root": str(ws) if allow_write else "",
        }
        return cwd_path, json.dumps(policy, ensure_ascii=False, sort_keys=True), (not allow_shell), fast_mode

    async def _evict_workers(self, *, keep_key: str = "") -> None:
        now = time.monotonic()
        stale = [
            k for k, w in self._workers.items()
            if k != keep_key and not w.dirty and (not w.alive or (now - w.last_used) > STREAM_IDLE_TTL_SEC)
        ]
        for k in stale:
            w = self._workers.pop(k, None)
            if w is not None:
                await w.close()
        while len(self._workers) >= STREAM_MAX_WORKERS:
            candidates = [(w.last_used, k) for k, w in self._workers.items() if k != keep_key and not w.dirty]
            if not candidates:
                break
            _, oldest_key = min(candidates)
            w = self._workers.pop(oldest_key, None)
            if w is not None:
                await w.close()

    @staticmethod
    async def _drain_stderr(worker: _StreamWorker) -> None:
        assert worker.proc.stderr is not None
        try:
            while True:
                line = await worker.proc.stderr.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").strip()
                if text:
                    worker.stderr_tail.append(text)
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass

    async def _get_or_spawn_worker(
        self,
        *,
        command: str,
        model: str,
        app_data_dir: str,
        proxy: str,
        session_key: str,
        conversation: str,
        force_new: bool,
        cwd_path: Path,
        policy_json: str = "",
        sandbox: bool = False,
        fast_mode: bool = False,
    ) -> _StreamWorker:
        cwd_str = str(cwd_path)
        existing = self._workers.get(session_key)
        if (
            existing is not None
            and existing.alive
            and not existing.dirty
            and not force_new
            and existing.model == model
            and existing.app_data_dir == app_data_dir
            and existing.proxy == proxy
            and existing.cwd == cwd_str
            and existing.policy_json == policy_json
            and (not conversation or not existing.conversation_id or existing.conversation_id == conversation)
        ):
            existing.last_used = time.monotonic()
            return existing

        if existing is not None:
            self._workers.pop(session_key, None)
            await existing.close()

        await self._evict_workers(keep_key=session_key)
        args = [
            command,
            "--app_data_dir", app_data_dir,
            "--model", model,
            *self._project_args(),
            "--input-format", "stream-json",
            "--output-format", "stream-json",
            "--disable-slash-commands",
            "--print=",
        ]
        if fast_mode:
            args += ["--mode", "auto", "--dangerously-skip-permissions"]
        if sandbox:
            args.insert(3, "--sandbox")
        if conversation and not force_new:
            args += ["--conversation", conversation]
        env, kwargs = self._subprocess_env_kwargs(policy_json=policy_json)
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
        worker = _StreamWorker(
            proc=proc,
            model=model,
            app_data_dir=app_data_dir,
            proxy=proxy,
            conversation_id=conversation if not force_new else "",
            cwd=cwd_str,
            policy_json=policy_json,
        )
        worker.stderr_task = asyncio.create_task(self._drain_stderr(worker))
        self._workers[session_key] = worker
        return worker

    async def _run_stream(
        self,
        *,
        command: str,
        prompt: str,
        model: str,
        app_data_dir: str,
        proxy: str,
        session_key: str,
        conversation: str,
        force_new: bool,
        timeout: float,
        cwd_path: Path,
        policy_json: str = "",
        sandbox: bool = False,
        fast_mode: bool = False,
    ) -> tuple[Reply | None, bool]:
        """用常驻 stream-json 进程跑一轮对话。返回 (Reply, should_fallback_oneshot)。"""
        try:
            worker = await self._get_or_spawn_worker(
                command=command,
                model=model,
                app_data_dir=app_data_dir,
                proxy=proxy,
                session_key=session_key,
                conversation=conversation,
                force_new=force_new,
                cwd_path=cwd_path,
                policy_json=policy_json,
                sandbox=sandbox,
                fast_mode=fast_mode,
            )
        except Exception as e:  # noqa: BLE001
            log.warning("Antigravity 常驻进程启动失败，回退单次模式：%s", e)
            return None, True

        assert worker.proc.stdin is not None and worker.proc.stdout is not None
        payload = json.dumps({"event": "user", "message": {"content": prompt}}, ensure_ascii=False) + "\n"
        worker.dirty = True
        try:
            worker.proc.stdin.write(payload.encode("utf-8"))
            await asyncio.wait_for(worker.proc.stdin.drain(), timeout=15.0)
        except asyncio.CancelledError:
            self._workers.pop(session_key, None)
            asyncio.create_task(worker.close())
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("Antigravity 写入常驻进程失败：%s", e)
            self._workers.pop(session_key, None)
            await worker.close()
            return None, False

        deadline = time.monotonic() + timeout
        result_data: dict | None = None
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
                    cid = _clean(obj.get("conversation_id"))
                    if cid:
                        init_conv_id = cid
                        worker.conversation_id = cid
                elif ev == "result":
                    result_data = obj.get("result") if isinstance(obj.get("result"), dict) else obj
                    worker.dirty = False
                    break
        except asyncio.CancelledError:
            # 任务被中途取消（如新消息抢占/超时取消）时必须销毁常驻进程，
            # 否则上一轮的 result 会残留在 stdout 缓冲区，导致后续每轮答非所问错位。
            self._workers.pop(session_key, None)
            asyncio.create_task(worker.close())
            raise
        except TimeoutError:
            self._workers.pop(session_key, None)
            await worker.close()
            return Reply(error=f"Antigravity 超时（{int(timeout)} 秒）"), False
        except Exception as e:  # noqa: BLE001
            log.warning("Antigravity 读取常驻输出异常：%s", e)
            self._workers.pop(session_key, None)
            await worker.close()
            return None, False

        if result_data is None:
            err_msg = " | ".join(worker.stderr_tail)
            self._workers.pop(session_key, None)
            await worker.close()
            # 命令行参数不被旧版 agy 识别时，回退到单次 --print 模式。
            if "flag provided but not defined" in err_msg or "unknown flag" in err_msg:
                return None, True
            return Reply(error=(err_msg or "Antigravity 常驻进程意外退出")[:300]), False

        worker.last_used = time.monotonic()
        status = str(result_data.get("status") or "")
        if status and status != "SUCCESS":
            err_msg = str(result_data.get("error") or status)[:300]
            self._workers.pop(session_key, None)
            await worker.close()
            return Reply(error=err_msg), False

        reply = str(result_data.get("response") or "").strip()
        new_id = _clean(result_data.get("conversation_id")) or init_conv_id
        if new_id:
            worker.conversation_id = new_id
            sessions = self._load_sessions()
            current = self._entry(sessions.get(session_key))
            current["id"] = new_id
            sessions[session_key] = current
            self._save_sessions(sessions)
            asyncio.create_task(self._set_title_later(new_id, session_key.split(":", 1)[-1]))
        usage = result_data.get("usage") or {}
        return Reply(text=reply, usage=usage if isinstance(usage, dict) else {}, raw=result_data), False

    async def _run_oneshot(
        self,
        *,
        command: str,
        prompt: str,
        model: str,
        app_data_dir: str,
        session_key: str,
        conversation: str,
        force_new: bool,
        timeout: float,
        cwd_path: Path,
        policy_json: str = "",
        sandbox: bool = False,
        fast_mode: bool = False,
    ) -> Reply:
        args = [
            command, "--app_data_dir", app_data_dir,
            "--model", model,
            *self._project_args(),
            "--output-format", "json",
            "--disable-slash-commands",
            f"--print={prompt}",
        ]
        if fast_mode:
            args += ["--mode", "auto", "--dangerously-skip-permissions"]
        if sandbox:
            args.insert(3, "--sandbox")
        if conversation and not force_new:
            args += ["--conversation", conversation]
        env, kwargs = self._subprocess_env_kwargs(policy_json=policy_json)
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
                out, err = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            except TimeoutError:
                with contextlib.suppress(Exception):
                    proc.kill()
                return Reply(error=f"Antigravity 超时（{int(timeout)} 秒）")
        except Exception as e:  # noqa: BLE001
            return Reply(error=f"Antigravity 启动失败：{str(e)[:200]}")
        text_out = out.decode("utf-8", errors="replace").strip()
        text_err = err.decode("utf-8", errors="replace").strip()
        data = {}
        for line in reversed(text_out.splitlines()):
            line = line.strip()
            if not line.startswith("{"):
                continue
            try:
                data = json.loads(line)
                break
            except json.JSONDecodeError:
                continue
        if proc.returncode != 0:
            return Reply(error=(data.get("error") or text_err or f"agy 退出码 {proc.returncode}")[:300])
        if data.get("status") and data.get("status") != "SUCCESS":
            return Reply(error=str(data.get("error") or data.get("status"))[:300])
        reply = str(data.get("response") or "").strip()
        new_id = _clean(data.get("conversation_id"))
        if new_id:
            sessions = self._load_sessions()
            current = self._entry(sessions.get(session_key))
            current["id"] = new_id
            sessions[session_key] = current
            self._save_sessions(sessions)
            asyncio.create_task(self._set_title_later(new_id, session_key.split(":", 1)[-1]))
        usage = data.get("usage") or {}
        return Reply(text=reply, usage=usage if isinstance(usage, dict) else {}, raw=data)

    async def _run(
        self,
        *,
        prompt: str,
        model: str,
        session_key: str,
        force_new: bool = False,
        fallback_prompt: str = "",
        permissions: dict | None = None,
        chat_id: str = "",
        account_id: str = "",
    ) -> Reply:
        command = self._resolve_command()
        if not Path(command).is_file():
            return Reply(error=f"找不到 agy：{command}")
        sessions = self._load_sessions()
        entry = self._entry(sessions.get(session_key))
        conversation = _clean(entry.get("id"))
        app_data_dir = self._app_data_dir()
        proxy = _clean(self._get("llm.antigravity_proxy"))
        timeout = float(self._get("llm.antigravity_timeout_sec", 180) or 180)
        cwd_path, policy_json, sandbox, fast_mode = self._prepare_policy(
            permissions, chat_id=chat_id, account_id=account_id,
        )

        reply, fallback_oneshot = await self._run_stream(
            command=command,
            prompt=prompt,
            model=model,
            app_data_dir=app_data_dir,
            proxy=proxy,
            session_key=session_key,
            conversation=conversation,
            force_new=force_new,
            timeout=timeout,
            cwd_path=cwd_path,
            policy_json=policy_json,
            sandbox=sandbox,
            fast_mode=fast_mode,
        )
        if reply is not None and reply.ok:
            return reply
        if fallback_oneshot:
            reply = await self._run_oneshot(
                command=command,
                prompt=prompt,
                model=model,
                app_data_dir=app_data_dir,
                session_key=session_key,
                conversation=conversation,
                force_new=force_new,
                timeout=timeout,
                cwd_path=cwd_path,
                policy_json=policy_json,
                sandbox=sandbox,
                fast_mode=fast_mode,
            )
            if reply.ok:
                return reply
        if conversation and not force_new:
            # 会话可能已过期，或从 CLI 数据目录切到 IDE 数据目录后旧 ID 不存在。
            # 丢掉映射，立刻用完整 prompt 开一个新会话。
            sessions.pop(session_key, None)
            self._save_sessions(sessions)
            return await self._run(
                prompt=fallback_prompt or prompt,
                model=model,
                session_key=session_key,
                force_new=True,
                permissions=permissions,
                chat_id=chat_id,
                account_id=account_id,
            )
        if reply is None or (not reply.ok and not force_new):
            # 常驻进程偶发断开、或隔夜空闲后首次拉起遇代理/鉴权短暂抖动时，自动延迟 1 秒重试一次。
            log.warning("Antigravity 首轮失败（%s）：%s，自动重试一次", session_key, getattr(reply, "error", "无响应"))
            await asyncio.sleep(1.0)
            retry_reply, _ = await self._run_stream(
                command=command,
                prompt=fallback_prompt or prompt,
                model=model,
                app_data_dir=app_data_dir,
                proxy=proxy,
                session_key=session_key,
                conversation="",
                force_new=True,
                timeout=timeout,
                cwd_path=cwd_path,
                policy_json=policy_json,
                sandbox=sandbox,
                fast_mode=fast_mode,
            )
            if retry_reply is not None and retry_reply.ok:
                return retry_reply
            oneshot_reply = await self._run_oneshot(
                command=command,
                prompt=fallback_prompt or prompt,
                model=model,
                app_data_dir=app_data_dir,
                session_key=session_key,
                conversation="",
                force_new=True,
                timeout=timeout,
                cwd_path=cwd_path,
                policy_json=policy_json,
                sandbox=sandbox,
                fast_mode=fast_mode,
            )
            if not oneshot_reply.ok:
                log.warning("Antigravity 重试仍失败（%s）：%s", session_key, oneshot_reply.error)
            return oneshot_reply
        if not reply.ok:
            log.warning("Antigravity 调用失败（%s）：%s", session_key, reply.error)
        return reply

    async def chat(
        self,
        system: str = "",
        messages=None,
        *,
        tools: list[dict] | None = None,
        max_tokens: int | None = None,
        temperature: float | None = None,
        session_id: str = "",
        account_id: str = "",
        **kwargs,
    ) -> Reply:
        permissions = kwargs.get("permissions")
        family, effort = self._family_effort(session_id)
        model = f"{family}-{effort}"
        persistent = str(session_id or "").startswith(("private:", "group:"))
        # 内部判断/蒸馏/翻译等不是聊天会话：所有账号共用一个 internal 会话，
        # 不按每个临时任务各开一个 conversation。
        chat_key = session_id if persistent else "internal"
        key = self._session_key(chat_key)
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            sessions = self._load_sessions()
            entry = self._entry(sessions.get(key))
            existing_id = _clean(entry.get("id"))
            archived_or_missing = False
            if existing_id:
                try:
                    archived_or_missing = await asyncio.wait_for(
                        asyncio.to_thread(self._is_conversation_archived_or_missing, existing_id),
                        timeout=5.0,
                    )
                except Exception:  # noqa: BLE001
                    archived_or_missing = False
            if archived_or_missing:
                log.info("Antigravity 会话已归档或删除（%s -> %s），自动开启新会话", key, existing_id)
                old_w = self._workers.pop(key, None)
                if old_w is not None:
                    asyncio.create_task(old_w.close())
                sessions.pop(key, None)
                self._save_sessions(sessions)
                entry = {}
            rotate = self._turns_config(session_id, "rotate_turns")
            if rotate and int(entry.get("turns") or 0) >= rotate:
                old_w = self._workers.pop(key, None)
                if old_w is not None:
                    asyncio.create_task(old_w.close())
                sessions.pop(key, None)
                self._save_sessions(sessions)
                entry = {}
            has_conversation = bool(_clean(entry.get("id")))
            flattened = self._flatten(messages)
            full_prompt = (system + "\n\n" + flattened).strip()[-20000:]
            # agy/IDE 的会话标题取首条用户输入；把 DSH 命名放到最前面，
            # 避免标题变成一大段人格卡开头（包括旧会话失效走 fallback 重建的场景）。
            title = self._session_title(str(session_id or ""))
            full_prompt = f"【{title}】\n{full_prompt}"
            if has_conversation and persistent:
                # 已有 agy conversation 时，不重复塞历史聊天记录（agy 自己维护），
                # 但参考 DSH 每轮同步注入最新 system（实时人格锚点、好感/情绪、本轮新召回记忆与规则），
                # 防止长对话人设衰减或新记忆喂不进去。
                last_user = ""
                for item in reversed(messages or []):
                    if isinstance(item, dict):
                        role = str(item.get("role") or "")
                        content = str(item.get("content") or "")
                    else:
                        role = str(getattr(item, "role", ""))
                        content = str(getattr(item, "content", ""))
                    if role == "user" and content:
                        last_user = content
                        break
                cur_msg = last_user or flattened
                sys_ctx = str(system or "").strip()
                recent_block = self._recent_context_block(messages, self._recent_context_limit(session_id))
                sections: list[str] = []
                if recent_block:
                    sections.append(recent_block[-4000:])
                if sys_ctx:
                    sections.append(f"【本轮实时人设、状态与记忆】\n{sys_ctx[-8000:]}")
                sections.append(f"【当前消息】\n{cur_msg}")
                prompt = "\n\n".join(sections)[-16000:]
            else:
                prompt = full_prompt
            if not prompt:
                prompt = "在吗"
            reply = await self._run(
                prompt=prompt,
                model=model,
                session_key=key,
                fallback_prompt=full_prompt,
                permissions=permissions if isinstance(permissions, dict) else None,
                chat_id=str(session_id or ""),
                account_id=str(account_id or self.account_id or ""),
            )
            if reply.ok:
                sessions = self._load_sessions()
                saved = self._entry(sessions.get(key))
                saved["turns"] = int(saved.get("turns") or 0) + 1
                saved["turnsSinceCompact"] = int(saved.get("turnsSinceCompact") or 0) + 1
                if saved.get("id"):
                    sessions[key] = saved
                    self._save_sessions(sessions)
                    asyncio.create_task(self._set_title_later(str(saved["id"]), session_id))
                    compact = self._turns_config(session_id, "compact_turns")
                    if compact and int(saved["turnsSinceCompact"]) >= compact:
                        saved["turnsSinceCompact"] = 0
                        self._save_sessions(sessions)
                        compact_eff = "low" if "low" in FAMILIES.get(family, ()) else effort
                        compact_model = f"{family}-{compact_eff}"
                        asyncio.create_task(
                            self._compact(str(saved["id"]), session_key=key, model=compact_model)
                        )
            return reply

    def _vision_model(self) -> str:
        """选择平台识图模型：优先轻量快速的多模态档位，避免高思考开销拖慢识图。"""
        base_family = _clean(self._get("llm.antigravity_model", ""))
        for fam in sorted(FAMILIES, key=len, reverse=True):
            if base_family == fam or base_family.startswith(fam + "-"):
                if fam.startswith(("gemini-", "claude-")):
                    # gemini-helium 最快最稳；其余模型族用 low 档
                    eff = "low" if "low" in FAMILIES.get(fam, ()) else FAMILIES[fam][0]
                    return f"{fam}-{eff}"
                break
        return VISION_DEFAULT_MODEL

    async def vision(
        self,
        data: bytes,
        mime: str,
        prompt: str,
        *,
        max_tokens: int = 500,
    ) -> str:
        """通过 Antigravity CLI（平台识图）直接看图，不调用任何本地视觉模型。"""
        _ = max_tokens
        command = self._resolve_command()
        if not Path(command).is_file():
            raise RuntimeError(f"找不到 agy：{command}")
        ext = {
            "image/jpeg": ".jpg",
            "image/png": ".png",
            "image/gif": ".gif",
            "image/webp": ".webp",
        }.get((mime or "").split(";")[0].lower(), ".jpg")
        tmp_dir = (Path("data") / "media" / "vision_tmp").resolve()
        tmp_dir.mkdir(parents=True, exist_ok=True)
        img_path = tmp_dir / f"v_{uuid.uuid4().hex[:12]}{ext}"
        img_path.write_bytes(data)

        model = self._vision_model()
        app_data_dir = "novabot-agy"
        proxy = _clean(self._get("llm.antigravity_proxy"))
        timeout = min(90.0, float(self._get("llm.antigravity_timeout_sec", 90) or 90))
        vision_prompt = (
            f"请调用 read_file 读取图片 {img_path}，然后严格按以下要求回答：\n"
            f"{prompt}\n"
            "只输出最终识别结果纯文本，不要输出 Markdown，不要解释你调用了什么工具。"
        )
        loop_id = id(asyncio.get_running_loop())
        lock = _VISION_LOCKS.setdefault(loop_id, asyncio.Lock())
        try:
            async with lock:
                last_err = ""
                for attempt in range(2):
                    reply, err = await self._run_vision_turn(
                        loop_id=loop_id,
                        command=command,
                        model=model,
                        app_data_dir=app_data_dir,
                        proxy=proxy,
                        tmp_dir=tmp_dir,
                        prompt=vision_prompt,
                        timeout=timeout,
                        force_new=(attempt > 0),
                    )
                    if reply:
                        return reply
                    last_err = err or "Antigravity 识图返回为空"
                raise RuntimeError(last_err)
        finally:
            with contextlib.suppress(Exception):
                img_path.unlink(missing_ok=True)

    async def transcribe(
        self,
        data: bytes,
        mime: str,
        *,
        language: str = "zh",
    ) -> str:
        """通过 Antigravity CLI（平台语音识别）直接转写音频，不调用本地 Whisper。"""
        command = self._resolve_command()
        if not Path(command).is_file():
            raise RuntimeError(f"找不到 agy：{command}")
        ext = {
            "audio/wav": ".wav",
            "audio/x-wav": ".wav",
            "audio/mpeg": ".mp3",
            "audio/mp3": ".mp3",
            "audio/ogg": ".ogg",
            "audio/mp4": ".m4a",
            "audio/aac": ".aac",
            "audio/flac": ".flac",
        }.get((mime or "").split(";")[0].lower(), ".wav")
        tmp_dir = (Path("data") / "media" / "vision_tmp").resolve()
        tmp_dir.mkdir(parents=True, exist_ok=True)
        audio_path = tmp_dir / f"a_{uuid.uuid4().hex[:12]}{ext}"
        audio_path.write_bytes(data)

        model = self._vision_model()
        app_data_dir = "novabot-agy"
        proxy = _clean(self._get("llm.antigravity_proxy"))
        timeout = min(90.0, float(self._get("llm.antigravity_timeout_sec", 90) or 90))
        lang = _clean(language) or "zh"
        asr_prompt = (
            f"请调用 read_file 读取音频文件 {audio_path}，逐字准确转写音频里说的话"
            f"（主要语言：{lang}，保留自然标点）。"
            "只输出转写后的纯文本，不要输出 Markdown，不要解释工具调用；如果听不清或没有语音，只输出“无语音”。"
        )
        loop_id = id(asyncio.get_running_loop())
        lock = _VISION_LOCKS.setdefault(loop_id, asyncio.Lock())
        try:
            async with lock:
                last_err = ""
                for attempt in range(2):
                    reply, err = await self._run_vision_turn(
                        loop_id=loop_id,
                        command=command,
                        model=model,
                        app_data_dir=app_data_dir,
                        proxy=proxy,
                        tmp_dir=tmp_dir,
                        prompt=asr_prompt,
                        timeout=timeout,
                        force_new=(attempt > 0),
                    )
                    if reply:
                        cleaned = reply.strip()
                        if cleaned.strip(" 。.!（）()") in ("无语音", "没有语音", "空"):
                            return ""
                        return cleaned[:1000]
                    last_err = err or "Antigravity 语音识别返回为空"
                raise RuntimeError(last_err)
        finally:
            with contextlib.suppress(Exception):
                audio_path.unlink(missing_ok=True)

    async def watch_video(
        self,
        data: bytes | None = None,
        mime: str = "video/mp4",
        prompt: str = "",
        *,
        path: Path | str | None = None,
        audio_path: Path | str | None = None,
        max_tokens: int = 800,
    ) -> str:
        """通过 Antigravity CLI（read_file 原生多模态）直接观看视频画面与声音。"""
        _ = max_tokens
        command = self._resolve_command()
        if not Path(command).is_file():
            raise RuntimeError(f"找不到 agy：{command}")

        tmp_dir = (Path("data") / "media" / "vision_tmp").resolve()
        tmp_dir.mkdir(parents=True, exist_ok=True)
        cleanup_path: Path | None = None

        if path is not None:
            video_path = Path(path).resolve()
            if not video_path.is_file():
                raise RuntimeError(f"找不到视频文件：{video_path}")
        elif data is not None:
            ext = {
                "video/mp4": ".mp4",
                "video/webm": ".webm",
                "video/quicktime": ".mov",
                "video/x-matroska": ".mkv",
                "video/x-flv": ".flv",
                "video/mpeg": ".mpeg",
                "video/avi": ".avi",
                "video/x-msvideo": ".avi",
                "video/3gpp": ".3gp",
            }.get((mime or "").split(";")[0].lower(), ".mp4")
            video_path = tmp_dir / f"vid_{uuid.uuid4().hex[:12]}{ext}"
            video_path.write_bytes(data)
            cleanup_path = video_path
        else:
            raise ValueError("watch_video 需要提供 data 或 path")

        extra_audio = ""
        if audio_path is not None:
            ap = Path(audio_path).resolve()
            if ap.is_file():
                extra_audio = f"（如果该视频没有音轨，请同时调用 read_file 读取配套音频文件 {ap}）"

        user_prompt = _clean(prompt) or (
            "请结合视频的画面、文字/字幕与语音内容，客观清晰地总结这个视频讲了什么，包括核心主题、关键步骤或结论。"
        )
        model = self._vision_model()
        app_data_dir = "novabot-agy"
        proxy = _clean(self._get("llm.antigravity_proxy"))
        timeout = min(210.0, max(120.0, float(self._get("llm.antigravity_timeout_sec", 120) or 120)))
        watch_prompt = (
            f"请调用 read_file 读取视频文件 {video_path}{extra_audio}，结合画面与声音，严格按以下要求回答：\n"
            f"{user_prompt}\n"
            "只输出最终结果纯文本，不要输出 Markdown，不要解释你调用了什么工具。"
        )
        loop_id = id(asyncio.get_running_loop())
        lock = _VISION_LOCKS.setdefault(loop_id, asyncio.Lock())
        try:
            async with lock:
                last_err = ""
                for attempt in range(2):
                    reply, err = await self._run_vision_turn(
                        loop_id=loop_id,
                        command=command,
                        model=model,
                        app_data_dir=app_data_dir,
                        proxy=proxy,
                        tmp_dir=tmp_dir,
                        prompt=watch_prompt,
                        timeout=timeout,
                        force_new=(attempt > 0),
                    )
                    if reply:
                        return reply
                    last_err = err or "Antigravity 看视频返回为空"
                raise RuntimeError(last_err)
        finally:
            if cleanup_path is not None:
                with contextlib.suppress(Exception):
                    cleanup_path.unlink(missing_ok=True)

    async def _run_vision_turn(
        self,
        *,
        loop_id: int,
        command: str,
        model: str,
        app_data_dir: str,
        proxy: str,
        tmp_dir: Path,
        prompt: str,
        timeout: float,
        force_new: bool = False,
    ) -> tuple[str, str]:
        now = time.monotonic()
        cached = _VISION_WORKERS.get(loop_id)
        worker: _StreamWorker | None = None
        turns = 0
        if cached is not None:
            w, turns = cached
            if (
                not force_new
                and w.alive
                and not w.dirty
                and turns < VISION_MAX_TURNS
                and (now - w.last_used) <= VISION_IDLE_TTL_SEC
                and w.model == model
                and w.app_data_dir == app_data_dir
                and w.proxy == proxy
                and w.cwd == str(tmp_dir)
            ):
                worker = w
            else:
                _VISION_WORKERS.pop(loop_id, None)
                await w.close()

        if worker is None:
            args = [
                command,
                "--app_data_dir", app_data_dir,
                "--model", model,
                "--dangerously-skip-permissions",
                "--input-format", "stream-json",
                "--output-format", "stream-json",
                "--disable-slash-commands",
                "--print=",
            ]
            env, kwargs = self._subprocess_env_kwargs()
            proc = await asyncio.create_subprocess_exec(
                *args,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=STREAM_READ_LIMIT,
                env=env,
                cwd=str(tmp_dir),
                **kwargs,
            )
            worker = _StreamWorker(
                proc=proc,
                model=model,
                app_data_dir=app_data_dir,
                proxy=proxy,
                cwd=str(tmp_dir),
            )
            worker.stderr_task = asyncio.create_task(self._drain_stderr(worker))
            turns = 0
            _VISION_WORKERS[loop_id] = (worker, turns)

        assert worker.proc.stdin is not None and worker.proc.stdout is not None
        payload = json.dumps({"event": "user", "message": {"content": prompt}}, ensure_ascii=False) + "\n"
        worker.dirty = True
        try:
            worker.proc.stdin.write(payload.encode("utf-8"))
            await asyncio.wait_for(worker.proc.stdin.drain(), timeout=15.0)
        except Exception as e:  # noqa: BLE001
            _VISION_WORKERS.pop(loop_id, None)
            await worker.close()
            return "", f"Antigravity 识图写入失败：{e}"

        deadline = time.monotonic() + timeout
        result_data: dict | None = None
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
                if obj.get("event") == "result":
                    result_data = obj.get("result") if isinstance(obj.get("result"), dict) else obj
                    worker.dirty = False
                    break
        except asyncio.CancelledError:
            _VISION_WORKERS.pop(loop_id, None)
            asyncio.create_task(worker.close())
            raise
        except TimeoutError:
            _VISION_WORKERS.pop(loop_id, None)
            await worker.close()
            return "", f"Antigravity 识图超时（{int(timeout)} 秒）"
        except Exception as e:  # noqa: BLE001
            _VISION_WORKERS.pop(loop_id, None)
            await worker.close()
            return "", f"Antigravity 识图读取异常：{e}"

        if result_data is None:
            err_msg = " | ".join(worker.stderr_tail)
            _VISION_WORKERS.pop(loop_id, None)
            await worker.close()
            return "", (err_msg or "Antigravity 识图进程退出")[:300]

        status = str(result_data.get("status") or "")
        if status and status != "SUCCESS":
            err_msg = str(result_data.get("error") or status)[:300]
            _VISION_WORKERS.pop(loop_id, None)
            await worker.close()
            return "", err_msg

        worker.last_used = time.monotonic()
        _VISION_WORKERS[loop_id] = (worker, turns + 1)
        return str(result_data.get("response") or "").strip(), ""

    async def embed(self, texts: list[str]) -> list[list[float]]:
        raise NotImplementedError

    async def steer(self, text: str, *, session_id: str, account_id: str = "", **kwargs) -> bool:
        return False
