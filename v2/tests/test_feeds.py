"""Stage 1 finds a site's feed from the address a person typed (v2/stage1/feeds.py). No request leaves this computer."""

import gzip
import sqlite3
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from v2.common.sandbox import Sandbox, SandboxError
from v2.stage1 import feeds
from v2.stage1.feeds import FeedError, FeedFinder, is_public, known_feed, parse_sitemap, same_site

NEW = time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime())
NEW_ISO = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def rss(title="Storm floods harbour", when=NEW):
    return (f"<?xml version='1.0'?><rss version='2.0'><channel><title>News</title><item><title>{title}</title>"
            f"<link>https://www.site.example/1</link><pubDate>{when}</pubDate></item></channel></rss>")


def page(head="", body=""):
    return f"<!doctype html><html><head>{head}</head><body>{body}</body></html>"


def names(href):
    return page(f'<link rel="alternate" type="application/rss+xml" href="{href}">')


def sitemap(title="Council votes"):
    return ('<?xml version="1.0"?><urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" '
            'xmlns:news="http://www.google.com/schemas/sitemap-news/0.9"><url><loc>https://www.site.example/2</loc><news:news>'
            '<news:publication><news:name>Site</news:name><news:language>en</news:language></news:publication>'
            f'<news:publication_date>{NEW_ISO}</news:publication_date><news:title>{title}</news:title></news:news></url>'
            '<url><loc>https://www.site.example/no-headline</loc></url></urlset>')


@pytest.fixture
def web(tmp_path, monkeypatch):
    """A made-up web: address -> body, or (status, body), or ("->", address) for a site that forwards."""
    monkeypatch.setattr(feeds.socket, "getaddrinfo", lambda *a: (_ for _ in ()).throw(OSError("no look-ups in tests")))

    def make(typed, pages):
        sb, asked = Sandbox(tmp_path / "s1", [typed], "stage1"), []

        def fetch_from(url, headers=None, on_redirect=None, **kw):
            sb.check(url)
            asked.append(url)
            got = pages.get(url, (404, "none"))
            if isinstance(got, tuple) and got[0] == "->":
                on_redirect(got[1])
                return fetch_from(got[1], on_redirect=on_redirect)
            status, body = got if isinstance(got, tuple) else (200, got)
            body = body if isinstance(body, bytes) else body.encode()
            return status, {"content-type": "text/html" if b"<html" in body else "text/xml"}, body, url
        sb.fetch_from = fetch_from
        finder = FeedFinder(sb, pause=0)
        finder.asked, finder.box = asked, sb
        return finder
    return make


def test_a_feed_the_page_names_on_another_host_is_read(web):
    """The report of 24 December 2026: foxnews.com names a feed on moxie.foxnews.com, which the sandbox refused."""
    f = web("https://www.site.example/", {"https://www.site.example/": names("https://moxie.site.example/latest.xml"),
                                          "https://moxie.site.example/latest.xml": rss()})
    got = f.find("https://www.site.example/")
    assert (got.url, got.how) == ("https://moxie.site.example/latest.xml", "named by the page")
    assert got.records[0]["headline"] == "Storm floods harbour" and f.box.allowed(got.url)
    assert not f.box.allowed("https://elsewhere.example/")


@pytest.mark.parametrize("bad", ["http://127.0.0.1:42072/v1/status", "http://localhost/feed", "http://192.168.1.1/feed", "http://[::1]/f",
                                 "http://169.254.169.254/latest", "http://printer.local/rss", "https://site.example:8443/rss"])
def test_a_page_cannot_point_stage_1_at_this_computer_or_its_network(web, bad):
    f = web("https://www.site.example/", {"https://www.site.example/": names(bad), bad: rss()})
    f.box.allow_host("127.0.0.1:42072")          # Clavis's own address is on the list, and is still not the page's to use
    with pytest.raises(FeedError):
        f.find("https://www.site.example/")
    assert bad not in f.asked and not is_public(bad)
    g = web("https://www.site.example/", {"https://www.site.example/": ("->", bad), bad: rss()})
    with pytest.raises(SandboxError, match="not a public web address"):
        g.find("https://www.site.example/")


def test_a_name_that_leads_to_this_computer_is_not_public(monkeypatch):
    monkeypatch.setattr(feeds.socket, "getaddrinfo", lambda *a: [(2, 1, 6, "", ("10.0.0.5", 0))])
    assert not is_public("https://looks-fine.example/rss")
    monkeypatch.setattr(feeds.socket, "getaddrinfo", lambda *a: [(2, 1, 6, "", ("151.101.0.81", 0))])
    assert is_public("https://looks-fine.example/rss")


@pytest.mark.parametrize("status", [401, 402, 403, 451, 429])
def test_a_site_that_refuses_is_asked_nothing_more(web, status):
    f = web("https://www.site.example/", {"https://www.site.example/": (status, names("/rss")), "https://www.site.example/rss": rss()})
    with pytest.raises(FeedError, match="fewer requests" if status == 429 else "refuses automated readers"):
        f.find("https://www.site.example/")
    assert f.asked == ["https://www.site.example/"]


def test_a_refusal_part_way_ends_the_search(web):
    f = web("https://www.site.example/", {"https://www.site.example/": page(), "https://www.site.example/rss": (403, "no"),
                                          "https://www.site.example/feed": rss()})
    with pytest.raises(FeedError):
        f.find("https://www.site.example/")
    assert f.asked[-1] == "https://www.site.example/rss"


def test_an_outlets_public_feed_is_used_when_its_pages_refuse(web):
    nyt = "https://rss.nytimes.com/services/xml/rss/nyt/HomePage.xml"
    f = web("https://www.nytimes.com", {"https://www.nytimes.com": (403, "no"), nyt: rss()})
    assert f.find("https://www.nytimes.com").url == nyt
    assert f.asked == ["https://www.nytimes.com", nyt]


def test_links_usual_addresses_and_a_page_of_feeds(web):
    home = "https://www.site.example/"
    linked = web(home, {home: page(body='<a href="/our-rss/">RSS</a>'), home + "our-rss/": page(body='<a href="/rss/top.xml">Top</a>'),
                        home + "rss/top.xml": rss()})
    assert linked.find(home).url == home + "rss/top.xml"
    usual = web(home + "news", {home + "news": page(), home + "news/rss.xml": ("->", "https://feeds.other.example/n.xml"),
                                "https://feeds.other.example/n.xml": rss()})
    assert usual.find(home + "news").url == "https://feeds.other.example/n.xml"
    barred = web(home, {home: page(), home + "robots.txt": "User-agent: *\nDisallow: /rss", home + "rss": rss()})
    with pytest.raises(FeedError, match="found no news feed"):
        barred.find(home)
    assert home + "rss" not in barred.asked        # robots.txt is followed for any address Othello guesses


def test_a_news_sitemap_is_the_last_resort(web):
    home, sm = "https://www.site.example/", "https://www.site.example/news-map.xml.gz"
    f = web(home, {home: page(), home + "robots.txt": f"Sitemap: https://www.site.example/all.xml\nSitemap: {sm}", sm: gzip.compress(sitemap().encode())})
    got = f.find(home)
    assert got.url == sm and [r["headline"] for r in got.records] == ["Council votes"]
    assert got.records[0]["published_at"] == NEW_ISO and got.records[0]["language"] == "en"
    assert f.read(home, sm, got.how).records == got.records          # read again next time, with no new search
    assert parse_sitemap(b'<!DOCTYPE x [<!ENTITY a "b">]><urlset/>') == ([], [])


def test_an_abandoned_feed_gives_way_to_a_newer_one_but_a_quiet_site_still_works(web):
    old = rss(when="Tue, 09 Apr 2024 15:25:18 GMT")
    home = "https://www.site.example/old.xml"
    f = web(home, {home: old, "https://www.site.example/rss": rss("Today")})
    assert f.find(home).records[0]["headline"] == "Today"
    quiet = web(home, {home: old}).find(home)
    assert quiet.records and "no new story for over 30 days" in quiet.how


def test_a_feed_that_moved_is_looked_for_on_the_front_page(web):
    f = web("https://www.site.example/feeds/old.xml", {"https://www.site.example/": names("/new.xml"), "https://www.site.example/new.xml": rss()})
    assert f.find("https://www.site.example/feeds/old.xml").url == "https://www.site.example/new.xml"
    again = f.read("https://www.site.example/feeds/old.xml", "https://www.site.example/gone.xml", "named by the page")
    assert again.url == "https://www.site.example/new.xml"           # a feed found earlier that stopped working is looked for again


def test_names():
    assert known_feed("https://edition.bbc.com/x") and not known_feed("https://notbbc.com/") and not known_feed("https://bbc.com.evil.example/")
    assert same_site("https://rss.example.com", "https://www.example.com") and not same_site("https://b.co.uk", "https://www.a.co.uk")


def test_the_sandbox_holds_every_address_a_site_forwards_to(tmp_path):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            self.send_response(302 if self.path == "/go" else 200)
            if self.path == "/go":
                self.send_header("Location", f"http://localhost:{self.server.server_address[1]}/there")
            self.end_headers()
            self.wfile.write(b"there" if self.path != "/go" else b"")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    try:
        sb = Sandbox(tmp_path / "s", [base])
        with pytest.raises(SandboxError):
            sb.fetch(base + "/go")
        status, _h, body, final = sb.fetch_from(base + "/go", on_redirect=sb.allow_host)
        assert (status, body) == (200, b"there") and final.startswith("http://localhost:")
    finally:
        srv.shutdown()


def test_an_older_database_gains_the_new_columns(tmp_path):
    from v2.stage1.store import Store
    c = sqlite3.connect(tmp_path / "old.sqlite3")
    c.execute("CREATE TABLE sources (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, url TEXT, query TEXT, "
              "enabled INTEGER NOT NULL DEFAULT 1, last_status TEXT, last_run TEXT)")
    c.execute("INSERT INTO sources (kind, name, url) VALUES ('rss', 'Fox', 'https://www.foxnews.com')")
    c.commit()
    c.close()
    for _ in range(2):
        row = Store(tmp_path / "old.sqlite3").one("SELECT * FROM sources")
    assert row["name"] == "Fox" and row["feed_url"] is None
