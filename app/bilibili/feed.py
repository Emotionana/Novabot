"""视频来源与筛选。

五个来源：首页推荐、热门、关注动态、关键词搜索、指定 UP。
统一归一成同一个 dict，再交给 `filter()`。
"""

from __future__ import annotations

import html
import logging
import random
import re
import time

from .api import BiliWeb

log = logging.getLogger(__name__)

TAG_RE = re.compile(r"<[^>]+>")
MIN_SEC = 30
MAX_SEC = 40 * 60


def clean(text) -> str:
    return html.unescape(TAG_RE.sub("", str(text or ""))).strip()


def _int(value, default: int = 0) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def parse_clock(text) -> int | None:
    """'12:34' / '1:02:03' → 秒。"""
    raw = str(text or "").strip()
    if not raw:
        return None
    if not re.fullmatch(r"\d+:\d{1,2}(?::\d{1,2})?", raw):
        return None
    total = 0
    for part in raw.split(":"):
        total = total * 60 + int(part)
    return total


def norm_rcmd(item: dict) -> dict | None:
    if not isinstance(item, dict):
        return None
    if str(item.get("goto") or "") != "av":
        return None
    if item.get("business_info"):  # 广告位
        return None
    if _int(item.get("show_info"), 1) == 0:
        return None
    bvid = str(item.get("bvid") or "")
    if not bvid:
        return None
    owner = item.get("owner") or {}
    return {
        "bvid": bvid,
        "aid": _int(item.get("id")),
        "cid": _int(item.get("cid")),
        "title": clean(item.get("title")),
        "up_mid": str(owner.get("mid") or ""),
        "up_name": clean(owner.get("name")),
        "tid": _int(item.get("tid")),
        "tname": clean(item.get("tname")),
        "duration": _int(item.get("duration")),
        "pubdate": _int(item.get("pubdate")),
        "desc": "",
        "pic": str(item.get("pic") or ""),
        "stat": item.get("stat") or {},
    }


def norm_hot(item: dict) -> dict | None:
    if not isinstance(item, dict):
        return None
    bvid = str(item.get("bvid") or "")
    if not bvid:
        return None
    owner = item.get("owner") or {}
    return {
        "bvid": bvid,
        "aid": _int(item.get("aid")),
        "cid": _int(item.get("cid")),
        "title": clean(item.get("title")),
        "up_mid": str(owner.get("mid") or ""),
        "up_name": clean(owner.get("name")),
        "tid": _int(item.get("tid")),
        "tname": clean(item.get("tname")),
        "duration": _int(item.get("duration")),
        "pubdate": _int(item.get("pubdate")),
        "desc": clean(item.get("desc")),
        "pic": str(item.get("pic") or ""),
        "stat": item.get("stat") or {},
    }


def norm_search(item: dict) -> dict | None:
    if not isinstance(item, dict):
        return None
    bvid = str(item.get("bvid") or "")
    if not bvid:
        return None
    return {
        "bvid": bvid,
        "aid": _int(item.get("aid")),
        "cid": 0,
        "title": clean(item.get("title")),
        "up_mid": str(item.get("mid") or ""),
        "up_name": clean(item.get("author")),
        "tid": _int(item.get("typeid")),
        "tname": clean(item.get("typename")),
        "duration": parse_clock(item.get("duration")) or 0,
        "pubdate": _int(item.get("pubdate")),
        "desc": clean(item.get("description")),
        "pic": str(item.get("pic") or ""),
        "stat": {"view": _int(item.get("play"))},
    }


def norm_follow(item: dict) -> dict | None:
    """关注动态：结构最深，字段缺就放弃这条，不要崩。"""
    if not isinstance(item, dict):
        return None
    try:
        modules = item.get("modules") or {}
        archive = ((modules.get("module_dynamic") or {}).get("major") or {}).get("archive") or {}
    except AttributeError:
        return None
    bvid = str(archive.get("bvid") or "")
    if not bvid:
        return None
    author = modules.get("module_author") or {}
    return {
        "bvid": bvid,
        "aid": _int(archive.get("aid")),
        "cid": 0,
        "title": clean(archive.get("title")),
        "up_mid": str(author.get("mid") or ""),
        "up_name": clean(author.get("name")),
        "tid": 0,
        "tname": "",
        "duration": parse_clock(archive.get("duration_text")) or 0,
        "pubdate": _int(author.get("pub_ts")),
        "desc": clean(archive.get("desc")),
        "pic": str(archive.get("cover") or ""),
        "stat": {},
    }


def norm_up(item: dict) -> dict | None:
    if not isinstance(item, dict):
        return None
    bvid = str(item.get("bvid") or "")
    if not bvid:
        return None
    return {
        "bvid": bvid,
        "aid": _int(item.get("aid")),
        "cid": 0,
        "title": clean(item.get("title")),
        "up_mid": str(item.get("mid") or ""),
        "up_name": "",
        "tid": _int(item.get("typeid")),
        "tname": "",
        "duration": parse_clock(item.get("length")) or 0,
        "pubdate": _int(item.get("created")),
        "desc": clean(item.get("description")),
        "pic": str(item.get("pic") or ""),
        "stat": {"view": _int(item.get("play"))},
    }


class Feed:
    """一次会话取一页候选，不做缓存（推荐流本来就每次不同）。"""

    def __init__(self, web: BiliWeb | None, store, account_id: str, cfg):
        self.web = web
        self.store = store
        self.account_id = account_id
        self.cfg = cfg

    async def gather(self) -> list[dict]:
        if self.web is None:
            return []
        items: list[dict] = []
        for source in self.cfg.sources_list():
            try:
                items += await self._by_source(source)
            except Exception as e:  # noqa: BLE001
                log.debug("取 B 站视频源 %s 失败：%s", source, e)
        return self.filter(items)

    async def _by_source(self, source: str) -> list[dict]:
        if source == "rcmd":
            return await self._rcmd()
        if source == "hot":
            return await self._hot()
        if source == "follow":
            return await self._follow()
        if source == "search":
            return await self._search()
        if source == "up":
            return await self._up()
        return []

    async def _rcmd(self, ps: int = 12) -> list[dict]:
        payload = await self.web.get(
            "/x/web-interface/wbi/index/top/feed/rcmd",
            {
                "fresh_type": 4,
                "ps": ps,
                "fresh_idx": random.randint(1, 4),
                "fresh_idx_1h": 1,
                "fetch_row": ps,
                "web_location": 1430650,
                "feed_version": "V8",
            },
            wbi=True,
        )
        items = (payload.get("data") or {}).get("item") or []
        return [v for v in (norm_rcmd(x) for x in items) if v]

    async def _hot(self) -> list[dict]:
        payload = await self.web.get(
            "/x/web-interface/ranking/v2", {"rid": 0, "type": "all"}
        )
        items = (payload.get("data") or {}).get("list") or []
        return [v for v in (norm_hot(x) for x in items) if v]

    async def _follow(self) -> list[dict]:
        payload = await self.web.get(
            "/x/polymer/web-dynamic/v1/feed/all",
            {"type": "video", "page": 1, "timezone_offset": -480},
            wbi=True,
        )
        items = (payload.get("data") or {}).get("items") or []
        return [v for v in (norm_follow(x) for x in items) if v]

    async def _search(self) -> list[dict]:
        out: list[dict] = []
        keywords = list(self.cfg.search_keywords)[:2]
        for keyword in keywords:
            payload = await self.web.get(
                "/x/web-interface/wbi/search/type",
                {"search_type": "video", "keyword": keyword, "page": 1},
                wbi=True,
            )
            items = (payload.get("data") or {}).get("result") or []
            out += [v for v in (norm_search(x) for x in items) if v]
        return out

    async def _up(self) -> list[dict]:
        out: list[dict] = []
        for uid in list(self.cfg.follow_uids)[:2]:
            payload = await self.web.get(
                "/x/space/wbi/arc/search",
                {"mid": uid, "ps": 6, "pn": 1, "order": "pubdate"},
                wbi=True,
            )
            vlist = (((payload.get("data") or {}).get("list") or {}).get("vlist")) or []
            out += [v for v in (norm_up(x) for x in vlist) if v]
        return out

    # ---------- 筛选 ----------

    def filter(self, items: list[dict]) -> list[dict]:
        cfg = self.cfg
        now = time.time()
        seen: set[str] = set()
        out: list[dict] = []
        for video in items:
            bvid = video.get("bvid") or ""
            if not bvid or bvid in seen:
                continue
            seen.add(bvid)
            duration = int(video.get("duration") or 0)
            if duration and not (MIN_SEC <= duration <= MAX_SEC):
                continue
            if video.get("tid") and int(video["tid"]) in cfg.block_tids:
                continue
            text = f"{video.get('title') or ''} {video.get('desc') or ''}"
            if any(word and word in text for word in cfg.block_keywords):
                continue
            if self.store.seen_recently(self.account_id, bvid, days=cfg.retention_days):
                continue
            video["_up_count"] = self.store.up_recent_count(
                self.account_id, str(video.get("up_mid") or ""), days=7
            )
            video["_taken_at"] = now
            out.append(video)

        # 同一个 UP 出现太多次就排后面，避免一直刷到同一个人
        out.sort(key=lambda v: (v["_up_count"] >= 2, random.random()))
        return out

    @staticmethod
    def plan(candidates: list[dict], count: int) -> list[dict]:
        """从候选里挑 count 条，轮流取不同 UP，避免一次会话全是同一个人。"""
        by_up: dict[str, list[dict]] = {}
        for video in candidates:
            by_up.setdefault(str(video.get("up_mid") or ""), []).append(video)
        ups = list(by_up)
        random.shuffle(ups)
        picked: list[dict] = []
        while len(picked) < count:
            progressed = False
            for up in ups:
                if len(picked) >= count:
                    break
                if by_up[up]:
                    picked.append(by_up[up].pop(0))
                    progressed = True
            if not progressed:
                break
        return picked
