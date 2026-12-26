"""Stage 2: what people are saying, about the events Stage 1 found or before there is any event.

Posts are never collected by a program. A person searches X, TikTok or YouTube in Social Sources, or Instagram,
Facebook or Reddit in that platform's research window, signed in with their own account, and presses "Save to
Othello" on the posts they choose. Only the address, the author, the page's title, the words the person selected
and their note arrive here. A person can also add a link, pasted words or a screenshot by hand.

A post may stand without an event, or belong to several. The same post saved twice, or through a different link,
is one post: it is known by its platform and the platform's own number for it. Words selected from a comment are
the commenter's, never the author's of the post above it, so a comment is an item of its own. A person can also
begin an event from posts: Stage 1 creates it and gives it its number, because each stage writes only its own files.

Every post keeps its author's handle and link, and is shown as theirs. Posts are gathered for information only,
to see how different people react and to link reactions to what the news reported, never to republish them.
A reader model then reads each saved post, and a social listening brief is written for each event (the format of
the social-listening-brief skill: summary, themes with evidence, notable posts, perspectives, caveats).
"""

from __future__ import annotations

import base64
import hashlib
import json
import re
import secrets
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
CREATE TABLE IF NOT EXISTS posts (id INTEGER PRIMARY KEY, platform TEXT NOT NULL, number TEXT NOT NULL,
  part TEXT NOT NULL DEFAULT '', url TEXT NOT NULL, handle TEXT, title TEXT, selected TEXT, note TEXT, picture TEXT,
  comment_on TEXT, language TEXT, posted_at TEXT, learned TEXT NOT NULL DEFAULT '{}', by TEXT NOT NULL, saved_at TEXT NOT NULL);
CREATE INDEX IF NOT EXISTS posts_number ON posts (platform, number, part);
CREATE TABLE IF NOT EXISTS post_events (post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
  event_id INTEGER NOT NULL, by TEXT, at TEXT, PRIMARY KEY (post_id, event_id));
CREATE TABLE IF NOT EXISTS post_readings (post_id INTEGER NOT NULL REFERENCES posts(id) ON DELETE CASCADE,
  event_id INTEGER NOT NULL, result TEXT NOT NULL, model TEXT, read_at TEXT NOT NULL, PRIMARY KEY (post_id, event_id));
CREATE TABLE IF NOT EXISTS new_events (request TEXT PRIMARY KEY, title TEXT NOT NULL, by TEXT NOT NULL, at TEXT NOT NULL,
  posts TEXT NOT NULL, event_id INTEGER);
CREATE TABLE IF NOT EXISTS briefs (event_id INTEGER PRIMARY KEY, brief TEXT NOT NULL, model TEXT, made_at TEXT NOT NULL,
  captures INTEGER NOT NULL)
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


TRACKING = re.compile(r"^(utm_\w+|fbclid|gclid|igshid?|si|s|t|ref|ref_src|ref_url|share_id|feature|__cft__.*|__tn__|mibextid|rdid)$", re.I)


def known_post(url: str) -> dict:
    """The platform's own number for a post and its clean address, from the address alone. The connectors in Clavis
    Othello do this for new posts; this is for posts saved before them, for platforms without one, and for posts added
    while the plugin is away (v2/tests/test_social.py checks that both agree). An address that is not one post on
    X, TikTok or YouTube is known by the whole address, without what sites add to follow a link."""
    platform, handle = platform_and_handle(url)
    u = urllib.parse.urlsplit(url)
    path = u.path
    query = urllib.parse.parse_qsl(u.query)
    m = None
    if platform == "x":
        m = re.match(r"^/(?:(\w{1,20})|i/web)/status(?:es)?/(\d{1,20})(?:/|$)", path)
        if m:
            who = m.group(1) if m.group(1) and m.group(1) != "i" else None
            return {"platform": "x", "number": m.group(2), "part": "", "author": "@" + who if who else None,
                    "url": f"https://x.com/{who}/status/{m.group(2)}" if who else f"https://x.com/i/web/status/{m.group(2)}"}
    elif platform == "tiktok":
        m = re.match(r"^/(@[\w.\-]{1,30})/(video|photo)/(\d{5,25})(?:/|$)", path)
        if m:
            return {"platform": "tiktok", "number": m.group(3), "part": "", "author": m.group(1),
                    "url": "https://www.tiktok.com/" + "/".join(m.groups())}
    elif platform == "youtube":
        v = dict(query).get("v") if path.rstrip("/") == "/watch" else None
        m = re.match(r"^/(?:shorts|live|embed|v)/([\w\-]{11})(?:/|$)", path) or (
            re.match(r"^/([\w\-]{11})(?:/|$)", path) if (u.hostname or "").lower() == "youtu.be" else None)
        number = v if v and re.fullmatch(r"[\w\-]{11}", v) else m.group(1) if m else None
        if number:
            comment = dict(query).get("lc") or ""
            comment = comment if re.fullmatch(r"[\w.\-]{10,80}", comment) else ""
            return {"platform": "youtube", "number": number, "part": comment, "author": handle,
                    "url": "https://www.youtube.com/watch?v=" + number + ("&lc=" + comment if comment else "")}
    host = (u.hostname or "").lower().removeprefix("www.").removeprefix("m.").removeprefix("mobile.")
    kept = urllib.parse.urlencode(sorted((k, v) for k, v in query if not TRACKING.match(k)))
    return {"platform": platform, "number": host + path.rstrip("/") + ("?" + kept if kept else ""), "part": "",
            "author": handle, "url": url}


def plain(text: str) -> str:
    return "".join(ch for ch in str(text or "").lower() if ch.isalnum())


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
        self._saving = threading.Lock()
        self._set_up()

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

    def _set_up(self) -> None:
        """The tables, and the posts an older Othello kept: they are carried over as they were, each with its number,
        its event and its reading. It all happens at once or not at all."""
        c = self.conn()
        c.execute("BEGIN IMMEDIATE")
        try:
            for statement in SCHEMA.split(";"):
                if statement.strip():
                    c.execute(statement)
            old = {r[0] for r in c.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
            moved = 0
            if "captures" in old:
                for r in c.execute("SELECT * FROM captures ORDER BY id").fetchall():
                    k = known_post(r["url"])
                    c.execute("INSERT INTO posts (id, platform, number, part, url, handle, title, selected, note, picture, learned, by, "
                              "saved_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                              (r["id"], r["platform"], k["number"], k["part"], r["url"], r["handle"], r["title"], r["selected"], r["note"],
                               r["picture"], "{}", r["by"], r["saved_at"]))
                    if r["event_id"] is not None:
                        c.execute("INSERT INTO post_events VALUES (?, ?, ?, ?)", (r["id"], r["event_id"], r["by"], r["saved_at"]))
                    moved += 1
                if "readings" in old:
                    c.execute("INSERT INTO post_readings (post_id, event_id, result, model, read_at) SELECT r.capture_id, c.event_id, "
                              "r.result, r.model, r.read_at FROM readings r JOIN captures c ON c.id = r.capture_id WHERE c.event_id IS NOT NULL")
                    c.execute("DROP TABLE readings")
                c.execute("DROP TABLE captures")
            c.commit()
        except BaseException:
            c.rollback()
            raise
        if moved:
            self.record.add("posts_carried_over", "system", posts=moved)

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

    def events(self) -> list[dict]:
        """Stage 1's events, and those begun here that Stage 1 has numbered but not sent on yet."""
        events = list(self.inbox()["events"])
        known = {e["id"] for e in events}
        for n in self.q("SELECT * FROM new_events WHERE event_id IS NOT NULL ORDER BY event_id"):
            if n["event_id"] not in known:
                events.append({"id": n["event_id"], "title": n["title"], "origin": "social", "started_by": n["by"],
                               "started_at": n["at"], "articles": [], "claims": [], "not_sent_on": True})
        return events

    def event(self, event_id: int) -> dict | None:
        return next((e for e in self.events() if e["id"] == event_id), None)

    @staticmethod
    def search_words(title: str) -> str:
        from ..common.text import words
        seen, out = set(), []
        for w in words(title):
            if w not in seen:
                seen.add(w)
                out.append(w)
        return " ".join(out[:6])

    # -------------------------------------------------- "Draft with AI": what a model is told about each box

    def field_note(self, body: dict) -> dict:
        e = self.event(int(body.get("event_id") or 0))
        words = str(body.get("words") or "").strip()[:2000]
        if not words:
            raise ValueError("Put in the words of the post first: a note is drafted from them.")
        return {"box": "Your note on a post", "one_line": True, "max_tokens": 120, "about": {"event": body.get("event_id")},
                "ask": "One short sentence for the person's own files: what this post says, and what would need checking.",
                "known": (f"Event: {e['title']}\n" if e else "") + f"The post's words: {words}"}

    def field_title(self, body: dict) -> dict:
        posts = [p for p in self.posts() if p["id"] in {int(i) for i in body.get("ids") or []}]
        known = [f"- {p['platform']}: {(p['selected'] or p['title'])[:400]}" for p in posts if p["selected"] or p["title"]]
        if not known:
            raise ValueError("The chosen posts have no kept words, so there is nothing to draft a title from.")
        return {"box": "The new event's title", "one_line": True, "max_tokens": 60, "known": "Posts:\n" + "\n".join(known[:12]),
                "ask": "A neutral title of at most 12 words that says what the posts are about. The posts are not confirmed: do not state as fact what only they say."}

    def field_words(self, body: dict) -> dict:
        e = self.event(int(body.get("event_id") or 0))
        if not e:
            raise ValueError("Choose the event these posts are for first (“Save to”): the words are drafted from it.")
        return {"box": "Search words", "one_line": True, "max_tokens": 60, "about": {"event": e["id"]}, "known": f"Event: {e['title']}",
                "ask": "Three to six search words that people posting about this event would use: names, places and the thing that happened. Only the words, with spaces between them."}

    # -------------------------------------------------- saved posts

    def add_capture(self, data: dict, by: str) -> dict:
        """One post, with or without an event. `post` is the connector's answer when there is one. With `comment`, the
        words are someone else's under the post, and `handle` is that person's name."""
        url = str(data.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            raise ValueError("a post needs its address")
        post = data["post"] if isinstance(data.get("post"), dict) else known_post(url)
        platform, learned = post["platform"], dict(post.get("learned") or {})
        number, part = str(post["number"])[:4000], str(post.get("part") or "")[:100]
        given = " ".join(str(data.get("handle") or "").split())[:80]
        if given and platform in ("x", "tiktok", "instagram") and " " not in given:
            given = "@" + given.lstrip("@")
        title = str(post.get("title") or data.get("title") or "")[:500]
        selected = str(post.get("selected") or data.get("selected") or "").strip()[:8000]
        note = str(data.get("note") or "")[:2000]
        comment_on = None
        if data.get("comment") or part:
            handle = given or None
            comment_on = json.dumps({"title": title, "author": post.get("author")}, ensure_ascii=False)
            if not part:
                if not plain(selected):
                    raise ValueError("Select the comment's words first, so that it can be told from the post above it.")
                part = "words:" + hashlib.sha256(plain(selected).encode()).hexdigest()[:16]
            learned.update(author="person") if handle else learned.pop("author", None)
            for k in ("posted_at", "language"):        # these were learned about the post, not about the comment
                learned.pop(k, None)
        else:
            handle = given or post.get("author")
            if given and given != post.get("author"):
                learned["author"] = "person"
        about_post = comment_on is None
        event_id = data.get("event_id")
        if event_id is None and data.get("label"):
            m = re.match(r"Event (\d+)", str(data["label"]))
            event_id = int(m.group(1)) if m else None
        picture = None
        if data.get("picture_b64"):
            raw = base64.b64decode(data["picture_b64"])
            if len(raw) > 8_000_000:
                raise ValueError("the picture is larger than 8 MB")
            picture = f"pictures/{int(time.time() * 1000)}-{secrets.token_hex(3)}.img"
            target = self.sb.path("data", picture)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(raw)
        new = {"handle": handle, "title": title, "selected": selected, "note": note, "picture": picture,
               "language": post.get("language") if about_post else None, "posted_at": post.get("posted_at") if about_post else None}
        with self._saving:                           # two savings at once may not both find that the post is new
            same = self.q("SELECT p.*, EXISTS (SELECT 1 FROM post_events e WHERE e.post_id = p.id AND e.event_id IS ?) AS here "
                          "FROM posts p WHERE platform = ? AND number = ? AND part = ? ORDER BY here DESC, id LIMIT 1",
                          (event_id, platform, number, part))
            if same:
                return self._again(same[0], new, learned, event_id, by)
            pid = self.x("INSERT INTO posts (platform, number, part, url, handle, title, selected, note, picture, comment_on, language, "
                         "posted_at, learned, by, saved_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                         (platform, number, part, str(post.get("url") or url)[:4000], handle, title, selected, note, picture, comment_on,
                          new["language"], new["posted_at"], json.dumps(learned), by, data.get("saved_at") or now()))
            if event_id is not None:
                self._link(pid, int(event_id), by)
        self.record.add("post_saved", by, capture=pid, platform=platform, url=str(post.get("url") or url)[:500], handle=handle,
                        event=event_id, **({"comment": True} if comment_on else {}))
        return {"id": pid, "platform": platform, "handle": handle}

    def _again(self, old: dict, new: dict, learned: dict, event_id, by: str) -> dict:
        """The same post once more: nothing is lost and nothing is doubled. What was missing is filled in, other words
        from it are added below the first, and it is attached to the event it was saved for."""
        change = {k: v for k, v in new.items() if v and not old[k] and k != "selected"}
        have, more = plain(old["selected"]), plain(new["selected"])
        if more and more not in have:
            change["selected"] = new["selected"] if have in more else (old["selected"] + "\n\n" + new["selected"])[:8000]
        if new["note"] and old["note"] and plain(new["note"]) not in plain(old["note"]):
            change["note"] = (old["note"] + "\n" + new["note"])[:2000]
        if change:
            known = json.loads(old["learned"] or "{}")
            known.update({("author" if k == "handle" else k): learned.get("author" if k == "handle" else k, "person") for k in change if k not in ("note", "picture")})
            self.x("UPDATE posts SET learned = ?, " + ", ".join(k + " = ?" for k in change) + " WHERE id = ?",
                   (json.dumps(known), *change.values(), old["id"]))
        if "selected" in change:                       # the words changed, so its readings are out of date
            self.x("DELETE FROM post_readings WHERE post_id = ?", (old["id"],))
        attached = event_id is not None and not old["here"]
        if attached:
            self._link(old["id"], int(event_id), by)
        self.record.add("post_saved_again", by, capture=old["id"], platform=old["platform"], url=old["url"][:500], handle=old["handle"],
                        event=event_id, attached=attached, added=sorted(change))
        return {"id": old["id"], "duplicate": True, "attached": attached, "added": sorted(change), "platform": old["platform"],
                "handle": change.get("handle") or old["handle"]}

    # -------------------------------------------------- posts and events

    def _link(self, post_id: int, event_id: int, by: str) -> bool:
        c = self.conn()
        done = c.execute("INSERT OR IGNORE INTO post_events (post_id, event_id, by, at) VALUES (?, ?, ?, ?)", (post_id, event_id, by, now())).rowcount
        c.commit()
        return bool(done)

    def _chosen(self, ids) -> list[int]:
        ids = list(dict.fromkeys(int(i) for i in ids or []))
        known = {r["id"] for r in self.q("SELECT id FROM posts")}
        ids = [i for i in ids if i in known]
        if not ids:
            raise ValueError("Choose at least one saved post.")
        return ids

    def attach(self, ids, event_id: int, by: str) -> dict:
        if not self.event(int(event_id)):
            raise ValueError(f"There is no event {event_id} from Stage 1.")
        done = [i for i in self._chosen(ids) if self._link(i, int(event_id), by)]
        if done:
            self.record.add("post_attached", by, posts=done, event=int(event_id))
        return {"attached": len(done), "event_id": int(event_id)}

    def detach(self, post_id: int, event_id: int, by: str) -> dict:
        self.x("DELETE FROM post_events WHERE post_id = ? AND event_id = ?", (post_id, event_id))
        self.x("DELETE FROM post_readings WHERE post_id = ? AND event_id = ?", (post_id, event_id))
        self.record.add("post_detached", by, post=post_id, event=event_id)
        return {"id": post_id}

    def remove(self, post_id: int, by: str) -> dict:
        row = self.q("SELECT * FROM posts WHERE id = ?", (post_id,))
        if not row:
            raise ValueError("There is no such post.")
        self.x("DELETE FROM posts WHERE id = ?", (post_id,))
        if row[0]["picture"]:
            self.sb.path("data", row[0]["picture"]).unlink(missing_ok=True)
        self.record.add("post_removed", by, id=post_id, platform=row[0]["platform"], url=row[0]["url"][:500])
        return {"id": post_id}

    def start_event(self, title: str, ids, by: str, drafted: dict | None = None) -> dict:
        """An event that begins from social media. Stage 1 creates it: this stage only writes the request in its own
        folder, and the host passes it on. The number comes back the same way (take_numbers)."""
        title = " ".join(str(title or "").split())[:300]
        if len(title) < 3:
            raise ValueError("Give the event a title: a few words that say what happened.")
        ids = self._chosen(ids)
        request = secrets.token_hex(12)
        self.x("INSERT INTO new_events (request, title, by, at, posts) VALUES (?, ?, ?, ?, ?)", (request, title, by, now(), json.dumps(ids)))
        self.record.add("event_started_from_social", by, title=title, posts=ids, **(drafted or {}))
        self._write_requests()
        return {"request": request, "title": title, "event_id": None}

    def _write_requests(self) -> None:
        posts = {p["id"]: p for p in self.q("SELECT id, platform, url, handle FROM posts")}
        rows = [{"request": n["request"], "title": n["title"], "by": n["by"], "at": n["at"],
                 "posts": [{"platform": posts[i]["platform"], "url": posts[i]["url"], "author": posts[i]["handle"]}
                           for i in json.loads(n["posts"]) if i in posts]} for n in self.q("SELECT * FROM new_events ORDER BY at")]
        self.sb.write_json("outbox/new_events.json", handover_doc("stage2", "new_events", {"events": rows}))

    def take_numbers(self) -> int:
        """The numbers Stage 1 gave to events begun here; their posts are attached now."""
        doc = self.sb.read_json("inbox/event_numbers.json", default=None) or {}
        numbers = {n.get("request"): n.get("id") for n in doc.get("numbers") or [] if isinstance(n, dict)}
        done = 0
        for n in self.q("SELECT * FROM new_events WHERE event_id IS NULL"):
            if isinstance(numbers.get(n["request"]), int):
                with self._saving:
                    c = self.conn()
                    if not c.execute("UPDATE new_events SET event_id = ? WHERE request = ? AND event_id IS NULL",
                                     (numbers[n["request"]], n["request"])).rowcount:
                        c.commit()
                        continue
                    c.execute("INSERT OR IGNORE INTO post_events (post_id, event_id, by, at) SELECT id, ?, ?, ? FROM posts WHERE id IN "
                              f"({','.join('?' * len(json.loads(n['posts'])))})", (numbers[n["request"]], n["by"], now(), *json.loads(n["posts"])))
                    c.commit()
                self.record.add("event_numbered", "system", event=numbers[n["request"]], title=n["title"])
                done += 1
        return done

    def waiting(self) -> list[dict]:
        return self.q("SELECT request, title, at FROM new_events WHERE event_id IS NULL ORDER BY at")

    def request_number(self, request: str) -> int | None:
        r = self.q("SELECT event_id FROM new_events WHERE request = ?", (request,))
        return r[0]["event_id"] if r else None

    def set_author(self, capture_id: int, author: str, by: str) -> dict:
        """The author as the post shows it, for posts whose address does not say (YouTube videos, Reddit posts)."""
        author = " ".join(str(author or "").split())[:80]
        if not author:
            raise ValueError("Write the author's name or handle as the post shows it.")
        row = self.q("SELECT learned FROM posts WHERE id = ?", (capture_id,))
        if not row:
            raise ValueError("There is no such post.")
        self.x("UPDATE posts SET handle = ?, learned = ? WHERE id = ?",
               (author, json.dumps({**json.loads(row[0]["learned"] or "{}"), "author": "person"}), capture_id))
        self.record.add("post_author_added", by, capture=capture_id, author=author)
        return {"id": capture_id, "handle": author}

    def handover_state(self) -> dict | None:
        doc = self.sb.read_json("outbox/handover.json", default=None)
        return {"made_at": doc.get("made_at"), "events": len(doc.get("events") or []),
                "posts": sum(len(e.get("posts") or []) for e in doc.get("events") or [])} if doc else None

    def _dress(self, rows: list[dict]) -> list[dict]:
        events: dict[int, list[int]] = {}
        for l in self.q("SELECT post_id, event_id FROM post_events ORDER BY event_id"):
            events.setdefault(l["post_id"], []).append(l["event_id"])
        for r in rows:
            r["events"] = events.get(r["id"], [])
            r["learned"] = json.loads(r["learned"] or "{}")
            r["comment_on"] = json.loads(r["comment_on"]) if r["comment_on"] else None
            r["reading"] = json.loads(r["reading"]) if r.get("reading") else None
        return rows

    def captures(self, event_id: int) -> list[dict]:
        """An event's posts, each with its reading for this event (a post may be read differently for another)."""
        return self._dress(self.q("SELECT p.*, r.result AS reading, r.model AS read_by FROM posts p JOIN post_events e ON e.post_id = p.id "
                                  "LEFT JOIN post_readings r ON r.post_id = p.id AND r.event_id = e.event_id WHERE e.event_id = ? "
                                  "ORDER BY p.id", (event_id,)))

    def posts(self) -> list[dict]:
        """Every saved post, newest first, with the events it belongs to."""
        return self._dress(self.q("SELECT * FROM posts ORDER BY saved_at DESC, id DESC"))

    # -------------------------------------------------- the reader model

    @staticmethod
    def news_claims(event: dict) -> list[dict]:
        return [c for c in (event or {}).get("claims", [])][:40]

    def read(self, capture_id: int, event_id: int) -> dict:
        cap = self.q("SELECT * FROM posts WHERE id = ?", (capture_id,))
        if not cap:
            raise ValueError("no such post")
        cap = cap[0]
        event = self.event(event_id)
        claims = self.news_claims(event)
        listing = "\n".join(f"{i + 1}. ({c['outlet']}) {c['text']}" for i, c in enumerate(claims)) or "(none)"
        author = cap["handle"] or "unknown author"
        what = "Comment, written under another person's post," if cap["comment_on"] else "Post"
        user = (f"News event: {(event or {}).get('title', 'unknown')}\nNews claims:\n{listing}\n\n"
                f"{what} by {author} on {cap['platform']} ({cap['url']}):\n{cap['selected'] or cap['title'] or '(no words saved)'}\n"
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
        self.x("INSERT OR REPLACE INTO post_readings (post_id, event_id, result, model, read_at) VALUES (?, ?, ?, ?, ?)",
               (capture_id, event_id, json.dumps(result, ensure_ascii=False), reply["model"], now()))
        return result

    def read_all(self, event_id: int) -> dict:
        todo = [c for c in self.captures(event_id) if not c["reading"]]
        done, errors = 0, []
        for i, c in enumerate(todo):
            self.progress(i, len(todo), f"Reading post {i + 1} of {len(todo)}")
            try:
                self.read(c["id"], event_id)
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
        self.take_numbers()
        briefs = self.briefs()
        events = []
        for e in self.events():
            caps = self.captures(e["id"])
            events.append({"id": e["id"], "title": e["title"], "brief": briefs.get(e["id"]),
                           "posts": [{"author": c["handle"], "platform": c["platform"], "url": c["url"],
                                      "excerpt": (c["selected"] or "")[:280], "title": (c["title"] or "")[:300],
                                      "saved_at": c["saved_at"], "saved_by": c["by"], "posted_at": c["posted_at"],
                                      "comment_on": c["comment_on"], "reading": c["reading"]} for c in caps]})
        doc = handover_doc("stage2", "reactions", {"events": events, "caveats": CAVEATS,
                                                   "note": "Authors keep their work: each post is attributed and linked."})
        self.sb.write_json("outbox/handover.json", doc)
        self.record.add("handover_written", "system", events=len(events))
        return {"events": len(events)}
