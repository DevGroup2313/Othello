"""Can Othello open its own window? A check for the build machines, and plain words for people when it cannot.

On Windows, pywebview draws Othello's window with Microsoft Edge (WebView2) inside a Windows Forms window. It reaches
both through pythonnet, which runs inside the .NET Framework. Windows marks files taken out of a downloaded .zip as
coming from the internet, and the .NET Framework refuses to load .NET files with that mark unless the program's
configuration file allows it (Microsoft's <loadFromRemoteSources> setting). Othello 0.2.0 had no such file, so its
portable copy failed with "Failed to resolve Python.Runtime.Loader.Initialize".

The apps now ship that file beside their program (packaging/windows/app.exe.config). The build machines run
`--check-window` on the built app, on a copy marked the way Windows marks a download, and on the installed app.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import time
import traceback
import webbrowser
from pathlib import Path
from typing import Callable

WINDOWS = sys.platform.startswith("win")
CHECK_TEXT = "the window works"


def load_window_library() -> str:
    """Load what the window needs without opening one, and return the name of what will draw it.

    On Windows this is the step that failed in 0.2.0: importing pywebview's Windows part loads pythonnet,
    Python.Runtime.dll, Windows Forms and Edge's .NET files. Elsewhere it is checked when the window opens."""
    import webview  # noqa: F401
    if WINDOWS:
        import webview.platforms.winforms as library
        return str(getattr(library, "renderer", "unknown"))
    return "checked when the window opens"


def config_file() -> Path:
    """The .NET Framework reads a program's settings from a file named after it, beside it: Othello.exe.config."""
    return Path(sys.executable + ".config")


def marked_as_downloaded(folder: Path) -> tuple[int, int]:
    """(files, files Windows marks as from the internet) under folder. Windows keeps the mark beside each file's
    contents, in a hidden part named Zone.Identifier; zone 3 is the internet."""
    files = marked = 0
    for path in folder.rglob("*"):
        if not path.is_file():
            continue
        files += 1
        try:
            with open(str(path) + ":Zone.Identifier", "rb") as f:
                mark = f.read()
            if b"ZoneId=3" in mark or b"ZoneId=4" in mark:
                marked += 1
        except OSError:
            pass
    return files, marked


def explain(exc: BaseException) -> str:
    """What to tell a person when the window cannot open."""
    text = "Othello could not open its own window."
    said = f"{type(exc).__name__}: {exc}"
    if WINDOWS and any(word in said for word in ("Python.Runtime", "pythonnet", "clr_loader", "Failed to create a")):
        text += ("\n\nWindows blocked a file that the window needs. This usually happens when Othello's files come "
                 "from a downloaded .zip file. To fix it, use the installer instead. Or right-click the .zip file, "
                 "choose Properties, tick Unblock, press OK, and extract it again.")
    return text + f"\n\nThe error was: {said[:300]}"


def message_box(title: str, text: str) -> None:
    """A plain Windows message, which needs nothing that the window needs. Elsewhere the text is printed."""
    if WINDOWS:
        import ctypes
        MB_ICONWARNING, MB_SETFOREGROUND = 0x30, 0x10000
        ctypes.windll.user32.MessageBoxW(None, text, title, MB_ICONWARNING | MB_SETFOREGROUND)
    elif sys.stderr is not None:
        print(f"{title}: {text}", file=sys.stderr, flush=True)


def open_in_browser_instead(url: str, exc: BaseException, title: str, details: Path | None = None,
                            missing: str = "", wait: Callable[[], None] | None = None) -> None:
    """Open Othello in the web browser and say why. On Windows this returns when the person presses OK; elsewhere
    it waits until Othello is stopped (or `wait` returns)."""
    if details is not None:
        try:
            details.parent.mkdir(parents=True, exist_ok=True)
            details.write_text("".join(traceback.format_exception(type(exc), exc, exc.__traceback__)), encoding="utf-8")
        except OSError:
            details = None
    webbrowser.open(url)
    text = explain(exc) + f"\n\nOthello has opened in your web browser instead, at {url}."
    if missing:
        text += " " + missing
    if details is not None:
        text += f"\n\nThe details are in {details}."
    if WINDOWS:
        message_box(title, text + "\n\nOthello keeps running while this message is open. Press OK to close Othello.")
        return
    message_box(title, text)
    if wait is not None:
        wait()
        return
    while True:
        time.sleep(3600)


def check_window(report_path: str | None = None, open_window: bool = True, timeout: float = 90.0) -> int:
    """For the build machines: load the window library, then open a small window and read text from its page."""
    started = time.time()
    out: dict = {"ok": False, "program": sys.executable, "platform": sys.platform}
    if WINDOWS:
        out["config_file_beside_program"] = config_file().is_file()
        if getattr(sys, "frozen", False):
            out["files"], out["files_marked_as_downloaded"] = marked_as_downloaded(Path(sys.executable).parent)

    def finish(code: int) -> int:
        out["seconds"] = round(time.time() - started, 1)
        text = json.dumps(out, indent=2)
        if report_path:
            Path(report_path).write_text(text, encoding="utf-8")
        if sys.stdout is not None:     # a windowed app on Windows has no console
            print(text, flush=True)
        return code

    try:
        out["drawn_by"] = load_window_library()
        out["library_loads"] = True
    except Exception as exc:
        out["library_loads"] = False
        out["error"] = f"{type(exc).__name__}: {exc}"
        out["traceback_end"] = traceback.format_exc()[-1500:]
        out["people_are_told"] = explain(exc)
        return finish(1)
    if not open_window:
        out["ok"] = True
        return finish(0)

    import webview
    seen: dict = {}

    def work(window) -> None:
        try:
            seen["text"] = window.evaluate_js("document.getElementById('check').textContent")
        except Exception as exc:
            seen["error"] = f"{type(exc).__name__}: {exc}"
        finally:
            try:
                window.destroy()
            except Exception:
                pass

    def give_up() -> None:
        out["window_opens"] = False
        out["window_error"] = f"no answer from the window in {timeout:.0f} seconds"
        finish(1)
        os._exit(1)

    timer = threading.Timer(timeout, give_up)
    timer.daemon = True
    timer.start()
    try:
        window = webview.create_window("Othello window check", html=f"<p id='check'>{CHECK_TEXT}</p>", width=420, height=200)
        webview.start(work, (window,))
    except Exception as exc:
        seen["error"] = f"{type(exc).__name__}: {exc}"
    timer.cancel()
    out["window_opens"] = seen.get("text") == CHECK_TEXT
    if "error" in seen:
        out["window_error"] = seen["error"]
    out["ok"] = out["window_opens"]
    return finish(0 if out["ok"] else 1)
