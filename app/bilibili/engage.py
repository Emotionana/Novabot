"""点赞 / 评论的闸门与执行。

所有"要不要做"的判断都在这里，`except` 里统一处理风控熔断。
"""

from __future__ import annotations

import logging
import random
import time

from .api import BiliError, BiliWeb
from .gen import Generator, gate

log = logging.getLogger(__name__)


class Engage:
    def __init__(self, hub, account_id: str):
        self.hub = hub
        self.account_id = account_id
        self.store = hub.store
        self.gen = Generator(hub, account_id)

    # ---------- 公共 ----------

    def _day(self) -> str:
        return self.hub.day(self.account_id)

    def _handle_error(self, err: BiliError, kind: str, bvid: str) -> None:
        self.store.bump(self.account_id, self._day(), "errors")
        self.store.log_action(
            self.account_id, kind, bvid=bvid, ok=False,
            code=err.code, message=str(err),
        )
        if err.risk:
            log.warning("B 站风控（%s），停 24 小时", err)
            self.hub.pause(self.account_id, 24 * 60)
        elif err.code in (-509, -799):
            log.warning("B 站限频（%s），停 10 分钟", err)
            self.hub.pause(self.account_id, 10)
        elif err.code == -101:
            self.store.mark_credential(self.account_id, "expired", "登录过期")

    # ---------- 点赞 ----------

    async def maybe_like(self, cfg, web: BiliWeb, video: dict, watch_sec: int) -> dict | None:
        if not cfg.like_enabled:
            return None
        bvid = str(video.get("bvid") or "")
        if not bvid:
            return None

        day = self._day()
        daily = self.store.daily(self.account_id, day)
        if daily["likes"] >= cfg.like_daily_max:
            return None
        if time.time() - self.store.last_action_at(self.account_id, "like") < cfg.like_min_interval_sec:
            return None
        if self.store.has_action(self.account_id, "like", bvid):
            return None

        duration = int(video.get("duration") or 0)
        need = min(max(int(duration * 0.6), 60), 180)
        if watch_sec < need:
            return None

        try:
            relation = await web.video_relation(bvid)
        except BiliError as e:
            self._handle_error(e, "like", bvid)
            return None
        if relation.get("like"):
            self.store.log_action(self.account_id, "like", bvid=bvid, ok=False,
                                  message="已经赞过")
            return None

        if random.random() > cfg.like_rate:
            self.store.log_action(self.account_id, "like", bvid=bvid, ok=False,
                                  message="概率跳过")
            return None

        if cfg.dry_run:
            self.store.bump(self.account_id, day, "likes")
            self.store.log_action(self.account_id, "like", bvid=bvid, payload="dry-run",
                                  message="演练：本来会点赞")
            return {"ok": True, "dry_run": True}

        try:
            await web.like(bvid, True)
        except BiliError as e:
            self._handle_error(e, "like", bvid)
            return None

        self.store.bump(self.account_id, day, "likes")
        self.store.mark_seen(self.account_id, video, watch_sec=watch_sec, last_action="like")
        self.store.log_action(self.account_id, "like", bvid=bvid, message="已点赞")
        return {"ok": True}

    # ---------- 评论 ----------

    def _can_comment(self, cfg, video: dict, now: float) -> tuple[bool, str]:
        if not cfg.comment_enabled:
            return False, "自动评论关着"
        if not self.gen.available():
            return False, "没有可用的写评论模型"
        day = self._day()
        if self.store.daily(self.account_id, day)["comments"] >= cfg.comment_daily_max:
            return False, "今日评论额度用完"
        if now - self.store.last_action_at(self.account_id, "comment") < cfg.comment_min_interval_sec:
            return False, "评论冷却中"
        bvid = str(video.get("bvid") or "")
        if not bvid:
            return False, "没有 bvid"
        if self.store.has_action(self.account_id, "comment", bvid):
            return False, "这条已经评过"
        pubdate = int(video.get("pubdate") or 0)
        if pubdate:
            age = now - pubdate
            if age < cfg.comment_min_age_sec:
                return False, "视频太新"
            if age > 7 * 86400:
                return False, "视频太旧"
        return True, ""

    async def maybe_comment(self, cfg, web: BiliWeb, video: dict,
                            watch_sec: int) -> dict | None:
        now = time.time()
        ok, why = self._can_comment(cfg, video, now)
        if not ok:
            self.store.log_action(self.account_id, "comment", bvid=str(video.get("bvid") or ""),
                                  ok=False, message=f"跳过：{why}")
            return None

        bvid = str(video.get("bvid") or "")
        text = await self.gen.comment(video, style=cfg.comment_style)
        if not text:
            self.store.log_action(self.account_id, "comment", bvid=bvid, ok=False,
                                  message="生成失败")
            return None

        recent = [c["text"] for c in self.store.comments(self.account_id, limit=30, days=30)]
        allowed, reason = gate(text, title=str(video.get("title") or ""), recent=recent)
        if not allowed:
            self.store.log_action(self.account_id, "comment", bvid=bvid, payload=text,
                                  ok=False, message=f"闸门拒绝：{reason}")
            return {"ok": False, "reason": reason, "text": text}

        if cfg.dry_run:
            self.store.bump(self.account_id, self._day(), "comments")
            self.store.log_action(self.account_id, "draft", bvid=bvid, payload=text,
                                  message="演练：没发出去")
            return {"ok": True, "dry_run": True, "text": text}

        aid = int(video.get("aid") or 0)
        if not aid:
            self.store.log_action(self.account_id, "comment", bvid=bvid, ok=False,
                                  message="没有 aid")
            return None
        try:
            data = await web.reply_add(aid, text)
        except BiliError as e:
            self._handle_error(e, "comment", bvid)
            return None

        rpid = str(data.get("rpid") or data.get("rpid_str") or "")
        self.store.add_comment(
            self.account_id, oid=aid, bvid=bvid, rpid=rpid or f"local-{int(now)}",
            text=text, kind="comment", status="posted" if rpid else "unknown",
        )
        self.store.bump(self.account_id, self._day(), "comments")
        self.store.mark_seen(self.account_id, video, watch_sec=watch_sec, last_action="comment")
        self.store.log_action(self.account_id, "comment", bvid=bvid, payload=text,
                              message="已发送")
        return {"ok": True, "rpid": rpid, "text": text}
