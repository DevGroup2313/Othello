"""The words a model writes for a person: Stage 3's two buttons, "Draft with AI" in every stage, and what is said when a
model cannot answer. A real host and real stage helpers are used; only the model's server is a stand-in."""

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from v2.common.drafting import partial_json, tidy
from v2.common.record import Record
from v2.common.sandbox import Sandbox
from v2.stage3.core import Stage3
from v2.tests.test_v2 import call

SHEET = json.dumps({"headline": "Harbour bridge open again", "summary": {"text": "The harbour bridge reopened on Sunday", "sources": [1]},
                    "facts": [{"text": "Repairs took three days", "sources": [2]}], "differences": [], "on_social_media": [],
                    "open_questions": ["Who paid for the repairs?"]})
STORY = "Harbour bridge opens again\n\nThe harbour bridge reopened on Sunday [1]. Repairs took three days, Second News reported [2]."
DRAFT = "\"A short draft from the model.\""


class Server(ThreadingHTTPServer):
    daemon_threads = True
    mode, gap = "ok", 0.03

    def __init__(self):
        super().__init__(("127.0.0.1", 0), Answer)
        self.asked = []
        threading.Thread(target=self.serve_forever, daemon=True).start()


class Answer(BaseHTTPRequestHandler):
    def do_POST(self):
        srv, body = self.server, json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        srv.asked.append(body)
        code = {"rate": 429, "key": 401}.get(srv.mode)
        if code:
            raw = json.dumps({"error": {"message": "no"}}).encode()
            self.send_response(code)
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        system = body["messages"][0]["content"]
        text = SHEET if "Return JSON" in system else STORY if "news story draft" in system else DRAFT
        words = text.replace(" ", " \0").split("\0")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        line = lambda d: (self.wfile.write(b"data: " + json.dumps({"model": "stand-in-1.0", **d}).encode() + b"\n\n"), self.wfile.flush())
        for n, w in enumerate(words):
            if srv.mode == "breaks" and n == 6:
                line({"error": {"message": "the server ran out of memory"}})
                return
            line({"choices": [{"delta": {"content": w}}]})
            time.sleep(srv.gap)
        line({"choices": [{"delta": {}, "finish_reason": "length" if srv.mode == "short" else "stop"}]})
        self.wfile.write(b"data: [DONE]\n\n")

    def log_message(self, *a):
        pass


def event():
    arts = [{"id": 1, "url": "https://a.example/1", "headline": "Harbour bridge reopens", "outlet": "a.example", "outlet_name": "Example Daily", "published_at": "2026-12-20T10:00:00Z"},
            {"id": 2, "url": "https://b.example/2", "headline": "Bridge open again", "outlet": "b.example", "outlet_name": "Second News", "published_at": "2026-12-20T11:00:00Z"}]
    base = {"number": None, "who": None, "quote": None, "grounded": 1}
    claims = [{"id": 1, "article_id": 1, "outlet": "a.example", "kind": "event", "text": "The harbour bridge reopened on Sunday", **base},
              {"id": 2, "article_id": 2, "outlet": "b.example", "kind": "event", "text": "Repairs took three days", **base}]
    return {"id": 1, "title": "Harbour bridge reopens", "articles": arts, "claims": claims, "outlet_count": 2, "comparison": None,
            "outlets": [{"domain": "a.example", "name": "Example Daily"}, {"domain": "b.example", "name": "Second News"}],
            "first_seen": arts[0]["published_at"], "last_seen": arts[1]["published_at"]}


class Room:
    """Othello, running, with one event ready to write about."""

    def __init__(self, folder):
        from v2.host import Host
        for stage in ("stage2", "stage3"):
            Sandbox(folder / stage, [], stage=stage).write_json("inbox/stage1.json", {"events": [event()], "outlets": [], "made_at": "2026-12-20T12:00:00Z"})
        sb = Sandbox(folder / "stage3", [], stage="stage3")
        s3 = Stage3(sb, Record(sb.path("data", "record.jsonl")), None)
        s3.settings = lambda: {"writers_pick": True, "long_sentence": 35, "long_quote": 25, "export_format": "md"}
        s3.save_notes(1, "Who paid?", "typed")
        for o in [o for o in s3.options(1) if o["kind"] == "claim"]:
            s3.add_source(1, o["key"])
        s3.save_plan(1, "both", "model")
        self.server = Server()
        self.host = Host(folder, builtin_clavis=False)
        self.use(f"http://127.0.0.1:{self.server.server_port}/v1")
        self.host.start()
        shell = {"url": f"http://127.0.0.1:{self.host.shell.port}/"}
        assert call(shell, "/api/account/first", {"username": "sam", "name": "Sam Writer", "password": "correct horse"}, token=self.host.shell.token)[0] == 200

    def use(self, address, provider="openai_compat"):
        self.host.gateway.save_profile({"pipeline": {"text": {"provider": provider, "model": "stand-in" if provider != "anthropic" else "claude-haiku-4-5"}},
                                        "connections": {"openai_compat": address}})

    def call(self, stage, path, body=None):
        info = self.host.stage_info[stage]
        return call({"url": info["url"]}, path, body, token=info["token"])

    def follow(self, stage, start, body, live="/api/live"):
        """Press a button and watch as the page does. Returns the texts seen on the way and how it ended."""
        code, job = self.call(stage, start, body)
        assert code == 200, job
        seen, end = [], time.time() + 25
        while time.time() < end:
            got = self.call(stage, live)[1]
            if got["last"] and got["last"]["id"] == job["id"]:
                return seen, got["last"]
            text = (got["current"] or {}).get("text")
            if text and text not in seen:
                seen.append(text)
            time.sleep(0.04)
        raise AssertionError("the writing did not end")

    def record(self, stage, action):
        return [e for e in self.call(stage, "/api/record")[1]["entries"] if e["action"] == action]


@pytest.fixture(scope="module")
def room(tmp_path_factory):
    r = Room(tmp_path_factory.mktemp("writing") / "othello")
    yield r
    r.host.stop()
    r.server.shutdown()


@pytest.fixture(autouse=True)
def calm(request):
    if "room" in request.fixturenames:
        r = request.getfixturevalue("room")
        r.server.mode, r.server.gap = "ok", 0.03
        r.use(f"http://127.0.0.1:{r.server.server_port}/v1")
        r.server.asked.clear()


@pytest.mark.parametrize("button, path, doc, begins, holds", [
    ("Write the fact sheet", "/api/factsheet", "factsheet", "# Harbour bridge open again", "Repairs took three days"),
    ("Draft the story with a model", "/api/draft", "story", "Harbour bridge opens again", "Second News reported [2]"),
])
def test_both_buttons_produce_text_and_it_is_seen_as_it_is_written(room, button, path, doc, begins, holds):
    seen, last = room.follow("stage3", path, {"event_id": 1})
    assert last["status"] == "done", last
    assert len(seen) >= 5 and len(seen[0]) < len(seen[-1]), f"{button}: the words did not arrive a few at a time: {seen}"
    assert not any("{" in t or '"sources"' in t for t in seen), "the page must show words, not the form the model answers in"
    v = room.call("stage3", "/api/event?event_id=1")[1]["docs"][doc]["versions"][0]
    assert v["body"].startswith(begins) and holds in v["body"] and v["method"] == "model"
    d = room.record("stage3", "ai_draft")[0]
    assert d["who"].startswith("Sam Writer")
    assert d["details"]["model"] == "openai_compat/stand-in" and d["details"]["version"] == "stand-in-1.0"
    sent = room.server.asked[-1]["messages"]
    assert d["details"]["prompt"] == {"system": sent[0]["content"], "user": sent[1]["content"]}      # the exact prompt


@pytest.mark.parametrize("path", ["/api/factsheet", "/api/draft"])
@pytest.mark.parametrize("trouble, words", [
    ("key", "key was refused"), ("rate", "rate limit"), ("away", "Could not reach"), ("no key", "No Anthropic API key is set"), ("breaks", "ran out of memory"),
])
def test_a_failure_is_said_in_plain_words_and_nothing_is_saved(room, path, trouble, words):
    if trouble == "away":
        room.use("http://127.0.0.1:9/v1")
    elif trouble == "no key":
        room.use("http://127.0.0.1:9/v1", "anthropic")
    else:
        room.server.mode = trouble
    count = lambda: [len(d["versions"]) for d in room.call("stage3", "/api/event?event_id=1")[1]["docs"].values()]
    before = count()
    _seen, last = room.follow("stage3", path, {"event_id": 1})
    assert last["status"] == "failed" and words in last["error"], last
    assert "Traceback" not in last["error"] and count() == before
    if trouble == "breaks":
        assert last["text"], "what the model had written before it failed is kept for the person"


def test_a_key_added_after_a_failed_try_is_used_at_once(room):
    """Othello used to keep the connection it had made without the key, so the buttons went on failing until a restart."""
    g = room.host.gateway
    room.use("http://127.0.0.1:9/v1", "anthropic")
    assert "No Anthropic API key is set" in room.follow("stage3", "/api/draft", {"event_id": 1})[1]["error"]
    room.host.keys.set("anthropic", "a-key-for-this-test")
    try:
        assert g._provider("anthropic").api_key == "a-key-for-this-test"
        assert g._provider("anthropic") is g._provider("anthropic")          # and otherwise the same connection is kept
    finally:
        room.host.keys.set("anthropic", "")


def test_a_story_that_reached_the_length_limit_says_so(room):
    room.server.mode, room.server.gap = "short", 0
    _seen, last = room.follow("stage3", "/api/draft", {"event_id": 1})
    assert last["status"] == "done"
    assert "length limit" in room.call("stage3", "/api/state")[1]["jobs"]["last"]["result"]["note"]


def test_draft_with_ai_in_every_stage(room):
    s1 = lambda path, body=None: room.call("stage1", path, body)
    assert s1("/api/articles", {"rows": [{"url": "https://www.a.example/1", "headline": "Harbour bridge reopens", "outlet": "Example Daily"}]})[0] == 200
    art = s1("/api/articles")[1]["articles"][0]
    outlet = s1("/api/outlets")[1]["outlets"][0]
    assert room.call("stage2", "/api/captures", {"url": "https://www.reddit.com/r/x/comments/abc/bridge/", "selected": "The bridge is open!"})[0] == 200
    post = room.call("stage2", "/api/events")[1]["posts"][0]["id"]
    boxes = [("stage1", {"field": "claim", "article_id": art["id"], "event_id": 1}, "Harbour bridge reopens"),
             ("stage1", {"field": "outlet", "id": outlet["id"]}, "Articles collected: 1"),
             ("stage2", {"field": "note", "event_id": 1, "words": "The bridge is open!"}, "The bridge is open!"),
             ("stage2", {"field": "title", "ids": [post]}, "The bridge is open!"),
             ("stage2", {"field": "words", "event_id": 1}, "Harbour bridge reopens"),
             ("stage3", {"field": "notes", "event_id": 1, "now": "Ask the council."}, "Ask the council."),
             ("stage3", {"field": "story", "event_id": 1}, "Repairs took three days")]
    for stage, body, known in boxes:
        seen, last = room.follow(stage, "/api/ai-draft", body, live="/api/ai-draft")
        assert last["status"] == "done" and last["result"]["text"] and seen, (body, last)
        assert last["result"]["text"][0] != '"'                                  # no quotation marks around the draft
        d = room.record(stage, "ai_draft")[0]["details"]
        assert known in d["prompt"]["user"] and d["model"] == "openai_compat/stand-in" and d["version"] == "stand-in-1.0", d
        assert d["text"] == last["result"]["text"]
    assert room.call("stage1", "/api/ai-draft", {"field": "password"})[0] == 400          # only the boxes named here
    assert room.call("stage2", "/api/ai-draft", {"field": "note", "words": ""})[0] == 400  # nothing to draft from: say so


def test_a_save_that_began_from_a_draft_says_so(room):
    room.call("stage3", "/api/notes", {"event_id": 1, "notes": "My own words now", "input": "typed", "drafted_by": "openai_compat/stand-in"})
    assert room.record("stage3", "notes_saved")[0]["details"]["begun_from_ai_draft_by"] == "openai_compat/stand-in"
    room.call("stage3", "/api/notes", {"event_id": 1, "notes": "Only mine", "input": "typed"})
    assert "begun_from_ai_draft_by" not in room.record("stage3", "notes_saved")[0]["details"]


def test_an_unfinished_answer_can_be_read_at_every_point():
    got = [partial_json(SHEET[:n]) for n in range(len(SHEET) + 1)]
    assert got[-1] == json.loads(SHEET) and got[0] is None
    shown = [Stage3.live_fact_sheet(SHEET[:n]) for n in range(len(SHEET) + 1)]
    assert shown[-1].count("\n- ") == 2 and all("{" not in s and "None" not in s for s in shown)
    assert Stage3.live_fact_sheet('{"facts": 3, "summary": "x", "differences": [4]}') is not None      # odd forms never stop it


def test_tidy_takes_off_only_what_wraps_the_whole_text():
    assert tidy('“A title”', True) == "A title" and tidy('"A" and "B"') == '"A" and "B"'
    assert tidy("<think>hm</think>```\nText\n```") == "Text"
