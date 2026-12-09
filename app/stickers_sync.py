"""QQ 收藏表情与本账号表情库的双向互补同步。

规则：
- 首次同步只做互补，不删除任何东西。
- 之后只有“上次同步时存在、这次某一侧确认消失”的条目才删除另一侧。
- 新出现的条目从有的一侧补到缺的一侧。
- 状态按账号保存在各自表情目录，绝不跨账号。
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import json
import logging
import time

import httpx

from .settings import Settings
from .stickers import StickerService

log = logging.getLogger(__name__)

_LOCKS: dict[str, asyncio.Lock] = {}


def _lock(account_id: str) -> asyncio.Lock:
    return _LOCKS.setdefault(account_id, asyncio.Lock())


class QQStickerSync:
    def __init__(self, account_id: str, settings: Settings, svc: StickerService, client):
        self.account_id = account_id
        self.settings = settings
        self.svc = svc
        self.client = client
        self.state_file = svc.root / "qq_sync.json"

    def _load_state(self) -> dict:
        try:
            data = json.loads(self.state_file.read_text(encoding="utf-8"))
            if isinstance(data, dict):
                return data
        except Exception:  # noqa: BLE001
            pass
        return {"initialized": False, "qq": {}, "local": {}}

    def _save_state(self, state: dict) -> None:
        state["updated_at"] = time.time()
        tmp = self.state_file.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(self.state_file)

    async def _download(self, url: str) -> bytes:
        url = str(url or "")
        if url.startswith("base64://"):
            return base64.b64decode(url[9:])
        async with httpx.AsyncClient(timeout=40, follow_redirects=True) as c:
            r = await c.get(url, headers={"User-Agent": "Novabot/0.1"})
            r.raise_for_status()
            return r.content

    @staticmethod
    def _compress_for_qq(path, target: int = 1_200_000) -> bytes | None:
        """QQ 收藏接口对过大图片会 fetch failed；给上传单独压一份，不动本地原图。"""
        try:
            from PIL import Image, ImageSequence

            with Image.open(path) as im:
                frames = []
                durations = []
                for frame in ImageSequence.Iterator(im) if getattr(im, "n_frames", 1) > 1 else [im]:
                    frames.append(frame.convert("RGBA").copy())
                    durations.append(int(frame.info.get("duration") or 80))
                if not frames:
                    return None
                for scale in (1.0, 0.85, 0.7, 0.55, 0.4):
                    w, h = frames[0].size
                    nw, nh = max(32, int(w * scale)), max(32, int(h * scale))
                    resized = [f.resize((nw, nh)) for f in frames]
                    for colors in (128, 96, 64):
                        pal = [f.convert("P", palette=Image.Palette.ADAPTIVE, colors=colors) for f in resized]
                        buf = io.BytesIO()
                        pal[0].save(
                            buf, format="GIF", save_all=len(pal) > 1,
                            append_images=pal[1:], duration=durations, loop=0,
                            optimize=True, disposal=2,
                        )
                        if buf.tell() <= target:
                            return buf.getvalue()
                return None
        except Exception as e:  # noqa: BLE001
            log.debug("压缩上传表情失败 %s: %s", path, e)
            return None

    async def _add_face(self, payload: str) -> str:
        """add_custom_face 偶发 fetch failed；给每个上传留间隔并重试。"""
        for attempt in range(1):
            try:
                r = await self.client.call(
                    "add_custom_face", {"file": payload}, timeout=10,
                )
                data = r.get("data") if isinstance(r, dict) else None
                eid = str((data or {}).get("emoji_id") or "") if isinstance(data, dict) else ""
                if eid:
                    return eid
            except Exception as e:  # noqa: BLE001
                log.debug("上传收藏表情失败（第 %s 次）：%s", attempt + 1, e)
            await asyncio.sleep(1.0 + attempt)
        return ""

    async def sync(self) -> dict:
        if not bool(self.settings.get("stickers.qq_sync", True)):
            return {"ok": True, "enabled": False, "message": "QQ 收藏同步未开启"}
        if self.client is None or not getattr(self.client, "connected", False):
            return {"ok": False, "error": "这个 QQ 还没连上，无法同步收藏表情"}
        async with _lock(self.account_id):
            try:
                resp = await self.client.call("fetch_custom_face_detail", {"count": 500}, timeout=60)
            except Exception as e:  # noqa: BLE001
                return {"ok": False, "error": f"读取 QQ 收藏失败：{e}"}
            details = resp.get("data") if isinstance(resp, dict) else None
            if not isinstance(details, list):
                return {"ok": False, "error": "协议端返回的收藏表情格式不对"}

            qq: dict[str, dict] = {}
            for d in details:
                md5 = str(d.get("md5") or "").lower().strip()
                eid = str(d.get("emoji_id") or "").strip()
                if not eid:
                    continue
                if not md5:
                    try:
                        md5 = hashlib.md5(await self._download(str(d.get("url") or ""))).hexdigest()
                    except Exception:  # noqa: BLE001
                        continue
                qq[md5] = {"emoji_id": eid, "desc": str(d.get("desc") or ""), "url": str(d.get("url") or "")}

            lib = self.svc._load()
            local = {str(x.get("md5") or ""): x for x in lib.get("items", []) if x.get("md5")}
            known_eids = {
                str(x.get("emoji_id")) for x in local.values() if x.get("emoji_id")
            }
            state = self._load_state()
            previous_qq = {str(k): str(v) for k, v in (state.get("qq") or {}).items()}
            previous_local = {str(k): str(v) for k, v in (state.get("local") or {}).items()}
            current_qq_ids = {str(v["emoji_id"]) for v in qq.values()}
            current_qq_by_id = {str(v["emoji_id"]): m for m, v in qq.items()}

            removed_local = removed_qq = 0
            if state.get("initialized"):
                # QQ 侧删了：本地也删（先确认本地还存在）
                for eid, md5 in previous_qq.items():
                    if eid not in current_qq_ids and md5 in local:
                        r = self.svc.delete(md5)
                        if r.get("ok"):
                            removed_local += 1
                            local.pop(md5, None)
                # 本地删了：QQ 也删（先确认 QQ 还存在）
                for md5, eid in previous_local.items():
                    if md5 not in local and eid and eid in current_qq_by_id:
                        try:
                            await self.client.call("delete_custom_face", {"emoji_id": eid}, timeout=30)
                            removed_qq += 1
                        except Exception as e:  # noqa: BLE001
                            log.warning("删除 QQ 收藏失败 %s: %s", eid, e)

            added_local = added_qq = failed = 0
            # QQ → 本地
            for md5, d in qq.items():
                if md5 in local:
                    if not local[md5].get("emoji_id"):
                        self.svc.set_emoji(md5, d["emoji_id"])
                        local[md5]["emoji_id"] = d["emoji_id"]
                    continue
                # 同一 QQ 收藏的远端 md5 可能因转码变化，按 emoji_id 对齐，不重复入库。
                if str(d.get("emoji_id") or "") in known_eids:
                    continue
                try:
                    data = await self._download(d["url"])
                    name = (d.get("desc") or "QQ表情")[:12]
                    r = self.svc.add_bytes(
                        data, name=name, source="qq_favorite", scope="shared",
                        origin_chat="qq_favorite",
                    )
                    if not r.get("ok"):
                        failed += 1
                        continue
                    md5b = str(r["item"].get("md5") or md5)
                    self.svc.set_emoji(md5b, d["emoji_id"])
                    local[md5b] = r["item"]
                    added_local += 1
                except Exception as e:  # noqa: BLE001
                    failed += 1
                    log.warning("同步 QQ 收藏到本地失败 %s: %s", md5, e)

            # 本地 → QQ
            qq_md5 = set(qq)
            upload_failed = dict(state.get("upload_failed") or {})
            now_ts = time.time()
            upload_budget = 30
            for md5, item in list(local.items()):
                if md5 in qq_md5:
                    upload_failed.pop(md5, None)
                    continue
                fail_info = upload_failed.get(md5)
                if isinstance(fail_info, dict) and int(fail_info.get("count") or 0) >= 3 and (now_ts - float(fail_info.get("ts") or 0)) < 86400:
                    continue
                if upload_budget <= 0:
                    break
                upload_budget -= 1
                fp = self.svc.root / str(item.get("file") or "")
                if not fp.is_file():
                    continue
                try:
                    # SnowLuma 的 add_custom_face 会 fetch 传入地址；file:// 和
                    # base64:// 它都不认。改走 Novabot 本机图片接口，让协议端直接 HTTP 取。
                    port = int(self.settings.get("server.port") or 19100)
                    from urllib.parse import quote

                    upload_md5 = md5
                    temp_md5 = ""
                    temp_added = False
                    if fp.stat().st_size > 1_500_000:
                        # GIF 压缩是重 CPU 操作，必须在后台线程执行，严禁阻塞 asyncio 事件循环
                        compressed = await asyncio.to_thread(self._compress_for_qq, fp)
                        if compressed:
                            temp = self.svc.add_bytes(
                                compressed, name="qqsync", source="qq_upload", scope="owner_only",
                            )
                            if temp.get("ok") and not temp.get("existed"):
                                temp_md5 = str((temp.get("item") or {}).get("md5") or "")
                                if temp_md5:
                                    temp_added = True
                                    upload_md5 = temp_md5
                    payload = (
                        f"http://127.0.0.1:{port}/api/stickers/image/{upload_md5}"
                        f"?account_id={quote(self.account_id)}"
                    )
                    panel_pw = str(self.settings.get("security.panel_password") or "").strip()
                    if panel_pw:
                        payload += f"&token={quote(panel_pw)}"
                    try:
                        eid = await self._add_face(payload)
                    finally:
                        if temp_added and temp_md5:
                            self.svc.delete(temp_md5)
                    if not eid:
                        failed += 1
                        prev_cnt = int((upload_failed.get(md5) or {}).get("count") or 0)
                        upload_failed[md5] = {"count": prev_cnt + 1, "ts": now_ts}
                        continue
                    upload_failed.pop(md5, None)
                    await asyncio.sleep(0.25)
                    self.svc.set_emoji(md5, eid)
                    qq[md5] = {"emoji_id": eid, "desc": str(item.get("name") or ""), "url": ""}
                    added_qq += 1
                except Exception as e:  # noqa: BLE001
                    failed += 1
                    prev_cnt = int((upload_failed.get(md5) or {}).get("count") or 0)
                    upload_failed[md5] = {"count": prev_cnt + 1, "ts": now_ts}
                    log.warning("同步本地表情到 QQ 失败 %s: %s", md5, e)

            # 以完成后两侧实际状态为下一次的基线
            lib2 = self.svc._load()
            local2 = {str(x.get("md5") or ""): x for x in lib2.get("items", []) if x.get("md5")}
            upload_failed = {m: v for m, v in upload_failed.items() if m in local2}
            self._save_state({
                "initialized": True,
                "qq": {str(v["emoji_id"]): m for m, v in qq.items()},
                "local": {m: str(x.get("emoji_id") or "") for m, x in local2.items()},
                "upload_failed": upload_failed,
            })
            return {
                "ok": True,
                "account_id": self.account_id,
                "qq": len(qq),
                "local": len(local2),
                "added_local": added_local,
                "added_qq": added_qq,
                "removed_local": removed_local,
                "removed_qq": removed_qq,
                "failed": failed,
            }


async def qq_sync_loop(gateway, db, interval: int = 300) -> None:
    """按账号独立轮询；只处理打开同步且已连接的账号。"""
    await asyncio.sleep(30)
    while True:
        try:
            accounts = list(getattr(gateway, "accounts", {}).values())
            for rt in accounts:
                try:
                    st = Settings(db, account_id=rt.id)
                    if not bool(st.get("stickers.qq_sync", True)):
                        continue
                    client = getattr(rt, "client", None)
                    if client is None or not getattr(client, "connected", False):
                        continue
                    svc = StickerService(db, st, rt.id)
                    await QQStickerSync(rt.id, st, svc, client).sync()
                except Exception as e:  # noqa: BLE001
                    log.warning("账号 %s 的 QQ 收藏同步失败：%s", getattr(rt, "id", "?"), e)
        except Exception as e:  # noqa: BLE001
            log.warning("QQ 收藏同步循环异常：%s", e)
        await asyncio.sleep(max(120, interval))
