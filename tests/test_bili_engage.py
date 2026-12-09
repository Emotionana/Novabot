"""点赞 / 评论的闸门：用假客户端，不联网。"""

from __future__ import annotations

import asyncio
import time

from app.bilibili import BiliHub
from app.bilibili.api import BiliError
from app.bilibili.config import read
from app.bilibili.engage import Engage


class FakeWeb:
    def __init__(self, *, like_error: int | None = None):
        self.liked: list[str] = []
        self.replies: list[tuple[int, str]] = []
        self.like_error = like_error

    async def video_relation(self, bvid):
        return {"like": 0}

    async def like(self, bvid, on=True):
        if self.like_error:
            raise BiliError(self.like_error, "拦截")
        self.liked.append(bvid)
        return {}

    async def reply_add(self, oid, message, **kw):
        self.replies.append((int(oid), message))
        return {"rpid": "123456"}


VIDEO = {
    "bvid": "BV1xx411c7m9", "aid": 7, "cid": 9,
    "title": "标题", "up_mid": "1", "up_name": "UP",
    "tid": 1, "tname": "生活", "duration": 600,
    "pubdate": int(time.time()) - 7200, "desc": "",
}


def _cfg(settings, **over):
    for key, value in over.items():
        settings.set(key, value)
    return read(settings)


def test_like_happy_path(db, settings):
    hub = BiliHub(db)
    engage = Engage(hub, "")
    cfg = _cfg(settings, **{
        "bili.like_rate": 1.0, "bili.like_min_interval_sec": 0,
        "bili.dry_run": False, "bili.like_daily_max": 5,
    })
    web = FakeWeb()
    out = asyncio.run(engage.maybe_like(cfg, web, VIDEO, 600))
    assert out and out["ok"]
    assert web.liked == ["BV1xx411c7m9"]
    assert hub.store.daily("", hub.day(""))["likes"] == 1

    # 同一条不会再赞第二次
    out2 = asyncio.run(engage.maybe_like(cfg, web, VIDEO, 600))
    assert out2 is None
    assert web.liked == ["BV1xx411c7m9"]


def test_like_dry_run_does_not_send(db, settings):
    hub = BiliHub(db)
    engage = Engage(hub, "")
    cfg = _cfg(settings, **{
        "bili.like_rate": 1.0, "bili.like_min_interval_sec": 0,
        "bili.dry_run": True, "bili.like_daily_max": 5,
    })
    web = FakeWeb()
    out = asyncio.run(engage.maybe_like(cfg, web, VIDEO, 600))
    assert out and out["dry_run"] is True
    assert web.liked == []
    actions = hub.store.recent_actions("", 5)
    assert actions[0]["kind"] == "like"
    assert "演练" in actions[0]["message"]


def test_like_too_short_watch_skips(db, settings):
    hub = BiliHub(db)
    engage = Engage(hub, "")
    cfg = _cfg(settings, **{"bili.like_rate": 1.0, "bili.like_min_interval_sec": 0})
    web = FakeWeb()
    assert asyncio.run(engage.maybe_like(cfg, web, VIDEO, 5)) is None
    assert web.liked == []


def test_like_risk_error_pauses_module(db, settings):
    hub = BiliHub(db)
    engage = Engage(hub, "")
    cfg = _cfg(settings, **{
        "bili.like_rate": 1.0, "bili.like_min_interval_sec": 0, "bili.dry_run": False,
    })
    web = FakeWeb(like_error=-412)
    asyncio.run(engage.maybe_like(cfg, web, VIDEO, 600))
    assert settings.get("bili.pause_until") > time.time()
    assert hub.store.daily("", hub.day(""))["errors"] == 1


def test_comment_posts_and_records(db, settings):
    hub = BiliHub(db)
    engage = Engage(hub, "")

    async def fake_comment(video, style="casual"):
        return "这个转场剪得真顺，看了两遍"

    engage.gen.available = lambda: True
    engage.gen.comment = fake_comment

    cfg = _cfg(settings, **{
        "bili.comment_enabled": True, "bili.comment_daily_max": 3,
        "bili.comment_min_interval_sec": 0, "bili.comment_min_age_sec": 0,
        "bili.dry_run": False,
    })
    web = FakeWeb()
    out = asyncio.run(engage.maybe_comment(cfg, web, VIDEO, 600))
    assert out and out["ok"] and out["rpid"] == "123456"
    assert web.replies and web.replies[0][0] == 7
    assert hub.store.daily("", hub.day(""))["comments"] == 1


def test_comment_gate_rejects_and_does_not_send(db, settings):
    hub = BiliHub(db)
    engage = Engage(hub, "")

    async def bad_comment(video, style="casual"):
        return "加我微信"

    engage.gen.available = lambda: True
    engage.gen.comment = bad_comment

    cfg = _cfg(settings, **{
        "bili.comment_enabled": True, "bili.comment_daily_max": 3,
        "bili.comment_min_interval_sec": 0, "bili.comment_min_age_sec": 0,
        "bili.dry_run": False,
    })
    web = FakeWeb()
    out = asyncio.run(engage.maybe_comment(cfg, web, VIDEO, 600))
    assert out and out["ok"] is False
    assert web.replies == []


def test_comment_dry_run_writes_draft(db, settings):
    hub = BiliHub(db)
    engage = Engage(hub, "")

    async def fake_comment(video, style="casual"):
        return "这个转场剪得真顺，看了两遍"

    engage.gen.available = lambda: True
    engage.gen.comment = fake_comment

    cfg = _cfg(settings, **{
        "bili.comment_enabled": True, "bili.comment_daily_max": 3,
        "bili.comment_min_interval_sec": 0, "bili.comment_min_age_sec": 0,
        "bili.dry_run": True,
    })
    web = FakeWeb()
    out = asyncio.run(engage.maybe_comment(cfg, web, VIDEO, 600))
    assert out and out["dry_run"] is True
    assert web.replies == []
    kinds = [a["kind"] for a in hub.store.recent_actions("", 5)]
    assert "draft" in kinds


def test_comment_skips_when_no_model(db, settings):
    hub = BiliHub(db)
    engage = Engage(hub, "")
    cfg = _cfg(settings, **{"bili.comment_enabled": True, "bili.dry_run": False})
    web = FakeWeb()
    assert asyncio.run(engage.maybe_comment(cfg, web, VIDEO, 600)) is None
    assert web.replies == []
