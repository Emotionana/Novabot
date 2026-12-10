"""高频群聊修复回归：无关旧图不乱挂、引用回复映射 reply_to 且不重复拼接。"""

from __future__ import annotations

import asyncio
import time

from app.core.pipeline import Pipeline
from app.models import ChatType, InboundMessage


def test_should_attach_recent_media_filters_pure_text_questions():
    names = ["小若", "Novabot"]

    pure_q = InboundMessage(
        account_id="a1", chat_id="group:999001", chat_type=ChatType.GROUP,
        sender_qq="10001", text="小若，中国这波寒潮到哪了", wake_text="小若，中国这波寒潮到哪了",
    )
    assert Pipeline._should_attach_recent_media(pure_q, names) is False

    quoted_text = InboundMessage(
        account_id="a1", chat_id="group:999001", chat_type=ChatType.GROUP,
        sender_qq="10001", text="[引用 路人：哈哈哈] 笑死", wake_text="笑死",
        reply_message_id="123456",
    )
    assert Pipeline._should_attach_recent_media(quoted_text, names) is False

    bare_wake = InboundMessage(
        account_id="a1", chat_id="group:999001", chat_type=ChatType.GROUP,
        sender_qq="10001", text="小若？", wake_text="小若？",
    )
    assert Pipeline._should_attach_recent_media(bare_wake, names) is True

    visual_ask = InboundMessage(
        account_id="a1", chat_id="group:999001", chat_type=ChatType.GROUP,
        sender_qq="10001", text="小若，看看这张图里写着啥", wake_text="小若，看看这张图里写着啥",
    )
    assert Pipeline._should_attach_recent_media(visual_ask, names) is True

    same_burst = InboundMessage(
        account_id="a1", chat_id="group:999001", chat_type=ChatType.GROUP,
        sender_qq="10001", text="小若，中国这波寒潮到哪了", wake_text="小若，中国这波寒潮到哪了",
        batch_text="[图片]", batch_count=2,
    )
    assert Pipeline._should_attach_recent_media(same_burst, names) is True


def test_reply_message_id_resolves_reply_to_and_avoids_duplicate_quote(db, settings):
    from app.adapters.llm.base import Reply
    from app.memory import MemorySystem

    class EchoLLM:
        name = "fake"

        def __init__(self):
            self.last_messages = None

        async def chat(self, system="", messages=None, **kw):
            self.last_messages = list(messages or [])
            return Reply(text="好的")

    settings.set("reply.enabled", True)
    settings.set("reply.group_mode", "mention")
    settings.set("security.owner_qq", "10001")
    settings.set("memory.enabled", True)

    mem = MemorySystem(db)
    llm = EchoLLM()
    pipe = Pipeline(settings=settings, memory=mem, llm=llm)

    # 先写一条 bot 自己的回复并记录 QQ message_id
    bot_msg = InboundMessage(
        account_id="a1", chat_id="group:9", chat_type=ChatType.GROUP,
        group_id="9", sender_qq="self", sender_nick="小若",
        text="寒潮已经南下到长江流域了", message_id="90001",
        raw={"message_id": "90001"}, event_at=time.time() - 5,
    )
    bot_ep = mem.remember(bot_msg)
    pipe._last_bot_reply["group:9"] = bot_ep

    # 用户只引用 bot 消息（未 @ 也未叫名字），且 _expand_quote 已把 [引用 ...] 拼到前面
    user_msg = InboundMessage(
        account_id="a1", chat_id="group:9", chat_type=ChatType.GROUP,
        group_id="9", sender_qq="10001", sender_nick="Tester",
        text="[引用 小若：寒潮已经南下到长江流域了] 明天会更冷吗",
        wake_text="明天会更冷吗",
        reply_message_id="90001",
        message_id="90002",
        raw={"message_id": "90002"},
        event_at=time.time(),
    )
    res = asyncio.run(pipe.handle(user_msg, skip_debounce=True))
    assert user_msg.reply_to == bot_ep
    assert res.replied is True
    assert llm.last_messages is not None
    last_user_content = llm.last_messages[-1]["content"]
    assert last_user_content.count("[引用") == 1
