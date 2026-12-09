"""测试 DSH 主底座 × 反重力衍生联动、权限自定义档持久化、PreToolUse 钩子与 Novabot 自动审批。"""

from __future__ import annotations

from pathlib import Path

from fastapi.testclient import TestClient

from app.collab_hook import evaluate_hook
from app.collab_service import (
    ApprovalCenter,
    diff_staging,
    resolve_approval_policy,
    resolve_turn_plan,
    should_auto_approve_action,
    validate_staging_changes,
)
from app.file_service import FileService
from app.main import create_app
from app.permissions import PermissionService


def test_custom_tier_user_binding_persists_across_reload(db, settings):
    svc1 = PermissionService(db, settings)
    added = svc1.add_tier("代码协作者")
    tier_key = added["key"]
    svc1.update_profile(tier_key, {"read": True, "write": False})
    assert svc1.set_user("20002", tier_key)["ok"] is True

    # 重新实例化 PermissionService，自定义档位绑定不应丢失
    svc2 = PermissionService(db, settings)
    sim = svc2.simulate(sender_qq="20002", chat_id="group:999", account_id="acc1", owner_qq="10001")
    assert sim["profile"] == tier_key
    assert sim["caps"]["read"] is True
    assert sim["caps"]["write"] is False
    assert sim["workspace_mode"] == "readonly"


def test_default_is_pure_dsh_and_takeover_respects_caps(db, settings):
    settings.set("security.owner_qq", "10001")
    # 默认关闭衍生联动：100% 常规 DSH
    plan_off = resolve_turn_plan(
        settings, session_id="private:10001", sender_qq="10001",
        permissions={"read": True, "write": True, "delete": True, "web": True},
    )
    assert plan_off["route"] == "dsh"
    assert any(plan_off["takeover"].values()) is False

    # 开启衍生联动并全勾功能替代，但普通群友没有 read/write 权限时仍被硬限制为 False
    settings.set("collab.enabled", True)
    settings.set("collab.takeover_brain", True)
    settings.set("collab.takeover_read", True)
    settings.set("collab.takeover_write", True)
    settings.set("collab.takeover_web", False)
    settings.set("collab.scene_group", "collab")

    group_member_plan = resolve_turn_plan(
        settings, session_id="group:50001", sender_qq="88888",
        permissions={"read": False, "write": False, "delete": False, "web": True},
    )
    assert group_member_plan["route"] == "collab"
    assert group_member_plan["takeover"]["brain"] is True
    assert group_member_plan["takeover"]["read"] is False
    assert group_member_plan["takeover"]["write"] is False
    assert group_member_plan["fast_chat_bypass"] is True

    # 主人私聊有完整权限时，按勾选开放
    owner_plan = resolve_turn_plan(
        settings, session_id="private:10001", sender_qq="10001",
        permissions={"read": True, "write": True, "delete": False, "web": True},
    )
    assert owner_plan["scene"] == "owner_private"
    assert owner_plan["takeover"]["read"] is True
    assert owner_plan["takeover"]["write"] is True
    assert owner_plan["app_data_dir"] == "novabot-agy"


def test_pre_tool_use_hook_enforces_sandbox(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.txt").write_text("hi", encoding="utf-8")

    # 始终拒绝裸命令
    res_cmd = evaluate_hook(
        {"toolCall": {"name": "run_command", "args": {"CommandLine": "dir"}}},
        {"allow_read": True, "allow_write": True, "read_root": str(ws), "write_root": str(ws)},
    )
    assert res_cmd["decision"] == "deny"

    # 无 read 权限时拒绝读取
    res_read_deny = evaluate_hook(
        {"toolCall": {"name": "read_file", "args": {"Path": str(ws / "a.txt")}}},
        {"allow_read": False, "allow_write": False, "read_root": "", "write_root": ""},
    )
    assert res_read_deny["decision"] == "deny"

    # 有 write 权限时阻止路径越界与 .env
    res_escape = evaluate_hook(
        {"toolCall": {"name": "write_file", "args": {"Path": str(tmp_path / "outside.txt")}}},
        {"allow_read": True, "allow_write": True, "read_root": str(ws), "write_root": str(ws)},
    )
    assert res_escape["decision"] == "deny"

    res_env = evaluate_hook(
        {"toolCall": {"name": "write_file", "args": {"Path": str(ws / ".env")}}},
        {"allow_read": True, "allow_write": True, "read_root": str(ws), "write_root": str(ws)},
    )
    assert res_env["decision"] == "deny"

    # 工作区内正常文件允许写入
    res_ok = evaluate_hook(
        {"toolCall": {"name": "write_file", "args": {"Path": str(ws / "src" / "main.py")}}},
        {"allow_read": True, "allow_write": True, "read_root": str(ws), "write_root": str(ws)},
    )
    assert res_ok["decision"] == "allow"

    # 主人/高权限（allow_outside_workspace=True）允许读写工作区外文件，但仍阻止 .env
    res_outside_ok = evaluate_hook(
        {"toolCall": {"name": "read_file", "args": {"Path": str(tmp_path / "outside.txt")}}},
        {"allow_read": True, "allow_write": True, "allow_outside_workspace": True, "read_root": str(ws), "write_root": str(ws)},
    )
    assert res_outside_ok["decision"] == "allow"

    res_outside_env = evaluate_hook(
        {"toolCall": {"name": "read_file", "args": {"Path": str(tmp_path / ".env")}}},
        {"allow_read": True, "allow_write": True, "allow_outside_workspace": True, "read_root": str(ws), "write_root": str(ws)},
    )
    assert res_outside_env["decision"] == "deny"


def test_novabot_auto_approval_and_staging_rollback(db, settings, tmp_path: Path):
    settings.set("security.owner_qq", "10001")
    settings.set("security.approval_mode", "novabot_auto")
    settings.set("security.approval_scopes", ["shell", "delete", "write", "file_send"])

    policy = resolve_approval_policy(settings, session_id="group:1", sender_qq="30003")
    auto_ok, tag = should_auto_approve_action(policy, "shell", {"shell": True})
    assert auto_ok is True and tag == "novabot_auto"
    # 没有 cap 时，即使是 novabot_auto 也必须拒绝
    denied_ok, denied_tag = should_auto_approve_action(policy, "shell", {"shell": False})
    assert denied_ok is False and denied_tag == "cap_denied"

    # 文件外发在 novabot_auto 模式下免人工挂起
    settings.set("files.enabled", True)
    settings.set("files.send_to", "owner")
    fsvc = FileService(db, settings)
    fsvc.upload("report.txt", b"summary")
    freq = fsvc.request("report.txt", chat_id="private:10001", account_id="a1", sender="10001")
    assert freq["ok"] is True
    assert freq["requires_approval"] is False

    # Staging 合并与一键回滚验证
    ws = tmp_path / "ws"
    stage = tmp_path / "stage"
    ws.mkdir()
    stage.mkdir()
    (ws / "hello.txt").write_text("v1", encoding="utf-8")
    (stage / "hello.txt").write_text("v2", encoding="utf-8")
    (stage / "new.txt").write_text("added", encoding="utf-8")

    from app.collab_service import _snapshot_tree

    base = _snapshot_tree(ws)
    changes = diff_staging(stage, base)
    assert changes == {"added": ["new.txt"], "modified": ["hello.txt"], "deleted": []}
    ok_valid, _ = validate_staging_changes(changes, allow_delete=False)
    assert ok_valid is True

    center = ApprovalCenter(db)
    rec = center.create_request(
        account_id="a1", chat_id="private:10001", sender_qq="10001",
        kind="staging_merge", title="测试合并",
        detail={"stage_dir": str(stage), "workspace_dir": str(ws), "changes": changes},
    )
    decided = center.decide(rec["id"], approve=True, actor="novabot_auto")
    assert decided["ok"] is True
    assert (ws / "hello.txt").read_text(encoding="utf-8") == "v2"
    assert (ws / "new.txt").read_text(encoding="utf-8") == "added"

    rolled = center.rollback_merge(rec["id"])
    assert rolled["ok"] is True
    assert (ws / "hello.txt").read_text(encoding="utf-8") == "v1"
    assert not (ws / "new.txt").exists()


def test_collab_and_simulate_endpoints(monkeypatch, tmp_path: Path):
    from app import config
    from app.db import reset_db

    monkeypatch.setenv("NOVABOT_DATABASE__PATH", str(tmp_path / "collab_api.db"))
    config.reload()
    reset_db(None)
    try:
        app = create_app()
        host = {"Host": "127.0.0.1:19100", "Origin": "http://127.0.0.1:19100"}
        with TestClient(app) as client:
            r1 = client.get("/api/collab/status", headers=host)
            assert r1.status_code == 200 and r1.json()["ok"] is True

            r2 = client.post("/api/collab/dry_chat", json={
                "sender_qq": "88888", "chat_id": "group:12345", "text": "测试", "execute_llm": False,
            }, headers=host)
            assert r2.status_code == 200
            body = r2.json()
            assert body["ok"] is True
            assert body["permission"]["profile"] == "tier1"
            assert body["plan"]["route"] == "dsh"
    finally:
        reset_db(None)
        monkeypatch.delenv("NOVABOT_DATABASE__PATH", raising=False)
        config.reload()


def test_v4_symmetric_scene_models_and_global_scope_apply_all(monkeypatch, tmp_path: Path):
    from app import config
    from app.db import reset_db
    from app.settings import Settings

    monkeypatch.setenv("NOVABOT_DATABASE__PATH", str(tmp_path / "v4_scope.db"))
    config.reload()
    reset_db(None)
    try:
        app = create_app()
        host = {"Host": "127.0.0.1:19100", "Origin": "http://127.0.0.1:19100"}
        with TestClient(app) as client:
            db_inst = app.state.db
            # 1) 测试三场景对称模型与反重力模型/强度解析
            st = Settings(db_inst, account_id="acc-a")
            st.set("security.owner_qq", "10001")
            st.set("collab.enabled", True)
            st.set("collab.scene_owner_private", "collab")
            st.set("collab.scene_other_private", "reply_only")
            st.set("collab.scene_group", "reply_only")
            st.set("llm.dsh_model", "deepseek-flash")
            st.set("llm.other_private_model", "deepseek-v4-pro")
            st.set("llm.other_private_reasoning_effort", "high")
            st.set("llm.group_model", "traecode/glm-5.2")
            st.set("llm.group_reasoning_effort", "max")
            st.set("collab.owner_private_agy_model", "claude-opus-5-5")
            st.set("collab.other_private_agy_model", "gemini-4-carbon")
            st.set("collab.other_private_agy_effort", "medium")
            st.set("collab.group_agy_model", "gemini-3.8-flash")
            st.set("collab.group_agy_effort", "low")

            p_owner = resolve_turn_plan(st, session_id="private:10001", sender_qq="10001", permissions={"read": True})
            p_other = resolve_turn_plan(st, session_id="private:20002", sender_qq="20002", permissions={})
            p_group = resolve_turn_plan(st, session_id="group:90001", sender_qq="30003", permissions={})

            assert p_owner["antigravity_model"] == "claude-opus-5-5"
            assert p_other["dsh_model"] == "deepseek-v4-pro" and p_other["dsh_effort"] == "high"
            assert p_other["antigravity_model"] == "gemini-4-carbon" and p_other["antigravity_effort"] == "medium"
            assert p_group["dsh_model"] == "traecode/glm-5.2" and p_group["dsh_effort"] == "max"
            assert p_group["antigravity_model"] == "gemini-3.8-flash" and p_group["antigravity_effort"] == "low"

            # 2) 测试全局项强制写全局（即使带 account_id）与 apply_all 清除单号旧覆盖
            r_glob = client.post("/api/settings/set", json={
                "key": "debug.log_retention_days", "value": 14, "account_id": "acc-a",
            }, headers=host)
            assert r_glob.status_code == 200 and r_glob.json()["scope"] == "global"
            assert Settings(db_inst, account_id="").get("debug.log_retention_days") == 14

            st.set("reply.group_mode", "always")
            assert Settings(db_inst, account_id="acc-a").get("reply.group_mode") == "always"

            r_all = client.post("/api/settings/set", json={
                "key": "reply.group_mode", "value": "smart", "account_id": "", "apply_all": True,
            }, headers=host)
            assert r_all.status_code == 200 and r_all.json()["cleared_overrides"] >= 1
            assert Settings(db_inst, account_id="acc-a").get("reply.group_mode") == "smart"

            r_sum = client.get("/api/settings/overrides_summary?account_id=acc-a", headers=host)
            assert r_sum.status_code == 200 and r_sum.json()["ok"] is True
            assert "debug.log_retention_days" in r_sum.json()["global_keys"]
    finally:
        reset_db(None)
        monkeypatch.delenv("NOVABOT_DATABASE__PATH", raising=False)
        config.reload()


def test_pure_antigravity_scene_strategy_plan_and_adapter(db, settings):
    from app.adapters.llm.antigravity import AntigravityAdapter

    settings.set("security.owner_qq", "10001")
    settings.set("llm.agent_type", "antigravity")
    settings.set("collab.enabled", False)
    settings.set("collab.isolated_data_dir", False)
    settings.set("llm.antigravity_app_data_dir", "antigravity")
    settings.set("llm.antigravity_model", "gemini-4-neon")
    settings.set("llm.antigravity_effort", "high")
    settings.set("collab.owner_private_agy_model", "claude-opus-5-5")
    settings.set("llm.antigravity_owner_private_effort", "")
    settings.set("collab.other_private_agy_model", "gemini-4-carbon")
    settings.set("collab.other_private_agy_effort", "medium")
    settings.set("collab.group_agy_model", "gemini-3.8-flash")
    settings.set("collab.group_agy_effort", "low")

    p_owner = resolve_turn_plan(settings, session_id="private:10001", sender_qq="10001", permissions={"read": True, "write": True})
    p_other = resolve_turn_plan(settings, session_id="private:20002", sender_qq="20002", permissions={"read": False})
    p_group = resolve_turn_plan(settings, session_id="group:90001", sender_qq="30003", permissions={})

    assert p_owner["route"] == "antigravity"
    assert p_owner["agent_type"] == "antigravity"
    assert p_owner["antigravity_model"] == "claude-opus-5-5"
    assert p_owner["antigravity_effort"] == "high"
    assert p_owner["takeover"]["brain"] is True and p_owner["takeover"]["read"] is True and p_owner["takeover"]["write"] is True
    assert p_owner["app_data_dir"] == "antigravity"

    assert p_other["route"] == "antigravity"
    assert p_other["antigravity_model"] == "gemini-4-carbon" and p_other["antigravity_effort"] == "medium"
    assert p_other["takeover"]["read"] is False

    assert p_group["route"] == "antigravity"
    assert p_group["antigravity_model"] == "gemini-3.8-flash" and p_group["antigravity_effort"] == "low"

    adapter = AntigravityAdapter(settings=settings, account_id="acc-agy")
    assert adapter._family_effort("private:10001") == ("claude-opus-5-5", "high")
    assert adapter._family_effort("private:20002") == ("gemini-4-carbon", "medium")
    assert adapter._family_effort("group:90001") == ("gemini-3.8-flash", "low")


def test_dsh_and_agy_session_context_settings(db, settings):
    import asyncio

    from app.adapters.llm.agent import AgentAdapter
    from app.adapters.llm.antigravity import AntigravityAdapter

    settings.set("llm.private_recent_context_messages", 0)
    settings.set("llm.group_recent_context_messages", 15)
    settings.set("llm.private_session_compact_turns", 25)
    settings.set("llm.private_session_rotate_turns", 0)
    settings.set("llm.group_session_compact_turns", 0)
    settings.set("llm.group_session_rotate_turns", 18)

    # 1) AGY 侧：0=关闭，15=最多带最近 15 条，compact/rotate 均按 scope 读取
    agy = AntigravityAdapter(settings=settings, account_id="acc-ctx")
    assert agy._recent_context_limit("private:10001") == 0
    assert agy._recent_context_limit("group:90001") == 15
    assert agy._turns_config("private:10001", "compact_turns") == 25
    assert agy._turns_config("private:10001", "rotate_turns") == 0
    assert agy._turns_config("group:90001", "compact_turns") == 0
    assert agy._turns_config("group:90001", "rotate_turns") == 18

    msgs = [
        {"role": "user", "content": "第一条"},
        {"role": "assistant", "content": "收到"},
        {"role": "user", "content": "当前这条"},
    ]
    assert agy._recent_context_block(msgs, 0) == ""
    blk = agy._recent_context_block(msgs, 15)
    assert "第一条" in blk and "收到" in blk and "当前这条" not in blk

    # 2) DSH 侧：验证 0 不会被 `or 10` 覆盖为 10，且 session_policy 正确透传
    captured: list[dict] = []

    class _Resp:
        status_code = 200
        text = '{"ok": true, "text": "ok"}'

        def json(self):
            return {"ok": True, "text": "ok"}

    class _FakeClient:
        async def post(self, url, json, timeout):
            captured.append(json)
            return _Resp()

    dsh = AgentAdapter(
        platform="dsh",
        endpoint="http://127.0.0.1:1/chat",
        settings=settings,
        db=db,
    )
    dsh._client = _FakeClient()

    asyncio.run(dsh.chat(system="sys", messages=msgs, session_id="private:10001", account_id="acc-ctx"))
    asyncio.run(dsh.chat(system="sys", messages=msgs, session_id="group:90001", account_id="acc-ctx"))

    assert captured[0]["recent_context_messages"] == 0
    assert captured[0]["session_policy"] == {"compact_turns": 25}
    assert captured[1]["recent_context_messages"] == 15
    assert captured[1]["session_policy"] == {"rotate_turns": 18}
