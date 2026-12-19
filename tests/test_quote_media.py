"""引用消息里的图片/表情也要能被解析。"""

from __future__ import annotations

import asyncio

from app.gateway.manager import _expand_quote
from app.models import ChatType, InboundMessage


def test_expand_quote_attaches_quoted_image():
    class Client:
        async def call(self, action, params, **kwargs):
            assert action == "get_msg"
            return {"data": {
                "sender": {"nickname": "Yui", "user_id": 2153556270},
                "message": [{"type": "image", "data": {
                    "url": "https://example.test/quoted.png", "sub_type": 1,
                }}],
            }}

    msg = InboundMessage(
        account_id="a", chat_id="group:1", chat_type=ChatType.GROUP,
        sender_qq="10001", text="[引用 Yui：[图片]] 怎么了",
        reply_message_id="1714765486",
    )
    asyncio.run(_expand_quote(Client(), msg))
    assert "[引用 Yui：" in msg.text
    assert len(msg.media) == 1
    assert msg.media[0].kind == "sticker"
    assert msg.media[0].url == "https://example.test/quoted.png"


def test_expand_quote_falls_back_to_local_media_index(db, tmp_path):
    from app import media_assets
    from app.models import ChatType, InboundMessage

    path = tmp_path / "quoted.png"
    path.write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 20)
    media_assets.remember(
        db, account_id="a", chat_id="group:1", message_id="1714765486",
        kind="sticker", cache_path=str(path), mime="image/png", origin="outgoing",
    )

    class Client:
        async def call(self, *a, **k):
            raise RuntimeError("get_msg unavailable")

    msg = InboundMessage(
        account_id="a", chat_id="group:1", chat_type=ChatType.GROUP,
        sender_qq="10001", text="[引用 Yui：[图片]] 怎么了",
        reply_message_id="1714765486",
    )
    asyncio.run(_expand_quote(Client(), msg, db))
    assert len(msg.media) == 1
    assert msg.media[0].kind == "sticker"
    assert msg.media[0].cached_path == str(path)
    assert msg.media[0].origin == "quote"
