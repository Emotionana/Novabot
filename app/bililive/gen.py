"""直播回复文案：模型生成 + 兜底模板 + 分句。

模型不可用时只回礼物/上舰/SC，普通弹幕直接不回——
宁可不说话，也不要用模板复读机刷屏。
"""

from __future__ import annotations

import logging
import re

log = logging.getLogger(__name__)

SENTENCE_SPLIT = re.compile(r"(?<=[。！？!?；;\n])")
URL_RE = re.compile(r"https?://\S+|www\.\S+")
EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F000-\U0001F0FF]+"
)


def clean(text: str) -> str:
    s = URL_RE.sub("", str(text or ""))
    s = EMOJI_RE.sub("", s)
    s = s.replace("*", "").replace("#", "").replace("`", "")
    return s.strip().strip("\"'“”‘’「」『』 ")


def split_sentences(text: str, max_chars: int = 40) -> list[str]:
    """把一段话切成适合 TTS 的短句。"""
    text = clean(text)
    if not text:
        return []
    parts = [p.strip() for p in SENTENCE_SPLIT.split(text) if p.strip()]
    out: list[str] = []
    for part in parts:
        if len(part) <= max_chars:
            out.append(part)
            continue
        for piece in re.split(r"(?<=[，,、])", part):
            piece = piece.strip()
            while len(piece) > max_chars:
                out.append(piece[:max_chars])
                piece = piece[max_chars:]
            if piece:
                out.append(piece)
    return out[:4]


def template(event: dict) -> str:
    kind = str(event.get("kind") or "")
    uname = str(event.get("uname") or "这位朋友").strip() or "这位朋友"
    if kind == "gift":
        gift = str(event.get("text") or "礼物")
        return f"谢谢{uname}的{gift}"
    if kind == "sc":
        return f"谢谢{uname}的支持"
    if kind == "guard":
        return f"谢谢{uname}上舰"
    return ""


class LiveGenerator:
    def __init__(self, hub, account_id: str):
        self.hub = hub
        self.account_id = account_id
        self._llm = None
        self._via_agent = False

    def available(self) -> bool:
        return self.hub.has_llm(self.account_id)

    def _model_name(self) -> str:
        settings = self.hub.settings(self.account_id)
        name = str(settings.get("live.llm_model") or "").strip()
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

        try:
            self._llm = build_llm(
                self.hub.cfg, self.hub.settings(self.account_id),
                self.account_id, model_name=self._model_name(),
            )
            self._via_agent = isinstance(self._llm, AgentAdapter)
        except Exception as e:  # noqa: BLE001
            log.warning("直播回复模型建不起来：%s", e)
            self._llm = None
        return self._llm

    def _chat_kwargs(self, *, max_tokens: int = 64, temperature: float = 0.9) -> dict:
        kw = {
            "account_id": self.account_id,
            "stateless": True,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if not self._via_agent:
            return kw
        cfg = self.hub.config(self.account_id)
        room = cfg.room_id or "default"
        kw.update({
            "stateless": False,
            "session_id": f"live:{self.account_id or 'default'}:{room}",
            "session_policy": {
                "compact_turns": max(1, int(cfg.compact_turns or 20)),
                "rotate_turns": 0,
            },
        })
        if cfg.dsh_model:
            kw["dsh_model"] = cfg.dsh_model
        if cfg.dsh_effort:
            kw["dsh_reasoning_effort"] = cfg.dsh_effort
        return kw

    def _system(self) -> str:
        base = ""
        if self.hub.persona is not None:
            try:
                base = self.hub.persona.build_system_prompt(
                    chat_id="live", text="直播弹幕", account_id=self.account_id
                )
            except Exception as e:  # noqa: BLE001
                log.debug("取人格提示词失败：%s", e)
        if not base:
            base = "你是一个在 B 站直播的普通人，说话口语、简短、自然。"
        return base + "\n你正在直播，看到一条弹幕，回一句话。"

    async def answer(self, event: dict) -> str:
        llm = await self._get_llm()
        if llm is None:
            return template(event)
        kind = str(event.get("kind") or "danmaku")
        uname = str(event.get("uname") or "").strip()
        text = str(event.get("text") or "").strip()
        if kind == "gift":
            ask = f"{uname} 送了礼物：{text}。说一句谢谢，自然一点。"
        elif kind == "sc":
            ask = f"{uname} 发了醒目留言：{text}。回一句，别超过 30 字。"
        elif kind == "guard":
            ask = f"{uname} 上了舰。说一句谢谢。"
        else:
            ask = f"{uname} 说：{text}"
        ask += "\n要求：5–30 字；口语；不带表情、不带链接、不说自己是 AI；只输出这句话。"

        try:
            reply = await llm.chat(
                system=self._system(),
                messages=[{"role": "user", "content": ask}],
                **self._chat_kwargs(max_tokens=64, temperature=0.9),
            )
        except Exception as e:  # noqa: BLE001
            log.warning("直播回复生成失败：%s", e)
            return template(event)
        if not getattr(reply, "ok", False):
            return template(event)
        text = clean(getattr(reply, "text", "") or "")
        return text[:60] or template(event)
