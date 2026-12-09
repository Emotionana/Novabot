"""直播模块：数据层、配置、关闭语义。"""

from __future__ import annotations

import asyncio
import time

from app.bililive import LiveHub
from app.bililive import config as live_config
from app.bililive.store import Store, ensure_schema


def test_schema_idempotent(db):
    ensure_schema(db)
    ensure_schema(db)
    for table in ("live_room", "live_session", "live_danmaku", "live_reply", "live_cache"):
        assert db.table_exists(table), table


def test_room_roundtrip(db):
    store = Store(db)
    ensure_schema(db)
    assert store.room("") is None
    store.save_room("", room_id="12345", uid="42", uname="主播", title="标题", area_id=1, is_live=1)
    room = store.room("")
    assert room["room_id"] == "12345" and room["uname"] == "主播"
    store.save_room("", room_id="12345", uid="42", uname="主播", title="新标题", area_id=1, is_live=0)
    assert store.room("")["title"] == "新标题"
    assert store.room("")["is_live"] == 0


def test_session_and_counters(db):
    store = Store(db)
    ensure_schema(db)
    store.start_session("s1", "", "12345", "assist")
    store.bump_session("s1", "danmaku_count")
    store.bump_session("s1", "danmaku_count")
    store.bump_session("s1", "reply_count")
    store.bump_session("s1", "spoken_sec", 1.5)
    store.bump_session("s1", "peak_online", peak=120)
    store.bump_session("s1", "peak_online", peak=80)
    store.finish_session("s1", status="done")
    row = store.last_session("")
    assert row["danmaku_count"] == 2
    assert row["reply_count"] == 1
    assert row["peak_online"] == 120
    assert row["status"] == "done"


def test_danmaku_and_reply(db):
    store = Store(db)
    ensure_schema(db)
    store.start_session("s1", "", "1", "assist")
    did = store.add_danmaku("", "s1", uid="7", uname="观众", text="你好", kind="danmaku")
    assert did > 0
    store.mark_handled(did)
    rows = store.recent_danmaku("", 5)
    assert rows[0]["handled"] == 1
    assert store.count_danmaku("s1") == 1
    rid = store.add_reply("", "s1", danmaku_id=did, text="你好呀", audio_ms=800, latency_ms=1200)
    assert rid > 0
    assert store.recent_replies("", 5)[0]["text"] == "你好呀"


def test_cache(db):
    store = Store(db)
    ensure_schema(db)
    assert store.cache_get("k") is None
    store.cache_put("k", text="欢迎", voice="v", path="/tmp/a.wav", ms=500)
    row = store.cache_get("k")
    assert row["text"] == "欢迎" and row["ms"] == 500
    assert store.cache_size() == 1


def test_prune_keeps_newest(db):
    store = Store(db)
    ensure_schema(db)
    for i in range(6):
        store.add_danmaku("", "s1", uid="1", uname="u", text=str(i), kind="danmaku")
    db.execute("UPDATE live_danmaku SET created_at = ?", [time.time() - 30 * 86400])
    store.add_danmaku("", "s1", uid="1", uname="u", text="new", kind="danmaku")
    store.prune("", retention_days=7, keep=10)
    rows = store.recent_danmaku("", 10)
    assert [r["text"] for r in rows] == ["new"]


def test_parse_room():
    assert live_config.parse_room("12345") == "12345"
    assert live_config.parse_room("https://live.bilibili.com/12345?x=1") == "12345"
    assert live_config.parse_room("") == ""
    assert live_config.parse_room("abc") == ""


def test_config_defaults(settings):
    cfg = live_config.read(settings)
    assert cfg.enabled is False
    assert cfg.mode == "assist"
    assert cfg.dry_run is True
    assert cfg.audio_mode == "auto"
    assert cfg.reply_rate == 0.25
    assert cfg.stream_bitrate == 2500


def test_live_params_hidden():
    from app.settings import all_params

    live = {k: p for k, p in all_params().items() if k.startswith("live.")}
    assert len(live) >= 30
    assert all(p.hidden for p in live.values()), sorted(k for k, p in live.items() if not p.hidden)


def test_disabled_hub_has_no_session(db, settings):
    hub = LiveHub(db)
    asyncio.run(hub.sync())
    assert hub.sessions == {}
    asyncio.run(hub.stop())


def test_enabled_without_login_does_not_connect(db, settings):
    settings.set("live.enabled", True)
    settings.set("live.room_id", "12345")
    hub = LiveHub(db)
    asyncio.run(hub.sync())
    assert hub.sessions == {}
    asyncio.run(hub.stop())


def test_bind_requires_login(db, settings):
    hub = LiveHub(db)
    try:
        asyncio.run(hub.bind("", "12345"))
    except ValueError as e:
        assert "登录" in str(e)
    else:  # pragma: no cover
        raise AssertionError("未登录也能绑定？")


def test_status_shape(db, settings):
    hub = LiveHub(db)
    st = hub.status("")
    assert st["ok"] is True
    assert st["enabled"] is False
    assert st["connected"] is False
    assert st["bound"] is False
    assert "events" in st and "room" in st


def test_has_llm_counts_dsh_agent(db, settings):
    hub = LiveHub(db)
    assert hub.has_llm("") is False
    settings.set("llm.agent_enabled", True)
    settings.set("llm.agent_endpoint", "http://127.0.0.1:1/novabot/api/chat")
    assert hub.has_llm("") is True


def test_simulate_speaks_given_text(db, settings):
    settings.set("live.enabled", True)
    hub = LiveHub(db)

    async def fake_say(account_id, text, **kwargs):
        return {"ok": True, "ms": 500, "latency_ms": 10, "cached": False}

    hub.speaker.say = fake_say
    out = asyncio.run(hub.simulate("", reply="你好呀"))
    assert out["ok"] and out["spoken"] == "你好呀"


def test_simulate_dry_run_gift_uses_template(db, settings):
    settings.set("live.enabled", True)
    settings.set("live.dry_run", True)
    hub = LiveHub(db)
    out = asyncio.run(hub.simulate("", kind="gift", uname="老板", text="辣条"))
    assert out["ok"] and "辣条" in out["reply"]
    assert out["dry_run"] is True


def test_simulate_requires_enabled(db, settings):
    hub = LiveHub(db)
    try:
        asyncio.run(hub.simulate("", reply="你好"))
    except ValueError as e:
        assert "启用" in str(e)
    else:  # pragma: no cover
        raise AssertionError("没启用也能模拟？")


def test_today_and_range_stats(db, settings):
    hub = LiveHub(db)
    hub.store.start_session("s1", "", "1", "assist")
    hub.store.bump_session("s1", "danmaku_count", 3)
    hub.store.bump_session("s1", "reply_count", 2)
    hub.store.bump_session("s1", "spoken_sec", 4.5)

    today = hub.today_stats("")
    assert today["sessions"] == 1
    assert today["danmaku"] == 3
    assert today["replies"] == 2
    assert today["spoken_sec"] == 4.5

    rows = hub.stats("", 7)
    assert rows and rows[0]["sessions"] == 1
    assert rows[0]["danmaku"] == 3

    assert hub.status("")["today"]["danmaku"] == 3
