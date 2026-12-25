"""Othello Social: posts with and without an event, events begun from posts, and the platforms' views."""

from __future__ import annotations

import importlib.util
import json
import sqlite3
import time
from pathlib import Path

import pytest

from v2 import social as V
from v2.common.record import Record
from v2.common.sandbox import Sandbox
from v2.stage1.pipeline import Stage1
from v2.stage1.store import Store
from v2.stage2.core import Stage2, known_post

ROOT = Path(__file__).resolve().parents[2]


def connectors():
    f = ROOT / "vendor" / "clavis-othello" / "platforms" / "othello" / "social" / "__init__.py"
    if not f.exists():
        pytest.skip("Clavis Othello's files are not here")
    spec = importlib.util.spec_from_file_location("social_connectors", f)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class Models:
    def __init__(self, reply=None):
        self.reply, self.asked = reply or {}, []

    def chat(self, task, system, user, **kw):
        self.asked.append(user)
        return {"text": json.dumps(self.reply), "model": "stub/model"}


def stage2(tmp_path, events=(), name="stage2"):
    sb = Sandbox(tmp_path / name, [], stage="stage2")
    sb.write_json("inbox/stage1.json", {"events": [{"id": i, "title": t, "claims": [{"outlet": "a.example", "text": "300 homes were flooded"}]}
                                                    for i, t in events]})
    return Stage2(sb, Record(sb.path("data", "record.jsonl")), Models({"stance": "neutral", "links_to_news": []}))


def save(s2, url, event_id=None, selected="", **more):
    return s2.add_capture({"url": url, "event_id": event_id, "selected": selected, **more}, "Sam")


# ------------------------------------------------------------------ one post is one post

ADDRESSES = ["https://x.com/jack/status/20", "https://twitter.com/jack/status/20?s=20", "https://mobile.twitter.com/jack/statuses/20/photo/1",
             "https://x.com/i/web/status/20", "https://www.tiktok.com/@scout2015/video/6718335390845095173?lang=en",
             "https://www.tiktok.com/@a.b/photo/6718335390845095173", "https://youtu.be/jNQXAC9IVRw?si=1", "https://www.youtube.com/watch?t=3&v=jNQXAC9IVRw",
             "https://www.youtube.com/shorts/jNQXAC9IVRw", "https://m.youtube.com/watch?v=jNQXAC9IVRw&lc=UgxAbCdEfGh123456", "https://www.youtube.com/live/jNQXAC9IVRw"]


def test_the_connectors_and_stage2_give_a_post_the_same_number():
    c = connectors()
    for u in ADDRESSES:
        a, b = c.post(u), known_post(u)
        assert [a[k] for k in ("platform", "number", "part", "url", "author")] == [b[k] for k in ("platform", "number", "part", "url", "author")], u
    for u in ("https://x.com/jack", "https://www.tiktok.com/@a", "https://www.youtube.com/@jawed", "https://vm.tiktok.com/ZM1/"):
        with pytest.raises(c.NotAPost):
            c.post(u)
        assert "/" in known_post(u)["number"]            # not one post: Stage 2 knows it by its whole address


def test_the_same_post_is_kept_once_with_or_without_an_event(tmp_path):
    s2 = stage2(tmp_path, [(1, "Flood"), (2, "Storm")])
    a = save(s2, "https://x.com/jack/status/20", selected="Water everywhere")
    b = save(s2, "https://twitter.com/jack/status/20?s=20", selected="water, everywhere!")       # another link, the same words
    assert b["duplicate"] and b["id"] == a["id"] and b["added"] == [] and len(s2.posts()) == 1   # both were kept before this fix
    c = save(s2, "https://x.com/jack/status/20", 1, selected="No warning came")
    assert c["attached"] and c["added"] == ["selected"]
    post = s2.posts()[0]
    assert post["events"] == [1] and post["selected"] == "Water everywhere\n\nNo warning came"
    assert save(s2, "https://x.com/jack/status/20", 2)["attached"] and s2.posts()[0]["events"] == [1, 2]
    assert not save(s2, "https://x.com/jack/status/20", 2)["attached"]
    assert not save(s2, "https://x.com/jack/status/21").get("duplicate")
    # the same page from a platform without a connector, with what sites add to follow a link
    save(s2, "https://www.reddit.com/r/news/comments/1/a/?utm_source=share")
    assert save(s2, "https://reddit.com/r/news/comments/1/a")["duplicate"]
    assert [e["action"] for e in s2.record.entries()].count("post_saved_again") == 5 and s2.record.verify()["ok"]


def test_two_savings_at_the_same_moment_keep_one_post(tmp_path):
    import threading
    s2 = stage2(tmp_path)
    ts = [threading.Thread(target=save, args=(s2, "https://x.com/jack/status/20")) for _ in range(12)]
    [t.start() for t in ts], [t.join() for t in ts]
    assert len(s2.posts()) == 1


def test_a_comment_is_its_writers_and_never_the_authors_of_the_post_above(tmp_path):
    s2 = stage2(tmp_path, [(1, "Flood")])
    url = "https://www.youtube.com/watch?v=jNQXAC9IVRw"
    facts = {**known_post(url), "author": "jawed", "title": "Me at the zoo", "posted_at": "2005-04-23", "learned": {"author": "embed"}}
    save(s2, url, 1, post=facts)
    save(s2, url, 1, post={**facts, "selected": "I was there"}, comment=True, handle="Ann Lee")
    save(s2, url, 1, post={**facts, "selected": "Me too"}, comment=True, handle="Bo")
    assert save(s2, url, 1, post={**facts, "selected": "I was  there."}, comment=True, handle="Ann Lee")["duplicate"]
    video, ann, bo = s2.captures(1)
    assert (video["handle"], ann["handle"], bo["handle"]) == ("jawed", "Ann Lee", "Bo")
    assert ann["comment_on"] == {"title": "Me at the zoo", "author": "jawed"} and ann["posted_at"] is None and video["posted_at"] == "2005-04-23"
    nameless = save(s2, url, None, post={**facts, "selected": "Who knows"}, comment=True)
    assert nameless["handle"] is None                    # unknown is said, not filled with the video's author
    with pytest.raises(ValueError, match="Select the comment"):
        save(s2, url, None, post=facts, comment=True)
    s2.read(ann["id"], 1)
    assert "Comment, written under another person's post, by Ann Lee" in s2.models.asked[-1]
    # Stage 3 cites each as its own work
    from v2.stage3.core import Stage3
    s2.handover()
    sb = Sandbox(tmp_path / "stage3", [], stage="stage3")
    sb.write_json("inbox/stage1.json", {"events": [{"id": 1, "title": "Flood", "articles": [], "claims": []}], "outlets": []})
    sb.write_json("inbox/stage2.json", s2.sb.read_json("outbox/handover.json"))
    s3 = Stage3(sb, Record(sb.path("data", "record.jsonl")), Models())
    refs = {r["author"]: r for r in s3.refs(1).values()}
    assert set(refs) == {"jawed", "Ann Lee", "Bo"} and refs["Ann Lee"]["description"] == "Comment on the video “Me at the zoo”"
    assert refs["jawed"]["date"] == "2005-04-23" and refs["jawed"]["video"] and not refs["Bo"]["video"]


def test_a_post_can_belong_to_several_events_and_is_read_for_each(tmp_path):
    s2 = stage2(tmp_path, [(1, "Flood"), (2, "Storm")])
    a = save(s2, "https://x.com/jack/status/20", selected="Water")["id"]
    b = save(s2, "https://x.com/jack/status/21", selected="Wind")["id"]
    assert s2.attach([a, b, 99], 1, "Sam")["attached"] == 2 and s2.attach([a], 2, "Sam")["attached"] == 1 and s2.attach([a], 2, "Sam")["attached"] == 0
    s2.read_all(1)
    assert s2.captures(1)[0]["reading"] and s2.captures(2)[0]["reading"] is None      # each event has its own news claims
    save(s2, "https://x.com/jack/status/20", selected="More words")
    assert s2.captures(1)[0]["reading"] is None                                        # its words changed: read it again
    s2.detach(a, 1, "Sam")
    assert [p["id"] for p in s2.captures(1)] == [b] and [p["id"] for p in s2.captures(2)] == [a]
    s2.remove(a, "Sam")
    assert s2.captures(2) == [] and [p["id"] for p in s2.posts()] == [b]
    with pytest.raises(ValueError):
        s2.attach([b], 7, "Sam")
    with pytest.raises(ValueError):
        s2.attach([], 1, "Sam")
    assert {"post_attached", "post_detached", "post_removed", "post_saved"} <= {e["action"] for e in s2.record.entries()}


def test_posts_an_older_othello_kept_are_carried_over_unchanged(tmp_path):
    sb = Sandbox(tmp_path / "stage2", [], stage="stage2")
    f = sb.path("data", "stage2.sqlite3")
    f.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(f)
    c.executescript("""CREATE TABLE captures (id INTEGER PRIMARY KEY, event_id INTEGER, platform TEXT NOT NULL, url TEXT NOT NULL,
  handle TEXT, title TEXT, selected TEXT, note TEXT, picture TEXT, by TEXT NOT NULL, saved_at TEXT NOT NULL, UNIQUE (event_id, url, selected));
CREATE TABLE readings (capture_id INTEGER PRIMARY KEY REFERENCES captures(id) ON DELETE CASCADE, result TEXT NOT NULL, model TEXT, read_at TEXT NOT NULL);
CREATE TABLE briefs (event_id INTEGER PRIMARY KEY, brief TEXT NOT NULL, model TEXT, made_at TEXT NOT NULL, captures INTEGER NOT NULL);""")
    rows = [(3, 1, "x", "https://twitter.com/jack/status/20?s=1", "@jack", "t", "one", "n", "pictures/1.img", "Sam", "2026-12-01T00:00:00Z"),
            (5, None, "x", "https://x.com/jack/status/20", "@jack", "", "one", "", None, "Sam", "2026-12-02T00:00:00Z"),
            (6, None, "x", "https://x.com/jack/status/20", "@jack", "", "one", "", None, "Sam", "2026-12-02T00:00:00Z"),
            (9, 2, "news.example", "https://news.example/a", None, "", "", "", None, "Ann", "2026-12-03T00:00:00Z")]
    c.executemany("INSERT INTO captures VALUES (?,?,?,?,?,?,?,?,?,?,?)", rows)
    c.execute("INSERT INTO readings VALUES (3, '{\"stance\": \"questions\"}', 'm', '2026-12-01T00:00:01Z')")
    c.execute("INSERT INTO briefs VALUES (1, '{}', 'm', 'x', 1)")
    c.commit(), c.close()
    s2 = Stage2(sb, Record(sb.path("data", "record.jsonl")), Models())
    got = {p["id"]: p for p in s2.posts()}
    for r in rows:
        assert [got[r[0]][k] for k in ("platform", "url", "handle", "title", "selected", "note", "picture", "by", "saved_at")] == list(r[2:])
    assert [got[i]["events"] for i in (3, 5, 6, 9)] == [[1], [], [], [2]]
    assert s2.captures(1)[0]["reading"] == {"stance": "questions"} and 1 in s2.briefs()
    tables = {r["name"] for r in s2.q("SELECT name FROM sqlite_master WHERE type='table'")}
    assert "captures" not in tables and "readings" not in tables
    assert save(s2, "https://x.com/jack/status/20", 1)["id"] == 3        # an old post is known by its number too
    again = Stage2(sb, Record(sb.path("data", "record.jsonl")), Models())
    assert len(again.posts()) == 4 and [e["action"] for e in again.record.entries()].count("posts_carried_over") == 1


# ------------------------------------------------------------------ an event that begins from posts

def pass_on(tmp_path, src, name, dst, as_name=None):
    (tmp_path / dst / "inbox").mkdir(parents=True, exist_ok=True)
    (tmp_path / dst / "inbox" / (as_name or name)).write_bytes((tmp_path / src / "outbox" / name).read_bytes())


class NoNews:
    def __init__(self, results=()):
        self.results, self.asked = list(results), []

    def news(self, *a):
        self.asked.append(a)
        return {"results": self.results}

    def read(self, url):
        return {"refused": "robots.txt"}


def test_an_event_begun_from_posts_gets_its_number_from_stage1_and_says_where_it_began(tmp_path):
    s2 = stage2(tmp_path, [(1, "Flood")])
    sb1 = Sandbox(tmp_path / "stage1", [], stage="stage1")
    db = Store(sb1.path("data", "stage1.sqlite3"))
    db.run("INSERT INTO events (title, created_at, method) VALUES ('Flood', '2026-12-20T00:00:00Z', 'headline similarity')")
    clavis = NoNews()
    s1 = Stage1(sb1, db, Record(sb1.path("data", "record.jsonl")), clavis, Models())
    a = save(s2, "https://x.com/jack/status/20", selected="The bridge fell")["id"]
    with pytest.raises(ValueError, match="title"):
        s2.start_event(" ", [a], "Sam")
    with pytest.raises(ValueError, match="at least one"):
        s2.start_event("Bridge falls", [], "Sam")
    out = s2.start_event("  Bridge falls in the harbour ", [a], "Sam")
    assert out["event_id"] is None and s2.waiting()[0]["title"] == "Bridge falls in the harbour"
    assert not (tmp_path / "stage1" / "inbox" / "new_events.json").exists()   # Stage 2 wrote only in its own folder
    pass_on(tmp_path, "stage2", "new_events.json", "stage1")
    assert s1.take_social_events() == 1 and s1.take_social_events() == 0      # the same request never makes two events
    pass_on(tmp_path, "stage1", "event_numbers.json", "stage2")
    assert s2.take_numbers() == 1 and s2.take_numbers() == 0
    assert s2.request_number(out["request"]) == 2 and s2.posts()[0]["events"] == [2] and s2.waiting() == []
    e = s2.event(2)
    assert e["origin"] == "social" and e["not_sent_on"] and e["articles"] == []
    ev = db.one("SELECT * FROM events WHERE id = 2")
    assert (ev["origin"], ev["started_by"]) == ("social", "Sam") and json.loads(ev["social_posts"])[0]["url"] == "https://x.com/jack/status/20"
    # it can be researched in the news like any other; without a report it goes on saying it began from social media
    s1.research(2)
    assert clavis.asked and clavis.asked[0][0] == "Bridge falls in the harbour"
    s1.handover()
    sent = next(x for x in sb1.read_json("outbox/handover.json")["events"] if x["id"] == 2)
    assert sent["origin"] == "social" and sent["outlet_count"] == 0 and sent["started_by"] == "Sam"
    pass_on(tmp_path, "stage1", "handover.json", "stage2", "stage1.json")
    assert [x["id"] for x in s2.events()] == [1, 2] and "not_sent_on" not in s2.event(2)      # Stage 1's own list has it now
    s2.handover()
    from v2.stage3.core import ONLY_SOCIAL, Stage3
    sb3 = Sandbox(tmp_path / "stage3", [], stage="stage3")
    pass_on(tmp_path, "stage1", "handover.json", "stage3", "stage1.json")
    pass_on(tmp_path, "stage2", "handover.json", "stage3", "stage2.json")
    s3 = Stage3(sb3, Record(sb3.path("data", "record.jsonl")), Models())
    listed = {x["id"]: x for x in s3.events()}
    assert listed[2]["only_social"] and listed[2]["posts"] == 1 and not listed[1]["only_social"]
    assert "not news evidence" in ONLY_SOCIAL and s3.workspace(2)["event"]["only_social"]
    assert not Stage3.only_social({**sent, "articles": [{"url": "https://a.example/1"}]})     # a news report was found: the mark goes
    actions = {e["action"] for e in s2.record.entries()}
    assert {"event_started_from_social", "event_numbered"} <= actions


# ------------------------------------------------------------------ the platforms' views

ABOUT = [{"id": "x", "ready": True, "name": "X", "home": "https://x.com/", "hosts": ["x.com", "twitter.com"], "sign_in": ["accounts.google.com"], "away": []},
         {"id": "tiktok", "ready": True, "name": "TikTok", "home": "https://www.tiktok.com/", "hosts": ["tiktok.com"], "sign_in": [], "away": ["/link/"]},
         {"id": "youtube", "ready": True, "name": "YouTube", "home": "https://www.youtube.com/", "hosts": ["youtube.com", "youtu.be"],
          "sign_in": ["accounts.google.com"], "away": ["/redirect"]}]


class FakeView:
    made = []

    @staticmethod
    def on_window_thread(window, work):
        work()

    def __init__(self, tab):
        self.tab, self.did, self.words = tab, [], "chosen words"
        FakeView.made.append(self)

    def __getattr__(self, name):
        return lambda *a: self.did.append((name, *a))

    def load(self, url):
        self.did.append(("load", url))
        self.tab.state.update(url=url, title="A page", loading=False)

    def selected(self, done):
        done(self.words)


@pytest.fixture
def views(tmp_path, monkeypatch):
    import v2.webtab
    monkeypatch.setattr(v2.webtab, "backend", lambda: FakeView)
    FakeView.made = []
    away = []
    v = V.SocialViews(tmp_path / "social", lambda: ABOUT, away.append)
    v.window, v.away = object(), away
    return v


def test_a_view_is_made_only_when_opened_and_only_one_is_shown(views):
    assert not FakeView.made and views.state()["views"]["x"]["open"] is False
    views.place("x", 0, 0, 100, 100, 1, True)
    assert not FakeView.made                             # keeping room for a platform does not open it
    views.open("x"), views.open("youtube", "https://www.youtube.com/results?search_query=flood")
    x, y = FakeView.made
    assert x.did[0] == ("load", "https://x.com/") and len(FakeView.made) == 2
    views.place("x", 1, 2, 300, 200, 1, True), views.place("youtube", 1, 2, 300, 200, 1, True)
    assert [d for d in x.did if d[0] == "place"][-1][1]["visible"] is False and views.tabs["youtube"].place_["visible"] is True
    views.hide_all()
    assert not any(t.place_["visible"] for t in views.tabs.values())
    with pytest.raises(ValueError, match="not on X"):
        views.open("x", "https://paper.example/")
    with pytest.raises(ValueError):
        views.open("facebook")


def test_a_view_out_of_sight_is_closed_and_opens_again_where_it_was(views):
    views.open("x", "https://x.com/jack/status/20")
    views.place("x", 0, 0, 300, 200, 1, True)
    assert views.tick(time.time() + 9999) == []           # on screen: never closed
    views.hide_all()
    assert views.tick(time.time() + 590) == [] and views.tick(time.time() + 610) == ["x"]
    assert ("close",) in FakeView.made[0].did and views.state("x")["views"]["x"] == {"open": False, "resting": True, "url": "https://x.com/jack/status/20"}
    folder = views.storage("x")
    views.open("x")
    assert FakeView.made[1].did[0] == ("load", "https://x.com/jack/status/20") and views.storage("x") == folder      # the sign-in's folder stays
    views.close_all()                                     # someone signed out of Othello
    assert views.state("x")["views"]["x"]["resting"] is False


def test_links_to_other_places_go_to_the_clavis_tab_and_sign_in_pages_stay(views):
    views.open("x"), views.open("youtube")
    x, y = views.tabs["x"], views.tabs["youtube"]
    assert x.new_window("https://t.co/abc") is None and views.away == ["https://t.co/abc"]
    assert x.new_window("https://x.com/jack/status/20") == "https://x.com/jack/status/20"
    assert x.new_window("https://accounts.google.com/o/oauth2") and x.new_window("mailto:a@b.example") is None
    assert y.leaves("https://www.youtube.com/redirect?q=https%3A%2F%2Fpaper.example") and not y.leaves("https://m.youtube.com/watch?v=jNQXAC9IVRw")
    assert y.leaves("https://youtube.com.evil.example/") and y.leaves("https://notyoutube.com/")
    from v2.webtab import WebTab
    assert WebTab(views.folder).new_window("https://anything.example/") == "https://anything.example/"      # the Clavis tab keeps its links


def test_a_page_is_read_only_when_asked_and_a_crash_stays_with_its_platform(views):
    with pytest.raises(ValueError, match="Open the platform"):
        views.read("x")
    views.open("x", "https://x.com/jack/status/20"), views.open("tiktok")
    assert not hasattr(views, "last") and views.read("x") == {"url": "https://x.com/jack/status/20", "title": "A page", "selected": "chosen words"}
    views.tabs["x"].crashed()
    s = views.state()["views"]
    assert "stopped working" in s["x"]["error"] and s["tiktok"]["error"] is None
    views.act("x", "reload")
    assert views.state("x")["views"]["x"]["error"] is None and FakeView.made[0].did[-1] == ("load", "https://x.com/jack/status/20")
    views.act("tiktok", "back")
    assert FakeView.made[1].did[-1] == ("back",)


def test_forgetting_one_platform_removes_its_folder_and_no_other(views, monkeypatch):
    monkeypatch.setattr(V.sys, "platform", "linux")
    monkeypatch.setattr(V.time, "sleep", lambda s: None)
    for k in ("x", "tiktok"):
        views.open(k)
        (views.storage(k) / "Cookies").write_text("signed in")
    old = views.storage("x")
    assert old.stat().st_mode & 0o777 == 0o700 and views.folder.stat().st_mode & 0o777 == 0o700
    assert views.forget("x") == {"forgotten": "x", "rest_at_next_start": False}
    assert not old.exists() and views.storage("x") != old and list(views.storage("x").iterdir()) == []
    assert (views.storage("tiktok") / "Cookies").exists() and views.state("x")["views"]["x"]["open"] is False
    # a file the computer still holds open is removed at the next start, and is never used again meanwhile
    real, now = V.shutil.rmtree, views.storage("x")
    monkeypatch.setattr(V.shutil, "rmtree", lambda *a, **k: None)
    assert views.forget("x")["rest_at_next_start"] is True and now.exists() and views.storage("x") != now
    monkeypatch.setattr(V.shutil, "rmtree", real)
    V.SocialViews(views.folder, lambda: ABOUT, print)
    assert not now.exists()


def test_the_views_need_no_key_and_do_not_pretend_to_be_another_browser():
    code = "\n".join((ROOT / f).read_text(encoding="utf-8") for f in ("v2/social.py", "v2/webtab.py", "v2/stage2/helper.py", "v2/stage2/core.py"))
    for bad in ("setHttpUserAgent", "UserAgent", "customUserAgent", "api.x.com", "api.twitter.com", "googleapis.com", "graph.facebook", "tiktokapis", "client_secret", "Bearer "):
        assert bad not in code, bad
