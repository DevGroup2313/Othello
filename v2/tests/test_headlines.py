"""Headlines in other languages: the language, the English beside the original, and the outlet's country."""

from __future__ import annotations

import json
import sqlite3
import sys
import threading
from pathlib import Path

import pytest

from v2.common.record import Record
from v2.common.sandbox import Sandbox
from v2.headlines.languages import code_of, name_of, numbers, script_of
from v2.headlines.worker import check, detect
from v2.stage1 import countries
from v2.stage1.pipeline import Stage1
from v2.stage1.store import Store

EN = {"台灣總統大選結果公布": "Results of Taiwan's presidential election announced", "Ataque deja 14 muertos en el puerto": "Attack leaves 14 dead in the port"}


class Translator:
    """Stands in for the host: what language, and the English of the two headlines it knows."""
    ready = True

    def __init__(self):
        self.asked = []

    def headlines(self, rows):
        self.asked.append([r["text"] for r in rows])
        out = []
        for r in rows:
            d = detect(r["text"], r["hint"], r["hint_from"])
            if self.ready and d["code"] not in ("en", None):
                d.update(en=EN.get(r["text"]), note=None if r["text"] in EN else "The translator gave no translation.")
            out.append(d)
        return {"rows": out, "ready": self.ready}

    def chat(self, *a, **k):
        raise AssertionError("no writing model is needed here")


@pytest.fixture
def stage(tmp_path, monkeypatch):
    monkeypatch.setattr(countries, "table", lambda: {"cna.example": "Taiwan", "rthk.example": "Hong Kong", "zaobao.example": "Singapore", "cnn.example": "United States"})
    sb = Sandbox(tmp_path / "stage1", [], stage="stage1")
    db = Store(sb.path("data", "s.sqlite3"))
    return Stage1(sb, db, Record(sb.path("data", "r.jsonl")), None, Translator()), db


def _add(db, url, headline, language=None):
    return db.add_article(url=url, headline=headline, domain=url.split("/")[2], outlet_name=None, published_at="2026-12-25T08:00:00Z",
                          time_is="feed", language=language, source_id=None)[0]


def test_the_language_comes_from_the_feed_only_when_the_letters_agree():
    assert detect("Ataque deja 14 muertos en el puerto", "es-MX", "its feed")["language_from"] == "its feed"
    d = detect("台灣總統大選結果公布", "en", "its feed")                       # a feed marked English that writes Chinese
    assert (d["code"], d["language"], d["language_from"]) == ("zh", "Chinese (traditional)", "detected")
    assert detect("中国外交部发言人回应", None)["language"] == "Chinese (simplified)"
    assert detect("ロシアとウクライナ、停戦を延長へ", "zh")["language"] == "Japanese"
    d = detect("Le gouvernement annonce une réforme des retraites pour les fonctionnaires", "en", "its feed")
    assert d["code"] == "fr"                                                 # surely French, whatever the feed says
    assert detect("Government announces pension reform for civil servants this week", "en", "its feed")["code"] == "en"
    assert detect("2026 – 14:30", None)["language"] == "unknown language"
    assert code_of("Spanish") == "es" and code_of("pt-BR") == "pt" and script_of("Привет") == "Cyrl" and name_of("ha") == "Hausa"


def test_a_figure_lost_in_translation_is_pointed_out():
    assert check("Ataque deja 14 muertos", "Attack leaves 14 dead") == ("Attack leaves 14 dead", None)
    assert "14 in the original only" in check("Ataque deja 14 muertos", "Attack leaves 40 dead")[1]
    assert numbers("٣٤٠ منزلا") == ["340"] and check("١٥ قتيلا", "15 dead")[1] is None
    assert check("Ataque", "Ataque") == (None, "The translator gave no translation.")


def test_translation_original_language_and_country_are_kept_together(stage):
    s1, db = stage
    a = _add(db, "https://www.cna.example/1", "台灣總統大選結果公布", "zh")
    b = _add(db, "https://zaobao.example/1", "台灣總統大選結果公布", "zh")     # the same words, from another country
    _add(db, "https://edition.cnn.example/1", "Taiwan votes", "en")
    _add(db, "https://nowhere.example/1", "Ataque deja 14 muertos en el puerto", None)
    eid = db.run("INSERT INTO events (title, created_at) VALUES ('台灣總統大選結果公布', 'now')")
    for aid in (a, b):
        db.run("INSERT INTO event_articles (event_id, article_id) VALUES (?, ?)", (eid, aid))
    out = s1.headlines()
    assert (out["checked"], out["translated"], out["waiting"]) == (3, 2, 0)      # one headline is translated once
    assert s1.models.asked[0][0] == "台灣總統大選結果公布"                          # an event's headlines come first
    rows = {r["outlet"]: r for r in db.dress(db.all("SELECT a.headline, o.domain AS outlet FROM articles a JOIN outlets o ON o.id = a.outlet_id"))}
    tw, sg, us, none = rows["cna.example"], rows["zaobao.example"], rows["edition.cnn.example"], rows["nowhere.example"]
    assert tw["headline_en"] == EN[tw["headline"]] and tw["headline"] == "台灣總統大選結果公布"      # the original is never replaced
    assert (tw["headline_language"], tw["country"], tw["country_from"]) == ("Chinese (traditional)", "Taiwan", "Wikidata")
    assert sg["country"] == "Singapore" and tw["translated_by"] == "MADLAD-400 3B"    # by the outlet, not by the language
    assert us["country"] == "United States" and us["headline_en"] is None and us["headline_language"] == "English"
    assert none["country"] is None and none["headline_language"] == "Spanish"         # not known: said so, not guessed
    e = s1.titled(db.one("SELECT * FROM events"))
    assert e["title"] == EN["台灣總統大選結果公布"] and e["title_original"] == "台灣總統大選結果公布"
    s1.headlines()
    assert len(s1.models.asked) == 1                                              # nothing is asked twice


def test_the_hand_over_carries_them_to_stages_2_and_3(stage):
    s1, db = stage
    a = _add(db, "https://cna.example/1", "台灣總統大選結果公布", "zh")
    eid = db.run("INSERT INTO events (title, created_at) VALUES ('台灣總統大選結果公布', 'now')")
    db.run("INSERT INTO event_articles (event_id, article_id) VALUES (?, ?)", (eid, a))
    s1.headlines()
    s1.handover()
    files = [json.loads(p.read_text()) for p in (s1.sb.path("outbox")).rglob("*.json")]
    e = [x for f in files for x in f.get("events", [])][0]
    art = e["articles"][0]
    assert e["title"].startswith("Results of Taiwan") and e["title_original"] and e["outlets"][0]["country"] == "Taiwan"
    assert art["headline_en"] and art["headline"] == "台灣總統大選結果公布" and art["headline_language"] and art["country"] == "Taiwan"


def test_a_person_may_correct_a_translation_and_it_stays(stage):
    s1, db = stage
    _add(db, "https://nowhere.example/1", "Ataque deja 14 muertos en el puerto")
    s1.headlines()
    s1.correct_headline("Ataque deja 14 muertos en el puerto", "Fourteen die in port attack", "Ada (ada)")
    s1.headlines()
    h = db.one("SELECT * FROM headlines")
    assert (h["en"], h["en_by"]) == ("Fourteen die in port attack", "Ada (ada)")
    with pytest.raises(ValueError):
        s1.correct_headline("never seen", "x", "Ada (ada)")


def test_without_the_translator_the_language_is_still_shown_and_the_headline_waits(stage):
    s1, db = stage
    s1.models.ready = False
    _add(db, "https://nowhere.example/1", "Ataque deja 14 muertos en el puerto")
    assert s1.headlines()["waiting"] == 1
    assert db.one("SELECT language, en FROM headlines") == {"language": "Spanish", "en": None}
    s1.models.ready = True
    assert s1.headlines()["translated"] == 1                                      # done as soon as it can be


def test_a_failing_translator_never_stops_the_step_it_is_in(stage):
    s1, db = stage
    _add(db, "https://nowhere.example/1", "Ataque deja 14 muertos en el puerto")
    s1.models.headlines = lambda rows: (_ for _ in ()).throw(RuntimeError("gone"))
    assert s1.headlines()["problem"] == "gone"


def test_a_database_from_an_older_othello_gains_its_countries(tmp_path, monkeypatch):
    monkeypatch.setattr(countries, "table", lambda: {"cna.example": "Taiwan"})
    f = tmp_path / "old.sqlite3"
    with sqlite3.connect(f) as c:
        c.execute("CREATE TABLE outlets (id INTEGER PRIMARY KEY, domain TEXT UNIQUE NOT NULL, name TEXT, owner_group TEXT, notes TEXT)")
        c.execute("INSERT INTO outlets (domain) VALUES ('cna.example')")
    db = Store(f)
    assert db.one("SELECT country, country_from FROM outlets") == {"country": "Taiwan", "country_from": "Wikidata"}


FAKE = """
import json, sys
for line in sys.stdin:
    ask = json.loads(line)
    for r in ask.get("detect") or []: print(json.dumps({"id": r["id"], "code": "es", "language": "Spanish", "language_from": "detected"}))
    if any(r["text"] == "die" for r in ask.get("translate") or []): sys.exit(9)
    for r in ask.get("translate") or []: print(json.dumps({"id": r["id"], "en": "EN " + r["text"], "note": None}))
    print(json.dumps({"done": True}), flush=True)
"""


def test_the_translator_is_a_program_of_its_own_and_its_crash_is_only_a_message(tmp_path, monkeypatch):
    from v2.common.clients import ServiceError
    from v2.headlines.service import Headlines
    closed = []
    t = Headlines(tmp_path, threading.RLock(), [sys.executable, "-c", FAKE], before=lambda: closed.append(1))
    assert t.status()["ready"] is False and t.run([{"text": "hola"}])["rows"][0].get("en") is None and closed == []
    monkeypatch.setattr(t, "ready", lambda: True)
    try:
        assert t.run([{"text": "hola"}])["rows"][0]["en"] == "EN hola" and closed == [1]     # the writing model closed first
        with pytest.raises(ServiceError, match="tried again"):
            t.run([{"text": "die"}])
        assert t.run([{"text": "hola"}])["rows"][0]["en"] == "EN hola"                        # and the next run starts it again
    finally:
        t.close()


def test_the_country_table_names_countries_and_leaves_out_shared_sites():
    data = json.loads(Path(countries.FILE).read_text(encoding="utf-8"))
    assert "Wikidata" in data["from"] and "CC0" in data["from"]
    assert countries.of("www.bbc.co.uk") == "United Kingdom" and countries.of("cooking.nytimes.com") == "United States"
    assert countries.of("udn.com") == "Taiwan" and countries.of("zaobao.com.sg") == "Singapore"     # Chinese, from different places
    for shared in ("facebook.com", "youtube.com", "blogspot.com", "wordpress.com", "co.uk", "com.sg"):
        assert countries.of(shared) is None and countries.of("some." + shared) is None
