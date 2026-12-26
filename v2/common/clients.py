"""Clients a stage uses: Clavis's local service (search, read, browse) and the host's model gateway.

Both go through the stage's Sandbox, so they only work if the stage's list allows them.
"""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from .sandbox import Sandbox


class ServiceError(RuntimeError):
    pass


def clavis_service_file() -> Path:
    """Where Clavis writes its service address and key (beside its storage folder)."""
    home = Path.home()
    if os.environ.get("OTHELLO_CLAVIS_SERVICE"):
        return Path(os.environ["OTHELLO_CLAVIS_SERVICE"])
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
    elif sys.platform == "darwin":
        base = home / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME") or home / ".local" / "share")
    return base / "Clavis" / "service.json"


class Clavis:
    def __init__(self, sandbox: Sandbox, info: dict | None = None):
        self.sb = sandbox
        self.info = info

    def _info(self) -> dict:
        if self.info is None:
            try:
                self.info = json.loads(clavis_service_file().read_text())
            except (OSError, ValueError):
                raise ServiceError("Clavis is not running. Othello starts it itself; if this stays, its files may be "
                                   "missing (git submodule update --init), or start Othello again.")
        return self.info

    def _call(self, path: str, body: dict | None = None, timeout: float = 60.0) -> dict:
        info = self._info()
        url = info["url"].rstrip("/") + path
        data = json.dumps(body).encode() if body is not None else None
        try:
            status, _h, raw = self.sb.fetch(url, data=data, method="POST" if body is not None else "GET", timeout=timeout,
                                            headers={"X-Clavis-Key": info["key"], "Content-Type": "application/json"})
        except OSError as e:
            self.info = None
            raise ServiceError(f"Clavis did not answer ({e}). Is it open?")
        try:
            out = json.loads(raw or b"{}")
        except ValueError:
            raise ServiceError("Clavis sent something Othello could not read")
        if status == 422:
            out["refused"] = out.get("refused") or "refused"
            return out
        if status >= 400:
            raise ServiceError(out.get("error") or f"Clavis answered HTTP {status}")
        return out

    def status(self) -> dict:
        return self._call("/v1/status")

    def social(self, what: str, body: dict | None = None) -> dict:
        """Othello Social's connectors: "platforms", "search" (an address, never results) or "post" (one post's facts)."""
        return self._call("/v1/social/" + what, body or {}, timeout=15)

    def search(self, q: str, sources: list[str] | None = None, n: int = 10) -> dict:
        return self._call("/v1/search", {"q": q, "sources": sources, "max": n}, timeout=120)

    def news(self, q: str, start: str | None = None, end: str | None = None, sites: list[str] | None = None,
             exclude: list[str] | None = None, language: str | None = None, n: int = 20) -> dict:
        """Other outlets' reports of one event (Clavis service 2): GDELT with a time window, Wikipedia's Current
        events pages and the outlets' own news sitemaps. Only headlines, links and dates come back."""
        return self._call("/v1/news", {"q": q, "from": start, "to": end, "sites": sites, "exclude": exclude,
                                       "language": language, "max": n}, timeout=240)

    def read(self, url: str) -> dict:
        return self._call("/v1/read", {"url": url}, timeout=90)

    def browse(self, url: str, capture: dict | None = None) -> dict:
        return self._call("/v1/browse", {"url": url, "capture": capture})


class Models:
    """Ask the host's model gateway. The stage never holds API keys; it names a task and the host's profile picks the model."""

    def __init__(self, sandbox: Sandbox, url: str, token: str):
        self.sb, self.url, self.token = sandbox, url.rstrip("/"), token

    def chat(self, task: str, system: str, user: str, *, json_mode: bool = True, max_tokens: int = 1500,
             temperature: float = 0.1, images: list[str] | None = None, model: str | None = None,
             on_text=None, on_note=None) -> dict:
        """on_text(everything written so far) is called while the model writes; on_note(words) while there is nothing yet
        to show (a model being started, or waiting its turn). Without on_text the reply comes whole, at the end."""
        body = {"task": task, "system": system, "user": user, "json": json_mode, "max_tokens": max_tokens,
                "temperature": temperature, "images": images or []}
        if model:   # a person's pick (the gateway accepts only a model already set up)
            body["model"] = model
        if on_text is not None:
            return self._chat_live({**body, "stream": True}, on_text, on_note)
        status, _h, raw = self.sb.fetch(self.url + "/api/models/chat", data=json.dumps(body).encode(), method="POST",
                                        headers={"X-Token": self.token, "Content-Type": "application/json"}, timeout=900)
        out = json.loads(raw or b"{}")
        if status >= 400:
            raise ServiceError(out.get("error") or f"the model gateway answered HTTP {status}")
        return out

    def _chat_live(self, body: dict, on_text, on_note) -> dict:
        try:
            for status, line in self.sb.fetch_lines(self.url + "/api/models/chat", data=json.dumps(body).encode(), timeout=900,
                                                    headers={"X-Token": self.token, "Content-Type": "application/json"}):
                got = json.loads(line or b"{}")
                if status >= 400 or got.get("error"):
                    raise ServiceError(got.get("error") or f"the model gateway answered HTTP {status}")
                if "text" in got:
                    on_text(got["text"])
                elif "note" in got and on_note:
                    on_note(got["note"])
                elif "done" in got:
                    return got["done"]
        except OSError as e:
            raise ServiceError(f"Othello's model gateway did not answer ({e}). Close Othello and open it again.")
        raise ServiceError("The model stopped before its answer was finished.")

    def headlines(self, rows: list[dict]) -> dict:
        """The language of each headline, and its English when the translator is on this computer (Stage 1 only)."""
        status, _h, raw = self.sb.fetch(self.url + "/api/headlines", data=json.dumps({"rows": rows}).encode(), method="POST",
                                        headers={"X-Token": self.token, "Content-Type": "application/json"}, timeout=1900)
        out = json.loads(raw or b"{}")
        if status >= 400:
            raise ServiceError(out.get("error") or f"the headline translator answered HTTP {status}")
        return out

    def social(self, what: str, platform: str = "", **more) -> dict:
        """The platforms' own pages in Othello's window (Stage 2 only): open, do, state, read or forget."""
        status, _h, raw = self.sb.fetch(self.url + "/api/social", data=json.dumps({"what": what, "platform": platform, **more}).encode(),
                                        method="POST", headers={"X-Token": self.token, "Content-Type": "application/json"}, timeout=30)
        out = json.loads(raw or b"{}")
        if status >= 400:
            raise ServiceError(out.get("error") or f"Othello's window answered HTTP {status}")
        return out

    def which(self) -> dict:
        """Which model does each task ("builtin/qwen3-4b-2507", or "none" for by hand), so a page can say so. No keys."""
        return self.info().get("tasks") or {}

    def info(self) -> dict:
        """The tasks' models, and the models already set up that a person may pick for some tasks. No keys."""
        status, _h, raw = self.sb.fetch(self.url + "/api/models/which", headers={"X-Token": self.token}, timeout=10)
        out = json.loads(raw or b"{}")
        if status >= 400:
            raise ServiceError(out.get("error") or f"the model gateway answered HTTP {status}")
        return out

    def settings(self) -> dict:
        """This stage's own settings, as an admin chose them in Settings (v2/common/settings.py). No keys."""
        status, _h, raw = self.sb.fetch(self.url + "/api/settings/stage", headers={"X-Token": self.token}, timeout=10)
        out = json.loads(raw or b"{}")
        if status >= 400:
            raise ServiceError(out.get("error") or f"the model gateway answered HTTP {status}")
        return out.get("settings") or {}

    def embed(self, texts: list[str]) -> list[list[float]]:
        status, _h, raw = self.sb.fetch(self.url + "/api/models/embed", data=json.dumps({"texts": texts}).encode(),
                                        method="POST", headers={"X-Token": self.token, "Content-Type": "application/json"},
                                        timeout=600)
        out = json.loads(raw or b"{}")
        if status >= 400:
            raise ServiceError(out.get("error") or f"the model gateway answered HTTP {status}")
        return out["vectors"]


def parse_json_reply(text: str):
    """The JSON object or list in a model's reply, even with thinking, fences or chatter around it."""
    import re
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    for opener, closer in (("{", "}"), ("[", "]")):
        start = text.find(opener)
        while start != -1:
            depth, in_str, esc = 0, False, False
            for i in range(start, len(text)):
                ch = text[i]
                if in_str:
                    esc = (ch == "\\" and not esc)
                    if ch == '"' and not esc:
                        in_str = False
                    elif ch != "\\":
                        esc = False
                    continue
                if ch == '"':
                    in_str = True
                elif ch == opener:
                    depth += 1
                elif ch == closer:
                    depth -= 1
                    if depth == 0:
                        try:
                            return json.loads(text[start:i + 1])
                        except ValueError:
                            break
            start = text.find(opener, start + 1)
    raise ValueError("the model's reply held no JSON")
