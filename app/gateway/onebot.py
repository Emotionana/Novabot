"""OneBot v11 接入。

只认协议，不认实现。SnowLuma / NapCat / Lagrange / LLOneBot 都能接。

两种连接方向：
  正向 WS（reverse=True）   我们开服务，它连过来
  反向 WS（reverse=False）  我们是客户端，去连它

发消息这块是核心：收到 → 处理 → 发出去，缺一环就断。
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import json
import logging
import random
import time
from dataclasses import dataclass, replace
from pathlib import Path

log = logging.getLogger(__name__)


def encoded_image_segment(path: str) -> dict:
    """把本地图片编码进 OneBot image 段；协议端读不到本机路径。"""
    raw = Path(str(path)).read_bytes()
    return {
        "type": "image",
        "data": {
            "file": "base64://" + base64.b64encode(raw).decode(),
            "sub_type": 1,
        },
    }


# ---------------------------------------------------------------------------
# 不同实现的字段差异
# ---------------------------------------------------------------------------

IMPL_PROFILES: dict[str, dict] = {
    "snowluma": {
        "name": "SnowLuma",
        "card_path": "sender.card",
        "array_format": True,
        "auth_mode": "header",
        "default_url": "ws://127.0.0.1:6700",
        "default_listen": "",
        "default_reverse": False,
        "heartbeat_sec": 30,
        "reconnect_sec": 5,
        "extra_headers": {},
    },
    "napcat": {
        "name": "NapCat",
        "card_path": "sender.card",
        "array_format": True,
        "auth_mode": "header",
        "default_url": "ws://127.0.0.1:3001",
        "default_listen": "",
        "default_reverse": False,
        "heartbeat_sec": 30,
        "reconnect_sec": 5,
        "extra_headers": {},
    },
    "lagrange": {
        "name": "Lagrange.OneBot",
        "card_path": "sender.card",
        "array_format": True,
        "auth_mode": "header",
        "default_url": "ws://127.0.0.1:8081",
        "default_listen": "",
        "default_reverse": False,
        "heartbeat_sec": 30,
        "reconnect_sec": 5,
        "extra_headers": {},
    },
    "llonebot": {
        "name": "LLOneBot",
        "card_path": "card",
        "array_format": True,
        "auth_mode": "header",
        "default_url": "ws://127.0.0.1:3001",
        "default_listen": "",
        "default_reverse": False,
        "heartbeat_sec": 30,
        "reconnect_sec": 5,
        "extra_headers": {},
    },
    "go-cqhttp": {
        "name": "go-cqhttp",
        "card_path": "sender.card",
        "array_format": False,
        "auth_mode": "header",
        "default_url": "ws://127.0.0.1:6700",
        "default_listen": "",
        "default_reverse": False,
        "heartbeat_sec": 30,
        "reconnect_sec": 5,
        "extra_headers": {},
    },
    "custom": {
        "name": "其他（自定义）",
        "card_path": "sender.card",
        "array_format": True,
        "auth_mode": "both",
        "default_url": "ws://127.0.0.1:3001",
        "default_listen": "ws://127.0.0.1:6700",
        "default_reverse": False,
        "heartbeat_sec": 30,
        "reconnect_sec": 5,
        "extra_headers": {},
    },
}

CUSTOM_PROFILES: dict[str, dict] = {}
_CUSTOM_META_KEY = "gateway.custom_impls"


def _normalize_profile(impl_id: str, raw: dict) -> dict:
    auth_mode = str(raw.get("auth_mode") or "both").strip().lower()
    if auth_mode not in ("header", "query", "both"):
        auth_mode = "both"
    extra_headers = raw.get("extra_headers")
    clean_headers: dict[str, str] = {}
    if isinstance(extra_headers, dict):
        for k, v in extra_headers.items():
            ks = str(k or "").strip()
            if ks:
                clean_headers[ks] = str(v or "")
    return {
        "name": str(raw.get("name") or impl_id).strip() or impl_id,
        "card_path": str(raw.get("card_path") or "sender.card").strip() or "sender.card",
        "array_format": bool(raw.get("array_format", True)),
        "auth_mode": auth_mode,
        "default_url": str(raw.get("default_url") or "").strip(),
        "default_listen": str(raw.get("default_listen") or "").strip(),
        "default_reverse": bool(raw.get("default_reverse", False)),
        "heartbeat_sec": max(5, min(300, int(raw.get("heartbeat_sec") or 30))),
        "reconnect_sec": max(1, min(120, int(raw.get("reconnect_sec") or 5))),
        "extra_headers": clean_headers,
    }


def load_custom_profiles(db) -> dict[str, dict]:
    """从 SQLite meta 表加载用户自定义网关协议配置并同步到内存。"""
    if db is None:
        return dict(CUSTOM_PROFILES)
    loaded: dict[str, dict] = {}
    try:
        row = db.query_one("SELECT v FROM meta WHERE k = ?", [_CUSTOM_META_KEY])
        if row and row["v"]:
            data = json.loads(row["v"])
            if isinstance(data, dict):
                for k, v in data.items():
                    cid = str(k or "").strip().lower()
                    if cid and isinstance(v, dict):
                        loaded[cid] = _normalize_profile(cid, v)
    except Exception:  # noqa: BLE001
        return dict(CUSTOM_PROFILES)
    CUSTOM_PROFILES.clear()
    CUSTOM_PROFILES.update(loaded)
    return dict(CUSTOM_PROFILES)


def save_custom_profile(db, impl_id: str, data: dict) -> dict:
    import re as _re

    cid = str(impl_id or "").strip().lower()
    if not _re.match(r"^[a-z0-9][a-z0-9_-]{0,31}$", cid):
        raise ValueError("协议 ID 只能包含小写字母、数字、- 和 _，长度 1~32")
    if cid in IMPL_PROFILES and cid != "custom":
        raise ValueError(f"内置协议 {cid} 不可覆盖，请换一个新的自定义协议 ID")
    cur = load_custom_profiles(db)
    prof = _normalize_profile(cid, data)
    cur[cid] = prof
    if db is not None:
        db.execute(
            "INSERT OR REPLACE INTO meta (k, v, updated_at) VALUES (?, ?, ?)",
            [_CUSTOM_META_KEY, json.dumps(cur, ensure_ascii=False), time.time()],
        )
    CUSTOM_PROFILES.clear()
    CUSTOM_PROFILES.update(cur)
    return {"id": cid, "name": prof["name"], "builtin": cid in IMPL_PROFILES, "custom": True, "profile": prof}


def delete_custom_profile(db, impl_id: str) -> bool:
    cid = str(impl_id or "").strip().lower()
    if cid in IMPL_PROFILES and cid != "custom":
        raise ValueError(f"内置协议 {cid} 不能删除")
    cur = load_custom_profiles(db)
    if cid not in cur:
        return False
    cur.pop(cid, None)
    if db is not None:
        db.execute(
            "INSERT OR REPLACE INTO meta (k, v, updated_at) VALUES (?, ?, ?)",
            [_CUSTOM_META_KEY, json.dumps(cur, ensure_ascii=False), time.time()],
        )
    CUSTOM_PROFILES.clear()
    CUSTOM_PROFILES.update(cur)
    return True


def list_all_profiles(db=None) -> list[dict]:
    if db is not None:
        load_custom_profiles(db)
    items: list[dict] = []
    for k, base_prof in IMPL_PROFILES.items():
        prof = CUSTOM_PROFILES.get(k, base_prof)
        items.append({
            "id": k,
            "name": str(prof.get("name") or k),
            "builtin": True,
            "custom": k in CUSTOM_PROFILES,
            "profile": dict(prof),
        })
    for k, prof in CUSTOM_PROFILES.items():
        if k in IMPL_PROFILES:
            continue
        items.append({
            "id": k,
            "name": str(prof.get("name") or k),
            "builtin": False,
            "custom": True,
            "profile": dict(prof),
        })
    return items


def profile_of(name: str) -> dict:
    key = str(name or "").strip().lower()
    if key in CUSTOM_PROFILES:
        return CUSTOM_PROFILES[key]
    if key in IMPL_PROFILES:
        return IMPL_PROFILES[key]
    if "custom" in CUSTOM_PROFILES:
        return CUSTOM_PROFILES["custom"]
    return IMPL_PROFILES["custom"]


# ---------------------------------------------------------------------------
# 连接
# ---------------------------------------------------------------------------


@dataclass
class OneBotConfig:
    bot_qq: str = ""
    url: str = ""              # 反向模式：去连这个
    listen: str = ""           # 正向模式：在这听
    token: str = ""
    impl: str = "snowluma"
    reverse: bool = False      # True = 我们开服务
    reconnect_sec: int = 5
    reconnect_max: int = 60    # 退避上限
    heartbeat_sec: int = 30
    max_failures: int = 20     # 连续失败这么多次就停


class OneBotError(Exception):
    pass


class OneBotClient:
    """一个账号一个客户端。

    只管连接和收发，不碰业务逻辑。
    """

    # 单连接最多同时挂着多少条事件。超了丢新的——被刷屏时优先保住进程。
    MAX_PENDING_EVENTS = 200

    def __init__(self, cfg: OneBotConfig, *, on_event=None):
        self.cfg = cfg
        self.on_event = on_event

        self.ws = None
        self.connected = False
        self.self_id = cfg.bot_qq
        self.failures = 0
        self.last_error = ""
        self.last_connected_at = 0.0
        self._pending: dict[str, asyncio.Future] = {}
        self.send_guard = None  # 可选：返回 False 时只记录，不真正发出
        self._echo_seq = 0
        self.dropped = 0
        self._stop = asyncio.Event()
        self.group_batch_seconds = 2.0
        self.group_batch_seconds_fn = None
        self._group_batches: dict[str, dict] = {}
        self._group_batch_tasks: dict[str, asyncio.Task] = {}
        self._task: asyncio.Task | None = None
        # 事件处理不能堵在读循环里（发消息要等 echo，而 echo 只能由读循环读到）。
        # 所以事件派生成任务跑；同一会话仍串行，避免回复顺序错乱。
        self._dispatch_tasks: set[asyncio.Task] = set()
        self._chat_locks: dict[str, asyncio.Lock] = {}
        self._inflight = asyncio.Semaphore(32)
        self.profile = profile_of(cfg.impl)

    # ==================================================================
    # 连接管理
    # ==================================================================

    async def start(self) -> None:
        """起后台连接任务。"""
        if self._task and not self._task.done():
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._run_forever(), name=f"onebot-{self.cfg.bot_qq}")

    async def stop(self) -> None:
        self._stop.set()
        if self.ws is not None:
            with contextlib.suppress(Exception):
                await self.ws.close()
            self.ws = None
        if self._task:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await self._task
            self._task = None
        # 等派生的消息处理跑完（最多 5 秒），别把在处理的消息丢掉
        await self.wait_idle()
        self.connected = False

    async def _run_forever(self) -> None:
        """带退避的重连。"""
        delay = self.cfg.reconnect_sec
        while not self._stop.is_set():
            try:
                await self._connect_once()
                # 连上后重置
                delay = self.cfg.reconnect_sec
                self.failures = 0
                await self._read_loop()
            except asyncio.CancelledError:
                break
            except Exception as e:
                self.failures += 1
                self.last_error = f"{type(e).__name__}: {e}"[:200]
                self.connected = False
                log.warning(
                    "OneBot %s 断开（第 %d 次）：%s",
                    self.cfg.bot_qq, self.failures, self.last_error,
                )

                if self.failures >= self.cfg.max_failures:
                    log.error(
                        "OneBot %s 连续失败 %d 次，停止重连。需要手动重试。",
                        self.cfg.bot_qq, self.failures,
                    )
                    break

            if self._stop.is_set():
                break

            # 退避
            await asyncio.sleep(delay)
            delay = min(delay * 2, self.cfg.reconnect_max)

    async def _connect_once(self) -> None:
        import websockets

        if self.cfg.reverse:
            raise OneBotError("正向 WS 需要由 web 层提供 handler，这里不支持直接起")

        if not self.cfg.url:
            raise OneBotError("没配 url")

        self.profile = profile_of(self.cfg.impl)
        auth_mode = str(self.profile.get("auth_mode") or "header").lower()
        headers = dict(self.profile.get("extra_headers") or {})
        target_url = self.cfg.url
        if self.cfg.token:
            if auth_mode in ("header", "both"):
                headers["Authorization"] = f"Bearer {self.cfg.token}"
            if auth_mode in ("query", "both"):
                from urllib.parse import quote

                sep = "&" if "?" in target_url else "?"
                target_url = f"{target_url}{sep}access_token={quote(self.cfg.token, safe='')}"

        hb = max(5, int(self.cfg.heartbeat_sec or self.profile.get("heartbeat_sec") or 30))
        log.info("连 OneBot：%s（impl=%s, auth=%s）", self.cfg.url, self.cfg.impl, auth_mode)
        self.ws = await websockets.connect(
            target_url,
            additional_headers=headers,
            ping_interval=hb,
            ping_timeout=hb,
            max_size=16 * 1024 * 1024,   # 图片和转发可能很大
        )
        self.connected = True
        self.last_connected_at = time.time()
        log.info("OneBot %s 已连接", self.cfg.bot_qq)

    async def _read_loop(self) -> None:
        """读消息，分两路：API 响应 / 事件通知。

        事件不在这里 await 处理结果——发消息要等 echo，而 echo 只能由这个循环读到。
        在循环里 await 业务逻辑会自锁（旧实现就是这样，每条回复卡 45 秒）。
        """
        if self.ws is None:
            return

        async for raw in self.ws:
            try:
                data = json.loads(raw)
            except json.JSONDecodeError:
                log.debug("收到非 JSON：%s", str(raw)[:100])
                continue

            echo = data.get("echo")
            if echo and echo in self._pending:
                fut = self._pending.pop(echo)
                if not fut.done():
                    fut.set_result(data)
                continue

            if data.get("post_type") and self.on_event:
                if len(self._dispatch_tasks) >= self.MAX_PENDING_EVENTS:
                    self.dropped += 1
                    log.warning(
                        "积压 %d 条事件，丢弃一条（累计 %d，%s）",
                        len(self._dispatch_tasks),
                        self.dropped,
                        str(data.get("raw_message") or data.get("message"))[:40],
                    )
                    continue
                task = asyncio.create_task(self._dispatch(data))
                self._dispatch_tasks.add(task)
                task.add_done_callback(self._dispatch_tasks.discard)

    async def _dispatch(self, event: dict) -> None:
        """派发一条事件：同一会话串行，不同会话并发。"""
        # 撤回必须绕过会话锁，否则正被等待的回复不会取消
        if event.get("post_type") == "notice" and event.get("notice_type") in ("group_recall", "friend_recall"):
            try:
                await self.on_event(event)
            except Exception:  # noqa: BLE001
                log.exception("撤回事件处理出错")
            return
        key = str(event.get("group_id") or event.get("user_id") or "")
        # 私聊不占会话锁：任务执行中的后续消息要立刻送到 DSH 会话，
        # 由 GatewayManager 走 steer 快路径；群聊仍按群串行。
        if event.get("group_id"):
            # 群消息先进入批次，防抖在群锁之前；普通消息不会因为后面的消息被丢掉，
            # 批次结束时前几条只做录入，最后一条才生成回复。
            if event.get("post_type") == "message" and not self._event_text(event).startswith("/"):
                self._queue_group(key, event)
                return
            lock = self._chat_locks.setdefault(key, asyncio.Lock())
            async with self._inflight, lock:
                try:
                    await self.on_event(event)
                except Exception:
                    log.exception("事件处理出错")
        else:
            async with self._inflight:
                try:
                    await self.on_event(event)
                except Exception:
                    log.exception("事件处理出错")

    @staticmethod
    def _event_text(event: dict) -> str:
        raw = event.get("raw_message")
        if isinstance(raw, str) and raw.strip():
            return raw.strip()
        parts = []
        for seg in event.get("message") or []:
            if isinstance(seg, dict) and seg.get("type") == "text":
                parts.append(str((seg.get("data") or {}).get("text") or ""))
        return "".join(parts).strip()

    def _queue_group(self, group_key: str, event: dict) -> None:
        who = str(event.get("user_id") or (event.get("sender") or {}).get("user_id") or "")
        key = f"{group_key}:{who}"
        batch = self._group_batches.setdefault(key, {"events": [], "flushing": False})
        batch["events"].append(event)
        old = self._group_batch_tasks.get(key)
        if old is not None and not old.done() and not batch.get("flushing"):
            old.cancel()
        task = asyncio.create_task(self._flush_group(key))
        self._group_batch_tasks[key] = task
        self._dispatch_tasks.add(task)
        task.add_done_callback(self._dispatch_tasks.discard)

    async def _flush_group(self, key: str) -> None:
        """等这个人的消息安静下来；每个人独立计时，处理时按群锁排队。"""
        current = asyncio.current_task()
        try:
            delay = self.group_batch_seconds_fn() if callable(self.group_batch_seconds_fn) else self.group_batch_seconds
            await asyncio.sleep(max(0.0, float(delay or 0)))
        except asyncio.CancelledError:
            if self._group_batch_tasks.get(key) is current:
                self._group_batch_tasks.pop(key, None)
            return
        # 离开防抖窗口后立刻解除“可取消防抖任务”登记：
        # 否则同一用户在等群锁或模型思考期间再发新消息时，会误 cancel 正在排队/处理的旧任务。
        if self._group_batch_tasks.get(key) is current:
            self._group_batch_tasks.pop(key, None)
        batch = self._group_batches.pop(key, None)
        if not batch:
            return
        events = batch.get("events") or []
        if not events:
            return
        batch["flushing"] = True
        group_key = key.rsplit(":", 1)[0]
        lock = self._chat_locks.setdefault(group_key, asyncio.Lock())
        async with self._inflight, lock:
            earlier = [
                self._event_text(ev) for ev in events[:-1]
                if self._event_text(ev).strip()
            ]
            for i, ev in enumerate(events):
                if i < len(events) - 1:
                    ev["_novabot_ingest"] = True
                else:
                    ev["_novabot_skip_debounce"] = True
                    ev["_novabot_batch_count"] = len(events)
                    if earlier:
                        ev["_novabot_batch_text"] = "\n".join(earlier)[-1200:]
                try:
                    await self.on_event(ev)
                except Exception:
                    log.exception("事件处理出错")

    async def wait_idle(self, timeout: float = 5.0) -> None:
        """等所有在途事件处理完。超时就取消，别卡住退出。"""
        tasks = [t for t in self._dispatch_tasks if not t.done()]
        if tasks:
            try:
                await asyncio.wait_for(
                    asyncio.gather(*tasks, return_exceptions=True), timeout=timeout
                )
            except TimeoutError:
                log.warning("还有 %d 条消息没处理完，强制取消", len(tasks))
                for t in tasks:
                    t.cancel()
        # 锁表按会话数增长，清掉已经没人用的
        if len(self._chat_locks) > 512:
            self._chat_locks = {k: v for k, v in self._chat_locks.items() if v.locked()}

    # ==================================================================
    # 调 API
    # ==================================================================

    async def call(self, action: str, params: dict | None = None, *, timeout: float = 15.0) -> dict:
        """调 OneBot API，返回响应体。"""
        if self.ws is None or not self.connected:
            raise OneBotError("没连上")

        self._echo_seq += 1
        echo = f"{self.cfg.bot_qq}-{self._echo_seq}-{random.randint(0, 9999)}"
        payload = {"action": action, "params": params or {}, "echo": echo}

        fut: asyncio.Future = asyncio.get_running_loop().create_future()
        self._pending[echo] = fut

        try:
            await self.ws.send(json.dumps(payload, ensure_ascii=False))
            data = await asyncio.wait_for(fut, timeout=timeout)
        except TimeoutError:
            self._pending.pop(echo, None)
            raise OneBotError(f"{action} 超时（{timeout}s）") from None
        except Exception:
            self._pending.pop(echo, None)
            raise

        retcode = data.get("retcode", 0)
        if retcode not in (0, 1):   # 1 是异步已受理
            raise OneBotError(f"{action} 失败：retcode={retcode} {data.get('message') or data.get('wording') or ''}")

        return data

    # ==================================================================
    # 发消息（核心）
    # ==================================================================

    async def delete_msg(self, message_id: str) -> dict:
        """撤回自己发出的消息；不支持时由调用方忽略。"""
        mid = int(message_id) if str(message_id).isdigit() else message_id
        return await self.call("delete_msg", {"message_id": mid})

    async def send_private_msg(self, user_id: str, segments: list, *, retry: int = 2) -> dict:
        return await self._send_with_retry(
            "send_private_msg",
            {"user_id": int(user_id) if str(user_id).isdigit() else user_id, "message": segments},
            retry=retry,
        )

    async def send_group_msg(self, group_id: str, segments: list, *, retry: int = 2) -> dict:
        return await self._send_with_retry(
            "send_group_msg",
            {"group_id": int(group_id) if str(group_id).isdigit() else group_id, "message": segments},
            retry=retry,
        )

    async def _wait_connected(self, timeout: float = 12.0) -> bool:
        """等待断线重连恢复，避免瞬断直接丢消息。"""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.connected:
                return True
            await asyncio.sleep(0.4)
        return self.connected

    async def _send_with_retry(self, action: str, params: dict, *, retry: int) -> dict:
        """发送失败重试。

        有些失败是永久的（被拉黑、群不存在），重试没用，直接抛。
        断线瞬断（ConnectionClosedError / 没连上）等待重连后补发。
        """
        last = ""
        for i in range(retry + 1):
            if not self.connected and i < retry:
                await self._wait_connected(12.0)
            try:
                return await self.call(action, params)
            except OneBotError as e:
                last = str(e)
                msg = last.lower()
                # 这些重试也没用
                if any(x in msg for x in ("群不存在", "not found", "已解散", "被拉黑", "禁言")):
                    raise
                if i < retry:
                    if "没连上" in last or "断开" in last:
                        await self._wait_connected(12.0)
                    else:
                        wait = 1.5 * (i + 1)
                        log.debug("%s 失败（%s），%.1fs 后重试", action, last[:60], wait)
                        await asyncio.sleep(wait)
            except Exception as e:  # noqa: BLE001
                last = f"{type(e).__name__}: {e}"
                if i < retry:
                    log.debug("%s 连接异常（%s），等待重连后重试", action, last[:80])
                    await self._wait_connected(12.0)
                else:
                    raise OneBotError(last) from e
        raise OneBotError(last)

    @staticmethod
    def _history_messages(data) -> list[dict]:
        if not isinstance(data, dict):
            return []
        body = data.get("data")
        if isinstance(body, dict):
            items = body.get("messages") or body.get("message") or []
        elif isinstance(body, list):
            items = body
        else:
            items = data.get("messages") or []
        return [x for x in items if isinstance(x, dict)] if isinstance(items, list) else []

    @staticmethod
    def _is_record_message(msg: dict) -> bool:
        body = msg.get("message")
        if isinstance(body, list) and any(
            str((s or {}).get("type") or "") in {"record", "voice"}
            for s in body if isinstance(s, dict)
        ):
            return True
        raw = str(msg.get("raw_message") or "")
        return "[CQ:record" in raw or "[CQ:voice" in raw

    async def _voice_in_history(self, chat_id: str, started: float) -> bool | None:
        """超时后回查最近消息；True=已发出，False=没找到，None=查不了。"""
        if chat_id.startswith("group:"):
            action, params = "get_group_msg_history", {
                "group_id": int(chat_id[6:]) if chat_id[6:].isdigit() else chat_id[6:],
                "count": 8,
            }
        elif chat_id.startswith("private:"):
            action, params = "get_friend_msg_history", {
                "user_id": int(chat_id[8:]) if chat_id[8:].isdigit() else chat_id[8:],
                "count": 8,
            }
        else:
            return None
        try:
            data = await self.call(action, params, timeout=4.0)
        except Exception:  # noqa: BLE001
            return None
        messages = self._history_messages(data)
        if not messages:
            return False
        self_qq = str(self.self_id or self.cfg.bot_qq or "")
        for msg in reversed(messages):
            try:
                at = float(msg.get("time") or 0)
            except (TypeError, ValueError):
                at = 0.0
            if at and at < started - 3:
                continue
            sender = msg.get("sender") if isinstance(msg.get("sender"), dict) else {}
            who = str(sender.get("user_id") or sender.get("id") or msg.get("user_id") or "")
            if self_qq and who and who != self_qq:
                continue
            if self._is_record_message(msg):
                return True
        return False

    async def _send_segments_once(self, chat_id: str, segments: list, *, retry: int) -> dict:
        if chat_id.startswith("group:"):
            return await self.send_group_msg(chat_id[6:], segments, retry=retry)
        if chat_id.startswith("private:"):
            return await self.send_private_msg(chat_id[8:], segments, retry=retry)
        raise OneBotError(f"看不懂的 chat_id：{chat_id}")

    async def _send_voice_with_reconcile(self, outbound, segments: list, chat_id: str) -> dict:
        started = time.time()
        first_error = ""
        for attempt in range(2):
            try:
                return await self._send_segments_once(chat_id, segments, retry=0)
            except OneBotError as e:
                first_error = str(e)
                seen = await self._voice_in_history(chat_id, started)
                if seen is True:
                    log.warning("语音发送超时，但历史回查已存在，按成功处理")
                    return {"message_id": 0, "reconciled": True}
                if seen is None:
                    raise
                if attempt == 0:
                    log.warning("语音发送失败，历史未发现，补发一次：%s", first_error[:80])
                    continue
        raise OneBotError(first_error or "语音发送失败")

    async def send(self, outbound) -> dict | None:
        """把 OutboundMessage 发出去。

        这是接入层对外的唯一发送入口。
        """
        guard = self.send_guard
        if guard is not None:
            try:
                if not guard(outbound):
                    return {"blocked": True}
            except Exception:  # noqa: BLE001
                return {"blocked": True}
        # 拼消息段
        segments: list[dict] = []
        reply_to = str(getattr(outbound, "reply_to", "") or "").strip()
        if reply_to:
            segments.append({
                "type": "reply",
                "data": {"id": int(reply_to) if reply_to.lstrip("-").isdigit() else reply_to},
            })

        for at in getattr(outbound, "at", []) or []:
            qq = str(at)
            segments.append({"type": "at", "data": {"qq": "all" if qq == "all" else qq}})

        text = getattr(outbound, "text", "") or ""
        voice_only = bool(getattr(outbound, "voice_only", False))
        if text and not voice_only:
            segments.append({"type": "text", "data": {"text": text}})

        image = getattr(outbound, "image", None)
        if image:
            img_s = str(image)
            if not img_s.startswith(("http://", "https://", "base64://", "file://")) and Path(img_s).is_file():
                try:
                    segments.append({"type": "image", "data": {"file": "base64://" + base64.b64encode(Path(img_s).read_bytes()).decode()}})
                except OSError as e:
                    log.warning("图片文件读取失败，跳过：%s", e)
            else:
                segments.append({"type": "image", "data": {"file": img_s}})

        video = getattr(outbound, "video", None)
        if video:
            vid_s = str(video)
            if not vid_s.startswith(("http://", "https://", "base64://", "file://")) and Path(vid_s).is_file():
                try:
                    segments.append({"type": "video", "data": {"file": "base64://" + base64.b64encode(Path(vid_s).read_bytes()).decode()}})
                except OSError as e:
                    log.warning("视频文件读取失败，跳过：%s", e)
            else:
                segments.append({"type": "video", "data": {"file": vid_s}})

        sticker = getattr(outbound, "sticker", None)
        sticker_emoji_id = str(getattr(outbound, "sticker_emoji_id", "") or "")
        if sticker and sticker_emoji_id and not text and not getattr(outbound, "at", None) and not getattr(outbound, "voice", None):
            chat_id = getattr(outbound, "chat_id", "") or ""
            params = {"emoji_id": sticker_emoji_id}
            if chat_id.startswith("group:"):
                params["group_id"] = int(chat_id[6:]) if chat_id[6:].isdigit() else chat_id[6:]
            elif chat_id.startswith("private:"):
                params["user_id"] = int(chat_id[8:]) if chat_id[8:].isdigit() else chat_id[8:]
            if "group_id" in params or "user_id" in params:
                try:
                    return await self.call("send_custom_face", params)
                except OneBotError:
                    pass  # 协议端不支持时回退成普通图片
        if sticker:
            # 本地路径协议端读不到，会变成空壳；内嵌 base64 发送。
            try:
                segments.append(encoded_image_segment(str(sticker)))
            except OSError as e:
                log.warning("表情文件读取失败，跳过：%s", e)

        voice = getattr(outbound, "voice", None)
        if voice:
            # 语音一般传 base64 或本地路径，不同实现不一样
            if isinstance(voice, bytes):
                segments.append(
                    {"type": "record", "data": {"file": "base64://" + base64.b64encode(voice).decode()}}
                )
            else:
                segments.append({"type": "record", "data": {"file": str(voice)}})

        file_path = getattr(outbound, "file", None)
        if file_path:

            name = getattr(outbound, "file_name", "") or Path(str(file_path)).name
            chat_id = getattr(outbound, "chat_id", "") or ""
            if chat_id.startswith("group:"):
                return await self.call("upload_group_file", {
                    "group_id": int(chat_id[6:]) if chat_id[6:].isdigit() else chat_id[6:],
                    "file": str(file_path), "name": name,
                }, timeout=300.0)
            if chat_id.startswith("private:"):
                return await self.call("upload_private_file", {
                    "user_id": int(chat_id[8:]) if chat_id[8:].isdigit() else chat_id[8:],
                    "file": str(file_path), "name": name,
                }, timeout=300.0)
            return None

        if not segments:
            return None

        chat_id = getattr(outbound, "chat_id", "") or ""
        # 语音消息很慢，echo 超时后盲目重试会把同一段音频发两遍。
        # 语音不自动重试；失败交给上层决定是否补文字。
        try:
            if getattr(outbound, "voice", None):
                return await self._send_voice_with_reconcile(outbound, segments, chat_id)
            return await self._send_segments_once(chat_id, segments, retry=2)
        except OneBotError:
            fallback = str(getattr(outbound, "voice_fallback_text", "") or "")
            if getattr(outbound, "voice", None) and fallback:
                restored = replace(
                    outbound, text=fallback, voice=None,
                    voice_only=False, voice_fallback_text="",
                )
                return await self.send(restored)
            raise

        raise OneBotError(f"看不懂的 chat_id：{chat_id}")

    # ==================================================================
    # 常用查询
    # ==================================================================

    async def send_poke(self, user_id: str, group_id: str = "") -> dict:
        """戳一戳：群里优先 group_poke，私聊优先 friend_poke，再回退 send_poke。"""
        uid = int(user_id) if str(user_id).isdigit() else user_id
        gid = int(group_id) if str(group_id).isdigit() else group_id
        if gid:
            for action, params in (
                ("group_poke", {"group_id": gid, "user_id": uid}),
                ("send_poke", {"group_id": gid, "user_id": uid}),
            ):
                try:
                    return await self.call(action, params)
                except OneBotError:
                    continue
        else:
            for action, params in (
                ("friend_poke", {"user_id": uid}),
                ("send_poke", {"user_id": uid}),
            ):
                try:
                    return await self.call(action, params)
                except OneBotError:
                    continue
        raise OneBotError("当前协议端不支持戳一戳")

    async def set_message_reaction(self, message_id: str, emoji_id: str) -> dict:
        mid = int(message_id) if str(message_id).isdigit() else message_id
        return await self.call("set_msg_emoji_like", {
            "message_id": mid, "emoji_id": str(emoji_id), "set": True,
        })

    async def get_login_info(self) -> dict:
        r = await self.call("get_login_info")
        return r.get("data") or {}

    async def get_group_info(self, group_id: str) -> dict:
        r = await self.call("get_group_info", {"group_id": int(group_id)})
        return r.get("data") or {}

    async def get_group_member_info(self, group_id: str, user_id: str) -> dict:
        r = await self.call(
            "get_group_member_info",
            {"group_id": int(group_id), "user_id": int(user_id), "no_cache": False},
        )
        return r.get("data") or {}

    async def get_stranger_info(self, user_id: str) -> dict:
        r = await self.call("get_stranger_info", {"user_id": int(user_id), "no_cache": False})
        return r.get("data") or {}

    # ==================================================================
    # 状态
    # ==================================================================

    def status(self) -> dict:
        return {
            "bot_qq": self.cfg.bot_qq,
            "connected": self.connected,
            "impl": self.cfg.impl,
            "url": self.cfg.url,
            "failures": self.failures,
            "last_error": self.last_error,
            "last_connected_at": self.last_connected_at,
        }

    def reset_failures(self) -> None:
        """手动重试时调。"""
        self.failures = 0
        self.last_error = ""
