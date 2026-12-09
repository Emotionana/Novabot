"""三轮全模块审查的回归与端到端冒烟测试。"""

from __future__ import annotations

import asyncio
import io
import time
import zipfile
from types import SimpleNamespace

from PIL import Image

from app.access_service import AccessService
from app.actions import ActionRouter
from app.backup_service import MANIFEST, stage_restore
from app.core.tokens import CallRecord, TokenMeter
from app.db import Database
from app.file_service import FileService
from app.memory.migrate import init_schema
from app.memory.system import MemorySystem
from app.models import ChatType, InboundMessage
from app.proactive.service import ProactiveService
from app.settings import Settings
from app.stickers import NEVER_RANDOM, StickerService
from app.system_status import collect as collect_system_status


def _mk_db(tmp_path) -> Database:
    db = Database(tmp_path / "test.db")
    init_schema(db)
    return db


def _png_bytes(size=(64, 64), color=(120, 180, 220)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def test_access_reject_leave_group_and_delete_friend_does_not_execute(tmp_path):
    """拒绝退群/删好友确认时，绝不能调用 OneBot 接口或移出白名单。"""
    db = _mk_db(tmp_path)
    st = Settings(db, account_id="acc1")
    st.set("security.owner_qq", "10001")
    st.set("security.group_whitelist", ["88888"])
    st.set("security.private_whitelist", ["20002"])

    calls: list[tuple[str, dict]] = []

    class FakeClient:
        async def call(self, action, params):
            calls.append((action, params))
            return {"status": "ok"}

    class FakeMgr:
        settings = st
        sent: list[str] = []

        async def send_to_chat(self, acc_id, chat_id, text):
            self.sent.append(text)
            return True

    rt = SimpleNamespace(id="acc1", bot_qq="99999", client=FakeClient(), pipeline=None)
    svc = AccessService(FakeMgr())

    # 1) 拒绝退群
    asyncio.run(svc._create(
        rt, kind="leave_group", target_id="88888", requester="10001",
        chat_id="private:10001", flag="", subject="要让我退出群 88888 吗",
    ))
    msg_no = InboundMessage(
        account_id="acc1", chat_id="private:10001", chat_type=ChatType.PRIVATE,
        sender_qq="10001", text="拒绝", event_at=time.time(),
    )
    assert asyncio.run(svc.handle_message("acc1", rt, msg_no)) is True
    assert calls == []
    assert "88888" in (st.get("security.group_whitelist") or [])

    # 2) 拒绝删好友
    asyncio.run(svc._create(
        rt, kind="delete_friend", target_id="20002", requester="10001",
        chat_id="private:10001", flag="", subject="要删除好友 20002 吗",
    ))
    assert asyncio.run(svc.handle_message("acc1", rt, msg_no)) is True
    assert calls == []
    assert "20002" in (st.get("security.private_whitelist") or [])

    # 3) 同意退群才执行
    asyncio.run(svc._create(
        rt, kind="leave_group", target_id="88888", requester="10001",
        chat_id="private:10001", flag="", subject="要让我退出群 88888 吗",
    ))
    msg_yes = InboundMessage(
        account_id="acc1", chat_id="private:10001", chat_type=ChatType.PRIVATE,
        sender_qq="10001", text="同意", event_at=time.time(),
    )
    assert asyncio.run(svc.handle_message("acc1", rt, msg_yes)) is True
    assert calls == [("set_group_leave", {"group_id": 88888})]
    assert "88888" not in (st.get("security.group_whitelist") or [])


def test_actions_group_admin_excludes_bot_and_supports_unban(tmp_path):
    """@Bot 禁言/解除禁言/加群白名单时，排除 bot 自身 QQ 且支持解除禁言。"""
    db = _mk_db(tmp_path)
    st = Settings(db, account_id="acc1")
    st.set("security.owner_qq", "10001")
    st.set("gateway.bot_qq", "99999")

    calls: list[tuple[str, dict]] = []

    class FakeClient:
        async def call(self, action, params):
            calls.append((action, params))
            return {"status": "ok"}

    rt = SimpleNamespace(id="acc1", bot_qq="99999", client=FakeClient())

    class FakeGW:
        def get(self, acc_id):
            return rt

    router = ActionRouter(db, st, gateway=FakeGW(), account_id="acc1")

    # @Bot 禁言 @张三 30秒 -> 不能禁言 bot 99999，只禁言 20002，且回复 1 分钟而非 0 分钟
    msg_ban = InboundMessage(
        account_id="acc1", chat_id="group:77777", chat_type=ChatType.GROUP,
        group_id="77777", sender_qq="10001", at_list=["99999", "20002"],
        text="禁言 30 秒", event_at=time.time(),
    )
    rep = asyncio.run(router._group_admin(msg_ban, True, msg_ban.text))
    assert calls == [("set_group_ban", {"group_id": 77777, "user_id": 20002, "duration": 60})]
    assert "1 分钟" in rep.text

    # 解除禁言 -> duration=0
    calls.clear()
    msg_unban = InboundMessage(
        account_id="acc1", chat_id="group:77777", chat_type=ChatType.GROUP,
        group_id="77777", sender_qq="10001", at_list=["99999", "20002"],
        text="解除禁言", event_at=time.time(),
    )
    rep2 = asyncio.run(router._group_admin(msg_unban, True, msg_unban.text))
    assert calls == [("set_group_ban", {"group_id": 77777, "user_id": 20002, "duration": 0})]
    assert "解除禁言" in rep2.text

    # @Bot 把这个群加白名单 -> 加的是 77777 而不是 bot QQ 99999
    msg_wl = InboundMessage(
        account_id="acc1", chat_id="group:77777", chat_type=ChatType.GROUP,
        group_id="77777", sender_qq="10001", at_list=["99999"],
        text="把这个群加白名单", event_at=time.time(),
    )
    rep3 = asyncio.run(router._whitelist(msg_wl, True, msg_wl.text))
    assert "77777" in rep3.text
    assert "77777" in (st.get("security.group_whitelist") or [])
    assert "99999" not in (st.get("security.group_whitelist") or [])


def test_stickers_never_random_tag_respected(tmp_path):
    """带「不随机」标签的表情不参与 random_pick / any_pick / auto_pick 随机兜底。"""
    db = _mk_db(tmp_path)
    st = Settings(db, account_id="acc1")
    st.set("stickers.auto_private", 100)
    svc = StickerService(db, st, "acc1")
    r = svc.add_bytes(_png_bytes(), name="隐私图", tags=[NEVER_RANDOM], scope="shared")
    assert r["ok"]

    msg = InboundMessage(
        account_id="acc1", chat_id="private:20002", chat_type=ChatType.PRIVATE,
        sender_qq="20002", text="随便聊聊", event_at=time.time(),
    )
    assert svc.random_pick(msg) is None
    assert svc.any_pick(msg) is None
    assert svc.auto_pick("无关话题", msg) is None


def test_file_service_whitelist_allows_owner(tmp_path):
    """files.receive_from/send_to 为 whitelist 时，主人默认放行。"""
    db = _mk_db(tmp_path)
    st = Settings(db, account_id="acc1")
    st.set("security.owner_qq", "10001")
    st.set("files.receive_from", "whitelist")
    st.set("files.send_to", "whitelist")
    fs = FileService(db, st, "acc1")
    owner_msg = InboundMessage(
        account_id="acc1", chat_id="private:10001", chat_type=ChatType.PRIVATE,
        sender_qq="10001", text="", event_at=time.time(),
    )
    other_msg = InboundMessage(
        account_id="acc1", chat_id="private:20002", chat_type=ChatType.PRIVATE,
        sender_qq="20002", text="", event_at=time.time(),
    )
    assert fs._allowed_receive(owner_msg) is True
    assert fs._allowed_receive(other_msg) is False
    assert fs._allowed_send("private:10001") is True
    assert fs._allowed_send("private:20002") is False


def test_proactive_clean_strips_social_and_pipes_and_filters_account_logs(tmp_path):
    """主动消息清洗应剥离 <!--social ...--> 与 |||，且 status 按账号过滤日志。"""
    db = _mk_db(tmp_path)
    st = Settings(db)
    svc = ProactiveService(db, None, None, st, manager=SimpleNamespace(online_accounts=lambda: []))
    cleaned = svc._clean_message(
        '今晚记得早点睡|||别又熬夜了 <!--social {"emotion":"warm","affection":1}-->',
        "acc1", "10001", st,
    )
    assert "<!--" not in cleaned
    assert "|||" not in cleaned
    assert "早点睡" in cleaned

    now = time.time()
    db.execute(
        "INSERT INTO proactive_log (account_id, person_qq, person_name, sent_at, message, status, created_at) "
        "VALUES (?,?,?,?,?,?,?)",
        ["acc1", "10001", "A", now, "hi1", "sent", now],
    )
    db.execute(
        "INSERT INTO proactive_log (account_id, person_qq, person_name, sent_at, message, status, created_at) "
        "VALUES (?,?,?,?,?,?,?)",
        ["acc2", "10002", "B", now, "hi2", "sent", now],
    )
    st1 = svc.status(account_id="acc1")
    assert [x["account_id"] for x in st1["logs"]] == ["acc1"]


def test_amygdala_baseline_and_dead_vector_pruning_and_system_status(tmp_path):
    """情绪基线批量刷新、死向量清理、Token 持久化与 system_status 准确性。"""
    db = _mk_db(tmp_path)
    st = Settings(db)
    st.set("memory.vector_enabled", True)
    st.set("memory.embedding_provider", "off")
    st.set("llm.agent_enabled", True)
    st.set("llm.agent_type", "antigravity")
    st.set("llm.antigravity_model", "gemini-4-neon")
    from app.voice_engines import save_engine

    st.set("voice.enabled", True)
    save_engine(db, {"id": "local_tts", "type": "gptsovits", "name": "Local", "url": "http://127.0.0.1:9880", "enabled": True})

    mem = MemorySystem(db)
    now = time.time()
    # 写入 12 条情绪样本 -> update_all_baselines 应写入 emotion_baseline
    for i in range(12):
        ep_id = mem.hippocampus.write(InboundMessage(
            account_id="acc1", chat_id="private:10001", chat_type=ChatType.PRIVATE,
            sender_qq="10001", text=f"今天好开心 {i}", event_at=now,
        ))
        db.execute(
            "INSERT INTO emotions (episode_id, sender_qq, chat_id, emotion, valence, arousal, confidence, source, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            [ep_id, "10001", "private:10001", "happy", 0.7, 0.5, 0.9, "rule", now],
        )
    # 写一条已软删事实并人为插入其残留向量
    fid = db.insert(
        "INSERT INTO facts (account_id, subject_id, predicate, object, text, tier, recorded_at, gone) "
        "VALUES (?,?,?,?,?,?,?,1)",
        ["acc1", "10001", "like", "coffee", "喜欢喝咖啡", 2, now],
    )
    mem.vectors.upsert("fact", str(fid), "acc1", "喜欢喝咖啡")
    assert db.scalar("SELECT COUNT(*) FROM vectors") == 1

    res = mem.prune_if_enabled()
    assert res["baselines"] >= 1
    assert db.scalar("SELECT COUNT(*) FROM emotion_baseline WHERE sender_qq='10001'") == 1
    assert res["vectors"] == 1
    assert db.scalar("SELECT COUNT(*) FROM vectors") == 0

    # TokenMeter 周期持久化 + system_status 校验
    meter = TokenMeter()
    persisted = []
    meter.set_persister(lambda snap: persisted.append(snap), interval_sec=1.0)
    meter.record(CallRecord(label="reply", n_in=100, n_out=50))
    assert len(persisted) == 1
    assert persisted[0]["calls"] == 1

    rows = {r["id"]: r for r in collect_system_status(db)}
    assert rows["llm"]["status"] == "ok" and "Antigravity" in rows["llm"]["detail"]
    assert rows["voice"]["status"] == "ok"
    assert "参考音" not in rows["proactive"]["detail"]


def test_backup_stage_restore_allows_directory_entries(tmp_path):
    """包含目录项 (data/personas/) 的合法备份 zip 可以正常 stage_restore。"""
    import json

    zpath = tmp_path / "backup.zip"
    with zipfile.ZipFile(zpath, "w") as z:
        z.writestr(MANIFEST, json.dumps({"app": "novabot", "schema": 1}))
        z.writestr("data/personas/", "")
        z.writestr("data/novabot.db", b"sqlite-placeholder")
    out = stage_restore(zpath, tmp_path / "data")
    assert out["ok"] is True
    assert out["staged"] is True


def test_full_api_smoke_isolated_db(tmp_path, monkeypatch):
    """用隔离临时库启动 FastAPI TestClient，端到端冒烟验证所有主要板块路由无 500。"""
    from fastapi.testclient import TestClient

    import app.db as db_mod
    import app.main as main_mod
    import app.memory.system as mem_mod

    db = _mk_db(tmp_path)
    monkeypatch.setattr(db_mod, "_db", db)
    monkeypatch.setattr(mem_mod, "_memory", None)
    st = Settings(db)
    st.set("security.owner_qq", "10001")
    st.set("gateway.enabled", False)
    st.set("platform.auto_detect", False)

    app = main_mod.create_app()
    with TestClient(app) as client:
        # 核心只读接口全部 200 且无 500
        for url in (
            "/healthz",
            "/api/info",
            "/api/stats",
            "/api/system/safety",
            "/api/system/modules",
            "/api/system/model",
            "/api/system/backups",
            "/api/settings/schema",
            "/api/settings/values",
            "/api/accounts",
            "/api/gateway/status",
            "/api/data/overview",
            "/api/data/people",
            "/api/data/episodes",
            "/api/data/facts",
            "/api/data/gists",
            "/api/data/chats",
            "/api/data/tokens",
            "/api/persona/cards",
            "/api/permissions",
            "/api/collab/status",
            "/api/collab/approvals",
            "/api/proactive/status",
            "/api/proactive/logs",
            "/api/life/status",
            "/api/life/schedule",
            "/api/stickers/status",
            "/api/stickers",
            "/api/stickers/analyze_all/status",
            "/api/stickers/analyze_pending/status",
            "/api/files/status",
            "/api/files/list",
            "/api/tools/notes",
            "/api/tools/reminders",
            "/api/knowledge/docs",
            "/api/modules",
            "/api/modules/song/status",
            "/api/modules/bili/status",
            "/api/modules/live/status",
            "/api/plugins",
            "/api/resources/jobs",
        ):
            r = client.get(url)
            assert r.status_code == 200, f"{url} -> {r.status_code} {r.text[:200]}"

        # 端到端写入 + 下载验证：Inbox 嵌套文件下载
        fs = FileService(db, Settings(db, account_id="acc1"), "acc1")
        nested = fs.inbox / "acc1" / "abcd1234-hello.txt"
        nested.parent.mkdir(parents=True, exist_ok=True)
        nested.write_text("hello inbox", encoding="utf-8")
        r_dl = client.get("/api/files/download?box=inbox&name=abcd1234-hello.txt&account_id=acc1")
        assert r_dl.status_code == 200
        assert r_dl.text == "hello inbox"

        # 端到端写入：笔记 + 提醒 + 文档知识库
        r_note = client.post("/api/tools/notes", json={"title": "t1", "body": "内容测试"})
        assert r_note.status_code == 200 and r_note.json()["ok"] is True
        r_rem = client.post("/api/tools/reminders", json={"text": "开会", "when": "10分钟后"})
        assert r_rem.status_code == 200 and r_rem.json()["ok"] is True
        r_doc = client.post("/api/knowledge/import", json={"title": "手册", "text": "Novabot 架构说明文档"})
        assert r_doc.status_code == 200 and r_doc.json()["ok"] is True
        r_search = client.get("/api/knowledge/search?q=架构")
        assert r_search.status_code == 200 and len(r_search.json()["hits"]) >= 1
