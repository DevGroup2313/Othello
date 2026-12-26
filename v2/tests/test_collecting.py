"""The progress of a collection: which source is read now, one bar for the whole run, true counts, and every source that failed."""

import types

from v2.common.record import Record
from v2.common.sandbox import Sandbox
from v2.stage1 import pipeline
from v2.stage1.store import Store


class NoTranslator:
    def headlines(self, rows):
        return {"rows": [{"code": "en", "language": "English"} for _ in rows], "ready": False}


def make(tmp_path, monkeypatch, feeds):
    sb = Sandbox(tmp_path / "s1", [], stage="stage1")
    db = Store(sb.path("data", "stage1.sqlite3"))
    for name in feeds:
        db.run("INSERT INTO sources (kind, name, url) VALUES ('rss', ?, ?)", (name, f"https://{name.lower()}.example/feed"))

    class Finder:
        def __init__(self, *a):
            pass

        def read(self, url, *a):
            got = feeds[next(n for n in feeds if n.lower() in url)]
            if isinstance(got, Exception):
                raise got
            return types.SimpleNamespace(url=url, how="given", records=[
                {"url": f"https://news.example/{u}", "headline": f"Headline {u}", "published_at": None, "time_source": "none"} for u in got])
    monkeypatch.setattr(pipeline, "FeedFinder", Finder)
    return pipeline.Stage1(sb, db, Record(sb.path("data", "record.jsonl")), None, NoTranslator())


def test_the_display_is_told_the_source_the_bar_and_true_counts(tmp_path, monkeypatch):
    s1 = make(tmp_path, monkeypatch, {"Alpha": range(25), "Beta": RuntimeError("HTTP 503 from this site"), "Gamma": range(20, 30)})
    told = []
    out = s1.collect(lambda done, total, message, **more: told.append({"done": done, "total": total, "message": message, **more}))
    assert told[0]["message"] == "Alpha RSS, 1 of 3" and (told[0]["nth"], told[0]["of"]) == (1, 3)
    bar = [t["done"] / t["total"] for t in told]
    assert bar == sorted(bar) and 0 <= bar[0] and bar[-1] <= 1                       # it never goes back
    assert [t["new"] for t in told if t["source"] == "Alpha RSS"] == [0, 10, 20]     # counted while a source is read
    gamma = [t for t in told if t["source"] == "Gamma RSS"][0]
    assert gamma["errors"] == [{"source": "Beta RSS", "error": "HTTP 503 from this site"}]
    assert told[-1]["phase"] == "languages" and told[-1]["duplicates"] == 5
    assert (out["new"], out["seen"], out["sources"]) == (30, 35, 3)
    assert out["read"] == [{"source": "Alpha RSS", "new": 25, "duplicates": 0, "failed": False}, {"source": "Beta RSS", "new": 0, "duplicates": 0, "failed": True},
                           {"source": "Gamma RSS", "new": 5, "duplicates": 5, "failed": False}]


def test_research_can_go_on_while_headlines_are_collected():
    from v2.common.helper import Jobs
    import threading
    hold = threading.Event()
    record = types.SimpleNamespace(add=lambda *a, **k: None)
    collecting, jobs = Jobs(record), Jobs(record)
    collecting.start("Collecting headlines", hold.wait, 5)
    assert jobs.start("Researching", lambda: 1)["id"]            # its own place: not refused
    hold.set()
