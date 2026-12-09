"""独立推流：地址拼接、ffmpeg 命令、真实写一段 flv。"""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from app.bililive.config import LiveConfig
from app.bililive.stream import build_command, find_ffmpeg, push_url


def _cfg(**over):
    base = {
        "enabled": True, "mode": "standalone", "stream_width": 640, "stream_height": 360,
        "stream_fps": 15, "stream_bitrate": 600, "stream_subtitle": False,
    }
    base.update(over)
    return LiveConfig(**base)


def test_push_url():
    assert push_url("rtmp://a/b?streamname=x", "k") == "rtmp://a/b?streamname=x&key=k"
    assert push_url("rtmp://a/b", "k") == "rtmp://a/b?key=k"
    assert push_url("rtmp://a/b?streamname=x&key=old", "new") == "rtmp://a/b?streamname=x&key=old"
    assert push_url("", "k") == ""
    assert push_url("rtmp://a/b", "") == "rtmp://a/b"


def test_build_command_minimal():
    cmd = build_command("ffmpeg", "rtmp://x/y", _cfg())
    joined = " ".join(cmd)
    assert cmd[0] == "ffmpeg"
    assert "-f lavfi" in joined and "color=c=" in joined
    assert "-f s16le" in joined and "pipe:0" in joined
    assert "-c:v libx264" in joined and "-c:a aac" in joined
    assert "-f flv rtmp://x/y" in joined
    assert "-tune stillimage" in joined
    assert cmd[-1] == "rtmp://x/y"


def test_build_command_with_image_and_subtitle(tmp_path):
    image = tmp_path / "bg.png"
    image.write_bytes(b"not-a-real-png")
    sub = tmp_path / "sub.txt"
    sub.write_text("你好", encoding="utf-8")
    cmd = build_command("ffmpeg", "rtmp://x/y", _cfg(stream_subtitle=True),
                        background=str(image), subtitle_file=str(sub))
    joined = " ".join(cmd)
    assert "-loop 1" in joined
    assert "drawtext" in joined and "textfile=" in joined and "reload=1" in joined


def test_build_command_with_video_loop(tmp_path):
    video = tmp_path / "loop.mp4"
    video.write_bytes(b"x")
    cmd = build_command("ffmpeg", "rtmp://x/y", _cfg(), background=str(video))
    assert "-stream_loop -1" in " ".join(cmd)
    assert "-loop 1" not in " ".join(cmd)


def test_find_ffmpeg():
    ff = find_ffmpeg()
    assert ff == "" or ff.endswith(".exe") or "/" in ff


@pytest.mark.skipif(not find_ffmpeg(), reason="没有 ffmpeg，跳过真实推流测试")
def test_streamer_writes_file():
    """跑一遍 Streamer 本体：启动 → 写音频 → 停止 → 文件有效。"""
    import asyncio

    from app.bililive.audio import AudioRouter
    from app.bililive.stream import Streamer

    out = Path.cwd() / "tmp_streamer_test.flv"
    out.unlink(missing_ok=True)

    class FakeHub:
        def __init__(self):
            self.db = type("DB", (), {"path": str(Path.cwd() / "tmp_streamer.db")})()
            self.audio = AudioRouter(self)

        def config(self, account_id=""):
            return _cfg(stream_url=str(out))

    async def run():
        hub = FakeHub()
        streamer = Streamer(hub, "", max_seconds=2)
        await streamer.start()
        try:
            for _ in range(10):
                hub.audio.bus.push(b"\x00\x00" * 6400)
                await asyncio.sleep(0.2)
            assert streamer.running
            assert streamer.bytes_written > 0
        finally:
            await streamer.stop()
            await asyncio.sleep(0.3)
        hub.audio.shutdown()

    try:
        asyncio.run(run())
        assert out.exists() and out.stat().st_size > 1000
    finally:
        out.unlink(missing_ok=True)


@pytest.mark.skipif(not find_ffmpeg(), reason="没有 ffmpeg，跳过真实推流测试")
def test_ffmpeg_writes_flv():
    """只测命令本身：喂 2 秒 PCM，能产出非空 flv。"""
    ff = find_ffmpeg()
    # 写到工作区：某些沙箱不允许子进程写系统 TEMP
    out = Path.cwd() / "tmp_stream_test.flv"
    out.unlink(missing_ok=True)
    cmd = build_command(ff, str(out), _cfg(stream_bitrate=400), duration=2)

    data = b"\x00\x00" * 32000 * 2
    proc = subprocess.Popen(
        cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
        stderr=subprocess.PIPE,
    )
    try:
        _out, err = proc.communicate(data, timeout=60)
        assert out.exists(), err.decode("utf-8", "ignore")[-500:]
        assert out.stat().st_size > 1000
    finally:
        if proc.poll() is None:
            proc.kill()
        out.unlink(missing_ok=True)
