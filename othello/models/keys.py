"""API keys for the frontier model providers (plan item M2).

Answer M2: an admin types keys into the Settings page. Each key is encrypted
(Fernet, from the `cryptography` package) with a separate key file,
`secret.key`, kept in the Othello data folder and never in the database. A
database backup on its own therefore holds no usable keys; to move keys to
another computer, copy `secret.key` with the backup or type the keys again.
The interface only ever shows the last four characters of a key.

Environment variables (for example ANTHROPIC_API_KEY) still work as a
fallback when no key has been typed in Settings.
"""

from __future__ import annotations

import os
import sqlite3
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

from .. import audit
from ..db import one, tx
from ..util import now_iso

KEY_VARIABLES = {
    "anthropic": ("ANTHROPIC_API_KEY",),
    "gemini": ("GEMINI_API_KEY", "GOOGLE_API_KEY"),
    "openai": ("OPENAI_API_KEY",),
    "openai_compat": ("OTHELLO_OPENAI_COMPAT_API_KEY",),
}
PROVIDERS = tuple(KEY_VARIABLES)
_key_file: Path | None = None


def configure(data_dir: Path) -> None:
    """Point the key store at the data folder. Called once when Othello starts."""
    global _key_file
    _key_file = Path(data_dir) / "secret.key"


def _fernet() -> Fernet:
    if _key_file is None:
        raise RuntimeError("the key store has not been configured")
    if not _key_file.exists():
        _key_file.parent.mkdir(parents=True, exist_ok=True)
        _key_file.write_bytes(Fernet.generate_key())
        try:
            os.chmod(_key_file, 0o600)
        except OSError:  # Windows does not support these permission bits
            pass
    return Fernet(_key_file.read_bytes().strip())


def set_api_key(conn: sqlite3.Connection, provider: str, key: str, user: dict | None) -> dict:
    if provider not in PROVIDERS:
        raise ValueError(f"unknown provider: {provider}")
    clean = (key or "").strip()
    if len(clean) < 8 or any(ch.isspace() for ch in clean):
        raise ValueError("that does not look like an API key")
    hint = clean[-4:]
    with tx(conn):
        conn.execute("INSERT INTO api_keys (provider, ciphertext, hint, updated_by, updated_at) VALUES (?, ?, ?, ?, ?)"
                     " ON CONFLICT(provider) DO UPDATE SET ciphertext = excluded.ciphertext, hint = excluded.hint,"
                     " updated_by = excluded.updated_by, updated_at = excluded.updated_at",
                     (provider, _fernet().encrypt(clean.encode("utf-8")), hint, user["id"] if user else None, now_iso()))
        audit.record(conn, stage="settings", action="api_key_saved", user=user, target_type="api_key",
                     target_id=provider, details={"ends_with": hint})
    return key_status(conn)[provider]


def delete_api_key(conn: sqlite3.Connection, provider: str, user: dict | None) -> None:
    with tx(conn):
        if conn.execute("DELETE FROM api_keys WHERE provider = ?", (provider,)).rowcount:
            audit.record(conn, stage="settings", action="api_key_removed", user=user, target_type="api_key",
                         target_id=provider)


def _stored_key(conn: sqlite3.Connection, provider: str) -> str | None:
    row = one(conn, "SELECT ciphertext FROM api_keys WHERE provider = ?", (provider,))
    if row is None:
        return None
    try:
        return _fernet().decrypt(row["ciphertext"]).decode("utf-8")
    except (InvalidToken, RuntimeError, ValueError):
        return None


def get_api_key(provider: str, conn: sqlite3.Connection | None = None) -> str | None:
    if conn is not None:
        stored = _stored_key(conn, provider)
        if stored:
            return stored
    for name in KEY_VARIABLES.get(provider, ()):
        value = os.environ.get(name, "").strip()
        if value:
            return value
    return None


def key_status(conn: sqlite3.Connection | None = None) -> dict:
    status = {}
    for provider, names in KEY_VARIABLES.items():
        row = one(conn, "SELECT hint, updated_at FROM api_keys WHERE provider = ?", (provider,)) if conn else None
        readable = bool(row) and _stored_key(conn, provider) is not None if conn else False
        env = any(os.environ.get(n, "").strip() for n in names)
        if row and readable:
            source, hint = "settings", f"…{row['hint']}"
        elif row:
            source, hint = "unreadable", f"…{row['hint']}"
        elif env:
            source, hint = "environment", None
        else:
            source, hint = None, None
        status[provider] = {"configured": source in ("settings", "environment"), "source": source, "hint": hint,
                            "variables": list(names), "updated_at": row["updated_at"] if row else None}
    return status
