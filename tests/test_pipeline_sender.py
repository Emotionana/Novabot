"""Prompt 必须带真实发送者和 QQ，避免把群成员认成主人。"""

from __future__ import annotations

import asyncio
import time

from app.adapters.llm.base import Capabilities, Reply
from app.core.pipeline import Action, Decision, Pipeline
from app.models import ChatType, InboundMessage, MediaItem, OutboundMessage


class FakeLLM:
    name = "fake"

    def __init__(self, answer="嗯"):
        self.answer = answer

    async def chat(self, system="", messages=None, **kw):
        return Reply(text=self.answer)

    def capabilities(self):
        return Capabilities(tools=False, images=False, streaming=False, max_context=8192)


def _msg(*, sender="787201620", nick="C.C.开门我是L.L.", text="😱😱😱", private=False):
    return InboundMessage(
        account_id="default",
        chat_id="private:10001" if private else "group:977590073",
        chat_type=ChatType.PRIVATE if private else ChatType.GROUP,
        group_id=None if private else "977590073",
        group_name=None if private else "亚丝娜萌战群",
        sender_qq=sender,
        sender_nick=nick,
        text=text,
        event_at=time.time(),
    )


def test_group_prompt_carries_real_sender_qq(db, settings):
    settings.set("security.owner_qq", "10001")
    settings.set("gateway.bot_qq", "2153556270")
    pipe = Pipeline(settings=settings, memory=None, llm=FakeLLM(), owner_qq="10001")

    system, messages = asyncio.run(pipe._build_prompt(_msg(), is_owner=False))
    assert "QQ:787201620" in system
    assert "不是主人" in system
    assert "不要叫对方" in system
    assert messages[-1]["content"] == "C.C.开门我是L.L.（QQ:787201620）：😱😱😱"


def test_private_prompt_carries_real_sender_qq(db, settings):
    settings.set("security.owner_qq", "10001")
    settings.set("gateway.bot_qq", "2153556270")
    pipe = Pipeline(settings=settings, memory=None, llm=FakeLLM(), owner_qq="10001")

    _system, messages = asyncio.run(
        pipe._build_prompt(_msg(sender="41090573", nick="Island", text="在吗", private=True), is_owner=True)
    )
    assert messages[-1]["content"] == "Island（QQ:41090573）：在吗"


def test_reasoning_tail_after_sticker_is_removed():
    from app.core.pipeline import clean_reply_text

    raw = (
        "诶？原来是哥哥呀。\n那结衣叫错了…鬼方哥哥，对不起。\n\n"
        "<sticker:委屈>\n\nWait, default permission forbids stickers. Don't include."
        "诶？原来是哥哥呀。\n那结衣叫错了…鬼方哥哥，对不起。"
    )
    assert clean_reply_text(raw) == "诶？原来是哥哥呀。\n那结衣叫错了…鬼方哥哥，对不起。"


def test_sticker_marker_is_removed_but_normal_tail_kept():
    from app.core.pipeline import clean_reply_text

    assert clean_reply_text("正文<sticker:开心>后续") == "正文后续"


def test_text_and_voice_language_are_separate(db, settings):
    settings.set("chat.text_convert_language", True)
    settings.set("chat.text_target_language", "en")
    settings.set("voice.language_convert", True)
    settings.set("voice.target_language", "ja")
    pipe = Pipeline(settings=settings, memory=None, llm=FakeLLM("translated"), owner_qq="10001")
    msg = _msg(text="你好")

    assert asyncio.run(pipe._translate_for_chat("你好", msg)) == "translated"
    assert asyncio.run(pipe._translate_for_voice("你好", msg)) == "translated"
    assert pipe._translations[("en", "你好")] == "translated"
    assert pipe._translations[("ja", "你好")] == "translated"


def test_language_conversion_off_keeps_original(db, settings):
    pipe = Pipeline(settings=settings, memory=None, llm=FakeLLM("translated"), owner_qq="10001")
    msg = _msg(text="你好")
    assert asyncio.run(pipe._translate_for_chat("你好", msg)) == "你好"
    assert asyncio.run(pipe._translate_for_voice("你好", msg)) == "你好"


def test_both_mode_attaches_voice_to_only_one_text(settings):
    pipe = Pipeline(settings=settings, memory=None, llm=FakeLLM(), owner_qq="10001")

    class V:
        def reply_mode(self):
            return "both"
        def should_convert(self, force=False):
            return True
        async def speak(self, **kw):
            return b"wav"

    pipe.voice = V()
    msg = _msg(text="你好")
    result = type("R", (), {})()
    result.messages = [OutboundMessage(chat_id=msg.chat_id, text="第一句"), OutboundMessage(chat_id=msg.chat_id, text="第二句")]
    asyncio.run(pipe._attach_voice(msg, "第一句\n第二句", result, is_owner=True, source_text="第一句\n第二句"))
    assert sum(1 for m in result.messages if m.voice) == 1
    assert [m.text for m in result.messages if m.text] == ["第一句", "第二句"]


def test_voice_translation_failure_is_strict(db, settings):
    settings.set("voice.language_convert", True)
    settings.set("voice.target_language", "ja")

    class BadLLM:
        name = "bad"
        async def chat(self, *a, **kw):
            raise RuntimeError("translate down")

    pipe = Pipeline(settings=settings, memory=None, llm=BadLLM(), owner_qq="10001")
    msg = _msg(text="你好")
    assert asyncio.run(pipe._translate_for_voice("你好", msg)) == ""
    assert asyncio.run(pipe._translate_for_chat("你好", msg)) == "你好"


def _media_msg():
    return InboundMessage(
        account_id="default", chat_id="private:10001", chat_type=ChatType.PRIVATE,
        sender_qq="10001", text="[图片]",
        media=[MediaItem(kind="image", url="base64://AAAA")],
        event_at=time.time(),
    )


def test_media_not_analyzed_when_ambient_off_and_ignored(db, settings):
    class Media:
        calls = 0
        async def enrich(self, msg):
            Media.calls += 1
            return "一张图"

    class Attn:
        def judge(self, *a, **k):
            return Decision(Action.IGNORE, "test", "test")
        def commit_pending_rate(self):
            pass

    pipe = Pipeline(settings=settings, memory=None, llm=FakeLLM(), owner_qq="10001")
    pipe.attention = Attn()
    pipe.media = Media()
    settings.set("media.analyze_ambient", False)
    asyncio.run(pipe.handle(_media_msg()))
    assert Media.calls == 0


def test_media_analyzed_when_ambient_on_even_if_ignored(db, settings):
    class Media:
        calls = 0
        async def enrich(self, msg):
            Media.calls += 1
            return "一张图"

    class Attn:
        def judge(self, *a, **k):
            return Decision(Action.IGNORE, "test", "test")
        def commit_pending_rate(self):
            pass

    pipe = Pipeline(settings=settings, memory=None, llm=FakeLLM(), owner_qq="10001")
    pipe.attention = Attn()
    pipe.media = Media()
    settings.set("media.analyze_ambient", True)
    asyncio.run(pipe.handle(_media_msg()))
    assert Media.calls == 1


def test_media_analyzed_when_reply_even_if_ambient_off(db, settings):
    class Media:
        calls = 0
        async def enrich(self, msg):
            Media.calls += 1
            return "一张图"

    class Attn:
        def judge(self, *a, **k):
            return Decision(Action.REPLY, "test", "test")
        def commit_pending_rate(self):
            pass

    pipe = Pipeline(settings=settings, memory=None, llm=FakeLLM(), owner_qq="10001")
    pipe.attention = Attn()
    pipe.media = Media()

    async def no_wait(*a, **k):
        return True
    pipe._wait_debounce = no_wait
    settings.set("media.analyze_ambient", False)
    asyncio.run(pipe.handle(_media_msg()))
    assert Media.calls == 1


def test_context_messages_include_group_senders(db, settings):
    from types import SimpleNamespace

    class Mem:
        class Hippo:
            def __init__(self):
                self.limit = 0
            def recent(self, chat_id, limit=20, account_id=""):
                self.limit = limit
                return [
                    SimpleNamespace(id=i, text=f"消息{i}", sender_qq=("10001" if i % 2 else "20002"),
                                    sender_card="", sender_nick="")
                    for i in range(1, 26)
                ]
        def __init__(self):
            self.hippocampus = self.Hippo()

    settings.set("reply.context_messages", 20)
    mem = Mem()
    pipe = Pipeline(settings=settings, memory=mem, llm=FakeLLM(), owner_qq="10001")
    out = pipe._history("group:1", account_id="default")
    assert mem.hippocampus.limit == 20
    assert len(out) == 20
    assert any("10001" in content for _, content in out)
    assert any("20002" in content for _, content in out)


def test_prompt_tells_model_it_can_send_voice(db, settings):
    class Voice:
        def enabled(self):
            return True

    pipe = Pipeline(settings=settings, memory=None, llm=FakeLLM(), owner_qq="10001", voice=Voice())
    system, _ = asyncio.run(pipe._build_prompt(_msg(), is_owner=False))
    assert "【语音能力】" in system
    assert "不要声称自己没有语音功能" in system


def test_reply_meta_quotes_valid_message_and_at_only_known_people(db, settings):
    settings.set("security.owner_qq", "10001")
    pipe = Pipeline(settings=settings, memory=None, llm=FakeLLM(), owner_qq="10001")
    msg = _msg(sender="787201620")
    msg.message_id = "555"
    msg.batch_count = 2
    messages = [{"role": "user", "content": "[m:123] 甲（QQ:123456）：你好"}]
    reply, at = pipe._reply_meta(msg, {"reply_to": "123", "at": ["123456", "999999"]}, messages)
    assert reply == "123"
    assert at == []

    reply2, at2 = pipe._reply_meta(msg, {}, messages)
    assert reply2 == ""
    assert at2 == []

    msg.event_at = time.time() - 11
    reply3, at3 = pipe._reply_meta(msg, {}, messages)
    assert reply3 == ""
    assert at3 == ["787201620"]
