"""Social Sources: one browser view for each platform, inside Othello's own window (v2/webtab.py makes the views).

The person signs in, searches and reads on the platform's own page, with their own account. Othello has no key for any
platform, never reads or keeps a password, and never looks at a page until the person presses "Save to Othello"; then
it reads the address, the title and the words they selected, once.

- Each platform has its own browser folder, so forgetting one forgets nothing else. Only the computer account's owner
  may read the folders.
- Only the view on screen is active. A hidden one is silent and at rest, and after ten minutes it is closed to give its
  memory back. Its sign-in stays on disk, and it opens again where it was.
- A link from a platform to another website opens in the Clavis tab, never in another browser.
- "Sign out and forget" takes a new, empty folder at once and removes the old one. If the computer still holds a file
  open, the rest is removed when Othello next starts.

What a platform is (its addresses, where people sign in to it) comes from its connector in Clavis Othello.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import sys
import threading
import time
import urllib.parse
from pathlib import Path
from typing import Callable

from .webtab import WebTab, web_address

PLATFORMS = ("x", "tiktok", "youtube")
STORES = {"x": "6E9C2B0A-5C7B-4E0B-9C1E-0C1A715A0010", "tiktok": "6E9C2B0A-5C7B-4E0B-9C1E-0C1A715A0011",
          "youtube": "6E9C2B0A-5C7B-4E0B-9C1E-0C1A715A0012"}


def host_of(url: str) -> str:
    try:
        return (urllib.parse.urlsplit(url).hostname or "").lower()
    except ValueError:
        return ""


def within(host: str, names) -> bool:
    return any(host == n or host.endswith("." + n) for n in names or ())


class SocialTab(WebTab):
    rests = True

    def __init__(self, platform: str, about: dict, storage: Path, log, away: Callable[[str], None]):
        super().__init__(storage, log)
        self.platform, self.about, self._away = platform, about, away
        self.called = about.get("name") or platform
        self.profile, self.store = f"social-{platform}-{storage.name}", STORES[platform]
        self.keeps_sign_in = True
        self.hidden_since: float | None = time.time()

    def home(self, url: str) -> bool:
        """Is this one of the platform's own pages?"""
        if not web_address(url) or not within(host_of(url), self.about.get("hosts")):
            return False
        return not urllib.parse.urlsplit(url).path.startswith(tuple(self.about.get("away") or ()) or ("\0",))

    def leaves(self, url: str) -> bool:
        return web_address(url) and not self.home(url) and not within(host_of(url), self.about.get("sign_in"))

    def send_away(self, url: str) -> None:
        self._away(url)

    def place(self, x, y, w, h, ratio=1.0, visible=True) -> None:
        if visible:
            self.hidden_since = None
        elif self.hidden_since is None:
            self.hidden_since = time.time()
        super().place(x, y, w, h, ratio, visible)


class SocialViews:
    IDLE = 600.0              # seconds out of sight before a view is closed

    def __init__(self, folder: Path, connectors: Callable[[], list[dict]], open_outside: Callable[[str], None],
                 log: Callable[[str], None] | None = None):
        self.folder = Path(folder)
        self.connectors, self.open_outside = connectors, open_outside
        self.log = log or (lambda m: None)
        self.window = None
        self.tabs: dict[str, SocialTab] = {}
        self.closed: dict[str, str] = {}         # platform: the address a closed view was at
        self._about: dict[str, dict] = {}
        self._lock = threading.RLock()
        self._stop = threading.Event()
        self.clean()

    # -------------------------------------------------- the folders

    def _current(self) -> dict:
        try:
            got = json.loads((self.folder / "current.json").read_text())
            return {k: int(got[k]) for k in PLATFORMS if k in got}
        except (OSError, ValueError, TypeError):
            return {}

    def storage(self, platform: str) -> Path:
        d = self.folder / platform / str(self._current().get(platform, 1))
        d.mkdir(parents=True, exist_ok=True)
        for p in (self.folder, d.parent, d):
            try:
                os.chmod(p, 0o700)
            except OSError:
                pass
        return d

    def clean(self) -> list[str]:
        """Removes the folders of sign-ins that were forgotten. Returns the platforms whose old folder is still held open."""
        left = []
        for platform in PLATFORMS:
            keep = str(self._current().get(platform, 1))
            base = self.folder / platform
            for d in base.iterdir() if base.is_dir() else ():
                if d.is_dir() and not d.is_symlink() and re.fullmatch(r"\d+", d.name) and d.name != keep:
                    shutil.rmtree(d, ignore_errors=True)
                    if d.exists():
                        left.append(platform)
        return left

    # -------------------------------------------------- the views

    def attach(self, window) -> None:
        self.window = window
        threading.Thread(target=self._watch, name="social-idle", daemon=True).start()

    def about(self, platform: str) -> dict:
        """The platform as its connector describes it; the last description, if the plugin is away just now."""
        if platform not in PLATFORMS:
            raise ValueError("There is no such platform in Social Sources.")
        try:
            for c in self.connectors():
                if c.get("ready"):
                    self._about[c["id"]] = c
                else:
                    self._about.pop(c.get("id"), None)
        except Exception:
            pass
        if platform not in self._about:
            raise ValueError("Clavis Othello's connector for this platform is not available now. Posts can still be added by hand.")
        return self._about[platform]

    def _tab(self, platform: str) -> SocialTab:
        with self._lock:
            tab = self.tabs.get(platform)
            if tab is None:
                tab = self.tabs[platform] = SocialTab(platform, self.about(platform), self.storage(platform),
                                                      lambda m: self.log(m), self.open_outside)
                tab.attach(self.window)
            return tab

    @property
    def native(self) -> bool:
        from .webtab import backend
        return self.window is not None and backend() is not None

    def open(self, platform: str, url: str | None = None) -> dict:
        """The platform's page: the address given, or where the person left it, or its first page."""
        if not self.native:
            raise ValueError("The platforms open only in Othello's own window, not when Othello runs in a web browser. "
                             "You can still add posts by hand.")
        about = self.about(platform)
        tab = self._tab(platform)
        if url and not tab.home(url):
            raise ValueError(f"That address is not on {about['name']}.")
        if tab.problem:                          # it could not be made before: a person asked again, so try again
            tab.problem, tab.view = None, None
        if url or tab.view is None:
            tab.navigate(url or self.closed.get(platform) or about["home"])
        self.closed.pop(platform, None)
        return self.state(platform)

    def place(self, platform: str | None, x=0, y=0, w=0, h=0, ratio=1.0, visible=False) -> None:
        """Only one view is on screen: placing one hides the others."""
        for k, tab in list(self.tabs.items()):
            if k != platform or not visible:
                if tab.place_["visible"]:
                    tab.place(0, 0, 0, 0, visible=False)
        if visible and platform in self.tabs:
            self.tabs[platform].place(x, y, w, h, ratio, True)

    def act(self, platform: str, what: str) -> None:
        tab = self.tabs.get(platform)
        if tab is None:
            return
        if what == "reload" and tab.state.get("error") and tab.state["url"]:
            tab.navigate(tab.state["url"])       # a page whose process ended is opened again
        else:
            tab.act(what)

    def read(self, platform: str) -> dict:
        tab = self.tabs.get(platform)
        if tab is None or tab.view is None:
            raise ValueError("Open the platform and a post first, then press Save to Othello.")
        return tab.read()

    def state(self, platform: str | None = None) -> dict:
        def one(k):
            tab = self.tabs.get(k)
            if tab is None or (tab.view is None and not tab.state["loading"] and not tab.problem):
                return {"open": False, "resting": k in self.closed, "url": self.closed.get(k) or ""}
            return {"open": True, **tab.state, "problem": tab.problem, "keeps_sign_in": tab.keeps_sign_in}
        return {"native": self.native, "views": {k: one(k) for k in ([platform] if platform else PLATFORMS)}}

    def hide_all(self) -> None:
        self.place(None)

    def close(self, platform: str, remember: bool = True) -> None:
        tab = self.tabs.pop(platform, None)
        if tab is None:
            return
        if remember and tab.home(tab.state["url"]):
            self.closed[platform] = tab.state["url"]
        tab.close()

    def close_all(self) -> None:
        """When someone signs out of Othello: every page is closed, and the next person starts at each first page."""
        for k in list(self.tabs):
            self.close(k, remember=False)
        self.closed.clear()

    def tick(self, at: float | None = None) -> list[str]:
        at = time.time() if at is None else at
        idle = [k for k, t in list(self.tabs.items()) if t.view is not None and t.keeps_sign_in and t.hidden_since is not None
                and at - t.hidden_since >= self.IDLE]
        for k in idle:
            self.close(k)
            self.log(f"{self._about.get(k, {}).get('name', k)} was out of sight for {self.IDLE / 60:.0f} minutes, so its page was closed. Its sign-in is kept.")
        return idle

    def _watch(self) -> None:
        while not self._stop.wait(20):
            try:
                self.tick()
            except Exception as e:
                self.log(f"closing pages out of sight failed: {type(e).__name__}: {e}")

    def forget(self, platform: str) -> dict:
        """Forgets this platform on this computer: its sign-in, its history and what it kept."""
        if platform not in PLATFORMS:
            raise ValueError("There is no such platform in Social Sources.")
        with self._lock:
            self.close(platform, remember=False)
            self.closed.pop(platform, None)
            now = self._current()
            now[platform] = now.get(platform, 1) + 1
            self.folder.mkdir(parents=True, exist_ok=True)
            tmp = self.folder / "current.tmp"
            tmp.write_text(json.dumps(now))
            os.replace(tmp, self.folder / "current.json")
            if sys.platform == "darwin" and self.window is not None:
                self._forget_mac(platform)
        left = [platform]
        for _ in range(20):                      # the view's own processes let go of their files a moment after it closes
            time.sleep(0.25)
            left = self.clean()
            if platform not in left:
                break
        return {"forgotten": platform, "rest_at_next_start": platform in left}

    def _forget_mac(self, platform: str) -> None:
        """WebKit keeps a view's data itself, in a store with a fixed name, and is asked to empty it."""
        done = threading.Event()

        def work():
            import Foundation
            import WebKit
            try:
                uid = Foundation.NSUUID.alloc().initWithUUIDString_(STORES[platform])
                store = WebKit.WKWebsiteDataStore.dataStoreForIdentifier_(uid)
                store.removeDataOfTypes_modifiedSince_completionHandler_(
                    WebKit.WKWebsiteDataStore.allWebsiteDataTypes(), Foundation.NSDate.distantPast(), done.set)
            except AttributeError:               # before macOS 14 nothing was kept on disk
                done.set()
        from .webtab import MacView
        MacView.on_window_thread(self.window, work)
        if not done.wait(15):
            raise ValueError("The Mac did not confirm that the sign-in was removed. Try once more.")

    def stop(self) -> None:
        self._stop.set()
