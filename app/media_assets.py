"""媒体资产索引：把 QQ message_id 对应到本地缓存/文件。"""

from __future__ import annotations

import time
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS media_assets (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  account_id TEXT NOT NULL DEFAULT '',
  chat_id TEXT NOT NULL DEFAULT '',
  message_id TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL DEFAULT 'image',
  cache_path TEXT NOT NULL DEFAULT '',
  mime TEXT NOT NULL DEFAULT '',
  origin TEXT NOT NULL DEFAULT 'direct',
  created_at REAL NOT NULL,
  UNIQUE(account_id, chat_id, message_id, kind, cache_path)
)
"""


def ensure(db) -> None:
    db.execute(_SCHEMA)


def remember(db, *, account_id: str, chat_id: str, message_id: str,
             kind: str, cache_path: str, mime: str = "", origin: str = "direct") -> None:
    if not message_id or not cache_path:
        return
    ensure(db)
    db.execute(
        "INSERT OR IGNORE INTO media_assets "
        "(account_id, chat_id, message_id, kind, cache_path, mime, origin, created_at) "
        "VALUES (?,?,?,?,?,?,?,?)",
        [account_id, chat_id, str(message_id), kind, cache_path, mime, origin, time.time()],
    )


def lookup(db, *, account_id: str, chat_id: str, message_id: str) -> list[dict]:
    if not message_id:
        return []
    ensure(db)
    rows = db.query(
        "SELECT kind, cache_path, mime, origin FROM media_assets "
        "WHERE account_id=? AND chat_id=? AND message_id=? "
        "ORDER BY id DESC",
        [account_id, chat_id, str(message_id)],
    )
    out = []
    for r in rows:
        path = str(r["cache_path"] or "")
        if path and Path(path).is_file():
            out.append({k: r[k] for k in ("kind", "cache_path", "mime", "origin")})
    return out
