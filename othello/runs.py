"""The run log: each collection or pipeline run records its start and end
time, the items fetched and the errors per source (plan, Stage 1)."""

from __future__ import annotations

import sqlite3

from .db import all_rows, one, tx
from .util import dumps, loads, now_iso


def start_run(conn: sqlite3.Connection, *, kind: str, trigger: str, user: dict | None = None,
              profile_id: int | None = None, job_id: int | None = None) -> int:
    with tx(conn):
        cur = conn.execute(
            "INSERT INTO runs (kind, trigger, user_id, profile_id, job_id, status, started_at)"
            " VALUES (?, ?, ?, ?, ?, 'running', ?)",
            (kind, trigger, user["id"] if user else None, profile_id, job_id, now_iso()),
        )
        return int(cur.lastrowid)


def record_source_result(conn: sqlite3.Connection, run_id: int, source_id: int, *, started_at: str,
                         fetched: int, new_items: int, duplicates: int, rejected: int,
                         error: str | None) -> None:
    with tx(conn):
        conn.execute(
            "INSERT OR REPLACE INTO run_sources (run_id, source_id, started_at, finished_at, fetched,"
            " new_items, duplicates, rejected, error) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, source_id, started_at, now_iso(), fetched, new_items, duplicates, rejected, error),
        )


def finish_run(conn: sqlite3.Connection, run_id: int, *, status: str, stats: dict, errors: list) -> None:
    with tx(conn):
        conn.execute(
            "UPDATE runs SET status = ?, finished_at = ?, stats_json = ?, errors_json = ? WHERE id = ?",
            (status, now_iso(), dumps(stats), dumps(errors), run_id),
        )


def _run_out(row: dict) -> dict:
    row["stats"] = loads(row.pop("stats_json"), {})
    row["errors"] = loads(row.pop("errors_json"), [])
    return row


def list_runs(conn: sqlite3.Connection, limit: int = 50) -> list[dict]:
    rows = all_rows(
        conn,
        "SELECT r.*, u.username FROM runs r LEFT JOIN users u ON u.id = r.user_id ORDER BY r.id DESC LIMIT ?",
        (max(1, min(limit, 500)),),
    )
    return [_run_out(r) for r in rows]


def get_run(conn: sqlite3.Connection, run_id: int) -> dict | None:
    row = one(conn, "SELECT r.*, u.username FROM runs r LEFT JOIN users u ON u.id = r.user_id WHERE r.id = ?",
              (run_id,))
    if row is None:
        return None
    run = _run_out(row)
    run["sources"] = all_rows(
        conn,
        "SELECT rs.*, s.name, s.kind FROM run_sources rs LEFT JOIN sources s ON s.id = rs.source_id"
        " WHERE rs.run_id = ? ORDER BY s.name",
        (run_id,),
    )
    return run
