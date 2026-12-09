"""网络资源搜索与异步下载分发内置工具（供 Novabot / DSH / OpenAI 底座共用）。"""

from __future__ import annotations

import json
import urllib.error
import urllib.request

from ..settings import Settings
from .base import REGISTRY, Tool, ToolContext


def _local_api(ctx: ToolContext, path: str, body: dict, timeout: float = 15.0) -> dict:
    st = Settings(ctx.db, account_id=ctx.account_id)
    port = int(st.get("server.port") or 19100)
    token = str(st.get("platform.token") or "").strip()
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Platform-Token"] = token
    req = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(body, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8", errors="replace"))
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": f"HTTP {e.code}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}


def _handle_web_search(ctx: ToolContext, args: dict) -> str:
    if ctx.permissions and not ctx.permissions.get("web", True):
        return "当前权限档不允许联网搜索"
    q = str(args.get("query") or "").strip()
    if not q:
        raise ValueError("query 不能为空")
    res = _local_api(ctx, "/api/resources/search", {
        "query": q,
        "kind": str(args.get("kind") or "web"),
        "limit": int(args.get("limit") or 6),
        "account_id": ctx.account_id,
    }, timeout=15.0)
    if not res.get("ok"):
        return f"搜索失败：{res.get('error') or '未知错误'}"
    items = res.get("results") or []
    if not items:
        return f"没有搜到与「{q}」相关的公开结果。"
    lines = [f"搜索结果（来源：{res.get('source') or 'web'}）："]
    for idx, it in enumerate(items, 1):
        snip = f" — {it['snippet']}" if it.get("snippet") else ""
        lines.append(f"{idx}. [{it.get('kind', 'link')}] {it.get('title', '无标题')}\n   {it.get('url', '')}{snip}")
    return "\n".join(lines)


def _handle_fetch_send(ctx: ToolContext, args: dict) -> str:
    if ctx.permissions and not ctx.permissions.get("web", True):
        return "当前权限档不允许联网下载资源"
    url = str(args.get("url") or "").strip()
    if not url:
        raise ValueError("url 不能为空")
    res = _local_api(ctx, "/api/resources/fetch", {
        "url": url,
        "chat_id": ctx.chat_id,
        "account_id": ctx.account_id,
        "sender_qq": ctx.person_qq,
        "kind": str(args.get("kind") or "auto"),
        "title": str(args.get("title") or ""),
        "caption": str(args.get("caption") or ""),
        "file_name": str(args.get("file_name") or ""),
    }, timeout=8.0)
    if not res.get("ok"):
        return f"提交下载失败：{res.get('error') or '未知错误'}"
    return f"已加入后台下载队列（任务 {res.get('job_id')}），完成后自动通过网关发送（大文件走文件传输模块，不占当前会话）。"


REGISTRY.register(
    Tool(
        name="web_search_resource",
        description="搜索网上的网页、图片、视频或文件直链（支持 web / image / video / file）。",
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "搜索关键词"},
                "kind": {"type": "string", "enum": ["web", "image", "video", "file"], "description": "资源类型"},
                "limit": {"type": "integer", "description": "返回条数（1~12，默认 6）"},
            },
            "required": ["query"],
        },
        handler=_handle_web_search,
    )
)

REGISTRY.register(
    Tool(
        name="fetch_and_send_resource",
        description=(
            "把网上公开 URL 的图片、视频、文件或链接加入 Novabot 后台异步下载队列并通过 QQ 网关发送。"
            "图片 <=5MB、视频 <=20MB 直接发进聊天；大文件/超阈值媒体自动走文件传输模块，不占用当前会话；"
            "非主人超过 50MB 自动改为发原链接。"
        ),
        parameters={
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "公开 http/https 资源链接"},
                "kind": {"type": "string", "enum": ["auto", "link", "image", "video", "file"], "description": "资源类型，默认 auto"},
                "title": {"type": "string", "description": "资源标题（可选）"},
                "caption": {"type": "string", "description": "附带简短说明（可选）"},
                "file_name": {"type": "string", "description": "建议文件名（可选）"},
            },
            "required": ["url"],
        },
        handler=_handle_fetch_send,
        write=True,
    )
)
