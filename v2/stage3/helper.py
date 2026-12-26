"""Stage 3's helper: a separate program, in its own folder, with its own page and its own short list of addresses.
It reads Stage 1's and Stage 2's hand-overs (copied read-only into its inbox) and may reach only the host's model
gateway. It never contacts a website. Exports are written to its own outbox/exports folder."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from ..common.drafting import Drafts
from ..common.helper import Jobs, serve_forever, setup
from .core import DOCS, Stage3

PAGE = Path(__file__).parent / "page"


def build(argv=None):
    args, sb, record, app, clavis, models = setup("stage3", PAGE, argv)
    jobs = Jobs(record)
    s3 = Stage3(sb, record, models, progress=jobs.progress, who=app.session.name, live=jobs.text)
    Drafts(app, record, models, "field_draft_3", {"notes": s3.field_notes, "story": s3.field_story})

    def eid_of(body, q=None) -> int:
        try:
            return int(body.get("event_id") if body else q.get("event_id"))
        except (TypeError, ValueError, AttributeError):
            raise ValueError("Choose an event first.")

    def doc_of(body) -> str:
        doc = body.get("doc")
        if doc not in DOCS:
            raise ValueError("Say which text: the story or the fact sheet.")
        return doc

    def title(eid: int) -> str:
        t = s3.event(eid)["title"]
        return "“" + (t if len(t) <= 70 else t[:69].rstrip() + "…") + "”"

    @app.route("GET", "/api/state")
    def state(body, q):
        i1, i2 = s3.inbox1(), s3.inbox2()
        try:
            info = models.info()
            which = info.get("tasks") or {}
        except Exception as e:
            info, which = {}, {"error": str(e)}
        return {"jobs": jobs.state(), "user": app.session.user,
                "inbox": {"stage1": {"missing": i1.get("missing", False), "made_at": i1.get("made_at"), "events": len(i1["events"])},
                          "stage2": {"missing": i2.get("missing", False), "made_at": i2.get("made_at"), "events": len(i2["events"])}},
                "models": {k: which.get(k) for k in ("fact_sheet", "story_draft", "writing_check")} if "error" not in which else which,
                "model_choices": info.get("choices") or [],
                "exports_folder": str(sb.path("outbox", "exports"))}

    @app.route("GET", "/api/live")
    def live(body, q):
        """What the model has written so far. The page asks several times a second, only while a model writes."""
        return jobs.live()

    @app.route("GET", "/api/events")
    def events(body, q):
        return {"events": s3.events(), "order": "newest first, by each story's latest report"}

    @app.route("GET", "/api/event")
    def event(body, q):
        return s3.workspace(eid_of(None, q))

    @app.route("POST", "/api/notes")
    def notes(body, q):
        return s3.save_notes(eid_of(body), body.get("notes"), body.get("input") or "typed", body.get("drafted_by"))

    @app.route("POST", "/api/sources/add")
    def add_source(body, q):
        return s3.add_source(eid_of(body), str(body.get("key") or ""))

    @app.route("POST", "/api/sources/remove")
    def remove_source(body, q):
        s3.remove_source(eid_of(body), int(body["n"]))

    @app.route("POST", "/api/sources/label")
    def label(body, q):
        s3.set_label(eid_of(body), int(body["n"]), str(body.get("label")))

    @app.route("POST", "/api/refs/edit")
    def edit_ref(body, q):
        return s3.edit_ref(eid_of(body), str(body.get("ref") or ""), body.get("author"), body.get("date"))

    @app.route("POST", "/api/model")
    def pick_model(body, q):
        return {"picks": s3.pick_model(eid_of(body), str(body.get("task") or ""), body.get("model"))}

    @app.route("POST", "/api/plan")
    def plan(body, q):
        return s3.save_plan(eid_of(body), body.get("make"), body.get("story_writer"))

    @app.route("POST", "/api/save")
    def save(body, q):
        eid, doc = eid_of(body), doc_of(body)
        v = s3.save_version(eid, doc, body.get("body"), body.get("input") or "typed", note=body.get("note") or "",
                            assisted=body.get("assisted"), model=str(body.get("drafted_by") or "")[:120] or None)
        return {"version": v, "check": s3.check(eid, doc)}

    @app.route("POST", "/api/restore")
    def restore(body, q):
        eid, doc = eid_of(body), doc_of(body)
        s3.restore(eid, doc, int(body["version_id"]))
        return {"check": s3.check(eid, doc)}

    @app.route("POST", "/api/check")
    def check(body, q):
        return s3.check(eid_of(body), doc_of(body))

    @app.route("POST", "/api/check/model")
    def model_check(body, q):
        eid, doc = eid_of(body), doc_of(body)
        return jobs.start(f"Writing check of the {DOCS[doc].lower()} on " + title(eid), s3.model_check, eid, doc,
                          about={"step": 4, "event_id": eid, "doc": doc})

    @app.route("POST", "/api/checked")
    def checked(body, q):
        return s3.mark_checked(eid_of(body), doc_of(body))

    @app.route("POST", "/api/preview")
    def preview(body, q):
        return s3.preview(eid_of(body), doc_of(body), body.get("body"))

    @app.route("POST", "/api/factsheet")
    def factsheet(body, q):
        eid = eid_of(body)
        s3.can_write_fact_sheet(eid)
        return jobs.start("Writing the fact sheet on " + title(eid), s3.fact_sheet, eid, about={"step": 3, "event_id": eid, "doc": "factsheet"})

    @app.route("POST", "/api/draft")
    def draft(body, q):
        eid = eid_of(body)
        s3.can_draft_story(eid)
        return jobs.start("Drafting the story on " + title(eid), s3.draft_story, eid, about={"step": 3, "event_id": eid, "doc": "story"})

    @app.route("POST", "/api/export")
    def export(body, q):
        return s3.export(eid_of(body), str(body.get("format") or ""))

    @app.route("POST", "/api/exports/open")
    def open_exports(body, q):
        """Shows the exports folder in Finder, File Explorer or the file manager. Nothing leaves this computer."""
        folder = sb.path("outbox", "exports")
        folder.mkdir(parents=True, exist_ok=True)
        try:
            if sys.platform == "darwin":
                subprocess.Popen(["open", str(folder)])
            elif sys.platform.startswith("win"):
                os.startfile(str(folder))   # noqa: S606 (a folder of this stage's own)
            else:
                subprocess.Popen(["xdg-open", str(folder)])
        except (OSError, AttributeError) as e:
            raise ValueError(f"The folder could not be opened ({e}). It is {folder}")
        return {"folder": str(folder)}

    @app.route("GET", "/api/record")
    def get_record(body, q):
        return {"entries": record.entries(), "check": record.verify()}

    return args, app


def main(argv=None):
    args, app = build(argv)
    serve_forever(app, args.port, args.dir)


if __name__ == "__main__":
    sys.exit(main())
