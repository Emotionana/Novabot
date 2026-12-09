"""B 站模块：数据层与配置。

只测纯逻辑和 SQL，不联网。
"""

from __future__ import annotations

import time

from app.bilibili import config as bili_config
from app.bilibili.store import Store, ensure_schema


def test_schema_is_idempotent(db):
    ensure_schema(db)
    ensure_schema(db)
    for table in ("bili_credential", "bili_seen", "bili_action",
                  "bili_comment", "bili_daily", "bili_session"):
        assert db.table_exists(table), table


def test_credential_roundtrip(db):
    store = Store(db)
    ensure_schema(db)
    store.save_credential(
        "", mid="123", uname="若娜瓦", face="https://x/a.jpg",
        cookie={"SESSDATA": "s", "bili_jct": "j", "DedeUserID": "123"},
        buvid3="b3", buvid4="b4",
    )
    cred = store.get_credential("")
    assert cred["sessdata"] == "s"
    assert cred["bili_jct"] == "j"
    assert cred["uname"] == "若娜瓦"
    assert cred["cookie"]["DedeUserID"] == "123"

    store.mark_credential("", "expired", "过期")
    assert store.get_credential("")["status"] == "expired"

    store.touch_credential("", uname="新名字")
    assert store.get_credential("")["uname"] == "新名字"

    store.delete_credential("")
    assert store.get_credential("") is None


def test_daily_counters(db):
    store = Store(db)
    ensure_schema(db)
    day = "2026-11-24"
    assert store.daily("", day)["likes"] == 0
    assert store.bump("", day, "likes") == 1
    assert store.bump("", day, "likes", 2) == 3
    assert store.daily("", day)["likes"] == 3
    assert store.daily("acc-a", day)["likes"] == 0


def test_daily_rejects_unknown_counter(db):
    store = Store(db)
    ensure_schema(db)
    try:
        store.bump("", "2026-11-24", "password")
    except ValueError as e:
        assert "未知计数" in str(e)
    else:  # pragma: no cover
        raise AssertionError("应该拒绝未知计数")


def test_seen_dedupe_and_watch_upgrade(db):
    store = Store(db)
    ensure_schema(db)
    video = {"bvid": "BV1xx411c7m9", "aid": 7, "cid": 9, "title": "t",
             "up_mid": "1", "up_name": "u", "tid": 1, "duration": 100, "pubdate": 1}
    store.mark_seen("", video, source="rcmd", watch_sec=30)
    store.mark_seen("", video, source="rcmd", watch_sec=90, last_action="like")
    row = store.seen("", "BV1xx411c7m9")
    assert row["watch_sec"] == 90
    assert row["last_action"] == "like"
    assert store.seen_recently("", "BV1xx411c7m9", days=90)
    assert store.up_recent_count("", "1", days=7) == 1


def test_prune_removes_old_rows(db):
    store = Store(db)
    ensure_schema(db)
    video = {"bvid": "BV1old", "aid": 1}
    store.mark_seen("", video)
    db.execute("UPDATE bili_seen SET first_seen = ? WHERE bvid = 'BV1old'", [time.time() - 200 * 86400])
    removed = store.prune("", retention_days=90)
    assert removed == 1
    assert store.seen("", "BV1old") is None


def test_comment_rounds(db):
    store = Store(db)
    ensure_schema(db)
    store.add_comment("", oid=1, bvid="BV1", rpid="100", text="hi", kind="comment")
    store.add_comment("", oid=1, bvid="BV1", rpid="101", text="re",
                      kind="reply", root_rpid="100", parent_rpid="99")
    assert store.seen_comment("", "100")
    assert store.comment_rounds("", "100") == 1
    store.mark_comment("", "101", "deleted")
    assert store.comments("", limit=5)[0]["status"] == "deleted"


def test_parse_hours():
    assert bili_config.parse_hours("09:00-23:30") == (540, 1410)
    assert bili_config.parse_hours("20:00-02:00") == (1200, 120)
    assert bili_config.parse_hours("乱写") == (540, 1410)
    assert bili_config.parse_hours("09:00-09:00") == (540, 1410)


def test_in_window():
    assert bili_config.in_window(600, 540, 1410)
    assert not bili_config.in_window(100, 540, 1410)
    # 跨零点
    assert bili_config.in_window(1260, 1200, 120)
    assert bili_config.in_window(60, 1200, 120)
    assert not bili_config.in_window(600, 1200, 120)


def test_read_config_defaults(settings):
    cfg = bili_config.read(settings)
    assert cfg.enabled is False
    assert cfg.dry_run is True
    assert cfg.sessions_per_day == 3
    assert cfg.sources == ("rcmd", "hot")
    assert cfg.watch_max_sec == 600
    assert cfg.like_daily_max == 12


def test_bili_params_are_hidden():
    """bili.* 不能漏进通用设置页，否则设置页会被二十多项撑爆。"""
    from app.settings import all_params

    bili = {k: p for k, p in all_params().items() if k.startswith("bili.")}
    assert len(bili) >= 25
    assert all(p.hidden for p in bili.values()), sorted(k for k, p in bili.items() if not p.hidden)
