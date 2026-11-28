"""Stage 3: group articles that report the same event.

Two steps, as the plan sets out:
1. Rule-based candidates. An article can only join an event that shares at
   least one entity with it (or, when entities are missing, two content words)
   and whose articles fall within the time window (48 hours by default).
2. Similarity check. Each candidate is confirmed or rejected by cosine
   similarity of embeddings (a local model by default, an API optionally) or,
   with no model, by TF-IDF cosine similarity of the headlines' words.
Copies found in Stage 2 follow their original into its event. Events grow as
new articles arrive; people can merge and split them (see othello.events).

The grouping itself (`Grouper`) works in memory, so the tuning tool (M7) can
run it on a hand-labelled sample without touching the database.
"""

from __future__ import annotations

import hashlib
import sqlite3
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Callable

import numpy as np

from . import audit
from .db import all_rows, tx
from .models import ModelError
from .models.service import ModelService
from .processing import Progress, ShouldStop, never_stop, no_progress
from .processing.entities import entities_for
from .text import TfidfModel, cosine_sparse, keywords
from .util import now_iso, parse_iso, to_iso, utcnow

EMBED_BATCH = 32


@dataclass
class Member:
    id: int
    time: datetime
    text: str
    entities: frozenset = frozenset()
    keywords: frozenset = frozenset()
    duplicate_of: int | None = None
    vector: np.ndarray | None = None
    tfidf: dict | None = None


@dataclass
class Group:
    key: int
    first: datetime
    last: datetime
    members: list[Member] = field(default_factory=list)
    vector_sum: np.ndarray | None = None

    def add(self, member: Member) -> None:
        self.members.append(member)
        self.first = min(self.first, member.time)
        self.last = max(self.last, member.time)
        if member.vector is not None:
            if self.vector_sum is None:
                self.vector_sum = member.vector.copy()
            elif self.vector_sum.shape == member.vector.shape:
                self.vector_sum = self.vector_sum + member.vector

    def centroid(self) -> np.ndarray | None:
        if self.vector_sum is None:
            return None
        norm = float(np.linalg.norm(self.vector_sum))
        return self.vector_sum / norm if norm else None


@dataclass
class Params:
    window_hours: float = 48
    min_shared_entities: int = 1
    min_shared_keywords: int = 2
    threshold: float = 0.72
    use_vectors: bool = True


class Grouper:
    """Places articles into groups one at a time, in time order."""

    def __init__(self, params: Params, groups: list[Group] | None = None, blocked: set | None = None):
        self.params = params
        self.groups: dict[int, Group] = {}
        self.index: dict[str, set[int]] = defaultdict(set)
        self.member_group: dict[int, int] = {}
        self.blocked = set(blocked or ())
        self._next_key = -1
        for group in groups or []:
            self.groups[group.key] = group
            for member in group.members:
                self._index(group.key, member)

    def _index(self, key: int, member: Member) -> None:
        self.member_group[member.id] = key
        for ent in member.entities:
            self.index["e:" + ent].add(key)
        for word in member.keywords:
            self.index["k:" + word].add(key)

    def _add(self, group: Group, member: Member) -> None:
        group.add(member)
        self._index(group.key, member)

    def similarity(self, member: Member, group: Group) -> float:
        if self.params.use_vectors and member.vector is not None:
            centroid = group.centroid()
            if centroid is not None and centroid.shape == member.vector.shape:
                return float(np.dot(member.vector, centroid))
        if not member.tfidf:
            return 0.0
        return max((cosine_sparse(member.tfidf, other.tfidf) for other in group.members if other.tfidf), default=0.0)

    def candidates(self, member: Member) -> list[Group]:
        window = timedelta(hours=self.params.window_hours)
        entity_hits: Counter = Counter()
        word_hits: Counter = Counter()
        for ent in member.entities:
            for key in self.index.get("e:" + ent, ()):
                entity_hits[key] += 1
        for word in member.keywords:
            for key in self.index.get("k:" + word, ()):
                word_hits[key] += 1
        found = []
        for key in set(entity_hits) | set(word_hits):
            if (key, member.id) in self.blocked:
                continue
            group = self.groups[key]
            if member.time < group.first - window or member.time > group.last + window:
                continue
            if entity_hits[key] >= self.params.min_shared_entities or word_hits[key] >= self.params.min_shared_keywords:
                found.append(group)
        return found

    def place(self, member: Member) -> tuple[Group, float, str, bool]:
        """Returns (group, score, method, created_new_group)."""
        if member.duplicate_of is not None and member.duplicate_of in self.member_group:
            key = self.member_group[member.duplicate_of]
            if (key, member.id) not in self.blocked:
                group = self.groups[key]
                self._add(group, member)
                return group, 1.0, "copy of an article in this event", False
        best, best_score = None, -1.0
        for group in sorted(self.candidates(member), key=lambda g: g.key):
            score = self.similarity(member, group)
            if score > best_score:
                best, best_score = group, score
        method = "rule+embedding" if (self.params.use_vectors and member.vector is not None) else "rule+tfidf"
        if best is not None and best_score >= self.params.threshold:
            self._add(best, member)
            return best, best_score, method, False
        group = Group(key=self._next_key, first=member.time, last=member.time)
        self._next_key -= 1
        self.groups[group.key] = group
        self._add(group, member)
        return group, 1.0, "new event", True


# ------------------------------------------------------------------ building members from the database

def matching_text(row: dict) -> str:
    return row.get("headline_translated") or row.get("headline") or ""


def keyword_lists(rows: list[dict], working_language: str) -> dict[int, list[str]]:
    out = {}
    for row in rows:
        lang = working_language if row.get("headline_translated") else row.get("language")
        out[row["id"]] = keywords(matching_text(row), lang)
    return out


def common_words(lists: dict[int, list[str]], df_max: float) -> set[str]:
    """Words in too many headlines to say anything about a single event.

    A word is common when it appears in more than `df_max` of all headlines and
    in at least 10 of them, so small collections keep their event words.
    """
    df: Counter = Counter()
    for words in lists.values():
        df.update(set(words))
    limit = max(10, df_max * max(1, len(lists)))
    return {w for w, count in df.items() if count >= limit}


def build_members(rows: list[dict], *, entity_map: dict[int, list[dict]], word_lists: dict[int, list[str]],
                  common: set[str], tfidf: TfidfModel, vectors: dict[int, np.ndarray]) -> list[Member]:
    members = []
    for row in rows:
        time = parse_iso(row.get("published_at")) or parse_iso(row.get("fetched_at")) or utcnow()
        words = [w for w in word_lists.get(row["id"], []) if w not in common]
        members.append(Member(
            id=row["id"], time=time, text=matching_text(row),
            entities=frozenset(e["norm"] for e in entity_map.get(row["id"], [])),
            keywords=frozenset(words), duplicate_of=row.get("duplicate_of"),
            vector=vectors.get(row["id"]), tfidf=tfidf.vector(word_lists.get(row["id"], [])),
        ))
    return members


def text_hash(text: str) -> str:
    return hashlib.sha1(text.encode("utf-8")).hexdigest()


def ensure_embeddings(conn: sqlite3.Connection, rows: list[dict], spec: dict, service: ModelService,
                      progress: Progress = no_progress) -> dict[int, np.ndarray]:
    """Embed every row's matching text with the profile's model, reusing stored vectors."""
    model_key = f"{spec['provider']}/{spec['model']}"
    stored: dict[int, tuple[str, bytes]] = {}
    ids = [r["id"] for r in rows]
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        marks = ",".join("?" * len(chunk))
        for row in conn.execute(f"SELECT item_id, text_hash, dim, vector FROM embeddings WHERE model = ?"
                                f" AND item_id IN ({marks})", (model_key, *chunk)):
            if len(row["vector"]) == 4 * row["dim"]:  # float32: 4 bytes per number; anything else is damaged
                stored[row["item_id"]] = (row["text_hash"], row["vector"])
    vectors: dict[int, np.ndarray] = {}
    missing = []
    for row in rows:
        text = matching_text(row)
        found = stored.get(row["id"])
        if found and found[0] == text_hash(text):
            vectors[row["id"]] = np.frombuffer(found[1], dtype=np.float32)
        else:
            missing.append(row)
    for start in range(0, len(missing), EMBED_BATCH):
        batch = missing[start:start + EMBED_BATCH]
        progress(start, len(missing), f"Embedding headlines {start + 1} to {start + len(batch)} of {len(missing)}")
        result = service.embed(spec, [matching_text(r) for r in batch])
        with tx(conn):
            for row, raw in zip(batch, result.vectors):
                vec = np.asarray(raw, dtype=np.float32)
                norm = float(np.linalg.norm(vec))
                if norm:
                    vec = vec / norm
                vectors[row["id"]] = vec
                conn.execute(
                    "INSERT OR REPLACE INTO embeddings (item_id, model, dim, vector, text_hash, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?)",
                    (row["id"], model_key, int(vec.shape[0]), vec.astype(np.float32).tobytes(),
                     text_hash(matching_text(row)), now_iso()))
    return vectors


# ------------------------------------------------------------------ the stage

ITEM_COLUMNS = ("i.id, i.headline, i.headline_translated, i.language, i.published_at, i.fetched_at,"
                " i.duplicate_of, i.near_dup_status")


def unassigned_articles(conn: sqlite3.Connection, limit: int | None = None) -> list[dict]:
    sql = (f"SELECT {ITEM_COLUMNS} FROM items i WHERE i.kind = 'article' AND NOT EXISTS ("
           " SELECT 1 FROM event_items ei JOIN events e ON e.id = ei.event_id"
           " WHERE ei.item_id = i.id AND ei.status IN ('candidate', 'accepted') AND e.status = 'open')"
           " ORDER BY i.published_at, i.id")
    if limit:
        sql += f" LIMIT {int(limit)}"
    return all_rows(conn, sql)


def run_clustering(conn: sqlite3.Connection, *, profile: dict, user: dict | None = None, run_id: int | None = None,
                   progress: Progress = no_progress, should_stop: ShouldStop = never_stop,
                   factory: Callable | None = None) -> dict:
    settings = profile["settings"]
    mode = settings["modes"]["clustering"]
    pending = unassigned_articles(conn)
    stats = {"articles": len(pending), "joined_events": 0, "new_events": 0, "copies": 0,
             "waiting_for_person": 0, "similarity": None, "errors": [], "mode": mode}
    if mode != "auto" or not pending:
        stats["waiting_for_person"] = len(pending) if mode == "manual" else 0
        return stats
    th = settings["thresholds"]
    window = timedelta(hours=th["cluster_window_hours"])
    earliest = min((parse_iso(r["published_at"]) or utcnow()) for r in pending)
    events = all_rows(conn, "SELECT * FROM events WHERE status = 'open' AND last_updated >= ?",
                      (to_iso(earliest - window),))
    event_ids = [e["id"] for e in events]
    member_rows: list[dict] = []
    membership: dict[int, int] = {}
    blocked: set[tuple[int, int]] = set()
    if event_ids:
        marks = ",".join("?" * len(event_ids))
        for row in all_rows(conn, f"SELECT ei.event_id, ei.status, {ITEM_COLUMNS} FROM event_items ei"
                                  f" JOIN items i ON i.id = ei.item_id WHERE ei.event_id IN ({marks})"
                                  f" AND i.kind = 'article'", tuple(event_ids)):
            if row["status"] == "rejected":
                blocked.add((row["event_id"], row["id"]))
            else:
                member_rows.append(row)
                membership[row["id"]] = row["event_id"]
    for row in all_rows(conn, "SELECT event_id, item_id FROM event_items WHERE status = 'rejected'"):
        blocked.add((row["event_id"], row["item_id"]))
    all_items = pending + member_rows
    entity_map = entities_for(conn, [r["id"] for r in all_items])
    word_lists = keyword_lists(all_items, settings["working_language"])
    common = common_words(word_lists, th["cluster_keyword_df_max"])
    tfidf = TfidfModel(word_lists.values())
    spec = settings["models"]["embed"]
    use_vectors = spec.get("provider") not in (None, "", "none")
    vectors: dict[int, np.ndarray] = {}
    if use_vectors:
        try:
            with ModelService(conn, user=user, run_id=run_id, factory=factory) as service:
                vectors = ensure_embeddings(conn, all_items, spec, service, progress)
        except ModelError as exc:
            use_vectors = False
            stats["errors"].append(f"Embeddings were not available ({exc}). Word similarity was used instead.")
    stats["similarity"] = f"embeddings ({spec['provider']}/{spec['model']})" if use_vectors else "TF-IDF word similarity"
    params = Params(
        window_hours=th["cluster_window_hours"],
        min_shared_entities=th["cluster_min_shared_entities"],
        min_shared_keywords=th["cluster_min_shared_keywords"],
        threshold=th["cluster_embed_threshold"] if use_vectors else th["cluster_tfidf_threshold"],
        use_vectors=use_vectors,
    )
    by_event: dict[int, Group] = {}
    for event in events:
        first = parse_iso(event["first_seen"]) or utcnow()
        by_event[event["id"]] = Group(key=event["id"], first=first, last=parse_iso(event["last_updated"]) or first)
    existing = build_members(member_rows, entity_map=entity_map, word_lists=word_lists, common=common, tfidf=tfidf,
                             vectors=vectors)
    for member in existing:
        by_event[membership[member.id]].add(member)
    grouper = Grouper(params, list(by_event.values()), blocked)
    new_members = build_members(pending, entity_map=entity_map, word_lists=word_lists, common=common, tfidf=tfidf,
                                vectors=vectors)
    placements = []
    for position, member in enumerate(sorted(new_members, key=lambda m: (m.time, m.id))):
        if should_stop():
            break
        if position % 100 == 0:
            progress(position, len(new_members), "Grouping articles into events")
        placements.append((member, *grouper.place(member)))
    status = "accepted" if settings["auto_accept"]["clustering"] else "candidate"
    now = now_iso()
    with tx(conn):
        real_ids: dict[int, int] = {}
        for member, group, score, method, created in placements:
            if group.key < 0 and group.key not in real_ids:
                cur = conn.execute(
                    "INSERT INTO events (title, first_seen, last_updated, created_method, review_status, created_at)"
                    " VALUES (?, ?, ?, 'auto', 'needs_review', ?)",
                    (member.text[:300], to_iso(group.first), to_iso(group.last), now))
                real_ids[group.key] = int(cur.lastrowid)
                stats["new_events"] += 1
            event_id = real_ids.get(group.key, group.key)
            conn.execute("INSERT OR IGNORE INTO event_items (event_id, item_id, status, score, method, created_at)"
                         " VALUES (?, ?, ?, ?, ?, ?)", (event_id, member.id, status, round(score, 4), method, now))
            if method.startswith("copy"):
                stats["copies"] += 1
            elif not created:
                stats["joined_events"] += 1
        touched = sorted({real_ids.get(g.key, g.key) for _, g, *_ in placements})
        refresh_event_times(conn, touched)
        if status == "candidate" and touched:
            marks = ",".join("?" * len(touched))
            conn.execute(f"UPDATE events SET review_status = 'needs_review' WHERE id IN ({marks})", touched)
        audit.record(conn, stage="clustering", action="clustering_run", user=user,
                     details={**{k: v for k, v in stats.items() if k != "errors"}, "errors": stats["errors"],
                              "threshold": params.threshold, "window_hours": params.window_hours,
                              "events_touched": len(touched), "membership_status": status})
    progress(len(new_members), len(new_members), "Grouping finished")
    return stats


def refresh_event_times(conn: sqlite3.Connection, event_ids: list[int]) -> None:
    for start in range(0, len(event_ids), 500):
        chunk = event_ids[start:start + 500]
        marks = ",".join("?" * len(chunk))
        conn.execute(
            "UPDATE events SET"
            " first_seen = COALESCE((SELECT MIN(i.published_at) FROM event_items ei JOIN items i ON i.id = ei.item_id"
            "   WHERE ei.event_id = events.id AND ei.status != 'rejected'), first_seen),"
            " last_updated = COALESCE((SELECT MAX(i.published_at) FROM event_items ei JOIN items i ON i.id = ei.item_id"
            f"   WHERE ei.event_id = events.id AND ei.status != 'rejected'), last_updated) WHERE id IN ({marks})",
            chunk)
