"""RSS and Atom collector.

Stores headline, link and metadata only (plan, Stage 2: no body text). It sends
the feed's previous ETag and Last-Modified values, so an unchanged feed costs
almost nothing to check.
"""

from __future__ import annotations

import calendar
import re
from html.parser import HTMLParser
from urllib.parse import urljoin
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


_XML_BAD_CHARS = re.compile(rb"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_BARE_AMP = re.compile(rb"&(?!#[0-9]+;|#x[0-9A-Fa-f]+;|[A-Za-z][A-Za-z0-9._-]*;)")


def looks_like_html(content: bytes, headers: dict | None = None) -> bool:
    """A web page (a consent page, a bot check, a home page) rather than a feed."""
    ctype = (headers or {}).get("content-type", "").lower()
    head = content[:4096].lstrip(b"\xef\xbb\xbf \t\r\n").lower()
    if head.startswith((b"<?xml", b"<rss", b"<feed", b"<rdf")):
        return False
    return "text/html" in ctype or head.startswith(b"<!doctype html") or b"<html" in head[:1024]


class _FeedLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): (v or "") for k, v in attrs}
        if tag == "link" and "alternate" in a.get("rel", "").lower() and \
                a.get("type", "").lower() in ("application/rss+xml", "application/atom+xml", "application/feed+json"):
            if a.get("href"):
                self.links.append(a["href"])


def discover_feeds(html: bytes, base_url: str) -> list[str]:
    """The feed addresses a web page advertises in its <link rel="alternate"> tags."""
    finder = _FeedLinks()
    try:
        finder.feed(html[:2_000_000].decode("utf-8", errors="replace"))
    except Exception:  # a broken page is only a hint
        pass
    out = []
    for href in finder.links:
        url = urljoin(base_url, href.strip())
        if url.startswith(("http://", "https://")) and url not in out and not url.endswith(".json"):
            out.append(url)
    return out


def clean_xml(content: bytes) -> bytes:
    """Remove characters XML forbids and escape stray ampersands, so a slightly broken feed still reads."""
    return _BARE_AMP.sub(b"&amp;", _XML_BAD_CHARS.sub(b"", content))


def read_feed(content: bytes, *, base_url: str, source_language: str | None, headers: dict) -> tuple[FetchResult, list[str]]:
    """Parse a feed; on failure explain why in plain words, and return any feed addresses found instead."""
    if looks_like_html(content, headers):
        found = discover_feeds(content, base_url)
        hint = (f" The page points to a feed at {found[0]}." if found else
                " Open the address in a browser and copy the address of the site's RSS feed instead.")
        return FetchResult(error="This address sent a web page, not a news feed (often a cookie or consent page, "
                                 "a bot check, or a feed that has moved)." + hint), found
    result = parse_feed(content, source_language=source_language, response_headers=headers)
    if result.error:
        retry = parse_feed(clean_xml(content), source_language=source_language, response_headers=headers)
        if retry.records:
            retry.notice = "The feed contained characters that are not allowed in XML; Othello removed them."
            return retry, []
        result.error = ("The feed is not valid XML, so no stories could be read from it. The site's feed may be "
                        f"broken; try again later or ask the site. (Technical detail: {result.error.split(': ', 1)[-1]})")
    return result, []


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
    headers_lc = {k.lower(): v for k, v in response.headers.items()}
    result, found = read_feed(response.content, base_url=str(response.url), source_language=source.get("language"),
                              headers=headers_lc)
    if result.error and found:
        # Follow the feed address the web page advertises (once), and say so.
        alt = client.get(found[0], headers={"Accept": ACCEPT})
        if alt.status_code < 400:
            alt_result, _ = read_feed(alt.content, base_url=str(alt.url), source_language=source.get("language"),
                                      headers={k.lower(): v for k, v in alt.headers.items()})
            if alt_result.records:
                alt_result.notice = (f"The address sent a web page; Othello used the feed it points to, {found[0]}. "
                                     "Change the source to that address to skip this step.")
                alt_result.state = {}
                return alt_result
    result.state = state if not result.error else {}
    return result
