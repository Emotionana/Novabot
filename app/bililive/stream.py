"""独立直播：用 ffmpeg 把「静态画面 + AudioBus」推到 RTMP。

推流码不自动抓（一键开播接口不对个人开放），由用户在直播姬/开播页复制。
音频走管道：Python 每 20ms 写一帧，没话说就写静音，保证流不断。
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import shutil
import time
from pathlib import Path

log = logging.getLogger(__name__)

FRAME_MS = 20
FONT_CANDIDATES = (
    "C:/Windows/Fonts/msyh.ttc",
    "C:/Windows/Fonts/simhei.ttf",
    "C:/Windows/Fonts/arial.ttf",
)
RESTART_DELAYS = (2, 5, 15)
MAX_RESTARTS = len(RESTART_DELAYS)


def find_ffmpeg() -> str:
    """依次找：环境变量、PATH、imageio-ffmpeg 自带。"""
    env = str(os.environ.get("NOVABOT_FFMPEG") or "").strip()
    if env and Path(env).is_file():
        return env
    found = shutil.which("ffmpeg")
    if found:
        return found
    try:
        import imageio_ffmpeg

        path = imageio_ffmpeg.get_ffmpeg_exe()
        if path and Path(path).is_file():
            return path
    except Exception:  # noqa: BLE001
        pass
    return ""


def find_font() -> str:
    for path in FONT_CANDIDATES:
        if Path(path).is_file():
            return path
    return ""


def push_url(url: str, key: str = "") -> str:
    """拼推流地址。地址里已经有 key 就不再追加。"""
    url = str(url or "").strip()
    key = str(key or "").strip()
    if not url:
        return ""
    if not key or "key=" in url:
        return url
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}key={key}"


def _escape_filter_path(path: str) -> str:
    """ffmpeg filter 里的 Windows 路径：冒号要转义，反斜杠换正斜杠。"""
    return str(path).replace("\\", "/").replace(":", "\\:")


def build_command(ffmpeg: str, url: str, cfg, *, background: str = "",
                  subtitle_file: str = "", duration: float = 0) -> list[str]:
    width, height = int(cfg.stream_width), int(cfg.stream_height)
    fps, bitrate = int(cfg.stream_fps), int(cfg.stream_bitrate)

    cmd = [ffmpeg, "-hide_banner", "-loglevel", "warning", "-nostdin"]
    bg = str(background or "").strip()
    if bg and Path(bg).is_file() and Path(bg).suffix.lower() in (".mp4", ".flv", ".mkv", ".mov", ".webm"):
        cmd += ["-stream_loop", "-1", "-i", bg]
    elif bg and Path(bg).is_file():
        cmd += ["-loop", "1", "-framerate", "2", "-i", bg]
    else:
        cmd += ["-f", "lavfi", "-i", f"color=c=0x101014:s={width}x{height}:r=2"]

    cmd += ["-f", "s16le", "-ar", "32000", "-ac", "1", "-i", "pipe:0"]

    chain = (
        f"scale={width}:{height}:force_original_aspect_ratio=decrease,"
        f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2"
    )
    if subtitle_file and cfg.stream_subtitle:
        font = find_font()
        if font:
            chain += (
                f",drawtext=textfile='{_escape_filter_path(subtitle_file)}':reload=1"
                f":fontfile='{_escape_filter_path(font)}':fontcolor=white:fontsize=28"
                f":box=1:boxcolor=black@0.45:boxborderw=12:x=(w-text_w)/2:y=h-120"
            )
    cmd += ["-filter_complex", f"[0:v]{chain}[v]", "-map", "[v]", "-map", "1:a"]
    if duration and duration > 0:
        cmd += ["-t", str(int(duration))]
    cmd += [
        "-c:v", "libx264", "-preset", "veryfast", "-tune", "stillimage",
        "-pix_fmt", "yuv420p", "-r", str(fps), "-g", str(fps * 2),
        "-b:v", f"{bitrate}k", "-maxrate", f"{int(bitrate * 1.2)}k",
        "-bufsize", f"{bitrate * 2}k",
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
        "-f", "flv", url,
    ]
    return cmd


class Streamer:
    """一次推流。内部负责：写音频、收 stderr、断了重启。"""

    def __init__(self, hub, account_id: str, *, max_seconds: float = 0):
        self.hub = hub
        self.account_id = account_id
        self.cfg = hub.config(account_id)
        self.max_seconds = float(max_seconds or 0)
        self.running = False
        self.started_at = 0.0
        self.restarts = 0
        self.last_error = ""
        self.bytes_written = 0
        self.subtitle = ""
        self._proc = None
        self._task: asyncio.Task | None = None
        self._stop = False
        self._sub_path = self._workdir() / "subtitle.txt"

    def _workdir(self) -> Path:
        root = Path(getattr(self.hub.db, "path", ".")).parent
        path = root / "modules" / "live" / "stream"
        path.mkdir(parents=True, exist_ok=True)
        return path

    # ---------- 生命周期 ----------

    async def start(self) -> dict:
        ffmpeg = find_ffmpeg()
        if not ffmpeg:
            raise ValueError("没有 ffmpeg：装 ffmpeg 或 pip install imageio-ffmpeg")
        url = push_url(self.cfg.stream_url, self.cfg.stream_key)
        if not url:
            raise ValueError("还没填推流地址/推流码")
        if self.running:
            return {"ok": True, "message": "已经在推流"}
        self._stop = False
        self.running = True
        self.started_at = time.time()
        self.restarts = 0
        self.last_error = ""
        self._task = asyncio.create_task(self._run(ffmpeg, url), name="live-stream")
        return {"ok": True}

    async def stop(self) -> dict:
        self._stop = True
        self.running = False
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task
        await self._kill()
        return {"ok": True}

    async def _kill(self) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        # 先关音频管道给 ffmpeg 一个 EOF，让它把缓冲和尾部写完、正常退出；
        # 直接 terminate 会丢掉最后一段（文件推流时表现为文件很小甚至 0 字节）。
        with contextlib.suppress(Exception):
            if proc.stdin:
                proc.stdin.close()
        try:
            await asyncio.wait_for(proc.wait(), timeout=5)
            return
        except Exception:  # noqa: BLE001
            pass
        with contextlib.suppress(Exception):
            proc.terminate()
        try:
            await asyncio.wait_for(proc.wait(), timeout=3)
        except Exception:  # noqa: BLE001
            with contextlib.suppress(Exception):
                proc.kill()

    # ---------- 主循环 ----------

    async def _run(self, ffmpeg: str, url: str) -> None:
        attempt = 0
        while not self._stop:
            self.cfg = self.hub.config(self.account_id)
            cmd = build_command(
                ffmpeg, url, self.cfg,
                background=self.cfg.stream_bg,
                subtitle_file=str(self._sub_path),
                duration=self.max_seconds,
            )
            try:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                )
            except Exception as e:  # noqa: BLE001
                self.last_error = f"启动 ffmpeg 失败：{e}"
                self.running = False
                return
            self._proc = proc
            pump = asyncio.create_task(self._pump(proc), name="live-stream-audio")
            stderr_tail = asyncio.create_task(self._tail(proc), name="live-stream-log")
            code = await proc.wait()
            pump.cancel()
            stderr_tail.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await pump
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await stderr_tail
            self._proc = None

            if self._stop:
                break
            attempt += 1
            self.restarts += 1
            if attempt > MAX_RESTARTS:
                self.running = False
                self.last_error = self.last_error or f"ffmpeg 退出（{code}），已放弃重启"
                log.warning("直播推流失败：%s", self.last_error)
                return
            wait = RESTART_DELAYS[attempt - 1]
            log.warning("推流中断（%s），%s 秒后第 %s 次重启", code, wait, attempt)
            await asyncio.sleep(wait)
        self.running = False

    async def _pump(self, proc) -> None:
        bus = self.hub.audio.bus
        frames = int(bus.samplerate * FRAME_MS / 1000)
        period = FRAME_MS / 1000
        while not self._stop and proc.returncode is None:
            data = bus.read_bytes(frames)
            try:
                proc.stdin.write(data)
                await proc.stdin.drain()
                self.bytes_written += len(data)
            except (BrokenPipeError, ConnectionResetError):
                return
            except Exception as e:  # noqa: BLE001
                log.debug("写推流管道失败：%s", e)
                return
            await asyncio.sleep(period)

    async def _tail(self, proc) -> None:
        try:
            while True:
                line = await proc.stderr.readline()
                if not line:
                    return
                text = line.decode("utf-8", "ignore").strip()
                if text:
                    self.last_error = text[:300]
                    log.debug("ffmpeg: %s", text)
        except asyncio.CancelledError:
            raise
        except Exception:  # noqa: BLE001
            return

    # ---------- 字幕 ----------

    def set_subtitle(self, text: str) -> None:
        text = str(text or "").strip().replace("\n", " ")[:80]
        if text == self.subtitle:
            return
        self.subtitle = text
        try:
            self._sub_path.write_text(text, encoding="utf-8")
        except Exception as e:  # noqa: BLE001
            log.debug("写字幕文件失败：%s", e)

    # ---------- 状态 ----------

    def status(self) -> dict:
        return {
            "running": bool(self.running),
            "uptime_sec": int(time.time() - self.started_at) if self.running else 0,
            "restarts": self.restarts,
            "bytes": self.bytes_written,
            "subtitle": self.subtitle,
            "error": self.last_error,
            "ffmpeg": bool(find_ffmpeg()),
        }
