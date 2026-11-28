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
    """A model call failed. The message is written for the person using Othello."""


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
