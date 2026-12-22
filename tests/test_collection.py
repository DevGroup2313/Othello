import json

import httpx
import pytest

from othello import audit
from othello.collect import collect, import_items
from othello.collectors.gdelt import build_params, build_query, fetch_gdelt, parse_seendate
from othello.collectors.importers import parse_rows, read_csv, social_record
from othello.collectors.rss import fetch_rss, parse_feed
from othello.ingest import ingest_records
from othello.netguard import make_client
from othello.runs import get_run
from othello.settings import set_app_setting
from othello.sources import create_source, get_source, sources_for_profile

from .conftest import fixture_text, mock_client_factory


def test_parse_rss_keeps_metadata_only():
    result = parse_feed(fixture_text("sample_rss.xml"))
    assert len(result.records) == 4 and result.skipped == 1
    first = result.records[0]
    assert first["published_at"] == "2026-11-27T07:15:00Z"  # +0100 converted to UTC
    assert first["language"] == "en"
    assert first["outlet_name"] == "Harbour Gazette"
    assert "description" not in first and "summary" not in first
    assert result.records[1]["headline"] == "Mayor orders evacuation of low-lying streets"
    assert result.records[3]["published_at"] is None and result.records[3]["time_source"] == "fetch"


def test_parse_atom_feed_language():
    result = parse_feed(fixture_text("sample_atom.xml"))
    assert len(result.records) == 1
    assert result.records[0]["language"] == "es"
    assert result.records[0]["published_at"] == "2026-11-27T09:30:00Z"


def test_fetch_rss_uses_etag():
    calls = []

    def handler(request):
        calls.append(dict(request.headers))
        if request.headers.get("if-none-match") == '"v1"':
            return httpx.Response(304, headers={"ETag": '"v1"'})
        return httpx.Response(200, headers={"ETag": '"v1"'}, content=fixture_text("sample_rss.xml").encode())

    with make_client(offline=False, transport=httpx.MockTransport(handler)) as client:
        first = fetch_rss({"url": "https://feed.example/rss", "config": {}}, client)
        assert len(first.records) == 4 and first.state["etag"] == '"v1"'
        second = fetch_rss({"url": "https://feed.example/rss", "config": first.state}, client)
        assert second.not_modified and second.records == []


def test_gdelt_query_and_params():
    cfg = {"keywords": '"flood" OR storm', "country": "United Kingdom", "language": "English"}
    assert build_query(cfg) == '"flood" OR storm sourcecountry:unitedkingdom sourcelang:english'
    params = build_params({**cfg, "max_records": 900})
    assert params["maxrecords"] == "250" and params["mode"] == "ArtList" and params["format"] == "json"
    with pytest.raises(ValueError):
        build_params({})


def test_parse_seendate():
    assert parse_seendate("20261128T143000Z") == "2026-11-28T14:30:00Z"
    assert parse_seendate("2026-11-28T14:30:00Z") == "2026-11-28T14:30:00Z"
    assert parse_seendate("") is None


def test_fetch_gdelt_retries_after_rate_limit_reply():
    replies = [
        httpx.Response(200, text="Please limit requests to one every 5 seconds or contact ..."),
        httpx.Response(200, json={"articles": [
            {"url": "https://diario.example/a", "title": "Tormenta en el puerto", "seendate": "20261127T091500Z",
             "domain": "diario.example", "language": "Spanish", "sourcecountry": "Spain"},
            {"url": "", "title": "missing link"},
        ]}),
    ]
    sleeps = []
    clock = iter(range(0, 1000, 10))

    def handler(request):
        assert request.url.params["mode"] == "ArtList"
        return replies.pop(0)

    with make_client(offline=False, transport=httpx.MockTransport(handler)) as client:
        result = fetch_gdelt({"config": {"keywords": "tormenta"}}, client, sleep=sleeps.append,
                             clock=lambda: float(next(clock)))
    assert result.error is None and len(result.records) == 1 and result.skipped == 1
    rec = result.records[0]
    assert rec["published_at"] == "2026-11-27T09:15:00Z"
    assert rec["published_at_approx"] is True and rec["time_source"] == "gdelt_seen"
    assert rec["language"] == "es" and rec["country"] == "Spain"
    assert 6.0 in sleeps


def test_fetch_gdelt_empty_reply():
    with make_client(offline=False, transport=httpx.MockTransport(lambda r: httpx.Response(200, text="{}"))) as c:
        result = fetch_gdelt({"config": {"keywords": "x"}}, c, sleep=lambda s: None)
    assert result.records == [] and result.error is None


def test_ingest_exact_dedup_and_raw_storage(db):
    source = {"id": None, "kind": "rss", "name": "Harbour Gazette", "owner_group": "Gazette Group"}
    records = parse_feed(fixture_text("sample_rss.xml")).records
    stats = ingest_records(db, source=source, records=records, run_id=None)
    assert stats["new"] == 3 and stats["duplicates"] == 1 and stats["rejected"] == 0
    rows = db.execute("SELECT * FROM items ORDER BY id").fetchall()
    assert rows[0]["headline"] == "Storm floods harbour district as river bursts banks"  # suffix removed
    assert rows[0]["url_clean"] == "https://harbourgazette.example/news/storm-floods"
    undated = [r for r in rows if r["headline"] == "Item without a date"][0]
    assert undated["time_source"] == "fetch" and undated["published_at_approx"] == 1
    outcomes = [r[0] for r in db.execute("SELECT outcome FROM raw_items ORDER BY id")]
    assert outcomes == ["new", "new", "exact_duplicate", "new"]
    payload = json.loads(db.execute("SELECT payload_json FROM raw_items WHERE id = 1").fetchone()[0])
    assert "Body text" not in json.dumps(payload)
    outlet = db.execute("SELECT * FROM outlets").fetchone()
    assert outlet["domain"] == "harbourgazette.example" and outlet["owner_group"] == "Gazette Group"


def test_collect_run_logs_per_source(db, admin, profile):
    create_source(db, admin, "rss", {"name": "Harbour Gazette", "url": "https://harbourgazette.example/rss"})
    create_source(db, admin, "rss", {"name": "Broken Feed", "url": "https://broken.example/rss"})

    def handler(request):
        if request.url.host == "broken.example":
            return httpx.Response(500, text="oops")
        return httpx.Response(200, content=fixture_text("sample_rss.xml").encode())

    result = collect(db, profile=profile, user=admin, trigger="manual", client_factory=mock_client_factory(handler))
    assert result["status"] == "partial" and result["new"] == 3
    assert result["errors"][0]["source"] == "Broken Feed"
    run = get_run(db, result["run_id"])
    assert {s["name"]: s["new_items"] for s in run["sources"]} == {"Broken Feed": 0, "Harbour Gazette": 3}
    assert run["finished_at"] is not None
    assert audit.query(db, stage="collection")[0]["action"] == "collection_run"


def test_collect_in_offline_mode_fetches_nothing(db, admin, profile):
    create_source(db, admin, "rss", {"name": "Harbour Gazette", "url": "https://harbourgazette.example/rss"})
    set_app_setting(db, "offline_mode", True, admin)

    def handler(request):
        raise AssertionError("no request should be made in offline mode")

    result = collect(db, profile=profile, user=admin, trigger="manual", client_factory=mock_client_factory(handler))
    assert result["status"] == "failed" and result["new"] == 0
    assert "Offline mode" in result["errors"][0]["error"]


def test_rss_feed_limit(db, admin):
    set_app_setting(db, "rss_feed_limit", 1, admin)
    create_source(db, admin, "rss", {"name": "One", "url": "https://one.example/rss"})
    with pytest.raises(ValueError, match="limit"):
        create_source(db, admin, "rss", {"name": "Two", "url": "https://two.example/rss"})


def test_gdelt_source_needs_a_filter(db, admin, profile):
    with pytest.raises(ValueError):
        create_source(db, admin, "gdelt", {"name": "Empty", "config": {}})
    src = create_source(db, admin, "gdelt", {"name": "Kenya", "config": {"country": "kenya", "timespan": "12h"}})
    assert get_source(db, src["id"])["config"]["country"] == "kenya"
    assert [s["name"] for s in sources_for_profile(db, profile)] == ["Kenya"]


def test_social_record_mapping():
    rec = social_record({"platform": "Twitter", "post_url": "https://twitter.com/a/status/9", "handle": "reporter",
                         "caption": "Water is rising fast on Quay Street", "posted_at": "2026-11-27 08:40",
                         "public_figure": "no"})
    assert rec["platform"] == "x" and rec["account_handle"] == "@reporter"
    assert rec["published_at"] == "2026-11-27T08:40:00Z" and rec["account_is_public"] is False
    with pytest.raises(ValueError):
        social_record({"platform": "tiktok", "post_url": "https://tiktok.com/@a/video/1"})


def test_import_csv_reports_row_errors(db, admin):
    csv_text = ("url;headline;published_at;outlet\n"
                "https://a.example/1;Storm floods harbour;2026-11-27T08:00:00Z;A News\n"
                "not-a-link;Bad row;;\n"
                "https://a.example/2;Second story;27/11/2026;A News\n")
    result = import_items(db, kind="article", user=admin, csv_text=csv_text)
    assert result["new"] == 2 and result["rejected"] == 1
    assert result["errors"][0]["row"] == 2
    rows, errors = parse_rows(read_csv("platform,post_url,caption\nfoo,https://x.com/a/status/1,hi\n"), "social")
    assert rows == [] and "platform" in errors[0]["error"]


# ------------------------------------------------------------------ feeds that are not feeds

RSS_OK = ("<?xml version='1.0'?><rss version='2.0'><channel><title>Harbour Gazette</title>"
          "<item><title>Storm floods harbour</title><link>https://gazette.example/1</link></item></channel></rss>")


def page_with_long_line(feed_link: str | None) -> str:
    head = ["<!DOCTYPE html>", "<html lang='en'>", "<head>", "<meta charset='utf-8'/>", "<title>News</title>",
            f"<link rel='alternate' type='application/rss+xml' href='{feed_link}'/>" if feed_link else "<meta name='x'/>",
            "</head>", "<body>", "<div>"]
    return "\n".join(head + ["<script>" + "var a=1;" * 8228 + "if(a<2&&b){}</script>", "</div></body></html>"])


def test_a_web_page_instead_of_a_feed_is_explained_and_its_feed_followed():
    import httpx
    from othello.collectors.rss import fetch_rss

    def handler(request):
        if request.url.path == "/rss.xml":
            return httpx.Response(200, text=RSS_OK, headers={"content-type": "application/rss+xml"})
        link = "/rss.xml" if request.url.host == "gazette.example" else None
        return httpx.Response(200, text=page_with_long_line(link), headers={"content-type": "text/html"})

    with httpx.Client(transport=httpx.MockTransport(handler)) as client:
        followed = fetch_rss({"url": "https://gazette.example/", "config": {}}, client)
        assert followed.error is None and followed.records[0]["headline"] == "Storm floods harbour"
        assert "https://gazette.example/rss.xml" in followed.notice
        lost = fetch_rss({"url": "https://nofeed.example/", "config": {}}, client)
    assert lost.records == [] and "sent a web page, not a news feed" in lost.error
    assert "not well-formed" not in lost.error


def test_broken_xml_is_cleaned_before_giving_up():
    from othello.collectors.rss import clean_xml, looks_like_html, read_feed
    assert clean_xml(b"<t>A \x0b & B &amp; C &#38;</t>") == b"<t>A  &amp; B &amp; C &#38;</t>"
    assert looks_like_html(b"<!DOCTYPE html><html>", {}) and not looks_like_html(b"<?xml version='1.0'?><rss>", {"content-type": "text/html"})
    hopeless, _ = read_feed(b"<?xml version='1.0'?><rss><<<", base_url="https://x.example/", source_language=None, headers={})
    assert hopeless.error.startswith("The feed is not valid XML") and "Technical detail" in hopeless.error
