import pytest
from fastapi.testclient import TestClient

from othello.config import Config
from othello.jobs import run_pending
from othello.web.app import create_app

from .fakes import FakeProvider, factory_for

DRAFT = "Storm hits harbour\nThe storm flooded Portsmouth harbour [1]. Residents left their homes [2]."
CSV = ("url,headline,published_at,outlet,language\n"
       "https://a.example/1,Storm floods Portsmouth harbour as river bursts banks,2026-11-27T08:00:00Z,A News,en\n"
       "https://b.example/2,Portsmouth harbour flooded after heavy storm,2026-11-27T09:00:00Z,B Daily,en\n"
       "https://c.example/3,Parliament passes budget after marathon debate,2026-11-27T08:30:00Z,C Post,en\n")


@pytest.fixture
def env(tmp_path, monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    fake = FakeProvider(lambda call: DRAFT, vocabulary=["storm", "flood", "budget", "parliament"])
    app = create_app(Config(data_dir=tmp_path / "data"), start_worker=False, factory=factory_for(fake))
    client = TestClient(app)
    return client, app, fake


def sign_up(client) -> dict:
    assert client.get("/api/status").json()["setup_needed"] is True
    r = client.post("/api/setup", json={"username": "ada", "display_name": "Ada", "password": "longpassword"})
    assert r.status_code == 200, r.text
    me = client.get("/api/me").json()
    return {"X-CSRF-Token": me["csrf"]}


def test_sign_in_and_security_checks(env):
    client, app, _ = env
    assert client.get("/api/me").status_code == 401
    headers = sign_up(client)
    assert client.post("/api/setup", json={"username": "eve", "password": "longpassword"}).status_code == 403
    me = client.get("/api/me").json()
    assert me["user"]["role"] == "admin" and "password_hash" not in me["user"]
    assert me["profile"]["preset_key"] == "assisted_local"
    # Changing requests need the session's security token.
    assert client.post("/api/sources", json={"kind": "rss", "name": "x", "url": "https://x.example/rss"}).status_code == 403
    assert client.post("/api/sources", json={"kind": "rss", "name": "x", "url": "https://x.example/rss"},
                       headers=headers).status_code == 200
    # Requests naming another host are refused (DNS rebinding protection).
    assert client.get("/api/status", headers={"host": "evil.example"}).status_code == 400
    page = client.get("/")
    assert page.status_code == 200 and "default-src 'self'" in page.headers["content-security-policy"]
    assert page.headers["referrer-policy"] == "no-referrer"
    client.post("/api/logout", headers=headers)
    assert client.get("/api/me").status_code == 401
    assert client.post("/api/login", json={"username": "ada", "password": "wrong-password"}).status_code == 403
    assert client.post("/api/login", json={"username": "ada", "password": "longpassword"}).status_code == 200


def test_editors_cannot_change_admin_settings(env):
    client, app, _ = env
    headers = sign_up(client)
    r = client.post("/api/users", json={"username": "bob", "display_name": "Bob", "password": "longpassword",
                                        "role": "editor"}, headers=headers)
    assert r.status_code == 200
    client.post("/api/logout", headers=headers)
    client.post("/api/login", json={"username": "bob", "password": "longpassword"})
    bob = {"X-CSRF-Token": client.get("/api/me").json()["csrf"]}
    assert client.put("/api/settings/offline_mode", json={"value": True}, headers=bob).status_code == 403
    assert client.put("/api/keys/anthropic", json={"key": "sk-ant-0000000000"}, headers=bob).status_code == 403
    assert "keys" not in client.get("/api/settings").json()


def test_api_keys_are_never_sent_back(env):
    client, app, _ = env
    headers = sign_up(client)
    r = client.put("/api/keys/anthropic", json={"key": "sk-ant-secret-value-9876"}, headers=headers)
    assert r.json()["hint"] == "…9876"
    settings = client.get("/api/settings").text
    assert "sk-ant-secret" not in settings and "…9876" in settings
    assert "sk-ant-secret" not in client.get("/api/audit").text


def test_pipeline_pauses_at_checkpoints_and_continues(env):
    client, app, fake = env
    headers = sign_up(client)
    assert client.post("/api/import/article", json={"csv": CSV}, headers=headers).json()["new"] == 3
    job = client.post("/api/jobs", json={"kind": "pipeline"}, headers=headers).json()
    assert client.post("/api/jobs", json={"kind": "pipeline"}, headers=headers).status_code == 400  # one at a time
    run_pending(app.state.database, factory=app.state.factory)
    job = client.get(f"/api/jobs/{job['id']}").json()
    # The recommended preset tags entities by hand and pauses for that (answer A5).
    assert job["status"] == "waiting_review" and job["progress"]["paused_after"] == "entities"
    assert job["progress"]["stages"]["translation"]["status"] == "done"
    items = client.get("/api/items", params={"view": "needs_entities"}).json()
    assert items["total"] == 3
    first = items["items"][-1]
    client.post(f"/api/items/{first['id']}/entities", json={"name": "Portsmouth", "type": "place"}, headers=headers)
    client.post(f"/api/jobs/{job['id']}/continue", headers=headers)
    run_pending(app.state.database, factory=app.state.factory)
    job = client.get(f"/api/jobs/{job['id']}").json()
    assert job["status"] == "waiting_review" and job["progress"]["paused_after"] == "clustering"
    events = client.get("/api/events").json()
    assert len(events) == 2 and sum(e["candidate_articles"] for e in events) == 3
    client.post(f"/api/jobs/{job['id']}/continue", headers=headers)
    run_pending(app.state.database, factory=app.state.factory)
    job = client.get(f"/api/jobs/{job['id']}").json()
    assert job["status"] == "done" and "check" in job["message"]
    overview = client.get("/api/pipeline").json()
    assert [s["key"] for s in overview["stages"]][:2] == ["collection", "reading"]
    modes = {s["key"]: s["mode"] for s in overview["stages"]}
    assert modes["entities"] == "manual" and modes["reading"] == "auto"


def test_story_workflow_through_the_api(env):
    client, app, fake = env
    headers = sign_up(client)
    client.post("/api/import/article", json={"csv": CSV}, headers=headers)
    ids = [i["id"] for i in client.get("/api/items").json()["items"] if "Portsmouth" in i["headline"]]
    event = client.post("/api/events", json={"item_ids": ids, "title": "Harbour flood"}, headers=headers).json()
    story = client.post("/api/stories", json={"event_id": event["id"]}, headers=headers).json()
    assert len(story["available"]) == 2
    for item in story["available"]:
        story = client.post(f"/api/stories/{story['id']}/citations", json={"item_id": item["id"]}, headers=headers).json()
    assert [c["label"] for c in story["citations"]] == ["two_plus_independent"] * 2
    client.patch(f"/api/stories/{story['id']}", json={"angle_notes": "Residents first.", "angle_input": "dictated"},
                 headers=headers)
    job = client.post("/api/jobs", json={"kind": "draft", "story_id": story["id"]}, headers=headers).json()
    run_pending(app.state.database, factory=app.state.factory)
    assert client.get(f"/api/jobs/{job['id']}").json()["status"] == "done"
    story = client.get(f"/api/stories/{story['id']}").json()
    assert story["current"]["method"] == "ai" and story["status"] == "needs_check"
    check = client.post(f"/api/stories/{story['id']}/check", json={}, headers=headers).json()
    assert check["ok"] and check["used"] == [1, 2]
    story = client.post(f"/api/stories/{story['id']}/mark-checked", headers=headers).json()
    assert story["status"] == "checked"
    export = client.get(f"/api/stories/{story['id']}/export", params={"format": "md"})
    assert export.status_code == 200 and "attachment" in export.headers["content-disposition"]
    assert "Draft, checked by ada" in export.text
    edited = client.post(f"/api/stories/{story['id']}/versions", json={"body": DRAFT + " More soon [1]."},
                         headers=headers).json()
    assert edited["status"] == "needs_check" and len(edited["versions"]) == 2
    diff = client.get(f"/api/stories/{story['id']}/compare", params={"a": 1, "b": 2}).json()
    assert any(p["op"] == "added" for p in diff["parts"])
    assert client.get("/api/audit/verify").json()["ok"] is True
    calls = client.get("/api/model-calls").json()
    assert calls[0]["task"] == "draft" and calls[0]["cost_usd"] == 0.0


def test_backups_and_profiles(env, tmp_path):
    client, app, _ = env
    headers = sign_up(client)
    backup = client.post("/api/backups", headers=headers).json()
    assert (tmp_path / "data" / "backups" / backup["file_name"]).exists()
    presets = client.get("/api/profiles").json()
    manual = [p for p in presets if p["preset_key"] == "manual"][0]
    mine = client.post("/api/profiles", json={"name": "My manual", "base_profile_id": manual["id"]},
                       headers=headers).json()
    settings = mine["settings"]
    settings["working_language"] = "es"
    updated = client.put(f"/api/profiles/{mine['id']}", json={"settings": settings}, headers=headers).json()
    assert updated["settings"]["working_language"] == "es"
    assert client.put(f"/api/profiles/{manual['id']}", json={"settings": settings}, headers=headers).status_code == 403
    client.post(f"/api/profiles/{mine['id']}/activate", headers=headers)
    assert client.get("/api/me").json()["profile"]["id"] == mine["id"]
    bad = dict(settings, modes={**settings["modes"], "drafting": "robot"})
    assert client.put(f"/api/profiles/{mine['id']}", json={"settings": bad}, headers=headers).status_code == 400
