"""Othello's built-in AI: llama.cpp's own server (llama-server), carried inside the app.

The models are not inside the app. The first time, a person presses Download and
Othello fetches them once from Hugging Face, checks each file against its SHA-256
fingerprint, and keeps them in the data folder (models/). After that, everything
runs on this computer and works offline.

Each model runs in its own llama-server process, started when it is first needed.
The process listens on 127.0.0.1 only, on a free port, and answers only requests
that carry a key made new for each run of Othello. Othello talks to it through
the same OpenAI-compatible connector used for other local servers.
"""

from __future__ import annotations

import hashlib
import json
import logging
import os
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable

import httpx

from .models import ModelBlocked, ModelError
from .netguard import OfflineModeError, make_client
from .util import now_iso

log = logging.getLogger("othello.engine")

EXE_NAME = "llama-server.exe" if sys.platform.startswith("win") else "llama-server"
HF = "https://huggingface.co"
START_TIMEOUT = 300.0  # a large model on a slow disk can take minutes to load
CHUNK = 1024 * 1024


@dataclass(frozen=True)
class ModelFile:
    name: str
    url: str
    size: int
    sha256: str


@dataclass(frozen=True)
class CatalogModel:
    id: str
    name: str
    role: str          # chat (also pictures when vision is True), embed or speech
    about: str
    files: tuple[ModelFile, ...]
    source: str
    licence: str
    vision: bool = False
    default: bool = False
    context: int = 8192
    projector: str | None = None   # the file that lets a chat model see pictures (mmproj)
    whisper_size: str | None = None
    reasoning_off: bool = False    # a model that "thinks" before answering unless told not to (Qwen3 1.7B)

    @property
    def size(self) -> int:
        return sum(f.size for f in self.files)


@dataclass(frozen=True)
class LocalModel:
    """A model file a person added in Othello v2's Settings. Othello did not download it: it stays where it is on this
    computer, and the engine reads it from there. It is a chat model; with a projector file it can see pictures."""
    id: str
    name: str
    path: str                        # the GGUF model file
    size: int                        # its size when it was added: a different size means the file changed
    projector_path: str | None = None
    projector_size: int = 0
    context: int = 8192
    role: str = "chat"
    reasoning_off: bool = False

    @property
    def vision(self) -> bool:
        return bool(self.projector_path)

    @property
    def projector(self) -> str | None:
        return self.projector_path

    def problem(self) -> str | None:
        """None if the files are where they were and the same size; otherwise what is wrong, in plain words."""
        for path, size, what in ((self.path, self.size, "model file"), (self.projector_path, self.projector_size, "projector file")):
            if not path:
                continue
            f = Path(path)
            if not f.is_file():
                return f"The {what} for {self.name} is not at {path} any more. Put it back, or remove the model in Settings and add it again."
            if f.stat().st_size != size:
                return f"The {what} for {self.name} has changed since it was added (its size is different). Remove the model in Settings and add it again."
        return None


def _hf(repo: str, rev: str, name: str, size: int, sha256: str) -> ModelFile:
    return ModelFile(name=name, url=f"{HF}/{repo}/resolve/{rev}/{name}", size=size, sha256=sha256)


# Files, sizes and SHA-256 values were read from Hugging Face on 28 November 2026,
# each pinned to one revision of its repository so the same bytes are fetched every time.
_VL4 = ("Qwen/Qwen3-VL-4B-Instruct-GGUF", "1cd86afb9a95c410a6038ab3b40d8b578c892266")
_VL8 = ("Qwen/Qwen3-VL-8B-Instruct-GGUF", "f982a07559d4a2f6c8744d840bf6fccab30eea96")
_EMB = ("Qwen/Qwen3-Embedding-0.6B-GGUF", "370f27d7550e0def9b39c1f16d3fbaa13aa67728")
_Q17 = ("Qwen/Qwen3-1.7B-GGUF", "90862c4b9d2787eaed51d12237eafdfe7c5f6077")
_Q4I = ("unsloth/Qwen3-4B-Instruct-2507-GGUF", "a06e946bb6b655725eafa393f4a9745d460374c9")
_WSP = ("Systran/faster-whisper-small", "536b0662742c02347bc0e980a01041f333bce120")

CATALOG: dict[str, CatalogModel] = {m.id: m for m in (
    CatalogModel(
        id="qwen3-vl-4b", name="Qwen3-VL 4B Instruct", role="chat", vision=True, default=True,
        about="Translation, entity tagging, drafting and describing pictures. Suits computers with 16 GB of memory.",
        files=(_hf(*_VL4, "Qwen3VL-4B-Instruct-Q4_K_M.gguf", 2497281664,
                   "66358cb18bb6b3b1b6675aa412c7a88ef01d228f481184d13668e5201c730a0a"),
               _hf(*_VL4, "mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf", 453974304,
                   "30ba2c7dd3127a4561b6cba9d13d0f711c91bdb38742e2f56d73c8cb596bd06d")),
        projector="mmproj-Qwen3VL-4B-Instruct-Q8_0.gguf",
        source=f"{HF}/Qwen/Qwen3-VL-4B-Instruct-GGUF", licence="Apache-2.0"),
    CatalogModel(
        id="qwen3-1.7b", name="Qwen3 1.7B", role="chat", reasoning_off=True,
        about="Optional, text only, and fast. It did well on Othello v2's tidy test articles, but on real news it "
              "misread some facts and flagged outlets wrongly, so it is not recommended for comparing outlets.",
        files=(_hf(*_Q17, "Qwen3-1.7B-Q8_0.gguf", 1834426016,
                   "061b54daade076b5d3362dac252678d17da8c68f07560be70818cace6590cb1a"),),
        source=f"{HF}/Qwen/Qwen3-1.7B-GGUF", licence="Apache-2.0"),
    CatalogModel(
        id="qwen3-4b-2507", name="Qwen3 4B Instruct 2507", role="chat",
        about="Optional, text only. With Qwen3-VL 4B, the best open model in Othello v2's Stage 1 tests on real "
              "news. It lists more points that only one outlet reported. Needs about as much memory as Qwen3-VL 4B.",
        files=(_hf(*_Q4I, "Qwen3-4B-Instruct-2507-Q4_K_M.gguf", 2497281120,
                   "3605803b982cb64aead44f6c1b2ae36e3acdb41d8e46c8a94c6533bc4c67e597"),),
        source=f"{HF}/unsloth/Qwen3-4B-Instruct-2507-GGUF", licence="Apache-2.0"),
    CatalogModel(
        id="qwen3-vl-8b", name="Qwen3-VL 8B Instruct", role="chat", vision=True,
        about="Optional. Better translations and drafts, but slower, and it needs more memory (an estimate: "
              "about 7 GB while it runs).",
        files=(_hf(*_VL8, "Qwen3VL-8B-Instruct-Q4_K_M.gguf", 5027784800,
                   "67d1659bfe71b89d50b45a4ad1a9e5b997e5bb16ce5da66a6a6167abd569e9e2"),
               _hf(*_VL8, "mmproj-Qwen3VL-8B-Instruct-Q8_0.gguf", 752289728,
                   "c6ba85508d82f42590e6eb77d5340369ab6fecf107a7561d809523d8aa5f3bfd")),
        projector="mmproj-Qwen3VL-8B-Instruct-Q8_0.gguf",
        source=f"{HF}/Qwen/Qwen3-VL-8B-Instruct-GGUF", licence="Apache-2.0"),
    CatalogModel(
        id="qwen3-embedding-0.6b", name="Qwen3-Embedding 0.6B", role="embed", default=True, context=2048,
        about="Groups articles into events by meaning (embeddings), in over 100 languages.",
        files=(_hf(*_EMB, "Qwen3-Embedding-0.6B-Q8_0.gguf", 639150592,
                   "06507c7b42688469c4e7298b0a1e16deff06caf291cf0a5b278c308249c3e439"),),
        source=f"{HF}/Qwen/Qwen3-Embedding-0.6B-GGUF", licence="Apache-2.0"),
    CatalogModel(
        id="whisper-small", name="Whisper small (faster-whisper)", role="speech", default=True,
        whisper_size="small",
        about="Writes down what is said in videos and recordings.",
        files=(_hf(*_WSP, "config.json", 2370, "b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828"),
               _hf(*_WSP, "model.bin", 483546902, "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671"),
               _hf(*_WSP, "tokenizer.json", 2203239, "fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab"),
               _hf(*_WSP, "vocabulary.txt", 459861, "34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913")),
        source=f"{HF}/Systran/faster-whisper-small", licence="MIT"),
)}
DEFAULT_MODELS = tuple(m.id for m in CATALOG.values() if m.default)


class DownloadError(RuntimeError):
    pass


def fetch_file(client: httpx.Client, item: ModelFile, dest: Path, *, progress: Callable[[int], None] = lambda n: None,
               should_stop: Callable[[], bool] = lambda: False) -> bool:
    """Download one file, resuming a partial download, and keep it only if its SHA-256 matches.

    Returns False when stopped by request (the partial file is kept for next time)."""
    if dest.exists() and dest.stat().st_size == item.size:
        progress(item.size)
        return True
    part = dest.with_name(dest.name + ".part")
    dest.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    have = part.stat().st_size if part.exists() else 0
    if have > item.size:
        part.unlink()
        have = 0
    if have:
        with open(part, "rb") as handle:
            for chunk in iter(lambda: handle.read(CHUNK), b""):
                digest.update(chunk)
    progress(have)
    headers = {"Range": f"bytes={have}-"} if have else {}
    if have < item.size:
        with client.stream("GET", item.url, headers=headers) as response:
            if response.status_code == 200 and have:  # the server ignored the range: start again
                have, digest = 0, hashlib.sha256()
                progress(0)
            elif response.status_code not in (200, 206):
                raise DownloadError(f"{item.name}: the download server answered with HTTP {response.status_code}.")
            with open(part, "ab" if have else "wb") as out:
                for chunk in response.iter_bytes():
                    if should_stop():
                        return False
                    out.write(chunk)
                    digest.update(chunk)
                    have += len(chunk)
                    progress(have)
    if have != item.size or digest.hexdigest() != item.sha256:
        part.unlink(missing_ok=True)
        raise DownloadError(f"{item.name} did not match its expected fingerprint, so it was deleted. "
                            "Please try the download again.")
    os.replace(part, dest)
    return True


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def _process_name(pid: int) -> str:
    try:
        if sys.platform.startswith("win"):
            out = subprocess.run(["tasklist", "/FI", f"PID eq {pid}", "/FO", "CSV", "/NH"], capture_output=True,
                                 text=True, timeout=10, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
            return out.stdout.strip().split(",")[0].strip('"') if out.stdout.strip().startswith('"') else ""
        out = subprocess.run(["ps", "-p", str(pid), "-o", "comm="], capture_output=True, text=True, timeout=10)
        return out.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return ""


@dataclass
class Server:
    model_id: str
    process: subprocess.Popen
    port: int
    log_path: Path
    started: float = field(default_factory=time.time)

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"


class EngineManager:
    def __init__(self, data_dir: Path, *, engine_dir: Path | None = None, database=None):
        self.data_dir = Path(data_dir)
        self.models_dir = self.data_dir / "models"
        self.logs_dir = self.data_dir / "logs"
        self._engine_dir = engine_dir
        self.database = database
        self.api_key = secrets.token_urlsafe(24)
        self._servers: dict[str, Server] = {}
        self._locks: dict[str, threading.Lock] = {}
        self._lock = threading.Lock()
        self._download: dict = {"running": False}
        self._stop_download = threading.Event()
        self._thread: threading.Thread | None = None
        self.local: dict[str, LocalModel] = {}     # model files a person added in Othello v2's Settings

    # ------------------------------------------------------------- where things are

    def engine_path(self) -> Path | None:
        candidates: list[Path] = []
        if os.environ.get("OTHELLO_ENGINE_DIR"):
            candidates.append(Path(os.environ["OTHELLO_ENGINE_DIR"]))
        if self._engine_dir:
            candidates.append(self._engine_dir)
        if getattr(sys, "frozen", False):
            exe_dir = Path(sys.executable).resolve().parent
            candidates += [exe_dir.parent / "Frameworks" / "engine", exe_dir / "engine"]
            if hasattr(sys, "_MEIPASS"):
                candidates.append(Path(sys._MEIPASS) / "engine")
        candidates.append(self.data_dir / "engine")
        for folder in candidates:
            if (folder / EXE_NAME).is_file():
                return folder / EXE_NAME
        found = shutil.which(EXE_NAME)
        return Path(found) if found else None

    def lookup(self, model_id: str):
        """A built-in model from the catalogue, or a model file a person added; None if neither."""
        return CATALOG.get(model_id) or self.local.get(model_id)

    def set_local(self, models: list[LocalModel]) -> None:
        """The model files a person added. A model that is removed, or whose settings changed, is stopped."""
        new = {m.id: m for m in models}
        for model_id, old in list(self.local.items()):
            if new.get(model_id) != old:
                self.stop_server(model_id)
        self.local = new

    def model_dir(self, model_id: str) -> Path:
        return self.models_dir / model_id

    def is_downloaded(self, model_id: str) -> bool:
        model = CATALOG.get(model_id)
        if model is None:
            return False
        folder = self.model_dir(model_id)
        return all((folder / f.name).is_file() and (folder / f.name).stat().st_size == f.size for f in model.files)

    def speech_model_dir(self, size: str) -> Path | None:
        for model in CATALOG.values():
            if model.role == "speech" and model.whisper_size == size and self.is_downloaded(model.id):
                return self.model_dir(model.id)
        return None

    def partial_bytes(self, model_id: str) -> int:
        model = CATALOG[model_id]
        folder, total = self.model_dir(model_id), 0
        for f in model.files:
            done, part = folder / f.name, folder / (f.name + ".part")
            if done.is_file():
                total += done.stat().st_size
            elif part.is_file():
                total += part.stat().st_size
        return total

    def engine_version(self) -> str | None:
        path = self.engine_path()
        if path is None:
            return None
        try:
            out = subprocess.run([str(path), "--version"], capture_output=True, text=True, timeout=30,
                                 creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        except (OSError, subprocess.SubprocessError) as exc:
            return f"cannot run: {exc}"
        text = (out.stdout + out.stderr).strip().splitlines()
        return next((line for line in text if line.startswith("version")), text[0] if text else "unknown")

    def status(self, *, with_version: bool = False) -> dict:
        path = self.engine_path()
        models = []
        for model in CATALOG.values():
            models.append({"id": model.id, "name": model.name, "role": model.role, "vision": model.vision,
                           "about": model.about, "size": model.size, "default": model.default,
                           "downloaded": self.is_downloaded(model.id), "partial": self.partial_bytes(model.id),
                           "licence": model.licence, "source": model.source,
                           "running": model.id in self._servers and self._servers[model.id].process.poll() is None})
        missing = [m for m in DEFAULT_MODELS if not self.is_downloaded(m)]
        return {"engine": {"found": path is not None, "path": str(path) if path else None,
                           "version": self.engine_version() if with_version else None},
                "models": models, "models_dir": str(self.models_dir), "download": dict(self._download),
                "defaults_missing": missing,
                "defaults_missing_bytes": sum(CATALOG[m].size - self.partial_bytes(m) for m in missing)}

    # ------------------------------------------------------------- downloads

    def start_download(self, model_ids: list[str] | None, *, offline: bool, user: dict | None = None,
                       client_factory: Callable = make_client) -> dict:
        ids = list(model_ids or [m for m in DEFAULT_MODELS if not self.is_downloaded(m)])
        unknown = [m for m in ids if m not in CATALOG]
        if unknown:
            raise ValueError(f"Unknown model: {', '.join(unknown)}")
        if offline:
            raise ValueError("Offline mode is on, so the models cannot be downloaded. Turn it off in Settings first.")
        if not ids:
            raise ValueError("Every chosen model is already downloaded.")
        with self._lock:
            if self._download.get("running"):
                raise ValueError("A download is already running.")
            todo = [m for m in ids if not self.is_downloaded(m)]
            need = sum(CATALOG[m].size - self.partial_bytes(m) for m in todo)
            self.models_dir.mkdir(parents=True, exist_ok=True)
            free = shutil.disk_usage(self.models_dir).free
            if need + 500 * 1024 ** 2 > free:
                raise ValueError(f"Not enough free disk space: the models need about {need / 1024 ** 3:.1f} GB "
                                 f"and {free / 1024 ** 3:.1f} GB is free.")
            self._stop_download.clear()
            total = sum(CATALOG[m].size for m in todo)
            self._download = {"running": True, "models": todo, "current": None, "file": None, "done": 0,
                              "total": total, "error": None, "started_at": now_iso(), "finished_at": None,
                              "stopped": False}
            self._thread = threading.Thread(target=self._download_all, args=(todo, user, client_factory),
                                            name="othello-models", daemon=True)
            self._thread.start()
        return dict(self._download)

    def cancel_download(self) -> None:
        self._stop_download.set()

    def wait_download(self, timeout: float | None = None) -> None:
        if self._thread:
            self._thread.join(timeout)

    def _download_all(self, todo: list[str], user: dict | None, client_factory: Callable) -> None:
        base = 0
        finished: list[str] = []
        try:
            with client_factory(offline=False, timeout=httpx.Timeout(30.0, read=120.0)) as client:
                for model_id in todo:
                    model = CATALOG[model_id]
                    self._download.update(current=model_id)
                    for item in model.files:
                        self._download.update(file=item.name)
                        start = base

                        def progress(n: int, start=start) -> None:
                            self._download["done"] = start + n

                        ok = fetch_file(client, item, self.model_dir(model_id) / item.name, progress=progress,
                                        should_stop=self._stop_download.is_set)
                        if not ok:
                            self._download.update(stopped=True)
                            return
                        base += item.size
                    finished.append(model_id)
        except OfflineModeError as exc:
            self._download.update(error=str(exc))
        except (DownloadError, httpx.HTTPError, OSError) as exc:
            self._download.update(error=str(exc) if isinstance(exc, DownloadError) else
                                  f"The download stopped: {exc}. Press Download again to carry on where it stopped.")
        finally:
            self._download.update(running=False, finished_at=now_iso())
            self._record("models_downloaded" if finished else "model_download_stopped", user,
                         {"finished": finished, "error": self._download.get("error"),
                          "stopped": self._download.get("stopped"),
                          "files": [{"model": m, "file": f.name, "sha256": f.sha256} for m in finished
                                    for f in CATALOG[m].files]})

    def delete_model(self, model_id: str, *, user: dict | None = None) -> None:
        if model_id not in CATALOG:
            raise LookupError("model not found")
        if self._download.get("running") and model_id in self._download.get("models", []):
            raise ValueError("That model is being downloaded. Stop the download first.")
        self.stop_server(model_id)
        shutil.rmtree(self.model_dir(model_id), ignore_errors=True)
        self._record("model_deleted", user, {"model": model_id})

    def _record(self, action: str, user: dict | None, details: dict) -> None:
        if self.database is None:
            return
        from . import audit

        try:
            with self.database.session() as conn:
                audit.record(conn, stage="settings", action=action, user=user, details=details)
        except Exception:  # the record must never break a download
            log.exception("could not record %s", action)

    # ------------------------------------------------------------- servers

    def ensure_server(self, model_id: str) -> Server:
        model = self.lookup(model_id)
        if model is None or model.role not in ("chat", "embed"):
            raise ModelBlocked(f"“{model_id}” is not one of the built-in engine's models. Choose one in your "
                               "profile, for example qwen3-vl-4b or qwen3-embedding-0.6b.")
        with self._lock:
            lock = self._locks.setdefault(model_id, threading.Lock())
        with lock:
            server = self._servers.get(model_id)
            if server and server.process.poll() is None:
                return server
            if isinstance(model, LocalModel):
                if model.problem():
                    raise ModelBlocked(model.problem())
            elif not self.is_downloaded(model_id):
                raise ModelBlocked(f"The built-in model {model.name} is not downloaded yet. Open Settings, "
                                   "Built-in AI, and press Download (needed once).")
            exe = self.engine_path()
            if exe is None:
                raise ModelBlocked("The built-in engine (llama-server) is not in this copy of Othello. Use the "
                                   "downloadable app, or choose Ollama or an API in your profile.")
            server = self._start(model, exe)
            self._servers[model_id] = server
            self._save_pids()
            return server

    def _command(self, model: CatalogModel | LocalModel, exe: Path, port: int) -> list[str]:
        if isinstance(model, LocalModel):   # a person's own file, read where it is
            main_path, projector_path = model.path, model.projector_path
        else:
            folder = self.model_dir(model.id)
            main_path = str(folder / next(f for f in model.files if f.name != model.projector).name)
            projector_path = str(folder / model.projector) if model.projector else None
        cmd = [str(exe), "-m", main_path, "--host", "127.0.0.1", "--port", str(port),
               "--api-key", self.api_key, "-c", str(model.context), "-np", "1", "--no-webui", "--offline"]
        if model.role == "embed":
            cmd += ["--embeddings", "--pooling", "last", "-ub", str(model.context)]
        elif projector_path:
            cmd += ["--mmproj", projector_path]
        if model.reasoning_off:
            cmd += ["--reasoning", "off"]
        return cmd

    def _start(self, model: CatalogModel | LocalModel, exe: Path) -> Server:
        port = _free_port()
        self.logs_dir.mkdir(parents=True, exist_ok=True)
        log_path = self.logs_dir / f"engine-{model.id}.log"
        kwargs: dict = {"stdin": subprocess.DEVNULL, "cwd": str(exe.parent)}
        if sys.platform.startswith("win"):
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        with open(log_path, "wb") as log_file:
            try:
                process = subprocess.Popen(self._command(model, exe, port), stdout=log_file,
                                           stderr=subprocess.STDOUT, **kwargs)
            except OSError as exc:
                raise ModelError(f"The built-in engine could not start: {exc}") from exc
        server = Server(model.id, process, port, log_path)
        deadline = time.time() + START_TIMEOUT
        with httpx.Client(timeout=5.0, trust_env=False) as client:
            while time.time() < deadline:
                if process.poll() is not None:
                    raise ModelError(f"The built-in engine stopped while loading {model.name}: {self._tail(log_path)}")
                try:
                    if client.get(f"http://127.0.0.1:{port}/health").status_code == 200:
                        log.info("engine: %s ready on port %s", model.id, port)
                        return server
                except httpx.HTTPError:
                    pass
                time.sleep(0.25)
        self._terminate(process)
        raise ModelError(f"The built-in engine took too long to load {model.name}. {self._tail(log_path)}")

    @staticmethod
    def _tail(path: Path, lines: int = 6) -> str:
        try:
            text = path.read_text(errors="replace").strip().splitlines()
        except OSError:
            return ""
        return " | ".join(text[-lines:])

    @staticmethod
    def _terminate(process: subprocess.Popen) -> None:
        if process.poll() is not None:
            return
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=10)

    def stop_server(self, model_id: str) -> None:
        server = self._servers.pop(model_id, None)
        if server:
            self._terminate(server.process)
            self._save_pids()

    def stop_all(self) -> None:
        for model_id in list(self._servers):
            self.stop_server(model_id)
        self.cancel_download()

    # Engines left behind by an Othello that did not close normally are stopped at the next start.
    def _pid_file(self) -> Path:
        return self.data_dir / "engine-pids.json"

    def _save_pids(self) -> None:
        try:
            self._pid_file().write_text(json.dumps([s.process.pid for s in self._servers.values()]))
        except OSError:
            pass

    def clean_leftovers(self) -> int:
        try:
            pids = json.loads(self._pid_file().read_text())
        except (OSError, ValueError):
            return 0
        stopped = 0
        for pid in pids if isinstance(pids, list) else []:
            if isinstance(pid, int) and "llama-server" in _process_name(pid):
                try:
                    if sys.platform.startswith("win"):
                        subprocess.run(["taskkill", "/PID", str(pid), "/F"], capture_output=True, timeout=10,
                                       creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                    else:
                        os.kill(pid, 15)
                    stopped += 1
                except (OSError, subprocess.SubprocessError):
                    pass
        self._pid_file().unlink(missing_ok=True)
        return stopped


_manager: EngineManager | None = None


def configure(data_dir: Path, *, engine_dir: Path | None = None, database=None) -> EngineManager:
    global _manager
    if _manager is not None:
        _manager.stop_all()
    _manager = EngineManager(data_dir, engine_dir=engine_dir, database=database)
    return _manager


def manager() -> EngineManager:
    if _manager is None:
        return configure(Path(os.environ.get("OTHELLO_DATA_DIR") or (Path.home() / "OthelloData")))
    return _manager
