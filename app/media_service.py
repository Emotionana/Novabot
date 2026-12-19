"""媒体理解：下载图片/语音/视频，转成模型可读的文字说明。

视觉：OpenAI 兼容 /chat/completions（可选跟聊天模型同一 base_url）
语音：OpenAI Whisper 兼容 /audio/transcriptions
视频：ffmpeg 抽帧 + 抽音轨，再走视觉/语音
"""

from __future__ import annotations

import asyncio
import base64
import contextlib
import hashlib
import logging
import mimetypes
import subprocess
import tempfile
import time
from io import BytesIO
from pathlib import Path

import httpx

from . import media_assets
from .models import InboundMessage, MediaItem

try:
    from PIL import Image, ImageOps
except ImportError:  # pragma: no cover
    Image = None
    ImageOps = None

log = logging.getLogger(__name__)

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
VISION_MAX_SIDE = 1600

# 图片分析不再用几百 token 的低上限；复杂 OCR/长描述需要足够输出预算。
VISION_MIN_TOKENS = 8000
OCR_MIN_TOKENS = 6000

VISION_PROMPT = (
    "先逐字抄写图片/表情包里所有可见文字，保留原有换行；没有文字就明确说没有文字。"
    "再简短描述画面里有什么、整体情绪是什么。"
    "不要漏字，不要编造看不见的细节，不要输出 Markdown。"
)

VIDEO_PROMPT = (
    "请完整观看视频的画面与声音：先概括视频的主要内容、人物/场景和动作变化，"
    "再提炼画面里的关键文字/字幕以及语音/旁白说的核心内容。"
    "忠实描述，不要编造看不见的细节，不要输出 Markdown。"
)


def _guess_mime(data: bytes, fallback: str = "application/octet-stream") -> str:
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"GIF8"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    if data[:4] == b"OggS":
        return "audio/ogg"
    if data[:4] == b"RIFF" and data[8:12] == b"WAVE":
        return "audio/wav"
    if data[:3] == b"ID3" or data[:2] in (b"\xff\xfb", b"\xff\xf3"):
        return "audio/mpeg"
    return fallback


class MediaService:
    def __init__(self, db, settings, llm=None):
        self.db = db
        self.settings = settings
        self.llm = llm
        self._dsh_fail_until: dict[str, float] = {}
        root = Path(getattr(db, "path", ".")).parent / "media"
        self.root = root
        self.root.mkdir(parents=True, exist_ok=True)
        # 显式声明这些 key，接线门禁才能看到；同时让配置错误在启动时暴露
        with contextlib.suppress(Exception):
            self._warm_settings()

    def _warm_settings(self) -> None:
        self.settings.get("media.enabled")
        self.settings.get("media.vision_auto")
        self.settings.get("media.image_enabled")
        self.settings.get("media.voice_enabled")
        self.settings.get("media.video_enabled")
        self.settings.get("media.vision_mode")
        self.settings.get("media.dsh_vision_provider")
        self.settings.get("media.dsh_vision_model")
        self.settings.get("media.vision_base_url")
        self.settings.get("media.vision_api_key")
        self.settings.get("media.vision_model")
        self.settings.get("media.image_vision_mode")
        self.settings.get("media.image_vision_base_url")
        self.settings.get("media.image_vision_model")
        self.settings.get("media.image_vision_api_key")
        self.settings.get("media.video_vision_mode")
        self.settings.get("media.video_vision_base_url")
        self.settings.get("media.video_vision_model")
        self.settings.get("media.video_vision_api_key")
        self.settings.get("media.asr_mode")
        self.settings.get("media.asr_base_url")
        self.settings.get("media.asr_api_key")
        self.settings.get("media.asr_model")
        self.settings.get("media.asr_local_python")
        self.settings.get("media.asr_local_script")
        self.settings.get("media.asr_language")
        self.settings.get("media.ffmpeg_path")
        self.settings.get("media.video_frames")
        self.settings.get("media.max_mb")

    def _get(self, key, default=None):
        try:
            value = self.settings.get(key)
            return default if value is None else value
        except KeyError:
            return default

    @property
    def enabled(self) -> bool:
        return bool(self._get("media.enabled", True))

    def kind_enabled(self, kind: str) -> bool:
        if kind in ("image", "sticker"):
            return bool(self._get("media.image_enabled", True))
        if kind == "voice":
            return bool(self._get("media.voice_enabled", True))
        if kind == "video":
            return bool(self._get("media.video_enabled", True))
        return True

    async def cache(self, msg: InboundMessage) -> int:
        """只下载图片/表情并落盘，不做视觉分析；需要回复时再读缓存。"""
        if not self.enabled or not getattr(msg, "media", None):
            return 0
        cache_dir = self.root / "cache"
        cache_dir.mkdir(parents=True, exist_ok=True)
        n = 0
        for item in msg.media:
            if item.kind not in ("image", "sticker"):
                continue
            if not self.kind_enabled(item.kind):
                continue
            if item.cached_path and Path(item.cached_path).is_file():
                continue
            try:
                data, mime = await self._download(msg, item)
            except Exception as e:  # noqa: BLE001
                log.warning("媒体缓存下载失败（%s）：%s", item.kind, e)
                continue
            if not data:
                continue
            digest = hashlib.md5(data).hexdigest()
            ext = {
                "image/jpeg": ".jpg", "image/png": ".png", "image/gif": ".gif",
                "image/webp": ".webp", "image/avif": ".avif",
            }.get((mime or "").split(";")[0].lower(), ".bin")
            path = cache_dir / f"{digest}{ext}"
            if not path.is_file():
                path.write_bytes(data)
            item.cached_path = str(path)
            media_assets.remember(
                self.db,
                account_id=msg.account_id,
                chat_id=msg.chat_id,
                message_id=item.source_message_id or msg.message_id,
                kind=item.kind,
                cache_path=str(path),
                mime=mime,
                origin=item.origin,
            )
            n += 1
        return n

    async def recent_for(self, msg: InboundMessage, *, seconds: float = 1800, limit: int = 3) -> list[MediaItem]:
        """同一发送者刚发过、还没分析的缓存图片，用于“先发图再叫 bot”。"""
        if self.db is None:
            return []
        try:
            rows = self.db.query(
                """
                SELECT e.event_at, e.sender_qq, e.raw, m.kind, m.cache_path, m.mime, m.message_id
                FROM episodes e
                JOIN media_assets m
                  ON m.account_id = e.account_id
                 AND m.chat_id = e.chat_id
                 AND m.message_id = CAST(json_extract(e.raw, '$.message_id') AS TEXT)
                WHERE e.account_id = ? AND e.chat_id = ? AND e.sender_qq = ?
                  AND e.event_at < ? AND e.event_at >= ?
                  AND COALESCE(json_extract(e.raw, '$.media_analyzed'), 0) = 0
                  AND (e.text LIKE '%[图片]%' OR e.text LIKE '%[表情]%')
                ORDER BY e.event_at DESC LIMIT ?
                """,
                [msg.account_id, msg.chat_id, msg.sender_qq,
                 float(msg.event_at or 0), float(msg.event_at or 0) - max(1, seconds), max(1, limit)],
            )
        except Exception as e:  # noqa: BLE001
            log.debug("查最近媒体失败：%s", e)
            return []
        out: list[MediaItem] = []
        seen: set[str] = set()
        for r in rows:
            path = str(r["cache_path"] or "")
            mid = str(r["message_id"] or "")
            if not mid or mid in seen or not path or not Path(path).is_file():
                continue
            seen.add(mid)
            out.append(MediaItem(
                kind=str(r["kind"] or "image"), file=path, cached_path=path,
                mime=str(r["mime"] or ""), origin="recent", source_message_id=mid,
            ))
        return out

    def mark_analyzed(self, msg: InboundMessage, items: list[MediaItem]) -> None:
        if self.db is None:
            return
        for item in items:
            mid = str(item.source_message_id or "")
            if not mid:
                continue
            try:
                self.db.execute(
                    "UPDATE episodes SET raw = json_set(COALESCE(raw, '{}'), '$.media_analyzed', 1) "
                    "WHERE account_id = ? AND chat_id = ? "
                    "AND CAST(json_extract(raw, '$.message_id') AS TEXT) = ?",
                    [msg.account_id, msg.chat_id, mid],
                )
            except Exception as e:  # noqa: BLE001
                log.debug("标记媒体已分析失败：%s", e)

    async def enrich(
        self,
        msg: InboundMessage,
        *,
        include_video: bool = True,
        only_video: bool = False,
    ) -> str:
        """下载并理解媒体，返回追加到当前消息的文本。失败不阻断聊天。"""
        if not self.enabled or not getattr(msg, "media", None):
            return ""
        if not only_video:
            await self.cache(msg)
        notes: list[str] = []
        for item in msg.media:
            if only_video and item.kind != "video":
                continue
            if not include_video and item.kind == "video":
                continue
            if not self.kind_enabled(item.kind):
                continue
            try:
                data, mime = await self._download(msg, item)
            except Exception as e:  # noqa: BLE001
                log.warning("媒体下载失败（%s）：%s", item.kind, e)
                notes.append(f"【{self._label(item.kind)}：下载失败】")
                continue
            if not data:
                continue
            if item.kind in ("image", "sticker"):
                if not bool(self._get("media.image_enabled", True)):
                    continue
                desc = await self._vision(data, mime or item.mime, sticker=item.kind == "sticker")
                notes.append(f"【{self._label(item.kind)}】{desc or '没有识别结果'}")
            elif item.kind == "voice":
                if not bool(self._get("media.voice_enabled", True)):
                    continue
                text = await self._asr(data, mime or "audio/ogg")
                notes.append(f"【语音转写】{text}" if text else "【语音：未配置语音识别或识别为空】")
            elif item.kind == "video":
                if not bool(self._get("media.video_enabled", True)):
                    continue
                notes.append(await self._video(data, mime or "video/mp4"))
        return "\n".join(n for n in notes if n)

    @staticmethod
    def _label(kind: str) -> str:
        return {"image": "图片", "sticker": "表情包", "voice": "语音", "video": "视频"}.get(kind, "媒体")

    async def _download(self, msg: InboundMessage, item: MediaItem) -> tuple[bytes, str]:
        limit = int(self._get("media.max_mb", 20) or 20) * 1024 * 1024
        if item.cached_path and Path(item.cached_path).is_file():
            data = Path(item.cached_path).read_bytes()
            return data[:limit], _guess_mime(data, item.mime)
        raw_path = item.file or ""
        if item.url.startswith("base64://"):
            data = base64.b64decode(item.url[9:])
            return data[:limit], _guess_mime(data, item.mime)
        headers = {
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Novabot/0.1",
            "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",
            "Referer": "https://q.qq.com/",
        }
        errors = []
        if item.url.startswith(("http://", "https://")):
            for attempt in range(3):
                try:
                    async with httpx.AsyncClient(timeout=60, follow_redirects=True) as c, \
                            c.stream("GET", item.url, headers=headers) as r:
                        r.raise_for_status()
                        chunks = bytearray()
                        async for chunk in r.aiter_bytes(65536):
                            chunks.extend(chunk)
                            if len(chunks) > limit:
                                raise RuntimeError("媒体超过大小上限")
                        data = bytes(chunks)
                        ctype = r.headers.get("content-type", "")
                        return data, _guess_mime(data, ctype or item.mime)
                except Exception as e:  # noqa: BLE001
                    errors.append(str(e)[:160])
                    if attempt < 2:
                        await asyncio.sleep(0.6 * (attempt + 1))
        if raw_path and Path(raw_path).is_file():
            data = Path(raw_path).read_bytes()
            return data[:limit], _guess_mime(data, item.mime)
        if raw_path and raw_path.startswith(("http://", "https://")):
            try:
                async with httpx.AsyncClient(timeout=60, follow_redirects=True) as c:
                    r = await c.get(raw_path, headers=headers)
                    r.raise_for_status()
                    data = r.content
                    return data[:limit], _guess_mime(data, r.headers.get("content-type", "") or item.mime)
            except Exception as e:  # noqa: BLE001
                errors.append(str(e)[:160])
        raise RuntimeError("; ".join(errors) or "没有可下载的媒体地址")

    def _ffmpeg_bin(self) -> str:
        """解析可用的 ffmpeg：优先用户配置，其次系统 PATH，再兜底帮助中心一键补装的 imageio-ffmpeg。"""
        cfg = str(self._get("media.ffmpeg_path", "") or "").strip()
        if cfg and cfg.lower() != "ffmpeg":
            return cfg
        import shutil as _shutil

        found = _shutil.which("ffmpeg")
        if found:
            return found
        try:
            import imageio_ffmpeg  # type: ignore[import-not-found]

            exe = imageio_ffmpeg.get_ffmpeg_exe()
            if exe and Path(exe).is_file():
                return str(exe)
        except Exception:  # noqa: BLE001
            pass
        return cfg or "ffmpeg"

    # ---------- 视觉 ----------
    async def _prepare_vision_data(self, data: bytes, mime: str) -> tuple[bytes, str]:
        """统一转成适中尺寸的 JPEG，避免大图直接把视觉模型顶爆。"""
        if Image is not None and data:
            try:
                return await asyncio.to_thread(self._normalize_image, data)
            except Exception as e:  # noqa: BLE001
                log.debug("图片缩放失败，回退原图：%s", e)

        kind = (mime or "").lower()
        animated = kind in ("image/gif", "image/webp", "image/avif") or data.startswith((b"GIF8", b"RIFF"))
        if not animated:
            return data, mime or _guess_mime(data)
        ffmpeg = self._ffmpeg_bin()
        tmp = Path(tempfile.mkdtemp(prefix="pb-vision-"))
        try:
            src = tmp / "input.gif"
            src.write_bytes(data)
            out = tmp / "frame.jpg"
            proc = await asyncio.create_subprocess_exec(
                ffmpeg, "-y", "-loglevel", "error", "-i", str(src),
                "-frames:v", "1", "-vf", f"scale='min({VISION_MAX_SIDE},iw)':-2", str(out),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=_NO_WINDOW,
            )
            if await asyncio.wait_for(proc.wait(), timeout=30) == 0 and out.is_file():
                return out.read_bytes(), "image/jpeg"
        except Exception as e:  # noqa: BLE001
            log.debug("动图转静帧失败：%s", e)
        finally:
            import shutil

            shutil.rmtree(tmp, ignore_errors=True)
        return data, mime or _guess_mime(data)

    @staticmethod
    def _animated_contact_sheet(im) -> bytes | None:
        """把动图均匀抽 4~6 帧拼成一张图，让视觉模型看到动作变化，而不是只看第一帧。"""
        try:
            total = int(getattr(im, "n_frames", 1) or 1)
        except Exception:  # noqa: BLE001
            total = 1
        if total <= 1:
            return None
        count = min(6, total)
        indexes = [round(i * (total - 1) / (count - 1)) for i in range(count)] if count > 1 else [0]
        frames = []
        for idx in indexes:
            try:
                im.seek(idx)
                frame = im.convert("RGBA")
                bg = Image.new("RGB", frame.size, "white")
                bg.paste(frame, mask=frame.getchannel("A"))
                frame = bg
                frame.thumbnail((360, 360), Image.Resampling.LANCZOS)
                frames.append(frame.copy())
            except Exception:  # noqa: BLE001
                continue
        if not frames:
            return None
        cols = 3 if len(frames) > 2 else len(frames)
        rows = (len(frames) + cols - 1) // cols
        cw = max(f.width for f in frames)
        ch = max(f.height for f in frames)
        gap = 6
        sheet = Image.new("RGB", (cols * cw + (cols + 1) * gap, rows * ch + (rows + 1) * gap), "white")
        for i, frame in enumerate(frames):
            x = gap + (i % cols) * (cw + gap)
            y = gap + (i // cols) * (ch + gap)
            sheet.paste(frame, (x + (cw - frame.width) // 2, y + (ch - frame.height) // 2))
        sheet.thumbnail((VISION_MAX_SIDE, VISION_MAX_SIDE), Image.Resampling.LANCZOS)
        out = BytesIO()
        sheet.save(out, "JPEG", quality=88, optimize=True, progressive=False)
        return out.getvalue()

    @staticmethod
    def _normalize_image(data: bytes) -> tuple[bytes, str]:
        im = Image.open(BytesIO(data))
        sheet = MediaService._animated_contact_sheet(im)
        if sheet is not None:
            return sheet, "image/jpeg"
        im.seek(0)
        im = ImageOps.exif_transpose(im)
        im.thumbnail((VISION_MAX_SIDE, VISION_MAX_SIDE), Image.Resampling.LANCZOS)
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            rgba = im.convert("RGBA")
            bg = Image.new("RGB", rgba.size, "white")
            bg.paste(rgba, mask=rgba.getchannel("A"))
            im = bg
        else:
            im = im.convert("RGB")
        out = BytesIO()
        im.save(out, "JPEG", quality=88, optimize=True, progressive=False)
        raw = out.getvalue()
        if len(raw) > 3 * 1024 * 1024:
            im.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
            out = BytesIO()
            im.save(out, "JPEG", quality=80, optimize=True, progressive=False)
            raw = out.getvalue()
        return raw, "image/jpeg"

    async def _vision(self, data: bytes, mime: str, *, sticker: bool = False, kind: str = "image") -> str:
        prompt = ("这是一个 QQ 表情包。\n" if sticker else "") + VISION_PROMPT
        return await self.vision_text(data, mime, prompt, kind=kind)

    def _vision_mode(self, kind: str) -> str:
        per = str(self._get(f"media.{kind}_vision_mode", "") or "").strip()
        return per or str(self._get("media.vision_mode", "dsh") or "dsh")

    def _kind_value(self, kind: str, name: str, default=None):
        value = self._get(f"media.{kind}_vision_{name}", None)
        if value not in (None, ""):
            return value
        return self._get(f"media.vision_{name}", default)

    @staticmethod
    def _is_local_ollama(base_url: str) -> bool:
        low = str(base_url or "").strip().lower()
        return low.startswith(("http://127.0.0.1:11434", "http://localhost:11434", "http://[::1]:11434"))

    async def vision_text(
        self, data: bytes, mime: str, prompt: str, *,
        max_tokens: int = 500, kind: str = "image", ocr: bool = False,
    ) -> str:
        """给视觉模型一段自定义 prompt，返回文本。"""
        mode = self._vision_mode(kind)
        if mode == "off":
            return "视觉读取已关闭"
        data, mime = await self._prepare_vision_data(data, mime)
        mime = mime or _guess_mime(data)
        if mode in ("dsh", "chat"):
            platform_vision = getattr(self.llm, "vision", None)
            if callable(platform_vision):
                try:
                    text = await platform_vision(data, mime, prompt, max_tokens=max_tokens)
                    if text:
                        return str(text).strip()
                except Exception as e:  # noqa: BLE001
                    log.warning("平台识图失败：%s", e)
                    return "平台识图失败"
        if mode == "dsh":
            dsh_ep = self._dsh_vision_endpoint()
            if dsh_ep and time.monotonic() < self._dsh_fail_until.get(dsh_ep, 0.0):
                log.debug("DSH 视觉处于退避窗口，直接走备用视觉接口：%s", dsh_ep)
            else:
                try:
                    text = await self._dsh_vision(data, mime, prompt, max_tokens=max_tokens)
                    if dsh_ep:
                        self._dsh_fail_until.pop(dsh_ep, None)
                    if text:
                        return str(text).strip()
                except Exception as e:  # noqa: BLE001
                    if dsh_ep and (
                        isinstance(e, (httpx.ConnectError, OSError))
                        or "All connection attempts failed" in str(e)
                        or "connect" in str(e).lower()
                    ):
                        self._dsh_fail_until[dsh_ep] = time.monotonic() + 60.0
                    log.warning("DSH 视觉失败，回退单独视觉接口：%s", e)
        cfg = self._vision_config(mode, kind)
        if cfg is None:
            return "未配置视觉模型"
        base, key, model = cfg
        b64 = base64.b64encode(data).decode()
        payload = {
            "model": model,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": prompt},
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}"}},
                ],
            }],
            "max_tokens": max(VISION_MIN_TOKENS, int(max_tokens)),
            "temperature": 0.1,
        }
        try:
            async with httpx.AsyncClient(timeout=90) as c:
                headers = {"Content-Type": "application/json"}
                if key:
                    headers["Authorization"] = f"Bearer {key}"
                r = await c.post(base.rstrip("/") + "/chat/completions", json=payload, headers=headers)
                if r.status_code != 200:
                    log.warning("视觉接口 HTTP %s（%s / %s）：%s", r.status_code, base, model, (r.text or "")[:300])
                    return f"视觉接口 HTTP {r.status_code}"
                msg = ((r.json().get("choices") or [{}])[0].get("message") or {})
                text = msg.get("content") or ""
                if isinstance(text, list):
                    text = "".join(x.get("text", "") for x in text if isinstance(x, dict))
                cleaned = str(text).strip()
                return await self._with_ocr(data, mime, cleaned) if ocr else cleaned
        except Exception as e:  # noqa: BLE001
            log.warning("视觉识别失败：%s", e)
            return "视觉识别失败"

    async def _with_ocr(self, data: bytes, mime: str, text: str) -> str:
        # 不再额外拉起本地 Ollama 视觉模型做二次 OCR，直接返回平台/视觉模型识别文本。
        _ = (data, mime)
        return str(text or "").strip()

    async def _ocr_text(self, data: bytes, mime: str) -> str:
        """本地 Qwen OCR：只提取文字，调用后立即卸载模型。"""
        cfg = self._vision_config("custom", "image")
        if cfg is None:
            return ""
        base, key, model = cfg
        payload = {
            "model": model,
            "messages": [{
                "role": "user",
                "content": [
                    {"type": "text", "text": "逐字抄写图片中所有可见文字，保留换行。只输出文字；没有文字就输出“没有文字”。"},
                    {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{base64.b64encode(data).decode()}"}},
                ],
            }],
            "max_tokens": OCR_MIN_TOKENS,
            "temperature": 0,
            "keep_alive": "0s",
        }
        try:
            async with httpx.AsyncClient(timeout=120) as c:
                headers = {"Content-Type": "application/json"}
                if key:
                    headers["Authorization"] = f"Bearer {key}"
                r = await c.post(base.rstrip("/") + "/chat/completions", json=payload, headers=headers)
                if r.status_code != 200:
                    return ""
                msg = ((r.json().get("choices") or [{}])[0].get("message") or {})
                text = msg.get("content") or ""
                if isinstance(text, list):
                    text = "".join(x.get("text", "") for x in text if isinstance(x, dict))
                return str(text).strip()
        except Exception as e:  # noqa: BLE001
            log.debug("本地 OCR 失败：%s", e)
            return ""

    def _dsh_vision_endpoint(self) -> str:
        endpoint = str(getattr(self.llm, "endpoint", "") or self._get("llm.agent_endpoint", "") or "").strip()
        if not endpoint:
            return ""
        base = endpoint.rstrip("/")
        if base.endswith("/chat"):
            base = base[:-5]
        if not base.endswith("/vision"):
            base = base.rstrip("/") + "/vision"
        return base

    async def _dsh_vision(self, data: bytes, mime: str, prompt: str, *, max_tokens: int = 500) -> str:
        """把图片直接交给当前 DSH Agent 的模型。"""
        base = self._dsh_vision_endpoint()
        if not base:
            raise RuntimeError("没有 DSH endpoint")
        token = str(getattr(self.llm, "token", "") or self._get("llm.agent_token", "") or "").strip()
        headers = {"Content-Type": "application/json"}
        if token:
            headers["Authorization"] = f"Bearer {token}"
            headers["X-Platform-Token"] = token
        payload = {
            "prompt": prompt,
            "image": {"data": base64.b64encode(data).decode(), "mimeType": mime or "image/jpeg"},
            "max_tokens": max(VISION_MIN_TOKENS, int(max_tokens)),
            "temperature": 0.1,
        }
        vision_model = str(self._get("media.dsh_vision_model", "") or "").strip()
        vision_provider = str(self._get("media.dsh_vision_provider", "") or "").strip()
        if vision_model or vision_provider:
            payload["model"] = {}
            if vision_provider:
                payload["model"]["provider"] = vision_provider
            if vision_model:
                payload["model"]["model"] = vision_model
        async with httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=3.0)) as c:
            r = await c.post(base, json=payload, headers=headers)
        if r.status_code != 200:
            raise RuntimeError(f"DSH 视觉 HTTP {r.status_code}")
        return str(r.json().get("reply") or "").strip()

    def _vision_config(self, mode: str, kind: str = "image"):
        if mode in ("custom", "chat", "dsh"):
            custom = str(self._kind_value(kind, "base_url", "") or "").strip()
            if custom and (mode == "custom" or not self._is_local_ollama(custom)):
                model = str(self._kind_value(kind, "model", "") or "").strip()
                if not model:
                    return None
                return custom, str(self._kind_value(kind, "api_key", "") or ""), model
        if mode in ("custom", "chat", "dsh"):
            # 没有单独的视觉接口时，回退到全局视觉模型；平台模式不自动回退本地 Ollama。
            base = str(self._get("media.vision_base_url", "") or "").strip()
            model = str(self._get("media.vision_model", "") or "").strip()
            if base and model and (mode == "custom" or not self._is_local_ollama(base)):
                return base, str(self._get("media.vision_api_key", "") or ""), model
        if mode == "chat":
            # OpenAI 兼容的聊天适配器可以直接复用 base_url/model
            base = str(getattr(self.llm, "base_url", "") or "").strip()
            model = str(getattr(self.llm, "model", "") or "").strip()
            if base and model:
                return base, str(getattr(self.llm, "api_key", "") or ""), model
        return None

    # ---------- 语音 ----------
    async def _prepare_asr_audio(self, data: bytes, mime: str) -> tuple[bytes, str]:
        """尽量把 QQ 语音条（amr/silk/ogg 等）统一转为 16k 单声道 wav，方便平台直接听取。"""
        low = (mime or "").split(";")[0].lower()
        if low in ("audio/wav", "audio/x-wav", "audio/mpeg", "audio/mp3") or (
            data[:4] == b"RIFF" and data[8:12] == b"WAVE"
        ):
            return data, ("audio/wav" if data[:4] == b"RIFF" else (low or "audio/mpeg"))
        ffmpeg = self._ffmpeg_bin()
        tmp = Path(tempfile.mkdtemp(prefix="pb-asr-norm-"))
        try:
            src = tmp / ("voice" + (mimetypes.guess_extension(low or "audio/ogg") or ".ogg"))
            src.write_bytes(data)
            wav = tmp / "voice.wav"
            conv = await asyncio.create_subprocess_exec(
                ffmpeg, "-y", "-loglevel", "error", "-i", str(src),
                "-vn", "-ac", "1", "-ar", "16000", str(wav),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=_NO_WINDOW,
            )
            if await asyncio.wait_for(conv.wait(), timeout=60) == 0 and wav.is_file():
                return wav.read_bytes(), "audio/wav"
        except Exception as e:  # noqa: BLE001
            log.debug("音频转 wav 失败，回退原始音频：%s", e)
        finally:
            import shutil

            shutil.rmtree(tmp, ignore_errors=True)
        return data, low or _guess_mime(data, "audio/ogg")

    async def _asr_http(self, data: bytes, mime: str) -> str:
        base = str(self._get("media.asr_base_url", "") or "").strip()
        if not base:
            return ""
        model = str(self._get("media.asr_model", "whisper-1") or "whisper-1")
        language = str(self._get("media.asr_language", "zh") or "zh")
        headers = {}
        key = str(self._get("media.asr_api_key", "") or "")
        if key:
            headers["Authorization"] = f"Bearer {key}"
        ext = mimetypes.guess_extension(mime or "audio/ogg") or ".ogg"
        try:
            async with httpx.AsyncClient(timeout=120) as c:
                r = await c.post(
                    base.rstrip("/") + "/audio/transcriptions",
                    headers=headers,
                    data={"model": model, "language": language},
                    files={"file": (f"voice{ext}", data, mime or "audio/ogg")},
                )
                if r.status_code == 200:
                    return str(r.json().get("text") or "").strip()[:1000]
                log.warning("语音识别 HTTP %s：%s", r.status_code, (r.text or "")[:200])
        except Exception as e:  # noqa: BLE001
            log.warning("语音识别接口失败：%s", e)
        return ""

    async def _asr(self, data: bytes, mime: str) -> str:
        mode = str(self._get("media.asr_mode", "platform") or "platform").strip().lower()
        if mode == "off":
            return ""
        language = str(self._get("media.asr_language", "zh") or "zh")
        if mode == "platform":
            platform_asr = getattr(self.llm, "transcribe", None)
            if callable(platform_asr):
                try:
                    audio_data, audio_mime = await self._prepare_asr_audio(data, mime)
                    return str(await platform_asr(audio_data, audio_mime, language=language) or "").strip()[:1000]
                except Exception as e:  # noqa: BLE001
                    log.warning("平台语音识别失败：%s", e)
                    return ""
            # 当前平台不直接支持听语音时，仅尝试外部接口，不再自动拉起本机 faster-whisper。
            return await self._asr_http(data, mime)
        if mode == "custom":
            return await self._asr_http(data, mime)
        if mode == "local":
            return await self._asr_local(data, mime)
        return ""

    async def _asr_local(self, data: bytes, mime: str) -> str:
        """本地 faster-whisper：先转 16k wav，再调用用户配置的 Python 脚本。"""
        python = str(self._get("media.asr_local_python", "") or "").strip()
        script = str(self._get("media.asr_local_script", "") or "").strip()
        if not python or not script or not Path(python).is_file() or not Path(script).is_file():
            return ""
        ffmpeg = self._ffmpeg_bin()
        tmp = Path(tempfile.mkdtemp(prefix="pb-asr-"))
        try:
            src = tmp / ("voice" + (mimetypes.guess_extension(mime or "audio/ogg") or ".ogg"))
            src.write_bytes(data)
            wav = tmp / "voice.wav"
            try:
                conv = await asyncio.create_subprocess_exec(
                    ffmpeg, "-y", "-loglevel", "error", "-i", str(src),
                    "-vn", "-ac", "1", "-ar", "16000", str(wav),
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=_NO_WINDOW,
                )
                ok = await asyncio.wait_for(conv.wait(), timeout=60) == 0 and wav.is_file()
            except Exception:  # noqa: BLE001
                ok = False
            target = wav if ok else src
            proc = await asyncio.create_subprocess_exec(
                python, script, str(target),
                stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE,
                creationflags=_NO_WINDOW,
            )
            out, err = await asyncio.wait_for(proc.communicate(), timeout=180)
            if proc.returncode != 0:
                log.warning("本地语音识别失败：%s", (err or b"")[-300:].decode("utf-8", "ignore"))
                return ""
            return out.decode("utf-8", "ignore").strip()[:1000]
        except Exception as e:  # noqa: BLE001
            log.warning("本地语音识别出错：%s", e)
            return ""
        finally:
            import shutil

            shutil.rmtree(tmp, ignore_errors=True)

    # ---------- 视频 ----------
    async def _video(self, data: bytes, mime: str) -> str:
        mode = self._vision_mode("video")
        if mode == "off":
            return "视频：视觉读取已关闭"
        if mode in ("dsh", "chat"):
            platform_watch = getattr(self.llm, "watch_video", None)
            if callable(platform_watch):
                try:
                    text = await platform_watch(data, mime or "video/mp4", VIDEO_PROMPT)
                    if text and str(text).strip():
                        return "视频：" + str(text).strip()
                    return "视频：平台看视频返回为空"
                except Exception as e:  # noqa: BLE001
                    log.warning("平台原生看视频失败（不回退本地模型）：%s", e)
                    return "视频：平台看视频失败"
        ffmpeg = self._ffmpeg_bin()
        frames = max(1, min(6, int(self._get("media.video_frames", 3) or 3)))
        tmp = Path(tempfile.mkdtemp(prefix="pb-video-"))
        video = tmp / ("input" + (mimetypes.guess_extension(mime) or ".mp4"))
        video.write_bytes(data)
        try:
            # 检查 ffmpeg
            probe = await asyncio.create_subprocess_exec(
                ffmpeg, "-version", stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=_NO_WINDOW
            )
            if await asyncio.wait_for(probe.wait(), timeout=15) != 0:
                return "视频：没有找到 ffmpeg，先装 ffmpeg 或填 media.ffmpeg_path"
            descriptions: list[str] = []
            for i in range(frames):
                out = tmp / f"frame{i}.jpg"
                # 取视频中段附近均匀抽帧
                sec = 1 + i * 2
                proc = await asyncio.create_subprocess_exec(
                    ffmpeg, "-y", "-loglevel", "error", "-ss", str(sec), "-i", str(video),
                    "-frames:v", "1", "-vf", "scale=640:-2", str(out),
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=_NO_WINDOW,
                )
                if await asyncio.wait_for(proc.wait(), timeout=30) == 0 and out.is_file():
                    descriptions.append(await self._vision(out.read_bytes(), "image/jpeg", kind="video"))
            if not descriptions:
                out0 = tmp / "frame_zero.jpg"
                proc0 = await asyncio.create_subprocess_exec(
                    ffmpeg, "-y", "-loglevel", "error", "-i", str(video),
                    "-frames:v", "1", "-vf", "scale=640:-2", str(out0),
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    creationflags=_NO_WINDOW,
                )
                if await asyncio.wait_for(proc0.wait(), timeout=30) == 0 and out0.is_file():
                    descriptions.append(await self._vision(out0.read_bytes(), "image/jpeg", kind="video"))
            audio = tmp / "audio.wav"
            proc = await asyncio.create_subprocess_exec(
                ffmpeg, "-y", "-loglevel", "error", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", str(audio),
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=_NO_WINDOW,
            )
            transcript = ""
            if await asyncio.wait_for(proc.wait(), timeout=60) == 0 and audio.is_file():
                transcript = await self._asr(audio.read_bytes(), "audio/wav")
            parts = [f"画面{idx + 1}：{d}" for idx, d in enumerate(descriptions) if d]
            if transcript:
                parts.append(f"音轨转写：{transcript}")
            return "视频：" + ("；".join(parts) if parts else "没有抽到可读内容")
        except Exception as e:  # noqa: BLE001
            log.warning("视频处理失败：%s", e)
            return "视频：处理失败"
        finally:
            import shutil

            shutil.rmtree(tmp, ignore_errors=True)
