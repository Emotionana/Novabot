"""网络资源搜索、安全下载与网关智能分发服务。

核心原则：
1. 会话内只下单：enqueue_fetch 立即返回 job_id，所有下载与大文件上传全走后台异步队列，不阻塞聊天会话。
2. 智能分流：
   - 纯链接 -> send_to_chat
   - 图片 <= image_inline_mb（默认 5 MB）-> OneBot image 段直发
   - 视频 <= video_inline_mb（默认 20 MB）-> OneBot video 段直发
   - 大文件 / 超阈值媒体 / 文档压缩包 -> 落入 FileService 沙箱 outbox，走文件传输模块后台上传。
3. 群友大小上限：非主人超过 guest_max_mb（默认 50 MB）自动中止下载，直接发链接。
4. SSRF 防护：严格拦截内网/回环/保留地址。
"""

from __future__ import annotations

import asyncio
import contextlib
import html
import ipaddress
import logging
import mimetypes
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import quote_plus, unquote, urlparse

import httpx

from .file_service import FileService, safe_name

log = logging.getLogger(__name__)

_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
_VIDEO_SITE_HOSTS = (
    "bilibili.com",
    "b23.tv",
    "youtube.com",
    "youtu.be",
    "douyin.com",
    "tiktok.com",
    "vimeo.com",
    "x.com",
    "twitter.com",
)
_IMAGE_EXTS = {".jpg", ".jpeg", ".png", ".gif", ".webp", ".bmp"}
_VIDEO_EXTS = {".mp4", ".mov", ".webm", ".mkv", ".flv"}
_MAX_JOBS = 100
_CACHE_TTL_SEC = 86400.0

_SEMAPHORE: asyncio.Semaphore | None = None
_JOBS: dict[str, ResourceJob] = {}


def _get_semaphore() -> asyncio.Semaphore:
    global _SEMAPHORE
    if _SEMAPHORE is None:
        _SEMAPHORE = asyncio.Semaphore(3)
    return _SEMAPHORE


@dataclass
class ResourceJob:
    id: str
    account_id: str
    chat_id: str
    url: str
    kind: str
    title: str = ""
    is_owner: bool = False
    status: str = "queued"  # queued | downloading | sending | done | fallback_link | failed
    delivery: str = ""      # link | image | video | file
    size_bytes: int = 0
    file_name: str = ""
    error: str = ""
    created_at: float = field(default_factory=time.time)
    finished_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "account_id": self.account_id,
            "chat_id": self.chat_id,
            "url": self.url,
            "kind": self.kind,
            "title": self.title,
            "status": self.status,
            "delivery": self.delivery,
            "size_bytes": self.size_bytes,
            "size_mb": round(self.size_bytes / (1024 * 1024), 2) if self.size_bytes else 0.0,
            "file_name": self.file_name,
            "error": self.error,
            "created_at": self.created_at,
            "finished_at": self.finished_at,
        }


def _is_forbidden_ip(ip_str: str) -> bool:
    try:
        ip = ipaddress.ip_address(ip_str)
    except ValueError:
        return True
    return bool(
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
    )


def validate_public_url(url: str) -> tuple[bool, str]:
    """校验 URL 协议与目标地址，拦截内网/回环 SSRF。"""
    u = str(url or "").strip()
    if not u:
        return False, "URL 不能为空"
    parsed = urlparse(u)
    if parsed.scheme not in ("http", "https"):
        return False, f"仅支持 http/https 链接（收到：{parsed.scheme or '空'}）"
    host = (parsed.hostname or "").strip().lower()
    if not host:
        return False, "缺少有效主机名"
    if host in ("localhost", "localhost.localdomain") or host.endswith(".local") or host.endswith(".internal"):
        return False, f"禁止访问本机或内网地址：{host}"
    try:
        ip = ipaddress.ip_address(host)
        if _is_forbidden_ip(str(ip)):
            return False, f"禁止访问私有/回环 IP：{host}"
        return True, ""
    except ValueError:
        pass
    try:
        infos = socket.getaddrinfo(host, None)
        for info in infos:
            addr = info[4][0]
            if _is_forbidden_ip(addr):
                return False, f"域名解析指向内网地址，已拦截：{host}"
    except OSError:
        # 走代理时本机 DNS 可能无法直解外网域名，域名本身非内网字面量则放行给代理处理
        pass
    return True, ""


def _guess_kind(url: str, hint: str = "", content_type: str = "", filename: str = "") -> str:
    h = str(hint or "").strip().lower()
    if h in ("link", "image", "video", "file"):
        return h
    ct = str(content_type or "").lower()
    if ct.startswith("image/"):
        return "image"
    if ct.startswith("video/"):
        return "video"
    ext = Path(filename or urlparse(url).path).suffix.lower()
    if ext in _IMAGE_EXTS:
        return "image"
    if ext in _VIDEO_EXTS:
        return "video"
    host = (urlparse(url).hostname or "").lower()
    if any(host == d or host.endswith("." + d) for d in _VIDEO_SITE_HOSTS):
        return "video"
    return "file"


def _is_video_site(url: str) -> bool:
    host = (urlparse(url).hostname or "").lower()
    ext = Path(urlparse(url).path).suffix.lower()
    if ext in _VIDEO_EXTS or ext in _IMAGE_EXTS:
        return False
    return any(host == d or host.endswith("." + d) for d in _VIDEO_SITE_HOSTS)


def _strip_tags(raw: str) -> str:
    text = re.sub(r"<[^>]+>", " ", str(raw or ""))
    text = html.unescape(text)
    return re.sub(r"\s+", " ", text).strip()


def _parse_bing_web(html_text: str, limit: int) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for block in re.findall(r'<li class="b_algo"[\s\S]*?</li>', html_text):
        m_a = re.search(r'<h2[^>]*>[\s\S]*?<a[^>]+href="([^"]+)"[^>]*>([\s\S]*?)</a>', block)
        if not m_a:
            continue
        href = html.unescape(m_a.group(1)).strip()
        title = _strip_tags(m_a.group(2))
        if not href.startswith(("http://", "https://")) or href in seen:
            continue
        m_p = re.search(r"<p[^>]*>([\s\S]*?)</p>", block)
        snippet = _strip_tags(m_p.group(1)) if m_p else ""
        seen.add(href)
        out.append({"title": title[:120], "url": href, "snippet": snippet[:220], "kind": "link"})
        if len(out) >= limit:
            break
    return out


def _parse_bing_images(html_text: str, limit: int) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for m_raw in re.findall(r'm="(\{[^"]+\})"', html_text):
        try:
            obj = html.unescape(m_raw)
            m_url = re.search(r'"murl"\s*:\s*"([^"]+)"', obj)
            if not m_url:
                continue
            img_url = m_url.group(1).replace("\\/", "/")
            if not img_url.startswith(("http://", "https://")) or img_url in seen:
                continue
            m_t = re.search(r'"t"\s*:\s*"([^"]*)"', obj)
            title = (m_t.group(1) if m_t else "").strip() or "图片"
            seen.add(img_url)
            out.append({"title": title[:100], "url": img_url, "snippet": "", "kind": "image"})
            if len(out) >= limit:
                break
        except Exception:  # noqa: BLE001
            continue
    return out


def _parse_ddg_web(html_text: str, limit: int) -> list[dict[str, str]]:
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for m in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>([\s\S]*?)</a>', html_text):
        href = html.unescape(m.group(1)).strip()
        if "uddg=" in href:
            m_u = re.search(r"uddg=([^&]+)", href)
            if m_u:
                href = unquote(m_u.group(1))
        if not href.startswith(("http://", "https://")) or href in seen:
            continue
        title = _strip_tags(m.group(2))
        seen.add(href)
        out.append({"title": title[:120], "url": href, "snippet": "", "kind": "link"})
        if len(out) >= limit:
            break
    return out


class ResourceService:
    """网络资源搜索、异步下载与智能分流发送。"""

    def __init__(self, db, settings, gateway=None):
        self.db = db
        self.settings = settings
        self.gateway = gateway
        db_dir = Path(getattr(db, "path", "data/novabot.db")).parent if db is not None else Path("data")
        self.cache_dir = (db_dir / "resources_cache").resolve()
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        if self.settings is not None:
            with contextlib.suppress(Exception):
                self.settings.get("resources.enabled")
                self.settings.get("resources.image_inline_mb")
                self.settings.get("resources.video_inline_mb")
                self.settings.get("resources.guest_max_mb")
                self.settings.get("resources.owner_max_mb")

    def _setting(self, key: str, default=None):
        try:
            v = self.settings.get(key)
            return default if v is None else v
        except Exception:  # noqa: BLE001
            return default

    def _proxy(self) -> str:
        p = str(self._setting("llm.antigravity_proxy", "") or "").strip()
        return p or os.environ.get("HTTPS_PROXY") or os.environ.get("HTTP_PROXY") or ""

    def _limits(self, *, is_owner: bool) -> dict[str, float]:
        image_inline_mb = max(0.5, float(self._setting("resources.image_inline_mb", 5.0) or 5.0))
        video_inline_mb = max(1.0, float(self._setting("resources.video_inline_mb", 20.0) or 20.0))
        guest_max_mb = max(1.0, float(self._setting("resources.guest_max_mb", 50.0) or 50.0))
        owner_max_mb = max(guest_max_mb, float(self._setting("resources.owner_max_mb", 200.0) or 200.0))
        return {
            "image_inline_mb": image_inline_mb,
            "video_inline_mb": video_inline_mb,
            "max_mb": owner_max_mb if is_owner else guest_max_mb,
        }

    def cleanup_cache(self) -> None:
        cutoff = time.time() - _CACHE_TTL_SEC
        with contextlib.suppress(Exception):
            for p in self.cache_dir.glob("*"):
                if p.is_file() and p.stat().st_mtime < cutoff:
                    p.unlink(missing_ok=True)

    async def search_web(self, query: str, *, kind: str = "web", limit: int = 6) -> dict[str, Any]:
        """免 Key 多引擎搜索（Bing 优先，DuckDuckGo 兜底；支持 web / image / video / file）。"""
        q = str(query or "").strip()
        if not q:
            return {"ok": False, "error": "搜索词不能为空", "results": []}
        lim = max(1, min(int(limit or 6), 12))
        k = str(kind or "web").strip().lower()
        q_eff = q
        if k == "video" and not any(w in q.lower() for w in ("视频", "video", "bilibili", "youtube")):
            q_eff = f"{q} 视频"
        elif k == "file" and not any(w in q.lower() for w in ("下载", "pdf", "zip", "release", "download")):
            q_eff = f"{q} 下载"

        headers = {"User-Agent": _USER_AGENT, "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8"}
        proxy = self._proxy()
        results: list[dict[str, str]] = []
        source = ""

        # 1) 优先直连 Bing（国内免代理秒出），失败再走代理或 DuckDuckGo
        try:
            async with httpx.AsyncClient(timeout=10.0, follow_redirects=True, headers=headers) as cli:
                if k == "image":
                    r = await cli.get(f"https://cn.bing.com/images/search?q={quote_plus(q_eff)}&form=HDRSC2")
                    if r.status_code == 200:
                        results = _parse_bing_images(r.text, lim)
                        source = "bing_images"
                else:
                    r = await cli.get(f"https://cn.bing.com/search?q={quote_plus(q_eff)}")
                    if r.status_code == 200:
                        results = _parse_bing_web(r.text, lim)
                        source = "bing"
        except Exception as e:  # noqa: BLE001
            log.debug("Bing 搜索失败，尝试回退：%s", e)

        if not results:
            try:
                client_kwargs: dict[str, Any] = {"timeout": 12.0, "follow_redirects": True, "headers": headers}
                if proxy:
                    client_kwargs["proxy"] = proxy
                async with httpx.AsyncClient(**client_kwargs) as cli:
                    r = await cli.get(f"https://html.duckduckgo.com/html/?q={quote_plus(q_eff)}")
                    if r.status_code == 200:
                        results = _parse_ddg_web(r.text, lim)
                        source = "duckduckgo"
            except Exception as e:  # noqa: BLE001
                log.debug("DuckDuckGo 搜索失败：%s", e)

        return {"ok": True, "query": q, "kind": k, "source": source, "results": results}

    def enqueue_fetch(
        self,
        *,
        account_id: str,
        chat_id: str,
        url: str,
        kind: str = "auto",
        title: str = "",
        caption: str = "",
        is_owner: bool = False,
        file_name: str = "",
    ) -> dict[str, Any]:
        """提交后台异步下载与发送任务，立即返回 job_id，不阻塞会话。"""
        if not bool(self._setting("resources.enabled", True)):
            return {"ok": False, "error": "网络资源下载分发未启用"}
        ok, err = validate_public_url(url)
        if not ok:
            return {"ok": False, "error": err}
        if not chat_id:
            return {"ok": False, "error": "缺少目标 chat_id"}

        job_id = uuid.uuid4().hex[:10]
        resolved_kind = _guess_kind(url, hint="" if kind == "auto" else kind, filename=file_name)
        job = ResourceJob(
            id=job_id,
            account_id=str(account_id or "default"),
            chat_id=str(chat_id),
            url=str(url).strip(),
            kind=resolved_kind,
            title=str(title or "").strip(),
            is_owner=bool(is_owner),
            file_name=str(file_name or "").strip(),
        )
        _JOBS[job_id] = job
        while len(_JOBS) > _MAX_JOBS:
            oldest = next(iter(_JOBS))
            _JOBS.pop(oldest, None)

        asyncio.create_task(self._run_job(job, caption=str(caption or "").strip()))
        return {
            "ok": True,
            "job_id": job_id,
            "status": "queued",
            "kind": resolved_kind,
            "message": "已加入后台异步下载队列，完成后将自动通过网关发送（不占用当前会话）。",
        }

    def list_jobs(self, account_id: str = "", limit: int = 30) -> list[dict[str, Any]]:
        items = list(_JOBS.values())
        if account_id:
            items = [j for j in items if j.account_id == account_id]
        items.sort(key=lambda x: x.created_at, reverse=True)
        return [j.to_dict() for j in items[: max(1, min(limit, 100))]]

    async def _send_link_fallback(self, job: ResourceJob, reason: str = "") -> None:
        job.status = "fallback_link"
        job.delivery = "link"
        job.finished_at = time.time()
        if self.gateway is None:
            return
        lines = []
        if reason:
            lines.append(reason)
        if job.title:
            lines.append(job.title)
        lines.append(job.url)
        await self.gateway.send_to_chat(job.account_id, job.chat_id, "\n".join(lines))

    def _ffmpeg_bin(self) -> str:
        cfg = str(self._setting("media.ffmpeg_path", "") or "").strip()
        if cfg and cfg.lower() != "ffmpeg" and Path(cfg).is_file():
            return cfg
        found = shutil.which("ffmpeg")
        if found:
            return found
        try:
            import imageio_ffmpeg  # type: ignore[import-not-found]

            exe = imageio_ffmpeg.get_ffmpeg_exe()
            if exe and Path(exe).is_file():
                return str(exe)
        except Exception:  # noqa: BLE001
            pass
        return ""

    async def _download_via_ytdlp(
        self,
        url: str,
        max_mb: float,
        *,
        prefer_compact: bool = False,
    ) -> tuple[Path | None, str]:
        ytdlp = shutil.which("yt-dlp")
        if not ytdlp:
            venv_yt = Path(sys.executable).parent / ("yt-dlp.exe" if os.name == "nt" else "yt-dlp")
            if venv_yt.is_file():
                ytdlp = str(venv_yt)
        if not ytdlp:
            return None, "本机未安装 yt-dlp"
        out_tmpl = str(self.cache_dir / f"vid_{uuid.uuid4().hex[:8]}.%(ext)s")
        ffmpeg = self._ffmpeg_bin()
        if ffmpeg:
            if prefer_compact:
                fmt = (
                    "bestvideo[ext=mp4][height<=480]+bestaudio[ext=m4a]/"
                    "best[ext=mp4][height<=480]/"
                    "bestvideo[height<=720]+bestaudio/"
                    "best[height<=720]/best"
                )
            else:
                fmt = (
                    "bestvideo[ext=mp4][height<=1080]+bestaudio[ext=m4a]/"
                    "best[ext=mp4]/bestvideo+bestaudio/best"
                )
        else:
            if prefer_compact:
                fmt = "best[ext=mp4][height<=480]/best[ext=mp4]/best/bestvideo[ext=mp4][height<=480]"
            else:
                fmt = "best[ext=mp4]/best/bestvideo[ext=mp4]"

        args = [
            ytdlp,
            "--no-playlist",
            "--max-filesize", f"{int(max_mb)}M",
            "-f", fmt,
            "-o", out_tmpl,
        ]
        if ffmpeg:
            args += ["--ffmpeg-location", ffmpeg, "--merge-output-format", "mp4"]
        host = (urlparse(url).hostname or "").lower()
        if host.endswith(("bilibili.com", "b23.tv")):
            bili_cookie = str(self._setting("module.bili_cookie", "") or "").strip()
            if bili_cookie:
                args += ["--add-header", f"Cookie: {bili_cookie}"]
        proxy = self._proxy()
        if proxy:
            args += ["--proxy", proxy]
        args.append(url)
        kwargs: dict[str, Any] = {}
        if os.name == "nt":
            kwargs["creationflags"] = subprocess.CREATE_NO_WINDOW
        try:
            proc = await asyncio.create_subprocess_exec(
                *args,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                **kwargs,
            )
            _, err = await asyncio.wait_for(proc.communicate(), timeout=180)
            if proc.returncode != 0:
                return None, err.decode("utf-8", errors="replace").strip()[:240]
            prefix = Path(out_tmpl).name.split(".%", 1)[0]
            matches = sorted(
                (p for p in self.cache_dir.glob(f"{prefix}.*") if p.is_file() and not p.name.endswith(".part")),
                key=lambda p: p.stat().st_size,
                reverse=True,
            )
            if not matches:
                return None, "yt-dlp 未输出文件"
            picked = matches[0]
            # 清理可能残留的独立流碎片
            for extra in matches[1:]:
                with contextlib.suppress(Exception):
                    extra.unlink(missing_ok=True)
            return picked, ""
        except Exception as e:  # noqa: BLE001
            return None, str(e)[:200]

    async def download_for_watch(self, url: str, *, max_mb: float = 60.0) -> dict[str, Any]:
        """同步拉取公开视频到本地缓存，供模型原生观看（不直接发回 QQ）。"""
        if not bool(self._setting("resources.enabled", True)):
            return {"ok": False, "error": "网络资源拉取未启用"}
        ok, err = validate_public_url(url)
        if not ok:
            return {"ok": False, "error": err}
        self.cleanup_cache()
        cap_mb = max(5.0, float(max_mb or 60.0))
        local_path: Path | None = None
        ct = ""
        dl_err = ""
        if _is_video_site(url):
            local_path, dl_err = await self._download_via_ytdlp(url, max_mb=cap_mb, prefer_compact=True)
            if local_path is not None:
                ct = mimetypes.guess_type(local_path.name)[0] or "video/mp4"
        else:
            tmp_job = ResourceJob(
                id=uuid.uuid4().hex[:10],
                account_id="",
                chat_id="",
                url=str(url).strip(),
                kind="video",
            )
            local_path, ct, dl_err = await self._download_http(tmp_job, int(cap_mb * 1024 * 1024))
        if local_path is None or not local_path.is_file():
            if dl_err.startswith("TOO_LARGE:"):
                mb = dl_err.split(":", 1)[1]
                return {"ok": False, "error": f"视频体积过大（{mb} MB，上限 {cap_mb:.0f} MB）"}
            return {"ok": False, "error": dl_err or "视频下载失败"}
        size_bytes = local_path.stat().st_size
        size_mb = round(size_bytes / (1024 * 1024), 2)
        if size_bytes > int(cap_mb * 1.25 * 1024 * 1024):
            with contextlib.suppress(Exception):
                local_path.unlink(missing_ok=True)
            return {"ok": False, "error": f"视频体积过大（{size_mb} MB，上限 {cap_mb:.0f} MB）"}
        mime = ct or mimetypes.guess_type(local_path.name)[0] or "video/mp4"
        return {
            "ok": True,
            "path": str(local_path),
            "mime": mime,
            "size_bytes": size_bytes,
            "size_mb": size_mb,
            "file_name": local_path.name,
        }

    async def _download_http(self, job: ResourceJob, max_bytes: int) -> tuple[Path | None, str, str]:
        """流式下载直链，返回 (local_path, content_type, error_reason)。"""
        parsed = urlparse(job.url)
        referer = f"{parsed.scheme}://{parsed.netloc}/"
        headers = {"User-Agent": _USER_AGENT, "Referer": referer}
        proxy = self._proxy()
        client_kwargs: dict[str, Any] = {"timeout": httpx.Timeout(120.0, connect=15.0), "follow_redirects": True, "headers": headers}
        if proxy:
            client_kwargs["proxy"] = proxy

        async with httpx.AsyncClient(**client_kwargs) as cli, cli.stream("GET", job.url) as resp:
            if resp.status_code >= 400:
                return None, "", f"HTTP {resp.status_code}"
            # 防止 302 跳转到内网地址
            ok, ssrf_err = validate_public_url(str(resp.url))
            if not ok:
                return None, "", ssrf_err
            ct = (resp.headers.get("content-type") or "").split(";")[0].strip().lower()
            cl_raw = resp.headers.get("content-length")
            if cl_raw and cl_raw.isdigit() and int(cl_raw) > max_bytes:
                mb = int(cl_raw) / (1024 * 1024)
                return None, ct, f"TOO_LARGE:{mb:.1f}"

            # 推断文件名与扩展名
            fname = job.file_name
            if not fname:
                cd = resp.headers.get("content-disposition") or ""
                m_fn = re.search(r'filename\*?=(?:UTF-8\'\')?"?([^";]+)"?', cd, re.I)
                if m_fn:
                    fname = unquote(m_fn.group(1)).strip()
            if not fname:
                fname = Path(unquote(urlparse(str(resp.url)).path)).name
            if not fname or "." not in fname:
                ext = mimetypes.guess_extension(ct) or (".jpg" if ct.startswith("image/") else (".mp4" if ct.startswith("video/") else ".bin"))
                if ext == ".jpe":
                    ext = ".jpg"
                fname = (safe_name(job.title or fname or f"res_{job.id}") + ext)
            else:
                fname = safe_name(fname, fallback=f"res_{job.id}")

            tmp_path = self.cache_dir / f"{job.id}_{fname}"
            written = 0
            try:
                with tmp_path.open("wb") as f:
                    async for chunk in resp.aiter_bytes(chunk_size=65536):
                        written += len(chunk)
                        if written > max_bytes:
                            f.close()
                            tmp_path.unlink(missing_ok=True)
                            mb = written / (1024 * 1024)
                            return None, ct, f"TOO_LARGE:{mb:.1f}"
                        f.write(chunk)
            except Exception as e:  # noqa: BLE001
                tmp_path.unlink(missing_ok=True)
                return None, ct, str(e)[:200]
            job.file_name = fname
            return tmp_path, ct, ""

    async def _run_job(self, job: ResourceJob, *, caption: str = "") -> None:
        self.cleanup_cache()
        limits = self._limits(is_owner=job.is_owner)
        max_mb = limits["max_mb"]
        max_bytes = int(max_mb * 1024 * 1024)

        if job.kind == "link":
            await self._send_link_fallback(job, caption)
            return

        async with _get_semaphore():
            job.status = "downloading"
            local_path: Path | None = None
            ct = ""
            err = ""
            if _is_video_site(job.url):
                local_path, err = await self._download_via_ytdlp(job.url, max_mb)
                if local_path is not None:
                    job.kind = "video"
                    job.file_name = safe_name(job.file_name or local_path.name, fallback=f"video_{job.id}.mp4")
            else:
                local_path, ct, err = await self._download_http(job, max_bytes)

            if local_path is None or not local_path.is_file():
                if err.startswith("TOO_LARGE:"):
                    actual_mb = err.split(":", 1)[1]
                    await self._send_link_fallback(
                        job,
                        f"资源约 {actual_mb} MB，超过当前上限（{max_mb:.0f} MB），直接发链接给你：",
                    )
                    return
                # 视频站或下载失败时平滑回退发链接，不让用户干等
                job.error = err or "下载失败"
                await self._send_link_fallback(
                    job,
                    f"未能直接下载该资源（{job.error}），原链接发给你：",
                )
                return

            size = local_path.stat().st_size
            job.size_bytes = size
            size_mb = size / (1024 * 1024)
            if size > max_bytes:
                local_path.unlink(missing_ok=True)
                await self._send_link_fallback(
                    job,
                    f"资源 {size_mb:.1f} MB 超过当前上限（{max_mb:.0f} MB），直接发链接给你：",
                )
                return

            job.kind = _guess_kind(job.url, hint=job.kind, content_type=ct, filename=local_path.name)
            job.status = "sending"
            if self.gateway is None:
                job.status = "done"
                job.finished_at = time.time()
                return

            try:
                # 1) 小图片（<= 5 MB）直接发 image 段
                if job.kind == "image" and size_mb <= limits["image_inline_mb"]:
                    ok = await self.gateway.send_media_to_chat(
                        job.account_id, job.chat_id, kind="image", path=str(local_path), caption=caption
                    )
                    if ok:
                        job.delivery = "image"
                        job.status = "done"
                        job.finished_at = time.time()
                        return

                # 2) 短视频（<= 20 MB 且为常见视频格式）直接发 video 段
                if job.kind == "video" and size_mb <= limits["video_inline_mb"] and local_path.suffix.lower() in _VIDEO_EXTS:
                    ok = await self.gateway.send_media_to_chat(
                        job.account_id, job.chat_id, kind="video", path=str(local_path), caption=caption
                    )
                    if ok:
                        job.delivery = "video"
                        job.status = "done"
                        job.finished_at = time.time()
                        return

                # 3) 大文件 / 超阈值视频与图片 / 压缩包与文档 -> 走 FileService 安全校验与文件传输模块，不占会话！
                fs = FileService(self.db, self.settings, job.account_id)
                out_name = safe_name(job.file_name or local_path.name, fallback=f"file_{job.id}")
                try:
                    if str(self._setting("files.send_to", "all") or "").strip().lower() == "off":
                        raise ValueError("文件传输发送未开启")
                    fs._check_name(out_name)
                    if fs._get("files.scan_secrets", True):
                        fs._scan_secrets(out_name, local_path.read_bytes()[:2 * 1024 * 1024])
                except Exception as sec_err:  # noqa: BLE001
                    job.error = str(sec_err)[:160]
                    await self._send_link_fallback(job, f"文件未通过安全校验（{job.error}），原链接发给你：")
                    return
                dest = fs.outbox / out_name
                if dest.exists():
                    dest = fs.outbox / f"{dest.stem}_{job.id[:4]}{dest.suffix}"
                shutil.copy2(local_path, dest)
                ok = await self.gateway.send_file_to_chat(job.account_id, job.chat_id, str(dest), dest.name)
                if ok:
                    job.delivery = "file"
                    job.status = "done"
                    job.finished_at = time.time()
                    return
                job.error = "网关文件上传失败"
                await self._send_link_fallback(job, "文件传输发送失败，原链接发给你：")
            except Exception as e:  # noqa: BLE001
                job.error = str(e)[:200]
                log.warning("资源发送失败（%s）：%s", job.id, e)
                await self._send_link_fallback(job, f"发送失败（{job.error}），原链接发给你：")
            finally:
                with contextlib.suppress(Exception):
                    local_path.unlink(missing_ok=True)
