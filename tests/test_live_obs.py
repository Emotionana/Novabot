"""OBS 字幕客户端：认证串、握手、写字幕。"""

from __future__ import annotations

import asyncio
import base64
import json

import pytest
from websockets.asyncio.server import serve

from app.bililive.obs import OBSClient, auth_string


def test_auth_string_shape():
    value = auth_string("pw", "salt", "challenge")
    assert base64.b64decode(value)
    assert len(base64.b64decode(value)) == 32
    assert value != auth_string("pw", "salt2", "challenge")
    assert value == auth_string("pw", "salt", "challenge")


def test_client_requires_config():
    client = OBSClient("", "", "")
    assert asyncio.run(client.connect()) is False
    assert client.connected is False


@pytest.mark.asyncio
async def test_handshake_and_set_text():
    received: list[dict] = []
    salt, challenge = "salt-1", "challenge-1"

    async def handler(ws):
        await ws.send(json.dumps({
            "op": 0,
            "d": {"rpcVersion": 1,
                  "authentication": {"challenge": challenge, "salt": salt}},
        }))
        raw = await ws.recv()
        identify = json.loads(raw)
        received.append(identify)
        assert identify["op"] == 1
        assert identify["d"]["authentication"] == auth_string("pw", salt, challenge)
        await ws.send(json.dumps({"op": 2, "d": {}}))
        raw = await ws.recv()
        received.append(json.loads(raw))
        await ws.send(json.dumps({"op": 7, "d": {"requestStatus": {"result": True}}}))
        await asyncio.sleep(0.2)

    async with serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        client = OBSClient(f"ws://127.0.0.1:{port}", "pw", "字幕")
        assert await client.connect() is True
        assert await client.set_text("你好呀") is True
        await asyncio.sleep(0.1)
        await client.close()

    request = received[1]
    assert request["op"] == 6
    assert request["d"]["requestType"] == "SetInputSettings"
    data = request["d"]["requestData"]
    assert data["inputName"] == "字幕"
    assert data["inputSettings"]["text"] == "你好呀"


@pytest.mark.asyncio
async def test_connect_fails_when_server_closes():
    async def handler(ws):
        await ws.send(json.dumps({
            "op": 0, "d": {"rpcVersion": 1,
                           "authentication": {"challenge": "c", "salt": "s"}},
        }))
        await ws.recv()
        await ws.close()

    async with serve(handler, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        client = OBSClient(f"ws://127.0.0.1:{port}", "pw", "字幕")
        assert await client.connect() is False
        assert client.connected is False
        assert client.last_error
