"""表情库：每账号隔离、去重、scope、编辑。"""

from __future__ import annotations

import asyncio
import base64
import struct
import time

from app.actions import ActionRouter
from app.media_service import MediaService
from app.models import ChatType, InboundMessage
from app.settings import Settings
from app.stickers import StickerService


def _png(w=100, h=100) -> bytes:
    return (b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" +
            struct.pack(">II", w, h) + b"\x08\x06\x00\x00\x00" + b"\x00" * 20)


def _svc(db, account="acc-a"):
    st = Settings(db, account_id=account)
    st.set("stickers.enabled", True)
    st.set("stickers.collect", False)
    return StickerService(db, st, account), st


def _msg(chat_id="group:1", *, private=False, sender="20002"):
    return InboundMessage(account_id="acc-a", chat_id=chat_id, chat_type=ChatType.PRIVATE if private else ChatType.GROUP,
                          sender_qq=sender, text="x", event_at=time.time())


def test_library_is_per_account_and_dedupes(db, settings):
    a, _ = _svc(db, "acc-a")
    b, _ = _svc(db, "acc-b")
    r = a.add_bytes(_png(), name="开心", tags=["开心"], scope="group_safe")
    assert r["ok"] and not r.get("existed")
    assert a.list()[0]["name"] == "开心"
    assert b.list() == []
    assert a.add_bytes(_png(), name="重复")["existed"] is True
    assert len(a.list()) == 1


def test_owner_only_not_available_in_group(db, settings):
    svc, _ = _svc(db)
    svc.add_bytes(_png(), name="私聊", tags=["开心"], scope="owner_only")
    assert svc.pick("开心", _msg(sender="99999"), owner_qq="10001") is None
    assert svc.pick("开心", _msg("private:10001", private=True, sender="10001"), owner_qq="10001") is not None


def test_update_and_delete(db, settings):
    svc, _ = _svc(db)
    item = svc.add_bytes(_png(), name="旧", tags=["开心"])["item"]
    assert svc.update(item["md5"], name="新", tags=["无语"], scope="group_safe")["ok"] is True
    assert svc.list()[0]["name"] == "新"
    assert svc.delete(item["md5"])["ok"] is True
    assert svc.list() == []


def test_natural_language_sticker(db, settings):
    settings.set("security.owner_qq", "10001")
    svc, st = _svc(db, "acc-a")
    item = svc.add_bytes(_png(), name="开心", tags=["开心"], scope="owner_only")["item"]
    router = ActionRouter(db, st, None, account_id="acc-a")
    m = _msg("private:10001", private=True, sender="10001")
    m.text = "发个开心的表情包"
    r = asyncio.run(router.handle(m, is_owner=True))
    assert r is not None
    assert r.sticker == item["md5"]


def test_collect_sticker_from_chat(db, settings):
    svc, st = _svc(db)
    st.set("stickers.collect", True)
    st.set("security.owner_qq", "10001")
    m = _msg("private:10001", private=True, sender="10001")
    m.media = [__import__("app.models", fromlist=["MediaItem"]).MediaItem(
        kind="sticker", url="base64://" + base64.b64encode(_png()).decode(),
    )]
    assert asyncio.run(svc.collect(m, allowed=True)) == 1
    assert svc.list()[0]["scope"] == "owner_only"
    assert svc.list()[0]["source"] == "chat"


def test_semantic_pick_requires_meaning(db, settings):
    settings.set("security.owner_qq", "10001")
    svc, st = _svc(db)
    svc.add_bytes(_png(), name="开心", tags=["开心"], scope="owner_only")
    m = _msg("private:10001", private=True, sender="10001")
    assert svc.pick("今天很开心", m, owner_qq="10001") is not None
    assert svc.pick("今天很生气", m, owner_qq="10001") is None
    st.set("stickers.auto_private", 100)
    st.set("stickers.cooldown_sec", 0)
    # 语义匹配不到时，按概率从可用库里随机补一张，否则这个概率形同虚设
    assert svc.auto_pick("今天很生气", m, owner_qq="10001") is not None


def test_analyze_stores_semantics(db, settings, monkeypatch):
    svc, _ = _svc(db)
    item = svc.add_bytes(_png(), name="表情", scope="owner_only")["item"]

    async def fake(self, data, mime, prompt, *, max_tokens=500, ocr=True):
        return '{"description":"一只猫在笑","text":"","emotion":"开心","meaning":"开心地回应","use_when":"对方说好事时","avoid_when":"严肃工作","tags":["猫猫","笑"]}'

    monkeypatch.setattr(MediaService, "vision_text", fake)
    r = asyncio.run(svc.analyze(item["md5"], llm=object()))
    assert r["ok"] is True
    got = svc.list()[0]
    assert got["emotion"] == "开心"
    assert "开心" in got["tags"]
    assert got["analyzed"] is True
    assert "猫猫" in got["tags"] and "笑" in got["tags"]


def test_local_sticker_is_sent_as_inline_base64(tmp_path):
    from app.gateway.onebot import encoded_image_segment

    raw = _png()
    path = tmp_path / "sticker.png"
    path.write_bytes(raw)
    seg = encoded_image_segment(str(path))
    assert seg["type"] == "image"
    assert seg["data"]["sub_type"] == 1
    assert seg["data"]["file"].startswith("base64://")
    assert base64.b64decode(seg["data"]["file"][9:]) == raw


def test_generic_sticker_request_falls_back_to_random(db, settings):
    from app.actions import ActionRouter

    settings.set("security.owner_qq", "10001")
    router = ActionRouter(db, settings)
    router.stickers.add_bytes(_png(), name="随便一张", tags=["无语"], scope="shared")
    r = asyncio.run(router._sticker(_msg("private:10001", private=True, sender="10001"), True, "发个表情看看"))
    assert r.sticker


def test_prune_removes_only_collected_lru(db, settings, monkeypatch):
    svc, st = _svc(db)
    original_get = svc._get
    monkeypatch.setattr(svc, "_get", lambda key, default=None: 4 if key == "stickers.max_items" else original_get(key, default))
    panel = svc.add_bytes(_png(101, 101), name="手动", source="panel", scope="shared")["item"]
    favorite = svc.add_bytes(_png(102, 102), name="原收藏", source="qq_favorite", scope="shared")["item"]
    c1 = svc.add_bytes(_png(103, 103), name="偷1", source="chat", scope="group_safe")["item"]
    c2 = svc.add_bytes(_png(104, 104), name="偷2", source="chat", scope="group_safe")["item"]

    lib = svc._load()
    for it in lib["items"]:
        if it["md5"] == c1["md5"]:
            it["last_used"] = 100
        if it["md5"] == c2["md5"]:
            it["last_used"] = 200
    svc._save(lib)

    c3 = svc.add_bytes(_png(105, 105), name="偷3", source="chat", scope="group_safe")["item"]
    items = svc.list()
    md5s = {x["md5"] for x in items}
    assert panel["md5"] in md5s
    assert favorite["md5"] in md5s
    assert c3["md5"] in md5s
    assert c1["md5"] not in md5s
    assert c2["md5"] in md5s
    assert not (svc.root / c1["file"]).exists()


def test_natural_language_delete_add_and_permanent(db, settings):
    from app.actions import ActionRouter
    from app.models import MediaItem

    settings.set("security.owner_qq", "10001")

    class StickerIntentLLM:
        async def chat(self, **kw):
            from app.adapters.llm.base import Reply

            text = str((kw.get("messages") or [{}])[-1].get("content") or "")
            if "删除" in text:
                return Reply(text="DELETE")
            if "永久" in text:
                return Reply(text="PERMANENT")
            return Reply(text="ADD")

    router = ActionRouter(db, settings, llm=StickerIntentLLM())
    item = router.stickers.add_bytes(_png(111, 111), name="无语", tags=["无语"], source="chat", scope="shared")["item"]

    deleted = asyncio.run(router.handle(_msg("private:10001", private=True, sender="10001").__class__(
        account_id="a1", chat_id="private:10001", chat_type=ChatType.PRIVATE,
        sender_qq="10001", text="删除表情包 无语", event_at=time.time(),
    ), is_owner=True))
    assert deleted is not None and "已删除" in deleted.text
    assert router.stickers.list() == []

    item = router.stickers.add_bytes(_png(112, 112), name="开心", tags=["开心"], source="chat", scope="shared")["item"]
    kept = asyncio.run(router.handle(_msg("private:10001", private=True, sender="10001").__class__(
        account_id="a1", chat_id="private:10001", chat_type=ChatType.PRIVATE,
        sender_qq="10001", text="把偷来的开心表情永久保存", event_at=time.time(),
    ), is_owner=True))
    assert kept is not None and "永久保存" in kept.text
    assert router.stickers.list()[0]["permanent"] is True

    msg = _msg("private:10001", private=True, sender="10001")
    msg.text = "把这个表情添加到表情库"
    msg.media = [MediaItem(kind="image", url="base64://" + base64.b64encode(_png(113, 113)).decode())]
    added = asyncio.run(router.handle(msg, is_owner=True))
    assert added is not None and "已添加" in added.text
    assert len(router.stickers.list()) == 2
    assert any(x["source"] == "panel" and x["permanent"] for x in router.stickers.list())


def test_same_picture_different_encoding_dedupes(db):
    import io

    from PIL import Image

    svc, _ = _svc(db)
    img = Image.new("RGB", (100, 100), (20, 30, 40))
    png = io.BytesIO()
    img.save(png, format="PNG")
    webp = io.BytesIO()
    img.save(webp, format="WEBP")
    first = svc.add_bytes(png.getvalue(), name="图一", scope="shared")
    second = svc.add_bytes(webp.getvalue(), name="图二", scope="shared")
    assert first["ok"] and not first.get("existed")
    assert second["ok"] and second.get("existed") is True
    assert len(svc.list()) == 1


def test_analyze_uses_manual_hint_as_authoritative(db, settings, monkeypatch):
    svc, _ = _svc(db)
    item = svc.add_bytes(_png(), name="表情", scope="owner_only")["item"]
    seen = {}

    async def fake(self, data, mime, prompt, *, max_tokens=500, ocr=True):
        seen["prompt"] = prompt
        return '{"description":"模型自己的描述","text":"","emotion":"开心","meaning":"测试","use_when":"","avoid_when":""}'

    monkeypatch.setattr(MediaService, "vision_text", fake)
    r = asyncio.run(svc.analyze(item["md5"], llm=object(), hint="这是一只猫在笑"))
    assert r["ok"] is True
    assert "这是一只猫在笑" in seen["prompt"]
    got = svc.list()[0]
    assert got["analysis_hint"] == "这是一只猫在笑"
    assert got["description"] == "这是一只猫在笑"


def test_reanalyze_replaces_old_tags(db, settings, monkeypatch):
    svc, _ = _svc(db)
    item = svc.add_bytes(_png(), name="表情", scope="owner_only")["item"]
    svc.update(item["md5"], tags=["旧标签", "旧情绪"])

    async def fake(self, data, mime, prompt, *, max_tokens=500, ocr=True):
        return '{"description":"新描述","text":"","emotion":"开心","meaning":"新含义","use_when":"","avoid_when":"","tags":["新标签"]}'

    monkeypatch.setattr(MediaService, "vision_text", fake)
    asyncio.run(svc.analyze(item["md5"], llm=object()))
    got = svc.list()[0]
    assert "旧标签" not in got["tags"]
    assert "旧情绪" not in got["tags"]
    assert "新标签" in got["tags"]
