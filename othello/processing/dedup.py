"""Stage 2: near-duplicate detection on headlines.

MinHash signatures with LSH banding find candidate pairs quickly; each
candidate is then checked with the exact Jaccard similarity of character
shingles. In "auto" mode matches are confirmed straight away; in "manual"
mode they are suggestions a person confirms or rejects. Duplicates are kept
(they show syndication, such as wire copy) and point to their original.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta

from .. import audit
from ..db import all_rows, one, tx
from ..text import MinHasher, jaccard, shingles
from ..util import now_iso, parse_iso, to_iso, utcnow
from . import Progress, no_progress

HASHER = MinHasher()


def detect_near_duplicates(conn: sqlite3.Connection, *, profile: dict, user: dict | None = None,
                           progress: Progress = no_progress) -> dict:
    settings = profile["settings"]
    auto = settings["modes"]["dedup"] == "auto"
    threshold = float(settings["thresholds"]["near_dup_jaccard"])
    window_days = int(settings["thresholds"]["near_dup_window_days"])
    pending = all_rows(conn, "SELECT id, kind, headline, fingerprint, published_at FROM items"
                             " WHERE near_dup_status = 'pending' ORDER BY published_at, id")
    stats = {"checked": len(pending), "duplicates": 0, "suggested": 0, "unique": 0}
    if not pending:
        return stats
    earliest = parse_iso(pending[0]["published_at"]) or utcnow()
    start = to_iso(earliest - timedelta(days=window_days))
    pool = all_rows(conn, "SELECT id, kind, headline, fingerprint, published_at, minhash, duplicate_of FROM items"
                          " WHERE near_dup_status != 'pending' AND published_at >= ? ORDER BY published_at, id",
                    (start,))
    buckets: dict[tuple, list[int]] = {}
    fingerprints: dict[tuple, int] = {}
    meta: dict[int, dict] = {}
    shingle_cache: dict[int, set] = {}
    signature_updates: list[tuple[bytes, int]] = []

    def index(row: dict, signature: list[int]) -> None:
        meta[row["id"]] = row
        fingerprints.setdefault((row["kind"], row["fingerprint"]), row["id"])
        for band, key in HASHER.band_keys(signature):
            buckets.setdefault((row["kind"], band, key), []).append(row["id"])

    for row in pool:
        if row["minhash"]:
            signature = HASHER.unpack(row["minhash"])
        else:
            signature = HASHER.signature(shingles(row["headline"]))
            signature_updates.append((HASHER.pack(signature), row["id"]))
        index(row, signature)

    decisions = []
    now = now_iso()
    for position, item in enumerate(pending):
        if position % 200 == 0:
            progress(position, len(pending), "Checking for near-duplicate headlines")
        item_shingles = shingles(item["headline"])
        shingle_cache[item["id"]] = item_shingles
        signature = HASHER.signature(item_shingles)
        signature_updates.append((HASHER.pack(signature), item["id"]))
        fp_match = fingerprints.get((item["kind"], item["fingerprint"]))
        candidates = set()
        if fp_match is not None:
            candidates.add(fp_match)
        for band, key in HASHER.band_keys(signature):
            candidates.update(buckets.get((item["kind"], band, key), ()))
        candidates.discard(item["id"])
        best_id, best_score = None, 0.0
        for cand in sorted(candidates):
            if cand == fp_match:
                score = 1.0
            else:
                if cand not in shingle_cache:
                    shingle_cache[cand] = shingles(meta[cand]["headline"])
                score = jaccard(item_shingles, shingle_cache[cand])
            if score > best_score:
                best_id, best_score = cand, score
        duplicate_of = None
        if best_id is not None and best_score >= threshold:
            original = meta[best_id].get("duplicate_of") or best_id
            method = "fingerprint" if best_id == fp_match else "minhash"
            decisions.append((item["id"], original, round(best_score, 4), method,
                              "confirmed" if auto else "suggested", now))
            if auto:
                duplicate_of = original
                stats["duplicates"] += 1
                status = "duplicate"
            else:
                stats["suggested"] += 1
                status = "suggested"
        else:
            status = "unique"
            stats["unique"] += 1
        item["duplicate_of"] = duplicate_of
        item["status"] = status
        index(item, signature)
    with tx(conn):
        conn.executemany("UPDATE items SET minhash = ? WHERE id = ?", signature_updates)
        conn.executemany(
            "INSERT OR REPLACE INTO near_duplicates (item_id, original_id, score, method, status, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?)", decisions)
        conn.executemany("UPDATE items SET near_dup_status = ?, duplicate_of = ? WHERE id = ?",
                         [(i["status"], i["duplicate_of"], i["id"]) for i in pending])
        audit.record(conn, stage="processing", action="near_duplicate_check", user=user,
                     details={**stats, "mode": "auto" if auto else "manual", "threshold": threshold})
    progress(len(pending), len(pending), "Near-duplicate check finished")
    return stats


def decide_near_duplicate(conn: sqlite3.Connection, *, item_id: int, original_id: int, confirm: bool,
                          user: dict) -> None:
    row = one(conn, "SELECT * FROM near_duplicates WHERE item_id = ? AND original_id = ?", (item_id, original_id))
    if row is None:
        raise LookupError("that duplicate suggestion was not found")
    now = now_iso()
    with tx(conn):
        conn.execute("UPDATE near_duplicates SET status = ?, decided_by = ?, decided_at = ?"
                     " WHERE item_id = ? AND original_id = ?",
                     ("confirmed" if confirm else "rejected", user["id"], now, item_id, original_id))
        if confirm:
            conn.execute("UPDATE items SET near_dup_status = 'duplicate', duplicate_of = ? WHERE id = ?",
                         (original_id, item_id))
        else:
            conn.execute("UPDATE items SET near_dup_status = 'unique', duplicate_of = NULL WHERE id = ?", (item_id,))
        audit.record(conn, stage="processing", action="near_duplicate_confirmed" if confirm else "near_duplicate_rejected",
                     user=user, target_type="item", target_id=item_id,
                     details={"original_id": original_id, "score": row["score"], "method": row["method"]})


def mark_duplicate(conn: sqlite3.Connection, *, item_id: int, original_id: int, user: dict) -> None:
    """A person marks a copy the automatic check did not find."""
    if item_id == original_id:
        raise ValueError("an item cannot be a duplicate of itself")
    for i in (item_id, original_id):
        if one(conn, "SELECT id FROM items WHERE id = ?", (i,)) is None:
            raise LookupError(f"item {i} was not found")
    with tx(conn):
        conn.execute("INSERT OR REPLACE INTO near_duplicates (item_id, original_id, score, method, status,"
                     " decided_by, decided_at, created_at) VALUES (?, ?, 1.0, 'manual', 'confirmed', ?, ?, ?)",
                     (item_id, original_id, user["id"], now_iso(), now_iso()))
        conn.execute("UPDATE items SET near_dup_status = 'duplicate', duplicate_of = ? WHERE id = ?",
                     (original_id, item_id))
        audit.record(conn, stage="processing", action="near_duplicate_marked", user=user, target_type="item",
                     target_id=item_id, details={"original_id": original_id})


def suggestions(conn: sqlite3.Connection, status: str = "suggested", limit: int = 200) -> list[dict]:
    return all_rows(
        conn,
        "SELECT nd.*, a.headline AS item_headline, a.url AS item_url, b.headline AS original_headline,"
        " b.url AS original_url, oa.domain AS item_outlet, ob.domain AS original_outlet"
        " FROM near_duplicates nd JOIN items a ON a.id = nd.item_id JOIN items b ON b.id = nd.original_id"
        " LEFT JOIN outlets oa ON oa.id = a.outlet_id LEFT JOIN outlets ob ON ob.id = b.outlet_id"
        " WHERE nd.status = ? ORDER BY nd.created_at DESC LIMIT ?",
        (status, limit),
    )
