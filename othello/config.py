"""Start-up configuration: where data lives and which address the app listens on.

These few values are needed before the database opens, so they come from
environment variables or a `.env` file. Everything else (profiles, models,
offline mode, backups) is stored in the database and edited in the app.

Variables:
    OTHELLO_DATA_DIR       Folder for the database and backups (default ~/OthelloData)
    OTHELLO_HOST           Address to listen on (default 127.0.0.1, this computer only)
    OTHELLO_PORT           Port to listen on (default 8765)
    OTHELLO_ALLOWED_HOSTS  Extra host names allowed in requests, comma separated
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8765
PROJECT_ROOT = Path(__file__).resolve().parent.parent


def load_dotenv(path: Path) -> None:
    """Read KEY=VALUE lines into the environment without overriding existing values."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        if key.startswith("export "):
            key = key[len("export "):].strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        if key:
            os.environ.setdefault(key, value)


@dataclass(frozen=True)
class Config:
    data_dir: Path
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    extra_allowed_hosts: tuple[str, ...] = field(default_factory=tuple)

    @property
    def db_path(self) -> Path:
        return self.data_dir / "othello.sqlite3"

    @property
    def backup_dir(self) -> Path:
        return self.data_dir / "backups"

    @property
    def allowed_hosts(self) -> set[str]:
        hosts = {"127.0.0.1", "localhost", "::1", "[::1]", "testserver"}
        if self.host not in ("0.0.0.0", "::"):
            hosts.add(self.host)
        hosts.update(h for h in self.extra_allowed_hosts if h)
        return hosts


def load_config(data_dir: str | os.PathLike | None = None) -> Config:
    load_dotenv(PROJECT_ROOT / ".env")
    base = Path(data_dir or os.environ.get("OTHELLO_DATA_DIR") or (Path.home() / "OthelloData"))
    base = base.expanduser().resolve()
    load_dotenv(base / ".env")
    port_text = os.environ.get("OTHELLO_PORT", str(DEFAULT_PORT))
    try:
        port = int(port_text)
    except ValueError:
        port = DEFAULT_PORT
    extra = tuple(h.strip() for h in os.environ.get("OTHELLO_ALLOWED_HOSTS", "").split(",") if h.strip())
    return Config(
        data_dir=base,
        host=os.environ.get("OTHELLO_HOST", DEFAULT_HOST),
        port=port,
        extra_allowed_hosts=extra,
    )
