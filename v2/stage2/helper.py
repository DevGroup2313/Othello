"""Stage 2's helper: a separate program, in its own folder, with its own page and its own short list of addresses.
It may reach the host's model gateway and Clavis, and nothing else: it never contacts X or TikTok itself."""

from __future__ import annotations

import secrets
import sys
import urllib.parse
from pathlib import Path

from ..common.helper import Jobs, serve_forever, setup
from .core import Stage2

PAGE = Path(__file__).parent / "page"
SEARCH = {
    "x": "https://x.com/search?q={q}&f=live",
    "tiktok": "https://www.tiktok.com/search?q={q}",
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
                "made_at": inbox.get("made_at"), "events": len(inbox["events"])}, "allowed": sorted(sb.allow)}

    @app.route("GET", "/api/events")
    def events(body, q):
        inbox = s2.inbox()
        briefs = s2.briefs()
        return {"events": [{**e, "search_words": s2.search_words(e["title"]), "captures": s2.captures(e["id"]),
                            "brief": briefs.get(e["id"])} for e in inbox["events"]],
                "unfiled": [c for c in s2.captures() if c["event_id"] is None]}

    @app.route("POST", "/api/browse")
    def browse(body, q):
        """Open X or TikTok's own search in Clavis's research window, for the person to search and choose posts."""
        site = body.get("site")
        words = " ".join(str(body.get("words") or "").split())[:200]
        if site not in SEARCH or not words:
            raise ValueError("Choose X or TikTok and give search words")
        event_id = int(body["event_id"])
        event = s2.event(event_id)
        url = SEARCH[site].format(q=urllib.parse.quote(words))
        res = clavis.browse(url, {"to": f"http://127.0.0.1:{app.port}/api/capture", "key": capture_key, "app": "Othello",
                                  "label": f"Event {event_id}: {(event or {}).get('title', '')[:80]}"})
        if res.get("refused"):
            raise ValueError(res["refused"])
        record.add("research_window_opened", "person", site=site, words=words, event=event_id)
        return {"opened": res.get("opened", False), "url": url}

    @app.route("POST", "/api/capture", open_route=True)
    def capture(body, q, headers):
        """Clavis's Save panel sends a post here, only when the person presses Save."""
        if not secrets.compare_digest(headers.get("X-App-Key") or "", capture_key):
            raise PermissionError("not allowed")
        return s2.add_capture(body, "a person, in Clavis")

    @app.route("POST", "/api/captures")
    def add_by_hand(body, q):
        return s2.add_capture(body, "a person, by hand")

    @app.route("POST", "/api/captures/remove")
    def remove(body, q):
        s2.x("DELETE FROM captures WHERE id = ?", (int(body["id"]),))
        record.add("post_removed", "person", id=body["id"])

    @app.route("POST", "/api/captures/move")
    def move(body, q):
        s2.x("UPDATE captures SET event_id = ? WHERE id = ?", (int(body["event_id"]), int(body["id"])))

    @app.route("POST", "/api/read")
    def read(body, q):
        return jobs.start(f"Read saved posts for event {int(body['event_id'])}", s2.read_all, int(body["event_id"]))

    @app.route("POST", "/api/brief")
    def brief(body, q):
        return jobs.start(f"Write the brief for event {int(body['event_id'])}", s2.brief, int(body["event_id"]))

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
