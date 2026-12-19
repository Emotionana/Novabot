#!/usr/bin/env python3
"""Novabot Antigravity MCP Server (zero-dependency stdlib JSON-RPC stdio).

Exposes Novabot memory, persona, people/affection, and web resource tools to Antigravity:
  - novabot_recall
  - novabot_remember
  - novabot_persona
  - novabot_people
  - novabot_web_search
  - novabot_send_resource
  - novabot_watch_video
"""

from __future__ import annotations

import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

ENDPOINT = os.environ.get("NOVABOT_ENDPOINT", "http://127.0.0.1:19100").rstrip("/")
PLATFORM_TOKEN = os.environ.get("NOVABOT_PLATFORM_TOKEN", "").strip()

TOOLS = [
    {
        "name": "novabot_recall",
        "description": "从 Novabot 长期记忆中检索与当前对话或发送者相关的记忆片段。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "会话 ID，例如 private:123456 或 group:987654"},
                "sender": {"type": "string", "description": "发送者 QQ 号"},
                "text": {"type": "string", "description": "当前查询文本或关键词", "default": ""},
                "account_id": {"type": "string", "description": "Bot 账号 ID（留空自动匹配）", "default": ""},
                "max_chars": {"type": "integer", "description": "最大返回字数（50~3000）", "default": 400},
            },
            "required": ["session_id", "sender"],
        },
    },
    {
        "name": "novabot_remember",
        "description": "向 Novabot 写入一条对话记忆或重要事实。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "会话 ID，例如 private:123456 或 group:987654"},
                "sender": {"type": "string", "description": "发送者 QQ 号或 self"},
                "text": {"type": "string", "description": "要记住的内容"},
                "sender_nick": {"type": "string", "description": "发送者昵称", "default": ""},
                "account_id": {"type": "string", "description": "Bot 账号 ID（留空自动匹配）", "default": ""},
                "is_self": {"type": "boolean", "description": "是否为 Bot 自己发出的消息", "default": False},
            },
            "required": ["session_id", "sender", "text"],
        },
    },
    {
        "name": "novabot_persona",
        "description": "读取 Novabot 当前人格设定与语境提示。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "persona_id": {"type": "string", "description": "人格 ID（留空读取当前默认人格）", "default": ""},
                "session_id": {"type": "string", "description": "会话 ID", "default": ""},
                "sender": {"type": "string", "description": "发送者 QQ 号", "default": ""},
                "text": {"type": "string", "description": "当前消息文本", "default": ""},
                "account_id": {"type": "string", "description": "Bot 账号 ID（留空读取默认账号）", "default": ""},
            },
        },
    },
    {
        "name": "novabot_people",
        "description": "查询 Novabot 记住的人物档案、熟悉度与好感度。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "q": {"type": "string", "description": "按名字、别名或 QQ 搜索", "default": ""},
                "account_id": {"type": "string", "description": "Bot 账号 ID", "default": ""},
                "sort": {"type": "string", "description": "排序：recent | messages | affection | familiarity | name", "default": "recent"},
                "limit": {"type": "integer", "description": "返回条数（默认 15）", "default": 15},
            },
        },
    },
    {
        "name": "novabot_web_search",
        "description": "使用 Novabot 多引擎免 Key 搜索网上的网页、图片、视频或文件链接。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "搜索关键词"},
                "kind": {"type": "string", "description": "资源类型：web | image | video | file", "default": "web"},
                "limit": {"type": "integer", "description": "返回条数（1~12，默认 6）", "default": 6},
                "account_id": {"type": "string", "description": "Bot 账号 ID（可选）", "default": ""},
            },
            "required": ["query"],
        },
    },
    {
        "name": "novabot_send_resource",
        "description": "将网上公开链接的图片、视频、文件或链接提交给 Novabot 后台异步下载并通过 QQ 网关发送（图片 <=5MB / 视频 <=20MB 直发，大文件自动走文件传输模块不占会话，群友超 50MB 自动改发链接）。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "公开 http/https 资源直链或视频页链接"},
                "chat_id": {"type": "string", "description": "目标 QQ 会话 ID，例如 private:123456 或 group:987654"},
                "account_id": {"type": "string", "description": "Bot 账号 ID（如 acc-demo）", "default": ""},
                "sender_qq": {"type": "string", "description": "发起请求的用户 QQ 号（用于权限与 50MB 上限判断）", "default": ""},
                "kind": {"type": "string", "description": "auto | link | image | video | file", "default": "auto"},
                "title": {"type": "string", "description": "资源标题（可选）", "default": ""},
                "caption": {"type": "string", "description": "附带文字说明（可选）", "default": ""},
                "file_name": {"type": "string", "description": "保存/发送的文件名（可选）", "default": ""},
            },
            "required": ["url", "chat_id"],
        },
    },
    {
        "name": "novabot_watch_video",
        "description": "拉取 B 站、YouTube、抖音等网页视频或公开直链视频，并调用 Antigravity 模型原生观看画面与声音，返回视频内容总结或针对具体问题的回答。",
        "inputSchema": {
            "type": "object",
            "properties": {
                "url": {"type": "string", "description": "公开 http/https 视频页链接（如 b23.tv、bilibili.com、youtube.com）或视频直链"},
                "question": {"type": "string", "description": "用户对这个视频的问题或总结要求（留空则全面总结画面与声音内容）", "default": ""},
                "chat_id": {"type": "string", "description": "当前 QQ 会话 ID，例如 private:123456 或 group:987654", "default": ""},
                "account_id": {"type": "string", "description": "Bot 账号 ID（可选）", "default": ""},
                "sender_qq": {"type": "string", "description": "发起请求的用户 QQ 号（用于权限与体积上限判断）", "default": ""},
            },
            "required": ["url"],
        },
    },
]


def _http_json(
    method: str,
    path: str,
    body: dict[str, Any] | None = None,
    query: dict[str, Any] | None = None,
    *,
    timeout: float = 8,
) -> dict[str, Any]:
    url = ENDPOINT + path
    if query:
        qs = urllib.parse.urlencode({k: v for k, v in query.items() if v is not None and v != ""})
        if qs:
            url += "?" + qs
    headers = {"Content-Type": "application/json"}
    if PLATFORM_TOKEN:
        headers["X-Platform-Token"] = PLATFORM_TOKEN
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return json.loads(raw) if raw else {"ok": True}
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")[:300]
        return {"ok": False, "error": f"HTTP {e.code}: {detail}"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": f"无法连接 Novabot ({ENDPOINT}): {e}"}


def _call_tool(name: str, args: dict[str, Any]) -> dict[str, Any]:
    if name == "novabot_recall":
        return _http_json("POST", "/api/platform/recall", {
            "platform": "antigravity",
            "session_id": str(args.get("session_id") or ""),
            "sender": str(args.get("sender") or ""),
            "text": str(args.get("text") or ""),
            "account_id": str(args.get("account_id") or ""),
            "max_chars": int(args.get("max_chars") or 400),
        })
    if name == "novabot_remember":
        return _http_json("POST", "/api/platform/remember", {
            "platform": "antigravity",
            "session_id": str(args.get("session_id") or ""),
            "sender": str(args.get("sender") or ""),
            "text": str(args.get("text") or ""),
            "sender_nick": str(args.get("sender_nick") or ""),
            "account_id": str(args.get("account_id") or ""),
            "is_self": bool(args.get("is_self", False)),
        })
    if name == "novabot_persona":
        return _http_json("POST", "/api/platform/persona", {
            "persona_id": str(args.get("persona_id") or ""),
            "session_id": str(args.get("session_id") or ""),
            "sender": str(args.get("sender") or ""),
            "text": str(args.get("text") or ""),
            "account_id": str(args.get("account_id") or ""),
        })
    if name == "novabot_people":
        return _http_json("GET", "/api/data/people", query={
            "q": str(args.get("q") or ""),
            "account_id": str(args.get("account_id") or ""),
            "sort": str(args.get("sort") or "recent"),
            "limit": int(args.get("limit") or 15),
        })
    if name == "novabot_web_search":
        return _http_json("POST", "/api/resources/search", {
            "query": str(args.get("query") or ""),
            "kind": str(args.get("kind") or "web"),
            "limit": int(args.get("limit") or 6),
            "account_id": str(args.get("account_id") or ""),
        })
    if name == "novabot_send_resource":
        return _http_json("POST", "/api/resources/fetch", {
            "url": str(args.get("url") or ""),
            "chat_id": str(args.get("chat_id") or ""),
            "account_id": str(args.get("account_id") or ""),
            "sender_qq": str(args.get("sender_qq") or ""),
            "kind": str(args.get("kind") or "auto"),
            "title": str(args.get("title") or ""),
            "caption": str(args.get("caption") or ""),
            "file_name": str(args.get("file_name") or ""),
        })
    if name == "novabot_watch_video":
        return _http_json(
            "POST",
            "/api/resources/watch",
            {
                "url": str(args.get("url") or ""),
                "question": str(args.get("question") or ""),
                "chat_id": str(args.get("chat_id") or ""),
                "account_id": str(args.get("account_id") or ""),
                "sender_qq": str(args.get("sender_qq") or ""),
            },
            timeout=240,
        )
    return {"ok": False, "error": f"Unknown tool: {name}"}


def _send(obj: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


def main() -> None:
    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        req_id = msg.get("id")
        method = msg.get("method")
        params = msg.get("params") or {}

        if method == "initialize":
            _send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "protocolVersion": "2024-11-05",
                    "capabilities": {"tools": {}},
                    "serverInfo": {"name": "novabot", "version": "1.1.0"},
                },
            })
        elif method == "notifications/initialized":
            continue
        elif method == "ping":
            _send({"jsonrpc": "2.0", "id": req_id, "result": {}})
        elif method == "tools/list":
            _send({"jsonrpc": "2.0", "id": req_id, "result": {"tools": TOOLS}})
        elif method == "tools/call":
            tname = str(params.get("name") or "")
            targs = params.get("arguments") or {}
            res = _call_tool(tname, targs if isinstance(targs, dict) else {})
            _send({
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {
                    "content": [{"type": "text", "text": json.dumps(res, ensure_ascii=False, indent=2)}],
                    "isError": not bool(res.get("ok", True)),
                },
            })
        elif req_id is not None:
            _send({
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32601, "message": f"Method not found: {method}"},
            })


if __name__ == "__main__":
    main()
