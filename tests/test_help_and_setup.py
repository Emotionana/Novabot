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
