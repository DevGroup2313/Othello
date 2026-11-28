"""Regression tests from running Othello against a real local model (qwen3 0.6B
behind llama-cpp-python's OpenAI-compatible server)."""

import json

import httpx
import numpy as np
import pytest

from othello.clustering import run_clustering
from othello.models import ModelError, extract_items
from othello.models.providers import OpenAICompatProvider, check_vectors
from othello.netguard import make_client
from othello.processing.translate import run_translation

from .fakes import FakeProvider, factory_for
from .test_events_social import load_articles, ARTICLES
from .test_processing import add_items, with_settings

# The exact reply the small model gave: the list is closed after the first item.
BROKEN_REPLY = ('{"items": [{"id": 1, "source_language": "es", "translation": "Storm flooded the Portsmouth port"}], '
                '{"id": 2, "source_language": "es", "translation": "Rapid water rising in the Portsmouth harbor"}, '
                '{"id": 3, "source_language": "en", "translation": "Parliament finally passed the budget tonight"}]}')


def test_extract_items_recovers_from_a_broken_list():
    items = extract_items(BROKEN_REPLY)
    assert [i["id"] for i in items] == [1, 2, 3]
    assert items[1]["translation"] == "Rapid water rising in the Portsmouth harbor"


def test_extract_items_normal_and_nested_replies():
    good = json.dumps({"items": [{"id": 1, "entities": [{"name": "Portsmouth", "type": "place"}]}, {"id": 2, "entities": []}]})
    assert [i["id"] for i in extract_items(good)] == [1, 2]
    assert extract_items("<think>hmm</think>```json\n" + good + "\n```")[0]["entities"][0]["name"] == "Portsmouth"
    with pytest.raises(ModelError):
        extract_items("no json at all")


def test_translation_uses_every_item_from_a_broken_reply(db, admin, profile):
    add_items(db, [{"headline": "Tormenta inunda el puerto", "language": "es"},
                   {"headline": "El agua sube rápido en el puerto", "language": "es"},
                   {"headline": "Parliament finally passed the budget tonight"}])
    stats = run_translation(db, profile=profile, user=admin, factory=factory_for(FakeProvider(lambda c: BROKEN_REPLY)))
    assert stats["translated"] == 2 and stats["failed"] == 0
    # The third came back unchanged: it was already in the working language.
    assert stats["not_needed"] == 1


def test_word_level_embeddings_are_rejected_with_a_clear_message():
    with pytest.raises(ModelError, match="one vector per word"):
        check_vectors([[[0.1, 0.2], [0.3, 0.4]]], 1, "The server")
    with pytest.raises(ModelError, match="different lengths"):
        check_vectors([[0.1, 0.2], [0.3]], 2, "The server")

    def handler(request):
        return httpx.Response(200, json={"data": [{"index": 0, "embedding": [[0.1] * 4, [0.2] * 4]}]})

    provider = OpenAICompatProvider("http://127.0.0.1:8080/v1", api_key=None, offline=True,
                                    client=make_client(offline=True, transport=httpx.MockTransport(handler)))
    with pytest.raises(ModelError, match="one vector per word"):
        provider.embed(model="qwen3-0.6b", texts=["a"])


class TokenLevelEmbedder(FakeProvider):
    def embed(self, *, model, texts):
        raise ModelError("The server returned one vector per word instead of one per headline.")


def test_clustering_falls_back_instead_of_crashing(db, admin, profile):
    ids = load_articles(db, admin, ARTICLES[:3])
    prof = with_settings(profile, {"thresholds": {"cluster_tfidf_threshold": 0.25}})
    stats = run_clustering(db, profile=prof, user=admin, factory=factory_for(TokenLevelEmbedder()))
    assert stats["similarity"] == "TF-IDF word similarity" and "one vector per word" in stats["errors"][0]
    assert stats["new_events"] >= 1


def test_damaged_stored_vectors_are_ignored(db, admin, profile):
    ids = load_articles(db, admin, ARTICLES[:2])
    # A vector saved with the wrong size (what the word-level reply produced before the fix).
    db.execute("INSERT INTO embeddings (item_id, model, dim, vector, text_hash, created_at) VALUES (?, ?, ?, ?, ?, ?)",
               (ids[0], "builtin/qwen3-embedding-0.6b", 8, np.zeros((8, 4), dtype=np.float32).tobytes(), "x", "2026-11-27T00:00:00Z"))
    fake = FakeProvider(vocabulary=["storm", "harbour", "budget"])
    stats = run_clustering(db, profile=profile, user=admin, factory=factory_for(fake))
    assert stats["similarity"].startswith("embeddings") and not stats["errors"]
    dims = {r[0] for r in db.execute("SELECT dim FROM embeddings")}
    assert dims == {3}
