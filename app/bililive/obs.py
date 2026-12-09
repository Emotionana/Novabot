"""obs-websocket v5 的最小客户端：只用来同步字幕文本。

协议：Hello(op0) → Identify(op1，带 challenge 认证) → Identified(op2)
      → Request(op6) → RequestResponse(op7)

没有装 OBS 或没填地址时完全不动，失败也只记日志，不影响出声。
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import json
import logging

import websockets

log = logging.getLogger(__name__)

OP_HELLO = 0
OP_IDENTIFY = 1
OP_IDENTIFIED = 2
OP_REQUEST = 6
OP_REQUEST_RESPONSE = 7


def auth_string(password: str, salt: str, challenge: str) -> str:
    """obs-websocket v5 的认证串：sha256(sha256(pwd+salt) 的 base64 + challenge)。"""
    secret = base64.b64encode(
        hashlib.sha256(f"{password}{salt}".encode()).digest()
    ).decode("ascii")
    return base64.b64encode(
        hashlib.sha256(f"{secret}{challenge}".encode()).digest()
    ).decode("ascii")


class OBSClient:
    def __init__(self, url: str, password: str = "", source: str = ""):
        self.url = str(url or "").strip()
        self.password = str(password or "")
        self.source = str(source or "").strip()
        self.connected = False
        self.last_error = ""
        self.sent = 0
        self._ws = None
        self._task: asyncio.Task | None = None
        self._seq = 0
        self._closed = False

    # ---------- 连接 ----------

    async def connect(self) -> bool:
        if not self.url or not self.source:
            return False
        try:
            self._ws = await websockets.connect(self.url, max_size=None, open_timeout=5)
            await self._handshake()
            self.connected = True
            return True
        except Exception as e:  # noqa: BLE001
            self.last_error = str(e)[:200]
            log.info("连 OBS 失败（不影响直播）：%s", e)
            await self.close()
            return False

    async def _handshake(self) -> None:
        raw = await asyncio.wait_for(self._ws.recv(), timeout=5)
        hello = json.loads(raw)
        if hello.get("op") != OP_HELLO:
            raise RuntimeError("OBS 没有发 Hello")
        data = hello.get("d") or {}
        identify = {"rpcVersion": 1}
        auth = data.get("authentication") or {}
        if auth:
            identify["authentication"] = auth_string(
                self.password, auth.get("salt", ""), auth.get("challenge", "")
            )
        await self._ws.send(json.dumps({"op": OP_IDENTIFY, "d": identify}))
        raw = await asyncio.wait_for(self._ws.recv(), timeout=5)
        reply = json.loads(raw)
        if reply.get("op") != OP_IDENTIFIED:
            raise RuntimeError(f"OBS 认证失败：{str(reply)[:120]}")

    # ---------- 写字幕 ----------

    async def set_text(self, text: str) -> bool:
        if not self.connected or self._ws is None:
            return False
        self._seq += 1
        payload = {
            "op": OP_REQUEST,
            "d": {
                "requestType": "SetInputSettings",
                "requestId": str(self._seq),
                "requestData": {
                    "inputName": self.source,
                    "inputSettings": {"text": str(text or "")[:120]},
                    "overlay": True,
                },
            },
        }
        try:
            await asyncio.wait_for(self._ws.send(json.dumps(payload)), timeout=2)
            self.sent += 1
            return True
        except Exception as e:  # noqa: BLE001
            self.last_error = str(e)[:200]
            await self.close()
            return False

    async def close(self) -> None:
        ws, self._ws = self._ws, None
        self.connected = False
        if ws is not None:
            with contextlib.suppress(Exception):
                await ws.close()

    def status(self) -> dict:
        return {
            "configured": bool(self.url and self.source),
            "connected": bool(self.connected),
            "source": self.source,
            "sent": self.sent,
            "error": self.last_error,
        }
