"""弹幕打分与闸门。

回答"这条要不要回"：分数、冷却、每小时上限、概率、禁语、重复。
纯逻辑，不碰网络，方便测。
"""

from __future__ import annotations

import random
import re
import time
from collections import deque
from dataclasses import dataclass

QUESTION_WORDS = (
    "?", "？", "吗", "么", "什么", "怎么", "怎样", "为什么", "为啥", "哪",
    "多少", "能不能", "可不可以", "有没有", "会不会", "是不是", "几点",
)

AT_RE = re.compile(r"[@＠]")
SPACE_RE = re.compile(r"\s+")

THRESHOLD = 5


def normalize(text: str) -> str:
    return SPACE_RE.sub("", str(text or "")).strip().lower()


def is_question(text: str) -> bool:
    return any(word in str(text or "") for word in QUESTION_WORDS)


def blocked(text: str, words) -> str:
    low = str(text or "").lower()
    for word in words or ():
        if word and str(word).lower() in low:
            return str(word)
    return ""


def base_score(event: dict, *, at_always: bool = True, gift_thanks: bool = True) -> int:
    kind = str(event.get("kind") or "")
    text = str(event.get("text") or "")
    if kind == "sc":
        return 100
    if kind == "guard":
        return 95
    if kind == "gift":
        return 85 if gift_thanks else 45
    if kind == "enter":
        return 12
    if kind == "follow":
        return 25
    score = 0
    if at_always and AT_RE.search(text):
        score += 70
    if is_question(text):
        score += 20
    if len(text) >= 2:
        score += 10
    else:
        score -= 10
    return score


@dataclass(slots=True)
class Decision:
    ok: bool
    score: int
    reason: str = ""


class Decider:
    """持有冷却 / 配额状态；一个直播间一个。"""

    def __init__(self, cfg, *, rng=None, now_fn=time.time):
        self.cfg = cfg
        self.rng = rng or random
        self.now = now_fn
        self._last_by_uid: dict[str, float] = {}
        self._recent_at: deque[float] = deque()
        self._recent_text: deque[tuple[float, str]] = deque(maxlen=200)

    # ---------- 打分 ----------

    def score(self, event: dict, now: float | None = None) -> int:
        now = float(now if now is not None else self.now())
        score = base_score(
            event,
            at_always=bool(self.cfg.at_always),
            gift_thanks=bool(self.cfg.gift_thanks),
        )
        uid = str(event.get("uid") or "")
        last = self._last_by_uid.get(uid, 0.0)
        if last and now - last < self.cfg.reply_cooldown_sec:
            score -= 60
        if self.cfg.reply_cooldown_sec <= 0:
            score += 0
        return score

    # ---------- 闸门 ----------

    def decide(self, event: dict, now: float | None = None) -> Decision:
        now = float(now if now is not None else self.now())
        text = str(event.get("text") or "")
        kind = str(event.get("kind") or "")

        hit = blocked(text, self.cfg.block_words)
        if hit:
            return Decision(False, 0, f"禁语：{hit}")

        uid = str(event.get("uid") or "")
        last = self._last_by_uid.get(uid, 0.0)
        if last and now - last < self.cfg.reply_cooldown_sec and kind not in (
            "gift", "sc", "guard"
        ):
            return Decision(False, 0, "同一人冷却")

        self._recent_at = deque(t for t in self._recent_at if now - t < 3600)
        if len(self._recent_at) >= self.cfg.reply_hourly_max:
            return Decision(False, 0, "每小时上限")

        if kind in ("danmaku", "enter", "follow"):
            key = normalize(text)
            if key:
                self._recent_text = deque(
                    (t, s) for t, s in self._recent_text if now - t < 300
                )
                if any(s == key for _t, s in self._recent_text):
                    return Decision(False, 0, "重复弹幕")

        score = self.score(event, now)
        plain = kind in ("danmaku", "enter", "follow")
        if plain:
            if score < THRESHOLD:
                return Decision(False, score, "分数不够")
            rate = max(0.0, min(1.0, float(self.cfg.reply_rate)))
            if rate < 1.0 and self.rng.random() > rate:
                return Decision(False, score, "概率没抽中")
        return Decision(True, score, "")

    def record(self, event: dict, now: float | None = None) -> None:
        now = float(now if now is not None else self.now())
        uid = str(event.get("uid") or "")
        if uid:
            self._last_by_uid[uid] = now
        self._recent_at.append(now)
        key = normalize(str(event.get("text") or ""))
        if key:
            self._recent_text.append((now, key))


def pick_best(events: list[dict], decider: Decider, now: float | None = None) -> dict | None:
    """合并窗口里挑分数最高的一条。"""
    best = None
    best_score = -1
    for event in events:
        score = decider.score(event, now)
        if score > best_score:
            best, best_score = event, score
    return best
