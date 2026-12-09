from app.gateway.manager import GatewayManager
from app.models import ChatType, InboundMessage


def test_mentions_are_added_to_text_with_names(db, settings):
    import time
    db.execute(
        "INSERT INTO people (qq, account_id, name, first_seen, last_seen) VALUES (?,?,?,?,?)",
        ["12345", "a1", "小明", time.time(), time.time()],
    )
    manager = GatewayManager(settings)
    msg = InboundMessage(
        account_id="a1", chat_id="group:1", chat_type=ChatType.GROUP,
        sender_qq="10001", text="你好", at_list=["12345"],
    )
    manager._decorate_mentions(msg)
    assert msg.text == "@小明 你好"

    all_msg = InboundMessage(
        account_id="a1", chat_id="group:1", chat_type=ChatType.GROUP,
        sender_qq="10001", text="集合", at_list=["all"],
    )
    manager._decorate_mentions(all_msg)
    assert all_msg.text == "@所有人 集合"


def test_markdown_mention_uses_markdown_body_not_text_fallback():
    from app.gateway.bridge import parse_event

    ev = {
        "post_type": "message", "message_type": "group", "self_id": 3913455776,
        "user_id": 4013778364, "group_id": 573560374, "time": 1794943842,
        "sender": {"user_id": 4013778364, "nickname": "刻晴", "role": "member"},
        "message": [
            {"type": "at", "data": {"qq": "3913455776"}},
            {"type": "markdown", "data": {"content": "[@鸢一折纸](mqqapi://markdown/mention?at_type=1&at_tinyid=3913455776) 雷光轻晃招手。\n>[点此管理通知](mqqapi://aio/inlinecmd?command=x&true=)"}},
            {"type": "text", "data": {"text": "@结衣 [@鸢一折纸](mqqapi://markdown/mention?at_type=1&at_tinyid=3913455776) 雷光轻晃招手。"}},
        ],
    }
    msg = parse_event(ev)
    assert msg.text == "@鸢一折纸 雷光轻晃招手。"
    assert msg.at_list == ["3913455776"]


def test_mention_does_not_fall_back_to_bot_name(db, settings):
    import time

    from app.gateway.manager import GatewayManager
    from app.models import ChatType, InboundMessage

    now = time.time()
    db.execute(
        "INSERT INTO people (qq, account_id, name, first_seen, last_seen) VALUES (?,?,?,?,?)",
        ["2856394245", "acc-other", "缘", now, now],
    )
    manager = GatewayManager(settings)
    settings.set("gateway.bot_qq", "3913455776")
    db.execute(
        "INSERT INTO accounts (id, name, bot_qq, created_at, updated_at) VALUES (?,?,?,?,?)",
        ["acc-d2f6a7b3", "鸢一折纸", "3913455776", now, now],
    )
    msg = InboundMessage(
        account_id="acc-d2f6a7b3", chat_id="group:1", chat_type=ChatType.GROUP,
        sender_qq="41090573", text="要不你来", at_list=["2856394245"],
    )
    manager._decorate_mentions(msg)
    assert msg.text == "@缘 要不你来"
    assert "鸢一折纸" not in msg.text
