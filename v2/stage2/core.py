"""Stage 2: what people are saying about the events Stage 1 found.

Posts are never collected by a program. A person searches X, TikTok, YouTube, Instagram, Facebook or Reddit
themselves, signed in with their own account, in that platform's own research window (one per platform, like a
small app of its own), and presses "Save to Othello" on the posts they choose. Only the address,
the author's handle (taken from the address), the words the person selected and their note arrive here. A person
can also add a link, pasted words or a screenshot by hand.

Every post keeps its author's handle and link, and is shown as theirs. Posts are gathered for information only,
to see how different people react and to link reactions to what the news reported, never to republish them.
A reader model then reads each saved post, and a social listening brief is written for each event (the format of
the social-listening-brief skill: summary, themes with evidence, notable posts, perspectives, caveats).
"""

from __future__ import annotations

import base64
import json
import re
import sqlite3
import threading
import time
import urllib.parse
from collections import Counter
from pathlib import Path

from ..common.clients import Models, parse_json_reply
from ..common.record import Record
from ..common.sandbox import Sandbox, handover_doc

SCHEMA = """
CREATE TABLE IF NOT EXISTS captures (id INTEGER PRIMARY KEY, event_id INTEGER, platform TEXT NOT NULL, url TEXT NOT NULL,
  handle TEXT, title TEXT, selected TEXT, note TEXT, picture TEXT, by TEXT NOT NULL, saved_at TEXT NOT NULL,
  UNIQUE (event_id, url, selected));
CREATE TABLE IF NOT EXISTS readings (capture_id INTEGER PRIMARY KEY REFERENCES captures(id) ON DELETE CASCADE,
  result TEXT NOT NULL, model TEXT, read_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS briefs (event_id INTEGER PRIMARY KEY, brief TEXT NOT NULL, model TEXT, made_at TEXT NOT NULL,
  captures INTEGER NOT NULL);
"""

CAVEATS = [
    "Only posts a person chose to save are included: this is not a full or random sample of what people said.",
    "Each community and platform is described on its own; their moods are not averaged together.",
    "How many people liked or shared a post says how far it travelled, not whether it is true.",
    "The posts belong to their authors. They are summarised here for research, with a link to each, and are not to be republished as Othello's work.",
]


def now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


PLATFORMS = {"x": "X", "tiktok": "TikTok", "youtube": "YouTube", "instagram": "Instagram", "facebook": "Facebook",
             "reddit": "Reddit"}


def platform_and_handle(url: str) -> tuple[str, str | None]:
    """The platform and, where the address shows it, the author. YouTube videos and Reddit posts do not carry the
    author in their address: the person adds it (Stage 2's "Add the author")."""
    u = urllib.parse.urlsplit(url or "")
    host = (u.hostname or "").lower().removeprefix("www.").removeprefix("mobile.").removeprefix("m.")
    parts = [p for p in u.path.split("/") if p]
    first = parts[0] if parts else ""
    if host in ("x.com", "twitter.com"):
        handle = first if first and first not in ("search", "i", "home", "explore", "hashtag", "settings") else None
        return "x", ("@" + handle) if handle else None
    if host.endswith("tiktok.com"):
        handle = next((p for p in parts if p.startswith("@")), None)
        return "tiktok", handle
    if host in ("youtube.com", "youtu.be") or host.endswith(".youtube.com"):
        handle = next((p for p in parts if p.startswith("@")), None)
        return "youtube", handle
    if host == "instagram.com" or host.endswith(".instagram.com"):
        if first == "stories" and len(parts) > 1:
            return "instagram", "@" + parts[1]
        skip = ("p", "reel", "reels", "tv", "explore", "stories", "accounts", "direct")
        return "instagram", ("@" + first) if first and first not in skip else None
    if host in ("facebook.com", "fb.com", "fb.watch") or host.endswith(".facebook.com"):
        skip = ("permalink.php", "story.php", "photo.php", "photo", "photos", "watch", "groups", "reel", "share", "search",
                "events", "profile.php", "videos", "people", "hashtag")
        return "facebook", first if first and first not in skip else None
    if host == "reddit.com" or host.endswith(".reddit.com") or host == "redd.it":
        if first in ("user", "u") and len(parts) > 1:
            return "reddit", "u/" + parts[1]
        return "reddit", None
    return (host or "other"), None


READ_SYSTEM = """You read one social media post (or the words a person saved from it) about a news event.
You also get the claims news outlets made about the event, numbered. Use only the post's own words.
Return JSON: {"stance": "supports|questions|opposes|neutral|unclear (towards the news accounts)",
"perspective": "a few words on whose point of view this is, e.g. 'says they were there', 'local business owner',
'critic of the government', 'official account', 'commentator far away'", "sentiment": "positive|negative|mixed|neutral",
"firsthand": true or false (does the author say they saw it themselves?), "claims": ["what the post itself claims, short"],
"links_to_news": [{"claim": number of the news claim, "relation": "supports|contradicts|adds"}],
"new_information": "anything the post says that no news claim covers, or null", "language": "two-letter code"}"""

BRIEF_SYSTEM = """You write a social listening brief about how people are reacting to one news event, from the
posts a person saved. Be neutral. Describe each community separately; never average moods across communities.
Use only the readings given. Refer to posts by their number in square brackets, e.g. [3].
Return JSON: {"main_takeaway": "one or two sentences", "sentiment_by_community": [{"community": "...",
"sentiment": "...", "posts": [numbers]}], "confidence": "low|medium|high, with a short reason",
"themes": [{"theme": "...", "what_people_say": "...", "posts": [numbers]}],
"perspectives": [{"viewpoint": "...", "summary": "...", "posts": [numbers]}],
"agrees_with_news": [{"news_claim": number, "posts": [numbers]}], "disputes_news": [{"news_claim": number,
"what_people_say": "...", "posts": [numbers]}], "new_leads": [{"lead": "something people raise that the news did
not report; to be checked", "posts": [numbers]}], "notable_posts": [{"post": number, "why": "..."}],
"to_check_next": ["..."]}"""


class Stage2:
    def __init__(self, sb: Sandbox, record: Record, models: Models, progress=None):
        self.sb, self.record, self.models = sb, record, models
        self.progress = progress or (lambda *a: None)
        self.db_path = sb.path("data", "stage2.sqlite3")
        self._local = threading.local()
        self.conn().executescript(SCHEMA)

    def conn(self) -> sqlite3.Connection:
        c = getattr(self._local, "c", None)
        if c is None:
            c = sqlite3.connect(self.db_path, timeout=30)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA foreign_keys = ON")
            self._local.c = c
        return c

    def q(self, sql, args=()):
        return [dict(r) for r in self.conn().execute(sql, args).fetchall()]

    def x(self, sql, args=()):
        c = self.conn()
        cur = c.execute(sql, args)
        c.commit()
        return cur.lastrowid

    # -------------------------------------------------- the hand-over from Stage 1

    def inbox(self) -> dict:
        doc = self.sb.read_json("inbox/stage1.json", default=None)
        return doc or {"events": [], "outlets": [], "missing": True}

    @staticmethod
    def measured(e: dict) -> dict:
        """An event's outlets and latest report, from Stage 1's hand-over (worked out here for older hand-over files)."""
        from datetime import datetime, timezone
        arts = e.get("articles") or []
        out = {k: e[k] for k in ("outlet_count", "outlets", "first_seen", "last_seen", "found_outlets") if k in e}
        if "outlets" not in out:
            names = list(dict.fromkeys(a.get("outlet") for a in arts if a.get("outlet")))
            out.update(outlet_count=len(names), outlets=[{"domain": d, "name": None} for d in names])
        if "last_seen" not in out:
            times = []
            for a in arts:
                try:
                    t = datetime.fromisoformat(str(a.get("published_at") or "").replace("Z", "+00:00"))
                    times.append(t if t.tzinfo else t.replace(tzinfo=timezone.utc))
                except ValueError:
                    pass
            iso = lambda t: t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
            out.update(first_seen=iso(min(times)) if times else None, last_seen=iso(max(times)) if times else None)
        return out

    def event(self, event_id: int) -> dict | None:
        return next((e for e in self.inbox()["events"] if e["id"] == event_id), None)

    @staticmethod
    def search_words(title: str) -> str:
        from ..common.text import words
        seen, out = set(), []
        for w in words(title):
            if w not in seen:
                seen.add(w)
                out.append(w)
        return " ".join(out[:6])

    # -------------------------------------------------- saved posts

    def add_capture(self, data: dict, by: str) -> dict:
        url = str(data.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            raise ValueError("a post needs its address")
        platform, handle = platform_and_handle(url)
        if data.get("handle"):
            handle = "@" + str(data["handle"]).lstrip("@")[:60]
        event_id = data.get("event_id")
        if event_id is None and data.get("label"):
            m = re.match(r"Event (\d+)", str(data["label"]))
            event_id = int(m.group(1)) if m else None
        picture = None
        if data.get("picture_b64"):
            raw = base64.b64decode(data["picture_b64"])
            if len(raw) > 8_000_000:
                raise ValueError("the picture is larger than 8 MB")
            picture = f"pictures/{int(time.time() * 1000)}.img"
            target = self.sb.path("data", picture)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
        try:
            cid = self.x("INSERT INTO captures (event_id, platform, url, handle, title, selected, note, picture, by, saved_at) "
                         "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (event_id, platform, url[:4000], handle, str(data.get("title") or "")[:500],
                          str(data.get("selected") or "")[:8000], str(data.get("note") or "")[:2000], picture, by,
                          data.get("saved_at") or now()))
        except sqlite3.IntegrityError:
            return {"duplicate": True}
        self.record.add("post_saved", by, capture=cid, platform=platform, handle=handle, event=event_id)
        return {"id": cid, "platform": platform, "handle": handle}

    def set_author(self, capture_id: int, author: str, by: str) -> dict:
        """The author as the post shows it, for posts whose address does not say (YouTube videos, Reddit posts)."""
        author = " ".join(str(author or "").split())[:80]
        if not author:
            raise ValueError("Write the author's name or handle as the post shows it.")
        self.x("UPDATE captures SET handle = ? WHERE id = ?", (author, capture_id))
        self.record.add("post_author_added", by, capture=capture_id, author=author)
        return {"id": capture_id, "handle": author}

    def handover_state(self) -> dict | None:
        doc = self.sb.read_json("outbox/handover.json", default=None)
        return {"made_at": doc.get("made_at"), "events": len(doc.get("events") or []),
                "posts": sum(len(e.get("posts") or []) for e in doc.get("events") or [])} if doc else None

    def captures(self, event_id: int | None = None) -> list[dict]:
        rows = self.q("SELECT c.*, r.result AS reading, r.model AS read_by FROM captures c LEFT JOIN readings r ON "
                      "r.capture_id = c.id " + ("WHERE c.event_id = ? " if event_id is not None else "") + "ORDER BY c.id",
                      (event_id,) if event_id is not None else ())
        for r in rows:
            r["reading"] = json.loads(r["reading"]) if r["reading"] else None
        return rows

    # -------------------------------------------------- the reader model

    @staticmethod
    def news_claims(event: dict) -> list[dict]:
        return [c for c in (event or {}).get("claims", [])][:40]

    def read(self, capture_id: int) -> dict:
        cap = self.q("SELECT * FROM captures WHERE id = ?", (capture_id,))
        if not cap:
            raise ValueError("no such post")
        cap = cap[0]
        event = self.event(cap["event_id"]) if cap["event_id"] is not None else None
        claims = self.news_claims(event)
        listing = "\n".join(f"{i + 1}. ({c['outlet']}) {c['text']}" for i, c in enumerate(claims)) or "(none)"
        author = cap["handle"] or "unknown author"
        user = (f"News event: {(event or {}).get('title', 'unknown')}\nNews claims:\n{listing}\n\n"
                f"Post by {author} on {cap['platform']} ({cap['url']}):\n{cap['selected'] or cap['title'] or '(no words saved)'}\n"
                f"Note from the person who saved it: {cap['note'] or '(none)'}")
        images = []
        if cap["picture"]:
            images = [base64.b64encode(self.sb.path("data", cap["picture"]).read_bytes()).decode()]
        reply = self.models.chat("social_read", READ_SYSTEM, user, max_tokens=700, images=images)
        result = parse_json_reply(reply["text"])
        if not isinstance(result, dict):
            raise ValueError("the reader model did not answer in the expected form")
        valid = []
        for link in result.get("links_to_news") or []:
            try:
                n = int(link.get("claim"))
            except (TypeError, ValueError, AttributeError):
                continue
            if 1 <= n <= len(claims) and link.get("relation") in ("supports", "contradicts", "adds"):
                valid.append({"claim": n, "relation": link["relation"], "news": claims[n - 1]["text"],
                              "outlet": claims[n - 1]["outlet"]})
        result["links_to_news"] = valid
        self.x("INSERT OR REPLACE INTO readings (capture_id, result, model, read_at) VALUES (?, ?, ?, ?)",
               (capture_id, json.dumps(result, ensure_ascii=False), reply["model"], now()))
        return result

    def read_all(self, event_id: int) -> dict:
        todo = [c for c in self.captures(event_id) if not c["reading"]]
        done, errors = 0, []
        for i, c in enumerate(todo):
            self.progress(i, len(todo), f"Reading post {i + 1} of {len(todo)}")
            try:
                self.read(c["id"])
                done += 1
            except Exception as e:
                errors.append(f"post {c['id']}: {e}")
        self.record.add("posts_read", "system", event=event_id, read=done, errors=len(errors))
        return {"read": done, "errors": errors}

    # -------------------------------------------------- the brief

    def brief(self, event_id: int) -> dict:
        self.read_all(event_id)
        caps = [c for c in self.captures(event_id) if c["reading"]]
        if not caps:
            raise ValueError("Save and read at least one post first.")
        event = self.event(event_id) or {"title": f"event {event_id}", "claims": []}
        claims = self.news_claims(event)
        self.progress(len(caps), len(caps) + 1, "Writing the brief")
        lines = [f"News event: {event['title']}", "News claims:"]
        lines += [f"{i + 1}. ({c['outlet']}) {c['text']}" for i, c in enumerate(claims)] or ["(none)"]
        lines.append("\nSaved posts and their readings:")
        for n, c in enumerate(caps, 1):
            r = c["reading"]
            lines.append(f"[{n}] {c['handle'] or 'unknown'} on {c['platform']}: stance {r.get('stance')}; perspective "
                         f"{r.get('perspective')}; sentiment {r.get('sentiment')}; firsthand {r.get('firsthand')}; claims "
                         f"{r.get('claims')}; links {[(l['claim'], l['relation']) for l in r.get('links_to_news', [])]}; "
                         f"new: {r.get('new_information')}")
        reply = self.models.chat("social_brief", BRIEF_SYSTEM, "\n".join(lines), max_tokens=2200)
        body = parse_json_reply(reply["text"])
        if not isinstance(body, dict):
            raise ValueError("the brief model did not answer in the expected form")
        brief = self._assemble(event, claims, caps, body, reply["model"])
        self.x("INSERT OR REPLACE INTO briefs (event_id, brief, model, made_at, captures) VALUES (?, ?, ?, ?, ?)",
               (event_id, json.dumps(brief, ensure_ascii=False), reply["model"], now(), len(caps)))
        self.record.add("brief_written", "system", event=event_id, posts=len(caps), model=reply["model"])
        return brief

    def _assemble(self, event, claims, caps, body, model) -> dict:
        """Attach each numbered post to its author and link; drop numbers that point at no saved post."""
        n_caps = len(caps)

        def posts(nums):
            out = []
            for n in nums or []:
                try:
                    n = int(n)
                except (TypeError, ValueError):
                    continue
                if 1 <= n <= n_caps and n not in out:
                    out.append(n)
            return out

        def fix(items, key="posts"):
            fixed = []
            for it in items or []:
                if isinstance(it, dict):
                    it = {**it, key: posts(it.get(key))}
                    fixed.append(it)
            return fixed

        def news(items):
            out = []
            for it in fix(items):
                try:
                    k = int(it.get("news_claim"))
                except (TypeError, ValueError):
                    continue
                if 1 <= k <= len(claims):
                    out.append({**it, "news": claims[k - 1]["text"], "outlet": claims[k - 1]["outlet"]})
            return out

        platforms = Counter(c["platform"] for c in caps)
        stances = Counter((c["reading"] or {}).get("stance") for c in caps)
        notable = []
        for it in body.get("notable_posts") or []:
            try:
                k = int(it.get("post"))
            except (TypeError, ValueError, AttributeError):
                continue
            if 1 <= k <= n_caps:
                notable.append({"post": k, "why": it.get("why")})
        return {
            "event": {"id": event.get("id"), "title": event["title"]},
            "summary": {"main_takeaway": body.get("main_takeaway"), "volume": {"saved_posts": n_caps, **platforms},
                        "stances": dict(stances), "sentiment_by_community": fix(body.get("sentiment_by_community")),
                        "confidence": body.get("confidence")},
            "themes": fix(body.get("themes")), "perspectives": fix(body.get("perspectives")),
            "agrees_with_news": news(body.get("agrees_with_news")), "disputes_news": news(body.get("disputes_news")),
            "new_leads": fix(body.get("new_leads")), "notable_posts": notable,
            "to_check_next": [str(x) for x in body.get("to_check_next") or []][:8],
            "posts": [{"n": i, "author": c["handle"] or "unknown author", "platform": c["platform"], "url": c["url"],
                       "excerpt": (c["selected"] or "")[:280], "saved_by": c["by"], "saved_at": c["saved_at"]}
                      for i, c in enumerate(caps, 1)],
            "caveats": CAVEATS, "written_by": model, "made_at": now(),
        }

    def briefs(self) -> dict:
        return {r["event_id"]: {**json.loads(r["brief"]), "captures_then": r["captures"]} for r in self.q("SELECT * FROM briefs")}

    def handover(self) -> dict:
        inbox = self.inbox()
        briefs = self.briefs()
        events = []
        for e in inbox["events"]:
            caps = self.captures(e["id"])
            events.append({"id": e["id"], "title": e["title"], "brief": briefs.get(e["id"]),
                           "posts": [{"author": c["handle"], "platform": c["platform"], "url": c["url"],
                                      "excerpt": (c["selected"] or "")[:280], "title": (c["title"] or "")[:300],
                                      "saved_at": c["saved_at"], "saved_by": c["by"], "reading": c["reading"]} for c in caps]})
        doc = handover_doc("stage2", "reactions", {"events": events, "caveats": CAVEATS,
                                                   "note": "Authors keep their work: each post is attributed and linked."})
        self.sb.write_json("outbox/handover.json", doc)
        self.record.add("handover_written", "system", events=len(events))
        return {"events": len(events)}
