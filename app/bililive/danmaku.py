"""B 站直播弹幕长连。

协议（弱网下要知道的都在这里）：
    16 字节头：packet_len(4) + header_len(2) + ver(2) + op(4) + seq(4)，大端
    op: 2 心跳 / 3 心跳回复(人气) / 5 消息 / 7 认证 / 8 认证回复
    ver: 0/1 明文 json；2 zlib 多包；3 brotli 多包

默认用 `protover=2`（zlib，标准库就能解，不引新依赖）。
装了 brotli 也可以，但没必要为一条弹幕多一个包。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import random
import struct
import time
import zlib

import websockets

log = logging.getLogger(__name__)

HEADER = struct.Struct(">IHHII")
HEADER_LEN = 16

OP_HEARTBEAT = 2
OP_HEARTBEAT_REPLY = 3
OP_MESSAGE = 5
OP_AUTH = 7
OP_AUTH_REPLY = 8

HEARTBEAT_SEC = 30
RECV_TIMEOUT = 90
CMD_KINDS = {
    "DANMU_MSG": "danmaku",
    "SEND_GIFT": "gift",
    "SUPER_CHAT_MESSAGE": "sc",
    "INTERACT_WORD": "enter",
    "GUARD_BUY": "guard",
}


# ---------------------------------------------------------------------------
# 打包 / 拆包
# ---------------------------------------------------------------------------


def pack(op: int, body: bytes | str = b"", ver: int = 1, seq: int = 1) -> bytes:
    if isinstance(body, str):
        body = body.encode("utf-8")
    return HEADER.pack(HEADER_LEN + len(body), HEADER_LEN, ver, op, seq) + body


def unpack(buf: bytes) -> tuple[list[tuple[int, int, bytes]], bytes]:
    """拆出完整包，返回 ([(ver, op, body)], 剩余字节)。半包留给下一次。"""
    out: list[tuple[int, int, bytes]] = []
    offset = 0
    total = len(buf)
    while total - offset >= HEADER_LEN:
        packet_len, header_len, ver, op, _seq = HEADER.unpack_from(buf, offset)
        if header_len < HEADER_LEN or packet_len < header_len:
            break
        if total - offset < packet_len:
            break
        out.append((ver, op, buf[offset + header_len:offset + packet_len]))
        offset += packet_len
    return out, buf[offset:]


def _decompress(ver: int, body: bytes) -> bytes:
    if ver == 2:
        try:
            return zlib.decompress(body)
        except zlib.error:
            return b""
    if ver == 3:
        try:
            import brotli  # type: ignore

            return brotli.decompress(body)
        except Exception:  # noqa: BLE001
            return b""
    return body


def iter_packets(raw: bytes) -> list[tuple[int, int, bytes]]:
    """把可能嵌套（压缩后再套包）的数据拆平。"""
    packets, rest = unpack(raw)
    out: list[tuple[int, int, bytes]] = []
    for ver, op, body in packets:
        if ver in (2, 3):
            inner = _decompress(ver, body)
            if inner:
                out.extend(iter_packets(inner))
        else:
            out.append((ver, op, body))
    return out


# ---------------------------------------------------------------------------
# 消息解析
# ---------------------------------------------------------------------------


def parse_cmd(payload: dict) -> dict | None:
    """把一个 cmd 归一成事件；不认识的返回 None。"""
    cmd = str(payload.get("cmd") or "")
    base = cmd.split(":", 1)[0]
    kind = CMD_KINDS.get(base)
    if kind is None:
        return None
    data = payload.get("data") or {}

    if kind == "danmaku":
        info = payload.get("info") or []
        user = info[2] if len(info) > 2 and isinstance(info[2], list) else []
        return {
            "kind": "danmaku",
            "uid": str(user[0]) if user else "",
            "uname": str(user[1]) if len(user) > 1 else "",
            "text": str(info[1]) if len(info) > 1 else "",
            "price": 0,
        }
    if kind == "gift":
        num = int(data.get("num") or 1)
        price = int(data.get("price") or 0) * num
        return {
            "kind": "gift",
            "uid": str(data.get("uid") or ""),
            "uname": str(data.get("uname") or ""),
            "text": f"{data.get('giftName') or '礼物'}×{num}",
            "price": price,
        }
    if kind == "sc":
        user = data.get("user_info") or {}
        return {
            "kind": "sc",
            "uid": str(data.get("uid") or ""),
            "uname": str(user.get("uname") or ""),
            "text": str(data.get("message") or ""),
            "price": int(data.get("price") or 0),
        }
    if kind == "guard":
        return {
            "kind": "guard",
            "uid": str(data.get("uid") or ""),
            "uname": str(data.get("username") or ""),
            "text": f"上舰 {data.get('gift_name') or ''}".strip(),
            "price": int(data.get("price") or 0),
        }
    # interact word
    msg_type = int(data.get("msg_type") or 1)
    return {
        "kind": {2: "follow", 3: "share"}.get(msg_type, "enter"),
        "uid": str(data.get("uid") or ""),
        "uname": str(data.get("uname") or ""),
        "text": "",
        "price": 0,
    }


def parse_raw(raw: bytes) -> list[dict]:
    """整包数据 → 事件列表（含心跳人气、认证结果）。"""
    out: list[dict] = []
    for _ver, op, body in iter_packets(raw):
        if op == OP_HEARTBEAT_REPLY:
            online = int.from_bytes(body[:4], "big") if len(body) >= 4 else 0
            out.append({"kind": "online", "online": online})
            continue
        if op == OP_AUTH_REPLY:
            try:
                code = int((json.loads(body.decode("utf-8", "ignore")) or {}).get("code", 0))
            except Exception:  # noqa: BLE001
                code = -1
            out.append({"kind": "auth", "code": code})
            continue
        if op != OP_MESSAGE:
            continue
        try:
            payload = json.loads(body.decode("utf-8", "ignore"))
        except Exception:  # noqa: BLE001
            continue
        if not isinstance(payload, dict):
            continue
        event = parse_cmd(payload)
        if event is not None:
            out.append(event)
    return out


# ---------------------------------------------------------------------------
# 客户端
# ---------------------------------------------------------------------------


class DanmakuClient:
    """一个直播间一条长连。断线自动重连，token 每次重连都重新取。"""

    def __init__(self, room_id: str, fetch, on_event, *, uid: str = "", buvid: str = ""):
        self.room_id = str(room_id)
        self.fetch = fetch
        self.on_event = on_event
        self.uid = str(uid or "")
        self.buvid = str(buvid or "")
        self._stop = asyncio.Event()
        self.connected = False
        self.auth_ok = False
        self.last_event_at = 0.0
        self.errors = 0
        self._task: asyncio.Task | None = None

    def start(self) -> None:
        if self._task is None or self._task.done():
            self._task = asyncio.create_task(self._run(), name=f"live-danmaku-{self.room_id}")

    async def stop(self) -> None:
        self._stop.set()
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self.connected = False

    async def _run(self) -> None:
        backoff = 1.0
        while not self._stop.is_set():
            try:
                await self._run_once()
                backoff = 1.0
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                self.errors += 1
                log.warning("直播弹幕断开（%s）：%s", self.room_id, e)
            self.connected = False
            if self._stop.is_set():
                break
            wait = min(30.0, backoff) * random.uniform(0.8, 1.2)
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._stop.wait(), timeout=wait)
            backoff = min(30.0, backoff * 2)

    async def _run_once(self) -> None:
        info = await self.fetch()
        token = str(info.get("token") or "")
        hosts = info.get("hosts") or []
        if not token or not hosts:
            raise RuntimeError("拿不到弹幕 token（可能需要重新登录）")
        host = hosts[0]
        raw_host = str(host.get("host") or "")
        if raw_host.startswith("ws"):
            url = raw_host.rstrip("/") + "/sub"
        else:
            url = f"wss://{raw_host}:{host.get('wss_port') or 443}/sub"

        async with websockets.connect(url, max_size=None, ping_interval=None) as ws:
            await ws.send(pack(OP_AUTH, json.dumps({
                "uid": int(self.uid) if self.uid.isdigit() else 0,
                "roomid": int(self.room_id),
                "protover": 2,
                "buvid": self.buvid,
                "platform": "web",
                "type": 2,
                "key": token,
            }, ensure_ascii=False)))
            self.connected = True
            self.auth_ok = False
            beat = asyncio.create_task(self._heartbeat(ws), name="live-heartbeat")
            try:
                while not self._stop.is_set():
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=RECV_TIMEOUT)
                    except TimeoutError:
                        raise RuntimeError("90 秒没收到任何包") from None
                    if isinstance(raw, str):
                        raw = raw.encode()
                    for event in parse_raw(raw):
                        kind = event.get("kind")
                        if kind == "auth":
                            self.auth_ok = int(event.get("code") or 0) == 0
                            if not self.auth_ok:
                                raise RuntimeError(f"弹幕认证失败（code={event.get('code')}）")
                            continue
                        if kind == "online":
                            continue
                        self.last_event_at = time.time()
                        try:
                            await self.on_event(event)
                        except Exception as e:  # noqa: BLE001
                            log.debug("处理弹幕事件失败：%s", e)
            finally:
                beat.cancel()
                with contextlib.suppress(asyncio.CancelledError, Exception):
                    await beat

    async def _heartbeat(self, ws) -> None:
        try:
            while not self._stop.is_set():
                await ws.send(pack(OP_HEARTBEAT, b""))
                await asyncio.sleep(HEARTBEAT_SEC)
        except asyncio.CancelledError:
            raise
        except Exception as e:  # noqa: BLE001
            log.debug("弹幕心跳断了：%s", e)
