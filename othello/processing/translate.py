"""Stage 2: translation of headlines into the profile's working language (answer C1).

Sources may be in any language. Headlines already in the working language
are left alone. Others are translated by a model (local by default), typed
in by a person ("manual" mode), or left untranslated ("off"). The original
headline is always kept; the translation is stored beside it.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Callable

from .. import audit
from ..db import all_rows, one, tx
from ..languages import language_name, normalize_language
from ..models import ModelBlocked, ModelError, extract_items
from ..models.service import ModelService
from ..text import clean_headline, normalize_text
from . import Progress, ShouldStop, never_stop, no_progress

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
                    "source_language": {"type": "string"},
                    "translation": {"type": "string"},
                },
                "required": ["id", "source_language", "translation"],
                "additionalProperties": False,
            },
        }
    },
    "required": ["items"],
    "additionalProperties": False,
}


def build_prompt(headlines: list[str], target: str) -> tuple[str, str]:
    name = language_name(target)
    system = (
        f"You translate news headlines into {name}. Translate each headline faithfully: keep its meaning, "
        "names, numbers and tone, and do not add, remove or explain anything. If a headline is already in "
        f"{name}, copy it unchanged. Also give the ISO 639-1 code of the headline's original language. "
        'Reply with JSON only, in this form: {"items": [{"id": 1, "source_language": "es", '
        '"translation": "..."}]}'
    )
    lines = [json.dumps({"id": i, "text": h}, ensure_ascii=False) for i, h in enumerate(headlines, start=1)]
    return system, "Headlines:\n" + "\n".join(lines)


def run_translation(conn: sqlite3.Connection, *, profile: dict, user: dict | None = None,
                    run_id: int | None = None, progress: Progress = no_progress,
                    should_stop: ShouldStop = never_stop, factory: Callable | None = None) -> dict:
    settings = profile["settings"]
    mode = settings["modes"]["translation"]
    target = settings["working_language"]
    stats = {"not_needed": 0, "translated": 0, "copied_from_original": 0, "failed": 0,
             "waiting_for_person": 0, "skipped": 0, "errors": [], "mode": mode}
    with tx(conn):
        stats["not_needed"] = conn.execute(
            "UPDATE items SET translation_status = 'not_needed', translation_lang = ?"
            " WHERE translation_status = 'pending' AND language = ?", (target, target)).rowcount
        if mode == "off":
            stats["skipped"] = conn.execute(
                "UPDATE items SET translation_status = 'skipped' WHERE translation_status = 'pending'").rowcount
        # Confirmed copies take the translation of their original when it already has one.
        stats["copied_from_original"] = conn.execute(
            "UPDATE items SET headline_translated = (SELECT o.headline_translated FROM items o WHERE o.id = items.duplicate_of),"
            " translation_lang = ?, translation_status = 'done', translation_method = 'copied from original'"
            " WHERE translation_status = 'pending' AND duplicate_of IS NOT NULL AND EXISTS ("
            "  SELECT 1 FROM items o WHERE o.id = items.duplicate_of AND o.translation_status = 'done'"
            "  AND o.headline_translated IS NOT NULL AND o.headline = items.headline)", (target,)).rowcount
    pending = all_rows(conn, "SELECT id, headline FROM items WHERE translation_status = 'pending' ORDER BY id")
    if mode != "auto" or not pending:
        stats["waiting_for_person"] = len(pending) if mode == "manual" else 0
        _audit_run(conn, user, stats, None)
        return stats
    spec = settings["models"]["translate"]
    if spec.get("provider") in (None, "", "none"):
        stats["waiting_for_person"] = len(pending)
        stats["errors"].append("No translation model is chosen in this profile. Translate by hand or choose one.")
        _audit_run(conn, user, stats, spec)
        return stats
    with ModelService(conn, user=user, run_id=run_id, factory=factory) as service:
        for start in range(0, len(pending), BATCH_SIZE):
            if should_stop():
                break
            batch = pending[start:start + BATCH_SIZE]
            progress(start, len(pending), f"Translating headlines {start + 1} to {start + len(batch)} of {len(pending)}")
            system, user_text = build_prompt([b["headline"] for b in batch], target)
            mapping: dict[int, dict] = {}
            served = spec["model"]
            try:
                result = service.chat("translate", spec, system=system, user_text=user_text, json_schema=SCHEMA,
                                      temperature=0.0, max_tokens=4000, effort="low")
                served = result.model
                for entry in extract_items(result.text):
                    if str(entry.get("id", "")).isdigit():
                        mapping[int(entry["id"])] = entry
            except ModelBlocked as exc:
                stats["errors"].append(str(exc))
                break
            except ModelError as exc:
                stats["errors"].append(str(exc))
            method = f"model:{spec['provider']}/{served}"
            with tx(conn):
                for local_id, item in enumerate(batch, start=1):
                    entry = mapping.get(local_id) or {}
                    text = clean_headline(entry.get("translation"))[:1000]
                    detected = normalize_language(entry.get("source_language"))
                    unchanged = text and normalize_text(text) == normalize_text(item["headline"])
                    if text and (detected == target or unchanged):
                        conn.execute("UPDATE items SET translation_status = 'not_needed', translation_lang = ?,"
                                     " language = COALESCE(language, ?) WHERE id = ?", (target, target, item["id"]))
                        stats["not_needed"] += 1
                    elif text:
                        conn.execute("UPDATE items SET headline_translated = ?, translation_lang = ?,"
                                     " translation_status = 'done', translation_method = ?,"
                                     " language = COALESCE(language, ?) WHERE id = ?",
                                     (text, target, method, detected, item["id"]))
                        stats["translated"] += 1
                    else:
                        conn.execute("UPDATE items SET translation_status = 'failed' WHERE id = ?", (item["id"],))
                        stats["failed"] += 1
        progress(len(pending), len(pending), "Translation finished")
    _audit_run(conn, user, stats, spec)
    return stats


def _audit_run(conn, user, stats, spec) -> None:
    if not any(stats[k] for k in ("not_needed", "translated", "copied_from_original", "failed", "skipped")) \
            and not stats["errors"]:
        return
    audit.record(conn, stage="translation", action="translation_run", user=user,
                 details={**stats, "model": spec})


def set_translation(conn: sqlite3.Connection, *, item_id: int, text: str, user: dict) -> dict:
    """A person types or corrects a translation. An empty text sends the item back to the queue."""
    item = one(conn, "SELECT id, headline, headline_translated, translation_status FROM items WHERE id = ?", (item_id,))
    if item is None:
        raise LookupError("item not found")
    clean = clean_headline(text)[:1000]
    with tx(conn):
        if clean:
            conn.execute("UPDATE items SET headline_translated = ?, translation_status = 'done',"
                         " translation_method = 'manual' WHERE id = ?", (clean, item_id))
        else:
            conn.execute("UPDATE items SET headline_translated = NULL, translation_status = 'pending',"
                         " translation_method = NULL WHERE id = ?", (item_id,))
        audit.record(conn, stage="translation", action="translation_edited", user=user, target_type="item",
                     target_id=item_id, details={"old": item["headline_translated"], "new": clean or None})
    return one(conn, "SELECT * FROM items WHERE id = ?", (item_id,))  # type: ignore[return-value]


def retry_failed(conn: sqlite3.Connection, user: dict | None) -> int:
    with tx(conn):
        count = conn.execute("UPDATE items SET translation_status = 'pending' WHERE translation_status = 'failed'").rowcount
        if count:
            audit.record(conn, stage="translation", action="translation_retry_queued", user=user,
                         details={"items": count})
    return count
