"""人格卡 CRUD。"""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.web.persona_api import router


def make_client(db):
    app = FastAPI()
    app.state.db = db
    app.include_router(router)
    return TestClient(app)


def test_persona_card_crud_and_activate(db):
    client = make_client(db)
    r = client.post("/api/persona/cards", json={
        "id": "ronova", "name": "若娜瓦",
        "alias": ["死之执政"],
        "identity": "提瓦特的死之执政",
        "background": "冷静、傲慢、偶尔心软",
        "owner_title": "老板",
        "traits": [{"name": "傲娇", "weight": 0.8, "trigger": "被夸"}],
        "speech": {"length": "short", "sass": 0.7, "habits": ["哼"]},
        "boundaries": ["不承认自己是 AI"],
        "examples": [{"user": "你好", "assistant": "哼，有事？"}],
        "tags": ["原神"],
    }).json()
    assert r["ok"], r

    cards = client.get("/api/persona/cards").json()
    assert cards["cards"][0]["name"] == "若娜瓦"
    assert cards["current"] == "ronova"

    full = client.get("/api/persona/cards/ronova").json()["card"]
    assert full["speech"]["sass"] == 0.7
    assert full["traits"][0]["name"] == "傲娇"

    assert client.post("/api/persona/cards/ronova/activate").json()["ok"] is True
    assert client.delete("/api/persona/cards/ronova").json()["ok"] is True
    assert client.get("/api/persona/cards").json()["cards"] == []


def test_persona_keywords_and_blocks(db):
    client = make_client(db)
    client.post("/api/persona/cards", json={"id": "p1", "name": "P1", "activate": False})

    r = client.post("/api/persona/cards/p1/keywords", json={
        "keywords": ["好看"], "match_mode": "any",
        "effects": [{"target": "trait.傲娇", "delta": -0.4, "duration": 300}],
        "priority": 10, "note": "被夸",
    }).json()
    assert r["ok"], r
    rules = client.get("/api/persona/cards/p1/keywords").json()["rules"]
    assert rules[0]["keywords"] == ["好看"]

    b = client.post("/api/persona/cards/p1/blocks", json={
        "title": "说话方式", "kind": "style", "content": "短句，少用句号",
    }).json()
    assert b["ok"] and b["id"]
    blocks = client.get("/api/persona/cards/p1/blocks").json()["blocks"]
    assert blocks[0]["title"] == "说话方式"

    assert client.delete(f"/api/persona/keywords/{rules[0]['id']}").json()["ok"] is True
    assert client.delete(f"/api/persona/blocks/{b['id']}").json()["ok"] is True


def test_persona_avatar_upload_and_read(db):
    import struct

    client = make_client(db)
    client.post("/api/persona/cards", json={"id": "p-avatar", "name": "头像测试", "activate": False})
    png = b"\x89PNG\r\n\x1a\n" + b"\x00\x00\x00\rIHDR" + struct.pack(">II", 100, 100) + b"\x08\x06\x00\x00\x00" + b"\x00" * 20
    r = client.post("/api/persona/cards/p-avatar/avatar", files={"file": ("a.png", png, "image/png")}).json()
    assert r["ok"], r
    assert client.get("/api/persona/cards/p-avatar").json()["card"]["avatar"] == r["avatar"]
    img = client.get("/api/persona/cards/p-avatar/avatar")
    assert img.status_code == 200
    assert img.headers["content-type"].startswith("image/")


def test_owner_title_syncs_from_card(db):
    from app.settings import Settings

    client = make_client(db)
    r = client.post("/api/persona/cards", json={
        "id": "p-title", "name": "称呼测试", "account_id": "a1",
        "owner_title": "老师", "activate": True,
    }).json()
    assert r["ok"], r
    assert Settings(db, account_id="a1").get("chat.owner_title") == "老师"

    r2 = client.post("/api/persona/cards", json={
        "id": "p-title2", "name": "称呼测试2", "account_id": "a1",
        "owner_title": "主任", "activate": False,
    }).json()
    assert r2["ok"], r2
    assert client.post("/api/persona/cards/p-title2/activate", params={"account_id": "a1"}).json()["ok"]
    assert Settings(db, account_id="a1").get("chat.owner_title") == "主任"


def test_editing_global_card_keeps_global_ownership(db):
    client = make_client(db)
    assert client.post("/api/persona/cards", json={
        "id": "global-card", "name": "全局卡", "account_id": "", "activate": False,
    }).json()["ok"]
    # 旧前端在选中某个 bot 时编辑全局卡，会误传当前 account_id；后端应保留原归属。
    assert client.post("/api/persona/cards", json={
        "id": "global-card", "name": "全局卡改名", "account_id": "a1", "activate": False,
    }).json()["ok"]
    card = client.get("/api/persona/cards/global-card").json()["card"]
    assert card["account_id"] == ""


def test_import_from_library_copies_to_bot(db):
    client = make_client(db)
    assert client.post("/api/persona/cards", json={
        "id": "lib-card", "name": "卡库卡", "account_id": "", "identity": "来自卡库",
        "activate": False,
    }).json()["ok"]
    assert client.post("/api/persona/cards/lib-card/keywords", json={
        "keywords": ["测试"], "effects": [], "enabled": True,
    }).json()["ok"]
    assert client.post("/api/persona/cards/lib-card/blocks", json={
        "title": "补充", "content": "卡库手写区",
    }).json()["ok"]

    r = client.post("/api/persona/cards/lib-card/import", params={"account_id": "a1"}).json()
    assert r["ok"], r
    new_id = r["id"]
    assert new_id != "lib-card"

    card = client.get(f"/api/persona/cards/{new_id}").json()["card"]
    assert card["account_id"] == "a1"
    assert card["identity"] == "来自卡库"
    assert len(client.get(f"/api/persona/cards/{new_id}/keywords").json()["rules"]) == 1
    assert len(client.get(f"/api/persona/cards/{new_id}/blocks").json()["blocks"]) == 1

    # 原卡仍在卡库，内容和归属都不变。
    original = client.get("/api/persona/cards/lib-card").json()["card"]
    assert original["account_id"] == ""
    assert original["identity"] == "来自卡库"
    assert len(client.get("/api/persona/cards/lib-card/keywords").json()["rules"]) == 1

    listed = client.get("/api/persona/cards", params={"account_id": "a1"}).json()["cards"]
    assert [c["id"] for c in listed] == [new_id]
