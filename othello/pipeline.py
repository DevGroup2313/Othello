"""The pipeline: runs the stages in order, each in its profile mode, and pauses
at checkpoints so a person can review and edit before the next stage.

Every stage can run entirely by hand or entirely automatically. A manual stage
does no automatic work; it reports how many items are waiting for a person.
A checkpoint pauses the run after its stage whenever that stage left something
to review, and the run continues when the person presses Continue.
"""

from __future__ import annotations

import sqlite3
from typing import Callable

from . import audit
from .clustering import run_clustering
from .collect import collect
from .db import one, scalar
from .processing import Progress, ShouldStop, never_stop, no_progress
from .processing.dedup import detect_near_duplicates
from .processing.entities import run_entities
from .processing.translate import run_translation
from .reading import overview as reading_overview
from .reading import run_reading
from .social_rank import run_social_ranking
from .stories import auto_draft_events

STAGES = [
    {"key": "collection", "name": "Collect", "plan": "Stage 1"},
    {"key": "reading", "name": "Read files", "plan": "Stage 2"},
    {"key": "dedup", "name": "Find copies", "plan": "Stage 2"},
    {"key": "translation", "name": "Translate", "plan": "Stage 2"},
    {"key": "entities", "name": "Tag entities", "plan": "Stage 2"},
    {"key": "clustering", "name": "Group into events", "plan": "Stage 3"},
    {"key": "social", "name": "Rank social posts", "plan": "Stage 4"},
    {"key": "drafting", "name": "Draft stories", "plan": "Stage 5"},
]
STAGE_KEYS = [s["key"] for s in STAGES]
STAGE_NAMES = {s["key"]: s["name"] for s in STAGES}


def run_stage(conn: sqlite3.Connection, key: str, *, profile: dict, user: dict | None, trigger: str = "manual",
              job_id: int | None = None, progress: Progress = no_progress, should_stop: ShouldStop = never_stop,
              factory: Callable | None = None, source_ids: list[int] | None = None) -> dict:
    """Run one stage. Returns its result with 'review_needed' and a one-line 'summary'."""
    settings = profile["settings"]
    modes = settings["modes"]
    if key == "collection":
        if modes["collection"] == "manual" and not source_ids:
            return {"skipped": True, "review_needed": 0,
                    "summary": "Collection is set to manual: use Run now on a source, or import a file."}
        result = collect(conn, profile=profile, user=user, trigger=trigger, source_ids=source_ids, progress=progress,
                         job_id=job_id)
        errors = f", {len(result['errors'])} source error(s)" if result["errors"] else ""
        return {**result, "review_needed": result["new"],
                "summary": f"{result['new']} new of {result['fetched']} fetched from {result['sources']} source(s){errors}."}
    if key == "reading":
        result = run_reading(conn, profile=profile, user=user, progress=progress, should_stop=should_stop,
                             factory=factory)
        review = result["waiting_for_person"] + result["failed"] + (result["read"] if modes["reading"] == "auto" else 0)
        return {**result, "review_needed": review,
                "summary": f"{result['read']} file(s) read, {result['waiting_for_person']} waiting for a person to "
                           f"describe or transcribe, {result['failed']} could not be read." + _errors(result)}
    if key == "dedup":
        result = detect_near_duplicates(conn, profile=profile, user=user, progress=progress)
        waiting = scalar(conn, "SELECT COUNT(*) FROM items WHERE near_dup_status = 'suggested'")
        return {**result, "review_needed": waiting if modes["dedup"] == "manual" else result["duplicates"],
                "summary": f"Checked {result['checked']}: {result['duplicates']} copies confirmed, "
                           f"{waiting} waiting for a person."}
    if key == "translation":
        result = run_translation(conn, profile=profile, user=user, progress=progress, should_stop=should_stop,
                                 factory=factory)
        waiting = result["waiting_for_person"] + result["failed"]
        return {**result, "review_needed": waiting,
                "summary": f"{result['translated']} translated, {result['not_needed']} already in the working language, "
                           f"{waiting} waiting for a person." + _errors(result)}
    if key == "entities":
        result = run_entities(conn, profile=profile, user=user, progress=progress, should_stop=should_stop,
                              factory=factory)
        waiting = result["waiting_for_person"] + result["failed"]
        review = waiting if modes["entities"] == "manual" else result["tagged"] + result["failed"]
        return {**result, "review_needed": review,
                "summary": f"{result['tagged']} tagged by a model, {waiting} waiting for a person." + _errors(result)}
    if key == "clustering":
        result = run_clustering(conn, profile=profile, user=user, progress=progress, should_stop=should_stop,
                                factory=factory)
        candidates = scalar(conn, "SELECT COUNT(*) FROM event_items ei JOIN events e ON e.id = ei.event_id"
                                  " WHERE ei.status = 'candidate' AND e.status = 'open'")
        review = result["waiting_for_person"] if modes["clustering"] == "manual" else candidates
        return {**result, "review_needed": review,
                "summary": f"{result['new_events']} new events, {result['joined_events']} articles joined events, "
                           f"{candidates} matches waiting for review." + _errors(result)}
    if key == "social":
        result = run_social_ranking(conn, profile=profile, user=user, progress=progress, should_stop=should_stop)
        candidates = scalar(conn, "SELECT COUNT(*) FROM social_candidates sc JOIN events e ON e.id = sc.event_id"
                                  " WHERE sc.status = 'candidate' AND e.status = 'open'")
        review = result["waiting_for_person"] if modes["social"] == "manual" else candidates
        return {**result, "review_needed": review,
                "summary": f"{result['new_candidates']} new post candidates for {result['events_ranked']} events, "
                           f"{candidates} waiting for review."}
    if key == "drafting":
        if user is None:
            return {"skipped": True, "review_needed": 0, "summary": "Automatic drafting needs a user."}
        result = auto_draft_events(conn, user=user, profile=profile, factory=factory, should_stop=should_stop)
        to_check = scalar(conn, "SELECT COUNT(*) FROM stories WHERE status = 'needs_check' AND owner_user_id = ?",
                          (user["id"],))
        if modes["drafting"] != "ai" or not settings["drafting"]["auto_draft_events"]:
            summary = "Stories are started by a person on the Events page."
        else:
            summary = f"{result['stories_drafted']} draft(s) written; {to_check} draft(s) waiting for a person to check."
        return {**result, "review_needed": to_check, "summary": summary + _errors(result)}
    raise ValueError(f"unknown stage: {key}")


def _errors(result: dict) -> str:
    errors = result.get("errors") or []
    return f" Problem: {errors[0]}" if errors else ""


def stage_overview(conn: sqlite3.Connection, profile: dict) -> list[dict]:
    """What each stage has waiting, for the pipeline screen."""
    settings = profile["settings"]
    counts = {
        "collection": {
            "sources": scalar(conn, "SELECT COUNT(*) FROM sources WHERE kind IN ('rss', 'gdelt') AND enabled = 1"),
            "items": scalar(conn, "SELECT COUNT(*) FROM items"),
            "last_run": one(conn, "SELECT id, status, started_at, finished_at, stats_json FROM runs"
                                  " WHERE kind = 'collect' ORDER BY id DESC LIMIT 1"),
        },
        "reading": reading_overview(conn),
        "dedup": {
            "unchecked": scalar(conn, "SELECT COUNT(*) FROM items WHERE near_dup_status = 'pending'"),
            "suggestions": scalar(conn, "SELECT COUNT(*) FROM items WHERE near_dup_status = 'suggested'"),
            "copies": scalar(conn, "SELECT COUNT(*) FROM items WHERE near_dup_status = 'duplicate'"),
        },
        "translation": {
            "waiting": scalar(conn, "SELECT COUNT(*) FROM items WHERE translation_status = 'pending'"),
            "failed": scalar(conn, "SELECT COUNT(*) FROM items WHERE translation_status = 'failed'"),
            "done": scalar(conn, "SELECT COUNT(*) FROM items WHERE translation_status = 'done'"),
        },
        "entities": {
            "waiting": scalar(conn, "SELECT COUNT(*) FROM items WHERE entities_status = 'pending'"
                                    " AND near_dup_status != 'duplicate'"),
            "failed": scalar(conn, "SELECT COUNT(*) FROM items WHERE entities_status = 'failed'"),
            "done": scalar(conn, "SELECT COUNT(*) FROM items WHERE entities_status = 'done'"),
        },
        "clustering": {
            "unassigned": scalar(conn, "SELECT COUNT(*) FROM items i WHERE i.kind = 'article' AND NOT EXISTS ("
                                       " SELECT 1 FROM event_items ei JOIN events e ON e.id = ei.event_id"
                                       " WHERE ei.item_id = i.id AND ei.status IN ('candidate', 'accepted')"
                                       " AND e.status = 'open')"),
            "events": scalar(conn, "SELECT COUNT(*) FROM events WHERE status = 'open'"),
            "needs_review": scalar(conn, "SELECT COUNT(*) FROM events WHERE status = 'open'"
                                         " AND review_status = 'needs_review'"),
            "candidates": scalar(conn, "SELECT COUNT(*) FROM event_items ei JOIN events e ON e.id = ei.event_id"
                                       " WHERE ei.status = 'candidate' AND e.status = 'open'"),
        },
        "social": {
            "posts": scalar(conn, "SELECT COUNT(*) FROM items WHERE kind = 'social'"),
            "candidates": scalar(conn, "SELECT COUNT(*) FROM social_candidates WHERE status = 'candidate'"),
            "accepted": scalar(conn, "SELECT COUNT(*) FROM social_candidates WHERE status = 'accepted'"),
            "private_accounts": scalar(conn, "SELECT COUNT(*) FROM items WHERE kind = 'social' AND account_is_public = 0"),
        },
        "drafting": {
            "stories": scalar(conn, "SELECT COUNT(*) FROM stories"),
            "needs_check": scalar(conn, "SELECT COUNT(*) FROM stories WHERE status = 'needs_check'"),
            "checked": scalar(conn, "SELECT COUNT(*) FROM stories WHERE status = 'checked'"),
        },
    }
    out = []
    for stage in STAGES:
        key = stage["key"]
        out.append({**stage, "mode": settings["modes"][key],
                    "checkpoint": settings["checkpoints"].get(key, False), "counts": counts[key]})
    return out


def run_pipeline(conn: sqlite3.Connection, *, job: dict, profile: dict, user: dict | None,
                 update: Callable[..., None], should_stop: ShouldStop = never_stop,
                 factory: Callable | None = None) -> dict:
    """Run the stages from params['resume_from'] onward. Returns {'status': ..., 'message': ...}."""
    params = job.get("params") or {}
    state = job.get("progress") or {}
    stages_state = state.setdefault("stages", {k: {"status": "pending"} for k in STAGE_KEYS})
    start = params.get("resume_from") or STAGE_KEYS[0]
    if start not in STAGE_KEYS:
        raise ValueError(f"unknown stage: {start}")
    checkpoints = profile["settings"]["checkpoints"]
    trigger = params.get("trigger", "manual")
    paused = state.pop("paused_after", None)
    if paused and paused in stages_state:
        stages_state[paused]["status"] = "done"
        stages_state[paused]["message"] = f"{stages_state[paused].get('message', '')} Reviewed by a person.".strip()
    for key in STAGE_KEYS[STAGE_KEYS.index(start):]:
        if should_stop():
            return {"status": "cancelled", "message": "Stopped by a person."}
        state["current"] = key
        stages_state[key] = {"status": "running", "message": "Starting", "done": 0, "total": 0}
        update(state, force=True)

        def progress(done: int, total: int, message: str, _key=key) -> None:
            stages_state[_key].update({"done": done, "total": total, "message": message})
            update(state)

        result = run_stage(conn, key, profile=profile, user=user, trigger=trigger, job_id=job["id"],
                           progress=progress, should_stop=should_stop, factory=factory)
        status = "skipped" if result.get("skipped") else "done"
        stages_state[key] = {"status": status, "message": result["summary"], "review_needed": result["review_needed"],
                             "mode": profile["settings"]["modes"][key]}
        update(state, force=True)
        is_last = key == STAGE_KEYS[-1]
        if not is_last and checkpoints.get(key) and result["review_needed"] > 0:
            next_key = STAGE_KEYS[STAGE_KEYS.index(key) + 1]
            stages_state[key]["status"] = "waiting_review"
            params["resume_from"] = next_key
            state["paused_after"] = key
            update(state, force=True)
            audit.record(conn, stage="pipeline", action="pipeline_paused", user=user, target_type="job",
                         target_id=job["id"], details={"after": key, "review_needed": result["review_needed"]})
            return {"status": "waiting_review", "params": params,
                    "message": f"Paused after “{STAGE_NAMES[key]}”: {result['review_needed']} item(s) to "
                               "review. Make your edits, then press Continue."}
    state["current"] = None
    state.pop("paused_after", None)
    update(state, force=True)
    audit.record(conn, stage="pipeline", action="pipeline_finished", user=user, target_type="job", target_id=job["id"],
                 details={k: v.get("message") for k, v in stages_state.items()})
    return {"status": "done", "message": "All stages finished. Drafts still need a person to check them."}
