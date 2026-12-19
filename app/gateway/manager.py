"""多账号网关管理。

一个账号一个 OneBotClient，一个 Pipeline，一份独立状态。
一个挂了不影响别的。

启动时按配置建，运行中能增删。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import time
from dataclasses import dataclass
from pathlib import Path

from .. import media_assets
from ..access_service import AccessService
from ..models import ChatType, MediaItem
from .bridge import (
    _parse_segments,
    flatten_forward_messages,
    parse_event,
    split_message,
    to_outbound,
)
from .onebot import OneBotClient, OneBotConfig, OneBotError
from .progress import ProgressTurn

log = logging.getLogger(__name__)


async def _expand_forward(client, event: dict, msg) -> None:
    """合并转发只给 id 时，调 get_forward_msg 把节点展开进文本。"""
    if client is None or str(getattr(msg, "text", "") or "").strip() != "[合并转发]":
        return
    segments = event.get("message")
    if not isinstance(segments, list):
        return
    forward_id = ""
    for seg in segments:
        if isinstance(seg, dict) and seg.get("type") == "forward":
            data = seg.get("data") if isinstance(seg.get("data"), dict) else {}
            forward_id = str(data.get("id") or data.get("resid") or "").strip()
            break
    if not forward_id:
        return
    try:
        data = await client.call("get_forward_msg", {"id": forward_id}, timeout=15)
        nodes = (data.get("data") or {}).get("messages") if isinstance(data.get("data"), dict) else None
        text = flatten_forward_messages(nodes or [])
        if text:
            msg.text = f"[合并转发]\n{text}"
    except Exception as e:  # noqa: BLE001
        log.warning("合并转发展开失败：%s", e or type(e).__name__)


async def _expand_quote(client, msg, db=None) -> None:
    """引用只给 message_id 时，把原文、媒体和本地缓存都接回当前消息。"""
    rid = str(getattr(msg, "reply_message_id", "") or "").strip()
    if not rid:
        return
    payload = {}
    if client is not None and rid.lstrip("-").isdigit():
        try:
            data = await client.call("get_msg", {"message_id": int(rid)}, timeout=10)
            payload = data.get("data") if isinstance(data.get("data"), dict) else {}
        except Exception as e:  # noqa: BLE001
            log.debug("取被引用消息失败：%s", e or type(e).__name__)

    quote_text = ""
    quote_media: list[MediaItem] = []
    if payload:
        try:
            quote_text, _ats, _mt, quote_media = _parse_segments(payload.get("message"))
        except Exception:  # noqa: BLE001
            quote_text, quote_media = "", []

    # 协议端取不到，或只拿到 [图片] 文字时，从本地媒体索引补回来。
    if not quote_media and db is not None:
        for row in media_assets.lookup(
            db, account_id=msg.account_id, chat_id=msg.chat_id, message_id=rid
        ):
            quote_media.append(MediaItem(
                kind=str(row.get("kind") or "image"),
                file=str(row.get("cache_path") or ""),
                cached_path=str(row.get("cache_path") or ""),
                mime=str(row.get("mime") or ""),
                origin="quote",
                source_message_id=rid,
            ))
    for item in quote_media:
        item.origin = "quote"
        item.source_message_id = rid

    quote_text = (quote_text or "").strip()
    if not quote_text and quote_media:
        quote_text = " ".join({
            "image": "[图片]", "sticker": "[表情]", "voice": "[语音]", "video": "[视频]",
        }.get(m.kind, "[媒体]") for m in quote_media)
    if not quote_text and not quote_media:
        return
    if quote_media:
        msg.media = list(getattr(msg, "media", []) or []) + quote_media
    sender = payload.get("sender") or {}
    name = str(sender.get("card") or sender.get("nickname") or sender.get("user_id") or "")
    head = f"[引用 {name}：{quote_text[:80]}]" if name else f"[引用：{quote_text[:80]}]"
    msg.text = f"{head} {getattr(msg, 'text', '') or ''}".strip()


@dataclass
class AccountRuntime:
    """一个账号的运行态。"""

    id: str = ""
    bot_qq: str = ""
    client: OneBotClient | None = None
    pipeline: object | None = None
    enabled: bool = True
    # 统计
    received: int = 0
    sent: int = 0
    errors: int = 0
    last_message_at: float = 0.0
    last_error: str = ""
    _task: asyncio.Task | None = None

    def status(self) -> dict:
        base = self.client.status() if self.client else {"connected": False}
        return {
            "id": self.id,
            "bot_qq": self.bot_qq,
            "enabled": self.enabled,
            "connected": base.get("connected", False),
            "received": self.received,
            "sent": self.sent,
            "errors": self.errors,
            "last_message_at": self.last_message_at,
            "last_error": self.last_error or base.get("last_error", ""),
            "failures": base.get("failures", 0),
            "dropped": getattr(self.client, "dropped", 0) if self.client else 0,
        }


class GatewayManager:
    """管所有账号的连接。

    每个账号：
      收事件 → 解析 → pipeline.handle() → 发送
    """

    def __init__(self, settings, memory=None, persona=None, *, llm_factory=None):
        self.settings = settings
        self.memory = memory
        self.persona = persona
        self.llm_factory = llm_factory
        self.proactive = None  # 主动私聊服务，main 里挂上来
        self.accounts: dict[str, AccountRuntime] = {}
        self._pending: dict[tuple[str, str], dict] = {}
        self._active_private: dict[tuple[str, str], int] = {}
        self.access = AccessService(self)
        self._running = False
        # 总开关真的开着、并且确实尝试起账号了才置 True。
        # 光"这个对象存在"不算接入已开——网页状态栏会照着这个显示。
        self.active = False

    # ==================================================================
    # 生命周期
    # ==================================================================

    async def start_all(self) -> None:
        """按配置起所有账号。"""
        self._running = True

        # 账号列表和开关都来自配置文件（一个账号一段配置，塞不进 key-value 参数表）。
        # 开关优先看用户在界面上显式改过的值；没改过就用 TOML 里的。
        from .. import config

        cfg = config.get()
        try:
            if self.settings.is_custom("gateway.enabled"):
                enabled = bool(self.settings.get("gateway.enabled"))
            else:
                enabled = bool(cfg.gateway.enabled)
        except (KeyError, AttributeError):
            enabled = bool(cfg.gateway.enabled)
        if not enabled:
            log.info("接入总开关关着，不起任何连接")
            self.active = False
            return

        self.active = True
        accounts = cfg.gateway.accounts or {}

        if not accounts:
            log.info("没有配置任何账号")
            return

        for acc_id, acc_cfg in accounts.items():
            if not isinstance(acc_cfg, dict):
                continue
            try:
                await self.add_account(acc_id, acc_cfg)
            except Exception as e:
                log.error("账号 %s 启动失败：%s", acc_id, e)

        log.info("共启动 %d 个账号", len(self.accounts))

    async def stop_all(self) -> None:
        """优雅退出：先停收，再等处理完，最后断连并释放模型连接。"""
        self._running = False

        # 1. 停所有客户端（不再收新消息；内部会等在途消息处理完）
        for rt in self.accounts.values():
            if rt.client:
                try:
                    await rt.client.stop()
                except Exception as e:
                    log.warning("停 %s 出错：%s", rt.id, e)

        # 2. 释放语音引擎和模型连接
        for rt in self.accounts.values():
            llm = getattr(rt.pipeline, "llm", None) if rt.pipeline else None
            closer = getattr(llm, "close", None)
            if not callable(closer):
                continue
            try:
                result = closer()
                if asyncio.iscoroutine(result):
                    await result
            except Exception as e:
                log.warning("关模型连接出错：%s", e)

        for rt in self.accounts.values():
            voice = getattr(rt.pipeline, "voice", None) if rt.pipeline else None
            if voice is not None:
                try:
                    await voice.close()
                except Exception as e:  # noqa: BLE001
                    log.warning("关语音引擎出错：%s", e)

        log.info("所有连接已关闭")

    # ==================================================================
    # 账号管理
    # ==================================================================

    async def add_account(self, acc_id: str, cfg: dict) -> AccountRuntime:
        """加一个账号并连上。"""
        if acc_id in self.accounts:
            log.warning("账号 %s 已存在", acc_id)
            return self.accounts[acc_id]

        from ..settings import Settings
        from .onebot import load_custom_profiles, profile_of

        db = getattr(self.settings, "db", None)
        if db is not None:
            load_custom_profiles(db)
        impl_name = str(cfg.get("impl") or "snowluma")
        prof = profile_of(impl_name)
        acc_st = Settings(db, account_id=acc_id) if db is not None else None
        default_reconnect = int((acc_st.get("gateway.reconnect_sec") if acc_st else None) or prof.get("reconnect_sec") or 5)
        default_heartbeat = int((acc_st.get("gateway.heartbeat_sec") if acc_st else None) or prof.get("heartbeat_sec") or 30)

        ob_cfg = OneBotConfig(
            bot_qq=str(cfg.get("bot_qq") or ""),
            # 兼容配置文件里的两种叫法：url / onebot_url，token / onebot_token
            url=str(cfg.get("url") or cfg.get("onebot_url") or prof.get("default_url") or ""),
            listen=str(cfg.get("listen") or prof.get("default_listen") or ""),
            token=str(cfg.get("token") or cfg.get("onebot_token") or ""),
            impl=impl_name,
            reverse=bool(cfg.get("reverse") if cfg.get("reverse") is not None else prof.get("default_reverse", False)),
            reconnect_sec=int(cfg.get("reconnect_sec") or default_reconnect),
            reconnect_max=int(cfg.get("reconnect_max") or 60),
            heartbeat_sec=int(cfg.get("heartbeat_sec") or default_heartbeat),
            max_failures=int(cfg.get("max_failures") or 20),
        )

        rt = AccountRuntime(id=acc_id, bot_qq=ob_cfg.bot_qq)
        client = OneBotClient(ob_cfg, on_event=lambda ev: self._on_event(acc_id, ev))
        rt.client = client
        client.send_guard = self._outbound_guard

        # 每个账号一个 Pipeline
        rt.pipeline = self._make_pipeline(acc_id, client)
        try:
            client.group_batch_seconds = float(rt.pipeline.settings.get("reply.cooldown_sec") or 2.0)
        except Exception:  # noqa: BLE001
            client.group_batch_seconds = 2.0

        def _batch_sec(_p=rt.pipeline) -> float:
            try:
                return float(_p.settings.get("reply.cooldown_sec") or 0.0)
            except Exception:  # noqa: BLE001
                return 2.0

        client.group_batch_seconds_fn = _batch_sec
        self._sync_bot_qq(rt, ob_cfg.bot_qq)

        self.accounts[acc_id] = rt
        await client.start()
        log.info("账号 %s 已启动（%s @ %s）", acc_id, ob_cfg.impl, ob_cfg.url or ob_cfg.listen)
        return rt

    async def remove_account(self, acc_id: str) -> None:
        rt = self.accounts.pop(acc_id, None)
        if rt is None:
            return
        if rt.client:
            await rt.client.stop()
        if rt.pipeline is not None:
            for attr in ("llm", "voice"):
                obj = getattr(rt.pipeline, attr, None)
                closer = getattr(obj, "close", None)
                if callable(closer):
                    with contextlib.suppress(Exception):
                        res = closer()
                        if asyncio.iscoroutine(res):
                            await res
        log.info("账号 %s 已移除", acc_id)

    def get(self, acc_id: str) -> AccountRuntime | None:
        return self.accounts.get(acc_id)

    def list_status(self) -> list[dict]:
        return [rt.status() for rt in self.accounts.values()]

    async def retry(self, acc_id: str) -> bool:
        """手动重试一个账号（失败次数太多停了之后用）。"""
        rt = self.accounts.get(acc_id)
        if rt is None or rt.client is None:
            return False
        rt.client.reset_failures()
        await rt.client.stop()
        await rt.client.start()
        log.info("账号 %s 手动重连", acc_id)
        return True

    # ==================================================================
    # 消息流
    # ==================================================================

    async def _on_event(self, acc_id: str, event: dict) -> None:
        """收到一条事件。"""
        ingest_only = bool(event.pop("_novabot_ingest", False))
        skip_debounce = bool(event.pop("_novabot_skip_debounce", False))
        rt = self.accounts.get(acc_id)
        if rt is None or not rt.enabled:
            return

        # 撤回不参与会话锁，直接取消对应回复
        if event.get("post_type") == "notice" and event.get("notice_type") in ("group_recall", "friend_recall"):
            await self._handle_recall(acc_id, event)
            return

        if event.get("post_type") in ("request", "notice"):
            try:
                if await self.access.handle_event(acc_id, event):
                    return
            except Exception as e:  # noqa: BLE001
                log.warning("访问事件处理失败：%s", e)

        progress = None
        pending_key = None
        try:
            msg = parse_event(event, impl=rt.client.cfg.impl if rt.client else "snowluma")
            if msg is None:
                return

            msg.account_id = acc_id
            msg.batch_text = str(event.pop("_novabot_batch_text", "") or "")
            msg.batch_count = int(event.pop("_novabot_batch_count", 0) or 0)
            self._decorate_mentions(msg)
            await _expand_forward(rt.client, event, msg)
            await _expand_quote(rt.client, msg, self.settings.db)
            try:
                if await self.access.handle_message(acc_id, rt, msg):
                    return
            except Exception as e:  # noqa: BLE001
                log.warning("访问确认处理失败：%s", e)

            if (
                self.proactive is not None
                and msg.chat_type is ChatType.PRIVATE
                and msg.sender_qq
                and msg.sender_qq != "self"
                and msg.text
            ):
                try:
                    self.proactive.on_user_message(
                        acc_id, msg.sender_qq, msg.text, at=msg.event_at
                    )
                except Exception as e:  # noqa: BLE001
                    log.debug("主动回复反馈失败：%s", e)
            rt.received += 1
            rt.last_message_at = time.time()

            if rt.pipeline is None:
                return
            await self._ensure_llm(rt)

            # 私聊长任务执行中：后续消息直接 steer 进当前 DSH 回合，不排队。
            private_key = (acc_id, msg.chat_id)
            if (
                msg.chat_type is ChatType.PRIVATE
                and private_key in self._active_private
                and (msg.text or "").strip()
            ):
                try:
                    if await rt.pipeline.steer(msg):
                        log.info("私聊消息已直接注入 DSH 会话：%s / %s", acc_id, msg.chat_id)
                        return
                except Exception as e:  # noqa: BLE001
                    log.warning("私聊 steer 失败：%s", e)

            added_private = False
            if msg.chat_type is ChatType.PRIVATE:
                self._active_private[private_key] = self._active_private.get(private_key, 0) + 1
                added_private = True
            if msg.message_id and not ingest_only:
                progress = ProgressTurn(
                    client=rt.client,
                    chat_id=msg.chat_id,
                    account_id=acc_id,
                    message_id=msg.message_id,
                    settings=rt.pipeline.settings,
                    allow=self._progress_allowed(rt, msg),
                    fallback=self._progress_fallback(rt),
                )
                await progress.start()
                pending_key = (acc_id, msg.message_id)

            task = asyncio.create_task(rt.pipeline.handle(
                msg, progress=progress, ingest_only=ingest_only,
                skip_debounce=skip_debounce,
            ))
            if pending_key is not None:
                self._pending[pending_key] = {"task": task, "progress": progress}
            try:
                result = await task
            except asyncio.CancelledError:
                if progress is not None:
                    await progress.cancel()
                return
            finally:
                if pending_key is not None:
                    self._pending.pop(pending_key, None)
                if added_private:
                    left = self._active_private.get(private_key, 0) - 1
                    if left <= 0:
                        self._active_private.pop(private_key, None)
                    else:
                        self._active_private[private_key] = left

            if progress is not None and progress.canceled:
                return
            if result.error:
                rt.errors += 1
                rt.last_error = result.error
                log.warning("处理失败（%s）：%s", acc_id, result.error)
                if progress is not None:
                    await progress.finish()
                return

            if not result.replied:
                if progress is not None:
                    await progress.finish()
                return

            if progress is not None:
                await progress.finish()
                if progress.canceled:
                    return
            await self._send_result(rt, result, msg.chat_id, progress=progress)

        except asyncio.CancelledError:
            if progress is not None:
                await progress.cancel()
            return
        except Exception as e:
            rt.errors += 1
            rt.last_error = f"{type(e).__name__}: {e}"[:200]
            if progress is not None:
                await progress.finish()
            log.exception("账号 %s 处理事件出错", acc_id)

    def _progress_allowed(self, rt: AccountRuntime, msg) -> bool:
        try:
            if not bool(rt.pipeline.settings.get("reply.thinking_progress")):
                return False
        except Exception:  # noqa: BLE001
            return False
        if msg.chat_type is ChatType.PRIVATE:
            return True
        try:
            if not bool(rt.pipeline.settings.get("reply.thinking_group")):
                return False
            if msg.poke:
                return True
            bot_qq = str(rt.bot_qq or "")
            return bool(bot_qq and bot_qq in (msg.at_list or []))
        except Exception:  # noqa: BLE001
            return False

    def _progress_fallback(self, rt: AccountRuntime) -> bool:
        """DSH 有真实工具/中间说明时，不用固定“我理一下”文案。"""
        try:
            settings = rt.pipeline.settings
            if bool(settings.get("llm.agent_enabled")) and str(settings.get("llm.agent_type") or "") == "dsh":
                return False
        except Exception:  # noqa: BLE001
            pass
        return True

    async def _handle_recall(self, acc_id: str, event: dict) -> None:
        rt = self.accounts.get(acc_id)
        if rt is not None and not bool(rt.pipeline.settings.get("reply.recall_cancels", True)):
            return
        mid = str(event.get("message_id") or "")
        if not mid:
            return
        entry = self._pending.pop((acc_id, mid), None)
        if entry is None:
            return
        progress = entry.get("progress")
        if progress is not None:
            await progress.cancel()
            if progress.episode_id:
                try:
                    self.settings.db.execute(
                        "UPDATE episodes SET gone = 1, gone_reason = 'recalled', gone_at = ? "
                        "WHERE id = ? AND account_id = ?",
                        [time.time(), progress.episode_id, acc_id],
                    )
                except Exception as e:  # noqa: BLE001
                    log.debug("标记撤回消息失败：%s", e)
        task = entry.get("task")
        if task is not None and not task.done():
            task.cancel()
        log.info("用户撤回消息，已取消思考：%s/%s", acc_id, mid)

    def _outbound_allowed(self) -> bool:
        try:
            if not bool(self.settings.get("runtime.master_enabled")):
                return False
            if bool(self.settings.get("runtime.dry_run")):
                return False
        except Exception:  # noqa: BLE001
            return True
        return True

    def _outbound_guard(self, outbound) -> bool:
        try:
            master = bool(self.settings.get("runtime.master_enabled"))
            dry = bool(self.settings.get("runtime.dry_run"))
        except Exception:  # noqa: BLE001
            return True
        if master and not dry:
            return True
        text = str(getattr(outbound, "text", "") or "")[:80]
        kind = "总开关关闭" if not master else "全局试运行"
        log.info("[%s] 拦截出站：%s %s", kind, getattr(outbound, "chat_id", ""), text)
        return False

    def _decorate_mentions(self, msg) -> None:
        ats = [str(x) for x in (getattr(msg, "at_list", None) or []) if str(x)]
        if not ats:
            return
        labels: list[str] = []
        db = getattr(self.settings, "db", None)
        for qq in ats:
            if qq == "all":
                labels.append("所有人")
                continue
            name = ""
            if db is not None:
                try:
                    row = db.query_one(
                        "SELECT name FROM people WHERE qq = ? AND (account_id = ? OR account_id = '') "
                        "ORDER BY CASE WHEN account_id = ? THEN 0 ELSE 1 END LIMIT 1",
                        [qq, msg.account_id, msg.account_id],
                    )
                    if row and row["name"]:
                        name = str(row["name"])
                    if not name:
                        # 被 @ 的人可能只在别的账号下有人物记录；退回到该 QQ 的全局记录，
                        # 绝不能拿“当前 bot 的账号名”当被 @ 的人。
                        row = db.query_one(
                            "SELECT name FROM people WHERE qq = ? "
                            "ORDER BY CASE WHEN account_id = '' THEN 0 ELSE 1 END LIMIT 1",
                            [qq],
                        )
                        if row and row["name"]:
                            name = str(row["name"])
                    rt_self = self.accounts.get(msg.account_id)
                    self_qq = str(getattr(rt_self, "bot_qq", "") or self.settings.get("gateway.bot_qq") or "")
                    if not name and self_qq and qq == self_qq:
                        row = db.query_one("SELECT name FROM accounts WHERE id = ?", [msg.account_id])
                        if row and row["name"]:
                            name = str(row["name"])
                except Exception:  # noqa: BLE001
                    pass
            if not name:
                # OneBot 的 at 段通常自带 name，比 QQ 号更适合给模型看。
                try:
                    for seg in ((getattr(msg, "raw", None) or {}).get("message") or []):
                        if not isinstance(seg, dict) or seg.get("type") != "at":
                            continue
                        data = seg.get("data") or {}
                        if str(data.get("qq") or "") == qq and data.get("name"):
                            name = str(data.get("name"))
                            break
                except Exception:  # noqa: BLE001
                    pass
            labels.append(name or qq)
        msg.at_names = [str(x) for x in labels]
        prefix = " ".join(f"@{x}" for x in labels)
        text = str(getattr(msg, "text", "") or "")
        if prefix and prefix not in text:
            msg.text = f"{prefix} {text}".strip()

    def _record_sent_id(self, rt, result, sent, ob=None) -> None:
        """把 bot 实际发出的 QQ message_id 写回 episode，供之后引用查找。"""
        ep_id = getattr(result, "bot_episode_id", None)
        if not ep_id or not isinstance(sent, dict):
            return
        mid = sent.get("message_id") or sent.get("id")
        if not mid:
            return
        path = str(getattr(ob, "sticker", "") or getattr(ob, "image", "") or "")
        if path and Path(path).is_file():
            try:
                kind = "sticker" if getattr(ob, "sticker", None) else "image"
                media_assets.remember(
                    self.settings.db,
                    account_id=rt.id,
                    chat_id=str(getattr(ob, "chat_id", "") or ""),
                    message_id=str(mid),
                    kind=kind,
                    cache_path=path,
                    origin="outgoing",
                )
            except Exception as e:  # noqa: BLE001
                log.debug("记录出站媒体失败：%s", e)
        try:
            self.settings.db.execute(
                "UPDATE episodes SET raw = json_set(COALESCE(raw, '{}'), '$.message_id', ?) "
                "WHERE id = ? AND account_id = ?",
                [str(mid), int(ep_id), rt.id],
            )
        except Exception as e:  # noqa: BLE001
            log.debug("记录 bot message_id 失败：%s", e)

    async def _send_result(self, rt: AccountRuntime, result, chat_id: str, *, progress=None) -> None:
        """把 pipeline 的结果发出去。"""
        if rt.client is None:
            return
        if progress is not None and progress.canceled:
            return
        if not self._outbound_allowed():
            self._outbound_guard(type("X", (), {"chat_id": chat_id, "text": getattr(result, "text", "")})())
            return

        # 优先发 result.messages（已经拆好的）
        outs = getattr(result, "messages", None) or []
        if not outs:
            text = getattr(result, "text", "") or ""
            if text:
                outs = [to_outbound(chat_id, p) for p in split_message(text)]

        for index, ob in enumerate(outs):
            if progress is not None and progress.canceled:
                return
            if index:
                try:
                    settings = getattr(getattr(rt, "pipeline", None), "settings", None)
                    lo = float((settings.get("output.part_delay_min") if settings else None) or 0.25)
                    hi = float((settings.get("output.part_delay_max") if settings else None) or 0.7)
                    await asyncio.sleep(max(0.0, random.uniform(min(lo, hi), max(lo, hi))))
                except Exception:  # noqa: BLE001
                    await asyncio.sleep(0.35)
            try:
                text = getattr(ob, "text", "") or ""
                voice = getattr(ob, "voice", None)
                if text and not voice:
                    try:
                        settings = getattr(getattr(rt, "pipeline", None), "settings", None)
                        if settings is not None and bool(settings.get("output.typing_delay")):
                            await asyncio.sleep(min(2.5, max(0.15, len(text) * 0.04)))
                    except Exception:  # noqa: BLE001
                        pass

                # 语音单独发（QQ 语音消息不带正文）；失败就把正文补出去
                if voice:
                    bare = to_outbound(chat_id, "")
                    bare.voice = voice
                    bare.voice_only = True
                    bare.voice_fallback_text = getattr(ob, "voice_fallback_text", "") or ""
                    bare.at = getattr(ob, "at", None) or []
                    try:
                        sent = await rt.client.send(bare)
                        if index == 0:
                            self._record_sent_id(rt, result, sent)
                        rt.sent += 1
                        continue
                    except OneBotError as e:
                        rt.errors += 1
                        rt.last_error = str(e)[:200]
                        log.warning("语音发送失败（%s），补发文字：%s", rt.id, e)
                        fallback_txt = text or bare.voice_fallback_text
                        if fallback_txt:
                            sent = await rt.client.send(to_outbound(chat_id, fallback_txt))
                            if index == 0:
                                self._record_sent_id(rt, result, sent)
                            rt.sent += 1
                            continue
                        raise

                # 太长的再拆一次
                if len(text) > 500:
                    parts = split_message(text, max_chars=500)
                    for part_index, part in enumerate(parts):
                        sent = await rt.client.send(to_outbound(chat_id, part))
                        if index == 0 and part_index == 0:
                            self._record_sent_id(rt, result, sent)
                        rt.sent += 1
                        await asyncio.sleep(0.3)   # 别发太快
                else:
                    sent = await rt.client.send(ob)
                    if index == 0:
                        self._record_sent_id(rt, result, sent, ob)
                    rt.sent += 1
            except OneBotError as e:
                rt.errors += 1
                rt.last_error = str(e)[:200]
                log.warning("发送失败（%s）：%s", rt.id, e)
                break   # 这号发不出去，后面的也别试了
            except Exception as e:
                rt.errors += 1
                rt.last_error = f"{type(e).__name__}: {e}"[:200]
                log.exception("发送出错")

    # ==================================================================
    # 内部
    # ==================================================================
        # 戳一戳 / 贴表情：失败只记日志，不影响已经发出的回复
        for act in getattr(result, "social", None) or []:
            try:
                if getattr(act, "kind", "") == "poke" and getattr(act, "target_qq", ""):
                    group_id = chat_id[6:] if str(chat_id).startswith("group:") else ""
                    await rt.client.send_poke(str(act.target_qq), group_id)
                elif getattr(act, "kind", "") == "react" and getattr(act, "message_id", ""):
                    await rt.client.set_message_reaction(str(act.message_id), str(act.emoji_id))
                    log.info("互动贴表情：message_id=%s emoji_id=%s", act.message_id, act.emoji_id)
            except Exception as e:  # noqa: BLE001
                log.warning("互动动作失败（%s）：%s", rt.id, e)


    @staticmethod
    def _llm_signature(st) -> tuple:
        keys = (
            "llm.default",
            "llm.agent_enabled",
            "llm.agent_type",
            "llm.agent_endpoint",
            "llm.agent_token",
            "llm.trae_bridge_endpoint",
            "llm.trae_bridge_token",
            "llm.openai_bridge_base_url",
            "llm.openai_bridge_api_key",
            "llm.openai_bridge_model",
            "llm.bridge_router_enabled",
            "llm.bridge_default",
            "llm.bridge_failover",
            "llm.owner_private_bridge",
            "llm.other_private_bridge",
            "llm.group_bridge",
            "llm.agent_timeout_sec",
            "llm.timeout_sec",
            "llm.retry",
            "collab.enabled",
            "collab.takeover_brain",
        )
        out = []
        for k in keys:
            try:
                out.append((k, st.get(k)))
            except Exception:  # noqa: BLE001
                out.append((k, None))
        return tuple(out)

    async def _ensure_llm(self, rt: AccountRuntime) -> None:
        """设置里切换了平台 / 联动模式 / DSH 端口时，实时热替换 pipeline 的模型适配器。"""
        p = rt.pipeline
        if p is None or self.llm_factory is None:
            return
        from ..settings import Settings

        current = getattr(p, "llm", None)
        db = getattr(self.settings, "db", None)
        if db is None:
            return
        st = Settings(db, account_id=rt.id)
        sig = self._llm_signature(st)
        prev_sig = getattr(rt, "_llm_sig", None)
        stale = False
        if prev_sig is not None and sig != prev_sig:
            stale = True
        elif current is None:
            try:
                stale = bool(
                    (st.get("llm.agent_enabled") and (st.get("llm.agent_endpoint") or st.get("llm.agent_type") == "antigravity"))
                    or st.get("llm.bridge_router_enabled")
                    or st.get("llm.default")
                )
            except Exception:  # noqa: BLE001
                stale = False
        if not stale:
            rt._llm_sig = sig
            return
        try:
            new = self.llm_factory(rt.id)
        except Exception as e:  # noqa: BLE001
            log.warning("账号 %s 补模型失败：%s", rt.id, e)
            return
        rt._llm_sig = sig
        closer = getattr(current, "close", None)
        if callable(closer):
            try:
                result = closer()
                if asyncio.iscoroutine(result):
                    await result
            except Exception:  # noqa: BLE001
                pass
        p.llm = new
        for sub_name in ("attention", "media", "stickers", "actions"):
            sub = getattr(p, sub_name, None)
            if sub is not None and hasattr(sub, "llm"):
                sub.llm = new
        if new is not None:
            log.info("账号 %s 的模型已热更新：%s @ %s", rt.id, type(new).__name__, getattr(new, "endpoint", ""))

    def _make_pipeline(self, acc_id: str, client: OneBotClient):
        """给账号建一个 Pipeline。"""
        from ..core.pipeline import Pipeline
        from ..core.tokens import get_meter
        from ..settings import Settings

        # 每个账号一套 settings（按 account_id 隔离）。
        # 用网关自己那份 settings 绑定的库，别去摸全局单例——测试和嵌入场景才不会串库。
        db = getattr(self.settings, "db", None)
        if db is None:
            from ..db import get_db

            db = get_db()
        acc_settings = Settings(db, account_id=acc_id)

        llm = None
        if self.llm_factory:
            try:
                llm = self.llm_factory(acc_id)
            except Exception as e:
                log.warning("账号 %s 的模型初始化失败：%s", acc_id, e)
        if llm is None:
            log.warning(
                "账号 %s 没有可用模型，收到消息会记下来但不会回复"
                "（检查 config/local.toml 的 [llm.xxx] 和参数 llm.default）",
                acc_id,
            )

        voice = None
        try:
            from .. import config as _config
            from ..voice import VoiceService

            cfg = _config.get()
            # 始终挂载语音服务：引擎可在网页里配进数据库，开不开由参数 voice.enabled 决定
            voice = VoiceService(db, self.persona, cfg, acc_settings)
        except Exception as e:  # noqa: BLE001
            log.warning("账号 %s 语音初始化失败：%s", acc_id, e)

        return Pipeline(
            settings=acc_settings,
            memory=self.memory,
            persona=self.persona,
            llm=llm,
            meter=get_meter(),
            voice=voice,
            gateway=self,
        )

    # ==================================================================
    # 主动私聊用的入口
    # ==================================================================

    def llm_for(self, acc_id: str):
        """取这个账号的模型；没有就建一个并挂回 pipeline 复用，防止泄露连接。"""
        rt = self.accounts.get(acc_id)
        llm = getattr(getattr(rt, "pipeline", None), "llm", None)
        if llm is not None:
            return llm
        if self.llm_factory is not None:
            try:
                built = self.llm_factory(acc_id)
                if built is not None and rt is not None and getattr(rt, "pipeline", None) is not None:
                    rt.pipeline.llm = built
                return built
            except Exception as e:  # noqa: BLE001
                log.warning("建模型失败（%s）：%s", acc_id, e)
        return None

    async def send_file_to_chat(self, acc_id: str, chat_id: str, path: str, name: str = "") -> bool:
        if not self._outbound_allowed():
            self._outbound_guard(type("X", (), {"chat_id": chat_id, "text": name or path})())
            return True
        rt = self.accounts.get(acc_id)
        if rt is None or rt.client is None:
            return False
        from ..models import OutboundMessage

        await rt.client.send(OutboundMessage(chat_id=chat_id, file=path, file_name=name))
        return True

    async def send_media_to_chat(
        self, acc_id: str, chat_id: str, *, kind: str, path: str, caption: str = ""
    ) -> bool:
        """后台直接发送本地图片或视频（OneBot image/video 段），不占用模型会话。"""
        if not self._outbound_allowed():
            self._outbound_guard(type("X", (), {"chat_id": chat_id, "text": caption or path})())
            return True
        rt = self.accounts.get(acc_id)
        if rt is None or not rt.enabled or rt.client is None or not getattr(rt.client, "connected", False):
            return False
        from ..models import OutboundMessage

        ob = OutboundMessage(
            chat_id=chat_id,
            text=str(caption or ""),
            image=path if kind == "image" else None,
            video=path if kind == "video" else None,
        )
        try:
            await rt.client.send(ob)
            rt.sent += 1
            return True
        except Exception as e:  # noqa: BLE001
            rt.errors += 1
            rt.last_error = f"发送媒体失败：{e}"[:200]
            log.warning("发送媒体到 %s 失败：%s", chat_id, e)
            return False

    async def send_to_chat(self, acc_id: str, chat_id: str, text: str) -> bool:
        """按 chat_id 发：private:xxx / group:xxx。提醒服务用这个。"""
        if not self._outbound_allowed():
            self._outbound_guard(type("X", (), {"chat_id": chat_id, "text": text})())
            return True
        if chat_id.startswith("private:"):
            return await self.send_private(acc_id, chat_id[8:], text)
        rt = self.accounts.get(acc_id)
        if rt is None or not rt.enabled:
            return False
        if rt.client is None or not getattr(rt.client, "connected", False):
            return False
        try:
            await rt.client.send(to_outbound(chat_id, text))
            rt.sent += 1
            return True
        except Exception as e:  # noqa: BLE001
            rt.errors += 1
            rt.last_error = f"发送失败：{e}"[:200]
            log.warning("发送到 %s 失败：%s", chat_id, e)
            return False

    def online_accounts(self) -> list[str]:
        return [
            acc_id
            for acc_id, rt in self.accounts.items()
            if rt.enabled and rt.client is not None and getattr(rt.client, "connected", False)
        ]

    async def send_private(self, acc_id: str, qq: str, text: str) -> bool:
        """主动发一条私聊。失败返回 False，不抛。"""
        if not self._outbound_allowed():
            self._outbound_guard(type("X", (), {"chat_id": f"private:{qq}", "text": text})())
            return True
        rt = self.accounts.get(acc_id)
        if rt is None or not rt.enabled:
            return False
        if rt.client is None or not getattr(rt.client, "connected", False):
            return False
        try:
            await rt.client.send(to_outbound(f"private:{qq}", text))
            rt.sent += 1
            return True
        except Exception as e:  # noqa: BLE001
            rt.errors += 1
            rt.last_error = f"主动发送失败：{e}"[:200]
            log.warning("主动私聊发送失败（%s → %s）：%s", acc_id, qq, e)
            return False

    def _sync_bot_qq(self, rt: AccountRuntime, bot_qq: str) -> None:
        """把账号配置里的 bot_qq 写进参数表。

        注意筛判断"@ 的是不是我"用的是参数 gateway.bot_qq，
        而 QQ 号只写在账号配置里——不同步的话，@ 永远不算叫我。

        账号作用域那份给运行时用；全局那份给界面看（没设过才写，
        多账号时不会被后一个账号覆盖掉前一个的显示）。
        """
        settings = getattr(rt.pipeline, "settings", None)
        if settings is None or not bot_qq:
            return
        try:
            # 注意用 is_custom 而不是 get：get 会回落到全局值，
            # 第二个账号就会误以为"已经有 bot_qq 了"，结果沿用第一个号的 QQ。
            if not settings.is_custom("gateway.bot_qq"):
                settings.set("gateway.bot_qq", bot_qq)
                log.info("账号 %s 的 bot_qq 同步到参数表：%s", rt.id, bot_qq)
        except Exception as e:
            log.warning("同步 bot_qq 失败（%s）：%s", rt.id, e)
            return

        # 全局那份只补空，别覆盖
        try:
            from ..settings import Settings

            db = getattr(self.settings, "db", None)
            if db is not None:
                global_settings = Settings(db)
                if not global_settings.is_custom("gateway.bot_qq"):
                    global_settings.set("gateway.bot_qq", bot_qq)
        except Exception as e:  # noqa: BLE001
            log.debug("同步全局 bot_qq 失败：%s", e)

    # ==================================================================
    # 状态
    # ==================================================================

    def summary(self) -> dict:
        total_recv = sum(rt.received for rt in self.accounts.values())
        total_sent = sum(rt.sent for rt in self.accounts.values())
        online = sum(1 for rt in self.accounts.values() if rt.client and rt.client.connected)
        return {
            "accounts": len(self.accounts),
            "dropped": sum(rt.status().get("dropped", 0) for rt in self.accounts.values()),
            "online": online,
            "received": total_recv,
            "sent": total_sent,
            "errors": sum(rt.errors for rt in self.accounts.values()),
        }
