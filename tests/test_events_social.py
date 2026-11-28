import pytest

from othello import audit
from othello.clustering import run_clustering
from othello.events import (accept_all_candidates, add_items, create_event, decide_item, get_event, list_events,
                            merge_events, split_event, update_event)
from othello.independence import source_groups, suggest_label
from othello.ingest import ingest_records
from othello.items import list_items, update_item
from othello.models import ModelError
from othello.processing.dedup import detect_near_duplicates
from othello.processing.entities import add_entity
from othello.settings import create_profile, default_profile
from othello.social_rank import attach_post, decide_post, run_social_ranking
from othello.tuning import apply_threshold, create_set, evaluate, get_set, pairwise_scores, set_label

from .fakes import FakeProvider, factory_for
from .test_processing import with_settings

ARTICLES = [
    # (headline, domain, time, entities)
    ("Storm floods Portsmouth harbour as river bursts banks", "a.example", "2026-11-27T08:00:00Z", ["Portsmouth"]),
    ("Portsmouth harbour flooded after heavy storm", "b.example", "2026-11-27T09:00:00Z", ["Portsmouth"]),
    ("Evacuation ordered in Portsmouth as storm floods streets", "c.example", "2026-11-27T10:00:00Z", ["Portsmouth"]),
    ("Parliament passes budget after marathon debate", "a.example", "2026-11-27T08:30:00Z", ["Parliament"]),
    ("Budget approved by parliament in late-night vote", "d.example", "2026-11-27T11:00:00Z", ["Parliament"]),
    ("Local bakery wins national bread award", "e.example", "2026-11-27T12:00:00Z", []),
]


def load_articles(db, admin, rows=ARTICLES):
    ids = []
    for headline, domain, when, ents in rows:
        source = {"id": None, "kind": "rss", "name": domain}
        new = ingest_records(db, source=source, run_id=None,
                             records=[{"url": f"https://{domain}/{abs(hash(headline)) % 10**8}", "headline": headline,
                                       "published_at": when, "language": "en"}])["new_ids"]
        for name in ents:
            add_entity(db, item_id=new[0], name=name, etype="place" if name == "Portsmouth" else "org", user=admin)
        ids.extend(new)
    return ids


def tfidf_profile(profile, **thresholds):
    return with_settings(profile, {"models": {"embed": {"provider": "none", "model": ""}},
                                   "thresholds": {"cluster_tfidf_threshold": 0.25, **thresholds}})


def event_of(db, item_id):
    row = db.execute("SELECT event_id FROM event_items WHERE item_id = ? AND status != 'rejected'", (item_id,)).fetchone()
    return row[0] if row else None


def test_clustering_groups_same_event_with_word_similarity(db, admin, profile):
    ids = load_articles(db, admin)
    stats = run_clustering(db, profile=tfidf_profile(profile), user=admin)
    assert stats["new_events"] == 3 and stats["joined_events"] == 3
    assert event_of(db, ids[0]) == event_of(db, ids[1]) == event_of(db, ids[2])
    assert event_of(db, ids[3]) == event_of(db, ids[4]) != event_of(db, ids[0])
    assert event_of(db, ids[5]) not in (event_of(db, ids[0]), event_of(db, ids[3]))
    statuses = {r[0] for r in db.execute("SELECT status FROM event_items")}
    assert statuses == {"candidate"}  # assisted preset: a person reviews matches
    assert stats["similarity"] == "TF-IDF word similarity"
    assert audit.query(db, stage="clustering")[0]["action"] == "clustering_run"
    # Nothing left to group on a second run.
    assert run_clustering(db, profile=tfidf_profile(profile), user=admin)["articles"] == 0


def test_clustering_with_embeddings_and_fallback(db, admin, profile):
    ids = load_articles(db, admin)
    fake = FakeProvider(vocabulary=["storm", "flood", "budget", "parliament", "bakery"])
    prof = with_settings(profile, {"thresholds": {"cluster_embed_threshold": 0.5}})
    stats = run_clustering(db, profile=prof, user=admin, factory=factory_for(fake))
    assert stats["similarity"].startswith("embeddings")
    assert event_of(db, ids[0]) == event_of(db, ids[1]) and event_of(db, ids[3]) == event_of(db, ids[4])
    assert db.execute("SELECT COUNT(*) FROM embeddings").fetchone()[0] == len(ids)
    # A broken embedding model falls back to word similarity and says so.
    more = load_articles(db, admin, [("Portsmouth harbour storm damage counted", "f.example", "2026-11-27T13:00:00Z",
                                      ["Portsmouth"])])
    broken = FakeProvider()
    broken.embed = lambda **kw: (_ for _ in ()).throw(ModelError("Ollama is not running"))
    stats = run_clustering(db, profile=tfidf_profile(prof), user=admin)
    assert event_of(db, more[0]) == event_of(db, ids[0])
    prof_broken = with_settings(prof, {})
    load_articles(db, admin, [("Bread award ceremony for bakery", "g.example", "2026-11-27T14:00:00Z", [])])
    stats = run_clustering(db, profile=prof_broken, user=admin, factory=factory_for(broken))
    assert "Word similarity was used instead" in stats["errors"][0]


def test_copies_follow_original_and_rejections_stick(db, admin, profile):
    ids = load_articles(db, admin, ARTICLES[:2] + [
        ("Storm floods Portsmouth harbour as river bursts its banks", "wire.example", "2026-11-27T08:05:00Z", [])])
    detect_near_duplicates(db, profile=profile, user=admin)
    run_clustering(db, profile=tfidf_profile(profile), user=admin)
    method = db.execute("SELECT method FROM event_items WHERE item_id = ?", (ids[2],)).fetchone()[0]
    assert method.startswith("copy") and event_of(db, ids[2]) == event_of(db, ids[0])
    event_id = event_of(db, ids[1])
    decide_item(db, user=admin, event_id=event_id, item_id=ids[1], accept=False)
    run_clustering(db, profile=tfidf_profile(profile), user=admin)
    assert event_of(db, ids[1]) != event_id  # it was not put back into the event it was rejected from


def test_manual_mode_leaves_grouping_to_a_person(db, admin, profile):
    ids = load_articles(db, admin)
    manual = with_settings(profile, {"modes": {"clustering": "manual"}})
    stats = run_clustering(db, profile=manual, user=admin)
    assert stats["waiting_for_person"] == 6 and db.execute("SELECT COUNT(*) FROM events").fetchone()[0] == 0
    event = create_event(db, user=admin, item_ids=ids[:2], title="Portsmouth storm")
    assert event["title"] == "Portsmouth storm" and {a["match_status"] for a in event["articles"]} == {"accepted"}
    second = create_event(db, user=admin, item_ids=[ids[2]])
    add_items(db, user=admin, event_id=event["id"], item_ids=[ids[2]])  # moves it out of the second event
    assert event_of(db, ids[2]) == event["id"]
    assert get_event(db, second["id"])["articles"] == []


def test_merge_split_and_update(db, admin, profile):
    ids = load_articles(db, admin)
    a = create_event(db, user=admin, item_ids=ids[:2])
    b = create_event(db, user=admin, item_ids=[ids[2]])
    db.execute("INSERT INTO stories (event_id, owner_user_id, title, created_at, updated_at)"
               " VALUES (?, ?, 'draft', '2026-11-27T00:00:00Z', '2026-11-27T00:00:00Z')", (b["id"], admin["id"]))
    merged = merge_events(db, user=admin, target_id=a["id"], source_id=b["id"])
    assert len(merged["articles"]) == 3 and len(merged["stories"]) == 1
    assert get_event(db, b["id"])["status"] == "merged"
    new = split_event(db, user=admin, event_id=a["id"], item_ids=[ids[2]], title="Evacuation")
    assert [x["id"] for x in new["articles"]] == [ids[2]] and len(get_event(db, a["id"])["articles"]) == 2
    with pytest.raises(ValueError):
        split_event(db, user=admin, event_id=a["id"], item_ids=ids[:2])
    updated = update_event(db, user=admin, event_id=a["id"], title="Harbour flood", topic="Weather",
                           review_status="reviewed")
    assert updated["title"] == "Harbour flood" and updated["topic"] == "Weather"
    actions = [r["action"] for r in audit.query(db, stage="review")]
    assert actions[:3] == ["event_updated", "event_split", "events_merged"]
    listed = list_events(db)
    assert {e["id"] for e in listed} >= {a["id"], new["id"]}


def test_independence_counts_owners_and_copies_once(db, admin, profile):
    ids = load_articles(db, admin, [
        ("Storm floods Portsmouth harbour", "a.example", "2026-11-27T08:00:00Z", []),
        ("Storm floods Portsmouth harbour today", "a-sister.example", "2026-11-27T08:10:00Z", []),
        ("Harbour flooding in Portsmouth", "b.example", "2026-11-27T09:00:00Z", []),
    ])
    db.execute("UPDATE outlets SET owner_group = 'Coast Media' WHERE domain IN ('a.example', 'a-sister.example')")
    event = create_event(db, user=admin, item_ids=ids)
    groups = source_groups(db, event["id"])
    assert groups["count"] == 2 and groups["groups"][0]["label"] == "Coast Media"
    assert suggest_label(db, event["id"], "article")[0] == "two_plus_independent"
    db.execute("UPDATE items SET duplicate_of = ? WHERE id = ?", (ids[0], ids[2]))  # b.example is a wire copy
    assert source_groups(db, event["id"])["count"] == 1
    assert suggest_label(db, event["id"], "article")[0] == "single_source"
    assert suggest_label(db, event["id"], "social")[0] == "social_unconfirmed"


def add_posts(db, admin, posts):
    from othello.collect import import_items
    result = import_items(db, kind="social", user=admin, rows=posts)
    return result["new_ids"]


def test_social_ranking_uses_caption_and_transcript(db, admin, profile):
    ids = load_articles(db, admin)
    run_clustering(db, profile=tfidf_profile(profile), user=admin)
    posts = add_posts(db, admin, [
        {"platform": "tiktok", "post_url": "https://www.tiktok.com/@a/video/1", "caption": "Water rising fast in Portsmouth harbour",
         "posted_at": "2026-11-27T08:40:00Z", "public_figure": "no"},
        {"platform": "x", "post_url": "https://x.com/b/status/2", "caption": "Parliament finally passed the budget tonight",
         "posted_at": "2026-11-27T11:30:00Z"},
        {"platform": "x", "post_url": "https://x.com/c/status/3", "caption": "My cat is very cute",
         "posted_at": "2026-11-27T09:00:00Z"},
        {"platform": "tiktok", "post_url": "https://www.tiktok.com/@d/video/4", "caption": "Look at this",
         "transcript": "the river burst its banks near the harbour in Portsmouth", "posted_at": "2026-11-27T09:30:00Z"},
    ])
    stats = run_social_ranking(db, profile=profile, user=admin)
    storm, budget = event_of(db, ids[0]), event_of(db, ids[3])
    storm_posts = {r[0] for r in db.execute("SELECT item_id FROM social_candidates WHERE event_id = ?", (storm,))}
    budget_posts = {r[0] for r in db.execute("SELECT item_id FROM social_candidates WHERE event_id = ?", (budget,))}
    assert storm_posts == {posts[0], posts[3]}  # the transcript-only match counts (answer M5)
    assert budget_posts == {posts[1]}
    assert stats["new_candidates"] == 3
    decide_post(db, user=admin, event_id=storm, item_id=posts[0], accept=False)
    run_social_ranking(db, profile=profile, user=admin)  # a second run keeps the person's decision
    status = db.execute("SELECT status FROM social_candidates WHERE event_id = ? AND item_id = ?",
                        (storm, posts[0])).fetchone()[0]
    assert status == "rejected"
    attach_post(db, user=admin, event_id=budget, item_id=posts[2])
    event = get_event(db, budget)
    assert {p["id"] for p in event["social"] if p["match_status"] == "accepted"} == {posts[2]}
    with pytest.raises(ValueError):
        attach_post(db, user=admin, event_id=budget, item_id=ids[0])


def test_private_account_flag(db, admin, profile):
    posts = add_posts(db, admin, [{"platform": "x", "post_url": "https://x.com/b/status/9", "caption": "Flooding here",
                                   "posted_at": "2026-11-27T08:00:00Z"}])
    assert list_items(db, view="private_accounts")["total"] == 0
    update_item(db, user=admin, item_id=posts[0], changes={"account_is_public": False, "transcript": "water everywhere"})
    assert list_items(db, view="private_accounts")["total"] == 1
    assert audit.query(db, stage="processing")[0]["action"] == "item_corrected"


def test_pairwise_scores():
    gold = {1: "a", 2: "a", 3: "b", 4: "c"}
    assert pairwise_scores(gold, {1: 10, 2: 10, 3: 11, 4: 12})["f1"] == 1.0
    split = pairwise_scores(gold, {1: 10, 2: 11, 3: 12, 4: 13})
    assert split["recall"] == 0.0 and split["missed_pairs"] == 1
    lumped = pairwise_scores(gold, {1: 10, 2: 10, 3: 10, 4: 10})
    assert lumped["recall"] == 1.0 and lumped["precision"] == round(1 / 6, 3)


def test_tuning_tool_end_to_end(db, admin, profile):
    rows = ARTICLES + [
        (f"Unrelated story number {word}", f"x{i}.example", f"2026-11-2{i % 7 + 1}T10:00:00Z", [])
        for i, word in enumerate(["alpha", "bravo", "charlie", "delta", "echo", "foxtrot"])]
    ids = load_articles(db, admin, rows)
    tset = create_set(db, user=admin, name="First sample", size=20)
    assert len(tset["items"]) == len(ids)
    labels = {ids[0]: "storm", ids[1]: "storm", ids[2]: "storm", ids[3]: "budget", ids[4]: "budget", ids[5]: "bakery"}
    for item_id, label in labels.items():
        set_label(db, user=admin, set_id=tset["id"], item_id=item_id, label=label)
    assert get_set(db, tset["id"])["labels"] == ["bakery", "budget", "storm"]
    report = evaluate(db, set_id=tset["id"], profile=tfidf_profile(profile), user=admin)
    assert report["labelled"] == 6 and report["positive_pairs"] == 4
    assert report["best"]["tfidf"]["f1"] == 1.0
    assert "embedding" not in report["best"]
    with pytest.raises(PermissionError):
        apply_threshold(db, user=admin, profile_id=profile["id"], method="tfidf", value=0.2)
    own = create_profile(db, admin, "My tuned profile", profile["id"])
    tuned = apply_threshold(db, user=admin, profile_id=own["id"], method="tfidf",
                            value=report["best"]["tfidf"]["threshold"])
    assert tuned["settings"]["thresholds"]["cluster_tfidf_threshold"] == report["best"]["tfidf"]["threshold"]
