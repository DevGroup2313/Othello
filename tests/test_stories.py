import sqlite3

import pytest

from othello import audit
from othello.backup import backup_due, backup_now, list_backups, restore
from othello.events import create_event
from othello.models import keys
from othello.stories import (add_citation, citation_check, compare_versions, create_story, export_story,
                             generate_draft, get_story, mark_checked, remove_citation, restore_version, save_version,
                             update_citation, update_story)
from othello.users import (admin_update_user, authenticate, create_session, create_user, hash_password,
                           session_user, verify_password)

from .fakes import FakeProvider, factory_for
from .test_events_social import ARTICLES, add_posts, load_articles
from .test_processing import with_settings

DRAFT = ("Harbour floods after storm\n"
         "The storm flooded Portsmouth harbour on Friday morning [1]. Officials ordered an evacuation of "
         "nearby streets [3]. A resident posted a video of the rising water [4].")


def make_story(db, admin, profile):
    ids = load_articles(db, admin, ARTICLES[:3])
    posts = add_posts(db, admin, [{"platform": "tiktok", "post_url": "https://www.tiktok.com/@resident/video/1",
                                   "handle": "resident", "caption": "Water rising in Portsmouth harbour",
                                   "posted_at": "2026-11-27T08:40:00Z", "public_figure": "no"}])
    event = create_event(db, user=admin, item_ids=ids)
    from othello.social_rank import attach_post
    attach_post(db, user=admin, event_id=event["id"], item_id=posts[0])
    story = create_story(db, user=admin, event_id=event["id"], profile=profile)
    for item_id in ids + posts:
        add_citation(db, user=admin, story_id=story["id"], item_id=item_id)
    return get_story(db, story["id"], admin), ids, posts


def test_citations_get_suggested_labels(db, admin, profile):
    story, ids, posts = make_story(db, admin, profile)
    labels = {c["item_id"]: c["label"] for c in story["citations"]}
    assert labels[ids[0]] == "two_plus_independent"  # three outlets, no shared owner
    assert labels[posts[0]] == "social_unconfirmed"
    assert [c["number"] for c in story["citations"]] == [1, 2, 3, 4]
    private = [c for c in story["citations"] if c["private_person"]]
    assert len(private) == 1  # M6: flagged
    with pytest.raises(ValueError):  # an article from another event cannot be cited
        other = load_articles(db, admin, [("Unrelated story", "z.example", "2026-11-27T10:00:00Z", [])])
        add_citation(db, user=admin, story_id=story["id"], item_id=other[0])


def test_citation_check_rules():
    cites = [
        {"number": 1, "label": "two_plus_independent", "headline": "Storm floods harbour, 300 homes hit", "kind": "article"},
        {"number": 2, "label": "social_unconfirmed", "headline": "Water rising", "caption": "Water rising fast",
         "kind": "social", "account_is_public": 0, "account_handle": "@resident"},
        {"number": 3, "label": "single_source", "headline": "Mayor quits", "kind": "article", "status": "removed"},
    ]
    body = ("Storm hits the coast\n"
            "About 300 homes were hit by the flood [1]. "
            "The water reached 5 metres [1]. "
            "Water is rising fast near the quay [2]. "
            "The mayor resigned yesterday [3]. "
            "Officials said nothing more about the situation. "
            "@resident filmed it [2].")
    result = citation_check(body, cites)
    kinds = [w["type"] for w in result["warnings"]]
    assert not result["ok"] and result["errors"][0]["type"] == "unknown_citation"  # [3] was removed
    assert "unsupported_number" in kinds  # 5 is not in any source; 300 is
    assert sum(1 for w in result["warnings"] if w["type"] == "unsupported_number") == 1
    assert "uncited_sentence" in kinds
    assert "unconfirmed_as_fact" in kinds
    assert "private_person" in kinds and "private_handle" in kinds
    assert result["used"] == [1, 2, 3]


def test_citation_check_accepts_marker_forms_and_heading():
    cites = [{"number": n, "label": "two_plus_independent", "headline": "Storm", "kind": "article"} for n in (1, 2, 3)]
    result = citation_check("A headline without punctuation\nStorm news [1, 2]. More storm [1-3].\n[2]", cites)
    assert result["ok"] and not [w for w in result["warnings"] if w["type"] == "uncited_sentence"]
    assert result["used"] == [1, 2, 3]


def test_ai_draft_versions_check_and_export(db, admin, profile):
    story, ids, posts = make_story(db, admin, profile)
    update_story(db, user=admin, story_id=story["id"], angle_notes="Focus on the residents who had to leave.",
                 angle_input="dictated")
    fake = FakeProvider(lambda call: DRAFT)
    version = generate_draft(db, user=admin, story_id=story["id"], profile=profile, factory=factory_for(fake))
    assert version["version_no"] == 1 and version["method"] == "ai"
    prompt = fake.calls[0]["user"]
    assert "[1] Headline: Storm floods Portsmouth harbour" in prompt and "residents who had to leave" in prompt
    assert "account type: private individual" in prompt and fake.calls[0]["effort"] == "high"
    current = get_story(db, story["id"], admin)
    assert current["status"] == "needs_check"
    # The model's draft cites [1], [3] and [4]; [2] is unused, which is information only.
    checked = mark_checked(db, user=admin, story_id=story["id"])
    assert checked["status"] == "checked" and checked["checked_by_name"] == "ada"
    edited = save_version(db, user=admin, story_id=story["id"], body=DRAFT.replace("Friday", "Friday, officials said,"))
    assert edited["method"] == "ai_edited" and get_story(db, story["id"], admin)["status"] == "needs_check"
    diff = compare_versions(db, user=admin, story_id=story["id"], a=1, b=2)
    assert any(p["op"] == "added" and "officials" in p["text"] for p in diff["parts"])
    restored = restore_version(db, user=admin, story_id=story["id"], version_id=version["id"])
    assert restored["version_no"] == 3 and restored["note"] == "Restored from version 1"
    name, media, content = export_story(db, user=admin, story_id=story["id"], fmt="md")
    assert name.endswith("-draft.md") and "Draft, not yet checked by a person." in content
    assert "Written with the help of an AI model (builtin/fake-model)" in content and "## Sources" in content
    assert "social claim unconfirmed" in content
    actions = [r["action"] for r in audit.query(db, stage="drafting")]
    assert {"draft_generated", "draft_saved", "draft_restored", "draft_exported", "story_updated"} <= set(actions)
    generated = [r for r in audit.query(db, stage="drafting") if r["action"] == "draft_generated"][0]
    assert generated["details"]["model"] == "fake-model" and len(generated["details"]["prompt_sha256"]) == 64


def test_mark_checked_refuses_errors_and_manual_profile_cannot_use_ai(db, admin, profile):
    story, ids, posts = make_story(db, admin, profile)
    save_version(db, user=admin, story_id=story["id"], body="Storm floods the harbour [9].")
    with pytest.raises(ValueError, match="citation errors"):
        mark_checked(db, user=admin, story_id=story["id"])
    manual = with_settings(profile, {"modes": {"drafting": "manual"}})
    with pytest.raises(ValueError, match="by hand"):
        generate_draft(db, user=admin, story_id=story["id"], profile=manual)
    remove_citation(db, user=admin, story_id=story["id"],
                    citation_id=get_story(db, story["id"], admin)["citations"][0]["id"])
    update_citation(db, user=admin, story_id=story["id"], citation_id=get_story(db, story["id"], admin)["citations"][1]["id"],
                    label="conflicting", note="Outlets disagree on the cause")
    labels = [c["label"] for c in get_story(db, story["id"], admin)["citations"]]
    assert labels[1] == "conflicting"


def test_other_users_cannot_open_a_story(db, admin, profile):
    story, *_ = make_story(db, admin, profile)
    editor = create_user(db, username="bob", display_name="Bob", password="longpassword", role="editor")
    with pytest.raises(PermissionError):
        get_story(db, story["id"], editor)


def test_passwords_and_sessions(db):
    stored = hash_password("correct horse")
    assert verify_password("correct horse", stored) and not verify_password("wrong", stored)
    user = create_user(db, username="carol", display_name="Carol", password="longpassword", role="admin")
    assert authenticate(db, "carol", "longpassword")["id"] == user["id"]
    assert authenticate(db, "carol", "nope") is None
    token, csrf = create_session(db, user["id"])
    assert session_user(db, token)[1] == csrf and session_user(db, "forged") is None
    with pytest.raises(ValueError, match="at least one active admin"):
        admin_update_user(db, actor=user, user_id=user["id"], role="editor")
    with pytest.raises(ValueError):
        create_user(db, username="x", display_name="", password="short", role="editor")
    assert [r["action"] for r in audit.query(db, stage="auth")][:2] == ["sign_in_failed", "sign_in"]


def test_api_keys_are_encrypted(db, admin, tmp_path, monkeypatch):
    for name in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "GOOGLE_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    keys.configure(tmp_path / "data")
    status = keys.set_api_key(db, "anthropic", "sk-ant-test-1234567890abcd", admin)
    assert status == {"configured": True, "source": "settings", "hint": "…abcd", "variables": ["ANTHROPIC_API_KEY"],
                      "updated_at": status["updated_at"]}
    raw = db.execute("SELECT ciphertext FROM api_keys").fetchone()[0]
    assert b"sk-ant-test" not in raw
    assert keys.get_api_key("anthropic", db) == "sk-ant-test-1234567890abcd"
    assert (tmp_path / "data" / "secret.key").exists()
    details = audit.query(db, stage="settings")[0]["details"]
    assert details == {"ends_with": "abcd"}  # the key itself is never written to the record
    keys.configure(tmp_path / "other")  # a different key file cannot read it
    assert keys.get_api_key("anthropic", db) is None and keys.key_status(db)["anthropic"]["source"] == "unreadable"
    monkeypatch.setenv("OPENAI_API_KEY", "sk-env-key-000000")
    assert keys.get_api_key("openai", db) == "sk-env-key-000000"
    with pytest.raises(ValueError):
        keys.set_api_key(db, "anthropic", "short", admin)


def test_backups_and_restore(db, admin, database, tmp_path):
    backup_dir = tmp_path / "backups"
    assert backup_due(db)
    row = backup_now(db, backup_dir, trigger="schedule", user=None)
    assert (backup_dir / row["file_name"]).exists() and not backup_due(db)
    manual = backup_now(db, backup_dir, trigger="manual", user=admin)
    assert len(list_backups(db, backup_dir)) == 2
    db.execute("INSERT INTO users (username, display_name, password_hash, created_at) VALUES ('late', 'L', 'x', 'now')")
    db.close()
    kept = restore(__import__("pathlib").Path(database.path), backup_dir / manual["file_name"])
    assert kept.exists()
    conn = sqlite3.connect(database.path)
    assert conn.execute("SELECT COUNT(*) FROM users WHERE username = 'late'").fetchone()[0] == 0
    conn.close()
