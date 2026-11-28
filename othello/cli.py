"""Command line: start Othello, and a few admin tasks.

    othello serve                 start Othello and open it in the browser
    othello create-user NAME      add a user (asks for the password)
    othello reset-password NAME   set a new password for a user
    othello backup                make a backup now
    othello restore FILE          replace the database with a backup (stop Othello first)
    othello verify-audit          check that the audit record has not been tampered with
"""

from __future__ import annotations

import argparse
import dataclasses
import getpass
import sys
import threading
import webbrowser
from pathlib import Path

from .config import load_config


def _database(config):
    from .db import Database, migrate
    from .settings import ensure_presets

    database = Database(config.db_path)
    with database.session() as conn:
        migrate(conn)
        ensure_presets(conn)
    return database


def _ask_password() -> str:
    first = getpass.getpass("Password (at least 8 characters): ")
    if first != getpass.getpass("Repeat the password: "):
        sys.exit("The passwords did not match.")
    return first


def cmd_serve(args) -> None:
    import uvicorn

    from .web.app import create_app

    config = load_config(args.data_dir)
    if args.port:
        config = dataclasses.replace(config, port=args.port)
    app = create_app(config)
    url = f"http://{'127.0.0.1' if config.host in ('0.0.0.0', '::') else config.host}:{config.port}/"
    print(f"Othello is starting at {url}")
    print(f"Data folder: {config.data_dir}")
    print("Press Ctrl+C to stop.")
    if not args.no_browser:
        threading.Timer(1.5, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host=config.host, port=config.port, log_level="warning")


def cmd_create_user(args) -> None:
    from .users import create_user

    database = _database(load_config(args.data_dir))
    with database.session() as conn:
        user = create_user(conn, username=args.username, display_name=args.display_name or args.username,
                           password=_ask_password(), role=args.role)
    print(f"Created {user['role']} '{user['username']}'.")


def cmd_reset_password(args) -> None:
    from .db import one, tx
    from .users import hash_password, MIN_PASSWORD_LENGTH
    from . import audit

    database = _database(load_config(args.data_dir))
    password = _ask_password()
    if len(password) < MIN_PASSWORD_LENGTH:
        sys.exit(f"Passwords need at least {MIN_PASSWORD_LENGTH} characters.")
    with database.session() as conn:
        user = one(conn, "SELECT id FROM users WHERE username = ?", (args.username,))
        if user is None:
            sys.exit("No such user.")
        with tx(conn):
            conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (hash_password(password), user["id"]))
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (user["id"],))
            audit.record(conn, stage="admin", action="password_reset_from_command_line", target_type="user",
                         target_id=user["id"])
    print("Password changed.")


def cmd_backup(args) -> None:
    from .backup import backup_now

    config = load_config(args.data_dir)
    database = _database(config)
    with database.session() as conn:
        row = backup_now(conn, config.backup_dir, trigger="manual", user=None)
    print(f"Backup written: {config.backup_dir / row['file_name']}")


def cmd_restore(args) -> None:
    from .backup import restore

    config = load_config(args.data_dir)
    answer = input(f"Replace {config.db_path} with {args.file}? Othello must be stopped. Type yes: ")
    if answer.strip().lower() != "yes":
        sys.exit("Nothing changed.")
    kept = restore(config.db_path, Path(args.file))
    print(f"Restored. The previous database was kept as {kept}")


def cmd_verify_audit(args) -> None:
    from .audit import verify_chain

    database = _database(load_config(args.data_dir))
    with database.session() as conn:
        result = verify_chain(conn)
    if result["ok"]:
        print(f"The audit record is intact ({result['checked']} entries checked).")
    else:
        sys.exit(f"The audit record does not match from entry {result['first_bad_id']} onward.")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="othello", description="Othello story workbench")
    parser.add_argument("--data-dir", help="data folder (default: ~/OthelloData or OTHELLO_DATA_DIR)")
    sub = parser.add_subparsers(dest="command")
    serve = sub.add_parser("serve", help="start Othello")
    serve.add_argument("--port", type=int, help="port to listen on (default 8765)")
    serve.add_argument("--no-browser", action="store_true", help="do not open the browser")
    serve.set_defaults(func=cmd_serve)
    create = sub.add_parser("create-user", help="add a user")
    create.add_argument("username")
    create.add_argument("--display-name")
    create.add_argument("--role", choices=("admin", "editor"), default="editor")
    create.set_defaults(func=cmd_create_user)
    reset = sub.add_parser("reset-password", help="set a new password")
    reset.add_argument("username")
    reset.set_defaults(func=cmd_reset_password)
    sub.add_parser("backup", help="make a backup now").set_defaults(func=cmd_backup)
    restore_cmd = sub.add_parser("restore", help="replace the database with a backup")
    restore_cmd.add_argument("file")
    restore_cmd.set_defaults(func=cmd_restore)
    sub.add_parser("verify-audit", help="check the audit record").set_defaults(func=cmd_verify_audit)
    raw = list(sys.argv[1:] if argv is None else argv)
    args = parser.parse_args(raw)
    if not getattr(args, "func", None):
        args = parser.parse_args([*raw, "serve"])
    args.func(args)


if __name__ == "__main__":
    main()
