"""数据接口。

/api/data/*

记忆浏览、人物、事实、会话、统计。
"""

from __future__ import annotations

import logging
import time

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from ..settings import Settings

log = logging.getLogger(__name__)

router = APIRouter(prefix="/api/data", tags=["data"])


class PersonEditIn(BaseModel):
    account_id: str = ""
    style: str | None = None
    persona: str | None = None
    handle: str | None = None
    familiarity: float | None = None
    affection: float | None = None


class MemoryEditIn(BaseModel):
    text: str = ""
    name: str = ""
    tier: int | None = None
    account_id: str = ""


def _require_edit(request: Request) -> None:
    if str(request.headers.get("x-novabot-edit") or "") != "1":
        raise HTTPException(status_code=403, detail="编辑保险未打开")


def _owned_row(db, table: str, key_col: str, key, account_id: str):
    row = db.query_one(f"SELECT account_id FROM {table} WHERE {key_col} = ?", [key])
    if row is None:
        raise HTTPException(status_code=404, detail="记录不存在")
    if account_id and str(row["account_id"] or "") != account_id:
        raise HTTPException(status_code=404, detail="记录不属于当前账号")
    return row


def _soft_delete(db, table: str, key_col: str, key, account_id: str) -> dict:
    _owned_row(db, table, key_col, key, account_id)
    sql = f"UPDATE {table} SET gone = 1 WHERE {key_col} = ?"
    params: list = [key]
    if account_id:
        sql += " AND account_id = ?"
        params.append(account_id)
    db.execute(sql, params)
    return {"ok": True}



def _db(request: Request):
    return request.app.state.db


@router.get("/people")
def people(request: Request, limit: int = 40, offset: int = 0, q: str = "",
           account_id: str = "", sort: str = "recent"):
    db = _db(request)
    where = ["people.gone = 0"]
    params: list = []
    if account_id:
        where.append("people.account_id = ?")
        params.append(account_id)
    if q:
        where.append("(people.name LIKE ? OR people.alias LIKE ? OR people.qq LIKE ? OR EXISTS (SELECT 1 FROM person_group_names g WHERE g.qq = people.qq AND g.account_id = people.account_id AND g.card LIKE ?))")
        params.extend([f"%{q}%", f"%{q}%", f"%{q}%", f"%{q}%"])
    clause = " WHERE " + " AND ".join(where)
    order = {
        "recent": "people.last_seen DESC",
        "messages": "people.msg_count DESC, people.last_seen DESC",
        "affection": "COALESCE(r.affection, CASE WHEN people.is_owner = 1 THEN 1.0 ELSE 0.5 END) DESC, people.last_seen DESC",
        "familiarity": "COALESCE(r.familiarity, CASE WHEN people.is_owner = 1 THEN 1.0 ELSE 0.0 END) DESC, people.last_seen DESC",
        "name": "COALESCE(NULLIF(people.name, ''), people.qq) COLLATE NOCASE ASC, people.qq",
        "first": "people.first_seen ASC",
    }.get(sort, "people.last_seen DESC")
    lim = max(1, min(int(limit or 40), 200))
    off = max(0, int(offset or 0))
    total = int(db.scalar(f"SELECT COUNT(*) FROM people{clause}", params, default=0) or 0)
    settings = Settings(db, account_id=account_id)
    persona_id = str(settings.get("persona.current") or "")
    full_owner = bool(settings.get("persona.owner_full_affection", True))
    full_familiarity = bool(settings.get("persona.owner_full_familiarity", True))
    rows = db.query(
        f"SELECT people.*, r.familiarity AS rel_familiarity, r.affection AS rel_affection "
        f"FROM people LEFT JOIN persona_relations r "
        f"ON r.persona_id=? AND r.account_id=people.account_id AND r.person_qq=people.qq"
        f"{clause} ORDER BY {order} LIMIT ? OFFSET ?",
        [persona_id, *params, lim, off],
    )
    return {
        "ok": True,
        "total": total,
        "offset": off,
        "limit": lim,
        "has_more": (off + len(rows)) < total,
        "people": [
            {
                "qq": r["qq"],
                "account_id": r["account_id"],
                "name": r["name"] or "",
                "alias": r["alias"] or "",
                "style": r["style"] or "",
                "persona": r["persona"] or "",
                "handle": r["handle"] or "",
                "msg_count": r["msg_count"] or 0,
                "last_seen": r["last_seen"],
                "is_owner": bool(r["is_owner"]),
                "familiarity": float(
                    r["rel_familiarity"] if r["rel_familiarity"] is not None
                    else (1.0 if r["is_owner"] and full_familiarity else 0.0)
                ),
                "affection": float(
                    r["rel_affection"] if r["rel_affection"] is not None
                    else (1.0 if r["is_owner"] and full_owner else 0.5)
                ),
                "avatar": (
                    f"https://q1.qlogo.cn/g?b=qq&nk={r['qq']}&s=100"
                    if str(r["qq"]).isdigit() else ""
                ),
            }
            for r in rows
        ],
    }


@router.get("/person/{qq}")
def person_detail(request: Request, qq: str, account_id: str = ""):
    db = _db(request)
    row = db.query_one(
        "SELECT * FROM people WHERE qq = ? AND (account_id = ? OR ? = '')",
        [qq, account_id, account_id],
    )
    if row is None:
        return {"ok": False, "error": "没这个人"}

    # 细节页也要按账号隔离：同一个人在两个号下是两份画像
    fact_sql = "SELECT * FROM facts WHERE subject_id = ? AND gone = 0"
    ep_sql = (
        "SELECT id, text, event_at FROM episodes WHERE sender_qq = ? AND gone = 0"
    )
    emo_join = ""
    params_fact: list = [qq]
    params_ep: list = [qq]
    params_emo: list = [qq]
    if account_id:
        fact_sql += " AND account_id = ?"
        ep_sql += " AND account_id = ?"
        emo_join = (
            " JOIN episodes e ON e.id = emotions.episode_id"
            " WHERE emotions.sender_qq = ? AND e.account_id = ?"
        )
        params_fact.append(account_id)
        params_ep.append(account_id)
        params_emo.append(account_id)

    facts = db.query(fact_sql + " ORDER BY tier DESC, hits DESC LIMIT 50", params_fact)
    eps = db.query(ep_sql + " ORDER BY event_at DESC LIMIT 20", params_ep)
    if account_id:
        emos = db.query(
            "SELECT emotions.emotion, COUNT(*) AS n FROM emotions" + emo_join +
            " GROUP BY emotions.emotion ORDER BY n DESC",
            params_emo,
        )
    else:
        emos = db.query(
            "SELECT emotion, COUNT(*) AS n FROM emotions WHERE sender_qq = ? "
            "GROUP BY emotion ORDER BY n DESC",
            [qq],
        )

    settings = Settings(db, account_id=row["account_id"])
    persona_id = str(settings.get("persona.current") or "")
    relation = None
    if persona_id:
        from ..persona import PersonaSystem
        ps = PersonaSystem(db, settings)
        relation = ps.load_relation(persona_id, row["account_id"], qq)
    owner_qq = str(settings.get("security.owner_qq") or "")
    is_owner = bool(owner_qq and str(qq) == owner_qq)
    relation_locked = {
        "familiarity": bool(is_owner and settings.get("persona.owner_full_familiarity", True)),
        "affection": bool(is_owner and settings.get("persona.owner_full_affection", True)),
    }

    group_rows = db.query(
        """SELECT g.group_id, g.card, g.first_seen, g.last_seen, c.title
           FROM person_group_names g
           LEFT JOIN chats c ON c.chat_id = 'group:' || g.group_id AND c.account_id = g.account_id
           WHERE g.qq = ? AND g.account_id = ?
           ORDER BY g.last_seen DESC LIMIT 50""",
        [qq, row["account_id"]],
    )
    return {
        "ok": True,
        "person": dict(row),
        "relation": relation,
        "relation_locked": relation_locked,
        "group_names": [
            {"group_id": g["group_id"], "card": g["card"],
             "title": g["title"] or "", "first_seen": g["first_seen"], "last_seen": g["last_seen"]}
            for g in group_rows
        ],
        "facts": [dict(f) for f in facts],
        "recent": [dict(e) for e in eps],
        "emotions": [{"emotion": e["emotion"], "count": e["n"]} for e in emos],
    }


@router.post("/person/{qq}/edit")
def edit_person(qq: str, req: PersonEditIn, request: Request):
    _require_edit(request)
    db = _db(request)
    account_id = str(req.account_id or "").strip()
    row = db.query_one(
        "SELECT * FROM people WHERE qq = ? AND (account_id = ? OR ? = '')",
        [qq, account_id, account_id],
    )
    if row is None:
        return {"ok": False, "error": "没有这个人"}
    acc = str(row["account_id"] or account_id)
    fields = {}
    for key in ("style", "persona", "handle"):
        value = getattr(req, key)
        if value is not None:
            fields[key] = str(value).strip()[:200]
    if fields:
        sets = ", ".join(f"{k}=?" for k in fields)
        db.execute(
            f"UPDATE people SET {sets}, updated_at=? WHERE qq=? AND account_id=?",
            [*fields.values(), time.time(), qq, acc],
        )
    settings = Settings(db, account_id=acc)
    owner_qq = str(settings.get("security.owner_qq") or "")
    is_owner = bool(owner_qq and str(qq) == owner_qq)
    full_aff = bool(settings.get("persona.owner_full_affection", True))
    full_fam = bool(settings.get("persona.owner_full_familiarity", True))
    persona_id = str(settings.get("persona.current") or "")
    if persona_id and (req.familiarity is not None or req.affection is not None):
        if is_owner and full_fam and req.familiarity is not None:
            return {"ok": False, "error": "主人默认满熟悉度已开启，先关闭再修改"}
        if is_owner and full_aff and req.affection is not None:
            return {"ok": False, "error": "主人默认满好感已开启，先关闭再修改"}
        from ..persona import PersonaSystem
        ps = PersonaSystem(db, settings)
        ps.set_relation(
            persona_id, acc, qq,
            familiarity=req.familiarity, affection=req.affection,
        )
    return {"ok": True}


@router.get("/episodes")
def episodes(request: Request, chat_id: str = "", limit: int = 50, offset: int = 0,
             before_id: int = 0, account_id: str = "", q: str = ""):
    db = _db(request)
    where = ["e.gone = 0"]
    params: list = []
    if chat_id:
        where.append("e.chat_id = ?")
        params.append(chat_id)
    if account_id:
        where.append("e.account_id = ?")
        params.append(account_id)
    if before_id and int(before_id) > 0:
        where.append("e.id < ?")
        params.append(int(before_id))
    if q:
        where.append("(e.text LIKE ? OR e.sender_nick LIKE ? OR e.sender_card LIKE ? OR e.sender_qq LIKE ?)")
        params.extend([f"%{q}%"] * 4)
    lim = max(1, min(int(limit or 50), 200))
    off = max(0, int(offset or 0))
    clause = " WHERE " + " AND ".join(where)
    rows = db.query(
        f"SELECT e.id, e.account_id, e.chat_id, e.chat_type, e.sender_qq, e.sender_nick, e.sender_card, "
        f"e.text, e.event_at, e.distilled, a.bot_qq, a.bot_uin "
        f"FROM episodes e LEFT JOIN accounts a ON a.id = e.account_id"
        f"{clause} ORDER BY e.event_at DESC, e.id DESC LIMIT ? OFFSET ?",
        [*params, lim + 1, off],
    )
    has_more = len(rows) > lim
    rows = rows[:lim]
    out = []
    for r in rows:
        bot_qq = str(r["bot_qq"] or r["bot_uin"] or "").strip()
        sqq = str(r["sender_qq"] or "").strip()
        is_self = sqq == "self" or (bool(bot_qq) and sqq == bot_qq)
        out.append({
            "id": r["id"],
            "account_id": r["account_id"] or "",
            "account_qq": bot_qq,
            "chat_id": r["chat_id"],
            "chat_type": r["chat_type"] or ("group" if str(r["chat_id"] or "").startswith("group:") else "private"),
            "sender_qq": sqq,
            "sender": r["sender_card"] or r["sender_nick"] or sqq or "未知",
            "is_self": is_self,
            "text": r["text"] or "",
            "at": r["event_at"],
            "distilled": bool(r["distilled"]),
        })
    return {
        "ok": True,
        "has_more": has_more,
        "episodes": out,
    }


@router.get("/facts")
def facts(request: Request, subject: str = "", limit: int = 100, account_id: str = "", q: str = ""):
    db = _db(request)
    where = ["f.gone = 0"]
    params: list = []
    if subject:
        where.append("f.subject_id = ?")
        params.append(subject)
    if account_id:
        where.append("f.account_id = ?")
        params.append(account_id)
    if q:
        where.append("(f.text LIKE ? OR f.predicate LIKE ? OR f.object LIKE ? OR f.subject_id LIKE ?)")
        params.extend([f"%{q}%"] * 4)
    clause = " WHERE " + " AND ".join(where)
    rows = db.query(
        "SELECT f.*, p.name AS subject_name, p.alias AS subject_alias "
        "FROM facts f LEFT JOIN people p ON p.qq = f.subject_id AND p.account_id = f.account_id"
        f"{clause} ORDER BY f.tier DESC, f.recorded_at DESC LIMIT ?",
        [*params, limit],
    )
    return {"ok": True, "facts": [dict(r) for r in rows]}


@router.get("/gists")
def gists(request: Request, limit: int = 100, account_id: str = "", q: str = ""):
    db = _db(request)
    where = ["gone = 0"]
    params: list = []
    if account_id:
        where.append("account_id = ?")
        params.append(account_id)
    if q:
        where.append("text LIKE ?")
        params.append(f"%{q}%")
    rows = db.query(
        "SELECT id, account_id, level, chat_id, sender_qq, period_from, period_to, "
        "text, created_at FROM gists WHERE " + " AND ".join(where) +
        " ORDER BY period_to DESC LIMIT ?",
        [*params, max(1, min(limit, 300))],
    )
    return {"ok": True, "gists": [dict(r) for r in rows]}


@router.patch("/episodes/{episode_id}")
def edit_episode(episode_id: int, req: MemoryEditIn, request: Request):
    _require_edit(request)
    text = req.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="内容不能为空")
    _owned_row(_db(request), "episodes", "id", episode_id, req.account_id)
    sql = "UPDATE episodes SET text = ? WHERE id = ?"
    params: list = [text[:8000], episode_id]
    if req.account_id:
        sql += " AND account_id = ?"
        params.append(req.account_id)
    _db(request).execute(sql, params)
    return {"ok": True, "id": episode_id}


@router.delete("/episodes/{episode_id}")
def delete_episode(episode_id: int, request: Request, account_id: str = ""):
    _require_edit(request)
    return _soft_delete(_db(request), "episodes", "id", episode_id, account_id)


@router.patch("/facts/{fact_id}")
def edit_fact(fact_id: int, req: MemoryEditIn, request: Request):
    _require_edit(request)
    text = req.text.strip()
    if not text and req.tier is None:
        raise HTTPException(status_code=400, detail="内容不能为空")
    _owned_row(_db(request), "facts", "id", fact_id, req.account_id)
    sets: list[str] = []
    params: list = []
    if text:
        sets.append("text = ?")
        params.append(text[:8000])
    if req.tier is not None:
        tier = int(req.tier)
        if tier < 0 or tier > 3:
            raise HTTPException(status_code=400, detail="重要度只能是 0-3")
        sets.append("tier = ?")
        params.append(tier)
    if not sets:
        raise HTTPException(status_code=400, detail="没有要修改的内容")
    params.append(fact_id)
    sql = "UPDATE facts SET " + ", ".join(sets) + " WHERE id = ?"
    if req.account_id:
        sql += " AND account_id = ?"
        params.append(req.account_id)
    _db(request).execute(sql, params)
    if text:
        try:
            from ..memory.vectors import VectorIndex

            row = _db(request).query_one("SELECT account_id FROM facts WHERE id = ?", [fact_id])
            acc = str(row["account_id"] or "") if row else req.account_id
            VectorIndex(_db(request), Settings(_db(request), account_id=acc)).index("fact", str(fact_id), acc, text[:8000])
        except Exception:  # noqa: BLE001
            pass
    return {"ok": True, "id": fact_id}


@router.delete("/facts/{fact_id}")
def delete_fact(fact_id: int, request: Request, account_id: str = ""):
    _require_edit(request)
    res = _soft_delete(_db(request), "facts", "id", fact_id, account_id)
    try:
        from ..memory.vectors import VectorIndex

        VectorIndex(_db(request)).delete("fact", str(fact_id), account_id)
    except Exception:  # noqa: BLE001
        pass
    return res


@router.patch("/gists/{gist_id}")
def edit_gist(gist_id: int, req: MemoryEditIn, request: Request):
    _require_edit(request)
    text = req.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="内容不能为空")
    _owned_row(_db(request), "gists", "id", gist_id, req.account_id)
    sql = "UPDATE gists SET text = ? WHERE id = ?"
    params: list = [text[:8000], gist_id]
    if req.account_id:
        sql += " AND account_id = ?"
        params.append(req.account_id)
    _db(request).execute(sql, params)
    try:
        from ..memory.vectors import VectorIndex

        row = _db(request).query_one("SELECT account_id FROM gists WHERE id = ?", [gist_id])
        acc = str(row["account_id"] or "") if row else req.account_id
        VectorIndex(_db(request), Settings(_db(request), account_id=acc)).index("gist", str(gist_id), acc, text[:8000])
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, "id": gist_id}


@router.delete("/gists/{gist_id}")
def delete_gist(gist_id: int, request: Request, account_id: str = ""):
    _require_edit(request)
    res = _soft_delete(_db(request), "gists", "id", gist_id, account_id)
    try:
        from ..memory.vectors import VectorIndex

        VectorIndex(_db(request)).delete("gist", str(gist_id), account_id)
    except Exception:  # noqa: BLE001
        pass
    return res


def _count(db, table: str, account_id: str, where: str = "") -> int:
    sql = f"SELECT COUNT(*) FROM {table} WHERE 1=1"
    params: list = []
    if where:
        sql += " AND " + where
    if account_id:
        sql += " AND account_id = ?"
        params.append(account_id)
    return int(db.scalar(sql, params, default=0) or 0)


@router.get("/overview")
def overview(request: Request, account_id: str = ""):
    db = _db(request)
    counts = {
        "episodes": _count(db, "episodes", account_id, "gone = 0"),
        "facts": _count(db, "facts", account_id, "gone = 0"),
        "gists": _count(db, "gists", account_id, "gone = 0"),
        "people": _count(db, "people", account_id, "gone = 0"),
        "chats": _count(db, "chats", account_id),
        "documents": _count(db, "documents", account_id),
    }
    ep_where = "gone = 0" + (" AND account_id = ?" if account_id else "")
    ep_params = [account_id] if account_id else []
    eps = db.query(
        "SELECT id, sender_nick, sender_qq, text, chat_id, event_at, distilled "
        "FROM episodes WHERE " + ep_where + " ORDER BY event_at DESC LIMIT 6",
        ep_params,
    )
    facts = db.query(
        "SELECT f.id, f.subject_id, f.predicate, f.object, f.text, f.tier, f.recorded_at, "
        "p.name AS subject_name, p.alias AS subject_alias "
        "FROM facts f LEFT JOIN people p ON p.qq = f.subject_id AND p.account_id = f.account_id "
        "WHERE f.gone = 0" + (" AND f.account_id = ?" if account_id else "") +
        " ORDER BY f.tier DESC, f.recorded_at DESC LIMIT 6",
        ep_params,
    )
    gists = db.query(
        "SELECT id, level, text, period_to FROM gists WHERE gone = 0" +
        (" AND account_id = ?" if account_id else "") +
        " ORDER BY period_to DESC LIMIT 4",
        ep_params,
    )
    return {
        "ok": True,
        "counts": counts,
        "recent_episodes": [dict(r) for r in eps],
        "recent_facts": [dict(r) for r in facts],
        "recent_gists": [dict(r) for r in gists],
        "db_size": _db_size(db),
    }


@router.get("/search")
def search(request: Request, q: str, limit: int = 20, account_id: str = ""):
    q = (q or "").strip()
    if not q:
        return {"ok": True, "total": 0, "episodes": [], "facts": [],
                "gists": [], "people": [], "documents": []}
    db = _db(request)
    like = f"%{q}%"
    lim = max(1, min(limit, 50))
    acc = " AND account_id = ?" if account_id else ""
    ap = [account_id] if account_id else []

    episodes = db.query(
        "SELECT id, sender_nick, sender_qq, text, chat_id, event_at, distilled "
        "FROM episodes WHERE gone = 0" + acc +
        " AND (text LIKE ? OR sender_nick LIKE ? OR sender_qq LIKE ?) "
        "ORDER BY event_at DESC LIMIT ?",
        [*ap, like, like, like, lim],
    )
    facts = db.query(
        "SELECT f.id, f.subject_id, f.text, f.tier, f.recorded_at, "
        "p.name AS subject_name, p.alias AS subject_alias "
        "FROM facts f LEFT JOIN people p ON p.qq = f.subject_id AND p.account_id = f.account_id "
        "WHERE f.gone = 0" + (" AND f.account_id = ?" if account_id else "") +
        " AND (f.text LIKE ? OR f.predicate LIKE ? OR f.object LIKE ? OR f.subject_id LIKE ?) "
        "ORDER BY f.tier DESC, f.recorded_at DESC LIMIT ?",
        [*ap, like, like, like, like, lim],
    )
    gists = db.query(
        "SELECT id, level, text, period_to FROM gists WHERE gone = 0" + acc +
        " AND text LIKE ? ORDER BY period_to DESC LIMIT ?",
        [*ap, like, lim],
    )
    people = db.query(
        "SELECT qq, account_id, name, alias, style, msg_count, last_seen "
        "FROM people WHERE gone = 0" + acc +
        " AND (name LIKE ? OR alias LIKE ? OR qq LIKE ? OR handle LIKE ?) "
        "ORDER BY last_seen DESC LIMIT ?",
        [*ap, like, like, like, like, lim],
    )
    documents = db.query(
        "SELECT id, title, source, created_at FROM documents WHERE 1=1" + acc +
        " AND (title LIKE ? OR text LIKE ? OR source LIKE ?) ORDER BY created_at DESC LIMIT ?",
        [*ap, like, like, like, lim],
    )
    result = {
        "episodes": [dict(r) for r in episodes],
        "facts": [dict(r) for r in facts],
        "gists": [dict(r) for r in gists],
        "people": [dict(r) for r in people],
        "documents": [dict(r) for r in documents],
    }
    result["total"] = sum(len(v) for v in result.values())
    return {"ok": True, **result}


@router.get("/chats")
def chats(request: Request, limit: int = 80, account_id: str = "",
          include_internal: bool = False, q: str = ""):
    db = _db(request)
    where = []
    params: list = []
    if account_id:
        where.append("c.account_id = ?")
        params.append(account_id)
    if not include_internal:
        where.append("c.chat_id NOT LIKE 'dsh:%' AND c.chat_id NOT LIKE 'internal:%' AND c.chat_id NOT LIKE 'translate:%'")
    clause = (" WHERE " + " AND ".join(where)) if where else ""
    lim = max(1, min(int(limit or 80), 200))
    rows = db.query(
        f"SELECT c.chat_id, c.account_id, c.chat_type, c.group_id, c.title, c.msg_count, c.last_seen, "
        f"a.name AS account_name, a.bot_qq, a.bot_uin "
        f"FROM chats c LEFT JOIN accounts a ON a.id = c.account_id"
        f"{clause} ORDER BY c.last_seen DESC LIMIT ?",
        [*params, lim],
    )
    # 批量补全私聊对象的称呼与最近一条消息预览，避免 N+1 卡顿
    priv_qqs = sorted({
        str(r["chat_id"])[8:].split("#", 1)[0]
        for r in rows if str(r["chat_id"] or "").startswith("private:")
    })
    people_names: dict[str, str] = {}
    if priv_qqs:
        placeholders = ",".join("?" for _ in priv_qqs)
        for pr in db.query(f"SELECT qq, name FROM people WHERE qq IN ({placeholders}) AND name IS NOT NULL AND name <> ''", priv_qqs):
            people_names[str(pr["qq"])] = str(pr["name"])

    out = []
    ql = (q or "").strip().lower()
    for r in rows:
        cid = str(r["chat_id"] or "")
        ctype = str(r["chat_type"] or ("group" if cid.startswith("group:") else "private"))
        raw_title = str(r["title"] or "").strip()
        peer_qq = ""
        gid = ""
        if cid.startswith("private:"):
            peer_qq = cid[8:].split("#", 1)[0].strip()
            display_name = people_names.get(peer_qq) or (raw_title if raw_title and raw_title != "self" else peer_qq)
        else:
            gid = str(r["group_id"] or cid.replace("group:", "")).strip()
            display_name = raw_title if raw_title and raw_title != "self" else f"群 {gid}"
        item = {
            "chat_id": cid,
            "account_id": str(r["account_id"] or ""),
            "account_name": str(r["account_name"] or r["account_id"] or ""),
            "account_qq": str(r["bot_qq"] or r["bot_uin"] or "").strip(),
            "peer_qq": peer_qq,
            "group_id": gid,
            "chat_type": ctype,
            "title": display_name,
            "msg_count": int(r["msg_count"] or 0),
            "last_seen": r["last_seen"],
        }
        if ql and ql not in display_name.lower() and ql not in cid.lower() and ql not in item["account_name"].lower():
            continue
        out.append(item)
    return {"ok": True, "chats": out}


@router.get("/stats")
def stats(request: Request, account_id: str = ""):
    db = _db(request)
    from ..memory.migrate import table_counts

    counts = table_counts(db)
    today = time.time() - 86400
    if account_id:
        today_eps = db.scalar(
            "SELECT COUNT(*) FROM episodes WHERE event_at > ? AND account_id = ?",
            [today, account_id], default=0,
        )
    else:
        today_eps = db.scalar(
            "SELECT COUNT(*) FROM episodes WHERE event_at > ?", [today], default=0
        )
    return {
        "ok": True,
        "tables": counts,
        "today_episodes": today_eps,
        "db_size": _db_size(db),
    }


def _db_size(db) -> str:
    try:
        import os

        p = str(db.path)
        total = sum(
            os.path.getsize(p + s) for s in ("", "-wal", "-shm") if os.path.exists(p + s)
        )
        if total > 1024 * 1024:
            return f"{total / 1024 / 1024:.1f} MB"
        return f"{total / 1024:.0f} KB"
    except Exception:
        return "?"


@router.get("/tokens")
async def tokens(request: Request):
    """token 用量。"""
    meter = getattr(request.app.state, "meter", None)
    if meter is None:
        return {"ok": True, "summary": {}}
    return {"ok": True, "summary": meter.summary()}
