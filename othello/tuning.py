"""Threshold tuning on a hand-grouped sample (plan item M7).

A person groups a sample of about 50 to 100 headlines into events by giving
each one a group name. Othello then runs its own grouping on the same sample
at a range of thresholds and reports how closely it agrees, pair by pair:

- precision: of the pairs Othello put together, the share the person also put together;
- recall: of the pairs the person put together, the share Othello also found;
- F1: the balance of the two.

The person can then apply the best threshold to their profile.
"""

from __future__ import annotations

import sqlite3
from itertools import combinations
from typing import Callable

import numpy as np

from . import audit
from .clustering import (Grouper, Params, build_members, common_words, ensure_embeddings, keyword_lists)
from .db import all_rows, one, tx
from .models import ModelError
from .models.service import ModelService
from .processing.entities import entities_for
from .settings import get_profile, update_profile
from .text import TfidfModel
from .util import now_iso

EMBED_THRESHOLDS = [round(0.5 + 0.05 * i, 2) for i in range(9)]   # 0.50 to 0.90
TFIDF_THRESHOLDS = [round(0.1 + 0.05 * i, 2) for i in range(11)]  # 0.10 to 0.60


def create_set(conn: sqlite3.Connection, *, user: dict, name: str, size: int = 60) -> dict:
    size = max(20, min(int(size), 150))
    name = (name or "").strip()[:120] or f"Test set {now_iso()[:10]}"
    from_events = [r["item_id"] for r in all_rows(
        conn,
        "SELECT ei.item_id FROM event_items ei JOIN items i ON i.id = ei.item_id WHERE ei.status != 'rejected'"
        " AND i.kind = 'article' AND ei.event_id IN (SELECT event_id FROM event_items WHERE status != 'rejected'"
        " GROUP BY event_id HAVING COUNT(*) >= 2) ORDER BY RANDOM() LIMIT ?", (size // 2,))]
    chosen = set(from_events)
    others = all_rows(conn, "SELECT id FROM items WHERE kind = 'article' AND near_dup_status != 'duplicate'"
                            " ORDER BY RANDOM() LIMIT ?", (size * 2,))
    for row in others:
        if len(chosen) >= size:
            break
        chosen.add(row["id"])
    if len(chosen) < 10:
        raise ValueError("Collect at least 10 articles before building a test set.")
    now = now_iso()
    with tx(conn):
        set_id = int(conn.execute("INSERT INTO tuning_sets (name, created_by, created_at) VALUES (?, ?, ?)",
                                  (name, user["id"], now)).lastrowid)
        conn.executemany("INSERT INTO tuning_labels (set_id, item_id) VALUES (?, ?)",
                         [(set_id, item_id) for item_id in sorted(chosen)])
        audit.record(conn, stage="clustering", action="tuning_set_created", user=user, target_type="tuning_set",
                     target_id=set_id, details={"name": name, "items": len(chosen)})
    return get_set(conn, set_id)


def list_sets(conn: sqlite3.Connection) -> list[dict]:
    return all_rows(conn, "SELECT t.*, u.username AS created_by_name,"
                          " (SELECT COUNT(*) FROM tuning_labels l WHERE l.set_id = t.id) AS items,"
                          " (SELECT COUNT(*) FROM tuning_labels l WHERE l.set_id = t.id AND l.group_label != '') AS labelled"
                          " FROM tuning_sets t LEFT JOIN users u ON u.id = t.created_by ORDER BY t.id DESC")


def get_set(conn: sqlite3.Connection, set_id: int) -> dict:
    tset = one(conn, "SELECT * FROM tuning_sets WHERE id = ?", (set_id,))
    if tset is None:
        raise LookupError("test set not found")
    tset["items"] = all_rows(
        conn,
        "SELECT l.item_id, l.group_label, i.headline, i.headline_translated, i.published_at, o.domain AS outlet"
        " FROM tuning_labels l JOIN items i ON i.id = l.item_id LEFT JOIN outlets o ON o.id = i.outlet_id"
        " WHERE l.set_id = ? ORDER BY i.published_at, i.id", (set_id,))
    tset["labels"] = sorted({i["group_label"] for i in tset["items"] if i["group_label"]})
    return tset


def set_label(conn: sqlite3.Connection, *, user: dict, set_id: int, item_id: int, label: str) -> None:
    clean = " ".join((label or "").split())[:80]
    with tx(conn):
        updated = conn.execute("UPDATE tuning_labels SET group_label = ?, updated_by = ?, updated_at = ?"
                               " WHERE set_id = ? AND item_id = ?", (clean, user["id"], now_iso(), set_id, item_id))
        if not updated.rowcount:
            raise LookupError("that item is not in this test set")


def delete_set(conn: sqlite3.Connection, *, user: dict, set_id: int) -> None:
    with tx(conn):
        if not conn.execute("DELETE FROM tuning_sets WHERE id = ?", (set_id,)).rowcount:
            raise LookupError("test set not found")
        audit.record(conn, stage="clustering", action="tuning_set_deleted", user=user, target_type="tuning_set",
                     target_id=set_id)


def pairwise_scores(gold: dict[int, str], predicted: dict[int, int]) -> dict:
    tp = fp = fn = 0
    for a, b in combinations(sorted(gold), 2):
        same_gold = gold[a] == gold[b]
        same_pred = predicted.get(a) is not None and predicted.get(a) == predicted.get(b)
        if same_gold and same_pred:
            tp += 1
        elif same_pred:
            fp += 1
        elif same_gold:
            fn += 1
    precision = tp / (tp + fp) if tp + fp else 1.0
    recall = tp / (tp + fn) if tp + fn else 1.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {"precision": round(precision, 3), "recall": round(recall, 3), "f1": round(f1, 3),
            "true_pairs": tp, "false_pairs": fp, "missed_pairs": fn}


def evaluate(conn: sqlite3.Connection, *, set_id: int, profile: dict, user: dict | None = None,
             factory: Callable | None = None) -> dict:
    tset = get_set(conn, set_id)
    labelled = [i for i in tset["items"] if i["group_label"]]
    if len(labelled) < 5 or len({i["group_label"] for i in labelled}) < 2:
        raise ValueError("Give group names to at least 5 headlines, using at least 2 different groups.")
    ids = [i["item_id"] for i in labelled]
    marks = ",".join("?" * len(ids))
    rows = all_rows(conn, "SELECT id, headline, headline_translated, language, published_at, fetched_at, duplicate_of"
                          f" FROM items WHERE id IN ({marks})", tuple(ids))
    gold = {i["item_id"]: i["group_label"].casefold() for i in labelled}
    settings = profile["settings"]
    th = settings["thresholds"]
    entity_map = entities_for(conn, ids)
    words = keyword_lists(rows, settings["working_language"])
    common = common_words(words, th["cluster_keyword_df_max"])
    tfidf = TfidfModel(words.values())
    notes = []
    vectors: dict[int, np.ndarray] = {}
    spec = settings["models"]["embed"]
    if spec.get("provider") not in (None, "", "none"):
        try:
            with ModelService(conn, user=user, factory=factory) as service:
                vectors = ensure_embeddings(conn, rows, spec, service)
        except ModelError as exc:
            notes.append(f"Embeddings were not available ({exc}), so only word similarity was tested.")
    results = []
    plans = [("tfidf", t) for t in TFIDF_THRESHOLDS]
    if vectors:
        plans = [("embedding", t) for t in EMBED_THRESHOLDS] + plans
    for method, threshold in plans:
        members = build_members(rows, entity_map=entity_map, word_lists=words, common=common, tfidf=tfidf,
                                vectors=vectors if method == "embedding" else {})
        grouper = Grouper(Params(window_hours=th["cluster_window_hours"],
                                 min_shared_entities=th["cluster_min_shared_entities"],
                                 min_shared_keywords=th["cluster_min_shared_keywords"],
                                 threshold=threshold, use_vectors=method == "embedding"))
        predicted = {}
        for member in sorted(members, key=lambda m: (m.time, m.id)):
            group, *_ = grouper.place(member)
            predicted[member.id] = group.key
        scores = pairwise_scores(gold, predicted)
        results.append({"method": method, "threshold": threshold, "groups_found": len(set(predicted.values())),
                        **scores})
    best = {}
    for method in ("embedding", "tfidf"):
        options = [r for r in results if r["method"] == method]
        if options:
            best[method] = max(options, key=lambda r: (r["f1"], r["precision"], -abs(r["threshold"] - 0.5)))
    positive = sum(1 for a, b in combinations(sorted(gold), 2) if gold[a] == gold[b])
    return {"set_id": set_id, "labelled": len(labelled), "groups": len(set(gold.values())), "positive_pairs": positive,
            "results": results, "best": best, "notes": notes,
            "current": {"embedding": th["cluster_embed_threshold"], "tfidf": th["cluster_tfidf_threshold"]},
            "embedding_model": f"{spec['provider']}/{spec['model']}" if vectors else None}


def apply_threshold(conn: sqlite3.Connection, *, user: dict, profile_id: int, method: str, value: float) -> dict:
    profile = get_profile(conn, profile_id)
    if profile is None:
        raise LookupError("profile not found")
    key = {"embedding": "cluster_embed_threshold", "tfidf": "cluster_tfidf_threshold"}.get(method)
    if key is None:
        raise ValueError("method must be embedding or tfidf")
    settings = dict(profile["settings"])
    settings["thresholds"] = {**settings["thresholds"], key: float(value)}
    return update_profile(conn, user, profile_id, settings=settings)
