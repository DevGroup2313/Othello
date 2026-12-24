"""Settings: the pipeline's models and each stage's own, each stage's own settings, and model files a person adds."""

from __future__ import annotations

import json
import struct
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from v2.common import settings as stage_settings  # noqa: E402
from v2.common.record import Record  # noqa: E402
from v2.common.sandbox import Sandbox  # noqa: E402
from v2.host import TASKS, Gateway, Host, Keys  # noqa: E402
from v2.own_models import OwnModels, read_gguf  # noqa: E402
from v2.stage3 import cite  # noqa: E402


def gguf(path: Path, pairs: dict) -> Path:
    """A small file in GGUF's layout: the marker, version 3, no tensors, then the given key and value pairs."""
    def text(x: str) -> bytes:
        b = x.encode()
        return struct.pack("<Q", len(b)) + b
    out = b"GGUF" + struct.pack("<I", 3) + struct.pack("<QQ", 0, len(pairs))
    for k, v in pairs.items():
        out += text(k)
        if isinstance(v, str):
            out += struct.pack("<I", 8) + text(v)
        elif isinstance(v, bool):
            out += struct.pack("<I", 7) + struct.pack("<?", v)
        elif isinstance(v, int):
            out += struct.pack("<I", 4) + struct.pack("<I", v)
        elif isinstance(v, list):   # a short list of words, stepped over
            out += struct.pack("<I", 9) + struct.pack("<IQ", 8, len(v)) + b"".join(text(x) for x in v)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(out + b"\0" * 64)
    return path


MODEL = {"general.architecture": "tiny", "general.type": "model", "general.tags": ["chat", "test"],
         "general.name": "Tiny Test", "general.license": "apache-2.0", "tiny.context_length": 16384}
PROJECTOR = {"general.architecture": "clip", "general.type": "mmproj", "clip.has_vision_encoder": True}


def shell_caller(host):
    def call(path, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{host.shell.port}{path}", data=None if body is None else json.dumps(body).encode(),
                                     headers={"X-Token": host.shell.token, "Content-Type": "application/json"},
                                     method="GET" if body is None else "POST")
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=20) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())
    return call


def test_stage_settings_start_at_the_tested_values_and_keep_to_their_ranges():
    assert stage_settings.defaults("stage1") == {"extra_sources": 4, "found_per_query": 50, "overlap_hours": 72, "overlap_percent": 30}
    assert stage_settings.defaults("stage3")["writers_pick"] is True
    with pytest.raises(ValueError, match="from 0 to 12"):
        stage_settings.clean("stage1", {"extra_sources": 40})
    with pytest.raises(ValueError, match="whole number"):
        stage_settings.clean("stage1", {"overlap_hours": "soon"})
    with pytest.raises(ValueError, match="no setting"):
        stage_settings.clean("stage1", {"extra_source": 3})            # a typing mistake is refused, not lost quietly
    with pytest.raises(ValueError, match="at least one"):
        stage_settings.clean("stage2", {"platforms": []})
    assert stage_settings.clean("stage2", {"platforms": ["reddit", "x"]}) == {"platforms": ["x", "reddit"]}   # always in order
    with pytest.raises(ValueError, match="on or off"):
        stage_settings.clean("stage3", {"writers_pick": "yes"})
    # a value saved by another version that is no longer allowed: the tested value stays
    assert stage_settings.merged("stage3", {"long_quote": 500, "export_format": "html"})["long_quote"] == 25

    class Down:
        def settings(self):
            raise OSError("the gateway is not there")
    got = stage_settings.read(Down(), "stage1")
    assert got["extra_sources"] == 4 and got["_from"].startswith("the tested values")


def test_every_task_follows_the_pipeline_until_its_stage_chooses_its_own(tmp_path):
    keys = Keys(tmp_path)
    # a profile saved by an earlier Othello: every task named, one of them changed
    old = {task: {"provider": "builtin", "model": "qwen3-4b-2507" if task in ("extract", "compare", "queries", "fact_sheet", "story_draft", "writing_check") else "qwen3-vl-4b"}
           for task in TASKS}
    old["compare"] = {"provider": "anthropic", "model": "claude-x"}
    (tmp_path / "profile.json").write_text(json.dumps({"models": old, "connections": {"ollama": "http://10.0.0.5:11434"}}))
    g = Gateway(tmp_path, tmp_path / "profile.json", keys, factory=lambda name: None)
    prof = g.profile()
    assert prof["models"]["extract"] == {"follow": True, "provider": "builtin", "model": "qwen3-4b-2507"}
    assert prof["models"]["compare"] == {"follow": False, "provider": "anthropic", "model": "claude-x"}   # kept as its own choice
    assert prof["connections"]["ollama"] == "http://10.0.0.5:11434"
    # the pipeline's text model changes: every following task uses it, the own choice stays
    prof = g.save_profile({"pipeline": {"text": {"provider": "ollama", "model": "llama3.1:8b"}}})
    assert g.spec("extract") == g.spec("writing_check") == {"provider": "ollama", "model": "llama3.1:8b"}
    assert g.spec("compare") == {"provider": "anthropic", "model": "claude-x"}
    assert g.spec("social_read") == {"provider": "builtin", "model": "qwen3-vl-4b"}             # picture tasks: their own pipeline model
    assert g.used_by("ollama", "llama3.1:8b") == ["every stage's text tasks"]
    # a stage gives a task its own model; "Apply to every stage" with "replace" puts every task back on the pipeline
    g.save_profile({"models": {"fact_sheet": {"follow": False, "provider": "builtin", "model": "qwen3-1.7b"}}})
    assert g.spec("fact_sheet")["model"] == "qwen3-1.7b"
    g.save_profile({"pipeline": {"text": {"provider": "builtin", "model": "qwen3-4b-2507"}}, "replace_own": True})
    assert all(m["follow"] for m in g.profile()["models"].values())
    with pytest.raises(ValueError, match="Give the name of the model"):
        g.save_profile({"models": {"extract": {"follow": False, "provider": "ollama", "model": " "}}})
    with pytest.raises(ValueError, match="from 12 to 168"):
        g.save_profile({"stages": {"stage1": {"overlap_hours": 2}}, "pipeline": {"text": {"provider": "none"}}})
    assert g.spec("extract")["provider"] == "builtin"                 # nothing was half saved
    # a built-in model that cannot see pictures, chosen for a picture task, is said before a stage finds out
    g.save_profile({"models": {"social_read": {"follow": False, "provider": "builtin", "model": "qwen3-4b-2507"}}})
    assert "cannot see pictures" in g.warnings()[0]


def test_a_stage_reads_only_its_own_settings_and_writers_may_be_stopped_from_picking(tmp_path):
    class P:
        def chat(self, **kw):
            return type("R", (), {"text": "{}", "model": kw["model"]})()
    host = Host(tmp_path, factory=lambda name: P(), builtin_clavis=False)
    host.gw.serve(0)
    host.stage_info = {"stage1": {"gateway_token": "one"}, "stage3": {"gateway_token": "three"}}
    host.gateway.save_profile({"stages": {"stage1": {"extra_sources": 2}, "stage3": {"writers_pick": False}}})

    def gw(path, token, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{host.gw.port}{path}", data=None if body is None else json.dumps(body).encode(),
                                     headers={"X-Token": token, "Content-Type": "application/json"}, method="GET" if body is None else "POST")
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())
    code, out = gw("/api/settings/stage", "one")
    assert code == 200 and out["settings"]["extra_sources"] == 2 and "writers_pick" not in out["settings"]
    assert gw("/api/settings/stage", "three")[1]["settings"]["writers_pick"] is False
    assert gw("/api/settings/stage", "nobody")[0] == 403
    code, out = gw("/api/models/chat", "three", {"task": "fact_sheet", "model": "builtin/qwen3-4b-2507", "user": "u"})
    assert code == 409 and "turned off picking" in out["error"]
    assert gw("/api/models/chat", "three", {"task": "fact_sheet", "user": "u"})[0] == 200     # the Settings choice still works


def test_a_model_file_is_checked_before_it_is_added(tmp_path):
    model = gguf(tmp_path / "files" / "Tiny-Q4.gguf", MODEL)
    proj = gguf(tmp_path / "files" / "mmproj-tiny.gguf", PROJECTOR)
    info = read_gguf(model)
    assert (info["type"], info["name"], info["licence"], info["context_length"]) == ("model", "Tiny Test", "apache-2.0", 16384)
    assert read_gguf(proj)["is_projector"] is True
    (tmp_path / "files" / "notes.gguf").write_text("not a model")
    (tmp_path / "files" / "tiny.bin").write_bytes(model.read_bytes())
    own = OwnModels(tmp_path, reserved={"qwen3-4b-2507"})
    refusals = {
        "not a GGUF model file": ("tiny", str(tmp_path / "files" / "notes.gguf"), None, 8192),
        "should end in .gguf": ("tiny", str(tmp_path / "files" / "tiny.bin"), None, 8192),
        "There is no model file": ("tiny", str(tmp_path / "files" / "gone.gguf"), None, 8192),
        "full path": ("tiny", "files/Tiny-Q4.gguf", None, 8192),
        "short name": ("Tiny Model!", str(model), None, 8192),
        "name of a built-in model": ("qwen3-4b-2507", str(model), None, 8192),
        "is a projector file": ("tiny", str(proj), None, 8192),
        "must be a different file": ("tiny", str(model), str(tmp_path / "files" / "Tiny-Q4.gguf"), 8192),
        "made for up to 16,384 tokens": ("tiny", str(model), None, 32768),
        "from 2,048 to 131,072": ("tiny", str(model), None, 512),
    }
    for words, args in refusals.items():
        with pytest.raises(ValueError, match=words):
            own.check(*args)
    other = gguf(tmp_path / "files" / "Other.gguf", MODEL)
    with pytest.raises(ValueError, match="not a projector"):
        own.check("tiny", str(model), str(other), 8192)
    checked = own.check("tiny", str(model), str(proj), 8192)
    seen = []
    added = own.add(checked, "Ada (ada)", lambda done, total: seen.append((done, total)))
    import hashlib
    assert added["sha256"] == hashlib.sha256(model.read_bytes()).hexdigest() and added["projector_sha256"]
    assert seen[-1] == (model.stat().st_size + proj.stat().st_size,) * 2
    assert added["file_says"]["licence"] == "apache-2.0" and own.status()[0]["problem"] is None
    with pytest.raises(ValueError, match="already have a model"):
        own.check("tiny", str(model), None, 8192)
    # the file changes or moves: Othello says so, and stops offering it
    with open(model, "ab") as f:
        f.write(b"more")
    assert "changed since it was added" in own.status()[0]["problem"]
    model.rename(tmp_path / "files" / "moved.gguf")
    assert "not at" in own.status()[0]["problem"]
    assert own.remove("tiny")["id"] == "tiny" and own.list() == []


@pytest.mark.skipif(sys.platform.startswith("win"), reason="the stand-in engine is a script")
def test_an_added_model_runs_in_the_engine_from_where_it_is(tmp_path):
    sys.path.insert(0, str(ROOT))
    from othello.engine import EngineManager, ModelBlocked
    from othello.models.builtin import BuiltinProvider
    from tests.test_engine import fake_engine
    model = gguf(tmp_path / "mine" / "Tiny-Q4.gguf", MODEL)
    proj = gguf(tmp_path / "mine" / "mmproj-tiny.gguf", PROJECTOR)
    own = OwnModels(tmp_path / "host")
    (tmp_path / "host").mkdir()
    own.add(own.check("tiny", str(model), str(proj), 4096), "Ada (ada)")
    m = EngineManager(tmp_path / "data", engine_dir=fake_engine(tmp_path / "engine"))
    m.set_local(own.engine_models())
    try:
        provider = BuiltinProvider(m, offline=True)
        assert provider.chat(model="tiny", system="s", user="hello").text == "echo: hello"
        assert provider.vision(model="tiny", prompt="what is this?", images=[b"\x89PNG"]).text == "I see a picture."
        args = json.loads((tmp_path / "mine" / "args-seen.json").read_text())
        assert args[args.index("-m") + 1] == str(model) and args[args.index("--mmproj") + 1] == str(proj)
        assert args[args.index("-c") + 1] == "4096"
        # removed from the list: its engine stops, and it cannot be asked any more
        m.set_local([])
        assert "tiny" not in m._servers
        with pytest.raises(ModelBlocked):
            provider.chat(model="tiny", system="s", user="hello")
        m.set_local(own.engine_models())
        proj.unlink()
        with pytest.raises(ModelBlocked, match="projector file for tiny is not at"):
            provider.chat(model="tiny", system="s", user="hello")
    finally:
        m.stop_all()


def test_admins_add_try_and_remove_model_files_and_the_record_says_who(tmp_path):
    class P:
        def chat(self, **kw):
            assert kw["model"] == "tiny"
            return type("R", (), {"text": "I am ready.", "model": "tiny"})()
    host = Host(tmp_path / "othello", factory=lambda name: P(), builtin_clavis=False)
    host.shell.serve(0)
    call = shell_caller(host)
    host.accounts.create("ada", "Ada", "long password", "admin")
    host.accounts.create("bo", "Bo", "long password", "editor")
    model = gguf(tmp_path / "files" / "Tiny-Q4.gguf", MODEL)

    def wait():
        for _ in range(100):
            out = call("/api/own-models")[1]
            if not out["job"].get("running"):
                return out
            time.sleep(0.1)
        raise AssertionError("the job did not finish")

    assert call("/api/account/signin", {"username": "bo", "password": "long password"})[0] == 200
    assert call("/api/own-models", {"name": "tiny", "path": str(model)})[0] == 403          # editors cannot add
    call("/api/account/signout", {})
    assert call("/api/account/signin", {"username": "ada", "password": "long password"})[0] == 200
    code, out = call("/api/own-models", {"name": "tiny", "path": str(model), "vision": True})
    assert code == 400 and "projector file" in out["error"]
    code, out = call("/api/files/choose", {})
    assert code == 400 and "Type the file's full path" in out["error"]      # no window in a test: the path is typed
    assert call("/api/own-models", {"name": "tiny", "path": str(model), "context": 8192})[0] == 200
    out = wait()
    assert out["job"]["result"] == {"added": "tiny"} and out["models"][0]["path"] == str(model)
    added = next(e for e in host.record.entries() if e["action"] == "own_model_added")
    assert added["who"] == "Ada (ada)" and added["details"]["sha256"] == out["models"][0]["sha256"]
    # it is in the lists: the model lists in Settings, and the models a writer may pick in Stage 3
    assert {"id": "builtin/tiny", "how": "your file on this computer"} in host.gateway.choices()
    assert any(k["id"] == "builtin/tiny" and k["own"] for k in call("/api/settings")[1]["known"])
    assert call("/api/own-models/try", {"name": "tiny"})[0] == 200
    out = wait()
    assert out["job"]["result"]["answer"] == "I am ready."
    assert next(e for e in host.record.entries() if e["action"] == "own_model_tried")["details"]["ok"] is True
    # while Settings uses it, it cannot be removed
    call("/api/settings", {"models": {"fact_sheet": {"follow": False, "provider": "builtin", "model": "tiny"}}})
    code, out = call("/api/own-models/remove", {"name": "tiny"})
    assert code == 400 and "write the fact sheet" in out["error"]
    call("/api/settings", {"models": {"fact_sheet": {"follow": True}}})
    assert call("/api/own-models/remove", {"name": "tiny"})[1]["models"] == []
    assert model.exists()                                                     # the file stays where it is
    assert host.record.verify()["ok"]


def test_stage1_uses_its_research_limits_from_settings(tmp_path):
    from v2.common.clients import ServiceError
    from v2.stage1.pipeline import Stage1
    from v2.stage1.store import Store

    class Limits:
        def settings(self):
            return {"extra_sources": 1, "found_per_query": 20, "overlap_hours": 12, "overlap_percent": 30}

        def chat(self, *a, **k):
            raise ServiceError("No model is set for this task: this step is done by hand.")
    asked = []

    class FakeClavis:
        def read(self, url):
            return {"url": url, "title": "T", "site": url.split("/")[2], "text": "Three people were killed. " * 30, "links": []}

        def news(self, q, start, end, sites, exclude, language, n):
            asked.append(n)
            return {"results": [{"source": "gdelt", "title": "Strike kills three", "url": f"https://w{i}.example/1", "site": f"w{i}.example"}
                                for i in range(3)]}
    sb = Sandbox(tmp_path / "stage1", [], stage="stage1")
    db = Store(sb.path("data", "s.sqlite3"))
    s1 = Stage1(sb, db, Record(sb.path("data", "r.jsonl")), FakeClavis(), Limits())
    for url, when in (("https://a.example/1", "2026-12-20T08:00:00Z"), ("https://b.example/1", "2026-12-21T09:00:00Z")):
        db.add_article(url=url, headline="Strike kills three in the harbour", domain=url.split("/")[2], outlet_name=None,
                       published_at=when, time_is="feed", language=None, source_id=None)
    db.add_article(url="https://c.example/9", headline="Cup final ends in a draw", domain="c.example", outlet_name=None,
                   published_at="2026-12-21T09:00:00Z", time_is="feed", language=None, source_id=None)   # words differ, so likeness counts
    assert s1.find_overlaps()["events"] == 0          # 25 hours apart: more than the 12 hours chosen in Settings
    assert s1.record.entries()[0]["details"]["hours"] == 12
    assert s1.find_overlaps(hours=72)["events"] == 1
    eid = db.one("SELECT id FROM events")["id"]
    out = s1.research(eid)
    assert asked and set(asked) == {20} and out["extra_found"] == 1
    limits = s1.record.entries()[0]["details"]["limits"]
    assert limits == {"extra_sources": 1, "found_per_query": 20, "from": "Settings"}


def test_stage3_follows_its_writing_limits_its_pick_setting_and_its_export_format(tmp_path):
    from v2.tests.test_stage3 import PickModels, _stage3
    words = " ".join(f"word{i}" for i in range(20)) + "."
    assert not [s for s in cite.writing_rules(words) if s["kind"] == "long sentence"]
    assert [s for s in cite.writing_rules(words, long_sentence=15) if s["kind"] == "long sentence"]
    quote = "“" + " ".join(["said"] * 12) + "”"
    assert not cite.citation_check(f"BBC News [1] reported {quote}.", [])["warnings"]
    assert "about 10 words at most" in cite.citation_check(f"BBC News [1] reported {quote}.", [], long_quote=10)["warnings"][0]["text"]

    class NoPicking(PickModels):
        def settings(self):
            return {"writers_pick": False, "long_sentence": 15, "export_format": "html"}
    s3 = _stage3(tmp_path)
    s3.models = NoPicking()
    s3.save_notes(4, "The shelters.", "typed")
    s3.add_source(4, s3.options(4)[0]["key"])
    s3.save_plan(4, "factsheet", None)
    with pytest.raises(ValueError, match="turned off picking"):
        s3.pick_model(4, "fact_sheet", "ollama/llama3.1:8b")
    s3.x("INSERT INTO model_picks (event_id, task, model, by, at) VALUES (4, 'fact_sheet', 'ollama/llama3.1:8b', 'x', 'now')")
    s3.fact_sheet(4)                                     # a pick from before: Settings' choice is used instead
    assert s3.models.calls == [("fact_sheet", None)]
    ws = s3.workspace(4)
    assert ws["settings"] == {"writers_pick": False, "long_sentence": 15, "long_quote": 25, "export_format": "html"}
    s3.check(4, "factsheet")
    assert s3.record.entries()[0]["details"]["limits"]["long_sentence"] == 15
