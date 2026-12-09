"""多桥接路由：DSH / TRAE / OpenAI 兼容端点。"""

from __future__ import annotations

import contextlib
import logging

from .base import BaseAdapter, Capabilities, Reply

log = logging.getLogger(__name__)


def _transport_error(reply: Reply) -> bool:
    text = str(getattr(reply, "error", "") or "").lower()
    if not text:
        return False
    needles = (
        "timeout", "timed out", "超时", "connect", "connection", "refused",
        "没连上", "http 500", "http 502", "http 503", "http 504",
    )
    return any(x in text for x in needles)


class BridgeRouter(BaseAdapter):
    """按请求选择桥接；只在传输失败时切换，不按回答内容切换。"""

    name = "bridge_router"

    def __init__(self, bridges: dict, *, default: str = "dsh", failover: bool = True):
        self.bridges = {k: v for k, v in bridges.items() if v is not None}
        self.default = default if default in self.bridges else (next(iter(self.bridges), ""))
        self.failover = bool(failover)

    def _order(self, bridge_id: str = "") -> list[str]:
        first = bridge_id if bridge_id in self.bridges else self.default
        rest = [k for k in self.bridges if k != first]
        return ([first] if first else []) + (rest if self.failover else [])

    async def chat(self, system: str = "", messages=None, **kwargs):
        requested = str(kwargs.pop("bridge_id", "") or "")
        order = self._order(requested)
        if not order:
            return Reply(error="没有可用的桥接平台")
        last: Reply | None = None
        for idx, bid in enumerate(order):
            adapter = self.bridges[bid]
            child = dict(kwargs)
            raw_sid = str(kwargs.get("session_id", ""))
            # DSH 保持原 session key，避免启用多桥接后丢掉现有会话。
            child["session_id"] = raw_sid if bid == "dsh" else f"{bid}:{raw_sid}"
            try:
                reply = await adapter.chat(system=system, messages=messages, **child)
            except Exception as e:  # noqa: BLE001
                reply = Reply(error=f"{bid} 桥接异常：{e}")
            if reply.ok:
                return reply
            last = reply
            if idx + 1 >= len(order) or not self.failover or not _transport_error(reply):
                break
            log.warning("桥接 %s 传输失败，切换下一个：%s", bid, str(reply.error)[:120])
        return last or Reply(error="没有可用的桥接平台")

    async def embed(self, texts: list[str]):
        for adapter in self.bridges.values():
            fn = getattr(adapter, "embed", None)
            if fn is not None:
                try:
                    return await fn(texts)
                except NotImplementedError:
                    continue
        raise NotImplementedError("桥接平台没有 embedding")

    def capabilities(self) -> Capabilities:
        caps = [a.capabilities() for a in self.bridges.values() if hasattr(a, "capabilities")]
        return Capabilities(
            tools=any(c.tools for c in caps),
            images=any(c.images for c in caps),
            streaming=any(c.streaming for c in caps),
            max_context=max((c.max_context for c in caps), default=8192),
        )

    def reset_session(self, session_id: str = "") -> int:
        epochs = []
        for bid, adapter in self.bridges.items():
            fn = getattr(adapter, "reset_session", None)
            if callable(fn):
                with contextlib.suppress(Exception):
                    key = session_id if bid == "dsh" else f"{bid}:{session_id}"
                    epochs.append(fn(key if session_id else ""))
        return max(epochs, default=0)

    async def steer(self, text: str, *, session_id: str, account_id: str = "", **kwargs) -> bool:
        bid = str(kwargs.pop("bridge_id", "") or self.default)
        adapter = self.bridges.get(bid) or self.bridges.get(self.default)
        fn = getattr(adapter, "steer", None) if adapter else None
        if not callable(fn):
            return False
        sid = session_id if bid == "dsh" else f"{bid}:{session_id}"
        return bool(await fn(text, session_id=sid, account_id=account_id))

    async def close(self) -> None:
        for adapter in self.bridges.values():
            fn = getattr(adapter, "close", None)
            if callable(fn):
                with contextlib.suppress(Exception):
                    await fn()
