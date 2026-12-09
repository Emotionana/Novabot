"""直播接口：房间信息、短号换长号、弹幕 token。

复用 `app/bilibili/api.py` 的 `BiliWeb`（Cookie / 错误码归一 / 请求头）。
"""

from __future__ import annotations

import logging

from ..bilibili.api import BiliWeb

log = logging.getLogger(__name__)

LIVE = "https://api.live.bilibili.com"
REFERER = "https://live.bilibili.com/"


class LiveAPI:
    def __init__(self, cookies: dict[str, str] | None = None):
        self.web = BiliWeb(cookies)

    async def close(self) -> None:
        await self.web.close()

    # ---------- 房间 ----------

    async def room_init(self, room_id: str | int) -> dict:
        payload = await self.web.get("/room/v1/Room/room_init", {"id": room_id},
                                     base=LIVE, referer=REFERER)
        return payload.get("data") or {}

    async def room_info(self, room_id: str | int) -> dict:
        payload = await self.web.get("/room/v1/Room/get_info", {"room_id": room_id},
                                     base=LIVE, referer=REFERER)
        return payload.get("data") or {}

    async def room_by_mid(self, mid: str) -> dict:
        payload = await self.web.get("/room/v1/Room/getRoomInfoOld", {"mid": mid},
                                     base=LIVE, referer=REFERER)
        return payload.get("data") or {}

    async def anchor(self, room_id: str | int) -> dict:
        payload = await self.web.get("/live_user/v1/UserInfo/get_anchor_in_room",
                                     {"roomid": room_id}, base=LIVE, referer=REFERER)
        return (payload.get("data") or {}).get("info") or {}

    # ---------- 弹幕长连 ----------

    async def danmu_info(self, room_id: str | int) -> dict:
        """token + 长连地址。不带 Cookie/buvid3 大概率 -352。"""
        try:
            payload = await self.web.get(
                "/xlive/web-room/v1/index/getDanmuInfo",
                {"id": room_id, "type": 0},
                base=LIVE, referer=REFERER,
            )
        except Exception:
            payload = await self.web.get(
                "/xlive/web-room/v1/index/getDanmuInfo",
                {"id": room_id, "type": 0},
                base=LIVE, referer=REFERER, wbi=True,
            )
        data = payload.get("data") or {}
        hosts = []
        for item in data.get("host_list") or []:
            host = str(item.get("host") or "")
            if not host:
                continue
            hosts.append({
                "host": host,
                "wss_port": int(item.get("wss_port") or 443),
                "ws_port": int(item.get("ws_port") or 2244),
            })
        return {"token": str(data.get("token") or ""), "hosts": hosts}
