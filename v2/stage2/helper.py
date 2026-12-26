"""Stage 2's helper: a separate program, in its own folder, with its own page and its own short list of addresses.
It may reach the host's model gateway and Clavis, and nothing else: it never contacts a social media site itself.

Two ways lead here and both end in the same saved posts: from an event of Stage 1's, or from Social Sources, where X,
TikTok and YouTube open in views inside Othello's window (v2/social.py) and no event is needed."""

from __future__ import annotations

import secrets
import sys
import time
import urllib.parse
from pathlib import Path

from ..common import settings as stage_settings
from ..common.clients import ServiceError
from ..common.drafting import Drafts, begun
from ..common.helper import Jobs, serve_forever, setup
from .core import PLATFORMS, Stage2, known_post, platform_and_handle

PAGE = Path(__file__).parent / "page"
# record entries that change what Stage 3 would receive (so step 5 can say the posts changed since they were sent)
CHANGES = {"post_saved", "post_saved_again", "post_removed", "post_attached", "post_detached", "event_numbered", "posts_read",
           "brief_written", "post_author_added"}
SOCIAL = ("x", "tiktok", "youtube")      # these have a connector and a view of their own in Social Sources
# The others' own search pages, opened in that platform's research window for the person to use. Instagram's and
# Facebook's search pages usually ask you to sign in first. These addresses are the platforms' own and may change.
SEARCH = {
    "instagram": "https://www.instagram.com/explore/search/keyword/?q={q}",
    "facebook": "https://www.facebook.com/search/posts/?q={q}",
    "reddit": "https://www.reddit.com/search/?q={q}&sort=new",
}


def build(argv=None):
    args, sb, record, app, clavis, models = setup("stage2", PAGE, argv)
    jobs = Jobs(record)
    s2 = Stage2(sb, record, models, progress=jobs.progress)
    Drafts(app, record, models, "field_draft_2", {"note": s2.field_note, "title": s2.field_title, "words": s2.field_words})
    drafts: dict[str, dict] = {}              # posts waiting for one answer: whose words were selected
    capture_key = secrets.token_urlsafe(24)   # given to Clavis with each research window; checked on every save

    @app.route("GET", "/api/state")
    def state(body, q):
        try:
            c = clavis.status()
            clavis_state = {"ok": True, "browse": c.get("browse")}
        except Exception as e:
            clavis_state = {"ok": False, "error": str(e)}
        inbox = s2.inbox()
        s2.take_numbers()
        return {"waiting": s2.waiting(), "social": [k for k in shown() if k in SOCIAL], "jobs": jobs.state(), "clavis": clavis_state, "inbox": {"missing": inbox.get("missing", False),
                "made_at": inbox.get("made_at"), "events": len(inbox["events"])}, "own_events": len(s2.events()), "allowed": sorted(sb.allow),
                "handover": s2.handover_state(), "platforms": [[k, PLATFORMS[k]] for k in shown()]}

    def shown() -> list[str]:
        """The platforms an admin has switched on (Settings, 2 · Social media)."""
        return [k for k in stage_settings.read(models, "stage2")["platforms"] if k in PLATFORMS]

    def switched_on(site: str) -> None:
        if site not in shown():
            raise ValueError(f"An admin has switched {PLATFORMS[site]} off in Settings (2 · Social media). "
                             "A post from it can still be added by hand with its link.")

    @app.route("GET", "/api/events")
    def events(body, q):
        inbox = s2.inbox()
        s2.take_numbers()
        briefs = s2.briefs()
        out = [{**e, **s2.measured(e), "search_words": s2.search_words(e["title"]), "captures": s2.captures(e["id"]),
                "brief": briefs.get(e["id"])} for e in s2.events()]
        # newest first, as in Stage 1; an event without a report yet stands where it was begun
        out.sort(key=lambda e: (e["last_seen"] or e.get("started_at") or "", e["id"]), reverse=True)
        names = {o["domain"]: o["name"] for o in inbox.get("outlets") or [] if o.get("domain") and o.get("name")}
        changed = next((x["at"] for x in record.entries(2000) if x["action"] in CHANGES), None)
        return {"events": out, "posts": s2.posts(), "waiting": s2.waiting(),
                "order": "newest first, by each story's latest report", "names": names, "changed_at": changed}

    # -------------------------------------------------- Social Sources

    def normalised(url: str, title: str, selected: str) -> dict:
        """One post's facts from its connector: {"post"}, or {"refused"} when the address is not one post. While Clavis
        Othello is away, the address alone says what it can."""
        try:
            got = clavis.social("post", {"url": url, "title": title, "selected": selected,
                                         "ask": stage_settings.read(models, "stage2")["embed"]})
        except ServiceError:
            post = known_post(url)
            if post["platform"] in SOCIAL and "/" in post["number"]:
                return {"refused": "This address is not one post. Open the post itself, then save it."}
            return {"post": {**post, "title": title, "selected": selected, "words_are": None if selected else "post",
                             "learned": {"author": "address"} if post["author"] else {}}}
        return {"refused": got["refused"]} if got.get("refused") else {"post": got}

    @app.route("GET", "/api/social")
    def social(body, q):
        """What Social Sources shows: the platforms, whether each is switched on and its connector works, and their views."""
        on, note, about = shown(), None, {}
        try:
            about = {c["id"]: c for c in clavis.social("platforms")["platforms"]}
        except ServiceError:
            note = ("Clavis Othello is not answering, so a search cannot be made now. Othello starts it again by itself. "
                    "Pages already open stay open, and posts can still be saved or added by hand.")
        views = models.social("state")
        return {"platforms": [{"id": k, "name": PLATFORMS[k], "on": k in on, "ready": bool(about.get(k, {}).get("ready")) or note is not None,
                               "problem": about.get(k, {}).get("problem"), **views["views"][k]} for k in SOCIAL],
                "native": views["native"], "note": note}

    @app.route("GET", "/api/social/now")
    def social_now(body, q):
        return models.social("state", str(q.get("platform") or ""))

    @app.route("POST", "/api/social/open")
    def social_open(body, q):
        """With words: the platform's own search page, which the person then uses. A link to the platform opens it.
        With neither: the platform where the person left it."""
        site = str(body.get("platform") or "")
        if site not in SOCIAL:
            raise ValueError("Choose X, TikTok or YouTube.")
        switched_on(site)
        words = " ".join(str(body.get("words") or "").split())[:2000]
        url, event_id = None, body.get("event_id")
        if words.lower().startswith(("http://", "https://")):
            url = words
        elif words:
            got = clavis.social("search", {"platform": site, "words": words})
            if got.get("refused"):
                raise ValueError(got["refused"])
            url = got["url"]
        out = models.social("open", site, url=url)
        if words and url != words:
            record.add("social_search", "person", platform=site, words=words[:200], event=event_id)
        return out

    @app.route("POST", "/api/social/do")
    def social_do(body, q):
        return models.social("do", str(body.get("platform") or ""), act=str(body.get("what") or ""))

    @app.route("POST", "/api/social/save")
    def social_save(body, q):
        """The person pressed Save to Othello. Only now are the page's address, title and selected words read. Words that
        may be a comment by someone else are not credited to the post's author: the person says whose they are."""
        site, event_id = str(body.get("platform") or ""), body.get("event_id")
        who = f"{app.session.name()}, in Social Sources"
        if body.get("draft"):
            draft = drafts.pop(str(body["draft"]), None)
            if draft is None:
                raise ValueError("That post is no longer waiting. Press Save to Othello again.")
            post = draft["post"]
            return s2.add_capture({"url": post["url"], "post": post, "event_id": draft["event_id"], "comment": body.get("whose") == "comment",
                                   "handle": body.get("name") if body.get("whose") == "comment" else None}, who)
        page = models.social("read", site)
        got = normalised(page["url"], page["title"], page["selected"])
        if got.get("refused"):
            raise ValueError(got["refused"])
        post = got["post"]
        if post["words_are"] is None:
            for old in list(drafts)[:-20]:
                drafts.pop(old, None)
            key = secrets.token_hex(8)
            drafts[key] = {"post": post, "event_id": event_id}
            return {"whose": key, "words": post["selected"][:300], "author": post["author"], "title": post["title"]}
        return {**s2.add_capture({"url": post["url"], "post": post, "event_id": event_id}, who), "embed": post.get("embed")}

    @app.route("POST", "/api/social/forget")
    def social_forget(body, q):
        site = str(body.get("platform") or "")
        out = models.social("forget", site)
        record.add("social_forgotten", "person", platform=site)
        return out

    # -------------------------------------------------- posts and events

    @app.route("GET", "/api/posts/brief")
    def brief_posts(body, q):
        """For Othello's Saved posts window: what each post is, and where. Not the note, the picture or the reading."""
        return {"posts": [{"id": f"stage2-{p['id']}", "url": p["url"], "title": (p["title"] or p["selected"] or "")[:200], "source": p["handle"],
                           "platform": PLATFORMS.get(p["platform"], p["platform"]), "date": p["posted_at"], "saved_at": p["saved_at"], "by": p["by"]}
                          for p in s2.posts()[:500]]}

    @app.route("POST", "/api/posts/attach")
    def attach(body, q):
        return s2.attach(body.get("ids"), int(body["event_id"]), app.session.name())

    @app.route("POST", "/api/posts/detach")
    def detach(body, q):
        return s2.detach(int(body["id"]), int(body["event_id"]), app.session.name())

    @app.route("POST", "/api/posts/start-event")
    def start_event(body, q):
        """Stage 1 creates the event; its number usually comes back in a few seconds."""
        out = s2.start_event(body.get("title"), body.get("ids"), app.session.name(), begun(body))
        end = time.time() + 8
        while out["event_id"] is None and time.time() < end:
            time.sleep(0.25)
            s2.take_numbers()
            out["event_id"] = s2.request_number(out["request"])
        return out

    @app.route("POST", "/api/browse")
    def browse(body, q):
        """Open a platform's own search in its research window, for the person to search and choose posts."""
        site = body.get("site")
        words = " ".join(str(body.get("words") or "").split())[:200]
        if site not in SEARCH or not words:
            raise ValueError("Choose a platform and give search words")
        switched_on(site)
        event_id = int(body["event_id"])
        event = s2.event(event_id)
        url = SEARCH[site].format(q=urllib.parse.quote(words))
        res = clavis.browse(url, {"to": f"http://127.0.0.1:{app.port}/api/capture", "key": capture_key, "app": "Othello",
                                  "label": f"Event {event_id}: {(event or {}).get('title', '')[:80]}",
                                  "platform": site})
        if res.get("refused"):
            raise ValueError(res["refused"])
        record.add("research_window_opened", "person", site=site, words=words, event=event_id)
        return {"opened": res.get("opened", False), "url": url}

    @app.route("POST", "/api/capture", open_route=True)
    def capture(body, q, headers):
        """Clavis's Save panel sends a post here, only when the person presses Save."""
        if not secrets.compare_digest(headers.get("X-App-Key") or "", capture_key):
            raise PermissionError("not allowed")
        return s2.add_capture({k: v for k, v in body.items() if k != "post"}, f"{app.session.name()}, in the research window")

    @app.route("POST", "/api/captures")
    def add_by_hand(body, q):
        """A link, with words or a screenshot. An address that is not one post is kept too, as the page it is."""
        url = str(body.get("url") or "").strip()
        post = None
        if platform_and_handle(url)[0] in SOCIAL:
            post = normalised(url, "", str(body.get("selected") or "")).get("post")
        got = s2.add_capture({**body, "post": post}, f"{app.session.name()}, by hand")
        if begun(body):
            record.add("post_note", app.session.name(), post=got["id"], **begun(body))
        return got

    @app.route("POST", "/api/captures/remove")
    def remove(body, q):
        return s2.remove(int(body["id"]), app.session.name())

    @app.route("POST", "/api/captures/author")
    def author(body, q):
        return s2.set_author(int(body["id"]), body.get("author"), "person")

    def event_title(eid: int) -> str:
        e = s2.event(eid)
        if not e:
            raise ValueError(f"There is no event {eid} from Stage 1.")
        t = e["title"]
        return "“" + (t if len(t) <= 70 else t[:69].rstrip() + "…") + "”"

    @app.route("POST", "/api/read")
    def read(body, q):
        eid = int(body["event_id"])
        return jobs.start("Reading the saved posts on " + event_title(eid), s2.read_all, eid, about={"step": 3, "event_id": eid})

    @app.route("POST", "/api/brief")
    def brief(body, q):
        eid = int(body["event_id"])
        return jobs.start("Writing the brief on " + event_title(eid), s2.brief, eid, about={"step": 4, "event_id": eid})

    @app.route("POST", "/api/handover")
    def handover(body, q):
        return s2.handover()

    @app.route("GET", "/api/record")
    def get_record(body, q):
        return {"entries": record.entries(), "check": record.verify()}

    return args, app


def main(argv=None):
    args, app = build(argv)
    serve_forever(app, args.port, args.dir)


if __name__ == "__main__":
    sys.exit(main())
