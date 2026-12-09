"""扫码登录与登录态维护。

流程：passport 生成二维码 → 前端显示 → 每 2 秒轮询 → 成功后把
Set-Cookie 里的 SESSDATA / bili_jct / DedeUserID 落库，再补 buvid3/4。

不在这里做 RSA 自动续期（`correspondPath`）：接口易变、收益低，
过期就重新扫码，页面会明确提示。
"""

from __future__ import annotations

import base64
import io
import logging
import time

from .api import PASSPORT, BiliError, BiliWeb, parse_cookie
from .store import Store

log = logging.getLogger(__name__)

QR_STAGES = {0: "ok", 86038: "expired", 86090: "scaned", 86101: "wait"}

REQUIRED = ("SESSDATA", "bili_jct")
COOKIE_KEEP = (
    "SESSDATA", "bili_jct", "DedeUserID", "DedeUserID__ckMd5", "sid",
    "buvid3", "buvid4", "b_nut", "_uuid", "bili_ticket", "bili_ticket_expires",
)


def cookies_of(cred: dict) -> dict[str, str]:
    """把库里的凭据拼成 Cookie 字典；老字段兜底。"""
    cookie = dict(cred.get("cookie") or {})
    pairs = {
        "SESSDATA": cred.get("sessdata"),
        "bili_jct": cred.get("bili_jct"),
        "DedeUserID": cred.get("dedeuserid"),
        "buvid3": cred.get("buvid3"),
        "buvid4": cred.get("buvid4"),
    }
    for key, value in pairs.items():
        if value and not cookie.get(key):
            cookie[key] = str(value)
    return {k: v for k, v in cookie.items() if v}


def keep_cookies(raw: dict[str, str]) -> dict[str, str]:
    return {k: v for k, v in raw.items() if k in COOKIE_KEEP or k.startswith("bili_")}


def qr_svg(url: str) -> str:
    """二维码画成 SVG data-uri。没装 segno 就返回空串，前端退回显示链接。"""
    try:
        import segno
    except Exception:  # noqa: BLE001
        return ""
    try:
        buf = io.BytesIO()
        segno.make(url, error="m").save(buf, kind="svg", scale=4, border=2, xmldecl=False)
        return "data:image/svg+xml;base64," + base64.b64encode(buf.getvalue()).decode()
    except Exception as e:  # noqa: BLE001
        log.debug("生成二维码失败：%s", e)
        return ""


class AuthService:
    def __init__(self, store: Store, account_id: str):
        self.store = store
        self.account_id = account_id

    # ---------- 读 ----------

    def credential(self) -> dict | None:
        return self.store.get_credential(self.account_id)

    def cookies(self) -> dict[str, str]:
        cred = self.credential()
        return cookies_of(cred) if cred else {}

    async def client(self) -> BiliWeb | None:
        cookie = self.cookies()
        if not cookie.get("SESSDATA"):
            return None
        return BiliWeb(cookie)

    def logged_in(self) -> bool:
        cred = self.credential()
        return bool(cred and cred.get("status") == "ok" and cred.get("sessdata"))

    def logged_in_at(self) -> float:
        cred = self.credential()
        return float((cred or {}).get("logged_in_at") or 0)

    # ---------- 扫码 ----------

    async def qr(self) -> dict:
        async with BiliWeb() as web:
            payload = await web.get("/x/passport-login/web/qrcode/generate",
                                    base=PASSPORT, allow=(-101, 0))
        data = payload.get("data") or {}
        url = str(data.get("url") or "")
        key = str(data.get("qrcode_key") or "")
        if not url or not key:
            raise BiliError(-2, "B 站没有返回二维码", "/qrcode/generate")
        return {
            "ok": True,
            "url": url,
            "key": key,
            "svg": qr_svg(url),
            "expires_in": 180,
        }

    async def poll(self, key: str) -> dict:
        key = str(key or "").strip()
        if not key:
            raise ValueError("缺少 qrcode_key")
        web = BiliWeb()
        try:
            payload = await web.get("/x/passport-login/web/qrcode/poll",
                                    params={"qrcode_key": key},
                                    base=PASSPORT, allow=(-101, 0))
            data = payload.get("data") or {}
            code = int(data.get("code") or 0)
            stage = QR_STAGES.get(code, "wait")
            if stage != "ok":
                return {"ok": True, "stage": stage,
                        "message": str(data.get("message") or "")}
            raw = web.jar()
            if not raw.get("SESSDATA"):
                return {"ok": False, "stage": "fail", "error": "扫码成功但没拿到 SESSDATA"}
            nav = await web.nav()
            if not nav.get("isLogin"):
                return {"ok": False, "stage": "fail", "error": "扫码后仍显示未登录"}
            fp = await web.fingerprint()
            self.store.save_credential(
                self.account_id,
                mid=str(nav.get("mid") or raw.get("DedeUserID") or ""),
                uname=str(nav.get("uname") or ""),
                face=str(nav.get("face") or ""),
                cookie=keep_cookies(raw),
                buvid3=str(fp.get("buvid3") or raw.get("buvid3") or ""),
                buvid4=str(fp.get("buvid4") or raw.get("buvid4") or ""),
                status="ok",
            )
            return {
                "ok": True, "stage": "ok",
                "mid": str(nav.get("mid") or ""),
                "uname": str(nav.get("uname") or ""),
                "face": str(nav.get("face") or ""),
            }
        finally:
            await web.close()

    # ---------- 手动 Cookie ----------

    async def save_cookie(self, text: str) -> dict:
        cookie = keep_cookies(parse_cookie(text))
        if not cookie.get("SESSDATA"):
            raise ValueError("Cookie 里没有 SESSDATA，复制完整一点（含 bili_jct）")
        web = BiliWeb(cookie)
        try:
            nav = await web.nav()
            if not nav.get("isLogin"):
                raise ValueError("Cookie 无效或已过期")
            fp = await web.fingerprint()
        finally:
            await web.close()
        self.store.save_credential(
            self.account_id,
            mid=str(nav.get("mid") or cookie.get("DedeUserID") or ""),
            uname=str(nav.get("uname") or ""),
            face=str(nav.get("face") or ""),
            cookie=cookie,
            buvid3=str(fp.get("buvid3") or cookie.get("buvid3") or ""),
            buvid4=str(fp.get("buvid4") or cookie.get("buvid4") or ""),
            status="ok",
        )
        return {"ok": True, "mid": str(nav.get("mid") or ""),
                "uname": str(nav.get("uname") or ""), "face": str(nav.get("face") or "")}

    # ---------- 检查 / 退出 ----------

    async def check(self) -> dict:
        cred = self.credential()
        if not cred or not cred.get("sessdata"):
            return {"ok": True, "status": "none"}
        if cred.get("status") == "expired":
            return {"ok": True, "status": "expired"}
        web = BiliWeb(cookies_of(cred))
        try:
            nav = await web.nav()
        except BiliError as e:
            if e.code == -101:
                self.store.mark_credential(self.account_id, "expired", "登录过期")
                return {"ok": True, "status": "expired"}
            log.debug("检查 B 站登录态失败：%s", e)
            return {"ok": False, "status": cred.get("status") or "unknown", "error": str(e)}
        finally:
            await web.close()
        if not nav.get("isLogin"):
            self.store.mark_credential(self.account_id, "expired", "登录过期")
            return {"ok": True, "status": "expired"}
        self.store.touch_credential(
            self.account_id,
            uname=str(nav.get("uname") or ""),
            face=str(nav.get("face") or ""),
            mid=str(nav.get("mid") or ""),
            status="ok",
            note="",
        )
        return {"ok": True, "status": "ok",
                "mid": str(nav.get("mid") or ""), "uname": str(nav.get("uname") or "")}

    def logout(self) -> dict:
        self.store.delete_credential(self.account_id)
        return {"ok": True}

    # ---------- 养护期 ----------

    def warmup_left(self, days: int, now: float | None = None) -> float:
        """距离养护期结束还剩多少秒；<=0 表示已经过了。"""
        if days <= 0:
            return 0.0
        started = self.logged_in_at()
        if not started:
            return 0.0
        now = float(now or time.time())
        return max(0.0, started + days * 86400 - now)
