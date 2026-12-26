"""Saved posts: one press keeps a page's facts, the small window stays above every other view, and nothing is put into a page."""

import json
import urllib.request
from types import SimpleNamespace

import pytest

from v2.common.record import Record
from v2.common.sandbox import Sandbox
from v2.host import Host
from v2.saved import SavedPosts
from v2.stage2.core import Stage2
from v2.tests.test_v2 import ROOT, call


class View:
    def __init__(self, log, name):
        self.log, self.name = log, name

    def __getattr__(self, what):
        return lambda *a: self.log.append((self.name, what, *a))


def with_views(host):
    """The host with stand-ins for the window system's views; every call on them is written down, in order."""
    log = []
    for name, tab in (("clavis", host.tab), ("saved", host.saved.view)):
        tab._run = lambda fn, n=name: fn(View(log, n))
        tab.view = View(log, name)
    host.saved.view.home = f"http://127.0.0.1:{host.shell.port}/saved/index.html"      # attach_window says this in a real window
    type(host.saved.view).native = property(lambda self: True)
    return log


@pytest.fixture
def native():
    from v2.saved import SavedView
    yield
    if "native" in SavedView.__dict__:
        del SavedView.native


@pytest.fixture
def host(tmp_path, native):
    h = Host(tmp_path / "o", builtin_clavis=False)
    h.shell.serve()
    h.shell.gate = None
    h.user = {"username": "sam", "name": "Sam Writer", "role": "admin"}
    h.at = {"url": f"http://127.0.0.1:{h.shell.port}/"}
    h.ask = lambda path, body=None: call(h.at, path, body, token=h.shell.token)
    yield h
    h.stop()


def test_one_press_keeps_the_page_that_is_open(host):
    log = with_views(host)
    assert host.ask("/api/saved/add", {})[0] == 400                       # no page is open: said, and nothing is kept
    host.tab.navigate("https://www.paper.example/a")
    host.tab.state["title"] = "Harbour bridge reopens"
    host.tab.place(0, 40, 800, 600, visible=True)
    code, got = host.ask("/api/saved/add", {})
    assert code == 200 and not got["already"]
    assert {k: got[k] for k in ("title", "source", "platform", "date", "url")} == {
        "title": "Harbour bridge reopens", "source": "paper.example", "platform": "Web", "date": None, "url": "https://www.paper.example/a"}
    assert host.ask("/api/saved/add", {})[1]["already"] is True and len(host.saved.items()) == 1
    assert [x for x in log if x[1] == "load"] == [("clavis", "load", "https://www.paper.example/a")]      # the page was not left or loaded again
    e = host.record.entries()[0]
    assert e["action"] == "saved_post_added" and e["who"] == "Sam Writer (sam)"
    host.saved.learn(got["id"], source="The Paper", date="2026-12-20", title=None)
    assert (host.saved.items()[0]["source"], host.saved.items()[0]["title"]) == ("The Paper", "Harbour bridge reopens")
    assert host.ask("/api/saved/remove", {"id": got["id"]})[0] == 200 and host.saved.items() == []
    assert host.record.entries()[0]["action"] == "saved_post_removed"


def test_the_window_opens_over_the_page_and_stays_above_it(host):
    log = with_views(host)
    host.tab.navigate("https://www.paper.example/a")
    host.ask("/api/saved/room", {"w": 1360, "h": 860, "ratio": 1.5})
    w = host.ask("/api/saved/window", {"open": True})[1]["window"]
    assert w["open"] and w["x"] == 1360 - 340 - 90
    placed = [x for x in log if x[:2] == ("saved", "place")][-1][2]
    assert placed["visible"] and placed["ratio"] == 1.5 and (placed["w"], placed["h"]) == (340, 440)
    assert host.tab.state["url"] == "https://www.paper.example/a"         # nothing was navigated away from
    host.ask("/api/clavis/place", {"x": 0, "y": 40, "w": 800, "h": 600, "visible": True})
    assert log[-1] == ("saved", "front")                                  # another view was laid down: this one goes above it again
    host.ask("/api/social/place", {"visible": False})
    assert log[-1] == ("saved", "front")
    w = host.ask("/api/saved/window", {"x": 9999, "y": -50, "w": 10, "keep": True})[1]["window"]
    assert (w["x"], w["y"], w["w"]) == (1360 - 80, 0, 240)                # always within reach
    assert host.ask("/api/saved/window", {"folded": True})[0] == 200 and [x for x in log if x[:2] == ("saved", "place")][-1][2]["h"] == 27
    host.ask("/api/saved/window", {"open": False})
    assert [x for x in log if x[:2] == ("saved", "place")][-1][2]["visible"] is False
    again = SavedPosts(host.host_dir)
    assert again.state()["w"] == 240 and again.window["open"] is False    # its place is remembered; it opens only when asked


def test_the_address_kept_is_a_web_page_and_holds_no_password(tmp_path):
    s = SavedPosts(tmp_path)
    for bad in ("", "javascript:alert(1)", "file:///etc/passwd", "https://me:secret@paper.example/"):
        with pytest.raises(ValueError):
            s.add(bad, "a person")
    assert s.add("https://x.com/reporter/status/1", "a person")["platform"] == "X"
    assert s.add("https://notx.com/a", "a person")["platform"] == "Web"


def test_a_result_of_clavis_is_saved_only_with_the_plugins_key(host):
    host.clavis = SimpleNamespace(window_key="k" * 20, state="stopped", home="http://127.0.0.1:1/", stop=lambda: None)
    body = {"url": "https://paper.example/b", "title": "A result", "source": "The Paper", "date": "2026-12-01"}
    ask = lambda key: call(host.at, "/plugin/save", body, token=key, key_header="X-Plugin-Key")
    assert ask("wrong")[0] == 403 and host.saved.items() == []
    assert ask("k" * 20)[0] == 200 and host.saved.items()[0]["date"] == "2026-12-01"
    assert host.ask("/api/saved/add", {"url": "http://127.0.0.1:1/#/library"})[0] == 400       # Clavis's own page has no address to keep
    host.user = None
    body["url"] = "https://paper.example/c"
    assert ask("k" * 20)[0] == 403 and len(host.saved.items()) == 1       # nobody is signed in


def test_the_windows_page_is_served_with_the_notes_own_code(host):
    get = lambda p: urllib.request.build_opener(urllib.request.ProxyHandler({})).open(host.at["url"] + p).read().decode()
    assert host.shell.token in get("saved/index.html")
    here = ROOT / "vendor" / "clavis-othello"
    assert (here / "src" / "floating.js").read_text().strip() in get("saved/floating.js")
    assert "LV.floating(" in (here / "src" / "schedae.js").read_text() and "LV.floating(" in get("saved/saved.js")
    assert ".sticky-note" in get("saved/note.css")


def test_stage_2_says_what_its_posts_are_without_notes_or_pictures(tmp_path):
    sb = Sandbox(tmp_path / "stage2", [], stage="stage2")
    s2 = Stage2(sb, Record(sb.path("data", "record.jsonl")), None)
    s2.add_capture({"url": "https://www.reddit.com/r/x/comments/abc/bridge/", "selected": "The bridge is open", "note": "private"}, "Sam")
    from v2.stage2 import helper
    assert "p[\"note\"]" not in __import__("inspect").getsource(helper).split("def brief_posts")[1].split("@app.route")[0]
    assert s2.posts()[0]["selected"] == "The bridge is open"
