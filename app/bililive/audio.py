"""音频总线与三种出口。

设计要点：**总线永远在产出**。没话说就补静音，所以
虚拟声卡 / OBS 浏览器源 / ffmpeg 拿到的都是连续流，句间不会断，推流也不会停。

采样率统一 32k（GPT-SoVITS 出来的就是 32k），别的采样率在入口重采样。
"""

from __future__ import annotations

import asyncio
import contextlib
import io
import logging
import secrets
import threading

import numpy as np

log = logging.getLogger(__name__)

FRAME_MS = 20


# ---------------------------------------------------------------------------
# PCM 工具
# ---------------------------------------------------------------------------


def resample_i16(data: np.ndarray, sr_from: int, sr_to: int) -> np.ndarray:
    """线性插值重采样。TTS 语音够用，不引 scipy。"""
    if sr_from == sr_to or len(data) == 0:
        return data
    n_out = max(1, int(round(len(data) * sr_to / sr_from)))
    x_old = np.linspace(0.0, 1.0, len(data), endpoint=False)
    x_new = np.linspace(0.0, 1.0, n_out, endpoint=False)
    out = np.empty((n_out, data.shape[1]), dtype=np.int16)
    for ch in range(data.shape[1]):
        out[:, ch] = np.interp(x_new, x_old, data[:, ch]).astype(np.int16)
    return out


def apply_volume(data: np.ndarray, volume: float) -> np.ndarray:
    if abs(volume - 1.0) < 1e-3:
        return data
    scaled = data.astype(np.float32) * float(volume)
    return np.clip(scaled, -32768, 32767).astype(np.int16)


def wav_to_pcm(wav: bytes, *, samplerate: int = 32000) -> tuple[bytes, int]:
    """wav 字节 → (32k 单声道 int16 PCM, 帧数)。"""
    import soundfile as sf

    data, sr = sf.read(io.BytesIO(wav), dtype="int16", always_2d=True)
    if data.shape[1] > 1:
        data = data[:, :1]
    data = resample_i16(data, int(sr), int(samplerate))
    return data.astype(np.int16).tobytes(), int(data.shape[0])


def pcm_ms(pcm: bytes, *, samplerate: int = 32000, channels: int = 1) -> int:
    frames = len(pcm) // (2 * channels)
    return int(frames * 1000 / max(1, samplerate))


# ---------------------------------------------------------------------------
# 总线
# ---------------------------------------------------------------------------


class AudioBus:
    """一个字节缓冲。push 进去，出口按自己的节奏 read 出来。"""

    def __init__(self, samplerate: int = 32000, channels: int = 1, max_ms: int = 15000):
        self.samplerate = int(samplerate)
        self.channels = int(channels)
        self.max_ms = int(max_ms)
        self._buf = bytearray()
        self._lock = threading.Lock()
        self.pushed_bytes = 0
        self.consumed_bytes = 0
        self.silent_reads = 0
        self.dropped_ms = 0

    def push(self, pcm: bytes) -> int:
        if not pcm:
            return self.queued_ms()
        with self._lock:
            self._buf.extend(pcm)
            self.pushed_bytes += len(pcm)
            limit = int(self.max_ms * self.samplerate / 1000) * 2 * self.channels
            if len(self._buf) > limit:
                drop = len(self._buf) - limit
                del self._buf[:drop]
                self.dropped_ms += int(drop / (2 * self.channels) * 1000 / self.samplerate)
        return self.queued_ms()

    def clear(self) -> None:
        with self._lock:
            self._buf.clear()

    def read_frames(self, frames: int) -> np.ndarray:
        need = int(frames) * 2 * self.channels
        with self._lock:
            buf = self._buf
            if len(buf) >= need:
                chunk = bytes(buf[:need])
                del buf[:need]
            else:
                chunk = bytes(buf) + bytes(need - len(buf))
                buf.clear()
                # 缓冲不够只能补静音，说明播得比生成快
                self.silent_reads += 1
            self.consumed_bytes += need
        return np.frombuffer(chunk, dtype=np.int16).reshape(-1, self.channels)

    def read_bytes(self, frames: int) -> bytes:
        return self.read_frames(frames).tobytes()

    def queued_ms(self) -> int:
        with self._lock:
            frames = len(self._buf) // (2 * self.channels)
        return int(frames * 1000 / max(1, self.samplerate))

    def busy(self) -> bool:
        with self._lock:
            return bool(self._buf)


# ---------------------------------------------------------------------------
# 出口 1：本机声卡 / 虚拟声卡
# ---------------------------------------------------------------------------


def list_output_devices() -> list[dict]:
    try:
        import sounddevice as sd
    except Exception:  # noqa: BLE001
        return []
    try:
        default_out = sd.default.device[1]
    except Exception:  # noqa: BLE001
        default_out = -1
    out = []
    try:
        devices = sd.query_devices()
    except Exception as e:  # noqa: BLE001
        log.debug("枚举音频设备失败：%s", e)
        return []
    for index, dev in enumerate(devices):
        channels = int(dev.get("max_output_channels") or 0)
        if channels <= 0:
            continue
        out.append({
            "index": index,
            "name": str(dev.get("name") or f"device-{index}"),
            "channels": channels,
            "default": index == default_out,
        })
    return out


def _device_arg(device: str):
    raw = str(device or "").strip()
    if not raw:
        return None
    if raw.isdigit():
        return int(raw)
    return raw


class SoundSink:
    name = "sound"

    def __init__(self, bus: AudioBus, device: str = "", *, blocksize_ms: int = FRAME_MS):
        import sounddevice as sd

        self.bus = bus
        self._sd = sd
        self.device = str(device or "")
        self.callbacks = 0
        blocksize = max(64, int(bus.samplerate * blocksize_ms / 1000))
        self.stream = sd.OutputStream(
            samplerate=bus.samplerate,
            channels=bus.channels,
            dtype="int16",
            device=_device_arg(device),
            blocksize=blocksize,
            callback=self._callback,
        )
        self.stream.start()

    def _callback(self, outdata, frames, _time_info, _status) -> None:
        self.callbacks += 1
        data = self.bus.read_frames(frames)
        try:
            outdata[:] = data
        except Exception:  # noqa: BLE001
            outdata.fill(0)

    @property
    def active(self) -> bool:
        try:
            return bool(self.stream.active)
        except Exception:  # noqa: BLE001
            return False

    def close(self) -> None:
        with contextlib.suppress(Exception):
            self.stream.stop()
        with contextlib.suppress(Exception):
            self.stream.close()


# ---------------------------------------------------------------------------
# 出口 2：OBS 浏览器源（WebSocket 推 PCM）
# ---------------------------------------------------------------------------


class BrowserSink:
    name = "browser"

    def __init__(self, router: AudioRouter):
        self.router = router
        self.clients: set = set()
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        self.last_error = ""
        self.sent = 0

    @property
    def active(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if self.active:
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._pump(), name="live-audio-pump")

    async def stop(self) -> None:
        self._stop.set()
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await task

    def request_stop(self) -> None:
        """同步收尾：只打标记，让 pump 自己退出，不在同步上下文里建任务。"""
        self._stop.set()

    def add(self, ws) -> None:
        self.clients.add(ws)

    def remove(self, ws) -> None:
        self.clients.discard(ws)

    async def _pump(self) -> None:
        frames = int(self.router.bus.samplerate * FRAME_MS / 1000)
        period = FRAME_MS / 1000
        while not self._stop.is_set():
            try:
                if not self.clients:
                    await asyncio.sleep(0.05)
                    continue
                data = self.router.bus.read_bytes(frames)
                for ws in list(self.clients):
                    try:
                        await asyncio.wait_for(ws.send_bytes(data), timeout=0.5)
                        self.sent += 1
                    except Exception:  # noqa: BLE001
                        self.clients.discard(ws)
            except asyncio.CancelledError:
                raise
            except Exception as e:  # noqa: BLE001
                self.last_error = str(e)
                log.warning("直播音频推送出错：%s", e)
                await asyncio.sleep(0.2)
                continue
            await asyncio.sleep(period)


# ---------------------------------------------------------------------------
# 路由：选哪个出口
# ---------------------------------------------------------------------------


class AudioRouter:
    def __init__(self, hub):
        self.hub = hub
        self.bus = AudioBus()
        self.token = secrets.token_urlsafe(16)
        self.active_mode = ""
        self.device = ""
        self.error = ""
        self._sink = None
        self._browser: BrowserSink | None = None
        self._verified = False
        self.stream_active = False

    # ---------- 生命周期 ----------

    def ensure(self, cfg) -> str:
        """按配置选一个能用的出口；返回实际用的模式。"""
        if self.stream_active:
            return "stream"
        wanted = str(cfg.audio_mode or "auto")
        if wanted == "auto":
            wanted = "cable" if self._sound_available() else "browser"
        if self._sink is not None and self.active_mode == wanted and self.device == cfg.audio_device:
            return self.active_mode
        self.shutdown()

        if wanted in ("cable", "auto") and self._sound_available():
            if self._start_sound(cfg):
                return self.active_mode
            wanted = "browser"

        if wanted == "browser":
            self._start_browser()
        elif wanted == "obs_media":
            self.error = "OBS 媒体源还没实现，先用浏览器源"
            self._start_browser()
        return self.active_mode

    def _sound_available(self) -> bool:
        try:
            import sounddevice  # noqa: F401

            return True
        except Exception:  # noqa: BLE001
            return False

    def _start_sound(self, cfg) -> bool:
        try:
            self._sink = SoundSink(self.bus, cfg.audio_device)
            self.active_mode = "cable"
            self.device = cfg.audio_device
            self.error = ""
            self._verified = False
            log.info("直播音频出口：本机声卡（%s）", cfg.audio_device or "默认设备")
            return True
        except Exception as e:  # noqa: BLE001
            self._sink = None
            self.error = f"打不开音频设备：{e}"
            log.warning("打开音频设备失败：%s", e)
            return False

    async def verify(self, delay: float = 0.6) -> None:
        """声卡有可能"打开成功但不回调"（虚拟设备/被独占）。

        第一句话之后检查一下：如果一次回调都没有，就切到浏览器源，
        缓冲区里的音频原样保留，浏览器源会接着播。
        """
        if self.active_mode != "cable" or self._sink is None or self._verified:
            return
        before = int(getattr(self._sink, "callbacks", 0))
        await asyncio.sleep(delay)
        after = int(getattr(self._sink, "callbacks", 0))
        if after > before:
            self._verified = True
            return
        if not self.bus.busy():
            return
        self.error = "音频设备没有回调，已切到 OBS 浏览器源"
        log.warning("音频设备 %s 没有回调，切到浏览器源", self.device or "默认")
        self.shutdown()
        self._start_browser()
        self.error = "音频设备没有回调，已切到 OBS 浏览器源"

    def _start_browser(self) -> None:
        self._browser = BrowserSink(self)
        self._browser.start()
        self._sink = self._browser
        self.active_mode = "browser"
        self.device = ""

    def shutdown(self) -> None:
        browser, self._browser = self._browser, None
        if browser is not None:
            browser.request_stop()
        sink, self._sink = self._sink, None
        if sink is not None and hasattr(sink, "close"):
            with contextlib.suppress(Exception):
                sink.close()
        self.active_mode = ""

    # ---------- 独立直播 ----------

    def begin_stream(self) -> None:
        """独立推流时音频只进 ffmpeg，不再开声卡/浏览器源，避免被抢着读。"""
        self.shutdown()
        self.stream_active = True
        self.active_mode = "stream"

    def end_stream(self) -> None:
        self.stream_active = False
        self.active_mode = ""

    # ---------- 浏览器源 ----------

    @property
    def browser(self) -> BrowserSink | None:
        return self._browser

    def add_client(self, ws) -> None:
        if self._browser is None:
            self._start_browser()
        assert self._browser is not None
        self._browser.add(ws)

    def remove_client(self, ws) -> None:
        if self._browser is not None:
            self._browser.remove(ws)

    # ---------- 状态 ----------

    def status(self) -> dict:
        return {
            "mode": self.active_mode,
            "device": self.device,
            "stream_active": bool(self.stream_active),
            "queued_ms": self.bus.queued_ms(),
            "silent_reads": self.bus.silent_reads,
            "dropped_ms": self.bus.dropped_ms,
            "clients": len(self._browser.clients) if self._browser is not None else 0,
            "pump_alive": bool(self._browser is not None and self._browser.active),
            "sent": int(self._browser.sent) if self._browser is not None else 0,
            "sink_active": bool(getattr(self._sink, "active", False)),
            "callbacks": int(getattr(self._sink, "callbacks", 0)),
            "error": self.error or (self._browser.last_error if self._browser is not None else ""),
            "token": self.token,
            "page": f"/static/live-audio.html?token={self.token}",
        }
