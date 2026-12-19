"""自然语言动作：头像、bot 名称、白名单、群管、翻唱。

只做明确命令；权限在 PermissionService 里按聊天档位判断。
"""

from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import time
from dataclasses import dataclass

import httpx

from . import media_assets
from .bili import find_video_id
from .models import ChatType, InboundMessage, MediaItem
from .permissions import PermissionService
from .settings import Settings
from .stickers import StickerService

log = logging.getLogger(__name__)

IMAGE_WORDS = ("头像", "QQ头像", "qq头像")
NAME_WORDS = ("名字", "昵称", "名称", "bot名", "机器人名", "你叫")
WHITELIST_WORDS = ("白名单", "允许名单")
ADMIN_WORDS = ("禁言", "踢出", "踢了", "设为管理", "设管理", "取消管理")
SONG_WORDS = ("翻唱", "唱一首", "唱个", "来一首", "来一首歌", "唱")
_MEDIA_NOTE_RE = re.compile(r"\n【(?:图片|表情包|语音转写|语音|视频|图中文字|媒体|收到文件)[】:]")
_STICKER_MANAGE_HINTS = (
    "加上", "加进去", "加入", "添加", "收进", "收下", "收着", "收藏",
    "留着", "存着", "存进", "保存", "拿去用", "用这个", "永久", "删掉", "删除", "删了",
)


def _strip_media_notes(text: str) -> str:
    """只保留用户原话，去掉系统追加的视觉/媒体识别文本，避免关键词误触发。"""
    raw = str(text or "")
    m = _MEDIA_NOTE_RE.search(raw)
    if m:
        raw = raw[:m.start()]
    return raw.strip()


@dataclass
class ActionReply:
    text: str
    handled: bool = True
    sticker: str = ""
    silent: bool = False
    defer: bool = False
    note: str = ""


class ActionRouter:
    def __init__(self, db, settings, gateway=None, llm=None, *, account_id=""):
        self.db = db
        self.settings = settings
        self.gateway = gateway
        self.llm = llm
        self.account_id = account_id or str(getattr(settings, "account_id", "") or "")
        self.permissions = PermissionService(db, settings)
        self.stickers = StickerService(db, settings, getattr(settings, "account_id", ""))

    # ---------- 权限 ----------
    def _allowed(self, msg: InboundMessage, cap: str, is_owner: bool) -> tuple[bool, str]:
        p = self.permissions.profile_for(msg, self.settings.get("security.owner_qq") or "")
        if p.get(cap):
            return True, ""
        return False, f"当前权限档「{p.get('name') or p.get('id')}」不允许这个操作。"

    def _defer_permission(self, why: str) -> ActionReply:
        return ActionReply(
            "", defer=True,
            note=f"{why} 当前用户没有权限执行这个操作；正常回复，不要执行，也不要编造结果。",
        )

    async def _snowluma_status(self, msg, is_owner: bool) -> ActionReply | None:
        ok, _why = self._allowed(msg, "snowluma_query", is_owner)
        if not ok:
            return None
        rt = (self.gateway.accounts.get(msg.account_id) if self.gateway else None)
        client = getattr(rt, "client", None)
        if client is None or not getattr(client, "connected", False):
            return ActionReply("SnowLuma 当前没有连接。")
        try:
            result = await asyncio.wait_for(client.call("get_status", {}, timeout=10), timeout=12)
            data = result.get("data") if isinstance(result, dict) else {}
            if not isinstance(data, dict):
                data = {}
            online = bool(data.get("online"))
            good = bool(data.get("good"))
            uptime = int(data.get("time") or 0)
            try:
                ver = await asyncio.wait_for(client.call("get_version_info", {}, timeout=10), timeout=12)
                vdata = ver.get("data") if isinstance(ver, dict) else {}
                version = str((vdata or {}).get("version") or (vdata or {}).get("app_version") or "")
            except Exception:  # noqa: BLE001
                version = ""
            text = (
                f"SnowLuma：{'在线' if online else '离线'}，"
                f"收发链路{'正常' if good else '异常'}，已运行 {uptime} 秒"
            )
            if version:
                text += f"，版本 {version}"
            return ActionReply(text)
        except Exception as e:  # noqa: BLE001
            log.warning("查询 SnowLuma 状态失败：%s", e)
            return ActionReply("查询 SnowLuma 状态失败。")

    async def _song_intent(self, text: str) -> bool:
        """B站/翻唱候选先让模型确认，不靠正则直接抢任务。"""
        if self.llm is None:
            return False
        try:
            reply = await asyncio.wait_for(
                self.llm.chat(
                    system=(
                        "判断用户是不是在命令你实际执行唱歌/翻唱、B站搜索或音频提取。"
                        "例如“唱起风了”“来一首起风了”“翻唱这首歌”是 ACTION；"
                        "问你会不会唱、聊歌、让你本地跑 RVC/降噪/处理音频是 CHAT。"
                        "只回答 ACTION 或 CHAT。"
                    ),
                    messages=[{"role": "user", "content": text[:1200]}],
                    max_tokens=8,
                    temperature=0.0,
                    stateless=True,
                    session_id="internal:song-intent",
                ),
                timeout=8.0,
            )
        except Exception as e:  # noqa: BLE001
            log.debug("B站/翻唱意图判断失败：%s", e)
            return False
        answer = str(getattr(reply, "text", "") or "").strip().upper()
        return "ACTION" in answer and not getattr(reply, "error", "")

    async def _profile_intent(self, text: str) -> bool:
        """改昵称/头像这类自改操作先让模型确认，别把文件名当 QQ 资料。"""
        if self.llm is None:
            return True
        try:
            reply = await asyncio.wait_for(
                self.llm.chat(
                    system=(
                        "判断用户是不是在直接命令你修改这个 QQ 机器人自身（昵称、头像、资料）。"
                        "例如“以后你叫小若”“把QQ昵称改成小若”“换头像”是 ACTION；"
                        "提到文件名、歌名、别人的账号、或在讨论某个名字是 CHAT。"
                        "只回答 ACTION 或 CHAT。"
                    ),
                    messages=[{"role": "user", "content": text[:1200]}],
                    max_tokens=8,
                    temperature=0.0,
                    stateless=True,
                    session_id="internal:profile-intent",
                ),
                timeout=8.0,
            )
        except Exception as e:  # noqa: BLE001
            log.debug("改资料意图判断失败：%s", e)
            return False
        answer = str(getattr(reply, "text", "") or "").strip().upper()
        return "ACTION" in answer and not getattr(reply, "error", "")

    async def handle(self, msg: InboundMessage, *, is_owner: bool) -> ActionReply | None:
        text = _strip_media_notes(msg.text or "")
        if not text:
            return None
        if re.match(r"^#sl(?:\s|$)", text, re.I):
            return await self._snowluma_status(msg, is_owner)
        # 表情库管理交给模型判断，但不因普通带图聊天或视觉描述里的“表情”二字白跑意图调用。
        has_sticker_media = any(m.kind in ("image", "sticker") for m in (msg.media or []))
        has_image_link = bool(re.search(r"https?://\S+", text))
        sticker_word = ("表情" in text or "表情包" in text)
        followup = any(w in text for w in _STICKER_MANAGE_HINTS)
        recent_context: list[str] = []
        recent_media = None
        if sticker_word or followup:
            recent_context, recent_media = self._recent_sticker_context(msg)
            has_any_media = has_sticker_media or has_image_link or recent_media is not None
            if sticker_word or has_any_media:
                action = await self._sticker_manage_action(
                    text, has_media=has_any_media, context=recent_context,
                )
                if action != "CHAT":
                    return await self._sticker_manage(msg, is_owner, text, action=action, fallback_media=recent_media)
        if re.search(r"(发|来|用|整).{0,6}(表情包|表情)", text) and not re.search(r"(会不会|能不能|可以吗|怎么|是什么|吗[？?]?$)", text):
            return await self._sticker(msg, is_owner, text)
        if any(w in text for w in IMAGE_WORDS) and re.search(r"(换|改|设置|换成|改成)", text):
            if await self._profile_intent(text):
                return await self._avatar(msg, is_owner, text)
            return None
        if any(w in text for w in NAME_WORDS) and re.search(r"(换|改|设置|以后|从今以后|改名|改昵称)", text):
            # “名字改成《某首歌》”通常是在说文件名，不是改 QQ 昵称；
            # 只有明确指向 bot 自己时才走 profile。
            bot_name_context = re.search(
                r"(你的?(名字|昵称|名称)|机器人名|bot\s*名|QQ\s*名|qq\s*名|你叫|改名|改昵称|改\s*bot)",
                text, re.I,
            )
            if bot_name_context and await self._profile_intent(text):
                return await self._name(msg, is_owner, text)
            return None
        if any(w in text for w in WHITELIST_WORDS) and re.search(r"(加|添加|开放|允许|开|加入|移除|删除|取消)", text):
            return await self._whitelist(msg, is_owner, text)
        if any(w in text for w in ADMIN_WORDS) and (msg.at_list or re.search(r"\b\d{5,12}\b", text)):
            return await self._group_admin(msg, is_owner, text)
        # “唱X”“来一首X”“提取B站音频”只做候选；执行与否由模型判断。
        has_song = any(w in text for w in SONG_WORDS)
        has_extract = (any(w in text for w in ("提取", "下载", "要", "拿"))
                       and any(w in text for w in ("音频", "声音", "音乐")))
        if has_song or has_extract:
            if await self._song_intent(text):
                if has_extract and not has_song:
                    return await self._bili_audio(msg, is_owner, text)
                return await self._song(msg, is_owner, text)
            return None
        return None

    # ---------- 表情库管理 ----------
    def _recent_sticker_context(self, msg: InboundMessage) -> tuple[list[str], MediaItem | None]:
        """找同一聊天里刚发过的图，支持“先发图，再说加上”。"""
        if self.db is None:
            return [], None
        try:
            rows = self.db.query(
                "SELECT text, raw, msg_type, event_at FROM episodes "
                "WHERE account_id=? AND chat_id=? AND sender_qq=? AND event_at>=? "
                "ORDER BY event_at DESC LIMIT 8",
                [msg.account_id, msg.chat_id, msg.sender_qq, time.time() - 600],
            )
        except Exception:  # noqa: BLE001
            return [], None
        lines: list[str] = []
        found: MediaItem | None = None
        for row in rows:
            text = str(row["text"] or "")
            lines.append(text[:160])
            if found is not None:
                continue
            if str(row["msg_type"] or "") not in ("image", "sticker") and "[图片]" not in text and "[表情]" not in text:
                continue
            raw = {}
            try:
                raw = json.loads(row["raw"] or "{}")
            except Exception:  # noqa: BLE001
                raw = {}
            for seg in (raw.get("message") or []):
                if not isinstance(seg, dict) or seg.get("type") not in ("image", "mface"):
                    continue
                data = seg.get("data") or {}
                url = str(data.get("url") or "")
                file = str(data.get("file") or "")
                mid = str(raw.get("message_id") or "")
                cached = ""
                if mid:
                    assets = media_assets.lookup(self.db, account_id=msg.account_id, chat_id=msg.chat_id, message_id=mid)
                    if assets:
                        cached = str(assets[0].get("cache_path") or "")
                if url or file or cached:
                    found = MediaItem(
                        kind="image", url=url, file=file, cached_path=cached,
                        origin="direct", source_message_id=mid,
                    )
                    break
        return lines, found

    async def _sticker_manage_action(self, text: str, has_media: bool = False, context: list[str] | None = None) -> str:
        """让模型判断是管理表情库，还是普通聊天/提问。"""
        if self.llm is None:
            return "CHAT"
        try:
            reply = await asyncio.wait_for(
                self.llm.chat(
                    system=(
                        "判断用户是在命令你管理当前账号的表情库，还是在聊天/提问。"
                        "ADD：明确让你把某张表情保存、收进、添加进表情库；"
                        "DELETE：明确让你删除某张表情；"
                        "PERMANENT：明确让你把某张表情永久保存。"
                        "只是问叫什么、问含义、讨论表情、比喻、或没有明确操作时，回答 CHAT。"
                        "如果用户明确是在说刚发过、引用过或正在发的图片，即使当前这句话没有附件，也可以判断 ADD。"
                        "只有完全没有可用的图片线索时，ADD 才回答 CHAT。"
                        "只回答 ADD、DELETE、PERMANENT、CHAT 其中一个。"
                    ),
                    messages=[{"role": "user", "content": (
                        f"当前有图片附件或近期图片：{'是' if has_media else '否'}\n"
                        f"最近聊天：{' / '.join((context or [])[-6:])[:1200]}\n"
                        f"当前消息：{text[:1200]}"
                    )}],
                    max_tokens=16,
                    temperature=0.0,
                    stateless=True,
                    session_id="internal:sticker-intent",
                ),
                timeout=20.0,
            )
        except Exception as e:  # noqa: BLE001
            log.debug("表情管理意图判断失败：%s", e)
            return "CHAT"
        answer = str(getattr(reply, "text", "") or "").strip().upper()
        if getattr(reply, "error", ""):
            return "CHAT"
        for action in ("PERMANENT", "DELETE", "ADD"):
            if action in answer:
                return action
        return "CHAT"

    def _sticker_query(self, text: str, kind: str) -> str:
        s = re.sub(r"https?://\S+", " ", text)
        words = [
            "请", "帮我", "帮忙", "麻烦", "把", "将", "给", "这个", "这张", "那个", "那张",
            "一下", "表情库", "表情包", "表情", "删除", "删掉", "删了", "移除", "去掉", "清理",
            "添加", "加进", "加入", "收进", "收藏", "存进", "保存", "永久", "永远",
            "长期", "保留", "留着", "固定", "偷来的", "偷偷", "库里", "里面", "到", "进",
            "这张图", "图片", "图", "张", "个", "的", "了", "吧", "呗", "啊", "呀",
        ]
        for w in words:
            s = s.replace(w, " ")
        return re.sub(r"\s+", "", s).strip("，。！？、,.!?~～ 「」『』“”\"'()（）")

    async def _sticker_manage(self, msg, is_owner, text, *, action: str = "CHAT", fallback_media: MediaItem | None = None):
        ok, why = self._allowed(msg, "sticker_manage", is_owner)
        if not ok:
            return self._defer_permission(why)
        permanent = action == "PERMANENT"
        delete = action == "DELETE"
        add = action == "ADD"

        media = next((m for m in (msg.media or []) if m.kind in ("image", "sticker")), None) or fallback_media
        data = None
        if media is not None:
            try:
                data = await self.stickers._download(media)
            except Exception as e:  # noqa: BLE001
                return ActionReply(f"这张图下载失败：{str(e)[:100]}")
        elif add:
            m = re.search(r"https?://\S+", text)
            if m:
                from .resource_service import validate_public_url

                ok_url, err_url = validate_public_url(m.group(0))
                if not ok_url:
                    return ActionReply(f"图片链接被拦截：{err_url}")
                try:
                    async with httpx.AsyncClient(timeout=30, follow_redirects=True) as c:
                        r = await c.get(m.group(0), headers={"User-Agent": "Novabot/0.1"})
                        r.raise_for_status()
                        ok_final, err_final = validate_public_url(str(r.url))
                        if not ok_final:
                            return ActionReply(f"图片跳转链接被拦截：{err_final}")
                        data = r.content
                except Exception as e:  # noqa: BLE001
                    return ActionReply(f"图片下载失败：{str(e)[:100]}")

        if add:
            named = re.search(r"(?:叫|名字叫|命名为)\s*([^\s，。！？、]{1,12})", text)
            query = named.group(1).strip() if named else self._sticker_query(text, "add")
        else:
            query = self._sticker_query(text, "permanent" if permanent else "delete")
        owner = str(self.settings.get("security.owner_qq") or "")
        scope = ("owner_only" if msg.chat_type == ChatType.PRIVATE and str(msg.sender_qq) == owner
                 else ("group_safe" if msg.chat_type == ChatType.GROUP else "private_safe"))

        if add:
            if data is None:
                return ActionReply("把要添加的表情图片发给我，或带图片链接。")
            r = self.stickers.add_bytes(
                data, name=(query or (media.name if media else "") or "手动添加")[:12],
                tags=[query] if query else [], source="panel", scope=scope,
                origin_chat=msg.chat_id,
            )
            if not r.get("ok"):
                return ActionReply(r.get("error") or "添加失败。")
            if r.get("existed"):
                return ActionReply(f"「{r['item'].get('name') or '这张表情'}」已经在库里了。")
            return ActionReply(f"已添加表情「{r['item'].get('name') or '新表情'}」，并永久保存。")

        target = None
        if data is not None:
            import hashlib
            md5 = hashlib.md5(data).hexdigest()
            target = next((it for it in self.stickers.list() if it.get("md5") == md5), None)
        if target is None and query:
            found = self.stickers.find(query)
            target = found[0] if found else None
        if target is None:
            return ActionReply("没找到对应的表情；说具体名字，或直接带图/回复那张表情。")

        name = str(target.get("name") or target.get("md5") or "这张表情")
        if delete:
            r = self.stickers.delete(str(target.get("md5") or ""))
            return ActionReply(f"已删除表情「{name}」。" if r.get("ok") else (r.get("error") or "删除失败。"))
        if permanent:
            r = self.stickers.set_permanent(str(target.get("md5") or ""), True)
            return ActionReply(f"「{name}」已永久保存，不会被上限清掉。" if r.get("ok") else (r.get("error") or "设置失败。"))
        return ActionReply("要删除、添加还是永久保存这张表情？")

    # ---------- 表情包 ----------
    async def _sticker(self, msg, is_owner, text):
        ok, why = self._allowed(msg, "sticker_send", is_owner)
        if not ok:
            return self._defer_permission(why)
        query = re.sub(r"(发|来|用|整|给我|一个|一张|个|张|表情包|表情|吧|呗|嘛)", "", text).strip(" ，。！？")
        owner = str(self.settings.get("security.owner_qq") or "")
        pick = self.stickers.pick(query, msg, owner_qq=owner)
        if not pick:
            # “发个表情看看”这类没有具体语义，随机发一张，不要让用户空手。
            pick = self.stickers.random_pick(msg, owner_qq=owner)
        if not pick:
            return ActionReply("表情库里没有合适的；先让我偷几张，或者到聊天 → 表情包上传。")
        self.stickers.mark_used(str(pick.get("md5") or ""))
        return ActionReply("", sticker=str(pick.get("md5") or ""))

    # ---------- 头像 ----------
    async def _avatar(self, msg, is_owner, text):
        ok, why = self._allowed(msg, "avatar", is_owner)
        if not ok:
            return self._defer_permission(why)
        item = next((m for m in msg.media if m.kind in ("image", "sticker")), None)
        url = item.url if item else ""
        if not url:
            found = re.search(r"https?://\S+", text)
            url = found.group(0) if found else ""
        if not url:
            return ActionReply("把要换的头像图片发给我，或带一个图片链接。")
        client = self._client()
        if client is None:
            return ActionReply("当前账号没连上，换不了头像。")
        from .resource_service import validate_public_url

        ok_url, err_url = validate_public_url(url)
        if not ok_url:
            return ActionReply(f"头像链接被拦截：{err_url}")
        try:
            async with httpx.AsyncClient(timeout=30, follow_redirects=True) as c:
                r = await c.get(url)
                r.raise_for_status()
                ok_final, err_final = validate_public_url(str(r.url))
                if not ok_final:
                    return ActionReply(f"头像跳转链接被拦截：{err_final}")
                if len(r.content) > 8 * 1024 * 1024:
                    return ActionReply("图片太大了，换一张 8MB 以内的。")
                b64 = base64.b64encode(r.content).decode()
            await client.call("set_qq_avatar", {"file": "base64://" + b64})
            return ActionReply("头像已经换了。")
        except Exception as e:  # noqa: BLE001
            log.warning("换头像失败：%s", e)
            return ActionReply(f"换头像失败：{str(e)[:160]}")

    # ---------- bot 名称 ----------
    async def _name(self, msg, is_owner, text):
        if "叫什么" in text or "名字是什么" in text:
            return None
        ok, why = self._allowed(msg, "profile", is_owner)
        if not ok:
            return self._defer_permission(why)
        name = ""
        for pat in (r"叫[「『“\"']?([^」』”\"'，。！？\s]{1,20})", r"(?:改成|换成|设置为)[「『“\"']?([^」』”\"'，。！？\s]{1,20})"):
            m = re.search(pat, text)
            if m:
                name = m.group(1).strip()
                break
        if not name:
            return ActionReply("要改成什么名字？比如：以后你叫小若。")
        client = self._client()
        if client is None:
            return ActionReply("当前账号没连上，改不了名称。")
        try:
            await client.call("set_qq_profile", {"nickname": name})
            return ActionReply(f"名称已经改成「{name}」。")
        except Exception as e:  # noqa: BLE001
            log.warning("改名称失败：%s", e)
            return ActionReply(f"改名称失败：{str(e)[:160]}")

    # ---------- 白名单 ----------
    async def _whitelist(self, msg, is_owner, text):
        ok, why = self._allowed(msg, "whitelist", is_owner)
        if not ok:
            return self._defer_permission(why)
        if re.search(r"(删|移除|取消|关闭).{0,6}白名单", text):
            return ActionReply("白名单移除要在面板里确认，聊天里先只做添加。")
        # 用运行时那份 settings，才能落到当前账号；私聊里说“把这个群加进来”
        # 也要写进群白名单，不能按聊天类型一刀切。
        settings = getattr(self, "settings", None) or Settings(
            self.db, account_id=self.account_id
        )
        want_group = msg.chat_type == ChatType.GROUP or "群" in text
        key = (
            "security.group_whitelist" if want_group else "security.private_whitelist"
        )
        current = list(settings.get(key) or [])
        bot_qq = str(self._bot_qq(msg))
        at_others = [str(x) for x in (msg.at_list or []) if str(x) and str(x) != bot_qq and str(x) != "all"]
        target = ""
        m = re.search(r"\b(\d{5,12})\b", text)
        if want_group:
            if m:
                target = m.group(1)
            elif msg.chat_type == ChatType.GROUP:
                target = str(msg.group_id or "")
        else:
            if at_others:
                target = at_others[0]
            elif m:
                target = m.group(1)
            else:
                target = str(msg.sender_qq)
        if not target:
            return ActionReply("要把谁/哪个群加白名单？")
        if target in current:
            return ActionReply(f"已经在白名单里了：{target}")
        current.append(target)
        settings.set(key, current[-500:])
        return ActionReply(f"已加入白名单：{target}")

    # ---------- 群管 ----------
    async def _group_admin(self, msg, is_owner, text):
        ok, why = self._allowed(msg, "group_admin", is_owner)
        if not ok:
            return self._defer_permission(why)
        if msg.chat_type != ChatType.GROUP:
            return ActionReply("群管操作只能在群里做。")
        client = self._client()
        if client is None:
            return ActionReply("当前账号没连上，群管操作没法执行。")
        bot_qq = str(self._bot_qq(msg))
        targets = [str(x) for x in (msg.at_list or []) if str(x).isdigit() and str(x) != bot_qq]
        if not targets:
            m = re.search(r"\b(\d{5,12})\b", text)
            if m and m.group(1) != bot_qq:
                targets = [m.group(1)]
        if not targets:
            return ActionReply("要操作谁？@ 一下对方。")
        try:
            if "禁言" in text:
                if any(w in text for w in ("解除", "取消", "解禁")):
                    for uid in targets:
                        await client.call("set_group_ban", {
                            "group_id": int(msg.group_id or 0), "user_id": int(uid),
                            "duration": 0,
                        })
                    return ActionReply(f"已解除禁言：{', '.join(targets)}。")
                seconds = 600
                m = re.search(r"(\d+)\s*(秒|分钟|小时|天)", text)
                if m:
                    n = int(m.group(1))
                    unit = m.group(2)
                    seconds = n if unit == "秒" else n * 60 if unit == "分钟" else n * 3600 if unit == "小时" else n * 86400
                duration = max(60, seconds)
                for uid in targets:
                    await client.call("set_group_ban", {
                        "group_id": int(msg.group_id or 0), "user_id": int(uid),
                        "duration": int(duration),
                    })
                mins = max(1, round(duration / 60))
                return ActionReply(f"已禁言 {', '.join(targets)} {mins} 分钟。")
            if "踢" in text:
                for uid in targets:
                    await client.call("set_group_kick", {
                        "group_id": int(msg.group_id or 0), "user_id": int(uid), "reject_add_request": False,
                    })
                return ActionReply(f"已踢出 {', '.join(targets)}。")
            if "管理" in text:
                enable = "取消" not in text
                for uid in targets:
                    await client.call("set_group_admin", {
                        "group_id": int(msg.group_id or 0), "user_id": int(uid), "enable": enable,
                    })
                return ActionReply(("已设为管理员：" if enable else "已取消管理员：") + ", ".join(targets))
        except Exception as e:  # noqa: BLE001
            log.warning("群管操作失败：%s", e)
            return ActionReply(f"群管操作失败：{str(e)[:160]}")
        return None

    # ---------- B 站音频提取 ----------
    async def _bili_audio(self, msg, is_owner, text):
        ok, why = self._allowed(msg, "song", is_owner)
        if not ok:
            return self._defer_permission(why)
        from .song_module import SongModule

        svc = SongModule(self.db, self.settings, getattr(self.settings, "account_id", ""))
        if not svc.status().get("enabled"):
            return ActionReply("B 站音频模块还没启用（设置 → 模块 → 翻唱）。")
        title = re.sub(r"(帮我|帮忙|请|从|去|在)?\s*(B站|b站|bilibili)\s*(上|里)?\s*", "", text)
        title = re.sub(r"(提取|下载|要|拿|一下|的)?\s*(音频|声音|音乐).*", "", title)
        title = re.sub(r"^(翻唱|唱一首|唱个|来一首歌?|来一首)\s*", "", title)
        title = title.strip(" 《》「」“”\"'")
        if not title:
            return ActionReply("要提取哪个 B 站视频？给我 BV 号、链接或歌名。")
        try:
            vid = find_video_id(text)
            if vid:
                info = await svc.bili.resolve(text)
                song = {"id": info["bvid"], "name": info["title"]}
            else:
                songs = await svc.search(title, 3)
                if not songs:
                    return ActionReply(f"B 站没搜到《{title}》。")
                song = songs[0]
            job = svc.start(song_id=song["id"], name=song["name"], voice="", pitch=0, extract_only=True)
            if not job.get("ok"):
                return ActionReply(job.get("error") or "提取任务没起来。")
            j = job["job"]
            asyncio.create_task(self._send_song_when_done(msg.chat_id, svc, j["id"]))
            return ActionReply(f"开始从 B 站提取《{song['name']}》的音频，好了发给你。")
        except Exception as e:  # noqa: BLE001
            log.warning("B 站提取失败：%s", e)
            return ActionReply(f"B 站提取失败：{str(e)[:160]}")

    # ---------- 翻唱 ----------
    async def _song(self, msg, is_owner, text):
        ok, why = self._allowed(msg, "song", is_owner)
        if not ok:
            return self._defer_permission(why)
        from .song_module import SongModule

        svc = SongModule(self.db, self.settings, getattr(self.settings, "account_id", ""))
        status = svc.status()
        if not status.get("ready"):
            if status.get("extract_ready"):
                return await self._bili_audio(msg, is_owner, text)
            return ActionReply(status.get("message") or "翻唱模块还没准备好。")
        title = re.sub(r".{0,3}(翻唱|唱一首|唱个|来一首歌?|来一首|唱)\s*", "", text).strip(" 《》「」“”\"'")
        if not title:
            return ActionReply("想翻唱哪首歌？比如：翻唱《起风了》。")
        try:
            songs = await svc.search(title, 3)
            if not songs:
                return ActionReply(f"没搜到《{title}》，换个歌名试试。")
            song = songs[0]
            voice = str(self.settings.get("module.song_default_voice") or "")
            job = svc.start(song_id=song["id"], name=song["name"], voice=voice, pitch=int(self.settings.get("module.song_pitch") or 0))
            if not job.get("ok"):
                return ActionReply(job.get("error") or "翻唱任务没起来。")
            j = job["job"]
            asyncio.create_task(self._send_song_when_done(msg.chat_id, svc, j["id"]))
            return ActionReply(f"开始翻唱《{song['name']}》，好了我发给你。")
        except Exception as e:  # noqa: BLE001
            log.warning("翻唱失败：%s", e)
            return ActionReply(f"翻唱失败：{str(e)[:160]}")

    async def _send_song_when_done(self, chat_id: str, svc, job_id: str) -> None:
        client = self._client()
        if client is None:
            return
        for _ in range(600):
            job = svc.jobs.get(job_id) or {}
            if job.get("status") == "done" and job.get("file"):
                path = svc.cache / job["file"]
                if path.is_file():
                    try:
                        from .models import OutboundMessage

                        if job.get("extract_only"):
                            await client.send(OutboundMessage(chat_id=chat_id, file=str(path), file_name=path.name))
                        else:
                            await client.send(OutboundMessage(chat_id=chat_id, voice=str(path)))
                    except Exception as e:  # noqa: BLE001
                        log.warning("翻唱发送失败：%s", e)
                return
            if job.get("status") == "error":
                return
            await asyncio.sleep(2)

    def _client(self):
        rt = self.gateway.get(self.account_id) if self.gateway else None
        return rt.client if rt else None

    def _bot_qq(self, msg) -> str:
        rt = self.gateway.get(self.account_id) if self.gateway else None
        qq = str(getattr(rt, "bot_qq", "") or "")
        if qq:
            return qq
        raw = getattr(msg, "raw", None) or {}
        if isinstance(raw, dict) and raw.get("self_id"):
            return str(raw["self_id"])
        try:
            return str(self.settings.get("gateway.bot_qq") or "")
        except Exception:  # noqa: BLE001
            return ""
