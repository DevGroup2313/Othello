"""Stage 1's own database, in its own folder. Articles' full text is never stored: only headlines, links,
page details, the claims a model (or a person) listed, and short quotes, so reporters' work stays theirs."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import unicodedata
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import countries

SCHEMA = """
CREATE TABLE IF NOT EXISTS sources (id INTEGER PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, url TEXT,
  query TEXT, enabled INTEGER NOT NULL DEFAULT 1, last_status TEXT, last_run TEXT, feed_url TEXT, feed_how TEXT);
CREATE TABLE IF NOT EXISTS outlets (id INTEGER PRIMARY KEY, domain TEXT UNIQUE NOT NULL, name TEXT, owner_group TEXT,
  notes TEXT);
CREATE TABLE IF NOT EXISTS articles (id INTEGER PRIMARY KEY, outlet_id INTEGER NOT NULL REFERENCES outlets(id),
  url TEXT UNIQUE NOT NULL, headline TEXT NOT NULL, published_at TEXT, time_is TEXT, fetched_at TEXT NOT NULL,
  language TEXT, source_id INTEGER, origin TEXT NOT NULL DEFAULT 'feed');
CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, title TEXT NOT NULL, created_at TEXT NOT NULL,
  status TEXT NOT NULL DEFAULT 'open', researched_at TEXT, method TEXT);
CREATE TABLE IF NOT EXISTS event_articles (event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
  article_id INTEGER NOT NULL REFERENCES articles(id), role TEXT NOT NULL DEFAULT 'overlap',
  PRIMARY KEY (event_id, article_id));
CREATE TABLE IF NOT EXISTS reads (id INTEGER PRIMARY KEY, article_id INTEGER NOT NULL REFERENCES articles(id),
  status TEXT NOT NULL, title TEXT, site TEXT, published TEXT, authors TEXT, characters INTEGER, links TEXT,
  note TEXT, error TEXT, read_at TEXT NOT NULL, summary TEXT, wire_credit TEXT, model TEXT, seconds REAL);
CREATE TABLE IF NOT EXISTS claims (id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
  article_id INTEGER NOT NULL REFERENCES articles(id), kind TEXT, text TEXT NOT NULL, number TEXT, who TEXT,
  quote TEXT, grounded INTEGER, method TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS comparisons (event_id INTEGER PRIMARY KEY REFERENCES events(id) ON DELETE CASCADE,
  result TEXT NOT NULL, method TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS flags (id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
  outlet_id INTEGER NOT NULL REFERENCES outlets(id), topic TEXT NOT NULL, outlet_says TEXT, others_say TEXT,
  status TEXT NOT NULL DEFAULT 'open', created_at TEXT NOT NULL, decided_by TEXT);
CREATE TABLE IF NOT EXISTS found_reports (id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL REFERENCES events(id) ON DELETE CASCADE,
  url TEXT NOT NULL, title TEXT, site TEXT, date TEXT, date_is TEXT, source TEXT, language TEXT, matched_on TEXT,
  copies INTEGER, credit TEXT, article_id INTEGER, found_at TEXT NOT NULL, UNIQUE (event_id, url));
CREATE TABLE IF NOT EXISTS headlines (text TEXT PRIMARY KEY, code TEXT, language TEXT NOT NULL, language_from TEXT, en TEXT,
  en_by TEXT, note TEXT, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS folders (id INTEGER PRIMARY KEY, name TEXT NOT NULL, made_at TEXT NOT NULL, made_by TEXT);
CREATE TABLE IF NOT EXISTS steps (name TEXT PRIMARY KEY, at TEXT NOT NULL, result TEXT);
"""


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def fold(text: str) -> str:
    """Words as search compares them: "Élection" and "ELECTION" are the same."""
    text = unicodedata.normalize("NFKD", text or "")
    return unicodedata.normalize("NFC", "".join(c for c in text if not 0x300 <= ord(c) <= 0x36F)).casefold()


def filed(published: str | None, fetched: str) -> tuple[str, str, str]:
    """The day folder of a headline, whether that day is its "published" or its "collected" one, and its place in the
    list (UTC). Days are those of this computer's clock. A date that cannot be right (before 1990, or more than a day
    after the headline was collected) is not used."""
    got = datetime.fromisoformat(fetched.replace("Z", "+00:00"))
    try:
        when = datetime.fromisoformat(str(published or "").strip().replace("Z", "+00:00"))
        bare = len(str(published).strip()) <= 10                 # a day without a time stays that day everywhere
        when = when if when.tzinfo else when.replace(tzinfo=timezone.utc)
        if datetime(1990, 1, 1, tzinfo=timezone.utc) <= when <= got + timedelta(days=1):
            day = when.strftime("%Y-%m-%d") if bare else when.astimezone().strftime("%Y-%m-%d")
            return day, "published", when.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (ValueError, OverflowError, OSError):
        pass
    return got.astimezone().strftime("%Y-%m-%d"), "collected", got.strftime("%Y-%m-%dT%H:%M:%SZ")


class Store:
    def __init__(self, path: Path):
        self.path = Path(path)
        self._local = threading.local()
        with self.conn() as c:
            c.executescript(SCHEMA)
            have = {r[1] for r in c.execute("PRAGMA table_info(outlets)")}
            for col in ("country", "country_from"):
                if col not in have:
                    c.execute(f"ALTER TABLE outlets ADD COLUMN {col} TEXT")
            for oid, domain in c.execute("SELECT id, domain FROM outlets WHERE country_from IS NULL").fetchall():
                where = countries.of(domain)
                if where:
                    c.execute("UPDATE outlets SET country = ?, country_from = ? WHERE id = ?", (where, countries.source(domain), oid))
            have = {r[1] for r in c.execute("PRAGMA table_info(sources)")}
            for col in ("feed_url", "feed_how"):     # a database made before v2.0.0-test.3 gains the feed Othello found
                if col not in have:
                    c.execute(f"ALTER TABLE sources ADD COLUMN {col} TEXT")
            have = {r[1] for r in c.execute("PRAGMA table_info(events)")}
            for col in ("origin", "started_by", "request", "social_posts"):     # events begun from social media (Stage 2)
                if col not in have:
                    c.execute(f"ALTER TABLE events ADD COLUMN {col} TEXT")
            c.execute("CREATE UNIQUE INDEX IF NOT EXISTS events_request ON events (request) WHERE request IS NOT NULL")
            self._folders(c)

    @staticmethod
    def _folders(c: sqlite3.Connection) -> None:
        """Folders came after v2.0.0-test.4: headlines collected before are filed by their days here, once."""
        have = {r[1] for r in c.execute("PRAGMA table_info(articles)")}
        for col, kind in (("day", "TEXT"), ("day_is", "TEXT"), ("sort_at", "TEXT"), ("find", "TEXT"), ("folder_id", "INTEGER REFERENCES folders(id)")):
            if col not in have:
                c.execute(f"ALTER TABLE articles ADD COLUMN {col} {kind}")
        if "find" not in {r[1] for r in c.execute("PRAGMA table_info(headlines)")}:
            c.execute("ALTER TABLE headlines ADD COLUMN find TEXT")          # the English, as search compares it
        c.executemany("UPDATE articles SET day = ?, day_is = ?, sort_at = ?, find = ? WHERE id = ?",
                      [(*filed(r["published_at"], r["fetched_at"]), fold(r["headline"]), r["id"])
                       for r in c.execute("SELECT id, published_at, fetched_at, headline FROM articles WHERE day IS NULL").fetchall()])
        c.executemany("UPDATE headlines SET find = ? WHERE text = ?",
                      [(fold(r["en"]), r["text"]) for r in c.execute("SELECT text, en FROM headlines WHERE en IS NOT NULL AND find IS NULL").fetchall()])
        for name, on in (("articles_new", "articles (sort_at DESC, id DESC)"), ("articles_folder", "articles (folder_id, day, sort_at DESC, id DESC)"),
                         ("articles_folder_new", "articles (folder_id, sort_at DESC, id DESC)"), ("articles_outlet", "articles (outlet_id, sort_at DESC, id DESC)"),
                         ("event_articles_article", "event_articles (article_id)"), ("reads_article", "reads (article_id)"), ("claims_article", "claims (article_id)")):
            c.execute(f"CREATE INDEX IF NOT EXISTS {name} ON {on}")
    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA foreign_keys = ON")
            c.execute("PRAGMA journal_mode = WAL")
            self._local.c = c
        return c

    def all(self, sql: str, args: tuple = ()) -> list[dict]:
        return [dict(r) for r in self.conn().execute(sql, args).fetchall()]

    def one(self, sql: str, args: tuple = ()) -> dict | None:
        r = self.conn().execute(sql, args).fetchone()
        return dict(r) if r else None

    def run(self, sql: str, args: tuple = ()) -> int:
        c = self.conn()
        cur = c.execute(sql, args)
        c.commit()
        return cur.lastrowid

    def outlet(self, domain: str, name: str | None = None, override: bool = False) -> int:
        """The outlet for a site. A name a person typed (override) replaces any earlier one; others only fill a gap."""
        domain = (domain or "unknown").lower()
        domain = domain[4:] if domain.startswith("www.") else domain
        row = self.one("SELECT id, name FROM outlets WHERE domain = ?", (domain,))
        if row:
            if name and (override or not row["name"]) and row["name"] != name:
                self.run("UPDATE outlets SET name = ? WHERE id = ?", (name, row["id"]))
            return row["id"]
        where = countries.of(domain)
        return self.run("INSERT INTO outlets (domain, name, country, country_from) VALUES (?, ?, ?, ?)",
                        (domain, name, where, countries.source(domain) if where else None))

    def dress(self, rows: list[dict], text: str = "headline", site: str = "outlet") -> list[dict]:
        """Adds what a reader needs beside every source: the headline's language, its English if it has one, and the
        outlet's country (with where each fact comes from). What is not known is said to be unknown, never guessed."""
        said = {}
        texts = list({r[text] for r in rows if r.get(text)})
        for i in range(0, len(texts), 400):
            part = texts[i:i + 400]
            said.update({h["text"]: h for h in self.all(f"SELECT * FROM headlines WHERE text IN ({','.join('?' * len(part))})", tuple(part))})
        places = {o["domain"]: o for o in self.all("SELECT domain, country, country_from FROM outlets")}
        for r in rows:
            h = said.get(r.get(text)) or {}
            domain = str(r.get(site) or "").lower().removeprefix("www.")
            o = places.get(domain) or {"country": countries.of(domain), "country_from": countries.source(domain)}
            r.update(headline_en=h.get("en"), headline_language=h.get("language"), headline_code=h.get("code"),
                     language_from=h.get("language_from"), translated_by=h.get("en_by"), translation_note=h.get("note"),
                     country=o["country"], country_from=o["country_from"] if o["country"] else None)
        return rows

    def add_article(self, *, url: str, headline: str, domain: str, outlet_name: str | None, published_at: str | None,
                    time_is: str, language: str | None, source_id: int | None, origin: str = "feed") -> tuple[int, bool]:
        row = self.one("SELECT id FROM articles WHERE url = ?", (url,))
        if row:
            return row["id"], False
        oid = self.outlet(domain, outlet_name)
        at = now()
        aid = self.run("INSERT INTO articles (outlet_id, url, headline, published_at, time_is, fetched_at, language, "
                       "source_id, origin, day, day_is, sort_at, find) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                       (oid, url, headline[:500], published_at, time_is, at, language, source_id, origin, *filed(published_at, at), fold(headline[:500])))
        return aid, True

    def step(self, name: str, result: dict) -> None:
        """When a step of the guided bar last ran, and what it found."""
        self.run("INSERT INTO steps (name, at, result) VALUES (?, ?, ?) ON CONFLICT (name) DO UPDATE SET at = excluded.at, "
                 "result = excluded.result", (name, now(), self.dumps(result)))

    def steps(self) -> dict:
        return {r["name"]: {"at": r["at"], **json.loads(r["result"] or "{}")} for r in self.all("SELECT * FROM steps")}

    @staticmethod
    def dumps(x) -> str:
        return json.dumps(x, ensure_ascii=False)
