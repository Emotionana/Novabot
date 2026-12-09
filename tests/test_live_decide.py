"""直播弹幕决策：打分、冷却、配额、禁语、合并窗口。"""

from __future__ import annotations

import random

from app.bililive.config import LiveConfig
from app.bililive.decide import Decider, base_score, blocked, is_question, pick_best


def _cfg(**over):
    base = {
        "enabled": True, "at_always": True, "gift_thanks": True, "reply_rate": 1.0,
        "reply_cooldown_sec": 0, "reply_hourly_max": 100,
    }
    base.update(over)
    return LiveConfig(**base)


def _danmu(text="主播好", uid="1", uname="观众"):
    return {"kind": "danmaku", "uid": uid, "uname": uname, "text": text, "at": 0}


def test_is_question():
    assert is_question("主播会唱歌吗")
    assert not is_question("主播好")


def test_blocked():
    assert blocked("加我微信", ("微信",)) == "微信"
    assert blocked("正常话", ("微信",)) == ""


def test_base_score_kinds():
    assert base_score({"kind": "sc", "text": ""}) == 100
    assert base_score({"kind": "guard", "text": ""}) == 95
    assert base_score({"kind": "gift", "text": "辣条"}, gift_thanks=True) == 85
    assert base_score({"kind": "gift", "text": "辣条"}, gift_thanks=False) == 45
    assert base_score(_danmu("@bot 在吗")) >= 70


def test_decider_rejects_blocked_word():
    d = Decider(_cfg(block_words=("微信",)))
    decision = d.decide(_danmu("加我微信"))
    assert not decision.ok and "禁语" in decision.reason


def test_decider_cooldown():
    d = Decider(_cfg(reply_cooldown_sec=60), now_fn=lambda: 1000)
    first = d.decide(_danmu(), now=1000)
    assert first.ok
    d.record(_danmu(), now=1000)
    second = d.decide(_danmu("再说一句"), now=1010)
    assert not second.ok and "冷却" in second.reason
    third = d.decide(_danmu("隔了一会儿"), now=1100)
    assert third.ok


def test_gift_bypasses_cooldown():
    d = Decider(_cfg(reply_cooldown_sec=60), now_fn=lambda: 1000)
    d.record(_danmu(), now=1000)
    gift = {"kind": "gift", "uid": "1", "uname": "老板", "text": "辣条", "at": 1001}
    assert d.decide(gift, now=1001).ok


def test_decider_hourly_cap():
    d = Decider(_cfg(reply_hourly_max=2), now_fn=lambda: 1000)
    d.record(_danmu(uid="1"), now=1000)
    d.record(_danmu(uid="2"), now=1001)
    decision = d.decide(_danmu(uid="3"), now=1002)
    assert not decision.ok and "上限" in decision.reason


def test_decider_rejects_duplicate_text():
    d = Decider(_cfg(), now_fn=lambda: 1000)
    d.record(_danmu("666"), now=1000)
    decision = d.decide(_danmu("666", uid="2"), now=1001)
    assert not decision.ok and "重复" in decision.reason


def test_decider_probability():
    d = Decider(_cfg(reply_rate=0.0), rng=random.Random(1), now_fn=lambda: 1000)
    plain = d.decide(_danmu("主播好"), now=1000)
    assert not plain.ok and "概率" in plain.reason
    # 礼物不受概率影响
    assert d.decide({"kind": "gift", "uid": "1", "uname": "a", "text": "辣条"}, now=1000).ok


def test_decider_threshold():
    d = Decider(_cfg(), now_fn=lambda: 1000)
    # 太短：base_score 为负，低于阈值
    decision = d.decide(_danmu("哦"), now=1000)
    assert not decision.ok and "分数" in decision.reason


def test_pick_best_prefers_gift():
    d = Decider(_cfg(), now_fn=lambda: 1000)
    events = [_danmu("随便说说"), {"kind": "gift", "uid": "9", "uname": "老板", "text": "辣条"}]
    best = pick_best(events, d, now=1000)
    assert best["kind"] == "gift"
