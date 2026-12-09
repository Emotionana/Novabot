"""一个账号一个 worker：排会话 → 看视频 → 点赞 → 评论。

关掉模块时 worker 被 cancel，正在 sleep 的等待也会立刻结束，不会继续发请求。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import time
import uuid

from .api import BiliError
from .engage import Engage
from .feed import Feed, clean
from .replies import Replies

log = logging.getLogger(__name__)

SESSION_BUDGET = 40 * 60      # 一次会话最多这么久
MIN_VIDEO_SEC = 30            # 太短的视频不算"看过"


class BiliWorker:
    def __init__(self, hub, account_id: str):
        self.hub = hub
        self.account_id = account_id
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self.next_at = 0.0
        self.last_tick = 0.0
        self.last_note = ""
        self._last_reply_check = 0.0
        self.engage = Engage(hub, account_id)
        self.replies = Replies(hub, account_id)

    # ---------- 生命周期 ----------

    def alive(self) -> bool:
        return self._task is not None and not self._task.done()

    async def start(self) -> None:
        if self.alive():
            return
        self._stop.clear()
        name = f"bili-{self.account_id or 'default'}"
        self._task = asyncio.create_task(self._run(), name=name)

    async def stop(self) -> None:
        self._stop.set()
        task, self._task = self._task, None
        if task is None:
            return
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError, Exception):
            await task

    async def _run(self) -> None:
        while not self._stop.is_set():
            try:
                await self.tick()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("B 站 worker %s 出错：%s", self.account_id or "default", e)
                self.hub.store.bump(
                    self.account_id, self.hub.day(self.account_id), "errors"
                )
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=30)
            except TimeoutError:
                continue

    # ---------- 每个 tick ----------

    async def tick(self) -> None:
        cfg = self.hub.config(self.account_id)
        if not cfg.enabled:
            self.last_note = "关着"
            return
        auth = self.hub.auth(self.account_id)
        if not auth.logged_in():
            self.last_note = "未登录"
            return
        now = time.time()
        if cfg.paused(now):
            self.last_note = "熔断中"
            return
        if not cfg.active_now(now):
            self.last_note = "不在活跃时段"
            return
        if auth.warmup_left(cfg.warmup_days, now) > 0:
            self.last_note = "养护期内只看不写"
            return
        if now - self._last_reply_check >= 300:
            self._last_reply_check = now
            try:
                await self._check_replies(cfg)
            except Exception as e:  # noqa: BLE001
                log.debug("查 B 站回复失败：%s", e)
        if now < self.next_at:
            self.last_note = f"{int(self.next_at - now)} 秒后开始下一轮"
            return

        await self._session(cfg)
        delay = self._next_delay(cfg)
        self.next_at = time.time() + delay
        self.last_note = f"{int(delay // 60)} 分钟后下一轮"
        self.last_tick = time.time()

    def _next_delay(self, cfg) -> float:
        """会话间隔：按活跃时长均分，加抖动，避免整点开工。"""
        window = max(60, cfg.active_end - cfg.active_start) * 60
        base = window / max(1, cfg.sessions_per_day)
        delay = base * random.uniform(0.7, 1.3)
        return max(20 * 60, min(6 * 3600, delay))

    async def _check_replies(self, cfg) -> None:
        if not cfg.reply_enabled:
            return
        cred = self.hub.auth(self.account_id).credential() or {}
        my_mid = str(cred.get("mid") or "")
        web = await self.hub.auth(self.account_id).client()
        if web is None:
            return
        try:
            count = await self.replies.poll(cfg, web, self.engage.gen, my_mid)
            if count:
                self.last_note = f"回了 {count} 条评论"
        finally:
            await web.close()

    # ---------- 一次会话 ----------

    async def _session(self, cfg) -> None:
        web = await self.hub.auth(self.account_id).client()
        if web is None:
            return
        store = self.hub.store
        session_id = uuid.uuid4().hex[:12]
        done = 0
        status = "empty"
        try:
            feed = Feed(web, store, self.account_id, cfg)
            candidates = await feed.gather()
            if not candidates:
                self.last_note = "没刷到合适的视频"
                return

            count = random.randint(3, 8)
            plan = Feed.plan(candidates, count)
            store.create_session(
                session_id, self.account_id,
                [{"bvid": v["bvid"]} for v in plan],
                time.time() + SESSION_BUDGET,
            )
            status = "running"

            deadline = time.time() + SESSION_BUDGET
            for video in plan:
                if not self._alive(cfg) or time.time() > deadline:
                    break
                detail = await self._detail(web, video)
                if detail is None:
                    continue
                waited = await self._watch(cfg, detail)
                if waited <= 0:
                    continue
                day = self.hub.day(self.account_id)
                store.bump(self.account_id, day, "watches")
                store.mark_seen(self.account_id, detail, source="feed",
                                watch_sec=waited, last_action="watch")
                done += 1
                await self.engage.maybe_like(cfg, web, detail, waited)
                await self.engage.maybe_comment(cfg, web, detail, waited)
                await self._nap(random.uniform(30, 180))
            status = "done"
        except asyncio.CancelledError:
            store.finish_session(session_id, "cancelled", done)
            raise
        except Exception as e:  # noqa: BLE001
            log.warning("B 站会话失败（%s）：%s", self.account_id or "default", e)
            store.finish_session(session_id, "error", done)
            status = "error"
        finally:
            await web.close()
            if status in ("running", "done") and done:
                store.finish_session(session_id, "done", done)

    def _alive(self, cfg) -> bool:
        if self._stop.is_set():
            return False
        try:
            return self.hub.config(self.account_id).enabled
        except Exception:  # noqa: BLE001
            return True

    async def _detail(self, web, video: dict) -> dict | None:
        try:
            data = await web.video_view(bvid=str(video.get("bvid") or ""))
        except BiliError as e:
            if e.risk:
                self.hub.pause(self.account_id, 24 * 60)
            self.hub.store.log_action(
                self.account_id, "watch", bvid=str(video.get("bvid") or ""),
                ok=False, code=e.code, message=str(e),
            )
            return None
        owner = data.get("owner") or {}
        merged = dict(video)
        merged.update({
            "aid": int(data.get("aid") or video.get("aid") or 0),
            "cid": int(data.get("cid") or video.get("cid") or 0),
            "title": clean(data.get("title")) or str(video.get("title") or ""),
            "desc": str(data.get("desc") or ""),
            "duration": int(data.get("duration") or video.get("duration") or 0),
            "pubdate": int(data.get("pubdate") or video.get("pubdate") or 0),
            "tid": int(data.get("tid") or video.get("tid") or 0),
            "tname": str(data.get("tname") or video.get("tname") or ""),
            "up_mid": str(owner.get("mid") or video.get("up_mid") or ""),
            "up_name": str(owner.get("name") or video.get("up_name") or ""),
        })
        return merged

    async def _watch(self, cfg, video: dict) -> int:
        """真的等这么久；不是伪造播放，只是在这条视频上停留。"""
        duration = int(video.get("duration") or 0)
        if 0 < duration < MIN_VIDEO_SEC:
            return 0
        target = min(max(duration or 120, cfg.watch_min_sec), cfg.watch_max_sec)
        if target <= 0:
            return 0
        started = time.time()
        while True:
            left = target - (time.time() - started)
            if left <= 0:
                break
            if not self._alive(cfg):
                break
            await asyncio.sleep(min(5.0, left))
        return int(time.time() - started)

    async def _nap(self, seconds: float) -> None:
        end = time.time() + max(0.0, seconds)
        while time.time() < end:
            if self._stop.is_set():
                return
            await asyncio.sleep(min(5.0, end - time.time()))
