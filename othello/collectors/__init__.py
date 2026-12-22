"""Stage 1 collectors. Each returns plain records; `othello.ingest` normalises and stores them.

A record is a dict with at least "url" and "headline". Optional keys:
published_at (ISO UTC), time_source, published_at_approx, author, language,
country, outlet_name, and for social posts platform, account_handle, caption,
transcript and account_is_public. Body text is never collected.
"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class FetchResult:
    records: list[dict] = field(default_factory=list)
    error: str | None = None
    not_modified: bool = False
    skipped: int = 0
    state: dict = field(default_factory=dict)
    notice: str | None = None  # something worth telling the person, though the fetch worked
