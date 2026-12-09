"""社交反射：隐藏标记、权限和目标校验。"""

from __future__ import annotations

import asyncio
import time

from app.core.pipeline import Pipeline
from app.models import ChatType, InboundMessage
from app.social import BehaviorGate, extract_social_marker


def _msg(**kw):
    data = {
        "account_id": "a", "chat_id": "group:1", "chat_type": ChatType.GROUP,
        "group_id": "1", "sender_qq": "20002", "text": "普通消息", "message_id": "42",
        "event_at": time.time(),
    }
    data.update(kw)
    return InboundMessage(**data)


def test_social_marker_is_stripped_and_parsed():
    clean, data = extract_social_marker('正文\n<!--social {"react":"candy","poke":true}-->')
    assert clean == "正文"
    assert data["react"] == "candy"
    assert data["poke"] is True


def test_social_gate_allows_emoji_and_cooldown(settings):
    settings.set("behavior.enabled", True)
    settings.set("behavior.emojis", ["qq_eat_candy"])
    gate = BehaviorGate(settings)
    assert gate.allowed() == ["qq_eat_candy"]
    assert gate.emoji_id("qq_eat_candy") == "324"
    assert gate.emoji_id("lollipop") == "147"
    settings.set("behavior.emoji_hints", '{"qq_smile": "自定义含义"}')
    assert gate.hint("qq_smile") == "自定义含义"
    assert gate.can_react(chat_id="group:1", sender="2", force=True) is True
    gate.commit("react", "group:1", "2")
    assert gate.can_react(chat_id="group:1", sender="2", force=True) is False


def test_social_marker_creates_reaction(settings):
    settings.set("behavior.enabled", True)
    settings.set("behavior.emojis", ["qq_eat_candy"])
    settings.set("behavior.react_cooldown_sec", 0)
    pipe = Pipeline(settings=settings, memory=None, llm=None, owner_qq="10001")
    actions = pipe._social_actions(_msg(), {"react": "qq_eat_candy"}, is_owner=True)
    assert len(actions) == 1
    assert actions[0].kind == "react"
    assert actions[0].emoji_id == "324"
    assert actions[0].message_id == "42"


def test_explicit_social_ignores_member_permission(settings):
    settings.set("behavior.enabled", True)
    settings.set("behavior.emojis", ["qq_eat_candy"])
    settings.set("behavior.react_cooldown_sec", 0)
    pipe = Pipeline(settings=settings, memory=None, llm=None, owner_qq="10001")
    actions = pipe._social_actions(_msg(text="给我贴个糖"), {"react": "qq_eat_candy"}, is_owner=False)
    assert len(actions) == 1 and actions[0].kind == "react"


def test_poke_stranger_toggle(settings):
    settings.set("behavior.enabled", True)
    settings.set("behavior.poke_back_rate", 100)
    settings.set("behavior.poke_cooldown_sec", 0)
    pipe = Pipeline(settings=settings, memory=None, llm=None, owner_qq="10001")
    settings.set("behavior.poke_stranger", False)
    owner = pipe._social_actions(_msg(sender_qq="10001", poke=True), {}, is_owner=True)
    stranger = pipe._social_actions(_msg(sender_qq="20002", poke=True), {}, is_owner=False)
    assert any(a.kind == "poke" for a in owner)
    assert not any(a.kind == "poke" for a in stranger)
    settings.set("behavior.poke_stranger", True)
    stranger2 = pipe._social_actions(_msg(sender_qq="20003", poke=True), {}, is_owner=False)
    assert any(a.kind == "poke" for a in stranger2)


def test_onebot_social_action_payloads():
    from app.gateway.onebot import OneBotClient, OneBotConfig

    client = OneBotClient(OneBotConfig(bot_qq="1", url="ws://test"))
    calls = []

    async def fake_call(action, params, **kw):
        calls.append((action, params))
        return {"ok": True}

    client.call = fake_call
    asyncio.run(client.send_poke("20002", "100"))
    asyncio.run(client.send_poke("20002"))
    asyncio.run(client.set_message_reaction("42", "127852"))
    assert calls[0] == ("group_poke", {"group_id": 100, "user_id": 20002})
    assert calls[1] == ("friend_poke", {"user_id": 20002})
    assert calls[2] == ("set_msg_emoji_like", {"message_id": 42, "emoji_id": "127852", "set": True})


def test_manager_sends_social_actions(settings):
    from types import SimpleNamespace

    from app.gateway.manager import AccountRuntime, GatewayManager
    from app.models import OutboundMessage
    from app.social import SocialAction

    class Client:
        connected = True
        def __init__(self):
            self.pokes = []
            self.reactions = []
        async def send(self, ob):
            return {"message_id": 1}
        async def send_poke(self, user_id, group_id=""):
            self.pokes.append((user_id, group_id))
        async def set_message_reaction(self, message_id, emoji_id):
            self.reactions.append((message_id, emoji_id))

    client = Client()
    rt = AccountRuntime(id="a")
    rt.client = client
    gw = GatewayManager(settings)
    result = SimpleNamespace(
        messages=[OutboundMessage(chat_id="group:100", text="hi")],
        social=[
            SocialAction(account_id="a", chat_id="group:100", kind="poke", target_qq="20002"),
            SocialAction(account_id="a", chat_id="group:100", kind="react", message_id="42", emoji_id="127852"),
        ],
    )
    asyncio.run(gw._send_result(rt, result, "group:100"))
    assert client.pokes == [("20002", "100")]
    assert client.reactions == [("42", "127852")]


def test_no_reaction_without_model_choice(settings):
    settings.set("behavior.enabled", True)
    settings.set("behavior.emojis", ["qq_eat_candy"])
    pipe = Pipeline(settings=settings, memory=None, llm=None, owner_qq="10001")
    assert pipe._social_actions(_msg(), {}, is_owner=True) == []


def test_social_marker_uses_quoted_message(settings):
    settings.set("behavior.enabled", True)
    settings.set("behavior.emojis", ["candy", "bolt"])
    settings.set("behavior.react_cooldown_sec", 0)
    pipe = Pipeline(settings=settings, memory=None, llm=None, owner_qq="10001")
    msg = _msg(text="若娜瓦，给这条消息贴个糖", reply_message_id="777")
    actions = pipe._social_actions(msg, {"react": "candy"}, is_owner=True)
    assert len(actions) == 1
    assert actions[0].kind == "react"
    assert actions[0].message_id == "777"
    assert actions[0].emoji_id == "127852"


def test_explicit_reaction_ignores_probability(settings):
    settings.set("behavior.enabled", True)
    settings.set("behavior.emojis", ["candy"])
    settings.set("behavior.react_cooldown_sec", 0)
    pipe = Pipeline(settings=settings, memory=None, llm=None, owner_qq="10001")
    actions = pipe._social_actions(_msg(), {"react": "candy"}, is_owner=True)
    assert len(actions) == 1 and actions[0].kind == "react"


def test_malformed_social_marker_is_still_stripped():
    clean, data = extract_social_marker('正文\n<!--social {"react":"candy"}>')
    assert clean == "正文"
    assert data["react"] == "candy"


def test_react_offer_probability(settings):
    settings.set("behavior.enabled", True)
    settings.set("behavior.react_enabled", True)
    settings.set("behavior.react_reply_rate", 0)
    pipe = Pipeline(settings=settings, memory=None, llm=None, owner_qq="10001")
    assert pipe._react_offer(_msg()) is False
    settings.set("behavior.react_reply_rate", 100)
    assert pipe._react_offer(_msg()) is True
    assert pipe._react_offer(_msg(chat_id="group:1")) is True


def test_social_actions_require_offer(settings):
    settings.set("behavior.enabled", True)
    settings.set("behavior.emojis", ["candy"])
    settings.set("behavior.react_cooldown_sec", 0)
    pipe = Pipeline(settings=settings, memory=None, llm=None, owner_qq="10001")
    assert pipe._social_actions(_msg(), {"react": "candy"}, is_owner=True, react_offer=False) == []


def test_xml_style_social_tag_is_parsed_and_stripped():
    text = '正文\n\n<social emotion="joy" valence="0.85" arousal="0.55" confidence="0.9">'
    clean, data = extract_social_marker(text)
    assert clean == "正文"
    assert data["emotion"] == "joy"
    assert data["valence"] == "0.85"


def test_clean_reply_text_strips_social_tag():
    from app.core.pipeline import clean_reply_text

    assert "<social" not in clean_reply_text("正文\n<social emotion=\"joy\">").lower()


def test_attribute_style_social_comment_is_parsed_and_stripped():
    text = '正文\n<!--social emotion="surprise" valence="0.3" arousal="0.7" confidence="0.75"-->'
    clean, data = extract_social_marker(text)
    assert clean == "正文"
    assert data["emotion"] == "surprise"
    assert data["valence"] == "0.3"


def test_clean_reply_text_strips_thought_and_attribute_comment():
    from app.core.pipeline import clean_reply_text

    raw = '正文<thought>内部推理</thought>\n<!--social emotion="joy"-->'
    assert clean_reply_text(raw) == "正文"


def test_clean_reply_text_strips_code_fence():
    from app.core.pipeline import clean_reply_text

    assert clean_reply_text("正文\n```json\n{\"emotion\": \"joy\"}\n```") == "正文"


def test_clean_reply_text_strips_inline_code():
    from app.core.pipeline import clean_reply_text

    assert "recall" not in clean_reply_text("正文 `recall` 结束")


def test_clean_reply_text_strips_generic_comment_and_internal_json():
    from app.core.pipeline import clean_reply_text

    assert clean_reply_text("正文<!-- 内部注释 -->") == "正文"
    assert clean_reply_text('正文\n{"facts":[],"gist":"内部"}') == "正文"
