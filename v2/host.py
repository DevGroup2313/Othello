"""Othello v2: the host. Starts the HTML shell and each stage in its own sandbox, and lends them models.

    python -m v2.host                 (opens Othello's window; --browser opens your browser instead)

* Every stage is a separate program (a "helper") with its own folder, its own port (so its page is a
  separate web origin), its own key and its own short list of addresses it may contact.
* Stages hand results on only through hand-over files: the host copies a stage's outbox/handover.json,
  read-only, into the next stage's inbox.
* The host keeps the API keys and runs the models. A stage asks for a task ("extract", "social_read"...);
  the host's profile decides which model does it. Stages never see a key.
* Settings (admins only): one text model and one picture model for the whole pipeline, which every task follows
  unless its stage gives it its own; each stage's own settings (v2/common/settings.py), which a stage asks the
  gateway for; and model files a person adds for the built-in engine (v2/own_models.py).
* Everyone signs in when Othello opens (v2/accounts.py). The host tells each stage who is signed in, so every
  stage's record shows who did what; stages refuse a person's actions while no one is signed in.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parent))

from v2.accounts import Accounts  # noqa: E402
from v2.common import settings as stage_settings  # noqa: E402
from v2.common.record import Record  # noqa: E402
from v2.common.schemas import SCHEMAS  # noqa: E402
from v2.common.server import ApiError, App, Stream  # noqa: E402
from v2.own_models import OwnModels  # noqa: E402

NO_CLAVIS = "Clavis Othello is not here, so links cannot be opened. The rest of Othello works as usual."
STAGES = [
    {"id": "stage1", "name": "1 · News outlets", "module": "v2.stage1.helper", "clavis": True},
    {"id": "stage2", "name": "2 · Social media", "module": "v2.stage2.helper", "clavis": True},
    {"id": "stage3", "name": "3 · Review and writing", "module": "v2.stage3.helper", "clavis": False},   # writes; never browses
]
# (from, to). Stage 3 gets both earlier hand-overs, read-only, so every reference (articles, posts, videos) is at hand.
HANDOVERS = [("stage1", "stage2"), ("stage1", "stage3"), ("stage2", "stage3")]
# (from, its file, to). An event begun from social media: Stage 2 asks for it, Stage 1 creates it and answers with its
# number. Like the hand-overs, the host copies each file, and no stage writes in another's folder.
PASSED_ON = [("stage2", "new_events.json", "stage1"), ("stage1", "event_numbers.json", "stage2")]
TASKS = {
    "extract": "Stage 1: read an article and list its claims",
    "compare": "Stage 1: compare what outlets say about one event",
    "queries": "Stage 1: choose searches for more sources",
    "field_draft_1": "Stage 1: draft words in a box, when you press “Draft with AI”",
    "social_read": "Stage 2: read a saved post",
    "social_brief": "Stage 2: write the social listening brief",
    "field_draft_2": "Stage 2: draft words in a box, when you press “Draft with AI”",
    "fact_sheet": "Stage 3: write the fact sheet from your sources",
    "story_draft": "Stage 3: draft the story from your sources (when you choose a model to write it)",
    "writing_check": "Stage 3: check spelling, grammar and clarity",
    "field_draft_3": "Stage 3: draft words in a box, when you press “Draft with AI”",
}
TEXT_TASKS = ("extract", "compare", "queries", "fact_sheet", "story_draft", "writing_check", "field_draft_1", "field_draft_2",
              "field_draft_3")
# tasks where whoever writes picks the model in Stage 3, from the models already set up (Settings gives the default)
CHOOSABLE = ("fact_sheet", "story_draft")
TASK_STAGE = {t: "stage" + words[len("Stage ")] for t, words in TASKS.items()}
KIND = {t: "text" if t in TEXT_TASKS else "picture" for t in TASKS}   # Stage 2's tasks can be given screenshots
PROVIDERS = ("builtin", "ollama", "openai_compat", "anthropic", "none")
PIPELINE_DEFAULT = {
    # text: the smallest open model that kept quality on real news in v2/eval/RESULTS.md. picture: the model that can
    # see pictures, for Stage 2's screenshots.
    "text": {"provider": "builtin", "model": "qwen3-4b-2507"},
    "picture": {"provider": "builtin", "model": "qwen3-vl-4b"},
}
DEFAULT_PROFILE = {
    "pipeline": PIPELINE_DEFAULT,
    "models": {task: {"follow": True} for task in TASKS},   # every task follows the pipeline until a stage chooses its own
    "connections": {"ollama": "http://127.0.0.1:11434", "openai_compat": ""},
    "stages": {},
}
TRY_QUESTION = "Reply with one short sentence saying that you are ready."


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Keys:
    """API keys, encrypted with a key file kept beside them (the plan's answer M2)."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.file = folder / "keys.json"

    def _fernet(self):
        from cryptography.fernet import Fernet
        secret = self.folder / "secret.key"
        if not secret.exists():
            fd = os.open(secret, os.O_WRONLY | os.O_CREAT, 0o600)
            with os.fdopen(fd, "wb") as fh:
                fh.write(Fernet.generate_key())
        return Fernet(secret.read_bytes())

    def _all(self) -> dict:
        try:
            return json.loads(self.file.read_text())
        except (OSError, ValueError):
            return {}

    def set(self, provider: str, key: str) -> None:
        data = self._all()
        if key:
            data[provider] = self._fernet().encrypt(key.encode()).decode()
        else:
            data.pop(provider, None)
        self.file.write_text(json.dumps(data))

    def get(self, provider: str) -> str | None:
        env = {"anthropic": "ANTHROPIC_API_KEY", "openai_compat": "OPENAI_API_KEY"}.get(provider)
        token = self._all().get(provider)
        if token:
            return self._fernet().decrypt(token.encode()).decode()
        return os.environ.get(env) if env else None

    def status(self) -> dict:
        data = self._all()
        return {p: ("saved" if p in data else "from environment" if self.get(p) else "not set") for p in ("anthropic", "openai_compat")}


class Gateway:
    """Runs a stage's model request with the model the profile chose for that task."""

    def __init__(self, folder: Path, profile_file: Path, keys: Keys, factory: Callable | None = None,
                 own: OwnModels | None = None):
        self.folder, self.profile_file, self.keys = folder, profile_file, keys
        self.factory = factory   # tests pass a stand-in: factory(provider, model) -> object with chat()/vision()/embed()
        self.own = own or OwnModels(folder)
        self._providers: dict = {}
        self._uses: dict = {}                    # the address and key each connection was made with
        self._engine = None
        self.heavy = threading.RLock()           # one large model at a time: the writing model, or the headline translator
        self.close_other: Callable = lambda: None

    # -------------------------------------------------- the profile: the pipeline's models, each task's, each stage's

    def _saved(self) -> dict:
        try:
            saved = json.loads(self.profile_file.read_text())
        except (OSError, ValueError):
            saved = {}
        return saved if isinstance(saved, dict) else {}

    @staticmethod
    def _ok(spec) -> bool:
        return isinstance(spec, dict) and spec.get("provider") in PROVIDERS and isinstance(spec.get("model", ""), str)

    def profile(self) -> dict:
        """The profile as it works now. models[task] says whether the task follows the pipeline, and which model does it
        either way ({"follow", "provider", "model"}); stages[stage] holds every setting, saved or tested."""
        saved = self._saved()
        pipe = json.loads(json.dumps(PIPELINE_DEFAULT))
        for kind in pipe:
            spec = (saved.get("pipeline") or {}).get(kind)
            if self._ok(spec):
                pipe[kind] = {"provider": spec["provider"], "model": spec.get("model", "")}
        models = {}
        for task in TASKS:
            raw = (saved.get("models") or {}).get(task)
            own = None
            if isinstance(raw, dict) and raw.get("follow") is False and self._ok(raw):
                own = raw
            elif isinstance(raw, dict) and "follow" not in raw and self._ok(raw):
                # saved by an earlier Othello, which had no pipeline models: a choice equal to the pipeline's follows it
                if (raw["provider"], raw.get("model", "")) != (pipe[KIND[task]]["provider"], pipe[KIND[task]]["model"]):
                    own = raw
            models[task] = ({"follow": False, "provider": own["provider"], "model": own.get("model", "")} if own
                            else {"follow": True, **pipe[KIND[task]]})
        conn = dict(DEFAULT_PROFILE["connections"])
        conn.update({k: str(v) for k, v in (saved.get("connections") or {}).items() if k in conn})
        stages = {sid: stage_settings.merged(sid, (saved.get("stages") or {}).get(sid)) for sid in stage_settings.STAGE_SETTINGS}
        return {"pipeline": pipe, "models": models, "connections": conn, "stages": stages}

    @staticmethod
    def _spec(spec, what: str) -> dict:
        if not isinstance(spec, dict) or spec.get("provider") not in PROVIDERS:
            raise ValueError(f"Choose where the model for {what} comes from.")
        model = str(spec.get("model") or "").strip()[:120]
        if spec["provider"] != "none" and not model:
            raise ValueError(f"Give the name of the model for {what}.")
        return {"provider": spec["provider"], "model": "" if spec["provider"] == "none" else model}

    def save_profile(self, data: dict) -> dict:
        """Saves what an admin changed; the rest stays. Every value is checked first, so nothing is half saved."""
        prof, saved = self.profile(), self._saved()
        out = {"pipeline": prof["pipeline"],
               "models": {t: ({"follow": True} if m["follow"] else {"follow": False, "provider": m["provider"], "model": m["model"]})
                          for t, m in prof["models"].items()},
               "connections": prof["connections"],
               "stages": {sid: v for sid, v in (saved.get("stages") or {}).items() if sid in stage_settings.STAGE_SETTINGS}}
        for kind, spec in (data.get("pipeline") or {}).items():
            if kind not in PIPELINE_DEFAULT:
                raise ValueError(f"The pipeline has no “{kind}” model.")
            out["pipeline"][kind] = self._spec(spec, f"every stage's {kind} tasks")
        for task, spec in (data.get("models") or {}).items():
            if task not in TASKS:
                raise ValueError(f"unknown task {task}")
            if isinstance(spec, dict) and spec.get("follow") is True:
                out["models"][task] = {"follow": True}
            else:   # {"follow": False, provider, model}, or {provider, model} as earlier Othellos sent it
                out["models"][task] = {"follow": False, **self._spec(spec, f"“{TASKS[task]}”")}
        if data.get("replace_own"):   # "Apply to every stage", replacing the stages' own choices too
            out["models"] = {t: {"follow": True} for t in TASKS}
        for k in ("ollama", "openai_compat"):
            if k in (data.get("connections") or {}):
                out["connections"][k] = str(data["connections"][k] or "").strip()[:300]
        for sid, values in (data.get("stages") or {}).items():
            out["stages"][sid] = {**(out["stages"].get(sid) or {}), **stage_settings.clean(sid, values or {})}
        self.profile_file.write_text(json.dumps(out, indent=1))
        return self.profile()

    def spec(self, task: str) -> dict:
        m = self.profile()["models"][task]
        return {"provider": m["provider"], "model": m["model"]}

    def used_by(self, provider: str, model: str) -> list[str]:
        """Where Settings uses a model now: the pipeline's text or picture model, or a task's own choice."""
        prof, out = self.profile(), []
        for kind, spec in prof["pipeline"].items():
            if (spec["provider"], spec["model"]) == (provider, model):
                out.append(f"every stage's {kind} tasks")
        for task, m in prof["models"].items():
            if not m["follow"] and (m["provider"], m["model"]) == (provider, model):
                out.append(TASKS[task])
        return out

    def warnings(self) -> list[str]:
        """Choices that will not work as expected, said before a stage finds out: a built-in model that cannot see
        pictures, chosen for a Stage 2 task (which can be given screenshots)."""
        from othello.engine import CATALOG
        own, out = {m["id"]: m for m in self.own.list()}, []
        for task, m in self.profile()["models"].items():
            if KIND[task] != "picture" or m["provider"] != "builtin":
                continue
            c, o = CATALOG.get(m["model"]), own.get(m["model"])
            if (c is not None and not c.vision) or (o is not None and not o.get("projector")):
                out.append(f"“{TASKS[task]}” uses builtin/{m['model']}, which cannot see pictures: screenshots cannot be read with it.")
        return out

    def _provider(self, name: str):
        if self.factory:
            return self.factory(name)
        from othello.models.providers import AnthropicProvider, OllamaProvider, OpenAICompatProvider
        conn = self.profile()["connections"]
        # a connection is kept only while its address and key are the ones in Settings: a key added after a failed try
        # is used at the next try, not after a restart
        uses = (conn.get(name), self.keys.get(name) if name in ("anthropic", "openai_compat") else None)
        if name in self._providers and self._uses.get(name) == uses:
            return self._providers[name]
        if name == "builtin":
            from othello.models.builtin import BuiltinProvider
            p = BuiltinProvider(self.engine(), offline=False, send_schema=True)
        elif name == "ollama":
            p = OllamaProvider(conn["ollama"], offline=False)
        elif name == "openai_compat":
            p = OpenAICompatProvider(conn["openai_compat"], api_key=self.keys.get("openai_compat"), offline=False)
            p.send_schema_to_local = True
        elif name == "anthropic":
            p = AnthropicProvider(api_key=self.keys.get("anthropic"), offline=False)
        else:
            raise ApiError(400, "No model is chosen for this task. Choose one in Settings, or do this step by hand.")
        self._providers[name], self._uses[name] = p, uses
        return p

    def engine(self):
        """The built-in engine. Its models are kept with Othello v1's (~/OthelloData/models), so none is downloaded twice."""
        if self._engine is None:
            from othello import engine
            self._engine = engine.configure(Path(os.environ.get("OTHELLO_ENGINE_DATA") or Path.home() / "OthelloData"))
            self._engine.set_local(self.own.engine_models())
        return self._engine

    def refresh_own(self) -> None:
        """After a model file is added or removed: the engine runs only the files on the list."""
        if self._engine is not None:
            self._engine.set_local(self.own.engine_models())

    def known_models(self) -> list[dict]:
        """The built-in engine's models, for Settings' model lists: the catalogue's chat models and the files people added."""
        out = []
        if self.factory is None:
            try:
                for m in self.engine().status()["models"]:
                    if m["role"] == "chat":
                        out.append({"id": "builtin/" + m["id"], "label": m["name"], "vision": m["vision"], "ready": m["downloaded"],
                                    "how": "built in" if m["downloaded"] else "built in, not downloaded yet"})
            except Exception:
                pass
        for m in self.own.status():
            out.append({"id": "builtin/" + m["id"], "label": m["id"] + " (your file)", "vision": bool(m.get("projector")),
                        "ready": not m["problem"], "own": True,
                        "how": "your file on this computer" if not m["problem"] else "your file: " + m["problem"]})
        return out

    def choices(self) -> list[dict]:
        """The text models already set up, for a person to pick from in Stage 3: every model Settings names for a text
        task, and the built-in models downloaded on this computer. Nothing is fetched from the internet to make it."""
        seen, out = set(), []

        def add(provider: str, model: str, how: str) -> None:
            key = f"{provider}/{model}"
            if model and key not in seen:
                seen.add(key)
                out.append({"id": key, "how": how})

        prof = self.profile()
        for task in TEXT_TASKS:
            m = prof["models"][task]
            if m["provider"] != "none":
                add(m["provider"], m["model"], "named in Settings")
        if self.factory is None:
            try:
                for m in self.engine().status()["models"]:
                    if m["role"] == "chat" and m["downloaded"]:
                        add("builtin", m["id"], "built in, downloaded on this computer")
            except Exception:
                pass
        for m in self.own.status():
            if not m["problem"]:
                add("builtin", m["id"], "your file on this computer")
        return out

    def version(self, spec: dict, reply) -> str:
        """Which version answered, as exactly as it is known: a file's fingerprint for a model on this computer, otherwise
        what the server says of itself."""
        if spec["provider"] == "builtin" and self.factory is None:
            from othello.engine import CATALOG
            c, own = CATALOG.get(spec["model"]), next((m for m in self.own.list() if m["id"] == spec["model"]), None)
            file, sha = (c.files[0].name, c.files[0].sha256) if c else (Path(own["path"]).name, own["sha256"]) if own else ("", "")
            if sha:
                return f"{file}, SHA-256 {sha[:16]}"
        return str(getattr(reply, "model_version", None) or getattr(reply, "model", None) or "the server gave no version")

    def chat(self, body: dict, on_text=None, on_note=None) -> dict:
        """on_text(everything written so far): called while the model writes. on_note(words): why nothing is written yet."""
        task = body.get("task")
        if task not in TASKS:
            raise ApiError(400, f"unknown task {task}")
        spec = self.spec(task)
        pick = str(body.get("model") or "")
        if pick:
            # a person's pick: only for the Stage 3 writing tasks, only while Settings allows it, and only a model already set up
            if task not in CHOOSABLE:
                raise ApiError(400, f"A model can be picked only for {', '.join(TASKS[t] for t in CHOOSABLE)}.")
            if not self.profile()["stages"]["stage3"]["writers_pick"]:
                raise ApiError(409, "An admin has turned off picking another model, in Settings (3 · Review and writing). "
                                    "Step 3 uses the model chosen there.")
            if pick not in {c["id"] for c in self.choices()}:
                raise ApiError(409, f"The model {pick} is not set up any more. Choose another in step 3, or ask an admin to set it up in Settings.")
            provider, _, model = pick.partition("/")
            spec = {"provider": provider, "model": model}
        if spec["provider"] == "none":
            raise ApiError(409, f"No model is set for “{TASKS[task]}”: this step is done by hand.")
        p = self._provider(spec["provider"])
        started = time.time()
        system, user = str(body.get("system") or ""), str(body.get("user") or "")
        if body.get("json"):
            system += "\nReply with JSON only, no other text."
        try:
            if body.get("images"):
                images = [base64.b64decode(i) for i in body["images"]]
                r = p.vision(model=spec["model"], prompt=system + "\n\n" + user, images=images,
                             max_tokens=int(body.get("max_tokens") or 1500))
            else:
                schema = SCHEMAS.get(task) if body.get("json") and spec["provider"] in ("builtin", "ollama", "openai_compat") else None
                kw = dict(model=spec["model"], system=system, user=user, temperature=body.get("temperature"),
                          max_tokens=int(body.get("max_tokens") or 1500))
                if spec["provider"] == "anthropic":      # its thinking counts towards the limit, so a low one can leave no text
                    kw["max_tokens"] = max(kw["max_tokens"], 16000)
                if on_text is not None:
                    kw["on_text"] = on_text
                note = on_note or (lambda words: None)

                def ask():
                    try:
                        return p.chat(json_schema=schema, **kw)
                    except Exception as e:
                        # a missing key, a rate limit or a server that is away would only fail again
                        if schema is None or getattr(e, "kind", None):
                            raise
                        return p.chat(json_schema=None, **kw)   # a server that does not take schemas: ask without one
                if spec["provider"] == "builtin":
                    if not self.heavy.acquire(blocking=False):
                        note("Another model is working on this computer. This one waits for it to finish")
                        self.heavy.acquire()
                    try:
                        self.close_other()               # the headline translator closes first
                        note("Starting the model on this computer. The first time can take a minute")
                        r = ask()
                    finally:
                        self.heavy.release()
                else:
                    r = ask()
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            raise                # the stage that asked has gone
        except Exception as e:  # the stage hears why in plain words
            raise ApiError(502, f"The model ({spec['provider']}/{spec['model']}) could not answer: {e}")
        return {"text": r.text, "model": f"{spec['provider']}/{spec['model']}", "served": getattr(r, "model", None),
                "version": self.version(spec, r), "system": system,      # as it was sent, for the record
                "cut_off": (getattr(r, "meta", None) or {}).get("finish_reason") == "length"
                or (getattr(r, "meta", None) or {}).get("done_reason") == "length"
                or (getattr(r, "meta", None) or {}).get("stop_reason") == "max_tokens",
                "seconds": round(time.time() - started, 2), "input_tokens": getattr(r, "input_tokens", None),
                "output_tokens": getattr(r, "output_tokens", None)}

    def close(self) -> None:
        for p in self._providers.values():
            try:
                p.close()
            except Exception:
                pass
        if self._engine is not None:
            self._engine.stop_all()


class Host:
    def __init__(self, data_dir: Path, *, factory: Callable | None = None, clavis_service: str | None = None,
                 extra_allow: dict | None = None, builtin_clavis: bool = True, require_sign_in: bool = True,
                 clavis_port: int = 0):
        self.data = Path(data_dir)
        self.host_dir = self.data / "host"
        self.host_dir.mkdir(parents=True, exist_ok=True)
        self.keys = Keys(self.host_dir)
        self.accounts = Accounts(self.host_dir)
        self.user: dict | None = None            # who is signed in; in memory only, so each opening asks again
        from othello.engine import CATALOG
        self.gateway = Gateway(self.host_dir, self.host_dir / "profile.json", self.keys, factory,
                               OwnModels(self.host_dir, reserved=set(CATALOG)))
        from v2.headlines.service import Headlines
        self.headlines = Headlines(self.host_dir / "translator", self.gateway.heavy, stage_command("v2.headlines.worker"),
                                   before=lambda: self.gateway._engine and self.gateway._engine.stop_all())
        self.gateway.close_other = self.headlines.close
        self.webview = None                      # Othello's window system, once its window opens ("Choose a file…")
        self.own_job: dict = {"running": False}  # adding or trying a model file, one at a time
        self._job_lock = threading.Lock()
        self.record = Record(self.host_dir / "record.jsonl")
        self.shell_record_person()
        self.procs: dict[str, subprocess.Popen] = {}
        self.stage_info: dict[str, dict] = {}
        self.clavis_service = clavis_service     # an address given from outside (tests); otherwise Clavis is built in
        self.clavis_file: str | None = None      # the built-in Clavis's service.json, handed to the stages
        self.clavis = None                       # the Clavis Othello plugin, a program of its own (v2/clavis.py)
        self.clavis_port = clavis_port           # its usual address when the app runs; any free one in tests
        from v2.webtab import WebTab
        self.tab = WebTab(self.host_dir / "clavis-tab", log=lambda m: self.record.add("clavis_tab", "system", note=m))
        from v2.social import SocialViews
        self.social = SocialViews(self.host_dir / "social", self.social_connectors, self.link_from_window,
                                  log=lambda m: self.record.add("social_sources", "system", note=m))
        from v2.clavis import clavis_dir
        from v2.saved import SavedPosts
        self.saved = SavedPosts(self.host_dir, log=lambda m: self.record.add("saved_posts", "system", note=m))
        self.saved_page = (clavis_dir() or ROOT / "none") / "platforms" / "othello" / "saved"     # its page is Clavis Othello's
        self.link_asked = 0                      # counts links sent to the Clavis tab, so the page knows to show it
        self.builtin_clavis = builtin_clavis and not clavis_service
        self.extra_allow = extra_allow or {}
        self.require_sign_in = require_sign_in
        self._stop = threading.Event()
        self.shell = App(ROOT / "shell", name="shell")
        self.shell.folders["saved"] = self.saved_page
        self.gw = App(ROOT / "no-pages", name="gateway")   # the gateway serves no pages, only model calls
        self._routes()

    # -------------------------------------------------- the shell's and the gateway's API

    def _routes(self) -> None:
        s, g = self.shell, self.gw
        open_paths = ("/api/account", "/api/account/first", "/api/account/signin", "/api/account/signout")
        s.gate = lambda method, path: None if path in open_paths or self.user else "Sign in to Othello first."

        def admin() -> None:
            if not self.user or self.user.get("role") != "admin":
                raise PermissionError("Only an admin can change this. Ask an admin to sign in.")

        @s.route("GET", "/api/account")
        def account(body, q):
            return {"user": self.user, "first": not self.accounts.any()}

        @s.route("POST", "/api/account/first")
        def first_account(body, q):
            if self.accounts.any():
                raise PermissionError("Othello already has accounts. Sign in, or ask an admin for one.")
            user = self.accounts.create(body.get("username"), body.get("name"), body.get("password"), "admin", by="first start")
            self.record.add("account_created", user["username"], role="admin", first=True)
            self.sign_in(user)
            return {"user": self.user}

        @s.route("POST", "/api/account/signin")
        def sign_in(body, q):
            user = self.accounts.check(body.get("username"), body.get("password"))
            if not user:
                self.record.add("sign_in_refused", "system", username=str(body.get("username") or "")[:40])
                raise PermissionError("The user name or password is not right.")
            self.sign_in(user)
            return {"user": self.user}

        @s.route("POST", "/api/account/signout")
        def sign_out(body, q):
            self.sign_out()

        @s.route("POST", "/api/account/password")
        def change_password(body, q):
            if not self.user:
                raise PermissionError("Sign in first.")
            self.accounts.change_password(self.user["username"], body.get("old"), body.get("new"))
            self.record.add("password_changed", "person")

        @s.route("GET", "/api/accounts")
        def accounts(body, q):
            return {"users": self.accounts.list(), "you": self.user}

        @s.route("POST", "/api/accounts")
        def add_account(body, q):
            admin()
            user = self.accounts.create(body.get("username"), body.get("name"), body.get("password"),
                                        body.get("role") or "editor", by=self.user["username"])
            self.record.add("account_created", "person", username=user["username"], role=user["role"])
            return {"users": self.accounts.list()}

        @s.route("POST", "/api/accounts/remove")
        def remove_account(body, q):
            admin()
            if str(body.get("username") or "").lower() == self.user["username"].lower():
                raise ValueError("You cannot remove your own account while signed in to it.")
            self.accounts.remove(body.get("username"))
            self.record.add("account_removed", "person", username=body.get("username"))
            return {"users": self.accounts.list()}

        @s.route("GET", "/api/config")
        def config(body, q):
            return {"stages": [{"id": st["id"], "name": st["name"], "url": self.stage_info.get(st["id"], {}).get("url"),
                                "running": self.procs.get(st["id"]) is not None and self.procs[st["id"]].poll() is None}
                               for st in STAGES],
                    "handovers": self.handover_status()}

        @s.route("GET", "/api/settings")
        def settings(body, q):
            return {"profile": self.gateway.profile(), "tasks": TASKS, "task_stage": TASK_STAGE, "task_kind": KIND,
                    "stages": [{"id": st["id"], "name": st["name"]} for st in STAGES], "keys": self.keys.status(),
                    "known": self.gateway.known_models(), "stage_settings": stage_settings.STAGE_SETTINGS,
                    "warnings": self.gateway.warnings(), "you_can_change": bool(self.user and self.user.get("role") == "admin")}

        @s.route("POST", "/api/settings")
        def save_settings(body, q):
            admin()
            on_before = self.gateway.profile()["stages"]["stage2"]["platforms"]
            prof = self.gateway.save_profile(body)
            for provider, key in (body.get("keys") or {}).items():
                if provider in ("anthropic", "openai_compat"):
                    self.keys.set(provider, str(key or ""))
                    self.record.add("key_changed", "person", provider=provider, set=bool(key))
            on = prof["stages"]["stage2"]["platforms"]
            for k, name in stage_settings.PLATFORM_NAMES.items():
                if (k in on) != (k in on_before):
                    self.record.add("connector_switched_" + ("on" if k in on else "off"), "person", platform=name)
                    if k not in on:
                        self.social.close(k)
            changed = {k: body[k] for k in ("pipeline", "models", "connections") if body.get(k)}
            if body.get("stages"):
                changed["stages"] = {sid: prof["stages"][sid] for sid in body["stages"]}
            if body.get("replace_own"):
                changed["replace_own"] = True
            self.record.add("profile_saved", "person", **changed, models_now={
                t: "follows the pipeline" if m["follow"] else f"{m['provider']}/{m['model']}" for t, m in prof["models"].items()})
            return {"profile": prof, "keys": self.keys.status(), "warnings": self.gateway.warnings()}

        # ---------------- your own model files (admins only): add, try, remove. The file stays where it is.

        def by_now() -> str:
            return f"{self.user['name']} ({self.user['username']})"

        def run_job(what: str, name: str, work: Callable) -> dict:
            with self._job_lock:
                if self.own_job.get("running"):
                    raise ValueError(f"Othello is still {self.own_job['doing']}. Wait for it to finish.")
                doing = {"add": f"checking {name}", "try": f"trying {name}"}[what]
                self.own_job = {"running": True, "what": what, "name": name, "doing": doing, "done": 0, "total": 0,
                                "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}

            def progress(done: int, total: int) -> None:
                self.own_job.update(done=done, total=total)

            def go() -> None:
                stamp = lambda: time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())   # noqa: E731
                try:
                    result = work(progress)
                    self.own_job.update(running=False, result=result, finished=stamp())
                except Exception as e:   # said in plain words on the Settings page
                    self.own_job.update(running=False, error=str(e), finished=stamp())
            threading.Thread(target=go, daemon=True, name=f"own-model-{what}").start()
            return dict(self.own_job)

        @s.route("GET", "/api/own-models")
        def own_models(body, q):
            return {"models": [{**m, "used_by": self.gateway.used_by("builtin", m["id"])} for m in self.gateway.own.status()],
                    "job": dict(self.own_job), "window": self.webview is not None}

        @s.route("POST", "/api/own-models")
        def own_add(body, q):
            admin()
            projector = str(body.get("projector") or "").strip() if body.get("vision") else None
            if body.get("vision") and not projector:
                raise ValueError("A model that sees pictures needs its projector file. Choose it, or untick “Reads pictures too”.")
            checked = self.gateway.own.check(body.get("name"), body.get("path"), projector, body.get("context"))
            by = by_now()

            def work(progress):
                model = self.gateway.own.add(checked, by, progress)
                self.gateway.refresh_own()
                self.record.add("own_model_added", by, model=model["id"], path=model["path"], size=model["size"],
                                sha256=model["sha256"], projector=model.get("projector"), context=model["context"],
                                file_says=model["file_says"])
                return {"added": model["id"]}
            return run_job("add", checked["id"], work)

        @s.route("POST", "/api/own-models/try")
        def own_try(body, q):
            admin()
            name = str(body.get("name") or "")
            m = next((x for x in self.gateway.own.status() if x["id"] == name), None)
            if m is None:
                raise ValueError(f"There is no model called “{name}”.")
            if m["problem"]:
                raise ValueError(m["problem"])
            by = by_now()

            def work(progress):
                started = time.time()
                try:
                    r = self.gateway._provider("builtin").chat(model=name, system="", user=TRY_QUESTION, max_tokens=60,
                                                               temperature=0.2)
                except Exception as e:
                    self.record.add("own_model_tried", by, model=name, ok=False, error=str(e)[:300])
                    raise ValueError(f"{name} did not answer: {e}") from None
                seconds = round(time.time() - started, 1)
                self.record.add("own_model_tried", by, model=name, ok=True, seconds=seconds)
                return {"answer": (r.text or "").strip()[:400], "seconds": seconds}
            return run_job("try", name, work)

        @s.route("POST", "/api/own-models/remove")
        def own_remove(body, q):
            admin()
            name = str(body.get("name") or "")
            used = self.gateway.used_by("builtin", name)
            if used:
                raise ValueError(f"Settings still uses {name} for {'; '.join(used)}. Choose another model there first.")
            if self.own_job.get("running") and self.own_job.get("name") == name:
                raise ValueError(f"Othello is still {self.own_job['doing']}. Wait for it to finish.")
            gone = self.gateway.own.remove(name)
            self.gateway.refresh_own()
            self.record.add("own_model_removed", "person", model=name, path=gone["path"], note="the file stays where it is")
            return {"models": self.gateway.own.status()}

        @s.route("POST", "/api/files/choose")
        def choose_file(body, q):
            """Opens the computer's own "choose a file" window (pywebview's file dialog), in Othello's window only."""
            admin()
            wv = self.webview
            if wv is None or not getattr(wv, "windows", None):
                raise ValueError("The “Choose a file” window opens only in Othello's own window. Type the file's full path instead.")
            near = Path(str(body.get("near") or "")).expanduser()
            start = str(near.parent) if str(near) not in ("", ".") and near.parent.is_dir() else str(Path.home())
            got = wv.windows[0].create_file_dialog(wv.FileDialog.OPEN, directory=start, allow_multiple=False,
                                                   file_types=("Model files (*.gguf)", "All files (*.*)"))
            if not got:
                return {"path": None}
            return {"path": str(got if isinstance(got, str) else got[0])}

        @s.route("GET", "/api/engine")
        def engine_status(body, q):
            return self.gateway.engine().status()

        @s.route("POST", "/api/engine/download")
        def engine_download(body, q):
            admin()
            ids = [str(m) for m in body.get("models") or []]
            out = self.gateway.engine().start_download(ids or None, offline=False)
            self.record.add("models_download_started", "person", models=ids)
            return out

        @s.route("POST", "/api/engine/cancel")
        def engine_cancel(body, q):
            self.gateway.engine().cancel_download()

        @s.route("GET", "/api/headlines")
        def headline_state(body, q):
            return self.headlines.status()

        @s.route("POST", "/api/headlines")
        def headline_model(body, q):
            admin()
            what = body.get("what")
            if what not in ("download", "cancel", "remove"):
                raise ValueError("unknown action")
            getattr(self.headlines, what)()
            self.record.add("headline_model_" + what, "person")
            return self.headlines.status()

        @s.route("GET", "/api/clavis")
        def clavis_status(body, q):
            from v2.clavis import load_gdelt_choice
            c = self.clavis
            up = bool(c and c.state == "running")
            return {"built_in": up, "url": (c.info or {}).get("url") if c else None, "state": c.state if c else "missing",
                    "window": bool(c and c.webview), "files_found": bool(c and c.available),
                    "gdelt_choice": load_gdelt_choice(self.host_dir),
                    "gdelt_files": (c.last_status or {}).get("gdelt_files") if up else None}

        @s.route("POST", "/api/clavis")
        def clavis_save(body, q):
            admin()
            from v2.clavis import save_gdelt_choice
            choice = save_gdelt_choice(self.host_dir, str(body.get("gdelt") or ""))
            self.record.add("gdelt_files_choice", "person", choice=choice)
            return {"gdelt_choice": choice, "note": "Takes effect when Othello next starts."}

        # -------------------------------------------------- the Clavis tab

        @s.route("GET", "/api/clavis/tab")
        def clavis_tab(body, q):
            """What the tab shows now: is the plugin there, and what is open in the browser view. Never waits for it."""
            c = self.clavis
            return {"state": c.state if c else "missing", "message": c.message() if c else NO_CLAVIS, "note": c.note if c else "",
                    "home": c.home if c else None, "restarts": c.restarts if c else 0, "native": self.tab.native, "problem": self.tab.problem,
                    "view": dict(self.tab.state), "asked": self.link_asked}

        @s.route("POST", "/api/clavis/open")
        def clavis_open(body, q):
            return self.open_in_clavis(str(body.get("url") or ""))

        @s.route("POST", "/api/clavis/go")
        def clavis_go(body, q):
            """The tab's own box: an address opens that page, words are searched in Clavis, nothing goes to its first page."""
            import re
            import urllib.parse
            text = " ".join(str(body.get("text") or "").split())[:2000]
            c = self.clavis_running()
            if body.get("first") and self.tab.used:      # a link came first; the first page may not replace it
                return {"url": self.tab.state["url"]}
            if not text:
                url = c.home
            elif text.startswith(c.home):        # Clavis's own page, opened again
                url = text
            elif re.match(r"^https?://", text, re.I) or re.match(r"^[^\s/]+\.[a-z]{2,}([/:?#]\S*)?$", text, re.I):
                return self.open_in_clavis(text if "://" in text else "https://" + text)
            else:
                url = c.home + "#/search?" + urllib.parse.urlencode({"q": text, "m": "browse", "t": "all"})
            self.tab.navigate(url)
            return {"url": url}

        @s.route("POST", "/api/clavis/do")
        def clavis_do(body, q):
            self.tab.act(str(body.get("what") or ""))

        @s.route("POST", "/api/clavis/place")
        def clavis_place(body, q):
            """Where the page keeps room for the browser view, in the page's own pixels; hidden while the plugin is away."""
            try:
                self.tab.place(*(body.get(k) or 0 for k in ("x", "y", "w", "h")), ratio=body.get("ratio") or 1,
                               visible=bool(body.get("visible")) and bool(self.clavis and self.clavis.state == "running"))
            except TypeError:
                raise ValueError("a place is four numbers")
            self.saved.front()

        # -------------------------------------------------- the Saved posts window (v2/saved.py)

        @s.route("GET", "/api/saved")
        def saved(body, q):
            w = self.saved.state()
            return {"items": sorted(self.saved.items() + self.stage2_posts(), key=lambda x: x["saved_at"] or "", reverse=True),
                    "window": w, "room": [self.saved.room["w"], self.saved.room["h"]], "native": self.saved.view.native, "problem": self.saved.view.problem}

        @s.route("GET", "/api/saved/window")
        def saved_window(body, q):
            return {"window": self.saved.state(), "native": self.saved.view.native, "count": len(self.saved.items())}

        @s.route("POST", "/api/saved/window")
        def saved_change(body, q):
            if body.get("open") and not (self.saved_page / "index.html").is_file():
                raise ValueError(NO_CLAVIS)
            return {"window": self.saved.set_window(body)}

        @s.route("POST", "/api/saved/room")
        def saved_room(body, q):
            self.saved.set_room(body.get("w") or 1200, body.get("h") or 800, body.get("ratio") or 1)

        @s.route("POST", "/api/saved/add")
        def saved_add(body, q):
            """One press: the page that is open now. In a web browser Othello's page says which one that is."""
            return self.save_post(str(body.get("url") or ""), str(body.get("title") or ""))

        @s.route("POST", "/api/saved/remove")
        def saved_remove(body, q):
            gone = self.saved.remove(str(body.get("id") or ""))
            self.record.add("saved_post_removed", "person", url=gone["url"], title=gone["title"])

        @s.route("POST", "/api/saved/open")
        def saved_open(body, q):
            """A saved item's link opens in the Clavis tab, as every link in Othello does."""
            if not self.tab.native:
                return {"url": str(body.get("url") or "")}      # the page around the window opens it
            got = self.open_in_clavis(str(body.get("url") or ""))
            self.link_asked += 1
            return got

        @s.route("POST", "/plugin/save", open_route=True)
        def plugin_save(body, q, headers):
            """“Save post” on one of Clavis's own results. The plugin's key opens this, and only while someone is signed in."""
            c = self.clavis
            if c is None or not secrets.compare_digest(headers.get("X-Plugin-Key") or "", c.window_key):
                raise ApiError(403, "not allowed")
            if self.require_sign_in and not self.user:
                raise PermissionError("Sign in to Othello first.")
            return self.save_post(*(str(body.get(k) or "") for k in ("url", "title", "source", "date")))

        @s.route("POST", "/api/social/place")
        def social_place(body, q):
            """Where Stage 2's page keeps room for a platform's view, in Othello's own page's pixels. Only one is shown."""
            try:
                self.social.place(str(body.get("platform") or "") or None, *(body.get(k) or 0 for k in ("x", "y", "w", "h")),
                                  ratio=body.get("ratio") or 1, visible=bool(body.get("visible")))
            except TypeError:
                raise ValueError("a place is four numbers")
            self.saved.front()

        @s.route("POST", "/api/clavis/restart")
        def clavis_restart(body, q):
            if self.clavis is None:
                raise ValueError(NO_CLAVIS)
            self.record.add("clavis_restarted", "person")
            threading.Thread(target=self.clavis.restart, name="clavis-restart", daemon=True).start()

        @s.route("POST", "/api/clavis/read")
        def clavis_read(body, q):
            """Only where there is no browser view (Othello running in a web browser): the page's text, read through
            Clavis, which honours robots.txt. It is shown once and kept nowhere."""
            got = self.clavis_running().ask("/v1/read", {"url": str(body.get("url") or "")}, timeout=40)
            return {k: got.get(k) for k in ("url", "title", "site", "published", "authors", "text")}

        @s.route("POST", "/plugin/browse", open_route=True)
        def plugin_browse(body, q, headers):
            c = self.clavis
            if c is None or not secrets.compare_digest(headers.get("X-Plugin-Key") or "", c.window_key):
                raise ApiError(403, "not allowed")
            return {"opened": bool(c.browse(str(body.get("url") or ""), body.get("capture")))}

        @s.route("GET", "/api/record")
        def record(body, q):
            return {"entries": self.record.entries(), "check": self.record.verify()}

        def stage_of(headers) -> str:
            token = headers.get("X-Token") or ""
            for sid, info in self.stage_info.items():
                if secrets.compare_digest(token, info["gateway_token"]):
                    return sid
            raise ApiError(403, "not allowed")

        @g.route("GET", "/api/models/which", open_route=True)
        def which(body, q, headers):
            """Which model does each task, so a stage's page can say so (and that it is chosen in Settings). No keys."""
            stage_of(headers)
            return {"tasks": {t: ("none" if m["provider"] == "none" else f"{m['provider']}/{m['model']}")
                              for t, m in self.gateway.profile()["models"].items()},
                    "choosable": list(CHOOSABLE), "choices": self.gateway.choices()}

        @g.route("GET", "/api/settings/stage", open_route=True)
        def stage_settings_for(body, q, headers):
            """A stage's own settings (v2/common/settings.py). Each stage sees only its own."""
            return {"settings": self.gateway.profile()["stages"].get(stage_of(headers), {})}

        @g.route("POST", "/api/social", open_route=True)
        def social(body, q, headers):
            """Stage 2's page works the platforms' views through here; no other stage may. What a view shows is never
            sent on by itself: "read" is asked only when the person presses Save to Othello."""
            if stage_of(headers) != "stage2":
                raise ApiError(403, "only Stage 2 uses Social Sources")
            if not self.user and self.require_sign_in:
                raise PermissionError("Sign in to Othello first.")
            what, platform = body.get("what"), str(body.get("platform") or "")
            if what == "state":
                return self.social.state(platform or None)
            if platform not in self.gateway.profile()["stages"]["stage2"]["platforms"] and what != "forget":
                raise ValueError("An admin has switched this platform off in Settings (2 · Social media).")
            if what == "open":
                return self.social.open(platform, str(body.get("url") or "") or None)
            if what == "do":
                self.social.act(platform, str(body.get("act") or ""))
                return self.social.state(platform)
            if what == "read":
                return self.social.read(platform)
            if what == "forget":
                return self.social.forget(platform)
            raise ValueError("unknown action")

        @g.route("POST", "/api/models/chat", open_route=True)
        def chat(body, q, headers):
            sid = stage_of(headers)

            def ask(on_text=None, on_note=None) -> dict:
                out = self.gateway.chat(body, on_text, on_note)
                self.record.add("model_call", sid, task=body.get("task"), model=out["model"], version=out["version"],
                                seconds=out["seconds"], **({"picked_by_person": True} if body.get("model") else {}))
                return out
            if not body.get("stream"):
                return ask()

            def live(emit) -> dict:
                sent = [0.0]

                def on_text(text: str) -> None:      # at most ten times a second, so a fast model is not slowed down
                    if time.time() - sent[0] >= 0.1:
                        sent[0] = time.time()
                        emit({"text": text})
                return ask(on_text, lambda words: emit({"note": words}))
            return Stream(live)

        @g.route("POST", "/api/headlines", open_route=True)
        def translate(body, q, headers):
            """Headlines from Stage 1: which language each is in, and its English when the translator is on this computer."""
            sid = stage_of(headers)
            if sid != "stage1":
                raise ApiError(403, "only Stage 1 sends headlines")
            started = time.time()
            out = self.headlines.run([r for r in body.get("rows") or [] if isinstance(r, dict)])
            done = sum(1 for r in out["rows"] if r.get("en"))
            if done:
                self.record.add("headlines_translated", sid, headlines=done, model="MADLAD-400 3B, on this computer",
                                seconds=round(time.time() - started, 1))
            return out

    # -------------------------------------------------- who is signed in

    def sign_in(self, user: dict) -> None:
        self.user = {k: user[k] for k in ("username", "name", "role")}
        self.shell_record_person()
        self.record.add("signed_in", self.user["username"], role=self.user["role"])
        for sid in self.stage_info:
            self.tell(sid)

    def sign_out(self) -> None:
        if self.user:
            self.record.add("signed_out", self.user["username"])
        self.user = None
        self.saved.set_window({"open": False})
        self.tab.place(0, 0, 0, 0, visible=False)
        self.social.close_all()
        for sid in self.stage_info:
            self.tell(sid)

    # -------------------------------------------------- the Clavis tab

    def clavis_running(self):
        from v2.common.clients import ServiceError
        c = self.clavis
        if c is None or c.state != "running":
            raise ServiceError(c.message() if c else NO_CLAVIS)
        return c

    def social_connectors(self) -> list[dict]:
        return self.clavis_running().ask("/v1/social/platforms", {}, timeout=4)["platforms"]

    def open_in_clavis(self, url: str) -> dict:
        """Every link a person presses in Othello comes here. Clavis checks it, and its tab opens it; no other browser
        ever does. If Clavis is away, the link is not opened, and the tab says why."""
        from v2.clavis import PluginDown
        from v2.common.clients import ServiceError
        c = self.clavis_running()
        try:
            to = c.ask("/v1/open", {"url": url}, timeout=5)["url"]
        except PluginDown as e:
            raise ServiceError(f"{e} The link was not opened. Othello is not affected.")
        self.tab.navigate(to)
        self.record.add("link_opened_in_clavis", "person", url=to[:500])
        return {"url": to, "native": self.tab.native}

    def link_from_window(self, url: str) -> None:
        """A link Othello's window would have given to the computer's own browser: the Clavis tab takes it instead."""
        def go():
            try:
                self.open_in_clavis(url)
            except Exception as e:
                self.record.add("link_not_opened", "system", why=str(e)[:200])
            self.link_asked += 1
        threading.Thread(target=go, name="link", daemon=True).start()

    # -------------------------------------------------- saved posts

    def page_in_view(self) -> dict:
        """The page a person is looking at in the Clavis tab or in Social Sources: its address and its title."""
        for tab in [self.tab, *self.social.tabs.values()]:
            if tab.place_["visible"]:
                return {"url": tab.state["url"], "title": tab.state["title"]}
        raise ValueError("Open a page in Clavis or in Social Sources first, then save it.")

    def save_post(self, url: str = "", title: str = "", source: str = "", date: str = "") -> dict:
        if not url:
            url, title = self.page_in_view().values()
        home = self.clavis.home if self.clavis else None
        if home and url.startswith(home):
            raise ValueError("This is one of Clavis's own pages. Press “Save post” on a result, or open the page you want to keep.")
        by = f"{self.user['name']} ({self.user['username']})" if self.user else "a person"
        got = self.saved.add(url, by, title, source, date)
        if not got["already"]:
            self.record.add("saved_post_added", "person", url=got["url"], title=got["title"])
            threading.Thread(target=self.describe_saved, args=(got,), name="saved-post", daemon=True).start()
        return got

    def describe_saved(self, item: dict) -> None:
        """The source and date are asked for after saving, so the press never waits: a platform's connector knows them from
        the address, and Clavis reads them on a news page (honouring robots.txt). What nobody says stays unknown."""
        from v2.saved import platform_of
        c = self.clavis
        if c is None or c.state != "running":
            return
        try:
            if platform_of(item["url"]) in ("x", "tiktok", "youtube"):
                ask = self.gateway.profile()["stages"]["stage2"]["embed"]        # an admin's choice, as in Stage 2
                got = c.ask("/v1/social/post", {"url": item["url"], "title": item["title"] or "", "selected": "", "ask": ask}, timeout=20)
                self.saved.learn(item["id"], title=got.get("title"), source=got.get("author"), date=got.get("posted_at"))
            elif not item["date"]:
                got = c.ask("/v1/read", {"url": item["url"]}, timeout=40)
                self.saved.learn(item["id"], title=None if item["title"] else got.get("title"), source=got.get("site"), date=got.get("published"))
        except Exception:
            pass                                 # a page that may not be read, or no single post: the item stays as it is

    def stage2_posts(self) -> list[dict]:
        """The posts saved in Stage 2, for the Saved posts window to list. Asked of Stage 2 itself; if it is away, none."""
        import urllib.request
        info = self.stage_info.get("stage2") or {}
        if not info.get("url"):
            return []
        try:
            req = urllib.request.Request(info["url"] + "api/posts/brief", headers={"X-Token": info["token"]})
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=4) as r:
                return [{**p, "stage2": True} for p in json.loads(r.read())["posts"]]
        except (OSError, ValueError, KeyError):
            return []

    def shell_record_person(self) -> None:
        self.record.person = lambda: f"{self.user['name']} ({self.user['username']})" if self.user else None

    def attach_window(self, window) -> None:
        """Othello's own window is about to open: the Clavis tab and Social Sources get their views in it, and a link the window
        would have given to the computer's own browser comes to that tab instead."""
        from v2.webtab import keep_links_inside
        self.tab.attach(window)
        self.social.attach(window)
        self.saved.view.home = f"http://127.0.0.1:{self.shell.port}/saved/index.html"
        self.saved.view.attach(window)

        def keep():
            keep_links_inside(self.link_from_window)     # returns nothing: pywebview reads what an event's reader returns
        if hasattr(window.events, "before_show"):
            window.events.before_show += keep
        window.events.loaded += keep

    def tell(self, sid: str) -> None:
        """Tells a stage who is signed in (or that no one is), with the key only the host and that stage hold."""
        info = self.stage_info.get(sid) or {}
        if not info.get("url"):
            return
        import urllib.request
        user = {"username": self.user["username"], "name": f"{self.user['name']} ({self.user['username']})",
                "role": self.user["role"]} if self.user else None
        req = urllib.request.Request(info["url"] + "api/who", data=json.dumps({"user": user}).encode(), method="POST",
                                     headers={"Content-Type": "application/json", "X-Host-Key": info["host_key"]})
        try:
            urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=10).read()
        except OSError as e:
            self.record.add("stage_not_told", "system", stage=sid, error=str(e))

    def handover_status(self) -> list[dict]:
        out = []
        for src, dst in HANDOVERS:
            f = self.data / src / "outbox" / "handover.json"
            out.append({"from": src, "to": dst, "exists": f.exists(),
                        "updated": time.strftime("%Y-%m-%d %H:%M", time.localtime(f.stat().st_mtime)) if f.exists() else None,
                        "updated_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(f.stat().st_mtime)) if f.exists() else None})
        return out

    # -------------------------------------------------- stages

    def start(self, shell_port: int = 0) -> str:
        self.shell.serve(shell_port)
        self.gw.serve(0)
        if self.builtin_clavis:
            from v2.clavis import ClavisPlugin, gdelt_files_setting, load_gdelt_choice
            self.clavis = ClavisPlugin(self.data / "clavis", log=lambda m: self.record.add("clavis", "system", note=m),
                                       gdelt_files=gdelt_files_setting(choice=load_gdelt_choice(self.host_dir)),
                                       port=self.clavis_port)
            self.clavis.window_url = f"http://127.0.0.1:{self.shell.port}/plugin/browse"
            self.clavis.start()
            info = self.clavis.info              # kept even if it did not start: a later start uses the same address
            if info:
                self.clavis_service, self.clavis_file = info["url"], info["file"]
        for st in STAGES:
            self.start_stage(st)
        threading.Thread(target=self._copy_handovers, name="handovers", daemon=True).start()
        self.record.add("host_started", "system", stages=[s["id"] for s in STAGES])
        return f"http://127.0.0.1:{self.shell.port}/"

    def start_stage(self, st: dict) -> None:
        folder = self.data / st["id"]
        folder.mkdir(parents=True, exist_ok=True)
        token, gw_token, host_key = secrets.token_urlsafe(24), secrets.token_urlsafe(24), secrets.token_urlsafe(24)
        ready = folder / "ready.json"
        ready.unlink(missing_ok=True)
        allow = [f"127.0.0.1:{self.gw.port}"] + list(self.extra_allow.get(st["id"], []))
        clavis = (self.clavis_service or self._clavis_url()) if st.get("clavis") else None
        if clavis:
            allow.append(clavis)
        env = {k: v for k, v in os.environ.items() if not k.endswith(("_API_KEY", "_TOKEN", "_SECRET"))}
        env["PYTHONPATH"] = str(ROOT.parent)
        if self.clavis_file:
            env["OTHELLO_CLAVIS_SERVICE"] = self.clavis_file      # the built-in Clavis's address and key
        elif self.clavis_service and os.environ.get("OTHELLO_CLAVIS_SERVICE"):
            env["OTHELLO_CLAVIS_SERVICE"] = os.environ["OTHELLO_CLAVIS_SERVICE"]
        env["OTHELLO_STAGE_TOKEN"], env["OTHELLO_GATEWAY_TOKEN"], env["OTHELLO_HOST_KEY"] = token, gw_token, host_key
        cmd = stage_command(st["module"]) + ["--dir", str(folder), "--port", "0",
               "--gateway", f"http://127.0.0.1:{self.gw.port}",
               "--allow", ",".join(allow), "--shell-origin", f"http://127.0.0.1:{self.shell.port}"]
        if self.require_sign_in:
            cmd.append("--require-sign-in")
        log = open(folder / "helper.log", "ab")
        kwargs = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if sys.platform.startswith("win") else {}
        self.procs[st["id"]] = subprocess.Popen(cmd, cwd=str(folder), env=env, stdout=log, stderr=subprocess.STDOUT, **kwargs)
        port = None
        for _ in range(600):  # wait until the helper says which port it took (up to a minute on a slow computer)
            if ready.exists():
                try:
                    port = json.loads(ready.read_text())["port"]
                    break
                except (OSError, ValueError, KeyError):
                    pass
            if self.procs[st["id"]].poll() is not None:
                break
            time.sleep(0.1)
        if port is None:
            self.record.add("stage_failed_to_start", "system", stage=st["id"], log=str(folder / "helper.log"))
            self.stage_info[st["id"]] = {"url": None, "token": token, "gateway_token": gw_token, "host_key": host_key}
            return
        self.stage_info[st["id"]] = {"url": f"http://127.0.0.1:{port}/", "token": token, "gateway_token": gw_token,
                                     "host_key": host_key, "allow": allow}
        if self.user:
            self.tell(st["id"])

    def _clavis_url(self) -> str | None:
        from v2.common.clients import clavis_service_file
        try:
            return json.loads(clavis_service_file().read_text())["url"]
        except (OSError, ValueError, KeyError):
            return "127.0.0.1:42072"   # Clavis's usual address, allowed even before Clavis is opened

    def _copy_handovers(self) -> None:
        jobs = [(src, "handover.json", dst, f"{src}.json") for src, dst in HANDOVERS]
        jobs += [(src, name, dst, name) for src, name, dst in PASSED_ON]
        seen: dict[tuple, float] = {}
        while not self._stop.is_set():
            for src, name, dst, as_name in jobs:
                f, key = self.data / src / "outbox" / name, (src, name, dst)
                try:
                    if not f.exists() or f.stat().st_mtime == seen.get(key):
                        continue
                    at = f.stat().st_mtime
                    target = self.data / dst / "inbox" / as_name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    if target.exists():
                        target.chmod(0o644)
                    shutil.copyfile(f, target)
                    target.chmod(0o444)   # read-only for the receiving stage
                except OSError:           # the file is being written or read just now: the next look copies it
                    continue
                seen[key] = at
                self.record.add("handover_copied", "system", source=src, to=dst, **({} if name == "handover.json" else {"file": name}))
            self._stop.wait(1.0)

    def stop(self) -> None:
        self._stop.set()
        for p in self.procs.values():
            p.terminate()
        for p in self.procs.values():
            try:
                p.wait(timeout=10)
            except subprocess.TimeoutExpired:
                p.kill()
        self.gateway.close()
        self.social.stop()
        if self.clavis is not None:
            self.clavis.stop()


def stage_command(module: str) -> list[str]:
    """How a stage's helper is started: with Python's -m from the source, or by the packaged app's own program,
    which runs one stage when given --stage (packaging/othello_v2_app.py)."""
    if getattr(sys, "frozen", False):
        return [sys.executable, "--stage", module]
    return [sys.executable, "-m", module]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="othello-v2")
    parser.add_argument("--data-dir", default=os.environ.get("OTHELLO_DATA_DIR") or str(Path.home() / "OthelloData" / "v2"))
    parser.add_argument("--port", type=int, default=0)
    parser.add_argument("--browser", action="store_true", help="open in the browser instead of Othello's own window")
    parser.add_argument("--no-window", action="store_true", help="serve only (for tests)")
    parser.add_argument("--selftest", action="store_true", help="check the app without opening a window")
    parser.add_argument("--engine-chat", nargs="+", help="selftest: a small chat model (and its projector) to run")
    parser.add_argument("--check-window", action="store_true", help="check that Othello's own window can open, then stop")
    parser.add_argument("--check-tab", metavar="REPORT", help="use the Clavis tab once in Othello's own window, write a report, then stop")
    parser.add_argument("--report", help="selftest and check-window: also write the report to this file")
    args = parser.parse_args(argv)
    if args.check_window:
        from othello.window_check import check_window
        return check_window(args.report)
    if args.check_tab:
        from v2.tab_check import check_tab
        return check_tab(args.check_tab)
    if args.selftest:
        from v2.selftest import selftest
        return selftest(args.engine_chat, args.report)
    from v2.clavis import PAGE_PORT
    host = Host(Path(args.data_dir), clavis_port=PAGE_PORT)
    url = host.start(args.port)
    print(f"Othello v2 is at {url}", flush=True)
    try:
        if args.no_window:
            while True:
                time.sleep(3600)
        elif args.browser:
            import webbrowser
            webbrowser.open(url)
            while True:
                time.sleep(3600)
        else:
            from othello.window_check import load_window_library, open_in_browser_instead
            try:
                load_window_library()
            except Exception as exc:     # Othello still works in the browser; say why, in plain words
                open_in_browser_instead(url, exc, "Othello", details=host.host_dir / "window-error.txt",
                                        missing="Parts that need Othello's own window, such as the research windows "
                                                "for social media and choosing a file, do not work in the browser.")
                return 1
            import webview
            try:
                webview.settings["ALLOW_DOWNLOADS"] = True   # Stage 3's exports can also be saved where you choose
            except (AttributeError, TypeError):
                pass
            if host.clavis is not None:
                host.clavis.attach_window(webview)    # research windows for X and TikTok open from here
            host.webview = webview                    # Settings' "Choose a file…" opens the computer's own file window
            window = webview.create_window("Othello", url, width=1360, height=900, min_size=(900, 600))
            host.attach_window(window)
            webview.start(private_mode=False, storage_path=str(host.host_dir / "webview"))
    except KeyboardInterrupt:
        pass
    finally:
        host.stop()
    return 0


if __name__ == "__main__":
    sys.exit(main())
