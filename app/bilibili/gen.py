"""用现有模型 + 人格写评论 / 回复。

只负责"生成"和"文本闸门"，发不发由 engage 决定。
"""

from __future__ import annotations

import difflib
import logging
import re

log = logging.getLogger(__name__)

MAX_CHARS = 60
MIN_CHARS = 8

BANNED = (
    "http", "www.", ".com", ".cn", "@", "微信", "加群", "qq群", "私信",
    "代练", "接单", "刷单", "返利", "投资", "理财", "赌博", "博彩",
)

STYLE_HINT = {
    "casual": "像随手打的一句话，口语，可以有一点点情绪",
    "tease": "轻微吐槽，别刻薄，不针对人",
    "question": "真心想知道答案的一个短问题",
    "praise": "真心夸，但不要空泛，别只写「太好看了」",
}

_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F000-\U0001F0FF]+"
)
_QUOTES = "\"'“”‘’「」『』 \n\t"


def strip_wrapping(text: str) -> str:
    s = str(text or "").strip().strip(_QUOTES)
    s = re.sub(r"^(评论|回复|我说)[:：]\s*", "", s)
    return s.strip().strip(_QUOTES).strip()


def similar(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, a, b).ratio()


def gate(text: str, *, title: str = "", recent: list[str] | None = None,
         extra_banned: tuple[str, ...] = ()) -> tuple[bool, str]:
    """返回 (能不能发, 原因)。纯函数，好测。"""
    s = strip_wrapping(text)
    if not s:
        return False, "空文本"
    if len(s) < MIN_CHARS:
        return False, f"太短（{len(s)} 字）"
    if len(s) > MAX_CHARS:
        return False, f"太长（{len(s)} 字）"
    low = s.lower()
    for word in BANNED + tuple(extra_banned):
        if word and word.lower() in low:
            return False, f"命中禁词：{word}"
    if re.fullmatch(r"[\W_]+", s, flags=re.UNICODE):
        return False, "纯符号"
    if not _EMOJI_RE.sub("", s).strip("，。！？~…、 "):
        return False, "纯表情"
    if title and similar(s, title) > 0.85:
        return False, "复读标题"
    for old in recent or []:
        if old and similar(s, old) > 0.8:
            return False, "和最近发过的太像"
    if s.count("哈") > 8 or len(set(s)) <= 3:
        return False, "像刷屏"
    return True, ""


class Generator:
    """一个账号一个实例，模型懒加载。"""

    def __init__(self, hub, account_id: str):
        self.hub = hub
        self.account_id = account_id
        self._llm = None
        self._via_agent = False

    # ---------- 模型 ----------

    def available(self) -> bool:
        return self.hub.has_llm(self.account_id)

    def _model_name(self) -> str:
        settings = self.hub.settings(self.account_id)
        name = str(settings.get("bili.llm_model") or "").strip()
        if name:
            return name
        return str(settings.get("llm.cheap") or "").strip()

    async def _get_llm(self):
        if self._llm is not None:
            return self._llm
        if self.hub.cfg is None:
            return None
        from ..adapters.llm.agent import AgentAdapter
        from ..adapters.llm.factory import build_llm

        settings = self.hub.settings(self.account_id)
        try:
            self._llm = build_llm(
                self.hub.cfg, settings, self.account_id, model_name=self._model_name()
            )
            self._via_agent = isinstance(self._llm, AgentAdapter)
        except Exception as e:  # noqa: BLE001
            log.warning("B 站评论模型建不起来：%s", e)
            self._llm = None
        return self._llm

    def _chat_kwargs(self, *, max_tokens: int, temperature: float) -> dict:
        kw = {
            "account_id": self.account_id,
            "stateless": True,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if not self._via_agent:
            return kw
        cfg = self.hub.config(self.account_id)
        kw.update({
            "stateless": False,
            "session_id": f"bili-comments:{self.account_id or 'default'}",
            "session_policy": {"compact_turns": 20, "rotate_turns": 0},
        })
        if cfg.dsh_model:
            kw["dsh_model"] = cfg.dsh_model
        if cfg.dsh_effort:
            kw["dsh_reasoning_effort"] = cfg.dsh_effort
        return kw

    def _system(self, video: dict) -> str:
        base = ""
        if self.hub.persona is not None:
            try:
                base = self.hub.persona.build_system_prompt(
                    chat_id=f"bili:{video.get('bvid') or ''}",
                    text=str(video.get("title") or ""),
                    account_id=self.account_id,
                )
            except Exception as e:  # noqa: BLE001
                log.debug("取人格提示词失败：%s", e)
        if not base:
            base = "你是一个普通的 B 站用户，说话自然、简短、不用书面语。"
        return base + "\n你现在在刷 B 站，看完一个视频，想留一句话。"

    async def comment(self, video: dict, *, style: str = "casual") -> str:
        llm = await self._get_llm()
        if llm is None:
            return ""
        minutes, seconds = divmod(int(video.get("duration") or 0), 60)
        user = (
            f"视频：《{video.get('title') or ''}》\n"
            f"UP：{video.get('up_name') or '未知'}　分区：{video.get('tname') or '未知'}"
            f"　时长：{minutes}:{seconds:02d}\n"
            f"简介：{str(video.get('desc') or '')[:300]}\n\n"
            f"写一条评论：{STYLE_HINT.get(style, STYLE_HINT['casual'])}；"
            "15–45 字；不要提问（除非风格是提问）；不要夸封面；不要复读标题；"
            "不要说自己是 AI；不要放链接、@、QQ、微信；"
            "只输出评论本身，不要引号，不要解释。"
        )
        try:
            reply = await llm.chat(
                system=self._system(video),
                messages=[{"role": "user", "content": user}],
                **self._chat_kwargs(max_tokens=120, temperature=0.9),
            )
        except Exception as e:  # noqa: BLE001
            log.warning("B 站评论生成失败：%s", e)
            return ""
        if not getattr(reply, "ok", False):
            log.debug("B 站评论生成返回错误：%s", getattr(reply, "error", ""))
            return ""
        return strip_wrapping(getattr(reply, "text", "") or "")[:MAX_CHARS]

    async def reply(self, *, danmaku: str, mine: str, video_title: str) -> str:
        """回别人的评论：接着聊，而不是发表演讲。"""
        llm = await self._get_llm()
        if llm is None:
            return ""
        system = (
            "你是一个普通的 B 站用户，正在回复别人给你的评论。"
            "语气自然，像接着聊天；不辩论、不说教、不道歉过度。"
        )
        user = (
            f"视频：《{video_title}》\n"
            f"你之前说：{mine}\n"
            f"对方回你：{danmaku}\n\n"
            "回一句：5–40 字；口语；不要放链接/@/QQ；只输出回复本身。"
        )
        try:
            reply = await llm.chat(
                system=system,
                messages=[{"role": "user", "content": user}],
                **self._chat_kwargs(max_tokens=100, temperature=0.9),
            )
        except Exception as e:  # noqa: BLE001
            log.warning("B 站回复生成失败：%s", e)
            return ""
        if not getattr(reply, "ok", False):
            return ""
        return strip_wrapping(getattr(reply, "text", "") or "")[:60]
