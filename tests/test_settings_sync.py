"""设置同步：只同步通用行为，不同步 TTS/接口/端口/凭据。"""

from __future__ import annotations

import time

from app.settings import Settings
from app.settings_sync import available_groups, sync_settings


def _account(db, acc_id: str):
    now = time.time()
    db.execute(
        "INSERT INTO accounts(id, name, enabled, created_at, updated_at) VALUES (?,?,?,?,?)",
        [acc_id, acc_id, 1, now, now],
    )


def test_sync_safe_groups_and_skip_endpoints(db):
    _account(db, "acc-a")
    _account(db, "acc-b")
    a = Settings(db, account_id="acc-a")
    b = Settings(db, account_id="acc-b")
    a.set("reply.max_per_min", 7)
    b.set("reply.max_per_min", 3)
    a.set("media.vision_base_url", "http://tts-like-endpoint")
    b.set("media.vision_base_url", "http://own-endpoint")

    r = sync_settings(db, "acc-a", ["回复", "媒体"])
    assert r["ok"] is True
    assert "media.vision_base_url" not in r["keys"]
    assert b.get("reply.max_per_min") == 7
    assert b.get("media.vision_base_url") == "http://own-endpoint"


def test_tts_engine_and_gateway_not_syncable():
    groups = available_groups()
    assert "语音" in groups
    assert "voice.engine_url" not in groups["语音"]
    assert "voice.default_engine" not in groups["语音"]
    assert "接入" not in groups
    assert "模型" not in groups
    assert "平台" not in groups


def test_sync_only_selected_targets(db):
    _account(db, "acc-a")
    _account(db, "acc-b")
    _account(db, "acc-c")
    a = Settings(db, account_id="acc-a")
    b = Settings(db, account_id="acc-b")
    c = Settings(db, account_id="acc-c")
    a.set("reply.max_per_min", 9)

    r = sync_settings(db, "acc-a", ["回复"], ["acc-b"])
    assert r["ok"] is True
    assert [x["id"] for x in r["targets"]] == ["acc-b"]
    assert b.get("reply.max_per_min") == 9
    assert c.get("reply.max_per_min") != 9


def test_new_chat_and_voice_settings_sync(db):
    _account(db, "acc-a")
    _account(db, "acc-b")
    a = Settings(db, account_id="acc-a")
    b = Settings(db, account_id="acc-b")
    a.set("chat.text_convert_language", True)
    a.set("chat.text_target_language", "en")
    a.set("voice.with_text", False)
    a.set("voice.convert_rate", 37)
    a.set("voice.target_language", "ja")
    a.set("voice.engine_url", "http://source-tts")
    b.set("voice.engine_url", "http://target-tts")

    r = sync_settings(db, "acc-a", ["聊天", "语音"], ["acc-b"])
    assert r["ok"] is True
    assert b.get("chat.text_convert_language") is True
    assert b.get("chat.text_target_language") == "en"
    assert b.get("voice.with_text") is False
    assert b.get("voice.convert_rate") == 37
    assert b.get("voice.target_language") == "ja"
    assert b.get("voice.engine_url") == "http://target-tts"
    # 源账号设置不能被同步操作改动
    assert a.get("chat.text_target_language") == "en"
    assert a.get("voice.convert_rate") == 37


def test_sync_one_group_does_not_touch_other_sections(db):
    _account(db, "acc-a")
    _account(db, "acc-b")
    a = Settings(db, account_id="acc-a")
    b = Settings(db, account_id="acc-b")
    a.set("chat.text_target_language", "en")
    a.set("voice.convert_rate", 44)
    a.set("media.max_mb", 12)
    b.set("voice.convert_rate", 7)
    b.set("media.max_mb", 3)

    r = sync_settings(db, "acc-a", ["聊天"], ["acc-b"])
    assert r["ok"] is True
    assert b.get("chat.text_target_language") == "en"
    assert b.get("voice.convert_rate") == 7
    assert b.get("media.max_mb") == 3


def test_behavior_section_sync(db):
    _account(db, "acc-a")
    _account(db, "acc-b")
    a = Settings(db, account_id="acc-a")
    b = Settings(db, account_id="acc-b")
    a.set("behavior.enabled", True)
    a.set("behavior.react_cooldown_sec", 10)
    a.set("behavior.emojis", ["qq_melon", "lollipop"])
    b.set("behavior.react_cooldown_sec", 60)

    r = sync_settings(db, "acc-a", ["行为"], ["acc-b"])
    assert r["ok"] is True
    assert b.get("behavior.enabled") is True
    assert b.get("behavior.react_cooldown_sec") == 10
    assert b.get("behavior.emojis") == ["qq_melon", "lollipop"]
