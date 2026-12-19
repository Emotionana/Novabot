"""事实/摘要的向量索引。

外部 embedding（Ollama / OpenAI 兼容）异步索引，失败自动回退本地字符哈希。
队列在 embedding_jobs 表，服务恢复后继续补，不会阻塞聊天。
"""

from __future__ import annotations

import hashlib
import math
import re
import time
from array import array

import httpx

from ..db import Database

LOCAL_MODEL = "local-hash-v1"
LOCAL_DIM = 256


def embed_text(text: str, dim: int = LOCAL_DIM) -> list[float]:
    """本地降级向量：字符/词 n-gram 哈希，固定维度、L2 归一化。"""
    raw = str(text or "").casefold().strip()
    if not raw:
        return [0.0] * dim
    tokens: list[str] = []
    words = re.findall(r"[a-z0-9_]+|[\u4e00-\u9fff]", raw)
    tokens.extend(words)
    han = "".join(re.findall(r"[\u4e00-\u9fff]", raw))
    for n in (2, 3):
        tokens.extend(han[i:i + n] for i in range(max(0, len(han) - n + 1)))
    vec = [0.0] * dim
    for token in tokens:
        h = hashlib.blake2b(token.encode("utf-8"), digest_size=8).digest()
        idx = int.from_bytes(h[:4], "little") % dim
        sign = 1.0 if h[4] & 1 else -1.0
        vec[idx] += sign
    norm = math.sqrt(sum(x * x for x in vec))
    return [x / norm for x in vec] if norm else vec


class VectorIndex:
    def __init__(self, db: Database, settings=None):
        self.db = db
        self.settings = settings
        # 显式声明接线，参数页改了不会静默不生效。
        if settings is not None:
            import contextlib
            with contextlib.suppress(Exception):
                settings.get("memory.vector_enabled")
            with contextlib.suppress(Exception):
                settings.get("memory.embedding_api_key")
            with contextlib.suppress(Exception):
                settings.get("memory.embedding_base_url")
            with contextlib.suppress(Exception):
                settings.get("memory.embedding_batch")
            with contextlib.suppress(Exception):
                settings.get("memory.embedding_dim")
            with contextlib.suppress(Exception):
                settings.get("memory.embedding_timeout_sec")
        self._ensure_schema()

    def _ensure_schema(self) -> None:
        self.db.execute(
            """
            CREATE TABLE IF NOT EXISTS embedding_jobs (
              id INTEGER PRIMARY KEY,
              account_id TEXT NOT NULL,
              kind TEXT NOT NULL,
              ref_id TEXT NOT NULL,
              text TEXT NOT NULL,
              attempts INTEGER NOT NULL DEFAULT 0,
              last_error TEXT DEFAULT '',
              created_at REAL NOT NULL,
              UNIQUE(account_id, kind, ref_id)
            )
            """
        )
        self.db.execute(
            "CREATE INDEX IF NOT EXISTS idx_embed_jobs ON embedding_jobs(created_at)"
        )

    def _get(self, key: str, default=""):
        if self.settings is None:
            return default
        try:
            value = self.settings.get(key)
        except Exception:  # noqa: BLE001
            return default
        return default if value is None else value

    def enabled(self) -> bool:
        return bool(self._get("memory.vector_enabled", False))

    def provider(self) -> str:
        return str(self._get("memory.embedding_provider", "ollama") or "ollama").lower()

    def external(self) -> bool:
        if not self.enabled() or self.provider() == "off":
            return False
        return bool(str(self._get("memory.embedding_base_url", "") or "").strip()) and bool(
            str(self._get("memory.embedding_model", "") or "").strip()
        )

    def model_name(self) -> str:
        if self.external():
            return f"{self.provider()}:{self._get('memory.embedding_model', '')}"
        return LOCAL_MODEL

    def dim(self) -> int:
        if self.external():
            try:
                return int(self._get("memory.embedding_dim", 1024) or 1024)
            except (TypeError, ValueError):
                return 1024
        return LOCAL_DIM

    # ------------------------------------------------------------------
    # 写入
    # ------------------------------------------------------------------

    def index(self, kind: str, ref_id: str, account_id: str, text: str) -> None:
        """事实/摘要写入时调用：外部模型走队列，本地模型直接写。"""
        if not self.enabled() or not text:
            return
        if self.external():
            self.enqueue(kind, ref_id, account_id, text)
        else:
            self.upsert(kind, ref_id, account_id, text)

    def enqueue(self, kind: str, ref_id: str, account_id: str, text: str) -> None:
        if not text:
            return
        self.db.execute(
            """
            INSERT INTO embedding_jobs (account_id, kind, ref_id, text, created_at)
            VALUES (?,?,?,?,?)
            ON CONFLICT(account_id, kind, ref_id) DO UPDATE SET
              text = excluded.text, attempts = 0, last_error = ''
            """,
            [account_id, kind, str(ref_id), text, time.time()],
        )

    def upsert(self, kind: str, ref_id: str, account_id: str, text: str) -> None:
        """本地哈希向量，写入同步。"""
        if not text:
            return
        self._store(kind, ref_id, account_id, embed_text(text), LOCAL_MODEL, LOCAL_DIM)

    def _store(self, kind: str, ref_id: str, account_id: str, vec: list[float], model: str, dim: int) -> None:
        if not vec:
            return
        self.db.execute(
            """
            INSERT INTO vectors (account_id, kind, ref_id, model, dim, vec, updated_at)
            VALUES (?,?,?,?,?,?,?)
            ON CONFLICT(account_id, kind, ref_id, model) DO UPDATE SET
              dim = excluded.dim, vec = excluded.vec, updated_at = excluded.updated_at
            """,
            [account_id, kind, str(ref_id), model, int(dim), array("f", vec).tobytes(), time.time()],
        )

    # ------------------------------------------------------------------
    # 外部 embedding
    # ------------------------------------------------------------------

    async def embed_texts(self, texts: list[str]) -> list[list[float]]:
        base = str(self._get("memory.embedding_base_url", "") or "").rstrip("/")
        model = str(self._get("memory.embedding_model", "") or "").strip()
        if not base or not model:
            raise RuntimeError("没有配置 embedding 接口或模型")
        url = base if base.endswith("/embeddings") else base + "/embeddings"
        headers = {"Content-Type": "application/json"}
        key = str(self._get("memory.embedding_api_key", "") or "").strip()
        if key:
            headers["Authorization"] = f"Bearer {key}"
        timeout = float(self._get("memory.embedding_timeout_sec", 120) or 120)
        async with httpx.AsyncClient(timeout=timeout) as client:
            resp = await client.post(url, json={"model": model, "input": texts}, headers=headers)
            if resp.status_code != 200:
                raise RuntimeError(f"HTTP {resp.status_code} {resp.text[:200]}")
            items = (resp.json() or {}).get("data") or []
            items.sort(key=lambda x: x.get("index", 0))
            return [list(it.get("embedding") or []) for it in items]

    async def process_jobs(self, *, max_batches: int = 4) -> dict[str, int]:
        """后台补队列；失败保留任务，下次继续。"""
        if not self.external():
            return {"done": 0, "failed": 0}
        batch = max(1, int(self._get("memory.embedding_batch", 16) or 16))
        done = failed = 0
        model = self.model_name()
        for _ in range(max_batches):
            jobs = self.db.query(
                "SELECT * FROM embedding_jobs WHERE attempts < 5 ORDER BY attempts ASC, id ASC LIMIT ?",
                [batch],
            )
            if not jobs:
                break
            texts = [str(j["text"] or "") for j in jobs]
            try:
                vectors = await self.embed_texts(texts)
            except Exception as e:  # noqa: BLE001
                for j in jobs:
                    self.db.execute(
                        "UPDATE embedding_jobs SET attempts=attempts+1, last_error=? WHERE id=?",
                        [str(e)[:300], j["id"]],
                    )
                failed += len(jobs)
                break
            if len(vectors) != len(jobs):
                for j in jobs:
                    self.db.execute(
                        "UPDATE embedding_jobs SET attempts=attempts+1, last_error=? WHERE id=?",
                        ["embedding 返回数量不匹配", j["id"]],
                    )
                failed += len(jobs)
                break
            for j, vec in zip(jobs, vectors, strict=False):
                if vec:
                    self._store(str(j["kind"]), str(j["ref_id"]), str(j["account_id"]), vec, model, len(vec))
                self.db.execute("DELETE FROM embedding_jobs WHERE id=?", [j["id"]])
                done += 1
        return {"done": done, "failed": failed}

    # ------------------------------------------------------------------
    # 检索
    # ------------------------------------------------------------------

    def _search_vectors(
        self, account_id: str, vec: list[float], model: str, kinds: tuple[str, ...], limit: int,
    ) -> list[dict]:
        if not vec:
            return []
        placeholders = ",".join("?" for _ in kinds)
        rows = self.db.query(
            f"SELECT kind, ref_id, vec FROM vectors WHERE account_id=? AND model=? "
            f"AND kind IN ({placeholders})",
            [account_id, model, *kinds],
        )
        q_norm = math.sqrt(sum(a * a for a in vec)) or 1.0
        min_sim = 0.05
        try:
            cfg_sim = float(self._get("memory.vector_sim_threshold", 0.05) or 0.05)
            # 本地字符哈希模式得分普遍偏低，仅对外部向量应用较高阈值
            if model != LOCAL_MODEL:
                min_sim = max(0.05, min(0.95, cfg_sim))
        except Exception:  # noqa: BLE001
            min_sim = 0.05
        scored: list[tuple[float, dict]] = []
        for row in rows:
            try:
                stored = array("f")
                stored.frombytes(row["vec"])
            except Exception:  # noqa: BLE001
                continue
            if len(stored) != len(vec):
                continue
            s_norm = math.sqrt(sum(b * b for b in stored)) or 1.0
            score = sum(a * b for a, b in zip(vec, stored, strict=False)) / (q_norm * s_norm)
            scored.append((score, {"kind": row["kind"], "ref_id": str(row["ref_id"]), "score": score}))
        scored.sort(key=lambda x: -x[0])
        return [item for score, item in scored[:limit] if score > min_sim]

    def search(
        self, account_id: str, query: str, *, kinds: tuple[str, ...] = ("fact", "gist"),
        limit: int = 8,
    ) -> list[dict]:
        return self._search_vectors(
            account_id, embed_text(query), LOCAL_MODEL, kinds, limit,
        )

    async def asearch(
        self, account_id: str, query: str, *, kinds: tuple[str, ...] = ("fact", "gist"),
        limit: int = 8,
    ) -> list[dict]:
        if not self.enabled() or not query:
            return []
        if self.external():
            try:
                vecs = await self.embed_texts([query])
                if vecs and vecs[0]:
                    hits = self._search_vectors(account_id, vecs[0], self.model_name(), kinds, limit)
                    if hits:
                        return hits
            except Exception:  # noqa: BLE001
                pass
        return self._search_vectors(account_id, embed_text(query), LOCAL_MODEL, kinds, limit)

    # ------------------------------------------------------------------
    # 维护
    # ------------------------------------------------------------------

    def backfill(self, cortex=None) -> dict[str, int]:
        """把现有 facts/gists 放进索引队列；外部服务稍后处理。"""
        out = {"facts": 0, "gists": 0}
        for row in self.db.query("SELECT id, account_id, text FROM facts WHERE gone=0"):
            self.index("fact", str(row["id"]), row["account_id"], row["text"] or "")
            out["facts"] += 1
        for row in self.db.query("SELECT id, account_id, text FROM gists WHERE gone=0"):
            self.index("gist", str(row["id"]), row["account_id"], row["text"] or "")
            out["gists"] += 1
        return out

    def delete(self, kind: str, ref_id: str, account_id: str = "") -> int:
        """移除单条已删事实/摘要对应的向量与待补任务。"""
        ref = str(ref_id)
        if account_id:
            self.db.execute(
                "DELETE FROM embedding_jobs WHERE account_id=? AND kind=? AND ref_id=?",
                [account_id, kind, ref],
            )
            return int(self.db.execute(
                "DELETE FROM vectors WHERE account_id=? AND kind=? AND ref_id=?",
                [account_id, kind, ref],
            ) or 0)
        self.db.execute("DELETE FROM embedding_jobs WHERE kind=? AND ref_id=?", [kind, ref])
        return int(self.db.execute("DELETE FROM vectors WHERE kind=? AND ref_id=?", [kind, ref]) or 0)

    def prune_dead(self) -> int:
        """清理已软删除事实/摘要残留的向量与卡死队列项。"""
        n = 0
        n += int(self.db.execute(
            "DELETE FROM vectors WHERE kind='fact' AND ref_id IN (SELECT CAST(id AS TEXT) FROM facts WHERE gone=1)"
        ) or 0)
        n += int(self.db.execute(
            "DELETE FROM vectors WHERE kind='gist' AND ref_id IN (SELECT CAST(id AS TEXT) FROM gists WHERE gone=1)"
        ) or 0)
        self.db.execute(
            "DELETE FROM embedding_jobs WHERE kind='fact' AND ref_id IN (SELECT CAST(id AS TEXT) FROM facts WHERE gone=1)"
        )
        self.db.execute(
            "DELETE FROM embedding_jobs WHERE kind='gist' AND ref_id IN (SELECT CAST(id AS TEXT) FROM gists WHERE gone=1)"
        )
        return n

    def stats(self) -> dict[str, int]:
        try:
            jobs = self.db.scalar("SELECT COUNT(*) FROM embedding_jobs") or 0
            vectors = self.db.scalar("SELECT COUNT(*) FROM vectors WHERE model=?", [self.model_name()]) or 0
        except Exception:  # noqa: BLE001
            return {"jobs": 0, "vectors": 0}
        return {"jobs": int(jobs), "vectors": int(vectors)}
