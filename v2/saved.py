"""Saved posts: a list a person keeps with one press, shown in a small window that floats over whatever is open.

The window looks and moves as Clavis's sticky notes do: its page is in Clavis Othello (platforms/othello/saved) and uses
the notes' own look and the notes' own code for moving and sizing. It is a view of its own (v2/webtab.py), laid above the
Clavis tab's view and the platforms', because a page drawn by Othello would lie under them. Nothing is ever put into a
news site's or a platform's page.

An item is a bookmark: its headline or caption, source, platform, date and address, and never the article's text. The
posts saved in Stage 2 are listed too, marked as such; they are Stage 2's, and only Stage 2 changes them.
"""

from __future__ import annotations

import json
import os
import secrets
import sqlite3
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Callable

from .webtab import WebTab, web_address

PLATFORMS = {"x": "X", "tiktok": "TikTok", "youtube": "YouTube", "instagram": "Instagram", "facebook": "Facebook", "reddit": "Reddit"}
HOSTS = {"x.com": "x", "twitter.com": "x", "tiktok.com": "tiktok", "youtube.com": "youtube", "youtu.be": "youtube", "instagram.com": "instagram",
         "facebook.com": "facebook", "reddit.com": "reddit"}
START = {"open": False, "x": None, "y": 90.0, "w": 340.0, "h": 440.0, "folded": False}
HEAD = 27.0             # the window's height when it is folded to its head
MOST = 5000


def host_of(url: str) -> str:
    return (urllib.parse.urlsplit(url).hostname or "").lower().removeprefix("www.")


def platform_of(url: str) -> str | None:
    host = host_of(url)
    return next((p for h, p in HOSTS.items() if host == h or host.endswith("." + h)), None)


class SavedView(WebTab):
    called = "the Saved posts window"
    profile = "saved-posts"
    store = "6E9C2B0A-5C7B-4E0B-9C1E-0C1A715A0003"
    home = ""

    def leaves(self, url: str) -> bool:          # this view shows its own page and nothing else
        return not url.startswith(self.home)


class SavedPosts:
    def __init__(self, folder: Path, log: Callable[[str], None] | None = None):
        self.file, self.shape = Path(folder) / "saved-posts.sqlite3", Path(folder) / "saved-window.json"
        self.view = SavedView(Path(folder) / "saved-view", log)
        self.room = {"w": 1200.0, "h": 800.0, "ratio": 1.0}
        self.window = dict(START)
        try:
            kept = json.loads(self.shape.read_text())
            self.window.update({k: kept[k] for k in START if k != "open" and k in kept})
        except (OSError, ValueError, TypeError):
            pass
        self._lock = threading.RLock()
        with self._db() as db:
            db.execute("CREATE TABLE IF NOT EXISTS saved (id TEXT PRIMARY KEY, url TEXT NOT NULL UNIQUE, title TEXT, source TEXT, "
                       "platform TEXT, date TEXT, by TEXT NOT NULL, saved_at TEXT NOT NULL)")

    def _db(self) -> sqlite3.Connection:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        db = sqlite3.connect(self.file, timeout=10)
        db.row_factory = sqlite3.Row
        return db

    # -------------------------------------------------- the list

    def items(self) -> list[dict]:
        db = self._db()
        try:
            return [dict(r) for r in db.execute("SELECT * FROM saved ORDER BY saved_at DESC, rowid DESC LIMIT ?", (MOST,))]
        finally:
            db.close()

    def add(self, url: str, by: str, title: str = "", source: str = "", date: str = "") -> dict:
        """Saves at once what is known now. `already`: it was in the list before, and stays as it was."""
        url = str(url or "").strip()
        if not web_address(url) or len(url) > 4000:
            raise ValueError("There is no web page here to save.")
        u = urllib.parse.urlsplit(url)
        if u.username or u.password:
            raise ValueError("This address holds a password, so it is not saved.")
        clean = lambda v, n: " ".join(str(v or "").split())[:n] or None
        site = platform_of(url)
        row = {"id": secrets.token_hex(8), "url": url, "title": clean(title, 400), "source": clean(source, 200) or host_of(url),
               "platform": PLATFORMS.get(site, "Web"), "date": clean(date, 40), "by": by, "saved_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        with self._lock:
            db = self._db()
            try:
                old = db.execute("SELECT * FROM saved WHERE url = ?", (url,)).fetchone()
                if old:
                    return {**dict(old), "already": True}
                with db:
                    db.execute("INSERT INTO saved VALUES (:id, :url, :title, :source, :platform, :date, :by, :saved_at)", row)
            finally:
                db.close()
        return {**row, "already": False}

    def learn(self, item: str, **facts) -> None:
        """What was found out a moment after saving. Only what is known is changed."""
        facts = {k: " ".join(str(v).split())[:400] for k, v in facts.items() if v and k in ("title", "source", "date")}
        if facts:
            db = self._db()
            try:
                with db:
                    db.execute(f"UPDATE saved SET {', '.join(k + ' = :' + k for k in facts)} WHERE id = :id", {**facts, "id": item})
            finally:
                db.close()

    def remove(self, item: str) -> dict:
        db = self._db()
        try:
            old = db.execute("SELECT * FROM saved WHERE id = ?", (item,)).fetchone()
            if not old:
                raise ValueError("That is not in the list any more.")
            with db:
                db.execute("DELETE FROM saved WHERE id = ?", (item,))
            return dict(old)
        finally:
            db.close()

    # -------------------------------------------------- the window

    def state(self) -> dict:
        w = dict(self.window)
        if w["x"] is None:                       # the first time: at the right, clear of the bar above the page
            w["x"] = max(0.0, self.room["w"] - w["w"] - 90)
        w["w"], w["h"] = min(w["w"], self.room["w"]), min(w["h"], self.room["h"])
        w["x"] = max(0.0, min(w["x"], self.room["w"] - 80))     # always within reach
        w["y"] = max(0.0, min(w["y"], self.room["h"] - 40))
        return w

    def set_window(self, change: dict) -> dict:
        with self._lock:
            for k, low, high in (("x", 0, 20000), ("y", 0, 20000), ("w", 240, 4000), ("h", 170, 4000)):
                if isinstance(change.get(k), (int, float)) and not isinstance(change[k], bool):
                    self.window[k] = float(max(low, min(high, change[k])))
            for k in ("open", "folded"):
                if k in change:
                    self.window[k] = bool(change[k])
            if change.get("keep"):
                tmp = self.shape.with_suffix(".tmp")
                tmp.write_text(json.dumps({k: v for k, v in self.window.items() if k != "open"}))
                os.replace(tmp, self.shape)
            self.show()
            return self.state()

    def set_room(self, w, h, ratio) -> None:
        with self._lock:
            self.room = {"w": max(300.0, min(20000.0, float(w))), "h": max(200.0, min(20000.0, float(h))), "ratio": max(0.25, min(8.0, float(ratio or 1)))}
            self.show()

    def show(self) -> None:
        v, w = self.view, self.state()
        if not v.native:
            return                               # in a web browser the page itself keeps a frame for it
        if w.get("open") and not v.used:
            v.navigate(v.home)
        if w.get("open") or v.place_["visible"]:
            v.place(w["x"], w["y"], w["w"], HEAD if w["folded"] else w["h"], self.room["ratio"], w.get("open"))

    def front(self) -> None:
        """Another view was just laid down: this one goes above it again."""
        if self.window.get("open") and self.view.place_["visible"]:
            self.view.front()
