"""群聊批次：全部录入，最后一条回复一次。"""

from __future__ import annotations

import asyncio

from app.gateway.onebot import OneBotClient, OneBotConfig


def test_group_batch_ingests_all_and_replies_last():
    async def run():
        bot = OneBotClient(OneBotConfig(bot_qq="10002"), on_event=None)
        bot.group_batch_seconds = 0.05
        seen = []

        async def on_event(event):
            seen.append((
                event.get("message_id"), bool(event.get("_novabot_ingest")),
                int(event.get("_novabot_batch_count", 0) or 0),
                event.get("_novabot_batch_text", ""),
            ))

        bot.on_event = on_event
        for i, who in enumerate(("u1", "u1", "u2")):
            bot._queue_group("group:1", {"message_id": str(i), "user_id": who, "message": [{"type": "text", "data": {"text": f"m{i}"}}]})
        await asyncio.sleep(0.2)
        assert [x[0] for x in seen] == ["0", "1", "2"]
        assert [x[1] for x in seen] == [True, False, False]
        assert seen[1][2] == 2 and "m0" in seen[1][3]
        assert seen[2][2] == 1 and seen[2][3] == ""

    asyncio.run(run())

