import json

import pytest

from othello import audit
from othello.ingest import ingest_records
from othello.models import ModelBlocked
from othello.processing.dedup import decide_near_duplicate, detect_near_duplicates, mark_duplicate, suggestions
from othello.processing.entities import add_entity, entities_for, entity_norm, remove_entity, run_entities
from othello.processing.translate import run_translation, set_translation
from othello.settings import deep_merge

from .fakes import FakeProvider, factory_for, headlines_in


def with_settings(profile: dict, changes: dict) -> dict:
    return {**profile, "settings": deep_merge(profile["settings"], changes)}


def add_items(db, rows, kind="article"):
    source = {"id": None, "kind": "rss", "name": "Test source"}
    records = [{"url": f"https://{r.get('domain', 'news.example')}/{i}-{abs(hash(r['headline'])) % 10000}",
                "headline": r["headline"], "language": r.get("language"),
                "published_at": r.get("published_at", "2026-11-27T08:00:00Z")} for i, r in enumerate(rows)]
    return ingest_records(db, source=source, records=records, run_id=None, kind=kind)["new_ids"]


def test_near_duplicates_auto_mode(db, admin, profile):
    ids = add_items(db, [
        {"headline": "Storm floods harbour district as river bursts banks", "domain": "a.example"},
        {"headline": "Storm floods harbour district as river bursts its banks", "domain": "b.example",
         "published_at": "2026-11-27T09:00:00Z"},
        {"headline": "Parliament passes budget after long debate", "domain": "c.example"},
        {"headline": "STORM FLOODS HARBOUR DISTRICT AS RIVER BURSTS BANKS!", "domain": "d.example",
         "published_at": "2026-11-27T10:00:00Z"},
    ])
    stats = detect_near_duplicates(db, profile=profile, user=admin)
    assert stats == {"checked": 4, "duplicates": 2, "suggested": 0, "unique": 2}
    rows = {r["id"]: dict(r) for r in db.execute("SELECT id, near_dup_status, duplicate_of FROM items")}
    assert rows[ids[1]]["duplicate_of"] == ids[0] and rows[ids[3]]["duplicate_of"] == ids[0]
    assert rows[ids[2]]["near_dup_status"] == "unique"
    methods = {r["item_id"]: r["method"] for r in db.execute("SELECT * FROM near_duplicates")}
    assert methods[ids[3]] == "fingerprint"
    # Running again with nothing new changes nothing.
    assert detect_near_duplicates(db, profile=profile)["checked"] == 0


def test_near_duplicates_manual_mode_needs_a_person(db, admin, profile):
    manual = with_settings(profile, {"modes": {"dedup": "manual"}})
    ids = add_items(db, [{"headline": "Storm floods harbour district as river bursts banks"},
                         {"headline": "Storm floods harbour district as river bursts its banks",
                          "published_at": "2026-11-27T09:00:00Z"}])
    stats = detect_near_duplicates(db, profile=manual, user=admin)
    assert stats["suggested"] == 1
    pending = suggestions(db)
    assert pending[0]["item_id"] == ids[1]
    decide_near_duplicate(db, item_id=ids[1], original_id=ids[0], confirm=False, user=admin)
    row = db.execute("SELECT near_dup_status, duplicate_of FROM items WHERE id = ?", (ids[1],)).fetchone()
    assert row["near_dup_status"] == "unique" and row["duplicate_of"] is None
    assert audit.query(db, stage="processing")[0]["action"] == "near_duplicate_rejected"
    mark_duplicate(db, item_id=ids[1], original_id=ids[0], user=admin)
    assert db.execute("SELECT duplicate_of FROM items WHERE id = ?", (ids[1],)).fetchone()[0] == ids[0]


def test_translation_auto_with_model(db, admin, profile):
    ids = add_items(db, [
        {"headline": "Tormenta inunda el barrio del puerto", "language": "es"},
        {"headline": "Storm floods the harbour", "language": "en"},
        {"headline": "Sturm überflutet den Hafen"},  # language unknown
    ])

    def reply(call):
        out = []
        for entry in headlines_in(call["user"]):
            if entry["text"].startswith("Tormenta"):
                out.append({"id": entry["id"], "source_language": "es", "translation": "Storm floods the port district"})
            else:
                out.append({"id": entry["id"], "source_language": "de", "translation": "Storm floods the harbour"})
        return json.dumps({"items": out})

    fake = FakeProvider(reply)
    stats = run_translation(db, profile=profile, user=admin, factory=factory_for(fake))
    assert stats["not_needed"] == 1 and stats["translated"] == 2 and stats["failed"] == 0
    rows = {r["id"]: dict(r) for r in db.execute("SELECT * FROM items")}
    assert rows[ids[0]]["headline_translated"] == "Storm floods the port district"
    assert rows[ids[0]]["headline"] == "Tormenta inunda el barrio del puerto"  # original kept
    assert rows[ids[2]]["language"] == "de"  # detected by the model
    assert rows[ids[0]]["translation_method"] == "model:builtin/fake-model"
    call = db.execute("SELECT * FROM model_calls").fetchone()
    assert call["task"] == "translate" and "Tormenta" in call["prompt_text"] and call["cost_usd"] == 0.0
    assert fake.calls[0]["effort"] == "low" and fake.calls[0]["json_schema"] is not None


def test_translation_manual_and_off(db, admin, profile):
    ids = add_items(db, [{"headline": "Tormenta inunda el puerto", "language": "es"}])
    manual = with_settings(profile, {"modes": {"translation": "manual"}})
    stats = run_translation(db, profile=manual, user=admin)
    assert stats["waiting_for_person"] == 1
    set_translation(db, item_id=ids[0], text="Storm floods the port", user=admin)
    row = db.execute("SELECT * FROM items WHERE id = ?", (ids[0],)).fetchone()
    assert row["translation_status"] == "done" and row["translation_method"] == "manual"
    add_items(db, [{"headline": "Otra noticia aquí", "language": "es"}])
    off = with_settings(profile, {"modes": {"translation": "off"}})
    assert run_translation(db, profile=off, user=admin)["skipped"] == 1


def test_translation_bad_reply_marks_failed(db, admin, profile):
    add_items(db, [{"headline": "Tormenta", "language": "es"}])
    stats = run_translation(db, profile=profile, user=admin, factory=factory_for(FakeProvider(lambda c: "not json")))
    assert stats["failed"] == 1 and stats["errors"]


def test_translation_stops_when_blocked(db, admin, profile):
    add_items(db, [{"headline": f"Noticia número {i}", "language": "es"} for i in range(15)])
    fake = FakeProvider(lambda c: ModelBlocked("Offline mode is on"))
    stats = run_translation(db, profile=profile, user=admin, factory=factory_for(fake))
    assert len(fake.calls) == 1 and "Offline" in stats["errors"][0]
    assert db.execute("SELECT COUNT(*) FROM items WHERE translation_status = 'pending'").fetchone()[0] == 15


def test_entities_manual_add_and_remove(db, admin, profile):
    ids = add_items(db, [{"headline": "Mayor of Portsmouth orders evacuation"}])
    stats = run_entities(db, profile=profile, user=admin)  # default preset: manual (answer A5)
    assert stats["waiting_for_person"] == 1
    ent = add_entity(db, item_id=ids[0], name="Portsmouth", etype="place", user=admin)
    assert entities_for(db, ids)[ids[0]][0]["name"] == "Portsmouth"
    remove_entity(db, item_id=ids[0], entity_id=ent["id"], user=admin)
    assert entities_for(db, ids)[ids[0]] == []
    assert [r["action"] for r in audit.query(db, stage="entities")] == ["entity_removed", "entity_added"]


def test_entities_auto_drops_names_not_in_headline(db, admin, profile):
    ids = add_items(db, [{"headline": "Mayor Jane Smith orders evacuation of Portsmouth"}])
    auto = with_settings(profile, {"modes": {"entities": "auto"}})

    def reply(call):
        return json.dumps({"items": [{"id": 1, "entities": [
            {"name": "Jane Smith", "type": "person"}, {"name": "Portsmouth", "type": "place"},
            {"name": "Invented Org", "type": "org"}]}]})

    stats = run_entities(db, profile=auto, user=admin, factory=factory_for(FakeProvider(reply)))
    names = sorted(e["name"] for e in entities_for(db, ids)[ids[0]])
    assert names == ["Jane Smith", "Portsmouth"] and stats["tagged"] == 1


def test_entity_norm():
    assert entity_norm("The White House") == "white house"
    assert entity_norm("  Jane   SMITH ") == "jane smith"
