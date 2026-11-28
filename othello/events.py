"""Events and the review actions on them (plan, Stages 3 and 5).

People accept or reject the articles matched to an event, create events by
hand (the manual mode of Stage 3), move articles between events, merge and
split events, and rename them. An article belongs to one open event at a time.
Every action is written to the audit record.
"""

from __future__ import annotations

import sqlite3

from . import audit
from .clustering import refresh_event_times, unassigned_articles
from .db import all_rows, one, scalar, tx
from .independence import source_groups, suggest_label
from .processing.entities import entities_for
from .util import now_iso

REVIEW_STATUSES = ("needs_review", "reviewed")


def _event_or_error(conn: sqlite3.Connection, event_id: int) -> dict:
    event = one(conn, "SELECT * FROM events WHERE id = ?", (event_id,))
    if event is None:
        raise LookupError("event not found")
    return event


def _check_articles(conn: sqlite3.Connection, item_ids: list[int]) -> list[dict]:
    if not item_ids:
        raise ValueError("choose at least one article")
    marks = ",".join("?" * len(item_ids))
    rows = all_rows(conn, f"SELECT id, kind, headline, headline_translated FROM items WHERE id IN ({marks})",
                    tuple(item_ids))
    if len(rows) != len(set(item_ids)):
        raise LookupError("one or more articles were not found")
    if any(r["kind"] != "article" for r in rows):
        raise ValueError("social posts are attached to events on the Social tab, not grouped as articles")
    return rows


def _place(conn: sqlite3.Connection, *, event_id: int, item_id: int, user: dict, method: str) -> list[int]:
    """Put an article into an event as accepted, removing it from any other open event."""
    moved_from = [r["event_id"] for r in all_rows(
        conn, "SELECT ei.event_id FROM event_items ei JOIN events e ON e.id = ei.event_id WHERE ei.item_id = ?"
              " AND ei.event_id != ? AND ei.status IN ('candidate', 'accepted') AND e.status = 'open'",
        (item_id, event_id))]
    for other in moved_from:
        conn.execute("DELETE FROM event_items WHERE event_id = ? AND item_id = ?", (other, item_id))
    now = now_iso()
    conn.execute(
        "INSERT INTO event_items (event_id, item_id, status, method, decided_by, decided_at, created_at)"
        " VALUES (?, ?, 'accepted', ?, ?, ?, ?) ON CONFLICT(event_id, item_id) DO UPDATE SET status = 'accepted',"
        " method = excluded.method, decided_by = excluded.decided_by, decided_at = excluded.decided_at",
        (event_id, item_id, method, user["id"], now, now))
    return moved_from


def create_event(conn: sqlite3.Connection, *, user: dict, item_ids: list[int], title: str | None = None) -> dict:
    rows = _check_articles(conn, item_ids)
    name = (title or rows[0]["headline_translated"] or rows[0]["headline"]).strip()[:300]
    now = now_iso()
    with tx(conn):
        cur = conn.execute("INSERT INTO events (title, first_seen, last_updated, created_method, created_by,"
                           " review_status, created_at) VALUES (?, ?, ?, 'manual', ?, 'reviewed', ?)",
                           (name, now, now, user["id"], now))
        event_id = int(cur.lastrowid)
        moved = {}
        for item_id in item_ids:
            moved[item_id] = _place(conn, event_id=event_id, item_id=item_id, user=user, method="manual")
        refresh_event_times(conn, [event_id, *{e for lst in moved.values() for e in lst}])
        audit.record(conn, stage="clustering", action="event_created", user=user, target_type="event",
                     target_id=event_id, details={"title": name, "item_ids": item_ids, "moved_from": moved})
    return get_event(conn, event_id)


def add_items(conn: sqlite3.Connection, *, user: dict, event_id: int, item_ids: list[int]) -> dict:
    _event_or_error(conn, event_id)
    _check_articles(conn, item_ids)
    with tx(conn):
        moved = {i: _place(conn, event_id=event_id, item_id=i, user=user, method="manual") for i in item_ids}
        refresh_event_times(conn, [event_id, *{e for lst in moved.values() for e in lst}])
        audit.record(conn, stage="clustering", action="articles_added_to_event", user=user, target_type="event",
                     target_id=event_id, details={"item_ids": item_ids, "moved_from": moved})
    return get_event(conn, event_id)


def decide_item(conn: sqlite3.Connection, *, user: dict, event_id: int, item_id: int, accept: bool) -> None:
    row = one(conn, "SELECT * FROM event_items WHERE event_id = ? AND item_id = ?", (event_id, item_id))
    if row is None:
        raise LookupError("that article is not matched to this event")
    with tx(conn):
        conn.execute("UPDATE event_items SET status = ?, decided_by = ?, decided_at = ? WHERE event_id = ? AND item_id = ?",
                     ("accepted" if accept else "rejected", user["id"], now_iso(), event_id, item_id))
        refresh_event_times(conn, [event_id])
        audit.record(conn, stage="review", action="article_match_accepted" if accept else "article_match_rejected",
                     user=user, target_type="event", target_id=event_id,
                     details={"item_id": item_id, "previous_status": row["status"], "score": row["score"],
                              "method": row["method"]})


def accept_all_candidates(conn: sqlite3.Connection, *, user: dict, event_id: int) -> int:
    _event_or_error(conn, event_id)
    with tx(conn):
        ids = [r["item_id"] for r in all_rows(conn, "SELECT item_id FROM event_items WHERE event_id = ?"
                                                    " AND status = 'candidate'", (event_id,))]
        conn.execute("UPDATE event_items SET status = 'accepted', decided_by = ?, decided_at = ?"
                     " WHERE event_id = ? AND status = 'candidate'", (user["id"], now_iso(), event_id))
        if ids:
            audit.record(conn, stage="review", action="article_matches_accepted_all", user=user,
                         target_type="event", target_id=event_id, details={"item_ids": ids})
    return len(ids)


def update_event(conn: sqlite3.Connection, *, user: dict, event_id: int, title: str | None = None,
                 topic: str | None = None, review_status: str | None = None, archived: bool | None = None) -> dict:
    event = _event_or_error(conn, event_id)
    changes = {}
    if title is not None and title.strip() and title.strip() != event["title"]:
        changes["title"] = title.strip()[:300]
    if topic is not None and (topic.strip() or None) != event["topic"]:
        changes["topic"] = topic.strip()[:200] or None
    if review_status is not None:
        if review_status not in REVIEW_STATUSES:
            raise ValueError("review status must be needs_review or reviewed")
        if review_status != event["review_status"]:
            changes["review_status"] = review_status
    if archived is not None:
        wanted = "archived" if archived else "open"
        if event["status"] == "merged":
            raise ValueError("a merged event cannot be archived or reopened")
        if wanted != event["status"]:
            changes["status"] = wanted
    if changes:
        with tx(conn):
            sets = ", ".join(f"{k} = ?" for k in changes)
            conn.execute(f"UPDATE events SET {sets} WHERE id = ?", (*changes.values(), event_id))
            audit.record(conn, stage="review", action="event_updated", user=user, target_type="event",
                         target_id=event_id, details={k: {"old": event[k], "new": v} for k, v in changes.items()})
    return get_event(conn, event_id)


def merge_events(conn: sqlite3.Connection, *, user: dict, target_id: int, source_id: int) -> dict:
    if target_id == source_id:
        raise ValueError("choose two different events")
    target, source = _event_or_error(conn, target_id), _event_or_error(conn, source_id)
    if target["status"] != "open" or source["status"] != "open":
        raise ValueError("only open events can be merged")
    with tx(conn):
        moved = 0
        for row in all_rows(conn, "SELECT * FROM event_items WHERE event_id = ?", (source_id,)):
            exists = one(conn, "SELECT status FROM event_items WHERE event_id = ? AND item_id = ?",
                         (target_id, row["item_id"]))
            if exists is None:
                conn.execute("UPDATE event_items SET event_id = ? WHERE event_id = ? AND item_id = ?",
                             (target_id, source_id, row["item_id"]))
                moved += 1
            else:
                conn.execute("DELETE FROM event_items WHERE event_id = ? AND item_id = ?", (source_id, row["item_id"]))
        for row in all_rows(conn, "SELECT * FROM social_candidates WHERE event_id = ?", (source_id,)):
            exists = one(conn, "SELECT status FROM social_candidates WHERE event_id = ? AND item_id = ?",
                         (target_id, row["item_id"]))
            if exists is None:
                conn.execute("UPDATE social_candidates SET event_id = ? WHERE event_id = ? AND item_id = ?",
                             (target_id, source_id, row["item_id"]))
            else:
                conn.execute("DELETE FROM social_candidates WHERE event_id = ? AND item_id = ?",
                             (source_id, row["item_id"]))
        stories = conn.execute("UPDATE stories SET event_id = ? WHERE event_id = ?", (target_id, source_id)).rowcount
        conn.execute("UPDATE events SET status = 'merged', merged_into = ? WHERE id = ?", (target_id, source_id))
        refresh_event_times(conn, [target_id])
        audit.record(conn, stage="review", action="events_merged", user=user, target_type="event", target_id=target_id,
                     details={"merged_event_id": source_id, "merged_title": source["title"],
                              "articles_moved": moved, "stories_moved": stories})
    return get_event(conn, target_id)


def split_event(conn: sqlite3.Connection, *, user: dict, event_id: int, item_ids: list[int],
                title: str | None = None) -> dict:
    _event_or_error(conn, event_id)
    rows = _check_articles(conn, item_ids)
    members = {r["item_id"] for r in all_rows(conn, "SELECT item_id FROM event_items WHERE event_id = ?"
                                                    " AND status != 'rejected'", (event_id,))}
    if not set(item_ids) <= members:
        raise ValueError("only articles in this event can be split off")
    if set(item_ids) == members:
        raise ValueError("leave at least one article in the original event")
    name = (title or rows[0]["headline_translated"] or rows[0]["headline"]).strip()[:300]
    now = now_iso()
    with tx(conn):
        cur = conn.execute("INSERT INTO events (title, first_seen, last_updated, created_method, created_by,"
                           " review_status, created_at) VALUES (?, ?, ?, 'split', ?, 'reviewed', ?)",
                           (name, now, now, user["id"], now))
        new_id = int(cur.lastrowid)
        for item_id in item_ids:
            _place(conn, event_id=new_id, item_id=item_id, user=user, method="split")
        refresh_event_times(conn, [event_id, new_id])
        audit.record(conn, stage="review", action="event_split", user=user, target_type="event", target_id=event_id,
                     details={"new_event_id": new_id, "item_ids": item_ids, "new_title": name})
    return get_event(conn, new_id)


def list_events(conn: sqlite3.Connection, *, status: str = "open", min_articles: int = 1,
                needs_review: bool | None = None, q: str | None = None, limit: int = 100,
                offset: int = 0) -> list[dict]:
    clauses, params = ["e.status = ?"], [status]
    if needs_review is not None:
        clauses.append("e.review_status = ?")
        params.append("needs_review" if needs_review else "reviewed")
    if q:
        clauses.append("(e.title LIKE ? OR e.topic LIKE ?)")
        params += [f"%{q}%", f"%{q}%"]
    sql = (
        "SELECT e.*,"
        " (SELECT COUNT(*) FROM event_items ei WHERE ei.event_id = e.id AND ei.status = 'accepted') AS accepted_articles,"
        " (SELECT COUNT(*) FROM event_items ei WHERE ei.event_id = e.id AND ei.status = 'candidate') AS candidate_articles,"
        " (SELECT COUNT(*) FROM social_candidates sc WHERE sc.event_id = e.id AND sc.status = 'accepted') AS accepted_posts,"
        " (SELECT COUNT(*) FROM social_candidates sc WHERE sc.event_id = e.id AND sc.status = 'candidate') AS candidate_posts,"
        " (SELECT COUNT(*) FROM stories s WHERE s.event_id = e.id) AS stories"
        f" FROM events e WHERE {' AND '.join(clauses)}"
        " AND (SELECT COUNT(*) FROM event_items ei WHERE ei.event_id = e.id AND ei.status != 'rejected') >= ?"
        " ORDER BY e.last_updated DESC, e.id DESC LIMIT ? OFFSET ?"
    )
    rows = all_rows(conn, sql, (*params, max(0, int(min_articles)), max(1, min(int(limit), 500)), max(0, int(offset))))
    for row in rows:
        row["independent_sources"] = source_groups(conn, row["id"])["count"]
    return rows


def _members(conn: sqlite3.Connection, event_id: int) -> list[dict]:
    rows = all_rows(
        conn,
        "SELECT ei.status AS match_status, ei.score, ei.method, ei.decided_at, u.username AS decided_by,"
        " i.id, i.url, i.headline, i.headline_translated, i.language, i.published_at, i.published_at_approx,"
        " i.time_source, i.duplicate_of, i.near_dup_status, o.domain AS outlet, o.name AS outlet_name,"
        " o.owner_group FROM event_items ei JOIN items i ON i.id = ei.item_id LEFT JOIN outlets o ON o.id = i.outlet_id"
        " LEFT JOIN users u ON u.id = ei.decided_by WHERE ei.event_id = ? AND i.kind = 'article'"
        " ORDER BY CASE ei.status WHEN 'candidate' THEN 0 WHEN 'accepted' THEN 1 ELSE 2 END, i.published_at",
        (event_id,))
    ents = entities_for(conn, [r["id"] for r in rows])
    for row in rows:
        row["entities"] = ents.get(row["id"], [])
    return rows


def social_for_event(conn: sqlite3.Connection, event_id: int) -> list[dict]:
    rows = all_rows(
        conn,
        "SELECT sc.status AS match_status, sc.score, sc.score_entities, sc.score_words, sc.score_time, sc.rank,"
        " sc.method, u.username AS decided_by, i.id, i.kind, i.url, i.platform, i.account_handle, i.caption, i.transcript,"
        " i.headline, i.headline_translated, i.published_at, i.account_is_public,"
        " (SELECT r.file_name FROM readings r WHERE r.item_id = i.id AND r.file_name IS NOT NULL ORDER BY r.id LIMIT 1) AS file_name,"
        " (SELECT substr(r.text, 1, 400) FROM readings r WHERE r.item_id = i.id AND r.status = 'done' ORDER BY r.id LIMIT 1) AS read_excerpt"
        " FROM social_candidates sc"
        " JOIN items i ON i.id = sc.item_id LEFT JOIN users u ON u.id = sc.decided_by WHERE sc.event_id = ?"
        " ORDER BY CASE sc.status WHEN 'accepted' THEN 0 WHEN 'candidate' THEN 1 ELSE 2 END, sc.rank, sc.score DESC",
        (event_id,))
    ents = entities_for(conn, [r["id"] for r in rows])
    for row in rows:
        row["entities"] = ents.get(row["id"], [])
    return rows


def get_event(conn: sqlite3.Connection, event_id: int) -> dict:
    event = _event_or_error(conn, event_id)
    event["articles"] = _members(conn, event_id)
    event["social"] = social_for_event(conn, event_id)
    event["sources"] = source_groups(conn, event_id)
    event["suggested_label"], event["suggested_label_reason"] = suggest_label(conn, event_id, "article")
    event["stories"] = all_rows(conn, "SELECT s.id, s.title, s.status, s.updated_at, u.username AS owner FROM stories s"
                                      " JOIN users u ON u.id = s.owner_user_id WHERE s.event_id = ? ORDER BY s.id",
                                (event_id,))
    if event["status"] == "merged" and event["merged_into"]:
        event["merged_into_title"] = scalar(conn, "SELECT title FROM events WHERE id = ?", (event["merged_into"],))
    return event


def unassigned(conn: sqlite3.Connection, limit: int = 300) -> list[dict]:
    rows = unassigned_articles(conn, limit=limit)
    ents = entities_for(conn, [r["id"] for r in rows])
    for row in rows:
        row["entities"] = ents.get(row["id"], [])
    return rows
