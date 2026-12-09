"""评论文本闸门与生成器（模型用假的，不联网）。"""

from __future__ import annotations

import asyncio
from types import SimpleNamespace

from app.bilibili.gen import Generator, gate, strip_wrapping

# ---------- 文本清洗 ----------


def test_strip_wrapping():
    assert strip_wrapping('  "这个转场真顺"  ') == "这个转场真顺"
    assert strip_wrapping("评论：确实好听") == "确实好听"
    assert strip_wrapping("「好家伙」") == "好家伙"


# ---------- 闸门 ----------


def _ok(text, **kw):
    ok, why = gate(text, **kw)
    return ok, why


def test_gate_accepts_normal_comment():
    ok, why = _ok("这个转场剪得真顺，看了两遍")
    assert ok, why


def test_gate_rejects_short_and_long():
    assert not _ok("好看")[0]
    assert not _ok("啊" * 80)[0]


def test_gate_rejects_links_and_contacts():
    assert not _ok("看我主页 https://x.cn 有大惊喜")[0]
    assert not _ok("加我微信一起玩这个游戏")[0]
    assert not _ok("可以私信我拿资源哦哦")[0]


def test_gate_rejects_pure_symbols_and_emoji():
    assert not _ok("！！！！！！！！")[0]
    assert not _ok("😂😂😂😂😂😂😂😂")[0]


def test_gate_rejects_repeat_title():
    title = "这个转场剪得真顺，看了两遍"
    assert not _ok(title, title=title)[0]


def test_gate_rejects_similar_to_recent():
    old = "这个转场剪得真顺，看了两遍"
    new = "这个转场剪得很顺，看了两遍"
    assert not _ok(new, recent=[old])[0]


def test_gate_rejects_spam():
    assert not _ok("哈哈哈哈哈哈哈哈哈哈哈哈哈哈")[0]


# ---------- 生成器 ----------


class _FakeLLM:
    def __init__(self, text: str):
        self.text = text
        self.calls: list[dict] = []

    async def chat(self, **kwargs):
        self.calls.append(kwargs)
        return SimpleNamespace(ok=True, text=self.text, error=None)


class _FakeHub:
    def __init__(self, settings):
        self._settings = settings
        self.persona = None
        self.cfg = object()

    def settings(self, account_id=""):
        return self._settings

    def has_llm(self, account_id=""):
        return True

    def config(self, account_id=""):
        from app.bilibili.config import BiliConfig

        return BiliConfig(dsh_model="deepseek-v4-pro", dsh_effort="high")


VIDEO = {
    "bvid": "BV1xx411c7m9", "aid": 7, "title": "手工耿的新发明",
    "up_name": "手工耿", "tname": "生活", "duration": 320,
    "desc": "这次做了一个自动喂饭机", "pubdate": 1700000000,
}


def test_comment_uses_model(settings):
    hub = _FakeHub(settings)
    gen = Generator(hub, "")
    fake = _FakeLLM("这个喂饭机看着比我家电饭煲还复杂")
    gen._llm = fake
    text = asyncio.run(gen.comment(VIDEO))
    assert text.startswith("这个喂饭机")
    assert fake.calls[0]["max_tokens"] == 120


def test_comment_without_model_returns_empty(settings):
    hub = _FakeHub(settings)
    hub.cfg = None
    gen = Generator(hub, "")
    assert asyncio.run(gen.comment(VIDEO)) == ""


def test_reply_prompt_mentions_context(settings):
    hub = _FakeHub(settings)
    gen = Generator(hub, "")
    fake = _FakeLLM("哈哈我也这么觉得")
    gen._llm = fake
    out = asyncio.run(gen.reply(danmaku="真的吗", mine="好听", video_title="翻唱"))
    assert out == "哈哈我也这么觉得"
    prompt = fake.calls[0]["messages"][0]["content"]
    assert "好听" in prompt and "真的吗" in prompt


def test_chat_kwargs_without_agent(settings):
    gen = Generator(_FakeHub(settings), "")
    kw = gen._chat_kwargs(max_tokens=100, temperature=0.5)
    assert kw["stateless"] is True
    assert "session_id" not in kw


def test_chat_kwargs_with_dsh_agent(settings):
    gen = Generator(_FakeHub(settings), "")
    gen._via_agent = True
    kw = gen._chat_kwargs(max_tokens=100, temperature=0.5)
    assert kw["stateless"] is False
    assert kw["session_id"] == "bili-comments:default"
    assert kw["session_policy"] == {"compact_turns": 20, "rotate_turns": 0}
    assert kw["dsh_model"] == "deepseek-v4-pro"
    assert kw["dsh_reasoning_effort"] == "high"
