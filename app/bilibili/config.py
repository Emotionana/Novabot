"""B 站模块的配置快照。

所有 `bili.*` 参数在这里**一次性、字面量**读出来。原因有两个：

1. `tests/test_params_wired.py` 会扫代码里的 get 调用，参数必须被**字面量**读到，
   写成动态拼出来的 key 会被判成"注册了但没人读"。
2. 业务代码只认这个 dataclass，不散落 get，改默认值只有一处。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from zoneinfo import ZoneInfo

DEFAULT_BLOCK_WORDS = ("广告", "加群", "引流", "抽奖", "代练")

FEED_SOURCES = ("rcmd", "hot", "follow", "search", "up")


def parse_hours(text: str) -> tuple[int, int]:
    """'09:00-23:30' → (540, 1410)。写错就回默认，不抛异常。"""
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*-\s*(\d{1,2}):(\d{2})\s*", str(text or ""))
    if not m:
        return 9 * 60, 23 * 60 + 30
    sh, sm, eh, em = (int(x) for x in m.groups())
    start, end = sh * 60 + sm, eh * 60 + em
    if not (0 <= start < 1440) or not (0 < end <= 1440):
        return 9 * 60, 23 * 60 + 30
    if start == end:
        return 9 * 60, 23 * 60 + 30
    return start, end


def in_window(now_min: int, start: int, end: int) -> bool:
    """支持跨零点（比如 20:00-02:00）。"""
    if start == end:
        return False
    if start < end:
        return start <= now_min < end
    return now_min >= start or now_min < end


@dataclass(slots=True)
class BiliConfig:
    enabled: bool = False
    dry_run: bool = True

    active_start: int = 9 * 60
    active_end: int = 23 * 60 + 30
    sessions_per_day: int = 3

    sources: tuple[str, ...] = ("rcmd", "hot")
    search_keywords: tuple[str, ...] = ()
    follow_uids: tuple[str, ...] = ()
    block_tids: tuple[int, ...] = ()
    block_keywords: tuple[str, ...] = DEFAULT_BLOCK_WORDS

    watch_min_sec: int = 45
    watch_max_sec: int = 600
    report_progress: bool = False

    like_enabled: bool = True
    like_rate: float = 0.35
    like_daily_max: int = 12
    like_min_interval_sec: int = 300

    comment_enabled: bool = True
    comment_daily_max: int = 3
    comment_min_interval_sec: int = 2700
    comment_min_age_sec: int = 3600
    comment_style: str = "casual"

    reply_enabled: bool = True
    reply_daily_max: int = 10
    reply_delay_sec: int = 600
    reply_max_rounds: int = 3

    warmup_days: int = 3
    llm_model: str = ""
    dsh_model: str = ""
    dsh_effort: str = ""
    pause_until: float = 0.0
    owner_only: bool = True
    retention_days: int = 90

    extra: dict = field(default_factory=dict)

    def active_now(self, now: float) -> bool:
        dt = datetime.fromtimestamp(now)
        return in_window(dt.hour * 60 + dt.minute, self.active_start, self.active_end)

    def paused(self, now: float) -> bool:
        return float(self.pause_until or 0) > now

    def sources_list(self) -> list[str]:
        keep = [s for s in self.sources if s in FEED_SOURCES]
        return keep or ["rcmd", "hot"]


def read(settings) -> BiliConfig:
    """从 Settings 读一份快照。任何一项缺失都回默认值。"""
    start, end = parse_hours(settings.get("bili.active_hours"))
    sources = tuple(str(x) for x in (settings.get("bili.feed_sources") or []))
    tids = []
    for raw in settings.get("bili.block_tids") or []:
        try:
            tids.append(int(str(raw).strip()))
        except (TypeError, ValueError):
            continue
    cfg = BiliConfig(
        enabled=bool(settings.get("bili.enabled")),
        dry_run=bool(settings.get("bili.dry_run")),
        active_start=start,
        active_end=end,
        sessions_per_day=max(1, min(8, int(settings.get("bili.sessions_per_day") or 3))),
        sources=sources,
        search_keywords=tuple(str(x) for x in (settings.get("bili.search_keywords") or []) if str(x).strip()),
        follow_uids=tuple(str(x) for x in (settings.get("bili.follow_uids") or []) if str(x).strip()),
        block_tids=tuple(tids),
        block_keywords=tuple(
            str(x) for x in (settings.get("bili.block_keywords") or DEFAULT_BLOCK_WORDS) if str(x).strip()
        ) or DEFAULT_BLOCK_WORDS,
        watch_min_sec=max(0, int(settings.get("bili.watch_min_sec") or 45)),
        watch_max_sec=max(30, int(settings.get("bili.watch_max_sec") or 600)),
        report_progress=bool(settings.get("bili.report_progress")),
        like_enabled=bool(settings.get("bili.like_enabled")),
        like_rate=float(settings.get("bili.like_rate") or 0.0),
        like_daily_max=max(0, int(settings.get("bili.like_daily_max") or 0)),
        like_min_interval_sec=max(0, int(settings.get("bili.like_min_interval_sec") or 300)),
        comment_enabled=bool(settings.get("bili.comment_enabled")),
        comment_daily_max=max(0, int(settings.get("bili.comment_daily_max") or 0)),
        comment_min_interval_sec=max(0, int(settings.get("bili.comment_min_interval_sec") or 2700)),
        comment_min_age_sec=max(0, int(settings.get("bili.comment_min_age_sec") or 0)),
        comment_style=str(settings.get("bili.comment_style") or "casual"),
        reply_enabled=bool(settings.get("bili.reply_enabled")),
        reply_daily_max=max(0, int(settings.get("bili.reply_daily_max") or 0)),
        reply_delay_sec=max(0, int(settings.get("bili.reply_delay_sec") or 600)),
        reply_max_rounds=max(1, int(settings.get("bili.reply_max_rounds") or 3)),
        warmup_days=max(0, int(settings.get("bili.warmup_days") or 0)),
        llm_model=str(settings.get("bili.llm_model") or "").strip(),
        dsh_model=str(settings.get("bili.dsh_model") or "").strip(),
        dsh_effort=str(settings.get("bili.dsh_effort") or "").strip(),
        pause_until=float(settings.get("bili.pause_until") or 0.0),
        owner_only=bool(settings.get("bili.owner_only")),
        retention_days=max(7, int(settings.get("bili.retention_days") or 90)),
    )
    return cfg


def tz_for(settings) -> tzinfo:
    try:
        return ZoneInfo(str(settings.get("server.timezone") or "Asia/Shanghai"))
    except Exception:  # noqa: BLE001
        return datetime.now().astimezone().tzinfo


def day_key(settings, ts: float | None = None) -> str:
    now = datetime.fromtimestamp(float(ts or 0) or datetime.now().timestamp(), tz_for(settings))
    return now.strftime("%Y-%m-%d")
