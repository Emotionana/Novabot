"""B 站模块的开关语义：关着就一个请求都不发。

这里不跑 HTTP，只验证 worker 的生命周期是由开关和登录态决定的。
"""

from __future__ import annotations

import asyncio

from app.bilibili import BiliHub
from app.bilibili.config import read
from app.bilibili.worker import BiliWorker


def _credential(hub: BiliHub) -> None:
    hub.store.save_credential(
        "", mid="1", uname="u", face="",
        cookie={"SESSDATA": "s", "bili_jct": "j"}, status="ok",
    )


def test_disabled_starts_no_worker(db, settings):
    hub = BiliHub(db)
    asyncio.run(hub.sync())
    assert hub.workers == {}
    asyncio.run(hub.stop())


def test_enabled_without_login_starts_no_worker(db, settings):
    settings.set("bili.enabled", True)
    hub = BiliHub(db)
    asyncio.run(hub.sync())
    assert hub.workers == {}
    asyncio.run(hub.stop())


def test_enabled_with_login_starts_worker(db, settings):
    settings.set("bili.enabled", True)
    hub = BiliHub(db)
    _credential(hub)

    async def run():
        await hub.sync()
        assert "" in hub.workers
        assert hub.workers[""].alive()
        await hub.stop()

    asyncio.run(run())
    assert hub.workers == {}


def test_disable_stops_worker(db, settings):
    settings.set("bili.enabled", True)
    hub = BiliHub(db)
    _credential(hub)

    async def run():
        await hub.sync()
        assert hub.workers[""].alive()
        settings.set("bili.enabled", False)
        await hub.sync()
        assert hub.workers == {}
        await hub.stop()

    asyncio.run(run())


def test_status_never_leaks_cookie(db, settings):
    settings.set("bili.enabled", True)
    hub = BiliHub(db)
    _credential(hub)
    st = hub.status("")
    assert st["ok"] is True
    assert st["uname"] == "u"
    blob = repr(st).lower()
    assert "sessdata" not in blob
    assert "bili_jct" not in blob
    assert st["today"]["likes"] == 0


def test_pause_sets_timestamp(db, settings):
    hub = BiliHub(db)
    out = hub.pause("", 60)
    assert out["paused_until"] > 0
    stored = settings.get("bili.pause_until")
    assert stored > 0
    assert abs(stored - out["paused_until"]) < 0.01


def test_status_reports_warmup(db, settings):
    hub = BiliHub(db)
    _credential(hub)
    st = hub.status("")
    # 刚登录，养护期还没过
    assert st["warmup_left_sec"] > 0
    assert st["logged_in"] is True


def test_has_llm_counts_dsh_agent(db, settings):
    hub = BiliHub(db)
    assert hub.has_llm("") is False
    settings.set("llm.agent_enabled", True)
    settings.set("llm.agent_endpoint", "http://127.0.0.1:1/novabot/api/chat")
    assert hub.has_llm("") is True


def test_next_session_delay_is_bounded(db, settings):
    hub = BiliHub(db)
    worker = BiliWorker(hub, "")
    cfg = read(settings)
    for _ in range(20):
        delay = worker._next_delay(cfg)
        assert 20 * 60 <= delay <= 6 * 3600


def test_watch_skips_too_short_video(db, settings):
    hub = BiliHub(db)
    worker = BiliWorker(hub, "")
    cfg = read(settings)
    assert asyncio.run(worker._watch(cfg, {"duration": 10})) == 0


def test_watch_stops_immediately_when_disabled(db, settings):
    settings.set("bili.enabled", False)
    hub = BiliHub(db)
    worker = BiliWorker(hub, "")
    cfg = read(settings)
    assert asyncio.run(worker._watch(cfg, {"duration": 600})) == 0


def test_watch_stops_on_cancel_event(db, settings):
    hub = BiliHub(db)
    worker = BiliWorker(hub, "")
    cfg = read(settings)
    worker._stop.set()
    assert asyncio.run(worker._watch(cfg, {"duration": 600})) == 0
