"""社交反射：戳一戳和群消息表情回应。"""

from __future__ import annotations

import contextlib
import json
import random
import re
import time
from dataclasses import dataclass

SOCIAL_EMOJIS = {
    # QQ 系统小黄脸（优先使用）
    "qq_smile": {"face": "微笑", "id": "14"},
    "qq_tease": {"face": "调皮", "id": "12"},
    "qq_laugh": {"face": "笑哭", "id": "182"},
    "qq_eat_candy": {"face": "吃糖", "id": "324"},
    "qq_cover": {"face": "捂脸", "id": "264"},
    "qq_peek": {"face": "暗中观察", "id": "269"},
    "qq_melon": {"face": "吃瓜", "id": "271"},
    "qq_like": {"face": "点赞", "id": "201"},
    "qq_heart": {"face": "爱心", "id": "66"},
    "qq_broken": {"face": "心碎", "id": "67"},
    "qq_angry": {"face": "发怒", "id": "11"},
    "qq_roll": {"face": "嫌弃", "id": "323"},
    "qq_cry": {"face": "快哭了", "id": "107"},
    "qq_wronged": {"face": "委屈", "id": "106"},
    "qq_shock": {"face": "惊恐", "id": "26"},
    "qq_cool": {"face": "酷", "id": "16"},
    "qq_thumb": {"face": "赞", "id": "76"},
    "qq_clap": {"face": "鼓掌", "id": "99"},
    "qq_bow": {"face": "抱拳", "id": "118"},
    "qq_ok": {"face": "OK", "id": "124"},
    "qq_touchfish": {"face": "摸鱼", "id": "285"},
    "qq_crack": {"face": "裂开", "id": "357"},
    "qq_doge": {"face": "汪汪", "id": "277"},
    "qq_salute": {"face": "敬礼", "id": "282"},
    "qq_sweat": {"face": "流汗", "id": "27"},
    "qq_sleep": {"face": "睡", "id": "8"},
    "qq_sad": {"face": "难过", "id": "15"},
    "qq_rose": {"face": "玫瑰", "id": "63"},
    "qq_question": {"face": "疑问", "id": "32"},
    "qq_shh": {"face": "嘘", "id": "33"},
    "qq_goodbye": {"face": "再见", "id": "39"},
    "qq_awkward": {"face": "尴尬", "id": "10"},
    "qq_cute": {"face": "可爱", "id": "21"},
    "smile": {"face": "😀", "id": "128512"},
    "grin": {"face": "😁", "id": "128513"},
    "laugh": {"face": "😂", "id": "128514"},
    "rofl": {"face": "🤣", "id": "129315"},
    "wink": {"face": "😉", "id": "128521"},
    "blush": {"face": "😊", "id": "128522"},
    "heart_eyes": {"face": "😍", "id": "128525"},
    "kiss": {"face": "😘", "id": "128536"},
    "thinking": {"face": "🤔", "id": "129300"},
    "neutral": {"face": "😐", "id": "128528"},
    "unamused": {"face": "😒", "id": "128530"},
    "roll_eyes": {"face": "🙄", "id": "128580"},
    "smirk": {"face": "😏", "id": "128527"},
    "cry": {"face": "😢", "id": "128546"},
    "sob": {"face": "😭", "id": "128557"},
    "angry": {"face": "😠", "id": "128544"},
    "rage": {"face": "😡", "id": "128545"},
    "scream": {"face": "😱", "id": "128561"},
    "sleepy": {"face": "😴", "id": "128554"},
    "poop": {"face": "💩", "id": "128169"},
    "thumbsup": {"face": "👍", "id": "128077"},
    "thumbsdown": {"face": "👎", "id": "128078"},
    "clap": {"face": "👏", "id": "128079"},
    "pray": {"face": "🙏", "id": "128591"},
    "muscle": {"face": "💪", "id": "128170"},
    "eyes": {"face": "👀", "id": "128064"},
    "fire": {"face": "🔥", "id": "128293"},
    "sparkles": {"face": "✨", "id": "10024"},
    "heart": {"face": "❤️", "id": "10084"},
    "broken_heart": {"face": "💔", "id": "128148"},
    "two_hearts": {"face": "💕", "id": "128149"},
    "candy": {"face": "🍬", "id": "127852"},
    "lollipop": {"face": "棒棒糖", "id": "147"},
    "bolt": {"face": "⚡", "id": "9889"},
    "star": {"face": "⭐", "id": "11088"},
    "rainbow": {"face": "🌈", "id": "127752"},
    "cake": {"face": "🎂", "id": "127874"},
    "beer": {"face": "🍺", "id": "127866"},
    "coffee": {"face": "☕", "id": "9749"},
    "ok_hand": {"face": "👌", "id": "128076"},
    "wave": {"face": "👋", "id": "128075"},
    "facepalm": {"face": "🤦", "id": "129318"},
    "shrug": {"face": "🤷", "id": "129335"},
    "skull": {"face": "💀", "id": "128128"},
    "ghost": {"face": "👻", "id": "128123"},
    "robot": {"face": "🤖", "id": "129302"},
    "cat": {"face": "🐱", "id": "128049"},
    "dog": {"face": "🐶", "id": "128054"},
    "sun": {"face": "☀️", "id": "9728"},
}
DEFAULT_EMOJIS = ['qq_smile', 'qq_tease', 'qq_laugh', 'qq_eat_candy', 'qq_cover', 'qq_peek', 'qq_melon', 'qq_like', 'qq_heart', 'qq_broken', 'qq_angry', 'qq_roll', 'qq_cry', 'qq_wronged', 'qq_shock', 'qq_cool', 'qq_thumb', 'qq_clap', 'qq_bow', 'qq_ok', 'qq_touchfish', 'qq_crack', 'qq_doge', 'qq_salute', 'qq_sweat', 'qq_sleep', 'qq_sad', 'qq_rose', 'qq_question', 'qq_shh', 'qq_goodbye', 'qq_awkward', 'qq_cute', 'lollipop', 'candy', 'bolt']
SOCIAL_HINTS = {
    "qq_smile": "无语、礼貌性冷笑、阴阳怪气",
    "qq_tease": "开玩笑、逗人、不正经",
    "qq_laugh": "爆笑、绷不住、觉得离谱",
    "qq_eat_candy": "吃糖、甜、围观吃瓜式看戏",
    "qq_cover": "没眼看、害羞、替人尴尬",
    "qq_peek": "潜水偷看、悄悄围观",
    "qq_melon": "看热闹、吃瓜围观",
    "qq_like": "认可、赞同、点个赞",
    "qq_heart": "喜欢、示好、比心",
    "qq_broken": "破防、难过、心碎",
    "qq_angry": "生气、警告、不爽",
    "qq_roll": "嫌弃、白眼、无语",
    "qq_cry": "委屈、快哭了、破防边缘",
    "qq_wronged": "委屈、可怜巴巴",
    "qq_shock": "震惊、害怕、被吓到",
    "qq_cool": "耍帅、认可、酷",
    "qq_thumb": "点赞、赞许",
    "qq_clap": "鼓掌、喝彩，也常用来反讽",
    "qq_bow": "感谢、承让、告辞",
    "qq_ok": "收到、同意、没问题",
    "qq_touchfish": "摸鱼、偷懒、划水",
    "qq_crack": "裂开、崩溃、受不了",
    "qq_doge": "狗头、自嘲、单身狗",
    "qq_salute": "敬礼、收到、尊敬",
    "qq_sweat": "流汗、尴尬、无语",
    "qq_sleep": "困、无聊、不想理",
    "qq_sad": "失落、难过",
    "qq_rose": "感谢、示好、送花",
    "qq_question": "疑惑、不解、质疑",
    "qq_shh": "保密、安静、别声张",
    "qq_goodbye": "无语到不想聊、生气告别",
    "qq_awkward": "尴尬、社死、不好意思",
    "qq_cute": "可爱、撒娇、夸奖",
    "lollipop": "哄人、给糖、甜头",
    "candy": "糖、哄人、甜头",
    "bolt": "电、雷、吐槽、被击中",
}
for _name, _hint in SOCIAL_HINTS.items():
    if _name in SOCIAL_EMOJIS:
        SOCIAL_EMOJIS[_name]["hint"] = _hint

SOCIAL_MARKER_RE = re.compile(r"<!--\s*social\s*(\{.*?\})\s*(?:-->|>)", re.S | re.I)
# 模型有时会写成 <social emotion="joy" ...>，也必须识别并从正文剥掉。
SOCIAL_COMMENT_RE = re.compile(r"<!--\s*social\b(.*?)-->", re.S | re.I)
SOCIAL_TAG_RE = re.compile(r"<\s*social\b([^>]*)>", re.I)
SOCIAL_ATTR_RE = re.compile(r"([a-zA-Z_][\w-]*)\s*=\s*(?:\"([^\"]*)\"|'([^']*)'|([^\s>]+))")


@dataclass(slots=True)
class SocialAction:
    account_id: str
    chat_id: str
    kind: str                 # poke / react
    target_qq: str = ""
    message_id: str = ""
    emoji_id: str = ""


_REQUEST_ALIASES = {
    "棒棒糖": "candy", "糖": "candy", "糖果": "candy",
    "电": "bolt", "闪电": "bolt", "雷电": "bolt",
    "吃瓜": "qq_melon", "暗中观察": "qq_peek", "捂脸": "qq_cover",
    "笑哭": "qq_laugh", "点赞": "qq_like", "爱心": "qq_heart",
    "心碎": "qq_broken", "发怒": "qq_angry", "嫌弃": "qq_roll",
    "白眼": "qq_roll", "快哭了": "qq_cry", "委屈": "qq_wronged",
    "惊恐": "qq_shock", "酷": "qq_cool", "鼓掌": "qq_clap",
    "抱拳": "qq_bow", "摸鱼": "qq_touchfish", "裂开": "qq_crack",
    "汪汪": "qq_doge", "敬礼": "qq_salute", "流汗": "qq_sweat",
    "玫瑰": "qq_rose", "疑问": "qq_question", "嘘": "qq_shh",
    "再见": "qq_goodbye", "尴尬": "qq_awkward", "可爱": "qq_cute",
}


_SOCIAL_QUESTION = (
    "为什么", "为何", "怎么", "怎样", "如何", "什么", "哪", "是不是",
    "能不能", "可不可以", "会不会", "要不要", "可以吗", "吗", "呢",
    "？", "?", "不要", "别", "不用", "无需", "禁止", "不准",
)


def is_explicit_social_request(text: str) -> bool:
    """明确是“去贴/去戳”的请求；问句和否定句不算。"""
    s = str(text or "").strip()
    if not s or any(w in s for w in _SOCIAL_QUESTION):
        return False
    return bool(re.search(r"(贴|戳|拍一拍)", s))


def requested_emoji(text: str) -> str:
    """从“贴个糖/贴个电”这类明确请求里取表情名。"""
    s = str(text or "")
    for alias in sorted(_REQUEST_ALIASES, key=len, reverse=True):
        if alias in s:
            return _REQUEST_ALIASES[alias]
    return ""


def _social_attrs(raw: str) -> dict:
    out: dict = {}
    for m in SOCIAL_ATTR_RE.finditer(raw or ""):
        key = m.group(1)
        value = m.group(2) if m.group(2) is not None else (m.group(3) if m.group(3) is not None else m.group(4))
        if key in {"emotion", "valence", "arousal", "confidence", "reply_to", "at", "react", "poke", "target"}:
            out[key] = value
    return out


def extract_social_marker(text: str) -> tuple[str, dict]:
    """从模型正文里取出隐藏 social 块，兼容 JSON 注释和 <social ...> 属性标签。"""
    raw = str(text or "")
    data: dict = {}
    cleaned = raw
    match = SOCIAL_MARKER_RE.search(cleaned)
    if match:
        try:
            value = json.loads(match.group(1))
            if isinstance(value, dict):
                data.update(value)
        except Exception:  # noqa: BLE001
            pass
        cleaned = SOCIAL_MARKER_RE.sub("", cleaned)
    # 注释里也常被写成属性格式：<!--social emotion="joy" ...-->
    comment = SOCIAL_COMMENT_RE.search(cleaned)
    if comment:
        body = comment.group(1).strip()
        try:
            value = json.loads(body)
            if isinstance(value, dict):
                data.update(value)
        except Exception:  # noqa: BLE001
            data.update(_social_attrs(body))
        cleaned = SOCIAL_COMMENT_RE.sub("", cleaned)
    tag = SOCIAL_TAG_RE.search(cleaned)
    if tag:
        data.update(_social_attrs(tag.group(1)))
        cleaned = SOCIAL_TAG_RE.sub("", cleaned)
    return cleaned.strip(), data


class BehaviorGate:
    """按设置、冷却和概率决定一次互动。"""

    def __init__(self, settings):
        self.settings = settings
        self._last: dict[tuple[str, str, str], float] = {}
        self._events: list[tuple[float, str, str]] = []
        # 显式声明接线，避免新参数在界面上改了却没人读。
        with contextlib.suppress(Exception):
            self.settings.get("behavior.enabled")
            self.settings.get("behavior.emoji_hints")
            self.settings.get("behavior.poke_enabled")
            self.settings.get("behavior.poke_back_rate")
            self.settings.get("behavior.poke_stranger")
            self.settings.get("behavior.poke_cooldown_sec")
            self.settings.get("behavior.react_enabled")
            self.settings.get("behavior.react_cooldown_sec")
            self.settings.get("behavior.max_per_hour")
            self.settings.get("behavior.emojis")

    def _get(self, key, default=None):
        try:
            value = self.settings.get(key)
        except Exception:  # noqa: BLE001
            return default
        return default if value is None else value

    def enabled(self) -> bool:
        return bool(self._get("behavior.enabled", False))

    def hints(self) -> dict[str, str]:
        # 含义是全局设置：优先读 account_id="" 那一份，避免某个账号的旧覆盖把它顶掉。
        raw = None
        db = getattr(self.settings, "db", None)
        if db is not None:
            try:
                row = db.query_one(
                    "SELECT value FROM settings WHERE account_id='' AND key='behavior.emoji_hints'"
                )
                if row:
                    raw = row["value"]
            except Exception:  # noqa: BLE001
                raw = None
        if raw is None:
            raw = self._get("behavior.emoji_hints", "{}")
        try:
            custom = json.loads(raw) if isinstance(raw, str) else dict(raw or {})
            # UI 存的是 JSON 字符串，Settings 再包一层时这里解两次。
            if isinstance(custom, str):
                custom = json.loads(custom)
        except Exception:  # noqa: BLE001
            custom = {}
        out = dict(SOCIAL_HINTS)
        for name, hint in (custom or {}).items():
            if name in SOCIAL_EMOJIS and str(hint).strip():
                out[str(name)] = str(hint).strip()[:80]
        return out

    def hint(self, name: str) -> str:
        return self.hints().get(str(name), "")

    def allowed(self) -> list[str]:
        raw = self._get("behavior.emojis", DEFAULT_EMOJIS)
        if isinstance(raw, str):
            raw = [x.strip() for x in raw.split(",") if x.strip()]
        keep = {"lollipop", "candy", "bolt"}
        return [str(x) for x in (raw or [])
                if str(x) in SOCIAL_EMOJIS and (str(x).startswith("qq_") or str(x) in keep)]

    def emoji_id(self, name: str) -> str:
        item = SOCIAL_EMOJIS.get(str(name or ""))
        return str(item["id"]) if item else ""

    def _budget(self) -> bool:
        now = time.time()
        self._events = [e for e in self._events if now - e[0] < 3600]
        try:
            limit = max(1, int(self._get("behavior.max_per_hour", 10)))
        except Exception:  # noqa: BLE001
            limit = 10
        return len(self._events) < limit

    def _cooldown_ok(self, kind: str, chat_id: str, target: str) -> bool:
        key = (kind, chat_id, target)
        now = time.time()
        if kind == "poke":
            wait = self._get("behavior.poke_cooldown_sec", 300)
        else:
            wait = self._get("behavior.react_cooldown_sec", 60)
        try:
            wait = max(0, float(wait))
        except Exception:  # noqa: BLE001
            wait = 0
        return wait <= 0 or now - self._last.get(key, 0) >= wait

    def _commit(self, kind: str, chat_id: str, target: str) -> None:
        now = time.time()
        self._last[(kind, chat_id, target)] = now
        self._events.append((now, kind, chat_id))

    def can_poke(self, *, chat_id: str, sender: str, is_owner: bool, is_admin: bool, force: bool = False) -> bool:
        if not self.enabled() or not bool(self._get("behavior.poke_enabled", True)):
            return False
        if not force and not bool(self._get("behavior.poke_stranger", False)) and not (is_owner or is_admin):
            return False
        if not self._budget() or not self._cooldown_ok("poke", chat_id, sender):
            return False
        if force:
            return True
        try:
            rate = max(0, min(100, int(self._get("behavior.poke_back_rate", 35))))
        except Exception:  # noqa: BLE001
            rate = 35
        return rate > 0 and random.randrange(100) < rate

    def can_react(self, *, chat_id: str, sender: str, force: bool = False) -> bool:
        if not self.enabled() or not bool(self._get("behavior.react_enabled", True)):
            return False
        if not chat_id.startswith("group:"):
            return False
        return self._budget() and self._cooldown_ok("react", chat_id, sender)

    def choose_emoji(self, preferred: str = "") -> str:
        names = self.allowed()
        if preferred in names:
            return preferred
        return random.choice(names) if names else ""

    def commit(self, kind: str, chat_id: str, target: str) -> None:
        self._commit(kind, chat_id, target)
