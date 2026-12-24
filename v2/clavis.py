"""Clavis, built into Othello: Othello starts Clavis's research service itself, so there is one download and no
separate Clavis app to open.

The code is Clavis's own, from DevGroup2313/Clavis-Othello (a git submodule at vendor/clavis-othello, pinned to one
commit; Clavis is "All rights reserved", and its notice stays with its files). Othello does not copy or change it:
it loads two files from that folder.

- platforms/desktop/service.py: search, news search, reading a page (robots.txt honoured), on 127.0.0.1 with a key.
  Othello also turns on its index of GDELT's 15-minute files (credited to The GDELT Project,
  https://www.gdeltproject.org/), in English and other languages by default: about 9 MB downloaded every 15 minutes
  while Othello is open (4 MB in English only), the last 12 hours filled at first, 4 days kept, only each article's
  address, outlet, title, time, language and the names GDELT found in it. Settings chooses all languages, English
  only, or off.
- platforms/desktop/research.py: the research window, where a person browses X or TikTok themselves, signed in with
  their own account, and presses "Save to Othello" on the posts they choose.

The service's address and key go to service.json in Othello's data folder (readable by this user only); the stages
read it there. The research window opens inside Othello's own window system (pywebview), so its sign-ins are kept in
Othello's browser storage, beside the main window's.
"""

from __future__ import annotations

import importlib.util
import json
import os
import sys
import threading
from pathlib import Path
from typing import Callable

ROOT = Path(__file__).resolve().parent.parent


def clavis_dir() -> Path | None:
    """Where Clavis-Othello's files are: OTHELLO_CLAVIS_DIR, the packaged app's folder, or the submodule."""
    places = [os.environ.get("OTHELLO_CLAVIS_DIR")]
    if getattr(sys, "_MEIPASS", None):
        places.append(str(Path(sys._MEIPASS) / "clavis-othello"))
    places.append(str(ROOT / "vendor" / "clavis-othello"))
    for p in places:
        if p and (Path(p) / "platforms" / "desktop" / "service.py").is_file():
            return Path(p)
    return None


def _load(name: str, path: Path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class BuiltInClavis:
    """Clavis's service, run inside Othello's host process."""

    def __init__(self, folder: Path, log: Callable[[str], None] | None = None, gdelt_files: dict | None = None):
        self.folder = Path(folder)
        self.gdelt_files = gdelt_files
        self.log = log or (lambda msg: None)
        self.service = None
        self.research = None
        self.webview = None
        self.window = None
        self.windows: dict = {}   # one research window per platform
        self.info: dict | None = None
        self._lock = threading.Lock()

    @property
    def available(self) -> bool:
        return clavis_dir() is not None

    def start(self) -> dict | None:
        """Start the service. Returns its address, key and service.json path, or None if Clavis's files are missing
        (for example, the submodule was not fetched: git submodule update --init)."""
        where = clavis_dir()
        if where is None:
            self.log("Clavis's files were not found (vendor/clavis-othello); Othello will look for a Clavis app instead")
            return None
        self.folder.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.folder, 0o700)
        except OSError:
            pass
        desktop = where / "platforms" / "desktop"
        self.service = _load("othello_clavis_service", desktop / "service.py")
        self.research = _load("othello_clavis_research", desktop / "research.py")
        # browse is offered only once Othello's own window is open (attach_window); until then, /v1/browse says so
        info = self.service.start(str(self.folder), agent=f"Clavis/{self.service.VERSION}", browse=None, port=0,
                                  gdelt_files=self.gdelt_files)
        if not info or "file" not in info:
            self.log("Clavis's service did not start")
            return None
        self.info = info
        self.log(f"Clavis (built in) is listening at {info['url']}")
        return info

    def attach_window(self, webview) -> None:
        """Called with Othello's pywebview module before its window starts: research windows can now open."""
        self.webview = webview
        if self.service is not None:
            self.service.STATE["browse"] = self.browse

    PLATFORM_NAMES = {"x": "X", "tiktok": "TikTok", "youtube": "YouTube", "instagram": "Instagram",
                      "facebook": "Facebook", "reddit": "Reddit"}

    def browse(self, url: str, capture: dict | None = None) -> bool:
        """Each platform has its own research window, like a small app of its own: searching X again replaces only
        X's window, and TikTok's stays open. All the windows share Othello's browser storage, so a sign-in is kept."""
        if self.webview is None or self.research is None or not isinstance(capture, dict):
            return False
        platform = str(capture.get("platform") or "")
        name = self.PLATFORM_NAMES.get(platform)
        with self._lock:
            w, _bridge = self.research.open_research_window(
                self.webview, url, capture, title=name or "Othello", by="a person, in Othello's research window",
                log=self.log, previous=self.windows.get(platform or "?"), background="#f7f4ed")
            if w is None:
                return False
            self.windows[platform or "?"] = w
            self.window = w
            return True

    def stop(self) -> None:
        if self.service is not None:
            try:
                self.service.stop()
            except Exception:
                pass
        if self.info and self.info.get("file"):
            try:
                Path(self.info["file"]).unlink()
            except OSError:
                pass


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
