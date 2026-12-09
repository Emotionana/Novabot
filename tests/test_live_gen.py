"""直播文案：清洗、分句、兜底模板、模型调用。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.bililive.gen import LiveGenerator, clean, split_sentences, template


def test_clean_removes_url_and_emoji():
    assert "http" not in clean("看这个 https://x.cn 哈哈")
    assert clean("好耶😄") == "好耶"


def test_split_sentences():
    assert split_sentences("你好呀。今天也要开心！") == ["你好呀。", "今天也要开心！"]
    assert split_sentences("") == []
    long = "这是一句非常非常长的话" * 6
    parts = split_sentences(long, max_chars=20)
    assert parts and all(len(p) <= 20 for p in parts)
    assert len(parts) <= 4


def test_template_by_kind():
    assert template({"kind": "gift", "uname": "小明", "text": "辣条"}) == "谢谢小明的辣条"
    assert template({"kind": "sc", "uname": "小明", "text": "加油"}) == "谢谢小明的支持"
    assert template({"kind": "guard", "uname": "小明"}) == "谢谢小明上舰"
    assert template({"kind": "danmaku", "text": "你好"}) == ""


class FakeLLM:
    def __init__(self, text):
        self.text = text
        self.calls = []

    async def chat(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(ok=True, text=self.text, error=None)


class FakeHub:
    def __init__(self, settings):
        self._settings = settings
        self.persona = None
        self.cfg = object()

    def settings(self, account_id=""):
        return self._settings

    def has_llm(self, account_id=""):
        return True

    def config(self, account_id=""):
        from app.bililive.config import LiveConfig

        return LiveConfig(room_id="123", compact_turns=20,
                          dsh_model="deepseek-v4-pro", dsh_effort="low")


def test_answer_uses_model(settings):
    gen = LiveGenerator(FakeHub(settings), "")
    fake = FakeLLM("谢谢老板的辣条")
    gen._llm = fake
    out = asyncio.run(gen.answer({"kind": "gift", "uname": "老板", "text": "辣条"}))
    assert out == "谢谢老板的辣条"
    assert "老板" in fake.calls[0]["messages"][0]["content"]


def test_answer_falls_back_to_template_without_model(settings):
    hub = FakeHub(settings)
    hub.cfg = None
    gen = LiveGenerator(hub, "")
    out = asyncio.run(gen.answer({"kind": "gift", "uname": "老板", "text": "辣条"}))
    assert out == "谢谢老板的辣条"


def test_live_chat_kwargs_use_fixed_session(settings):
    gen = LiveGenerator(FakeHub(settings), "")
    gen._via_agent = True
    kw = gen._chat_kwargs()
    assert kw["stateless"] is False
    assert kw["session_id"] == "live:default:123"
    assert kw["session_policy"] == {"compact_turns": 20, "rotate_turns": 0}
    assert kw["dsh_model"] == "deepseek-v4-pro"
    assert kw["dsh_reasoning_effort"] == "low"


def test_live_chat_kwargs_without_agent(settings):
    gen = LiveGenerator(FakeHub(settings), "")
    kw = gen._chat_kwargs()
    assert kw["stateless"] is True
    assert "session_id" not in kw
