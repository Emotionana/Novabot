"""直播模块的数据层：直播间绑定、场次、弹幕、回复、TTS 缓存。

弹幕量很大，所以按「保留天数 + 每账号最多 N 条」双重截断。
"""

from __future__ import annotations

import json
import time

SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS live_room (
      account_id TEXT PRIMARY KEY,
      room_id TEXT NOT NULL DEFAULT '',
      uid TEXT NOT NULL DEFAULT '',
      uname TEXT NOT NULL DEFAULT '',
      title TEXT NOT NULL DEFAULT '',
      area_id INTEGER NOT NULL DEFAULT 0,
      is_live INTEGER NOT NULL DEFAULT 0,
      bound_at REAL NOT NULL DEFAULT 0,
      checked_at REAL NOT NULL DEFAULT 0,
      extra_json TEXT NOT NULL DEFAULT '{}'
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS live_session (
      id TEXT PRIMARY KEY,
      account_id TEXT NOT NULL,
      room_id TEXT NOT NULL DEFAULT '',
      mode TEXT NOT NULL DEFAULT 'assist',
      started_at REAL NOT NULL,
      ended_at REAL NOT NULL DEFAULT 0,
      peak_online INTEGER NOT NULL DEFAULT 0,
      danmaku_count INTEGER NOT NULL DEFAULT 0,
      reply_count INTEGER NOT NULL DEFAULT 0,
      spoken_sec REAL NOT NULL DEFAULT 0,
      status TEXT NOT NULL DEFAULT 'running',
      error TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS live_danmaku (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      account_id TEXT NOT NULL,
      session_id TEXT NOT NULL DEFAULT '',
      uid TEXT NOT NULL DEFAULT '',
      uname TEXT NOT NULL DEFAULT '',
      text TEXT NOT NULL DEFAULT '',
      kind TEXT NOT NULL DEFAULT 'danmaku',
      price INTEGER NOT NULL DEFAULT 0,
      score INTEGER NOT NULL DEFAULT 0,
      handled INTEGER NOT NULL DEFAULT 0,
      created_at REAL NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS live_reply (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      account_id TEXT NOT NULL,
      session_id TEXT NOT NULL DEFAULT '',
      danmaku_id INTEGER NOT NULL DEFAULT 0,
      text TEXT NOT NULL DEFAULT '',
      audio_path TEXT NOT NULL DEFAULT '',
      audio_ms INTEGER NOT NULL DEFAULT 0,
      latency_ms INTEGER NOT NULL DEFAULT 0,
      status TEXT NOT NULL DEFAULT 'done',
      created_at REAL NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS live_cache (
      key TEXT PRIMARY KEY,
      text TEXT NOT NULL,
      voice TEXT NOT NULL DEFAULT '',
      path TEXT NOT NULL DEFAULT '',
      ms INTEGER NOT NULL DEFAULT 0,
      created_at REAL NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_live_danmaku_acc ON live_danmaku(account_id, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_live_reply_acc ON live_reply(account_id, id DESC)",
    "CREATE INDEX IF NOT EXISTS idx_live_session_acc ON live_session(account_id, started_at DESC)",
)


def ensure_schema(db) -> None:
    with db.tx():
        for sql in SCHEMA:
            db.execute(sql)


class Store:
    def __init__(self, db):
        self.db = db

    # ---------- 直播间 ----------

    def room(self, account_id: str) -> dict | None:
        row = self.db.query_one("SELECT * FROM live_room WHERE account_id = ?", [account_id])
        return dict(row) if row else None

    def save_room(self, account_id: str, *, room_id: str, uid: str = "", uname: str = "",
                  title: str = "", area_id: int = 0, is_live: int = 0) -> None:
        now = time.time()
        self.db.execute(
            "INSERT INTO live_room (account_id, room_id, uid, uname, title, area_id, is_live,"
            " bound_at, checked_at) VALUES (?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(account_id) DO UPDATE SET room_id=excluded.room_id, uid=excluded.uid,"
            " uname=excluded.uname, title=excluded.title, area_id=excluded.area_id,"
            " is_live=excluded.is_live, checked_at=excluded.checked_at",
            [account_id, str(room_id), str(uid), str(uname), str(title)[:200],
             int(area_id), int(is_live), now, now],
        )

    def touch_room(self, account_id: str, *, is_live: int, title: str = "") -> None:
        self.db.execute(
            "UPDATE live_room SET is_live = ?, checked_at = ?"
            + (", title = ?" if title else "")
            + " WHERE account_id = ?",
            ([int(is_live), time.time(), title, account_id] if title else [int(is_live), time.time(), account_id]),
        )

    # ---------- 场次 ----------

    def start_session(self, session_id: str, account_id: str, room_id: str, mode: str) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO live_session "
            "(id, account_id, room_id, mode, started_at, status) VALUES (?,?,?,?,?,?)",
            [session_id, account_id, room_id, mode, time.time(), "running"],
        )

    def finish_session(self, session_id: str, *, status: str = "done", error: str = "") -> None:
        self.db.execute(
            "UPDATE live_session SET ended_at = ?, status = ?, error = ? WHERE id = ?",
            [time.time(), status, str(error)[:300], session_id],
        )

    def bump_session(self, session_id: str, field: str, n: int = 1,
                     peak: int | None = None) -> None:
        allowed = {"danmaku_count", "reply_count", "spoken_sec", "peak_online"}
        if field not in allowed:
            raise ValueError(f"未知计数：{field}")
        if field == "spoken_sec":
            self.db.execute(
                "UPDATE live_session SET spoken_sec = spoken_sec + ? WHERE id = ?",
                [float(n), session_id],
            )
            return
        if field == "peak_online" and peak is not None:
            self.db.execute(
                "UPDATE live_session SET peak_online = MAX(peak_online, ?) WHERE id = ?",
                [int(peak), session_id],
            )
            return
        self.db.execute(
            f"UPDATE live_session SET {field} = {field} + ? WHERE id = ?",
            [int(n), session_id],
        )

    def last_session(self, account_id: str) -> dict | None:
        row = self.db.query_one(
            "SELECT * FROM live_session WHERE account_id = ? ORDER BY started_at DESC LIMIT 1",
            [account_id],
        )
        return dict(row) if row else None

    # ---------- 弹幕 ----------

    def add_danmaku(self, account_id: str, session_id: str, *, uid: str, uname: str,
                    text: str, kind: str = "danmaku", price: int = 0,
                    score: int = 0) -> int:
        return self.db.insert(
            "INSERT INTO live_danmaku (account_id, session_id, uid, uname, text, kind,"
            " price, score, handled, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            [account_id, session_id, str(uid), str(uname)[:60], str(text)[:500],
             kind, int(price), int(score), 0, time.time()],
        )

    def mark_handled(self, danmaku_id: int) -> None:
        self.db.execute("UPDATE live_danmaku SET handled = 1 WHERE id = ?", [int(danmaku_id)])

    def recent_danmaku(self, account_id: str, limit: int = 50) -> list[dict]:
        rows = self.db.query(
            "SELECT * FROM live_danmaku WHERE account_id = ? ORDER BY id DESC LIMIT ?",
            [account_id, max(1, min(200, int(limit)))],
        )
        return [dict(r) for r in rows]

    def count_danmaku(self, session_id: str) -> int:
        return int(self.db.scalar(
            "SELECT COUNT(*) FROM live_danmaku WHERE session_id = ?", [session_id], default=0
        ) or 0)

    # ---------- 回复 ----------

    def add_reply(self, account_id: str, session_id: str, *, danmaku_id: int, text: str,
                  audio_path: str = "", audio_ms: int = 0, latency_ms: int = 0,
                  status: str = "done") -> int:
        return self.db.insert(
            "INSERT INTO live_reply (account_id, session_id, danmaku_id, text, audio_path,"
            " audio_ms, latency_ms, status, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            [account_id, session_id, int(danmaku_id), str(text)[:500], audio_path,
             int(audio_ms), int(latency_ms), status, time.time()],
        )

    def recent_replies(self, account_id: str, limit: int = 30) -> list[dict]:
        rows = self.db.query(
            "SELECT * FROM live_reply WHERE account_id = ? ORDER BY id DESC LIMIT ?",
            [account_id, max(1, min(100, int(limit)))],
        )
        return [dict(r) for r in rows]

    # ---------- TTS 缓存 ----------

    def cache_get(self, key: str) -> dict | None:
        row = self.db.query_one("SELECT * FROM live_cache WHERE key = ?", [key])
        return dict(row) if row else None

    def cache_put(self, key: str, *, text: str, voice: str, path: str, ms: int) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO live_cache (key, text, voice, path, ms, created_at) "
            "VALUES (?,?,?,?,?,?)",
            [key, text[:200], voice, path, int(ms), time.time()],
        )

    def cache_size(self) -> int:
        return int(self.db.scalar("SELECT COUNT(*) FROM live_cache", default=0) or 0)

    # ---------- 清理 ----------

    def prune(self, account_id: str, retention_days: int, keep: int = 4000) -> int:
        cut = time.time() - max(1, int(retention_days)) * 86400
        removed = self.db.execute(
            "DELETE FROM live_danmaku WHERE account_id = ? AND created_at < ?",
            [account_id, cut],
        )
        # 再按条数兜底：留最新 keep 条
        self.db.execute(
            "DELETE FROM live_danmaku WHERE account_id = ? AND id NOT IN "
            "(SELECT id FROM live_danmaku WHERE account_id = ? ORDER BY id DESC LIMIT ?)",
            [account_id, account_id, int(keep)],
        )
        self.db.execute(
            "DELETE FROM live_reply WHERE account_id = ? AND created_at < ?",
            [account_id, time.time() - 30 * 86400],
        )
        return int(removed or 0)

    # ---------- 调试 ----------

    @staticmethod
    def dump_events(events: list[dict]) -> str:
        return json.dumps(events, ensure_ascii=False)[:1000]
