"""RSS and Atom collector.

Stores headline, link and metadata only (plan, Stage 2: no body text). It sends
the feed's previous ETag and Last-Modified values, so an unchanged feed costs
almost nothing to check.
"""

from __future__ import annotations

import calendar
from datetime import datetime, timezone

import feedparser
import httpx

from ..languages import normalize_language
from ..text import clean_headline
from ..util import to_iso
from . import FetchResult

ACCEPT = "application/rss+xml, application/atom+xml, application/xml;q=0.9, text/xml;q=0.8, */*;q=0.5"


def _struct_to_iso(value) -> str | None:
    if not value:
        return None
    try:
        return to_iso(datetime.fromtimestamp(calendar.timegm(value), tz=timezone.utc))
    except (TypeError, ValueError, OverflowError):
        return None


def parse_feed(content: bytes | str, *, source_language: str | None = None,
               response_headers: dict | None = None) -> FetchResult:
    parsed = feedparser.parse(content, response_headers=response_headers or {})
    feed = parsed.get("feed", {}) or {}
    feed_lang = normalize_language(source_language) or normalize_language(feed.get("language"))
    outlet_name = clean_headline(feed.get("title")) or None
    result = FetchResult()
    for entry in parsed.get("entries", []):
        link = entry.get("link") or ""
        guid = entry.get("id") or ""
        if not link and guid.startswith(("http://", "https://")):
            link = guid
        title = clean_headline(entry.get("title"))
        if not link or not title:
            result.skipped += 1
            continue
        published = _struct_to_iso(entry.get("published_parsed") or entry.get("updated_parsed"))
        result.records.append({
            "url": link.strip(),
            "headline": title,
            "published_at": published,
            "time_source": "feed" if published else "fetch",
            "author": clean_headline(entry.get("author")) or None,
            "language": normalize_language(entry.get("language")) or feed_lang,
            "outlet_name": outlet_name,
            "guid": guid or None,
            "tags": [t.get("term") for t in entry.get("tags", []) if t.get("term")][:10],
        })
    if parsed.get("bozo") and not result.records:
        result.error = f"Could not read the feed: {parsed.get('bozo_exception')}"
    return result


def fetch_rss(source: dict, client: httpx.Client) -> FetchResult:
    config = source.get("config") or {}
    headers = {"Accept": ACCEPT}
    if config.get("etag"):
        headers["If-None-Match"] = config["etag"]
    if config.get("last_modified"):
        headers["If-Modified-Since"] = config["last_modified"]
    response = client.get(source["url"], headers=headers)
    state = {"etag": response.headers.get("etag") or config.get("etag"),
             "last_modified": response.headers.get("last-modified") or config.get("last_modified")}
    if response.status_code == 304:
        return FetchResult(not_modified=True, state=state)
    if response.status_code >= 400:
        return FetchResult(error=f"The feed answered with HTTP {response.status_code}", state={})
    result = parse_feed(response.content, source_language=source.get("language"),
                        response_headers={k.lower(): v for k, v in response.headers.items()})
    result.state = state
    return result
