"""Stage 3: review and writing.

Stage 3 receives both earlier hand-overs, read-only: Stage 1's (each event's articles, the claims each outlet made and
how the outlets compare) and Stage 2's (the posts a person saved, with their authors, links and readings). It never
contacts a website and holds no article text, because Stage 1 never keeps any.

The steps, as agreed on 24 December 2026:
1. Choose an event and write down your thoughts: a free draft of how you want to approach it, typed or spoken
   with Handy. It guides everything after it.
2. Choose sources and labels: what outlets reported the same way, where they differ, single claims, posts and
   videos. Each gets a label, suggested from Stage 1's comparison, which you can change.
3. Choose what to make (a full story draft, a fact sheet, or both) and write it. A model of your choice writes the
   fact sheet. You write the story, typed or with Handy; when you make both, you choose who writes the story.
4. Check: a writing check (spelling, grammar, clarity) and a citation check, then your own reading. You mark it
   as checked.
5. Export as Markdown, plain text or a web page, always marked as a draft, with author-and-date citations and a
   reference list (cite.py).
"""

from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import threading
import time

from ..common import settings as stage_settings
from ..common.clients import Models, parse_json_reply
from ..common.drafting import begun, note_draft, partial_json, tidy
from ..common.record import Record
from ..common.sandbox import Sandbox
from ..common.text import jaccard, words
from . import cite

SCHEMA = """
CREATE TABLE IF NOT EXISTS pieces (event_id INTEGER PRIMARY KEY, notes TEXT NOT NULL DEFAULT '', notes_input TEXT,
  make TEXT, story_writer TEXT, updated_at TEXT, updated_by TEXT);
CREATE TABLE IF NOT EXISTS sources (id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL, n INTEGER NOT NULL, key TEXT NOT NULL,
  kind TEXT NOT NULL, text TEXT NOT NULL, detail TEXT NOT NULL, refs TEXT NOT NULL, label TEXT NOT NULL,
  label_suggested TEXT, removed INTEGER NOT NULL DEFAULT 0, added_by TEXT, added_at TEXT,
  UNIQUE (event_id, key), UNIQUE (event_id, n));
CREATE TABLE IF NOT EXISTS ref_edits (event_id INTEGER NOT NULL, ref TEXT NOT NULL, author TEXT, date TEXT, by TEXT, at TEXT,
  PRIMARY KEY (event_id, ref));
CREATE TABLE IF NOT EXISTS versions (id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL, doc TEXT NOT NULL, no INTEGER NOT NULL,
  body TEXT NOT NULL, method TEXT NOT NULL, model TEXT, note TEXT, assisted TEXT, by TEXT NOT NULL, at TEXT NOT NULL,
  UNIQUE (event_id, doc, no));
CREATE TABLE IF NOT EXISTS checks (event_id INTEGER NOT NULL, doc TEXT NOT NULL, version_id INTEGER NOT NULL,
  result TEXT NOT NULL, suggestions TEXT NOT NULL, model TEXT, model_note TEXT, at TEXT NOT NULL, PRIMARY KEY (event_id, doc));
CREATE TABLE IF NOT EXISTS checked (event_id INTEGER NOT NULL, doc TEXT NOT NULL, version_id INTEGER NOT NULL,
  by TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY (event_id, doc));
CREATE TABLE IF NOT EXISTS exports (id INTEGER PRIMARY KEY, event_id INTEGER NOT NULL, format TEXT NOT NULL, file TEXT NOT NULL,
  versions TEXT NOT NULL, by TEXT NOT NULL, at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS model_picks (event_id INTEGER NOT NULL, task TEXT NOT NULL, model TEXT NOT NULL, by TEXT, at TEXT,
  PRIMARY KEY (event_id, task));
"""
PICKABLE = {"fact_sheet": "the fact sheet", "story_draft": "the story draft"}

DOCS = {"factsheet": "Fact sheet", "story": "Story"}
MAKES = ("story", "factsheet", "both")
INPUTS = ("typed", "dictated", "mixed")
MAX_BODY, MAX_NOTES = 60_000, 20_000
# what Stage 1 says beside each source: its English, its language and its outlet's country
SAID = ("headline_en", "headline_language", "headline_code", "language_from", "translated_by", "translation_note", "country", "country_from")
CREDIT = ("Facts are credited to the outlets that reported them, and posts to their authors. Follow each link to read "
          "the original work.")

LABEL_RULES = (
    "Respect each source's label. 'Two or more independent sources': it may be stated as reported fact, with "
    "attribution. 'Single source': name the outlet in the sentence ('according to ...'). 'Conflicting accounts': set "
    "out the accounts side by side without choosing between them. 'Social media, not confirmed': present it as "
    "something said on social media that is not confirmed.")

FACT_SYSTEM = f"""You write a fact sheet for a journalist about one news event. Use only the numbered sources below:
claims news outlets reported and posts people made on social media. You have seen nothing else.
Rules:
1. Every summary, fact, account and social media item lists the numbers of the sources that support it.
2. Do not invent names, figures, dates, quotes or details. Anything not known goes under open questions.
3. {LABEL_RULES} Put conflicting accounts under differences, one account per outlet. Put posts under social media.
4. Follow the writer's notes: they decide what the fact sheet focuses on.
5. Keep any quote short (25 words at most), in quotation marks, exactly as given.
Return JSON: {{"headline": "a plain, neutral title", "summary": {{"text": "two or three sentences", "sources": [numbers]}},
"facts": [{{"text": "one sentence", "sources": [numbers]}}], "differences": [{{"topic": "...", "accounts":
[{{"says": "which outlet says what", "sources": [numbers]}}]}}], "on_social_media": [{{"text": "...", "sources": [numbers]}}],
"open_questions": ["..."]}}"""

STORY_SYSTEM = f"""You help a journalist write a news story draft.
1. Use only the facts in the numbered sources and the fact sheet below. You have not seen anything else.
2. End every sentence that states a fact with the numbers of its sources in square brackets, before the full stop,
   for example: "Two shelters opened [1]." When the sentence names the outlet or author, put the mark straight after
   the name instead: "BBC News [2] reported that ...".
3. Do not invent names, figures, dates, quotes or details. If something is not known, leave it out or say so.
   Do not add your own opinion, analysis, background or conclusions (such as what the events "show", "raise" or
   "underscore"): every sentence must report something from the sources and carry its mark. A story of five cited
   sentences is better than one of ten with comment added.
4. {LABEL_RULES}
5. Follow the writer's notes: they decide the focus and the angle of the story.
6. Keep any quote short (25 words at most), in quotation marks, exactly as given.
7. Write up to about 400 words: fewer if the sources say less. Start with a headline on its own line, then the story. Add no comments about yourself or
   these instructions."""

WRITING_SYSTEM = """You are a careful copy editor. Suggest corrections to spelling, grammar and punctuation, and changes
that make a sentence clearer. Do not change facts, names, figures, dates or anything inside quotation marks, and keep
every citation mark such as [3] exactly as it is. Copy the words to change exactly as they appear in the text (about 12
words at most). Suggest at most 12 changes; if the text is fine, return an empty list.
Return JSON: {"suggestions": [{"original": "...", "replacement": "...", "kind": "spelling|grammar|punctuation|clarity",
"why": "a short reason"}]}"""


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


ONLY_SOCIAL = ("This event began from social media posts, and no news report of it had been found when this was written. A post "
               "is not news evidence: nothing here has been confirmed by an outlet.")


def _h(*parts) -> str:
    return hashlib.sha1("\x1f".join(str(p) for p in parts).encode()).hexdigest()[:12]


def platform_of(url: str, given: str | None = None) -> str:
    if given:
        return given
    from ..stage2.core import platform_and_handle
    return platform_and_handle(url)[0]


class Stage3:
    def __init__(self, sb: Sandbox, record: Record, models: Models, progress=None, who=None, live=None):
        self.sb, self.record, self.models = sb, record, models
        self.progress = progress or (lambda *a: None)
        self.live = live or (lambda text: None)      # what a model has written so far, for the page to show
        self.who = who or (lambda: "a person")      # the person signed in, as the host told this stage
        self.db_path = sb.path("data", "stage3.sqlite3")
        self._local = threading.local()
        self.conn().executescript(SCHEMA)

    # -------------------------------------------------- the database

    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.db_path, timeout=30)
            c.row_factory = sqlite3.Row
            self._local.c = c
        return c

    def q(self, sql, args=()):
        return [dict(r) for r in self.conn().execute(sql, args).fetchall()]

    def one(self, sql, args=()):
        rows = self.q(sql, args)
        return rows[0] if rows else None

    def x(self, sql, args=()):
        c = self.conn()
        cur = c.execute(sql, args)
        c.commit()
        return cur.lastrowid

    # -------------------------------------------------- the two hand-overs

    def inbox1(self) -> dict:
        return self.sb.read_json("inbox/stage1.json", default=None) or {"events": [], "outlets": [], "missing": True}

    def inbox2(self) -> dict:
        return self.sb.read_json("inbox/stage2.json", default=None) or {"events": [], "missing": True}

    def event(self, eid: int) -> dict:
        e = next((e for e in self.inbox1()["events"] if e["id"] == eid), None)
        if e is None:
            raise ValueError(f"There is no event {eid} from Stage 1.")
        return e

    @staticmethod
    def only_social(e: dict) -> bool:
        """Did this event begin from social media, with no news report of it found so far?"""
        return e.get("origin") == "social" and not e.get("articles")

    def social(self, eid: int) -> dict:
        return next((e for e in self.inbox2()["events"] if e["id"] == eid), None) or {"posts": [], "brief": None}

    def posts(self, eid: int) -> list[dict]:
        out = []
        for p in self.social(eid).get("posts") or []:
            if str(p.get("url") or "").startswith(("http://", "https://")):
                # a comment has the address of the post above it, so its words are part of its name: the two never mix
                ref = "p:" + p["url"] + ("#comment:" + _h(p.get("author"), p.get("excerpt")) if p.get("comment_on") else "")
                out.append({**p, "platform": platform_of(p["url"], p.get("platform")), "ref": ref})
        return out

    def namer(self):
        names: dict[str, str] = {}
        inbox = self.inbox1()
        for o in inbox.get("outlets") or []:
            if o.get("domain") and o.get("name"):
                names[o["domain"].lower().removeprefix("www.")] = o["name"]
        for e in inbox["events"]:
            for o in e.get("outlets") or []:
                if o.get("domain") and o.get("name"):
                    names.setdefault(o["domain"].lower().removeprefix("www."), o["name"])
            for a in e.get("articles") or []:
                if a.get("outlet") and a.get("outlet_name"):
                    names.setdefault(a["outlet"].lower().removeprefix("www."), a["outlet_name"])
        return lambda d: names.get(str(d or "").lower().removeprefix("www."), d)

    def owners(self) -> dict[str, str]:
        """The owner a person entered for each outlet in Stage 1's outlet profiles (outlets with none are left out)."""
        return {o["domain"]: o["owner_group"] for o in self.inbox1().get("outlets") or []
                if o.get("domain") and str(o.get("owner_group") or "").strip()}

    def groups(self):
        """An outlet's owner group (outlets in one group count once). An outlet with no owner entered counts as its own."""
        g = self.owners()
        return lambda d: g.get(d, d)

    def events(self) -> list[dict]:
        from ..stage2.core import Stage2
        posts = {e["id"]: len(e.get("posts") or []) for e in self.inbox2()["events"]}
        out = []
        for e in self.inbox1()["events"]:
            m = Stage2.measured(e)
            out.append({"id": e["id"], "title": e["title"], "title_original": e.get("title_original"),
                        "title_language": e.get("title_language"), **m, "claims": len(e.get("claims") or []),
                        "compared": bool(e.get("comparison")), "only_social": self.only_social(e), "posts": posts.get(e["id"], 0), "piece": self.summary(e["id"])})
        out.sort(key=lambda e: (e.get("last_seen") or "", e["id"]), reverse=True)   # newest first, as in Stages 1 and 2
        return out

    # -------------------------------------------------- works that can be cited (articles and posts)

    def refs(self, eid: int) -> dict[str, dict]:
        e = self.event(eid)
        nm = self.namer()
        out: dict[str, dict] = {}
        for a in e.get("articles") or []:
            key = "a:" + a["url"]
            out[key] = {"key": key, "kind": "article", "author": nm(a.get("outlet")) or None, "date": a.get("published_at"),
                        "title": a.get("headline") or a["url"], "title_en": a.get("headline_en"), "site": None, "url": a["url"],
                        "outlet": a.get("outlet"), **{k: a.get(k) for k in SAID}}
        for p in self.posts(eid):
            key = p["ref"]
            if key in out:
                continue
            plat, on = p["platform"], p.get("comment_on")
            kind = cite.DESCRIPTIONS.get(plat, "Post")
            if on:
                kind = f"Comment on the {'video' if plat in ('tiktok', 'youtube') else 'post'}" + (f" “{on['title']}”" if on.get("title") else "")
            out[key] = {"key": key, "kind": "post", "author": p.get("author"), "date": p.get("posted_at"),
                        "title": p.get("excerpt") or p.get("title") or "", "site": cite.SITES.get(plat, plat),
                        "description": kind, "url": p["url"], "platform": plat,
                        "retrieved": p.get("saved_at"), "video": plat in ("tiktok", "youtube") and not on}
        for ed in self.q("SELECT * FROM ref_edits WHERE event_id = ?", (eid,)):
            if ed["ref"] in out:
                r = out[ed["ref"]]
                if ed["author"] and r["kind"] == "article" and ed["author"] != r["author"]:
                    r["site"] = r["author"]        # the reporter is the author; the outlet becomes the site, as APA has it
                if ed["author"]:
                    r["author"] = ed["author"]
                if ed["date"]:
                    out[ed["ref"]]["date"] = ed["date"]
                out[ed["ref"]]["edited"] = True
        return out

    def edit_ref(self, eid: int, ref: str, author: str | None, date: str | None) -> dict:
        if ref not in self.refs(eid):
            raise ValueError("That work is not part of this event.")
        author = " ".join(str(author or "").split())[:120] or None
        date = str(date or "").strip()[:10] or None
        if date and not re.fullmatch(r"\d{4}(-\d{2}(-\d{2})?)?", date):
            raise ValueError("Give the date as year-month-day, for example 2026-12-24.")
        self.x("INSERT OR REPLACE INTO ref_edits (event_id, ref, author, date, by, at) VALUES (?, ?, ?, ?, ?, ?)",
               (eid, ref, author, date, self.who(), now()))
        self.record.add("reference_edited", self.who(), event=eid, ref=ref, author=author, date=date)
        return self.refs(eid)[ref]

    # -------------------------------------------------- what can be chosen as a source

    def options(self, eid: int) -> list[dict]:
        e = self.event(eid)
        nm, group, refs, owned = self.namer(), self.groups(), self.refs(eid), self.owners()
        notes = (self.piece(eid) or {}).get("notes") or ""
        # an outlet the comparing model misspelt is matched to the address it was given, as Stage 1 now does itself
        # (comparisons saved before that fix still carry the slip)
        from ..stage1.prompts import check_comparison
        known = {o["domain"]: o.get("name") for o in e.get("outlets") or [] if o.get("domain")}
        known.update({a["outlet"]: nm(a["outlet"]) for a in e.get("articles") or [] if a.get("outlet")})
        comp = check_comparison(e.get("comparison"), known) if e.get("comparison") else {}
        by_outlet: dict[str, list[str]] = {}
        for a in e.get("articles") or []:
            by_outlet.setdefault(a.get("outlet"), []).append("a:" + a["url"])
        said: dict[str, list[set]] = {}
        for c in e.get("claims") or []:
            said.setdefault("a:" + str(c.get("url")), []).append(set(words(" ".join(str(c.get(k) or "") for k in ("text", "number", "quote")))))

        def outlet_refs(outlets, text="", per_outlet=None):
            """The article behind each outlet's account: where an outlet published several articles on the event, the
            one whose claims match the point best (all of them when none matches clearly)."""
            out = []
            for o in outlets:
                arts = by_outlet.get(o, [])
                if len(arts) > 1:
                    ws = set(words(text + " " + ((per_outlet or {}).get(o) or "")))
                    scores = {k: max([jaccard(ws, cw) for cw in said.get(k, [])] or [0]) for k in arts}
                    best = max(scores.values())
                    if best >= 0.2:
                        arts = [k for k in arts if scores[k] == best][:1]
                out += arts
            return out
        opts: list[dict] = []
        agreed = []
        for it in comp.get("agreed") or []:
            outlets = [o for o in dict.fromkeys(it.get("outlets") or []) if o]
            independent = len({group(o) for o in outlets})
            label = "two_plus_independent" if independent >= 2 else "single_source"
            # where no owner was entered, an outlet counts as its own owner: the page says so beside the label
            missing = [nm(o) for o in outlets if o not in owned]
            agreed.append((set(words(it.get("claim", ""))), set(outlets), label, missing))
            opts.append({"key": "agreed:" + _h(it.get("claim")), "kind": "agreed", "text": it.get("claim") or "",
                         "detail": {"outlets": outlets, "outlet_names": [nm(o) for o in outlets], "independent": independent,
                                    "owners_missing": missing},
                         "refs": outlet_refs(outlets, it.get("claim") or ""), "label_suggested": label})
        conflicts = []
        for it in comp.get("conflicts") or []:
            versions = [{"outlet": v.get("outlet"), "outlet_name": nm(v.get("outlet")), "says": v.get("says")}
                        for v in it.get("versions") or []]
            outlets = [v["outlet"] for v in versions if v["outlet"]]
            conflicts.append((set(words(it.get("topic", "") + " " + " ".join(str(v["says"]) for v in versions))), set(outlets)))
            opts.append({"key": "conflict:" + _h(it.get("topic")), "kind": "conflict", "text": it.get("topic") or "",
                         "detail": {"versions": versions, "outliers": it.get("outliers") or []},
                         "refs": outlet_refs(outlets, it.get("topic") or "", {v["outlet"]: str(v["says"]) for v in versions}),
                         "label_suggested": "conflicting"})
        for it in comp.get("only_one") or []:
            o = it.get("outlet")
            opts.append({"key": "only:" + _h(o, it.get("claim")), "kind": "only_one", "text": it.get("claim") or "",
                         "detail": {"outlet": o, "outlet_name": nm(o)}, "refs": outlet_refs([o], it.get("claim") or ""),
                         "label_suggested": "single_source"})
        for c in e.get("claims") or []:
            ws, o = set(words(c.get("text", ""))), c.get("outlet")
            label, missing = "single_source", []
            if any(o in outs and jaccard(ws, cw) >= 0.2 for cw, outs in conflicts):
                label = "conflicting"
            else:
                label, missing = next(((lab, mis) for aw, outs, lab, mis in agreed if o in outs and jaccard(ws, aw) >= 0.35),
                                      (label, missing))
            key = "a:" + str(c.get("url"))
            opts.append({"key": "claim:" + _h(c.get("url"), c.get("text")), "kind": "claim", "text": c.get("text") or "",
                         "detail": {"outlet": o, "outlet_name": nm(o), "quote": c.get("quote"), "number": c.get("number"),
                                    "owners_missing": missing,
                                    "who": c.get("who"), "claim_kind": c.get("kind"), "grounded": c.get("grounded")},
                         "refs": [key] if key in refs else [], "label_suggested": label})
        for p in self.posts(eid):
            r = p.get("reading") or {}
            words_ = p.get("excerpt") or p.get("title") or ""
            opts.append({"key": "post:" + _h(p["url"], words_), "kind": "post", "text": words_ or "(no words saved)",
                         "detail": {"author": p.get("author"), "platform": p["platform"],
                                    "site": cite.SITES.get(p["platform"], p["platform"]), "url": p["url"],
                                    "video": p["platform"] in ("tiktok", "youtube") and not p.get("comment_on"), "comment_on": p.get("comment_on"), "stance": r.get("stance"),
                                    "perspective": r.get("perspective"), "firsthand": r.get("firsthand"),
                                    "excerpt": words_},
                         "refs": [p["ref"]], "label_suggested": "social_unconfirmed"})
        for a in e.get("articles") or []:
            opts.append({"key": "article:" + a["url"], "kind": "article", "text": a.get("headline_en") or a.get("headline") or a["url"],
                         "detail": {"outlet": a.get("outlet"), "outlet_name": nm(a.get("outlet")), "headline": a.get("headline"), **{k: a.get(k) for k in SAID},
                                    "published_at": a.get("published_at")},
                         "refs": ["a:" + a["url"]], "label_suggested": "single_source"})
        for o in opts:
            o["matches_notes"] = bool(notes.strip()) and cite.matches_notes(notes, self.visible(o), e.get("title") or "", o["kind"])
        return opts

    @staticmethod
    def visible(o: dict) -> str:
        """The words the page shows for something you can cite: its text, the outlets or author named, each outlet's
        version and any quote. Othello's own field names are never part of it."""
        d = o.get("detail") or {}
        parts = [o.get("text") or "", d.get("outlet_name") or "", d.get("author") or "", d.get("quote") or "",
                 d.get("who") or "", " ".join(d.get("outlet_names") or [])]
        parts += [f"{v.get('outlet_name') or ''} {v.get('says') or ''}" for v in d.get("versions") or []]
        return " ".join(str(x) for x in parts)

    # -------------------------------------------------- the piece: notes, plan, sources

    def piece(self, eid: int) -> dict | None:
        return self.one("SELECT * FROM pieces WHERE event_id = ?", (eid,))

    def _ensure(self, eid: int) -> None:
        self.event(eid)
        self.x("INSERT OR IGNORE INTO pieces (event_id, updated_at, updated_by) VALUES (?, ?, ?)", (eid, now(), self.who()))

    def save_notes(self, eid: int, notes: str, method: str, drafted_by: str | None = None) -> dict:
        if method not in INPUTS:
            raise ValueError("Say how the notes were given: typed, spoken with Handy, or both.")
        self._ensure(eid)
        notes = str(notes or "")[:MAX_NOTES]
        self.x("UPDATE pieces SET notes = ?, notes_input = ?, updated_at = ?, updated_by = ? WHERE event_id = ?",
               (notes, method, now(), self.who(), eid))
        self.record.add("notes_saved", self.who(), event=eid, words=len(notes.split()), input=method,
                        **begun({"drafted_by": drafted_by}))
        return self.piece(eid)

    def save_plan(self, eid: int, make: str | None, writer: str | None) -> dict:
        if make not in MAKES:
            raise ValueError("Choose a full story draft, a fact sheet, or both.")
        if make == "both" and writer not in ("person", "model"):
            raise ValueError("Choose who writes the story: you, or a model.")
        writer = {"story": "person", "factsheet": None}.get(make, writer)
        self._ensure(eid)
        self.x("UPDATE pieces SET make = ?, story_writer = ?, updated_at = ?, updated_by = ? WHERE event_id = ?",
               (make, writer, now(), self.who(), eid))
        self.record.add("plan_chosen", self.who(), event=eid, make=make, story_writer=writer)
        return self.piece(eid)

    def sources(self, eid: int, include_removed: bool = True) -> list[dict]:
        current = self.refs(eid)
        out = []
        for s in self.q("SELECT * FROM sources WHERE event_id = ?" + ("" if include_removed else " AND removed = 0")
                        + " ORDER BY n", (eid,)):
            s["detail"] = json.loads(s["detail"])
            s["refs"] = [current.get(r["key"], r) for r in json.loads(s["refs"])]
            s["label_name"] = cite.LABELS.get(s["label"], s["label"])
            out.append(s)
        return out

    def add_source(self, eid: int, key: str) -> dict:
        if not str((self.piece(eid) or {}).get("notes") or "").strip():
            raise ValueError("Save your thoughts first (step 1). Sources come after them.")
        self._ensure(eid)
        old = self.one("SELECT * FROM sources WHERE event_id = ? AND key = ?", (eid, key))
        if old:
            self.x("UPDATE sources SET removed = 0 WHERE id = ?", (old["id"],))
            self.record.add("source_restored", self.who(), event=eid, n=old["n"])
            return {"n": old["n"]}
        opt = next((o for o in self.options(eid) if o["key"] == key), None)
        if opt is None:
            raise ValueError("That source is no longer in the hand-overs. Reload the page.")
        refs = self.refs(eid)
        n = (self.one("SELECT MAX(n) AS m FROM sources WHERE event_id = ?", (eid,)) or {}).get("m") or 0
        self.x("INSERT INTO sources (event_id, n, key, kind, text, detail, refs, label, label_suggested, added_by, added_at) "
               "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
               (eid, n + 1, key, opt["kind"], opt["text"], json.dumps(opt["detail"], ensure_ascii=False),
                json.dumps([refs[k] for k in opt["refs"] if k in refs], ensure_ascii=False), opt["label_suggested"],
                opt["label_suggested"], self.who(), now()))
        self.record.add("source_chosen", self.who(), event=eid, n=n + 1, kind=opt["kind"], label=opt["label_suggested"])
        return {"n": n + 1}

    def remove_source(self, eid: int, n: int) -> None:
        self.x("UPDATE sources SET removed = 1 WHERE event_id = ? AND n = ?", (eid, n))
        self.record.add("source_removed", self.who(), event=eid, n=n)

    def set_label(self, eid: int, n: int, label: str) -> None:
        if label not in cite.LABELS:
            raise ValueError("unknown label")
        self.x("UPDATE sources SET label = ? WHERE event_id = ? AND n = ?", (label, eid, n))
        self.record.add("label_changed", self.who(), event=eid, n=n, label=label)

    def cite_map(self, eid: int) -> dict[int, list[dict]]:
        return {s["n"]: s["refs"] for s in self.sources(eid, include_removed=False)}

    # -------------------------------------------------- versions of each document

    def versions(self, eid: int, doc: str) -> list[dict]:
        rows = self.q("SELECT * FROM versions WHERE event_id = ? AND doc = ? ORDER BY no DESC", (eid, doc))
        for r in rows:
            r["assisted"] = json.loads(r["assisted"]) if r["assisted"] else {}
        return rows

    def latest(self, eid: int, doc: str) -> dict | None:
        v = self.versions(eid, doc)
        return v[0] if v else None

    def save_version(self, eid: int, doc: str, body: str, method: str, *, model: str | None = None, note: str = "",
                     assisted: dict | None = None) -> dict:
        if doc not in DOCS:
            raise ValueError("unknown document")
        if method not in INPUTS + ("model", "restored"):
            raise ValueError("Say how the text was given: typed, spoken with Handy, or both.")
        body = str(body or "")
        if len(body) > MAX_BODY:
            raise ValueError(f"The text is longer than {MAX_BODY:,} characters.")
        self._ensure(eid)
        last = self.latest(eid, doc)
        if last and last["body"] == body and method != "model":
            return {**last, "unchanged": True}
        no = (last["no"] if last else 0) + 1
        clean = {k: int(v) for k, v in (assisted or {}).items() if k in ("rules", "model") and int(v or 0) > 0}
        vid = self.x("INSERT INTO versions (event_id, doc, no, body, method, model, note, assisted, by, at) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                     (eid, doc, no, body, method, model, str(note or "")[:500], json.dumps(clean) if clean else None,
                      self.who(), now()))
        self.record.add("version_saved", self.who(), event=eid, doc=doc, no=no, method=method, model=model,
                        accepted_suggestions=clean or None)
        return self.one("SELECT * FROM versions WHERE id = ?", (vid,))

    def restore(self, eid: int, doc: str, version_id: int) -> dict:
        v = self.one("SELECT * FROM versions WHERE id = ? AND event_id = ? AND doc = ?", (version_id, eid, doc))
        if not v:
            raise ValueError("no such version")
        return self.save_version(eid, doc, v["body"], "restored", note=f"restored from version {v['no']}")

    # -------------------------------------------------- checks

    def check(self, eid: int, doc: str) -> dict:
        v = self.latest(eid, doc)
        if not v:
            raise ValueError("Save the text first.")
        st = self.settings()
        result = cite.citation_check(v["body"], self.sources(eid), long_quote=st["long_quote"])
        rules = cite.writing_rules(v["body"], long_sentence=st["long_sentence"])
        self.x("INSERT OR REPLACE INTO checks (event_id, doc, version_id, result, suggestions, model, model_note, at) "
               "VALUES (?, ?, ?, ?, ?, NULL, NULL, ?)",
               (eid, doc, v["id"], json.dumps(result, ensure_ascii=False), json.dumps(rules, ensure_ascii=False), now()))
        self.record.add("checks_run", self.who(), event=eid, doc=doc, version=v["no"], errors=len(result["errors"]),
                        warnings=len(result["warnings"]), suggestions=len(rules),
                        limits={"long_sentence": st["long_sentence"], "long_quote": st["long_quote"], "from": st["_from"]})
        return self.last_check(eid, doc)

    def last_check(self, eid: int, doc: str) -> dict | None:
        c = self.one("SELECT * FROM checks WHERE event_id = ? AND doc = ?", (eid, doc))
        if not c:
            return None
        v = self.latest(eid, doc)
        return {"version_id": c["version_id"], "current": bool(v and v["id"] == c["version_id"]),
                "citations": json.loads(c["result"]), "suggestions": json.loads(c["suggestions"]), "model": c["model"],
                "model_note": c["model_note"], "at": c["at"]}

    def model_check(self, eid: int, doc: str) -> dict:
        """The writing check by a model: spelling, grammar, punctuation and clarity. A suggestion that would change a
        citation mark, a figure, quoted words or a name is left out (cite.keep_suggestion)."""
        last = self.last_check(eid, doc)
        if not last or not last["current"]:
            last = self.check(eid, doc)
        v = self.latest(eid, doc)
        self.progress(0, 1, "A model is reading the text")
        reply = self.models.chat("writing_check", WRITING_SYSTEM, v["body"], max_tokens=1500)
        body = parse_json_reply(reply["text"])
        items = body.get("suggestions") if isinstance(body, dict) else body if isinstance(body, list) else None
        if not isinstance(items, list):
            raise ValueError("the model did not answer in the expected form")
        kept, left_out = [], []
        for s in items:
            if not isinstance(s, dict):
                continue
            ok, why = cite.keep_suggestion(v["body"], s)
            if ok:
                kept.append({"kind": str(s.get("kind") or "wording")[:20], "offset": v["body"].find(s["original"]),
                             "original": s["original"], "replacement": s["replacement"], "why": str(s.get("why") or "")[:200],
                             "by": "model"})
            else:
                left_out.append(why)
        note = (f"{len(left_out)} suggestion{'s were' if len(left_out) != 1 else ' was'} left out because "
                + "; ".join(sorted(set(left_out))) + ".") if left_out else None
        merged = sorted(last["suggestions"] + kept, key=lambda s: s["offset"])
        self.x("UPDATE checks SET suggestions = ?, model = ?, model_note = ? WHERE event_id = ? AND doc = ?",
               (json.dumps(merged, ensure_ascii=False), reply["model"], note, eid, doc))
        self.record.add("writing_check_by_model", self.who(), event=eid, doc=doc, model=reply["model"], kept=len(kept),
                        left_out=len(left_out))
        return {"kept": len(kept), "left_out": len(left_out)}

    def mark_checked(self, eid: int, doc: str) -> dict:
        v = self.latest(eid, doc)
        if not v:
            raise ValueError("There is no text to mark as checked.")
        last = self.last_check(eid, doc)
        if not last or not last["current"]:
            last = self.check(eid, doc)
        if last["citations"]["errors"]:
            raise ValueError("Fix the citation errors first: " + " ".join(e["text"] for e in last["citations"]["errors"][:3]))
        self.x("INSERT OR REPLACE INTO checked (event_id, doc, version_id, by, at) VALUES (?, ?, ?, ?, ?)",
               (eid, doc, v["id"], self.who(), now()))
        self.record.add("marked_checked", self.who(), event=eid, doc=doc, version=v["no"],
                        warnings=len(last["citations"]["warnings"]))
        return self.checked(eid, doc)

    def checked(self, eid: int, doc: str) -> dict | None:
        c = self.one("SELECT * FROM checked WHERE event_id = ? AND doc = ?", (eid, doc))
        if not c:
            return None
        v = self.latest(eid, doc)
        return {**c, "current": bool(v and v["id"] == c["version_id"])}

    # -------------------------------------------------- the models: fact sheet and story draft

    def _listing(self, eid: int) -> str:
        lines = []
        for s in self.sources(eid, include_removed=False):
            d = s["detail"]
            lines.append(f"[{s['n']}] Label: {s['label_name']}")
            if s["kind"] == "agreed":
                lines.append(f"    Reported the same way by {', '.join(d.get('outlet_names') or [])}: {s['text']}")
            elif s["kind"] == "conflict":
                lines.append(f"    Outlets differ on: {s['text']}")
                lines += [f"      {v['outlet_name']} says: {v['says']}" for v in d.get("versions") or []]
            elif s["kind"] in ("only_one", "claim"):
                lines.append(f"    {d.get('outlet_name')} reported: {s['text']}")
                if d.get("quote"):
                    lines.append(f"    Quote ({d.get('who') or 'speaker not given'}): \"{d['quote']}\"")
            elif s["kind"] == "post":
                what = "Video" if d.get("video") else "Post"
                lines.append(f"    {what} on {d.get('site')} by {d.get('author') or 'an unknown author'}: \"{s['text'][:600]}\"")
                if d.get("perspective") or d.get("stance"):
                    lines.append(f"    How it was read: {d.get('stance') or ''}; {d.get('perspective') or ''}"
                                 + ("; says they saw it" if d.get("firsthand") else ""))
            elif s["kind"] == "article":
                lines.append(f"    Article by {d.get('outlet_name')}: \"{s['text']}\"")
            for r in s["refs"][:6]:
                lines.append(f"    Work: {cite.name(r)}, {cite.year(r)}, {r.get('url')}")
        return "\n".join(lines)

    def _need_sources(self, eid: int) -> None:
        if not self.sources(eid, include_removed=False):
            raise ValueError("Choose at least one source first (step 2).")

    # -------------------------------------------------- which model writes: the person's pick, or Settings' choice

    def settings(self) -> dict:
        """This stage's settings as an admin chose them (the tested values if Settings cannot be read)."""
        return stage_settings.read(self.models, "stage3")

    def picks(self, eid: int) -> dict:
        return {r["task"]: {"model": r["model"], "by": r["by"], "at": r["at"]}
                for r in self.q("SELECT * FROM model_picks WHERE event_id = ?", (eid,))}

    def pick_model(self, eid: int, task: str, model: str | None) -> dict:
        """Whoever writes picks the model for the fact sheet or the story draft, from the models already set up.
        An empty pick goes back to the model chosen in Settings."""
        if task not in PICKABLE:
            raise ValueError("A model can be picked for the fact sheet or the story draft only.")
        self._ensure(eid)
        model = str(model or "").strip()
        if model and not self.settings()["writers_pick"]:
            raise ValueError("An admin has turned off picking another model, in Settings (3 · Review and writing). "
                             "Step 3 uses the model chosen there.")
        if not model:
            self.x("DELETE FROM model_picks WHERE event_id = ? AND task = ?", (eid, task))
        else:
            try:
                ids = {c["id"] for c in self.models.info().get("choices") or []}
            except Exception as e:
                raise ValueError(f"Othello could not list the models that are set up: {e}")
            if model not in ids:
                raise ValueError(f"The model {model} is not set up. Choose one from the list, or ask an admin to set it up in Settings.")
            self.x("INSERT OR REPLACE INTO model_picks (event_id, task, model, by, at) VALUES (?, ?, ?, ?, ?)",
                   (eid, task, model, self.who(), now()))
        self.record.add("model_picked", self.who(), event=eid, task=task, model=model or "the Settings choice")
        return self.picks(eid)

    def picked(self, eid: int, task: str) -> str | None:
        return (self.picks(eid).get(task) or {}).get("model")

    def can_write_fact_sheet(self, eid: int) -> dict:
        p = self.piece(eid) or {}
        if p.get("make") not in ("factsheet", "both"):
            raise ValueError("Choose to make a fact sheet first (step 3).")
        self._need_sources(eid)
        return p

    def can_draft_story(self, eid: int) -> dict:
        p = self.piece(eid) or {}
        if not (p.get("make") == "both" and p.get("story_writer") == "model"):
            raise ValueError("A model drafts the story only when you make both and choose a model to write the story "
                             "(step 3). Otherwise you write it.")
        self._need_sources(eid)
        return p

    def _note(self, words: str) -> None:
        self.progress(0, 0, words)

    def _cut_off(self, reply: dict) -> str:
        return (" The model reached its length limit, so the end is missing. Finish it yourself, or write it again."
                if reply.get("cut_off") else "")

    def fact_sheet(self, eid: int) -> dict:
        p = self.can_write_fact_sheet(eid)
        e = self.event(eid)
        self.progress(0, 1, "A model is writing the fact sheet")
        user = (f"Event: {e['title']}\n\nSources:\n{self._listing(eid)}\n\nThe writer's notes:\n"
                f"{(p.get('notes') or '').strip() or '(none: write a neutral fact sheet)'}")
        reply = self.models.chat("fact_sheet", FACT_SYSTEM, user, max_tokens=2000, on_note=self._note,
                                 on_text=lambda t: self.live(self.live_fact_sheet(t)), **self._pick_kw(eid, "fact_sheet"))
        try:
            data = parse_json_reply(reply["text"])
        except ValueError:
            data = partial_json(reply["text"]) if reply.get("cut_off") else None    # all that was finished is kept
        if not isinstance(data, dict) or not data:
            raise ValueError("The model answered, but not in the form a fact sheet needs, so nothing was saved. Try again, or "
                             "choose another model above.")
        conflicts = [s for s in self.sources(eid) if s["kind"] == "conflict" and not s.get("removed")]
        body = self.render_fact_sheet(data, set(self.cite_map(eid)), conflicts)
        self.live(body)
        note_draft(self.record, self.who(), DOCS["factsheet"], reply, FACT_SYSTEM, user, body, event=eid)
        v = self.save_version(eid, "factsheet", body, "model", model=reply["model"], note="written by a model")
        self.check(eid, "factsheet")        # the checks run at once, as they do when a person saves
        return {"version": v["no"], "model": reply["model"], "note": self._cut_off(reply)}

    @staticmethod
    def live_fact_sheet(written: str) -> str:
        """The fact sheet as it is being written, in words instead of the form the model answers in. Nothing is checked
        yet: the finished text is made by render_fact_sheet."""
        data = partial_json(written)
        if not isinstance(data, dict):
            return ""

        def line(item, key: str = "text") -> str:
            if not isinstance(item, dict):
                return ""
            text = " ".join(str(item.get(key) or "").split())
            marks = "".join(f"[{n}]" for n in item.get("sources") or [] if isinstance(n, int))
            return f"{text} {marks}".strip()
        rows = lambda key: [x for x in data.get(key) or [] if x] if isinstance(data.get(key), list) else []
        out = [f"# {data['headline']}", ""] if data.get("headline") else []
        if line(data.get("summary")):
            out += [line(data["summary"]), ""]
        for key, title in (("facts", "Key facts"), ("on_social_media", "On social media (not confirmed)")):
            if key == "on_social_media" and rows("differences"):
                out += ["## Where accounts differ"]
                for d in rows("differences"):
                    if isinstance(d, dict):
                        said = "; ".join(line(a, "says") for a in d.get("accounts") or [] if isinstance(a, dict))
                        out.append(f"- **{d.get('topic') or ''}**: {said}")
                out.append("")
            if rows(key):
                out += [f"## {title}"] + [f"- {line(x)}" for x in rows(key)] + [""]
        if rows("open_questions"):
            out += ["## Open questions"] + [f"- {q}" for q in rows("open_questions")] + [""]
        return "\n".join(out).strip()

    @staticmethod
    def render_fact_sheet(data: dict, valid: set[int], conflicts: list[dict] | None = None) -> str:
        """The model's fact sheet as text with [n] marks. Numbers that are not sources are dropped; an item left with
        no source is kept only under open questions. Where outlets differ on a point chosen as a source, the accounts
        are written from Stage 1's comparison itself, each with its outlet's name, in place of the model's wording."""
        def marks(nums) -> str:
            ok = []
            for n in nums or []:
                try:
                    n = int(n)
                except (TypeError, ValueError):
                    continue
                if n in valid and n not in ok:
                    ok.append(n)
            return "".join(f"[{n}]" for n in ok)

        def line(text, nums) -> str | None:
            text = " ".join(str(text or "").split()).rstrip()
            m = marks(nums)
            if not text or not m:
                return None
            end = text[-1] if text[-1] in ".!?" else "."
            return f"{text.rstrip('.!?')} {m}{end}"

        out = [f"# {' '.join(str(data.get('headline') or 'Fact sheet').split())}", ""]
        s = data.get("summary") or {}
        summary = line(s.get("text"), s.get("sources")) if isinstance(s, dict) else None
        if summary:
            out += [summary, ""]
        facts = [line(f.get("text"), f.get("sources")) for f in data.get("facts") or [] if isinstance(f, dict)]
        if any(facts):
            out += ["## Key facts"] + [f"- {f}" for f in facts if f] + [""]
        diffs, own = [], set()
        silent = {"", "not specified", "not mentioned", "not stated", "not reported", "not given", "unspecified", "none"}
        for c in conflicts or []:
            versions = [v for v in (c.get("detail") or {}).get("versions") or []
                        if str(v.get("says") or "").strip().lower().rstrip(".") not in silent]
            if c["n"] in valid and len(versions) >= 2:
                said = "; ".join(f"{v.get('outlet_name') or v.get('outlet')}: {' '.join(str(v['says']).split()).rstrip('.')}"
                                 for v in versions)
                diffs.append(f"- **{' '.join(str(c.get('text') or 'Accounts differ').split())}**: {said} [{c['n']}].")
                own.add(c["n"])
        for d in data.get("differences") or []:
            if not isinstance(d, dict):
                continue
            cited = {str(n) for a in d.get("accounts") or [] if isinstance(a, dict) for n in a.get("sources") or []}
            if cited & {str(n) for n in own}:
                continue                    # already written above, from the comparison
            accounts = [line(a.get("says"), a.get("sources")) for a in d.get("accounts") or [] if isinstance(a, dict)]
            accounts = [a.rstrip(".") for a in accounts if a]
            if accounts:
                diffs.append(f"- **{' '.join(str(d.get('topic') or 'Accounts differ').split())}**: " + "; ".join(accounts) + ".")
        if diffs:
            out += ["## Where accounts differ"] + diffs + [""]
        social = [line(f.get("text"), f.get("sources")) for f in data.get("on_social_media") or [] if isinstance(f, dict)]
        if any(social):
            out += ["## On social media (not confirmed)"] + [f"- {f}" for f in social if f] + [""]
        qs = [" ".join(str(q).split()) for q in data.get("open_questions") or [] if str(q).strip()]
        if qs:
            out += ["## Open questions"] + [f"- {q}" for q in qs[:10]] + [""]
        return "\n".join(out).strip() + "\n"

    def story_prompt(self, eid: int) -> str:
        p, sheet = self.piece(eid) or {}, self.latest(eid, "factsheet")
        return (f"Event: {self.event(eid)['title']}\n\nSources:\n{self._listing(eid)}\n\n"
                + (f"Fact sheet (its numbers are the same sources):\n{sheet['body']}\n\n" if sheet else "")
                + f"The writer's notes:\n{(p.get('notes') or '').strip() or '(none: write a neutral, factual story)'}\n\n"
                "Write the draft now.")

    def draft_story(self, eid: int) -> dict:
        self.can_draft_story(eid)
        self.progress(0, 1, "A model is drafting the story")
        user = self.story_prompt(eid)
        reply = self.models.chat("story_draft", STORY_SYSTEM, user, json_mode=False, max_tokens=1800, temperature=0.3,
                                 on_text=lambda t: self.live(tidy(t)), on_note=self._note, **self._pick_kw(eid, "story_draft"))
        text = tidy(reply["text"])
        if not text:
            raise ValueError("The model answered with no text. Try again, or choose another model above.")
        self.live(text)
        note_draft(self.record, self.who(), DOCS["story"], reply, STORY_SYSTEM, user, text, event=eid)
        v = self.save_version(eid, "story", text + "\n", "model", model=reply["model"], note="drafted by a model")
        self.check(eid, "story")
        return {"version": v["no"], "model": reply["model"], "note": self._cut_off(reply)}

    # -------------------------------------------------- “Draft with AI” for the boxes a person writes in

    def field_notes(self, body: dict) -> dict:
        eid = int(body.get("event_id") or 0)
        e = self.event(eid)
        seen = [f"- {o['text'][:300]}" for o in self.options(eid) if o["kind"] in ("agreed", "conflict", "only_one", "claim", "article")]
        return {"box": "Your thoughts", "max_tokens": 400, "about": {"event": eid},
                "ask": "First notes, in the first person, on how a journalist could approach this event: a possible angle, what the "
                       "reports leave open, and two or three questions to answer. At most 120 words.",
                "known": f"Event: {e['title']}\nWhat outlets reported:\n" + "\n".join(seen[:30])}

    def field_story(self, body: dict) -> dict:
        """The story, when the person writes it themselves: the draft goes into the box and is not saved."""
        eid = int(body.get("event_id") or 0)
        self._need_sources(eid)
        return {"box": DOCS["story"], "task": "story_draft", "system": STORY_SYSTEM, "user": self.story_prompt(eid),
                "max_tokens": 1800, "about": {"event": eid}, **self._pick_kw(eid, "story_draft")}

    # -------------------------------------------------- the workspace, the list and the export

    def summary(self, eid: int) -> dict:
        p = self.piece(eid) or {}
        docs = {}
        for doc in DOCS:
            v = self.latest(eid, doc)
            c = self.checked(eid, doc)
            docs[doc] = {"versions": v["no"] if v else 0, "checked": bool(c and c["current"]), "changed_since_check": bool(c and not c["current"])}
        n = (self.one("SELECT COUNT(*) AS n FROM sources WHERE event_id = ? AND removed = 0", (eid,)) or {}).get("n", 0)
        ex = self.one("SELECT at, format, versions FROM exports WHERE event_id = ? ORDER BY id DESC LIMIT 1", (eid,))
        if ex:
            ex["current"] = json.loads(ex.pop("versions")) == {d: self.latest(eid, d)["no"] for d in self.docs_to_export(eid)}
        return {"notes": bool((p.get("notes") or "").strip()), "sources": n, "make": p.get("make"),
                "story_writer": p.get("story_writer"), "docs": docs, "exported": ex}

    def workspace(self, eid: int) -> dict:
        e = self.event(eid)
        from ..stage2.core import Stage2
        social = self.social(eid)
        docs = {}
        for doc in DOCS:
            docs[doc] = {"versions": self.versions(eid, doc), "check": self.last_check(eid, doc), "checked": self.checked(eid, doc)}
        return {"event": {**{k: e.get(k) for k in ("id", "title", "title_original", "title_language", "researched_at", "compared_by")}, **Stage2.measured(e),
                          "claims": len(e.get("claims") or []), "compared": bool(e.get("comparison")), "only_social": self.only_social(e)},
                "brief": (social.get("brief") or {}).get("summary") if social.get("brief") else None,
                "piece": self.piece(eid) or {"event_id": eid, "notes": "", "notes_input": None, "make": None, "story_writer": None},
                "options": self.options(eid), "sources": self.sources(eid), "refs": self.refs(eid), "docs": docs,
                "summary": self.summary(eid), "labels": cite.LABELS, "picks": self.picks(eid),
                "settings": {k: v for k, v in self.settings().items() if k != "_from"},
                "export_blockers": self.export_blockers(eid),
                "exports": self.q("SELECT * FROM exports WHERE event_id = ? ORDER BY id DESC LIMIT 5", (eid,))}

    def preview(self, eid: int, doc: str, body: str | None = None) -> dict:
        v = self.latest(eid, doc)
        text = body if body is not None else (v["body"] if v else "")
        rendered, cited = cite.render(text, self.cite_map(eid), "txt")
        return {"text": rendered, "references": cite.reference_list(cited, "txt")}

    def _pick_kw(self, eid: int, task: str) -> dict:
        """A writer's pick, while Settings allows picking; otherwise the model chosen in Settings does the task."""
        m = self.picked(eid, task)
        return {"model": m} if m and self.settings()["writers_pick"] else {}

    def export_blockers(self, eid: int) -> list[str]:
        """Why the export is not open yet: it opens once every text you chose to make is written and checked by you."""
        make = (self.piece(eid) or {}).get("make")
        if not make:
            return ["Choose what to write first (step 3)."]
        out = []
        for d in {"story": ["story"], "factsheet": ["factsheet"], "both": ["factsheet", "story"]}[make]:
            c = self.checked(eid, d) if self.latest(eid, d) else None
            if not self.latest(eid, d):
                out.append(f"The {DOCS[d].lower()} is not written yet.")
            elif not c:
                out.append(f"The {DOCS[d].lower()} is not checked yet.")
            elif not c["current"]:
                out.append(f"The {DOCS[d].lower()} has changed since it was checked.")
        return out

    def docs_to_export(self, eid: int) -> list[str]:
        make = (self.piece(eid) or {}).get("make")
        wanted = {"story": ["story"], "factsheet": ["factsheet"], "both": ["factsheet", "story"]}.get(make, list(DOCS))
        return [d for d in wanted if self.latest(eid, d)]

    def export(self, eid: int, fmt: str) -> dict:
        if fmt not in ("md", "txt", "html"):
            raise ValueError("Choose Markdown, plain text or a web page.")
        blockers = self.export_blockers(eid)
        if blockers:
            raise ValueError("The export opens once you have checked every text (step 4). " + " ".join(blockers))
        docs = self.docs_to_export(eid)
        if not docs:
            raise ValueError("There is nothing written to export yet.")
        e = self.event(eid)
        sources = self.sources(eid, include_removed=False)
        cmap = {s["n"]: s["refs"] for s in sources}
        bodies = {d: self.latest(eid, d) for d in docs}
        # one reference list for everything exported, so 2026a and 2026b mean the same in both parts
        all_cited: list[dict] = []
        for d in docs:
            for r in cite.render(bodies[d]["body"], cmap)[1]:
                if r["key"] not in {x["key"] for x in all_cited}:
                    all_cited.append(r)
        status, helped = [], []
        for d in docs:
            c = self.checked(eid, d)
            if c and c["current"]:
                status.append(f"{DOCS[d]}: checked by {c['by']} on {c['at'][:10]}.")
            elif c:
                status.append(f"{DOCS[d]}: changed since {c['by']} checked it; not checked again yet.")
            else:
                status.append(f"{DOCS[d]}: not yet checked by a person.")
            vs = self.versions(eid, d)
            models = sorted({v["model"] for v in vs if v["method"] == "model" and v["model"]})
            begun = sorted({v["model"] for v in vs if v["method"] != "model" and v["model"]})
            accepted = sum(int((v["assisted"] or {}).get("model", 0)) for v in vs)
            if models:
                edited = any(v["method"] != "model" for v in vs if v["no"] > min(x["no"] for x in vs if x["method"] == "model"))
                helped.append(f"{DOCS[d]}: written by a model ({', '.join(models)})" + (", then edited by a person." if edited else "."))
            if begun:
                helped.append(f"{DOCS[d]}: begun from a model's draft ({', '.join(begun)}), which a person read and saved.")
            if accepted:
                helped.append(f"{DOCS[d]}: {accepted} spelling, grammar or wording suggestion{'s' if accepted != 1 else ''} "
                              "from a model were accepted by a person.")
        used = {n for d in docs for n in cite.cited_numbers(bodies[d]["body"])}
        by_label: dict[str, list[str]] = {}
        suffix = cite.letters(all_cited)
        for s in sources:
            if s["n"] in used:
                names = "; ".join(f"{cite.name(r)}, {cite.year(r)}{suffix.get(r['key'], '')}" for r in s["refs"])
                by_label.setdefault(s["label"], []).append(f"{s['text'][:160]} ({names})" if names else s["text"][:160])
        posts_cited = any(r.get("kind") == "post" for r in all_cited)
        caveats = (self.inbox2().get("caveats") or []) if posts_cited else []
        if self.only_social(e):
            caveats = [ONLY_SOCIAL] + caveats
        title = e["title"]
        stamp = time.strftime("%Y%m%d-%H%M", time.gmtime())
        slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")[:50] or f"event-{eid}"
        content = self._compose(fmt, title, docs, bodies, cmap, status, helped, all_cited, by_label, caveats)
        name = f"{slug}-draft-{stamp}.{fmt}"
        target = self.sb.path("outbox", "exports", name)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8")
        versions = {d: bodies[d]["no"] for d in docs}
        self.x("INSERT INTO exports (event_id, format, file, versions, by, at) VALUES (?, ?, ?, ?, ?, ?)",
               (eid, fmt, name, json.dumps(versions), self.who(), now()))
        self.record.add("exported", self.who(), event=eid, format=fmt, file=name, versions=versions,
                        checked=[d for d in docs if (self.checked(eid, d) or {}).get("current")])
        media = {"md": "text/markdown", "txt": "text/plain", "html": "text/html"}[fmt]
        return {"name": name, "path": str(target), "folder": str(target.parent), "media": media, "content": content}

    @staticmethod
    def _compose(fmt, title, docs, bodies, cmap, status, helped, cited, by_label, caveats) -> str:
        import html as H
        refs = cite.reference_list(cited, fmt)
        draft = "DRAFT: not for publication as it stands."
        helped_line = " ".join(helped) if helped else "No model wrote any part of this text."
        rendered = {d: cite.render(bodies[d]["body"], cmap, fmt)[0] for d in docs}
        if fmt == "md":
            out = [f"# {title}", "", f"> **{draft}**"] + [f"> {s}" for s in status] + [f"> {helped_line}", f"> {CREDIT}", ""]
            for d in docs:
                out += [f"## {DOCS[d]}", "", re.sub(r"(?m)^(#+) ", lambda m: "#" * (len(m.group(1)) + 2) + " ", rendered[d]).strip(), ""]
            out += ["## References", ""] + [f"{r}  " for r in refs] + [""]
            if by_label:
                out += ["## How sure each source is", ""]
                for lab, items in by_label.items():
                    out += [f"**{cite.LABELS[lab]}**", ""] + [f"- {i}" for i in items] + [""]
            if caveats:
                out += ["## About the social media posts", ""] + [f"- {c}" for c in caveats] + [""]
            return "\n".join(out).rstrip() + "\n"
        if fmt == "txt":
            plain = lambda t: re.sub(r"\*\*(.+?)\*\*", r"\1", re.sub(r"(?m)^#+ ", "", t))
            out = [title, "=" * min(len(title), 70), "", draft] + status + [helped_line, CREDIT, ""]
            for d in docs:
                out += [DOCS[d].upper(), "", plain(rendered[d]).strip(), ""]
            out += ["REFERENCES", ""] + refs + [""]
            if by_label:
                out += ["HOW SURE EACH SOURCE IS", ""]
                for lab, items in by_label.items():
                    out += [cite.LABELS[lab] + ":"] + [f"  - {i}" for i in items] + [""]
            if caveats:
                out += ["ABOUT THE SOCIAL MEDIA POSTS", ""] + [f"- {c}" for c in caveats] + [""]
            return "\n".join(out).rstrip() + "\n"

        def blocks(text: str) -> str:     # text is already escaped by cite.render
            parts, items = [], []
            for line in text.split("\n"):
                s = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", line.strip())
                if s.startswith("- "):
                    items.append(f"<li>{s[2:]}</li>")
                    continue
                if items:
                    parts.append("<ul>" + "".join(items) + "</ul>")
                    items = []
                if not s:
                    continue
                if s.startswith("## "):
                    parts.append(f"<h4>{s[3:]}</h4>")
                elif s.startswith("# "):
                    parts.append(f"<h3>{s[2:]}</h3>")
                else:
                    parts.append(f"<p>{s}</p>")
            if items:
                parts.append("<ul>" + "".join(items) + "</ul>")
            return "".join(parts)

        e = H.escape
        style = ("body{font:16px/1.55 Georgia,serif;max-width:46em;margin:2em auto;padding:0 1em;color:#222}"
                 ".draft{border-left:4px solid #b4542d;padding:.4em .9em;background:#f7f1ea;font:14px/1.45 system-ui,sans-serif}"
                 ".refs p{padding-left:2em;text-indent:-2em;margin:.35em 0}h2{margin-top:1.6em}")
        out = [f"<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>{e(title)}</title><style>{style}</style>"
               f"</head><body><h1>{e(title)}</h1><div class=\"draft\"><p><strong>{e(draft)}</strong></p>"
               + "".join(f"<p>{e(s)}</p>" for s in status) + f"<p>{e(helped_line)}</p><p>{e(CREDIT)}</p></div>"]
        for d in docs:
            out.append(f"<h2>{e(DOCS[d])}</h2>{blocks(rendered[d])}")
        out.append("<h2>References</h2><div class=\"refs\">" + "".join(f"<p>{r}</p>" for r in refs) + "</div>")
        if by_label:
            out.append("<h2>How sure each source is</h2>" + "".join(
                f"<h4>{e(cite.LABELS[lab])}</h4><ul>" + "".join(f"<li>{e(i)}</li>" for i in items) + "</ul>"
                for lab, items in by_label.items()))
        if caveats:
            out.append("<h2>About the social media posts</h2><ul>" + "".join(f"<li>{e(c)}</li>" for c in caveats) + "</ul>")
        return "".join(out) + "</body></html>\n"
