import json
from types import SimpleNamespace

import httpx
import pytest

from othello.models import ChatResult, ModelBlocked, ModelError, ModelRefusal, extract_json
from othello.models.pricing import estimate_cost
from othello.models.providers import AnthropicProvider, GeminiProvider, OllamaProvider, OpenAICompatProvider
from othello.models.service import ModelService, month_spend
from othello.netguard import make_client
from othello.settings import set_app_setting

from .fakes import FakeProvider, factory_for


def client_for(handler, offline=False):
    return make_client(offline=offline, transport=httpx.MockTransport(handler))


def test_extract_json_tolerates_wrapping():
    assert extract_json('```json\n{"a": 1}\n```') == {"a": 1}
    assert extract_json('<think>hmm {"no": 0}</think>Here you go: {"a": [1, 2]} thanks') == {"a": [1, 2]}
    with pytest.raises(ModelError):
        extract_json("no json here")


def test_ollama_chat_request_and_reply():
    seen = []

    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": [{"name": "qwen3:8b", "digest": "abcdef1234567890"}]})
        body = json.loads(request.content)
        seen.append(body)
        return httpx.Response(200, json={"model": "qwen3:8b", "message": {"role": "assistant",
                              "content": "<think>plan</think>{\"items\": []}"}, "prompt_eval_count": 12,
                              "eval_count": 7, "done_reason": "stop"})

    provider = OllamaProvider("http://127.0.0.1:11434", offline=True, client=client_for(handler, offline=True))
    result = provider.chat(model="qwen3:8b", system="sys", user="hi", json_schema={"type": "object"},
                           temperature=0.2, max_tokens=100)
    assert result.text == '{"items": []}' and result.input_tokens == 12 and result.output_tokens == 7
    assert result.model_version == "digest abcdef123456"
    body = seen[0]
    assert body["stream"] is False and body["think"] is False and body["format"] == {"type": "object"}
    assert body["options"] == {"num_ctx": 8192, "temperature": 0.2, "num_predict": 100}
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    assert provider.is_local


def test_ollama_retries_without_think_setting():
    bodies = []

    def handler(request):
        if request.url.path == "/api/tags":
            return httpx.Response(200, json={"models": []})
        body = json.loads(request.content)
        bodies.append(body)
        if "think" in body:
            return httpx.Response(400, json={"error": "model does not support thinking"})
        return httpx.Response(200, json={"model": "m", "message": {"content": "ok"}})

    provider = OllamaProvider("http://localhost:11434", offline=False, client=client_for(handler))
    assert provider.chat(model="m", system="s", user="u").text == "ok"
    assert "think" in bodies[0] and "think" not in bodies[1]


def test_ollama_embed_and_unreachable():
    def handler(request):
        if request.url.path == "/api/embed":
            assert json.loads(request.content)["input"] == ["a", "b"]
            return httpx.Response(200, json={"model": "bge-m3", "embeddings": [[1, 0], [0, 1]]})
        return httpx.Response(200, json={"models": []})

    provider = OllamaProvider("http://127.0.0.1:11434", offline=False, client=client_for(handler))
    assert provider.embed(model="bge-m3", texts=["a", "b"]).vectors == [[1, 0], [0, 1]]

    def down(request):
        raise httpx.ConnectError("refused")

    provider = OllamaProvider("http://127.0.0.1:11434", offline=False, client=client_for(down))
    with pytest.raises(ModelError, match="Is it running"):
        provider.chat(model="m", system="s", user="u")


def test_openai_official_and_local_bodies():
    bodies = []

    def handler(request):
        bodies.append((request.url.host, dict(request.headers), json.loads(request.content)))
        return httpx.Response(200, json={"model": "gpt-x", "choices": [{"message": {"content": "{}"},
                              "finish_reason": "stop"}], "usage": {"prompt_tokens": 9, "completion_tokens": 3}})

    official = OpenAICompatProvider("https://api.openai.com/v1", api_key="sk-test", offline=False, name="openai",
                                    client=client_for(handler))
    result = official.chat(model="gpt-x", system="s", user="u", json_schema={"type": "object"},
                           temperature=0.3, max_tokens=50)
    host, headers, body = bodies[-1]
    assert headers["authorization"] == "Bearer sk-test" and "temperature" not in body
    assert body["max_completion_tokens"] == 50 and body["response_format"]["type"] == "json_schema"
    assert result.input_tokens == 9 and not official.is_local
    local = OpenAICompatProvider("http://127.0.0.1:8080/v1", api_key=None, offline=True, client=client_for(handler, True))
    local.chat(model="llama", system="s", user="u", json_schema={"type": "object"}, temperature=0.3, max_tokens=50)
    _, headers, body = bodies[-1]
    assert body["temperature"] == 0.3 and body["max_tokens"] == 50 and "response_format" not in body
    assert "authorization" not in headers and local.is_local
    with pytest.raises(ModelBlocked):
        OpenAICompatProvider("https://api.openai.com/v1", api_key=None, offline=False)


def test_openai_embeddings_sorted_by_index():
    def handler(request):
        return httpx.Response(200, json={"data": [{"index": 1, "embedding": [0, 1]}, {"index": 0, "embedding": [1, 0]}],
                                         "model": "text-embedding-3-small", "usage": {"prompt_tokens": 4}})

    provider = OpenAICompatProvider("https://api.openai.com/v1", api_key="k", offline=False, client=client_for(handler))
    assert provider.embed(model="text-embedding-3-small", texts=["a", "b"]).vectors == [[1, 0], [0, 1]]


def test_gemini_chat_and_embed():
    def handler(request):
        assert request.headers["x-goog-api-key"] == "g-key"
        body = json.loads(request.content)
        if request.url.path.endswith(":generateContent"):
            assert body["systemInstruction"]["parts"][0]["text"] == "sys"
            assert body["generationConfig"]["responseMimeType"] == "application/json"
            return httpx.Response(200, json={"candidates": [{"content": {"parts": [
                {"text": "thinking...", "thought": True}, {"text": '{"ok": true}'}]}, "finishReason": "STOP"}],
                "usageMetadata": {"promptTokenCount": 20, "candidatesTokenCount": 5, "thoughtsTokenCount": 7},
                "modelVersion": "gemini-3.8-flash-001"})
        assert request.url.path.endswith(":batchEmbedContents")
        assert body["requests"][0]["model"] == "models/gemini-embedding-001"
        return httpx.Response(200, json={"embeddings": [{"values": [0.1, 0.2]}]})

    provider = GeminiProvider(api_key="g-key", offline=False, client=client_for(handler))
    result = provider.chat(model="gemini-3.8-flash", system="sys", user="u", json_schema={"type": "object"})
    assert result.text == '{"ok": true}' and result.output_tokens == 12 and result.model_version == "gemini-3.8-flash-001"
    assert provider.embed(model="gemini-embedding-001", texts=["x"]).vectors == [[0.1, 0.2]]


def test_gemini_blocked_and_offline():
    provider = GeminiProvider(api_key="k", offline=False, client=client_for(
        lambda r: httpx.Response(200, json={"promptFeedback": {"blockReason": "SAFETY"}})))
    with pytest.raises(ModelRefusal):
        provider.chat(model="m", system="s", user="u")
    offline = GeminiProvider(api_key="k", offline=True, client=client_for(lambda r: httpx.Response(200), offline=True))
    with pytest.raises(ModelBlocked):
        offline.chat(model="m", system="s", user="u")


class FakeAnthropicClient:
    def __init__(self, response):
        self.kwargs = None
        outer = self

        class _Messages:
            def create(self, **kwargs):
                outer.kwargs = kwargs
                return response

        self.beta = SimpleNamespace(messages=_Messages())


def _claude_response(stop_reason="end_turn", text='{"items": []}'):
    return SimpleNamespace(
        stop_reason=stop_reason, stop_details=SimpleNamespace(category="cyber") if stop_reason == "refusal" else None,
        content=[SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text=text)],
        usage=SimpleNamespace(input_tokens=30, output_tokens=10), model="claude-opus-5-5")


def test_anthropic_request_shape():
    fake = FakeAnthropicClient(_claude_response())
    provider = AnthropicProvider(api_key="k", offline=False, client=fake)
    result = provider.chat(model="claude-opus-5-5", system="sys", user="u", json_schema={"type": "object"},
                           temperature=0.7, effort="low")
    assert result.text == '{"items": []}' and result.input_tokens == 30
    kw = fake.kwargs
    assert kw["fallbacks"] == "default" and kw["betas"] == ["server-side-fallback-2026-07-01"]
    assert kw["output_config"] == {"effort": "low", "format": {"type": "json_schema", "schema": {"type": "object"}}}
    assert "temperature" not in kw and kw["system"] == "sys" and kw["max_tokens"] == 16000


def test_anthropic_refusal_and_offline():
    provider = AnthropicProvider(api_key="k", offline=False, client=FakeAnthropicClient(_claude_response("refusal")))
    with pytest.raises(ModelRefusal, match="cyber"):
        provider.chat(model="claude-opus-5-5", system="s", user="u")
    fake = FakeAnthropicClient(_claude_response())
    with pytest.raises(ModelBlocked):
        AnthropicProvider(api_key="k", offline=True, client=fake).chat(model="claude-opus-5-5", system="s", user="u")
    assert fake.kwargs is None
    with pytest.raises(ModelBlocked, match="No Anthropic API key"):
        AnthropicProvider(api_key=None, offline=False).chat(model="claude-opus-5-5", system="s", user="u")


def test_cost_estimates():
    assert estimate_cost("anthropic", "claude-opus-5-5", 1_000_000, 1_000_000, is_local=False) == 24.0
    assert estimate_cost("ollama", "qwen3:8b", 10**6, 10**6, is_local=True) == 0.0
    assert estimate_cost("gemini", "gemini-3.8-flash", 10, 10, is_local=False) is None
    assert estimate_cost("gemini", "gemini-3.8-flash", 10**6, 0, is_local=False,
                         overrides={"gemini/gemini-3.8-flash": [0.5, 2.0]}) == 0.5


class ApiFake(FakeProvider):
    def chat(self, **kwargs):
        result = super().chat(**kwargs)
        return ChatResult(text=result.text, model="claude-opus-5-5", input_tokens=1_000_000, output_tokens=0)


def test_service_records_calls_and_enforces_cap(db, admin):
    fake = ApiFake(lambda c: "{}", is_local=False)
    spec = {"provider": "anthropic", "model": "claude-opus-5-5"}
    with ModelService(db, user=admin, factory=factory_for(fake)) as service:
        result = service.chat("draft", spec, system="s", user_text="u")
    call = db.execute("SELECT * FROM model_calls WHERE id = ?", (result.model_call_id,)).fetchone()
    assert call["status"] == "ok" and call["cost_usd"] == 4.0 and call["is_local"] == 0
    assert month_spend(db) == 4.0
    set_app_setting(db, "spending", {"monthly_cap_usd": 3.0}, admin)
    with ModelService(db, user=admin, factory=factory_for(fake)) as service:
        with pytest.raises(ModelBlocked, match="cap"):
            service.chat("draft", spec, system="s", user_text="u")
    assert db.execute("SELECT status FROM model_calls ORDER BY id DESC").fetchone()[0] == "blocked"
    local = FakeProvider(lambda c: "{}", is_local=True)
    with ModelService(db, user=admin, factory=factory_for(local)) as service:
        assert service.chat("draft", {"provider": "ollama", "model": "m"}, system="s", user_text="u").text == "{}"


# ---------------------------------------------------------------- words as they are written

def _sse(*events):
    return "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"


def test_openai_compatible_server_streams():
    def handler(request):
        assert json.loads(request.content)["stream"] is True
        return httpx.Response(200, text=_sse({"model": "m-1", "choices": [{"delta": {"content": "<think>hm"}}]},
                                             {"choices": [{"delta": {"content": "</think>Two "}}]},
                                             {"choices": [{"delta": {"content": "words"}, "finish_reason": "stop"}]}))
    p = OpenAICompatProvider("http://127.0.0.1:1/v1", api_key=None, offline=False, client=httpx.Client(transport=httpx.MockTransport(handler)))
    seen = []
    r = p.chat(model="m", system="s", user="u", on_text=seen.append)
    assert r.text == "Two words" and r.model == "m-1"
    assert [t for t in seen if t] == ["Two ", "Two words"] or [t.strip() for t in seen if t.strip()] == ["Two", "Two words"]


def test_ollama_streams():
    lines = [{"model": "q", "message": {"content": "One "}, "done": False}, {"model": "q", "message": {"content": "two"}, "done": False},
             {"model": "q", "message": {"content": ""}, "done": True, "done_reason": "stop"}]
    p = OllamaProvider("http://127.0.0.1:1", offline=False, client=httpx.Client(transport=httpx.MockTransport(
        lambda request: httpx.Response(200, text="\n".join(json.dumps(x) for x in lines)))))
    seen = []
    assert p.chat(model="q", system="s", user="u", on_text=seen.append).text == "One two"
    assert [t.strip() for t in seen][-1] == "One two" and len(seen) >= 2


def test_anthropic_streams():
    class Live:
        text_stream = iter(["One ", "two"])

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def get_final_message(self):
            return SimpleNamespace(stop_reason="end_turn", model="claude-haiku-4-5", content=[SimpleNamespace(type="text", text="One two")],
                                   usage=SimpleNamespace(input_tokens=1, output_tokens=2), stop_details=None)
    asked = {}
    client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=lambda **kw: asked.update(kw) or Live())))
    seen = []
    r = AnthropicProvider(api_key="k", offline=False, client=client).chat(model="claude-haiku-4-5", system="s", user="u", on_text=seen.append)
    assert r.text == "One two" and seen[-1] == "One two" and len(seen) == 2 and asked["model"] == "claude-haiku-4-5"
