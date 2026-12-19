"""网络资源搜索、SSRF 防护与智能分流分发单元测试。"""

from __future__ import annotations

import asyncio
from pathlib import Path

from app.resource_service import (
    ResourceJob,
    ResourceService,
    _guess_kind,
    _parse_bing_images,
    _parse_bing_web,
    validate_public_url,
)


class _FakeSettings:
    def __init__(self, values: dict | None = None):
        self.values = values or {}

    def get(self, key: str, default=None):
        return self.values.get(key, default)


class _FakeGateway:
    def __init__(self):
        self.sent_texts: list[tuple[str, str, str]] = []
        self.sent_media: list[tuple[str, str, str, str]] = []
        self.sent_files: list[tuple[str, str, str, str]] = []

    async def send_to_chat(self, acc_id: str, chat_id: str, text: str) -> bool:
        self.sent_texts.append((acc_id, chat_id, text))
        return True

    async def send_media_to_chat(self, acc_id: str, chat_id: str, *, kind: str, path: str, caption: str = "") -> bool:
        self.sent_media.append((acc_id, chat_id, kind, Path(path).name))
        return True

    async def send_file_to_chat(self, acc_id: str, chat_id: str, path: str, name: str = "") -> bool:
        self.sent_files.append((acc_id, chat_id, Path(path).name, name))
        return True


def test_ssrf_guard():
    assert validate_public_url("http://127.0.0.1:19100/api/settings")[0] is False
    assert validate_public_url("http://localhost:8080/test")[0] is False
    assert validate_public_url("http://192.168.1.1/admin")[0] is False
    assert validate_public_url("http://10.0.0.1/secret")[0] is False
    assert validate_public_url("file:///C:/Windows/win.ini")[0] is False
    assert validate_public_url("https://example.com/a.png")[0] is True


def test_guess_kind_and_parsers():
    assert _guess_kind("https://example.com/pic.png") == "image"
    assert _guess_kind("https://example.com/clip.mp4") == "video"
    assert _guess_kind("https://www.bilibili.com/video/BV1xx411c7mD") == "video"
    assert _guess_kind("https://example.com/archive.zip") == "file"

    web_html = '<li class="b_algo"><h2><a href="https://example.com/doc">测试标题</a></h2><p>简介内容</p></li>'
    res = _parse_bing_web(web_html, 5)
    assert len(res) == 1 and res[0]["url"] == "https://example.com/doc" and res[0]["title"] == "测试标题"

    img_html = 'm="{&quot;murl&quot;:&quot;https://example.com/cat.jpg&quot;,&quot;t&quot;:&quot;小猫&quot;}"'
    imgs = _parse_bing_images(img_html, 5)
    assert len(imgs) == 1 and imgs[0]["url"] == "https://example.com/cat.jpg" and imgs[0]["kind"] == "image"


def test_smart_delivery_and_guest_size_limit(tmp_path):
    class _FakeDB:
        path = tmp_path / "novabot.db"

    gw = _FakeGateway()
    st = _FakeSettings({
        "resources.enabled": True,
        "resources.image_inline_mb": 5.0,
        "resources.video_inline_mb": 20.0,
        "resources.guest_max_mb": 50.0,
        "resources.owner_max_mb": 200.0,
    })
    svc = ResourceService(_FakeDB(), st, gw)

    # 1. 小图片直发 image 段
    small_img = tmp_path / "small.png"
    small_img.write_bytes(b"\x89PNG" + b"0" * 1024)

    async def fake_dl_img(job, max_bytes):
        return small_img, "image/png", ""

    svc._download_http = fake_dl_img
    j1 = ResourceJob(id="j1", account_id="acc-1", chat_id="group:100", url="https://example.com/small.png", kind="image")
    asyncio.run(svc._run_job(j1))
    assert j1.status == "done" and j1.delivery == "image"
    assert len(gw.sent_media) == 1 and gw.sent_media[0][2] == "image"

    # 2. 压缩包/大文件走 FileService 文件传输模块（不占会话）
    archive = tmp_path / "pack.zip"
    archive.write_bytes(b"PK\x03\x04" + b"1" * 2048)

    async def fake_dl_zip(job, max_bytes):
        return archive, "application/zip", ""

    svc._download_http = fake_dl_zip
    j2 = ResourceJob(id="j2", account_id="acc-1", chat_id="group:100", url="https://example.com/pack.zip", kind="file", file_name="pack.zip")
    asyncio.run(svc._run_job(j2))
    assert j2.status == "done" and j2.delivery == "file"
    assert len(gw.sent_files) == 1 and gw.sent_files[0][3] == "pack.zip"

    # 3. 群友超过 50MB 上限自动中止并回退发链接
    async def fake_dl_too_large(job, max_bytes):
        return None, "application/octet-stream", "TOO_LARGE:88.5"

    svc._download_http = fake_dl_too_large
    j3 = ResourceJob(id="j3", account_id="acc-1", chat_id="group:100", url="https://example.com/huge.iso", kind="file", is_owner=False, title="大镜像")
    asyncio.run(svc._run_job(j3))
    assert j3.status == "fallback_link" and j3.delivery == "link"
    assert len(gw.sent_texts) == 1 and "https://example.com/huge.iso" in gw.sent_texts[0][2] and "50 MB" in gw.sent_texts[0][2]


def test_watch_video_hook_and_media_gating(tmp_path):
    from app.collab_hook import evaluate_hook
    from app.media_service import MediaService
    from app.models import ChatType, InboundMessage, MediaItem

    # 1. 群聊无 shell / 无 read，但有 web 时允许调用 novabot_watch_video
    policy_group_web = {"allow_shell": False, "allow_read": False, "allow_write": False, "allow_web": True}
    res_allow = evaluate_hook(
        {"toolCall": {"name": "novabot_watch_video", "args": {"url": "https://b23.tv/demo"}}},
        policy_group_web,
    )
    assert res_allow["decision"] == "allow"

    policy_no_web = {"allow_shell": False, "allow_read": False, "allow_write": False, "allow_web": False}
    res_deny = evaluate_hook(
        {"toolCall": {"name": "novabot_watch_video", "args": {"url": "https://b23.tv/demo"}}},
        policy_no_web,
    )
    assert res_deny["decision"] == "deny"

    # 2. MediaService.enrich: 未唤醒阶段 include_video=False 跳过视频；唤醒后 only_video=True 直调 llm.watch_video
    class _FakeLLM:
        def __init__(self):
            self.calls = []

        async def watch_video(self, data, mime, prompt):
            self.calls.append((len(data), mime, prompt))
            return "画面里是一只猫在弹钢琴，配乐轻快。"

    vid_file = tmp_path / "demo.mp4"
    vid_file.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"0" * 256)
    llm = _FakeLLM()
    st = _FakeSettings({
        "media.enabled": True,
        "media.video_enabled": True,
        "media.video_vision_mode": "dsh",
        "media.vision_mode": "dsh",
        "media.max_mb": 20,
    })

    class _FakeDB:
        path = str(tmp_path / "novabot.db")

    ms = MediaService(_FakeDB(), st, llm=llm)
    msg = InboundMessage(
        account_id="acc-1",
        chat_id="group:100",
        chat_type=ChatType.GROUP,
        sender_qq="12345",
        text="[视频]",
        media=[MediaItem(kind="video", file=str(vid_file), mime="video/mp4")],
    )
    skipped = asyncio.run(ms.enrich(msg, include_video=False))
    assert skipped == ""
    assert len(llm.calls) == 0

    watched = asyncio.run(ms.enrich(msg, only_video=True))
    assert "画面里是一只猫在弹钢琴" in watched
    assert len(llm.calls) == 1

    # 3. download_for_watch SSRF 拦截
    svc = ResourceService(_FakeDB(), _FakeSettings({"resources.enabled": True}))
    bad = asyncio.run(svc.download_for_watch("http://127.0.0.1:8080/a.mp4"))
    assert bad["ok"] is False
