"""拉群/推荐联系人确认与白名单同步。"""

from __future__ import annotations

import asyncio

from app.access_service import AccessService
from app.models import ChatType, InboundMessage
from app.permissions import PermissionService
from app.settings import Settings


class FakeClient:
    def __init__(self):
        self.calls = []

    async def call(self, action, params):
        self.calls.append((action, params))
        return {"ok": True}


class FakeLLM:
    async def chat(self, system="", messages=None, **kw):
        from app.adapters.llm.base import Reply

        if "只回答 YES" in system:
            return Reply(text="YES")
        return Reply(text="要同意吗？")


class FakePipeline:
    def __init__(self, db, settings, llm):
        self.permissions = PermissionService(db, settings)
        self.llm = llm


class FakeRT:
    def __init__(self, db, settings, llm):
        self.id = "a1"
        self.client = FakeClient()
        self.pipeline = FakePipeline(db, settings, llm)


class FakeManager:
    def __init__(self, db, settings):
        self.settings = settings
        self.accounts = {}
        self.sent = []

    async def send_to_chat(self, acc_id, chat_id, text):
        self.sent.append((chat_id, text))
        return True


def _msg(text, chat_id="private:10001", sender="10001"):
    return InboundMessage(
        account_id="a1", chat_id=chat_id,
        chat_type=ChatType.PRIVATE if chat_id.startswith("private:") else ChatType.GROUP,
        sender_qq=sender, text=text,
    )


def test_invite_question_then_yes_adds_whitelist(db, settings):
    settings.set("security.owner_qq", "10001")
    manager = FakeManager(db, settings)
    rt = FakeRT(db, settings, FakeLLM())
    manager.accounts["a1"] = rt
    svc = AccessService(manager)

    async def run():
        await svc.handle_event("a1", {
            "post_type": "request", "request_type": "group",
            "group_id": "12345", "user_id": "10001", "flag": "f1",
        })
        assert manager.sent and manager.sent[0][0] == "private:10001"
        assert await svc.handle_message("a1", rt, _msg("好")) is True
        assert rt.client.calls == [("set_group_add_request", {
            "flag": "f1", "sub_type": "invite", "approve": True,
        })]
        assert "12345" in (Settings(db, account_id="a1").get("security.group_whitelist") or [])

    asyncio.run(run())


def test_group_leave_removes_whitelist(db, settings):
    settings.set("security.owner_qq", "10001")
    manager = FakeManager(db, settings)
    rt = FakeRT(db, settings, FakeLLM())
    manager.accounts["a1"] = rt
    Settings(db, account_id="a1").set("security.group_whitelist", ["12345"])
    svc = AccessService(manager)

    asyncio.run(svc.handle_event("a1", {
        "post_type": "notice", "notice_type": "group_decrease",
        "self_id": "99999", "user_id": "99999", "group_id": "12345",
    }))
    assert "12345" not in (Settings(db, account_id="a1").get("security.group_whitelist") or [])


def test_group_join_does_not_send_into_new_group(db, settings):
    settings.set("security.owner_qq", "10001")
    manager = FakeManager(db, settings)
    rt = FakeRT(db, settings, FakeLLM())
    manager.accounts["a1"] = rt
    svc = AccessService(manager)

    asyncio.run(svc.handle_event("a1", {
        "post_type": "notice", "notice_type": "group_increase",
        "self_id": "99999", "user_id": "99999",
        "operator_id": "10001", "group_id": "54321",
    }))
    assert manager.sent and manager.sent[0][0] == "private:10001"
    assert "已加入" in manager.sent[0][1]
    assert "54321" in (Settings(db, account_id="a1").get("security.group_whitelist") or [])
    assert db.scalar("SELECT COUNT(*) FROM access_requests") == 0


def test_unauthorized_group_join_leaves_and_tells_owner(db, settings):
    settings.set("security.owner_qq", "10001")
    manager = FakeManager(db, settings)
    rt = FakeRT(db, settings, FakeLLM())
    manager.accounts["a1"] = rt
    svc = AccessService(manager)

    asyncio.run(svc.handle_event("a1", {
        "post_type": "notice", "notice_type": "group_increase",
        "self_id": "99999", "user_id": "99999",
        "operator_id": "20002", "group_id": "54321",
    }))
    assert ("set_group_leave", {"group_id": 54321}) in rt.client.calls
    assert manager.sent and manager.sent[0][0] == "private:10001"
    assert "没有邀请权限" in manager.sent[0][1]
    assert "54321" not in (Settings(db, account_id="a1").get("security.group_whitelist") or [])


def test_private_leave_by_group_id_requires_confirmation(db, settings):
    settings.set("security.owner_qq", "10001")
    manager = FakeManager(db, settings)
    rt = FakeRT(db, settings, FakeLLM())
    manager.accounts["a1"] = rt
    Settings(db, account_id="a1").set("security.group_whitelist", ["1121989750"])
    svc = AccessService(manager)

    async def run():
        assert await svc.handle_message("a1", rt, _msg("退出群 1121989750")) is True
        assert manager.sent and manager.sent[0][0] == "private:10001"
        assert await svc.handle_message("a1", rt, _msg("好")) is True
        assert ("set_group_leave", {"group_id": 1121989750}) in rt.client.calls
        assert "1121989750" not in (Settings(db, account_id="a1").get("security.group_whitelist") or [])

    asyncio.run(run())


def test_private_leave_denied_for_non_owner(db, settings):
    settings.set("security.owner_qq", "10001")
    manager = FakeManager(db, settings)
    rt = FakeRT(db, settings, FakeLLM())
    manager.accounts["a1"] = rt
    svc = AccessService(manager)

    async def run():
        assert await svc.handle_message("a1", rt, _msg("退出群 1121989750", sender="20002")) is False
        assert not manager.sent

    asyncio.run(run())
