"""B 站模块的门面。

一个进程一个 hub：
- 后台每 20 秒同步一次「哪些账号该跑」，该跑的起 worker，不该跑的停掉；
- 关掉开关 20 秒内生效，模块不注册任何工具、不碰对话链路；
- 所有 Web 接口都通过 `hub.auth(account_id)` / `hub.store` 拿数据。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time

from .auth import AuthService
from .config import BiliConfig, day_key, read
from .store import Store, ensure_schema
from .worker import BiliWorker

log = logging.getLogger(__name__)

SYNC_SEC = 20


class BiliHub:
    def __init__(self, db, persona=None, cfg=None):
        self.db = db
        self.persona = persona
        self.cfg = cfg
        self.store = Store(db)
        ensure_schema(db)
        self.workers: dict[str, BiliWorker] = {}
        self._task: asyncio.Task | None = None
        self._stop = False
        self._last_prune = ""

    # ---------- 基础 ----------

    def settings(self, account_id: str = ""):
        from ..settings import Settings

        return Settings(self.db, account_id=account_id or "")

    def config(self, account_id: str = "") -> BiliConfig:
        return read(self.settings(account_id))

    def auth(self, account_id: str = "") -> AuthService:
        return AuthService(self.store, account_id or "")

    def day(self, account_id: str = "") -> str:
        return day_key(self.settings(account_id))

    def account_ids(self) -> list[str]:
        """全局一份 + 每个 bot 账号一份。空字符串就是面板上的「默认」。"""
        ids: list[str] = [""]
        try:
            rows = self.db.query(
                "SELECT id FROM accounts WHERE id != 'default' ORDER BY sort_order, created_at"
            )
            ids += [str(r["id"]) for r in rows]
        except Exception as e:  # noqa: BLE001
            log.debug("读账号列表失败：%s", e)
        return ids

    # ---------- 生命周期 ----------

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop = False
        self._task = asyncio.create_task(self._loop(), name="bili-hub")
        log.info("B 站模块已加载（默认关闭，等模块页开关）")

    async def stop(self) -> None:
        self._stop = True
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        for account_id in list(self.workers):
            await self.stop_worker(account_id)

    async def _loop(self) -> None:
        while not self._stop:
            try:
                await self.sync()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("B 站模块同步失败：%s", e)
            await asyncio.sleep(SYNC_SEC)

    async def sync(self) -> None:
        """按开关和登录态增删 worker。"""
        self.prune_once_a_day()
        wanted: set[str] = set()
        for account_id in self.account_ids():
            try:
                cfg = self.config(account_id)
                if not cfg.enabled:
                    continue
                if not self.auth(account_id).logged_in():
                    continue
                wanted.add(account_id)
            except Exception as e:  # noqa: BLE001
                log.debug("检查账号 %s 失败：%s", account_id, e)

        for account_id in list(self.workers):
            if account_id not in wanted:
                await self.stop_worker(account_id)

        for account_id in wanted:
            worker = self.workers.get(account_id)
            if worker is None or not worker.alive():
                worker = BiliWorker(self, account_id)
                self.workers[account_id] = worker
                await worker.start()

    async def stop_worker(self, account_id: str) -> None:
        worker = self.workers.pop(account_id, None)
        if worker is not None:
            await worker.stop()

    def prune_once_a_day(self) -> None:
        """每天清一次过期记录，别让库无限长。"""
        day = time.strftime("%Y-%m-%d")
        if day == self._last_prune:
            return
        self._last_prune = day
        account_ids = set(self.account_ids()) | set(self.store.account_ids())
        for account_id in account_ids:
            try:
                cfg = self.config(account_id)
                self.store.prune(account_id, cfg.retention_days)
            except Exception as e:  # noqa: BLE001
                log.debug("清理 B 站记录失败（%s）：%s", account_id, e)

    # ---------- 状态 ----------

    def status(self, account_id: str = "") -> dict:
        account_id = account_id or ""
        cfg = self.config(account_id)
        auth = self.auth(account_id)
        cred = auth.credential() or {}
        now = time.time()
        daily = self.store.daily(account_id, self.day(account_id))
        worker = self.workers.get(account_id)
        return {
            "ok": True,
            "account_id": account_id,
            "enabled": cfg.enabled,
            "dry_run": cfg.dry_run,
            "logged_in": auth.logged_in(),
            "credential_status": str(cred.get("status") or "none"),
            "mid": str(cred.get("mid") or ""),
            "uname": str(cred.get("uname") or ""),
            "face": str(cred.get("face") or ""),
            "warmup_left_sec": int(auth.warmup_left(cfg.warmup_days, now)),
            "paused_until": float(cfg.pause_until or 0),
            "paused": cfg.paused(now),
            "active_now": cfg.active_now(now),
            "running": bool(worker is not None and worker.alive()),
            "note": worker.last_note if worker is not None else "",
            "next_at": float(worker.next_at) if worker is not None else 0.0,
            "today": daily,
            "limits": {
                "likes": cfg.like_daily_max,
                "comments": cfg.comment_daily_max,
                "replies": cfg.reply_daily_max,
            },
            "actions": self.store.recent_actions(account_id, 20),
            "comments": self.store.comments(account_id, limit=10),
            "has_llm": self.has_llm(account_id),
        }

    def has_llm(self, account_id: str = "") -> bool:
        """能不能自动写评论。DSH Agent 也算——模块里配了会话策略。"""
        try:
            settings = self.settings(account_id)
            if bool(settings.get("llm.agent_enabled")) and (
                str(settings.get("llm.agent_endpoint") or "").strip()
                or str(settings.get("llm.agent_type") or "").strip().lower() == "antigravity"
            ):
                return True
            model = str(settings.get("bili.llm_model") or "").strip()
            cheap = str(settings.get("llm.cheap") or "").strip()
            if model or cheap:
                return True
            return bool(settings.get("llm.default"))
        except Exception:  # noqa: BLE001
            return False

    def pause(self, account_id: str, minutes: int) -> dict:
        until = time.time() + max(0, int(minutes)) * 60
        settings = self.settings(account_id)
        settings.set("bili.pause_until", until)
        return {"ok": True, "paused_until": until}
