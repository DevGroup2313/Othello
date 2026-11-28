"""Test doubles for the model layer."""

from __future__ import annotations

import json
from typing import Callable

from othello.models import ChatResult, EmbedResult, ModelError
from othello.models.providers import Provider


class FakeProvider(Provider):
    """Answers chat calls with a function of the prompt, and embeds text as a bag of words."""

    def __init__(self, reply: Callable[[dict], str] | None = None, *, is_local: bool = True,
                 vocabulary: list[str] | None = None):
        self.reply = reply or (lambda call: "{}")
        self.is_local = is_local
        self.name = "fake"
        self.calls: list[dict] = []
        self.vocabulary = vocabulary or []

    def chat(self, **kwargs) -> ChatResult:
        self.calls.append(kwargs)
        text = self.reply(kwargs)
        if isinstance(text, Exception):
            raise text
        return ChatResult(text=text, model="fake-model", model_version="v1", input_tokens=100, output_tokens=50)

    def embed(self, *, model: str, texts: list[str]) -> EmbedResult:
        self.calls.append({"embed": texts})
        vectors = []
        for text in texts:
            lowered = text.lower()
            vec = [1.0 if word in lowered else 0.0 for word in self.vocabulary]
            if not any(vec):
                vec = [0.0] * len(self.vocabulary)
                vec[-1] = 1.0
            vectors.append(vec)
        return EmbedResult(vectors=vectors, model=model, input_tokens=len(texts))


def factory_for(provider: Provider):
    return lambda conn, name: provider


def headlines_in(user_text: str) -> list[dict]:
    return [json.loads(line) for line in user_text.splitlines()[1:] if line.strip()]


def failing(message: str = "model is down"):
    return lambda call: ModelError(message)
