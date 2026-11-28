"""Background jobs, schedules and automatic backups.

Long work (collection, the pipeline, AI drafting, tuning) runs as a job in one
background worker thread, so the interface stays responsive and can show
progress. Jobs run one at a time, which keeps a 16 GB computer from running
several models at once. The worker also starts scheduled runs and the daily
backup (M9).
"""

from __future__ import annotations

import logging
import sqlite3
import threading
import time
from datetime import timedelta
from pathlib import Path
from typing import Callable

from . import audit
from .backup import backup_due, backup_now
from .db import Database, all_rows, one, tx
from .pipeline import STAGE_KEYS, run_pipeline, run_stage
from .settings import active_profile, get_profile
from .util import dumps, loads, now_iso, parse_iso, to_iso, utcnow

log = logging.getLogger("othello.jobs")
KINDS = ("pipeline", "stage", "collect", "draft", "tuning")
ACTIVE = ("queued", "running", "waiting_review")


def _job_out(row: dict | None) -> dict | None:
    if row is None:
        return None
    row["params"] = loads(row.pop("params_json"), {})
    row["progress"] = loads(row.pop("progress_json"), {})
    return row


def get_job(conn: sqlite3.Connection, job_id: int) -> dict | None:
    return _job_out(one(conn, "SELECT j.*, u.username FROM jobs j LEFT JOIN users u ON u.id = j.user_id"
                              " WHERE j.id = ?", (job_id,)))


def list_jobs(conn: sqlite3.Connection, *, active_only: bool = False, limit: int = 30) -> list[dict]:
    where = f" WHERE j.status IN ({','.join('?' * len(ACTIVE))})" if active_only else ""
    params = ACTIVE if active_only else ()
    rows = all_rows(conn, f"SELECT j.*, u.username FROM jobs j LEFT JOIN users u ON u.id = j.user_id{where}"
                          " ORDER BY j.id DESC LIMIT ?", (*params, limit))
    return [_job_out(r) for r in rows]  # type: ignore[misc]


def enqueue(conn: sqlite3.Connection, *, kind: str, user: dict | None, profile_id: int | None,
            params: dict | None = None) -> dict:
    if kind not in KINDS:
        raise ValueError(f"unknown job kind: {kind}")
    if kind in ("pipeline", "stage") and one(conn, "SELECT id FROM jobs WHERE kind IN ('pipeline', 'stage')"
                                                   " AND status IN ('queued', 'running', 'waiting_review')"):
        raise ValueError("A pipeline run is already in progress or paused for review. Continue or cancel it first.")
    with tx(conn):
        job_id = int(conn.execute("INSERT INTO jobs (kind, status, user_id, profile_id, params_json, created_at)"
                                  " VALUES (?, 'queued', ?, ?, ?, ?)",
                                  (kind, user["id"] if user else None, profile_id, dumps(params or {}),
                                   now_iso())).lastrowid)
        audit.record(conn, stage="pipeline", action="job_queued", user=user, target_type="job", target_id=job_id,
                     details={"kind": kind, "params": params or {}})
    return get_job(conn, job_id)  # type: ignore[return-value]


def continue_job(conn: sqlite3.Connection, job_id: int, user: dict) -> dict:
    job = get_job(conn, job_id)
    if job is None:
        raise LookupError("job not found")
    if job["status"] != "waiting_review":
        raise ValueError("this job is not waiting for review")
    with tx(conn):
        conn.execute("UPDATE jobs SET status = 'queued', message = 'Continuing after review' WHERE id = ?", (job_id,))
        audit.record(conn, stage="pipeline", action="pipeline_continued", user=user, target_type="job",
                     target_id=job_id, details={"resume_from": job["params"].get("resume_from")})
    return get_job(conn, job_id)  # type: ignore[return-value]


def cancel_job(conn: sqlite3.Connection, job_id: int, user: dict) -> dict:
    job = get_job(conn, job_id)
    if job is None:
        raise LookupError("job not found")
    with tx(conn):
        if job["status"] in ("queued", "waiting_review"):
            conn.execute("UPDATE jobs SET status = 'cancelled', finished_at = ?, message = 'Cancelled' WHERE id = ?",
                         (now_iso(), job_id))
        elif job["status"] == "running":
            conn.execute("UPDATE jobs SET cancel_requested = 1, message = 'Stopping…' WHERE id = ?", (job_id,))
        else:
            raise ValueError("this job has already finished")
        audit.record(conn, stage="pipeline", action="job_cancelled", user=user, target_type="job", target_id=job_id)
    return get_job(conn, job_id)  # type: ignore[return-value]


def claim_next(conn: sqlite3.Connection) -> dict | None:
    with tx(conn):
        row = one(conn, "SELECT id FROM jobs WHERE status = 'queued' ORDER BY id LIMIT 1")
        if row is None:
            return None
        conn.execute("UPDATE jobs SET status = 'running', started_at = COALESCE(started_at, ?), cancel_requested = 0"
                     " WHERE id = ?", (now_iso(), row["id"]))
    return get_job(conn, row["id"])


def recover_interrupted(conn: sqlite3.Connection) -> int:
    with tx(conn):
        return conn.execute("UPDATE jobs SET status = 'failed', finished_at = ?, error = 'Othello stopped while this"
                            " job was running. Start it again.' WHERE status = 'running'", (now_iso(),)).rowcount


class _Reporter:
    """Writes progress to the job row, at most twice a second."""

    def __init__(self, conn: sqlite3.Connection, job_id: int):
        self.conn, self.job_id, self._last = conn, job_id, 0.0

    def __call__(self, state: dict, force: bool = False) -> None:
        now = time.monotonic()
        if force or now - self._last > 0.5:
            self._last = now
            with tx(self.conn):
                self.conn.execute("UPDATE jobs SET progress_json = ?, current_stage = ? WHERE id = ?",
                                  (dumps(state), state.get("current"), self.job_id))

    def stop_requested(self) -> bool:
        row = one(self.conn, "SELECT cancel_requested FROM jobs WHERE id = ?", (self.job_id,))
        return bool(row and row["cancel_requested"])


def execute(conn: sqlite3.Connection, job: dict, *, factory: Callable | None = None) -> dict:
    """Run one claimed job to completion (or to a checkpoint) and record the outcome."""
    from .stories import generate_draft
    from .tuning import evaluate
    from .users import get_user

    user = get_user(conn, job["user_id"]) if job["user_id"] else None
    profile = (get_profile(conn, job["profile_id"]) if job["profile_id"] else None) or active_profile(conn, user)
    reporter = _Reporter(conn, job["id"])
    state = job.get("progress") or {}
    outcome: dict
    try:
        if job["kind"] == "pipeline":
            outcome = run_pipeline(conn, job=job, profile=profile, user=user, update=reporter,
                                   should_stop=reporter.stop_requested, factory=factory)
        elif job["kind"] in ("stage", "collect"):
            key = job["params"].get("stage", "collection")
            if key not in STAGE_KEYS:
                raise ValueError(f"unknown stage: {key}")
            state = {"current": key, "stages": {key: {"status": "running", "message": "Starting"}}}
            reporter(state, force=True)

            def progress(done: int, total: int, message: str) -> None:
                state["stages"][key].update({"done": done, "total": total, "message": message})
                reporter(state)

            result = run_stage(conn, key, profile=profile, user=user, trigger=job["params"].get("trigger", "manual"),
                               job_id=job["id"], progress=progress, should_stop=reporter.stop_requested,
                               factory=factory, source_ids=job["params"].get("source_ids"))
            state["stages"][key] = {"status": "skipped" if result.get("skipped") else "done",
                                    "message": result["summary"], "review_needed": result["review_needed"]}
            state["current"] = None
            outcome = {"status": "done", "message": result["summary"]}
        elif job["kind"] == "draft":
            state = {"current": "drafting", "stages": {"drafting": {"status": "running",
                                                                   "message": "The model is writing the draft"}}}
            reporter(state, force=True)
            version = generate_draft(conn, user=user, story_id=int(job["params"]["story_id"]), profile=profile,
                                     factory=factory)
            state = {"current": None, "version_id": version["id"], "version_no": version["version_no"],
                     "stages": {"drafting": {"status": "done", "message": f"Version {version['version_no']} written"}}}
            outcome = {"status": "done", "message": f"Draft version {version['version_no']} is ready to check."}
        elif job["kind"] == "tuning":
            state = {"current": "tuning", "stages": {"tuning": {"status": "running", "message": "Testing thresholds"}}}
            reporter(state, force=True)
            report = evaluate(conn, set_id=int(job["params"]["set_id"]), profile=profile, user=user, factory=factory)
            state = {"current": None, "report": report,
                     "stages": {"tuning": {"status": "done", "message": "Thresholds tested"}}}
            outcome = {"status": "done", "message": "Threshold test finished."}
        else:
            raise ValueError(f"unknown job kind: {job['kind']}")
    except Exception as exc:  # a failed job must never stop the worker
        log.exception("job %s failed", job["id"])
        message = str(exc) or exc.__class__.__name__
        with tx(conn):
            conn.execute("UPDATE jobs SET status = 'failed', finished_at = ?, error = ?, message = ? WHERE id = ?",
                         (now_iso(), message[:2000], "Failed", job["id"]))
            audit.record(conn, stage="pipeline", action="job_failed", user=user, target_type="job",
                         target_id=job["id"], details={"kind": job["kind"], "error": message[:500]})
        return get_job(conn, job["id"])  # type: ignore[return-value]
    if job["kind"] != "pipeline":
        reporter(state, force=True)
    status = outcome["status"]
    with tx(conn):
        if status == "waiting_review":
            conn.execute("UPDATE jobs SET status = 'waiting_review', message = ?, params_json = ? WHERE id = ?",
                         (outcome["message"], dumps(outcome["params"]), job["id"]))
        else:
            conn.execute("UPDATE jobs SET status = ?, finished_at = ?, message = ? WHERE id = ?",
                         (status, now_iso(), outcome["message"], job["id"]))
    return get_job(conn, job["id"])  # type: ignore[return-value]


def run_pending(database: Database, *, factory: Callable | None = None, max_jobs: int = 50) -> int:
    """Run queued jobs now, in this thread (used by tests and the command line)."""
    done = 0
    with database.session() as conn:
        while done < max_jobs:
            job = claim_next(conn)
            if job is None:
                break
            execute(conn, job, factory=factory)
            done += 1
    return done


# ------------------------------------------------------------------ schedules


def list_schedules(conn: sqlite3.Connection) -> list[dict]:
    return all_rows(conn, "SELECT s.*, u.username, p.name AS profile_name FROM schedules s LEFT JOIN users u"
                          " ON u.id = s.user_id LEFT JOIN profiles p ON p.id = s.profile_id ORDER BY s.id")


def create_schedule(conn: sqlite3.Connection, *, user: dict, name: str, kind: str, interval_minutes: int,
                    profile_id: int) -> dict:
    if kind not in ("collect", "pipeline"):
        raise ValueError("a schedule runs collection or the whole pipeline")
    minutes = int(interval_minutes)
    if minutes < 15:
        raise ValueError("schedules run at most every 15 minutes")
    with tx(conn):
        schedule_id = int(conn.execute(
            "INSERT INTO schedules (name, kind, user_id, profile_id, interval_minutes, next_run_at, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            ((name or kind).strip()[:120], kind, user["id"], profile_id, minutes,
             to_iso(utcnow() + timedelta(minutes=minutes)), now_iso())).lastrowid)
        audit.record(conn, stage="collection", action="schedule_created", user=user, target_type="schedule",
                     target_id=schedule_id, details={"kind": kind, "interval_minutes": minutes})
    return one(conn, "SELECT * FROM schedules WHERE id = ?", (schedule_id,))  # type: ignore[return-value]


def update_schedule(conn: sqlite3.Connection, *, user: dict, schedule_id: int, enabled: bool | None = None,
                    interval_minutes: int | None = None) -> dict:
    sched = one(conn, "SELECT * FROM schedules WHERE id = ?", (schedule_id,))
    if sched is None:
        raise LookupError("schedule not found")
    changes = {}
    if enabled is not None:
        changes["enabled"] = 1 if enabled else 0
    if interval_minutes is not None:
        if int(interval_minutes) < 15:
            raise ValueError("schedules run at most every 15 minutes")
        changes["interval_minutes"] = int(interval_minutes)
        changes["next_run_at"] = to_iso(utcnow() + timedelta(minutes=int(interval_minutes)))
    if changes:
        with tx(conn):
            sets = ", ".join(f"{k} = ?" for k in changes)
            conn.execute(f"UPDATE schedules SET {sets} WHERE id = ?", (*changes.values(), schedule_id))
            audit.record(conn, stage="collection", action="schedule_updated", user=user, target_type="schedule",
                         target_id=schedule_id, details=changes)
    return one(conn, "SELECT * FROM schedules WHERE id = ?", (schedule_id,))  # type: ignore[return-value]


def delete_schedule(conn: sqlite3.Connection, *, user: dict, schedule_id: int) -> None:
    with tx(conn):
        if not conn.execute("DELETE FROM schedules WHERE id = ?", (schedule_id,)).rowcount:
            raise LookupError("schedule not found")
        audit.record(conn, stage="collection", action="schedule_deleted", user=user, target_type="schedule",
                     target_id=schedule_id)


def run_due_schedules(conn: sqlite3.Connection) -> int:
    from .users import get_user

    started = 0
    for sched in all_rows(conn, "SELECT * FROM schedules WHERE enabled = 1 AND next_run_at <= ?", (now_iso(),)):
        user = get_user(conn, sched["user_id"]) if sched["user_id"] else None
        with tx(conn):
            conn.execute("UPDATE schedules SET next_run_at = ?, last_run_at = ? WHERE id = ?",
                         (to_iso(utcnow() + timedelta(minutes=sched["interval_minutes"])), now_iso(), sched["id"]))
        try:
            if sched["kind"] == "pipeline":
                enqueue(conn, kind="pipeline", user=user, profile_id=sched["profile_id"], params={"trigger": "schedule"})
            else:
                enqueue(conn, kind="collect", user=user, profile_id=sched["profile_id"],
                        params={"stage": "collection", "trigger": "schedule"})
            started += 1
        except ValueError as exc:  # for example, a paused pipeline run is waiting for review
            audit.record(conn, stage="collection", action="schedule_skipped", target_type="schedule",
                         target_id=sched["id"], details={"reason": str(exc)})
    return started


class Worker(threading.Thread):
    """Runs jobs one at a time and checks schedules and backups every 30 seconds."""

    def __init__(self, database: Database, backup_dir: Path, *, factory: Callable | None = None, poll: float = 1.0):
        super().__init__(name="othello-worker", daemon=True)
        self.database, self.backup_dir, self.factory, self.poll = database, backup_dir, factory, poll
        self._stop_event = threading.Event()
        self._last_tick = 0.0

    def stop(self) -> None:
        self._stop_event.set()

    def run(self) -> None:
        with self.database.session() as conn:
            recover_interrupted(conn)
            while not self._stop_event.is_set():
                try:
                    if time.monotonic() - self._last_tick > 30:
                        self._last_tick = time.monotonic()
                        run_due_schedules(conn)
                        if backup_due(conn):
                            backup_now(conn, self.backup_dir, trigger="schedule", user=None)
                    job = claim_next(conn)
                    if job is not None:
                        execute(conn, job, factory=self.factory)
                        continue
                except Exception:  # keep the worker alive whatever happens
                    log.exception("worker loop error")
                self._stop_event.wait(self.poll)
