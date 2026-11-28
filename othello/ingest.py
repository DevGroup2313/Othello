"""Stage 2, first step: normalise records and remove exact duplicates.

Every record is mapped to the default fields from the plan (source ID, original
link, headline, publication time, fetch time, author, content fingerprint) plus
language and source type. Times are stored in UTC. Links are cleaned of
tracking parameters and hashed; a second record with the same cleaned link is
an exact duplicate and is linked to the existing item instead of stored again.
The record as received (metadata only) is kept in `raw_items`, so items can be
processed again later.
"""

from __future__ import annotations

import sqlite3

from .db import tx
from .text import clean_headline, clean_url, domain_of, fingerprint, is_http_url, strip_outlet_suffix, url_hash
from .util import dumps, now_iso

RAW_KEYS = (
    "url", "headline", "published_at", "published_at_approx", "time_source", "author", "language",
    "country", "outlet_name", "guid", "tags", "platform", "account_handle", "caption", "transcript",
    "account_is_public",
)
TIME_SOURCES = ("feed", "gdelt_seen", "import", "fetch")


def normalize_record(record: dict, *, source: dict, kind: str, fetched_at: str) -> dict:
    url = str(record.get("url") or "").strip()
    if not is_http_url(url):
        raise ValueError("missing or invalid link")
    headline = clean_headline(record.get("headline"))
    if not headline:
        raise ValueError("missing headline")
    domain = domain_of(url)
    headline = strip_outlet_suffix(headline, [record.get("outlet_name"), source.get("name")], domain)
    cleaned = clean_url(url)
    published = record.get("published_at")
    approx = bool(record.get("published_at_approx"))
    time_source = record.get("time_source") if record.get("time_source") in TIME_SOURCES else "feed"
    if not published:
        published, approx, time_source = fetched_at, True, "fetch"
    return {
        "kind": kind,
        "source_id": source.get("id"),
        "url": url,
        "url_clean": cleaned,
        "url_hash": url_hash(cleaned),
        "domain": domain,
        "headline": headline[:1000],
        "language": record.get("language") or source.get("language") or None,
        "country": record.get("country") or source.get("region") or None,
        "published_at": published,
        "published_at_approx": 1 if approx else 0,
        "time_source": time_source,
        "fetched_at": fetched_at,
        "author": (record.get("author") or None),
        "fingerprint": fingerprint(headline),
        "platform": record.get("platform"),
        "account_handle": record.get("account_handle"),
        "caption": record.get("caption"),
        "transcript": record.get("transcript"),
        "account_is_public": record.get("account_is_public"),
    }


def ensure_outlet(conn: sqlite3.Connection, domain: str, *, name: str | None = None,
                  owner_group: str | None = None, country: str | None = None) -> int | None:
    if not domain:
        return None
    row = conn.execute("SELECT id, name, owner_group, country FROM outlets WHERE domain = ?", (domain,)).fetchone()
    if row is None:
        cur = conn.execute(
            "INSERT INTO outlets (domain, name, owner_group, country, created_at) VALUES (?, ?, ?, ?, ?)",
            (domain, name, owner_group, country, now_iso()),
        )
        return int(cur.lastrowid)
    updates = {}
    if name and not row["name"]:
        updates["name"] = name
    if owner_group and not row["owner_group"]:
        updates["owner_group"] = owner_group
    if country and not row["country"]:
        updates["country"] = country
    if updates:
        sets = ", ".join(f"{k} = ?" for k in updates)
        conn.execute(f"UPDATE outlets SET {sets} WHERE id = ?", (*updates.values(), row["id"]))
    return int(row["id"])


def ingest_records(conn: sqlite3.Connection, *, source: dict, records: list[dict], run_id: int | None,
                   kind: str = "article", fetched_at: str | None = None) -> dict:
    """Store records. Returns counts and the ids of new items."""
    fetched_at = fetched_at or now_iso()
    stats = {"fetched": len(records), "new": 0, "duplicates": 0, "rejected": 0, "new_ids": [], "errors": []}
    with tx(conn):
        for record in records:
            payload = dumps({k: record.get(k) for k in RAW_KEYS if record.get(k) is not None})
            try:
                item = normalize_record(record, source=source, kind=kind, fetched_at=fetched_at)
            except ValueError as exc:
                stats["rejected"] += 1
                stats["errors"].append(str(exc))
                conn.execute(
                    "INSERT INTO raw_items (run_id, source_id, fetched_at, payload_json, outcome, reason)"
                    " VALUES (?, ?, ?, ?, 'rejected', ?)",
                    (run_id, source.get("id"), fetched_at, payload, str(exc)),
                )
                continue
            outlet_owner = source.get("owner_group") if source.get("kind") == "rss" else None
            if kind == "social":
                outlet_owner = item["platform"] or item["domain"]
            outlet_id = ensure_outlet(conn, item["domain"], name=record.get("outlet_name"),
                                      owner_group=outlet_owner, country=item["country"])
            cur = conn.execute(
                "INSERT INTO items (kind, source_id, outlet_id, url, url_clean, url_hash, headline, language,"
                " country, published_at, published_at_approx, time_source, fetched_at, author, fingerprint,"
                " platform, account_handle, caption, transcript, account_is_public, created_at)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"
                " ON CONFLICT(url_hash) DO NOTHING",
                (item["kind"], item["source_id"], outlet_id, item["url"], item["url_clean"], item["url_hash"],
                 item["headline"], item["language"], item["country"], item["published_at"],
                 item["published_at_approx"], item["time_source"], item["fetched_at"], item["author"],
                 item["fingerprint"], item["platform"], item["account_handle"], item["caption"],
                 item["transcript"], item["account_is_public"], fetched_at),
            )
            if cur.rowcount == 1:
                item_id, outcome = int(cur.lastrowid), "new"
                stats["new"] += 1
                stats["new_ids"].append(item_id)
            else:
                item_id = conn.execute("SELECT id FROM items WHERE url_hash = ?", (item["url_hash"],)).fetchone()[0]
                outcome = "exact_duplicate"
                stats["duplicates"] += 1
            conn.execute(
                "INSERT INTO raw_items (run_id, source_id, fetched_at, payload_json, item_id, outcome)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (run_id, source.get("id"), fetched_at, payload, item_id, outcome),
            )
    return stats
