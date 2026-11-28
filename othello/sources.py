"""Source management: RSS feeds, GDELT searches and the manual import channels.

Sources are optional (answer C7): a profile may use all of them, some, or
none and rely on imports. GDELT searches carry the location the user chooses
(a country, a language, keywords or a domain).
"""

from __future__ import annotations

import sqlite3

from . import audit
from .collectors.gdelt import build_query
from .db import all_rows, one, scalar, tx
from .languages import normalize_language
from .settings import get_app_setting
from .text import is_http_url
from .util import dumps, loads, now_iso

KINDS = ("rss", "gdelt", "article_import", "social_import")
IMPORT_SOURCE_NAMES = {"article_import": "Manual article import", "social_import": "Manual social media import"}
GDELT_KEYS = ("keywords", "country", "language", "domain", "timespan", "max_records")
STATE_KEYS = ("etag", "last_modified")


def _out(row: dict | None) -> dict | None:
    if row is None:
        return None
    row["config"] = loads(row.pop("config_json"), {})
    row["enabled"] = bool(row["enabled"])
    return row


def list_sources(conn: sqlite3.Connection, kind: str | None = None) -> list[dict]:
    sql = ("SELECT s.*, (SELECT COUNT(*) FROM items i WHERE i.source_id = s.id) AS item_count"
           " FROM sources s")
    params: tuple = ()
    if kind:
        sql += " WHERE s.kind = ?"
        params = (kind,)
    return [_out(r) for r in all_rows(conn, sql + " ORDER BY s.kind, s.name", params)]  # type: ignore[misc]


def get_source(conn: sqlite3.Connection, source_id: int) -> dict | None:
    return _out(one(conn, "SELECT * FROM sources WHERE id = ?", (source_id,)))


def _clean(data: dict, kind: str, existing: dict | None = None) -> dict:
    name = str(data.get("name") or (existing or {}).get("name") or "").strip()[:200]
    if not name:
        raise ValueError("give the source a name")
    out = {
        "name": name,
        "language": normalize_language(data.get("language")) if "language" in data else (existing or {}).get("language"),
        "region": (str(data.get("region") or "").strip()[:100] or None) if "region" in data else (existing or {}).get("region"),
        "owner_group": (str(data.get("owner_group") or "").strip()[:200] or None) if "owner_group" in data
        else (existing or {}).get("owner_group"),
        "enabled": bool(data.get("enabled", (existing or {}).get("enabled", True))),
        "url": (existing or {}).get("url"),
        "config": dict((existing or {}).get("config") or {}),
    }
    if kind == "rss":
        url = str(data.get("url") or out["url"] or "").strip()
        if not is_http_url(url):
            raise ValueError("an RSS feed needs a web address starting with http:// or https://")
        out["url"] = url
    elif kind == "gdelt":
        cfg = {k: v for k, v in (out["config"] or {}).items() if k in GDELT_KEYS}
        for key in GDELT_KEYS:
            if key in (data.get("config") or {}):
                cfg[key] = (data["config"][key] if key == "max_records" else str(data["config"][key] or "").strip())
        try:
            cfg["max_records"] = max(1, min(250, int(cfg.get("max_records") or 75)))
        except (TypeError, ValueError):
            raise ValueError("max records must be a number from 1 to 250") from None
        cfg["timespan"] = cfg.get("timespan") or "1d"
        if not build_query(cfg):
            raise ValueError("a GDELT search needs keywords, a country, a language or a domain")
        out["config"] = cfg
        out["url"] = None
    return out


def create_source(conn: sqlite3.Connection, user: dict | None, kind: str, data: dict) -> dict:
    if kind not in ("rss", "gdelt"):
        raise ValueError("only RSS feeds and GDELT searches can be added; imports have their own channels")
    clean = _clean(data, kind)
    if kind == "rss":
        limit = int(get_app_setting(conn, "rss_feed_limit"))
        count = scalar(conn, "SELECT COUNT(*) FROM sources WHERE kind = 'rss'")
        if count >= limit:
            raise ValueError(f"The RSS feed limit ({limit}) is reached. An admin can raise it in Settings.")
    with tx(conn):
        cur = conn.execute(
            "INSERT INTO sources (kind, name, url, language, region, owner_group, enabled, config_json,"
            " created_at, created_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (kind, clean["name"], clean["url"], clean["language"], clean["region"], clean["owner_group"],
             1 if clean["enabled"] else 0, dumps(clean["config"]), now_iso(), user["id"] if user else None),
        )
        sid = int(cur.lastrowid)
        audit.record(conn, stage="collection", action="source_added", user=user, target_type="source",
                     target_id=sid, details={"kind": kind, **{k: clean[k] for k in ("name", "url", "config")}})
    return get_source(conn, sid)  # type: ignore[return-value]


def update_source(conn: sqlite3.Connection, user: dict | None, source_id: int, data: dict) -> dict:
    existing = get_source(conn, source_id)
    if existing is None:
        raise LookupError("source not found")
    clean = _clean(data, existing["kind"], existing)
    with tx(conn):
        conn.execute(
            "UPDATE sources SET name = ?, url = ?, language = ?, region = ?, owner_group = ?, enabled = ?,"
            " config_json = ? WHERE id = ?",
            (clean["name"], clean["url"], clean["language"], clean["region"], clean["owner_group"],
             1 if clean["enabled"] else 0, dumps(clean["config"]), source_id),
        )
        changes = {k: {"old": existing.get(k), "new": clean[k]} for k in
                   ("name", "url", "language", "region", "owner_group", "enabled", "config")
                   if existing.get(k) != clean[k]}
        audit.record(conn, stage="collection", action="source_updated", user=user, target_type="source",
                     target_id=source_id, details=changes)
    return get_source(conn, source_id)  # type: ignore[return-value]


def delete_source(conn: sqlite3.Connection, user: dict | None, source_id: int) -> None:
    existing = get_source(conn, source_id)
    if existing is None:
        raise LookupError("source not found")
    if existing["kind"] in IMPORT_SOURCE_NAMES:
        raise ValueError("the import channels cannot be deleted")
    with tx(conn):
        conn.execute("DELETE FROM sources WHERE id = ?", (source_id,))
        audit.record(conn, stage="collection", action="source_deleted", user=user, target_type="source",
                     target_id=source_id, details={"name": existing["name"], "kind": existing["kind"]})


def import_source(conn: sqlite3.Connection, kind: str) -> dict:
    """The built-in channel used for manual imports of this kind (created on first use)."""
    if kind not in IMPORT_SOURCE_NAMES:
        raise ValueError(kind)
    row = one(conn, "SELECT id FROM sources WHERE kind = ? ORDER BY id LIMIT 1", (kind,))
    if row is None:
        with tx(conn):
            cur = conn.execute(
                "INSERT INTO sources (kind, name, enabled, config_json, created_at) VALUES (?, ?, 1, '{}', ?)",
                (kind, IMPORT_SOURCE_NAMES[kind], now_iso()),
            )
            return get_source(conn, int(cur.lastrowid))  # type: ignore[return-value]
    return get_source(conn, row["id"])  # type: ignore[return-value]


def save_fetch_state(conn: sqlite3.Connection, source_id: int, state: dict, status: str) -> None:
    source = get_source(conn, source_id)
    if source is None:
        return
    config = dict(source["config"])
    for key in STATE_KEYS:
        if state.get(key):
            config[key] = state[key]
    with tx(conn):
        conn.execute("UPDATE sources SET config_json = ?, last_run_at = ?, last_status = ? WHERE id = ?",
                     (dumps(config), now_iso(), status[:500], source_id))


def sources_for_profile(conn: sqlite3.Connection, profile: dict, only_ids: list[int] | None = None) -> list[dict]:
    """Enabled network sources (RSS and GDELT) that this profile collects from."""
    chosen = list_sources(conn)
    chosen = [s for s in chosen if s["kind"] in ("rss", "gdelt") and s["enabled"]]
    if only_ids:
        wanted = set(only_ids)
        return [s for s in chosen if s["id"] in wanted]
    prefs = profile["settings"].get("sources") or {}
    if not prefs.get("use_all", True):
        wanted = set(prefs.get("source_ids") or [])
        chosen = [s for s in chosen if s["id"] in wanted]
    return chosen
