"""Each stage's append-only record: one JSON line per decision, each carrying the fingerprint of the line before,
so a changed or deleted line is noticed (the plan's answer C6: a record at every stage)."""

from __future__ import annotations

import hashlib
import json
import threading
import time
from pathlib import Path


class Record:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.person = None   # who is signed in (a function giving their name); "person" entries are written with it
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def _last_hash(self) -> str:
        if not self.path.exists():
            return "0" * 64
        last = ""
        with open(self.path, "rb") as fh:
            for line in fh:
                if line.strip():
                    last = line
        return json.loads(last)["hash"] if last else "0" * 64

    def add(self, action: str, who: str = "system", **details) -> dict:
        if who == "person" and self.person is not None:
            who = self.person() or who
        with self._lock:
            prev = self._last_hash()
            entry = {"at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "action": action, "who": who,
                     "details": details, "prev": prev}
            entry["hash"] = hashlib.sha256((prev + json.dumps(entry, sort_keys=True, default=str)).encode()).hexdigest()
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False, default=str) + "\n")
            return entry

    def entries(self, limit: int = 200) -> list[dict]:
        if not self.path.exists():
            return []
        lines = [json.loads(l) for l in self.path.read_text(encoding="utf-8").splitlines() if l.strip()]
        return lines[-limit:][::-1]

    def verify(self) -> dict:
        prev = "0" * 64
        if not self.path.exists():
            return {"ok": True, "entries": 0}
        for n, line in enumerate(self.path.read_text(encoding="utf-8").splitlines(), 1):
            if not line.strip():
                continue
            entry = json.loads(line)
            given = entry.pop("hash")
            if entry["prev"] != prev or hashlib.sha256((prev + json.dumps(entry, sort_keys=True, default=str)).encode()).hexdigest() != given:
                return {"ok": False, "first_bad_line": n}
            prev = given
        return {"ok": True, "entries": n if self.path.exists() else 0}
