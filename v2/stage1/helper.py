"""Stage 1's helper: a separate program, in its own folder, with its own page and its own short list of addresses."""

from __future__ import annotations

import sys
import threading
import urllib.parse
from pathlib import Path

from ..common.drafting import Drafts, begun
from ..common.helper import Jobs, serve_forever, setup
from . import countries
from .folders import Folders
from .pipeline import Stage1
from .store import Store, now

PAGE = Path(__file__).parent / "page"


def build(argv=None):
    args, sb, record, app, clavis, models = setup("stage1", PAGE, argv)
    db = Store(sb.path("data", "stage1.sqlite3"))
    jobs = Jobs(record)
    collecting = Jobs(record)      # collecting has a place of its own, so events can be researched meanwhile
    s1 = Stage1(sb, db, record, clavis, models, progress=jobs.progress)
    for src in db.all("SELECT url, feed_url FROM sources WHERE kind = 'rss'"):   # sites added earlier, and their feeds, stay reachable
        sb.allow_host(src["url"])
        sb.allow_host(src["feed_url"])

    folders = Folders(db, record, s1.titled)
    Drafts(app, record, models, "field_draft_1", {"claim": s1.field_claim, "outlet": s1.field_outlet, "english": s1.field_english, "folder": folders.field_name})

    threading.Thread(target=s1.watch_social_events, name="events-from-social", daemon=True).start()

    @app.route("GET", "/api/state")
    def state(body, q):
        counts = db.one("SELECT (SELECT COUNT(*) FROM articles) AS articles, (SELECT COUNT(*) FROM outlets) AS outlets, "
                        "(SELECT COUNT(*) FROM events) AS events, (SELECT COUNT(*) FROM claims) AS claims, "
                        "(SELECT COUNT(*) FROM events WHERE researched_at IS NOT NULL) AS researched, "
                        "(SELECT MAX(researched_at) FROM events) AS last_research, "
                        "(SELECT COUNT(*) FROM flags WHERE status = 'open') AS open_flags")
        try:
            clavis_state = clavis.status()
            clavis_ok = True
        except Exception as e:
            clavis_state, clavis_ok = {"error": str(e)}, False
        words = db.one("SELECT SUM(code != 'en') AS other, SUM(code != 'en' AND en IS NOT NULL) AS translated, "
                       "SUM(code != 'en' AND en IS NULL) AS waiting FROM headlines")
        return {"headlines": {k: v or 0 for k, v in words.items()}, "counts": counts, "steps": db.steps(), "jobs": jobs.state(), "collecting": collecting.state(), "clavis": {"ok": clavis_ok, **clavis_state},
                "sources": db.all("SELECT * FROM sources ORDER BY id"), "allowed": sorted(sb.allow)}

    @app.route("POST", "/api/sources")
    def add_source(body, q):
        kind = body.get("kind")
        name = " ".join(str(body.get("name") or "").split())[:120]
        if kind == "rss":
            url = str(body.get("url") or "").strip()
            if "://" not in url and "." in url:
                url = "https://" + url     # "foxnews.com" is enough
            u = urllib.parse.urlsplit(url)
            if u.scheme not in ("http", "https") or not u.hostname or " " in url:
                raise ValueError("Give the site's address or its feed's, such as https://www.bbc.co.uk/news")
            sb.allow_host(url)   # a person added this site: Stage 1 may now reach it, and the public address it names for its feed
            sid = db.run("INSERT INTO sources (kind, name, url) VALUES ('rss', ?, ?)", (name or u.hostname, url))
        elif kind == "gdelt":
            query = " ".join(str(body.get("query") or "").split())[:300]
            if not query:
                raise ValueError("Give the search words")
            sid = db.run("INSERT INTO sources (kind, name, query) VALUES ('gdelt', ?, ?)", (name or query, query))
        else:
            raise ValueError("kind must be rss or gdelt")
        record.add("source_added", "person", kind=kind, name=name)
        return {"id": sid}

    @app.route("POST", "/api/sources/remove")
    def remove_source(body, q):
        db.run("DELETE FROM sources WHERE id = ?", (int(body["id"]),))
        record.add("source_removed", "person", id=body["id"])

    @app.route("POST", "/api/articles")
    def add_articles(body, q):
        """A person adds articles by hand (a link and its headline)."""
        made = 0
        for r in body.get("rows") or []:
            url = str(r.get("url") or "").strip()
            if not url.startswith(("http://", "https://")) or not r.get("headline"):
                continue
            from .pipeline import domain_of
            _aid, new = db.add_article(url=url, headline=str(r["headline"]), domain=domain_of(url), outlet_name=r.get("outlet"),
                                       published_at=r.get("published_at"), time_is="given by a person",
                                       language=r.get("language"), source_id=None, origin="person")
            made += new
        record.add("articles_added", "person", new=made)
        return {"new": made}

    @app.route("GET", "/api/articles")
    def list_articles(body, q):
        """One page of a folder, or of a search. Words and names come in the address, so they are decoded here."""
        return folders.page({k: urllib.parse.unquote_plus(v) for k, v in q.items()})

    @app.route("GET", "/api/folders")
    def all_folders(body, q):
        return folders.tree()

    @app.route("POST", "/api/folders")
    def make_folder(body, q):
        """A new folder and, when headlines were selected, those in it."""
        got = folders.create(body.get("name"), app.session.name(), **begun(body))
        if body.get("ids"):
            got["moved"] = folders.move(body["ids"], got["id"], app.session.name())["moved"]
        return got

    @app.route("POST", "/api/folders/rename")
    def rename_folder(body, q):
        return folders.rename(body.get("id"), body.get("name"), app.session.name(), **begun(body))

    @app.route("POST", "/api/folders/merge")
    def merge_folder(body, q):
        return folders.merge(body.get("folder"), body.get("into"), app.session.name())

    @app.route("POST", "/api/folders/delete")
    def delete_folder(body, q):
        return folders.delete(body.get("id"), app.session.name())

    @app.route("POST", "/api/folders/move")
    def move_headlines(body, q):
        return folders.move(body.get("ids"), body.get("into"), app.session.name())

    def event_title(eid: int) -> str:
        e = db.one("SELECT title FROM events WHERE id = ?", (eid,))
        if not e:
            raise ValueError(f"There is no event {eid}.")
        t = s1.titled(e)["title"]
        return "“" + (t if len(t) <= 70 else t[:69].rstrip() + "…") + "”"

    @app.route("POST", "/api/headlines")
    def headlines(body, q):
        """The language of every new headline, and the English of those in another one."""
        if collecting.current:
            raise ValueError("Headlines are being collected now, and translated at the end of that. Wait for it to finish.")
        return jobs.start("Translating headlines", s1.headlines, about={"step": 1})

    @app.route("POST", "/api/headlines/correct")
    def correct(body, q):
        return s1.correct_headline(str(body.get("text") or ""), body.get("en"), app.session.name(), begun(body))

    @app.route("POST", "/api/collect")
    def collect(body, q):
        return collecting.start("Collecting headlines", s1.collect, collecting.progress, about={"step": 1})

    @app.route("GET", "/api/collecting")
    def collecting_now(body, q):
        """The progress of a collection. The page asks twice a second, only while one runs."""
        return collecting.state()

    @app.route("POST", "/api/overlaps")
    def overlaps(body, q):
        return jobs.start("Finding events", s1.find_overlaps, about={"step": 2})

    @app.route("POST", "/api/research")
    def research(body, q):
        eid = int(body["event_id"])
        return jobs.start("Researching " + event_title(eid), s1.research, eid, about={"step": 3, "event_id": eid})

    @app.route("POST", "/api/found/read")
    def read_found(body, q):
        f = db.one("SELECT event_id FROM found_reports WHERE id = ?", (int(body["id"]),))
        eid = f["event_id"] if f else None
        return jobs.start("Reading a report found by search", s1.read_found, int(body["id"]), about={"step": 3, "event_id": eid})

    @app.route("GET", "/api/events")
    def events(body, q):
        import json as _json
        out = []
        for e in db.all("SELECT * FROM events ORDER BY id DESC"):
            arts = db.all("SELECT a.id, a.url, a.headline, a.published_at, a.time_is, ea.role, o.domain AS outlet, o.name AS outlet_name, "
                          "(SELECT status FROM reads r WHERE r.article_id = a.id ORDER BY r.id DESC LIMIT 1) AS read_status, "
                          "(SELECT COALESCE(error, note) FROM reads r WHERE r.article_id = a.id ORDER BY r.id DESC LIMIT 1) AS read_note, "
                          "(SELECT summary FROM reads r WHERE r.article_id = a.id ORDER BY r.id DESC LIMIT 1) AS summary, "
                          "(SELECT wire_credit FROM reads r WHERE r.article_id = a.id ORDER BY r.id DESC LIMIT 1) AS wire_credit "
                          "FROM articles a JOIN event_articles ea ON ea.article_id = a.id JOIN outlets o ON o.id = a.outlet_id "
                          "WHERE ea.event_id = ? ORDER BY a.published_at", (e["id"],))
            claims = db.all("SELECT c.*, o.domain AS outlet FROM claims c JOIN articles a ON a.id = c.article_id JOIN outlets o "
                            "ON o.id = a.outlet_id WHERE c.event_id = ? ORDER BY o.domain, c.id", (e["id"],))
            comp = db.one("SELECT * FROM comparisons WHERE event_id = ?", (e["id"],))
            flags = db.all("SELECT f.*, o.domain AS outlet FROM flags f JOIN outlets o ON o.id = f.outlet_id WHERE f.event_id = ?",
                           (e["id"],))
            found = db.all("SELECT f.*, (SELECT status FROM reads r WHERE r.article_id = f.article_id ORDER BY r.id DESC LIMIT 1) "
                           "AS read_status FROM found_reports f WHERE f.event_id = ? ORDER BY f.article_id IS NULL, f.id", (e["id"],))
            db.dress(arts)
            db.dress(found, text="title", site="site")
            e["social_posts"] = _json.loads(e["social_posts"]) if e["social_posts"] else []
            out.append({**s1.titled(e), **s1.measure(arts, found), "articles": arts, "claims": claims, "flags": flags, "found": found,
                        "comparison": _json.loads(comp["result"]) if comp else None, "compared_by": comp["method"] if comp else None})
        # newest first, by each story's latest report (an event with no dated article goes last)
        out.sort(key=lambda e: (e["last_seen"] or (e["created_at"] if e["origin"] else ""), e["id"]), reverse=True)
        names = {r["domain"]: r["name"] for r in db.all("SELECT domain, name FROM outlets WHERE name IS NOT NULL")}
        return {"events": out, "order": "newest first, by each story's latest report", "names": names}

    @app.route("POST", "/api/events/remove-article")
    def remove_from_event(body, q):
        """A person corrects a grouping: the article leaves the event, with its claims; it stays in the headlines."""
        eid, aid = int(body["event_id"]), int(body["article_id"])
        db.run("DELETE FROM claims WHERE event_id = ? AND article_id = ?", (eid, aid))
        db.run("DELETE FROM event_articles WHERE event_id = ? AND article_id = ?", (eid, aid))
        record.add("article_removed_from_event", "person", event=eid, article=aid)

    @app.route("POST", "/api/claims")
    def add_claim(body, q):
        """A person adds a claim by hand (manual mode, or a correction)."""
        cid = db.run("INSERT INTO claims (event_id, article_id, kind, text, number, who, quote, grounded, method, created_at) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, NULL, 'person', ?)",
                     (int(body["event_id"]), int(body["article_id"]), body.get("kind") or "event", str(body["text"])[:600],
                      body.get("number"), body.get("who"), body.get("quote"), now()))
        record.add("claim_added", "person", event=body["event_id"], article=body["article_id"], **begun(body))
        return {"id": cid}

    @app.route("POST", "/api/claims/remove")
    def remove_claim(body, q):
        db.run("DELETE FROM claims WHERE id = ?", (int(body["id"]),))
        record.add("claim_removed", "person", id=body["id"])

    @app.route("POST", "/api/compare")
    def compare(body, q):
        eid = int(body["event_id"])
        return jobs.start("Comparing outlets on " + event_title(eid), s1.compare, eid, about={"step": 3, "event_id": eid})

    @app.route("POST", "/api/flags/decide")
    def decide_flag(body, q):
        status = "dismissed" if body.get("dismiss") else "confirmed"
        db.run("UPDATE flags SET status = ?, decided_by = 'person' WHERE id = ?", (status, int(body["id"])))
        record.add("flag_" + status, "person", id=body["id"], note=body.get("note"))

    @app.route("POST", "/api/outlets/update")
    def update_outlet(body, q):
        db.run("UPDATE outlets SET owner_group = ?, notes = ? WHERE id = ?",
               (body.get("owner_group") or None, body.get("notes") or None, int(body["id"])))
        if "country" in body:                        # a person's word replaces the table's; an empty box brings the table's back
            typed = " ".join(str(body.get("country") or "").split())[:80]
            o = db.one("SELECT domain, country FROM outlets WHERE id = ?", (int(body["id"]),))
            if o and typed != (o["country"] or ""):
                known = countries.of(o["domain"])
                db.run("UPDATE outlets SET country = ?, country_from = ? WHERE id = ?",
                       (typed or known, app.session.name() if typed else countries.source(o["domain"]) if known else None, int(body["id"])))
        record.add("outlet_updated", "person", id=body["id"], **begun(body))

    @app.route("GET", "/api/outlets")
    def outlets(body, q):
        return {"outlets": s1.profiles()}

    @app.route("POST", "/api/handover")
    def handover(body, q):
        return s1.handover()

    @app.route("GET", "/api/record")
    def get_record(body, q):
        return {"entries": record.entries(), "check": record.verify()}

    return args, app


def main(argv=None):
    args, app = build(argv)
    serve_forever(app, args.port, args.dir)


if __name__ == "__main__":
    sys.exit(main())
