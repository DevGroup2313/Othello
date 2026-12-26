"""Othello v2: the sandbox rules, Stage 1 and Stage 2, and the whole path through real helper programs, a real
Clavis research service (Othello's own copy, vendor/clavis-othello) and stand-in news sites and models."""

from __future__ import annotations

import importlib.util
import json
import os
import re
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from v2.common.clients import parse_json_reply  # noqa: E402
from v2.common.record import Record
from v2.common.settings import PLATFORM_NAMES  # noqa: E402
from v2.common.sandbox import Sandbox, SandboxError  # noqa: E402
from v2.stage1 import prompts  # noqa: E402
from v2.stage2.core import Stage2, platform_and_handle  # noqa: E402


# ------------------------------------------------------------------ small parts

def test_sandbox_keeps_a_stage_in_its_folder_and_its_list(tmp_path):
    sb = Sandbox(tmp_path / "stage1", ["127.0.0.1:9", "feeds.bbci.co.uk"], stage="stage1")
    assert sb.path("data", "x.json").parent == (tmp_path / "stage1" / "data").resolve()
    with pytest.raises(SandboxError):
        sb.path("..", "stage2", "data", "stage2.sqlite3")
    assert sb.allowed("https://feeds.bbci.co.uk/news/rss.xml")
    assert not sb.allowed("https://x.com/search?q=a")
    assert not sb.allowed("http://127.0.0.1:10/")           # the right computer, the wrong door
    with pytest.raises(SandboxError):
        sb.fetch("https://example.org/")
    sb.write_json("outbox/handover.json", {"a": 1})
    assert sb.read_json("outbox/handover.json") == {"a": 1}


def test_record_notices_a_changed_line(tmp_path):
    r = Record(tmp_path / "record.jsonl")
    r.add("one", n=1)
    r.add("two", n=2)
    assert r.verify() == {"ok": True, "entries": 2}
    lines = (tmp_path / "record.jsonl").read_text().splitlines()
    lines[0] = lines[0].replace('"n": 1', '"n": 9')
    (tmp_path / "record.jsonl").write_text("\n".join(lines) + "\n")
    assert r.verify()["ok"] is False


def test_model_replies_with_thinking_and_fences_are_read():
    assert parse_json_reply('<think>hmm {"no": 1}</think>\n```json\n{"claims": [{"text": "a } b"}]}\n```') == {"claims": [{"text": "a } b"}]}
    assert parse_json_reply('Sure! [1, 2]') == [1, 2]
    with pytest.raises(ValueError):
        parse_json_reply("no json here")


def test_a_claim_is_grounded_only_if_its_figure_and_quote_are_in_the_article():
    text = "About 1,200 homes lost power. \u201cWe were not warned,\u201d said one resident."
    assert prompts.grounded({"number": "1200", "quote": "We were not warned"}, text)
    assert not prompts.grounded({"number": "1500"}, text)
    assert not prompts.grounded({"quote": "We had plenty of warning"}, text)


def test_handles_come_from_the_post_address():
    assert platform_and_handle("https://x.com/harbourwatch/status/123") == ("x", "@harbourwatch")
    assert platform_and_handle("https://twitter.com/search?q=a") == ("x", None)
    assert platform_and_handle("https://www.tiktok.com/@jo.films/video/456") == ("tiktok", "@jo.films")
    assert platform_and_handle("https://news.example.org/a") == ("news.example.org", None)


class StubModels:
    def __init__(self, replies):
        self.replies, self.calls = replies, []

    def chat(self, task, system, user, **kw):
        self.calls.append((task, user))
        return {"text": json.dumps(self.replies[task]), "model": "stub/model"}


def test_the_brief_keeps_authors_and_links_and_drops_invented_post_numbers(tmp_path):
    sb = Sandbox(tmp_path / "stage2", [], stage="stage2")
    sb.write_json("inbox/stage1.json", {"events": [{"id": 1, "title": "Storm floods harbour", "claims": [
        {"outlet": "a.example", "text": "300 homes were flooded"}, {"outlet": "b.example", "text": "The warning came late"}]}]})
    models = StubModels({
        "social_read": {"stance": "questions", "perspective": "says they were there", "sentiment": "negative", "firsthand": True,
                        "claims": ["no warning"], "links_to_news": [{"claim": 2, "relation": "supports"}, {"claim": 9, "relation": "adds"}]},
        "social_brief": {"main_takeaway": "Residents say the warning was late.", "themes": [{"theme": "Late warning",
                         "what_people_say": "No alert", "posts": [1, 7]}], "perspectives": [{"viewpoint": "Residents", "summary": "Angry",
                         "posts": [1]}], "disputes_news": [{"news_claim": 1, "what_people_say": "more homes", "posts": [1]}],
                         "notable_posts": [{"post": 1, "why": "eyewitness"}, {"post": 5, "why": "invented"}]}})
    s2 = Stage2(sb, Record(sb.path("data", "record.jsonl")), models)
    s2.add_capture({"url": "https://x.com/harbourwatch/status/1", "selected": "No alert came until the water was in", "event_id": 1}, "a person")
    assert s2.add_capture({"url": "https://x.com/harbourwatch/status/1", "selected": "No alert came until the water was in",
                           "event_id": 1}, "a person")["duplicate"] is True and len(s2.captures(1)) == 1
    b = s2.brief(1)
    reading = s2.captures(1)[0]["reading"]
    assert reading["links_to_news"] == [{"claim": 2, "relation": "supports", "news": "The warning came late", "outlet": "b.example"}]
    assert b["themes"][0]["posts"] == [1]                       # post 7 does not exist
    assert [n["post"] for n in b["notable_posts"]] == [1]
    assert b["posts"][0]["author"] == "@harbourwatch" and b["posts"][0]["url"].startswith("https://x.com/")
    assert b["disputes_news"][0]["news"] == "300 homes were flooded"
    assert any("not to be republished" in c for c in b["caveats"])
    s2.handover()
    out = sb.read_json("outbox/handover.json")
    assert out["events"][0]["posts"][0]["author"] == "@harbourwatch"


# ------------------------------------------------------------------ the whole path

ARTICLE = """<!doctype html><html lang="en"><head><title>{title}</title>
<script type="application/ld+json">{{"@type":"NewsArticle","headline":"{title}","datePublished":"2026-12-20T0{h}:00:00Z",
"author":{{"@type":"Person","name":"{author}"}}}}</script></head><body><nav><a href="/">Home</a></nav><main><article>
<h1>{title}</h1><p>The storm flooded the harbour district on Friday, the city council said in a statement this morning.</p>
<p>About {homes} homes were damaged by the water, according to {credit}, and two shelters were opened for families.</p>
<p>The harbour master said the quay would stay closed for at least a week while engineers inspect the walls.</p>
</article></main></body></html>"""

FEED = """<?xml version="1.0"?><rss version="2.0"><channel><title>{name}</title><link>{base}</link>
<item><title>{headline}</title><link>{base}/news/storm</link><pubDate>Sun, 20 Dec 2026 0{h}:00:00 GMT</pubDate></item>
<item><title>{other}</title><link>{base}/news/other</link><pubDate>Sun, 20 Dec 2026 05:00:00 GMT</pubDate></item>
</channel></rss>"""

OUTLETS = [  # three stand-in outlets on three loopback addresses; the third gives a different figure
    {"ip": "127.0.0.1", "name": "Gazette", "headline": "Storm floods harbour district, homes damaged", "homes": "300",
     "other": "Local bakery wins national prize", "h": 6},
    {"ip": "127.0.0.2", "name": "Courier", "headline": "Harbour district flooded as storm damages homes", "homes": "300",
     "other": "Council approves new cycle lanes", "h": 7},
    {"ip": "127.0.0.3", "name": "Herald", "headline": "Storm flooding damages homes in harbour district", "homes": "3,000",
     "other": "Theatre reopens after long repairs", "h": 8},
]


def can_bind(ip):
    try:
        with socket.socket() as s:
            s.bind((ip, 0))
        return True
    except OSError:
        return False


def news_site(outlet):
    class H(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def do_GET(self):
            base = f"http://{outlet['ip']}:{self.server.server_address[1]}"
            if self.path == "/robots.txt":
                body, ctype = "User-agent: *\nDisallow: /private/\n", "text/plain"
            elif self.path == "/feed.xml":
                body, ctype = FEED.format(base=base, **outlet), "application/rss+xml"
            elif self.path == "/news/storm":
                body, ctype = ARTICLE.format(title=outlet["headline"], author=outlet["name"] + " reporter", homes=outlet["homes"],
                                             credit="the council" if outlet["homes"] == "300" else "residents", h=outlet["h"]), "text/html"
            else:
                body, ctype = "<html><body><p>Other story.</p></body></html>", "text/html"
            raw = body.encode()
            self.send_response(200)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
    srv = ThreadingHTTPServer((outlet["ip"], 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


class FakeProvider:
    """Stands in for a model: lists the homes figure as a claim, and finds the outlet whose figure differs."""

    def chat(self, *, model, system, user, temperature=None, max_tokens=None, **kw):
        if system.startswith("You list the factual claims"):
            m = re.search(r"About ([\d,]+) homes", user)
            claims = [{"type": "number", "text": f"{m.group(1)} homes were damaged", "number": m.group(1), "who": "the council"},
                      {"type": "event", "text": "Two shelters opened", "number": None, "who": "the outlet",
                       "quote": "two shelters were opened for families"}] if m else []
            text = json.dumps({"summary": "A storm flooded the harbour.", "claims": claims, "wire_credit": None})
        elif system.startswith("You compare"):
            figures = dict(re.findall(r"## (\S+)\n- [^\n]*\[figure: ([\d,]+)\]", user))
            values = list(figures.values())
            common = max(set(values), key=values.count)
            text = json.dumps({"agreed": [{"claim": "Two shelters opened", "outlets": list(figures)}],
                               "conflicts": [{"topic": "Number of homes damaged",
                                              "versions": [{"outlet": o, "says": f"{v} homes"} for o, v in figures.items()],
                                              "outliers": [o for o, v in figures.items() if v != common]}],
                               "only_one": []})
        elif system.startswith("You plan web searches"):
            text = json.dumps({"queries": ["harbour storm flood homes"]})
        elif system.startswith("You write a fact sheet"):
            text = json.dumps({"headline": "Harbour storm: what is known", "summary": {"text": "A storm flooded the harbour district", "sources": [1, 2]},
                               "facts": [{"text": "Two shelters opened for families", "sources": [1]},
                                         {"text": "A made-up fact with no real source", "sources": [9]}],
                               "differences": [{"topic": "Homes damaged", "accounts": [{"says": "Gazette and Courier say 300 homes", "sources": [2]},
                                                                                       {"says": "Herald says 3,000 homes", "sources": [2]}]}],
                               "on_social_media": [{"text": "A resident posted that their whole street flooded", "sources": [3]}],
                               "open_questions": ["How many homes were damaged?"]})
        elif system.startswith("You are a careful copy editor"):
            text = json.dumps({"suggestions": [
                {"original": "opened for familes", "replacement": "opened for families", "kind": "spelling", "why": "spelling"},
                {"original": "said 300", "replacement": "said three hundred", "kind": "clarity", "why": "words"},       # a figure: left out
                {"original": "[2]", "replacement": "", "kind": "punctuation", "why": "tidy"},                            # a citation: left out
                {"original": "words that are not there", "replacement": "x", "kind": "grammar", "why": "?"}]})        # not in the text
        elif system.startswith("You read one social media post"):
            text = json.dumps({"stance": "questions", "perspective": "says they were there", "sentiment": "negative",
                               "firsthand": True, "claims": ["far more homes"], "links_to_news": [{"claim": 1, "relation": "contradicts"}],
                               "new_information": None, "language": "en"})
        else:
            text = json.dumps({"main_takeaway": "Residents doubt the official figure.", "themes": [{"theme": "Damage",
                               "what_people_say": "More homes", "posts": [1]}], "perspectives": [], "notable_posts": [{"post": 1, "why": "eyewitness"}]})
        return type("R", (), {"text": text, "model": model, "input_tokens": 10, "output_tokens": 10})()

    def close(self):
        pass


def load_clavis_service():
    for d in (os.environ.get("CLAVIS_DIR"), str(ROOT / "vendor" / "clavis-othello")):
        if d and (Path(d) / "platforms" / "desktop" / "service.py").exists():
            spec = importlib.util.spec_from_file_location("clavis_service_for_test", Path(d) / "platforms" / "desktop" / "service.py")
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            return mod
    return None


def call(info, path, body=None, token=None, origin=None, key_header="X-Token"):
    headers = {"Content-Type": "application/json"}
    if token:
        headers[key_header] = token
    if origin:
        headers["Origin"] = origin
    req = urllib.request.Request(info["url"].rstrip("/") + path, data=None if body is None else json.dumps(body).encode(),
                                 headers=headers, method="GET" if body is None else "POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(req, timeout=30) as r:
            return r.status, json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read() or b"{}")


def wait_job(info, token, limit=60, part="jobs"):
    for _ in range(limit * 4):
        code, s = call(info, "/api/state", token=token)
        if not s[part]["current"]:
            return s[part]["last"]
        time.sleep(0.25)
    raise AssertionError("the job did not finish")


@pytest.mark.skipif(not all(can_bind(o["ip"]) for o in OUTLETS), reason="needs three loopback addresses")
def test_the_whole_path_through_sandboxed_helpers_and_clavis(tmp_path, monkeypatch):
    service = load_clavis_service()
    if service is None:
        pytest.skip("Clavis's files are not here (git submodule update --init)")
    monkeypatch.setenv("no_proxy", os.environ.get("no_proxy", "") + ",127.0.0.1,127.0.0.2,127.0.0.3,localhost")
    monkeypatch.setenv("NO_PROXY", os.environ.get("no_proxy", ""))
    sites = [news_site(o) for o in OUTLETS]
    service.check_address = lambda url: __import__("urllib.parse").parse.urlsplit(url)   # stand-in sites live on this computer
    service.SAME_SITE_GAP = 0
    service.search = lambda q, sources=None, n=10: {"query": q, "results": [], "problems": {}}
    service.SOURCES = {}
    news_asked = []
    service.news = lambda *a: news_asked.append(a) or {"query": a[0], "results": [], "problems": {"gdelt": "HTTP 429 (busy)"}}
    (tmp_path / "clavis").mkdir()
    opened = []
    info = service.start(str(tmp_path / "clavis"), agent="Clavis/test", browse=lambda url, cap: opened.append((url, cap)) or True, port=0)

    from v2.host import Host
    host = Host(tmp_path / "othello", factory=lambda name: FakeProvider(), clavis_service=info["url"])
    os.environ["OTHELLO_CLAVIS_SERVICE"] = info["file"]
    try:
        host.start()
        s1 = {"url": host.stage_info["stage1"]["url"]}
        t1 = host.stage_info["stage1"]["token"]
        s2 = {"url": host.stage_info["stage2"]["url"]}
        t2 = host.stage_info["stage2"]["token"]

        # the pages carry their own key; the API refuses calls without it or from another site
        page = urllib.request.build_opener(urllib.request.ProxyHandler({})).open(s1["url"]).read().decode()
        assert t1 in page and "__TOKEN__" not in page
        assert call(s1, "/api/state")[0] == 403
        assert call(s1, "/api/state", token=t1, origin="http://evil.example")[0] == 403
        assert call(s1, "/api/state", token=t2)[0] == 403              # one stage's key does not open another

        # sign-in: until someone signs in, each stage refuses a person's actions; the first account is the admin
        assert call(s1, "/api/state", token=t1)[0] == 401
        shell, ts = {"url": f"http://127.0.0.1:{host.shell.port}/"}, host.shell.token
        assert call(shell, "/api/config", token=ts)[0] == 401
        assert call(shell, "/api/accounts", token=ts)[0] == 401          # not even the list of user names
        assert call(shell, "/api/account", token=ts)[1]["first"] is True
        code, me = call(shell, "/api/account/first", {"username": "sam", "name": "Sam Writer", "password": "correct horse"}, token=ts)
        assert code == 200 and me["user"]["role"] == "admin", me
        assert call(shell, "/api/account/first", {"username": "x", "name": "x", "password": "12345678"}, token=ts)[0] == 403
        assert call(s1, "/api/me", token=t1)[1]["user"]["name"] == "Sam Writer (sam)"
        assert "correct horse" not in (tmp_path / "othello" / "host" / "accounts.json").read_text()   # only a hash is kept

        code, state = call(s1, "/api/state", token=t1)
        assert code == 200 and state["clavis"]["ok"], state
        for o, srv in zip(OUTLETS, sites):
            assert call(s1, "/api/sources", {"kind": "rss", "name": o["name"],
                                             "url": f"http://{o['ip']}:{srv.server_address[1]}/feed.xml"}, token=t1)[0] == 200
        call(s1, "/api/collect", {}, token=t1)
        last = wait_job(s1, t1, part="collecting")
        assert last["status"] == "done" and last["result"]["new"] == 6, last
        steps = call(s1, "/api/state", token=t1)[1]["steps"]     # the guided bar knows what step 1 did
        assert steps["collect"]["new"] == 6 and steps["collect"]["sources"] == 3 and "overlaps" not in steps
        call(s1, "/api/overlaps", {}, token=t1)
        assert wait_job(s1, t1)["result"]["events"] == 1
        events = call(s1, "/api/events", token=t1)[1]["events"]
        assert len(events) == 1 and len(events[0]["articles"]) == 3     # the three storm stories, not the others
        assert events[0]["outlet_count"] == 3 and events[0]["first_seen"] <= events[0]["last_seen"]
        assert [o["name"] for o in events[0]["outlets"]] == ["Gazette", "Courier", "Herald"]   # typed names, first to report first
        started = call(s1, "/api/research", {"event_id": events[0]["id"]}, token=t1)[1]
        assert started["event_id"] == events[0]["id"] and started["step"] == 3    # the page can mark the event being researched
        last = wait_job(s1, t1)
        assert last["status"] == "done" and last["result"]["read"] == 3, last
        # the news search was asked with the event's days, leaving out the outlets already in it; its problems are shown
        q, asked_sites, start, end, _language, _n, exclude = news_asked[0]   # as Clavis's /v1/news passes them
        assert start <= end and set(exclude) == {"127.0.0.1", "127.0.0.2", "127.0.0.3"} and not asked_sites
        assert last["result"]["search_notes"] == ["gdelt: HTTP 429 (busy)"] and last["result"]["window"]["from"] == start
        got = call(s1, "/api/events", token=t1)[1]
        ev = got["events"][0]
        assert got["names"] == {"127.0.0.1": "Gazette", "127.0.0.2": "Courier", "127.0.0.3": "Herald"}   # for the page
        assert all(a["read_status"] == "done" for a in ev["articles"])
        assert {c["number"] for c in ev["claims"] if c["number"]} == {"300", "3,000"}
        assert all(c["grounded"] == 1 for c in ev["claims"])
        conflict = ev["comparison"]["conflicts"][0]
        assert conflict["outliers"] == ["127.0.0.3"] and len(conflict["versions"]) == 3   # flagged, not removed
        profiles = {p["domain"]: p for p in call(s1, "/api/outlets", token=t1)[1]["outlets"]}
        assert profiles["127.0.0.3"]["flags_to_review"] == 1 and profiles["127.0.0.3"]["outlier_points"] == 0
        call(s1, "/api/flags/decide", {"id": profiles["127.0.0.3"]["flags"][0]["id"]}, token=t1)   # a person keeps it
        profiles = {p["domain"]: p for p in call(s1, "/api/outlets", token=t1)[1]["outlets"]}
        assert profiles["127.0.0.3"]["outlier_points"] == 1 and profiles["127.0.0.1"]["outlier_points"] == 0
        assert profiles["127.0.0.3"]["flags"][0]["outlet_says"] == "3,000 homes"
        others = profiles["127.0.0.3"]["flags"][0]["others"]   # the other outlets' versions, so the page can name them
        assert sorted(o["outlet"] for o in others) == ["127.0.0.1", "127.0.0.2"] and all(o["says"] for o in others)
        assert profiles["127.0.0.1"]["first_to_report"] == 1

        # no article text is stored or handed on
        db = (tmp_path / "othello" / "stage1" / "data" / "stage1.sqlite3").read_bytes()
        assert b"engineers inspect the walls" not in db
        call(s1, "/api/handover", {}, token=t1)
        assert call(s1, "/api/state", token=t1)[1]["steps"]["handover"]["events"] == 1
        inbox = tmp_path / "othello" / "stage2" / "inbox" / "stage1.json"
        for _ in range(40):
            if inbox.exists():
                break
            time.sleep(0.25)
        assert inbox.exists() and inbox.stat().st_mode & 0o777 == 0o444     # read-only for Stage 2
        assert "engineers inspect" not in inbox.read_text()

        # Stage 2: a research window is asked of Clavis; only Clavis's Save panel (with its key) or the person may add posts
        code, st2 = call(s2, "/api/events", token=t2)
        assert code == 200 and st2["events"][0]["title"] == ev["title"]
        assert st2["events"][0]["outlet_count"] == 3 and st2["events"][0]["last_seen"]   # Stage 1's measure reaches Stage 2
        assert [o["name"] for o in st2["events"][0]["outlets"]] == ["Gazette", "Courier", "Herald"]
        assert st2["names"]["127.0.0.3"] == "Herald"   # Stage 2 names outlets as Stage 1 does
        assert call(s2, "/api/browse", {"event_id": ev["id"], "site": "reddit", "words": "harbour storm"}, token=t2)[1]["opened"] is True
        url, cap = opened[-1]
        assert url == "https://www.reddit.com/search/?q=harbour%20storm&sort=new"        # Reddit's own search, for the person to use
        assert cap["to"].startswith("http://127.0.0.1:") and cap["to"].endswith("/api/capture") and cap["key"]
        # Settings chooses which platforms step 2 shows; one turned off is refused, and its posts can still be added by link
        host.gateway.save_profile({"stages": {"stage2": {"platforms": ["x", "youtube"]}}})
        assert call(s2, "/api/state", token=t2)[1]["platforms"] == [["x", "X"], ["youtube", "YouTube"]]
        code, refused = call(s2, "/api/social/open", {"platform": "tiktok", "words": "harbour"}, token=t2)
        assert code == 400 and "switched TikTok off" in refused["error"]
        host.gateway.save_profile({"stages": {"stage2": {"platforms": list(PLATFORM_NAMES)}}})
        # what Clavis's Save panel sends when the person presses Save (the panel's own call, CaptureBridge.capture)
        assert call(s2, "/api/capture", {"url": "https://x.com/harbourwatch/status/7", "selected": "Water up to the windows",
                                         "note": "eyewitness", "label": cap["label"], "by": "a person, in Clavis"},
                    token=cap["key"], key_header="X-App-Key")[0] == 200
        assert call(s2, "/api/capture", {"url": "https://x.com/a/status/1"}, token="guess", key_header="X-App-Key")[0] == 403
        assert call(s2, "/api/captures", {"event_id": ev["id"], "url": "https://x.com/quaywatch/status/99",
                                          "selected": "Our whole street flooded, far more than 300 homes"}, token=t2)[0] == 200
        call(s2, "/api/brief", {"event_id": ev["id"]}, token=t2)
        last = wait_job(s2, t2)
        assert last["status"] == "done", last
        b = call(s2, "/api/events", token=t2)[1]["events"][0]["brief"]
        assert [p["author"] for p in b["posts"]] == ["@harbourwatch", "@quaywatch"] and b["notable_posts"][0]["post"] == 1
        assert b["posts"][0]["saved_by"] == "Sam Writer (sam), in the research window" and b["posts"][1]["saved_by"] == "Sam Writer (sam), by hand"
        assert cap["platform"] == "reddit"     # Reddit's own research window: each platform has its own
        reading = call(s2, "/api/events", token=t2)[1]["events"][0]["captures"][0]["reading"]
        assert reading["links_to_news"][0]["relation"] == "contradicts"

        # Stage 3 receives both hand-overs, read-only
        assert call(s2, "/api/handover", {}, token=t2)[1]["events"] == 1
        s3, t3 = {"url": host.stage_info["stage3"]["url"]}, host.stage_info["stage3"]["token"]
        assert host.stage_info["stage3"]["allow"] == [f"127.0.0.1:{host.gw.port}"]        # Stage 3 reaches the model gateway only
        for name in ("stage1.json", "stage2.json"):
            f = tmp_path / "othello" / "stage3" / "inbox" / name
            for _ in range(40):
                if f.exists():
                    break
                time.sleep(0.25)
            assert f.exists() and f.stat().st_mode & 0o777 == 0o444, name
        l3 = call(s3, "/api/events", token=t3)[1]["events"]
        assert l3[0]["id"] == ev["id"] and l3[0]["posts"] == 2 and l3[0]["claims"] > 0 and l3[0]["outlet_count"] == 3
        eid = ev["id"]
        # step 1: your thoughts, typed or spoken with Handy
        call(s3, "/api/notes", {"event_id": eid, "notes": "Why do the figures for damaged homes differ? What do residents say?",
                                "input": "dictated"}, token=t3)
        w = call(s3, f"/api/event?event_id={eid}", token=t3)[1]
        assert w["piece"]["notes_input"] == "dictated"
        assert {"agreed", "conflict", "claim", "post", "article"} <= {o["kind"] for o in w["options"]}
        agreed = next(o for o in w["options"] if o["kind"] == "agreed")
        conflict = next(o for o in w["options"] if o["kind"] == "conflict")
        post = next(o for o in w["options"] if o["kind"] == "post" and o["detail"]["author"] == "@quaywatch")
        assert agreed["label_suggested"] == "two_plus_independent" and len(agreed["refs"]) == 3    # three owners, three articles
        assert conflict["label_suggested"] == "conflicting" and conflict["matches_notes"]
        assert post["label_suggested"] == "social_unconfirmed" and post["detail"]["url"].startswith("https://x.com/quaywatch")
        assert w["refs"]["p:" + post["detail"]["url"]]["retrieved"]                              # when it was saved, for its reference
        # step 2: sources, numbered in the order chosen
        assert [call(s3, "/api/sources/add", {"event_id": eid, "key": o["key"]}, token=t3)[1]["n"] for o in (agreed, conflict, post)] == [1, 2, 3]
        # step 3: what to make, and who writes it
        assert call(s3, "/api/plan", {"event_id": eid, "make": "both"}, token=t3)[0] == 400     # say who writes the story
        assert call(s3, "/api/plan", {"event_id": eid, "make": "both", "story_writer": "person"}, token=t3)[0] == 200
        assert call(s3, "/api/draft", {"event_id": eid}, token=t3)[0] == 400                    # you chose to write it yourself
        # whoever writes picks the fact sheet's model, but only from the models already set up
        st3 = call(s3, "/api/state", token=t3)[1]
        assert [c["id"] for c in st3["model_choices"]] == ["builtin/qwen3-4b-2507"]
        assert call(s3, "/api/model", {"event_id": eid, "task": "fact_sheet", "model": "anthropic/any"}, token=t3)[0] == 400
        assert call(s3, "/api/model", {"event_id": eid, "task": "writing_check", "model": "builtin/qwen3-4b-2507"}, token=t3)[0] == 400
        assert call(s3, "/api/model", {"event_id": eid, "task": "fact_sheet", "model": "builtin/qwen3-4b-2507"},
                    token=t3)[1]["picks"]["fact_sheet"]["model"] == "builtin/qwen3-4b-2507"
        # the export stays shut until every text is written and checked
        code, out = call(s3, "/api/export", {"event_id": eid, "format": "md"}, token=t3)
        assert code == 400 and "not written yet" in out["error"]
        call(s3, "/api/factsheet", {"event_id": eid}, token=t3)
        assert wait_job(s3, t3)["status"] == "done"
        sheet = call(s3, f"/api/event?event_id={eid}", token=t3)[1]["docs"]["factsheet"]["versions"][0]
        assert sheet["method"] == "model" and "Two shelters opened for families [1]." in sheet["body"]
        assert "[9]" not in sheet["body"] and "made-up fact" not in sheet["body"]               # no source, no fact
        story = ("Storm floods the harbour\n\nTwo shelters  opened for familes [1]. The outlets differ on how many homes were damaged: "
                 "Gazette and Courier said 300 while Herald reported 3,000 [2]. On social media, @quaywatch [3] posted that the "
                 "whole street flooded, which is not confirmed.\n")
        saved = call(s3, "/api/save", {"event_id": eid, "doc": "story", "body": story, "input": "typed"}, token=t3)[1]
        assert saved["version"]["no"] == 1 and saved["check"]["citations"]["errors"] == []
        assert saved["check"]["citations"]["warnings"] == [], saved["check"]["citations"]["warnings"]
        assert any(x["kind"] == "spacing" for x in saved["check"]["suggestions"])               # the quick writing check
        # step 4: a model checks the writing; a change to a figure or a citation is never offered
        call(s3, "/api/check/model", {"event_id": eid, "doc": "story"}, token=t3)
        assert wait_job(s3, t3)["result"] == {"kept": 1, "left_out": 3}
        chk = call(s3, f"/api/event?event_id={eid}", token=t3)[1]["docs"]["story"]["check"]
        assert [x["replacement"] for x in chk["suggestions"] if x["by"] == "model"] == ["opened for families"]
        fixed = story.replace("shelters  opened for familes", "shelters opened for families")
        assert call(s3, "/api/save", {"event_id": eid, "doc": "story", "body": fixed, "input": "typed",
                                      "assisted": {"rules": 1, "model": 1}}, token=t3)[1]["version"]["no"] == 2
        assert call(s3, "/api/checked", {"event_id": eid, "doc": "story"}, token=t3)[0] == 200
        bad = fixed + "Another fact [7].\n"
        call(s3, "/api/save", {"event_id": eid, "doc": "factsheet", "body": sheet["body"] + bad, "input": "typed"}, token=t3)
        code, out = call(s3, "/api/checked", {"event_id": eid, "doc": "factsheet"}, token=t3)
        assert code == 400 and "[7]" in out["error"]                                            # an unknown source blocks it
        # step 5: export, once every text is checked, with author-and-date citations and a reference list
        code, out = call(s3, "/api/export", {"event_id": eid, "format": "md"}, token=t3)
        assert code == 400 and "fact sheet is not checked yet" in out["error"]
        assert call(s3, f"/api/event?event_id={eid}", token=t3)[1]["export_blockers"] == ["The fact sheet is not checked yet."]
        call(s3, "/api/save", {"event_id": eid, "doc": "factsheet", "body": sheet["body"], "input": "typed"}, token=t3)
        assert call(s3, "/api/checked", {"event_id": eid, "doc": "factsheet"}, token=t3)[0] == 200
        ex = call(s3, "/api/export", {"event_id": eid, "format": "md"}, token=t3)[1]
        md = ex["content"]
        assert "DRAFT: not for publication as it stands." in md and "Story: checked by Sam Writer (sam)" in md
        assert "Fact sheet: checked by Sam Writer (sam)" in md and "written by a model" in md and "1 spelling" in md
        assert "Two shelters opened for families (Courier, 2026; Gazette, 2026; Herald, 2026)." in md
        assert "@quaywatch (n.d.) posted" in md                                                 # named in the sentence
        assert "## References" in md and "@quaywatch. (n.d.). *Our whole street flooded, far more than 300 homes* [Post]. X. Retrieved" in md
        assert "Herald. (2026, December 20). *Storm flooding damages homes in harbour district*. http://127.0.0.3:" in md
        assert (tmp_path / "othello" / "stage3" / "outbox" / "exports" / ex["name"]).read_text() == md
        html = call(s3, "/api/export", {"event_id": eid, "format": "html"}, token=t3)[1]["content"]
        assert "<h2>References</h2>" in html and "<script" not in html
        # a reporter's name can be added: the outlet then becomes the site, as APA has it
        herald = next(k for k, r in w["refs"].items() if r.get("outlet") == "127.0.0.3")
        call(s3, "/api/refs/edit", {"event_id": eid, "ref": herald, "author": "Doe, J.", "date": ""}, token=t3)
        txt = call(s3, "/api/export", {"event_id": eid, "format": "txt"}, token=t3)[1]["content"]
        assert "Doe, J. (2026, December 20). Storm flooding damages homes in harbour district. Herald. http://127.0.0.3" in txt
        assert "Herald, 2026" not in txt and "(Courier, 2026; Doe, 2026; Gazette, 2026)" in txt
        who3 = {e["who"] for e in call(s3, "/api/record", token=t3)[1]["entries"]}
        assert "Sam Writer (sam)" in who3 and "person" not in who3
        # signing out: the stages refuse a person's actions again
        call(shell, "/api/account/signout", {}, token=ts)
        assert call(s3, "/api/events", token=t3)[0] == 401

        # every model call went through the host, which records which stage asked
        entries = host.record.entries()
        assert {e["who"] for e in entries if e["action"] == "model_call"} == {"stage1", "stage2", "stage3"}
        assert [e["details"]["task"] for e in entries if e["action"] == "model_call" and e["details"].get("picked_by_person")] == ["fact_sheet"]
        assert host.record.verify()["ok"]
    finally:
        host.stop()
        service.stop()
        for s in sites:
            s.shutdown()


def test_a_stage_key_that_starts_with_a_dash_still_works(monkeypatch):
    """secrets.token_urlsafe can begin with "-"; on a command line that once looked like an option (about 3 starts in 100)."""
    from v2.common.helper import parse_args
    monkeypatch.setenv("OTHELLO_STAGE_TOKEN", "-abc")
    monkeypatch.setenv("OTHELLO_GATEWAY_TOKEN", "-def")
    args = parse_args(["--dir", "x", "--gateway", "http://127.0.0.1:1"])
    assert args.token == "-abc" and args.gateway_token == "-def"


def test_stage1_still_reads_and_lists_when_no_model_is_chosen(tmp_path):
    from v2.common.clients import ServiceError
    from v2.stage1.pipeline import Stage1
    from v2.stage1.store import Store

    class NoModel:
        def chat(self, *a, **k):
            raise ServiceError("No model is set for this task: this step is done by hand.")

    class FakeClavis:
        def read(self, url):
            return {"url": url, "title": "T", "site": "a.example", "text": "About 340 homes were damaged. " * 30, "links": []}

    sb = Sandbox(tmp_path / "stage1", [], stage="stage1")
    db = Store(sb.path("data", "s.sqlite3"))
    s1 = Stage1(sb, db, Record(sb.path("data", "r.jsonl")), FakeClavis(), NoModel())
    a1, _ = db.add_article(url="https://a.example/1", headline="Storm", domain="a.example", outlet_name=None,
                           published_at=None, time_is="feed", language=None, source_id=None)
    eid = db.run("INSERT INTO events (title, created_at) VALUES ('Storm', 'now')")
    db.run("INSERT INTO event_articles (event_id, article_id) VALUES (?, ?)", (eid, a1))
    r = s1.read_article(eid, db.one("SELECT * FROM articles WHERE id = ?", (a1,)))
    assert r["status"] == "done" and r["claims"] == 0
    assert "add them by hand" in db.one("SELECT note FROM reads")["note"]
    db.run("INSERT INTO claims (event_id, article_id, text, method, created_at) VALUES (?, ?, '340 homes', 'person', 'now')", (eid, a1))
    a2, _ = db.add_article(url="https://b.example/1", headline="Storm", domain="b.example", outlet_name=None,
                           published_at=None, time_is="feed", language=None, source_id=None)
    db.run("INSERT INTO claims (event_id, article_id, text, method, created_at) VALUES (?, ?, '300 homes', 'person', 'now')", (eid, a2))
    assert "compare by hand" in s1.compare(eid)["note"]


def test_events_are_measured_and_a_typed_outlet_name_wins(tmp_path):
    from v2.stage1.pipeline import Stage1
    from v2.stage1.store import Store

    db = Store(tmp_path / "s.sqlite3")
    oid = db.outlet("www.theguardian.com", "World news | The Guardian")      # a feed's long title fills a gap
    assert db.outlet("theguardian.com", "Something else") == oid
    assert db.one("SELECT name FROM outlets")["name"] == "World news | The Guardian"
    db.outlet("theguardian.com", "The Guardian", override=True)             # the name a person typed replaces it
    assert db.one("SELECT name FROM outlets")["name"] == "The Guardian"

    arts = [{"outlet": "b.example", "outlet_name": "B", "published_at": "2026-12-23T10:00:00Z"},
            {"outlet": "a.example", "outlet_name": None, "published_at": "2026-12-23T09:00:00+00:00"},
            {"outlet": "b.example", "outlet_name": "B", "published_at": "2026-12-23T08:30:00Z"},
            {"outlet": "c.example", "outlet_name": None, "published_at": None}]
    found = [{"site": "www.a.example"}, {"site": "d.example"}, {"site": "D.example"}, {"site": None}]
    m = Stage1.measure(arts, found)
    assert m["outlet_count"] == 3 and [o["domain"] for o in m["outlets"]] == ["b.example", "a.example", "c.example"]
    assert m["found_outlets"] == 1                                            # d.example only: a.example is already in
    assert (m["first_seen"], m["last_seen"]) == ("2026-12-23T08:30:00Z", "2026-12-23T10:00:00Z")
    assert Stage1.measure([], [])["first_seen"] is None

    db.step("collect", {"new": 3})
    db.step("collect", {"new": 5})                                            # the latest run replaces the earlier one
    assert db.steps()["collect"]["new"] == 5 and db.steps()["collect"]["at"]


def test_stage2_orders_events_newest_first_even_from_an_older_hand_over():
    from v2.stage2.core import Stage2
    old = {"id": 1, "title": "Storm", "articles": [{"outlet": "a.example", "published_at": "2026-12-22T08:00:00Z"},
                                                   {"outlet": "b.example", "published_at": "2026-12-23T09:00:00+00:00"},
                                                   {"outlet": "a.example", "published_at": None}]}
    m = Stage2.measured(old)                      # a hand-over written before outlet counts were passed on
    assert m["outlet_count"] == 2 and m["last_seen"] == "2026-12-23T09:00:00Z" and m["first_seen"] == "2026-12-22T08:00:00Z"
    new = {**old, "outlet_count": 5, "outlets": [], "first_seen": None, "last_seen": "2026-12-24T00:00:00Z"}
    assert Stage2.measured(new)["outlet_count"] == 5 and Stage2.measured(new)["last_seen"] == "2026-12-24T00:00:00Z"


def test_the_gateway_asks_local_models_to_keep_the_json_shape_and_falls_back(tmp_path):
    from v2.host import Gateway, Keys
    seen = []

    class P:
        def __init__(self, refuse):
            self.refuse = refuse

        def chat(self, *, json_schema=None, **kw):
            seen.append(json_schema)
            if json_schema and self.refuse:
                raise RuntimeError("this server does not take response_format")
            return type("R", (), {"text": "{}", "model": "m"})()

    keys = Keys(tmp_path)
    g = Gateway(tmp_path, tmp_path / "profile.json", keys, factory=lambda name: P(refuse=(name == "ollama")))
    g.save_profile({"models": {"extract": {"provider": "builtin", "model": "x"}, "compare": {"provider": "anthropic", "model": "y"},
                               "queries": {"provider": "ollama", "model": "z"}}})
    g.chat({"task": "extract", "json": True, "system": "s", "user": "u"})
    assert seen[-1]["properties"]["claims"]["maxItems"] == 12          # local: the shape is kept
    g.chat({"task": "compare", "json": True, "system": "s", "user": "u"})
    assert seen[-1] is None                                              # Claude: asked plainly (it did not need it)
    g.chat({"task": "queries", "json": True, "system": "s", "user": "u"})
    assert seen[-2] is not None and seen[-1] is None                     # refused once, then asked without a schema


def test_leaving_something_out_is_never_flagged_as_disagreeing():
    r = prompts.check_comparison({"agreed": [], "only_one": [], "conflicts": [
        {"topic": "Cost of repairs", "versions": [{"outlet": "a.example", "says": "4 million"}], "outliers": ["b.example", "c.example"]},
        {"topic": "Homes", "versions": [{"outlet": "a.example", "says": "340"}, {"outlet": "b.example", "says": "340"},
                                        {"outlet": "c.example", "says": "1,200"}], "outliers": ["c.example", "d.example"]},
        {"topic": "Who ended talks", "versions": [{"outlet": "a.example", "says": "union"}, {"outlet": "b.example", "says": "operator"}],
         "outliers": ["a.example"]}]})
    assert [c["topic"] for c in r["conflicts"]] == ["Homes", "Who ended talks"]
    assert r["conflicts"][0]["outliers"] == ["c.example"]          # d.example gave no version, so it is not flagged
    assert r["conflicts"][1]["outliers"] == []                     # one against one: no outlier
    assert r["only_one"] == [{"outlet": "a.example", "claim": "4 million"}]


def test_inner_quotation_marks_may_differ_but_words_may_not():
    text = 'Councillor Brian Teague said residents had been "left in the dark" about what was burning.'
    assert prompts.grounded({"quote": "residents had been 'left in the dark' about what was burning"}, text)
    assert not prompts.grounded({"quote": "residents were kept in the dark about the fire"}, text)


def test_a_claim_whose_figure_was_not_in_the_article_never_flags_an_outlet(tmp_path):
    from v2.stage1.pipeline import Stage1
    from v2.stage1.store import Store
    seen = {}

    class Model:
        def chat(self, task, system, user, **k):
            seen["user"] = user
            return {"model": "m", "text": json.dumps({"agreed": [], "only_one": [], "conflicts": [
                {"topic": "homes", "versions": [{"outlet": "a.example", "says": "340"}, {"outlet": "b.example", "says": "9,999"}],
                 "outliers": ["b.example"]}]})}

    sb = Sandbox(tmp_path / "stage1", [], stage="stage1")
    db = Store(sb.path("data", "s.sqlite3"))
    s1 = Stage1(sb, db, Record(sb.path("data", "r.jsonl")), None, Model())
    eid = db.run("INSERT INTO events (title, created_at) VALUES ('Storm', 'now')")
    for dom, text, ok in (("a.example", "340 homes", 1), ("b.example", "9,999 homes", 0), ("c.example", "340 homes", 1)):
        aid, _ = db.add_article(url=f"https://{dom}/1", headline="Storm", domain=dom, outlet_name=None,
                                published_at=None, time_is="feed", language=None, source_id=None)
        db.run("INSERT INTO claims (event_id, article_id, text, grounded, method, created_at) VALUES (?, ?, ?, ?, 'm', 'now')",
               (eid, aid, text, ok))
    r = s1.compare(eid)
    assert "9,999" not in seen["user"] and r["held_back"] == 1 and "left out" in r["note"]


def test_an_outlet_the_model_misspells_is_matched_so_its_flag_is_kept(tmp_path):
    from v2.stage1.pipeline import Stage1
    from v2.stage1.prompts import outlet_matcher
    from v2.stage1.store import Store
    m = outlet_matcher({"cphpost.dk": None, "bbc.co.uk": "BBC News", "theguardian.com": "The Guardian", "cnn.com": None})
    assert [m("cpphpost.dk"), m("www.bbc.co.uk"), m("bbc news"), m("THEGUARDIAN.COM"), m("reuters.com"), m("cbn.com")] == \
        ["cphpost.dk", "bbc.co.uk", "bbc.co.uk", "theguardian.com", "reuters.com", "cbn.com"]   # others kept as written

    class Model:   # writes one outlet with a spelling slip, as a small model did on real news
        def chat(self, task, system, user, **k):
            return {"model": "m", "text": json.dumps({"agreed": [{"claim": "storm", "outlets": ["a.example", "cc.example"]}],
                "only_one": [], "conflicts": [{"topic": "homes", "versions": [
                    {"outlet": "a.example", "says": "340"}, {"outlet": "b.example", "says": "340"},
                    {"outlet": "ccc.example", "says": "3,400"}], "outliers": ["ccc.example"]}]})}

    sb = Sandbox(tmp_path / "stage1", [], stage="stage1")
    db = Store(sb.path("data", "s.sqlite3"))
    s1 = Stage1(sb, db, Record(sb.path("data", "r.jsonl")), None, Model())
    eid = db.run("INSERT INTO events (title, created_at) VALUES ('Storm', 'now')")
    for dom, text in (("a.example", "340 homes"), ("b.example", "340 homes"), ("cc.example", "3,400 homes")):
        aid, _ = db.add_article(url=f"https://{dom}/1", headline="Storm", domain=dom, outlet_name=None,
                                published_at=None, time_is="feed", language=None, source_id=None)
        db.run("INSERT INTO claims (event_id, article_id, text, grounded, method, created_at) VALUES (?, ?, ?, 1, 'm', 'now')",
               (eid, aid, text))
    r = s1.compare(eid)
    assert r["conflicts"][0]["outliers"] == ["cc.example"] and r["agreed"][0]["outlets"] == ["a.example", "cc.example"]
    flagged = db.all("SELECT o.domain FROM flags f JOIN outlets o ON o.id = f.outlet_id WHERE f.event_id = ?", (eid,))
    assert [f["domain"] for f in flagged] == ["cc.example"]   # before, the slip meant no flag was recorded to review


def test_a_message_from_clavis_reaches_the_page_without_a_code_name(tmp_path):
    from v2.common.clients import ServiceError
    from v2.common.server import App
    app = App(tmp_path)

    @app.route("POST", "/api/browse")
    def browse(body, q):
        raise ServiceError("Clavis's window is not open, so it cannot browse")
    server = app.serve()
    try:
        code, r = call({"url": f"http://127.0.0.1:{app.port}"}, "/api/browse", {}, token=app.token)
        assert code == 502 and r["error"] == "Clavis's window is not open, so it cannot browse"   # no "ServiceError:"
    finally:
        server.shutdown()


def test_a_figure_written_as_a_word_in_the_article_still_counts():
    text = "Three Iranians and an Iraqi were killed in the strike, officials said."
    assert prompts.grounded({"number": "3"}, text)
    assert not prompts.grounded({"number": "30"}, text)


def test_a_cut_off_comparison_is_reported_not_shown_as_empty(tmp_path):
    from v2.stage1.pipeline import Stage1
    from v2.stage1.store import Store

    class CutOff:
        def chat(self, *a, **k):   # a long answer stopped by the token limit: only an inner object is complete
            return {"model": "m", "text": '{"agreed": [{"claim": "Three killed", "outlets": ["a.example", "b.example"]}, {"claim": "Ch'}

    sb = Sandbox(tmp_path / "stage1", [], stage="stage1")
    db = Store(sb.path("data", "s.sqlite3"))
    s1 = Stage1(sb, db, Record(sb.path("data", "r.jsonl")), None, CutOff())
    eid = db.run("INSERT INTO events (title, created_at) VALUES ('Strike', 'now')")
    for dom in ("a.example", "b.example"):
        aid, _ = db.add_article(url=f"https://{dom}/1", headline="Strike", domain=dom, outlet_name=None,
                                published_at=None, time_is="feed", language=None, source_id=None)
        db.run("INSERT INTO claims (event_id, article_id, text, grounded, method, created_at) VALUES (?, ?, 'Three killed', 1, 'm', 'now')",
               (eid, aid))
    r = s1.compare(eid)
    assert "cut off" in r["note"] and "compare by hand" in r["note"]


def test_research_adds_other_outlets_found_by_the_news_search(tmp_path):
    """Stage 1 asks Clavis's news search with the event's days; new outlets' reports join the event, one per outlet."""
    from v2.stage1.pipeline import Stage1
    from v2.stage1.store import Store
    from v2.common.clients import ServiceError

    class NoModel:
        def chat(self, *a, **k):
            raise ServiceError("No model is set for this task: this step is done by hand.")

    asked = []
    class FakeClavis:
        def read(self, url):
            return {"url": url, "title": "T", "site": url.split("/")[2], "text": "Three people were killed in the strike. " * 30,
                    "links": []}
        def news(self, q, start, end, sites, exclude, language, n):
            asked.append((q, start, end, sites, exclude))
            return {"results": [
                {"source": "gdelt", "title": "Strike kills three", "url": "https://wire.example/1", "site": "wire.example",
                 "date": "2026-12-21T10:00:00Z", "date_is": "first seen by GDELT"},
                {"source": "gdelt", "title": "Strike kills three (2)", "url": "https://wire.example/2", "site": "wire.example"},
                {"source": "wikipedia current events", "title": "A strike kills three", "url": "https://paper.example/x",
                 "site": "paper.example", "outlet": "The Paper", "date": "2026-12-21", "date_is": "the day Wikipedia's Current events lists it"},
                {"source": "gdelt", "title": "Strike kills three", "url": "https://a.example/1", "site": "a.example"},
                {"source": "gdelt files", "title": "Ataque mata a tres", "url": "https://diario.example/x", "site": "diario.example",
                 "language": "Spanish", "matched_on": "the names GDELT found in the article", "same_headline_elsewhere": 0},
            ], "problems": {"sitemap c.example": "no news sitemap is listed in its robots.txt"},
               "credit": "The GDELT Project, https://www.gdeltproject.org/"}

    sb = Sandbox(tmp_path / "stage1", [], stage="stage1")
    db = Store(sb.path("data", "s.sqlite3"))
    s1 = Stage1(sb, db, Record(sb.path("data", "r.jsonl")), FakeClavis(), NoModel())
    ids = []
    for url, when in (("https://a.example/1", "2026-12-20T08:00:00Z"), ("https://b.example/1", "2026-12-21T09:00:00Z")):
        aid, _ = db.add_article(url=url, headline="Strike kills three", domain=url.split("/")[2], outlet_name=None,
                                published_at=when, time_is="feed", language=None, source_id=None)
        ids.append(aid)
    other, _ = db.add_article(url="https://c.example/9", headline="Cup final", domain="c.example", outlet_name=None,
                              published_at="2026-12-21T09:00:00Z", time_is="feed", language=None, source_id=None)
    eid = db.run("INSERT INTO events (title, created_at) VALUES ('Strike kills three', '2026-12-21T12:00:00Z')")
    for aid in ids:
        db.run("INSERT INTO event_articles (event_id, article_id) VALUES (?, ?)", (eid, aid))
    out = s1.research(eid)
    q, start, end, sites, exclude = asked[0]
    assert (start, end) == ("2026-12-19", "2026-12-22") or (start == "2026-12-19" and end >= start)
    assert sorted(exclude) == ["a.example", "b.example"] and sites == ["c.example"]    # followed outlets not in the event
    added = [r["url"] for r in db.all("SELECT a.url FROM articles a JOIN event_articles ea ON ea.article_id = a.id "
                                      "WHERE ea.event_id = ? AND ea.role = 'research'", (eid,))]
    assert added[:2] == ["https://wire.example/1", "https://paper.example/x"]      # one per outlet; known outlets left out
    assert out["extra_found"] == 3 and out["search_notes"] == ["sitemap c.example: no news sitemap is listed in its robots.txt"]
    listed = db.all("SELECT * FROM found_reports WHERE event_id = ? ORDER BY id", (eid,))
    assert [r["url"] for r in listed] == ["https://wire.example/1", "https://wire.example/2", "https://paper.example/x",
                                          "https://diario.example/x"]               # every report found; known urls left out
    assert listed[3]["language"] == "Spanish" and listed[3]["matched_on"] and listed[1]["article_id"] is None
    r = s1.read_found(listed[1]["id"])                                               # the person reads one more
    assert r["status"] == "done"
    assert db.one("SELECT article_id FROM found_reports WHERE id = ?", (listed[1]["id"],))["article_id"]
    assert db.one("SELECT role FROM event_articles ea JOIN articles a ON a.id = ea.article_id WHERE a.url = 'https://wire.example/2'")["role"] == "research"
    row = db.one("SELECT a.time_is, o.name FROM articles a JOIN outlets o ON o.id = a.outlet_id WHERE a.url = 'https://paper.example/x'")
    assert row["time_is"] == "the day Wikipedia's Current events lists it" and row["name"] == "The Paper"
    assert out["credit"] == "The GDELT Project, https://www.gdeltproject.org/"     # GDELT's terms: credit and link


def _plugin(tmp_path, **kw):
    from v2.clavis import ClavisPlugin, clavis_dir
    if clavis_dir() is None:
        pytest.skip("Clavis's files are not here (git submodule update --init)")
    c = ClavisPlugin(tmp_path / "clavis", **kw)
    c.WATCH_EVERY, c.ANSWER_WITHIN, c.MISSES = 0.2, 0.5, 2
    return c


def _until(true, seconds=25):
    end = time.time() + seconds
    while time.time() < end:
        if true():
            return True
        time.sleep(0.05)
    return False


def test_the_host_starts_clavis_othello_as_its_own_program(tmp_path):
    """The plugin is a separate process with its own key and folder; it ends with Othello."""
    c = _plugin(tmp_path)
    info = c.start()
    try:
        assert info and c.proc.pid != os.getpid() and Path(info["file"]).parent == tmp_path / "clavis"
        assert (Path(info["file"]).stat().st_mode & 0o777) == 0o600
        st = c.ask("/v1/status")
        assert {"news", "open"} <= set(st["abilities"]) and st["browse"] is False   # no research window before Othello's opens
        assert st["gdelt_files"] is None                                            # not asked for here: no downloads in tests
        assert c.browse("https://x.com/search?q=a", {"to": "http://127.0.0.1:1/c"}) is False
        with pytest.raises(ValueError):
            c.ask("/v1/open", {"url": "file:///etc/passwd"})                       # web pages only
        req = urllib.request.Request(info["url"] + "/v1/status", headers={"X-Clavis-Key": "wrong"})
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=10)
    finally:
        c.stop()
    assert c.state == "stopped" and not Path(info["file"]).exists()


def test_a_killed_plugin_is_started_again_and_a_broken_one_is_left_with_a_message(tmp_path):
    c = _plugin(tmp_path)
    assert c.start()
    try:
        first = c.proc
        first.kill()
        assert _until(lambda: c.restarts == 1 and c.state == "running")
        assert c.proc.pid != first.pid and c.ask("/v1/status")["service"]
        c.command = [sys.executable, "-c", "raise SystemExit(7)"]                   # from now on it cannot start at all
        c.proc.kill()
        assert _until(lambda: c.state == "stopped" and "left stopped" in c.note)
        assert "The rest of Othello works as usual" in c.message()
        with pytest.raises(Exception) as e:
            c.ask("/v1/status")
        assert "Clavis Othello" in str(e.value)
    finally:
        c.stop()


@pytest.mark.skipif(sys.platform.startswith("win"), reason="a program cannot be paused this way on Windows")
def test_a_frozen_plugin_is_noticed_and_replaced(tmp_path):
    import signal
    c = _plugin(tmp_path)
    assert c.start()
    try:
        old = c.proc
        os.kill(old.pid, signal.SIGSTOP)
        started = time.time()
        with pytest.raises(Exception):
            c.ask("/v1/status", timeout=0.5)
        assert time.time() - started < 2                                            # Othello never waits long for it
        assert _until(lambda: c.restarts == 1 and c.state == "running")
        assert c.proc.pid != old.pid and old.poll() is not None
    finally:
        c.stop()


def test_a_missing_plugin_gives_a_message_and_no_error(tmp_path, monkeypatch):
    import v2.clavis as C
    monkeypatch.setattr(C, "plugin_command", lambda: None)
    c = C.ClavisPlugin(tmp_path / "clavis")
    assert c.start() is None and c.state == "missing"
    assert "not installed" in c.message() and c.home is None
    c.stop()


def test_gdelt_files_follow_the_choice_in_settings(tmp_path):
    from v2.clavis import gdelt_files_setting, load_gdelt_choice, save_gdelt_choice
    assert load_gdelt_choice(tmp_path) == "all"                                     # the default: every language
    assert gdelt_files_setting({}) == {"keep_days": 4, "backfill_hours": 12.0, "languages": "all"}
    save_gdelt_choice(tmp_path, "english")
    assert gdelt_files_setting({}, load_gdelt_choice(tmp_path))["languages"] == "english"
    save_gdelt_choice(tmp_path, "off")
    assert gdelt_files_setting({}, load_gdelt_choice(tmp_path)) is None
    assert gdelt_files_setting({"OTHELLO_GDELT_FILES": "all"}, "off")["languages"] == "all"   # the environment wins
    assert gdelt_files_setting({"OTHELLO_GDELT_FILES": "0"}, "all") is None
    assert gdelt_files_setting({"OTHELLO_GDELT_HOURS": "9999"})["backfill_hours"] == 96.0
    assert gdelt_files_setting({"OTHELLO_GDELT_HOURS": "soon"})["backfill_hours"] == 12.0
    with pytest.raises(ValueError):
        save_gdelt_choice(tmp_path, "everything")


def test_the_packaged_app_starts_each_stage_with_its_own_program(monkeypatch):
    from v2.host import stage_command
    assert stage_command("v2.stage1.helper")[1:] == ["-m", "v2.stage1.helper"]
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    assert stage_command("v2.stage2.helper") == [sys.executable, "--stage", "v2.stage2.helper"]
    entry = ROOT / "packaging" / "othello_v2_app.py"
    bad = subprocess.run([sys.executable, str(entry), "--stage", "os"], capture_output=True, text=True, timeout=60)
    assert bad.returncode != 0 and "unknown stage" in bad.stderr          # only Othello's own stages can be started


def test_the_packaging_recipe_carries_the_pages_and_clavis():
    import re as _re
    spec = (ROOT / "packaging" / "othello_v2.spec").read_text()
    for part in ("v2/shell", "v2/common/page", "v2/stage1/page", "v2/stage2/page"):
        assert f'"{part}"' in spec and (ROOT / part).is_dir()
    for f in ("platforms/desktop/service.py", "platforms/desktop/research.py", "platforms/desktop/app.py", "platforms/othello/clavis_othello.py",
              "platforms/othello/bridge.js", "clavis.html", "sw.js", "app.json", "platforms/othello/saved/index.html", "platforms/othello/saved/note.css",
              "platforms/othello/saved/saved.css", "platforms/othello/saved/saved.js", "platforms/othello/saved/floating.js"):
        assert (ROOT / "vendor" / "clavis-othello" / f).is_file() and f.rsplit("/", 1)[-1] in spec
    from v2.clavis import plugin_command
    assert 'CLAVIS_NAME = "Clavis Othello"' in spec and "Clavis Othello.exe" in __import__("inspect").getsource(plugin_command)
    entry = (ROOT / "packaging" / "othello_v2_app.py").read_text()
    assert '"v2.headlines.worker"' in entry and "countries.json" in spec
    from v2 import RELEASE, __version__
    assert _re.fullmatch(r"\d+\.\d+\.\d+", __version__) and _re.fullmatch(r"[a-z]+\.\d+", RELEASE)
    flow = (ROOT / ".github" / "workflows" / "build-v2.yml").read_text()
    assert flow.count("submodules: true") == 2 and "--prerelease" in flow   # Clavis is checked out; a test build
    v1_id = _re.search(r"AppId=(\S+)", (ROOT / "packaging" / "windows" / "othello.iss").read_text()).group(1)
    v2_id = _re.search(r"AppId=(\S+)", (ROOT / "packaging" / "windows" / "othello-v2.iss").read_text()).group(1)
    assert v1_id != v2_id                                           # installing v2 never replaces v1
