"""Accounts and sign-in for the whole of Othello v2, as in v1 (kept at the person's request, 24 December 2026).

Everyone signs in when Othello opens, so each stage's record shows who did what. The first account is an admin;
an admin can add accounts (admin or editor) and change Settings. Passwords are kept only as scrypt hashes (Python's
standard library), in the host's own folder. The host tells each stage who is signed in; stages never see passwords.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
import threading
import time
from pathlib import Path

ROLES = ("admin", "editor")
MIN_PASSWORD = 8
_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}
_USERNAME = re.compile(r"^[A-Za-z0-9_.-]{2,40}$")


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, dklen=32, **_SCRYPT)
    return f"scrypt${_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_hex, digest_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        digest = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt_hex), n=int(n), r=int(r), p=int(p),
                                dklen=len(digest_hex) // 2)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


def public(user: dict | None) -> dict | None:
    return None if user is None else {k: v for k, v in user.items() if k != "password_hash"}


class Accounts:
    def __init__(self, folder: Path):
        self.file = Path(folder) / "accounts.json"
        self._lock = threading.Lock()
        self._failures: dict[str, list[float]] = {}

    def _load(self) -> list[dict]:
        try:
            return json.loads(self.file.read_text(encoding="utf-8")).get("users") or []
        except (OSError, ValueError):
            return []

    def _save(self, users: list[dict]) -> None:
        tmp = self.file.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump({"users": users}, fh, indent=1)
        os.replace(tmp, self.file)

    def any(self) -> bool:
        return bool(self._load())

    def list(self) -> list[dict]:
        return [public(u) for u in self._load()]

    def get(self, username: str) -> dict | None:
        return next((u for u in self._load() if u["username"].lower() == str(username or "").lower()), None)

    def create(self, username: str, name: str, password: str, role: str = "editor", by: str | None = None) -> dict:
        username = str(username or "").strip()
        if not _USERNAME.match(username):
            raise ValueError("User names use 2 to 40 letters, digits, dots, dashes or underscores.")
        if role not in ROLES:
            raise ValueError("The role must be admin or editor.")
        if len(password or "") < MIN_PASSWORD:
            raise ValueError(f"Passwords need at least {MIN_PASSWORD} characters.")
        with self._lock:
            users = self._load()
            if any(u["username"].lower() == username.lower() for u in users):
                raise ValueError("That user name is taken.")
            user = {"username": username, "name": " ".join(str(name or username).split())[:80] or username, "role": role,
                    "password_hash": hash_password(password), "created_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                    "created_by": by}
            users.append(user)
            self._save(users)
        return public(user)

    def check(self, username: str, password: str) -> dict | None:
        """The account, if the password is right. After five wrong passwords in five minutes, wait."""
        key = str(username or "").lower()
        recent = [t for t in self._failures.get(key, []) if time.time() - t < 300]
        if len(recent) >= 5:
            raise PermissionError("Too many wrong passwords. Wait five minutes and try again.")
        user = self.get(username)
        if user and verify_password(password or "", user["password_hash"]):
            self._failures.pop(key, None)
            return public(user)
        self._failures[key] = recent + [time.time()]
        time.sleep(0.3)
        return None

    def change_password(self, username: str, old: str, new: str) -> None:
        if len(new or "") < MIN_PASSWORD:
            raise ValueError(f"Passwords need at least {MIN_PASSWORD} characters.")
        with self._lock:
            users = self._load()
            user = next((u for u in users if u["username"].lower() == str(username).lower()), None)
            if not user or not verify_password(old or "", user["password_hash"]):
                raise PermissionError("The current password is not right.")
            user["password_hash"] = hash_password(new)
            self._save(users)

    def remove(self, username: str) -> None:
        with self._lock:
            users = self._load()
            left = [u for u in users if u["username"].lower() != str(username).lower()]
            if not any(u["role"] == "admin" for u in left):
                raise ValueError("Othello needs at least one admin account.")
            self._save(left)
