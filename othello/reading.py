"""Stage 2: reading files and pages with the text, picture and video readers.

How files arrive:
* Upload: the file waits in the data folder's `inbox` until it has been read,
  then it is deleted. Only what was read is kept, with the file's SHA-256
  fingerprint (answer: "only what was read").
* Folder: files are read where they are on this computer and never copied.
* Article page: fetched only when a person asks and the profile allows it
  (off by default).

Modes: in "auto" the readers run with the profile's models. In "manual" (and
whenever no model is chosen) pictures and videos wait for a person to write a
description or transcript; text documents are always extracted, because that
needs no model.
"""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import audit
from .db import all_rows, one, tx
from .models import ModelBlocked, ModelError
from .models.service import ModelService
from .netguard import make_client
from .processing import Progress, ShouldStop, never_stop, no_progress
from .readers import ReaderError, ReadResult, clip, first_sentence, reader_for
from .readers.picture import picture_facts, read_picture
from .readers.text import fetch_article, read_text_file
from .readers.video import read_video, video_facts
from .settings import is_offline
from .text import fingerprint, keywords, url_hash
from .util import dumps, loads, now_iso, to_iso

FOLDER_LIMIT = 1000        # most files added from one folder at a time
FOLDER_SCAN_LIMIT = 50_000  # most files looked at in one folder (so a huge folder cannot hang Othello)
READER_NAMES = {"text": "text", "picture": "picture", "video": "video and audio"}


# ------------------------------------------------------------------ intake

def allowed_types(profile: dict) -> dict[str, list[str]]:
    readers = profile["settings"]["readers"]
    return {name: cfg["types"] for name, cfg in readers.items() if cfg.get("enabled")}


def reader_or_error(profile: dict, ext: str) -> str:
    ext = ext.lower().lstrip(".")
    reader = reader_for(ext)
    if reader is None:
        raise ValueError(f"Othello has no reader for .{ext} files.")
    cfg = profile["settings"]["readers"][reader]
    if not cfg.get("enabled"):
        raise ValueError(f"The {READER_NAMES[reader]} reader is turned off in your profile.")
    if ext not in cfg["types"]:
        raise ValueError(f".{ext} files are not chosen in your profile's {READER_NAMES[reader]} reader settings.")
    return reader


def sha256_file(path: Path) -> tuple[str, int]:
    digest, size = hashlib.sha256(), 0
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    return digest.hexdigest(), size


def file_source(conn: sqlite3.Connection) -> dict:
    row = one(conn, "SELECT * FROM sources WHERE kind = 'file_import' ORDER BY id LIMIT 1")
    if row is None:
        with tx(conn):
            conn.execute("INSERT INTO sources (kind, name, enabled, config_json, created_at)"
                         " VALUES ('file_import', 'Files you added', 1, '{}', ?)", (now_iso(),))
        row = one(conn, "SELECT * FROM sources WHERE kind = 'file_import' ORDER BY id LIMIT 1")
    return row  # type: ignore[return-value]


def title_from_name(name: str) -> str:
    stem = Path(name).stem
    return re.sub(r"[_\-]+", " ", stem).strip() or name


def add_file(conn: sqlite3.Connection, *, user: dict | None, profile: dict, path: Path, origin: str, file_name: str,
             sha256: str, size: int, item_id: int | None = None, mtime: float | None = None) -> dict:
    """Register a file to be read. Without item_id it becomes a new 'document' item."""
    ext = Path(file_name).suffix.lower().lstrip(".")
    reader = reader_or_error(profile, ext)
    now = now_iso()
    with tx(conn):
        if item_id is not None:
            if one(conn, "SELECT id FROM items WHERE id = ?", (item_id,)) is None:
                raise LookupError("item not found")
        else:
            url = f"file:sha256:{sha256}"
            existing = one(conn, "SELECT id FROM items WHERE url_hash = ?", (url_hash(url),))
            if existing:
                item_id = existing["id"]
            else:
                headline = title_from_name(file_name)
                published = to_iso(datetime.fromtimestamp(mtime, tz=timezone.utc)) if mtime else now
                item_id = int(conn.execute(
                    "INSERT INTO items (kind, source_id, url, url_clean, url_hash, headline, published_at,"
                    " published_at_approx, time_source, fetched_at, fingerprint, created_at)"
                    " VALUES ('document', ?, ?, ?, ?, ?, ?, 1, 'file', ?, ?, ?)",
                    (file_source(conn)["id"], url, url, url_hash(url), headline, published, now,
                     fingerprint(headline), now)).lastrowid)
        duplicate = one(conn, "SELECT id FROM readings WHERE item_id = ? AND file_sha256 = ?", (item_id, sha256))
        if duplicate:
            old = get_reading(conn, duplicate["id"])
            lost = old["status"] in ("pending", "waiting") and not old["file_kept"]
            if old["status"] not in ("skipped", "failed") and not lost:
                old["duplicate"] = True
                return old
            # Added again after it was removed, could not be read, or its file went missing: read this copy.
            if old["origin"] == "upload" and old["file_kept"] and old["file_path"] != str(path):
                Path(old["file_path"]).unlink(missing_ok=True)
            conn.execute("UPDATE readings SET status = ?, origin = ?, file_name = ?, file_size = ?, file_path = ?,"
                         " error = NULL WHERE id = ?", ("waiting" if old["status"] == "waiting" else "pending", origin,
                                                       file_name[:300], size, str(path), old["id"]))
            audit.record(conn, stage="processing", action="file_added", user=user, target_type="item",
                         target_id=item_id, details={"file": file_name, "reader": reader, "origin": origin,
                                                     "bytes": size, "sha256": sha256, "reading_id": old["id"],
                                                     "added_again": True, "previous_status": old["status"]})
            reading = get_reading(conn, old["id"])
            reading["duplicate"] = False
            return reading
        reading_id = int(conn.execute(
            "INSERT INTO readings (item_id, reader, origin, file_name, file_ext, file_size, file_sha256, file_path,"
            " status, created_by, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?)",
            (item_id, reader, origin, file_name[:300], ext, size, sha256, str(path), user["id"] if user else None,
             now)).lastrowid)
        audit.record(conn, stage="processing", action="file_added", user=user, target_type="item", target_id=item_id,
                     details={"file": file_name, "reader": reader, "origin": origin, "bytes": size, "sha256": sha256,
                              "reading_id": reading_id})
    reading = get_reading(conn, reading_id)
    reading["duplicate"] = False
    return reading


def _files_in(root: Path, recursive: bool):
    """Files in a folder, in name order, leaving out hidden files and folders (names starting with a dot)."""
    if not recursive:
        for path in sorted(root.iterdir()):
            if not path.name.startswith(".") and path.is_file():
                yield path
        return
    for folder, subfolders, names in os.walk(root):
        subfolders[:] = sorted(d for d in subfolders if not d.startswith("."))
        for name in sorted(names):
            if not name.startswith("."):
                yield Path(folder) / name


def add_folder(conn: sqlite3.Connection, *, user: dict | None, profile: dict, folder: str,
               recursive: bool = True) -> dict:
    """Read every chosen file type in a folder where it is (no copies are made)."""
    root = Path(folder).expanduser()
    if not root.is_dir():
        raise ValueError("That folder was not found on this computer.")
    wanted = {t for types in allowed_types(profile).values() for t in types}
    found: list[Path] = []
    looked_at, more = 0, False
    for path in _files_in(root, recursive):
        looked_at += 1
        if path.suffix.lower().lstrip(".") in wanted:
            if len(found) >= FOLDER_LIMIT:
                more = True
                break
            found.append(path)
        if looked_at >= FOLDER_SCAN_LIMIT:
            more = True
            break
    stats: dict = {"folder": str(root), "found": len(found), "added": 0, "already_added": 0, "errors": [],
                   "stopped_early": more}
    for path in found:
        try:
            sha, size = sha256_file(path)
            reading = add_file(conn, user=user, profile=profile, path=path, origin="folder", file_name=path.name,
                               sha256=sha, size=size, mtime=path.stat().st_mtime)
            stats["already_added" if reading["duplicate"] else "added"] += 1
        except (ValueError, OSError, LookupError) as exc:
            stats["errors"].append(f"{path.name}: {exc}")
    audit.record(conn, stage="processing", action="folder_added", user=user,
                 details={k: v for k, v in stats.items() if k != "errors"} | {"errors": stats["errors"][:20]})
    return stats


def read_article_page(conn: sqlite3.Connection, *, user: dict, profile: dict, item_id: int,
                      client_factory: Callable = make_client) -> dict:
    """Fetch and read one article's web page. Only on request, and only if the profile allows it."""
    if profile["settings"]["readers"]["text"]["article_pages"] != "on_request":
        raise ValueError("Reading article pages is turned off in your profile. Turn it on in the profile's readers "
                         "settings to use it.")
    item = one(conn, "SELECT id, kind, url FROM items WHERE id = ?", (item_id,))
    if item is None:
        raise LookupError("item not found")
    if item["kind"] != "article":
        raise ValueError("Only news articles have a web page to read.")
    offline = is_offline(conn)
    if offline:
        raise ValueError("Offline mode is on, so the article page was not fetched.")
    with client_factory(offline=offline, timeout=30.0) as client:
        try:
            result = fetch_article(item["url"], client)
        except ReaderError as exc:
            raise ValueError(str(exc)) from exc
    now = now_iso()
    with tx(conn):
        existing = one(conn, "SELECT id FROM readings WHERE item_id = ? AND origin = 'article_page'", (item_id,))
        if existing:
            reading_id = existing["id"]
        else:
            reading_id = int(conn.execute(
                "INSERT INTO readings (item_id, reader, origin, status, created_by, created_at)"
                " VALUES (?, 'text', 'article_page', 'pending', ?, ?)", (item_id, user["id"], now)).lastrowid)
        _store(conn, reading_id, result)
        audit.record(conn, stage="processing", action="article_page_read", user=user, target_type="item",
                     target_id=item_id, details={"url": item["url"], "characters": len(result.text),
                                                 "method": result.method})
    return get_reading(conn, reading_id)


# ------------------------------------------------------------------ the stage

def _needs_person(reading: dict, settings: dict) -> bool:
    if reading["reader"] == "text":
        return False
    if settings["modes"]["reading"] == "manual":
        return True
    models = settings["models"]
    vision = models["vision"].get("provider") not in (None, "", "none")
    if reading["reader"] == "picture":
        return not vision
    speech = models["transcribe"].get("provider") not in (None, "", "none")
    return not speech and not (vision and settings["readers"]["video"]["frames"])


def run_reading(conn: sqlite3.Connection, *, profile: dict, user: dict | None = None,
                progress: Progress = no_progress, should_stop: ShouldStop = never_stop,
                factory: Callable | None = None, transcriber_factory: Callable | None = None) -> dict:
    settings = profile["settings"]
    mode = settings["modes"]["reading"]
    pending = all_rows(conn, "SELECT * FROM readings WHERE status = 'pending' ORDER BY id")
    stats: dict = {"files": len(pending), "read": 0, "waiting_for_person": 0, "failed": 0, "reader_off": 0,
                   "errors": [], "mode": mode}
    if not pending:
        return stats
    language = settings["working_language"]
    with ModelService(conn, user=user, factory=factory, transcriber_factory=transcriber_factory) as service:
        for index, reading in enumerate(pending):
            if should_stop():
                break
            progress(index, len(pending), f"Reading {reading['file_name'] or 'an item'} ({index + 1} of {len(pending)})")
            if not settings["readers"][reading["reader"]]["enabled"]:
                stats["reader_off"] += 1
                continue
            path = Path(reading["file_path"]) if reading["file_path"] else None
            if path is None or not path.exists():
                _fail(conn, reading, "The file is no longer where it was added, so it could not be read.")
                stats["failed"] += 1
                continue
            try:
                if _needs_person(reading, settings):
                    facts = picture_facts(path) if reading["reader"] == "picture" else video_facts(path)
                    _wait(conn, reading, facts)
                    stats["waiting_for_person"] += 1
                    continue
                if reading["reader"] == "text":
                    result = read_text_file(path)
                elif reading["reader"] == "picture":
                    result = read_picture(path, service=service, spec=settings["models"]["vision"], language=language)
                else:
                    result = read_video(path, service=service, settings=settings, language=language)
            except ModelBlocked as exc:
                stats["errors"].append(str(exc))
                break  # offline, no key or spending cap: the rest stay waiting for the next run
            except (ModelError, ReaderError) as exc:
                _fail(conn, reading, str(exc))
                stats["failed"] += 1
                continue
            except Exception as exc:  # a damaged file must not stop the other files
                _fail(conn, reading, f"Unexpected problem while reading: {exc}")
                stats["failed"] += 1
                continue
            apply_result(conn, reading, result, user=None, settings=settings)
            stats["read"] += 1
    progress(len(pending), len(pending), "Reading finished")
    audit.record(conn, stage="processing", action="reading_run", user=user, details=stats)
    return stats


def _store(conn: sqlite3.Connection, reading_id: int, result: ReadResult) -> None:
    conn.execute("UPDATE readings SET status = 'done', method = ?, title = ?, text = ?, language = ?, details_json = ?,"
                 " model_call_ids = ?, error = NULL, read_at = ? WHERE id = ?",
                 (result.method, (result.title or "")[:300] or None, result.text, result.language,
                  dumps(result.details), dumps(result.model_call_ids), now_iso(), reading_id))


def _fail(conn: sqlite3.Connection, reading: dict, message: str) -> None:
    with tx(conn):
        conn.execute("UPDATE readings SET status = 'failed', error = ? WHERE id = ?", (message[:1000], reading["id"]))


def _wait(conn: sqlite3.Connection, reading: dict, facts: dict) -> None:
    details = {**loads(reading.get("details_json"), {}), **facts}
    with tx(conn):
        conn.execute("UPDATE readings SET status = 'waiting', details_json = ? WHERE id = ?",
                     (dumps(details), reading["id"]))


def _forget_upload(conn: sqlite3.Connection, reading: dict) -> None:
    """Delete an uploaded file once it has been read: only what was read is kept."""
    if reading["origin"] == "upload" and reading["file_path"]:
        Path(reading["file_path"]).unlink(missing_ok=True)
        conn.execute("UPDATE readings SET file_path = NULL WHERE id = ?", (reading["id"],))


def apply_result(conn: sqlite3.Connection, reading: dict, result: ReadResult, *, user: dict | None,
                 settings: dict | None = None) -> None:
    with tx(conn):
        _store(conn, reading["id"], result)
        item = one(conn, "SELECT * FROM items WHERE id = ?", (reading["item_id"],))
        before = reading.get("details") if isinstance(reading.get("details"), dict) else loads(reading.get("details_json"), {})
        if item and item["kind"] == "document":
            changes: dict = {}
            # The headline came from the file name or from this reader's last title, so it may follow the new text.
            from_reader = {title_from_name(reading["file_name"] or ""), (reading.get("title") or "")[:300]}
            if result.title and item["headline"] in from_reader and item["headline"] != result.title[:300]:
                changes.update(headline=result.title[:300], fingerprint=fingerprint(result.title[:300]),
                               headline_translated=None, translation_status="pending", near_dup_status="pending")
            if result.language and not item["language"]:
                changes["language"] = result.language
            if result.published_at:
                changes.update(published_at=result.published_at, published_at_approx=0, time_source="file details")
            if changes:
                sets = ", ".join(f"{k} = ?" for k in changes)
                conn.execute(f"UPDATE items SET {sets} WHERE id = ?", (*changes.values(), item["id"]))
        if item and item["kind"] == "social" and reading["reader"] == "video":
            # Only what is said goes into the post's transcript (M5); frame descriptions are used for matching only.
            current = (item["transcript"] or "").strip()
            earlier = (before.get("transcript_plain") or "")[:20000].strip()
            spoken = (result.details.get("transcript_plain") or "").strip()
            if spoken and (not current or current == earlier):  # never replace a transcript a person typed
                conn.execute("UPDATE items SET transcript = ? WHERE id = ?", (spoken[:20000], item["id"]))
        _forget_upload(conn, reading)
        audit.record(conn, stage="processing", action="file_read" if result.method != "manual" else "reading_written",
                     user=user, target_type="item", target_id=reading["item_id"],
                     details={"reading_id": reading["id"], "reader": reading["reader"], "method": result.method,
                              "characters": len(result.text), "model_call_ids": result.model_call_ids})


def write_reading(conn: sqlite3.Connection, *, user: dict, reading_id: int, text: str, title: str | None = None) -> dict:
    """A person writes (or corrects) the description or transcript."""
    reading = get_reading(conn, reading_id)
    clean = (text or "").strip()
    if not clean:
        raise ValueError("Write the description or transcript first.")
    details = dict(reading["details"])
    if reading["reader"] == "video":
        details = {**details, "transcript_plain": clean}
    result = ReadResult(text=clip(clean), title=(title or first_sentence(clean))[:300], method="manual",
                        details=details)
    apply_result(conn, reading, result, user=user)
    return get_reading(conn, reading_id)


def retry_reading(conn: sqlite3.Connection, *, user: dict, reading_id: int) -> dict:
    reading = get_reading(conn, reading_id)
    if reading["status"] == "pending":
        raise ValueError("This file is already waiting to be read.")
    if reading["origin"] == "upload" and not reading["file_path"]:
        raise ValueError("The uploaded file was already deleted after reading. Upload it again to read it again.")
    if reading["origin"] == "article_page":
        raise ValueError("Use “Read the full article” on the item to fetch the page again.")
    if not reading["file_kept"]:
        raise ValueError("The file is no longer where it was added from, so it cannot be read again.")
    with tx(conn):
        conn.execute("UPDATE readings SET status = 'pending', error = NULL WHERE id = ?", (reading_id,))
        audit.record(conn, stage="processing", action="reading_retry_queued", user=user, target_type="item",
                     target_id=reading["item_id"], details={"reading_id": reading_id})
    return get_reading(conn, reading_id)


def remove_reading(conn: sqlite3.Connection, *, user: dict, reading_id: int) -> None:
    reading = get_reading(conn, reading_id)
    with tx(conn):
        conn.execute("UPDATE readings SET status = 'skipped' WHERE id = ?", (reading_id,))
        _forget_upload(conn, reading)
        audit.record(conn, stage="processing", action="reading_removed", user=user, target_type="item",
                     target_id=reading["item_id"], details={"reading_id": reading_id, "file": reading["file_name"]})


# ------------------------------------------------------------------ queries

def _out(row: dict) -> dict:
    row["details"] = loads(row.pop("details_json", "{}"), {})
    row["model_call_ids"] = loads(row.get("model_call_ids"), [])
    row["file_kept"] = bool(row.get("file_path")) and Path(row["file_path"]).exists()
    return row


def get_reading(conn: sqlite3.Connection, reading_id: int) -> dict:
    row = one(conn, "SELECT r.*, i.kind AS item_kind, i.headline AS item_headline FROM readings r"
                    " JOIN items i ON i.id = r.item_id WHERE r.id = ?", (reading_id,))
    if row is None:
        raise LookupError("reading not found")
    return _out(row)


def list_readings(conn: sqlite3.Connection, *, status: str | None = None, item_id: int | None = None,
                  limit: int = 100, offset: int = 0) -> dict:
    clauses, params = [], []
    if status:
        clauses.append("r.status = ?")
        params.append(status)
    else:
        clauses.append("r.status != 'skipped'")
    if item_id:
        clauses.append("r.item_id = ?")
        params.append(item_id)
    where = " WHERE " + " AND ".join(clauses)
    total = one(conn, f"SELECT COUNT(*) AS n FROM readings r{where}", tuple(params))["n"]
    rows = all_rows(conn, "SELECT r.id, r.item_id, r.reader, r.origin, r.file_name, r.file_ext, r.file_size, r.file_path,"
                          " r.status, r.method, r.title, substr(r.text, 1, 1200) AS excerpt, length(r.text) AS characters,"
                          " r.language, r.details_json, r.model_call_ids, r.error, r.created_at, r.read_at,"
                          " i.kind AS item_kind, i.headline AS item_headline FROM readings r JOIN items i ON i.id = r.item_id"
                          f"{where} ORDER BY CASE r.status WHEN 'waiting' THEN 0 WHEN 'failed' THEN 1 WHEN 'pending' THEN 2"
                          " ELSE 3 END, r.id DESC LIMIT ? OFFSET ?", (*params, max(1, min(limit, 500)), max(0, offset)))
    return {"total": total, "readings": [_out(r) for r in rows]}


def readings_text(conn: sqlite3.Connection, item_ids: list[int]) -> dict[int, str]:
    """Everything read so far for each item (finished readings only)."""
    out: dict[int, str] = {}
    for start in range(0, len(item_ids), 500):
        chunk = item_ids[start:start + 500]
        if not chunk:
            continue
        marks = ",".join("?" * len(chunk))
        for row in conn.execute(f"SELECT item_id, text FROM readings WHERE status = 'done' AND item_id IN ({marks})"
                                " ORDER BY id", chunk):
            if row["text"]:
                out[row["item_id"]] = (out.get(row["item_id"], "") + "\n\n" + row["text"]).strip()
    return out


_SENTENCES = re.compile(r"(?<=[.!?。])\s+|\n+")


def excerpt(text: str, focus: set[str], max_chars: int = 700) -> str:
    """The sentences most related to the story's words, in their original order."""
    text = (text or "").strip()
    if len(text) <= max_chars:
        return text
    sentences = [s.strip() for s in _SENTENCES.split(text) if s.strip()]
    scored = [(len(set(keywords(s)) & focus), -i, i, s) for i, s in enumerate(sentences)]
    chosen, used = [], 0
    for score, _neg, index, sentence in sorted(scored, reverse=True):
        if used + len(sentence) > max_chars and chosen:
            continue
        if score == 0 and chosen:
            break
        chosen.append((index, sentence[:max_chars]))
        used += len(sentence) + 3
        if used >= max_chars:
            break
    chosen.sort()
    parts, last = [], None
    for index, sentence in chosen:
        if last is not None and index != last + 1:
            parts.append("…")
        parts.append(sentence)
        last = index
    return " ".join(parts)[:max_chars + 50]


def overview(conn: sqlite3.Connection) -> dict:
    counts = {r["status"]: r["n"] for r in all_rows(conn, "SELECT status, COUNT(*) AS n FROM readings GROUP BY status")}
    return {"pending": counts.get("pending", 0), "waiting": counts.get("waiting", 0), "done": counts.get("done", 0),
            "failed": counts.get("failed", 0)}
