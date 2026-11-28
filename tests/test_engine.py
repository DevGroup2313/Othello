"""The built-in engine: verified, resumable model downloads and llama-server processes."""

import hashlib
import json
import os
import stat
import sys
import time
from pathlib import Path

import httpx
import pytest

from othello import audit
from othello import engine as eng
from othello.engine import CatalogModel, DownloadError, EngineManager, ModelFile, fetch_file
from othello.models import ModelBlocked, ModelError
from othello.models.builtin import BuiltinProvider
from othello.netguard import make_client


def blob(n: int, seed: int) -> bytes:
    return bytes((i * seed + seed) % 251 for i in range(n))


FILES = {"chat.gguf": blob(50_000, 7), "proj.gguf": blob(30_000, 11), "embed.gguf": blob(40_000, 13),
         "model.bin": blob(20_000, 17), "config.json": b"{}"}


def mf(name: str) -> ModelFile:
    data = FILES[name]
    return ModelFile(name, f"https://models.example/{name}", len(data), hashlib.sha256(data).hexdigest())


TINY = {
    "tiny-chat": CatalogModel(id="tiny-chat", name="Tiny chat", role="chat", vision=True, default=True, about="",
                              files=(mf("chat.gguf"), mf("proj.gguf")), projector="proj.gguf", source="",
                              licence="MIT", context=512),
    "tiny-text": CatalogModel(id="tiny-text", name="Tiny text", role="chat", about="", files=(mf("chat.gguf"),),
                              source="", licence="MIT", context=512),
    "tiny-embed": CatalogModel(id="tiny-embed", name="Tiny embed", role="embed", default=True, about="",
                               files=(mf("embed.gguf"),), source="", licence="MIT", context=512),
    "tiny-speech": CatalogModel(id="tiny-speech", name="Tiny speech", role="speech", about="", whisper_size="tiny",
                                files=(mf("config.json"), mf("model.bin")), source="", licence="MIT"),
}


@pytest.fixture
def tiny(monkeypatch):
    monkeypatch.setattr(eng, "CATALOG", TINY)
    monkeypatch.setattr(eng, "DEFAULT_MODELS", ("tiny-chat", "tiny-embed"))


class Dropped(httpx.SyncByteStream):
    def __init__(self, data: bytes):
        self.data = data

    def __iter__(self):
        yield self.data
        raise httpx.ReadError("connection dropped")


def factory_for(handler):
    def factory(*, offline, timeout=30.0):
        return make_client(offline=offline, timeout=timeout, transport=httpx.MockTransport(handler))
    return factory


def serving(calls: list, *, drop_first: str | None = None, corrupt: bool = False):
    def handler(request: httpx.Request) -> httpx.Response:
        name = request.url.path.rsplit("/", 1)[-1]
        data = FILES[name][:-1] + b"!" if corrupt else FILES[name]
        rng = request.headers.get("range")
        calls.append((name, rng))
        if drop_first == name and len([c for c in calls if c[0] == name]) == 1:
            return httpx.Response(200, stream=Dropped(data[:12_345]))
        if rng:
            start = int(rng.split("=")[1].split("-")[0])
            return httpx.Response(206, content=data[start:])
        return httpx.Response(200, content=data)
    return handler


def test_fetch_file_resumes_checks_and_stops(tmp_path):
    item, dest = mf("chat.gguf"), tmp_path / "m" / "chat.gguf"
    dest.parent.mkdir()
    (tmp_path / "m" / "chat.gguf.part").write_bytes(FILES["chat.gguf"][:1000])
    calls = []
    with factory_for(serving(calls))(offline=False) as client:
        assert fetch_file(client, item, dest)
    assert dest.read_bytes() == FILES["chat.gguf"] and calls == [("chat.gguf", "bytes=1000-")]
    with factory_for(serving([], corrupt=True))(offline=False) as client:
        with pytest.raises(DownloadError, match="fingerprint"):
            fetch_file(client, mf("embed.gguf"), tmp_path / "m" / "embed.gguf")
    assert not (tmp_path / "m" / "embed.gguf").exists() and not (tmp_path / "m" / "embed.gguf.part").exists()
    with factory_for(serving([]))(offline=False) as client:
        assert fetch_file(client, mf("proj.gguf"), tmp_path / "m" / "proj.gguf", should_stop=lambda: True) is False
    assert (tmp_path / "m" / "proj.gguf.part").exists()  # kept, to carry on next time


def test_models_download_once_and_resume_after_a_drop(tmp_path, tiny, database, db, admin):
    manager = EngineManager(tmp_path / "data", database=database)
    with pytest.raises(ValueError, match="Offline"):
        manager.start_download(None, offline=True)
    calls = []
    manager.start_download(None, offline=False, user=admin,
                           client_factory=factory_for(serving(calls, drop_first="chat.gguf")))
    manager.wait_download(30)
    first = manager.status()
    assert "stopped" in first["download"]["error"] and not first["download"]["running"]
    assert first["models"][0]["partial"] == 12_345 and first["defaults_missing"] == ["tiny-chat", "tiny-embed"]
    manager.start_download(None, offline=False, user=admin, client_factory=factory_for(serving(calls)))
    manager.wait_download(30)
    done = manager.status()
    assert done["download"]["error"] is None and done["defaults_missing"] == []
    assert ("chat.gguf", "bytes=12345-") in calls  # carried on where it stopped
    assert manager.is_downloaded("tiny-chat") and manager.is_downloaded("tiny-embed")
    actions = [r["action"] for r in audit.query(db, stage="settings")]
    assert actions[:2] == ["models_downloaded", "model_download_stopped"]
    with pytest.raises(ValueError, match="already downloaded"):
        manager.start_download(None, offline=False)
    manager.delete_model("tiny-embed", user=admin)
    assert not manager.is_downloaded("tiny-embed")


def install_models(manager: EngineManager, *ids: str) -> None:
    for model_id in ids:
        for f in TINY[model_id].files:
            path = manager.model_dir(model_id) / f.name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(FILES[f.name])


def fake_engine(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    exe = folder / "llama-server"
    script = Path(__file__).parent / "fake_llama_server.py"
    exe.write_text(f"#!{sys.executable}\nimport runpy, sys\nrunpy.run_path({str(script)!r}, run_name='__main__')\n")
    exe.chmod(exe.stat().st_mode | stat.S_IEXEC)
    return folder


@pytest.mark.skipif(sys.platform.startswith("win"), reason="the stand-in engine is a script")
def test_builtin_provider_runs_models_in_the_engine(tmp_path, tiny):
    manager = EngineManager(tmp_path / "data", engine_dir=fake_engine(tmp_path / "engine"))
    provider = BuiltinProvider(manager, offline=True)  # the engine is local, so offline mode allows it
    with pytest.raises(ModelBlocked, match="not downloaded"):
        provider.chat(model="tiny-chat", system="s", user="u")
    install_models(manager, "tiny-chat", "tiny-embed", "tiny-text")
    try:
        assert provider.chat(model="tiny-chat", system="s", user="Translate this").text == "echo: Translate this"
        assert provider.vision(model="tiny-chat", prompt="Describe", images=[b"\xff\xd8jpeg"]).text == "I see a picture."
        vectors = provider.embed(model="tiny-embed", texts=["Storm floods harbour", "Budget passed"]).vectors
        assert vectors == [[1.0, 1.0, 0.0], [0.0, 0.0, 1.0]]
        chat_args = json.loads((manager.model_dir("tiny-chat") / "args-seen.json").read_text())
        embed_args = json.loads((manager.model_dir("tiny-embed") / "args-seen.json").read_text())
        assert "--mmproj" in chat_args and chat_args[chat_args.index("--host") + 1] == "127.0.0.1"
        assert chat_args[chat_args.index("--api-key") + 1] == manager.api_key and "--offline" in chat_args
        assert embed_args[embed_args.index("--pooling") + 1] == "last" and "--embeddings" in embed_args
        with pytest.raises(ModelError, match="cannot do this step"):
            provider.embed(model="tiny-chat", texts=["x"])
        with pytest.raises(ModelError, match="cannot read pictures"):
            provider.vision(model="tiny-text", prompt="p", images=[b"x"])
        # Another program without the key is refused.
        port = manager.ensure_server("tiny-chat").port
        refused = httpx.post(f"http://127.0.0.1:{port}/v1/chat/completions", json={"messages": []}, trust_env=False)
        assert refused.status_code == 401
        assert sorted(provider.list_models()) == ["tiny-chat", "tiny-embed", "tiny-text"]
        process = manager.ensure_server("tiny-chat").process
    finally:
        provider.close()
        manager.stop_all()
    assert process.poll() is not None


@pytest.mark.skipif(sys.platform.startswith("win"), reason="the stand-in engine is a script")
def test_engines_left_by_a_crash_are_stopped_next_time(tmp_path, tiny):
    first = EngineManager(tmp_path / "data", engine_dir=fake_engine(tmp_path / "engine"))
    install_models(first, "tiny-embed")
    process = first.ensure_server("tiny-embed").process
    try:
        second = EngineManager(tmp_path / "data", engine_dir=tmp_path / "engine")  # as after a crash
        assert second.clean_leftovers() == 1
        process.wait(timeout=10)
    finally:
        first.stop_all()


def test_no_engine_and_speech_models(tmp_path, tiny, monkeypatch):
    monkeypatch.setattr(eng.shutil, "which", lambda name: None)
    manager = EngineManager(tmp_path / "data")
    install_models(manager, "tiny-chat")
    with pytest.raises(ModelBlocked, match="not in this copy"):
        manager.ensure_server("tiny-chat")
    with pytest.raises(ModelBlocked, match="not one of"):
        manager.ensure_server("tiny-speech")
    assert manager.speech_model_dir("tiny") is None
    install_models(manager, "tiny-speech")
    assert manager.speech_model_dir("tiny") == manager.model_dir("tiny-speech")


def test_engine_api(tmp_path, tiny):
    from fastapi.testclient import TestClient

    from othello.config import Config
    from othello.web.app import create_app

    from .test_web import sign_up
    app = create_app(Config(data_dir=tmp_path / "data"), start_worker=False)
    client = TestClient(app)
    headers = sign_up(client)
    status = client.get("/api/engine").json()
    assert [m["id"] for m in status["models"]] == list(TINY) and status["defaults_missing"] == ["tiny-chat", "tiny-embed"]
    client.put("/api/settings/offline_mode", json={"value": True}, headers=headers)
    refused = client.post("/api/engine/download", json={}, headers=headers)
    assert refused.status_code == 400 and "Offline" in refused.json()["detail"]
    assert client.post("/api/engine/download", json={"models": ["nope"]}, headers=headers).status_code == 400
    options = client.get("/api/options").json()
    assert "builtin" in options["task_providers"]["embed"] and options["providers"]["builtin"].startswith("Built-in")
    me = client.get("/api/me").json()
    assert me["profile"]["settings"]["models"]["draft"] == {"provider": "builtin", "model": "qwen3-vl-4b"}
