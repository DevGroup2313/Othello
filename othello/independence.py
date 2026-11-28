"""Independence rules for verification labels (plan item M3).

Answer M3: reports count as one source when they come from outlets in the
same owner group, or when one is a near-duplicate copy of another (for example
wire copy reprinted by many sites). Each outlet's owner group is set on the
Sources page. A label is only ever a suggestion: the person reviewing the
story chooses the final label.
"""

from __future__ import annotations

import sqlite3

from .db import all_rows

LABELS = {
    "two_plus_independent": "≥2 independent sources",
    "single_source": "single source",
    "social_unconfirmed": "social claim unconfirmed",
    "conflicting": "conflicting accounts",
}


def _root(item_id: int, duplicate_of: dict[int, int | None]) -> int:
    seen = set()
    current = item_id
    while duplicate_of.get(current) and current not in seen and len(seen) < 20:
        seen.add(current)
        current = duplicate_of[current]  # type: ignore[assignment]
    return current


def source_groups(conn: sqlite3.Connection, event_id: int) -> dict:
    """Group the event's articles into independent sources.

    Accepted articles are used; if none are accepted yet, unreviewed candidates
    are used and the result says so.
    """
    rows = all_rows(conn, "SELECT i.id, i.duplicate_of, ei.status FROM event_items ei JOIN items i ON i.id = ei.item_id"
                          " WHERE ei.event_id = ? AND i.kind = 'article' AND ei.status IN ('accepted', 'candidate')",
                    (event_id,))
    accepted = [r for r in rows if r["status"] == "accepted"]
    used = accepted or rows
    duplicate_of = {r["id"]: r["duplicate_of"] for r in rows}
    roots = {r["id"]: _root(r["id"], duplicate_of) for r in used}
    missing = [root for root in roots.values() if root not in duplicate_of]
    if missing:
        marks = ",".join("?" * len(missing))
        for r in all_rows(conn, f"SELECT id, duplicate_of FROM items WHERE id IN ({marks})", tuple(missing)):
            duplicate_of[r["id"]] = r["duplicate_of"]
        roots = {item: _root(item, duplicate_of) for item in roots}
    outlet_info: dict[int, dict] = {}
    root_ids = sorted(set(roots.values()))
    if root_ids:
        marks = ",".join("?" * len(root_ids))
        for r in all_rows(conn, f"SELECT i.id, o.domain, o.name, o.owner_group FROM items i"
                                f" LEFT JOIN outlets o ON o.id = i.outlet_id WHERE i.id IN ({marks})", tuple(root_ids)):
            outlet_info[r["id"]] = r
    groups: dict[str, dict] = {}
    for item_id, root in roots.items():
        info = outlet_info.get(root, {})
        owner = (info.get("owner_group") or "").strip()
        if owner:
            key, label = "owner:" + owner.casefold(), owner
        elif info.get("domain"):
            key, label = "domain:" + info["domain"], info.get("name") or info["domain"]
        else:
            key, label = f"item:{root}", f"item {root}"
        group = groups.setdefault(key, {"key": key, "label": label, "item_ids": []})
        group["item_ids"].append(item_id)
    ordered = sorted(groups.values(), key=lambda g: (-len(g["item_ids"]), g["label"]))
    return {"count": len(ordered), "groups": ordered, "reviewed_only": bool(accepted), "articles": len(used)}


def suggest_label(conn: sqlite3.Connection, event_id: int, item_kind: str) -> tuple[str, str]:
    if item_kind == "social":
        return "social_unconfirmed", "A social media post. Not confirmed by an independent news report."
    if item_kind == "document":
        return "single_source", "A file a person added. On its own it counts as one source."
    groups = source_groups(conn, event_id)
    note = "" if groups["reviewed_only"] else " (based on matches nobody has reviewed yet)"
    if groups["count"] >= 2:
        names = ", ".join(g["label"] for g in groups["groups"][:5])
        return "two_plus_independent", f"{groups['count']} independent sources report this event: {names}{note}."
    return "single_source", ("Only one independent source after counting copies and outlets with the same owner "
                             f"as one{note}.")
