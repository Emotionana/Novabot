"""媒体入口：图片/表情/语音/视频解析 + 视觉/语音配置。"""

from __future__ import annotations

import asyncio
import base64
import time
from io import BytesIO

from PIL import Image

from app.gateway.bridge import parse_event
from app.media_service import MediaService
from app.models import InboundMessage, MediaItem


def _event(message: list, *, group=False):
    event = {
        "post_type": "message", "message_type": "group" if group else "private",
        "self_id": 10002, "user_id": 10001, "group_id": 1 if group else None,
        "time": int(time.time()),
        "sender": {"user_id": 10001, "nickname": "Test", "card": ""},
        "message": message,
    }
    return event


def test_bridge_parses_image_voice_video_sticker():
    msg = parse_event(_event([
        {"type": "image", "data": {"url": "https://example.com/a.png", "file": "a.png", "sub_type": "0"}},
        {"type": "image", "data": {"url": "https://example.com/s.png", "file": "s.png", "sub_type": "1"}},
        {"type": "record", "data": {"url": "https://example.com/v.amr", "file": "v.amr"}},
        {"type": "video", "data": {"url": "https://example.com/v.mp4", "file": "v.mp4"}},
        {"type": "mface", "data": {"url": "https://example.com/m.png", "file": "m.png"}},
        {"type": "file", "data": {"url": "https://example.com/a.txt", "name": "a.txt"}},
        {"type": "text", "data": {"text": "看看"}},
    ]))
    assert msg is not None
    assert [m.kind for m in msg.media] == ["image", "sticker", "voice", "video", "sticker", "file"]
    assert "看看" in msg.text


def test_media_service_uses_base64_and_vision(db, settings, monkeypatch):
    settings.set("media.vision_mode", "custom")
    settings.set("media.vision_base_url", "http://vision.test/v1")
    settings.set("media.vision_model", "vision-test")
    svc = MediaService(db, settings)
    calls = []

    async def fake_vision(data, mime, *, sticker=False):
        calls.append((len(data), mime, sticker))
        return "一张测试图片"

    monkeypatch.setattr(svc, "_vision", fake_vision)
    msg = InboundMessage(
        account_id="a1", chat_id="group:1", text="[图片]",
        media=[MediaItem(kind="image", url="base64://" + base64.b64encode(b"\xff\xd8\xff" + b"0" * 20).decode())],
    )
    note = asyncio.run(svc.enrich(msg))
    assert "一张测试图片" in note
    assert calls and calls[0][2] is False


def test_media_vision_chat_config_falls_back_to_llm_attrs(db, settings):
    settings.set("media.vision_mode", "chat")
    llm = type("Fake", (), {"base_url": "http://chat.test/v1", "model": "chat-model", "api_key": "k"})()
    svc = MediaService(db, settings, llm)
    assert svc._vision_config("chat") == ("http://chat.test/v1", "k", "chat-model")

def test_media_kind_toggles_skip_download(db, settings, monkeypatch):
    svc = MediaService(db, settings)
    calls = []

    async def fake_download(msg, item):
        calls.append(item.kind)
        return b"data", ""

    monkeypatch.setattr(svc, "_download", fake_download)
    settings.set("media.image_enabled", False)
    settings.set("media.voice_enabled", False)
    settings.set("media.video_enabled", False)
    msg = InboundMessage(
        account_id="a1", chat_id="private:1", text="[media]",
        media=[
            MediaItem(kind="image", url="base64://eA=="),
            MediaItem(kind="voice", url="base64://eA=="),
            MediaItem(kind="video", url="base64://eA=="),
        ],
    )
    assert asyncio.run(svc.enrich(msg)) == ""
    assert calls == []


def test_media_kind_defaults_enabled(db, settings):
    svc = MediaService(db, settings)
    assert svc.kind_enabled("image") is True
    assert svc.kind_enabled("voice") is True
    assert svc.kind_enabled("video") is True


def test_vision_image_is_resized_before_model():
    src = Image.new("RGB", (3200, 2000), "white")
    buf = BytesIO()
    src.save(buf, "JPEG", quality=95)
    data, mime = MediaService._normalize_image(buf.getvalue())
    assert mime == "image/jpeg"
    im = Image.open(BytesIO(data))
    assert max(im.size) <= 1600
    assert len(data) < 3 * 1024 * 1024


def test_dsh_vision_posts_image_to_agent(db, settings, monkeypatch):
    settings.set("media.vision_mode", "dsh")
    svc = MediaService(db, settings)
    svc.llm = type("FakeAgent", (), {"endpoint": "http://dsh.test/novabot/api/chat", "token": "t"})()
    seen = {}

    class Resp:
        status_code = 200

        @staticmethod
        def json():
            return {"reply": "DSH 看到了"}

    class Client:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None):
            seen["url"] = url
            seen["json"] = json
            seen["headers"] = headers
            return Resp()

    monkeypatch.setattr("app.media_service.httpx.AsyncClient", Client)
    out = asyncio.run(svc._dsh_vision(b"img", "image/jpeg", "描述"))
    assert out == "DSH 看到了"
    assert seen["url"] == "http://dsh.test/novabot/api/vision"
    assert seen["json"]["image"]["mimeType"] == "image/jpeg"
    assert seen["headers"]["Authorization"] == "Bearer t"


def test_image_and_video_vision_configs_are_separate(db, settings):
    settings.set("media.image_vision_mode", "custom")
    settings.set("media.image_vision_base_url", "http://image.test/v1")
    settings.set("media.image_vision_model", "image-model")
    settings.set("media.video_vision_mode", "custom")
    settings.set("media.video_vision_base_url", "http://video.test/v1")
    settings.set("media.video_vision_model", "video-model")
    svc = MediaService(db, settings)
    assert svc._vision_config("custom", "image") == ("http://image.test/v1", "", "image-model")
    assert svc._vision_config("custom", "video") == ("http://video.test/v1", "", "video-model")
    assert svc._vision_mode("image") == "custom"
    assert svc._vision_mode("video") == "custom"


def test_media_cache_defers_vision_and_reuses_bytes(db, settings, monkeypatch):
    from app.media_service import MediaService
    from app.models import InboundMessage, MediaItem

    svc = MediaService(db, settings)
    calls = {"download": 0, "vision": 0}

    async def fake_vision(data, mime, *, sticker=False):
        calls["vision"] += 1
        return "一张缓存图"

    monkeypatch.setattr(svc, "_vision", fake_vision)
    msg = InboundMessage(
        account_id="a1", chat_id="group:1", text="[图片]",
        media=[MediaItem(kind="image", url="base64://" + base64.b64encode(b"\xff\xd8\xff" + b"0" * 20).decode())],
    )
    assert asyncio.run(svc.cache(msg)) == 1
    assert calls["vision"] == 0
    assert msg.media[0].cached_path
    note = asyncio.run(svc.enrich(msg))
    assert "一张缓存图" in note
    assert calls["vision"] == 1


def test_animated_gif_uses_multi_frame_contact_sheet():
    frames = [Image.new("RGB", (120, 100), color) for color in ("red", "green", "blue", "yellow")]
    buf = BytesIO()
    frames[0].save(
        buf, "GIF", save_all=True, append_images=frames[1:], duration=120, loop=0,
    )
    data, mime = MediaService._normalize_image(buf.getvalue())
    assert mime == "image/jpeg"
    out = Image.open(BytesIO(data))
    # 动图不能只取第一帧：拼图应比单帧更宽/更高
    assert out.width > 120 or out.height > 100


def test_dsh_vision_connection_failure_enters_backoff(db, settings, monkeypatch):
    """DSH 视觉端口连不上时，后续图片在退避窗内直接走备用视觉接口，不再反复卡连接。"""
    settings.set("media.vision_mode", "dsh")
    settings.set("media.vision_base_url", "http://fallback.test/v1")
    settings.set("media.vision_model", "fallback-vl")
    svc = MediaService(db, settings)
    svc.llm = type("FakeAgent", (), {"endpoint": "http://127.0.0.1:64468/novabot/api/chat", "token": ""})()

    dsh_calls = {"n": 0}
    fallback_calls = {"n": 0}

    async def fail_dsh(*a, **kw):
        dsh_calls["n"] += 1
        raise OSError("All connection attempts failed")

    class Resp:
        status_code = 200

        @staticmethod
        def json():
            return {"choices": [{"message": {"content": "备用识别结果"}}]}

    class Client:
        def __init__(self, *a, **kw):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, json=None, headers=None):
            fallback_calls["n"] += 1
            return Resp()

    monkeypatch.setattr(svc, "_dsh_vision", fail_dsh)
    monkeypatch.setattr("app.media_service.httpx.AsyncClient", Client)

    img = b"\xff\xd8\xff" + b"0" * 20
    out1 = asyncio.run(svc.vision_text(img, "image/jpeg", "描述", ocr=False))
    out2 = asyncio.run(svc.vision_text(img, "image/jpeg", "描述", ocr=False))
    assert out1 == "备用识别结果"
    assert out2 == "备用识别结果"
    assert dsh_calls["n"] == 1
    assert fallback_calls["n"] == 2


def test_platform_llm_vision_used_directly_without_local_ollama(db, settings, monkeypatch):
    """当前平台适配器提供 vision()（如 Antigravity）时，直接走平台识图，不触发 DSH 或本地 Ollama。"""
    settings.set("media.vision_mode", "dsh")
    settings.set("media.vision_base_url", "http://127.0.0.1:11434/v1")
    settings.set("media.vision_model", "qwen2.5vl:3b-16k")

    calls = {"platform": 0, "dsh": 0, "ocr": 0}

    class FakePlatformLLM:
        async def vision(self, data, mime, prompt, *, max_tokens=500):
            calls["platform"] += 1
            return "平台直接看懂了这张图"

    svc = MediaService(db, settings, FakePlatformLLM())

    async def fail_dsh(*a, **kw):
        calls["dsh"] += 1
        raise AssertionError("不应该调用 DSH 视觉")

    async def fail_ocr(*a, **kw):
        calls["ocr"] += 1
        raise AssertionError("不应该拉起本地 Ollama OCR")

    monkeypatch.setattr(svc, "_dsh_vision", fail_dsh)
    monkeypatch.setattr(svc, "_ocr_text", fail_ocr)

    img = b"\xff\xd8\xff" + b"0" * 20
    out = asyncio.run(svc.vision_text(img, "image/jpeg", "描述"))
    assert out == "平台直接看懂了这张图"
    assert calls == {"platform": 1, "dsh": 0, "ocr": 0}
    assert svc._vision_config("dsh") is None


def test_asr_mode_platform_custom_local_and_off(db, settings, monkeypatch):
    """语音识别支持 platform（平台直连）/ custom（外部接口）/ local（本机脚本）/ off 四档切换。"""
    calls = {"platform": 0, "http": 0, "local": 0}

    class FakeAudioLLM:
        async def transcribe(self, data, mime, *, language="zh"):
            calls["platform"] += 1
            return f"平台听到了({language})"

    svc = MediaService(db, settings, FakeAudioLLM())

    async def fake_http(data, mime):
        calls["http"] += 1
        return "外部接口听到了"

    async def fake_local(data, mime):
        calls["local"] += 1
        return "本机脚本听到了"

    monkeypatch.setattr(svc, "_asr_http", fake_http)
    monkeypatch.setattr(svc, "_asr_local", fake_local)

    wav = b"RIFF\x24\x00\x00\x00WAVEfmt " + b"\x00" * 32

    settings.set("media.asr_mode", "platform")
    assert asyncio.run(svc._asr(wav, "audio/wav")) == "平台听到了(zh)"

    settings.set("media.asr_mode", "custom")
    assert asyncio.run(svc._asr(wav, "audio/wav")) == "外部接口听到了"

    settings.set("media.asr_mode", "local")
    assert asyncio.run(svc._asr(wav, "audio/wav")) == "本机脚本听到了"

    settings.set("media.asr_mode", "off")
    assert asyncio.run(svc._asr(wav, "audio/wav")) == ""

    assert calls == {"platform": 1, "http": 1, "local": 1}



