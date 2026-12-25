"""Clavis Othello, connected to Othello as a plugin.

Clavis Othello is an app of its own (DevGroup2313/Clavis-Othello, a git submodule at vendor/clavis-othello pinned to one
commit; "All rights reserved", used with its author's permission, and its notice stays with its files). Othello carries
it in its download, starts it as a separate program, and talks to it over this computer's own address with a key:

- the news search, reading a page and GDELT's 15-minute files, which the stages ask for (credited to The GDELT Project,
  https://www.gdeltproject.org/): about 9 MB downloaded every 15 minutes while Othello is open (4 MB in English only),
  the last 12 hours filled at first, 4 days kept, only each article's address, outlet, title, time, language and the
  names GDELT found in it. Settings chooses all languages, English only, or off;
- checking a link before the Clavis tab opens it, and Clavis's own page, which that tab shows first (v2/webtab.py);
- research windows, where a person browses X or TikTok themselves and presses "Save to Othello". The plugin asks for
  one; Othello's own window system opens it, so its sign-ins are kept in Othello's browser storage.

If the plugin crashes or hangs, Othello is not affected. Nothing in Othello waits for it beyond a few seconds, a watch
looks at it every few seconds, and a plugin that ended or stopped answering is closed and started again at the same
address with the same key, so the stages find it as before. After several failures in a few minutes it is left stopped,
and the Clavis tab says so with a button to start it again.
"""

from __future__ import annotations

import importlib.util
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Callable

from v2.common.clients import ServiceError

ROOT = Path(__file__).resolve().parent.parent
PLUGIN = Path("platforms") / "othello" / "clavis_othello.py"
PAGE_PORT = 42082     # the plugin's usual address: the same at each opening, so Clavis's page finds its library again


def clavis_dir() -> Path | None:
    """Where Clavis Othello's files are: OTHELLO_CLAVIS_DIR, the packaged app's folder, or the submodule."""
    places = [os.environ.get("OTHELLO_CLAVIS_DIR")]
    if getattr(sys, "_MEIPASS", None):
        places.append(str(Path(sys._MEIPASS) / "clavis-othello"))
    places.append(str(ROOT / "vendor" / "clavis-othello"))
    for p in places:
        if p and (Path(p) / PLUGIN).is_file():
            return Path(p)
    return None


def plugin_command() -> list[str] | None:
    """Clavis Othello's own program beside Othello's in the packaged app, or its file run with Python."""
    if getattr(sys, "frozen", False):
        exe = Path(sys.executable).parent / ("Clavis Othello.exe" if sys.platform.startswith("win") else "Clavis Othello")
        return [str(exe)] if exe.is_file() else None
    where = clavis_dir()
    return [sys.executable, "-I", str(where / PLUGIN)] if where else None


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def free_port(wanted: int = 0) -> int:
    for port in dict.fromkeys((wanted, 0)):
        with socket.socket() as s:
            if not sys.platform.startswith("win"):
                s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                s.bind(("127.0.0.1", port))
                return s.getsockname()[1]
            except OSError:
                continue
    raise OSError("no free address on this computer")


class PluginDown(ServiceError):
    """The plugin gave no answer; the message is meant for a person."""


class ClavisPlugin:
    """Starts Clavis Othello as its own program, watches it, and starts it again if it ends or stops answering."""

    WATCH_EVERY = 3.0        # seconds between two looks
    ANSWER_WITHIN = 4.0      # a look that takes longer counts as no answer
    MISSES = 3               # looks without an answer before a running plugin counts as frozen
    TRIES, WITHIN = 4, 300   # starts again at most this often, in this many seconds

    def __init__(self, folder: Path, log: Callable[[str], None] | None = None, gdelt_files: dict | None = None,
                 port: int = 0, command: list[str] | None = None):
        self.folder = Path(folder)
        self.gdelt_files = gdelt_files
        self.log = log or (lambda msg: None)
        self.command = command
        self.wanted_port = port
        self.key = secrets.token_urlsafe(32)
        self.window_key = secrets.token_urlsafe(32)
        self.window_url: str | None = None       # where the plugin asks for a research window (the host's own address)
        self.proc: subprocess.Popen | None = None
        self.info: dict | None = None
        self.last_status: dict | None = None
        self.state, self.note = "stopped", ""
        self.webview = None
        self.research = None
        self.windows: dict = {}                  # one research window per platform
        self.restarts = 0                        # times it was started again by the watch, so the tab can say so
        self._starts: list[float] = []
        self._misses = 0
        self._stop = threading.Event()
        self._lock = threading.RLock()
        self._watching: threading.Thread | None = None

    # -------------------------------------------------- the program

    @property
    def available(self) -> bool:
        return (self.command or plugin_command()) is not None

    def start(self) -> dict | None:
        """Start the plugin and its watch. Returns its address, key and service.json path, or None if its files are
        missing or it did not start; Othello runs without it, and the Clavis tab says why."""
        if not self.available:
            self.state, self.note = "missing", "Clavis Othello's files were not found."
            self.log("Clavis Othello's files were not found (vendor/clavis-othello)")
            return None
        for port in (self.wanted_port, 0):       # another program may take the address just as the plugin starts
            self.info = {"url": f"http://127.0.0.1:{free_port(port)}", "key": self.key, "file": str(self.folder / "service.json")}
            ok = self._launch()
            if ok:
                break
        if self._watching is None:
            self._watching = threading.Thread(target=self._watch, name="clavis-watch", daemon=True)
            self._watching.start()
        return self.info if ok else None

    def _launch(self) -> bool:
        with self._lock:
            self._end()
            self.state, self.note = "starting", ""
            self._starts.append(time.time())
            self.folder.mkdir(parents=True, exist_ok=True)
            try:
                os.chmod(self.folder, 0o700)
            except OSError:
                pass
            env = {k: v for k, v in os.environ.items() if not k.endswith(("_API_KEY", "_TOKEN", "_SECRET"))}
            env["CLAVIS_OTHELLO_KEY"] = self.key
            if self.window_url:
                env["CLAVIS_OTHELLO_WINDOW"], env["CLAVIS_OTHELLO_WINDOW_KEY"] = self.window_url, self.window_key
            if getattr(sys, "frozen", False):
                env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"      # a program of its own, not a part of Othello's
            cmd = list(self.command or plugin_command()) + ["--plugin", "--folder", str(self.folder),
                                                            "--port", self.info["url"].rsplit(":", 1)[1]]
            if self.gdelt_files:
                cmd += ["--gdelt", json.dumps(self.gdelt_files)]
            flags = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0)} if sys.platform.startswith("win") else {}
            try:
                with open(self.folder / "plugin.log", "ab") as out:
                    # its input stays open as long as Othello runs: when it closes, the plugin ends itself
                    self.proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=out, stderr=subprocess.STDOUT, env=env, **flags)
            except OSError as e:
                self.state, self.note = "stopped", f"It could not be started: {e}"
                self.log(self.note)
                return False
            proc = self.proc
        end = time.time() + 40
        while time.time() < end and proc.poll() is None and not self._stop.is_set():
            if self._look():
                self.state, self.note, self._misses = "running", "", 0
                self._tell_window()
                self.log(f"Clavis Othello is running at {self.info['url']}")
                return True
            time.sleep(0.15)
        self.state = "stopped"
        self.note = "It did not start." if proc.poll() is None else f"It ended while starting (code {proc.returncode})."
        self.log("Clavis Othello: " + self.note)
        return False

    def _end(self) -> None:
        p, self.proc = self.proc, None
        if p is None:
            return
        for step in (p.terminate, p.kill):
            if p.poll() is not None:
                break
            try:
                step()
                p.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                pass
        try:
            p.stdin.close()
        except (OSError, ValueError, AttributeError):
            pass

    def _look(self) -> bool:
        try:
            self.last_status = self.ask("/v1/status", timeout=self.ANSWER_WITHIN)
            return True
        except (PluginDown, ValueError):
            return False

    def _watch(self) -> None:
        while not self._stop.wait(self.WATCH_EVERY):
            if self.state not in ("running", "frozen"):
                continue
            proc = self.proc
            if proc is not None and proc.poll() is None:
                if self._look():
                    self._misses = 0
                    if self.state == "frozen":
                        self.state, self.note = "running", ""
                    continue
                self._misses += 1
                if self._misses < self.MISSES:
                    self.state, self.note = "frozen", "It has stopped answering."
                    continue
                self._again("stopped answering")
            elif proc is not None:
                self._again(f"stopped unexpectedly (code {proc.returncode})")

    def _again(self, why: str) -> None:
        self.log(f"Clavis Othello {why}. Othello is not affected.")
        while not self._stop.is_set():
            self._starts = [t for t in self._starts if t > time.time() - self.WITHIN]
            if len(self._starts) >= self.TRIES:
                with self._lock:
                    self._end()
                self.state, self.note = "stopped", f"It {why}. It was started {len(self._starts)} times in a few minutes, so it was left stopped."
                self.log("Clavis Othello: " + self.note)
                return
            if self._launch():
                self.restarts += 1
                return
            self._stop.wait(1)

    def restart(self) -> bool:
        """A person asked for it: the count of failures begins again."""
        if self.info is None:
            return self.start() is not None
        self._starts.clear()
        return self._launch()

    def stop(self) -> None:
        self._stop.set()
        with self._lock:
            self._end()
        self.state = "stopped"
        try:
            (self.folder / "service.json").unlink()
        except OSError:
            pass

    # -------------------------------------------------- asking it

    def ask(self, path: str, body: dict | None = None, timeout: float = 6.0) -> dict:
        """One question to the plugin, never waiting longer than `timeout`. Its refusals are ValueErrors."""
        if self.info is None or self.proc is None:
            raise PluginDown("Clavis Othello is not running.")
        req = urllib.request.Request(self.info["url"] + path, data=None if body is None else json.dumps(body).encode(),
                                     headers={"X-Clavis-Key": self.key, "Content-Type": "application/json"})
        try:
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as e:
            try:
                d = json.loads(e.read())
            except ValueError:
                d = {}
            if e.code == 422:
                raise ValueError(d.get("refused") or "It was refused.") from None
            raise PluginDown(d.get("error") or f"Clavis Othello answered HTTP {e.code}.") from None
        except (OSError, ValueError) as e:
            raise PluginDown("Clavis Othello did not answer.") from e

    @property
    def home(self) -> str | None:
        return self.info["url"] + "/" if self.info else None

    def message(self) -> str:
        """What the Clavis tab says when there is no Clavis to show."""
        return {"running": "", "starting": "Clavis Othello is starting…",
                "frozen": "Clavis Othello has stopped answering. Othello is not affected, and will start it again in a moment.",
                "missing": "Clavis Othello is not installed with this copy of Othello, so links cannot be opened here. "
                           "The rest of Othello works as usual.",
                "stopped": "Clavis Othello is not running. The rest of Othello works as usual."}[self.state]

    # -------------------------------------------------- research windows, in Othello's own window system

    PLATFORM_NAMES = {"x": "X", "tiktok": "TikTok", "youtube": "YouTube", "instagram": "Instagram",
                      "facebook": "Facebook", "reddit": "Reddit"}

    def attach_window(self, webview) -> None:
        """Called with Othello's pywebview module before its window starts: research windows can now open."""
        self.webview = webview
        where = clavis_dir()
        if where is not None:
            self.research = _load("othello_clavis_research", where / "platforms" / "desktop" / "research.py")
        self._tell_window()

    def _tell_window(self) -> None:
        """The plugin offers research windows only while Othello's own window can open them."""
        if self.webview is not None and self.research is not None and self.window_url and self.state == "running":
            try:
                self.ask("/v1/window", {"open": True})
            except (PluginDown, ValueError):
                pass

    def browse(self, url: str, capture: dict | None = None) -> bool:
        """Each platform has its own research window, like a small app of its own: searching X again replaces only
        X's window, and TikTok's stays open. All the windows share Othello's browser storage, so a sign-in is kept."""
        if self.webview is None or self.research is None or not isinstance(capture, dict):
            return False
        platform = str(capture.get("platform") or "")
        with self._lock:
            w, _bridge = self.research.open_research_window(
                self.webview, url, capture, title=self.PLATFORM_NAMES.get(platform) or "Othello",
                by="a person, in Othello's research window", log=self.log, previous=self.windows.get(platform or "?"),
                background="#f7f4ed")
            if w is None:
                return False
            self.windows[platform or "?"] = w
            return True


GDELT_CHOICES = ("all", "english", "off")


def load_gdelt_choice(host_dir: Path) -> str:
    """The person's choice in Settings: "all" (English and other languages, the default), "english" or "off"."""
    try:
        choice = json.loads((Path(host_dir) / "clavis.json").read_text()).get("gdelt", "all")
    except (OSError, ValueError, AttributeError):
        choice = "all"
    return choice if choice in GDELT_CHOICES else "all"


def save_gdelt_choice(host_dir: Path, choice: str) -> str:
    if choice not in GDELT_CHOICES:
        raise ValueError("choose all, english or off")
    (Path(host_dir) / "clavis.json").write_text(json.dumps({"gdelt": choice}))
    return choice


def gdelt_files_setting(env=None, choice: str = "all") -> dict | None:
    """GDELT's 15-minute files: the choice in Settings, unless OTHELLO_GDELT_FILES says otherwise (0 or off, english,
    all). OTHELLO_GDELT_HOURS sets how far back the first start fills (12 by default, 96 at most)."""
    env = os.environ if env is None else env
    given = str(env.get("OTHELLO_GDELT_FILES", "")).strip().lower()
    if given in ("0", "no", "off", "false"):
        choice = "off"
    elif given in ("english", "all"):
        choice = given
    if choice == "off":
        return None
    try:
        hours = max(0.0, min(96.0, float(env.get("OTHELLO_GDELT_HOURS") or 12)))
    except ValueError:
        hours = 12.0
    return {"keep_days": 4, "backfill_hours": hours, "languages": "all" if choice == "all" else "english"}
