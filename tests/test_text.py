from othello.text import (
    MinHasher, TfidfModel, clean_url, cosine_sparse, domain_of, fingerprint, keywords, normalize_text,
    shingles, strip_outlet_suffix, tokens,
)


def test_clean_url_removes_tracking_and_normalises():
    url = "http://www.Example.com/a/b/?utm_source=x&b=2&a=1&fbclid=zz#frag"
    assert clean_url(url) == "https://example.com/a/b?a=1&b=2"


def test_clean_url_x_and_tiktok():
    assert clean_url("https://twitter.com/SomeUser/status/12345?s=20&t=abc") == "https://x.com/i/status/12345"
    assert clean_url("https://x.com/i/web/status/12345") == "https://x.com/i/status/12345"
    assert clean_url("https://www.tiktok.com/@user/video/123?is_from_webapp=1&lang=en") == \
        "https://tiktok.com/@user/video/123"


def test_clean_url_leaves_non_web_links():
    assert clean_url("mailto:someone@example.com") == "mailto:someone@example.com"
    assert clean_url("not a url") == "not a url"


def test_domain_of():
    assert domain_of("https://www.bbc.co.uk/news/1") == "bbc.co.uk"
    assert domain_of("https://mobile.twitter.com/a/status/1") == "x.com"


def test_normalize_and_fingerprint():
    assert normalize_text("Hello, WORLD! — Test") == "hello world test"
    assert fingerprint("Storm hits coast!") == fingerprint("storm hits   coast")
    assert fingerprint("Storm hits coast") != fingerprint("Storm hits city")


def test_strip_outlet_suffix():
    assert strip_outlet_suffix("Big storm hits the coast - BBC News", ["BBC News"]) == "Big storm hits the coast"
    assert strip_outlet_suffix("Minister resigns over scandal - Reuters", [], "reuters.com") == \
        "Minister resigns over scandal"
    assert strip_outlet_suffix("Talks fail - again and again", ["BBC"]) == "Talks fail - again and again"


def test_tokens_split_scripts_without_spaces():
    assert tokens("東京で地震") == ["東京", "京で", "で地", "地震"]
    assert tokens("Storm hits") == ["storm", "hits"]


def test_keywords_drop_stopwords():
    assert keywords("The President says new tax plan will pass in 2026") == \
        ["president", "tax", "plan", "pass", "2026"]
    assert keywords("El presidente anuncia un plan", "es") == ["presidente", "anuncia", "plan"]


def test_minhash_similarity():
    hasher = MinHasher()
    a = hasher.signature(shingles("Storm floods harbour district as river bursts banks"))
    b = hasher.signature(shingles("Storm floods harbour district as river bursts its banks"))
    c = hasher.signature(shingles("Parliament passes new budget after long debate"))
    assert hasher.estimate(a, a) == 1.0
    assert hasher.estimate(a, b) > 0.6
    assert hasher.estimate(a, c) < 0.2
    assert hasher.unpack(hasher.pack(a)) == a


def test_tfidf_cosine():
    docs = [keywords("storm floods harbour"), keywords("budget passes parliament"), keywords("storm harbour damage")]
    model = TfidfModel(docs)
    v0, v1, v2 = (model.vector(d) for d in docs)
    assert abs(cosine_sparse(v0, v0) - 1.0) < 1e-9
    assert cosine_sparse(v0, v2) > cosine_sparse(v0, v1)
    assert cosine_sparse(v0, v1) == 0.0
