"""The host's side of headline translation: the model's download, and the program that uses it (worker.py).

The translator and the writing models never run at the same time: both take the same lock, and each closes the other
first, so a computer needs memory for one of them only. The translator closes 20 seconds after its last headline."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Callable

import httpx

from othello.engine import DownloadError, _hf, fetch_file

from ..common.clients import ServiceError

# Read from Hugging Face on 25 December 2026, pinned to one revision, so the same bytes are fetched every time.
_REPO = ("Nextcloud-AI/madlad400-3b-mt-ct2-int8_float32", "b8da9b9ff845763271d2d494128daf27de122ed3")
FILES = (_hf(*_REPO, "config.json", 224, "90fb54962455a4e0a0bc7235c0f063d7e46d9c1a1ae003af8059809abd6aeece"),
         _hf(*_REPO, "shared_vocabulary.json", 5477099, "c327551ce3ca6efc7b437e11a267f79979893332dda8a1d146e2c950815193f8"),
         _hf(*_REPO, "spiece.model", 4427844, "ef11ac9a22c7503492f56d48dce53be20e339b63605983e9f27d2cd0e0f3922c"),
         _hf(*_REPO, "model.bin", 2950208329, "77b9fd9ab97c1259d07089b5f854393dad81bc5fb5647d3f9a5d101c94f40daa"))
SIZE = sum(f.size for f in FILES)
SOURCE = "https://huggingface.co/" + _REPO[0]
MOST = 80                 # headlines in one request from a stage


class Headlines:
    idle = 20.0

    def __init__(self, folder: Path, heavy: threading.RLock, command: list[str], before: Callable[[], None] = lambda: None):
        self.folder = Path(os.environ.get("OTHELLO_TRANSLATOR_DIR") or folder)
        self.heavy, self.command, self.before = heavy, command, before
        self.proc: subprocess.Popen | None = None
        self.used = 0.0
        self.job: dict = {"running": False, "bytes": 0, "error": None}
        self._stop = False
        self._watch: threading.Thread | None = None

    # -------------------------------------------------- the model's files

    def ready(self) -> bool:
        return all((self.folder / f.name).is_file() and (self.folder / f.name).stat().st_size == f.size for f in FILES)

    def status(self) -> dict:
        return {"ready": self.ready(), "model": "MADLAD-400 3B", "size": SIZE, "source": SOURCE, "licence": "Apache 2.0",
                "running": self.proc is not None, "download": dict(self.job)}

    def download(self) -> None:
        if self.job["running"] or self.ready():
            return
        self.folder.mkdir(parents=True, exist_ok=True)
        if shutil.disk_usage(self.folder).free < SIZE * 1.1:
            raise ValueError(f"There is not enough free space: the translation model needs about {SIZE / 1e9:.1f} GB.")
        self._stop, self.job = False, {"running": True, "bytes": 0, "error": None}

        def work():
            done = 0
            try:
                with httpx.Client(follow_redirects=True, timeout=60) as c:
                    for f in FILES:
                        if not fetch_file(c, f, self.folder / f.name, progress=lambda n, at=done: self.job.update(bytes=at + n),
                                          should_stop=lambda: self._stop):
                            break
                        done += f.size
            except (DownloadError, httpx.HTTPError, OSError) as e:
                self.job["error"] = f"The download stopped: {e} Press Download to go on from where it stopped."
            self.job["running"] = False
        threading.Thread(target=work, name="translator-download", daemon=True).start()

    def cancel(self) -> None:
        self._stop = True

    def remove(self) -> None:
        with self.heavy:
            self.close()
            for f in FILES:
                for name in (f.name, f.name + ".part"):
                    (self.folder / name).unlink(missing_ok=True)

    # -------------------------------------------------- the program

    def _ask(self, request: dict, within: float) -> list[dict]:
        if self.proc is None or self.proc.poll() is not None:
            env = {k: v for k, v in os.environ.items() if not k.endswith(("_API_KEY", "_TOKEN", "_SECRET"))}
            env["PYTHONIOENCODING"] = "utf-8"
            if getattr(__import__("sys"), "frozen", False):
                env["PYINSTALLER_RESET_ENVIRONMENT"] = "1"
            flags = {"creationflags": getattr(subprocess, "CREATE_NO_WINDOW", 0) | getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)} \
                if os.name == "nt" else {}
            self.proc = subprocess.Popen(self.command + [str(self.folder)], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                         stderr=subprocess.DEVNULL, env=env, **flags)
        proc, out = self.proc, []
        late = threading.Timer(within, proc.kill)    # a translator that hangs is ended; the headlines wait for the next run
        late.start()
        try:
            proc.stdin.write((json.dumps(request) + "\n").encode())
            proc.stdin.flush()
            for line in proc.stdout:
                try:
                    d = json.loads(line)
                except ValueError:
                    continue                         # a library's own message
                if d.get("done"):
                    if d.get("error"):
                        raise ServiceError("The headline translator could not work: " + d["error"])
                    return out
                out.append(d)
        except OSError:
            pass
        finally:
            late.cancel()
            self.used = time.time()
        self.close()
        raise ServiceError("The headline translator stopped before it finished. Its headlines will be tried again.")

    def run(self, rows: list[dict], translate: bool = True) -> dict:
        """Languages for every row, and English for those in another language when the model is on this computer."""
        rows = [{"id": i, "text": str(r.get("text") or "")[:500], "hint": r.get("hint"), "hint_from": r.get("hint_from")}
                for i, r in enumerate(rows[:MOST])]
        if not rows:
            return {"rows": [], "ready": self.ready()}
        with self.heavy:
            got = {d["id"]: d for d in self._ask({"detect": rows}, 60)}
            ready = translate and self.ready()
            todo = [{"id": r["id"], "text": r["text"]} for r in rows if got[r["id"]]["code"] not in ("en", None)]
            if ready and todo:
                self.before()                        # the writing model closes first
                for d in self._ask({"translate": todo}, 120 + 20 * len(todo)):
                    got[d["id"]].update(en=d["en"], note=d["note"])
            self._close_later()
        return {"rows": [{k: v for k, v in got[r["id"]].items() if k != "id"} for r in rows], "ready": ready}

    def _close_later(self) -> None:
        if self._watch is not None and self._watch.is_alive():
            return

        def watch():
            while self.proc is not None:
                time.sleep(1)
                if time.time() - self.used > self.idle and self.heavy.acquire(blocking=False):
                    try:
                        self.close()
                    finally:
                        self.heavy.release()
        self._watch = threading.Thread(target=watch, name="translator-close", daemon=True)
        self._watch.start()

    def close(self) -> None:
        p, self.proc = self.proc, None
        if p is None:
            return
        try:
            p.stdin.close()
            p.wait(timeout=3)
        except (OSError, subprocess.TimeoutExpired):
            p.kill()
            p.wait()
        p.stdout.close()
