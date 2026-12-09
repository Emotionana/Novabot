"""插件版本列表与切换校验。"""

from __future__ import annotations

import pytest

from app.plugin_downloader import PluginDownloader
from app.settings import Settings


@pytest.mark.asyncio
async def test_switch_rejects_unknown_version(db, settings):
    svc = PluginDownloader(db, Settings(db))
    r = await svc.switch("snowluma", "9.9.9")
    assert r["ok"] is False
    assert "没有安装" in r["error"]


@pytest.mark.asyncio
async def test_switch_rejects_non_snowluma(db, settings):
    svc = PluginDownloader(db, Settings(db))
    r = await svc.switch("napcat", "2.0.0")
    assert r["ok"] is False
    assert "SnowLuma" in r["error"]


def test_installed_versions_can_be_listed(db, settings):
    svc = PluginDownloader(db, Settings(db))
    rows = svc.installed_info("snowluma")
    assert isinstance(rows, list)
    for row in rows:
        assert {"version", "path", "current"} <= set(row)


def test_detects_custom_snowluma_lite_and_napcat_dirs(db, settings, tmp_path):
    st = Settings(db)
    # 1. SnowLuma Lite（无 node.exe，目录名不含版本号，但有 package.json + index.mjs）
    sl_lite = tmp_path / "SnowLuma"
    sl_lite.mkdir()
    (sl_lite / "index.mjs").write_text("// lite\n", encoding="utf-8")
    (sl_lite / "package.json").write_text('{"name":"snowluma","version":"2.5.1"}', encoding="utf-8")

    # 2. 用户自定义路径写在 gateway.backend_workdir，名字甚至不含 SnowLuma
    custom_sl = tmp_path / "my-qq-bot"
    custom_sl.mkdir()
    (custom_sl / "SnowLuma.exe").write_bytes(b"MZ")
    st.set("gateway.backend_workdir", str(custom_sl))

    # 3. NapCatQQ 目录（无 index.mjs，有 NapCatWinBootMain.exe）
    nc = tmp_path / "NapCat.Shell"
    nc.mkdir()
    (nc / "NapCatWinBootMain.exe").write_bytes(b"MZ")

    svc = PluginDownloader(db, st)
    sl_rows = svc.installed_info("snowluma", extra_roots=[tmp_path], scan_procs=False)
    sl_paths = {row["path"] for row in sl_rows}
    assert str(sl_lite) in sl_paths
    assert str(custom_sl) in sl_paths
    assert any(row["path"] == str(sl_lite) and row["version"] == "2.5.1" for row in sl_rows)
    assert any(row["path"] == str(custom_sl) and row["current"] is True for row in sl_rows)

    nc_rows = svc.installed_info("napcat", extra_roots=[tmp_path], scan_procs=False)
    assert any(row["path"] == str(nc) for row in nc_rows)


def test_media_service_ffmpeg_falls_back_to_imageio_ffmpeg(db, settings, tmp_path, monkeypatch):
    import shutil
    import sys
    import types

    from app.media_service import MediaService

    fake_ffmpeg = tmp_path / "ffmpeg-portable.exe"
    fake_ffmpeg.write_bytes(b"bin")
    monkeypatch.setattr(shutil, "which", lambda _n: None)
    fake_mod = types.SimpleNamespace(get_ffmpeg_exe=lambda: str(fake_ffmpeg))
    monkeypatch.setitem(sys.modules, "imageio_ffmpeg", fake_mod)

    svc = MediaService(db, Settings(db))
    assert svc._ffmpeg_bin() == str(fake_ffmpeg)
