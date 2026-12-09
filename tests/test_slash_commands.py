"""斜杠指令：主人/管理员开关当前聊天回复。"""

from __future__ import annotations

from app.core.attention import Action, ChatState
from app.core.pipeline import Pipeline
from app.models import ChatType, InboundMessage


def msg(text, sender="10001", chat_id="group:1"):
    return InboundMessage(
        account_id="a1", chat_id=chat_id, chat_type=ChatType.GROUP,
        group_id="1", sender_qq=sender, text=text, event_at=0,
    )


def test_reply_command_mutes_and_unmutes_chat(settings):
    settings.set("security.owner_qq", "10001")
    pipe = Pipeline(settings=settings, memory=None, owner_qq="10001")
    r = pipe._slash_command(msg("/reply off"), True)
    assert r is not None and r.replied
    assert "group:1" in (settings.get("reply.muted_chats") or [])
    assert pipe.attention.judge(msg("随便说"), ChatState(), is_owner=True).action == Action.IGNORE
    r = pipe._slash_command(msg("/reply on"), True)
    assert r is not None
    assert "group:1" not in (settings.get("reply.muted_chats") or [])
    assert pipe.attention.judge(msg("随便说"), ChatState(), is_owner=True).action != Action.IGNORE


def test_mode_command_and_unauthorized(settings):
    settings.set("security.owner_qq", "10001")
    pipe = Pipeline(settings=settings, memory=None, owner_qq="10001")
    r = pipe._slash_command(msg("/mode always"), True)
    assert r is not None and settings.get("reply.group_mode") == "always"
    denied = pipe._slash_command(msg("/reply off", sender="20002"), False)
    assert denied is not None and denied.decision.action == Action.IGNORE


def _bot_msg(text, *, sender="10001", at=None):
    from app.models import ChatType, InboundMessage
    return InboundMessage(
        account_id="a1", chat_id="group:1", chat_type=ChatType.GROUP,
        group_id="1", sender_qq=sender, text=text, at_list=at or [], event_at=0,
    )


def test_command_targeting_and_strict_words(settings):
    import time

    from app.settings import Settings
    db = settings.db
    now = time.time()
    for acc, name, qq in (("a1", "甲", "10001"), ("a2", "乙", "20002")):
        db.execute(
            "INSERT INTO accounts (id,name,bot_qq,enabled,created_at,updated_at) VALUES (?,?,?,?,?,?)",
            [acc, name, qq, 1, now, now],
        )
    settings.set("security.owner_qq", "10001")
    settings.set("gateway.bot_qq", "10001")
    pipe = Pipeline(settings=Settings(db), memory=None, owner_qq="10001")

    assert pipe._slash_command(_bot_msg("/help"), True) is not None
    assert pipe._slash_command(_bot_msg("/help", at=["10001"]), True) is not None
    other = pipe._slash_command(_bot_msg("/help", at=["20002"]), True)
    assert other is not None and other.decision.action == Action.IGNORE
    assert pipe._slash_command(_bot_msg("/help 你好"), True) is None
    assert pipe._slash_command(_bot_msg("/reply off", sender="20002"), False).decision.action == Action.IGNORE
    assert pipe._slash_command(_bot_msg("/reply off", sender="20002", at=["10001"]), False) is None
    assert pipe._slash_command(_bot_msg("@甲 /help", at=["10001"]), True) is not None
