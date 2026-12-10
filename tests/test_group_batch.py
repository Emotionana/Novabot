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


def test_group_batch_does_not_cancel_inflight_or_queued_messages():
    """同一用户在上一条处理中/等群锁时继续发言，绝不能误 cancel 正在处理的回复或丢弃排队消息。"""
    async def run():
        bot = OneBotClient(OneBotConfig(bot_qq="10002"), on_event=None)
        bot.group_batch_seconds = 0.03
        started: list[str] = []
        finished: list[str] = []
        cancelled: list[str] = []

        async def on_event(event):
            mid = str(event.get("message_id"))
            started.append(mid)
            try:
                if mid == "slow_q":
                    # 模拟首条提问处理较慢（看图/记忆/模型）
                    await asyncio.sleep(0.18)
                else:
                    await asyncio.sleep(0.01)
                finished.append(mid)
            except asyncio.CancelledError:
                cancelled.append(mid)
                raise

        bot.on_event = on_event
        # u1 提问进入处理
        bot._queue_group("group:1", {
            "message_id": "slow_q", "user_id": "u1",
            "message": [{"type": "text", "data": {"text": "小若，寒潮到哪了"}}],
        })
        await asyncio.sleep(0.06)  # 已离开防抖窗口并正在执行 slow_q

        # 处理期间，u2 连续发两条（间隔超过防抖，第一条已出队等群锁），同时 u1 又发了一张图
        bot._queue_group("group:1", {
            "message_id": "u2_first", "user_id": "u2",
            "message": [{"type": "text", "data": {"text": "第一句"}}],
        })
        await asyncio.sleep(0.05)  # u2_first 已出队在等群锁
        bot._queue_group("group:1", {
            "message_id": "u2_second", "user_id": "u2",
            "message": [{"type": "text", "data": {"text": "第二句"}}],
        })
        bot._queue_group("group:1", {
            "message_id": "u1_img", "user_id": "u1",
            "message": [{"type": "text", "data": {"text": "[图片]"}}],
        })

        await asyncio.sleep(0.35)
        assert cancelled == [], f"不应取消任何已出队任务：{cancelled}"
        assert finished[0] == "slow_q"
        assert set(finished) == {"slow_q", "u2_first", "u2_second", "u1_img"}

    asyncio.run(run())


