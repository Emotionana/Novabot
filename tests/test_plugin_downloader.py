"""本机 QQ 协议端检测接口测试（已移除远程自动下载功能）。"""

from __future__ import annotations

from app.plugin_downloader import TOOLS, PluginDownloader
from app.settings import Settings


def test_plugin_catalog_exposes_local_tools_only(db, settings):
    assert "snowluma" in TOOLS
    assert "napcat" in TOOLS
    svc = PluginDownloader(db, Settings(db))
    items = svc.tools()
    ids = {x["id"] for x in items}
    assert {"snowluma", "napcat"} <= ids
    assert not hasattr(svc, "start")
    assert not hasattr(svc, "releases")
