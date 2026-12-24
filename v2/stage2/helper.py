"""Stage 2's helper: a separate program, in its own folder, with its own page and its own short list of addresses.
It may reach the host's model gateway and Clavis, and nothing else: it never contacts a social media site itself."""

from __future__ import annotations

import secrets
import sys
import urllib.parse
from pathlib import Path

from ..common import settings as stage_settings
from ..common.helper import Jobs, serve_forever, setup
from .core import PLATFORMS, Stage2

PAGE = Path(__file__).parent / "page"
# record entries that change what Stage 3 would receive (so step 5 can say the posts changed since they were sent)
CHANGES = {"post_saved", "post_removed", "post_moved", "posts_read", "brief_written", "post_author_added"}
# Each platform's own search page, opened in that platform's research window for the person to use. Instagram's and
# Facebook's search pages usually ask you to sign in first. These addresses are the platforms' own and may change.
SEARCH = {
    "x": "https://x.com/search?q={q}&f=live",
    "tiktok": "https://www.tiktok.com/search?q={q}",
    "youtube": "https://www.youtube.com/results?search_query={q}",
    "instagram": "https://www.instagram.com/explore/search/keyword/?q={q}",
    "facebook": "https://www.facebook.com/search/posts/?q={q}",
    "reddit": "https://www.reddit.com/search/?q={q}&sort=new",
}


def build(argv=None):
    args, sb, record, app, clavis, models = setup("stage2", PAGE, argv)
    jobs = Jobs(record)
    s2 = Stage2(sb, record, models, progress=jobs.progress)
    capture_key = secrets.token_urlsafe(24)   # given to Clavis with each research window; checked on every save

    @app.route("GET", "/api/state")
    def state(body, q):
        try:
            c = clavis.status()
            clavis_state = {"ok": True, "browse": c.get("browse")}
        except Exception as e:
            clavis_state = {"ok": False, "error": str(e)}
        inbox = s2.inbox()
        return {"jobs": jobs.state(), "clavis": clavis_state, "inbox": {"missing": inbox.get("missing", False),
                "made_at": inbox.get("made_at"), "events": len(inbox["events"])}, "allowed": sorted(sb.allow),
                "handover": s2.handover_state(), "platforms": [[k, PLATFORMS[k]] for k in shown()]}

    def shown() -> list[str]:
        """The platforms an admin chose to show in step 2 (Settings, 2 · Social media)."""
        return [k for k in stage_settings.read(models, "stage2")["platforms"] if k in SEARCH]

    @app.route("GET", "/api/events")
    def events(body, q):
        inbox = s2.inbox()
        briefs = s2.briefs()
        out = [{**e, **s2.measured(e), "search_words": s2.search_words(e["title"]), "captures": s2.captures(e["id"]),
                "brief": briefs.get(e["id"])} for e in inbox["events"]]
        out.sort(key=lambda e: (e["last_seen"] or "", e["id"]), reverse=True)   # newest first, as in Stage 1
        names = {o["domain"]: o["name"] for o in inbox.get("outlets") or [] if o.get("domain") and o.get("name")}
        changed = next((x["at"] for x in record.entries(2000) if x["action"] in CHANGES), None)
        return {"events": out, "unfiled": [c for c in s2.captures() if c["event_id"] is None],
                "order": "newest first, by each story's latest report", "names": names, "changed_at": changed}

    @app.route("POST", "/api/browse")
    def browse(body, q):
        """Open a platform's own search in its research window, for the person to search and choose posts."""
        site = body.get("site")
        words = " ".join(str(body.get("words") or "").split())[:200]
        if site not in SEARCH or not words:
            raise ValueError("Choose a platform and give search words")
        if site not in shown():
            raise ValueError(f"An admin has turned off {PLATFORMS[site]} in Settings (2 · Social media). "
                             "A post from it can still be added by hand with its link.")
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
        return s2.add_capture(body, f"{app.session.name()}, in the research window")

    @app.route("POST", "/api/captures")
    def add_by_hand(body, q):
        return s2.add_capture(body, f"{app.session.name()}, by hand")

    @app.route("POST", "/api/captures/remove")
    def remove(body, q):
        s2.x("DELETE FROM captures WHERE id = ?", (int(body["id"]),))
        record.add("post_removed", "person", id=body["id"])

    @app.route("POST", "/api/captures/author")
    def author(body, q):
        return s2.set_author(int(body["id"]), body.get("author"), "person")

    @app.route("POST", "/api/captures/move")
    def move(body, q):
        s2.x("UPDATE captures SET event_id = ? WHERE id = ?", (int(body["event_id"]), int(body["id"])))
        record.add("post_moved", "person", id=body["id"], event=body["event_id"])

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
