"""回复流水线：合并窗口、闸门、演练、延迟统计。"""

from __future__ import annotations

import asyncio
import time

from app.bililive.config import LiveConfig
from app.bililive.pipeline import Responder
from app.bililive.store import Store, ensure_schema


class FakeSpeaker:
    def __init__(self):
        self.said: list[tuple[str, dict]] = []
        self.rendered: list[str] = []

    async def say(self, account_id, text, **kwargs):
        self.said.append((text, kwargs))
        return {"ok": True, "ms": 500, "latency_ms": kwargs.get("latency_ms") or 10}

    async def render(self, account_id, text):
        self.rendered.append(text)
        return b"wav", "k", 5, False


class FakeGen:
    def __init__(self, text="谢谢大家"):
        self.text = text

    def available(self):
        return True

    async def answer(self, event):
        return self.text


class FakeSession:
    def __init__(self, hub):
        self.hub = hub
        self.account_id = ""
        self.id = "s1"


class FakeHub:
    def __init__(self, db, **cfg):
        self.db = db
        self.store = Store(db)
        ensure_schema(db)
        self.speaker = FakeSpeaker()
        self.persona = None
        self.cfg = None
        self._cfg = cfg
        self._muted = False
        from app.bililive.audio import AudioBus

        self.audio = type("A", (), {"bus": AudioBus()})()

    def muted(self, account_id=""):
        return self._muted

    def config(self, account_id=""):
        base = {
            "enabled": True, "dry_run": False, "reply_rate": 1.0, "reply_delay_ms": 0,
            "reply_cooldown_sec": 0, "reply_hourly_max": 100, "at_always": True,
            "gift_thanks": True, "reply_max_chars": 40,
        }
        base.update(self._cfg)
        return LiveConfig(**base)

    def has_llm(self, account_id=""):
        return True

    def settings(self, account_id=""):
        from app.settings import Settings

        return Settings(self.db)


def _event(text="主播好呀", kind="danmaku", uid="1", uname="观众"):
    return {"kind": kind, "uid": uid, "uname": uname, "text": text, "at": time.time()}


def _responder(db, **cfg):
    hub = FakeHub(db, **cfg)
    session = FakeSession(hub)
    responder = Responder(hub, session)
    responder.gen = FakeGen()
    return responder, hub


def test_responder_speaks_and_records_latency(db):
    responder, hub = _responder(db)
    event = _event()
    responder.on_event(event)
    asyncio.run(responder._round())

    assert hub.speaker.said
    assert responder.replied == 1
    assert responder.latencies
    snap = responder.snapshot()
    assert snap["p50_ms"] >= 0 and snap["replied"] == 1


def test_responder_dry_run_only_drafts(db):
    responder, hub = _responder(db, dry_run=True)
    responder.on_event(_event())
    asyncio.run(responder._round())
    assert hub.speaker.said == []
    assert responder.drafts == 1
    rows = hub.store.recent_replies("", 5)
    assert rows and rows[0]["status"] == "draft"


def test_responder_rejects_blocked_word(db):
    responder, hub = _responder(db)
    responder.cfg.block_words = ("微信",)
    responder.decider.cfg = responder.cfg
    responder.on_event(_event("加我微信"))
    asyncio.run(responder._round())
    assert hub.speaker.said == []
    assert responder.skipped == 1


def test_responder_picks_best_in_batch(db):
    responder, hub = _responder(db)
    responder.on_event(_event("随便说一句"))
    responder.on_event(_event("送了个礼物", kind="gift", uid="9", uname="老板"))
    asyncio.run(responder._round())
    assert responder.replied == 1
    assert hub.speaker.said


def test_responder_skips_silent_generation(db):
    responder, hub = _responder(db)
    responder.gen = FakeGen("")
    responder.on_event(_event())
    asyncio.run(responder._round())
    assert hub.speaker.said == []
    assert responder.skipped == 1


def test_responder_queue_cap(db):
    responder, _hub = _responder(db)
    for i in range(40):
        responder.on_event(_event(f"弹幕{i}", uid=str(i)))
    assert len(responder.queue) <= 20


def test_snapshot_shape(db):
    responder, _hub = _responder(db)
    snap = responder.snapshot()
    for key in ("queued", "replied", "drafts", "skipped", "p50_ms", "p95_ms", "llm"):
        assert key in snap


def test_muted_skips_reply(db):
    responder, hub = _responder(db)
    hub._muted = True
    responder.on_event(_event())
    asyncio.run(responder._round())
    assert hub.speaker.said == []
    assert responder.last_reason == "静音中"


def test_gift_barges_in(db):
    responder, hub = _responder(db)
    hub.audio.bus.push(b"\x01\x00" * 3200)  # 100ms 正在说
    responder.on_event(_event("送礼物", kind="sc", uid="9", uname="舰长"))
    assert hub.audio.bus.queued_ms() == 0
    assert responder.barged == 1
    assert responder.queue and responder.queue[-1]["kind"] == "sc"


def test_warmup_pre_synthesizes_phrases(db):
    from types import SimpleNamespace

    from app.bililive.hub import LiveSession

    responder, hub = _responder(db)
    cfg = hub.config("")
    stub = SimpleNamespace(hub=hub, account_id="", warmup={"total": 0, "done": 0})
    asyncio.run(LiveSession._warmup(stub, cfg))
    assert len(hub.speaker.rendered) == len(cfg.warmup_phrases)
    assert stub.warmup["done"] == len(cfg.warmup_phrases)

