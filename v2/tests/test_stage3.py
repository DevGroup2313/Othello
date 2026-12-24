"""Othello v2: Stage 3 (review and writing), sign-in, and Stage 2's platforms, each part on its own."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from v2.common.record import Record  # noqa: E402
from v2.common.sandbox import Sandbox  # noqa: E402
from v2.stage2.core import platform_and_handle  # noqa: E402
from v2.stage3 import cite  # noqa: E402
from v2.stage3.core import Stage3  # noqa: E402

BBC = {"key": "a:https://bbc.example/1", "kind": "article", "author": "BBC News", "date": "2026-12-20T06:00:00Z",
       "title": "Storm floods harbour", "url": "https://bbc.example/1"}
BBC2 = {**BBC, "key": "a:https://bbc.example/2", "title": "After the storm", "url": "https://bbc.example/2"}
HERALD = {"key": "a:https://herald.example/1", "kind": "article", "author": "Herald", "date": "2026-12-21",
          "title": "Homes damaged?", "url": "https://herald.example/1"}
POST = {"key": "p:https://x.com/quaywatch/status/9", "kind": "post", "author": "@quaywatch", "date": None,
        "title": "Our whole street flooded, far more than 300 homes", "site": "X", "description": "Post",
        "url": "https://x.com/quaywatch/status/9", "retrieved": "2026-12-24T10:00:00Z"}


# ------------------------------------------------------------------ citations: author and date

def test_marks_become_author_and_date_citations():
    src = {1: [BBC, HERALD], 2: [POST], 3: [BBC]}
    text, cited = cite.render("Two shelters opened [1]. Posts say more [2][3].", src)
    # in alphabetical order, as APA has it (an @ is not counted)
    assert text == "Two shelters opened (BBC News, 2026; Herald, 2026). Posts say more (BBC News, 2026; @quaywatch, n.d.)."
    assert [r["key"] for r in cited] == [BBC["key"], HERALD["key"], POST["key"]]
    # named in the sentence: the citation becomes part of it
    assert cite.render("BBC News [3] reported a flood.", src)[0] == "BBC News (2026) reported a flood."
    assert cite.render("According to @quaywatch [2], it was worse.", src)[0] == "According to @quaywatch (n.d.), it was worse."
    assert cite.render("Herald [1] said 3,000.", src)[0] == "Herald (2026; see also BBC News, 2026) said 3,000."
    # a mark written without a space still reads well; a number that is not a source stays visible
    assert cite.render("Flooded[3].", src)[0] == "Flooded (BBC News, 2026)."
    assert cite.render("Something [9].", src)[0] == "Something [9?]."
    assert cite.render("Both [1-2].", src)[0] == "Both (BBC News, 2026; Herald, 2026; @quaywatch, n.d.)."


def test_two_works_by_one_outlet_in_one_year_are_told_apart():
    text, cited = cite.render("A [1]. B [2].", {1: [BBC], 2: [BBC2]})
    assert text == "A (BBC News, 2026b). B (BBC News, 2026a)."     # a and b follow the titles' order, as APA does
    assert cite.render("Both [1][2].", {1: [BBC], 2: [BBC2, HERALD]})[0] == "Both (BBC News, 2026a, 2026b; Herald, 2026)."
    assert cite.render("BBC News [1][2] said.", {1: [BBC], 2: [BBC2, HERALD]})[0] == "BBC News (2026a, 2026b; see also Herald, 2026) said."
    refs = cite.reference_list(cited)
    assert refs[0].startswith("BBC News. (2026a, December 20). After the storm.")
    assert refs[1].startswith("BBC News. (2026b, December 20). Storm floods harbour.")


def test_reference_entries():
    assert cite.reference(BBC, "md") == "BBC News. (2026, December 20). *Storm floods harbour*. https://bbc.example/1"
    assert cite.reference(HERALD, "txt") == "Herald. (2026, December 21). Homes damaged? https://herald.example/1"
    assert cite.reference(POST, "txt") == ("@quaywatch. (n.d.). Our whole street flooded, far more than 300 homes [Post]. X. "
                                           "Retrieved December 24, 2026, from https://x.com/quaywatch/status/9")
    dated = {**POST, "date": "2026-12-22"}
    assert cite.reference(dated, "txt").endswith("[Post]. X. https://x.com/quaywatch/status/9")
    nobody = {**POST, "author": None, "description": "Video", "site": "YouTube"}
    assert cite.reference(nobody, "txt").startswith("Our whole street flooded, far more than 300 homes [Video]. (n.d.). YouTube.")
    assert cite.name(nobody) == "“Our whole street flooded”"
    reporter = {**BBC, "author": "Doe, J.", "site": "BBC News"}
    assert cite.reference(reporter, "txt") == "Doe, J. (2026, December 20). Storm floods harbour. BBC News. https://bbc.example/1"
    assert cite.name(reporter) == "Doe" and cite.name(POST) == "@quaywatch"
    html = cite.reference({**BBC, "title": "<script>x</script>"}, "html")
    assert "<script>" not in html and "<em>&lt;script&gt;x&lt;/script&gt;</em>" in html


# ------------------------------------------------------------------ the citation check

def _sources():
    return [
        {"n": 1, "label": "two_plus_independent", "text": "Two shelters opened", "detail": {}, "refs": [BBC, HERALD]},
        {"n": 2, "label": "single_source", "text": "About 300 homes were damaged", "detail": {"quote": "the water came in fast"}, "refs": [BBC]},
        {"n": 3, "label": "social_unconfirmed", "text": POST["title"], "detail": {}, "refs": [POST]},
        {"n": 4, "label": "conflicting", "text": "Homes damaged", "detail": {"versions": [{"outlet_name": "BBC News", "says": "300"},
                                                                                         {"outlet_name": "Herald", "says": "3,000"}]}, "refs": [BBC, HERALD]},
        {"n": 5, "label": "single_source", "text": "Removed one", "detail": {}, "refs": [BBC], "removed": 1},
    ]


def test_the_citation_check():
    types = lambda r, key: [x["type"] for x in r[key]]
    ok = cite.citation_check("Storm in the harbour\n\nTwo shelters opened for families [1]. BBC News [2] said 300 homes were "
                             "damaged. The whole street flooded, one resident posted, which is not confirmed [3].", _sources())
    assert ok["ok"] and ok["warnings"] == [] and types(ok, "notes") == ["unused"]       # [4] is not used
    r = cite.citation_check("Shelters opened for 40 families [1]. The street flooded [3]. 300 homes were damaged [4]. "
                            "About 300 homes were damaged [2]. This sentence has no source at all. Old [5]. New [8].", _sources())
    assert types(r, "errors") == ["removed_source", "unknown_source"]
    assert sorted(types(r, "warnings")) == ["attribution", "conflicting", "number", "uncited", "unconfirmed"]
    q = cite.citation_check('BBC News [2] quoted a resident: "the water came in really fast". BBC News also quoted: "the water came in fast" [2].', _sources())
    assert types(q, "warnings") == ["quote"]                                           # the first quote is not in the source
    long = cite.citation_check('BBC News reported [2]: "' + " ".join(["word"] * 30) + '".', _sources())
    assert "long_quote" in types(long, "warnings")
    # a mark after the full stop stays with its sentence; open questions need no source
    tidy = cite.citation_check("# Facts\n- Two shelters opened for families. [1]\n\n## Open questions\n- Who decided when to warn people\n", _sources())
    assert tidy["warnings"] == [] and tidy["errors"] == []
    # the headline is not counted; a fact sheet's own sections already say "not confirmed" and "differ"
    sheet = cite.citation_check("# Storm\n\n## Where accounts differ\n- **Homes**: BBC News says 300 [4].\n\n"
                                "## On social media (not confirmed)\n- The whole street flooded [3].\n", _sources())
    assert sheet["warnings"] == [] and sheet["sentences"] == 2 and sheet["cited_sentences"] == 2
    varies = cite.citation_check("The number of homes varies across reports: BBC News says 300; Herald says 3,000 [4].", _sources())
    assert varies["warnings"] == []
    assert cite.citation_check("Storm in the harbour\n\nTwo shelters opened for families [1].", _sources())["sentences"] == 1


# ------------------------------------------------------------------ the writing check

def test_the_quick_writing_checks():
    text = "The the storm came.  It flooded the harbour , and the quay.it was closed,for a week. They had had enough."
    found = {(s["kind"], s["original"], s["replacement"]) for s in cite.writing_rules(text)}
    assert ("repeated word", "The the", "The") in found
    assert ("spacing", "  ", " ") in found
    assert ("punctuation", " ,", ",") in found
    assert ("punctuation", ",", ", ") in found
    assert not any(k == "repeated word" and o.lower().startswith("had") for k, o, _ in found)   # "had had" is English
    long = [s for s in cite.writing_rules(" ".join(f"word{i}" for i in range(40)) + ".") if s["kind"] == "long sentence"]
    assert len(long) == 1 and long[0]["replacement"] is None
    caps = [s for s in cite.writing_rules("It rained. then it stopped. See e.g. the map.") if s["kind"] == "capital letter"]
    assert [(s["original"], s["replacement"]) for s in caps] == [("t", "T")]


def test_a_models_suggestion_may_change_wording_only():
    body = 'Gazette said 300 homes [2]. Herald Tribune wrote "the water rose fast". Teh quay closed.'
    keep = lambda o, r: cite.keep_suggestion(body, {"original": o, "replacement": r})
    assert keep("Teh quay", "The quay") == (True, "")
    assert keep("said 300", "said three hundred")[1] == "it would change a figure"
    assert keep("homes [2]", "homes")[1] == "it would change a citation mark"
    assert keep('"the water rose fast"', '"the water rose quickly"')[1] == "it would change quoted words"
    assert keep("Herald Tribune wrote", "Herald Tribune said")[0] is True
    assert keep("Herald Tribune wrote", "Herald Tribune said")[0] and keep("wrote", "said")[0]
    assert keep("Gazette said", "The Gazette said")[0] is True
    assert keep("Herald Tribune", "Herald Times")[1] == "it would change a name"
    assert keep("not in the text", "x")[1] == "the words were not found in the text"


# ------------------------------------------------------------------ Stage 3 on its own

class NoModels:
    def chat(self, *a, **k):
        raise AssertionError("no model should be asked")

    def which(self):
        return {}


def _stage3(tmp_path, with_posts=True):
    sb = Sandbox(tmp_path / "stage3", [], stage="stage3")
    s1 = {"stage": "stage1", "made_at": "2026-12-24T09:00:00Z", "outlets": [
        {"domain": "bbc.example", "name": "BBC News", "owner_group": "BBC"},
        {"domain": "bbcwales.example", "name": "BBC Wales", "owner_group": "BBC"},
        {"domain": "herald.example", "name": "Herald", "owner_group": None}],
        "events": [{"id": 4, "title": "Harbour storm", "outlet_count": 3, "last_seen": "2026-12-21T00:00:00Z",
                    "outlets": [{"domain": "bbc.example", "name": "BBC News"}],
                    "articles": [{"url": BBC["url"], "headline": BBC["title"], "published_at": BBC["date"], "outlet": "bbc.example"},
                                 {"url": "https://bbc.example/sport", "headline": "Match report", "published_at": "2026-12-20", "outlet": "bbc.example"},
                                 {"url": "https://bbcwales.example/1", "headline": "Wales view", "published_at": "2026-12-20", "outlet": "bbcwales.example"},
                                 {"url": HERALD["url"], "headline": HERALD["title"], "published_at": HERALD["date"], "outlet": "herald.example"}],
                    "claims": [{"kind": "number", "text": "300 homes were damaged", "number": "300", "outlet": "bbc.example", "url": BBC["url"], "grounded": 1},
                               {"kind": "event", "text": "Two shelters opened", "outlet": "herald.example", "url": HERALD["url"], "grounded": 1}],
                    "comparison": {"agreed": [{"claim": "Two shelters opened", "outlets": ["bbc.example", "bbcwales.exampel"]},   # a model's slip
                                              {"claim": "The ferry stopped for a day", "outlets": ["bbc.example", "herald.example"]}],
                                   "conflicts": [{"topic": "Number of homes damaged", "versions": [
                                       {"outlet": "bbc.example", "says": "300 homes"}, {"outlet": "herald.example", "says": "3,000 homes"}],
                                       "outliers": ["herald.example"]}], "only_one": []}}]}
    sb.write_json("inbox/stage1.json", s1)
    if with_posts:
        sb.write_json("inbox/stage2.json", {"stage": "stage2", "events": [{"id": 4, "posts": [
            {"author": None, "platform": "youtube", "url": "https://www.youtube.com/watch?v=abc", "excerpt": "Drone video of the quay",
             "saved_at": "2026-12-23T12:00:00Z", "reading": {"stance": "neutral"}}]}], "caveats": ["Only posts a person chose."]})
    return Stage3(sb, Record(sb.path("data", "record.jsonl")), NoModels(), who=lambda: "Ada (ada)")


def test_stage3_suggests_labels_from_stage1s_comparison(tmp_path):
    s3 = _stage3(tmp_path)
    opts = {(o["kind"], o["text"]): o for o in s3.options(4)}
    # two outlets with one owner are not independent
    assert opts[("agreed", "Two shelters opened")]["label_suggested"] == "single_source"
    assert opts[("agreed", "Two shelters opened")]["detail"]["independent"] == 1
    assert opts[("agreed", "Two shelters opened")]["detail"]["outlet_names"] == ["BBC News", "BBC Wales"]      # the slip is matched
    # each outlet's account cites the article that made the claim, not every article the outlet published
    assert opts[("conflict", "Number of homes damaged")]["refs"] == ["a:" + BBC["url"], "a:" + HERALD["url"]]
    assert opts[("conflict", "Number of homes damaged")]["label_suggested"] == "conflicting"
    assert opts[("claim", "300 homes were damaged")]["label_suggested"] == "conflicting"     # it is one side of the conflict
    post = opts[("post", "Drone video of the quay")]
    assert post["detail"]["video"] and post["detail"]["site"] == "YouTube" and post["label_suggested"] == "social_unconfirmed"
    ref = s3.refs(4)["p:https://www.youtube.com/watch?v=abc"]
    assert ref["description"] == "Video" and ref["author"] is None
    s3.edit_ref(4, ref["key"], "Harbour Drone Club", "2026-12-22")      # the person adds what the video shows
    assert cite.reference(s3.refs(4)[ref["key"]]).startswith("Harbour Drone Club. (2026, December 22). Drone video of the quay [Video]. YouTube.")
    with pytest.raises(ValueError):
        s3.edit_ref(4, ref["key"], "x", "22/12/2026")
    with pytest.raises(ValueError):
        s3.edit_ref(4, "a:https://elsewhere.example", "x", None)


def test_stage3_without_stage2s_hand_over_still_works(tmp_path):
    s3 = _stage3(tmp_path, with_posts=False)
    assert s3.events()[0]["posts"] == 0 and not [o for o in s3.options(4) if o["kind"] == "post"]
    with pytest.raises(ValueError):
        s3.event(99)


def test_sources_open_only_after_your_thoughts_are_saved(tmp_path):
    s3 = _stage3(tmp_path)
    key = s3.options(4)[0]["key"]
    with pytest.raises(ValueError, match="thoughts first"):
        s3.add_source(4, key)
    s3.save_notes(4, "   ", "typed")                  # blank thoughts do not count
    with pytest.raises(ValueError, match="thoughts first"):
        s3.add_source(4, key)
    s3.save_notes(4, "Shelters.", "typed")           # a single line is enough
    assert s3.add_source(4, key)["n"] == 1


def test_matches_your_thoughts_reads_only_the_visible_text(tmp_path):
    s3 = _stage3(tmp_path)
    # words about writing ("outlets", "sources") and the headline's words ("harbour", "storm") match nothing on their own
    s3.save_notes(4, "I want to know what the outlets and sources say about the harbour storm.", "typed")
    assert not [o["text"] for o in s3.options(4) if o["matches_notes"]]
    s3.save_notes(4, "I want to look at the shelters, and whether the homes figure is right.", "typed")
    hits = {(o["kind"], o["text"]) for o in s3.options(4) if o["matches_notes"]}
    assert ("agreed", "Two shelters opened") in hits                  # "shelters" meets "shelters"
    assert ("conflict", "Number of homes damaged") in hits            # "homes" meets "homes"
    assert ("claim", "300 homes were damaged") in hits
    assert ("agreed", "The ferry stopped for a day") not in hits
    assert ("post", "Drone video of the quay") not in hits
    assert cite.matches_notes("office", "Russia struck the ICRC offices") and not cite.matches_notes("storm", "Storm hits", "Storm hits")
    assert cite.matches_notes("How many casualties?", "Casualty figures") and cite.matches_notes("damage", "homes damaged")
    assert not cite.matches_notes("the Red Cross offices", "a smaller crossing")          # word endings are not over-cut
    assert not cite.matches_notes("the Red Cross", "red lines") and cite.matches_notes("the Red Cross", "Red Cross staff")
    s3.save_notes(4, "Why do the accounts differ? What do residents say?", "typed")          # cue words mark whole groups
    hits = {o["kind"] for o in s3.options(4) if o["matches_notes"]}
    assert hits == {"conflict", "post"}


def test_independence_says_when_an_outlet_has_no_owner_entered(tmp_path):
    s3 = _stage3(tmp_path)
    opts = {(o["kind"], o["text"]): o for o in s3.options(4)}
    ferry = opts[("agreed", "The ferry stopped for a day")]
    assert ferry["label_suggested"] == "two_plus_independent" and ferry["detail"]["owners_missing"] == ["Herald"]
    assert opts[("agreed", "Two shelters opened")]["detail"]["owners_missing"] == []     # both owners entered


def test_sources_keep_their_numbers_and_removed_ones_block_checked(tmp_path):
    s3 = _stage3(tmp_path)
    s3.save_notes(4, "The storm's damage and the shelters.", "typed")
    keys = [o["key"] for o in s3.options(4)]
    assert s3.add_source(4, keys[0])["n"] == 1 and s3.add_source(4, keys[1])["n"] == 2
    s3.remove_source(4, 1)
    assert s3.add_source(4, keys[2])["n"] == 3          # a removed number is not given to another source
    assert s3.add_source(4, keys[0])["n"] == 1          # using it again brings back the same number
    s3.remove_source(4, 2)
    s3.save_plan(4, "story", None)
    s3.save_version(4, "story", "Headline\n\nA fact [2].", "typed")
    with pytest.raises(ValueError, match="removed"):
        s3.mark_checked(4, "story")
    with pytest.raises(ValueError):
        s3.save_plan(4, "both", None)                    # say who writes the story
    with pytest.raises(ValueError):
        s3.can_draft_story(4)                            # the person writes a story they chose alone
    assert s3.save_version(4, "story", "Headline\n\nA fact [2].", "typed")["unchanged"]
    entries = s3.record.entries()
    assert {e["who"] for e in entries} == {"Ada (ada)"}


class PickModels:
    """Models already set up, and a note of which model each call named."""
    def __init__(self):
        self.calls = []

    def info(self):
        return {"tasks": {"fact_sheet": "builtin/qwen3-4b-2507"},
                "choices": [{"id": "builtin/qwen3-4b-2507", "how": "named in Settings"},
                            {"id": "ollama/llama3.1:8b", "how": "named in Settings"}]}

    def chat(self, task, system, user, **k):
        self.calls.append((task, k.get("model")))
        return {"text": '{"headline": "Storm", "summary": {"text": "Two shelters opened.", "sources": [1]}, "facts": []}',
                "model": k.get("model") or "builtin/qwen3-4b-2507"}


def test_whoever_writes_picks_the_model_from_those_set_up(tmp_path):
    s3 = _stage3(tmp_path)
    s3.models = PickModels()
    s3.save_notes(4, "The shelters.", "typed")
    s3.add_source(4, s3.options(4)[0]["key"])
    s3.save_plan(4, "factsheet", None)
    with pytest.raises(ValueError, match="not set up"):
        s3.pick_model(4, "fact_sheet", "anthropic/claude-anything")
    with pytest.raises(ValueError, match="fact sheet or the story draft"):
        s3.pick_model(4, "writing_check", "ollama/llama3.1:8b")
    s3.fact_sheet(4)                                              # no pick: Settings' choice (the gateway's default)
    assert s3.pick_model(4, "fact_sheet", "ollama/llama3.1:8b")["fact_sheet"]["by"] == "Ada (ada)"
    s3.fact_sheet(4)
    s3.pick_model(4, "fact_sheet", "")                            # back to the Settings choice
    s3.fact_sheet(4)
    assert s3.models.calls == [("fact_sheet", None), ("fact_sheet", "ollama/llama3.1:8b"), ("fact_sheet", None)]
    assert [e["details"]["model"] for e in s3.record.entries() if e["action"] == "model_picked"] == ["the Settings choice", "ollama/llama3.1:8b"]   # newest first


def test_the_export_opens_once_every_text_is_checked(tmp_path):
    s3 = _stage3(tmp_path)
    assert s3.export_blockers(4) == ["Choose what to write first (step 3)."]
    s3.save_notes(4, "The shelters.", "typed")
    s3.add_source(4, s3.options(4)[0]["key"])
    s3.save_plan(4, "both", "person")
    assert s3.export_blockers(4) == ["The fact sheet is not written yet.", "The story is not written yet."]
    s3.save_version(4, "story", "Headline\n\nTwo shelters opened [1].\n", "typed")
    s3.save_version(4, "factsheet", "# Storm\n\n- Two shelters opened [1].\n", "typed")
    s3.mark_checked(4, "story")
    with pytest.raises(ValueError, match="fact sheet is not checked yet"):
        s3.export(4, "md")
    s3.mark_checked(4, "factsheet")
    assert s3.export_blockers(4) == [] and "DRAFT" in s3.export(4, "md")["content"]
    s3.save_version(4, "story", "Headline\n\nTwo shelters opened for families [1].\n", "typed")
    assert s3.export_blockers(4) == ["The story has changed since it was checked."]


def test_the_fact_sheet_keeps_only_items_with_real_sources():
    body = Stage3.render_fact_sheet({"headline": "Storm", "summary": {"text": "It flooded", "sources": [1, "2", 99]},
                                     "facts": [{"text": "Two shelters opened.", "sources": [1]}, {"text": "Invented", "sources": [7]},
                                               {"text": "Also invented", "sources": []}],
                                     "differences": [{"topic": "Homes", "accounts": [{"says": "BBC News says 300", "sources": [2]}]}],
                                     "on_social_media": [{"text": "A video shows the quay", "sources": [3]}],
                                     "open_questions": ["Who warned people?"]}, {1, 2, 3})
    assert body.splitlines()[0] == "# Storm" and "It flooded [1][2]." in body and "Two shelters opened [1]." in body
    assert "Invented" not in body and "[7]" not in body and "[99]" not in body
    assert "- **Homes**: BBC News says 300 [2]." in body and "## Open questions\n- Who warned people?" in body
    assert cite.citation_check(body, [{"n": n, "label": "two_plus_independent", "text": "", "refs": []} for n in (1, 2, 3)])["errors"] == []
    # where outlets differ on a chosen point, the accounts come from Stage 1's comparison, each with its outlet's name
    conflict = {"n": 2, "kind": "conflict", "text": "Homes damaged", "detail": {"versions": [
        {"outlet_name": "BBC News", "says": "300 homes"}, {"outlet_name": "Herald", "says": "3,000 homes."},
        {"outlet_name": "Courier", "says": "not specified"}]}}
    body = Stage3.render_fact_sheet({"differences": [{"topic": "Homes", "accounts": [{"says": "300 homes", "sources": [2]}]},
                                                     {"topic": "Timing", "accounts": [{"says": "Friday", "sources": [1]}]}]},
                                    {1, 2}, [conflict])
    assert "- **Homes damaged**: BBC News: 300 homes; Herald: 3,000 homes [2]." in body
    assert "Courier" not in body and "**Homes**" not in body and "- **Timing**: Friday [1]." in body


# ------------------------------------------------------------------ Stage 2's platforms

@pytest.mark.parametrize("url, expected", [
    ("https://www.youtube.com/watch?v=abc", ("youtube", None)),
    ("https://youtu.be/abc", ("youtube", None)),
    ("https://www.youtube.com/@harbourcam/videos", ("youtube", "@harbourcam")),
    ("https://www.instagram.com/p/Cxyz/", ("instagram", None)),
    ("https://www.instagram.com/harbourwatch/p/Cxyz/", ("instagram", "@harbourwatch")),
    ("https://www.instagram.com/stories/quaywatch/123/", ("instagram", "@quaywatch")),
    ("https://www.facebook.com/HarbourCouncil/posts/123", ("facebook", "HarbourCouncil")),
    ("https://m.facebook.com/permalink.php?story_fbid=1&id=2", ("facebook", None)),
    ("https://www.reddit.com/r/harbour/comments/abc/flood/", ("reddit", None)),
    ("https://old.reddit.com/user/quaywatch", ("reddit", "u/quaywatch")),
    ("https://x.com/harbourwatch/status/1", ("x", "@harbourwatch")),
    ("https://www.tiktok.com/@quay/video/1", ("tiktok", "@quay")),
])
def test_each_platform_and_its_author_from_the_address(url, expected):
    assert platform_and_handle(url) == expected


def test_each_platform_opens_its_own_window(tmp_path):
    from v2.clavis import BuiltInClavis, clavis_dir
    if clavis_dir() is None:
        pytest.skip("Clavis's files are not here (git submodule update --init)")
    c = BuiltInClavis(tmp_path / "clavis")
    made, closed = [], []

    class Win:
        def __init__(self, title):
            self.title = title
            self.events = type("E", (), {"loaded": type("H", (), {"__iadd__": lambda s, f: s})()})()

        def evaluate_js(self, code):
            pass

        def destroy(self):
            closed.append(self.title)

    def create_window(title, url, **kw):
        made.append(title)
        return Win(title)
    from v2.clavis import _load
    c.research = _load("othello_clavis_research", clavis_dir() / "platforms" / "desktop" / "research.py")
    c.attach_window(type("W", (), {"create_window": staticmethod(create_window)}))
    cap = lambda p: {"to": "http://127.0.0.1:1/c", "key": "k", "app": "Othello", "platform": p}
    assert c.browse("https://x.com/search?q=a", cap("x")) and c.browse("https://www.youtube.com/results?search_query=a", cap("youtube"))
    assert made == ["X · research for Othello", "YouTube · research for Othello"] and closed == []    # both stay open
    assert c.browse("https://x.com/search?q=b", cap("x"))
    assert closed == ["X · research for Othello"]                                                    # only X's is replaced


def test_stage2s_search_addresses_are_each_platforms_own():
    from v2.stage2.helper import SEARCH
    assert set(SEARCH) == {"x", "tiktok", "youtube", "instagram", "facebook", "reddit"}
    hosts = {k: __import__("urllib.parse").parse.urlsplit(v).hostname for k, v in SEARCH.items()}
    assert hosts == {"x": "x.com", "tiktok": "www.tiktok.com", "youtube": "www.youtube.com", "instagram": "www.instagram.com",
                     "facebook": "www.facebook.com", "reddit": "www.reddit.com"}


# ------------------------------------------------------------------ accounts

def test_accounts_keep_only_hashes_and_slow_down_guessing(tmp_path, monkeypatch):
    from v2 import accounts as A
    monkeypatch.setattr(A.time, "sleep", lambda s: None)
    acc = A.Accounts(tmp_path)
    assert not acc.any()
    admin = acc.create("ada", "Ada Writer", "long password", "admin")
    assert admin == {**admin, "username": "ada", "role": "admin"} and "password_hash" not in admin
    assert "long password" not in (tmp_path / "accounts.json").read_text()
    assert (tmp_path / "accounts.json").stat().st_mode & 0o777 == 0o600
    with pytest.raises(ValueError):
        acc.create("ADA", "x", "long password")          # names are unique, whatever the case
    with pytest.raises(ValueError):
        acc.create("bo", "Bo", "short")
    acc.create("bo", "Bo", "another password")
    assert acc.check("ada", "long password")["name"] == "Ada Writer"
    for _ in range(5):
        assert acc.check("bo", "wrong") is None
    with pytest.raises(PermissionError):
        acc.check("bo", "another password")             # five wrong passwords: wait
    acc.change_password("ada", "long password", "a new password")
    assert acc.check("ada", "a new password") and acc.check("ada", "long password") is None
    with pytest.raises(ValueError):
        acc.remove("ada")                                # the last admin stays
    acc.remove("bo")
    assert [u["username"] for u in acc.list()] == ["ada"]


def test_only_an_admin_changes_settings(tmp_path):
    from v2.host import Host
    host = Host(tmp_path, builtin_clavis=False)
    host.shell.serve(0)
    import urllib.request

    def call(path, body=None):
        req = urllib.request.Request(f"http://127.0.0.1:{host.shell.port}{path}", data=None if body is None else json.dumps(body).encode(),
                                     headers={"X-Token": host.shell.token, "Content-Type": "application/json"}, method="GET" if body is None else "POST")
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=10) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())
    assert call("/api/settings")[0] == 401
    host.accounts.create("ada", "Ada", "long password", "admin")
    host.accounts.create("bo", "Bo", "long password", "editor")
    assert call("/api/account/signin", {"username": "bo", "password": "nope"})[0] == 403
    assert call("/api/account/signin", {"username": "bo", "password": "long password"})[0] == 200
    assert call("/api/settings")[0] == 200
    code, out = call("/api/settings", {"models": {}})
    assert code == 403 and "admin" in out["error"]
    assert call("/api/accounts", {"username": "cy", "name": "Cy", "password": "long password"})[0] == 403
    call("/api/account/signout", {})
    assert call("/api/account/signin", {"username": "ada", "password": "long password"})[0] == 200
    assert call("/api/settings", {"models": {}})[0] == 200
    assert call("/api/accounts", {"username": "cy", "name": "Cy", "password": "long password"})[0] == 200
    who = {e["who"] for e in host.record.entries() if e["action"] == "profile_saved"}
    assert who == {"Ada (ada)"}
