"""Stage 2 processing steps that run after collection: near-duplicate
detection, translation and entity tagging."""

from __future__ import annotations

from typing import Callable

Progress = Callable[[int, int, str], None]
ShouldStop = Callable[[], bool]


def no_progress(done: int, total: int, message: str) -> None:
    return None


def never_stop() -> bool:
    return False
