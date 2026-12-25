"""The country each outlet comes from, by its own web address: a table made from Wikidata (CC0) by
packaging/make_countries.py. It holds what Wikidata records for the outlet itself (and five written by hand), never a guess from the language or
the end of the address. An outlet that is not in it is "unknown" until a person writes its country in Stage 1."""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path

SOURCE = "Wikidata"
FILE = Path(__file__).with_name("countries.json")


@lru_cache(maxsize=1)
def table() -> dict[str, str]:
    try:
        data = json.loads(FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return (data.get("added by hand") or {}) | {site: name for name, sites in (data.get("countries") or {}).items() for site in sites}


@lru_cache(maxsize=1)
def by_hand() -> tuple:
    try:
        return tuple(json.loads(FILE.read_text(encoding="utf-8")).get("added by hand") or ())
    except (OSError, ValueError):
        return ()


def source(domain: str | None) -> str:
    d = "." + str(domain or "").lower()
    return "Othello's own short list" if any(d.endswith("." + x) for x in by_hand()) else SOURCE


def of(domain: str | None) -> str | None:
    """edition.cnn.com is looked for as itself, then as cnn.com."""
    parts = str(domain or "").lower().removeprefix("www.").split(".")
    t = table()
    while len(parts) >= 2:
        got = t.get(".".join(parts))
        if got:
            return got
        parts = parts[1:]
    return None
