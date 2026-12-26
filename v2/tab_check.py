"""`--check-tab REPORT`: opens Othello's real window once and uses the Clavis tab in it, on the build machines.

A new data folder and a made-up account are used, and the pages opened are example.com and iana.org, which exist for such
use. The report says what happened at each step; a picture of the screen is saved beside it when the computer allows."""

from __future__ import annotations

import json
import os
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path


def picture(path: Path) -> str:
    try:
        if sys.platform == "darwin":
            subprocess.run(["screencapture", "-x", str(path)], timeout=20, check=True)
        else:
            from PIL import ImageGrab
            ImageGrab.grab().save(path)
        return path.name
    except Exception as e:
        return f"no picture: {type(e).__name__}: {e}"[:200]


def check_tab(report: str) -> int:
    import webview
    from v2.host import Host
    os.environ["OTHELLO_GDELT_FILES"] = "0"
    out: dict = {"ok": False, "platform": sys.platform, "steps": {}}
    host = Host(Path(tempfile.mkdtemp(prefix="othello-v2-tab-")))
    url = host.start(0)
    word = secrets.token_urlsafe(12)
    host.accounts.create("tester", "Test Person", word, "admin", by="self-test")
    window = webview.create_window("Othello", url, width=1360, height=900)
    if host.clavis is not None:
        host.clavis.attach_window(webview)
    host.webview = webview
    host.attach_window(window)

    def until(what, seconds=45):
        end, got = time.time() + seconds, None
        while time.time() < end:
            try:
                got = what()
            except Exception as e:           # the page is still loading
                out["last_error"] = f"{type(e).__name__}: {e}"[:300]
            if got:
                return got
            time.sleep(0.3)
        return None

    def step(name: str, passed, note="") -> bool:
        out["steps"][name] = {"ok": bool(passed), "note": str(note)[:300]}
        return bool(passed)

    def shown(part: str):
        s = host.tab.state
        return part in (s.get("url") or "") and not s.get("loading") and s

    def work():
        # the page refuses evaluated scripts (its own protection, kept), so pywebview's evaluate_js cannot be used: steps
        # are given with run_js, and what came of them is seen from Othello's side
        js, view = window.run_js, lambda: host.tab.place_ or {}
        press = lambda label: js("[...document.querySelectorAll('#nav button')].find(b=>b.textContent.includes(" + json.dumps(label) + ")).click()")
        try:
            def sign_in():
                js("(()=>{const i=document.querySelectorAll('#signin input'); if(i.length<2) return; i[0].value='tester'; i[i.length-1].value="
                   + json.dumps(word) + "; document.querySelector('#signin button.primary').click();})()")
                time.sleep(2)
                return host.user
            step("signed in", until(sign_in))
            time.sleep(4)                    # the page loads again after signing in
            press("Clavis")
            step("the sidebar's Clavis tab shows the browser view", until(lambda: view().get("visible") and view().get("w", 0) > 300), view())
            home = (host.clavis.home or "no address") if host.clavis else "no plugin"
            step("Clavis's own page opens in the tab", until(lambda: shown(home)), host.tab.state)
            time.sleep(3)
            out["picture_home"] = picture(Path(report).with_suffix(".home.png"))
            press("News outlets")
            step("another tab hides the browser view", until(lambda: view().get("visible") is False), view())
            js("void ClavisTab.open('https://example.com/')")
            step("a link opens in the tab", until(lambda: shown("example.com") and view().get("visible")), host.tab.state)
            time.sleep(1)
            out["picture_link"] = picture(Path(report).with_suffix(".link.png"))
            # the Saved posts window: a small view above the page, which stays as it is
            js("[...document.querySelectorAll('#clavis-side button')].find(b=>b.textContent.includes('Save this page')).click()")
            step("one press saves the page that is open", until(lambda: any("example.com" in i["url"] for i in host.saved.items())), host.saved.items())
            js("[...document.querySelectorAll('#clavis-side button')].find(b=>b.textContent.includes('Saved posts')).click()")
            step("the Saved posts window opens over the page", until(lambda: host.saved.window.get("open") and host.saved.view.view is not None
                 and not host.saved.view.state["loading"]) and "example.com" in host.tab.state["url"], host.saved.view.state)
            time.sleep(2)
            out["picture_saved"] = picture(Path(report).with_suffix(".saved.png"))
            js("[...document.querySelectorAll('#clavis-side button')].find(b=>b.textContent.includes('Saved posts')).click()")
            step("the Saved posts window closes", until(lambda: host.saved.view.place_["visible"] is False) and not host.saved.view.problem, host.saved.view.problem or "")
            press("News outlets")
            # Othello's own links have no address, so this one is made here: the kind that would leave for another browser.
            # (On a Mac the window library ignores a window that only a script asks for, so a link is pressed.)
            js("(()=>{const a=document.createElement('a'); a.href='https://www.iana.org/'; a.target='_blank'; document.body.append(a); a.click(); a.remove();})()")
            step("a link that asks for another browser opens in the tab", until(lambda: shown("iana.org")), host.tab.state)
            # Othello Social: a view of its own, with nobody signed in to any platform
            social = lambda: (host.social.state("youtube")["views"]["youtube"]) if host.social else {}
            on_screen = lambda: (host.social.tabs["youtube"].place_ or {}) if host.social and "youtube" in host.social.tabs else {}
            step("the social connectors are ready", until(lambda: {"x", "tiktok", "youtube"} <= {c["id"] for c in host.social_connectors() if c.get("ready")}))
            press("Social media")
            time.sleep(1)
            host.social.open("youtube", "https://www.youtube.com/watch?v=jNQXAC9IVRw")
            host.social.place("youtube", 300, 150, 700, 500, 1, True)
            step("YouTube opens in a view of its own", until(lambda: "jNQXAC9IVRw" in (social().get("url") or "") and not social().get("loading")), social())
            step("the page can be asked for its address and title", (until(lambda: host.social.read("youtube")) or {}).get("url"), host.social.state("youtube"))
            time.sleep(2)
            out["picture_social"] = picture(Path(report).with_suffix(".social.png"))
            step("the Clavis tab keeps a page of its own", "iana.org" in (host.tab.state.get("url") or ""), host.tab.state)
            # the view was laid out from here and not by Stage 2's page, so Othello's page is asked to hide it
            js("void api('/api/social/place', {visible: false})")
            step("Othello's page can hide the social view", until(lambda: on_screen().get("visible") is False), on_screen())
            gone = host.social.forget("youtube")
            step("the sign-in's folder can be forgotten", gone.get("forgotten") == "youtube" and not social().get("open"), gone)
            first = host.clavis.proc.pid
            host.clavis.proc.kill()
            press("Settings")
            step("Othello's window answers after the plugin is ended", until(lambda: view().get("visible") is False, 10), view())
            step("the plugin is started again", until(lambda: host.clavis.state == "running" and host.clavis.proc.pid != first), host.clavis.note)
            step("the browser view reported no problem", not host.tab.problem, host.tab.problem or "")
            out["ok"] = all(s["ok"] for s in out["steps"].values())
        except Exception as e:
            out["error"] = f"{type(e).__name__}: {e}"[:500]
        Path(report).write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
        host.stop()
        os._exit(0 if out["ok"] else 1)

    def too_long():
        out["error"] = "it took longer than four minutes"
        Path(report).write_text(json.dumps(out, indent=2, default=str), encoding="utf-8")
        host.stop()
        os._exit(1)
    t = threading.Timer(240, too_long)
    t.daemon = True
    t.start()
    threading.Thread(target=work, daemon=True).start()
    webview.start(private_mode=False, storage_path=str(host.host_dir / "webview"))
    return 1                                 # the window was closed before the check ended
