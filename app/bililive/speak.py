"""直播说话：TTS → 缓存 → 音频总线。

复用 `VoiceService.preview()`（它绕过聊天里的语音开关），
所以音色、参考音、引擎都和人格卡里配的一致。
"""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import logging
import time
from pathlib import Path

from .audio import apply_volume, wav_to_pcm

log = logging.getLogger(__name__)

MAX_CACHE = 400


class Speaker:
    def __init__(self, hub):
        self.hub = hub

    # ---------- 缓存 ----------

    def _cache_dir(self) -> Path:
        root = Path(getattr(self.hub.db, "path", ".")).parent
        path = root / "modules" / "live" / "cache"
        path.mkdir(parents=True, exist_ok=True)
        return path

    def _key(self, text: str, voice: str) -> str:
        return hashlib.sha1(f"{voice}|{text}".encode()).hexdigest()

    # ---------- 合成 ----------

    async def render(self, account_id: str, text: str) -> tuple[bytes, str, int, bool]:
        """返回 (wav 字节, 缓存 key, 耗时毫秒, 是否命中缓存)。"""
        cfg = self.hub.config(account_id)
        voice = self.hub.voice
        if voice is None:
            raise ValueError("语音服务没起来（检查语音引擎）")
        text = str(text or "").strip()
        if not text:
            raise ValueError("没有文本")
        key = self._key(text, cfg.tts_voice)
        started = time.time()

        cached = self.hub.store.cache_get(key)
        if cached and cached.get("path"):
            path = Path(cached["path"])
            if path.is_file():
                return path.read_bytes(), key, int((time.time() - started) * 1000), True

        wav, _meta = await voice.preview(
            text=text,
            account_id=account_id,
            chat_id=f"live:{cfg.room_id}",
            ref_id=cfg.tts_voice,
        )
        elapsed = int((time.time() - started) * 1000)
        try:
            path = self._cache_dir() / f"{key}.wav"
            path.write_bytes(wav)
            self.hub.store.cache_put(key, text=text, voice=cfg.tts_voice,
                                     path=str(path), ms=0)
            self._trim_cache()
        except Exception as e:  # noqa: BLE001
            log.debug("写 TTS 缓存失败：%s", e)
        return wav, key, elapsed, False

    def _trim_cache(self) -> None:
        try:
            if self.hub.store.cache_size() <= MAX_CACHE:
                return
            rows = self.hub.db.query(
                "SELECT key, path FROM live_cache ORDER BY created_at ASC LIMIT 50"
            )
            for row in rows:
                with contextlib.suppress(Exception):
                    Path(row["path"]).unlink(missing_ok=True)
                self.hub.db.execute("DELETE FROM live_cache WHERE key = ?", [row["key"]])
        except Exception as e:  # noqa: BLE001
            log.debug("清理 TTS 缓存失败：%s", e)

    # ---------- 说话 ----------

    async def say(self, account_id: str, text: str, *, source: str = "manual",
                  latency_ms: int | None = None, count_reply: bool = True) -> dict:
        cfg = self.hub.config(account_id)
        text = str(text or "").strip()[:120]
        started = time.time()
        wav, key, synth_ms, cached = await self.render(account_id, text)
        pcm, frames = wav_to_pcm(wav, samplerate=self.hub.audio.bus.samplerate)
        if not frames:
            raise ValueError("合成出来是空的")
        ms = int(frames * 1000 / self.hub.audio.bus.samplerate)

        if abs(cfg.volume - 1.0) > 1e-3:
            import numpy as np

            data = np.frombuffer(pcm, dtype=np.int16).reshape(-1, 1)
            pcm = apply_volume(data, cfg.volume).tobytes()

        self.hub.audio.ensure(cfg)
        queued = self.hub.audio.bus.push(pcm)
        streamer = getattr(self.hub, "streamers", {}).get(account_id)
        if streamer is not None and streamer.running:
            streamer.set_subtitle(text)
        session = self.hub.sessions.get(account_id)
        if session is not None and session.obs is not None and session.obs.connected:
            with contextlib.suppress(RuntimeError):
                asyncio.create_task(session.obs.set_text(text))
        if str(getattr(self.hub.audio, "active_mode", "")) == "cable" and not getattr(
            self.hub.audio, "_verified", True
        ):
            with contextlib.suppress(RuntimeError):
                asyncio.create_task(self.hub.audio.verify())

        session = self.hub.sessions.get(account_id)
        if session is not None:
            try:
                self.hub.store.bump_session(session.id, "spoken_sec", ms / 1000)
                if count_reply:
                    self.hub.store.bump_session(session.id, "reply_count")
            except Exception:  # noqa: BLE001
                pass
        total_ms = latency_ms if latency_ms is not None else int((time.time() - started) * 1000)
        try:
            self.hub.store.add_reply(
                account_id, session.id if session else "", danmaku_id=0,
                text=text, audio_path=str(self._cache_dir() / f"{key}.wav"),
                audio_ms=ms, latency_ms=total_ms,
                status=source,
            )
        except Exception as e:  # noqa: BLE001
            log.debug("写直播回复记录失败：%s", e)

        return {
            "ok": True,
            "text": text,
            "ms": ms,
            "synth_ms": synth_ms,
            "latency_ms": total_ms,
            "queued_ms": queued,
            "cached": cached,
        }
