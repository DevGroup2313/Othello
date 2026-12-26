"""What every stage's helper shares: its command line, its sandbox, its server and its background jobs."""

from __future__ import annotations

import argparse
import os
import threading
import time
import traceback
from pathlib import Path

from .clients import Clavis, Models, ServiceError
from .record import Record
from .sandbox import Sandbox
from .server import App


def parse_args(argv=None):
    p = argparse.ArgumentParser()
    p.add_argument("--dir", required=True)
    p.add_argument("--port", type=int, default=0)
    # keys come through the environment, not the command line (which other programs on the computer can see)
    p.add_argument("--token", default=os.environ.get("OTHELLO_STAGE_TOKEN"))
    p.add_argument("--gateway", required=True)
    p.add_argument("--gateway-token", default=os.environ.get("OTHELLO_GATEWAY_TOKEN"))
    p.add_argument("--allow", default="")
    p.add_argument("--shell-origin", default="")
    p.add_argument("--require-sign-in", action="store_true", help="refuse a person's actions while no one is signed in")
    # the host's own key, for telling this stage who is signed in (from the environment, like the others)
    p.add_argument("--host-key", default=os.environ.get("OTHELLO_HOST_KEY"))
    args = p.parse_args(argv)
    if not args.token or not args.gateway_token:
        p.error("the stage's keys are missing (OTHELLO_STAGE_TOKEN and OTHELLO_GATEWAY_TOKEN)")
    return args


class Jobs:
    """One piece of background work at a time per stage, with progress the page can show."""

    def __init__(self, record: Record):
        self.record = record
        self.current: dict | None = None
        self.last: dict | None = None
        self._lock = threading.Lock()
        self._n = 0

    def progress(self, done: int, total: int, message: str, **more) -> None:
        """more: details for the page to show while the work runs, such as counts."""
        if self.current is not None:
            self.current.update(done=done, total=total, message=message, **more)

    def text(self, text: str) -> None:
        """What a model has written so far, for the page to show while it writes."""
        if self.current is not None:
            self.current["text"] = text

    def note(self, message: str) -> None:
        if self.current is not None:
            self.current["message"] = message

    def start(self, name: str, fn, *args, about: dict | None = None) -> dict:
        """about: details the page may use, such as the event being researched or the step of the guided bar."""
        with self._lock:
            if self.current is not None:
                raise ValueError(f"“{self.current['name']}” is still running. Wait for it to finish.")
            self._n += 1
            self.current = {**(about or {}), "id": f"{int(time.time())}-{self._n}", "name": name, "started": time.strftime("%H:%M:%S"), "done": 0, "total": 0,
                            "message": "Starting"}

            mine = dict(self.current)

        def run():
            try:
                result = fn(*args)
                self.last = {**self.current, "status": "done", "result": result}
            except Exception as e:
                traceback.print_exc()
                # a message from Clavis, the model gateway or a check is shown as it is; anything unexpected keeps its kind
                plain = isinstance(e, (ServiceError, ValueError, PermissionError))
                self.last = {**self.current, "status": "failed", "error": str(e) if plain else f"{type(e).__name__}: {e}"}
                self.record.add("job_failed", "system", job=name, error=str(e))
            finally:
                self.current = None
        threading.Thread(target=run, name=f"job-{name}", daemon=True).start()
        return mine

    def state(self) -> dict:
        return {"current": self.current, "last": self.last}

    def live(self) -> dict:
        """Only what changes while a model writes. A page asks for it several times a second."""
        c, l = self.current, self.last
        return {"current": c and {k: c.get(k) for k in ("id", "message", "text")},
                "last": l and {k: l.get(k) for k in ("id", "status", "error", "text")}}


class Session:
    """Who is signed in to Othello, as the host tells this stage. The host signs people in (v2/accounts.py); a stage
    only hears the result. With --require-sign-in, a person's actions are refused while no one is signed in."""

    def __init__(self, required: bool = False):
        self.required = required
        self.user: dict | None = None

    def name(self) -> str:
        return self.user["name"] if self.user else "a person"

    def gate(self, method: str, path: str) -> str | None:
        if self.required and self.user is None and path != "/api/me":
            return "Sign in to Othello first."
        return None


def setup(stage: str, page_dir: Path, argv=None):
    args = parse_args(argv)
    sb = Sandbox(args.dir, [a for a in args.allow.split(",") if a], stage=stage)
    sb.guard_sockets()
    record = Record(sb.path("data", "record.jsonl"))
    app = App(page_dir, token=args.token, name=stage)
    clavis = Clavis(sb)
    models = Models(sb, args.gateway, args.gateway_token)
    session = Session(required=args.require_sign_in)
    record.person = session.name
    app.gate = session.gate
    app.session = session

    @app.route("POST", "/api/who", open_route=True)
    def who(body, q, headers):
        """The host says who is signed in (or that no one is). Only the host holds this key."""
        import secrets
        if not args.host_key or not secrets.compare_digest(headers.get("X-Host-Key") or "", args.host_key):
            raise PermissionError("not allowed")
        user = body.get("user")
        session.user = ({"name": str(user.get("name") or user.get("username"))[:80], "username": str(user.get("username"))[:40],
                         "role": user.get("role")} if isinstance(user, dict) and user.get("username") else None)
        return {"user": session.user}

    @app.route("GET", "/api/me")
    def me(body, q):
        return {"user": session.user, "required": session.required}

    return args, sb, record, app, clavis, models


def serve_forever(app: App, port: int, folder: str | None = None) -> None:
    app.serve(port)
    if folder:   # tells the host which port this helper took (no guessing, no race for a free port)
        import json
        import os
        tmp = Path(folder) / ".ready.tmp"
        tmp.write_text(json.dumps({"port": app.port, "pid": os.getpid()}))
        os.replace(tmp, Path(folder) / "ready.json")
    while True:
        time.sleep(3600)
