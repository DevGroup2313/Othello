"""Database backups (plan item M9, answer: scheduled and manual).

Backups use SQLite's online backup, so they are consistent even while
Othello is running. Scheduled backups run every 24 hours by default and the
newest 14 are kept; manual backups ("Back up now") are kept until deleted by
hand. The API key file (secret.key) is not part of a backup: keep a copy of it
somewhere safe, or type the keys again after a restore on another computer.
"""

from __future__ import annotations

import shutil
import sqlite3
from datetime import timedelta
from pathlib import Path

from . import audit
from .db import all_rows, one, tx
from .settings import get_app_setting
from .util import now_iso, parse_iso, utcnow


def backup_now(conn: sqlite3.Connection, backup_dir: Path, *, trigger: str, user: dict | None) -> dict:
    if trigger not in ("manual", "schedule"):
        raise ValueError("trigger must be manual or schedule")
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = utcnow().strftime("%Y%m%d-%H%M%S")
    path = backup_dir / f"othello-{stamp}-{trigger}.sqlite3"
    counter = 1
    while path.exists():
        path = backup_dir / f"othello-{stamp}-{trigger}-{counter}.sqlite3"
        counter += 1
    target = sqlite3.connect(path)
    try:
        conn.backup(target)
    finally:
        target.close()
    size = path.stat().st_size
    with tx(conn):
        backup_id = int(conn.execute("INSERT INTO backups (file_name, size_bytes, trigger, user_id, created_at)"
                                     " VALUES (?, ?, ?, ?, ?)",
                                     (path.name, size, trigger, user["id"] if user else None, now_iso())).lastrowid)
        audit.record(conn, stage="backup", action="backup_created", user=user, target_type="backup",
                     target_id=backup_id, details={"file": path.name, "bytes": size, "trigger": trigger})
    if trigger == "schedule":
        prune(conn, backup_dir, keep=int(get_app_setting(conn, "backup")["keep"]))
    return one(conn, "SELECT * FROM backups WHERE id = ?", (backup_id,))  # type: ignore[return-value]


def prune(conn: sqlite3.Connection, backup_dir: Path, *, keep: int) -> int:
    old = all_rows(conn, "SELECT * FROM backups WHERE trigger = 'schedule' ORDER BY id DESC LIMIT -1 OFFSET ?", (keep,))
    with tx(conn):
        for row in old:
            (backup_dir / row["file_name"]).unlink(missing_ok=True)
            conn.execute("DELETE FROM backups WHERE id = ?", (row["id"],))
        if old:
            audit.record(conn, stage="backup", action="backups_pruned", details={"removed": [r["file_name"] for r in old]})
    return len(old)


def list_backups(conn: sqlite3.Connection, backup_dir: Path) -> list[dict]:
    rows = all_rows(conn, "SELECT b.*, u.username FROM backups b LEFT JOIN users u ON u.id = b.user_id ORDER BY b.id DESC")
    for row in rows:
        row["exists"] = (backup_dir / row["file_name"]).exists()
    return rows


def backup_due(conn: sqlite3.Connection) -> bool:
    settings = get_app_setting(conn, "backup")
    if not settings["enabled"]:
        return False
    last = one(conn, "SELECT created_at FROM backups WHERE trigger = 'schedule' ORDER BY id DESC LIMIT 1")
    if last is None:
        return True
    when = parse_iso(last["created_at"])
    return when is None or utcnow() - when >= timedelta(hours=int(settings["interval_hours"]))


def restore(db_path: Path, backup_file: Path) -> Path:
    """Replace the database with a backup. Run only while Othello is stopped.

    The current database is kept beside it first, so a restore can be undone.
    """
    if not backup_file.is_file():
        raise FileNotFoundError(backup_file)
    check = sqlite3.connect(backup_file)
    try:
        if check.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
            raise ValueError("the backup file failed SQLite's integrity check")
    finally:
        check.close()
    kept = db_path.with_name(f"{db_path.stem}-before-restore-{utcnow().strftime('%Y%m%d-%H%M%S')}.sqlite3")
    if db_path.exists():
        source = sqlite3.connect(db_path)
        target = sqlite3.connect(kept)
        try:
            source.backup(target)
        finally:
            source.close()
            target.close()
    for suffix in ("-wal", "-shm"):
        Path(str(db_path) + suffix).unlink(missing_ok=True)
    shutil.copyfile(backup_file, db_path)
    return kept
