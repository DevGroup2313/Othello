"""Stage 1's work: collect headlines, find the events several outlets report, research them through Clavis,
compare what each outlet says, and keep a profile of every outlet.

When an outlet's account of an event disagrees with most others, it is flagged in that outlet's profile and the
point is marked "conflicting accounts", with every version side by side. Nothing is hidden or dropped (the
person's choice, 22 December 2026).
"""

from __future__ import annotations

import json
import time
import urllib.parse
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from ..common import settings as stage_settings
from ..common.clients import Clavis, Models, ServiceError, parse_json_reply
from ..common.record import Record
from ..common.sandbox import Sandbox, handover_doc
from ..common.text import cosine, similar_pairs, tfidf_vectors
from . import prompts
from .feeds import FeedFinder
from .store import Store, fold, now

# The tested values. An admin can change them in Settings (1 · News outlets); v2/common/settings.py has the ranges.
_TESTED = stage_settings.defaults("stage1")
OVERLAP_THRESHOLD = _TESTED["overlap_percent"] / 100
OVERLAP_HOURS = _TESTED["overlap_hours"]
EXTRA_SOURCES = _TESTED["extra_sources"]       # more sources read automatically per event (each read costs a model call); all found are listed
FOUND_PER_QUERY = _TESTED["found_per_query"]   # reports asked of Clavis's news search per query (it answers up to twice as many)


def domain_of(url: str) -> str:
    host = (urllib.parse.urlsplit(url).hostname or "").lower()
    return host[4:] if host.startswith("www.") else host


def parse_time(value) -> datetime | None:
    if not value:
        return None
    try:
        t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        return t if t.tzinfo else t.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


class Stage1:
    feed_pause = 1.0   # seconds between two requests to one site while looking for its feed

    def __init__(self, sb: Sandbox, store: Store, record: Record, clavis: Clavis, models: Models, progress=None):
        self.sb, self.db, self.record, self.clavis, self.models = sb, store, record, clavis, models
        self.progress = progress or (lambda *a: None)

    # -------------------------------------------------- collecting

    def collect(self, progress=None) -> dict:
        """progress: called as the work goes on, with the source being read now and the counts so far (never a guess:
        headlines are counted as they are kept). The last step of the bar is the translation of new headlines."""
        progress = progress or self.progress
        finder = FeedFinder(self.sb, self.feed_pause)
        stats = {"sources": 0, "new": 0, "seen": 0, "errors": []}
        sources = self.db.all("SELECT * FROM sources WHERE enabled = 1")
        steps, read = len(sources) + 1, []
        last = self.db.one("SELECT COALESCE(MAX(id), 0) AS id FROM articles")["id"]

        def tell(done, message, **more):
            progress(done, steps, message, new=stats["new"], duplicates=stats["seen"] - stats["new"],
                     errors=list(stats["errors"]), read=list(read), of=len(sources), **more)
        for i, src in enumerate(sources):
            label = src["name"] + (" RSS" if src["kind"] == "rss" else " (GDELT search)")
            at = {"source": label, "nth": i + 1, "phase": "collecting"}
            tell(i, f"{label}, {i + 1} of {len(sources)}", **at)
            before = (stats["new"], stats["seen"])
            stats["sources"] += 1
            try:
                if src["kind"] == "rss":
                    found = finder.read(src["url"], src["feed_url"], src["feed_how"])
                    if (found.url, found.how) != (src["feed_url"], src["feed_how"]):
                        self.db.run("UPDATE sources SET feed_url = ?, feed_how = ? WHERE id = ?", (found.url, found.how, src["id"]))
                        self.record.add("feed_found", "system", source=src["name"], address=src["url"], feed=found.url, how=found.how)
                    typed = src["name"] if src["name"] != urllib.parse.urlsplit(src["url"]).hostname else None
                    records = [{"url": r["url"], "headline": r["headline"], "published_at": r["published_at"],
                                "time_is": r["time_source"], "outlet_name": None, "language": r.get("language")}
                               for r in found.records]
                else:   # a GDELT search, asked through Clavis: its kept 15-minute files first, then GDELT's search
                    found = self.clavis.search(src["query"], ["gdelt_files", "gdelt"], 50)
                    if not found.get("results") and found.get("problems"):
                        raise RuntimeError("GDELT: " + "; ".join(f"{k}: {v}" for k, v in found["problems"].items()))
                    records = [{"url": r["url"], "headline": r["title"], "published_at": r.get("date"),
                                "time_is": "first seen by GDELT", "outlet_name": r.get("site"), "language": r.get("language")}
                               for r in found.get("results", []) if r.get("url") and r.get("title")]
                for k, r in enumerate(records):
                    _aid, made = self.db.add_article(url=r["url"], headline=r["headline"], domain=domain_of(r["url"]),
                                                     outlet_name=r.get("outlet_name"), published_at=r["published_at"],
                                                     time_is=r["time_is"], language=r.get("language"), source_id=src["id"])
                    stats["new"] += made
                    stats["seen"] += 1
                    if k % 10 == 9:
                        tell(i + (k + 1) / len(records), f"{label}, {i + 1} of {len(sources)}", **at)
                new = stats["new"] - before[0]
                if src["kind"] == "rss" and typed and records:
                    # The feed's own title is often long ("World news | The Guardian"): the name the person typed names
                    # the site most of the feed's articles come from. A feed of many sites (no site has half) renames none.
                    sites = defaultdict(int)
                    for r in records:
                        sites[domain_of(r["url"])] += 1
                    main, n = max(sites.items(), key=lambda kv: kv[1])
                    if n * 2 >= len(records):
                        self.db.outlet(main, typed, override=True)
                status_text = f"ok: {new} new of {len(records)}"
            except Exception as e:   # one source failing never stops the others
                status_text = f"error: {e}"
                stats["errors"].append({"source": label, "error": str(e) or type(e).__name__})
            read.append({"source": label, "new": stats["new"] - before[0], "duplicates": stats["seen"] - before[1] - stats["new"] + before[0],
                         "failed": bool(stats["errors"]) and stats["errors"][-1]["source"] == label})
            self.db.run("UPDATE sources SET last_status = ?, last_run = ? WHERE id = ?", (status_text, now(), src["id"]))
        tell(len(sources), "Languages of the new headlines", source=None, phase="languages")
        words = self.headlines(progress=lambda d, t, m: tell(len(sources) + d / max(t, 1), m, source=None, phase="languages"))
        stats["translated"] = words["translated"]
        filed = self.db.all("SELECT day, COUNT(*) AS n FROM articles WHERE id > ? AND origin = 'feed' GROUP BY day ORDER BY day DESC LIMIT 40", (last,))
        self.record.add("collected", "system", **stats, filed_in_date_folders={r["day"]: r["n"] for r in filed})
        self.db.step("collect", {"new": stats["new"], "seen": stats["seen"], "sources": stats["sources"],
                                 "problems": len(stats["errors"])})
        return {**stats, "read": read, "problem": words["problem"]}

    # -------------------------------------------------- headlines in other languages (headlines only, nothing else)

    def headlines(self, event_id: int | None = None, progress=None) -> dict:
        """Says which language each new headline is in, and translates those not in English when the translator is on this
        computer: an event's first, then the newest. A headline is done once. A problem here never stops the step it is in."""
        out = {"checked": 0, "translated": 0, "waiting": 0, "problem": None}
        every = ("SELECT a.headline AS text, a.language AS hint, CASE WHEN a.origin = 'feed' THEN 'its feed' ELSE 'its listing' END AS hint_from, "
                 "(SELECT MAX(event_id) FROM event_articles WHERE article_id = a.id) AS event, a.published_at AS at FROM articles a "
                 "UNION ALL SELECT title, language, 'GDELT or its listing', event_id, date FROM found_reports WHERE title IS NOT NULL")
        rows = self.db.all(f"SELECT x.text, MAX(x.hint) AS hint, x.hint_from, h.code FROM ({every}) x LEFT JOIN headlines h ON h.text = x.text "
                           "WHERE x.text NOT LIKE 'http%' AND (h.text IS NULL OR (h.en IS NULL AND h.note IS NULL AND h.code IS NOT NULL "
                           "AND h.code != 'en')) " + ("AND x.event = ? " if event_id is not None else "") +
                           "GROUP BY x.text ORDER BY MAX(x.event) IS NULL, MAX(x.at) DESC", (event_id,) if event_id is not None else ())
        size = 24
        for i in range(0, len(rows), size):
            part = rows[i:i + size]
            (progress or self.progress)(i, len(rows), "Headlines in other languages")
            try:
                got = self.models.headlines([{"text": r["text"], "hint": r["hint"], "hint_from": r["hint_from"]} for r in part])
            except Exception as e:       # collecting and research go on without it
                out["problem"] = str(e)
                break
            for r, h in zip(part, got["rows"]):
                self.db.run("INSERT INTO headlines (text, code, language, language_from, en, en_by, note, at, find) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) "
                            "ON CONFLICT (text) DO UPDATE SET en = excluded.en, en_by = excluded.en_by, note = excluded.note, at = excluded.at, find = excluded.find "
                            "WHERE headlines.en_by IS NULL",
                            (r["text"], h.get("code"), h["language"], h.get("language_from"), h.get("en"),
                             "MADLAD-400 3B" if h.get("en") else None, h.get("note"), now(), fold(h["en"]) if h.get("en") else None))
                out["checked"] += 1
                out["translated"] += bool(h.get("en"))
                out["waiting"] += h.get("code") not in ("en", None) and not h.get("en") and not h.get("note")
            if not got.get("ready") and all(r["code"] for r in rows[i + size:]):
                out["waiting"] += len(rows[i + size:])      # known languages, and no translator on this computer: nothing to ask
                break
        return out

    def correct_headline(self, text: str, english: str, by: str, drafted: dict | None = None) -> dict:
        """A person's own English for a headline takes the machine's place. An empty one asks the machine again next time."""
        english = " ".join(str(english or "").split())[:600]
        if not self.db.one("SELECT 1 FROM headlines WHERE text = ?", (text,)):
            raise ValueError("That headline is not in the list.")
        self.db.run("UPDATE headlines SET en = ?, en_by = ?, note = NULL, at = ?, find = ? WHERE text = ?",
                    (english or None, by if english else None, now(), fold(english) if english else None, text))
        self.record.add("headline_translation_corrected" if english else "headline_translation_removed", by, headline=text[:200], **(drafted or {}))
        return {"en": english or None}

    # -------------------------------------------------- "Draft with AI": what a model is told about each box

    def field_claim(self, body: dict) -> dict:
        a = self.db.one("SELECT a.headline, h.en, o.name, o.domain FROM articles a JOIN outlets o ON o.id = a.outlet_id LEFT JOIN headlines h "
                        "ON h.text = a.headline WHERE a.id = ?", (int(body.get("article_id") or 0),))
        if not a:
            raise ValueError("Choose an article first.")
        return {"box": "A claim", "one_line": True, "max_tokens": 120, "about": {"event": body.get("event_id")},
                "ask": "One plain sentence that says what this outlet's headline reports. Add nothing the headline does not say.",
                "known": f"Outlet: {a['name'] or a['domain']}\nIts headline: {a['en'] or a['headline']}"}

    def field_outlet(self, body: dict) -> dict:
        o = next((p for p in self.profiles() if p["id"] == int(body.get("id") or 0)), None)
        if not o:
            raise ValueError("That outlet is not in the list.")
        facts = [f"Outlet: {o['name'] or o['domain']}", f"Country: {o['country'] or 'not known'}", f"Owner: {o['owner_group'] or 'not known'}",
                 f"Articles collected: {o['articles']}, in {o['events']} events", f"Events where it was first to report: {o['first_to_report']}",
                 f"Points it agrees on with others: {o['agreed_points']}", f"Differences from most outlets a person kept: {o['outlier_points']}"]
        return {"box": "Notes on an outlet", "max_tokens": 250, "about": {"outlet": o["domain"]}, "known": "\n".join(facts),
                "ask": "Two or three neutral sentences that describe how this outlet has appeared in this program so far. Use the figures "
                       "given and nothing you believe about the outlet. A difference is not proof of error."}

    def field_english(self, body: dict) -> dict:
        h = self.db.one("SELECT * FROM headlines WHERE text = ?", (str(body.get("text") or ""),))
        if not h:
            raise ValueError("That headline is not in the list.")
        return {"box": "A headline in English", "one_line": True, "max_tokens": 200,
                "ask": "Translate this headline into English. Keep names and figures exactly.", "known": f"Language: {h['language']}\nHeadline: {h['text']}"}

    def titled(self, event: dict) -> dict:
        """An event is named after one of its headlines: in English when there is a translation, the original kept."""
        h = self.db.one("SELECT * FROM headlines WHERE text = ?", (event["title"],))
        if h and h["en"]:
            return {**event, "title": h["en"], "title_original": event["title"], "title_language": h["language"]}
        return {**event, "title_original": None, "title_language": h["language"] if h else None}

    # -------------------------------------------------- events several outlets report

    def settings(self) -> dict:
        """This stage's settings as an admin chose them (the tested values if Settings cannot be read)."""
        return stage_settings.read(self.models, "stage1")

    def find_overlaps(self, threshold: float | None = None, hours: int | None = None) -> dict:
        if threshold is None or hours is None:
            st = self.settings()
            threshold = st["overlap_percent"] / 100 if threshold is None else threshold
            hours = st["overlap_hours"] if hours is None else hours
        arts = self.db.all("SELECT a.id, a.headline, a.published_at, a.outlet_id FROM articles a WHERE a.id NOT IN "
                           "(SELECT article_id FROM event_articles) ORDER BY a.published_at")
        vecs = tfidf_vectors([a["headline"] for a in arts])
        parent = list(range(len(arts)))

        def find(i):
            while parent[i] != i:
                parent[i] = parent[parent[i]]
                i = parent[i]
            return i
        for i, j in similar_pairs(vecs, [parse_time(a["published_at"]) for a in arts], threshold, timedelta(hours=hours)):
            parent[find(i)] = find(j)
        groups = defaultdict(list)
        for i in range(len(arts)):
            groups[find(i)].append(i)
        made = 0
        for members in groups.values():
            if len({arts[i]["outlet_id"] for i in members}) < 2:
                continue   # one outlet alone is not an overlap
            centre = max(members, key=lambda i: sum(cosine(vecs[i], vecs[j]) for j in members))
            eid = self.db.run("INSERT INTO events (title, created_at, method) VALUES (?, ?, ?)",
                              (arts[centre]["headline"], now(), f"headline similarity ≥ {threshold}"))
            for i in members:
                self.db.run("INSERT OR IGNORE INTO event_articles (event_id, article_id) VALUES (?, ?)", (eid, arts[i]["id"]))
            made += 1
        self.record.add("overlaps_found", "system", events=made, threshold=threshold, hours=hours)
        self.db.step("overlaps", {"events": made, "articles_checked": len(arts)})
        return {"events": made, "articles_checked": len(arts)}

    # -------------------------------------------------- events that begin from social media

    def take_social_events(self) -> int:
        """Events a person began from saved posts in Stage 2. The host brings the requests; each becomes one event here,
        with an ordinary number, and the numbers go back the same way. It says it began from social media, and has no
        article, until research finds news reports of it: a post is not news evidence."""
        doc = self.sb.read_json("inbox/new_events.json", default=None) or {}
        made = 0
        for r in doc.get("events") or []:
            request = str(r.get("request") or "")[:64] if isinstance(r, dict) else ""
            title = " ".join(str(r.get("title") or "").split())[:300] if request else ""
            if not title or self.db.one("SELECT id FROM events WHERE request = ?", (request,)):
                continue
            posts = [{k: str(p.get(k) or "")[:500] or None for k in ("platform", "url", "author")}
                     for p in r.get("posts") or [] if isinstance(p, dict)][:200]
            eid = self.db.run("INSERT INTO events (title, created_at, method, origin, started_by, request, social_posts) "
                              "VALUES (?, ?, ?, 'social', ?, ?, ?)",
                              (title, now(), "begun by a person from social media posts", str(r.get("by") or "a person")[:120], request,
                               json.dumps(posts, ensure_ascii=False)))
            self.record.add("event_from_social", str(r.get("by") or "a person")[:120], event=eid, title=title, posts=len(posts))
            made += 1
        numbers = self.db.all("SELECT request, id FROM events WHERE request IS NOT NULL ORDER BY id")
        if numbers and (made or numbers != (self.sb.read_json("outbox/event_numbers.json", default=None) or {}).get("numbers")):
            self.sb.write_json("outbox/event_numbers.json", handover_doc("stage1", "event_numbers", {"numbers": numbers}))
        return made

    def watch_social_events(self) -> None:
        """Looks at the inbox once a second, and works only when the host has brought something new."""
        seen = None
        f = self.sb.path("inbox", "new_events.json")
        while True:
            try:
                at = f.stat().st_mtime_ns if f.exists() else None
                if at != seen:
                    self.take_social_events()
                    seen = at
            except Exception as e:           # a file caught half way through: the next look reads it again
                print("events from social media:", e, flush=True)
            time.sleep(1)

    # -------------------------------------------------- research through Clavis

    def _extract(self, event_id: int, article: dict, page: dict) -> int:
        outlet = self.db.one("SELECT domain FROM outlets WHERE id = ?", (article["outlet_id"],))["domain"]
        reply = self.models.chat("extract", prompts.EXTRACT_SYSTEM,
                                 prompts.extract_user(outlet, page.get("title") or article["headline"], page["text"]),
                                 max_tokens=1800)
        data = parse_json_reply(reply["text"])
        claims = data.get("claims") if isinstance(data, dict) else data
        seen = "\n".join([page.get("title") or "", article.get("headline") or "", page["text"]])   # all the model was shown
        n = 0
        for c in (claims or [])[:12]:
            if not isinstance(c, dict) or not c.get("text"):
                continue
            quote = (c.get("quote") or None)
            if quote and len(quote.split()) > 30:
                quote = " ".join(quote.split()[:30]) + "…"   # short quotes only
            self.db.run("INSERT INTO claims (event_id, article_id, kind, text, number, who, quote, grounded, method, "
                        "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (event_id, article["id"], c.get("type"), str(c["text"])[:600],
                         str(c["number"])[:60] if c.get("number") not in (None, "", "null") else None,
                         str(c.get("who") or "")[:120] or None, quote, 1 if prompts.grounded(c, seen) else 0,
                         reply["model"], now()))
            n += 1
        return n, data if isinstance(data, dict) else {}, reply

    def read_article(self, event_id: int, article: dict) -> dict:
        done = self.db.one("SELECT * FROM reads WHERE article_id = ? AND status = 'done'", (article["id"],))
        if done:
            return done
        try:
            page = self.clavis.read(article["url"])
        except ServiceError as e:
            rid = self.db.run("INSERT INTO reads (article_id, status, error, read_at) VALUES (?, 'failed', ?, ?)",
                              (article["id"], str(e), now()))
            return {"id": rid, "status": "failed", "error": str(e)}
        if page.get("refused") or page.get("error") or not page.get("text"):
            why = page.get("refused") or page.get("error") or page.get("note") or "no text"
            status = "refused" if page.get("refused") else "failed"
            rid = self.db.run("INSERT INTO reads (article_id, status, title, site, note, error, read_at) VALUES "
                              "(?, ?, ?, ?, ?, ?, ?)", (article["id"], status, page.get("title"), page.get("site"),
                                                        page.get("note"), why, now()))
            return {"id": rid, "status": status, "error": why}
        started = time.time()
        try:
            n, data, reply = self._extract(event_id, article, page)
        except (ServiceError, ValueError) as e:   # no model, or an unreadable answer: the page still counts as read
            n, data, reply = 0, {"summary": None}, {"model": "none"}
            page["note"] = ((page.get("note") or "") + f" Claims were not listed automatically ({e}); add them by hand.").strip()
        rid = self.db.run(
            "INSERT INTO reads (article_id, status, title, site, published, authors, characters, links, note, read_at, "
            "summary, wire_credit, model, seconds) VALUES (?, 'done', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (article["id"], page.get("title"), page.get("site"), page.get("published"), Store.dumps(page.get("authors") or []),
             page.get("characters"), Store.dumps([l for l in page.get("links", []) if l.get("outside")][:40]), page.get("note"),
             now(), str(data.get("summary") or "")[:500], str(data.get("wire_credit") or "")[:80] or None, reply["model"],
             round(time.time() - started, 1)))
        if page.get("published") and article.get("time_is") != "page":
            self.db.run("UPDATE articles SET published_at = ?, time_is = 'page' WHERE id = ?", (page["published"], article["id"]))
        return {"id": rid, "status": "done", "claims": n}

    @staticmethod
    def event_window(event, arts) -> tuple[str, str]:
        """The days to search: from a day before the event's first report to two days after its last (never past
        today). Without dates, the two days before the event was found, to today."""
        def when(v):
            try:
                d = datetime.fromisoformat(str(v).replace("Z", "+00:00"))
                return d if d.tzinfo else d.replace(tzinfo=timezone.utc)
            except (TypeError, ValueError):
                return None
        today = datetime.now(timezone.utc)
        dates = [d for d in (when(a["published_at"]) for a in arts) if d]
        if dates:
            start, end = min(dates) - timedelta(days=1), min(max(dates) + timedelta(days=2), today)
        else:
            start, end = (when(event["created_at"]) or today) - timedelta(days=2), today
        return start.strftime("%Y-%m-%d"), max(end, start).strftime("%Y-%m-%d")

    def research(self, event_id: int, extra: int | None = None, per_query: int | None = None) -> dict:
        st = self.settings()
        extra = st["extra_sources"] if extra is None else extra
        per_query = st["found_per_query"] if per_query is None else per_query
        event = self.db.one("SELECT * FROM events WHERE id = ?", (event_id,))
        if not event:
            raise ValueError("event not found")
        arts = self.db.all("SELECT a.* FROM articles a JOIN event_articles ea ON ea.article_id = a.id WHERE ea.event_id = ?",
                           (event_id,))
        out = {"read": 0, "refused": 0, "failed": 0, "extra_found": 0, "errors": []}
        for i, a in enumerate(arts):
            self.progress(i, len(arts) + extra, f"Reading {domain_of(a['url'])}")
            r = self.read_article(event_id, a)
            out["read" if r["status"] == "done" else r["status"]] += 1
            if r.get("error"):
                out["errors"].append(f"{domain_of(a['url'])}: {r['error']}")
        # other outlets' reports of the same event, found through Clavis's news search (no AI in Clavis; the queries are
        # the event's own words): GDELT inside the event's time window, Wikipedia's Current events pages for those days,
        # and the news sitemaps of the outlets Othello follows that are not in the event yet
        out["search_notes"] = []
        try:
            queries = [event["title"]]
            try:
                q = parse_json_reply(self.models.chat("queries", prompts.QUERIES_SYSTEM, f"Event: {event['title']}",
                                                      max_tokens=300)["text"])
                queries = [str(x) for x in (q.get("queries") or [])][:3] or queries
            except Exception:
                pass
            known = {a["url"] for a in arts}
            in_event = sorted({domain_of(a["url"]) for a in arts})
            start, end = self.event_window(event, arts)
            followed = [r["domain"] for r in self.db.all(
                "SELECT DISTINCT o.domain FROM outlets o JOIN articles a ON a.outlet_id = o.id WHERE a.origin = 'feed'")]
            sites = [d for d in followed if d not in in_event][:12]
            outlets = set(in_event)
            found, listed = [], []
            for i, query in enumerate(queries):
                try:
                    res = self.clavis.news(query, start, end, sites if i == 0 else None, in_event, None, per_query)
                except ServiceError as e:
                    if "not found" not in str(e):
                        raise
                    # an older Clavis without the news search: its general search, as before
                    res = self.clavis.search(query, ["gdelt", "hn"], 10)
                if res.get("credit"):
                    out["credit"] = res["credit"]      # GDELT's terms: a citation and a link wherever its data is used
                for name, problem in (res.get("problems") or {}).items():
                    note = f"{name}: {problem}"
                    if note not in out["search_notes"]:
                        out["search_notes"].append(note)
                for r in res.get("results", []):
                    d = domain_of(r.get("url") or "")
                    if not r.get("url") or r["url"] in known or not d or r.get("source") == "wikipedia":
                        continue
                    known.add(r["url"])
                    listed.append(r)       # every report found is listed for the person
                    if d not in outlets:
                        found.append(r)
                        outlets.add(d)     # read automatically: one report per outlet, more voices, not more of one
            for r in listed:
                self.db.run("INSERT OR IGNORE INTO found_reports (event_id, url, title, site, date, date_is, source, language, "
                            "matched_on, copies, credit, found_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                            (event_id, r["url"], r.get("title"), r.get("site") or domain_of(r["url"]), r.get("date"),
                             r.get("date_is"), r.get("source"), r.get("language"), r.get("matched_on"),
                             r.get("same_headline_elsewhere"), r.get("credit"), now()))
            out["listed"] = len(listed)
            for r in found[:extra]:
                aid, _ = self.db.add_article(url=r["url"], headline=r.get("title") or r["url"], domain=domain_of(r["url"]),
                                             outlet_name=r.get("outlet") or r.get("site"), published_at=r.get("date"),
                                             time_is=r.get("date_is") or "search", language=r.get("language"),
                                             source_id=None, origin="research")
                self.db.run("INSERT OR IGNORE INTO event_articles (event_id, article_id, role) VALUES (?, ?, 'research')",
                            (event_id, aid))
                a = self.db.one("SELECT * FROM articles WHERE id = ?", (aid,))
                self.progress(len(arts) + out["extra_found"], len(arts) + extra, f"Reading {domain_of(a['url'])} (found by search)")
                r2 = self.read_article(event_id, a)
                self.db.run("UPDATE found_reports SET article_id = ? WHERE event_id = ? AND url = ?", (aid, event_id, r["url"]))
                out["extra_found"] += 1
                out["read" if r2["status"] == "done" else r2["status"]] += 1
            out["window"] = {"from": start, "to": end}
        except ServiceError as e:
            out["errors"].append(f"search: {e}")
        self.headlines(event_id)
        comparison = self.compare(event_id)
        self.db.run("UPDATE events SET researched_at = ? WHERE id = ?", (now(), event_id))
        self.record.add("event_researched", "system", event=event_id, **{k: v for k, v in out.items() if k != "errors"},
                        conflicts=len(comparison.get("conflicts", [])),
                        limits={"extra_sources": extra, "found_per_query": per_query, "from": st["_from"]})
        out["comparison"] = comparison
        return out

    def read_found(self, found_id: int) -> dict:
        """A person chooses one more of the reports found: it joins the event, is read through Clavis, and the
        outlets are compared again."""
        f = self.db.one("SELECT * FROM found_reports WHERE id = ?", (found_id,))
        if not f:
            raise ValueError("that report is not in the list")
        aid, _ = self.db.add_article(url=f["url"], headline=f["title"] or f["url"], domain=domain_of(f["url"]),
                                     outlet_name=f["site"], published_at=f["date"], time_is=f["date_is"] or "search",
                                     language=f["language"], source_id=None, origin="research")
        self.db.run("INSERT OR IGNORE INTO event_articles (event_id, article_id, role) VALUES (?, ?, 'research')",
                    (f["event_id"], aid))
        self.db.run("UPDATE found_reports SET article_id = ? WHERE id = ?", (aid, found_id))
        self.progress(0, 1, f"Reading {domain_of(f['url'])}")
        r = self.read_article(f["event_id"], self.db.one("SELECT * FROM articles WHERE id = ?", (aid,)))
        self.record.add("found_report_read", "person", event=f["event_id"], url=f["url"], status=r["status"])
        comparison = self.compare(f["event_id"])
        return {"status": r["status"], "error": r.get("error"), "conflicts": len(comparison.get("conflicts", []))}

    # -------------------------------------------------- comparing outlets, and the outlier flags

    def compare(self, event_id: int) -> dict:
        event = self.db.one("SELECT * FROM events WHERE id = ?", (event_id,))
        rows = self.db.all("SELECT c.*, o.domain FROM claims c JOIN articles a ON a.id = c.article_id JOIN outlets o ON "
                           "o.id = a.outlet_id WHERE c.event_id = ? ORDER BY c.id", (event_id,))
        per = defaultdict(list)
        held_back = 0
        for r in rows:
            if r["grounded"] == 0:   # a figure or quote not found in the article is never used to flag an outlet
                held_back += 1
                continue
            per[r["domain"]].append(r)
        if len(per) < 2:
            result = {"agreed": [], "conflicts": [], "only_one": [], "note": "fewer than two outlets could be read"}
            method = "none"
        else:
            try:
                reply = self.models.chat("compare", prompts.COMPARE_SYSTEM, prompts.compare_user(event["title"], per),
                                         max_tokens=3500)
                parsed = parse_json_reply(reply["text"])
                if not (isinstance(parsed, dict) and all(isinstance(parsed.get(k), list) for k in ("agreed", "conflicts", "only_one"))):
                    raise ValueError("the model's answer was cut off or incomplete")   # never shown as "nothing agreed"
                names = {r["domain"]: r["name"] for r in self.db.all(
                    "SELECT domain, name FROM outlets WHERE domain IN (%s)" % ",".join("?" * len(per)), tuple(per))}
                result = prompts.check_comparison(parsed, names)
                method = reply["model"]
            except (ServiceError, ValueError) as e:   # no model: the claims stay side by side for a person to compare
                result = {"agreed": [], "conflicts": [], "only_one": [],
                          "note": f"Not compared automatically ({e}). Each outlet's claims are listed below to compare by hand."}
                method = "none"
            if not isinstance(result, dict):
                result = {"agreed": [], "conflicts": [], "only_one": [], "note": "The model's answer was not in the expected form."}
        if held_back:
            result["held_back"] = held_back
            result["note"] = ((result.get("note") or "") + f" {held_back} claim(s) marked 'check' were left out of this "
                              "comparison, because a figure or quote in them was not found in the article.").strip()
        self.db.run("INSERT OR REPLACE INTO comparisons (event_id, result, method, created_at) VALUES (?, ?, ?, ?)",
                    (event_id, Store.dumps(result), method, now()))
        self.db.run("DELETE FROM flags WHERE event_id = ? AND status = 'open'", (event_id,))
        for c in result.get("conflicts") or []:
            versions = {v.get("outlet"): v.get("says") for v in c.get("versions") or [] if isinstance(v, dict)}
            for outlier in c.get("outliers") or []:
                row = self.db.one("SELECT id FROM outlets WHERE domain = ?", (str(outlier).lower().removeprefix("www."),))
                if not row:
                    continue
                others = "; ".join(f"{o}: {s}" for o, s in versions.items() if o != outlier)
                self.db.run("INSERT INTO flags (event_id, outlet_id, topic, outlet_says, others_say, created_at) VALUES "
                            "(?, ?, ?, ?, ?, ?)", (event_id, row["id"], str(c.get("topic") or "")[:300],
                                                   str(versions.get(outlier) or "")[:600], others[:1500], now()))
        return result

    # -------------------------------------------------- outlet profiles

    def profiles(self) -> list[dict]:
        outlets = self.db.all("SELECT * FROM outlets ORDER BY domain")
        firsts = defaultdict(int)
        for e in self.db.all("SELECT id FROM events"):
            arts = self.db.all("SELECT a.outlet_id, a.published_at FROM articles a JOIN event_articles ea ON ea.article_id = a.id "
                               "WHERE ea.event_id = ? AND a.published_at IS NOT NULL", (e["id"],))
            dated = [(parse_time(a["published_at"]), a["outlet_id"]) for a in arts if parse_time(a["published_at"])]
            if dated:
                firsts[min(dated)[1]] += 1
        agreed = defaultdict(int)
        conflicts = {}   # (event, topic) -> every outlet's version, so a flag can show the others by name
        for comp in self.db.all("SELECT event_id, result FROM comparisons"):
            result = json.loads(comp["result"])
            for c in result.get("conflicts") or []:
                conflicts[(comp["event_id"], str(c.get("topic") or "")[:300])] = [
                    {"outlet": str(v.get("outlet") or ""), "says": v.get("says")} for v in c.get("versions") or [] if isinstance(v, dict)]
            for a in result.get("agreed") or []:
                for o in a.get("outlets") or []:
                    agreed[str(o).lower().removeprefix("www.")] += 1
        out = []
        for o in outlets:
            s = self.db.one(
                "SELECT COUNT(DISTINCT a.id) AS articles, COUNT(DISTINCT ea.event_id) AS events FROM articles a LEFT JOIN "
                "event_articles ea ON ea.article_id = a.id WHERE a.outlet_id = ?", (o["id"],))
                # reads: done, refused by robots.txt, failed
            reads = {r["status"]: r["n"] for r in self.db.all(
                "SELECT r.status, COUNT(*) AS n FROM reads r JOIN articles a ON a.id = r.article_id WHERE a.outlet_id = ? "
                "GROUP BY r.status", (o["id"],))}
            wires = [r["wire_credit"] for r in self.db.all(
                "SELECT DISTINCT r.wire_credit FROM reads r JOIN articles a ON a.id = r.article_id WHERE a.outlet_id = ? "
                "AND r.wire_credit IS NOT NULL", (o["id"],))]
            flags = self.db.all("SELECT f.*, e.title AS event FROM flags f JOIN events e ON e.id = f.event_id WHERE f.outlet_id = ? "
                                "ORDER BY f.id DESC", (o["id"],))
            for f in flags:
                versions = conflicts.get((f["event_id"], f["topic"]))
                if versions:   # the stored text names outlets by web address; this list lets the page use their names
                    f["others"] = [v for v in versions if v["outlet"].lower().removeprefix("www.") != o["domain"]]
            ground = self.db.one("SELECT COUNT(*) AS n, SUM(grounded) AS g FROM claims c JOIN articles a ON a.id = c.article_id "
                                 "WHERE a.outlet_id = ?", (o["id"],))
            # A model's flag is shown at once but counts in the profile only after a person keeps it: in the live
            # test, small models paired claims about different incidents and flagged outlets wrongly.
            kept = [f for f in flags if f["status"] == "confirmed"]
            waiting = [f for f in flags if f["status"] == "open"]
            agree = agreed.get(o["domain"], 0)
            out.append({**o, **s, "first_to_report": firsts.get(o["id"], 0), "reads": reads, "wire_credits": wires,
                        "agreed_points": agree, "outlier_points": len(kept), "flags_to_review": len(waiting),
                        "agreement_rate": round(agree / (agree + len(kept)), 2) if agree + len(kept) else None,
                        "claims": ground["n"], "claims_grounded": ground["g"] or 0, "flags": flags[:50]})
        return out

    # -------------------------------------------------- events for the page

    @staticmethod
    def measure(articles: list[dict], found: list[dict]) -> dict:
        """How widely a story was reported: the different outlets with an article in the event (first to report first),
        and the other outlets Clavis's news search found but that are not read into the event."""
        first: dict[str, tuple] = {}
        times = []
        for a in articles:
            t = parse_time(a.get("published_at"))
            if t:
                times.append(t)
            key = (t is None, t or datetime.max.replace(tzinfo=timezone.utc))
            if a["outlet"] not in first or key < first[a["outlet"]][0]:
                first[a["outlet"]] = (key, a.get("outlet_name"), a.get("country"))
        outlets = [{"domain": d, "name": n, "country": c} for d, (_k, n, c) in sorted(first.items(), key=lambda kv: kv[1][0])]
        site = lambda x: str(x or "").lower().removeprefix("www.")
        others = {site(f.get("site")) for f in found if f.get("site")} - {site(d) for d in first}
        iso = lambda t: t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ") if t else None
        return {"outlet_count": len(outlets), "outlets": outlets, "found_outlets": len(others),
                "first_seen": iso(min(times) if times else None), "last_seen": iso(max(times) if times else None)}

    # -------------------------------------------------- hand-over to Stage 2

    def handover(self) -> dict:
        events = []
        for e in self.db.all("SELECT * FROM events WHERE status = 'open' ORDER BY id"):
            arts = self.db.all("SELECT a.id, a.url, a.headline, a.published_at, a.time_is, o.domain AS outlet, o.name AS outlet_name, "
                               "ea.role FROM articles a "
                               "JOIN outlets o ON o.id = a.outlet_id JOIN event_articles ea ON ea.article_id = a.id "
                               "WHERE ea.event_id = ?", (e["id"],))
            claims = self.db.all("SELECT c.kind, c.text, c.number, c.who, c.quote, c.grounded, o.domain AS outlet, a.url FROM claims c "
                                 "JOIN articles a ON a.id = c.article_id JOIN outlets o ON o.id = a.outlet_id WHERE c.event_id = ?",
                                 (e["id"],))
            comp = self.db.one("SELECT result, method FROM comparisons WHERE event_id = ?", (e["id"],))
            found = self.db.all("SELECT site FROM found_reports WHERE event_id = ?", (e["id"],))
            self.db.dress(arts)
            named = self.titled(e)
            events.append({"id": e["id"], "title": named["title"], "title_original": named["title_original"],
                           "title_language": named["title_language"], **self.measure(arts, found), "researched_at": e["researched_at"],
                           "origin": e["origin"], "started_by": e["started_by"], "started_at": e["created_at"] if e["origin"] else None,
                           "articles": arts, "claims": claims,
                           "comparison": json.loads(comp["result"]) if comp else None,
                           "compared_by": comp["method"] if comp else None})
        profiles = [{k: p[k] for k in ("domain", "name", "owner_group", "country", "country_from", "articles", "events", "first_to_report",
                                       "agreed_points", "outlier_points", "agreement_rate", "wire_credits")}
                    for p in self.profiles()]
        doc = handover_doc("stage1", "events", {"events": events, "outlets": profiles,
                                                "note": "Facts, short quotes and links only: no article text is passed on."})
        self.sb.write_json("outbox/handover.json", doc)
        self.record.add("handover_written", "system", events=len(events))
        self.db.step("handover", {"events": len(events)})
        return {"events": len(events), "file": "outbox/handover.json"}
