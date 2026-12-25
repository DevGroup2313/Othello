"""Othello's own window: the check the build machines run, and plain words when the window cannot open.

Othello 0.2.0's portable copy for Windows failed with "Failed to resolve Python.Runtime.Loader.Initialize" when its
files came from a downloaded .zip, and said nothing when the first try failed (othello/window_check.py explains).
"""

import json
import sys
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from othello import desktop, window_check

ROOT = Path(__file__).resolve().parents[1]
BLOCKED = RuntimeError("Failed to resolve Python.Runtime.Loader.Initialize from C:\\Othello\\_internal\\pythonnet\\runtime\\Python.Runtime.dll")


def blocked():
    raise BLOCKED


def test_people_are_told_how_to_unblock_the_files(monkeypatch):
    monkeypatch.setattr(window_check, "WINDOWS", True)
    text = window_check.explain(BLOCKED)
    assert "Windows blocked a file" in text and "use the installer" in text and "tick Unblock" in text
    assert "Python.Runtime.Loader.Initialize" in text                       # the error itself is still given
    assert "Unblock" not in window_check.explain(ValueError("something else"))


def test_the_check_reports_a_window_library_that_does_not_load(tmp_path, monkeypatch):
    monkeypatch.setattr(window_check, "WINDOWS", True)
    monkeypatch.setattr(window_check, "load_window_library", blocked)
    assert window_check.check_window(str(tmp_path / "r.json")) == 1
    report = json.loads((tmp_path / "r.json").read_text())
    assert report["ok"] is False and report["library_loads"] is False
    assert "Python.Runtime.Loader.Initialize" in report["error"] and "tick Unblock" in report["people_are_told"]
    assert report["config_file_beside_program"] is (Path(sys.executable + ".config")).is_file()
    monkeypatch.setattr(window_check, "load_window_library", lambda: "edgechromium")
    assert window_check.check_window(str(tmp_path / "r.json"), open_window=False) == 0
    assert json.loads((tmp_path / "r.json").read_text())["drawn_by"] == "edgechromium"


def test_othello_opens_in_the_browser_and_keeps_the_details(tmp_path, monkeypatch):
    opened, said = [], []
    monkeypatch.setattr(window_check.webbrowser, "open", opened.append)
    monkeypatch.setattr(window_check, "message_box", lambda title, text: said.append(text))
    window_check.open_in_browser_instead("http://127.0.0.1:5/", BLOCKED, "Othello", details=tmp_path / "logs" / "w.txt",
                                         missing="Research windows do not work there.", wait=lambda: None)
    assert opened == ["http://127.0.0.1:5/"]
    assert "opened in your web browser instead" in said[0] and "Research windows" in said[0] and "w.txt" in said[0]
    assert "RuntimeError: Failed to resolve" in (tmp_path / "logs" / "w.txt").read_text()


def test_v1_uses_the_browser_when_its_window_cannot_open(tmp_path, monkeypatch):
    from fastapi import FastAPI

    import othello.web.app as web_app
    monkeypatch.setattr(web_app, "create_app", lambda config, desktop=False: FastAPI())
    monkeypatch.setattr(window_check, "load_window_library", blocked)
    seen = {}
    monkeypatch.setattr(window_check, "open_in_browser_instead",
                        lambda url, exc, title, details=None, **kw: seen.update(url=url, exc=exc, details=details))
    assert desktop.run_app(tmp_path, None) == 1
    assert seen["url"].startswith("http://127.0.0.1:") and seen["exc"] is BLOCKED
    assert seen["details"] == tmp_path / "logs" / "window-error.txt"
    lock = desktop.SingleInstance(tmp_path)         # the data folder is free again
    assert lock.acquire()
    # a second Othello, while the first holds the folder, says so in a plain message instead of failing
    said = []
    monkeypatch.setattr(window_check, "message_box", lambda title, text: said.append(text))
    assert desktop.run_app(tmp_path, None) == 1
    assert said == ["Othello is already open. Only one Othello can use the data folder at a time."]
    lock.release()


def test_v2_uses_the_browser_when_its_window_cannot_open(tmp_path, monkeypatch):
    import v2.host as host_module

    class FakeHost:
        stopped = False

        def __init__(self, folder, clavis_port=0):
            self.host_dir, self.clavis = folder / "host", None

        def start(self, port):
            return "http://127.0.0.1:4321/"

        def stop(self):
            FakeHost.stopped = True
    monkeypatch.setattr(host_module, "Host", FakeHost)
    monkeypatch.setattr(window_check, "load_window_library", blocked)
    seen = {}
    monkeypatch.setattr(window_check, "open_in_browser_instead",
                        lambda url, exc, title, details=None, missing="": seen.update(url=url, details=details, missing=missing))
    assert host_module.main(["--data-dir", str(tmp_path)]) == 1
    assert seen["url"] == "http://127.0.0.1:4321/" and "research windows" in seen["missing"] and FakeHost.stopped
    assert seen["details"] == tmp_path / "host" / "window-error.txt"


def test_the_settings_file_allows_othellos_own_files_from_a_download(tmp_path):
    sys.path.insert(0, str(ROOT / "packaging"))
    import build_app
    root = ET.parse(ROOT / "packaging" / "windows" / "app.exe.config").getroot()
    assert root.tag == "configuration" and root.find("runtime/loadFromRemoteSources").get("enabled") == "true"
    program = tmp_path / "Othello v2" / "Othello v2.exe"
    program.parent.mkdir()
    program.write_bytes(b"MZ")
    assert build_app.place_windows_config(program) == tmp_path / "Othello v2" / "Othello v2.exe.config"


def test_the_build_marks_a_copy_the_way_windows_marks_a_download(tmp_path):
    sys.path.insert(0, str(ROOT / "packaging"))
    import build_app
    portable = tmp_path / "portable.zip"
    with zipfile.ZipFile(portable, "w") as z:
        for name in ("Othello/Othello.exe", "Othello/_internal/pythonnet/runtime/Python.Runtime.dll", "Othello/Othello.exe.config"):
            z.writestr(name, b"x")
    folder = build_app.as_downloaded(portable, tmp_path / "downloaded")
    # On Windows the mark is a hidden part of each file; on this test's system it is a file beside it, read the same way
    files, marked = window_check.marked_as_downloaded(folder / "Othello")
    assert marked == 3
    mark = (folder / "Othello" / "Othello.exe:Zone.Identifier").read_bytes()
    assert mark == b"[ZoneTransfer]\r\nZoneId=3\r\n"
