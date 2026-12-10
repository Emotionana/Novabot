"""自然语言动作：权限拒绝、白名单、头像前置条件。"""

from __future__ import annotations

import asyncio
import time

from app.actions import ActionRouter
from app.models import ChatType, InboundMessage, MediaItem
from app.settings import Settings


def _msg(text, *, private=True, sender="10001", chat_id="private:10001", group=None):
    return InboundMessage(
        account_id="a1", chat_id=chat_id,
        chat_type=ChatType.PRIVATE if private else ChatType.GROUP,
        group_id=group, sender_qq=sender, text=text, event_at=time.time(),
    )


def test_whitelist_command_owner(db, settings):
    settings.set("security.owner_qq", "10001")
    router = ActionRouter(db, settings)
    r = asyncio.run(router.handle(_msg("把我加进白名单"), is_owner=True))
    assert r is not None and r.handled
    assert "10001" in (Settings(db).get("security.private_whitelist") or [])


def test_group_action_denied_for_default_tier(db, settings):
    settings.set("security.owner_qq", "10001")
    router = ActionRouter(db, settings)
    r = asyncio.run(router.handle(
        _msg("把本群加白名单", private=False, sender="20002", chat_id="group:9", group="9"),
        is_owner=False,
    ))
    assert r is not None
    assert r.defer is True
    assert r.text == ""


def test_avatar_without_connection_is_honest(db, settings):
    settings.set("security.owner_qq", "10001")
    router = ActionRouter(db, settings)
    m = _msg("把头像换成这张")
    m.media = [MediaItem(kind="image", url="https://example.com/a.png")]
    r = asyncio.run(router.handle(m, is_owner=True))
    assert r is not None
    assert "没连上" in r.text or "失败" in r.text


def test_questions_do_not_trigger_actions(db, settings):
    settings.set("security.owner_qq", "10001")
    router = ActionRouter(db, settings)
    for text in ("你叫什么名字", "白名单是什么", "你会翻唱吗", "禁言是什么意思"):
        assert asyncio.run(router.handle(_msg(text), is_owner=True)) is None, text


def test_local_audio_work_is_left_to_dsh(db, settings):
    settings.set("security.owner_qq", "10001")
    router = ActionRouter(db, settings)
    text = (
        "【米提亚角色全语音存档】https://b23.tv/VfOqq4G "
        "用这个作为素材，提取音频，然后降噪，再跑一个米提亚的RVC"
    )
    assert asyncio.run(router.handle(_msg(text), is_owner=True)) is None


class _IntentLLM:
    def __init__(self, answer):
        self.answer = answer

    async def chat(self, **kw):
        from app.adapters.llm.base import Reply
        return Reply(text=self.answer)


def test_bilibili_extract_is_model_gated(db, settings):
    settings.set("security.owner_qq", "10001")
    text = "帮我提取这个 B站视频的音频 https://b23.tv/abc"
    chat_router = ActionRouter(db, settings, llm=_IntentLLM("CHAT"))
    assert asyncio.run(chat_router.handle(_msg(text), is_owner=True)) is None

    action_router = ActionRouter(db, settings, llm=_IntentLLM("ACTION"))
    async def fake_bili(msg, is_owner, text):
        from app.actions import ActionReply
        return ActionReply("开始提取")
    action_router._bili_audio = fake_bili
    result = asyncio.run(action_router.handle(_msg(text), is_owner=True))
    assert result is not None and result.handled


def test_song_command_phrases_are_model_gated(db, settings):
    settings.set("security.owner_qq", "10001")
    action_router = ActionRouter(db, settings, llm=_IntentLLM("ACTION"))
    async def fake_song(msg, is_owner, text):
        from app.actions import ActionReply
        return ActionReply("开始翻唱")
    action_router._song = fake_song
    for text in ("来一首起风了", "唱起风了", "唱一首起风了"):
        r = asyncio.run(action_router.handle(_msg(text), is_owner=True))
        assert r is not None and r.handled, text

    chat_router = ActionRouter(db, settings, llm=_IntentLLM("CHAT"))
    assert asyncio.run(chat_router.handle(_msg("你唱歌好听吗"), is_owner=True)) is None


def test_snowluma_query_permission(db, settings):
    import asyncio
    from types import SimpleNamespace

    from app.actions import ActionRouter
    from app.models import ChatType, InboundMessage

    class Client:
        connected = True
        async def call(self, action, params, **kw):
            return {"data": {"online": True, "good": True, "time": 123, "version": "test"}}

    gateway = SimpleNamespace(accounts={"a": SimpleNamespace(client=Client())})
    settings.set("security.owner_qq", "10001")
    router = ActionRouter(db, settings, gateway=gateway)
    owner = InboundMessage(account_id="a", chat_id="private:10001", chat_type=ChatType.PRIVATE, sender_qq="10001")
    other = InboundMessage(account_id="a", chat_id="private:20002", chat_type=ChatType.PRIVATE, sender_qq="20002")
    ok = asyncio.run(router._snowluma_status(owner, True))
    denied = asyncio.run(router._snowluma_status(other, False))
    assert "在线" in ok.text
    assert denied is None


def test_action_router_uses_settings_account_id(db):
    from types import SimpleNamespace

    from app.settings import Settings

    settings = Settings(db, account_id="a1")
    client = SimpleNamespace(connected=True)
    gateway = SimpleNamespace(get=lambda account_id: SimpleNamespace(client=client) if account_id == "a1" else None)
    router = ActionRouter(db, settings, gateway=gateway)
    assert router.account_id == "a1"
    assert router._client() is client


def test_filename_rename_is_not_bot_profile_rename(db, settings):
    settings.set("security.owner_qq", "10001")
    router = ActionRouter(db, settings)
    assert asyncio.run(router.handle(_msg("名字改成《恶作剧》-哥伦比娅"), is_owner=True)) is None
    assert asyncio.run(router.handle(_msg("以后你叫小若"), is_owner=True)) is not None


def test_profile_rename_is_model_gated(db, settings):
    settings.set("security.owner_qq", "10001")
    chat_router = ActionRouter(db, settings, llm=_IntentLLM("CHAT"))
    assert asyncio.run(chat_router.handle(_msg("以后你叫小若"), is_owner=True)) is None
    action_router = ActionRouter(db, settings, llm=_IntentLLM("ACTION"))
    r = asyncio.run(action_router.handle(_msg("以后你叫小若"), is_owner=True))
    assert r is not None and r.handled


def test_natural_sticker_save_intent(settings):
    router = ActionRouter(settings.db, settings, llm=_IntentLLM("ADD"))
    assert asyncio.run(router._sticker_manage_action("娅娅，这个表情拿去用，叫摇一摇", has_media=True)) == "ADD"
    assert asyncio.run(router._sticker_manage_action("把这张表情添加到表情库，叫摇一摇", has_media=True)) == "ADD"
    chat = ActionRouter(settings.db, settings, llm=_IntentLLM("CHAT"))
    assert asyncio.run(chat._sticker_manage_action("这个表情是什么", has_media=False)) == "CHAT"


def test_media_caption_and_normal_image_do_not_call_sticker_intent(db, settings):
    """视觉识别描述里的“表情”二字和普通发图聊天，都不应触发额外表情库意图 LLM 调用。"""
    calls = {"n": 0}

    class CountingLLM:
        async def chat(self, **kw):
            calls["n"] += 1
            from app.adapters.llm.base import Reply
            return Reply(text="CHAT")

    settings.set("security.owner_qq", "10001")
    router = ActionRouter(db, settings, llm=CountingLLM())

    polluted = _msg(
        "小若，中国这波寒潮到哪了\n【图片】人物的表情和动作各异，表情显得有些惊讶或困惑。",
        private=False, chat_id="group:999001", group="999001",
    )
    assert asyncio.run(router.handle(polluted, is_owner=True)) is None
    assert calls["n"] == 0

    normal_img = _msg("[图片] 你看这只猫好可爱")
    normal_img.media = [MediaItem(kind="image", url="https://example.com/cat.png")]
    assert asyncio.run(router.handle(normal_img, is_owner=True)) is None
    assert calls["n"] == 0

    explicit_save = _msg("[图片] 拿去用")
    explicit_save.media = [MediaItem(kind="image", url="https://example.com/s.png")]
    assert asyncio.run(router.handle(explicit_save, is_owner=True)) is None
    assert calls["n"] == 1

