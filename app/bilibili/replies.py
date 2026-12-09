"""回评论。

只走**楼中楼**（`/x/v2/reply/reply`）：我们自己发过的评论 rpid 都有记录，
拿它反查回复，字段结构稳定；消息中心那条链留作以后的补充。

每个回复的人只回一轮，同一楼最多来回 `reply_max_rounds` 次，避免吵起来。
"""

from __future__ import annotations

import logging
import time

from .api import BiliError, BiliWeb
from .feed import clean
from .gen import gate

log = logging.getLogger(__name__)

NEGATIVE = (
    "滚", "傻", "智障", "垃圾", "恶心", "闭嘴", "举报", "拉黑",
    "狗", "孝子", "洗地", "脑残", "粪",
)


def is_friendly(text: str) -> bool:
    return not any(word in str(text or "") for word in NEGATIVE)


class Replies:
    def __init__(self, hub, account_id: str):
        self.hub = hub
        self.account_id = account_id
        self.store = hub.store

    def _day(self) -> str:
        return self.hub.day(self.account_id)

    async def poll(self, cfg, web: BiliWeb, gen, my_mid: str) -> int:
        """查一遍自己评论下的新回复，顺手回掉。返回真正回了几条。"""
        if not cfg.reply_enabled:
            return 0
        replied = 0
        mine = [c for c in self.store.comments(self.account_id, limit=15, days=14)
                if c.get("kind") == "comment" and c.get("rpid")
                and not str(c["rpid"]).startswith("local-")]

        for comment in mine:
            if self.store.comment_rounds(self.account_id, comment["rpid"]) >= cfg.reply_max_rounds:
                continue
            try:
                data = await web.reply_reply(int(comment["oid"]), str(comment["rpid"]))
            except BiliError as e:
                if e.risk:
                    self.hub.pause(self.account_id, 24 * 60)
                self.store.log_action(self.account_id, "reply", bvid=comment.get("bvid", ""),
                                      ok=False, code=e.code, message=str(e))
                continue

            for row in data.get("replies") or []:
                if self.store.daily(self.account_id, self._day())["replies"] >= cfg.reply_daily_max:
                    return replied
                text = clean((row.get("content") or {}).get("message"))
                rpid = str(row.get("rpid") or "")
                mid = str((row.get("member") or {}).get("mid") or "")
                if not text or not rpid or (my_mid and mid == my_mid):
                    continue
                if self.store.seen_comment(self.account_id, rpid):
                    continue

                # 先登记，避免重复处理；同时留一条"收到的回复"
                self.store.add_comment(
                    self.account_id, oid=int(comment["oid"]), bvid=comment.get("bvid", ""),
                    rpid=rpid, text=text, kind="inbox", status="seen",
                )
                if not is_friendly(text) or len(text) > 80:
                    self.store.log_action(self.account_id, "reply", bvid=comment.get("bvid", ""),
                                          ok=False, payload=text, message="跳过：不友好或太长")
                    continue

                title = ""
                seen = self.store.seen(self.account_id, str(comment.get("bvid") or ""))
                if seen:
                    title = str(seen.get("title") or "")

                answer = await gen.reply(danmaku=text, mine=str(comment.get("text") or ""),
                                         video_title=title)
                if not answer:
                    continue
                ok, why = gate(answer)
                if not ok:
                    self.store.log_action(self.account_id, "reply", bvid=comment.get("bvid", ""),
                                          ok=False, payload=answer, message=f"闸门拒绝：{why}")
                    continue

                if cfg.dry_run:
                    self.store.bump(self.account_id, self._day(), "replies")
                    self.store.log_action(self.account_id, "draft", bvid=comment.get("bvid", ""),
                                          payload=answer, message="演练：本来会回复")
                    replied += 1
                    continue

                try:
                    out = await web.reply_add(int(comment["oid"]), answer,
                                              root=str(comment["rpid"]), parent=rpid)
                except BiliError as e:
                    if e.risk:
                        self.hub.pause(self.account_id, 24 * 60)
                    self.store.log_action(self.account_id, "reply", bvid=comment.get("bvid", ""),
                                          ok=False, code=e.code, message=str(e))
                    continue

                new_rpid = str((out or {}).get("rpid") or f"local-{int(time.time())}")
                self.store.add_comment(
                    self.account_id, oid=int(comment["oid"]), bvid=comment.get("bvid", ""),
                    rpid=new_rpid, text=answer, kind="reply",
                    root_rpid=str(comment["rpid"]), parent_rpid=rpid,
                )
                self.store.bump(self.account_id, self._day(), "replies")
                self.store.log_action(self.account_id, "reply", bvid=comment.get("bvid", ""),
                                      payload=answer, message="已回复")
                replied += 1
        return replied
