"""B 站模块的数据层：凭据、见过的视频、动作日志、评论、配额、会话。

全部是新表，`CREATE TABLE IF NOT EXISTS`，不动 schema 版本、不做 ALTER。
"""

from __future__ import annotations

import json
import time

SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS bili_credential (
      account_id TEXT PRIMARY KEY,
      mid TEXT NOT NULL DEFAULT '',
      uname TEXT NOT NULL DEFAULT '',
      face TEXT NOT NULL DEFAULT '',
      sessdata TEXT NOT NULL DEFAULT '',
      bili_jct TEXT NOT NULL DEFAULT '',
      buvid3 TEXT NOT NULL DEFAULT '',
      buvid4 TEXT NOT NULL DEFAULT '',
      dedeuserid TEXT NOT NULL DEFAULT '',
      cookie_json TEXT NOT NULL DEFAULT '{}',
      status TEXT NOT NULL DEFAULT 'ok',
      note TEXT NOT NULL DEFAULT '',
      logged_in_at REAL NOT NULL DEFAULT 0,
      last_check_at REAL NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS bili_seen (
      account_id TEXT NOT NULL,
      bvid TEXT NOT NULL,
      aid INTEGER NOT NULL DEFAULT 0,
      cid INTEGER NOT NULL DEFAULT 0,
      title TEXT NOT NULL DEFAULT '',
      up_mid TEXT NOT NULL DEFAULT '',
      up_name TEXT NOT NULL DEFAULT '',
      tid INTEGER NOT NULL DEFAULT 0,
      duration INTEGER NOT NULL DEFAULT 0,
      pubdate INTEGER NOT NULL DEFAULT 0,
      source TEXT NOT NULL DEFAULT '',
      first_seen REAL NOT NULL DEFAULT 0,
      watch_sec INTEGER NOT NULL DEFAULT 0,
      last_action TEXT NOT NULL DEFAULT '',
      PRIMARY KEY (account_id, bvid)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS bili_action (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      account_id TEXT NOT NULL,
      bvid TEXT NOT NULL DEFAULT '',
      aid INTEGER NOT NULL DEFAULT 0,
      kind TEXT NOT NULL,
      payload TEXT NOT NULL DEFAULT '',
      ok INTEGER NOT NULL DEFAULT 1,
      code INTEGER NOT NULL DEFAULT 0,
      message TEXT NOT NULL DEFAULT '',
      created_at REAL NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS bili_comment (
      id INTEGER PRIMARY KEY AUTOINCREMENT,
      account_id TEXT NOT NULL,
      oid INTEGER NOT NULL DEFAULT 0,
      bvid TEXT NOT NULL DEFAULT '',
      rpid TEXT NOT NULL DEFAULT '',
      root_rpid TEXT NOT NULL DEFAULT '',
      parent_rpid TEXT NOT NULL DEFAULT '',
      text TEXT NOT NULL DEFAULT '',
      kind TEXT NOT NULL DEFAULT 'comment',
      status TEXT NOT NULL DEFAULT 'posted',
      created_at REAL NOT NULL,
      checked_at REAL NOT NULL DEFAULT 0,
      UNIQUE(account_id, rpid)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS bili_daily (
      account_id TEXT NOT NULL,
      day TEXT NOT NULL,
      watches INTEGER NOT NULL DEFAULT 0,
      likes INTEGER NOT NULL DEFAULT 0,
      comments INTEGER NOT NULL DEFAULT 0,
      replies INTEGER NOT NULL DEFAULT 0,
      errors INTEGER NOT NULL DEFAULT 0,
      PRIMARY KEY (account_id, day)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS bili_session (
      id TEXT PRIMARY KEY,
      account_id TEXT NOT NULL,
      started_at REAL NOT NULL,
      ends_at REAL NOT NULL,
      plan_json TEXT NOT NULL DEFAULT '{}',
      done INTEGER NOT NULL DEFAULT 0,
      status TEXT NOT NULL DEFAULT 'running'
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_bili_action_acc ON bili_action(account_id, created_at)",
    "CREATE INDEX IF NOT EXISTS idx_bili_seen_acc ON bili_seen(account_id, first_seen)",
    "CREATE INDEX IF NOT EXISTS idx_bili_comment_acc ON bili_comment(account_id, created_at)",
)

COUNTERS = ("watches", "likes", "comments", "replies", "errors")


def ensure_schema(db) -> None:
    with db.tx():
        for sql in SCHEMA:
            db.execute(sql)


class Store:
    def __init__(self, db):
        self.db = db

    # ---------- 凭据 ----------

    def get_credential(self, account_id: str) -> dict | None:
        row = self.db.query_one("SELECT * FROM bili_credential WHERE account_id = ?", [account_id])
        if row is None:
            return None
        data = dict(row)
        try:
            data["cookie"] = json.loads(data.get("cookie_json") or "{}")
        except Exception:  # noqa: BLE001
            data["cookie"] = {}
        return data

    def save_credential(self, account_id: str, *, mid: str, uname: str, face: str,
                        cookie: dict, buvid3: str = "", buvid4: str = "", status: str = "ok",
                        note: str = "") -> None:
        now = time.time()
        self.db.execute(
            "INSERT OR REPLACE INTO bili_credential "
            "(account_id, mid, uname, face, sessdata, bili_jct, buvid3, buvid4, dedeuserid,"
            " cookie_json, status, note, logged_in_at, last_check_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                account_id, str(mid), uname, face,
                str(cookie.get("SESSDATA") or ""),
                str(cookie.get("bili_jct") or ""),
                buvid3, buvid4,
                str(cookie.get("DedeUserID") or ""),
                json.dumps(cookie, ensure_ascii=False),
                status, note[:300], now, now,
            ],
        )

    def mark_credential(self, account_id: str, status: str, note: str = "") -> None:
        self.db.execute(
            "UPDATE bili_credential SET status = ?, note = ?, last_check_at = ? WHERE account_id = ?",
            [status, note[:300], time.time(), account_id],
        )

    def touch_credential(self, account_id: str, **fields) -> None:
        if not fields:
            return
        keys = [k for k in fields if k in {"uname", "face", "mid", "status", "note"}]
        if not keys:
            return
        sets = ", ".join(f"{k} = ?" for k in keys)
        values = [fields[k] for k in keys] + [time.time(), account_id]
        self.db.execute(
            f"UPDATE bili_credential SET {sets}, last_check_at = ? WHERE account_id = ?",
            values,
        )

    def delete_credential(self, account_id: str) -> None:
        self.db.execute("DELETE FROM bili_credential WHERE account_id = ?", [account_id])

    def account_ids(self) -> list[str]:
        rows = self.db.query(
            "SELECT account_id FROM bili_credential WHERE status != 'dead' ORDER BY account_id"
        )
        return [str(r["account_id"]) for r in rows]

    # ---------- 配额 ----------

    def daily(self, account_id: str, day: str) -> dict:
        row = self.db.query_one(
            "SELECT * FROM bili_daily WHERE account_id = ? AND day = ?", [account_id, day]
        )
        if row is None:
            return {"watches": 0, "likes": 0, "comments": 0, "replies": 0, "errors": 0}
        return {k: int(row[k] or 0) for k in COUNTERS}

    def bump(self, account_id: str, day: str, field: str, n: int = 1) -> int:
        if field not in COUNTERS:
            raise ValueError(f"未知计数：{field}")
        self.db.execute(
            "INSERT OR IGNORE INTO bili_daily (account_id, day) VALUES (?,?)",
            [account_id, day],
        )
        self.db.execute(
            f"UPDATE bili_daily SET {field} = {field} + ? WHERE account_id = ? AND day = ?",
            [int(n), account_id, day],
        )
        return int(self.db.scalar(
            f"SELECT {field} FROM bili_daily WHERE account_id = ? AND day = ?",
            [account_id, day], default=0,
        ) or 0)

    # ---------- 动作日志 ----------

    def log_action(self, account_id: str, kind: str, *, bvid: str = "", aid: int = 0,
                   payload: str = "", ok: bool = True, code: int = 0, message: str = "") -> int:
        return self.db.insert(
            "INSERT INTO bili_action (account_id, bvid, aid, kind, payload, ok, code, message, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?)",
            [account_id, bvid, int(aid or 0), kind, payload[:2000], 1 if ok else 0,
             int(code or 0), str(message or "")[:300], time.time()],
        )

    def recent_actions(self, account_id: str, limit: int = 30) -> list[dict]:
        rows = self.db.query(
            "SELECT * FROM bili_action WHERE account_id = ? ORDER BY id DESC LIMIT ?",
            [account_id, max(1, min(200, int(limit)))],
        )
        return [dict(r) for r in rows]

    def last_action_at(self, account_id: str, kind: str) -> float:
        value = self.db.scalar(
            "SELECT MAX(created_at) FROM bili_action WHERE account_id = ? AND kind = ? AND ok = 1",
            [account_id, kind], default=0,
        )
        return float(value or 0)

    def has_action(self, account_id: str, kind: str, bvid: str) -> bool:
        row = self.db.query_one(
            "SELECT 1 FROM bili_action WHERE account_id = ? AND kind = ? AND bvid = ? AND ok = 1 LIMIT 1",
            [account_id, kind, bvid],
        )
        return row is not None

    # ---------- 见过的视频 ----------

    def seen(self, account_id: str, bvid: str) -> dict | None:
        row = self.db.query_one(
            "SELECT * FROM bili_seen WHERE account_id = ? AND bvid = ?", [account_id, bvid]
        )
        return dict(row) if row else None

    def mark_seen(self, account_id: str, video: dict, *, source: str = "",
                  watch_sec: int = 0, last_action: str = "") -> None:
        now = time.time()
        self.db.execute(
            "INSERT INTO bili_seen (account_id, bvid, aid, cid, title, up_mid, up_name, tid,"
            " duration, pubdate, source, first_seen, watch_sec, last_action) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(account_id, bvid) DO UPDATE SET "
            " watch_sec = MAX(watch_sec, excluded.watch_sec),"
            " last_action = CASE WHEN excluded.last_action = '' THEN last_action ELSE excluded.last_action END",
            [
                account_id, str(video.get("bvid") or ""), int(video.get("aid") or 0),
                int(video.get("cid") or 0), str(video.get("title") or "")[:300],
                str(video.get("up_mid") or ""), str(video.get("up_name") or "")[:120],
                int(video.get("tid") or 0), int(video.get("duration") or 0),
                int(video.get("pubdate") or 0), source[:20], now, int(watch_sec or 0),
                last_action[:20],
            ],
        )

    def seen_recently(self, account_id: str, bvid: str, days: int = 90) -> bool:
        row = self.db.query_one(
            "SELECT 1 FROM bili_seen WHERE account_id = ? AND bvid = ? AND first_seen > ?",
            [account_id, bvid, time.time() - days * 86400],
        )
        return row is not None

    def up_recent_count(self, account_id: str, up_mid: str, days: int = 7) -> int:
        value = self.db.scalar(
            "SELECT COUNT(*) FROM bili_seen WHERE account_id = ? AND up_mid = ? AND first_seen > ?",
            [account_id, str(up_mid), time.time() - days * 86400], default=0,
        )
        return int(value or 0)

    def prune(self, account_id: str, retention_days: int) -> int:
        cut = time.time() - max(7, int(retention_days)) * 86400
        removed = self.db.execute(
            "DELETE FROM bili_seen WHERE account_id = ? AND first_seen < ?", [account_id, cut]
        )
        self.db.execute(
            "DELETE FROM bili_action WHERE account_id = ? AND created_at < ?",
            [account_id, time.time() - 14 * 86400],
        )
        return int(removed or 0)

    # ---------- 评论 ----------

    def add_comment(self, account_id: str, *, oid: int, bvid: str, rpid: str,
                    text: str, kind: str = "comment", root_rpid: str = "",
                    parent_rpid: str = "", status: str = "posted") -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO bili_comment "
            "(account_id, oid, bvid, rpid, root_rpid, parent_rpid, text, kind, status, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            [account_id, int(oid or 0), bvid, str(rpid), str(root_rpid), str(parent_rpid),
             text[:1000], kind, status, time.time()],
        )

    def comments(self, account_id: str, *, limit: int = 20, days: int = 14) -> list[dict]:
        rows = self.db.query(
            "SELECT * FROM bili_comment WHERE account_id = ? AND created_at > ? "
            "ORDER BY id DESC LIMIT ?",
            [account_id, time.time() - max(1, int(days)) * 86400, max(1, min(100, int(limit)))],
        )
        return [dict(r) for r in rows]

    def seen_comment(self, account_id: str, rpid: str) -> bool:
        row = self.db.query_one(
            "SELECT 1 FROM bili_comment WHERE account_id = ? AND rpid = ?", [account_id, str(rpid)]
        )
        return row is not None

    def mark_comment(self, account_id: str, rpid: str, status: str) -> None:
        self.db.execute(
            "UPDATE bili_comment SET status = ?, checked_at = ? WHERE account_id = ? AND rpid = ?",
            [status, time.time(), account_id, str(rpid)],
        )

    def comment_rounds(self, account_id: str, root_rpid: str) -> int:
        value = self.db.scalar(
            "SELECT COUNT(*) FROM bili_comment WHERE account_id = ? AND root_rpid = ? "
            "AND kind = 'reply'",
            [account_id, str(root_rpid)], default=0,
        )
        return int(value or 0)

    # ---------- 会话 ----------

    def create_session(self, session_id: str, account_id: str, plan: list[dict],
                       ends_at: float) -> None:
        self.db.execute(
            "INSERT OR REPLACE INTO bili_session "
            "(id, account_id, started_at, ends_at, plan_json, done, status) "
            "VALUES (?,?,?,?,?,?,?)",
            [session_id, account_id, time.time(), float(ends_at),
             json.dumps(plan, ensure_ascii=False), 0, "running"],
        )

    def finish_session(self, session_id: str, status: str = "done", done: int = 0) -> None:
        self.db.execute(
            "UPDATE bili_session SET status = ?, done = ? WHERE id = ?",
            [status, int(done), session_id],
        )

    def last_session(self, account_id: str) -> dict | None:
        row = self.db.query_one(
            "SELECT * FROM bili_session WHERE account_id = ? ORDER BY started_at DESC LIMIT 1",
            [account_id],
        )
        return dict(row) if row else None
