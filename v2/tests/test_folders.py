"""Folders for headlines: filed by day at once, a person's folders respected, nothing ever lost, every change recorded."""

import random
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from v2.common.record import Record
from v2.common.sandbox import Sandbox
from v2.common.text import cosine, similar_pairs, tfidf_vectors
from v2.stage1.folders import PAGE, Folders
from v2.stage1.store import Store, filed, fold


@pytest.fixture
def made(tmp_path):
    sb = Sandbox(tmp_path / "s1", [], stage="stage1")
    db = Store(sb.path("data", "s.sqlite3"))
    record = Record(sb.path("data", "r.jsonl"))
    return db, Folders(db, record), record


def add(db, n, headline="A headline", at="2026-12-20T12:00:00Z", site="a.example"):
    return db.add_article(url=f"https://{site}/{n}", headline=headline, domain=site, outlet_name=None, published_at=at, time_is="feed", language=None, source_id=None)[0]


def ids(got):
    return [a["id"] for a in got["articles"]]


def test_a_headline_is_filed_by_its_day_and_an_unusable_date_says_so():
    got = "2026-12-26T12:00:00Z"
    local = lambda s: datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone().strftime("%Y-%m-%d")
    assert filed("2026-12-25T23:30:00+02:00", got) == (local("2026-12-25T21:30:00Z"), "published", "2026-12-25T21:30:00Z")
    assert filed("2026-12-20", got)[:2] == ("2026-12-20", "published")               # a bare day is that day in every time zone
    for bad in (None, "", "yesterday", "1970-01-01T00:00:00Z", "2037-01-01T00:00:00Z", "0000-00-00"):
        assert filed(bad, got) == (local(got), "collected", got)


def test_new_headlines_go_to_day_folders_inside_months(made):
    db, f, _ = made
    add(db, 1), add(db, 2), add(db, 3, at="2026-11-03T12:00:00Z")
    t = f.tree()
    assert t["all"] == 3 and [(m["month"], m["n"], len(m["days"])) for m in t["months"]] == [("2026-12", 2, 1), ("2026-11", 1, 1)]
    assert ids(f.page({"folder": "month:2026-11"})) == [3] and ids(f.page({"folder": "day:2026-12-20"})) == [2, 1]
    for bad in ("own:x", "day:1 OR 1", "nothing:1", "all:1"):
        with pytest.raises(ValueError):
            f.page({"folder": bad})


def test_a_persons_folders_and_the_record_of_each_change(made):
    db, f, record = made
    for n in range(1, 6):
        add(db, n)
    a, b = f.create("  Harbour   bridge ", "Sam")["id"], f.create("Elections", "Sam")["id"]
    for bad in ("", "x" * 81, "ELECTIONS"):
        with pytest.raises(ValueError):
            f.create(bad, "Sam")
    assert f.move([1, 2, 2], a, "Sam") == {"moved": 2} and f.move([1], a, "Sam") == {"moved": 0}
    assert ids(f.page({"folder": f"own:{a}"})) == [2, 1] and f.tree()["months"][0]["n"] == 3      # one home each
    f.move([3], b, "Sam")
    f.rename(b, "The elections", "Sam")
    assert f.merge(f"own:{b}", a, "Sam") == {"moved": 1, "into": "Harbour bridge"} and [x["n"] for x in f.tree()["own"]] == [3]
    assert f.merge("day:2026-12-20", a, "Sam")["moved"] == 2 and f.tree()["months"] == []
    add(db, 6)                                                                                     # a later one makes the day's folder again
    assert f.tree()["months"][0]["n"] == 1 and f.move([1], None, "Sam") == {"moved": 1}
    assert f.delete(a, "Sam") == {"back": 4}
    t = f.tree()
    assert t["own"] == [] and t["all"] == 6 and t["months"][0]["n"] == 6                           # not one headline is lost
    for wrong in (lambda: f.move([1], a, "Sam"), lambda: f.move([], None, "Sam"), lambda: f.merge("event:1", a, "Sam"), lambda: f.merge("all", a, "Sam")):
        with pytest.raises(ValueError):
            wrong()
    e = record.entries()[::-1]
    assert [x["action"] for x in e] == ["folder_created", "folder_created", "headlines_moved", "headlines_moved", "folder_renamed", "folders_merged",
                                        "folders_merged", "headlines_moved", "folder_deleted"]
    assert all(x["who"] == "Sam" for x in e) and e[2]["details"]["came_from"] == {"2026-12-20": 2} and e[2]["details"]["ids"] == [1, 2]
    assert e[4]["details"]["was"] == "Elections" and e[8]["details"]["headlines_back_to_date_folders"] == 4 and record.verify()["ok"]


def test_a_merge_into_itself_changes_nothing(made):
    db, f, record = made
    a = f.create("One", "Sam")["id"]
    f.move([add(db, 1)], a, "Sam")
    with pytest.raises(ValueError):
        f.merge(f"own:{a}", a, "Sam")
    assert f.tree()["own"][0]["n"] == 1


def test_an_events_headlines_stand_together_and_keep_their_home(made):
    db, f, _ = made
    add(db, 1), add(db, 2)
    eid = db.run("INSERT INTO events (title, created_at) VALUES ('Storm', 'x')")
    db.run("INSERT INTO event_articles VALUES (?, 1, 'overlap')", (eid,))
    assert ids(f.page({"folder": f"event:{eid}"})) == [1] and f.tree()["events"] == [{"id": eid, "title": "Storm", "n": 1}]
    assert f.tree()["months"][0]["n"] == 2 and f.page({})["articles"][1]["event_title"] == "Storm"
    assert ids(f.page({"event": "none"})) == [2] and ids(f.page({"event": "any"})) == [1]


def test_search_looks_in_every_folder_in_the_original_and_in_english(made):
    db, f, _ = made
    add(db, 1, "Élection présidentielle à Paris"), add(db, 2, "台灣總統大選結果公布", site="b.example"), add(db, 3, "100% of votes counted", at="2026-11-02T12:00:00Z")
    db.run("INSERT INTO headlines (text, code, language, en, at, find) VALUES (?, 'zh', 'Chinese (traditional)', ?, 'x', ?)",
           ("台灣總統大選結果公布", "Taiwan's presidential result", fold("Taiwan's presidential result")))
    f.move([1], f.create("Mine", "Sam")["id"], "Sam")
    find = lambda **k: ids(f.page(k))
    assert find(words="ELECTION paris") == [1] and find(words="總統") == [2] and find(words="taiwan") == [2] and find(words="%") == [3]
    assert find(words="election taiwan") == [] and find(words="election", folder="day:2026-12-20") == []
    assert find(language="Chinese (traditional)") == [2] and find(language="unchecked") == [1, 3] and find(outlet="2") == [2]
    assert find(**{"from": "2026-12-01"}) == [2, 1] and find(to="2026-11-30") == [3] and find(country="unknown") == [2, 1, 3]
    with pytest.raises(ValueError):
        find(**{"from": "soon"})


def test_pages_follow_one_another_even_when_new_headlines_arrive(made):
    db, f, _ = made
    for n in range(PAGE + 30):
        add(db, n, at=f"2026-12-20T12:{n % 60:02d}:00Z")                      # many share a minute
    one = f.page({"folder": "all"})
    assert (one["total"], len(one["articles"])) == (PAGE + 30, PAGE)
    add(db, "late", at="2026-12-21T12:00:00Z")
    two = f.page({"folder": "all", "after": one["next"]})
    assert two["next"] is None and len(set(ids(one) + ids(two))) == PAGE + 30                       # none twice, none left out


def test_headlines_collected_before_folders_are_filed_once(tmp_path):
    p = tmp_path / "old.sqlite3"
    c = sqlite3.connect(p)
    c.executescript("CREATE TABLE outlets (id INTEGER PRIMARY KEY, domain TEXT UNIQUE NOT NULL, name TEXT, owner_group TEXT, notes TEXT);"
                    "CREATE TABLE articles (id INTEGER PRIMARY KEY, outlet_id INTEGER NOT NULL, url TEXT UNIQUE NOT NULL, headline TEXT NOT NULL, published_at TEXT, "
                    "time_is TEXT, fetched_at TEXT NOT NULL, language TEXT, source_id INTEGER, origin TEXT NOT NULL DEFAULT 'feed');"
                    "CREATE TABLE headlines (text TEXT PRIMARY KEY, code TEXT, language TEXT NOT NULL, language_from TEXT, en TEXT, en_by TEXT, note TEXT, at TEXT NOT NULL);"
                    "INSERT INTO outlets VALUES (1, 'a.example', NULL, NULL, NULL);"
                    "INSERT INTO articles VALUES (1, 1, 'https://a.example/1', 'Élection', '2026-12-20T12:00:00Z', 'feed', '2026-12-21T12:00:00Z', NULL, NULL, 'feed');"
                    "INSERT INTO headlines VALUES ('Élection', 'fr', 'French', NULL, 'Election day', 'x', NULL, 'x');")
    c.commit(), c.close()
    f = Folders(Store(p), Record(tmp_path / "r.jsonl"))
    f.move([1], f.create("Mine", "Sam")["id"], "Sam")
    f = Folders(Store(p), Record(tmp_path / "r.jsonl"))                         # opened again: what a person did stays
    assert f.page({"words": "election day"})["articles"][0]["folder"] == "Mine"


def test_find_events_compares_fewer_pairs_and_finds_the_same(made):
    rnd, base = random.Random(4), datetime(2026, 12, 1, tzinfo=timezone.utc)
    vocab = ["harbour", "bridge", "storm", "vote", "minister", "strike", "fire", "market", "border", "river", "council", "school", "flood", "deal", "talks", "police"]
    texts = [" ".join(rnd.choices(vocab, k=rnd.randint(2, 7))) for _ in range(260)] + ["", "a"]
    times = [None if rnd.random() < .1 else base + timedelta(hours=rnd.randrange(400)) for _ in texts]
    vecs = tfidf_vectors(texts)
    for limit in (.2, .45, .8, 1.0):
        for hours in (6, 72):
            near = timedelta(hours=hours)
            every = {(i, j) for i in range(len(texts)) for j in range(i + 1, len(texts))
                     if not (times[i] and times[j] and abs(times[i] - times[j]) > near) and cosine(vecs[i], vecs[j]) >= limit}
            assert set(similar_pairs(vecs, times, limit, near)) == every


def test_a_folders_name_is_drafted_from_its_headlines_only(made):
    db, f, _ = made
    add(db, 1, "Harbour bridge reopens")
    assert "Harbour bridge reopens" in f.field_name({"ids": [1]})["known"]
    with pytest.raises(ValueError):
        f.field_name({"ids": []})
