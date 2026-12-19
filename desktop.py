"""Novabot 桌面端：WebView2 窗口 + 同进程组后端。

窗口关闭时先确认；确认后杀掉后端进程组，不再留 pythonw/uvicorn。
"""

from __future__ import annotations

import contextlib
import ctypes
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

ICON = ROOT / "assets" / "novabot.ico"
BACKEND_PY = ROOT / ".venv" / "Scripts" / "pythonw.exe"


try:
    import webview  # noqa: E402
except ImportError:
    webview = None  # type: ignore[assignment]

from scripts._procutil import kill_tree  # noqa: E402


def _message(text: str) -> None:
    try:
        ctypes.windll.user32.MessageBoxW(0, text, "Novabot", 0x10)
    except Exception:  # noqa: BLE001
        print(text)


def _port() -> int:
    try:
        from app import config

        return int(config.get().server.port or 19100)
    except Exception:  # noqa: BLE001
        return 19100


def _health(port: int, timeout: float = 40.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1) as r:
                if r.status == 200:
                    return True
        except Exception:  # noqa: BLE001
            pass
        time.sleep(0.25)
    return False


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("127.0.0.1", int(port)))
            return True
        except OSError:
            return False


def _next_free_port(start: int) -> int:
    for port in range(int(start), int(start) + 100):
        if _port_free(port):
            return port
    return 0


def _norm_path(p: str) -> str:
    try:
        return os.path.normcase(str(Path(p).resolve()))
    except Exception:  # noqa: BLE001
        return os.path.normcase(str(p or "").strip())


def _health_info(port: int) -> dict | None:
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/healthz", timeout=1) as r:
            if r.status != 200:
                return None
            data = json.loads(r.read().decode("utf-8"))
            return data if isinstance(data, dict) else {"ok": True}
    except Exception:  # noqa: BLE001
        return None


def _same_instance_running(port: int) -> bool:
    """只有确认端口上运行的是同一个 Novabot 目录才复用，绝不串连到别的版本/目录。"""
    info = _health_info(port)
    if not info:
        return False
    remote_root = str(info.get("root") or "").strip()
    if not remote_root:
        return False
    return _norm_path(remote_root) == _norm_path(str(ROOT))


def _already_running(port: int) -> bool:
    return _same_instance_running(port)


class _JobObject:
    """Windows 内核级作业对象：仅绑定 Novabot 自身的后端子进程树。

    外部独立运行的 DSH、Antigravity IDE 等不在该 Job 内，绝不会受影响；
    开启 BREAKAWAY_OK 允许外部连接插件脱离作业独立运行。
    """

    def __init__(self) -> None:
        self.handle = None
        if os.name != "nt":
            return
        try:
            k32 = ctypes.windll.kernel32
            k32.CreateJobObjectW.restype = ctypes.c_void_p
            h = k32.CreateJobObjectW(None, None)
            if not h:
                return

            class BasicLimit(ctypes.Structure):
                _fields_ = [
                    ("PerProcessUserTimeLimit", ctypes.c_int64),
                    ("PerJobUserTimeLimit", ctypes.c_int64),
                    ("LimitFlags", ctypes.c_uint32),
                    ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t),
                    ("ActiveProcessLimit", ctypes.c_uint32),
                    ("Affinity", ctypes.c_size_t),
                    ("PriorityClass", ctypes.c_uint32),
                    ("SchedulingClass", ctypes.c_uint32),
                ]

            class IoCounters(ctypes.Structure):
                _fields_ = [("data", ctypes.c_uint64 * 6)]

            class ExtendedLimit(ctypes.Structure):
                _fields_ = [
                    ("BasicLimitInformation", BasicLimit),
                    ("IoInfo", IoCounters),
                    ("ProcessMemoryLimit", ctypes.c_size_t),
                    ("JobMemoryLimit", ctypes.c_size_t),
                    ("PeakProcessMemoryUsed", ctypes.c_size_t),
                    ("PeakJobMemoryUsed", ctypes.c_size_t),
                ]

            info = ExtendedLimit()
            # 0x2000 = KILL_ON_JOB_CLOSE, 0x0800 = BREAKAWAY_OK
            info.BasicLimitInformation.LimitFlags = 0x2000 | 0x0800
            if k32.SetInformationJobObject(
                ctypes.c_void_p(h), 9, ctypes.byref(info), ctypes.sizeof(info)
            ):
                self.handle = h
            else:
                k32.CloseHandle(ctypes.c_void_p(h))
        except Exception:  # noqa: BLE001
            self.handle = None

    def assign(self, pid: int) -> None:
        if not self.handle or not pid or os.name != "nt":
            return
        try:
            k32 = ctypes.windll.kernel32
            k32.OpenProcess.restype = ctypes.c_void_p
            # PROCESS_SET_QUOTA (0x0100) | PROCESS_TERMINATE (0x0001)
            ph = k32.OpenProcess(0x0101, False, int(pid))
            if ph:
                try:
                    k32.AssignProcessToJobObject(ctypes.c_void_p(self.handle), ctypes.c_void_p(ph))
                finally:
                    k32.CloseHandle(ctypes.c_void_p(ph))
        except Exception:  # noqa: BLE001
            pass

    def close(self) -> None:
        if self.handle and os.name == "nt":
            h, self.handle = self.handle, None
            with contextlib.suppress(Exception):
                ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(h))


def _rotate_log(path: Path, max_bytes: int = 10 * 1024 * 1024) -> None:
    try:
        if path.is_file() and path.stat().st_size > max_bytes:
            bak = path.with_suffix(path.suffix + ".1")
            bak.unlink(missing_ok=True)
            path.replace(bak)
    except Exception:  # noqa: BLE001
        pass


def _find_edge_or_chrome() -> str:
    """查找系统内置 Edge 或 Chrome，用于 pywebview 不可用时的独立应用窗口兜底。"""
    candidates = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    ]
    for c in candidates:
        if Path(c).is_file():
            return c
    return ""


def _set_app_user_model_id(app_id: str = "Novabot.Desktop") -> None:
    """为 Windows 任务栏设置独立 AppUserModelID，避免新设备归类到通用 pythonw 图标。"""
    if os.name != "nt":
        return
    with contextlib.suppress(Exception):
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(app_id)


def _apply_win32_icon_to_windows(
    ico_path: Path,
    *,
    pid: int | None = None,
    title_prefix: str = "Novabot",
    timeout: float = 10.0,
) -> None:
    """强制为窗口句柄写入 WM_SETICON（大小图标），修复新设备任务栏与标题栏图标缺失。"""
    if os.name != "nt" or not ico_path.is_file():
        return
    try:
        from ctypes import wintypes

        u32 = ctypes.windll.user32
        u32.LoadImageW.restype = ctypes.c_void_p
        u32.LoadImageW.argtypes = [
            ctypes.c_void_p,
            wintypes.LPCWSTR,
            wintypes.UINT,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        # IMAGE_ICON = 1, LR_LOADFROMFILE = 0x10
        h_big = u32.LoadImageW(None, str(ico_path), 1, 48, 48, 0x10)
        h_small = u32.LoadImageW(None, str(ico_path), 1, 16, 16, 0x10)
        if not h_big and not h_small:
            return

        wm_seticon = 0x0080
        enum_proc_t = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def apply_once() -> bool:
            matched = False

            def _cb(hwnd, _lparam):
                nonlocal matched
                if not u32.IsWindowVisible(hwnd):
                    return True
                win_pid = wintypes.DWORD(0)
                u32.GetWindowThreadProcessId(hwnd, ctypes.byref(win_pid))
                if pid is not None and int(win_pid.value) != int(pid):
                    return True
                buf = ctypes.create_unicode_buffer(256)
                u32.GetWindowTextW(hwnd, buf, 256)
                title = buf.value or ""
                if title_prefix and not title.startswith(title_prefix):
                    return True
                if h_small:
                    u32.SendMessageW(hwnd, wm_seticon, 0, ctypes.c_void_p(h_small))
                if h_big:
                    u32.SendMessageW(hwnd, wm_seticon, 1, ctypes.c_void_p(h_big))
                matched = True
                return True

            u32.EnumWindows(enum_proc_t(_cb), 0)
            return matched

        deadline = time.monotonic() + max(0.5, timeout)
        while time.monotonic() < deadline:
            if apply_once():
                # 首次命中后再补刷一次，防止 WebView2 / Edge 初始化覆盖图标
                time.sleep(0.5)
                apply_once()
                return
            time.sleep(0.2)
    except Exception:  # noqa: BLE001
        pass


def _open_app_window_and_wait(url: str, data_dir: Path, backend_proc: subprocess.Popen | None = None) -> bool:
    """用 Edge/Chrome --app 模式打开独立桌面窗口并等待窗口关闭。"""
    exe = _find_edge_or_chrome()
    if not exe:
        return False
    profile = data_dir / "app-window"
    profile.mkdir(parents=True, exist_ok=True)
    started = time.monotonic()
    proc = subprocess.Popen(
        [
            exe,
            f"--app={url}",
            f"--user-data-dir={profile}",
            "--window-size=1280,860",
            "--new-window",
            "--no-first-run",
            "--no-default-browser-check",
        ],
        cwd=str(ROOT),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    if ICON.is_file():
        threading.Thread(
            target=_apply_win32_icon_to_windows,
            kwargs={"ico_path": ICON, "pid": None, "title_prefix": "Novabot", "timeout": 12.0},
            daemon=True,
        ).start()
    with contextlib.suppress(KeyboardInterrupt):
        proc.wait()
    # Edge/Chrome 若把窗口转交给已有浏览器进程，launcher 子进程会在 1~2 秒内立即返回；
    # 此时不能立刻杀掉后端，改为保持后端运行直至用户从面板点关闭或进程退出。
    if time.monotonic() - started < 3.0 and backend_proc is not None and backend_proc.poll() is None:
        with contextlib.suppress(KeyboardInterrupt):
            backend_proc.wait()
    return True


def _open_fallback_ui(url: str, backend_proc: subprocess.Popen | None, *, smoke: bool) -> int:
    if smoke:
        return 1
    if _open_app_window_and_wait(url, ROOT / "data", backend_proc):
        return 0
    webbrowser.open(url)
    if backend_proc is not None:
        with contextlib.suppress(KeyboardInterrupt):
            backend_proc.wait()
    return 0


class Desktop:
    def __init__(self) -> None:
        self.port = _port()
        self.proc: subprocess.Popen | None = None
        self.job = _JobObject()
        self._log_files: list = []
        self.window: webview.Window | None = None
        self.smoke = "--smoke" in sys.argv
        self._stopping = False

    def start_server(self) -> bool:
        if _already_running(self.port):
            _message(f"Novabot 已经在 {self.port} 端口运行。\n请先关闭旧实例，再启动桌面端。")
            return False
        logs = ROOT / "data" / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        out_path = logs / "desktop-server.out.log"
        err_path = logs / "desktop-server.err.log"
        _rotate_log(out_path)
        _rotate_log(err_path)
        out = out_path.open("ab")
        err = err_path.open("ab")
        self._log_files = [out, err]
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self.proc = subprocess.Popen(
            [str(BACKEND_PY if BACKEND_PY.is_file() else sys.executable),
             "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", str(self.port)],
            cwd=str(ROOT),
            stdin=subprocess.DEVNULL,
            stdout=out,
            stderr=err,
            creationflags=flags,
            close_fds=True,
        )
        self.job.assign(self.proc.pid)
        if not _health(self.port):
            self.stop_server()
            _message("Novabot 后端没有在 40 秒内启动。\n查看 data/logs/desktop-server.err.log。")
            return False
        return True

    def stop_server(self) -> None:
        if self._stopping:
            return
        self._stopping = True
        # 1. 先通知后端落盘用量、刷写 SQLite WAL（仅针对本实例端口）
        if self.proc is not None and self.proc.poll() is None:
            try:
                req = urllib.request.Request(
                    f"http://127.0.0.1:{self.port}/api/system/prepare_shutdown",
                    data=b"{}",
                    headers={
                        "Content-Type": "application/json",
                        "Host": f"127.0.0.1:{self.port}",
                        "Origin": f"http://127.0.0.1:{self.port}",
                    },
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=1.5):
                    pass
            except Exception:  # noqa: BLE001
                pass
            # 2. 直接杀掉 Novabot 后端整棵进程树（不单调 proc.terminate 以免漏掉内部子进程）
            with contextlib.suppress(Exception):
                kill_tree(self.proc.pid)
            with contextlib.suppress(Exception):
                self.proc.wait(timeout=4)
        # 3. 关闭内核 Job 句柄兜底清场，释放日志文件句柄
        self.job.close()
        for f in self._log_files:
            with contextlib.suppress(Exception):
                f.close()
        self._log_files.clear()

    def on_closing(self) -> bool:
        if self._stopping:
            return True
        if self.smoke:
            self.stop_server()
            return True
        if self.window is None:
            return True
        ok = self.window.create_confirmation_dialog(
            "关闭 Novabot",
            "你确定关闭 Novabot 吗？\n\n关闭后回复立即停止，后端进程会全部退出，不会残留后台。",
        )
        if not ok:
            return False
        self.stop_server()
        return True

    def watch_server(self) -> None:
        if self.proc is None:
            return
        self.proc.wait()
        # 用户已经点关闭并确认时，窗口正在由 pywebview 主循环收尾；
        # 这里再从后台线程 destroy 一次会撞上 WebView2 的关闭流程。
        if self._stopping:
            return
        self._stopping = True
        if self.window is not None:
            with contextlib.suppress(Exception):
                self.window.destroy()

    def run(self) -> int:
        default_port = self.port
        existing = _same_instance_running(self.port)
        if not existing and not _port_free(self.port):
            port = _next_free_port(self.port + 1)
            if not port:
                _message(f"端口 {self.port} 被占用，附近也没有空闲端口。")
                return 1
            self.port = port
        if not existing and not self.start_server():
            return 1
        url = f"http://127.0.0.1:{self.port}/?desktop=1&v={int(time.time())}"
        if webview is None:
            try:
                return _open_fallback_ui(f"http://127.0.0.1:{self.port}/?desktop=1", self.proc, smoke=self.smoke)
            finally:
                self.stop_server()
        title = "Novabot" if self.port == default_port else f"Novabot ({self.port})"
        self.window = webview.create_window(
            title,
            url,
            width=1280,
            height=860,
            min_size=(900, 600),
            background_color="#F6F4EF",
            text_select=True,
        )
        self.window.events.closing += self.on_closing
        if ICON.is_file():
            self.window.events.shown += lambda: _apply_win32_icon_to_windows(
                ICON, pid=os.getpid(), title_prefix="Novabot", timeout=4.0
            )
            threading.Thread(
                target=_apply_win32_icon_to_windows,
                kwargs={"ico_path": ICON, "pid": os.getpid(), "title_prefix": "Novabot", "timeout": 12.0},
                daemon=True,
            ).start()
        threading.Thread(target=self.watch_server, daemon=True).start()
        if self.smoke:
            threading.Thread(target=self._smoke_close, daemon=True).start()
        try:
            webview.start(
                gui="edgechromium",
                private_mode=False,
                storage_path=str(ROOT / "data" / "webview"),
                icon=str(ICON) if ICON.is_file() else None,
            )
        except Exception:
            log_path = ROOT / "data" / "logs" / "desktop-ui.log"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            with log_path.open("a", encoding="utf-8") as f:
                f.write(time.strftime("%Y-%m-%d %H:%M:%S") + "\n")
                import traceback
                traceback.print_exc(file=f)
            # 新设备或 Python 3.14+/3.15 下 pywebview/pythonnet 不兼容时，自动启用 Edge 独立应用窗口
            return _open_fallback_ui(f"http://127.0.0.1:{self.port}/?desktop=1", self.proc, smoke=self.smoke)
        finally:
            self.stop_server()
        return 0

    def _smoke_close(self) -> None:
        time.sleep(3)
        try:
            if self.window is not None:
                self.window.destroy()
        except Exception:  # noqa: BLE001
            pass


def main() -> int:
    if os.name != "nt":
        _message("Novabot 桌面端目前只支持 Windows。")
        return 1
    _set_app_user_model_id("Novabot.Desktop")
    return Desktop().run()


if __name__ == "__main__":
    raise SystemExit(main())
