"""Novabot 新设备环境自检、底座插件安装与一键自动补装脚本。

用法：
    python scripts/setup_env.py --check                       # 查看当前环境、插件与缺失项
    python scripts/setup_env.py --check --json                # 输出机器可读 JSON（供大模型/脚本调用）
    python scripts/setup_env.py --interactive                 # 交互式安装向导（询问 DSH/反重力底座与一键装插件）
    python scripts/setup_env.py --auto                        # 自动补装核心依赖 + config/local.toml
    python scripts/setup_env.py --auto --full                 # 额外补装 ffmpeg、yt-dlp 与直播音频扩展
    python scripts/setup_env.py --install-plugin antigravity  # 一键安装底座插件：dsh / antigravity / trae
    python scripts/setup_env.py --migrate-from <旧Novabot目录> # 从旧版本安全迁移数据与本地配置
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.env_check import (  # noqa: E402
    inspect_base_plugins,
    inspect_environment,
    install_base_plugin,
    install_targets_sync,
    migrate_from_old,
)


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
    plugins = (report.get("plugins") or {}).get("items") or []
    if plugins:
        print("-" * 68)
        print("底座插件状态（DSH / 反重力 / TRAE）：")
        for p in plugins:
            ptag = "[已装]" if p.get("installed") else "[未装]"
            print(f"{ptag} {p['name']}: {p['detail']}")


def _ask_yes_no(prompt: str, default_yes: bool = True) -> bool:
    hint = "[Y/n]" if default_yes else "[y/N]"
    try:
        ans = input(f"{prompt} {hint}: ").strip().lower()
    except EOFError:
        return default_yes
    if not ans:
        return default_yes
    return ans in ("y", "yes", "1", "是", "好", "ok")


def _run_interactive(*, use_mirror: bool = True, endpoint: str = "http://127.0.0.1:19100") -> int:
    print("=" * 68)
    print("Novabot 新设备安装辅助向导")
    print("=" * 68)

    env = inspect_environment()
    _print_report(env)
    print()

    missing_targets = [
        it["install_target"]
        for it in env["items"]
        if it.get("installable") and it.get("install_target") and (it["required"] or it["id"] in ("local_toml", "desktop"))
    ]
    if missing_targets and _ask_yes_no(f"检测到待补装核心环境 ({', '.join(missing_targets)})，是否现在一键补装？", True):
        install_targets_sync(missing_targets, use_mirror=use_mirror, log_cb=print)

    print("\n请选择你打算使用的主对话底座：")
    print("  1) DSH 底座（默认推荐，桌面端多 Agent 生态）")
    print("  2) 反重力底座（Antigravity 独立主底座，无需 DSH）")
    print("  3) TRAE 桥接底座（本地 TRAE 协议桥 + 网关）")
    print("  4) 普通 OpenAI 兼容 API / Ollama（暂不装底座插件）")
    try:
        choice = input("请输入序号 [1/2/3/4，默认 1]: ").strip() or "1"
    except EOFError:
        choice = "1"

    base_map = {"1": "dsh", "2": "antigravity", "3": "trae", "4": "api"}
    selected = base_map.get(choice, "dsh")

    plugins = inspect_base_plugins()["by_id"]
    check_order: list[str] = []
    if selected in ("dsh", "antigravity", "trae"):
        check_order.append(selected)
    for extra in ("dsh", "antigravity", "trae"):
        if extra not in check_order:
            check_order.append(extra)

    for idx, pid in enumerate(check_order):
        p = plugins.get(pid)
        if not p:
            continue
        if p.get("installed"):
            print(f"[已装] {p['name']} 已就绪，无需重复安装。")
            continue
        is_primary = idx == 0 and selected == pid
        q = (
            f"检测到你选择的「{p['name']}」尚未安装，是否立即一键安装？"
            if is_primary
            else f"可选插件「{p['name']}」尚未安装，是否顺手一键安装？"
        )
        if _ask_yes_no(q, default_yes=is_primary):
            res = install_base_plugin(pid, endpoint=endpoint)
            if res.get("ok"):
                print(f"[成功] {res.get('message')}")
            else:
                print(f"[提示] {res.get('error')}")

    print("\n安装辅助完成！现在可以双击「启动Novabot.bat」打开桌面窗口。")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Novabot 新设备环境自检、插件安装与自动补装")
    parser.add_argument("--check", action="store_true", help="只检查环境与插件状态，不执行安装")
    parser.add_argument("--interactive", action="store_true", help="启动交互式安装向导（询问 DSH/反重力底座并一键安装插件）")
    parser.add_argument("--auto", action="store_true", help="自动补装所有缺失的核心环境与配置文件")
    parser.add_argument("--full", action="store_true", help="配合 --auto 一并补装桌面窗口、ffmpeg、yt-dlp 与直播扩展")
    parser.add_argument("--install", default="", help="手动指定安装目标，逗号分隔：core,desktop,local_toml,ffmpeg,media_ytdlp,live_extras")
    parser.add_argument("--install-plugin", default="", help="一键安装底座插件，逗号分隔：dsh,antigravity,trae")
    parser.add_argument("--endpoint", default="http://127.0.0.1:19100", help="配合 --install-plugin 指定 Novabot 地址")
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

    if args.interactive:
        return _run_interactive(use_mirror=args.mirror or True, endpoint=args.endpoint)

    if args.install_plugin:
        kinds = [x.strip().lower() for x in args.install_plugin.split(",") if x.strip()]
        results = {k: install_base_plugin(k, endpoint=args.endpoint) for k in kinds}
        all_ok = all(bool(v.get("ok")) for v in results.values())
        payload = {"ok": all_ok, "results": results, "plugins": inspect_base_plugins()}
        if args.json:
            print(json.dumps(payload, ensure_ascii=False, indent=2))
        else:
            for k, r in results.items():
                if r.get("ok"):
                    print(f"[OK]   {k}: {r.get('message')}")
                else:
                    print(f"[失败] {k}: {r.get('error')}")
        return 0 if all_ok else 1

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
