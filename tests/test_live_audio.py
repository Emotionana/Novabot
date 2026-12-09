"""音频总线、重采样、TTS 缓存与「说一句」。"""

from __future__ import annotations

import asyncio
import io

import numpy as np
import pytest
import soundfile as sf

from app.bililive.audio import (
    AudioBus,
    apply_volume,
    list_output_devices,
    pcm_ms,
    resample_i16,
    wav_to_pcm,
)
from app.bililive.config import LiveConfig
from app.bililive.speak import Speaker
from app.bililive.store import Store, ensure_schema


def _wav(seconds: float = 0.5, sr: int = 32000, freq: float = 220.0) -> bytes:
    t = np.arange(int(sr * seconds)) / sr
    data = (np.sin(2 * np.pi * freq * t) * 8000).astype(np.int16)
    buf = io.BytesIO()
    sf.write(buf, data, sr, format="WAV", subtype="PCM_16")
    return buf.getvalue()


# ---------- 总线 ----------


def test_bus_push_and_read():
    bus = AudioBus()
    pcm = b"\x01\x00" * 32000  # 1 秒
    assert bus.push(pcm) == 1000
    assert bus.queued_ms() == 1000
    out = bus.read_frames(320)  # 10ms
    assert out.shape == (320, 1)
    assert bus.queued_ms() == 990


def test_bus_reads_silence_when_empty():
    bus = AudioBus()
    out = bus.read_frames(160)
    assert out.shape == (160, 1)
    assert int(out.sum()) == 0
    assert bus.silent_reads == 1


def test_bus_clear():
    bus = AudioBus()
    bus.push(b"\x01\x00" * 1000)
    bus.clear()
    assert bus.queued_ms() == 0
    assert not bus.busy()


def test_bus_partial_read_pads():
    bus = AudioBus()
    bus.push(b"\x7f\x00" * 100)  # 100 帧
    out = bus.read_frames(200)
    assert out.shape == (200, 1)
    assert out[0, 0] != 0 and out[-1, 0] == 0


def test_bus_caps_backlog():
    bus = AudioBus(max_ms=1000)
    bus.push(b"\x01\x00" * 32000)  # 1 秒
    bus.push(b"\x01\x00" * 32000)  # 再来 1 秒，只留 1 秒
    assert bus.queued_ms() == 1000
    assert bus.dropped_ms >= 1000


def test_bus_read_bytes_is_a_method():
    """踩过坑：__init__ 里的计数器叫 read_bytes，把方法遮住了。"""
    bus = AudioBus()
    bus.push(b"\x01\x00" * 100)
    data = bus.read_bytes(100)
    assert isinstance(data, bytes) and len(data) == 200


@pytest.mark.asyncio
async def test_router_falls_back_when_device_silent(db):
    """声卡能打开但不回调（虚拟设备/被独占）时，自动切浏览器源。"""
    from app.bililive.audio import AudioRouter

    class FakeSink:
        callbacks = 0

        def close(self):
            pass

    class FakeHub:
        def __init__(self, database):
            self.db = database

    router = AudioRouter(FakeHub(db))
    try:
        router._sink = FakeSink()
        router.active_mode = "cable"
        router.bus.push(b"\x01\x00" * 16000)  # 0.5 秒
        await router.verify(delay=0.01)
        assert router.active_mode == "browser"
        assert "没有回调" in router.error
    finally:
        router.shutdown()
        await asyncio.sleep(0.1)


@pytest.mark.asyncio
async def test_browser_sink_pumps_pcm(db):
    from app.bililive.audio import AudioRouter

    class FakeWS:
        def __init__(self):
            self.chunks = []

        async def send_bytes(self, data):
            self.chunks.append(data)

    class FakeHub:
        def __init__(self, database):
            self.db = database

    router = AudioRouter(FakeHub(db))
    try:
        assert router.ensure(LiveConfig(enabled=True, audio_mode="browser")) == "browser"
        router.bus.push(b"\x10\x00" * 32000)
        ws = FakeWS()
        router.add_client(ws)
        await asyncio.sleep(0.4)
        assert ws.chunks, "浏览器源没有推出 PCM"
        assert len(ws.chunks[0]) == 1280  # 20ms @ 32k 单声道
        assert router.status()["sent"] > 0
    finally:
        router.shutdown()
        await asyncio.sleep(0.1)


# ---------- 工具 ----------


def test_resample_changes_length():
    data = np.zeros((16000, 1), dtype=np.int16)
    out = resample_i16(data, 16000, 32000)
    assert out.shape == (32000, 1)


def test_resample_keeps_signal_shape():
    data = (np.arange(1000) % 100).astype(np.int16).reshape(-1, 1)
    out = resample_i16(data, 1000, 2000)
    assert out.shape[0] == 2000
    assert out.dtype == np.int16


def test_apply_volume():
    data = np.array([[1000], [-1000]], dtype=np.int16)
    assert apply_volume(data, 1.0).tolist() == [[1000], [-1000]]
    assert apply_volume(data, 2.0).tolist() == [[2000], [-2000]]
    loud = np.array([[30000]], dtype=np.int16)
    assert int(apply_volume(loud, 2.0)[0, 0]) == 32767


def test_wav_to_pcm():
    pcm, frames = wav_to_pcm(_wav(0.25))
    assert frames == 8000
    assert len(pcm) == frames * 2
    assert pcm_ms(pcm) == 250


def test_wav_to_pcm_resamples():
    pcm, frames = wav_to_pcm(_wav(0.25, sr=16000))
    assert frames == 8000  # 0.25s @ 32k
    assert len(pcm) == frames * 2


def test_list_devices_returns_list():
    items = list_output_devices()
    assert isinstance(items, list)
    for item in items:
        assert {"index", "name", "channels", "default"} <= set(item)


# ---------- 说话 ----------


class FakeVoice:
    def __init__(self):
        self.calls = 0

    async def preview(self, *, text, account_id, chat_id, ref_id=""):
        self.calls += 1
        return _wav(0.3), {"ref": "测试"}


class FakeAudio:
    def __init__(self):
        self.bus = AudioBus()
        self.ensured = 0

    def ensure(self, cfg):
        self.ensured += 1
        return "browser"

    async def verify(self):
        return None


class FakeHub:
    def __init__(self, db):
        self.db = db
        self.store = Store(db)
        ensure_schema(db)
        self.voice = FakeVoice()
        self.audio = FakeAudio()
        self.sessions = {}

    def config(self, account_id=""):
        return LiveConfig(enabled=True)


def test_say_pushes_audio_and_caches(db):
    hub = FakeHub(db)
    speaker = Speaker(hub)
    out = asyncio.run(speaker.say("", "你好呀"))
    assert out["ok"] and out["ms"] > 200
    assert hub.audio.bus.queued_ms() > 200
    assert out["cached"] is False
    # 第二次命中缓存
    out2 = asyncio.run(speaker.say("", "你好呀"))
    assert out2["cached"] is True
    assert hub.voice.calls == 1


def test_say_without_voice_raises(db):
    hub = FakeHub(db)
    hub.voice = None
    with pytest.raises(ValueError):
        asyncio.run(Speaker(hub).say("", "你好"))
