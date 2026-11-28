"""Fetch llama.cpp's published llama-server for one platform, check it, and keep only what it needs.

    python packaging/get_engine.py macos-arm64 build/engine

Only llama-server and its shared libraries (plus the licence) are kept; the other
llama.cpp tools are left out. A download whose SHA-256 differs from engine.json is refused.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

HERE = Path(__file__).parent
PINS = json.loads((HERE / "engine.json").read_text())


def keep(name: str) -> bool:
    base = name.rsplit("/", 1)[-1]
    if base in ("llama-server", "llama-server.exe") or base.startswith("LICENSE"):
        return True
    if base.endswith(".dll") or ".dylib" in base or ".so" in base:
        # the libraries llama-server loads; other tools' "-impl" libraries are not needed
        return not ("-impl" in base and "server" not in base)
    return False


def fetch(platform: str, dest: Path, cache: Path | None = None) -> Path:
    pin = PINS["platforms"][platform]
    url = f"https://github.com/ggml-org/llama.cpp/releases/download/{PINS['tag']}/{pin['asset']}"
    cache = cache or Path(tempfile.gettempdir())
    archive = cache / pin["asset"]
    if not archive.exists() or hashlib.sha256(archive.read_bytes()).hexdigest() != pin["sha256"]:
        print(f"downloading {url}")
        with urllib.request.urlopen(url, timeout=600) as response, open(archive, "wb") as out:
            shutil.copyfileobj(response, out)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    if digest != pin["sha256"]:
        archive.unlink(missing_ok=True)
        raise SystemExit(f"{pin['asset']}: SHA-256 {digest} does not match the pinned {pin['sha256']}")
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    if archive.name.endswith(".zip"):
        with zipfile.ZipFile(archive) as z:
            for info in z.infolist():
                if not info.is_dir() and keep(info.filename):
                    target = dest / info.filename.rsplit("/", 1)[-1]
                    target.write_bytes(z.read(info))
    else:
        with tarfile.open(archive) as t:
            for member in t.getmembers():
                if member.isdir() or not keep(member.name):
                    continue
                target = dest / member.name.rsplit("/", 1)[-1]
                if member.issym():
                    target.symlink_to(member.linkname.rsplit("/", 1)[-1])
                elif member.isfile():
                    with t.extractfile(member) as src, open(target, "wb") as out:
                        shutil.copyfileobj(src, out)
                    target.chmod(0o755 if member.mode & 0o111 else 0o644)
    exe = dest / ("llama-server.exe" if platform.startswith("windows") else "llama-server")
    if not exe.exists():
        raise SystemExit(f"llama-server is missing from {pin['asset']}")
    print(f"engine {PINS['tag']} for {platform}: {len(list(dest.iterdir()))} files in {dest}")
    return dest


if __name__ == "__main__":
    fetch(sys.argv[1], Path(sys.argv[2]), Path(sys.argv[3]) if len(sys.argv) > 3 else None)
