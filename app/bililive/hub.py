"""直播模块门面：一个账号一条弹幕长连。

默认关闭；关着时 hub 只每 30 秒读一次开关，不连 WS、不占设备。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import time
import uuid
from collections import deque

from ..bilibili.auth import cookies_of
from ..bilibili.store import Store as BiliStore
from ..bilibili.store import ensure_schema as ensure_bili_schema
from .api import LiveAPI
from .audio import AudioRouter, list_output_devices
from .config import LiveConfig, day_key, parse_room, read
from .danmaku import DanmakuClient
from .obs import OBSClient
from .pipeline import Responder
from .speak import Speaker
from .store import Store, ensure_schema
from .stream import Streamer, find_ffmpeg

log = logging.getLogger(__name__)

SYNC_SEC = 30
RING = 80


class LiveSession:
    """一次直播连接（不是一场直播，连接断了就换一个）。"""

    def __init__(self, hub: LiveHub, account_id: str, room_id: str, mode: str):
        self.hub = hub
        self.account_id = account_id
        self.room_id = room_id
        self.mode = mode
        self.id = uuid.uuid4().hex[:12]
        self.events: deque[dict] = deque(maxlen=RING)
        self.counts: dict[str, int] = {}
        self.online = 0
        self.danmaku_count = 0
        self._db_budget = 0.0
        self.client = DanmakuClient(
            room_id, self._fetch, self._on_event,
            uid=self._mid(), buvid=self._buvid(),
        )
        self.responder = Responder(hub, self)
        self.obs: OBSClient | None = None
        self.warmup = {"total": 0, "done": 0}
        self._warm_task: asyncio.Task | None = None

    # ---------- 凭据 ----------

    def _credential(self) -> dict:
        return self.hub.bili_store.get_credential(self.account_id) or {}

    def _mid(self) -> str:
        return str(self._credential().get("mid") or "")

    def _buvid(self) -> str:
        return str(self._credential().get("buvid3") or "")

    # ---------- 生命周期 ----------

    async def start(self) -> None:
        self.hub.store.start_session(self.id, self.account_id, self.room_id, self.mode)
        self.client.start()
        self.responder.start()
        cfg = self.hub.config(self.account_id)
        if cfg.obs_ws_url and cfg.obs_text_source:
            self.obs = OBSClient(cfg.obs_ws_url, cfg.obs_ws_password, cfg.obs_text_source)
            asyncio.create_task(self.obs.connect(), name="live-obs-connect")
        self._warm_task = asyncio.create_task(self._warmup(cfg), name="live-warmup")

    async def stop(self, status: str = "done") -> None:
        await self.responder.stop()
        await self.client.stop()
        if self.obs is not None:
            await self.obs.close()
        task, self._warm_task = self._warm_task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        self.hub.store.finish_session(self.id, status=status)

    async def _warmup(self, cfg) -> None:
        """连上就先把常用语合成好，观众一进来就是 0 延迟。"""
        phrases = list(cfg.warmup_phrases)[:8]
        self.warmup = {"total": len(phrases), "done": 0}
        for phrase in phrases:
            try:
                await self.hub.speaker.render(self.account_id, phrase)
            except Exception as e:  # noqa: BLE001
                log.debug("预合成失败（%s）：%s", phrase, e)
            self.warmup["done"] += 1

    # ---------- 长连 ----------

    async def _fetch(self) -> dict:
        cookie = self.hub.cookies(self.account_id)
        if not cookie.get("SESSDATA"):
            raise RuntimeError("还没登录 B 站账号")
        api = LiveAPI(cookie)
        try:
            return await api.danmu_info(self.room_id)
        finally:
            await api.close()

    async def _on_event(self, event: dict) -> None:
        now = time.time()
        event["at"] = now
        kind = str(event.get("kind") or "")
        self.counts[kind] = self.counts.get(kind, 0) + 1
        if kind == "online":
            self.online = int(event.get("online") or 0)
            return
        if kind not in ("danmaku", "gift", "sc", "guard", "enter", "follow", "share"):
            return
        self.events.appendleft(dict(event))
        if kind in ("danmaku", "gift", "sc", "guard"):
            self.danmaku_count += 1
            self.hub.store.bump_session(self.id, "danmaku_count")

        # 回复队列不受写库限速影响：每条都要有机会被选中
        try:
            self.responder.on_event(event)
        except Exception as e:  # noqa: BLE001
            log.debug("回复队列入队失败：%s", e)

        # 大房间一秒几十条，写库要限速；内存里的事件不受影响
        if now - self._db_budget < 0.2:
            return
        self._db_budget = now
        try:
            self.hub.store.add_danmaku(
                self.account_id, self.id,
                uid=str(event.get("uid") or ""),
                uname=str(event.get("uname") or ""),
                text=str(event.get("text") or ""),
                kind=kind,
                price=int(event.get("price") or 0),
            )
        except Exception as e:  # noqa: BLE001
            log.debug("写弹幕失败：%s", e)

    def snapshot(self) -> dict:
        return {
            "session_id": self.id,
            "connected": bool(self.client.connected),
            "auth_ok": bool(self.client.auth_ok),
            "online": self.online,
            "danmaku_count": self.danmaku_count,
            "counts": dict(self.counts),
            "errors": self.client.errors,
            "last_event_at": self.client.last_event_at,
            "events": list(self.events)[:30],
            "mode": self.mode,
            "reply": self.responder.snapshot(),
            "warmup": dict(self.warmup),
            "obs": self.obs.status() if self.obs is not None else {
                "configured": False, "connected": False, "source": "", "sent": 0, "error": ""
            },
        }


class _DemoSession:
    """没连弹幕时用来试跑回复链路的假会话。"""

    def __init__(self, hub, account_id: str):
        self.hub = hub
        self.account_id = account_id
        self.id = "demo"
        self.obs = None
        self.mode = "demo"


class LiveHub:
    def __init__(self, db, persona=None, cfg=None, voice=None):
        self.db = db
        self.persona = persona
        self.cfg = cfg
        self.voice = voice
        self.store = Store(db)
        self.bili_store = BiliStore(db)
        ensure_schema(db)
        # 共用 B 站账号表：直播模块单独起来时也要能建，不能依赖刷视频模块先启动
        ensure_bili_schema(db)
        self.sessions: dict[str, LiveSession] = {}
        self._want: dict[str, bool] = {}
        self._blocked: set[str] = set()
        self._muted: dict[str, bool] = {}
        self.audio = AudioRouter(self)
        self.speaker = Speaker(self)
        self.streamers: dict[str, Streamer] = {}
        self._task: asyncio.Task | None = None
        self._stop = False
        self._last_prune = ""

    # ---------- 基础 ----------

    def settings(self, account_id: str = ""):
        from ..settings import Settings

        return Settings(self.db, account_id=account_id or "")

    def config(self, account_id: str = "") -> LiveConfig:
        return read(self.settings(account_id))

    def day(self, account_id: str = "") -> str:
        return day_key(self.settings(account_id))

    def cookies(self, account_id: str = "") -> dict[str, str]:
        cred = self.bili_store.get_credential(account_id or "")
        return cookies_of(cred) if cred else {}

    def logged_in(self, account_id: str = "") -> bool:
        cred = self.bili_store.get_credential(account_id or "")
        return bool(cred and cred.get("status") == "ok" and cred.get("sessdata"))

    def account_ids(self) -> list[str]:
        ids: list[str] = [""]
        try:
            rows = self.db.query(
                "SELECT id FROM accounts WHERE id != 'default' ORDER BY sort_order, created_at"
            )
            ids += [str(r["id"]) for r in rows]
        except Exception as e:  # noqa: BLE001
            log.debug("读账号列表失败：%s", e)
        return ids

    # ---------- 生命周期 ----------

    async def start(self) -> None:
        if self._task is not None and not self._task.done():
            return
        self._stop = False
        self._task = asyncio.create_task(self._loop(), name="live-hub")
        log.info("B 站直播模块已加载（默认关闭）")

    async def stop(self) -> None:
        self._stop = True
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        for account_id in list(self.sessions):
            await self.disconnect(account_id)
        for account_id in list(self.streamers):
            await self.stop_stream(account_id)
        self.audio.shutdown()

    async def _loop(self) -> None:
        while not self._stop:
            try:
                await self.sync()
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                log.warning("直播模块同步失败：%s", e)
            await asyncio.sleep(SYNC_SEC)

    async def sync(self) -> None:
        self.prune_once_a_day()
        for account_id in self.account_ids():
            try:
                cfg = self.config(account_id)
                if not cfg.enabled:
                    self._blocked.discard(account_id)
                    if account_id in self.streamers:
                        await self.stop_stream(account_id)
                should = (
                    cfg.enabled and bool(cfg.room_id)
                    and account_id not in self._blocked
                    and bool(cfg.auto_connect or self._want.get(account_id))
                    and self.logged_in(account_id)
                )
                if should and account_id not in self.sessions:
                    await self.connect(account_id)
                elif not should and account_id in self.sessions:
                    await self.disconnect(account_id)
            except Exception as e:  # noqa: BLE001
                log.debug("直播账号 %s 同步失败：%s", account_id, e)

    def prune_once_a_day(self) -> None:
        day = time.strftime("%Y-%m-%d")
        if day == self._last_prune:
            return
        self._last_prune = day
        for account_id in set(self.account_ids()) | set(self.store_accounts()):
            try:
                cfg = self.config(account_id)
                self.store.prune(account_id, cfg.log_retention_days)
            except Exception as e:  # noqa: BLE001
                log.debug("清理直播记录失败（%s）：%s", account_id, e)

    def store_accounts(self) -> list[str]:
        rows = self.db.query("SELECT DISTINCT account_id FROM live_session")
        return [str(r["account_id"]) for r in rows]

    # ---------- 连接 ----------

    async def connect(self, account_id: str = "") -> dict:
        if account_id in self.sessions:
            return {"ok": True, "message": "已经连着"}
        cfg = self.config(account_id)
        if not cfg.enabled:
            raise ValueError("模块还没启用")
        if not cfg.room_id:
            raise ValueError("还没绑定直播间")
        if not self.logged_in(account_id):
            raise ValueError("还没登录 B 站账号")
        session = LiveSession(self, account_id, cfg.room_id, cfg.mode)
        await session.start()
        self.sessions[account_id] = session
        self._want[account_id] = True
        self._blocked.discard(account_id)
        self.audio.ensure(cfg)
        return {"ok": True, "session_id": session.id}

    async def disconnect(self, account_id: str = "") -> dict:
        self._want[account_id] = False
        self._blocked.add(account_id)
        session = self.sessions.pop(account_id, None)
        if session is not None:
            await session.stop("stopped")
        if not self.sessions:
            self.audio.shutdown()
        return {"ok": True}

    # ---------- 说话 ----------

    async def say(self, account_id: str = "", text: str = "", *, source: str = "manual") -> dict:
        cfg = self.config(account_id)
        if not cfg.enabled:
            raise ValueError("模块还没启用")
        if self.voice is None:
            raise ValueError("语音服务没起来")
        return await self.speaker.say(account_id, text, source=source)

    def devices(self) -> list[dict]:
        return list_output_devices()

    # ---------- 模拟弹幕（没登录也能试语音） ----------

    async def simulate(self, account_id: str = "", *, kind: str = "danmaku",
                       uname: str = "测试观众", text: str = "主播好",
                       reply: str = "") -> dict:
        cfg = self.config(account_id)
        if not cfg.enabled:
            raise ValueError("模块还没启用")
        if reply:
            out = await self.speaker.say(account_id, reply, source="simulate")
            return {"ok": True, "spoken": reply, "ms": out["ms"],
                    "latency_ms": out["latency_ms"], "cached": out["cached"]}

        session = self.sessions.get(account_id)
        responder = session.responder if session is not None else Responder(
            self, _DemoSession(self, account_id)
        )
        event = {
            "kind": kind if kind in ("danmaku", "gift", "sc", "guard") else "danmaku",
            "uid": "demo", "uname": str(uname or "测试观众"),
            "text": str(text or ""), "price": 100 if kind == "gift" else 0,
            "at": time.time(),
        }
        responder.on_event(event)
        await responder._round()
        return {
            "ok": True,
            "reply": responder.last_reply,
            "reason": responder.last_reason,
            "skipped": responder.skipped,
            "dry_run": bool(cfg.dry_run),
            "snapshot": responder.snapshot(),
        }

    # ---------- 静音 ----------

    def muted(self, account_id: str = "") -> bool:
        return bool(self._muted.get(account_id or ""))

    def set_mute(self, account_id: str = "", on: bool = True) -> dict:
        account_id = account_id or ""
        self._muted[account_id] = bool(on)
        if on:
            self.audio.bus.clear()
            session = self.sessions.get(account_id)
            if session is not None:
                session.responder.queue.clear()
        return {"ok": True, "muted": bool(on)}

    # ---------- 统计 ----------

    def today_stats(self, account_id: str = "") -> dict:
        from datetime import datetime

        start = datetime.now().replace(hour=0, minute=0, second=0, microsecond=0).timestamp()
        row = self.db.query_one(
            "SELECT COUNT(*) AS n, COALESCE(SUM(danmaku_count),0) AS d,"
            " COALESCE(SUM(reply_count),0) AS r, COALESCE(SUM(spoken_sec),0) AS s"
            " FROM live_session WHERE account_id = ? AND started_at >= ?",
            [account_id or "", start],
        )
        if row is None:
            return {"sessions": 0, "danmaku": 0, "replies": 0, "spoken_sec": 0.0}
        return {
            "sessions": int(row["n"] or 0),
            "danmaku": int(row["d"] or 0),
            "replies": int(row["r"] or 0),
            "spoken_sec": round(float(row["s"] or 0), 1),
        }

    def stats(self, account_id: str = "", days: int = 7) -> list[dict]:
        import time as _time

        since = _time.time() - max(1, min(30, int(days))) * 86400
        rows = self.db.query(
            "SELECT date(started_at, 'unixepoch', 'localtime') AS day,"
            " COUNT(*) AS sessions,"
            " COALESCE(SUM(danmaku_count),0) AS danmaku,"
            " COALESCE(SUM(reply_count),0) AS replies,"
            " COALESCE(SUM(spoken_sec),0) AS spoken_sec"
            " FROM live_session WHERE account_id = ? AND started_at >= ?"
            " GROUP BY day ORDER BY day DESC",
            [account_id or "", since],
        )
        return [dict(r) for r in rows]

    # ---------- 独立推流 ----------

    async def start_stream(self, account_id: str = "") -> dict:
        cfg = self.config(account_id)
        if not cfg.enabled:
            raise ValueError("模块还没启用")
        if cfg.mode != "standalone":
            raise ValueError("先把「直播模式」切到独立直播")
        if not find_ffmpeg():
            raise ValueError("没有 ffmpeg：装 ffmpeg 或 pip install imageio-ffmpeg")
        if not cfg.stream_url:
            raise ValueError("还没填推流地址/推流码")
        if account_id in self.streamers:
            return {"ok": True, "message": "已经在推流"}
        streamer = Streamer(self, account_id)
        await streamer.start()
        self.streamers[account_id] = streamer
        self.audio.begin_stream()
        return {"ok": True}

    async def stop_stream(self, account_id: str = "") -> dict:
        streamer = self.streamers.pop(account_id, None)
        if streamer is not None:
            await streamer.stop()
        if not self.streamers:
            self.audio.end_stream()
        return {"ok": True}

    def stream_status(self, account_id: str = "") -> dict:
        streamer = self.streamers.get(account_id)
        if streamer is not None:
            return streamer.status()
        return {"running": False, "uptime_sec": 0, "restarts": 0, "bytes": 0,
                "subtitle": "", "error": "", "ffmpeg": bool(find_ffmpeg())}

    # ---------- 绑定 ----------

    async def bind(self, account_id: str, room_text: str) -> dict:
        room = parse_room(room_text)
        if not room:
            raise ValueError("房间号不对，填数字或直播间链接")
        cookie = self.cookies(account_id)
        if not cookie.get("SESSDATA"):
            raise ValueError("还没登录 B 站账号")
        api = LiveAPI(cookie)
        try:
            init = await api.room_init(room)
            real = str(init.get("room_id") or room)
            info = await api.room_info(real)
            try:
                anchor = await api.anchor(real)
            except Exception:  # noqa: BLE001
                anchor = {}
        finally:
            await api.close()
        self.store.save_room(
            account_id,
            room_id=real,
            uid=str(info.get("uid") or anchor.get("uid") or ""),
            uname=str(anchor.get("uname") or ""),
            title=str(info.get("title") or ""),
            area_id=int(info.get("area_id") or 0),
            is_live=int(info.get("live_status") or 0),
        )
        self.settings(account_id).set("live.room_id", real)
        return {"ok": True, "room_id": real, "title": str(info.get("title") or ""),
                "uname": str(anchor.get("uname") or "")}

    # ---------- 状态 ----------

    def has_llm(self, account_id: str = "") -> bool:
        """能不能自动生成回复。DSH Agent 也算——用固定会话 + 压缩策略。"""
        try:
            settings = self.settings(account_id)
            if bool(settings.get("llm.agent_enabled")) and (
                str(settings.get("llm.agent_endpoint") or "").strip()
                or str(settings.get("llm.agent_type") or "").strip().lower() == "antigravity"
            ):
                return True
            if str(settings.get("live.llm_model") or "").strip():
                return True
            if str(settings.get("llm.cheap") or "").strip():
                return True
            return bool(settings.get("llm.default"))
        except Exception:  # noqa: BLE001
            return False

    def status(self, account_id: str = "") -> dict:
        account_id = account_id or ""
        cfg = self.config(account_id)
        room = self.store.room(account_id) or {}
        session = self.sessions.get(account_id)
        snap = session.snapshot() if session is not None else {}
        return {
            "ok": True,
            "account_id": account_id,
            "enabled": cfg.enabled,
            "mode": cfg.mode,
            "dry_run": cfg.dry_run,
            "logged_in": self.logged_in(account_id),
            "room_id": cfg.room_id,
            "room": {
                "room_id": str(room.get("room_id") or ""),
                "uid": str(room.get("uid") or ""),
                "uname": str(room.get("uname") or ""),
                "title": str(room.get("title") or ""),
                "is_live": int(room.get("is_live") or 0),
            },
            "bound": bool(room.get("room_id")),
            "connected": bool(snap.get("connected")),
            "auth_ok": bool(snap.get("auth_ok")),
            "online": int(snap.get("online") or 0),
            "danmaku_count": int(snap.get("danmaku_count") or 0),
            "counts": snap.get("counts") or {},
            "errors": int(snap.get("errors") or 0),
            "last_event_at": float(snap.get("last_event_at") or 0),
            "events": snap.get("events") or [],
            "session_id": snap.get("session_id") or "",
            "reply": snap.get("reply") or {},
            "warmup": snap.get("warmup") or {"total": 0, "done": 0},
            "obs": snap.get("obs") or {},
            "muted": self.muted(account_id),
            "today": self.today_stats(account_id),
            "replies": self.store.recent_replies(account_id, 10),
            "has_llm": self.has_llm(account_id),
            "last_session": self.store.last_session(account_id) or {},
            "tts_ready": bool(self.voice is not None),
            "audio": self.audio.status(),
            "audio_ready": bool(self.audio.active_mode),
            "stream": self.stream_status(account_id),
            "stream_ready": bool(self.streamers.get(account_id)),
            "stream_configured": bool(cfg.stream_url),
        }
