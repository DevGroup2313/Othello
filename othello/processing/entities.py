"""Stage 2: entity tagging (answer A5).

People, places and organisations named in each headline. A person does this
by default; a small local model or an API model is an optional helper
("auto" mode). Entities feed event grouping (Stage 3) and social ranking
(Stage 4). Translated headlines are used when they exist, so entities from
different languages line up.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Callable

from .. import audit
from ..db import all_rows, one, tx
from ..models import ModelBlocked, ModelError, extract_items
from ..models.service import ModelService
from ..text import normalize_text
from ..util import now_iso
from . import Progress, ShouldStop, never_stop, no_progress

ENTITY_TYPES = ("person", "place", "org", "other")
BATCH_SIZE = 10
SCHEMA = {
    "type": "object",
    "properties": {
        "items": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "id": {"type": "integer"},
                    "entities": {
                        "type": "array",
                        "items": {
                            "type": "object",
                            "properties": {
                                "name": {"type": "string"},
                                "type": {"type": "string", "enum": list(ENTITY_TYPES)},
                            },
                            "required": ["name", "type"],
                            "additionalProperties": False,
                        },
                    },
                },
                "required": ["id", "entities"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["items"],
    "additionalProperties": False,
}


def entity_norm(name: str) -> str:
    norm = normalize_text(name)
    for article in ("the ", "la ", "le ", "el ", "der ", "die ", "das "):
        if norm.startswith(article) and len(norm) > len(article) + 2:
            norm = norm[len(article):]
            break
    return norm


def matching_text(item: dict) -> str:
    base = item.get("headline_translated") or item.get("headline") or ""
    extra = (item.get("read_excerpt") or "").strip()
    return f"{base}. {extra}" if extra else base


def _upsert_entity(conn: sqlite3.Connection, name: str, etype: str) -> int:
    clean = " ".join(name.split())[:200]
    norm = entity_norm(clean)
    if not norm:
        raise ValueError("an entity needs a name")
    etype = etype if etype in ENTITY_TYPES else "other"
    row = conn.execute("SELECT id FROM entities WHERE type = ? AND norm = ?", (etype, norm)).fetchone()
    if row:
        return int(row[0])
    return int(conn.execute("INSERT INTO entities (name, type, norm) VALUES (?, ?, ?)", (clean, etype, norm)).lastrowid)


def add_entity(conn: sqlite3.Connection, *, item_id: int, name: str, etype: str, user: dict | None,
               method: str = "manual", model: str | None = None, record: bool = True) -> dict:
    if one(conn, "SELECT id FROM items WHERE id = ?", (item_id,)) is None:
        raise LookupError("item not found")
    with tx(conn):
        entity_id = _upsert_entity(conn, name, etype)
        conn.execute("INSERT OR IGNORE INTO item_entities (item_id, entity_id, method, model, user_id, created_at)"
                     " VALUES (?, ?, ?, ?, ?, ?)",
                     (item_id, entity_id, method, model, user["id"] if user else None, now_iso()))
        conn.execute("UPDATE items SET entities_status = 'done', entities_method = COALESCE(entities_method, ?)"
                     " WHERE id = ?", (method, item_id))
        if record:
            audit.record(conn, stage="entities", action="entity_added", user=user, target_type="item",
                         target_id=item_id, details={"name": name, "type": etype, "method": method})
    return one(conn, "SELECT * FROM entities WHERE id = ?", (entity_id,))  # type: ignore[return-value]


def remove_entity(conn: sqlite3.Connection, *, item_id: int, entity_id: int, user: dict) -> None:
    entity = one(conn, "SELECT * FROM entities WHERE id = ?", (entity_id,))
    with tx(conn):
        deleted = conn.execute("DELETE FROM item_entities WHERE item_id = ? AND entity_id = ?",
                               (item_id, entity_id)).rowcount
        if deleted:
            audit.record(conn, stage="entities", action="entity_removed", user=user, target_type="item",
                         target_id=item_id, details={"name": entity["name"] if entity else None,
                                                     "type": entity["type"] if entity else None})


def mark_done(conn: sqlite3.Connection, *, item_id: int, user: dict) -> None:
    """A person confirms an item's entities are complete (possibly none)."""
    with tx(conn):
        conn.execute("UPDATE items SET entities_status = 'done', entities_method = COALESCE(entities_method, 'manual')"
                     " WHERE id = ?", (item_id,))
        audit.record(conn, stage="entities", action="entities_confirmed", user=user, target_type="item",
                     target_id=item_id)


def entities_for(conn: sqlite3.Connection, item_ids: list[int]) -> dict[int, list[dict]]:
    if not item_ids:
        return {}
    out: dict[int, list[dict]] = {i: [] for i in item_ids}
    for chunk_start in range(0, len(item_ids), 500):
        chunk = item_ids[chunk_start:chunk_start + 500]
        marks = ",".join("?" * len(chunk))
        for row in conn.execute(
                f"SELECT ie.item_id, e.id, e.name, e.type, e.norm, ie.method FROM item_entities ie"
                f" JOIN entities e ON e.id = ie.entity_id WHERE ie.item_id IN ({marks}) ORDER BY e.name", chunk):
            out[row["item_id"]].append({"id": row["id"], "name": row["name"], "type": row["type"],
                                        "norm": row["norm"], "method": row["method"]})
    return out


def build_prompt(texts: list[str]) -> tuple[str, str]:
    system = (
        "You tag named entities in news headlines. For each headline, list the people (person), places "
        "(place) and organisations (org) it names, using each name as written. Only list names that appear "
        "in the headline; do not guess. A headline may have no entities. Reply with JSON only, in this form: "
        '{"items": [{"id": 1, "entities": [{"name": "...", "type": "person"}]}]}'
    )
    lines = [json.dumps({"id": i, "text": t}, ensure_ascii=False) for i, t in enumerate(texts, start=1)]
    return system, "Headlines:\n" + "\n".join(lines)


def run_entities(conn: sqlite3.Connection, *, profile: dict, user: dict | None = None, run_id: int | None = None,
                 progress: Progress = no_progress, should_stop: ShouldStop = never_stop,
                 factory: Callable | None = None) -> dict:
    settings = profile["settings"]
    mode = settings["modes"]["entities"]
    pending = all_rows(conn, "SELECT id, headline, headline_translated,"
                             " (SELECT substr(r.text, 1, 500) FROM readings r WHERE r.item_id = items.id"
                             "  AND r.status = 'done' AND items.kind = 'document' ORDER BY r.id LIMIT 1) AS read_excerpt"
                             " FROM items WHERE entities_status = 'pending' AND (near_dup_status != 'duplicate')"
                             " ORDER BY id")
    stats = {"tagged": 0, "entities_added": 0, "failed": 0, "waiting_for_person": 0, "errors": [], "mode": mode}
    stats.update(_copy_from_originals(conn))
    if mode != "auto" or not pending:
        stats["waiting_for_person"] = len(pending) if mode == "manual" else 0
        return stats
    spec = settings["models"]["entities"]
    if spec.get("provider") in (None, "", "none"):
        stats["waiting_for_person"] = len(pending)
        stats["errors"].append("No entity model is chosen in this profile. Tag entities by hand or choose one.")
        return stats
    with ModelService(conn, user=user, run_id=run_id, factory=factory) as service:
        for start in range(0, len(pending), BATCH_SIZE):
            if should_stop():
                break
            batch = pending[start:start + BATCH_SIZE]
            progress(start, len(pending), f"Tagging entities {start + 1} to {start + len(batch)} of {len(pending)}")
            system, user_text = build_prompt([matching_text(b) for b in batch])
            mapping: dict[int, list] = {}
            served = spec["model"]
            ok = False
            try:
                result = service.chat("entities", spec, system=system, user_text=user_text, json_schema=SCHEMA,
                                      temperature=0.0, max_tokens=4000, effort="low")
                served = result.model
                for entry in extract_items(result.text):
                    if str(entry.get("id", "")).isdigit():
                        mapping[int(entry["id"])] = entry.get("entities") or []
                ok = True
            except ModelBlocked as exc:
                stats["errors"].append(str(exc))
                break
            except ModelError as exc:
                stats["errors"].append(str(exc))
            with tx(conn):
                for local_id, item in enumerate(batch, start=1):
                    if not ok or local_id not in mapping:
                        conn.execute("UPDATE items SET entities_status = 'failed' WHERE id = ?", (item["id"],))
                        stats["failed"] += 1
                        continue
                    text_norm = normalize_text(matching_text(item))
                    for ent in mapping[local_id][:20]:
                        if not isinstance(ent, dict):
                            continue
                        name = str(ent.get("name") or "").strip()
                        # Keep only names that really appear in the headline (guards against invented entities).
                        if not name or entity_norm(name) not in text_norm:
                            continue
                        add_entity(conn, item_id=item["id"], name=name, etype=str(ent.get("type") or "other"),
                                   user=None, method="model", model=f"{spec['provider']}/{served}", record=False)
                        stats["entities_added"] += 1
                    conn.execute("UPDATE items SET entities_status = 'done', entities_method = 'model' WHERE id = ?",
                                 (item["id"],))
                    stats["tagged"] += 1
        progress(len(pending), len(pending), "Entity tagging finished")
    stats["copied_from_original"] += _copy_from_originals(conn)["copied_from_original"]
    audit.record(conn, stage="entities", action="entity_run", user=user, details={**stats, "model": spec})
    return stats


def _copy_from_originals(conn: sqlite3.Connection) -> dict:
    """Confirmed copies share their original's entities."""
    rows = all_rows(conn, "SELECT i.id, i.duplicate_of FROM items i JOIN items o ON o.id = i.duplicate_of"
                          " WHERE i.entities_status = 'pending' AND i.near_dup_status = 'duplicate'"
                          " AND o.entities_status = 'done'")
    if not rows:
        return {"copied_from_original": 0}
    with tx(conn):
        for row in rows:
            conn.execute("INSERT OR IGNORE INTO item_entities (item_id, entity_id, method, model, user_id, created_at)"
                         " SELECT ?, entity_id, 'copied', model, NULL, ? FROM item_entities WHERE item_id = ?",
                         (row["id"], now_iso(), row["duplicate_of"]))
            conn.execute("UPDATE items SET entities_status = 'done', entities_method = 'copied' WHERE id = ?",
                         (row["id"],))
    return {"copied_from_original": len(rows)}


def retry_failed(conn: sqlite3.Connection, user: dict | None) -> int:
    with tx(conn):
        count = conn.execute("UPDATE items SET entities_status = 'pending' WHERE entities_status = 'failed'").rowcount
        if count:
            audit.record(conn, stage="entities", action="entity_retry_queued", user=user, details={"items": count})
    return count
