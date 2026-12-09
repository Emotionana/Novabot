"""B 站直播模块：弹幕长连 + 实时 TTS 回复。

对外只暴露 `LiveHub`；默认关闭，关着时不连 WS。
"""

from __future__ import annotations

from .hub import LiveHub

__all__ = ["LiveHub"]
