"""弹幕客户端：连本地假服务器，验证认证、收包、断线重连。"""

from __future__ import annotations

import asyncio
import json

import pytest
from websockets.asyncio.server import serve

from app.bililive import danmaku as D  # noqa: N812
from app.bililive.danmaku import DanmakuClient


def _danmu(text: str) -> bytes:
    payload = {"cmd": "DANMU_MSG", "info": [[], text, [1, "观众"]]}
    return D.pack(D.OP_MESSAGE, json.dumps(payload).encode())


@pytest.mark.asyncio
async def test_client_auths_and_receives():
    events: list[dict] = []
    auth_seen: list[dict] = []
    closed = asyncio.Event()

    async def handler(ws):
        raw = await ws.recv()
        packets, _ = D.unpack(raw)
        assert packets and packets[0][1] == D.OP_AUTH
        auth_seen.append(json.loads(packets[0][2]))
        await ws.send(D.pack(D.OP_AUTH_REPLY, json.dumps({"code": 0}).encode()))
        await ws.send(_danmu("第一条"))
        await asyncio.sleep(0.3)
        closed.set()

    async with serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]

        async def fetch():
            return {"token": "t", "hosts": [{"host": f"ws://127.0.0.1:{port}", "wss_port": port}]}

        async def on_event(ev):
            events.append(ev)

        client = DanmakuClient("123", fetch, on_event, uid="99", buvid="b3")
        client.start()
        try:
            for _ in range(100):
                if events:
                    break
                await asyncio.sleep(0.05)
            assert events and events[0]["text"] == "第一条"
            assert client.auth_ok is True
            assert auth_seen[0]["roomid"] == 123
            assert auth_seen[0]["uid"] == 99
            assert auth_seen[0]["protover"] == 2
        finally:
            await client.stop()
            await closed.wait()


@pytest.mark.asyncio
async def test_client_reconnects_after_drop():
    """第一次连上就关掉，客户端应该自动重连并继续收。"""

    events: list[dict] = []
    connects = 0

    async def handler(ws):
        nonlocal connects
        connects += 1
        raw = await ws.recv()
        packets, _ = D.unpack(raw)
        await ws.send(D.pack(D.OP_AUTH_REPLY, json.dumps({"code": 0}).encode()))
        if connects == 1:
            await ws.close()
            return
        await ws.send(_danmu("重连后"))
        await asyncio.sleep(0.5)

    async with serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]

        async def fetch():
            return {"token": "t", "hosts": [{"host": f"ws://127.0.0.1:{port}", "wss_port": port}]}

        async def on_event(ev):
            events.append(ev)

        client = DanmakuClient("1", fetch, on_event)
        client.start()
        try:
            for _ in range(200):
                if events:
                    break
                await asyncio.sleep(0.05)
            assert events and events[0]["text"] == "重连后"
            assert connects >= 2
        finally:
            await client.stop()


@pytest.mark.asyncio
async def test_client_stops():
    async def handler(ws):
        await ws.recv()
        await ws.send(D.pack(D.OP_AUTH_REPLY, json.dumps({"code": 0}).encode()))
        await asyncio.sleep(5)

    async with serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]

        async def fetch():
            return {"token": "t", "hosts": [{"host": f"ws://127.0.0.1:{port}", "wss_port": port}]}

        async def on_event(ev):
            pass

        client = DanmakuClient("1", fetch, on_event)
        client.start()
        await asyncio.sleep(0.5)
        await client.stop()
        assert client._task is None
