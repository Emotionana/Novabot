"""注意筛。

决定一条消息值不值得回。
规则先判，判不出来才调模型。

这一层是整个系统里最省 token 的地方——
80% 的消息在这里被挡掉，不会走到模型。
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from dataclasses import dataclass, field
from enum import StrEnum

from ..models import ChatType, InboundMessage

log = logging.getLogger(__name__)

class Action(StrEnum):
    REPLY = "reply"        # 回
    IGNORE = "ignore"      # 不回，只记账
    DEFER = "defer"        # 判不出来，交给模型判

@dataclass
class Decision:
    """一条消息的处理决定。"""

    action: Action = Action.IGNORE
    reason: str = ""                 # 为什么这么判（给人看的）
    rule: str = ""                   # 哪条规则命中的
    # 优先级加分（用于多个规则冲突时）
    priority: int = 0
    # 判不出来时给模型看的提示
    hint: str = ""
    # 附加：这条消息的重要度（0-1）
    importance: float = 0.0

def _ci_contains(text: str, names) -> bool:
    """名字/唤醒词大小写不敏感；中文不受影响。"""
    folded = str(text or "").casefold()
    return any(str(n) and str(n).casefold() in folded for n in (names or []))


@dataclass
class ChatState:
    """注意筛需要的会话状态（外部传进来，不自己查库）。"""

    last_reply_at: float = 0.0        # 上次回复时间
    pending_followup: float = 0.0     # 兼容旧字段：最近一个窗口
    followup_sender: str = ""          # 兼容旧字段：最近一个唤醒者
    followups: dict[str, float] = field(default_factory=dict)  # 每个唤醒者独立截止时间
    recent_senders: list[str] = field(default_factory=list)  # 最近说过话的人
    per_user_count: dict[str, int] = field(default_factory=dict)  # 每人每分钟计数
    minute_key: str = ""
    debounce_token: float = 0.0       # 兼容旧字段
    debounce_tokens: dict[str, float] = field(default_factory=dict)  # 每个发送者独立防抖令牌
    batch_woken_senders: set[str] = field(default_factory=set)  # 同批次前几条已唤醒的发送者

class Attention:
    """注意筛。

    规则按优先级从高到低判，命中就返回。
    """

    def __init__(self, settings, llm=None):
        self.settings = settings
        self.llm = llm
        self._window_counts: dict[str, list[float]] = {}  # chat_id -> 回复时间戳
        # 本次判定里“准备记一笔”的频率配额；真回了才提交
        self._rate_ticket: tuple[str, float] | None = None

    # -- 主入口 ----------------------------------------------------------

    def judge(
        self,
        msg: InboundMessage,
        state: ChatState,
        *,
        is_owner: bool = False,
        last_bot_reply_id: int | None = None,
        bot_names: list[str] | None = None,
        defer_commit: bool = False,
    ) -> Decision:
        """判这条要不要回。

        last_bot_reply_id 是我上一条消息的 episode id，
        用来判断「回复的是不是我」——别人之间互相回复不算叫我。
        """
        text = (msg.text or "").strip()
        now = msg.event_at or time.time()
        self._rate_ticket = None
        self._defer_commit = bool(defer_commit)

        # 1. 总开关
        if not self.settings.get("reply.enabled"):
            return Decision(Action.IGNORE, "回复总开关关着", "reply.enabled")

        # 2. 屏蔽词
        blocked = self._hit_blocklist(text)
        if blocked:
            return Decision(Action.IGNORE, f"含屏蔽词「{blocked}」", "reply.blacklist_words")

        ats = [str(x) for x in (msg.at_list or [])]
        bot_qq = str(self.settings.get("gateway.bot_qq") or "")
        if ("all" in ats and (not bot_qq or bot_qq not in ats)
                and not bool(self.settings.get("reply.at_all_wake"))):
            return Decision(Action.IGNORE, "只@了所有人", "at_all_ignored")

        if self._is_sl_command(text):
            if self._sl_allowed(msg, is_owner):
                if msg.chat_type == ChatType.GROUP:
                    return Decision(Action.REPLY, "#sl 查询", "sl_command", priority=85, importance=0.9)
            else:
                if msg.chat_type == ChatType.PRIVATE:
                    return Decision(Action.IGNORE, "无权限且未唤醒", "sl_unauthorized")
                called = self._is_called(
                    msg, text, last_bot_reply_id=last_bot_reply_id, bot_names=bot_names
                )
                in_window = self._is_followup(text, msg, state)
                if not called and not in_window:
                    return Decision(Action.IGNORE, "无权限且未唤醒", "sl_unauthorized")

        # 接话窗口严格只接唤醒者：其他人的消息只进上下文，不触发回复。
        active_followups = self._active_followups(state, now)
        if (
            msg.chat_type == ChatType.GROUP
            and self.settings.get("reply.followup_sender_only", True)
            and active_followups
            and msg.sender_qq not in active_followups
            and not self._is_called(
                msg, text, last_bot_reply_id=last_bot_reply_id, bot_names=bot_names
            )
        ):
            return Decision(Action.IGNORE, "接话窗口只接唤醒者", "followup_other_sender")

        # 私聊空消息（例如 QQ 的邀请卡片没有文本）不回复；图片/语音/文件已有占位文本。
        if msg.chat_type is ChatType.PRIVATE and not text and not (msg.media or []):
            return Decision(Action.IGNORE, "私聊空消息", "private_empty")

        # 当前聊天被 /reply off 关闭时，除了指令本身不再回复。
        try:
            muted = [str(x) for x in (self.settings.get("reply.muted_chats") or [])]
        except Exception:  # noqa: BLE001
            muted = []
        if str(msg.chat_id) in muted:
            return Decision(Action.IGNORE, "当前聊天已关闭回复", "chat_muted")

        # 3. 主人：必回，不吃群聊频率；防抖在 pipeline 统一等待
        if is_owner and self.settings.get("reply.owner_always"):
            return Decision(Action.REPLY, "主人", "reply.owner_always", priority=100, importance=1.0)

        # 4. 私聊：必回，不吃群聊频率；防抖在 pipeline 统一等待
        if msg.chat_type == ChatType.PRIVATE:
            if self.settings.get("reply.private_always"):
                return Decision(Action.REPLY, "私聊", "reply.private_always", priority=90, importance=0.8)
            # 私聊不总是回 → 走群那套规则
            return self._group_rules(msg, state, now, is_owner, text, last_bot_reply_id, bot_names)

        # 5. 群聊
        return self._group_rules(msg, state, now, is_owner, text, last_bot_reply_id, bot_names)

    # -- 群聊规则 --------------------------------------------------------

    def _sl_allowed(self, msg: InboundMessage, is_owner: bool) -> bool:
        if is_owner:
            return True
        try:
            from ..permissions import PermissionService
            db = getattr(self.settings, "db", None)
            if db is None:
                return False
            p = PermissionService(db, self.settings).profile_for(
                msg, str(self.settings.get("security.owner_qq") or "")
            )
            return bool(p.get("snowluma_query"))
        except Exception:  # noqa: BLE001
            return False

    def _is_sl_command(self, text: str) -> bool:
        return bool(re.match(r"^#sl(?:\s|$)", str(text or "").strip(), re.I))

    def _direct_wake(self, msg: InboundMessage, last_bot_reply_id: int | None) -> bool:
        bot_qq = str(self.settings.get("gateway.bot_qq") or "")
        ats = [str(x) for x in (msg.at_list or [])]
        return bool(
            getattr(msg, "poke", False)
            or (bot_qq and bot_qq in ats)
            or ("all" in ats and bool(self.settings.get("reply.at_all_wake")))
            or (msg.reply_to and last_bot_reply_id and msg.reply_to == last_bot_reply_id)
        )

    @staticmethod
    def _is_explicit_vocative(text: str, names: list[str]) -> bool:
        """明确直接呼唤（句首「名字 + 停顿标点/空格」、纯名字、句尾「停顿 + 名字」）。

        这类写法几乎 100% 是在叫群里的 bot，直接放行避免被小模型误判为 MENTION；
        句中无分隔提及（如聊游戏角色「木偶强度」「折纸池子」）则交由 _model_is_call 过滤。
        """
        s = str(text or "").strip()
        if not s or not names:
            return False
        s_fold = s.casefold()
        for raw_name in sorted(names, key=len, reverse=True):
            n = str(raw_name or "").strip().casefold()
            if not n:
                continue
            esc = re.escape(n)
            # 1) 整句只有名字（可带标点/语气符号）
            if re.fullmatch(rf"[\s,，。！？!?~～…、]*{esc}[\s,，。！？!?~～…、]*", s_fold):
                return True
            # 2) 句首「名字 + 逗号/冒号/空格/问号/感叹号」（如「折纸，寻常运动消耗的卡路里量」「木偶 帮我看看」）
            if re.match(rf"^{esc}[\s,，、:：!！?？]+", s_fold):
                return True
            # 3) 句尾「逗号/空格 + 名字」（如「在吗，折纸」「帮我查下 木偶？」）
            if re.search(rf"[\s,，、]+{esc}[\s。！？!?~～…]*$", s_fold):
                return True
        return False

    async def _model_is_call(self, msg: InboundMessage, text: str, names: list[str]) -> str:
        """自然语言里非句首直呼出现名字时，交给模型判 CALL / MENTION。"""
        if self.llm is None or not names:
            return ""
        try:
            reply = await asyncio.wait_for(
                self.llm.chat(
                    system=(
                        "你在判断一条 QQ 群消息是在叫群里的这个 bot，还是只是在聊同名游戏/动漫角色或第三人称提到它。"
                        "只输出 CALL 或 MENTION，不要解释。"
                        "CALL=直接对群里的 bot 说话、提问或下指令；"
                        "MENTION=在聊游戏/动漫角色（如强度、抽卡、配队、剧情）或跟别人提起它。"
                    ),
                    messages=[{"role": "user", "content": f"bot名字：{'、'.join(names)}\n消息：{text[:500]}"}],
                    max_tokens=4,
                    temperature=0.0,
                    stateless=True,
                    session_id="internal:vocative",
                    account_id=msg.account_id,
                ),
                timeout=3.0,
            )
        except Exception as e:  # noqa: BLE001
            log.debug("唤醒判定失败：%s", e)
            return ""
        out = str(getattr(reply, "text", "") or "").upper()
        if "MENTION" in out or "提到" in out:
            return "MENTION"
        if "CALL" in out or "叫" in out:
            return "CALL"
        return ""

    async def judge_async(
        self,
        msg: InboundMessage,
        state: ChatState,
        *,
        is_owner: bool = False,
        last_bot_reply_id: int | None = None,
        bot_names: list[str] | None = None,
        defer_commit: bool = False,
    ) -> Decision:
        decision = self.judge(
            msg, state, is_owner=is_owner,
            last_bot_reply_id=last_bot_reply_id,
            bot_names=bot_names, defer_commit=defer_commit,
        )
        text = self._wake_text(msg, str(msg.text or "").strip())
        if decision.action not in (Action.REPLY, Action.DEFER) or msg.chat_type is not ChatType.GROUP:
            return decision
        if self._direct_wake(msg, last_bot_reply_id):
            return decision
        names = [str(n) for n in (bot_names or []) if str(n).strip()]
        names = list(dict.fromkeys(names))
        if not _ci_contains(text, names):
            return decision
        if self._is_explicit_vocative(text, names):
            return decision
        verdict = await self._model_is_call(msg, text, names)
        if verdict == "MENTION":
            return Decision(Action.IGNORE, "提到名字，不是叫它", "vocative_model")
        return decision

    def _group_rules(
        self, msg: InboundMessage, state: ChatState, now: float, is_owner: bool, text: str,
        last_bot_reply_id: int | None = None,
        bot_names: list[str] | None = None,
    ) -> Decision:
        mode = self.settings.get("reply.group_mode")

        # 被叫到了吗（含同批次前几条已触发唤醒的情况）
        called = self._is_called(
            msg, text, last_bot_reply_id=last_bot_reply_id, bot_names=bot_names
        )
        sender_key = str(msg.sender_qq or "")
        if not called and int(getattr(msg, "batch_count", 0) or 0) > 1 and sender_key in state.batch_woken_senders:
            state.batch_woken_senders.discard(sender_key)
            called = True
        elif called and int(getattr(msg, "batch_count", 0) or 0) > 1:
            state.batch_woken_senders.discard(sender_key)

        # 唤醒词只在这里开窗；后续普通消息不续期。
        if called:
            self._arm_wake(state, msg, now)
            if not text:
                text = "（@了你）"
                msg.text = text
            self._commit_rate_if_ready()
            return Decision(Action.REPLY, "被叫到了", "called", priority=80, importance=0.9)

        if self._is_followup(text, msg, state):
            d = self._check_limits(msg, state, now)
            if d:
                return d
            self._commit_rate_if_ready()
            return Decision(Action.REPLY, "接话窗口内", "followup", priority=70, importance=0.6)

        # 按模式判
        if mode == "mention":
            return Decision(Action.IGNORE, "没叫我", "mention_only")

        if mode == "never":
            return Decision(Action.IGNORE, "群聊设为从不主动回", "never")

        if mode == "always":
            d = self._check_noise(text)
            if d:
                return d
            d = self._check_limits(msg, state, now)
            if d:
                return d
            self._commit_rate_if_ready()
            return Decision(Action.REPLY, "设为每条都回", "always", priority=50, importance=0.5)

        if mode == "random":
            # 先过噪音筛
            d = self._check_noise(text)
            if d:
                return d
            d = self._check_limits(msg, state, now)
            if d:
                return d
            prob = self.settings.get("reply.probability") or 0
            if prob <= 0:
                return Decision(Action.IGNORE, "随机概率为 0", "random_zero")
            # 用消息内容做确定性随机，同一条消息判两次结果一致
            if _hash_ratio(msg.chat_id + str(int(msg.event_at))) < prob:
                self._commit_rate_if_ready()
                return Decision(Action.REPLY, f"随机命中（{prob:.0%}）", "random_hit", priority=30, importance=0.4)
            return Decision(Action.IGNORE, f"随机未命中（{prob:.0%}）", "random_miss")

        if mode == "smart":
            d = self._check_noise(text)
            if d:
                return d
            d = self._check_limits(msg, state, now)
            if d:
                return d
            # 判不出来，交给模型
            return Decision(
                Action.DEFER, "需要判相关性", "smart",
                priority=10,
                hint=f"这条群消息要不要接？群名「{msg.group_name or ''}」，内容：{text[:80]}",
                importance=0.4,
            )

        return Decision(Action.IGNORE, f"未知模式 {mode}", "unknown_mode")

    # -- 具体规则 --------------------------------------------------------

    def _wake_text(self, msg: InboundMessage, text: str) -> str:
        """如果 @ 的是别人，去掉管理端补的 @别人 前缀，避免同名误唤醒。"""
        ats = [str(x) for x in (getattr(msg, "at_list", None) or [])]
        bot_qq = str(self.settings.get("gateway.bot_qq") or "")
        if ats and (not bot_qq or bot_qq not in ats):
            text = str(text or "")
            # 只剥离被 @ 的那个人的 @昵称，不用整段前缀正则，
            # 避免昵称里带唤醒词或昵称含空格时误唤醒。
            names = [str(x) for x in (getattr(msg, "at_names", None) or []) if str(x).strip()]
            # people 表名和 QQ 实际显示名可能不一致；at 段里的显示名也一起剥。
            try:
                for seg in ((getattr(msg, "raw", None) or {}).get("message") or []):
                    if not isinstance(seg, dict) or seg.get("type") != "at":
                        continue
                    data = seg.get("data") or {}
                    if str(data.get("qq") or "") in ats and data.get("name"):
                        names.append(str(data.get("name")))
            except Exception:  # noqa: BLE001
                pass
            for name in dict.fromkeys(names):
                text = text.replace(f"@{name}", " ")
            if not names:
                text = re.sub(r"^(?:@\S+\s+)+", "", text)
            return text.strip()
        return str(text or "").strip()

    def _is_called(
        self,
        msg: InboundMessage,
        text: str,
        *,
        last_bot_reply_id: int | None = None,
        bot_names: list[str] | None = None,
    ) -> bool:
        """有没有叫到我。

        last_bot_reply_id 是我上一条消息的 episode id。
        只有「回复的是我的消息」才算叫我，别人之间互相回复不算。
        """
        # 戳一戳：默认当唤醒，也可以关掉
        if getattr(msg, "poke", False):
            return bool(self.settings.get("reply.poke_wake", True))

        # 唤醒只看用户原始正文；引用、转发、@昵称不参与。
        source = getattr(msg, "wake_text", None)
        if source is None:
            source = text
        text = self._wake_text(msg, source)
        # @ 了机器人
        bot_qq = str(self.settings.get("gateway.bot_qq") or "")
        at_list = [str(x) for x in (msg.at_list or [])]
        if bot_qq and bot_qq in at_list:
            return True
        if "all" in at_list and bool(self.settings.get("reply.at_all_wake")):
            return True
        # 回复了我的消息（不是随便回复谁）
        if msg.reply_to and last_bot_reply_id and msg.reply_to == last_bot_reply_id:
            return True

        # 呼语三级判断（名字/昵称/上下文），比单纯子串准一些
        names = [n for n in (bot_names or []) if n]
        if names:
            try:
                from .vocative import VocativeJudge

                judge = VocativeJudge(names)
                res = judge.judge(
                    text,
                    at_list=msg.at_list,
                    bot_qq=bot_qq,
                    reply_to=msg.reply_to,
                    last_bot_reply_id=last_bot_reply_id,
                    is_private=msg.chat_type is ChatType.PRIVATE,
                )
                if res.is_call:
                    return True
            except Exception:  # noqa: BLE001
                pass
            # 人格卡本名/别名直接出现也算叫到；保持原来的唤醒词手感。
            if _ci_contains(text, names):
                return True

        # 没有激活人格卡时，只认 @ / 回复 / 戳一戳，不再有额外唤醒词。
        return False

    def _check_noise(self, text: str, *, skip_short: bool = False) -> Decision | None:
        """噪音筛：表情、单字、纯链接。

        skip_short=True 时跳过「少于 N 字」这条（比如对方在回复我的话，短也是回应）。
        """
        if not text:
            return Decision(Action.IGNORE, "空消息", "empty")

        if self.settings.get("reply.ignore_stickers") and _is_sticker_only(text):
            return Decision(Action.IGNORE, "纯表情", "sticker_only")

        if not skip_short:
            min_chars = self.settings.get("reply.ignore_min_chars") or 0
            if min_chars and _visible_len(text) < min_chars:
                return Decision(Action.IGNORE, f"少于 {min_chars} 字", "too_short")

        if self.settings.get("reply.ignore_links_only") and _is_link_only(text):
            return Decision(Action.IGNORE, "纯链接", "link_only")

        return None

    def _check_limits(self, msg: InboundMessage, state: ChatState, now: float) -> Decision | None:
        return self._check_rate(msg, now)

    def _check_rate(self, msg: InboundMessage, now: float) -> Decision | None:
        """群聊里同一个人在一个时间窗口内最多能被回多少条。"""
        if msg.chat_type != ChatType.GROUP:
            return None
        try:
            window = float(self.settings.get("reply.group_rate_window_sec") or 0)
            limit = int(self.settings.get("reply.group_rate_max_msgs") or 0)
        except Exception:  # noqa: BLE001
            return None
        if window <= 0 or limit <= 0:
            return None
        key = f"{msg.account_id}:{msg.chat_id}:{msg.sender_qq}"
        cutoff = now - window
        entries = [t for t in self._window_counts.get(key, []) if t > cutoff]
        self._window_counts[key] = entries
        if len(entries) >= limit:
            return Decision(
                Action.IGNORE,
                f"这个人 {window:.0f} 秒内已被回 {len(entries)} 条（上限 {limit}）",
                "rate_limit",
            )
        self._rate_ticket = (key, now)
        return None

    def _commit_rate(self) -> None:
        """确认要回了才记一笔。"""
        ticket, self._rate_ticket = self._rate_ticket, None
        if not ticket:
            return
        key, at = ticket
        self._window_counts.setdefault(key, []).append(at)

    def _commit_rate_if_ready(self) -> None:
        """pipeline 延迟提交时，等防抖结束再记账。"""
        if not getattr(self, "_defer_commit", False):
            self._commit_rate()

    def commit_pending_rate(self) -> None:
        """防抖结束后提交这次回复的配额。"""
        self._commit_rate()

    def _arm_wake(self, state: ChatState, msg: InboundMessage, now: float) -> None:
        """只有唤醒词/点名/@ 才开窗；普通消息和回复都不续期。"""
        try:
            seconds = float(self.settings.get("reply.followup_sec") or 0)
        except Exception:  # noqa: BLE001
            seconds = 0
        if seconds > 0:
            deadline = now + seconds
            sender = str(msg.sender_qq or "")
            state.followups[sender] = deadline
            state.pending_followup = deadline
            state.followup_sender = sender
            state.followups = {k: v for k, v in state.followups.items() if v > now}

    def refresh_wake_after_reply(
        self, state: ChatState, msg: InboundMessage, now: float | None = None
    ) -> None:
        """唤醒那一轮实际回复完成后，从回复完成时刻重新对齐窗口截止时间。

        避免防抖 + 模型生成耗时把原本的唤醒窗口吃光；仅用于 rule=='called'，普通 followup 不调用。
        """
        self._arm_wake(state, msg, float(now if now is not None else time.time()))

    def _active_followups(self, state: ChatState, now: float) -> dict[str, float]:
        active = {k: v for k, v in state.followups.items() if v > now}
        if state.pending_followup > now and state.followup_sender:
            active.setdefault(state.followup_sender, state.pending_followup)
        return active

    def _is_followup(self, text: str, msg: InboundMessage, state: ChatState) -> bool:
        """这个发送者自己是否在接话窗口内；每个人窗口独立。"""
        sender = str(msg.sender_qq or "")
        now = msg.event_at or time.time()
        if state.followups.get(sender, 0.0) > now:
            return True
        # 兼容旧字段/旧测试；新逻辑每个人窗口独立，不再要求最近发送者列表。
        if state.followup_sender == sender and state.pending_followup > now:
            return bool(state.recent_senders and sender in state.recent_senders[-10:])
        return False

    def _hit_blocklist(self, text: str) -> str:
        for w in self.settings.get("reply.blacklist_words") or []:
            if w and w in text:
                return w
        return ""

    # -- 重要度 ----------------------------------------------------------

    def score_importance(self, msg: InboundMessage, *, is_owner: bool = False) -> float:
        """给消息打个重要度分（0-1），后续用来决定带多少记忆。"""
        s = 0.3
        text = msg.text or ""

        if is_owner:
            s += 0.4
        if self._is_called(msg, text):
            s += 0.3
        if msg.chat_type == ChatType.PRIVATE:
            s += 0.2
        if "?" in text or "？" in text:
            s += 0.15
        if len(text) > 30:
            s += 0.1
        if _visible_len(text) < 5:
            s -= 0.15

        return max(0.0, min(1.0, s))

    # -- 清理 ------------------------------------------------------------

    def cleanup(self, now: float | None = None) -> None:
        """清掉过期的计数（定期调）。"""
        now = now or time.time()
        try:
            window = float(self.settings.get("reply.group_rate_window_sec") or 60)
        except Exception:  # noqa: BLE001
            window = 60
        cutoff = now - max(60.0, window * 2)
        for key in list(self._window_counts):
            entries = [t for t in self._window_counts[key] if t > cutoff]
            if entries:
                self._window_counts[key] = entries
            else:
                del self._window_counts[key]

# ---------------------------------------------------------------------------
# 文本工具
# ---------------------------------------------------------------------------

_RE_CQ = re.compile(r"\[CQ:[^\]]+\]")
_RE_URL = re.compile(r"https?://\S+|www\.\S+")

def _visible_len(text: str) -> int:
    """去掉 CQ 码、表情标记后的可见字符数。"""
    cleaned = _RE_CQ.sub("", text)
    cleaned = re.sub(r"\[[^\]]{0,10}\]", "", cleaned)
    return len(cleaned.strip())

def _is_sticker_only(text: str) -> bool:
    """纯表情/图片。"""
    cleaned = _RE_CQ.sub("", text).strip()
    if not cleaned:
        return True
    # 只剩方括号标记
    return bool(re.fullmatch(r"(\[[^\]]{0,10}\]\s*)+", cleaned))

def _is_link_only(text: str) -> bool:
    """纯链接。"""
    cleaned = _RE_URL.sub("", text)
    cleaned = _RE_CQ.sub("", cleaned).strip()
    return not cleaned

def _hash_ratio(s: str) -> float:
    """字符串哈希到 0-1，用来做确定性随机。"""
    h = 0
    for c in s:
        h = (h * 31 + ord(c)) & 0xFFFFFFFF
    return h / 0xFFFFFFFF
