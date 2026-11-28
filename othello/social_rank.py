"""Stage 4: rank social media posts against events (rule-based, no model).

Each post is scored against each event on the three things the plan names:
shared entities, shared words and closeness in time. The best posts per event
(30 by default) become candidates that a person accepts or rejects. Posts are
matched on their caption and, when one was imported, their transcript
(answer M5). Posts are shown as links only; nothing is copied from the
platforms. Decisions people have already made are never overwritten.
"""

from __future__ import annotations

import math
import sqlite3
from collections import defaultdict
from datetime import datetime, timedelta

from . import audit
from .clustering import matching_text
from .db import all_rows, one, tx
from .processing import Progress, ShouldStop, never_stop, no_progress
from .processing.entities import entities_for
from .reading import readings_text
from .text import keywords
from .util import now_iso, parse_iso, to_iso, utcnow

ENTITY_SATURATION = 2  # two shared entities give a full entity score
WORD_SATURATION = 3    # three shared words give a full word score


def post_words(row: dict, working_language: str) -> set[str]:
    words = set()
    if row.get("headline_translated"):
        words.update(keywords(row["headline_translated"], working_language))
    for field in ("caption", "transcript"):
        if row.get(field):
            words.update(keywords(row[field], row.get("language")))
    if not words:
        words.update(keywords(row.get("headline"), row.get("language")))
    return words


def event_profiles(conn: sqlite3.Connection, event_ids: list[int], working_language: str) -> dict[int, dict]:
    profiles: dict[int, dict] = {}
    if not event_ids:
        return profiles
    marks = ",".join("?" * len(event_ids))
    rows = all_rows(conn, f"SELECT ei.event_id, i.id, i.headline, i.headline_translated, i.language, i.published_at"
                          f" FROM event_items ei JOIN items i ON i.id = ei.item_id WHERE ei.event_id IN ({marks})"
                          f" AND ei.status != 'rejected' AND i.kind = 'article'", tuple(event_ids))
    ents = entities_for(conn, [r["id"] for r in rows])
    for row in rows:
        prof = profiles.setdefault(row["event_id"], {"entities": set(), "words": set(), "first": None, "last": None})
        prof["entities"].update(e["norm"] for e in ents.get(row["id"], []))
        lang = working_language if row["headline_translated"] else row["language"]
        prof["words"].update(keywords(matching_text(row), lang))
        when = parse_iso(row["published_at"])
        if when:
            prof["first"] = when if prof["first"] is None else min(prof["first"], when)
            prof["last"] = when if prof["last"] is None else max(prof["last"], when)
    return profiles


def score_post(post: dict, event: dict, *, window_hours: float, weights: tuple[float, float, float]) -> dict | None:
    shared_entities = post["entities"] & event["entities"]
    shared_words = post["words"] & event["words"]
    if not shared_entities and not shared_words:
        return None
    when, first, last = post["time"], event["first"], event["last"]
    if when is None or first is None:
        return None
    if first <= when <= last:
        gap = 0.0
    else:
        gap = min(abs((when - first).total_seconds()), abs((when - last).total_seconds())) / 3600.0
    if gap > window_hours:
        return None
    e = min(1.0, len(shared_entities) / ENTITY_SATURATION)
    w = min(1.0, len(shared_words) / WORD_SATURATION)
    t = math.exp(-gap / max(1.0, window_hours / 2))
    we, ww, wt = weights
    total = (we * e + ww * w + wt * t) / ((we + ww + wt) or 1.0)
    return {"score": round(total, 4), "score_entities": round(e, 4), "score_words": round(w, 4),
            "score_time": round(t, 4), "shared_entities": sorted(shared_entities), "shared_words": sorted(shared_words)}


def run_social_ranking(conn: sqlite3.Connection, *, profile: dict, user: dict | None = None,
                       progress: Progress = no_progress, should_stop: ShouldStop = never_stop) -> dict:
    settings = profile["settings"]
    mode = settings["modes"]["social"]
    th = settings["thresholds"]
    posts = all_rows(conn, "SELECT id, kind, headline, headline_translated, caption, transcript, language, published_at"
                           " FROM items WHERE kind IN ('social', 'document')")
    stats = {"posts": len(posts), "events_ranked": 0, "new_candidates": 0, "updated": 0, "removed": 0,
             "waiting_for_person": 0, "mode": mode}
    if mode != "auto" or not posts:
        if mode == "manual":
            stats["waiting_for_person"] = one(conn, "SELECT COUNT(*) AS n FROM items i WHERE i.kind IN ('social', 'document') AND NOT"
                                                    " EXISTS (SELECT 1 FROM social_candidates sc WHERE sc.item_id = i.id)")["n"]
        return stats
    window = float(th["social_window_hours"])
    times = [parse_iso(p["published_at"]) for p in posts if p["published_at"]]
    if not times:
        return stats
    low, high = min(times) - timedelta(hours=window), max(times) + timedelta(hours=window)
    events = all_rows(conn, "SELECT id FROM events WHERE status = 'open' AND last_updated >= ? AND first_seen <= ?",
                      (to_iso(low), to_iso(high)))
    profiles = event_profiles(conn, [e["id"] for e in events], settings["working_language"])
    post_entities = entities_for(conn, [p["id"] for p in posts])
    read = readings_text(conn, [p["id"] for p in posts])
    features: dict[int, dict] = {}
    index: dict[str, set[int]] = defaultdict(set)
    for post in posts:
        words = post_words(post, settings["working_language"])
        if read.get(post["id"]):
            words |= set(keywords(read[post["id"]][:6000], post.get("language")))
        feat = {"entities": {e["norm"] for e in post_entities.get(post["id"], [])},
                "words": words, "time": parse_iso(post["published_at"])}
        features[post["id"]] = feat
        for ent in feat["entities"]:
            index["e:" + ent].add(post["id"])
        for word in feat["words"]:
            index["w:" + word].add(post["id"])
    weights = (th["social_weight_entities"], th["social_weight_words"], th["social_weight_time"])
    top_n, min_score = int(th["social_top_n"]), float(th["social_min_score"])
    new_status = "accepted" if settings["auto_accept"]["social"] else "candidate"
    now = now_iso()
    with tx(conn):
        for position, (event_id, prof) in enumerate(profiles.items()):
            if should_stop():
                break
            if position % 50 == 0:
                progress(position, len(profiles), "Ranking social posts against events")
            candidate_ids = set()
            for ent in prof["entities"]:
                candidate_ids |= index.get("e:" + ent, set())
            for word in prof["words"]:
                candidate_ids |= index.get("w:" + word, set())
            scored = []
            for post_id in candidate_ids:
                result = score_post(features[post_id], prof, window_hours=window, weights=weights)
                if result and result["score"] >= min_score:
                    scored.append((post_id, result))
            scored.sort(key=lambda pr: (-pr[1]["score"], pr[0]))
            keep = scored[:top_n]
            existing = {r["item_id"]: r for r in all_rows(conn, "SELECT * FROM social_candidates WHERE event_id = ?",
                                                          (event_id,))}
            kept_ids = set()
            for rank, (post_id, result) in enumerate(keep, start=1):
                kept_ids.add(post_id)
                if post_id in existing:
                    conn.execute("UPDATE social_candidates SET score = ?, score_entities = ?, score_words = ?,"
                                 " score_time = ?, rank = ? WHERE event_id = ? AND item_id = ?",
                                 (result["score"], result["score_entities"], result["score_words"],
                                  result["score_time"], rank, event_id, post_id))
                    stats["updated"] += 1
                else:
                    conn.execute("INSERT INTO social_candidates (event_id, item_id, score, score_entities, score_words,"
                                 " score_time, rank, status, method, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'auto', ?)",
                                 (event_id, post_id, result["score"], result["score_entities"], result["score_words"],
                                  result["score_time"], rank, new_status, now))
                    stats["new_candidates"] += 1
            for post_id, row in existing.items():
                if post_id not in kept_ids and row["status"] == "candidate" and row["method"] == "auto":
                    conn.execute("DELETE FROM social_candidates WHERE event_id = ? AND item_id = ?", (event_id, post_id))
                    stats["removed"] += 1
            if keep:
                stats["events_ranked"] += 1
        audit.record(conn, stage="social", action="social_ranking_run", user=user,
                     details={**stats, "top_n": top_n, "window_hours": window, "status_for_new": new_status})
    progress(len(profiles), len(profiles), "Social ranking finished")
    return stats


def decide_post(conn: sqlite3.Connection, *, user: dict, event_id: int, item_id: int, accept: bool) -> None:
    row = one(conn, "SELECT * FROM social_candidates WHERE event_id = ? AND item_id = ?", (event_id, item_id))
    if row is None:
        raise LookupError("that post is not a candidate for this event")
    with tx(conn):
        conn.execute("UPDATE social_candidates SET status = ?, decided_by = ?, decided_at = ? WHERE event_id = ? AND item_id = ?",
                     ("accepted" if accept else "rejected", user["id"], now_iso(), event_id, item_id))
        audit.record(conn, stage="review", action="social_candidate_accepted" if accept else "social_candidate_rejected",
                     user=user, target_type="event", target_id=event_id,
                     details={"item_id": item_id, "score": row["score"], "rank": row["rank"],
                              "previous_status": row["status"]})


def attach_post(conn: sqlite3.Connection, *, user: dict, event_id: int, item_id: int) -> None:
    """Manual mode: a person attaches a post to an event."""
    if one(conn, "SELECT id FROM events WHERE id = ? AND status = 'open'", (event_id,)) is None:
        raise LookupError("open event not found")
    post = one(conn, "SELECT id, kind FROM items WHERE id = ?", (item_id,))
    if post is None or post["kind"] not in ("social", "document"):
        raise ValueError("only social media posts and added files can be attached here")
    now = now_iso()
    with tx(conn):
        conn.execute("INSERT INTO social_candidates (event_id, item_id, score, status, method, decided_by, decided_at,"
                     " created_at) VALUES (?, ?, 0, 'accepted', 'manual', ?, ?, ?) ON CONFLICT(event_id, item_id)"
                     " DO UPDATE SET status = 'accepted', decided_by = excluded.decided_by, decided_at = excluded.decided_at",
                     (event_id, item_id, user["id"], now, now))
        audit.record(conn, stage="social", action="social_post_attached", user=user, target_type="event",
                     target_id=event_id, details={"item_id": item_id})
