"""The built-in engine as a model provider: each call goes to the llama-server
process running that model, through the OpenAI-compatible connector."""

from __future__ import annotations

from . import ChatResult, EmbedResult, ModelError
from .providers import OpenAICompatProvider, Provider


class BuiltinProvider(Provider):
    name = "builtin"
    label = "the built-in engine"
    is_local = True

    def __init__(self, manager, *, offline: bool, send_schema: bool = False):
        self.manager = manager
        self.offline = offline
        self.send_schema = send_schema   # Othello v2 asks llama.cpp to keep answers to each task's JSON shape
        self._connectors: dict[str, OpenAICompatProvider] = {}

    def _connector(self, model: str, role: str) -> OpenAICompatProvider:
        entry = self.manager.lookup(model)   # a built-in model, or a model file a person added in Settings
        if entry is not None and entry.role != role:
            wanted = "an embedding model, such as qwen3-embedding-0.6b" if role == "embed" else \
                "a chat model, such as qwen3-vl-4b"
            raise ModelError(f"{entry.name} cannot do this step. Choose {wanted}, in your profile.")
        server = self.manager.ensure_server(model)
        connector = self._connectors.get(model)
        if connector is None or connector.base_url != server.base_url:
            if connector is not None:
                connector.close()
            connector = OpenAICompatProvider(server.base_url, api_key=self.manager.api_key, offline=self.offline,
                                             name="builtin")
            connector.label = "the built-in engine"
            connector.send_schema_to_local = self.send_schema
            self._connectors[model] = connector
        return connector

    def chat(self, *, model, system, user, json_schema=None, temperature=None, max_tokens=None,
             effort=None, on_text=None) -> ChatResult:
        return self._connector(model, "chat").chat(model=model, system=system, user=user, json_schema=json_schema,
                                                   temperature=temperature, max_tokens=max_tokens, on_text=on_text)

    def vision(self, *, model, prompt, images, max_tokens=None) -> ChatResult:
        entry = self.manager.lookup(model)
        if entry is not None and not entry.vision:
            raise ModelError(f"{entry.name} cannot read pictures. Choose qwen3-vl-4b for pictures in your profile.")
        return self._connector(model, "chat").vision(model=model, prompt=prompt, images=images, max_tokens=max_tokens)

    def embed(self, *, model, texts) -> EmbedResult:
        return self._connector(model, "embed").embed(model=model, texts=texts)

    def list_models(self) -> list[str]:
        from ..engine import CATALOG

        return [m.id for m in CATALOG.values() if m.role in ("chat", "embed") and self.manager.is_downloaded(m.id)]

    def close(self) -> None:
        for connector in self._connectors.values():
            connector.close()
        self._connectors.clear()
