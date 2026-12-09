"""QQ 收藏和本地表情库双向同步：按账号隔离、首次补全、确认删除。"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io

from PIL import Image

from app.stickers import StickerService
from app.stickers_sync import QQStickerSync


def _png(color):
    buf = io.BytesIO()
    Image.new("RGB", (64, 64), color).save(buf, format="PNG")
    return buf.getvalue()


class FakeClient:
    connected = True

    def __init__(self, details):
        self.details = details
        self.calls = []

    async def call(self, action, params=None, **kw):
        self.calls.append((action, params or {}))
        if action == "fetch_custom_face_detail":
            return {"data": self.details}
        if action == "add_custom_face":
            return {"data": {"emoji_id": "qq-new"}}
        if action == "delete_custom_face":
            return {"data": None}
        return {"data": None}


def _qq_detail(data, emoji_id):
    md5 = hashlib.md5(data).hexdigest()
    return {
        "md5": md5, "emoji_id": emoji_id,
        "url": "base64://" + base64.b64encode(data).decode(),
        "desc": "远程",
    }


def test_first_sync_fills_both_sides(db, settings):
    settings.set("stickers.qq_sync", True)
    svc = StickerService(db, settings, "a1")
    local = _png("red")
    svc.add_bytes(local, name="本地", source="panel", scope="shared")
    remote = _png("blue")
    detail = _qq_detail(remote, "qq-1")
    client = FakeClient([detail])

    async def run():
        return await QQStickerSync("a1", settings, svc, client).sync()

    r = asyncio.run(run())
    assert r["ok"]
    assert r["added_local"] == 1
    assert r["added_qq"] == 1
    assert ("add_custom_face",) in [(c[0],) for c in client.calls]
    assert any(x.get("source") == "qq_favorite" for x in svc.list())


def test_local_delete_is_mirrored_to_qq(db, settings):
    settings.set("stickers.qq_sync", True)
    svc = StickerService(db, settings, "a1")
    data = _png("green")
    item = svc.add_bytes(data, name="远程", source="qq_favorite", scope="shared")["item"]
    svc.set_emoji(item["md5"], "qq-1")
    detail = _qq_detail(data, "qq-1")
    client = FakeClient([detail])
    sync = QQStickerSync("a1", settings, svc, client)

    async def run():
        await sync.sync()
        svc.delete(item["md5"])
        return await sync.sync()

    r = asyncio.run(run())
    assert r["ok"]
    assert r["removed_qq"] == 1
    assert any(c[0] == "delete_custom_face" and c[1].get("emoji_id") == "qq-1" for c in client.calls)
