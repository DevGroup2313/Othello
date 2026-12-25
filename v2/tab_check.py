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
            press("News outlets")
            # Othello's own links have no address, so this one is made here: the kind that would leave for another browser.
            # (On a Mac the window library ignores a window that only a script asks for, so a link is pressed.)
            js("(()=>{const a=document.createElement('a'); a.href='https://www.iana.org/'; a.target='_blank'; document.body.append(a); a.click(); a.remove();})()")
            step("a link that asks for another browser opens in the tab", until(lambda: shown("iana.org")), host.tab.state)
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
