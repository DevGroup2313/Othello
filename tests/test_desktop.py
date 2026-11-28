"""The desktop app: saving files, one copy per data folder, and the build self-test."""

import json
import sys

import pytest

from othello import desktop

from .test_engine import fake_engine


def test_files_are_saved_in_downloads_without_overwriting(tmp_path, monkeypatch):
    monkeypatch.setattr(desktop.Path, "home", classmethod(lambda cls: tmp_path))
    (tmp_path / "Downloads").mkdir()
    first = desktop.save_to_downloads("story-draft.md", b"one")
    second = desktop.save_to_downloads("../../story-draft.md", b"two")
    assert first == tmp_path / "Downloads" / "story-draft.md" and first.read_bytes() == b"one"
    assert second == tmp_path / "Downloads" / "story-draft (2).md" and second.read_bytes() == b"two"
    assert desktop.save_to_downloads("<>:|", b"x").name == "othello-file.txt"


def test_only_one_copy_uses_a_data_folder(tmp_path):
    first, second = desktop.SingleInstance(tmp_path), desktop.SingleInstance(tmp_path)
    assert first.acquire()
    assert not second.acquire()
    first.release()
    assert second.acquire()
    second.release()


def test_desktop_endpoints(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from othello.config import Config
    from othello.web.app import create_app

    from .test_web import sign_up
    monkeypatch.setattr(desktop.Path, "home", classmethod(lambda cls: tmp_path))
    browser = TestClient(create_app(Config(data_dir=tmp_path / "a"), start_worker=False))
    headers = sign_up(browser)
    assert browser.get("/api/me").json()["desktop"] is False
    assert browser.post("/api/desktop/save", json={"name": "x.txt", "text": "x"}, headers=headers).status_code == 403
    app = TestClient(create_app(Config(data_dir=tmp_path / "b"), start_worker=False, desktop=True))
    headers = sign_up(app)
    assert app.get("/api/me").json()["desktop"] is True
    saved = app.post("/api/desktop/save", json={"name": "template.csv", "text": "url,headline\n"}, headers=headers).json()
    assert (tmp_path / "template.csv").read_text() == "url,headline\n" and saved["path"].endswith("template.csv")
    assert app.post("/api/desktop/choose-folder", headers=headers).status_code == 400  # no window in tests


@pytest.mark.skipif(sys.platform.startswith("win"), reason="the stand-in engine is a script")
def test_selftest_passes(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("OTHELLO_ENGINE_DIR", str(fake_engine(tmp_path / "engine")))
    assert desktop.selftest() == 0
    report = json.loads(capsys.readouterr().out)
    assert report["ok"] and set(report["checks"]) == {"libraries", "readers", "speech", "server", "engine"}
    assert report["checks"]["server"]["detail"]["engine"]["found"] is True
