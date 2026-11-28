"""GDELT DOC 2.0 collector (article list mode).

Query syntax follows the GDELT DOC 2.0 documentation: free text keywords plus
operators such as `sourcecountry:france` (country name without spaces, or a
2-letter FIPS code) and `sourcelang:spanish`. Up to 250 records per request.
GDELT asks clients to send at most one request every 5 seconds, so requests
are spaced and a "please limit requests" reply is retried after a pause.

Answer M4: GDELT gives the time it first saw an article (the "seen date"), not
always the publication date. Othello uses the seen date as the publication
time and flags it as approximate.
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from typing import Callable

import httpx

from ..languages import normalize_language
from ..text import clean_headline
from ..util import parse_iso, to_iso
from . import FetchResult

API_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
MIN_INTERVAL_SECONDS = 5.5
MAX_RECORDS = 250
RATE_LIMIT_MARKER = "please limit requests"

_lock = threading.Lock()
_last_request_at = 0.0


def build_query(config: dict) -> str:
    parts = []
    keywords = str(config.get("keywords") or "").strip()
    if keywords:
        parts.append(keywords)
    country = str(config.get("country") or "").strip().lower().replace(" ", "")
    if country:
        parts.append(f"sourcecountry:{country}")
    language = str(config.get("language") or "").strip().lower().replace(" ", "")
    if language:
        parts.append(f"sourcelang:{language}")
    domain = str(config.get("domain") or "").strip().lower()
    if domain:
        parts.append(f"domain:{domain}")
    return " ".join(parts)


def build_params(config: dict) -> dict:
    query = build_query(config)
    if not query:
        raise ValueError("A GDELT source needs keywords, a country, a language or a domain.")
    try:
        max_records = int(config.get("max_records") or 75)
    except (TypeError, ValueError):
        max_records = 75
    return {
        "query": query,
        "mode": "ArtList",
        "format": "json",
        "maxrecords": str(max(1, min(MAX_RECORDS, max_records))),
        "timespan": str(config.get("timespan") or "1d").strip(),
        "sort": "DateDesc",
    }


def parse_seendate(value: str | None) -> str | None:
    """GDELT seen dates look like 20261128T143000Z. ISO strings are accepted too."""
    if not value:
        return None
    text = value.strip()
    try:
        return to_iso(datetime.strptime(text, "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc))
    except ValueError:
        return to_iso(parse_iso(text))


def parse_articles(data: dict) -> FetchResult:
    result = FetchResult()
    for art in (data or {}).get("articles", []) or []:
        url = (art.get("url") or "").strip()
        title = clean_headline(art.get("title"))
        if not url or not title:
            result.skipped += 1
            continue
        result.records.append({
            "url": url,
            "headline": title,
            "published_at": parse_seendate(art.get("seendate")),
            "published_at_approx": True,
            "time_source": "gdelt_seen",
            "language": normalize_language(art.get("language")),
            "country": (art.get("sourcecountry") or "").strip() or None,
            "outlet_name": (art.get("domain") or "").strip() or None,
        })
    return result


def _wait_turn(sleep: Callable[[float], None], clock: Callable[[], float]) -> None:
    global _last_request_at
    with _lock:
        delay = MIN_INTERVAL_SECONDS - (clock() - _last_request_at)
        if delay > 0:
            sleep(delay)
        _last_request_at = clock()


def fetch_gdelt(source: dict, client: httpx.Client, *, sleep: Callable[[float], None] = time.sleep,
                clock: Callable[[], float] = time.monotonic, max_attempts: int = 3) -> FetchResult:
    try:
        params = build_params(source.get("config") or {})
    except ValueError as exc:
        return FetchResult(error=str(exc))
    last_error = "GDELT did not answer"
    for attempt in range(max_attempts):
        _wait_turn(sleep, clock)
        response = client.get(API_URL, params=params)
        body = response.text.strip()
        if response.status_code == 429 or body.lower().startswith(RATE_LIMIT_MARKER):
            last_error = "GDELT asked Othello to slow down (one request every 5 seconds)."
            sleep(6.0 * (attempt + 1))
            continue
        if response.status_code >= 400:
            return FetchResult(error=f"GDELT answered with HTTP {response.status_code}: {body[:200]}")
        if not body or body in ("{}", "[]"):
            return FetchResult()
        try:
            data = response.json()
        except ValueError:
            return FetchResult(error=f"GDELT sent a reply Othello could not read: {body[:200]}")
        return parse_articles(data if isinstance(data, dict) else {})
    return FetchResult(error=last_error)
