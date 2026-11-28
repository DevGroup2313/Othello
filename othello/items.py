"""Browsing and correcting collected items (articles and social posts)."""

from __future__ import annotations

import sqlite3

from . import audit
from .db import all_rows, one, tx
from .languages import normalize_language
from .processing.entities import entities_for

FILTERS = {
    "needs_translation": "i.translation_status IN ('pending', 'failed')",
    "needs_entities": "i.entities_status IN ('pending', 'failed') AND i.near_dup_status != 'duplicate'",
    "duplicate_suggestions": "i.near_dup_status = 'suggested'",
    "duplicates": "i.near_dup_status = 'duplicate'",
    "unassigned": ("i.kind = 'article' AND NOT EXISTS (SELECT 1 FROM event_items ei JOIN events e ON e.id = ei.event_id"
                   " WHERE ei.item_id = i.id AND ei.status IN ('candidate', 'accepted') AND e.status = 'open')"),
    "private_accounts": "i.kind = 'social' AND i.account_is_public = 0",
    "unattached_posts": ("i.kind IN ('social', 'document') AND NOT EXISTS (SELECT 1 FROM social_candidates sc"
                         " WHERE sc.item_id = i.id AND sc.status != 'rejected')"),
}

SELECT = ("SELECT i.*, o.domain AS outlet, o.name AS outlet_name, o.owner_group, s.name AS source_name,"
          " (SELECT COUNT(*) FROM readings r WHERE r.item_id = i.id AND r.status = 'done') AS readings_done,"
          " (SELECT COUNT(*) FROM readings r WHERE r.item_id = i.id AND r.status IN ('pending', 'waiting', 'failed'))"
          " AS readings_open FROM items i LEFT JOIN outlets o ON o.id = i.outlet_id LEFT JOIN sources s ON s.id = i.source_id")


def list_items(conn: sqlite3.Connection, *, kind: str | None = None, view: str | None = None, q: str | None = None,
               source_id: int | None = None, limit: int = 100, offset: int = 0) -> dict:
    clauses, params = [], []
    if kind in ("article", "social", "document"):
        clauses.append("i.kind = ?")
        params.append(kind)
    if view:
        if view not in FILTERS:
            raise ValueError(f"unknown view: {view}")
        clauses.append(FILTERS[view])
    if q:
        clauses.append("(i.headline LIKE ? OR i.headline_translated LIKE ? OR i.caption LIKE ? OR i.account_handle LIKE ?)")
        params += [f"%{q}%"] * 4
    if source_id:
        clauses.append("i.source_id = ?")
        params.append(source_id)
    where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
    total = one(conn, f"SELECT COUNT(*) AS n FROM items i{where}", tuple(params))["n"]
    rows = all_rows(conn, f"{SELECT}{where} ORDER BY i.published_at DESC, i.id DESC LIMIT ? OFFSET ?",
                    (*params, max(1, min(int(limit), 500)), max(0, int(offset))))
    ents = entities_for(conn, [r["id"] for r in rows])
    for row in rows:
        row.pop("minhash", None)
        row["entities"] = ents.get(row["id"], [])
    return {"total": total, "items": rows}


def get_item(conn: sqlite3.Connection, item_id: int) -> dict:
    row = one(conn, f"{SELECT} WHERE i.id = ?", (item_id,))
    if row is None:
        raise LookupError("item not found")
    row.pop("minhash", None)
    row["entities"] = entities_for(conn, [item_id])[item_id]
    row["near_duplicates"] = all_rows(
        conn, "SELECT nd.*, i.headline AS other_headline FROM near_duplicates nd JOIN items i ON i.id ="
              " CASE WHEN nd.item_id = ? THEN nd.original_id ELSE nd.item_id END"
              " WHERE nd.item_id = ? OR nd.original_id = ?", (item_id, item_id, item_id))
    row["events"] = all_rows(conn, "SELECT e.id, e.title, ei.status FROM event_items ei JOIN events e ON e.id = ei.event_id"
                                   " WHERE ei.item_id = ?", (item_id,))
    row["social_events"] = all_rows(conn, "SELECT e.id, e.title, sc.status, sc.score FROM social_candidates sc"
                                          " JOIN events e ON e.id = sc.event_id WHERE sc.item_id = ?", (item_id,))
    row["sightings"] = one(conn, "SELECT COUNT(*) AS n FROM raw_items WHERE item_id = ?", (item_id,))["n"]
    return row


EDITABLE = ("language", "account_is_public", "caption", "transcript", "account_handle")


def update_item(conn: sqlite3.Connection, *, user: dict, item_id: int, changes: dict) -> dict:
    """Correct an item's language, or a social post's privacy flag, caption or transcript (M5, M6)."""
    item = get_item(conn, item_id)
    clean: dict = {}
    for key, value in changes.items():
        if key not in EDITABLE:
            raise ValueError(f"{key} cannot be edited")
        if key == "language":
            clean[key] = normalize_language(value)
        elif key == "account_is_public":
            if item["kind"] != "social":
                raise ValueError("only social posts have a public figure flag")
            clean[key] = None if value is None else (1 if value else 0)
        else:
            if item["kind"] != "social":
                raise ValueError(f"only social posts have a {key}")
            clean[key] = (str(value).strip() or None) if value is not None else None
    clean = {k: v for k, v in clean.items() if item.get(k) != v}
    if not clean:
        return item
    with tx(conn):
        sets = ", ".join(f"{k} = ?" for k in clean)
        conn.execute(f"UPDATE items SET {sets} WHERE id = ?", (*clean.values(), item_id))
        if "language" in clean and item["translation_status"] in ("not_needed", "skipped", "failed"):
            conn.execute("UPDATE items SET translation_status = 'pending' WHERE id = ?", (item_id,))
        audit.record(conn, stage="processing", action="item_corrected", user=user, target_type="item",
                     target_id=item_id, details={k: {"old": item.get(k), "new": v} for k, v in clean.items()})
    return get_item(conn, item_id)
