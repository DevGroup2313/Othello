"""Small shared helpers: UTC time handling, JSON and row conversion."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import Any

ISO_FMT = "%Y-%m-%dT%H:%M:%SZ"


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


def to_iso(dt: datetime | None) -> str | None:
    """Format a datetime as a UTC ISO 8601 string. Naive values are treated as UTC."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime(ISO_FMT)


def now_iso() -> str:
    return to_iso(utcnow())  # type: ignore[return-value]


def parse_iso(value: str | None) -> datetime | None:
    """Parse an ISO 8601 string into an aware UTC datetime, or return None."""
    if not value:
        return None
    text = value.strip()
    if text.endswith("Z") or text.endswith("z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def parse_any_datetime(value: Any) -> datetime | None:
    """Parse the date formats people put in CSV files and feeds.

    Accepts ISO 8601 (with or without offset), "YYYY-MM-DD HH:MM", plain dates,
    RFC 2822 (email style) dates and Unix timestamps in seconds or milliseconds.
    Values without a time zone are treated as UTC.
    """
    if value is None:
        return None
    if isinstance(value, datetime):
        return value if value.tzinfo else value.replace(tzinfo=timezone.utc)
    if isinstance(value, (int, float)):
        seconds = float(value)
        if seconds > 1e11:  # milliseconds
            seconds /= 1000.0
        try:
            return datetime.fromtimestamp(seconds, tz=timezone.utc)
        except (OverflowError, OSError, ValueError):
            return None
    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        return parse_any_datetime(int(text))
    dt = parse_iso(text)
    if dt is None:
        dt = parse_iso(text.replace(" ", "T", 1))
    if dt is None:
        for fmt in ("%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M", "%d/%m/%Y %H:%M", "%Y/%m/%d", "%d/%m/%Y"):
            try:
                dt = datetime.strptime(text, fmt).replace(tzinfo=timezone.utc)
                break
            except ValueError:
                continue
    if dt is None:
        try:
            dt = parsedate_to_datetime(text)
        except (TypeError, ValueError, IndexError):
            dt = None
        if dt is not None and dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc) if dt else None


def hours_between(a: str | None, b: str | None) -> float | None:
    da, db_ = parse_iso(a), parse_iso(b)
    if da is None or db_ is None:
        return None
    return abs((da - db_).total_seconds()) / 3600.0


def dumps(obj: Any) -> str:
    """Compact, stable JSON (sorted keys) that keeps non-ASCII text readable."""
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), sort_keys=True, default=str)


def loads(text: str | None, default: Any = None) -> Any:
    if text is None or text == "":
        return default
    try:
        return json.loads(text)
    except (TypeError, ValueError):
        return default


def row_to_dict(row: sqlite3.Row | None) -> dict | None:
    return dict(row) if row is not None else None


def rows_to_dicts(rows: list[sqlite3.Row]) -> list[dict]:
    return [dict(r) for r in rows]


def clamp(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))
