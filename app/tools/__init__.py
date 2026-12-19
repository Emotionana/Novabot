"""工具调用：声明、执行、提醒服务。"""

from __future__ import annotations

from datetime import datetime
from zoneinfo import ZoneInfo

from . import builtin  # noqa: F401  注册内置工具
from . import files as _files  # noqa: F401  注册文件工具
from . import resources as _resources  # noqa: F401  注册网络资源搜索与分发工具
from .base import REGISTRY, Tool, ToolContext
from .reminders import ReminderService

__all__ = [
    "REGISTRY",
    "Tool",
    "ToolContext",
    "ReminderService",
    "tool_specs",
    "execute_tool",
    "execute_tool_async",
    "resolve_tz",
]


def resolve_tz(settings):
    try:
        name = settings.get("server.timezone") or "Asia/Shanghai"
        return ZoneInfo(str(name))
    except Exception:  # noqa: BLE001
        return datetime.now().astimezone().tzinfo


_LAZY_GROUPS: tuple[tuple[tuple[str, ...], tuple[str, ...]], ...] = (
    (("笔记", "记一下", "备忘", "记录", "写下", "查笔记"), ("add_note", "search_notes", "list_notes", "delete_note")),
    (("提醒", "闹钟", "几点", "叫我", "日程", "倒计时"), ("add_reminder", "list_reminders", "cancel_reminder", "current_time")),
    (("文件", "发我", "发给", "目录", "沙箱", "上传", "附件"), ("request_file_send",)),
    (("搜", "查", "下载", "找图", "视频", "链接", "网页", "图片"), ("web_search_resource", "fetch_and_send_resource")),
    (("时间", "几点", "星期", "日期", "今天几号"), ("current_time",)),
)


def tool_specs(ctx: ToolContext, settings, *, query: str = "") -> list[dict]:
    if not settings.get("tools.enabled"):
        return []
    enabled = settings.get("tools.enabled_list") or []
    avail = REGISTRY.available(ctx, enabled)
    if query and settings.get("tools.lazy_select"):
        picked_names: set[str] = set()
        for kws, names in _LAZY_GROUPS:
            if any(k in query for k in kws):
                picked_names.update(names)
        if picked_names:
            picked_names.add("current_time")
            filtered = [t for t in avail if t.name in picked_names]
            if filtered:
                return [t.schema() for t in filtered]
    return [t.schema() for t in avail]


def execute_tool(name: str, args: dict | None, ctx: ToolContext, settings) -> str:
    timeout = float(settings.get("tools.timeout_sec") or 10)
    return REGISTRY.execute(name, args, ctx, timeout=timeout)


async def execute_tool_async(name: str, args: dict | None, ctx: ToolContext, settings) -> str:
    timeout = float(settings.get("tools.timeout_sec") or 10)
    return await REGISTRY.execute_async(name, args, ctx, timeout=timeout)
