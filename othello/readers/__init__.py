"""Readers for the processing stage (Stage 2): text, picture and video.

* The text reader extracts text from documents a person adds (PDF, Word, plain
  text and saved web pages) and, only when someone asks and the profile allows
  it, from an article's web page.
* The picture reader asks a vision model to describe a picture and copy any
  visible text, or waits for a person to write the description.
* The video reader turns speech into a transcript with a speech model and asks
  the vision model to describe a few frames, or waits for a person.

Files are read where they are. Othello keeps only what was read and a
fingerprint (SHA-256) of each file, never a copy of the file itself.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..settings import READER_TYPES

MAX_TEXT = 300_000  # characters kept from one reading


class ReaderError(RuntimeError):
    """A file could not be read. The message is written for the person using Othello."""


@dataclass
class ReadResult:
    text: str
    title: str | None = None
    language: str | None = None
    method: str = ""
    published_at: str | None = None
    details: dict = field(default_factory=dict)
    model_call_ids: list[int] = field(default_factory=list)


def reader_for(ext: str) -> str | None:
    ext = (ext or "").lower().lstrip(".")
    for reader, types in READER_TYPES.items():
        if ext in types:
            return reader
    return None


_SENTENCE_END = re.compile(r"(?<=[.!?。])\s+")


def first_sentence(text: str, limit: int = 160) -> str:
    """A short title from the start of a text."""
    clean = " ".join((text or "").split())
    if not clean:
        return ""
    sentence = _SENTENCE_END.split(clean, 1)[0]
    if len(sentence) > limit:
        sentence = sentence[:limit - 1].rsplit(" ", 1)[0] + "…"
    return sentence


def clip(text: str) -> str:
    text = (text or "").strip()
    return text if len(text) <= MAX_TEXT else text[:MAX_TEXT] + "\n[…text cut at 300,000 characters]"
