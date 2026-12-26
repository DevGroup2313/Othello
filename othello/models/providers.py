"""Connectors for each model provider.

Request and response shapes follow each provider's current documentation:
- Ollama: POST /api/chat and /api/embed, GET /api/tags (docs.ollama.com).
- OpenAI and OpenAI-compatible local servers: /chat/completions, /embeddings, /models.
- Claude: the official `anthropic` Python package (Messages API, beta endpoint for
  server-side refusal fallback). Current Claude models reject sampling settings
  such as temperature, so none are sent.
- Gemini: v1beta generateContent and batchEmbedContents with the x-goog-api-key header.
"""

from __future__ import annotations

import base64
import json
from contextlib import contextmanager
from typing import Callable, Iterator
from urllib.parse import urlsplit

import httpx

from ..netguard import OfflineModeError, is_local_url, make_client
from . import ChatResult, EmbedResult, ModelBlocked, ModelError, ModelRefusal, strip_thinking, visible_so_far

LOCAL_TIMEOUT = 900.0  # local models on a CPU can be slow
API_TIMEOUT = 600.0


def _error_text(response: httpx.Response) -> str:
    try:
        data = response.json()
    except ValueError:
        return response.text[:300]
    if isinstance(data, dict):
        err = data.get("error")
        if isinstance(err, dict):
            return str(err.get("message") or err)[:300]
        if err:
            return str(err)[:300]
    return str(data)[:300]


def check_vectors(vectors: list, expected: int, label: str) -> list[list[float]]:
    """Each text must get one flat list of numbers, and all lists must be the same length."""
    if len(vectors) != expected:
        raise ModelError(f"{label} returned a different number of embeddings than texts sent.")
    clean = []
    for vec in vectors:
        if not isinstance(vec, list) or not vec or not all(isinstance(x, (int, float)) for x in vec):
            raise ModelError(f"{label} returned one vector per word instead of one per headline. Choose an "
                             "embedding model (for example bge-m3), or turn on pooling in the server.")
        clean.append(vec)
    if len({len(v) for v in clean}) > 1:
        raise ModelError(f"{label} returned embeddings of different lengths.")
    return clean


class Provider:
    name = "base"
    label = "model provider"
    is_local = True

    def chat(self, *, model: str, system: str, user: str, json_schema: dict | None = None,
             temperature: float | None = None, max_tokens: int | None = None,
             effort: str | None = None, on_text: Callable[[str], None] | None = None) -> ChatResult:
        """on_text, when given, is called with everything written so far each time more of the reply arrives."""
        raise NotImplementedError

    def embed(self, *, model: str, texts: list[str]) -> EmbedResult:
        raise ModelError(f"{self.label} cannot make embeddings. Choose another provider for embeddings.")

    def vision(self, *, model: str, prompt: str, images: list[bytes], max_tokens: int | None = None) -> ChatResult:
        """Answer a prompt about one or more JPEG pictures."""
        raise ModelError(f"{self.label} cannot read pictures. Choose another provider for pictures.")

    def list_models(self) -> list[str]:
        return []

    def close(self) -> None:
        return None


class HttpProvider(Provider):
    def __init__(self, *, offline: bool, client: httpx.Client | None = None, timeout: float = API_TIMEOUT):
        self.offline = offline
        self._client = client or make_client(offline=offline, timeout=timeout)

    def close(self) -> None:
        self._client.close()

    @contextmanager
    def _plain_problems(self, host: str | None):
        """Every way a call can fail on the way, in words for a person."""
        try:
            yield
        except OfflineModeError as exc:
            raise ModelBlocked(str(exc)) from exc
        except httpx.ConnectError as exc:
            raise ModelError(f"Could not reach {self.label} at {host}. "
                             + ("Is it running?" if self.is_local else "Check the internet connection."), "network") from exc
        except httpx.TimeoutException as exc:
            raise ModelError(f"{self.label} took too long to answer.", "timeout") from exc
        except httpx.HTTPError as exc:
            raise ModelError(f"Network error while talking to {self.label}: {exc}", "network") from exc

    def _refused(self, response: httpx.Response) -> ModelError:
        code, said = response.status_code, _error_text(response)
        detail = f"{self.label} answered with HTTP {code}: {said}"
        if code == 429:
            return ModelError(f"The rate limit was reached: too many requests, or no credit left. Wait a minute and try again. ({detail})", "rate")
        if code in (401, 403):
            return ModelError(f"The API key was refused. An admin can check it in Settings, under API keys. ({detail})", "key")
        if code == 404:
            return ModelError(f"The model or the address was not found. Check both in Settings. ({detail})", "missing")
        return ModelError(detail)

    def _request(self, method: str, url: str, *, json_body: dict | None = None,
                 headers: dict | None = None) -> dict:
        with self._plain_problems(urlsplit(url).hostname):
            response = self._client.request(method, url, json=json_body, headers=headers)
        if response.status_code >= 400:
            raise self._refused(response)
        try:
            data = response.json()
        except ValueError as exc:
            raise ModelError(f"{self.label} sent a reply that is not JSON.") from exc
        if not isinstance(data, dict):
            raise ModelError(f"{self.label} sent an unexpected reply.")
        return data

    def _lines(self, url: str, *, json_body: dict, headers: dict | None = None) -> Iterator[str]:
        """The reply line by line, as the server writes it."""
        with self._plain_problems(urlsplit(url).hostname):
            with self._client.stream("POST", url, json=json_body, headers=headers) as response:
                if response.status_code >= 400:
                    response.read()
                    raise self._refused(response)
                yield from response.iter_lines()

    def _piece(self, line: str) -> dict:
        try:
            data = json.loads(line)
        except ValueError as exc:
            raise ModelError(f"{self.label} sent a reply that is not JSON.") from exc
        if not isinstance(data, dict):
            raise ModelError(f"{self.label} sent an unexpected reply.")
        if data.get("error"):   # a server that fails part way says so inside the reply
            err = data["error"]
            raise ModelError(f"{self.label} stopped part way: {str(err.get('message') if isinstance(err, dict) else err)[:300]}")
        return data


class OllamaProvider(HttpProvider):
    name = "ollama"
    label = "Ollama"

    def __init__(self, base_url: str, *, offline: bool, client: httpx.Client | None = None,
                 num_ctx: int = 8192):
        super().__init__(offline=offline, client=client, timeout=LOCAL_TIMEOUT)
        self.base_url = (base_url or "http://127.0.0.1:11434").rstrip("/")
        self.is_local = is_local_url(self.base_url)
        self.num_ctx = num_ctx
        self._digests: dict[str, str] | None = None

    def _version(self, model: str) -> str | None:
        if self._digests is None:
            try:
                data = self._request("GET", f"{self.base_url}/api/tags")
                self._digests = {m.get("name", ""): m.get("digest", "") for m in data.get("models", [])}
            except ModelError:
                self._digests = {}
        digest = self._digests.get(model) or self._digests.get(f"{model}:latest")
        return f"digest {digest[:12]}" if digest else None

    def chat(self, *, model, system, user, json_schema=None, temperature=None, max_tokens=None, effort=None, on_text=None):
        options: dict = {"num_ctx": self.num_ctx}
        if temperature is not None:
            options["temperature"] = temperature
        if max_tokens:
            options["num_predict"] = max_tokens
        body: dict = {
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "stream": on_text is not None,
            "think": False,
            "options": options,
        }
        if json_schema:
            body["format"] = json_schema
        return self._chat(body, model, on_text)

    def _ask(self, body: dict, on_text) -> dict:
        if on_text is None:
            return self._request("POST", f"{self.base_url}/api/chat", json_body=body)
        text, last = "", {}
        for line in self._lines(f"{self.base_url}/api/chat", json_body=body):
            if not line.strip():
                continue
            last = self._piece(line)
            more = (last.get("message") or {}).get("content") or ""
            if more:
                text += more
                on_text(visible_so_far(text))
        if not last.get("done"):
            raise ModelError("Ollama stopped before the answer was finished.", "network")
        return {**last, "message": {"content": text}}

    def _chat(self, body: dict, model: str, on_text=None) -> ChatResult:
        try:
            data = self._ask(body, on_text)
        except ModelError as exc:
            if "think" not in str(exc).lower() or "think" not in body:
                raise
            body.pop("think")  # older servers or models that do not accept the setting
            data = self._ask(body, on_text)
        message = data.get("message") or {}
        return ChatResult(
            text=strip_thinking(message.get("content") or ""),
            model=data.get("model") or model,
            model_version=self._version(model),
            input_tokens=data.get("prompt_eval_count"),
            output_tokens=data.get("eval_count"),
            meta={"done_reason": data.get("done_reason")},
        )

    def vision(self, *, model, prompt, images, max_tokens=None):
        options: dict = {"num_ctx": self.num_ctx}
        if max_tokens:
            options["num_predict"] = max_tokens
        body = {"model": model, "stream": False, "think": False, "options": options,
                "messages": [{"role": "user", "content": prompt,
                              "images": [base64.b64encode(i).decode("ascii") for i in images]}]}
        return self._chat(body, model)

    def embed(self, *, model, texts):
        data = self._request("POST", f"{self.base_url}/api/embed", json_body={"model": model, "input": texts})
        vectors = check_vectors(data.get("embeddings") or [], len(texts), "Ollama")
        return EmbedResult(vectors=vectors, model=data.get("model") or model,
                           model_version=self._version(model), input_tokens=data.get("prompt_eval_count"))

    def list_models(self):
        data = self._request("GET", f"{self.base_url}/api/tags")
        return sorted(m.get("name", "") for m in data.get("models", []) if m.get("name"))


class OpenAICompatProvider(HttpProvider):
    """OpenAI itself, or a local server that speaks the same protocol (llama.cpp, LM Studio, vLLM)."""

    send_schema_to_local = False   # set by Othello v2 for servers known to keep to a schema (llama.cpp)

    def __init__(self, base_url: str, *, api_key: str | None, offline: bool, name: str = "openai_compat",
                 client: httpx.Client | None = None):
        self.base_url = (base_url or "").rstrip("/")
        self.official = urlsplit(self.base_url).hostname == "api.openai.com"
        self.is_local = is_local_url(self.base_url)
        super().__init__(offline=offline, client=client, timeout=LOCAL_TIMEOUT if self.is_local else API_TIMEOUT)
        self.api_key = api_key
        self.name = name
        self.label = "OpenAI" if self.official else "the OpenAI-compatible server"
        if self.official and not api_key:
            raise ModelBlocked("No OpenAI API key is set. An admin can add one in Settings, under API keys.", "key")

    def _headers(self) -> dict:
        return {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}

    def chat(self, *, model, system, user, json_schema=None, temperature=None, max_tokens=None, effort=None, on_text=None):
        body: dict = {
            "model": model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
        }
        if self.official:
            if max_tokens:
                body["max_completion_tokens"] = max_tokens
            if json_schema:
                body["response_format"] = {"type": "json_schema",
                                           "json_schema": {"name": "othello_result", "schema": json_schema,
                                                           "strict": True}}
        else:
            if temperature is not None:
                body["temperature"] = temperature
            if max_tokens:
                body["max_tokens"] = max_tokens
            if json_schema and self.send_schema_to_local:   # opt-in (v2): llama.cpp keeps the answer to the shape
                body["response_format"] = {"type": "json_schema",
                                           "json_schema": {"name": "othello_result", "schema": json_schema}}
        if on_text is not None:
            return self._stream(body, model, on_text)
        data = self._request("POST", f"{self.base_url}/chat/completions", json_body=body, headers=self._headers())
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        if message.get("refusal"):
            raise ModelRefusal(f"The model declined: {message['refusal']}")
        usage = data.get("usage") or {}
        return ChatResult(
            text=strip_thinking(message.get("content") or ""),
            model=data.get("model") or model,
            model_version=data.get("system_fingerprint") or data.get("model"),
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
            meta={"finish_reason": choice.get("finish_reason")},
        )

    def _stream(self, body: dict, model: str, on_text) -> ChatResult:
        """The same request with "stream": the server sends "data: {...}" lines, and "data: [DONE]" at the end."""
        body["stream"] = True
        if self.official:
            body["stream_options"] = {"include_usage": True}   # older local servers may not know this one
        text, refusal, finish, first, usage = "", "", None, {}, {}
        for line in self._lines(f"{self.base_url}/chat/completions", json_body=body, headers=self._headers()):
            line = line.strip()
            if line.startswith("{"):          # a server that ignored "stream", or an error sent as plain JSON
                whole = self._piece(line)
                message = ((whole.get("choices") or [{}])[0].get("message")) or {}
                text, finish, first, usage = message.get("content") or "", "stop", whole, whole.get("usage") or {}
                refusal = message.get("refusal") or ""
                on_text(visible_so_far(text))
                break
            if not line.startswith("data:"):
                continue
            line = line[5:].strip()
            if line == "[DONE]":
                finish = finish or "stop"
                break
            data = self._piece(line)
            first = first or data
            usage = data.get("usage") or usage
            choice = (data.get("choices") or [{}])[0]
            finish = choice.get("finish_reason") or finish
            delta = choice.get("delta") or {}
            refusal += delta.get("refusal") or ""
            if delta.get("content"):
                text += delta["content"]
                on_text(visible_so_far(text))
        if refusal:
            raise ModelRefusal(f"The model declined: {refusal}")
        if finish is None:
            raise ModelError(f"{self.label} stopped before the answer was finished.", "network")
        return ChatResult(text=strip_thinking(text), model=first.get("model") or model,
                          model_version=first.get("system_fingerprint") or first.get("model"),
                          input_tokens=usage.get("prompt_tokens"), output_tokens=usage.get("completion_tokens"),
                          meta={"finish_reason": finish})

    def vision(self, *, model, prompt, images, max_tokens=None):
        content = [{"type": "text", "text": prompt}] + [
            {"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(i).decode("ascii")}}
            for i in images]
        body: dict = {"model": model, "messages": [{"role": "user", "content": content}]}
        if max_tokens:
            body["max_completion_tokens" if self.official else "max_tokens"] = max_tokens
        data = self._request("POST", f"{self.base_url}/chat/completions", json_body=body, headers=self._headers())
        choice = (data.get("choices") or [{}])[0]
        message = choice.get("message") or {}
        if message.get("refusal"):
            raise ModelRefusal(f"The model declined: {message['refusal']}")
        usage = data.get("usage") or {}
        return ChatResult(text=strip_thinking(message.get("content") or ""), model=data.get("model") or model,
                          model_version=data.get("system_fingerprint") or data.get("model"),
                          input_tokens=usage.get("prompt_tokens"), output_tokens=usage.get("completion_tokens"))

    def embed(self, *, model, texts):
        data = self._request("POST", f"{self.base_url}/embeddings", json_body={"model": model, "input": texts},
                             headers=self._headers())
        rows = sorted(data.get("data") or [], key=lambda d: d.get("index", 0))
        vectors = check_vectors([row.get("embedding") or [] for row in rows], len(texts), "The server")
        usage = data.get("usage") or {}
        return EmbedResult(vectors=vectors, model=data.get("model") or model, model_version=data.get("model"),
                           input_tokens=usage.get("prompt_tokens"))

    def list_models(self):
        data = self._request("GET", f"{self.base_url}/models", headers=self._headers())
        return sorted(d.get("id", "") for d in data.get("data", []) if d.get("id"))


class AnthropicProvider(Provider):
    """Claude through the official `anthropic` package."""

    name = "anthropic"
    label = "the Claude API"
    is_local = False
    FALLBACK_BETA = "server-side-fallback-2026-07-01"

    def __init__(self, *, api_key: str | None, offline: bool, client=None):
        self.api_key = api_key
        self.offline = offline
        self._client = client

    def _sdk(self):
        if self._client is None:
            if not self.api_key:
                raise ModelBlocked("No Anthropic API key is set. An admin can add one in Settings, under API keys.", "key")
            try:
                import anthropic
            except ImportError as exc:
                raise ModelError("The 'anthropic' package is not installed. Run: pip install anthropic") from exc
            self._client = anthropic.Anthropic(api_key=self.api_key, timeout=API_TIMEOUT, max_retries=2)
        return self._client

    def chat(self, *, model, system, user, json_schema=None, temperature=None, max_tokens=None, effort=None, on_text=None):
        if self.offline:
            raise ModelBlocked("Offline mode is on, so the Claude API was not called.")
        output_config: dict = {"effort": effort or "medium"}
        if json_schema:
            output_config["format"] = {"type": "json_schema", "schema": json_schema}
        return self._call(model=model, system=system, content=user, output_config=output_config, max_tokens=max_tokens,
                          on_text=on_text)

    def vision(self, *, model, prompt, images, max_tokens=None):
        if self.offline:
            raise ModelBlocked("Offline mode is on, so the Claude API was not called.")
        content = [{"type": "image", "source": {"type": "base64", "media_type": "image/jpeg",
                                                "data": base64.b64encode(i).decode("ascii")}} for i in images]
        content.append({"type": "text", "text": prompt})
        return self._call(model=model, system=None, content=content, output_config={"effort": "medium"},
                          max_tokens=max_tokens)

    def _call(self, *, model, system, content, output_config, max_tokens, on_text=None):
        import anthropic

        client = self._sdk()
        extra = {"system": system} if system else {}
        try:
            # Server-side fallback: if the model declines for policy reasons, the API retries on
            # the model's default fallback. Models without fallback support simply run alone.
            request = dict(model=model, max_tokens=max_tokens or 16000, messages=[{"role": "user", "content": content}],
                           **extra, output_config=output_config, betas=[self.FALLBACK_BETA], fallbacks="default")
            if on_text is None:
                response = client.beta.messages.create(**request)
            else:
                text = ""
                with client.beta.messages.stream(**request) as stream:
                    for more in stream.text_stream:
                        text += more
                        on_text(text)
                    response = stream.get_final_message()
        except anthropic.AuthenticationError as exc:
            raise ModelBlocked("The Anthropic API key was rejected. Check the key in Settings, under API keys.", "key") from exc
        except anthropic.PermissionDeniedError as exc:
            raise ModelError(f"The Anthropic API key is not allowed to do this: {exc.message}", "key") from exc
        except anthropic.NotFoundError as exc:
            raise ModelError(f"Claude model '{model}' was not found. Check the model name in your profile.", "missing") from exc
        except anthropic.RateLimitError as exc:
            raise ModelError("The Claude API rate limit was reached. Try again in a minute.", "rate") from exc
        except anthropic.BadRequestError as exc:
            raise ModelError(f"The Claude API rejected the request: {exc.message}") from exc
        except anthropic.APIStatusError as exc:
            raise ModelError(f"The Claude API answered with error {exc.status_code}: {exc.message}") from exc
        except anthropic.APITimeoutError as exc:
            raise ModelError("The Claude API took too long to answer.", "timeout") from exc
        except anthropic.APIConnectionError as exc:
            raise ModelError("Could not reach the Claude API. Check the internet connection.", "network") from exc
        if response.stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            category = getattr(details, "category", None) if details else None
            raise ModelRefusal("Claude declined this request" + (f" ({category})." if category else "."))
        text = "".join(block.text for block in response.content if getattr(block, "type", "") == "text")
        usage = response.usage
        return ChatResult(
            text=text.strip(),
            model=response.model or model,
            model_version=response.model or model,
            input_tokens=getattr(usage, "input_tokens", None),
            output_tokens=getattr(usage, "output_tokens", None),
            meta={"stop_reason": response.stop_reason, "request_id": getattr(response, "_request_id", None)},
        )


class GeminiProvider(HttpProvider):
    name = "gemini"
    label = "the Gemini API"
    is_local = False
    BASE_URL = "https://generativelanguage.googleapis.com/v1beta"

    def __init__(self, *, api_key: str | None, offline: bool, client: httpx.Client | None = None):
        super().__init__(offline=offline, client=client)
        self.api_key = api_key

    def _headers(self) -> dict:
        if not self.api_key:
            raise ModelBlocked("No Gemini API key is set. An admin can add one in Settings, under API keys.")
        return {"x-goog-api-key": self.api_key}

    def chat(self, *, model, system, user, json_schema=None, temperature=None, max_tokens=None, effort=None, on_text=None):
        config: dict = {}
        if max_tokens:
            config["maxOutputTokens"] = max_tokens
        if json_schema:
            config["responseMimeType"] = "application/json"
        body: dict = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
        }
        if config:
            body["generationConfig"] = config
        data = self._request("POST", f"{self.BASE_URL}/models/{model}:generateContent", json_body=body,
                             headers=self._headers())
        candidates = data.get("candidates") or []
        if not candidates:
            reason = (data.get("promptFeedback") or {}).get("blockReason")
            raise ModelRefusal("Gemini returned no answer" + (f" (blocked: {reason})." if reason else "."))
        parts = (candidates[0].get("content") or {}).get("parts") or []
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        if not text.strip() and candidates[0].get("finishReason") in ("SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST"):
            raise ModelRefusal(f"Gemini declined this request ({candidates[0].get('finishReason')}).")
        usage = data.get("usageMetadata") or {}
        output = (usage.get("candidatesTokenCount") or 0) + (usage.get("thoughtsTokenCount") or 0)
        return ChatResult(text=strip_thinking(text), model=model, model_version=data.get("modelVersion"),
                          input_tokens=usage.get("promptTokenCount"), output_tokens=output or None)

    def vision(self, *, model, prompt, images, max_tokens=None):
        parts = [{"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(i).decode("ascii")}} for i in images]
        parts.append({"text": prompt})
        body: dict = {"contents": [{"role": "user", "parts": parts}]}
        if max_tokens:
            body["generationConfig"] = {"maxOutputTokens": max_tokens}
        data = self._request("POST", f"{self.BASE_URL}/models/{model}:generateContent", json_body=body,
                             headers=self._headers())
        candidates = data.get("candidates") or []
        if not candidates:
            reason = (data.get("promptFeedback") or {}).get("blockReason")
            raise ModelRefusal("Gemini returned no answer" + (f" (blocked: {reason})." if reason else "."))
        text = "".join(p.get("text", "") for p in (candidates[0].get("content") or {}).get("parts") or []
                       if not p.get("thought"))
        usage = data.get("usageMetadata") or {}
        output = (usage.get("candidatesTokenCount") or 0) + (usage.get("thoughtsTokenCount") or 0)
        return ChatResult(text=strip_thinking(text), model=model, model_version=data.get("modelVersion"),
                          input_tokens=usage.get("promptTokenCount"), output_tokens=output or None)

    def embed(self, *, model, texts):
        body = {"requests": [{"model": f"models/{model}", "content": {"parts": [{"text": t}]}} for t in texts]}
        data = self._request("POST", f"{self.BASE_URL}/models/{model}:batchEmbedContents", json_body=body,
                             headers=self._headers())
        vectors = check_vectors([e.get("values") or [] for e in data.get("embeddings") or []], len(texts), "Gemini")
        return EmbedResult(vectors=vectors, model=model, model_version=model)
