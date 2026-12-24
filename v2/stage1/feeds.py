"""Find what a news site publishes for programs to read, starting from the address a person typed.

People usually type a site's address (https://www.foxnews.com), not its feed's. This module looks, in this order, for:
1. a feed at the address itself;
2. a feed the page names (<link rel="alternate">), often kept on another host (moxie.foxnews.com, feeds.bbci.co.uk);
3. the outlet's own public feed, from the short list below, each one read and checked on 24 December 2026;
4. a feed the page links to, or one linked from the site's own page of feeds;
5. a feed at one of the usual addresses (/rss, /feed ...);
6. the site's news sitemap, the list of recent headlines its robots.txt gives to search engines.

A site that refuses automated readers (HTTP 401, 402, 403, 451) or asks for fewer requests (429) is left alone: nothing
more is asked of it, and no other name, address or trick is tried. Only a feed the outlet publishes elsewhere for
everyone is used. Steps 4 to 6 follow robots.txt.
"""

from __future__ import annotations

import gzip
import io
import ipaddress
import re
import socket
import time
import urllib.parse
import urllib.robotparser
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser

from ..common.sandbox import Sandbox, SandboxError

HEADERS = {"User-Agent": "Othello/2 (news research)", "Accept": "application/rss+xml, application/xml, */*"}
REFUSED = (401, 402, 403, 451)
STALE_DAYS = 30          # a feed whose newest story is older than this has been abandoned (CNN's old feed stops in 2024)
MAX_SITEMAP = 20_000_000
USUAL = ("/rss", "/rss.xml", "/feed")

# Outlets whose pages name no feed, or refuse programs, but which publish a feed for everyone at another address.
KNOWN = {
    "bbc.com": "https://feeds.bbci.co.uk/news/rss.xml",
    "bbc.co.uk": "https://feeds.bbci.co.uk/news/rss.xml",
    "foxnews.com": "https://moxie.foxnews.com/google-publisher/latest.xml",
    "nytimes.com": "https://rss.nytimes.com/services/xml/rss/nyt/HomePage.xml",
    "news.sky.com": "https://feeds.skynews.com/feeds/rss/home.xml",
    "skynews.com": "https://feeds.skynews.com/feeds/rss/home.xml",
    "politico.com": "https://rss.politico.com/politics-news.xml",
    "telegraph.co.uk": "https://www.telegraph.co.uk/rss.xml",
    "dw.com": "https://rss.dw.com/rdf/rss-en-all",
    "abcnews.go.com": "https://abcnews.go.com/abcnews/topstories",
    "abcnews.com": "https://abcnews.go.com/abcnews/topstories",
    "abc.net.au": "https://www.abc.net.au/news/feed/51120/rss.xml",
    "cbc.ca": "https://www.cbc.ca/webfeed/rss/rss-topstories",
    "nbcnews.com": "https://feeds.nbcnews.com/nbcnews/public/news",
    "npr.org": "https://feeds.npr.org/1001/rss.xml",
    "timesofindia.indiatimes.com": "https://timesofindia.indiatimes.com/rssfeedstopstories.cms",
}


class FeedError(RuntimeError):
    """Why nothing could be read, in words for the person who added the source."""


class _Refused(Exception):
    def __init__(self, status: int):
        super().__init__(f"HTTP {status}")
        self.status = status


@dataclass
class Found:
    url: str                       # what is read from now on
    how: str                       # how it was found, for the page and the record
    records: list[dict] = field(default_factory=list)


def _host(url: str) -> str:
    try:
        return (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def _bare(host: str) -> str:
    return host[4:] if host.startswith("www.") else host


def same_site(a: str, b: str) -> bool:
    """The same host, or one under the same name (rss.example.com and www.example.com). When the last two parts may be
    a shared ending (co.uk, net.au), only the same host counts."""
    x, y = _bare(_host(a)), _bare(_host(b))
    end = y.split(".")[-2:]
    return x == y or (len(end) == 2 and len(end[0]) > 3 and (x == ".".join(end) or x.endswith("." + ".".join(end))))


def known_feed(url: str) -> str | None:
    """The outlet's feed from the list, for its address or a name under it (edition.x.com), never for a lookalike."""
    parts = _host(url).split(".")
    return next((KNOWN[name] for i in range(len(parts) - 1) if (name := ".".join(parts[i:])) in KNOWN), None)


def is_public(url: str) -> bool:
    """A web page may name any address as its feed: never one on this computer or its local network."""
    try:
        u = urllib.parse.urlsplit(url)
        port = u.port
    except ValueError:
        return False
    host = (u.hostname or "").lower().rstrip(".")
    if u.scheme not in ("http", "https") or port not in (None, 80, 443) or u.username or "." not in host and ":" not in host \
            or host.endswith((".local", ".localhost", ".internal", ".lan", ".home.arpa")):
        return False
    try:
        return ipaddress.ip_address(host).is_global
    except ValueError:
        pass
    try:
        found = {a[4][0].split("%")[0] for a in socket.getaddrinfo(host, None)}
    except OSError:
        return True        # not known here (a computer behind a web proxy may not look names up); the request will tell
    return all(ipaddress.ip_address(a).is_global for a in found)


class _Links(HTMLParser):
    """Links on a page whose address looks like a feed, or a page of feeds."""
    LOOKS = re.compile(r"(?:^|[/._-])(?:rss|feeds?|atom)(?:[/._?-]|$)|rssfeed", re.I)

    def __init__(self):
        super().__init__()
        self.links: list[str] = []

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            href = (dict(attrs).get("href") or "").strip()
            if href and self.LOOKS.search(urllib.parse.urlsplit(href).path if "//" in href[:8] else href):
                self.links.append(href)


def _unpack(body: bytes) -> bytes:
    if body[:2] != b"\x1f\x8b":
        return body
    with gzip.GzipFile(fileobj=io.BytesIO(body)) as g:   # read in a bounded way: a small file can unpack to gigabytes
        out = g.read(MAX_SITEMAP + 1)
    if len(out) > MAX_SITEMAP:
        raise ValueError("too large")
    return out


def _time(value) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        return (t if t.tzinfo else t.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    except ValueError:
        return None


def parse_sitemap(body: bytes) -> tuple[list[dict], list[str]]:
    """(headlines, sitemaps it points to). Only entries that carry a news headline count."""
    body = _unpack(body)
    head = body[:4096].lower()
    if b"<!doctype" in head or b"<!entity" in head or b"<html" in head:   # a sitemap needs none of these; none is expanded
        return [], []
    root = ET.fromstring(body)

    def name(el):
        return el.tag.rsplit("}", 1)[-1] if isinstance(el.tag, str) else ""

    if name(root) == "sitemapindex":
        kids = [({name(c): (c.text or "").strip() for c in sm}) for sm in root]
        kids = [k for k in kids if k.get("loc")]
        kids = [k for k in kids if "news" in k["loc"].lower()] or kids
        return [], [k["loc"] for k in sorted(kids, key=lambda k: k.get("lastmod", ""), reverse=True)]
    rows = []
    for item in root:
        loc = next(((c.text or "").strip() for c in item if name(c) == "loc"), "")
        news = next((c for c in item if name(c) == "news"), None)
        if news is None or not loc.startswith(("http://", "https://")):
            continue
        got = {name(c): " ".join((c.text or "").split()) for c in news.iter()}
        when = _time(got.get("publication_date"))
        if got.get("title"):
            rows.append({"url": loc, "headline": got["title"], "published_at": when.strftime("%Y-%m-%dT%H:%M:%SZ") if when else None,
                         "time_source": "feed" if when else "fetch", "language": got.get("language") or None})
    rows.sort(key=lambda r: r["published_at"] or "", reverse=True)
    return rows[:100], []


class FeedFinder:
    def __init__(self, sb: Sandbox, pause: float = 1.0):
        self.sb, self.pause = sb, pause
        self._last: dict[str, float] = {}
        self._is_public: dict[str, bool] = {}
        self._robots: dict[str, urllib.robotparser.RobotFileParser] = {}

    # -------------------------------------------------- requests

    def _open_to(self, url: str, start: str) -> None:
        """Let Stage 1 contact an address that the site the person added names or forwards to."""
        if _host(url) != _host(start) and not self._public(url):   # checked first: Clavis's own address is on the list
            raise SandboxError(f"the site points to {_host(url) or 'an address'}, which is not a public web address")
        self.sb.allow_host(url)

    def _public(self, url: str) -> bool:
        key = urllib.parse.urlsplit(url).netloc
        if key not in self._is_public:
            self._is_public[key] = is_public(url)
        return self._is_public[key]

    def _get(self, url: str, start: str) -> tuple[int, dict, bytes, str]:
        self._open_to(url, start)
        wait = self._last.get(_host(url), 0) + self.pause - time.monotonic()
        if wait > 0:
            time.sleep(wait)
        try:
            return self.sb.fetch_from(url, headers=HEADERS, on_redirect=lambda to: self._open_to(to, start))
        finally:
            self._last[_host(url)] = time.monotonic()

    def _allowed_by_robots(self, url: str, start: str) -> bool:
        return self._robots_of(url, start).can_fetch("Othello", url)

    def _robots_of(self, url: str, start: str) -> urllib.robotparser.RobotFileParser:
        u = urllib.parse.urlsplit(url)
        root = f"{u.scheme}://{u.netloc}"
        if root not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            status, _h, body, _f = self._get(root + "/robots.txt", start)
            if status in REFUSED or status == 429 or status >= 500:
                rp.parse(["User-agent: *", "Disallow: /"])
            else:
                rp.parse(body[:500_000].decode("utf-8", "replace").splitlines() if status < 400 else [])
            self._robots[root] = rp
        return self._robots[root]

    # -------------------------------------------------- reading one address

    def _try(self, url: str, start: str) -> tuple[list[dict], bytes, str, dict]:
        """(stories, body, final address, headers). Raises _Refused when the site says no."""
        status, headers, body, final = self._get(url, start)
        if status in REFUSED or status == 429:
            raise _Refused(status)
        if status >= 400:
            return [], b"", final, {"status": str(status)}
        from othello.collectors.rss import read_feed
        try:
            body = _unpack(body)
        except (OSError, EOFError, ValueError):
            return [], b"", final, headers
        result, _ = read_feed(body, base_url=final, source_language=None, headers=headers)
        if not result.records and body[:200].lstrip(b"\xef\xbb\xbf \r\n\t").lower().startswith((b"<?xml", b"<urlset")):
            try:                            # a person may give a news sitemap's own address
                return parse_sitemap(body)[0], body, final, headers
            except (ET.ParseError, ValueError):
                pass
        if not result.records and result.error:
            headers = {**headers, "why": result.error}
        return result.records, body, final, headers

    @staticmethod
    def _fresh(records: list[dict]) -> bool:
        times = [t for t in (_time(r["published_at"]) for r in records if r.get("published_at")) if t]
        return bool(records) and (not times or max(times) > datetime.now(timezone.utc) - timedelta(days=STALE_DAYS))

    def read(self, url: str, feed_url: str | None = None, how: str | None = None) -> Found:
        """The latest stories for a source: from the feed found last time, or by looking again if that one stopped working."""
        if feed_url and feed_url != url:
            try:
                records, *_ = self._try(feed_url, url)
                if self._fresh(records):
                    return Found(feed_url, how or "found earlier", records)
            except (_Refused, OSError):
                pass
        return self.find(url)

    def find(self, url: str) -> Found:
        from othello.collectors.rss import discover_feeds
        host = _host(url)
        old: list[Found] = []                         # feeds that read well but have had no new story for a long time
        tried: dict[str, tuple[bytes, str]] = {}      # each address is asked once: its page, and where it ended

        def attempt(candidate: str, how: str) -> Found | None:
            if candidate in tried:
                return None
            tried[candidate] = (b"", candidate)
            try:
                records, got, final, _h = self._try(candidate, url)
                tried[candidate] = (got, final)
            except (OSError, ValueError):   # one candidate that cannot be reached is not the end of the search
                return None
            if self._fresh(records):
                return Found(final, how, records)
            if records:
                old.append(Found(final, how, records))
            return None

        # 1. the address itself
        refused = None
        body, page, headers = b"", url, {}
        tried[url] = (b"", url)
        try:
            records, body, page, headers = self._try(url, url)
            if records and self._fresh(records):
                return Found(url, "the address itself", records)
            if records:
                old.append(Found(url, "the address itself", records))
            if headers.get("status") in ("404", "410") and urllib.parse.urlsplit(url).path not in ("", "/"):
                root = urllib.parse.urljoin(url, "/")      # a feed that has moved: ask the site's front page
                tried[root] = (b"", root)
                records, body, page, headers = self._try(root, url)
            if headers.get("status"):
                if int(headers["status"]) >= 500:
                    raise FeedError(f"{host} answered with an error of its own (HTTP {headers['status']}). Try again later.")
        except _Refused as e:
            refused = e
        except SandboxError:
            raise
        except OSError as e:
            raise FeedError(f"Othello could not reach {host} ({getattr(e, 'reason', None) or e}). Check the address and the "
                            "internet connection.")

        def step(work) -> Found | None:
            """One part of the search. If an address refuses, that part ends."""
            nonlocal refused
            try:
                return work()
            except _Refused as e:
                refused = refused or e
                return None
            except OSError:
                return None

        # 2. feeds the page names
        if body:
            for link in discover_feeds(body, page)[:4]:
                if found := step(lambda: attempt(link, "named by the page")):
                    return found
        # 3. the outlet's own public feed
        if known := known_feed(url):
            if found := step(lambda: attempt(known, "the outlet's public feed")):
                return found
        # A site that refuses is asked nothing more.
        if refused:
            if refused.status == 429:
                raise FeedError(f"{host} asked for fewer requests (HTTP 429). Try again later.")
            raise FeedError(f"{host} refuses automated readers (HTTP {refused.status}), and Othello does not work around that. "
                            "If the site lists a public RSS address, add that address instead. You can also add its articles "
                            "yourself, by link and headline, under Headlines.")

        for work in (lambda: self._linked(body, page, url, attempt, tried), lambda: self._usual(page, url, attempt),
                     lambda: self._sitemap(page, url)):
            if found := step(work):
                return found
            if refused:
                break
        if old:      # nothing newer anywhere: a quiet site's feed is still its feed
            return Found(old[0].url, f"{old[0].how}; no new story for over {STALE_DAYS} days", old[0].records)
        if headers.get("why") and not headers["why"].startswith("This address sent a web page"):
            raise FeedError(headers["why"])
        raise FeedError("This address is a web page, and Othello found no news feed for it. It looked for a feed the page names or "
                        "links to, the usual feed addresses, and a news sitemap. If the site has an RSS page, copy a feed's "
                        "address from there. You can also add its articles yourself, by link and headline, under Headlines.")

    # 4.
    def _linked(self, body: bytes, page: str, start: str, attempt, tried: dict) -> Found | None:
        def links(html: bytes, base: str) -> list[str]:
            finder = _Links()
            finder.feed(html[:3_000_000].decode("utf-8", "replace"))
            out = []
            for href in finder.links:
                try:
                    to = urllib.parse.urljoin(base, href).split("#")[0]
                except ValueError:
                    continue
                if to.startswith(("http://", "https://")) and to not in out and to not in tried and same_site(to, start):
                    out.append(to)
            return out
        for to in links(body, page)[:2]:
            if not self._allowed_by_robots(to, start):
                continue
            if found := attempt(to, "linked from the page"):
                return found
            inner, final = tried[to]     # a page that lists the site's feeds: its first is usually top stories
            for feed in links(inner, final)[:3]:
                if self._allowed_by_robots(feed, start):
                    if found := attempt(feed, "linked from the site's page of feeds"):
                        return found
        return None

    # 5.
    def _usual(self, page: str, start: str, attempt) -> Found | None:
        path = urllib.parse.urlsplit(page).path.rstrip("/")
        for p in ([path + "/rss.xml"] if path and "." not in path else []) + list(USUAL):
            to = urllib.parse.urljoin(page, p)
            if self._allowed_by_robots(to, start):
                if found := attempt(to, "at the site's usual feed address"):
                    return found
        return None

    # 6.
    def _sitemap(self, page: str, start: str) -> Found | None:
        maps = [m for m in (self._robots_of(page, start).site_maps() or [])
                if "news" in urllib.parse.urlsplit(m).path.lower()][:3]
        for m in maps:
            if not self._allowed_by_robots(m, start):
                continue
            try:
                status, _h, body, final = self._get(m, start)
                if status in REFUSED or status == 429:
                    raise _Refused(status)
                rows, kids = parse_sitemap(body) if status < 400 else ([], [])
                for kid in kids[:2]:
                    if rows or not self._allowed_by_robots(kid, start):
                        break
                    status, _h, body, final = self._get(kid, start)
                    rows = parse_sitemap(body)[0] if status < 400 else []
            except (OSError, EOFError, ValueError, ET.ParseError):
                continue
            if self._fresh(rows):
                return Found(final, "the site's news sitemap", rows)
        return None
