"""Model files a person adds in Settings ("Your own model files"), for the built-in engine (llama.cpp) to run.

* Only an admin adds or removes one. The file stays where it is: Othello keeps its path, its size and its fingerprint
  (SHA-256), and the record says who added it. Removing it from Othello leaves the file where it is.
* The file must be in GGUF format, the format llama.cpp reads. Othello reads only the start of the file to check this
  and to show what the file says about itself (its type, name and licence). It does not judge whether the file is safe:
  the engine runs whatever model it is given, so only files from sources you trust should be added.
* A model that reads pictures needs its projector file too (GGUF, type "mmproj").
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import struct
import threading
import time
from pathlib import Path

NAME = re.compile(r"^[a-z0-9][a-z0-9._-]{1,59}$")
CONTEXT_MIN, CONTEXT_MAX, CONTEXT_DEFAULT = 2048, 131072, 8192
_FIXED = {0: "<B", 1: "<b", 2: "<H", 3: "<h", 4: "<I", 5: "<i", 6: "<f", 7: "<?", 10: "<Q", 11: "<q", 12: "<d"}


def read_gguf(path: Path, max_pairs: int = 200) -> dict:
    """What the start of a GGUF file says about itself: {"version", "type", "architecture", "name", "licence",
    "context_length"}. Raises ValueError, in plain words, if the file is not GGUF. Reads only the first part of the
    file: the long word lists (the tokenizer) come later and are not read."""
    out: dict = {}
    with open(path, "rb") as f:
        if f.read(4) != b"GGUF":
            raise ValueError("This is not a GGUF model file (the format the built-in engine reads). Its first bytes are different.")
        try:
            out["version"], = struct.unpack("<I", f.read(4))
            _tensors, pairs = struct.unpack("<QQ", f.read(16))

            def text() -> str:
                n, = struct.unpack("<Q", f.read(8))
                if n > 65536:
                    raise ValueError("a very long text")
                return f.read(n).decode("utf-8", "replace")

            found: dict = {}
            for _ in range(min(pairs, max_pairs)):
                key = text()
                kind, = struct.unpack("<I", f.read(4))
                if kind == 8:
                    value = text()
                elif kind in _FIXED:
                    value, = struct.unpack(_FIXED[kind], f.read(struct.calcsize(_FIXED[kind])))
                elif kind == 9:   # a list: step over short ones, stop at the long ones
                    item, count = struct.unpack("<IQ", f.read(12))
                    if item in _FIXED:
                        f.seek(struct.calcsize(_FIXED[item]) * count, 1)
                    elif item == 8 and count <= 4096:
                        for _ in range(count):
                            text()
                    else:
                        break
                    continue
                else:
                    break
                found[key] = value
        except (struct.error, ValueError) as e:
            raise ValueError(f"This GGUF file could not be read ({e}). It may be damaged or only partly downloaded.") from None
    arch = found.get("general.architecture")
    out.update({"type": found.get("general.type"), "architecture": arch, "name": found.get("general.name"),
                "licence": found.get("general.license"), "context_length": found.get(f"{arch}.context_length")})
    out["is_projector"] = out["type"] == "mmproj" or arch == "clip"
    return out


def fingerprint(path: Path, progress=None, chunk: int = 4 * 1024 * 1024) -> str:
    h, done, total = hashlib.sha256(), 0, path.stat().st_size
    with open(path, "rb") as f:
        while block := f.read(chunk):
            h.update(block)
            done += len(block)
            if progress:
                progress(done, total)
    return h.hexdigest()


class OwnModels:
    def __init__(self, folder: Path, reserved: set[str] | None = None):
        self.file = Path(folder) / "own_models.json"
        self.reserved = reserved or set()   # the built-in models' names, which a person's model may not take
        self._lock = threading.Lock()

    def list(self) -> list[dict]:
        try:
            data = json.loads(self.file.read_text())
        except (OSError, ValueError):
            return []
        return data if isinstance(data, list) else []

    def _save(self, models: list[dict]) -> None:
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(models, indent=1))
        tmp.replace(self.file)

    def get(self, name: str) -> dict | None:
        return next((m for m in self.list() if m["id"] == name), None)

    @staticmethod
    def problem(m: dict) -> str | None:
        for key, size_key, what in (("path", "size", "model file"), ("projector", "projector_size", "projector file")):
            if not m.get(key):
                continue
            f = Path(m[key])
            if not f.is_file():
                return f"The {what} is not at {m[key]} any more."
            if f.stat().st_size != m[size_key]:
                return f"The {what} has changed since it was added (its size is different)."
        return None

    def status(self) -> list[dict]:
        return [{**m, "problem": self.problem(m)} for m in self.list()]

    def engine_models(self) -> list:
        from othello.engine import LocalModel
        return [LocalModel(id=m["id"], name=m["id"], path=m["path"], size=m["size"], projector_path=m.get("projector"),
                           projector_size=m.get("projector_size") or 0, context=m["context"]) for m in self.list()]

    # -------------------------------------------------- adding

    def check(self, name: str, path: str, projector: str | None, context) -> dict:
        """Everything about a new model that can be checked quickly, before its fingerprint is taken. Plain words on failure."""
        name = str(name or "").strip().lower()
        if not NAME.match(name):
            raise ValueError("Give the model a short name of 2 to 60 characters: small letters, digits, dots, dashes or underscores, such as llama-3.2-3b.")
        if name in self.reserved:
            raise ValueError(f"“{name}” is the name of a built-in model. Choose another name.")
        if self.get(name):
            raise ValueError(f"You already have a model called “{name}”. Choose another name, or remove that one first.")
        try:
            context = int(context or CONTEXT_DEFAULT)
        except (TypeError, ValueError):
            raise ValueError("The context length must be a whole number of tokens.") from None
        if not CONTEXT_MIN <= context <= CONTEXT_MAX:
            raise ValueError(f"The context length must be from {CONTEXT_MIN:,} to {CONTEXT_MAX:,} tokens.")
        main = self._file(path, "model file")
        info = read_gguf(main)
        if info["is_projector"]:
            raise ValueError("This is a projector file (it lets a model see pictures), not a model file. Choose the model file, "
                             "and give this one as its projector file under “Reads pictures too”.")
        trained = info.get("context_length")
        if isinstance(trained, int) and trained > 0 and context > trained:
            raise ValueError(f"The file says this model was made for up to {trained:,} tokens, so the context length cannot be {context:,}.")
        out = {"id": name, "path": str(main), "size": main.stat().st_size, "context": context, "file_says": {
            k: info.get(k) for k in ("name", "architecture", "licence", "context_length")}}
        if projector:
            proj = self._file(projector, "projector file")
            if os.path.samefile(proj, main):
                raise ValueError("The projector file must be a different file from the model file.")
            pinfo = read_gguf(proj)
            if not pinfo["is_projector"]:
                raise ValueError("The projector file is a GGUF file, but not a projector (its type is not “mmproj”). "
                                 "Choose the file that came with the model for pictures, often named mmproj….gguf.")
            out.update(projector=str(proj), projector_size=proj.stat().st_size)
        return out

    @staticmethod
    def _file(path: str, what: str) -> Path:
        raw = str(path or "").strip().strip('"')
        if not raw:
            raise ValueError(f"Choose the {what}.")
        f = Path(raw).expanduser()
        if not f.is_absolute():
            raise ValueError(f"Give the {what}'s full path, starting from the top of the disk (for example /Users/… or C:\\…).")
        f = Path(os.path.normpath(f))   # the path as the person chose it (a shortcut to the file is kept as a shortcut)
        if not f.is_file():
            raise ValueError(f"There is no {what} at {f}.")
        if f.suffix.lower() != ".gguf":
            raise ValueError(f"The {what} should end in .gguf, the format the built-in engine reads.")
        return f

    def add(self, checked: dict, by: str, progress=None) -> dict:
        """Takes the fingerprint (it reads the whole file once, which can take a minute for a large one) and keeps the model."""
        files = [Path(checked["path"])] + ([Path(checked["projector"])] if checked.get("projector") else [])
        total = sum(f.stat().st_size for f in files)
        done_before = 0
        prints = []
        for f in files:
            prints.append(fingerprint(f, (lambda d, _t, base=done_before: progress(base + d, total)) if progress else None))
            done_before += f.stat().st_size
        model = {**checked, "sha256": prints[0], "added_by": by, "added_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        if checked.get("projector"):
            model["projector_sha256"] = prints[1]
        with self._lock:
            models = self.list()
            if any(m["id"] == model["id"] for m in models):
                raise ValueError(f"You already have a model called “{model['id']}”.")
            if self.problem(model):
                raise ValueError("The file changed while Othello was reading it: " + self.problem(model))
            models.append(model)
            self._save(models)
        return model

    def remove(self, name: str) -> dict:
        with self._lock:
            models = self.list()
            gone = next((m for m in models if m["id"] == name), None)
            if gone is None:
                raise ValueError(f"There is no model called “{name}”.")
            self._save([m for m in models if m["id"] != name])
        return gone
