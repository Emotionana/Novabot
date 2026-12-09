"""B 站 Web 接口的薄客户端。

只做四件事：带 Cookie 的请求、WBI 签名、CSRF、错误码归一。
业务逻辑一律不放在这里，方便接口变动时只改一个文件。
"""

from __future__ import annotations

import time
from typing import Any

import httpx

from ..bili import UA, wbi_sign

API = "https://api.bilibili.com"
PASSPORT = "https://passport.bilibili.com"
REFERER = "https://www.bilibili.com/"

# 这些 code 在"探测型"请求里不算异常，由调用方自己看 data
SOFT_CODES = (-101, 0)

ERRORS = {
    -1: "网络错误",
    -101: "未登录",
    -111: "csrf 校验失败",
    -352: "风控校验失败",
    -400: "请求参数错误",
    -403: "权限不足（可能需要在 App 里验证一次）",
    -404: "接口不存在",
    -412: "请求被拦截",
    -509: "请求过于频繁",
    -799: "请求过于频繁",
    12002: "评论区已关闭",
    12009: "没有权限（可能被拉黑）",
    12051: "评论被系统拦截",
    86038: "二维码已失效",
    86090: "已扫码，等待确认",
    86101: "未扫码",
}


def explain(code: int, message: str = "") -> str:
    base = ERRORS.get(int(code or 0), "")
    text = str(message or "").strip()
    if base and text:
        return f"{base}（{code} {text}）"
    if base:
        return f"{base}（{code}）"
    return text or f"B 站返回 {code}"


class BiliError(RuntimeError):
    def __init__(self, code: int, message: str = "", path: str = ""):
        self.code = int(code or 0)
        self.message = str(message or "")
        self.path = str(path or "")
        super().__init__(explain(self.code, self.message))

    @property
    def risk(self) -> bool:
        """是不是风控类错误——这类要熔断，不能重试。"""
        return self.code in (-352, -412, -403)


def parse_cookie(text: str) -> dict[str, str]:
    """'SESSDATA=xx; bili_jct=yy' → dict。容忍换行、多空格、结尾分号。"""
    out: dict[str, str] = {}
    for chunk in str(text or "").replace("\n", ";").split(";"):
        key, sep, value = chunk.strip().partition("=")
        if not sep:
            continue
        key = key.strip()
        value = value.strip().strip('"')
        if key and value:
            out[key] = value
    return out


def cookie_of(client: httpx.AsyncClient) -> dict[str, str]:
    return {c.name: c.value for c in client.cookies.jar}


def headers_for(referer: str = "") -> dict[str, str]:
    return {
        "User-Agent": UA,
        "Accept": "application/json, text/plain, */*",
        "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
        "Referer": referer or REFERER,
        "Origin": "https://www.bilibili.com",
    }


class BiliWeb:
    """一次会话一个实例，用完 `await close()`。"""

    def __init__(self, cookies: dict[str, str] | None = None, *, timeout: float = 15.0):
        self.cookies = dict(cookies or {})
        self.timeout = timeout
        self._client: httpx.AsyncClient | None = None
        self._wbi: tuple[str, str, float] | None = None

    async def __aenter__(self) -> BiliWeb:
        await self._ensure()
        return self

    async def __aexit__(self, *exc) -> None:
        await self.close()

    async def _ensure(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                timeout=self.timeout,
                follow_redirects=True,
                headers=headers_for(),
                cookies=self.cookies or None,
            )
        return self._client

    async def close(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    def jar(self) -> dict[str, str]:
        """当前 Cookie（含服务端 Set-Cookie 之后的）。"""
        if self._client is None:
            return dict(self.cookies)
        return cookie_of(self._client)

    @property
    def csrf(self) -> str:
        return str(self.cookies.get("bili_jct") or "")

    @property
    def logged_in(self) -> bool:
        return bool(self.cookies.get("SESSDATA"))

    # ---------- 底层 ----------

    async def _request(
        self,
        method: str,
        url: str,
        *,
        params: dict | None = None,
        data: dict | None = None,
        allow: tuple[int, ...] = (),
        referer: str = "",
    ) -> dict:
        client = await self._ensure()
        path = url.split("//", 1)[-1].split("/", 1)[-1]
        try:
            resp = await client.request(
                method, url, params=params, data=data, headers=headers_for(referer)
            )
        except httpx.HTTPError as e:
            raise BiliError(-1, str(e), path) from e
        if resp.status_code != 200:
            raise BiliError(-2, f"HTTP {resp.status_code}", path)
        try:
            payload = resp.json()
        except Exception as e:  # noqa: BLE001
            raise BiliError(-2, "返回不是 JSON（可能被风控拦截）", path) from e
        if not isinstance(payload, dict):
            raise BiliError(-3, "返回结构异常", path)
        code = int(payload.get("code") or 0)
        if code != 0 and code not in allow:
            raise BiliError(code, str(payload.get("message") or ""), path)
        return payload

    async def get(self, path: str, params: dict | None = None, *,
                  base: str = API, allow: tuple[int, ...] = (), referer: str = "",
                  wbi: bool = False) -> dict:
        if wbi:
            img, sub = await self._wbi_keys()
            query = wbi_sign(dict(params or {}), img, sub)
            return await self._request("GET", f"{base}{path}?{query}",
                                       allow=allow, referer=referer)
        return await self._request("GET", f"{base}{path}", params=params,
                                   allow=allow, referer=referer)

    async def post(self, path: str, form: dict | None = None, *,
                   base: str = API, allow: tuple[int, ...] = (), referer: str = "") -> dict:
        data = {k: v for k, v in (form or {}).items() if v is not None}
        if self.csrf and "csrf" not in data:
            data["csrf"] = self.csrf
        return await self._request("POST", f"{base}{path}", data=data,
                                   allow=allow, referer=referer)

    # ---------- WBI ----------

    async def _wbi_keys(self) -> tuple[str, str]:
        if self._wbi and time.time() - self._wbi[2] < 6 * 3600:
            return self._wbi[0], self._wbi[1]
        payload = await self._request("GET", API + "/x/web-interface/nav", allow=SOFT_CODES)
        wbi = (payload.get("data") or {}).get("wbi_img") or {}
        img = _key(wbi.get("img_url"))
        sub = _key(wbi.get("sub_url"))
        if not img or not sub:
            raise BiliError(-2, "拿不到 WBI 签名 key", "/x/web-interface/nav")
        self._wbi = (img, sub, time.time())
        return img, sub

    # ---------- 具体接口 ----------

    async def nav(self) -> dict:
        payload = await self._request("GET", API + "/x/web-interface/nav", allow=SOFT_CODES)
        return payload.get("data") or {}

    async def fingerprint(self) -> dict:
        """buvid3 / buvid4。拿不到就返回空，不影响主流程。"""
        try:
            payload = await self._request("GET", API + "/x/frontend/finger/spi",
                                          allow=SOFT_CODES)
        except BiliError:
            return {}
        data = payload.get("data") or {}
        return {"buvid3": str(data.get("b_3") or ""), "buvid4": str(data.get("b_4") or "")}

    async def video_view(self, bvid: str = "", aid: str | int = "") -> dict:
        params = {"bvid": bvid} if bvid else {"aid": aid}
        payload = await self._request("GET", API + "/x/web-interface/view", params=params)
        return payload.get("data") or {}

    async def video_relation(self, bvid: str) -> dict:
        payload = await self._request("GET", API + "/x/web-interface/archive/relation",
                                      params={"bvid": bvid}, allow=SOFT_CODES)
        return payload.get("data") or {}

    async def like(self, bvid: str, on: bool = True) -> dict:
        return await self.post("/x/web-interface/archive/like",
                               {"bvid": bvid, "like": 1 if on else 2},
                               referer=f"https://www.bilibili.com/video/{bvid}")

    async def reply_list(self, oid: int, *, page: int = 1, sort: int = 2) -> dict:
        payload = await self._request("GET", API + "/x/v2/reply",
                                      params={"type": 1, "oid": oid, "pn": page, "sort": sort})
        return payload.get("data") or {}

    async def reply_reply(self, oid: int, root: str, *, page: int = 1, size: int = 20) -> dict:
        """楼中楼：某条根评论下的回复。"""
        payload = await self._request(
            "GET", API + "/x/v2/reply/reply",
            params={"type": 1, "oid": int(oid), "root": root, "pn": page, "ps": size},
        )
        return payload.get("data") or {}

    async def reply_add(self, oid: int, message: str, *, root: str = "", parent: str = "") -> dict:
        form: dict[str, Any] = {"type": 1, "oid": int(oid), "message": message, "plat": 1}
        if root:
            form["root"] = root
        if parent:
            form["parent"] = parent
        payload = await self.post("/x/v2/reply/add", form,
                                  referer="https://www.bilibili.com/")
        return payload.get("data") or {}

    async def msg_reply(self, *, page: int = 1, size: int = 20) -> list[dict]:
        payload = await self._request("GET", API + "/x/msgfeed/reply",
                                      params={"pn": page, "ps": size}, allow=SOFT_CODES)
        data = payload.get("data") or {}
        items = data.get("items") or data.get("list") or []
        return [x for x in items if isinstance(x, dict)]


def _key(url: str) -> str:
    """从 wbi_img 的 URL 里取文件名（不含扩展名）。"""
    name = str(url or "").rsplit("/", 1)[-1]
    return name.split(".", 1)[0]
