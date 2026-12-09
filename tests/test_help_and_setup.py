"""Help 帮助模块、新设备环境自检与一键 AI 自动安装提示词测试。"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from fastapi.testclient import TestClient

from app.db import Database
from app.env_check import inspect_environment
from app.memory.migrate import init_schema
from app.settings import Settings
from app.web.help_api import build_agent_prompt


def test_inspect_environment_reports_core_ready(tmp_path):
    db = Database(tmp_path / "env.db")
    init_schema(db)
    rep = inspect_environment(db=db)
    assert rep["ok"] is True
    assert rep["ready"] is True
    assert rep["summary"]["required_ok"] == rep["summary"]["required_total"]
    assert len(rep["checklist"]) == 5
    # 空库时第 1 步（环境）已完成，第 2 步（主人 QQ）未完成
    assert rep["checklist"][0]["done"] is True
    assert rep["checklist"][1]["done"] is False

    Settings(db).set("security.owner_qq", "10001")
    rep2 = inspect_environment(db=db)
    assert rep2["checklist"][1]["done"] is True


def test_build_agent_prompt_customizes_options():
    p1 = build_agent_prompt(
        model_mode="openai",
        include_media=True,
        include_live=True,
        owner_qq="123456",
        workdir=r"C:\Novabot",
    )
    assert "C:\\Novabot" in p1
    assert "--full" in p1
    assert "--mirror" in p1
    assert "123456" in p1
    assert "OpenAI" in p1
    assert "AGENT_INSTALL.md" in p1

    p2 = build_agent_prompt(model_mode="ollama", include_media=False, include_live=False, use_mirror=False)
    assert "Ollama" in p2
    assert "--full" not in p2
    assert "--mirror" not in p2


def test_setup_env_cli_check_json():
    root = Path(__file__).resolve().parent.parent
    proc = subprocess.run(
        [sys.executable, str(root / "scripts" / "setup_env.py"), "--check", "--json"],
        cwd=str(root),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr or proc.stdout
    data = json.loads(proc.stdout)
    assert data["environment"]["ok"] is True
    assert data["environment"]["ready"] is True


def test_help_api_endpoints_end_to_end(tmp_path, monkeypatch):
    import app.db as db_mod
    import app.main as main_mod
    import app.memory.system as mem_mod

    db = Database(tmp_path / "help.db")
    init_schema(db)
    monkeypatch.setattr(db_mod, "_db", db)
    monkeypatch.setattr(mem_mod, "_memory", None)
    st = Settings(db)
    st.set("gateway.enabled", False)
    st.set("platform.auto_detect", False)

    app = main_mod.create_app()
    with TestClient(app) as client:
        r_guide = client.get("/api/help/guide")
        assert r_guide.status_code == 200
        g = r_guide.json()
        assert g["ok"] is True
        assert g["env"]["ready"] is True
        assert len(g["modules"]) >= 10
        assert len(g["faqs"]) >= 4
        assert "AGENT_INSTALL.md" in g["default_prompt"]

        r_prompt = client.post("/api/help/agent_prompt", json={
            "model_mode": "antigravity",
            "include_qq": True,
            "include_media": True,
            "owner_qq": "88888",
        })
        assert r_prompt.status_code == 200
        pj = r_prompt.json()
        assert pj["ok"] is True
        assert "Antigravity" in pj["prompt"]
        assert "88888" in pj["prompt"]

        r_job = client.get("/api/help/env/job")
        assert r_job.status_code == 200 and r_job.json()["ok"] is True

        # 确认首页已挂载帮助按钮与 app.help.js
        r_home = client.get("/")
        assert r_home.status_code == 200
        assert "openHelpModal" in r_home.text
        assert "app.help.js" in r_home.text

        # /healthz 必须返回 root 以支持多目录端口隔离
        r_hz = client.get("/healthz")
        assert r_hz.status_code == 200
        assert r_hz.json().get("root")


def test_desktop_same_instance_check_rejects_other_directory(monkeypatch):
    import desktop

    monkeypatch.setattr(desktop, "_health_info", lambda _p: {"ok": True, "root": str(desktop.ROOT)})
    assert desktop._same_instance_running(19100) is True

    monkeypatch.setattr(desktop, "_health_info", lambda _p: {"ok": True, "root": r"C:\OtherNovabot"})
    assert desktop._same_instance_running(19100) is False

    # 旧版未返回 root 时也不能盲目复用
    monkeypatch.setattr(desktop, "_health_info", lambda _p: {"ok": True})
    assert desktop._same_instance_running(19100) is False


def test_migrate_from_old_copies_db_dirs_and_local_toml(tmp_path):
    from app.env_check import migrate_from_old

    old = tmp_path / "old_novabot"
    new = tmp_path / "new_novabot"
    (old / "data" / "personas").mkdir(parents=True)
    (old / "config").mkdir(parents=True)
    (old / "data" / "personas" / "card.json").write_text('{"name":"demo"}', encoding="utf-8")
    (old / "config" / "local.toml").write_text("[server]\nport = 19100\n", encoding="utf-8")

    db_old = Database(old / "data" / "novabot.db")
    init_schema(db_old)
    Settings(db_old).set("security.owner_qq", "55555")
    db_old.close()

    res = migrate_from_old(old, dst_root=new)
    assert res["ok"] is True
    assert res["local_toml"] is True
    assert "personas" in res["dirs"]
    assert (new / "data" / "personas" / "card.json").is_file()
    assert (new / "config" / "local.toml").is_file()

    db_new = Database(new / "data" / "novabot.db")
    assert Settings(db_new).get("security.owner_qq") == "55555"
    db_new.close()


def test_base_plugins_inspect_and_install_isolated(tmp_path, monkeypatch):
    import app.env_check as ec
    from app.env_check import inspect_base_plugins, install_base_plugin

    # 刻意使用含中文、空格与括号的路径，覆盖 Windows 新设备桌面解压常见路径
    fake_root = tmp_path / "新设备 (测试)" / "Novabot 0.2.0"
    fake_home = tmp_path / "用户 目录"
    (fake_root / "dsh-plugin" / "novabot").mkdir(parents=True)
    (fake_root / "dsh-plugin" / "novabot" / "index.js").write_text("export const name='novabot'\n", encoding="utf-8")
    (fake_root / "dsh-plugin" / "novabot" / "config.json").write_text('{"workspaceRoot":""}', encoding="utf-8")
    (fake_root / "antigravity-plugin" / "novabot" / "rules").mkdir(parents=True)
    (fake_root / "antigravity-plugin" / "novabot" / "plugin.json").write_text('{"name":"novabot"}', encoding="utf-8")
    (fake_root / "antigravity-plugin" / "novabot" / "mcp_server.py").write_text("print('ok')\n", encoding="utf-8")
    (fake_root / "antigravity-plugin" / "novabot" / "rules" / "AGENTS.md").write_text(
        "dir=<NOVABOT_ROOT>\\workspaces\n", encoding="utf-8"
    )
    (fake_root / "trae-plugin" / "novabot-trae-bridge").mkdir(parents=True)
    (fake_root / "trae-plugin" / "novabot-trae-bridge" / "index.js").write_text("// bridge\n", encoding="utf-8")
    (fake_root / "trae-plugin" / "trae-gateway").mkdir(parents=True)
    (fake_root / "trae-plugin" / "trae-gateway" / "config.example.json").write_text('{"port":9231}\n', encoding="utf-8")
    (fake_root / "trae-plugin" / "dsh-launcher").mkdir(parents=True)
    (fake_root / "trae-plugin" / "dsh-launcher" / "index.js").write_text("// launcher\n", encoding="utf-8")

    # 0. 未安装主程序（隔离宿主机环境变量）时必须明确报错
    monkeypatch.setenv("LOCALAPPDATA", str(fake_home / "AppData" / "Local"))
    monkeypatch.setenv("APPDATA", str(fake_home / "AppData" / "Roaming"))
    monkeypatch.delenv("DSH_PROFILE_DIR", raising=False)
    monkeypatch.delenv("DSH_HOME", raising=False)
    monkeypatch.setattr(ec.shutil, "which", lambda _name: None)
    assert install_base_plugin("dsh", root=fake_root, home=fake_home)["ok"] is False
    assert install_base_plugin("antigravity", root=fake_root, home=fake_home)["ok"] is False
    assert install_base_plugin("trae", root=fake_root, home=fake_home)["ok"] is False

    # 准备模拟 DSH profile（带 UTF-8 BOM）、Antigravity 目录与 Node.js
    (fake_home / ".gemini").mkdir(parents=True)
    dsh_profile = fake_home / ".dsh" / "profiles" / "desktop"
    dsh_profile.mkdir(parents=True)
    (dsh_profile / "package.json").write_text(
        "\ufeff" + json.dumps({"name": "dsh-profile-desktop", "dependencies": {}, "dsh": {"profile": {"bundles": []}}}),
        encoding="utf-8",
    )
    monkeypatch.setattr(ec, "_find_node_exe", lambda _home: "node")

    before = inspect_base_plugins(root=fake_root, home=fake_home)["by_id"]
    assert before["dsh"]["installed"] is False
    assert before["antigravity"]["installed"] is False
    assert before["trae"]["installed"] is False

    # 1. 一键安装反重力插件（含中文/空格路径）
    r_agy = install_base_plugin("antigravity", endpoint="http://127.0.0.1:19101", root=fake_root, home=fake_home)
    assert r_agy["ok"] is True
    agy_dir = fake_home / ".gemini" / "config" / "plugins" / "novabot"
    mcp_cfg = json.loads((agy_dir / "mcp_config.json").read_text(encoding="utf-8"))
    assert mcp_cfg["mcpServers"]["novabot"]["env"]["NOVABOT_ENDPOINT"] == "http://127.0.0.1:19101"
    assert str(fake_root) in (agy_dir / "rules" / "AGENTS.md").read_text(encoding="utf-8")

    # 2. 一键安装 DSH 插件 + 幂等重复安装（验证不会报 FileExistsError，且 endpoint 同步更新）
    r_dsh = install_base_plugin("dsh", endpoint="http://127.0.0.1:19101", root=fake_root, home=fake_home)
    assert r_dsh["ok"] is True
    r_dsh2 = install_base_plugin("dsh", endpoint="http://127.0.0.1:19101", root=fake_root, home=fake_home)
    assert r_dsh2["ok"] is True
    pkg = json.loads((dsh_profile / "package.json").read_text(encoding="utf-8"))
    assert "dsh-novabot" in pkg["dependencies"]
    assert "dsh-novabot" in pkg["dsh"]["profile"]["bundles"]
    assert (dsh_profile / "node_modules" / "dsh-novabot" / "index.js").is_file()
    dsh_cfg = json.loads((fake_root / "dsh-plugin" / "novabot" / "config.json").read_text(encoding="utf-8"))
    assert dsh_cfg["endpoint"] == "http://127.0.0.1:19101"

    # 3. 一键安装 TRAE 插件 + 重复安装
    r_trae = install_base_plugin("trae", root=fake_root, home=fake_home)
    assert r_trae["ok"] is True
    assert install_base_plugin("trae", root=fake_root, home=fake_home)["ok"] is True
    assert (fake_root / "trae-plugin" / "trae-gateway" / "config.json").is_file()
    pkg2 = json.loads((dsh_profile / "package.json").read_text(encoding="utf-8"))
    assert "novabot-trae-launcher" in pkg2["dependencies"]

    after = inspect_base_plugins(root=fake_root, home=fake_home)["by_id"]
    assert after["antigravity"]["installed"] is True
    assert after["dsh"]["installed"] is True
    assert after["trae"]["installed"] is True


def test_help_select_base_api_sets_settings_and_reports_plugin_state(tmp_path, monkeypatch):
    import app.db as db_mod
    import app.main as main_mod
    import app.memory.system as mem_mod
    import app.web.help_api as help_mod

    db = Database(tmp_path / "base.db")
    init_schema(db)
    monkeypatch.setattr(db_mod, "_db", db)
    monkeypatch.setattr(mem_mod, "_memory", None)
    st = Settings(db)
    st.set("gateway.enabled", False)
    st.set("platform.auto_detect", False)

    fake_plugins = {
        "items": [
            {"id": "dsh", "name": "DSH 插件", "installed": False},
            {"id": "antigravity", "name": "反重力插件", "installed": False},
            {"id": "trae", "name": "TRAE 插件", "installed": True},
        ],
        "by_id": {
            "dsh": {"id": "dsh", "name": "DSH 插件", "installed": False},
            "antigravity": {"id": "antigravity", "name": "反重力插件", "installed": False},
            "trae": {"id": "trae", "name": "TRAE 插件", "installed": True},
        },
    }
    monkeypatch.setattr(help_mod, "inspect_base_plugins", lambda: fake_plugins)

    app = main_mod.create_app()
    with TestClient(app) as client:
        r1 = client.post("/api/help/select-base", json={"base": "antigravity"})
        assert r1.status_code == 200
        j1 = r1.json()
        assert j1["ok"] is True
        assert j1["needs_plugin_install"] is True
        assert Settings(db).get("llm.agent_enabled") is True
        assert Settings(db).get("llm.agent_type") == "antigravity"

        r2 = client.post("/api/help/select-base", json={"base": "dsh"})
        assert r2.status_code == 200
        j2 = r2.json()
        assert j2["needs_plugin_install"] is True
        assert Settings(db).get("llm.agent_type") == "dsh"

        r3 = client.post("/api/help/select-base", json={"base": "trae"})
        assert r3.status_code == 200
        assert r3.json()["needs_plugin_install"] is False
        assert Settings(db).get("llm.agent_type") == "trae"

        r4 = client.post("/api/help/select-base", json={"base": "api"})
        assert r4.status_code == 200
        assert r4.json()["needs_plugin_install"] is False
        assert Settings(db).get("llm.agent_enabled") is False

        r_ico = client.get("/favicon.ico")
        assert r_ico.status_code == 200
        assert len(r_ico.content) > 100


def test_discover_dsh_and_antigravity_models_parsers(tmp_path):
    import asyncio

    from app.model_detect import (
        discover_dsh_models,
        parse_antigravity_models_output,
        parse_dsh_custom_models,
    )

    # 1. DSH settings.yaml 自定义 API provider 解析（不泄漏 apiKey）
    dsh_set = tmp_path / ".dsh" / "profiles" / "desktop" / "settings.yaml"
    dsh_set.parent.mkdir(parents=True)
    dsh_set.write_text(
        "llm-custom:\n"
        "  providers:\n"
        "    siliconflow:\n"
        "      displayName: SiliconFlow\n"
        "      apiKey: sk-secret-should-not-appear\n"
        "      models:\n"
        "        - id: deepseek-ai/DeepSeek-V3\n"
        "          name: DeepSeek V3\n"
        "        - id: Qwen/Qwen2.5-72B\n"
        "          name: Qwen 2.5 72B\n",
        encoding="utf-8",
    )
    parsed = parse_dsh_custom_models(dsh_set)
    assert len(parsed) == 2
    assert parsed[0]["provider"] == "siliconflow"
    assert parsed[0]["provider_name"] == "SiliconFlow"
    assert parsed[0]["id"] == "deepseek-ai/DeepSeek-V3"
    assert "sk-secret" not in json.dumps(parsed)

    dsh_res = asyncio.run(discover_dsh_models(home=tmp_path))
    assert dsh_res["ok"] is True
    ids = {(m["provider"], m["id"]) for m in dsh_res["models"]}
    assert ("", "deepseek-flash") in ids
    assert ("siliconflow", "deepseek-ai/DeepSeek-V3") in ids

    # 2. agy models 输出解析
    sample = (
        "Fetching available models...\n"
        "gemini-4-neon-high\tGemini 4 Neon (High)\n"
        "gemini-4-neon-low\tGemini 4 Neon (Low)\n"
        "claude-opus-5-5-medium\tClaude Opus 5.5 (Medium)\n"
        "custom-mumo-model\tCustom Mumo Model\n"
    )
    agy = parse_antigravity_models_output(sample)
    assert agy["families"]["gemini-4-neon"] == ["low", "high"]
    assert agy["families"]["claude-opus-5-5"] == ["medium"]
    assert "custom-mumo-model" in agy["families"]
    assert len(agy["models"]) == 4


def test_custom_gateway_protocol_crud_and_card_path(tmp_path, monkeypatch):
    import app.db as db_mod
    import app.main as main_mod
    import app.memory.system as mem_mod
    from app.gateway.bridge import parse_event
    from app.gateway.onebot import CUSTOM_PROFILES

    CUSTOM_PROFILES.clear()
    db = Database(tmp_path / "gw_custom.db")
    init_schema(db)
    monkeypatch.setattr(db_mod, "_db", db)
    monkeypatch.setattr(mem_mod, "_memory", None)
    st = Settings(db)
    st.set("gateway.enabled", False)
    st.set("platform.auto_detect", False)

    app = main_mod.create_app()
    with TestClient(app) as client:
        # 1. 新增自定义网关协议
        r_save = client.post("/api/gateway/impls", json={
            "id": "my-ntqq",
            "name": "自建 NTQQ 协议",
            "array_format": False,
            "card_path": "meta.group_card",
            "auth_mode": "both",
            "default_url": "ws://127.0.0.1:9999",
            "default_listen": "ws://127.0.0.1:6799",
            "default_reverse": False,
            "heartbeat_sec": 20,
            "reconnect_sec": 3,
            "extra_headers": {"X-Proto": "custom-v1"},
        })
        assert r_save.status_code == 200
        j = r_save.json()
        assert j["ok"] is True
        assert any(i["id"] == "my-ntqq" and i["custom"] is True for i in j["impls"])

        # 2. 验证 bridge.parse_event 实际读取自定义 card_path
        ev = {
            "post_type": "message",
            "message_type": "group",
            "group_id": 12345,
            "user_id": 67890,
            "sender": {"nickname": "Alice"},
            "meta": {"group_card": "自定义群名片"},
            "message": "你好",
        }
        msg = parse_event(ev, impl="my-ntqq")
        assert msg is not None
        assert msg.sender_card == "自定义群名片"

        # 3. 内置协议受保护不可删除
        r_del_builtin = client.delete("/api/gateway/impls/snowluma")
        assert r_del_builtin.json()["ok"] is False

        # 4. 自定义协议可正常删除
        r_del = client.delete("/api/gateway/impls/my-ntqq")
        assert r_del.json()["ok"] is True
        assert not any(i["id"] == "my-ntqq" for i in r_del.json()["impls"])
    CUSTOM_PROFILES.clear()


def test_dsh_install_replaces_dangling_junction_and_sync_upgrades_only_installed(tmp_path, monkeypatch):
    import os
    import shutil

    import app.env_check as ec
    from app.env_check import install_base_plugin, sync_installed_plugins

    fake_home = tmp_path / "home"
    old_root = tmp_path / "Novabot-0.1.0"
    new_root = tmp_path / "Novabot-0.2.0"

    for r in (old_root, new_root):
        (r / "dsh-plugin" / "novabot").mkdir(parents=True)
        (r / "dsh-plugin" / "novabot" / "index.js").write_text(f"// {r.name}\n", encoding="utf-8")
        (r / "dsh-plugin" / "novabot" / "config.json").write_text('{"workspaceRoot":""}', encoding="utf-8")
        (r / "antigravity-plugin" / "novabot" / "rules").mkdir(parents=True)
        (r / "antigravity-plugin" / "novabot" / "plugin.json").write_text('{"name":"novabot"}', encoding="utf-8")
        (r / "antigravity-plugin" / "novabot" / "mcp_server.py").write_text(f"# {r.name}\n", encoding="utf-8")
        (r / "antigravity-plugin" / "novabot" / "rules" / "AGENTS.md").write_text("<NOVABOT_ROOT>\n", encoding="utf-8")

    dsh_profile = fake_home / ".dsh" / "profiles" / "desktop"
    dsh_profile.mkdir(parents=True)
    (dsh_profile / "package.json").write_text(
        json.dumps({"name": "dsh-profile-desktop", "dependencies": {}, "dsh": {"profile": {"bundles": []}}}),
        encoding="utf-8",
    )
    monkeypatch.setenv("LOCALAPPDATA", str(fake_home / "AppData" / "Local"))
    monkeypatch.setenv("APPDATA", str(fake_home / "AppData" / "Roaming"))
    monkeypatch.delenv("DSH_PROFILE_DIR", raising=False)
    monkeypatch.delenv("DSH_HOME", raising=False)

    # 先装旧版 DSH 插件，再删掉旧版目录制造「悬空 Junction」（复现 WinError 183）
    assert install_base_plugin("dsh", root=old_root, home=fake_home)["ok"] is True
    shutil.rmtree(old_root)
    dangling = dsh_profile / "node_modules" / "dsh-novabot"
    if os.name == "nt":
        assert os.path.lexists(str(dangling)) or ec._is_win_reparse_point(dangling)

    # 新版启动自动同步：必须自动清理悬空联接并覆盖更新为新版，且不会擅自安装从未装过的反重力插件
    sync_res = sync_installed_plugins(endpoint="http://127.0.0.1:19100", root=new_root, home=fake_home)
    assert "dsh" in sync_res["updated"]
    assert sync_res["updated"]["dsh"]["ok"] is True
    assert "antigravity" not in sync_res["updated"]
    assert "Novabot-0.2.0" in (dangling / "index.js").read_text(encoding="utf-8")


def test_trae_model_normalization_and_auto_candidates(tmp_path):
    from app.model_detect import (
        _trae_model_candidates,
        detect_dsh_trae_provider,
        normalize_trae_models,
    )

    raw = [
        {"id": "DeepSeek-V4-Pro"},
        {"id": "traecode/DeepSeek-V4-Pro"},
        {"id": "minimax-m3"},
        {"id": "traecode/minimax-m3"},
        {"id": "traework/minimax-m3"},
        {"id": "glm-5.3"},
        {"id": "traework/glm-5.3"},
        {"id": "deepseek-v4.1-flash"},
        {"id": "traework/deepseek-v4.1-flash"},
        {"id": "auto"},
    ]
    norm = normalize_trae_models(raw)
    ids = [m["id"] for m in norm]
    # 全部通道前缀模型均完整保留，不再误杀 glm-5.3 / deepseek-v4.1-flash，且去掉冗余裸名、保留独有 auto
    assert ids == [
        "traecode/DeepSeek-V4-Pro",
        "traecode/minimax-m3",
        "traework/minimax-m3",
        "traework/glm-5.3",
        "traework/deepseek-v4.1-flash",
        "auto",
    ]
    assert norm[0]["label"] == "Trae Code · DeepSeek-V4-Pro"
    assert norm[3]["label"] == "Trae Work · glm-5.3"

    # 验证即使未手填 llm.trae_bridge_endpoint，也能从 trae-gateway/config.json 和 DSH settings.yaml 自动提取候选
    fake_home = tmp_path / "home"
    sf = fake_home / ".dsh" / "profiles" / "desktop" / "settings.yaml"
    sf.parent.mkdir(parents=True)
    sf.write_text(
        "llm-custom:\n"
        "  providers:\n"
        "    trae:\n"
        "      displayName: Trae Code\n"
        "      baseURL: http://127.0.0.1:9231/v1\n"
        "      models:\n"
        "        - id: traecode/DeepSeek-V4-Pro\n",
        encoding="utf-8",
    )
    fake_root = tmp_path / "Novabot"
    gw_cfg = fake_root / "trae-plugin" / "trae-gateway" / "config.json"
    gw_cfg.parent.mkdir(parents=True)
    gw_cfg.write_text(json.dumps({"host": "127.0.0.1", "port": 9231, "apiKey": "k-local"}), encoding="utf-8")

    assert detect_dsh_trae_provider(home=fake_home) == "trae"
    cands = _trae_model_candidates(endpoint="", token="", root=fake_root, home=fake_home)
    urls = [u for u, _, _ in cands]
    assert "http://127.0.0.1:9231/v1/models" in urls
    assert "http://127.0.0.1:9230/v1/models" in urls


def test_dsh_auto_detect_never_hijacks_antigravity_base_and_dry_run_default_off(tmp_path, monkeypatch):
    import asyncio

    import app.db as db_mod
    import app.main as main_mod
    import app.memory.system as mem_mod
    import app.model_detect as md
    import app.platform_probe as pp

    db = Database(tmp_path / "hijack.db")
    init_schema(db)
    monkeypatch.setattr(db_mod, "_db", db)
    monkeypatch.setattr(mem_mod, "_memory", None)

    st = Settings(db)
    st.set("llm.agent_enabled", True)
    st.set("llm.agent_type", "antigravity")
    st.set("platform.auto_connect", True)
    st.set("gateway.enabled", False)
    st.set("platform.auto_detect", False)

    # 1. model_detect.detect_and_apply 探测到本机 DSH 时，只刷新端点，绝不把全局 antigravity 改成 dsh
    async def fake_probe(endpoint: str, *, client=None) -> bool:
        return "65062" in endpoint

    async def fake_discover(client) -> str:
        return "http://127.0.0.1:65062/novabot/api/chat"

    monkeypatch.setattr(md, "probe", fake_probe)
    monkeypatch.setattr(md, "discover", fake_discover)
    res = asyncio.run(md.detect_and_apply(db))
    assert res["ok"] is True
    assert Settings(db).get("llm.agent_type") == "antigravity"
    assert Settings(db).get("llm.agent_endpoint") == "http://127.0.0.1:65062/novabot/api/chat"

    # 2. platform_probe.detect 同样不能在 DSH 在线时篡改全局 antigravity 底座，也不能在 DSH 离线时关闭 agent_enabled
    class _FakeResp:
        def __init__(self, status_code: int, payload: dict):
            self.status_code = status_code
            self._payload = payload
            self.text = json.dumps(payload)

        def json(self):
            return self._payload

    class _FakeClient:
        def __init__(self, healthy: bool):
            self._healthy = healthy

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def get(self, url, **kwargs):
            if self._healthy:
                return _FakeResp(200, {"ok": True, "name": "novabot"})
            return _FakeResp(503, {"ok": False})

    monkeypatch.setattr(pp, "_candidate_urls", lambda s: ["http://127.0.0.1:65062"])
    monkeypatch.setattr(pp.httpx, "AsyncClient", lambda **kw: _FakeClient(True))
    asyncio.run(pp.probe(db, Settings(db)))
    assert Settings(db).get("llm.agent_type") == "antigravity"
    assert Settings(db).get("llm.agent_enabled") is True

    monkeypatch.setattr(pp.httpx, "AsyncClient", lambda **kw: _FakeClient(False))
    asyncio.run(pp.probe(db, Settings(db)))
    assert Settings(db).get("llm.agent_type") == "antigravity"
    assert Settings(db).get("llm.agent_enabled") is True

    # 3. 全新空库启动后 runtime.dry_run 必须默认关闭（False）
    app = main_mod.create_app()
    with TestClient(app) as client:
        r = client.get("/api/system/safety")
        assert r.status_code == 200
        assert r.json()["dry_run"] is False


def test_trae_plugin_install_repairs_old_config_and_wires_dsh_provider(tmp_path, monkeypatch):
    import yaml

    import app.env_check as ec
    from app.env_check import install_base_plugin

    fake_home = tmp_path / "home"
    fake_root = tmp_path / "Novabot"
    (fake_root / "trae-plugin" / "trae-gateway").mkdir(parents=True)
    (fake_root / "trae-plugin" / "novabot-trae-bridge").mkdir(parents=True)
    (fake_root / "trae-plugin" / "dsh-launcher").mkdir(parents=True)
    (fake_root / "trae-plugin" / "dsh-launcher" / "index.js").write_text("export function apply() {}\n", encoding="utf-8")

    # 模拟旧版错误模板生成的 config.json（8788 / cn-cli / 中文占位 apiKey）
    (fake_root / "trae-plugin" / "trae-gateway" / "config.json").write_text(
        json.dumps({"host": "127.0.0.1", "port": 8788, "defaultSite": "cn-cli", "apiKey": "请填你自己的本地密钥"}),
        encoding="utf-8",
    )

    dsh_profile = fake_home / ".dsh" / "profiles" / "desktop"
    dsh_profile.mkdir(parents=True)
    (dsh_profile / "package.json").write_text(
        json.dumps({"name": "dsh-profile-desktop", "dependencies": {}, "dsh": {"profile": {"bundles": []}}}),
        encoding="utf-8",
    )
    (dsh_profile / "cordis.patch.yml").write_text(
        yaml.safe_dump(
            [
                {
                    "id": "llm-pi-ai",
                    "name": "@deepseek-ai/dsh-llm-pi-ai",
                    "config": {
                        "providers": {
                            "keep-me": {
                                "displayName": "Existing",
                                "api": "openai-completions",
                                "baseURL": "https://example.com/v1",
                                "apiKeyEnv": "KEEP_KEY",
                                "models": [{"id": "m1", "name": "M1"}],
                            }
                        }
                    },
                }
            ],
            allow_unicode=True,
            sort_keys=False,
        ),
        encoding="utf-8",
    )

    fake_node = tmp_path / "node.exe"
    fake_node.write_text("", encoding="utf-8")
    monkeypatch.setattr(ec, "_find_node_exe", lambda home=None: str(fake_node))
    monkeypatch.setenv("LOCALAPPDATA", str(fake_home / "AppData" / "Local"))
    monkeypatch.setenv("APPDATA", str(fake_home / "AppData" / "Roaming"))
    monkeypatch.delenv("DSH_PROFILE_DIR", raising=False)
    monkeypatch.delenv("DSH_HOME", raising=False)

    res = install_base_plugin("trae", root=fake_root, home=fake_home)
    assert res["ok"] is True
    assert res["dsh_linked"] is True
    assert res["dsh_provider_wired"] is True
    assert res["gateway_port"] == 9231

    # 1. trae-gateway/config.json 已自动修复为 9231 + traecode/traework
    gw = json.loads((fake_root / "trae-plugin" / "trae-gateway" / "config.json").read_text(encoding="utf-8"))
    assert gw["port"] == 9231
    assert gw["defaultSite"] == "traecode"
    assert gw["sites"]["traecode"]["enabled"] is True
    assert gw["sites"]["traework"]["enabled"] is True
    assert gw["apiKey"] == "novabot-trae-gateway"

    # 2. novabot-trae-bridge/config.json 已对齐到 9231 与相同密钥
    br = json.loads((fake_root / "trae-plugin" / "novabot-trae-bridge" / "config.json").read_text(encoding="utf-8"))
    assert br["upstreamBaseUrl"] == "http://127.0.0.1:9231/v1"
    assert br["upstreamApiKey"] == "novabot-trae-gateway"

    # 3. DSH cordis.patch.yml 保留了已有 keep-me 提供商，并新增了 trae 提供商（含 traecode/traework 全部模型）
    patch_docs = yaml.safe_load((dsh_profile / "cordis.patch.yml").read_text(encoding="utf-8"))
    pi = next(x for x in patch_docs if x.get("id") == "llm-pi-ai")
    assert "keep-me" in pi["config"]["providers"]
    trae_p = pi["config"]["providers"]["trae"]
    assert trae_p["baseURL"] == "http://127.0.0.1:9231/v1"
    assert trae_p["apiKeyEnv"] == "TRAE_API_KEY"
    model_ids = [m["id"] for m in trae_p["models"]]
    assert "traecode/DeepSeek-V4-Pro" in model_ids
    assert "traework/glm-5.3" in model_ids
    assert len(model_ids) == 31

    # 4. DSH settings.yaml 也同步写入了 llm-custom.providers.trae
    sf = yaml.safe_load((dsh_profile / "settings.yaml").read_text(encoding="utf-8"))
    assert sf["llm-custom"]["providers"]["trae"]["baseURL"] == "http://127.0.0.1:9231/v1"
