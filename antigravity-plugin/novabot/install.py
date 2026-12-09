#!/usr/bin/env python3
"""一键将 Novabot 反重力插件安装到 ~/.gemini/config/plugins/novabot。"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.env_check import install_base_plugin  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description="一键安装 Novabot 反重力 (Antigravity) 插件")
    parser.add_argument("--endpoint", default="http://127.0.0.1:19100", help="Novabot 后端地址")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args()
    res = install_base_plugin("antigravity", endpoint=args.endpoint)
    if args.json:
        print(json.dumps(res, ensure_ascii=False, indent=2))
    elif res.get("ok"):
        print(res.get("message") or "反重力插件安装完成")
    else:
        print(f"安装失败：{res.get('error')}")
    return 0 if res.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
