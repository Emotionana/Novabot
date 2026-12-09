"""本机 QQ 协议端（OneBot v11）检测与本地版本切换。

QQ 协议端（SnowLuma / NapCatQQ / Lagrange / LLOneBot 等）由用户自行获取并启动；
本模块仅负责发现本机已有安装目录与本地版本切换，不执行远程自动下载。
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import os
import re
import shutil
import socket
import subprocess
import time
from pathlib import Path

log = logging.getLogger(__name__)

TOOLS = {
    "snowluma": {
        "name": "SnowLuma",
        "desc": "OneBot v11 QQ 协议端，带 WebUI（请自行安装后接入）",
        "local_prefixes": ("SnowLuma",),
    },
    "napcat": {
        "name": "NapCatQQ",
        "desc": "NapCat OneBot v11 QQ 协议端（请自行安装后接入）",
        "local_prefixes": ("NapCat",),
    },
}


class PluginDownloader:
    """本机 QQ 协议端检测与本地切换器（保留类名以兼容旧引用）。"""

    def __init__(self, db, settings):
        self.db = db
        root = Path(getattr(db, "path", ".")).parent / "plugins"
        self.root = root / "downloads"
        self.root.mkdir(parents=True, exist_ok=True)
        self.settings = settings

    def tools(self) -> list[dict]:
        out = []
        for tid, meta in TOOLS.items():
            versions = self.installed_info(tid)
            out.append({
                "id": tid,
                "name": meta["name"],
                "desc": meta["desc"],
                "installed": [x["version"] for x in versions],
                "versions": versions,
            })
        return out

    def _current_dir(self) -> Path | None:
        try:
            workdir = str(self.settings.get("gateway.backend_workdir") or "").strip()
            if workdir and Path(workdir).is_dir():
                return Path(workdir)
        except Exception:  # noqa: BLE001
            pass
        try:
            command = str(self.settings.get("gateway.backend_command") or "").strip()
        except Exception:  # noqa: BLE001
            return None
        if not command:
            return None
        for pat in (
            r'"([^"]*(?:node|snowluma|napcat[^"]*)\.(?:exe|bat|cmd|mjs))"',
            r'([A-Za-z]:\\[^"\s]+(?:node|snowluma|napcat[^"\s]*)\.(?:exe|bat|cmd|mjs))',
            r'"([^"]+\\[^"]+\.(?:exe|bat|cmd))"',
        ):
            m = re.search(pat, command, re.I)
            if m:
                p = Path(m.group(1))
                return p if p.is_dir() else p.parent
        return None

    @staticmethod
    def _looks_like_tool_dir(p: Path, tool: str) -> bool:
        if not p.is_dir():
            return False
        if tool == "snowluma":
            if (p / "index.mjs").is_file() or (p / "SnowLuma.exe").is_file() or (p / "snowluma.exe").is_file():
                return True
            pkg = p / "package.json"
            if pkg.is_file():
                with contextlib.suppress(Exception):
                    if "snowluma" in pkg.read_text(encoding="utf-8", errors="ignore").lower():
                        return True
            return False
        if tool == "napcat":
            for marker in (
                "NapCatWinBootMain.exe",
                "napcat.bat",
                "launcher.bat",
                "napcat.mjs",
                "napcat/napcat.mjs",
            ):
                if (p / marker).is_file():
                    return True
            pkg = p / "package.json"
            if pkg.is_file():
                with contextlib.suppress(Exception):
                    if "napcat" in pkg.read_text(encoding="utf-8", errors="ignore").lower():
                        return True
            return False
        return False

    @staticmethod
    def _read_tool_version(p: Path) -> str:
        m = re.search(r"(\d+\.\d+\.\d+)", p.name)
        if m:
            return m.group(1)
        pkg = p / "package.json"
        if pkg.is_file():
            with contextlib.suppress(Exception):
                ver = str((json.loads(pkg.read_text(encoding="utf-8")) or {}).get("version") or "").strip().lstrip("vV")
                if ver:
                    return ver
        return "local"

    @staticmethod
    def _version_sort_key(version: str) -> tuple[int, tuple[int, ...]]:
        m = re.search(r"(\d+)\.(\d+)\.(\d+)", str(version or ""))
        if m:
            return (1, tuple(int(g) for g in m.groups()))
        return (0, (0, 0, 0))

    @staticmethod
    def _running_tool_dirs(tool: str) -> list[Path]:
        """检查当前已启动的 SnowLuma/NapCat 进程所在目录，避免用户放在自定义盘符漏检。"""
        if os.name != "nt":
            return []
        kw = "snowluma" if tool == "snowluma" else "napcat"
        script = (
            f"$k='{kw}'; "
            "Get-CimInstance Win32_Process | Where-Object { "
            "($_.ExecutablePath -and $_.ExecutablePath.ToLower().Contains($k)) -or "
            "($_.CommandLine -and $_.CommandLine.ToLower().Contains($k)) "
            "} | ForEach-Object { "
            "if ($_.ExecutablePath) { $_.ExecutablePath }; "
            "if ($_.CommandLine) { $_.CommandLine } "
            "}"
        )
        dirs: list[Path] = []
        try:
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
            proc = subprocess.run(
                ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=flags,
                timeout=3,
            )
            for line in (proc.stdout or "").splitlines():
                for m in re.finditer(r'([A-Za-z]:\\[^"\r\n]+?' + kw + r'[^"\\\r\n]*)', line, re.I):
                    cand = Path(m.group(1).strip().rstrip("\\"))
                    if cand.is_file():
                        cand = cand.parent
                    if cand.is_dir() and cand not in dirs:
                        dirs.append(cand)
        except Exception:  # noqa: BLE001
            pass
        return dirs

    def installed_info(
        self,
        tool: str,
        *,
        extra_roots: list[Path] | None = None,
        scan_procs: bool = True,
    ) -> list[dict]:
        meta = TOOLS.get(tool) or {}
        prefixes = meta.get("local_prefixes") or ()
        current = self._current_dir()
        home = Path.home()
        app_root = Path(__file__).resolve().parent.parent

        direct_candidates: list[Path] = []
        if current is not None:
            direct_candidates.append(current)
        if scan_procs:
            direct_candidates.extend(self._running_tool_dirs(tool))

        roots: list[Path] = [
            self.root.parent,
            self.root,
            app_root,
            app_root.parent,
            Path("D:/dsh-plugins"),
            Path("C:/dsh-plugins"),
            home,
            home / "Downloads",
            home / "Desktop",
            home / "Documents",
            Path("D:/Tools"),
            Path("C:/Tools"),
        ]
        if current is not None:
            roots.insert(0, current.parent)
        if extra_roots:
            roots = [*extra_roots, *roots]

        seen: set[str] = set()
        found: list[dict] = []

        def try_add(p: Path) -> None:
            if not p.is_dir():
                return
            low_name = p.name.lower()
            if "backup" in low_name or ".bak" in low_name:
                return
            if not self._looks_like_tool_dir(p, tool):
                return
            key = str(p.resolve()).lower()
            if key in seen:
                return
            seen.add(key)
            found.append({
                "version": self._read_tool_version(p),
                "path": str(p),
                "current": bool(current and p.resolve() == current.resolve()),
                "has_bundled_node": (p / "node.exe").is_file(),
            })

        for cand in direct_candidates:
            try_add(cand)

        seen_roots: set[str] = set()
        for root in roots:
            try:
                if not root.is_dir():
                    continue
                rk = str(root.resolve()).lower()
                if rk in seen_roots:
                    continue
                seen_roots.add(rk)
                for p in root.iterdir():
                    if not p.is_dir():
                        continue
                    if not any(x.lower() in p.name.lower() for x in prefixes):
                        continue
                    try_add(p)
            except OSError:
                continue

        found.sort(key=lambda x: (1 if x.get("current") else 0, self._version_sort_key(x["version"])), reverse=True)
        return found

    def installed(self, tool: str) -> list[str]:
        return [x["version"] for x in self.installed_info(tool)]

    @staticmethod
    def _port_open(port: int) -> bool:
        try:
            with socket.create_connection(("127.0.0.1", int(port)), timeout=0.5):
                return True
        except OSError:
            return False

    def _stop_dir(self, path: Path) -> None:
        target = str(path).replace("'", "''")
        script = (
            "$p = '" + target + "'; "
            "Get-CimInstance Win32_Process | Where-Object { $_.ProcessId -ne $PID -and $_.CommandLine -and $_.CommandLine.Contains($p) } | "
            "ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }"
        )
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        subprocess.run(
            ["powershell.exe", "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", script],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=flags,
            timeout=20,
        )

    def _start_dir(self, path: Path) -> None:
        log_path = Path(getattr(self.db, "path", ".")).parent / "logs" / "backend-autostart.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        node_bin = path / "node.exe"
        node_cmd = f'"{node_bin}"' if node_bin.is_file() else (shutil.which("node") or "node")
        command = f"{node_cmd} index.mjs"
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        with log_path.open("ab") as out:
            out.write(f"\n[{time.strftime('%Y-%m-%d %H:%M:%S')}] switch: {command} (cwd={path})\n".encode())
            out.flush()
            subprocess.Popen(
                command,
                cwd=str(path),
                shell=True,
                stdin=subprocess.DEVNULL,
                stdout=out,
                stderr=subprocess.STDOUT,
                creationflags=flags,
                close_fds=True,
            )

    def _copy_state(self, old: Path | None, target: Path, stamp: str) -> None:
        for name in ("config", "data"):
            src = target / name
            if src.is_dir():
                shutil.copytree(src, target / f"{name}.switch-backup-{stamp}", dirs_exist_ok=True)
        if old and old.is_dir():
            for name in ("config", "data"):
                src = old / name
                if src.is_dir():
                    shutil.copytree(src, target / name, dirs_exist_ok=True)

    async def switch(self, tool: str, version: str) -> dict:
        if tool != "snowluma":
            return {"ok": False, "error": "目前只支持切换本机已安装的 SnowLuma 版本"}
        clean = str(version or "").strip().lstrip("vV")
        items = self.installed_info(tool)
        hit = next((x for x in items if x["version"] == clean), None)
        if not hit:
            return {"ok": False, "error": f"本机没有安装 SnowLuma v{clean}"}
        target = Path(hit["path"])
        old = self._current_dir()
        if old and old.resolve() == target.resolve():
            return {"ok": True, "version": clean, "path": str(target), "note": "当前就是这个版本"}

        stamp = time.strftime("%Y%m%d-%H%M%S")
        if old and old.is_dir():
            await asyncio.to_thread(self._stop_dir, old)
        await asyncio.to_thread(self._stop_dir, target)
        await asyncio.sleep(1.5)
        await asyncio.to_thread(self._copy_state, old, target, stamp)

        node_bin = target / "node.exe"
        node_cmd = f'"{node_bin}"' if node_bin.is_file() else (shutil.which("node") or "node")
        self.settings.set("gateway.backend_command", f"{node_cmd} index.mjs")
        self.settings.set("gateway.backend_workdir", str(target))
        await asyncio.to_thread(self._start_dir, target)

        port = int(self.settings.get("gateway.backend_check_port") or 6700)
        deadline = time.time() + 18
        started = False
        while time.time() < deadline:
            if self._port_open(port):
                started = True
                break
            await asyncio.sleep(0.8)
        if not started and old and old.is_dir():
            await asyncio.to_thread(self._stop_dir, target)
            old_node = old / "node.exe"
            old_cmd = f'"{old_node}"' if old_node.is_file() else (shutil.which("node") or "node")
            self.settings.set("gateway.backend_command", f"{old_cmd} index.mjs")
            self.settings.set("gateway.backend_workdir", str(old))
            await asyncio.to_thread(self._start_dir, old)
            return {"ok": False, "error": f"v{clean} 启动超时（端口 {port} 未监听），已回退原版本"}
        return {"ok": True, "version": clean, "path": str(target), "port": port}
