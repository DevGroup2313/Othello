"""Run model calls for a task: choose the provider, enforce offline mode and the
spending cap, and record every call (model name, version, prompt, tokens, cost)."""

from __future__ import annotations

import sqlite3
import time
from datetime import datetime, timezone
from typing import Callable

from ..db import scalar, tx
from ..settings import get_app_setting, is_offline
from ..util import dumps, now_iso, to_iso
from . import ChatResult, EmbedResult, ModelBlocked, ModelError, ModelRefusal
from .keys import get_api_key
from .pricing import estimate_cost
from .providers import AnthropicProvider, GeminiProvider, OllamaProvider, OpenAICompatProvider, Provider

PROVIDER_LABELS = {
    "ollama": "Ollama (local)",
    "openai_compat": "OpenAI-compatible server (llama.cpp, LM Studio, vLLM)",
    "anthropic": "Claude API (Anthropic)",
    "gemini": "Gemini API (Google)",
    "openai": "OpenAI API",
    "none": "No model (do this step by hand)",
}

# Suggested model names, checked against each provider's documentation in November 2026.
# Users can type any other model name their provider offers.
MODEL_SUGGESTIONS = {
    "ollama": {"chat": ["qwen3:8b", "qwen3:4b", "qwen3:1.7b", "gemma4:e4b", "gemma4:12b"],
               "embed": ["bge-m3", "embeddinggemma"]},
    "openai_compat": {"chat": [], "embed": []},
    "anthropic": {"chat": ["claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-2"],
                  "embed": []},
    "gemini": {"chat": ["gemini-3.8-flash", "gemini-3.5-flash-lite"],
               "embed": ["gemini-embedding-001"]},
    "openai": {"chat": ["gpt-6.2-astra", "gpt-5.6"], "embed": ["text-embedding-3-small"]},
}

ProviderFactory = Callable[[sqlite3.Connection, str], Provider]


def build_provider(conn: sqlite3.Connection, name: str) -> Provider:
    offline = is_offline(conn)
    connections = get_app_setting(conn, "connections")
    if name == "ollama":
        return OllamaProvider(connections["ollama_url"], offline=offline)
    if name == "openai_compat":
        if not connections.get("openai_compat_url"):
            raise ModelBlocked("No address is set for the OpenAI-compatible server. Add it in Settings.")
        return OpenAICompatProvider(connections["openai_compat_url"], api_key=get_api_key("openai_compat", conn),
                                    offline=offline)
    if name == "openai":
        return OpenAICompatProvider("https://api.openai.com/v1", api_key=get_api_key("openai", conn),
                                    offline=offline, name="openai")
    if name == "anthropic":
        return AnthropicProvider(api_key=get_api_key("anthropic", conn), offline=offline)
    if name == "gemini":
        return GeminiProvider(api_key=get_api_key("gemini", conn), offline=offline)
    raise ModelBlocked("No model is chosen for this step. Choose one in your profile, or do the step by hand.")


def month_start_iso() -> str:
    now = datetime.now(timezone.utc)
    return to_iso(now.replace(day=1, hour=0, minute=0, second=0, microsecond=0))  # type: ignore[return-value]


def month_spend(conn: sqlite3.Connection) -> float:
    return float(scalar(conn, "SELECT COALESCE(SUM(cost_usd), 0) FROM model_calls"
                              " WHERE created_at >= ? AND status = 'ok'", (month_start_iso(),)) or 0.0)


def spending_summary(conn: sqlite3.Connection) -> dict:
    spending = get_app_setting(conn, "spending")
    unknown = scalar(conn, "SELECT COUNT(*) FROM model_calls WHERE created_at >= ? AND status = 'ok'"
                           " AND is_local = 0 AND cost_usd IS NULL", (month_start_iso(),))
    return {"month_spend_usd": round(month_spend(conn), 4), "monthly_cap_usd": spending["monthly_cap_usd"],
            "block_at_cap": spending["block_at_cap"], "calls_with_unknown_price": unknown}


class ModelService:
    """One per stage run. Caches provider connections and closes them at the end."""

    def __init__(self, conn: sqlite3.Connection, *, user: dict | None = None, run_id: int | None = None,
                 factory: ProviderFactory | None = None):
        self.conn = conn
        self.user = user
        self.run_id = run_id
        self.factory = factory or build_provider
        self._providers: dict[str, Provider] = {}

    def __enter__(self) -> "ModelService":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def close(self) -> None:
        for provider in self._providers.values():
            try:
                provider.close()
            except Exception:  # closing must never mask the real error
                pass
        self._providers.clear()

    def provider(self, name: str) -> Provider:
        if name not in self._providers:
            self._providers[name] = self.factory(self.conn, name)
        return self._providers[name]

    def _check_cap(self, provider: Provider) -> None:
        if provider.is_local:
            return
        spending = get_app_setting(self.conn, "spending")
        cap = float(spending.get("monthly_cap_usd") or 0)
        if cap > 0 and spending.get("block_at_cap", True):
            spent = month_spend(self.conn)
            if spent >= cap:
                raise ModelBlocked(f"This month's API spending (${spent:.2f}) has reached the cap (${cap:.2f}). "
                                   "An admin can raise the cap in Settings.")

    def chat(self, task: str, spec: dict, *, system: str, user_text: str, json_schema: dict | None = None,
             temperature: float | None = None, max_tokens: int | None = None,
             effort: str | None = None) -> ChatResult:
        name, model = spec.get("provider") or "none", spec.get("model") or ""
        prompt = f"SYSTEM:\n{system}\n\nUSER:\n{user_text}"
        params = {"json": bool(json_schema), "temperature": temperature, "max_tokens": max_tokens, "effort": effort}
        started = time.monotonic()
        provider: Provider | None = None
        try:
            provider = self.provider(name)
            self._check_cap(provider)
            result = provider.chat(model=model, system=system, user=user_text, json_schema=json_schema,
                                   temperature=temperature, max_tokens=max_tokens, effort=effort)
        except ModelError as exc:
            self._record(task, name, model, provider, prompt, params, status=_status(exc), error=str(exc),
                         started=started)
            raise
        result.model_call_id = self._record(task, name, model, provider, prompt, params, status="ok",
                                            started=started, result=result)
        return result

    def embed(self, spec: dict, texts: list[str]) -> EmbedResult:
        name, model = spec.get("provider") or "none", spec.get("model") or ""
        prompt = f"{len(texts)} texts for embedding"
        started = time.monotonic()
        provider: Provider | None = None
        try:
            provider = self.provider(name)
            self._check_cap(provider)
            result = provider.embed(model=model, texts=texts)
        except ModelError as exc:
            self._record("embed", name, model, provider, prompt, {}, status=_status(exc), error=str(exc),
                         started=started)
            raise
        result.model_call_id = self._record("embed", name, model, provider, prompt, {}, status="ok",
                                            started=started, embed=result)
        return result

    def _record(self, task, name, model, provider, prompt, params, *, status, started, error=None,
                result: ChatResult | None = None, embed: EmbedResult | None = None) -> int:
        is_local = bool(provider.is_local) if provider is not None else name in ("ollama", "openai_compat")
        input_tokens = (result.input_tokens if result else embed.input_tokens if embed else None)
        output_tokens = result.output_tokens if result else None
        served = (result.model if result else embed.model if embed else model) or model
        version = result.model_version if result else embed.model_version if embed else None
        cost = None
        if status == "ok":
            prices = get_app_setting(self.conn, "spending").get("prices") or {}
            cost = estimate_cost(name, served, input_tokens, output_tokens, is_local=is_local, overrides=prices)
        with tx(self.conn):
            cur = self.conn.execute(
                "INSERT INTO model_calls (task, provider, model, model_version, is_local, prompt_text,"
                " params_json, response_text, input_tokens, output_tokens, cost_usd, duration_ms, status,"
                " error, user_id, run_id, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (task, name, served, version, 1 if is_local else 0, prompt, dumps(params),
                 result.text if result else None, input_tokens, output_tokens, cost,
                 int((time.monotonic() - started) * 1000), status, error,
                 self.user["id"] if self.user else None, self.run_id, now_iso()),
            )
            return int(cur.lastrowid)


def _status(exc: ModelError) -> str:
    if isinstance(exc, ModelBlocked):
        return "blocked"
    if isinstance(exc, ModelRefusal):
        return "refused"
    return "error"


def provider_status(conn: sqlite3.Connection) -> dict:
    """Which providers can be used right now, for the Settings page."""
    from .keys import key_status

    offline = is_offline(conn)
    keys = key_status(conn)
    status = {}
    for name in ("ollama", "openai_compat"):
        try:
            provider = build_provider(conn, name)
            try:
                models = provider.list_models()
                status[name] = {"available": True, "models": models, "local": provider.is_local}
            finally:
                provider.close()
        except ModelError as exc:
            status[name] = {"available": False, "error": str(exc), "models": []}
    for name in ("anthropic", "gemini", "openai"):
        configured = keys[name]["configured"]
        reason = None
        if offline:
            reason = "Offline mode is on."
        elif not configured:
            reason = "No API key. An admin can add one in Settings."
        status[name] = {"available": configured and not offline, "error": reason,
                        "models": MODEL_SUGGESTIONS[name]["chat"] + MODEL_SUGGESTIONS[name]["embed"]}
    return status
