"""User accounts and sign-in (answers C2 and M1).

Othello can have many users. Each has a role (admin or editor) and their own
profiles. Sign-in is required so the audit record shows who made each
decision. Passwords are stored only as scrypt hashes (Python standard
library); sessions are random tokens stored only as hashes.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import sqlite3
from datetime import timedelta

from . import audit
from .db import all_rows, one, scalar, tx
from .settings import default_profile
from .util import now_iso, parse_iso, to_iso, utcnow

ROLES = ("admin", "editor")
MIN_PASSWORD_LENGTH = 8
SESSION_DAYS = 14
_SCRYPT = {"n": 2 ** 14, "r": 8, "p": 1}
_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{2,40}$")


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, dklen=32, **_SCRYPT)
    return f"scrypt${_SCRYPT['n']}${_SCRYPT['r']}${_SCRYPT['p']}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        scheme, n, r, p, salt_hex, digest_hex = stored.split("$")
        if scheme != "scrypt":
            return False
        digest = hashlib.scrypt(password.encode("utf-8"), salt=bytes.fromhex(salt_hex), n=int(n), r=int(r),
                                p=int(p), dklen=len(digest_hex) // 2)
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(digest.hex(), digest_hex)


def public(user: dict | None) -> dict | None:
    if user is None:
        return None
    return {k: v for k, v in user.items() if k != "password_hash"}


def _check_password(password: str) -> None:
    if len(password or "") < MIN_PASSWORD_LENGTH:
        raise ValueError(f"passwords need at least {MIN_PASSWORD_LENGTH} characters")


def any_users(conn: sqlite3.Connection) -> bool:
    return bool(scalar(conn, "SELECT COUNT(*) FROM users"))


def create_user(conn: sqlite3.Connection, *, username: str, display_name: str, password: str, role: str = "editor",
                actor: dict | None = None) -> dict:
    username = (username or "").strip()
    if not _USERNAME_RE.match(username):
        raise ValueError("user names use 2 to 40 letters, digits, dots, dashes or underscores")
    if role not in ROLES:
        raise ValueError("role must be admin or editor")
    _check_password(password)
    if one(conn, "SELECT id FROM users WHERE username = ?", (username,)):
        raise ValueError("that user name is taken")
    profile = default_profile(conn)
    with tx(conn):
        cur = conn.execute("INSERT INTO users (username, display_name, password_hash, role, active_profile_id, created_at)"
                           " VALUES (?, ?, ?, ?, ?, ?)",
                           (username, (display_name or username).strip()[:80], hash_password(password), role,
                            profile["id"], now_iso()))
        user_id = int(cur.lastrowid)
        audit.record(conn, stage="admin", action="user_created", user=actor, target_type="user", target_id=user_id,
                     details={"username": username, "role": role})
    return get_user(conn, user_id)  # type: ignore[return-value]


def get_user(conn: sqlite3.Connection, user_id: int) -> dict | None:
    return one(conn, "SELECT * FROM users WHERE id = ?", (user_id,))


def list_users(conn: sqlite3.Connection) -> list[dict]:
    return [public(u) for u in all_rows(conn, "SELECT * FROM users ORDER BY username")]  # type: ignore[misc]


def authenticate(conn: sqlite3.Connection, username: str, password: str) -> dict | None:
    user = one(conn, "SELECT * FROM users WHERE username = ?", ((username or "").strip(),))
    ok = bool(user) and not user["disabled"] and verify_password(password or "", user["password_hash"])
    audit.record(conn, stage="auth", action="sign_in" if ok else "sign_in_failed", user=user if ok else None,
                 target_type="user", target_id=user["id"] if user else None,
                 details={} if ok else {"username": (username or "")[:60]})
    return user if ok else None


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(conn: sqlite3.Connection, user_id: int) -> tuple[str, str]:
    token, csrf = secrets.token_urlsafe(32), secrets.token_urlsafe(24)
    with tx(conn):
        conn.execute("DELETE FROM sessions WHERE expires_at < ?", (now_iso(),))
        conn.execute("INSERT INTO sessions (token_hash, user_id, csrf_token, created_at, expires_at) VALUES (?, ?, ?, ?, ?)",
                     (_token_hash(token), user_id, csrf, now_iso(), to_iso(utcnow() + timedelta(days=SESSION_DAYS))))
    return token, csrf


def session_user(conn: sqlite3.Connection, token: str | None) -> tuple[dict, str] | None:
    if not token:
        return None
    row = one(conn, "SELECT s.csrf_token, s.expires_at, u.* FROM sessions s JOIN users u ON u.id = s.user_id"
                    " WHERE s.token_hash = ?", (_token_hash(token),))
    if row is None:
        return None
    expires = parse_iso(row.pop("expires_at"))
    if expires is None or expires < utcnow() or row["disabled"]:
        end_session(conn, token)
        return None
    csrf = row.pop("csrf_token")
    return row, csrf


def end_session(conn: sqlite3.Connection, token: str | None) -> None:
    if token:
        with tx(conn):
            conn.execute("DELETE FROM sessions WHERE token_hash = ?", (_token_hash(token),))


def change_password(conn: sqlite3.Connection, *, user: dict, old_password: str, new_password: str) -> None:
    fresh = get_user(conn, user["id"])
    if fresh is None or not verify_password(old_password or "", fresh["password_hash"]):
        raise PermissionError("the current password is not correct")
    _check_password(new_password)
    with tx(conn):
        conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(new_password), user["id"]))
        audit.record(conn, stage="auth", action="password_changed", user=user, target_type="user", target_id=user["id"])


def admin_update_user(conn: sqlite3.Connection, *, actor: dict, user_id: int, role: str | None = None,
                      disabled: bool | None = None, password: str | None = None,
                      display_name: str | None = None) -> dict:
    if actor["role"] != "admin":
        raise PermissionError("only an admin can change other users")
    target = get_user(conn, user_id)
    if target is None:
        raise LookupError("user not found")
    changes: dict = {}
    if role is not None and role != target["role"]:
        if role not in ROLES:
            raise ValueError("role must be admin or editor")
        changes["role"] = role
    if disabled is not None and int(bool(disabled)) != target["disabled"]:
        changes["disabled"] = int(bool(disabled))
    if display_name is not None and display_name.strip() and display_name.strip() != target["display_name"]:
        changes["display_name"] = display_name.strip()[:80]
    losing_admin = target["role"] == "admin" and (changes.get("role") == "editor" or changes.get("disabled") == 1)
    if losing_admin and scalar(conn, "SELECT COUNT(*) FROM users WHERE role = 'admin' AND disabled = 0") <= 1:
        raise ValueError("Othello needs at least one active admin")
    with tx(conn):
        if changes:
            sets = ", ".join(f"{k} = ?" for k in changes)
            conn.execute(f"UPDATE users SET {sets} WHERE id = ?", (*changes.values(), user_id))
        if password:
            _check_password(password)
            conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(password), user_id))
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        if changes.get("disabled"):
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user_id,))
        if changes or password:
            audit.record(conn, stage="admin", action="user_updated", user=actor, target_type="user", target_id=user_id,
                         details={**{k: {"old": target[k], "new": v} for k, v in changes.items()},
                                  "password_reset": bool(password)})
    return public(get_user(conn, user_id))  # type: ignore[return-value]
