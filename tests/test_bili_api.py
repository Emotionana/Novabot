"""B 站客户端：Cookie 解析、WBI 签名、csrf、错误码。

不联网：把 `_request` 换成记录参数的假函数。
"""

from __future__ import annotations

import asyncio

import pytest

from app.bilibili.api import BiliError, BiliWeb, explain, parse_cookie


def test_parse_cookie():
    cookie = parse_cookie("SESSDATA=abc%2C123; bili_jct=xyz;\n DedeUserID=42;")
    assert cookie == {"SESSDATA": "abc%2C123", "bili_jct": "xyz", "DedeUserID": "42"}
    assert parse_cookie("") == {}
    assert parse_cookie("没有等号") == {}


def test_explain_codes():
    assert "未登录" in explain(-101)
    assert "-352" in explain(-352)
    assert explain(9999, "自定义") == "自定义"


def test_error_flags_risk():
    assert BiliError(-412).risk is True
    assert BiliError(-352).risk is True
    assert BiliError(-101).risk is False


def _fake_web(monkeypatch, recipe):
    """把 _request 换成记录调用的假实现。"""
    calls = []

    async def fake_request(method, url, *, params=None, data=None, allow=(), referer=""):
        calls.append({"method": method, "url": url, "params": params,
                      "data": data, "referer": referer})
        return recipe(method, url, params, data)

    web = BiliWeb({"SESSDATA": "s", "bili_jct": "csrf-token"})
    monkeypatch.setattr(web, "_request", fake_request)
    return web, calls


def test_post_injects_csrf(monkeypatch):
    def recipe(m, u, p, d):
        return {"code": 0, "data": {}}
    web, calls = _fake_web(monkeypatch, recipe)
    asyncio.run(web.like("BV1xx411c7m9"))
    assert calls[0]["method"] == "POST"
    assert calls[0]["data"]["csrf"] == "csrf-token"
    assert calls[0]["data"]["like"] == 1
    asyncio.run(web.like("BV1xx411c7m9", on=False))
    assert calls[1]["data"]["like"] == 2


def test_reply_add_uses_root_parent(monkeypatch):
    def recipe(m, u, p, d):
        return {"code": 0, "data": {"rpid": 1}}
    web, calls = _fake_web(monkeypatch, recipe)
    asyncio.run(web.reply_add(123, "测试", root="10", parent="11"))
    data = calls[0]["data"]
    assert data["type"] == 1 and data["oid"] == 123 and data["message"] == "测试"
    assert data["root"] == "10" and data["parent"] == "11"


def test_wbi_get_signs_query(monkeypatch):
    async def fake_keys():
        return ("a" * 32, "b" * 32)

    def recipe(m, u, p, d):
        return {"code": 0, "data": {}}
    web, calls = _fake_web(monkeypatch, recipe)
    monkeypatch.setattr(web, "_wbi_keys", fake_keys)
    asyncio.run(web.reply_list(7))
    # 普通请求走 params
    assert calls[0]["params"]["oid"] == 7

    calls.clear()
    asyncio.run(web.get("/x/web-interface/wbi/index/top/feed/rcmd", {"ps": 12}, wbi=True))
    assert "w_rid=" in calls[0]["url"]
    assert "wts=" in calls[0]["url"]


def test_no_csrf_when_anonymous(monkeypatch):
    def recipe(m, u, p, d):
        return {"code": 0, "data": {}}
    web, calls = _fake_web(monkeypatch, recipe)
    web.cookies = {}
    asyncio.run(web.like("BV1"))
    assert "csrf" not in calls[0]["data"]


def test_nav_returns_data(monkeypatch):
    def recipe(m, u, p, d):
        return {"code": 0, "data": {"isLogin": True, "uname": "u"}}
    web, _ = _fake_web(monkeypatch, recipe)
    assert asyncio.run(web.nav())["uname"] == "u"


def test_http_error_becomes_bili_error(monkeypatch):
    async def boom(*a, **k):
        raise BiliError(-412, "拦截")

    web = BiliWeb({"SESSDATA": "s"})
    monkeypatch.setattr(web, "_request", boom)
    with pytest.raises(BiliError) as err:
        asyncio.run(web.video_view("BV1"))
    assert err.value.code == -412
