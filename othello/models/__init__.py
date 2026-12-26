"""The model layer (answers A2 and A3).

One interface, several connectors: Ollama and any OpenAI-compatible local
server (llama.cpp, LM Studio, vLLM) on this computer, and the Claude, Gemini
and OpenAI APIs. The model for each task is chosen in the user's profile, and
local models are the default. Every call is recorded with its model name,
version, prompt, token counts and estimated cost.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field


class ModelError(RuntimeError):
    """A model call failed. The message is written for the person using Othello. `kind` says why, where it is known:
    "key", "rate", "network", "timeout" or "missing" (no such model)."""

    def __init__(self, message: str = "", kind: str | None = None):
        super().__init__(message)
        self.kind = kind


class ModelBlocked(ModelError):
    """The call was not made: offline mode, a missing key, or the spending cap."""


class ModelRefusal(ModelError):
    """The model declined the request."""


@dataclass
class ChatResult:
    text: str
    model: str
    model_version: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    meta: dict = field(default_factory=dict)
    model_call_id: int | None = None


@dataclass
class EmbedResult:
    vectors: list[list[float]]
    model: str
    model_version: str | None = None
    input_tokens: int | None = None
    model_call_id: int | None = None


_THINK_RE = re.compile(r"<think>.*?</think>", re.S | re.I)
_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.I)


def strip_thinking(text: str) -> str:
    return _THINK_RE.sub("", text or "").strip()


def visible_so_far(text: str) -> str:
    """What a person may see of a reply that is still arriving: finished thinking is left out, and so is thinking that
    has begun and not ended (a tag cut in the middle counts as begun)."""
    text = _THINK_RE.sub("", text or "")
    start = text.lower().rfind("<think>")
    if start < 0:
        start = next((len(text) - n for n in range(min(6, len(text)), 0, -1) if "<think>".startswith(text[-n:].lower())), -1)
    return (text if start < 0 else text[:start]).lstrip()


def extract_json(text: str):
    """Find the JSON value in a model reply, tolerating code fences and stray text."""
    cleaned = _FENCE_RE.sub("", strip_thinking(text).strip())
    try:
        return json.loads(cleaned)
    except ValueError:
        pass
    decoder = json.JSONDecoder()
    for index, char in enumerate(cleaned):
        if char in "{[":
            try:
                value, _ = decoder.raw_decode(cleaned[index:])
                return value
            except ValueError:
                continue
    raise ModelError("The model's reply was not valid JSON.")


def extract_items(text: str) -> list[dict]:
    """Read a batch reply of the form {"items": [{"id": 1, ...}, ...]}.

    Small local models sometimes break the outer structure (for example by
    closing the list after the first item). The items themselves are usually
    intact, so when the reply as a whole does not parse, every object that
    carries an "id" is collected one by one.
    """
    try:
        data = extract_json(text)
    except ModelError:
        data = None
    if isinstance(data, dict) and isinstance(data.get("items"), list):
        items = [i for i in data["items"] if isinstance(i, dict)]
        if items and _looks_complete(text, len(items)):
            return items
    if isinstance(data, list) and all(isinstance(i, dict) for i in data) and _looks_complete(text, len(data)):
        return data
    cleaned = strip_thinking(text)
    decoder = json.JSONDecoder()
    found: list[dict] = []
    index = 0
    while index < len(cleaned):
        if cleaned[index] == "{":
            try:
                value, end = decoder.raw_decode(cleaned[index:])
            except ValueError:
                index += 1
                continue
            if isinstance(value, dict) and "id" in value:
                found.append(value)
                index += end
                continue
        index += 1
    if not found and data is None:
        raise ModelError("The model's reply was not valid JSON.")
    return found


def _looks_complete(text: str, count: int) -> bool:
    """True when the parsed items account for every "id" key in the reply."""
    return text.count('"id"') <= count
