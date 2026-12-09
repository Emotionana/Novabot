"""回评论：楼中楼轮询、去重、闸门、演练。"""

from __future__ import annotations

import asyncio

from app.bilibili import BiliHub
from app.bilibili.config import read
from app.bilibili.replies import Replies, is_friendly


class FakeGen:
    def __init__(self, text="真的，我听了三遍"):
        self.text = text

    async def reply(self, **kwargs):
        return self.text


class FakeWeb:
    def __init__(self, replies=None):
        self.replies = replies or []
        self.posted: list[tuple] = []
        self.polls = 0

    async def reply_reply(self, oid, root, **kw):
        self.polls += 1
        return {"replies": self.replies}

    async def reply_add(self, oid, message, root="", parent=""):
        self.posted.append((oid, message, root, parent))
        return {"rpid": "300"}


def _reply(rpid="200", mid="9", text="真的吗"):
    return {"rpid": rpid, "member": {"mid": mid}, "content": {"message": text}}


def _seed(hub, rpid="100"):
    hub.store.add_comment("", oid=7, bvid="BV1", rpid=rpid, text="好听", kind="comment")
    hub.store.mark_seen("", {"bvid": "BV1", "title": "翻唱", "aid": 7})


def _cfg(settings, **over):
    settings.set("bili.reply_enabled", True)
    settings.set("bili.reply_daily_max", 5)
    settings.set("bili.reply_max_rounds", 3)
    for key, value in over.items():
        settings.set(key, value)
    return read(settings)


def test_is_friendly():
    assert is_friendly("这个真好听")
    assert not is_friendly("滚吧你")


def test_reply_happy_path(db, settings):
    hub = BiliHub(db)
    _seed(hub)
    cfg = _cfg(settings, **{"bili.dry_run": False})
    web = FakeWeb([_reply()])
    replies = Replies(hub, "")
    n = asyncio.run(replies.poll(cfg, web, FakeGen(), "1"))
    assert n == 1
    assert web.posted and web.posted[0][2] == "100" and web.posted[0][3] == "200"
    assert hub.store.daily("", hub.day(""))["replies"] == 1
    assert hub.store.comment_rounds("", "100") == 1


def test_reply_is_not_repeated(db, settings):
    hub = BiliHub(db)
    _seed(hub)
    cfg = _cfg(settings, **{"bili.dry_run": False})
    web = FakeWeb([_reply()])
    replies = Replies(hub, "")
    asyncio.run(replies.poll(cfg, web, FakeGen(), "1"))
    n2 = asyncio.run(replies.poll(cfg, web, FakeGen(), "1"))
    assert n2 == 0
    assert len(web.posted) == 1


def test_reply_skips_own_comment(db, settings):
    hub = BiliHub(db)
    _seed(hub)
    cfg = _cfg(settings, **{"bili.dry_run": False})
    web = FakeWeb([_reply(mid="1")])
    n = asyncio.run(Replies(hub, "").poll(cfg, web, FakeGen(), "1"))
    assert n == 0 and web.posted == []


def test_reply_skips_unfriendly(db, settings):
    hub = BiliHub(db)
    _seed(hub)
    cfg = _cfg(settings, **{"bili.dry_run": False})
    web = FakeWeb([_reply(text="滚吧，别来沾边")])
    n = asyncio.run(Replies(hub, "").poll(cfg, web, FakeGen(), "1"))
    assert n == 0 and web.posted == []


def test_reply_dry_run(db, settings):
    hub = BiliHub(db)
    _seed(hub)
    cfg = _cfg(settings, **{"bili.dry_run": True})
    web = FakeWeb([_reply()])
    n = asyncio.run(Replies(hub, "").poll(cfg, web, FakeGen(), "1"))
    assert n == 1 and web.posted == []
    assert hub.store.daily("", hub.day(""))["replies"] == 1


def test_reply_respects_round_limit(db, settings):
    hub = BiliHub(db)
    _seed(hub)
    # 已经有 3 条回复记录，达到上限
    for i in range(3):
        hub.store.add_comment("", oid=7, bvid="BV1", rpid=f"50{i}", text="嗯",
                              kind="reply", root_rpid="100", parent_rpid="200")
    cfg = _cfg(settings, **{"bili.dry_run": False, "bili.reply_max_rounds": 3})
    web = FakeWeb([_reply()])
    n = asyncio.run(Replies(hub, "").poll(cfg, web, FakeGen(), "1"))
    assert n == 0 and web.polls == 0


def test_reply_daily_cap(db, settings):
    hub = BiliHub(db)
    _seed(hub)
    hub.store.bump("", hub.day(""), "replies", 5)
    cfg = _cfg(settings, **{"bili.dry_run": False, "bili.reply_daily_max": 5})
    web = FakeWeb([_reply()])
    n = asyncio.run(Replies(hub, "").poll(cfg, web, FakeGen(), "1"))
    assert n == 0 and web.posted == []
