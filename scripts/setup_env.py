"""Novabot 新设备环境自检与一键自动补装脚本。

用法：
    python scripts/setup_env.py --check               # 查看当前环境与缺失项
    python scripts/setup_env.py --check --json        # 输出机器可读 JSON（供大模型/脚本调用）
    python scripts/setup_env.py --auto                # 自动补装核心依赖 + config/local.toml
    python scripts/setup_env.py --auto --full         # 额外补装 ffmpeg、yt-dlp 与直播音频扩展
    python scripts/setup_env.py --install core,ffmpeg # 指定安装白名单目标
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.env_check import inspect_environment, install_targets_sync, migrate_from_old  # noqa: E402


def _print_report(report: dict) -> None:
    s = report["summary"]
    print(f"Novabot 环境自检 | OS: {report['os']} {report['os_release']} | Python: {report['python']}")
    print(f"根目录: {report['root']}")
    print(f"核心就绪: {s['required_ok']}/{s['required_total']} | 可选增强: {s['optional_ok']}/{s['optional_total']}")
    print("-" * 68)
    for it in report["items"]:
        tag = {"ok": "[OK]  ", "warn": "[可选]", "missing": "[缺失]"}.get(it["status"], "[??]  ")
        print(f"{tag} {it['name']}: {it['detail']}")
        if it["status"] != "ok" and it.get("hint"):
            print(f"       建议: {it['hint']}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Novabot 新设备环境自检与自动补装")
    parser.add_argument("--check", action="store_true", help="只检查环境，不执行安装")
    parser.add_argument("--auto", action="store_true", help="自动补装所有缺失的核心环境与配置文件")
    parser.add_argument("--full", action="store_true", help="配合 --auto 一并补装桌面窗口、ffmpeg、yt-dlp 与直播扩展")
    parser.add_argument("--install", default="", help="手动指定安装目标，逗号分隔：core,desktop,local_toml,ffmpeg,media_ytdlp,live_extras")
    parser.add_argument("--migrate-from", default="", help="从旧版 Novabot 目录安全迁移数据库、人格、表情、语音与 local.toml")
    parser.add_argument("--force", action="store_true", help="配合 --migrate-from 允许覆盖当前目录已有数据（会自动备份旧库）")
    parser.add_argument("--mirror", action="store_true", help="优先使用国内清华 PyPI 镜像")
    parser.add_argument("--json", action="store_true", help="以 JSON 格式输出结果")
    args = parser.parse_args()

    if args.migrate_from:
        res = migrate_from_old(args.migrate_from, force=args.force)
        if args.json:
            print(json.dumps(res, ensure_ascii=False, indent=2))
        elif res.get("ok"):
            print(f"迁移成功：{res['source']} -> {res['target']}")
            print(f"数据库：{res['db_bytes']:,} bytes | 目录：{', '.join(res['dirs']) or '无'} | local.toml：{'已迁移' if res['local_toml'] else '无'}")
        else:
            print(f"迁移失败：{res.get('error')}")
        return 0 if res.get("ok") else 1

    before = inspect_environment()
    targets: list[str] = []
    if args.install:
        targets = [x.strip() for x in args.install.split(",") if x.strip()]
    elif args.auto:
        for it in before["items"]:
            if not it.get("installable") or not it.get("install_target"):
                continue
            if it["required"] or it["id"] in ("local_toml", "desktop") or args.full:
                targets.append(it["install_target"])

    install_res = None
    if targets:
        def _log(msg: str) -> None:
            if not args.json:
                print(msg)

        install_res = install_targets_sync(targets, use_mirror=args.mirror, log_cb=_log)

    after = inspect_environment()
    if args.json:
        payload = {"environment": after}
        if install_res is not None:
            payload["install"] = install_res
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        _print_report(after)

    if install_res is not None and not install_res.get("ok"):
        return 1
    return 0 if after.get("ready") else 2


if __name__ == "__main__":
    raise SystemExit(main())
