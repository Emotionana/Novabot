from __future__ import annotations

import asyncio

from app.adapters.llm.base import Capabilities, Reply
from app.adapters.llm.router import BridgeRouter


class FakeAdapter:
    def __init__(self, name, replies):
        self.name = name
        self.replies = list(replies)
        self.calls = []

    async def chat(self, system="", messages=None, **kwargs):
        self.calls.append(kwargs)
        return self.replies.pop(0) if self.replies else Reply(text="ok")

    def capabilities(self):
        return Capabilities(tools=True)


def test_bridge_selection_and_dsh_session_compat():
    dsh = FakeAdapter("agent", [Reply(text="dsh")])
    trae = FakeAdapter("agent", [Reply(text="trae")])
    router = BridgeRouter({"dsh": dsh, "trae": trae}, default="dsh")

    reply = asyncio.run(router.chat(
        messages=[{"role": "user", "content": "hi"}],
        session_id="private:1", account_id="a",
    ))
    assert reply.text == "dsh"
    assert dsh.calls[0]["session_id"] == "private:1"

    reply = asyncio.run(router.chat(
        messages=[{"role": "user", "content": "hi"}],
        session_id="private:1", account_id="a", bridge_id="trae",
    ))
    assert reply.text == "trae"
    assert trae.calls[0]["session_id"] == "trae:private:1"


def test_bridge_failover_only_on_transport_error():
    dsh = FakeAdapter("agent", [Reply(error="connect timeout")])
    trae = FakeAdapter("agent", [Reply(text="fallback")])
    router = BridgeRouter({"dsh": dsh, "trae": trae}, default="dsh", failover=True)
    reply = asyncio.run(router.chat(
        messages=[{"role": "user", "content": "hi"}],
        session_id="private:1", account_id="a",
    ))
    assert reply.text == "fallback"

    dsh2 = FakeAdapter("agent", [Reply(error="模型拒绝回答")])
    trae2 = FakeAdapter("agent", [Reply(text="should-not")])
    router2 = BridgeRouter({"dsh": dsh2, "trae": trae2}, default="dsh", failover=True)
    reply2 = asyncio.run(router2.chat(
        messages=[{"role": "user", "content": "hi"}],
        session_id="private:1", account_id="a",
    ))
    assert reply2.error == "模型拒绝回答"
    assert trae2.calls == []
