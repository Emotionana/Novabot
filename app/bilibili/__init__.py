"""B 站模块：登录、刷视频、点赞、评论、回评论。

对外只暴露 `BiliHub`；模块默认关闭，关着时不注册任务、不发请求。
"""

from __future__ import annotations

from .hub import BiliHub

__all__ = ["BiliHub"]
