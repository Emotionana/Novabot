"""回复唤醒窗口：只接同一个人，不让别人插话触发。"""

from __future__ import annotations

import time

from app.core.attention import Attention, ChatState
from app.models import ChatType, InboundMessage


class S:
    def get(self, key, default=None):
        return {"reply.enabled": True, "gateway.bot_qq": "10002", "reply.followup_sec": 8}.get(key, default)


def _msg(sender: str) -> InboundMessage:
    return InboundMessage(
        chat_id="group:1", chat_type=ChatType.GROUP, group_id="1",
        sender_qq=sender, text="接着说", event_at=time.time(),
    )


def test_followup_only_same_sender():
    state = ChatState()
    state.pending_followup = time.time() + 8
    state.followup_sender = "A"
    state.recent_senders = ["A", "B"]
    attn = Attention(S())
    assert attn._is_followup("接着说", _msg("A"), state) is True
    assert attn._is_followup("我也说", _msg("B"), state) is False


def test_followup_without_sender_does_not_trigger():
    state = ChatState()
    state.pending_followup = time.time() + 8
    state.recent_senders = ["A"]
    attn = Attention(S())
    assert attn._is_followup("接着说", _msg("A"), state) is False


def test_wake_window_is_not_refreshed_by_ordinary_messages():
    state = ChatState()
    attn = Attention(S())
    state.recent_senders = ["A"]
    now = time.time()
    attn._arm_wake(state, _msg("A"), now)
    assert state.followup_sender == "A"
    assert 7.5 < state.pending_followup - now < 8.5
    # 普通消息只读窗口，不会改截止时间
    assert attn._is_followup("接着说", _msg("A"), state) is True
    assert 7.5 < state.pending_followup - now < 8.5


def test_wake_window_refreshed_after_slow_called_reply(mem, settings):
    """唤醒那一轮如果模型回复较慢，回复完成后仍应给唤醒者完整的接话窗口。"""
    import asyncio

    from app.adapters.llm.base import Capabilities, Reply
    from app.core.pipeline import Pipeline

    class SlowLLM:
        name = "slow"

        def __init__(self):
            self.calls = 0

        async def chat(self, system="", messages=None, **kw):
            self.calls += 1
            if self.calls == 1:
                await asyncio.sleep(0.25)
            return Reply(text="收到")

        def capabilities(self):
            return Capabilities(tools=False, images=False, streaming=False, max_context=8192)

    settings.set("gateway.bot_qq", "10002")
    settings.set("reply.group_mode", "mention")
    settings.set("reply.cooldown_sec", 0.0)
    settings.set("reply.followup_sec", 0.2)
    settings.set("reply.group_rate_max_msgs", 0)
    llm = SlowLLM()
    p = Pipeline(settings=settings, memory=mem, llm=llm, owner_qq="10001")

    async def run():
        m1 = InboundMessage(
            account_id="a1", chat_id="group:1", chat_type=ChatType.GROUP,
            group_id="1", sender_qq="20002", sender_nick="甲",
            text="在吗", at_list=["10002"], event_at=time.time(),
        )
        r1 = await p.handle(m1, skip_debounce=True)
        # m1 耗时 0.25s > followup_sec(0.2s)，但回复完成后应重新对齐窗口
        m2 = InboundMessage(
            account_id="a1", chat_id="group:1", chat_type=ChatType.GROUP,
            group_id="1", sender_qq="20002", sender_nick="甲",
            text="顺便帮我查个事", event_at=time.time(),
        )
        r2 = await p.handle(m2, skip_debounce=True)
        # 其他人仍不能蹭窗口
        m3 = InboundMessage(
            account_id="a1", chat_id="group:1", chat_type=ChatType.GROUP,
            group_id="1", sender_qq="30003", sender_nick="乙",
            text="我也说一句", event_at=time.time(),
        )
        r3 = await p.handle(m3, skip_debounce=True)
        return r1, r2, r3

    r1, r2, r3 = asyncio.run(run())
    assert r1.replied is True
    assert r2.replied is True
    assert r3.replied is False


def test_group_batch_preserves_wake_even_when_followup_disabled(mem, settings):
    """同批次第一条 @Bot（仅录入）、第二条紧跟正文，即使关了唤醒窗口也不能丢唤醒。"""
    import asyncio

    from app.adapters.llm.base import Capabilities, Reply
    from app.core.pipeline import Pipeline

    class FakeLLM:
        name = "fake"

        def __init__(self):
            self.last_messages = []

        async def chat(self, system="", messages=None, **kw):
            self.last_messages = list(messages or [])
            return Reply(text="好")

        def capabilities(self):
            return Capabilities(tools=False, images=False, streaming=False, max_context=8192)

    settings.set("gateway.bot_qq", "10002")
    settings.set("reply.group_mode", "mention")
    settings.set("reply.cooldown_sec", 0.0)
    settings.set("reply.followup_sec", 0.0)
    llm = FakeLLM()
    p = Pipeline(settings=settings, memory=mem, llm=llm, owner_qq="10001")

    async def run():
        m1 = InboundMessage(
            account_id="a1", chat_id="group:1", chat_type=ChatType.GROUP,
            group_id="1", sender_qq="20002", sender_nick="甲",
            text="@Bot", at_list=["10002"], event_at=time.time(),
        )
        r1 = await p.handle(m1, ingest_only=True, skip_debounce=True)
        m2 = InboundMessage(
            account_id="a1", chat_id="group:1", chat_type=ChatType.GROUP,
            group_id="1", sender_qq="20002", sender_nick="甲",
            text="帮我查今天天气", batch_text="@Bot", batch_count=2, event_at=time.time(),
        )
        r2 = await p.handle(m2, skip_debounce=True)
        return r1, r2

    r1, r2 = asyncio.run(run())
    assert r1.replied is False
    assert r2.replied is True
    assert any("帮我查今天天气" in str(m.get("content") or "") for m in llm.last_messages)
