"""The append-only audit record (answer A6: "implement the record too").

Every decision at every stage is written here: who made it (a user or the
system), what was done, to which record, and the details. Model calls add the
model name, version and prompt. Rows cannot be changed or deleted (database
triggers refuse it), and each row carries the hash of the row before it, so
any tampering with the file is detectable with `verify_chain()`.
"""

from __future__ import annotations

import hashlib
import sqlite3
from typing import Any

from .db import tx
from .util import dumps, loads, now_iso

GENESIS_HASH = "0" * 64

STAGES = (
    "auth", "admin", "settings", "collection", "processing", "translation", "entities",
    "clustering", "social", "review", "drafting", "pipeline", "backup",
)


def _row_hash(prev_hash: str, ts: str, user_id: int | None, actor: str, stage: str, action: str,
              target_type: str | None, target_id: str | None, details_json: str) -> str:
    payload = dumps([ts, user_id, actor, stage, action, target_type, target_id, details_json])
    return hashlib.sha256(f"{prev_hash}|{payload}".encode("utf-8")).hexdigest()


def record(conn: sqlite3.Connection, *, stage: str, action: str, user: dict | None = None,
           target_type: str | None = None, target_id: Any = None, details: dict | None = None) -> int:
    """Append one entry. `user` is a dict with id and username, or None for the system."""
    if stage not in STAGES:
        raise ValueError(f"unknown audit stage: {stage}")
    with tx(conn):
        prev = conn.execute("SELECT hash FROM audit_log ORDER BY id DESC LIMIT 1").fetchone()
        prev_hash = prev[0] if prev else GENESIS_HASH
        ts = now_iso()
        user_id = user["id"] if user else None
        actor = user["username"] if user else "system"
        target = None if target_id is None else str(target_id)
        details_json = dumps(details or {})
        digest = _row_hash(prev_hash, ts, user_id, actor, stage, action, target_type, target, details_json)
        cur = conn.execute(
            "INSERT INTO audit_log (ts, user_id, actor, stage, action, target_type, target_id,"
            " details_json, prev_hash, hash) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (ts, user_id, actor, stage, action, target_type, target, details_json, prev_hash, digest),
        )
        return int(cur.lastrowid)


def verify_chain(conn: sqlite3.Connection) -> dict:
    """Recompute every hash in order. Reports the first row that does not match."""
    expected_prev = GENESIS_HASH
    checked = 0
    for row in conn.execute("SELECT * FROM audit_log ORDER BY id"):
        digest = _row_hash(row["prev_hash"], row["ts"], row["user_id"], row["actor"], row["stage"],
                           row["action"], row["target_type"], row["target_id"], row["details_json"])
        if row["prev_hash"] != expected_prev or digest != row["hash"]:
            return {"ok": False, "checked": checked, "first_bad_id": row["id"]}
        expected_prev = row["hash"]
        checked += 1
    return {"ok": True, "checked": checked, "first_bad_id": None}


def query(conn: sqlite3.Connection, *, stage: str | None = None, target_type: str | None = None,
          target_id: Any = None, user_id: int | None = None, limit: int = 200,
          before_id: int | None = None) -> list[dict]:
    clauses, params = [], []
    if stage:
        clauses.append("stage = ?")
        params.append(stage)
    if target_type:
        clauses.append("target_type = ?")
        params.append(target_type)
    if target_id is not None:
        clauses.append("target_id = ?")
        params.append(str(target_id))
    if user_id is not None:
        clauses.append("user_id = ?")
        params.append(user_id)
    if before_id:
        clauses.append("id < ?")
        params.append(before_id)
    where = ("WHERE " + " AND ".join(clauses)) if clauses else ""
    params.append(max(1, min(int(limit), 1000)))
    rows = conn.execute(f"SELECT * FROM audit_log {where} ORDER BY id DESC LIMIT ?", params).fetchall()
    out = []
    for r in rows:
        d = dict(r)
        d["details"] = loads(d.pop("details_json"), {})
        out.append(d)
    return out
