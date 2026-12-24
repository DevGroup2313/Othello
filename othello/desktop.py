"""Othello as a desktop app: the same interface, in its own window.

The web server runs on this computer only (127.0.0.1), in a background thread;
pywebview draws the window with the system's own web engine (WebKit on a Mac,
Microsoft Edge WebView2 on Windows). Closing the window stops the server, the
built-in AI engine and any download.

`--selftest` runs without a window. The build machines use it to check that the
packaged app starts, reads files and runs its engine.
"""

from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import os
import socket
import sys
import tempfile
import threading
import time
import traceback
from pathlib import Path

APP_NAME = "Othello"
log = logging.getLogger("othello.desktop")


def _setup_logging(data_dir: Path) -> Path:
    logs = data_dir / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    path = logs / "othello.log"
    if sys.stdout is None or sys.stderr is None:  # a windowed app has no console to write to
        stream = open(logs / "console.log", "a", encoding="utf-8", buffering=1)
        sys.stdout = sys.stdout or stream
        sys.stderr = sys.stderr or stream
    handler = logging.handlers.RotatingFileHandler(path, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
    return path


def _port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        try:
            sock.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class SingleInstance:
    """Only one Othello may use a data folder at a time (two would run the same jobs twice)."""

    def __init__(self, data_dir: Path):
        self.path = data_dir / "othello.lock"
        self.handle = None

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = open(self.path, "a+")
        try:
            if sys.platform.startswith("win"):
                import msvcrt

                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            self.handle.close()
            self.handle = None
            return False

    def release(self) -> None:
        if self.handle:
            self.handle.close()
            self.handle = None


class ServerThread(threading.Thread):
    def __init__(self, app, port: int):
        super().__init__(name="othello-server", daemon=True)
        import uvicorn

        self.port = port
        self.server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_config=None,
                                                    access_log=False, lifespan="on"))

    def run(self) -> None:
        self.server.run()

    def wait_ready(self, timeout: float = 60.0) -> bool:
        deadline = time.time() + timeout
        while time.time() < deadline:
            if self.server.started:
                return True
            if not self.is_alive():
                return False
            time.sleep(0.05)
        return False

    def stop(self) -> None:
        self.server.should_exit = True
        self.join(timeout=30)


def downloads_folder() -> Path:
    folder = Path.home() / "Downloads"
    return folder if folder.is_dir() else Path.home()


def save_to_downloads(name: str, data: bytes) -> Path:
    """Write a file the person asked to save, without overwriting one already there."""
    safe = "".join(c for c in Path(name).name if c.isalnum() or c in " ._-()").strip(" .") or "othello-file.txt"
    folder = downloads_folder()
    target = folder / safe
    stem, suffix, n = target.stem, target.suffix, 1
    while target.exists():
        n += 1
        target = folder / f"{stem} ({n}){suffix}"
    target.write_bytes(data)
    return target


def run_app(data_dir: Path | None, port: int | None) -> int:
    from .config import load_config

    config = load_config(data_dir)
    log_path = _setup_logging(config.data_dir)
    log.info("Othello desktop starting; data folder %s", config.data_dir)
    from .window_check import load_window_library, message_box, open_in_browser_instead
    try:
        load_window_library()
        window_problem = None
    except Exception as exc:          # 0.2.0 failed here without a word when Windows blocked the window's files
        log.exception("the window library could not load")
        window_problem = exc
    import webview

    lock = SingleInstance(config.data_dir)
    if not lock.acquire():
        if window_problem is not None:
            message_box(APP_NAME, "Othello is already open. Only one Othello can use the data folder at a time.")
            return 1
        webview.create_window(APP_NAME, html="<body style='font-family:sans-serif;padding:2rem'><h2>Othello is already "
                                             "open</h2><p>Use the window that is already open. Only one Othello can "
                                             "use the data folder at a time.</p></body>", width=480, height=220)
        webview.start()
        return 1
    try:
        from .web.app import create_app

        chosen = port or config.port
        if not _port_free(chosen):
            chosen = _free_port()
        app = create_app(config, desktop=True)
        server = ServerThread(app, chosen)
        server.start()
        if not server.wait_ready():
            raise RuntimeError(f"The Othello server did not start. See {log_path}.")
        url = f"http://127.0.0.1:{chosen}/"
        log.info("server ready at %s", url)
        if window_problem is not None:
            open_in_browser_instead(url, window_problem, APP_NAME, details=config.data_dir / "logs" / "window-error.txt")
            server.stop()
            return 1
        webview.settings["ALLOW_DOWNLOADS"] = False  # files are saved through Othello itself
        webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
        window = webview.create_window(APP_NAME, url, width=1320, height=880, min_size=(900, 600),
                                       text_select=True, confirm_close=False)
        app.state.window = window
        storage = config.data_dir / "webview"
        storage.mkdir(parents=True, exist_ok=True)
        webview.start(private_mode=False, storage_path=str(storage))
        log.info("window closed; stopping")
        server.stop()
        return 0
    except Exception:
        log.exception("Othello could not start")
        crash = config.data_dir / "logs" / "crash.log"
        crash.write_text(traceback.format_exc(), encoding="utf-8")
        try:
            webview.create_window(APP_NAME, html=f"<body style='font-family:sans-serif;padding:2rem'><h2>Othello could "
                                                 f"not start</h2><p>The details are in {crash}.</p></body>",
                                  width=560, height=240)
            webview.start()
        except Exception:
            message_box(APP_NAME, f"Othello could not start. The details are in {crash}.")
        return 1
    finally:
        lock.release()


# ------------------------------------------------------------------ self-test for the build machines

def selftest(engine_chat: list[str] | None = None, engine_embed: str | None = None,
             report_path: str | None = None) -> int:
    """Start the packaged server without a window and check the parts that packaging can break."""
    import hashlib
    import io

    report: dict = {"python": sys.version.split()[0], "platform": sys.platform, "frozen": bool(getattr(sys, "frozen", False)),
                    "checks": {}}
    failures: list[str] = []

    def check(name: str, fn) -> None:
        started = time.time()
        try:
            report["checks"][name] = {"ok": True, "detail": fn(), "seconds": round(time.time() - started, 2)}
        except Exception as exc:  # report every failure, not only the first
            report["checks"][name] = {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}
            failures.append(name)

    def libraries():
        import anthropic, av, ctranslate2, cryptography, docx, faster_whisper, feedparser, numpy, onnxruntime
        import pillow_heif, pypdf, trafilatura, webview
        from PIL import Image  # noqa: F401
        return {m.__name__: getattr(m, "__version__", "?") for m in
                (anthropic, av, ctranslate2, cryptography, faster_whisper, feedparser, numpy, onnxruntime, pillow_heif,
                 pypdf, trafilatura, webview)}

    def readers():
        from .readers.text import read_html
        from .readers.picture import open_picture
        page = read_html("<html><head><title>Harbour flood</title></head><body><article><p>" +
                         "The storm flooded Portsmouth harbour on Friday morning, officials said. " * 3 +
                         "</p></article></body></html>")
        assert "Portsmouth" in page.text
        from PIL import Image
        buf = io.BytesIO()
        Image.new("RGB", (32, 32), (10, 20, 30)).save(buf, format="PNG")
        path = Path(tempfile.mkdtemp()) / "p.png"
        path.write_bytes(buf.getvalue())
        assert open_picture(path).size == (32, 32)
        import pillow_heif
        pillow_heif.register_heif_opener()
        return "html and picture readers work"

    def speech_parts():
        import numpy as np
        import faster_whisper
        from faster_whisper.vad import VadOptions, get_speech_timestamps
        assets = Path(faster_whisper.__file__).parent / "assets"
        found = sorted(p.name for p in assets.glob("*.onnx"))
        assert found, "the voice detector model is missing from the app"
        get_speech_timestamps(np.zeros(16000, dtype=np.float32), VadOptions())  # runs onnxruntime
        return f"voice detector {found[0]} runs"

    def server():
        import httpx
        from .config import Config
        from .web.app import create_app
        data = Path(tempfile.mkdtemp(prefix="othello-selftest-"))
        app = create_app(Config(data_dir=data), desktop=True)
        port = _free_port()
        thread = ServerThread(app, port)
        thread.start()
        try:
            assert thread.wait_ready(60), "the server did not start"
            base = f"http://127.0.0.1:{port}"
            with httpx.Client(base_url=base, trust_env=False, timeout=30) as client:
                page = client.get("/")
                assert page.status_code == 200 and "Othello" in page.text, "the interface page is missing"
                assert client.get("/static/app.js").status_code == 200, "the interface scripts are missing"
                assert client.get("/api/status").json()["setup_needed"] is True
                made = client.post("/api/setup", json={"username": "selftest", "display_name": "Self test",
                                                        "password": "selftest-password"})
                assert made.status_code == 200, made.text
                me = client.get("/api/me").json()
                assert me["desktop"] is True
                engine = client.get("/api/engine?version=true").json()["engine"]
            return {"interface": "ok", "engine": engine}
        finally:
            thread.stop()

    def engine_run():
        from . import engine as eng
        from .models.builtin import BuiltinProvider
        manager = eng.EngineManager(Path(tempfile.mkdtemp(prefix="othello-engine-")))
        exe = manager.engine_path()
        assert exe is not None, "llama-server is not inside the app"
        out = {"engine": str(exe), "version": manager.engine_version()}
        if not engine_chat and not engine_embed:
            return out

        def entry(model_id, role, paths, vision=False):
            files = []
            for p in map(Path, paths):
                data = p.read_bytes()
                target = manager.model_dir(model_id) / p.name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(data)
                files.append(eng.ModelFile(p.name, "", len(data), hashlib.sha256(data).hexdigest()))
            eng.CATALOG[model_id] = eng.CatalogModel(id=model_id, name=model_id, role=role, about="", files=tuple(files),
                                                     source="", licence="", vision=vision, context=2048,
                                                     projector=Path(paths[1]).name if vision else None)
        provider = BuiltinProvider(manager, offline=True)
        try:
            if engine_chat:
                entry("selftest-chat", "chat", engine_chat, vision=len(engine_chat) > 1)
                started = time.time()
                answer = provider.chat(model="selftest-chat", system="Answer briefly.", user="What is the capital of France?",
                                       temperature=0.0, max_tokens=24)
                out["chat"] = {"answer": answer.text[:80], "seconds": round(time.time() - started, 1)}
                if len(engine_chat) > 1:
                    from PIL import Image
                    buf = io.BytesIO()
                    Image.new("RGB", (64, 64), (200, 30, 30)).save(buf, format="JPEG")
                    seen = provider.vision(model="selftest-chat", prompt="What colour is this picture? One word.",
                                           images=[buf.getvalue()], max_tokens=16)
                    out["vision"] = seen.text[:80]
            if engine_embed:
                entry("selftest-embed", "embed", [engine_embed])
                vectors = provider.embed(model="selftest-embed", texts=["Storm floods harbour", "Budget passed"]).vectors
                out["embed_dim"] = len(vectors[0])
        finally:
            provider.close()
            manager.stop_all()
        return out

    check("libraries", libraries)
    check("readers", readers)
    check("speech", speech_parts)
    check("server", server)
    check("engine", engine_run)
    report["ok"] = not failures
    text = json.dumps(report, indent=2, default=str)
    if report_path:
        Path(report_path).write_text(text, encoding="utf-8")
    if sys.stdout is not None:  # a windowed Windows app has no console
        print(text)
    return 0 if not failures else 1


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="Othello")
    parser.add_argument("--data-dir")
    parser.add_argument("--port", type=int)
    parser.add_argument("--selftest", action="store_true", help="check the app without opening a window")
    parser.add_argument("--engine-chat", nargs="+", help="selftest: a small chat model (and its projector) to run")
    parser.add_argument("--engine-embed", help="selftest: a small embedding model to run")
    parser.add_argument("--check-window", action="store_true", help="check that Othello's own window can open, then stop")
    parser.add_argument("--report", help="selftest and check-window: also write the report to this file")
    args, _unknown = parser.parse_known_args(argv)  # macOS may add its own arguments
    if args.check_window:
        from .window_check import check_window
        return check_window(args.report)
    if args.selftest:
        if sys.stderr is not None:
            logging.basicConfig(level=logging.WARNING)
        return selftest(args.engine_chat, args.engine_embed, args.report)
    return run_app(Path(args.data_dir) if args.data_dir else None, args.port)


if __name__ == "__main__":
    sys.exit(main())
