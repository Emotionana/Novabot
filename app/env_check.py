"""新设备环境自检、自动补装与安装状态汇总。

供 Web 帮助中心 (/api/help/*)、CLI 脚本 (scripts/setup_env.py) 与 AI 自动安装共用。
只允许安装白名单内的受控依赖，绝不执行任意外部命令。
"""

from __future__ import annotations

import asyncio
import contextlib
import importlib.util
import json
import os
import platform
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
TSINGHUA_MIRROR = "https://pypi.tuna.tsinghua.edu.cn/simple"

CORE_PACKAGES: tuple[tuple[str, str], ...] = (
    ("fastapi", "fastapi"),
    ("uvicorn", "uvicorn"),
    ("httpx", "httpx"),
    ("websockets", "websockets"),
    ("PIL", "Pillow"),
    ("numpy", "numpy"),
    ("soundfile", "soundfile"),
    ("pypdf", "pypdf"),
    ("docx", "python-docx"),
    ("segno", "segno"),
    ("multipart", "python-multipart"),
)

OPTIONAL_MODULES: tuple[tuple[str, str, str, str], ...] = (
    ("webview", "pywebview", "桌面窗口 (WebView2)", "desktop"),
    ("sounddevice", "sounddevice", "直播本机/虚拟声卡音频", "live_extras"),
    ("imageio_ffmpeg", "imageio-ffmpeg", "内置便携 ffmpeg", "live_extras"),
)

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0) if os.name == "nt" else 0

_INSTALL_JOB: dict[str, Any] = {
    "status": "idle",  # idle | running | done | error
    "targets": [],
    "started_at": 0.0,
    "finished_at": 0.0,
    "logs": [],
    "results": {},
    "error": "",
}


def _has_module(mod: str) -> bool:
    try:
        return importlib.util.find_spec(mod) is not None
    except Exception:  # noqa: BLE001
        return False


def _which_tool(name: str) -> str:
    found = shutil.which(name)
    if found:
        return found
    py_dir = Path(sys.executable).parent
    for cand in (name, f"{name}.exe"):
        p = py_dir / cand
        if p.is_file():
            return str(p)
    return ""


def _find_ffmpeg() -> str:
    direct = _which_tool("ffmpeg")
    if direct:
        return direct
    if _has_module("imageio_ffmpeg"):
        try:
            import imageio_ffmpeg  # type: ignore[import-not-found]

            exe = imageio_ffmpeg.get_ffmpeg_exe()
            if exe and Path(exe).is_file():
                return str(exe)
        except Exception:  # noqa: BLE001
            pass
    return ""


def _in_venv() -> bool:
    return getattr(sys, "base_prefix", sys.prefix) != sys.prefix


def inspect_environment(db=None, account_id: str = "") -> dict[str, Any]:
    """检查当前设备的运行环境、依赖与新手引导完成度。"""
    py_ver = sys.version_info
    py_ok = py_ver >= (3, 11)
    venv_ok = _in_venv() or (ROOT / ".venv").is_dir()

    missing_core = [pkg for mod, pkg in CORE_PACKAGES if not _has_module(mod)]
    has_tzdata = True if os.name != "nt" else _has_module("tzdata")
    if not has_tzdata:
        missing_core.append("tzdata")

    has_webview = _has_module("webview")
    ffmpeg_path = _find_ffmpeg()
    ytdlp_path = _which_tool("yt-dlp")
    has_live = _has_module("sounddevice") and bool(ffmpeg_path)
    has_local_toml = (ROOT / "config" / "local.toml").is_file()
    has_default_toml = (ROOT / "config" / "default.toml").is_file()
    has_winget = bool(shutil.which("winget")) if os.name == "nt" else False

    items: list[dict[str, Any]] = [
        {
            "id": "python",
            "name": "Python 3.11+ 运行时",
            "required": True,
            "status": "ok" if py_ok else "missing",
            "detail": (
                f"Python {py_ver.major}.{py_ver.minor}.{py_ver.micro} ({sys.executable})"
                + ("（推荐 3.11–3.13 以获得原生桌面窗口与最佳兼容性）" if py_ver >= (3, 14) else "")
            ),
            "installable": bool(has_winget and (not py_ok or py_ver >= (3, 14))),
            "install_target": "python312" if (has_winget and (not py_ok or py_ver >= (3, 14))) else "",
            "hint": (
                "当前为 Python 3.14+/3.15，可点右侧一键安装推荐的 Python 3.12（装完删除 .venv 再双击「启动Novabot.bat」即可自动切换）"
                if py_ver >= (3, 14)
                else ("" if py_ok else "请安装 Python 3.11+（Windows 可运行 winget install Python.Python.3.12）")
            ),
        },
        {
            "id": "venv",
            "name": "独立虚拟环境 (.venv)",
            "required": False,
            "status": "ok" if venv_ok else "warn",
            "detail": str(Path(sys.prefix)) if _in_venv() else "当前使用系统 Python（建议用 .venv 隔离依赖）",
            "installable": False,
            "install_target": "",
            "hint": "运行启动脚本或 python -m venv .venv 自动创建",
        },
        {
            "id": "core",
            "name": "Novabot 核心依赖包",
            "required": True,
            "status": "ok" if not missing_core else "missing",
            "detail": "全部 11 项核心依赖已就绪" if not missing_core else f"缺少：{', '.join(missing_core)}",
            "installable": bool(missing_core),
            "install_target": "core",
            "hint": "一键执行 pip install -e .（自动带国内镜像回退）",
        },
        {
            "id": "desktop",
            "name": "桌面窗口支持 (pywebview)",
            "required": False,
            "status": "ok" if has_webview else "warn",
            "detail": "已安装，支持独立桌面窗口" if has_webview else "未安装，仍可通过浏览器访问 http://127.0.0.1:19100",
            "installable": not has_webview,
            "install_target": "desktop",
            "hint": "pip install pywebview",
        },
        {
            "id": "local_toml",
            "name": "本地配置文件 (config/local.toml)",
            "required": False,
            "status": "ok" if has_local_toml else "warn",
            "detail": "已存在 config/local.toml" if has_local_toml else "尚未生成（当前沿用 default.toml 默认预设）",
            "installable": (not has_local_toml) and has_default_toml,
            "install_target": "local_toml",
            "hint": "从 config/default.toml 复制一份作为本地配置",
        },
        {
            "id": "ffmpeg",
            "name": "音视频处理工具 (ffmpeg)",
            "required": False,
            "status": "ok" if ffmpeg_path else "warn",
            "detail": ffmpeg_path if ffmpeg_path else "未检测到（影响视频看图抽帧、本地语音转写与直播推流）",
            "installable": not ffmpeg_path,
            "install_target": "ffmpeg",
            "hint": "优先安装便携 imageio-ffmpeg（免配置 PATH），或使用 winget install Gyan.FFmpeg",
        },
        {
            "id": "ytdlp",
            "name": "视频资源下载工具 (yt-dlp)",
            "required": False,
            "status": "ok" if ytdlp_path else "warn",
            "detail": ytdlp_path if ytdlp_path else "未安装（仅影响 B 站/油管等视频站直接下载，直链图片与文件不受影响）",
            "installable": not ytdlp_path,
            "install_target": "media_ytdlp",
            "hint": "pip install yt-dlp",
        },
        {
            "id": "live_extras",
            "name": "B 站直播音频扩展 (sounddevice + ffmpeg)",
            "required": False,
            "status": "ok" if has_live else "warn",
            "detail": "已就绪" if has_live else "按需安装（仅在开启 B 站直播虚拟声卡/独立推流时需要）",
            "installable": not has_live,
            "install_target": "live_extras",
            "hint": "pip install sounddevice imageio-ffmpeg",
        },
    ]

    # 若提供 db，补充应用层新手配置检查清单
    checklist = _build_onboarding_checklist(db, account_id, core_ready=(py_ok and not missing_core))
    plugins = inspect_base_plugins()

    req_items = [x for x in items if x["required"]]
    opt_items = [x for x in items if not x["required"]]
    return {
        "ok": True,
        "os": platform.system(),
        "os_release": platform.release(),
        "python": f"{py_ver.major}.{py_ver.minor}.{py_ver.micro}",
        "root": str(ROOT),
        "has_winget": has_winget,
        "ready": all(x["status"] == "ok" for x in req_items),
        "summary": {
            "required_ok": sum(1 for x in req_items if x["status"] == "ok"),
            "required_total": len(req_items),
            "optional_ok": sum(1 for x in opt_items if x["status"] == "ok"),
            "optional_total": len(opt_items),
        },
        "items": items,
        "plugins": plugins,
        "checklist": checklist,
    }


def _build_onboarding_checklist(db, account_id: str, *, core_ready: bool) -> list[dict[str, Any]]:
    owner_ok = False
    model_ok = False
    account_ok = False
    persona_ok = False
    dry_run = False

    if db is not None:
        with contextlib.suppress(Exception):
            from . import config
            from .settings import Settings

            st = Settings(db, account_id=account_id or "")
            owner_ok = bool(str(st.get("security.owner_qq") or "").strip())
            dry_run = bool(st.get("runtime.dry_run"))
            agent_on = bool(st.get("llm.agent_enabled"))
            agent_type = str(st.get("llm.agent_type") or "dsh").strip().lower()
            agent_ep = str(st.get("llm.agent_endpoint") or "").strip()
            cfg = config.get()
            bridge_on = bool(st.get("llm.bridge_router_enabled"))
            model_ok = bool(
                (agent_on and (agent_ep or agent_type == "antigravity"))
                or bridge_on
                or str(st.get("llm.default") or cfg.llm.default or "").strip()
            )
            acc_row = db.query_one("SELECT COUNT(*) AS n FROM accounts WHERE id != 'default'")
            account_ok = bool(acc_row and int(acc_row["n"] or 0) > 0)
            p_row = db.query_one("SELECT COUNT(*) AS n FROM persona_cards")
            persona_ok = bool(p_row and int(p_row["n"] or 0) > 0)

    return [
        {
            "step": 1,
            "id": "env",
            "title": "运行环境与核心依赖就绪",
            "done": core_ready,
            "desc": "Python 3.11+、核心包与数据库自动初始化",
            "action_label": "检查并补装" if not core_ready else "已就绪",
            "page": "",
            "sub_tab": "",
        },
        {
            "step": 2,
            "id": "owner",
            "title": "设置主人 QQ 与安全边界",
            "done": owner_ok,
            "desc": "确定谁拥有最高权限、私聊与白名单边界",
            "action_label": "去权限与审批",
            "page": "permissions",
            "sub_tab": "",
        },
        {
            "step": 3,
            "id": "model",
            "title": "连接大模型底座（API / DSH / 反重力 / Ollama）",
            "done": model_ok,
            "desc": "配置聊天模型并点击连通性测试，确认能够正常回复",
            "action_label": "去模型与联动",
            "page": "platform",
            "sub_tab": "",
        },
        {
            "step": 4,
            "id": "account",
            "title": "添加 QQ 账号并连接 OneBot 协议端",
            "done": account_ok,
            "desc": "自行启动 SnowLuma / NapCat / Lagrange 等 OneBot 协议端，填入 WebSocket 地址与机器人 QQ",
            "action_label": "去账号与扩展",
            "page": "gateway",
            "sub_tab": "",
        },
        {
            "step": 5,
            "id": "persona",
            "title": "创建或选择人格卡并开始对话",
            "done": persona_ok and not dry_run,
            "desc": "编写角色身份、说话风格与唤醒词即可开聊（如手动打开了「试运行」，请关闭后再发 QQ）",
            "action_label": "去人格与生活",
            "page": "persona",
            "sub_tab": "",
        },
    ]


def get_install_job() -> dict[str, Any]:
    return dict(_INSTALL_JOB)


def _run_cmd_sync(args: list[str], *, cwd: Path | None = None, timeout: int = 300) -> tuple[int, str]:
    proc = subprocess.run(
        args,
        cwd=str(cwd or ROOT),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=_NO_WINDOW,
    )
    return proc.returncode, (proc.stdout or "")[-2000:]


def _pip_install_sync(packages: list[str], *, editable: bool = False, use_mirror: bool = False) -> tuple[bool, str]:
    base = [sys.executable, "-m", "pip", "install", "--disable-pip-version-check"]
    cmd = [*base, "-e", "."] if editable else [*base, *packages]
    if use_mirror:
        cmd += ["-i", TSINGHUA_MIRROR, "--trusted-host", "pypi.tuna.tsinghua.edu.cn"]
    rc, out = _run_cmd_sync(cmd, timeout=420)
    if rc == 0:
        return True, out
    if not use_mirror:
        # 自动回退国内清华镜像，避免新设备网络直连 PyPI 超时失败
        mirror_cmd = [*cmd, "-i", TSINGHUA_MIRROR, "--trusted-host", "pypi.tuna.tsinghua.edu.cn"]
        rc2, out2 = _run_cmd_sync(mirror_cmd, timeout=420)
        return rc2 == 0, out2
    return False, out


def install_targets_sync(targets: list[str], *, use_mirror: bool = False, log_cb=None) -> dict[str, Any]:
    """同步执行白名单目标补装，供 CLI 与后台线程共用。"""
    allowed = {
        "core", "desktop", "local_toml", "ffmpeg", "media_ytdlp", "live_extras",
        "python312", "plugin_dsh", "plugin_antigravity", "plugin_trae",
    }
    clean = [t for t in targets if t in allowed]
    if not clean:
        return {"ok": False, "error": "没有可安装的有效目标", "results": {}}

    results: dict[str, dict[str, Any]] = {}

    def emit(msg: str) -> None:
        if callable(log_cb):
            log_cb(msg)

    for t in clean:
        emit(f"[开始] 安装 {t} ...")
        try:
            if t == "local_toml":
                src = ROOT / "config" / "default.toml"
                dst = ROOT / "config" / "local.toml"
                if dst.is_file():
                    results[t] = {"ok": True, "message": "config/local.toml 已存在，保持原样"}
                elif src.is_file():
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(src, dst)
                    results[t] = {"ok": True, "message": "已从 default.toml 生成 config/local.toml"}
                else:
                    results[t] = {"ok": False, "error": "找不到 config/default.toml"}
            elif t == "core":
                ok, out = _pip_install_sync([], editable=True, use_mirror=use_mirror)
                results[t] = {"ok": ok, "message": "核心依赖安装完成" if ok else out[-400:]}
            elif t == "desktop":
                ok, out = _pip_install_sync(["pywebview>=6.2"], use_mirror=use_mirror)
                results[t] = {"ok": ok, "message": "pywebview 安装完成" if ok else out[-400:]}
            elif t == "ffmpeg":
                ok, out = _pip_install_sync(["imageio-ffmpeg>=0.5"], use_mirror=use_mirror)
                results[t] = {"ok": ok, "message": "便携 ffmpeg (imageio-ffmpeg) 安装完成" if ok else out[-400:]}
            elif t == "media_ytdlp":
                ok, out = _pip_install_sync(["yt-dlp"], use_mirror=use_mirror)
                results[t] = {"ok": ok, "message": "yt-dlp 安装完成" if ok else out[-400:]}
            elif t == "live_extras":
                ok, out = _pip_install_sync(["sounddevice>=0.5", "imageio-ffmpeg>=0.5"], use_mirror=use_mirror)
                results[t] = {"ok": ok, "message": "直播音频扩展安装完成" if ok else out[-400:]}
            elif t == "python312":
                if os.name != "nt" or not shutil.which("winget"):
                    results[t] = {"ok": False, "error": "当前系统无 winget，请前往 https://www.python.org/ 安装 Python 3.12"}
                else:
                    rc, out = _run_cmd_sync(
                        [
                            "winget", "install", "--id", "Python.Python.3.12",
                            "-e", "--source", "winget",
                            "--accept-package-agreements", "--accept-source-agreements",
                        ],
                        timeout=420,
                    )
                    ok = rc == 0
                    results[t] = {
                        "ok": ok,
                        "message": "Python 3.12 安装完成！请关闭 Novabot，删除当前目录的 .venv 文件夹后重新双击「启动Novabot.bat」即可自动切换。" if ok else out[-400:],
                    }
            elif t in ("plugin_dsh", "plugin_antigravity", "plugin_trae"):
                kind = t.split("_", 1)[1]
                results[t] = install_base_plugin(kind)
        except Exception as e:  # noqa: BLE001
            results[t] = {"ok": False, "error": str(e)[:300]}
        st_txt = "成功" if results[t].get("ok") else f"失败：{results[t].get('error') or results[t].get('message', '')}"
        emit(f"[完成] {t}: {st_txt}")

    all_ok = all(bool(v.get("ok")) for v in results.values())
    return {"ok": all_ok, "results": results}


def start_install_job(targets: list[str], *, use_mirror: bool = False) -> dict[str, Any]:
    """在后台异步启动依赖补装任务（单实例互斥，不阻塞 Web 服务）。"""
    if _INSTALL_JOB.get("status") == "running":
        return {"ok": True, "already_running": True, "job": get_install_job()}

    _INSTALL_JOB.update({
        "status": "running",
        "targets": list(targets),
        "started_at": time.time(),
        "finished_at": 0.0,
        "logs": [f"准备安装：{', '.join(targets)}"],
        "results": {},
        "error": "",
    })

    def append_log(line: str) -> None:
        logs = _INSTALL_JOB["logs"]
        logs.append(f"[{time.strftime('%H:%M:%S')}] {line}")
        if len(logs) > 80:
            del logs[:-80]

    async def _runner() -> None:
        try:
            res = await asyncio.to_thread(install_targets_sync, list(targets), use_mirror=use_mirror, log_cb=append_log)
            _INSTALL_JOB["results"] = res.get("results") or {}
            _INSTALL_JOB["status"] = "done" if res.get("ok") else "error"
            _INSTALL_JOB["error"] = "" if res.get("ok") else (res.get("error") or "部分组件安装失败，请查看日志")
        except Exception as e:  # noqa: BLE001
            _INSTALL_JOB["status"] = "error"
            _INSTALL_JOB["error"] = str(e)[:300]
            append_log(f"安装异常：{e}")
        finally:
            _INSTALL_JOB["finished_at"] = time.time()

    asyncio.create_task(_runner(), name="novabot-env-install")
    return {"ok": True, "job": get_install_job()}


def migrate_from_old(src_root: Path | str, *, dst_root: Path | None = None, force: bool = False) -> dict[str, Any]:
    """将旧版本 Novabot 目录的数据与本地配置安全迁移到当前版本（不破坏旧目录）。"""
    import sqlite3

    src = Path(src_root).resolve()
    dst = Path(dst_root or ROOT).resolve()
    if src == dst:
        return {"ok": False, "error": "源目录与当前目录相同，无需迁移"}
    src_db = src / "data" / "novabot.db"
    if not src_db.is_file():
        return {"ok": False, "error": f"旧目录里找不到数据库：{src_db}"}

    dst_data = dst / "data"
    dst_data.mkdir(parents=True, exist_ok=True)
    dst_db = dst_data / "novabot.db"
    if dst_db.is_file() and dst_db.stat().st_size > 65536 and not force:
        return {
            "ok": False,
            "error": "当前版本目录已有非空数据库；如需覆盖请传入 --force（原库会先自动备份）",
        }
    if dst_db.is_file():
        bak = dst_data / "backups" / f"pre-migrate-{time.strftime('%Y%m%d-%H%M%S')}.db"
        bak.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(dst_db, bak)

    # 使用 SQLite 在线 backup() 拷贝，即使旧版仍在运行也能拿到一致性快照
    tmp_db = dst_data / ".migrate-tmp.db"
    try:
        src_con = sqlite3.connect(f"file:{src_db}?mode=ro", uri=True)
        dst_con = sqlite3.connect(str(tmp_db))
        try:
            src_con.backup(dst_con)
        finally:
            dst_con.close()
            src_con.close()
        for suf in ("-wal", "-shm"):
            (dst_data / f"novabot.db{suf}").unlink(missing_ok=True)
        tmp_db.replace(dst_db)
    finally:
        tmp_db.unlink(missing_ok=True)

    copied_dirs: list[str] = []
    for dname in ("personas", "stickers", "permissions", "modules", "voice", "files", "media"):
        sdir = src / "data" / dname
        if not sdir.is_dir():
            continue
        shutil.copytree(sdir, dst_data / dname, dirs_exist_ok=True)
        copied_dirs.append(dname)

    copied_cfg = False
    src_toml = src / "config" / "local.toml"
    if src_toml.is_file():
        (dst / "config").mkdir(parents=True, exist_ok=True)
        shutil.copy2(src_toml, dst / "config" / "local.toml")
        copied_cfg = True

    return {
        "ok": True,
        "source": str(src),
        "target": str(dst),
        "db_bytes": dst_db.stat().st_size,
        "dirs": copied_dirs,
        "local_toml": copied_cfg,
    }


# ---------------------------------------------------------------------------
# 底座插件检测与一键安装（DSH / Antigravity 反重力 / TRAE）
# ---------------------------------------------------------------------------

def _find_dsh_profile(home: Path) -> Path | None:
    env_dir = (os.environ.get("DSH_PROFILE_DIR") or "").strip()
    if env_dir and Path(env_dir).is_dir():
        return Path(env_dir)
    env_home = (os.environ.get("DSH_HOME") or "").strip()
    bases = [home / ".dsh"]
    if env_home:
        bases.insert(0, Path(env_home))
    for dsh_base in bases:
        cand = dsh_base / "profiles" / "desktop"
        if cand.is_dir():
            return cand
        profiles = dsh_base / "profiles"
        if profiles.is_dir():
            for child in sorted(profiles.iterdir()):
                if child.is_dir() and (child / "package.json").is_file():
                    return child
    return None


def _find_node_exe(home: Path) -> str:
    direct = shutil.which("node")
    if direct:
        return direct
    exe_name = "node.exe" if os.name == "nt" else "node"
    cands: list[Path] = [
        home / ".dsh" / "dsh-runtimes" / "dsh-primary-runtime" / "dependencies" / "node" / "bin" / exe_name,
        Path(r"C:\Program Files\nodejs\node.exe"),
        Path(r"C:\Program Files (x86)\nodejs\node.exe"),
    ]
    runtimes_dir = home / ".dsh" / "dsh-runtimes"
    if runtimes_dir.is_dir():
        with contextlib.suppress(OSError):
            for rt in sorted(runtimes_dir.iterdir()):
                for sub in (
                    rt / "dependencies" / "node" / "bin" / exe_name,
                    rt / "dependencies" / "node" / exe_name,
                    rt / "node" / exe_name,
                ):
                    cands.append(sub)
    for cand in cands:
        if cand.is_file():
            return str(cand)
    return ""


def _dsh_bundle_installed(profile: Path | None, pkg_name: str) -> bool:
    if profile is None:
        return False
    pkg_json = profile / "package.json"
    mod_dir = profile / "node_modules" / pkg_name
    if not mod_dir.exists() or not (mod_dir / "index.js").is_file():
        return False
    if not pkg_json.is_file():
        return True
    try:
        data = json.loads(pkg_json.read_text(encoding="utf-8-sig"))
        deps = data.get("dependencies") or {}
        bundles = ((data.get("dsh") or {}).get("profile") or {}).get("bundles") or []
        return (pkg_name in deps) and (pkg_name in bundles)
    except Exception:  # noqa: BLE001
        return (mod_dir / "index.js").is_file()


def _is_win_reparse_point(path: Path) -> bool:
    if os.name != "nt":
        return path.is_symlink()
    try:
        import ctypes

        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
        return attrs != 0xFFFFFFFF and bool(attrs & 0x0400)
    except Exception:  # noqa: BLE001
        return path.is_symlink()


def _remove_existing_target(dst: Path) -> None:
    """安全移除已存在的目标（含悬空/失效的 Windows Junction 与符号链接），绝不删除源目录内容。"""
    is_reparse = _is_win_reparse_point(dst)
    if not os.path.lexists(str(dst)) and not is_reparse and not dst.exists():
        return
    if dst.is_symlink():
        dst.unlink()
        return
    if os.name == "nt" and is_reparse:
        # 悬空或有效的目录联接 (junction) 用 os.rmdir 安全卸载联接点本身，绝不跟随删除源目录
        try:
            os.rmdir(dst)
            return
        except OSError:
            pass
        try:
            os.unlink(dst)
            return
        except OSError:
            pass
        d_esc = str(dst).replace("'", "''")
        _run_cmd_sync(
            [
                "powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                f"[System.IO.Directory]::Delete('{d_esc}', $false)",
            ],
            timeout=15,
        )
        return
    if dst.is_dir():
        shutil.rmtree(dst)
    else:
        dst.unlink()


def _link_or_copy_dir(src: Path, dst: Path) -> str:
    """将插件目录安全链接或复制到目标位置；完整兼容悬空联接、空格/中文路径与已存在目录。"""
    src_res = src.resolve()
    dst.parent.mkdir(parents=True, exist_ok=True)
    with contextlib.suppress(OSError):
        _remove_existing_target(dst)

    still_there = os.path.lexists(str(dst)) or _is_win_reparse_point(dst)
    if os.name == "nt" and not still_there:
        # 用 PowerShell 单引号传参建 Junction，100% 免疫空格、中文和括号路径
        s_esc = str(src_res).replace("'", "''")
        d_esc = str(dst).replace("'", "''")
        rc, _ = _run_cmd_sync(
            [
                "powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                f"New-Item -ItemType Junction -Path '{d_esc}' -Target '{s_esc}' | Out-Null",
            ],
            timeout=15,
        )
        if rc == 0 and (dst / "index.js").is_file():
            return "junction"
        with contextlib.suppress(OSError):
            _remove_existing_target(dst)
    elif os.name != "nt" and not still_there:
        with contextlib.suppress(OSError):
            dst.symlink_to(src_res, target_is_directory=True)
            if (dst / "index.js").is_file():
                return "symlink"

    # 若仍存在失效重解析点再清一次，防止 copytree 触发 WinError 183
    if _is_win_reparse_point(dst):
        _remove_existing_target(dst)

    # 兜底实体复制（dirs_exist_ok=True 防止目录残留报 FileExistsError）
    shutil.copytree(src_res, dst, dirs_exist_ok=True)
    return "copy"


def _register_dsh_bundle(profile: Path, pkg_name: str, src_dir: Path) -> tuple[bool, str]:
    pkg_json = profile / "package.json"
    if not pkg_json.is_file():
        data: dict[str, Any] = {
            "name": f"dsh-profile-{profile.name}",
            "private": True,
            "dependencies": {},
            "dsh": {"profile": {"bundles": []}},
        }
    else:
        bak = profile / "package.json.bak-novabot"
        if not bak.exists():
            with contextlib.suppress(Exception):
                shutil.copy2(pkg_json, bak)
        raw_txt = pkg_json.read_text(encoding="utf-8-sig").strip()
        data = json.loads(raw_txt) if raw_txt else {}
        if not isinstance(data, dict):
            data = {}

    deps = data.setdefault("dependencies", {})
    if not isinstance(deps, dict):
        deps = {}
        data["dependencies"] = deps
    deps[pkg_name] = f"link:{src_dir.resolve().as_posix()}"

    dsh_sec = data.setdefault("dsh", {})
    if not isinstance(dsh_sec, dict):
        dsh_sec = {}
        data["dsh"] = dsh_sec
    prof_sec = dsh_sec.setdefault("profile", {})
    if not isinstance(prof_sec, dict):
        prof_sec = {}
        dsh_sec["profile"] = prof_sec
    bundles = prof_sec.setdefault("bundles", [])
    if not isinstance(bundles, list):
        bundles = []
        prof_sec["bundles"] = bundles
    if pkg_name not in bundles:
        bundles.append(pkg_name)

    # 原子写入 package.json，避免写入中断导致 DSH 配置损坏
    tmp_pkg = pkg_json.with_suffix(".json.novabot-tmp")
    tmp_pkg.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    tmp_pkg.replace(pkg_json)

    dst_mod = profile / "node_modules" / pkg_name
    mode = _link_or_copy_dir(src_dir.resolve(), dst_mod)
    if not (dst_mod / "index.js").is_file():
        raise RuntimeError(f"插件目录已写入但缺少入口文件：{dst_mod / 'index.js'}")
    return True, mode


_TRAE_DSH_MODELS: list[tuple[str, str, int]] = [
    ("traecode/DeepSeek-V4-Pro", "Trae Code · DeepSeek-V4-Pro", 116000),
    ("traecode/DeepSeek-V4-Flash", "Trae Code · DeepSeek-V4-Flash", 116000),
    ("traecode/Doubao-Seed-Code", "Trae Code · Doubao-Seed-Code", 256000),
    ("traecode/glm-5.2", "Trae Code · GLM-5.2", 116000),
    ("traecode/glm-5.1", "Trae Code · GLM-5.1", 116000),
    ("traecode/glm-5", "Trae Code · GLM-5", 116000),
    ("traecode/glm-4.7", "Trae Code · GLM-4.7", 116000),
    ("traecode/glm-4.6", "Trae Code · GLM-4.6", 116000),
    ("traecode/kimi-k2", "Trae Code · Kimi-K2", 116000),
    ("traecode/minimax-m3", "Trae Code · MiniMax-M3", 116000),
    ("traecode/minimax-m2.1", "Trae Code · MiniMax-M2.1", 116000),
    ("traecode/qwen-3.7-plus", "Trae Code · Qwen-3.7-Plus", 200000),
    ("traecode/qwen3-coder", "Trae Code · Qwen3-Coder", 116000),
    ("traework/deepseek-v4.1-flash", "Trae Work · DeepSeek-V4.1-Flash", 200000),
    ("traework/DeepSeek-V4-Pro-Official", "Trae Work · DeepSeek-V4-Pro-Official", 200000),
    ("traework/glm-5.3", "Trae Work · GLM-5.3", 200000),
    ("traework/glm-5.3-flash", "Trae Work · GLM-5.3-Flash", 200000),
    ("traework/glm-5.3-flashx", "Trae Work · GLM-5.3-FlashX", 200000),
    ("traework/kimi-k3", "Trae Work · Kimi-K3", 200000),
    ("traework/kimi-k3.1-pro", "Trae Work · Kimi-K3.1-Pro", 200000),
    ("traework/kimi-k3.1-pro-highspeed", "Trae Work · Kimi-K3.1-Pro-Highspeed", 200000),
    ("traework/minimax-m3", "Trae Work · MiniMax-M3", 200000),
    ("traework/minimax-m3.1-flash", "Trae Work · MiniMax-M3.1-Flash", 200000),
    ("traework/mimo-v2.6-flash", "Trae Work · MiMo-V2.6-Flash", 200000),
    ("traework/mimo-v2.6-pro", "Trae Work · MiMo-V2.6-Pro", 200000),
    ("traework/Doubao-Seed-2.1-Pro", "Trae Work · Doubao-Seed-2.1-Pro", 200000),
    ("traework/Doubao-Seed-2.1-Turbo", "Trae Work · Doubao-Seed-2.1-Turbo", 200000),
    ("traework/Doubao-Seed-Evolving", "Trae Work · Doubao-Seed-Evolving", 200000),
    ("traework/qwen3.8-max", "Trae Work · Qwen3.8-Max", 200000),
    ("traework/qwen4-max", "Trae Work · Qwen4-Max", 200000),
    ("traework/step-5-preview", "Trae Work · Step-5-Preview", 200000),
]


def _default_trae_gateway_config() -> dict[str, Any]:
    return {
        "host": "127.0.0.1",
        "port": 9231,
        "apiKey": "novabot-trae-gateway",
        "defaultSite": "traecode",
        "defaultModel": "DeepSeek-V4-Pro",
        "sites": {
            "traecode": {"enabled": True},
            "traework": {"enabled": True},
            "cn-cli": {"enabled": False},
            "intl-cli": {"enabled": False},
            "intl-work": {"enabled": False},
        },
    }


def _ensure_dsh_trae_provider(profile: Path, *, base_url: str = "http://127.0.0.1:9231/v1") -> bool:
    """将本机 Trae Gateway (9231) 作为 `trae` 提供商写入 DSH 配置，使 DSH 与 Novabot 真正连通 TRAE 模型。

    同时维护：
    1) cordis.patch.yml 中的内置 `@deepseek-ai/dsh-llm-pi-ai` (`id: llm-pi-ai`) -> `providers.trae`
    2) settings.yaml 中的 `llm-custom.providers.trae`（向后兼容旧版 DSH 及模型探测）
    严格保留用户原有其他配置与提供商，不触碰任何无关条目。
    """
    try:
        import yaml  # type: ignore[import-untyped]
    except Exception:  # noqa: BLE001
        yaml = None

    wired = False
    clean_base = base_url.strip().rstrip("/")

    # 1. 更新 cordis.patch.yml 的 llm-pi-ai（DSH 0.2+ 原生自定义模型通道，无需第三方插件）
    patch_file = profile / "cordis.patch.yml"
    pi_provider = {
        "displayName": "Trae Gateway",
        "api": "openai-completions",
        "baseURL": clean_base,
        "apiKeyEnv": "TRAE_API_KEY",
        "models": [{"id": mid, "name": mname} for mid, mname, _ in _TRAE_DSH_MODELS],
    }
    if yaml is not None:
        try:
            entries: list[Any] = []
            if patch_file.is_file():
                bak = profile / "cordis.patch.yml.bak-novabot"
                if not bak.exists():
                    with contextlib.suppress(Exception):
                        shutil.copy2(patch_file, bak)
                raw = patch_file.read_text(encoding="utf-8-sig").strip()
                loaded = yaml.safe_load(raw) if raw else []
                if isinstance(loaded, list):
                    entries = loaded

            pi_entry = None
            for item in entries:
                if isinstance(item, dict) and (
                    item.get("id") == "llm-pi-ai" or item.get("name") == "@deepseek-ai/dsh-llm-pi-ai"
                ):
                    pi_entry = item
                    break
            if pi_entry is None:
                pi_entry = {
                    "id": "llm-pi-ai",
                    "name": "@deepseek-ai/dsh-llm-pi-ai",
                    "config": {"providers": {}},
                }
                entries.append(pi_entry)
            cfg_sec = pi_entry.setdefault("config", {})
            if not isinstance(cfg_sec, dict):
                cfg_sec = {}
                pi_entry["config"] = cfg_sec
            provs = cfg_sec.setdefault("providers", {})
            if not isinstance(provs, dict):
                provs = {}
                cfg_sec["providers"] = provs
            provs["trae"] = pi_provider

            tmp_patch = patch_file.with_suffix(".yml.novabot-tmp")
            tmp_patch.write_text(
                yaml.safe_dump(entries, allow_unicode=True, sort_keys=False),
                encoding="utf-8",
            )
            tmp_patch.replace(patch_file)
            wired = True
        except Exception:  # noqa: BLE001
            pass

    # 2. 更新 settings.yaml 的 llm-custom.providers.trae（兼容旧版 DSH 及本地 YAML 探测）
    settings_file = profile / "settings.yaml"
    custom_provider = {
        "displayName": "Trae Gateway",
        "apiKeyEnv": "TRAE_API_KEY",
        "api": "openai-completions",
        "baseURL": clean_base,
        "compat": {
            "supportsStore": False,
            "supportsDeveloperRole": False,
            "thinkingFormat": "deepseek",
            "supportsReasoningEffort": True,
            "maxTokensField": "max_tokens",
            "requiresReasoningContentOnAssistantMessages": True,
        },
        "models": [
            {
                "id": mid,
                "name": mname,
                "contextWindow": ctx_win,
                "maxTokens": 8192,
                "reasoningEfforts": {"low": "low", "high": "high", "max": "max"},
            }
            for mid, mname, ctx_win in _TRAE_DSH_MODELS
        ],
    }
    if yaml is not None:
        try:
            doc: dict[str, Any] = {}
            if settings_file.is_file():
                bak_s = profile / "settings.yaml.bak-novabot"
                if not bak_s.exists():
                    with contextlib.suppress(Exception):
                        shutil.copy2(settings_file, bak_s)
                raw_s = settings_file.read_text(encoding="utf-8-sig").strip()
                loaded_s = yaml.safe_load(raw_s) if raw_s else {}
                if isinstance(loaded_s, dict):
                    doc = loaded_s
            custom_sec = doc.setdefault("llm-custom", {})
            if not isinstance(custom_sec, dict):
                custom_sec = {}
                doc["llm-custom"] = custom_sec
            c_provs = custom_sec.setdefault("providers", {})
            if not isinstance(c_provs, dict):
                c_provs = {}
                custom_sec["providers"] = c_provs
            c_provs["trae"] = custom_provider

            tmp_sf = settings_file.with_suffix(".yaml.novabot-tmp")
            tmp_sf.write_text(
                yaml.safe_dump(doc, allow_unicode=True, sort_keys=False),
                encoding="utf-8",
            )
            tmp_sf.replace(settings_file)
            wired = True
        except Exception:  # noqa: BLE001
            pass

    return wired


def _find_agy_exe(home: Path) -> str:
    direct = shutil.which("agy")
    if direct:
        return direct
    local_app = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
    for cand in (
        home / ".gemini" / "bin" / ("agy.exe" if os.name == "nt" else "agy"),
        local_app / "Programs" / "Antigravity" / "bin" / "agy.exe",
        local_app / "Programs" / "Antigravity" / "Antigravity.exe",
    ):
        if cand.is_file():
            return str(cand)
    return ""


def _detect_antigravity_installed(home: Path) -> bool:
    if _find_agy_exe(home) or (home / ".gemini").is_dir():
        return True
    if os.name == "nt":
        local_app = Path(os.environ.get("LOCALAPPDATA") or (home / "AppData" / "Local"))
        roaming = Path(os.environ.get("APPDATA") or (home / "AppData" / "Roaming"))
        for d in (local_app / "Programs" / "Antigravity", roaming / "Antigravity"):
            if d.is_dir():
                return True
    return False


def _read_json_version(path: Path) -> str:
    if not path.is_file():
        return ""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        return str(data.get("version") or "").strip() if isinstance(data, dict) else ""
    except Exception:  # noqa: BLE001
        return ""


def _bilingual_plugin_error(
    kind: str,
    zh: str,
    en: str,
    *,
    target: str = "",
    hint_zh: str = "",
    hint_en: str = "",
    base: Path | None = None,
) -> dict[str, Any]:
    root_s = str(base or ROOT)
    ai_prompt = (
        f"请帮我诊断并完成 Novabot 插件「{kind}」的安装与自动连接。\n"
        f"- Novabot 目录：{root_s}\n"
        f"- 目标路径：{target or '自动探测'}\n"
        f"- 自动安装报错（中文）：{zh}\n"
        f"- Auto-install error (EN): {en}\n"
        "请先检查对应客户端/运行时目录与文件占用情况，修复问题后运行 Novabot 插件安装并验证连通性。"
    )
    full_msg = f"【中文】{zh}" + (f"\n建议：{hint_zh}" if hint_zh else "") + f"\n\n[English] {en}" + (f"\nSuggestion: {hint_en}" if hint_en else "")
    return {
        "ok": False,
        "plugin": kind,
        "error": full_msg,
        "error_zh": zh,
        "error_en": en,
        "hint_zh": hint_zh,
        "hint_en": hint_en,
        "target": target,
        "ai_fallback_prompt": ai_prompt,
    }


def inspect_base_plugins(*, root: Path | None = None, home: Path | None = None) -> dict[str, Any]:
    """检测 DSH、反重力 (Antigravity)、TRAE 三套底座插件的就绪状态与版本差异。"""
    base = Path(root or ROOT).resolve()
    user_home = Path(home or Path.home()).resolve()

    # 1. DSH 插件
    dsh_src = base / "dsh-plugin" / "novabot"
    dsh_profile = _find_dsh_profile(user_home)
    dsh_installed = _dsh_bundle_installed(dsh_profile, "dsh-novabot")
    dsh_runtime_found = dsh_profile is not None or (user_home / ".dsh").is_dir()
    dsh_src_ver = _read_json_version(dsh_src / "package.json")
    dsh_inst_ver = _read_json_version(dsh_profile / "node_modules" / "dsh-novabot" / "package.json") if dsh_profile else ""
    dsh_needs_update = bool(dsh_installed and dsh_src_ver and dsh_inst_ver and dsh_src_ver != dsh_inst_ver)

    # 2. 反重力 (Antigravity) 插件
    agy_src = base / "antigravity-plugin" / "novabot"
    agy_dst = user_home / ".gemini" / "config" / "plugins" / "novabot"
    agy_installed = (
        (agy_dst / "plugin.json").is_file()
        and (agy_dst / "mcp_config.json").is_file()
        and (agy_dst / "mcp_server.py").is_file()
    )
    agy_cli = _detect_antigravity_installed(user_home)
    agy_src_ver = _read_json_version(agy_src / "plugin.json")
    agy_inst_ver = _read_json_version(agy_dst / "plugin.json")
    agy_needs_update = bool(agy_installed and agy_src_ver and agy_inst_ver and agy_src_ver != agy_inst_ver)

    # 3. TRAE 插件（桥接 + 网关 + 可选 DSH 启动器）
    trae_src = base / "trae-plugin"
    trae_bridge_ok = (trae_src / "novabot-trae-bridge" / "index.js").is_file()
    trae_gw_cfg = (trae_src / "trae-gateway" / "config.json").is_file()
    trae_cred = (
        (trae_src / "trae-gateway" / "trae-credential.json").is_file()
        or (trae_src / "trae-gateway" / "auth.traecode.json").is_file()
    )
    trae_launcher_installed = _dsh_bundle_installed(dsh_profile, "novabot-trae-launcher")
    node_exe = _find_node_exe(user_home)
    trae_installed = bool(trae_bridge_ok and trae_gw_cfg and node_exe and (dsh_profile is None or trae_launcher_installed))
    trae_src_ver = _read_json_version(trae_src / "dsh-launcher" / "package.json")
    trae_inst_ver = (
        _read_json_version(dsh_profile / "node_modules" / "novabot-trae-launcher" / "package.json")
        if dsh_profile and trae_launcher_installed
        else _read_json_version(trae_src / "novabot-trae-bridge" / "package.json")
    )
    trae_needs_update = bool(
        trae_installed and dsh_profile and trae_src_ver and trae_inst_ver and trae_src_ver != trae_inst_ver
    )

    items = [
        {
            "id": "dsh",
            "name": "DSH 底座插件 (dsh-novabot)",
            "installed": dsh_installed,
            "bundled": dsh_src.is_dir(),
            "bundled_version": dsh_src_ver,
            "installed_version": dsh_inst_ver,
            "needs_update": dsh_needs_update,
            "runtime_detected": dsh_runtime_found,
            "source": str(dsh_src),
            "target": str(dsh_profile / "node_modules" / "dsh-novabot") if dsh_profile else str(user_home / ".dsh" / "profiles" / "desktop"),
            "detail": (
                f"已安装 v{dsh_inst_ver or '?'}（有新版 v{dsh_src_ver} 可一键更新）"
                if dsh_needs_update
                else (
                    f"已安装 v{dsh_inst_ver or dsh_src_ver} ({dsh_profile})"
                    if dsh_installed
                    else (
                        "已检测到 DSH，可一键安装 dsh-novabot 插件"
                        if dsh_profile
                        else "未检测到 DSH 目录 (~/.dsh/profiles/desktop)；安装并启动一次 DSH 后可一键安装"
                    )
                )
            ),
        },
        {
            "id": "antigravity",
            "name": "反重力底座插件 (Antigravity MCP + 规则)",
            "installed": agy_installed,
            "bundled": agy_src.is_dir(),
            "bundled_version": agy_src_ver,
            "installed_version": agy_inst_ver,
            "needs_update": agy_needs_update,
            "runtime_detected": agy_cli,
            "source": str(agy_src),
            "target": str(agy_dst),
            "detail": (
                f"已安装 v{agy_inst_ver or '?'}（有新版 v{agy_src_ver} 可一键更新）"
                if agy_needs_update
                else (
                    f"已安装 v{agy_inst_ver or agy_src_ver} ({agy_dst})"
                    if agy_installed
                    else (
                        "已检测到反重力环境，可一键安装到 ~/.gemini/config/plugins/novabot"
                        if agy_cli
                        else "未检测到反重力客户端（未找到 agy 或 ~/.gemini 目录）；安装并登录一次后可一键安装"
                    )
                )
            ),
        },
        {
            "id": "trae",
            "name": "TRAE 桥接与网关插件 (trae-plugin)",
            "installed": trae_installed,
            "bundled": trae_src.is_dir(),
            "bundled_version": trae_src_ver,
            "installed_version": trae_inst_ver,
            "needs_update": trae_needs_update,
            "runtime_detected": bool(node_exe),
            "logged_in": trae_cred,
            "source": str(trae_src),
            "target": str(trae_src / "trae-gateway" / "config.json"),
            "detail": (
                f"已安装 v{trae_inst_ver or '?'}（有新版 v{trae_src_ver} 可一键更新）"
                if trae_needs_update
                else (
                    (f"已就绪 v{trae_inst_ver or trae_src_ver}" + ("（已登录 TRAE）" if trae_cred else "（首次使用需运行 trae-plugin/start-trae.ps1 完成登录）"))
                    if trae_installed
                    else (
                        "尚未初始化 TRAE 插件配置" + ("（缺少 Node.js 20+）" if not node_exe else "（可一键初始化配置并关联 DSH 启动器）")
                    )
                )
            ),
        },
    ]
    return {
        "items": items,
        "by_id": {it["id"]: it for it in items},
    }


def install_base_plugin(
    kind: str,
    *,
    endpoint: str = "http://127.0.0.1:19100",
    platform_token: str = "",
    root: Path | None = None,
    home: Path | None = None,
) -> dict[str, Any]:
    """一键安装 DSH / 反重力 (Antigravity) / TRAE 插件（严格白名单、幂等、全异常兜底且安装后自检）。"""
    k = str(kind or "").strip().lower()
    base = Path(root or ROOT).resolve()
    user_home = Path(home or Path.home()).resolve()
    ep = (endpoint or "http://127.0.0.1:19100").strip().rstrip("/")

    try:
        if k == "antigravity":
            src = base / "antigravity-plugin" / "novabot"
            if not src.is_dir():
                return _bilingual_plugin_error(
                    "antigravity",
                    f"找不到反重力插件源码目录：{src}",
                    f"Antigravity plugin source directory not found: {src}",
                    target=str(src),
                    hint_zh="请确认发布的 Novabot 目录完整，或重新解压发布包。",
                    hint_en="Verify the Novabot package is intact or re-extract the release archive.",
                    base=base,
                )
            gemini_root = user_home / ".gemini"
            if not _detect_antigravity_installed(user_home):
                return _bilingual_plugin_error(
                    "antigravity",
                    f"未检测到本机已安装反重力（Antigravity）客户端（未找到 agy 命令或 {gemini_root} 目录）。",
                    f"Antigravity client/CLI not detected (missing 'agy' executable and {gemini_root}).",
                    target=str(gemini_root),
                    hint_zh="请先安装并登录一次 Antigravity 客户端后重试；或改用 DSH / OpenAI API 底座，或点击「交给 AI 自动安装」。",
                    hint_en="Install and sign in to Antigravity once, then retry; or switch to DSH / OpenAI API, or use AI Auto-Install.",
                    base=base,
                )
            dst = gemini_root / "config" / "plugins" / "novabot"
            (dst / "rules").mkdir(parents=True, exist_ok=True)

            def _write_if_changed(target_file: Path, content: bytes) -> None:
                if target_file.is_file():
                    with contextlib.suppress(Exception):
                        if target_file.read_bytes() == content:
                            return
                target_file.write_bytes(content)

            for fname in ("plugin.json", "README.md", "mcp_server.py"):
                if (src / fname).is_file():
                    _write_if_changed(dst / fname, (src / fname).read_bytes())

            venv_py = base / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
            py_cmd = str(venv_py if venv_py.is_file() else Path(sys.executable))
            # 保留旧 mcp_config.json 中已填写的 NOVABOT_PLATFORM_TOKEN，避免启动同步覆盖丢令牌
            mcp_env: dict[str, str] = {"NOVABOT_ENDPOINT": ep}
            old_mcp = dst / "mcp_config.json"
            if old_mcp.is_file():
                with contextlib.suppress(Exception):
                    old_obj = json.loads(old_mcp.read_text(encoding="utf-8-sig"))
                    old_env = ((old_obj.get("mcpServers") or {}).get("novabot") or {}).get("env") or {}
                    if isinstance(old_env, dict):
                        for ek, ev in old_env.items():
                            if ek != "NOVABOT_ENDPOINT" and str(ev or "").strip():
                                mcp_env[str(ek)] = str(ev).strip()
            if str(platform_token or "").strip():
                mcp_env["NOVABOT_PLATFORM_TOKEN"] = str(platform_token).strip()
            mcp_cfg = {
                "mcpServers": {
                    "novabot": {
                        "command": py_cmd,
                        "args": [str(dst / "mcp_server.py")],
                        "env": mcp_env,
                    }
                }
            }
            _write_if_changed(
                dst / "mcp_config.json",
                (json.dumps(mcp_cfg, ensure_ascii=False, indent=2) + "\n").encode("utf-8"),
            )

            rules_src = src / "rules" / "AGENTS.md"
            if rules_src.is_file():
                rules_txt = rules_src.read_text(encoding="utf-8").replace("<NOVABOT_ROOT>", str(base))
                _write_if_changed(dst / "rules" / "AGENTS.md", rules_txt.encode("utf-8"))

            # 安装后完整性自检
            for req_f in ("plugin.json", "mcp_config.json", "mcp_server.py"):
                if not (dst / req_f).is_file():
                    return {"ok": False, "error": f"反重力插件写入不完整，缺少 {dst / req_f}"}

            return {
                "ok": True,
                "plugin": "antigravity",
                "target": str(dst),
                "agy_command": _find_agy_exe(user_home),
                "restart_required": True,
                "message": f"反重力插件已安装至 {dst}（包含 7 个 Novabot MCP 工具，含视频直看与资源分发）",
            }

        if k == "dsh":
            src = base / "dsh-plugin" / "novabot"
            if not src.is_dir():
                return _bilingual_plugin_error(
                    "dsh",
                    f"找不到 DSH 插件源码目录：{src}",
                    f"DSH plugin source directory not found: {src}",
                    target=str(src),
                    base=base,
                )
            profile = _find_dsh_profile(user_home)
            if profile is None:
                return _bilingual_plugin_error(
                    "dsh",
                    f"未检测到本机 DSH 目录（{user_home / '.dsh' / 'profiles' / 'desktop'}）。",
                    f"DSH profile directory not found at {user_home / '.dsh' / 'profiles' / 'desktop'}.",
                    target=str(user_home / ".dsh" / "profiles" / "desktop"),
                    hint_zh="请先安装并启动一次 DSH 客户端后再点一键安装；也可使用「交给 AI 自动安装」排查自定义 DSH 目录。",
                    hint_en="Install and launch DSH once, then retry; or click 'Fix with AI' if DSH is installed in a custom path.",
                    base=base,
                )
            cfg_file = src / "config.json"
            cfg_data: dict[str, Any] = {}
            # 覆盖升级时保留旧插件目录里用户已填过的令牌，不丢失鉴权配置
            old_cfg_file = profile / "node_modules" / "dsh-novabot" / "config.json"
            if old_cfg_file.is_file():
                with contextlib.suppress(Exception):
                    old_cfg = json.loads(old_cfg_file.read_text(encoding="utf-8-sig"))
                    if isinstance(old_cfg, dict):
                        for tk in ("platformToken", "token"):
                            if str(old_cfg.get(tk) or "").strip():
                                cfg_data[tk] = old_cfg[tk]
            if cfg_file.is_file():
                with contextlib.suppress(Exception):
                    cur_cfg = json.loads(cfg_file.read_text(encoding="utf-8-sig"))
                    if isinstance(cur_cfg, dict):
                        for k2, v2 in cur_cfg.items():
                            if k2 not in cfg_data or not str(cfg_data.get(k2) or "").strip():
                                cfg_data[k2] = v2
            changed_cfg = False
            desired_ws = (base / "workspaces").as_posix()
            cur_ws = str(cfg_data.get("workspaceRoot") or "").strip()
            if not cur_ws or not Path(cur_ws).parent.exists() or Path(cur_ws).resolve() != (base / "workspaces").resolve():
                cfg_data["workspaceRoot"] = desired_ws
                changed_cfg = True
            if str(platform_token or "").strip() and not str(cfg_data.get("platformToken") or "").strip():
                cfg_data["platformToken"] = str(platform_token).strip()
                changed_cfg = True
            if ep and str(cfg_data.get("endpoint") or "").strip().rstrip("/") != ep:
                cfg_data["endpoint"] = ep
                changed_cfg = True
            if changed_cfg or not cfg_file.is_file():
                cfg_file.write_text(json.dumps(cfg_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            _, mode = _register_dsh_bundle(profile, "dsh-novabot", src)
            return {
                "ok": True,
                "plugin": "dsh",
                "mode": mode,
                "target": str(profile / "node_modules" / "dsh-novabot"),
                "restart_required": True,
                "message": f"DSH 插件 dsh-novabot 已安装（方式：{mode}，已指向 {ep}），请重启一次 DSH 即可生效。",
            }

        if k == "trae":
            src = base / "trae-plugin"
            if not src.is_dir():
                return _bilingual_plugin_error(
                    "trae",
                    f"找不到 TRAE 插件目录：{src}",
                    f"TRAE plugin directory not found: {src}",
                    target=str(src),
                    base=base,
                )
            node_exe = _find_node_exe(user_home)
            if not node_exe:
                return _bilingual_plugin_error(
                    "trae",
                    "未检测到本机 Node.js（TRAE 桥接与网关需要 Node.js 20+，或已安装 DSH 内置 Node）。",
                    "Node.js 20+ runtime not found (required by trae-gateway and novabot-trae-bridge).",
                    hint_zh="请先安装 Node.js 20+（https://nodejs.org），或点击「交给 AI 自动安装」协助配置。",
                    hint_en="Install Node.js 20+ from https://nodejs.org and retry, or use AI Auto-Install.",
                    base=base,
                )

            # 1. 初始化或自动修复 trae-gateway/config.json（默认走 9231 端口 + traecode / traework）
            gw_dir = src / "trae-gateway"
            gw_cfg = gw_dir / "config.json"
            gw_data: dict[str, Any] = {}
            created_cfg = False
            repaired_cfg = False
            if gw_cfg.is_file():
                with contextlib.suppress(Exception):
                    parsed = json.loads(gw_cfg.read_text(encoding="utf-8-sig"))
                    if isinstance(parsed, dict):
                        gw_data = parsed
            # 检测是否来自旧版错误模板（port=8788 / defaultSite=cn-cli / 中文占位 apiKey）
            old_broken_template = (
                bool(gw_data)
                and int(gw_data.get("port") or 0) == 8788
                and str(gw_data.get("defaultSite") or "").strip() == "cn-cli"
                and (
                    not str(gw_data.get("apiKey") or "").strip()
                    or "请填你自己的" in str(gw_data.get("apiKey") or "")
                )
            )
            if not gw_data or old_broken_template:
                gw_data = _default_trae_gateway_config()
                gw_cfg.write_text(json.dumps(gw_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                if old_broken_template:
                    repaired_cfg = True
                else:
                    created_cfg = True
            gw_port = int(gw_data.get("port") or 9231)
            gw_api_key = str(gw_data.get("apiKey") or "novabot-trae-gateway").strip() or "novabot-trae-gateway"
            gw_base_url = f"http://127.0.0.1:{gw_port}/v1"

            # 2. 同步 novabot-trae-bridge/config.json，保证桥接(9230)精准转发到 trae-gateway(9231) 且密钥一致
            br_dir = src / "novabot-trae-bridge"
            br_cfg_path = br_dir / "config.json"
            br_data: dict[str, Any] = {}
            if br_cfg_path.is_file():
                with contextlib.suppress(Exception):
                    parsed_br = json.loads(br_cfg_path.read_text(encoding="utf-8-sig"))
                    if isinstance(parsed_br, dict):
                        br_data = parsed_br
            br_listen = str(br_data.get("listen") or "127.0.0.1:9230").strip() or "127.0.0.1:9230"
            br_port = 9230
            if ":" in br_listen:
                with contextlib.suppress(ValueError):
                    br_port = int(br_listen.rsplit(":", 1)[1])
            br_data["listen"] = br_listen
            if not str(br_data.get("apiKey") or "").strip():
                br_data["apiKey"] = "novabot-trae-local"
            br_data["upstreamBaseUrl"] = gw_base_url
            br_data["upstreamApiKey"] = gw_api_key
            if not str(br_data.get("model") or "").strip() or br_data.get("model") == "auto":
                br_data["model"] = "traecode/DeepSeek-V4-Pro"
            if br_dir.is_dir():
                br_cfg_path.write_text(json.dumps(br_data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

            # 3. 注册 DSH 自动启动器 + 将 Trae Gateway(9231) 全部模型写入 DSH 提供商配置
            dsh_linked = False
            dsh_provider_wired = False
            dsh_warn = ""
            profile = _find_dsh_profile(user_home)
            launcher_src = src / "dsh-launcher"
            if profile is not None and launcher_src.is_dir():
                try:
                    # 写入真实 traeRoot、nodePath、端口与网关密钥，避免新设备找不到 Node 或 DSH 连网关 401
                    (launcher_src / "config.json").write_text(
                        json.dumps(
                            {
                                "traeRoot": str(src),
                                "nodePath": node_exe,
                                "gatewayPort": gw_port,
                                "bridgePort": br_port,
                                "gatewayApiKey": gw_api_key,
                            },
                            ensure_ascii=False,
                            indent=2,
                        )
                        + "\n",
                        encoding="utf-8",
                    )
                    _register_dsh_bundle(profile, "novabot-trae-launcher", launcher_src)
                    dsh_linked = True
                    dsh_provider_wired = _ensure_dsh_trae_provider(profile, base_url=gw_base_url)
                except Exception as e:  # noqa: BLE001
                    dsh_warn = f"注册 DSH 启动器/模型源失败（可先关闭 DSH 后重试）：{e}"
            notes = []
            if repaired_cfg:
                notes.append(f"已自动修复旧模板 trae-gateway/config.json 为 Trae Gateway（端口 {gw_port}，启用 traecode / traework）")
            elif created_cfg:
                notes.append(f"已生成 trae-gateway/config.json（端口 {gw_port}，启用 traecode / traework）")
            notes.append(f"已对齐 novabot-trae-bridge（{br_port} → {gw_base_url}）")
            if dsh_linked:
                notes.append("已向 DSH 注册 novabot-trae-launcher 启动器")
            if dsh_provider_wired:
                notes.append(f"已将 Trae Gateway ({gw_base_url}) 与 31 个模型接入 DSH 模型列表")
            if dsh_warn:
                notes.append(dsh_warn)
            notes.append(f"重启 DSH（或运行 trae-plugin/start-trae.ps1）后访问 http://127.0.0.1:{gw_port}/console 完成 TRAE 登录即可使用")
            return {
                "ok": True,
                "plugin": "trae",
                "target": str(src),
                "dsh_linked": dsh_linked,
                "dsh_provider_wired": dsh_provider_wired,
                "gateway_port": gw_port,
                "bridge_port": br_port,
                "has_node": True,
                "restart_required": dsh_linked,
                "message": "TRAE 插件初始化完成：" + "；".join(notes),
            }

        return {"ok": False, "error": f"不支持的插件类型：{kind}（仅支持 dsh / antigravity / trae）"}
    except PermissionError as e:
        return _bilingual_plugin_error(
            k,
            f"文件被占用或权限不足：{e}",
            f"Permission denied or file locked while installing '{k}': {e}",
            hint_zh="请先关闭正在运行的 DSH / Antigravity 客户端后重试，或点击「交给 AI 自动安装」处理文件占用。",
            hint_en="Close running DSH / Antigravity processes and retry, or use AI Auto-Install to resolve locks.",
            base=base,
        )
    except Exception as e:  # noqa: BLE001
        return _bilingual_plugin_error(
            k,
            f"安装 {k} 插件失败：{e}",
            f"Unexpected error installing plugin '{k}': {type(e).__name__}: {e}",
            hint_zh="可复制上方双语报错信息，或点击「交给 AI 自动安装」让模型自动排查修复。",
            hint_en="Copy the bilingual error above or click 'Fix with AI' for automated troubleshooting.",
            base=base,
        )


def _dsh_has_bundle_entry(profile: Path | None, pkg_name: str) -> bool:
    """检查 DSH 是否曾经安装过该插件（含悬空/失效联接或 package.json 中的历史注册）。"""
    if profile is None:
        return False
    mod_dir = profile / "node_modules" / pkg_name
    if os.path.lexists(str(mod_dir)) or _is_win_reparse_point(mod_dir):
        return True
    pkg_json = profile / "package.json"
    if pkg_json.is_file():
        with contextlib.suppress(Exception):
            data = json.loads(pkg_json.read_text(encoding="utf-8-sig"))
            deps = data.get("dependencies") or {}
            bundles = ((data.get("dsh") or {}).get("profile") or {}).get("bundles") or []
            return (pkg_name in deps) or (pkg_name in bundles)
    return False


def sync_installed_plugins(
    *,
    endpoint: str = "http://127.0.0.1:19100",
    platform_token: str = "",
    root: Path | None = None,
    home: Path | None = None,
) -> dict[str, Any]:
    """启动或升级时自动覆盖替换本机已安装的旧版/失效底座插件，不擅自安装用户从未装过的插件。"""
    base = Path(root or ROOT).resolve()
    user_home = Path(home or Path.home()).resolve()
    profile = _find_dsh_profile(user_home)
    updated: dict[str, Any] = {}

    # 1. DSH 插件（曾安装过或存在悬空联接 → 自动覆盖更新到当前版本目录）
    if _dsh_has_bundle_entry(profile, "dsh-novabot") and (base / "dsh-plugin" / "novabot").is_dir():
        updated["dsh"] = install_base_plugin(
            "dsh", endpoint=endpoint, platform_token=platform_token, root=base, home=user_home
        )

    # 2. 反重力插件（~/.gemini/config/plugins/novabot 已存在 → 自动覆盖更新脚本、路径与规则）
    agy_dst = user_home / ".gemini" / "config" / "plugins" / "novabot"
    if (os.path.lexists(str(agy_dst)) or agy_dst.is_dir()) and (base / "antigravity-plugin" / "novabot").is_dir():
        updated["antigravity"] = install_base_plugin(
            "antigravity", endpoint=endpoint, platform_token=platform_token, root=base, home=user_home
        )

    # 3. TRAE DSH 启动器（曾注册过 novabot-trae-launcher → 自动覆盖更新防 DSH 崩溃）
    if _dsh_has_bundle_entry(profile, "novabot-trae-launcher") and (base / "trae-plugin").is_dir():
        updated["trae"] = install_base_plugin(
            "trae", endpoint=endpoint, platform_token=platform_token, root=base, home=user_home
        )

    return {"ok": True, "updated": updated}


def auto_setup_plugins(
    *,
    endpoint: str = "http://127.0.0.1:19100",
    platform_token: str = "",
    root: Path | None = None,
    home: Path | None = None,
) -> dict[str, Any]:
    """一键扫描本机已安装的底座客户端（Antigravity / DSH / TRAE），自动安装并对接全部可用插件。"""
    base = Path(root or ROOT).resolve()
    user_home = Path(home or Path.home()).resolve()
    status = inspect_base_plugins(root=base, home=user_home)
    installed: list[str] = []
    skipped: list[str] = []
    errors: dict[str, str] = {}
    results: dict[str, Any] = {}

    for item in status.get("items") or []:
        pid = str(item.get("id") or "")
        if not pid or not item.get("bundled"):
            continue
        if not item.get("runtime_detected"):
            skipped.append(pid)
            continue
        res = install_base_plugin(
            pid, endpoint=endpoint, platform_token=platform_token, root=base, home=user_home
        )
        results[pid] = res
        if res.get("ok"):
            installed.append(pid)
        else:
            errors[pid] = str(res.get("error") or "安装失败")

    refreshed = inspect_base_plugins(root=base, home=user_home)
    return {
        "ok": bool(installed) or not errors,
        "installed": installed,
        "skipped": skipped,
        "errors": errors,
        "results": results,
        "agy_command": _find_agy_exe(user_home),
        "plugins": refreshed,
    }
