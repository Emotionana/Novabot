"""直播模块的参数快照。

和 `app/bilibili/config.py` 一样：所有 `live.*` 在这里**字面量**读一次，
业务代码只认这个 dataclass。
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from zoneinfo import ZoneInfo

DEFAULT_BLOCK_WORDS = (
    "政治", "台独", "港独", "六四", "法轮", "投资", "理财", "贷款",
    "加群", "微信", "QQ群", "代练", "刷单", "博彩", "赌博",
)

DEFAULT_WARMUP = (
    "欢迎来到直播间",
    "谢谢你的礼物",
    "嗯嗯，我在听",
    "晚安，早点休息",
)


def parse_room(text: str) -> str:
    """从 '12345' / 'https://live.bilibili.com/12345' 里抠房间号。"""
    raw = str(text or "").strip()
    m = re.search(r"live\.bilibili\.com/(\d+)", raw)
    if m:
        return m.group(1)
    m = re.fullmatch(r"\s*(\d{1,12})\s*", raw)
    return m.group(1) if m else ""


def tz_for(settings) -> tzinfo:
    try:
        return ZoneInfo(str(settings.get("server.timezone") or "Asia/Shanghai"))
    except Exception:  # noqa: BLE001
        return datetime.now().astimezone().tzinfo


def day_key(settings, ts: float | None = None) -> str:
    now = datetime.fromtimestamp(float(ts or 0) or datetime.now().timestamp(), tz_for(settings))
    return now.strftime("%Y-%m-%d")


@dataclass(slots=True)
class LiveConfig:
    enabled: bool = False
    mode: str = "assist"
    room_id: str = ""
    auto_connect: bool = True
    dry_run: bool = True

    reply_rate: float = 0.25
    reply_cooldown_sec: int = 60
    reply_hourly_max: int = 60
    reply_max_chars: int = 40
    reply_delay_ms: int = 300
    at_always: bool = True
    gift_thanks: bool = True
    block_words: tuple[str, ...] = DEFAULT_BLOCK_WORDS

    audio_mode: str = "auto"
    audio_device: str = ""
    audio_buffer_ms: int = 120
    tts_voice: str = ""
    tts_speed: float = 1.0
    volume: float = 1.0
    warmup_phrases: tuple[str, ...] = DEFAULT_WARMUP
    allow_interrupt: str = "gift"

    obs_ws_url: str = ""
    obs_ws_password: str = ""
    obs_text_source: str = ""

    stream_url: str = ""
    stream_key: str = ""
    stream_bg: str = ""
    stream_width: int = 1920
    stream_height: int = 1080
    stream_fps: int = 30
    stream_bitrate: int = 2500
    stream_subtitle: bool = True

    llm_model: str = ""
    dsh_model: str = ""
    dsh_effort: str = ""
    compact_turns: int = 20
    log_retention_days: int = 7

    extra: dict = field(default_factory=dict)

    def assist(self) -> bool:
        return self.mode == "assist"


def read(settings) -> LiveConfig:
    return LiveConfig(
        enabled=bool(settings.get("live.enabled")),
        mode=str(settings.get("live.mode") or "assist"),
        room_id=parse_room(settings.get("live.room_id")),
        auto_connect=bool(settings.get("live.auto_connect")),
        dry_run=bool(settings.get("live.dry_run")),
        reply_rate=min(1.0, max(0.0, float(settings.get("live.reply_rate") or 0.0))),
        reply_cooldown_sec=max(0, int(settings.get("live.reply_cooldown_sec") or 0)),
        reply_hourly_max=max(0, int(settings.get("live.reply_hourly_max") or 0)),
        reply_max_chars=max(10, int(settings.get("live.reply_max_chars") or 40)),
        reply_delay_ms=max(0, int(settings.get("live.reply_delay_ms") or 0)),
        at_always=bool(settings.get("live.at_always")),
        gift_thanks=bool(settings.get("live.gift_thanks")),
        block_words=tuple(
            str(x) for x in (settings.get("live.block_words") or DEFAULT_BLOCK_WORDS) if str(x).strip()
        ) or DEFAULT_BLOCK_WORDS,
        audio_mode=str(settings.get("live.audio_mode") or "auto"),
        audio_device=str(settings.get("live.audio_device") or ""),
        audio_buffer_ms=max(20, int(settings.get("live.audio_buffer_ms") or 120)),
        tts_voice=str(settings.get("live.tts_voice") or ""),
        tts_speed=min(2.0, max(0.5, float(settings.get("live.tts_speed") or 1.0))),
        volume=min(1.5, max(0.0, float(settings.get("live.volume") or 1.0))),
        warmup_phrases=tuple(
            str(x) for x in (settings.get("live.warmup_phrases") or DEFAULT_WARMUP) if str(x).strip()
        ) or DEFAULT_WARMUP,
        allow_interrupt=str(settings.get("live.allow_interrupt") or "gift"),
        obs_ws_url=str(settings.get("live.obs_ws_url") or "").strip(),
        obs_ws_password=str(settings.get("live.obs_ws_password") or ""),
        obs_text_source=str(settings.get("live.obs_text_source") or "").strip(),
        stream_url=str(settings.get("live.stream_url") or "").strip(),
        stream_key=str(settings.get("live.stream_key") or "").strip(),
        stream_bg=str(settings.get("live.stream_bg") or "").strip(),
        stream_width=max(640, int(settings.get("live.stream_width") or 1920)),
        stream_height=max(360, int(settings.get("live.stream_height") or 1080)),
        stream_fps=max(10, min(60, int(settings.get("live.stream_fps") or 30))),
        stream_bitrate=max(500, int(settings.get("live.stream_bitrate") or 2500)),
        stream_subtitle=bool(settings.get("live.stream_subtitle")),
        llm_model=str(settings.get("live.llm_model") or "").strip(),
        dsh_model=str(settings.get("live.dsh_model") or "").strip(),
        dsh_effort=str(settings.get("live.dsh_effort") or "").strip(),
        compact_turns=max(0, int(settings.get("live.compact_turns") or 20)),
        log_retention_days=max(1, int(settings.get("live.log_retention_days") or 7)),
    )
