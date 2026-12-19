"""Antigravity CLI (agy) PreToolUse 权限沙箱钩子。

由 .agents/hooks.json 在每次工具调用前同步拉起：
从 stdin 读取 toolCall，对照环境变量 NOVABOT_TURN_POLICY 里的本轮能力包，
物理拦截越权读写、路径穿越、裸命令执行与未授权联网。
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

SHELL_TOOLS = {"run_command", "run_workflow", "bash", "sh", "cmd", "powershell", "pwsh", "terminal", "exec"}
WEB_TOOLS = {"search_web", "web_search", "fetch_url", "read_url_content", "novabot_web_search", "novabot_watch_video"}
READ_TOOLS = {
    "read_file", "view_file", "view_file_outline", "view_code_item",
    "list_dir", "find_by_name", "grep_search", "read_resource", "list_resources",
}
WRITE_TOOLS = {"write_file", "write_to_file", "edit_file", "replace_file_content", "multi_replace_file_content", "delete_file"}
SUBAGENT_TOOLS = {"invoke_subagent", "define_subagent", "swarm"}
MCP_CHAT_TOOLS = {"novabot_recall", "novabot_remember", "novabot_send_resource", "novabot_watch_video"}
BLOCKED_PARTS = {".git", ".env", "id_rsa", "id_ed25519", ".novabot-staging"}


def _deny(reason: str) -> dict:
    return {"decision": "deny", "reason": reason}


def _allow() -> dict:
    return {"decision": "allow"}


def _extract_paths(args: dict) -> list[str]:
    out: list[str] = []
    for k in (
        "Path", "TargetFile", "DirectoryPath", "SearchPath",
        "AbsolutePath", "File", "TargetDirectory", "path", "file", "target",
    ):
        v = args.get(k)
        if isinstance(v, str) and v.strip():
            out.append(v.strip())
    return out


def _path_safe(raw: str, root: str, *, allow_outside: bool = False) -> tuple[bool, str]:
    if not allow_outside and not root:
        return False, "当前会话未挂载工作区"
    try:
        cand = Path(raw)
        if not cand.is_absolute():
            if not root:
                return False, "当前会话未挂载工作区"
            cand = Path(root).resolve() / cand
        resolved = cand.resolve()
        if not allow_outside:
            root_p = Path(root).resolve()
            if resolved != root_p and root_p not in resolved.parents:
                return False, f"禁止访问工作区以外的路径：{raw}"
            check_parts = {p.lower() for p in resolved.relative_to(root_p).parts}
        else:
            check_parts = {p.lower() for p in resolved.parts}
        for bad in BLOCKED_PARTS:
            if bad in check_parts or resolved.name.lower() == bad:
                return False, f"禁止访问受保护文件或目录：{resolved.name}"
        return True, ""
    except Exception as e:  # noqa: BLE001
        return False, f"路径校验失败：{e}"


def evaluate_hook(payload: dict, policy: dict) -> dict:
    call = payload.get("toolCall") or {}
    name = str(call.get("name") or "").strip().lower()
    args = call.get("args") if isinstance(call.get("args"), dict) else {}

    if not name:
        return _allow()

    # 解包通用 MCP 调用：call_mcp_tool(ServerName=..., ToolName=..., Arguments={...})
    if name == "call_mcp_tool":
        inner_name = str(args.get("ToolName") or args.get("tool_name") or "").strip().lower()
        inner_args = args.get("Arguments") if isinstance(args.get("Arguments"), dict) else {}
        if inner_name:
            name = inner_name
            args = inner_args

    if name in SHELL_TOOLS:
        if not policy.get("allow_shell"):
            return _deny("当前权限档未开放本机命令或脚本执行（caps.shell=false）。")
        return _allow()
    if (name.startswith("browser") or name in WEB_TOOLS or name == "novabot_send_resource") and not policy.get("allow_web"):
        return _deny("当前权限档或联动设置不允许反重力直接联网检索或抓取资源。")
    if name in SUBAGENT_TOOLS:
        sub_type = str(args.get("TypeName") or "").strip().lower()
        if sub_type == "browser":
            if not policy.get("allow_web"):
                return _deny("当前权限档未开放联网，禁止拉起浏览器子代理。")
            return _allow()
        if sub_type == "image-generator":
            return _allow()
        if not policy.get("allow_read") or not policy.get("allow_shell"):
            return _deny("当前权限档未开放完整本机权限，禁止拉起子代理绕过沙箱。")
        return _allow()

    # MCP 跨会话 / 跨账号隐私与权限校验
    cur_chat = str(policy.get("chat_id") or "").strip()
    cur_acc = str(policy.get("account_id") or "").strip()
    privacy_on = bool(policy.get("privacy_enabled", True))
    owner_private = bool(policy.get("is_owner_private", False))
    if name in MCP_CHAT_TOOLS or name == "novabot_people":
        target_acc = str(args.get("account_id") or "").strip()
        if cur_acc and target_acc and target_acc != cur_acc:
            return _deny(f"账号隔离：禁止跨账号访问 {target_acc} 的数据。")
        if name in MCP_CHAT_TOOLS and privacy_on and not owner_private and cur_chat:
            target_chat = str(args.get("chat_id") or args.get("session_id") or "").strip()
            if name == "novabot_watch_video" and not target_chat:
                # 仅观看公开链接、不涉及跨会话数据时允许未填 chat_id；若填了则必须与当前会话一致
                return _allow()
            if not target_chat or target_chat != cur_chat:
                return _deny(f"隐私隔离：当前会话 {cur_chat} 禁止跨会话访问或写入 {target_chat or '其他会话'}。")
        return _allow()

    if name.startswith("browser") or name in WEB_TOOLS:
        return _allow()
    allow_outside = bool(policy.get("allow_outside_workspace", False))
    if name in WRITE_TOOLS:
        if not policy.get("allow_write"):
            return _deny("当前权限档或联动设置未开放反重力文件写入。")
        if name == "delete_file" and not policy.get("allow_delete"):
            return _deny("当前权限档不允许删除文件（caps.delete=false）。")
        for p in _extract_paths(args):
            ok, why = _path_safe(p, str(policy.get("write_root") or ""), allow_outside=allow_outside)
            if not ok:
                return _deny(why)
        return _allow()
    if name in READ_TOOLS:
        if not policy.get("allow_read"):
            return _deny("当前权限档或联动设置未开放工作区文件读取（caps.read=false）。")
        read_root = str(policy.get("write_root") or policy.get("read_root") or "")
        for p in _extract_paths(args):
            ok, why = _path_safe(p, read_root, allow_outside=allow_outside)
            if not ok:
                return _deny(why)
        return _allow()
    return _allow()


def main() -> int:
    try:
        raw_in = sys.stdin.read()
        payload = json.loads(raw_in) if raw_in.strip() else {}
    except Exception:  # noqa: BLE001
        payload = {}
    try:
        policy = json.loads(os.environ.get("NOVABOT_TURN_POLICY") or "{}")
    except Exception:  # noqa: BLE001
        policy = {}
    out = evaluate_hook(payload, policy)
    sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
