"""B 站视频来源与筛选：只测纯函数，不联网。"""

from __future__ import annotations

from app.bilibili import feed as F  # noqa: N812
from app.bilibili.config import read
from app.bilibili.store import Store, ensure_schema


def test_parse_clock():
    assert F.parse_clock("12:34") == 754
    assert F.parse_clock("1:02:03") == 3723
    assert F.parse_clock("9") is None
    assert F.parse_clock("") is None
    assert F.parse_clock("abc") is None


def test_norm_rcmd_skips_non_video():
    assert F.norm_rcmd({"goto": "live", "bvid": "BV1"}) is None
    assert F.norm_rcmd({"goto": "av", "bvid": "BV1", "business_info": {"x": 1}}) is None
    assert F.norm_rcmd({"goto": "av", "bvid": "", "show_info": 1}) is None
    assert F.norm_rcmd("bad") is None


def test_norm_rcmd_cleans_title():
    v = F.norm_rcmd({
        "goto": "av", "bvid": "BV1xx411c7m9", "id": 7, "cid": 9,
        "title": "标题 &amp; <em>高亮</em>", "duration": 100, "pubdate": 1700000000,
        "owner": {"mid": 42, "name": "UP"}, "show_info": 1,
    })
    assert v["title"] == "标题 & 高亮"
    assert v["aid"] == 7 and v["cid"] == 9
    assert v["up_mid"] == "42"


def test_norm_search_sets_duration():
    v = F.norm_search({"bvid": "BV1", "aid": 1, "title": "t", "duration": "03:20"})
    assert v["duration"] == 200


def test_norm_follow_defensive():
    item = {
        "modules": {
            "module_author": {"mid": 5, "name": "人", "pub_ts": 1700000000},
            "module_dynamic": {"major": {"archive": {
                "bvid": "BV1zz", "title": "标题", "duration_text": "05:00",
                "cover": "c", "desc": "d",
            }}},
        }
    }
    v = F.norm_follow(item)
    assert v["bvid"] == "BV1zz" and v["duration"] == 300
    assert F.norm_follow({}) is None
    assert F.norm_follow(None) is None


def test_filter_drops_short_long_seen_and_blocked(db, settings):
    store = Store(db)
    ensure_schema(db)
    cfg = read(settings)
    feed = F.Feed(None, store, "", cfg)

    store.mark_seen("", {"bvid": "BVseen", "aid": 1})

    items = [
        {"bvid": "BVok", "title": "正常视频", "duration": 300, "tid": 1, "up_mid": "1"},
        {"bvid": "BVshort", "title": "短", "duration": 5, "up_mid": "2"},
        {"bvid": "BVlong", "title": "长", "duration": 40 * 60 + 1, "up_mid": "3"},
        {"bvid": "BVad", "title": "这是广告", "duration": 300, "up_mid": "4"},
        {"bvid": "BVseen", "title": "看过", "duration": 300, "up_mid": "5"},
        {"bvid": "BVbad", "title": "x", "duration": 300, "tid": 999, "up_mid": "6"},
    ]
    cfg.block_tids = (999,)
    out = feed.filter(items)
    ids = [v["bvid"] for v in out]
    assert ids == ["BVok"]


def test_plan_avoids_same_up(db, settings):
    store = Store(db)
    ensure_schema(db)
    cfg = read(settings)
    items = [
        {"bvid": f"BV{i}", "up_mid": "same" if i < 5 else f"up{i}", "title": "t"}
        for i in range(8)
    ]
    picked = F.Feed.plan(items, 4)
    assert len(picked) == 4
    assert len({v["up_mid"] for v in picked}) >= 3
