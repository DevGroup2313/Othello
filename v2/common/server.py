"""A small web server for the host and each stage helper: static pages plus a JSON API.

Each server answers only on 127.0.0.1, only to its own host name and origin, and only API requests that
carry its token (written into the page it serves, which other sites cannot read).
"""

from __future__ import annotations

import json
import mimetypes
import secrets
import threading
import traceback
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Callable

from .clients import ServiceError

COMMON_PAGE = Path(__file__).resolve().parent / "page"
CSP = ("default-src 'self'; img-src 'self' data: https:; style-src 'self'; script-src 'self'; connect-src 'self'; "
       "frame-src http://127.0.0.1:*; frame-ancestors http://127.0.0.1:*; base-uri 'none'; form-action 'self'")


class ApiError(Exception):
    def __init__(self, status: int, message: str):
        super().__init__(message)
        self.status = status


class Stream:
    """A route may return this instead of a dict: work(emit) runs while the reply is open, and each emit({...}) is sent
    at once as one line of JSON. The last line is {"done": what work returned} or {"error": ..., "status": ...}. If the
    reader has gone, emit fails, so the work stops as well."""

    def __init__(self, work: Callable):
        self.work = work


class App:
    """Routes: {("GET", "/api/x"): fn(body, query) -> dict}. Static files come from `static`."""

    def __init__(self, static: Path, token: str | None = None, name: str = "othello"):
        self.static = Path(static)
        self.token = token or secrets.token_urlsafe(24)
        self.routes: dict[tuple[str, str], Callable] = {}
        self.open_routes: dict[tuple[str, str], Callable] = {}   # authenticated their own way (e.g. Clavis's Save panel)
        self.folders: dict[str, Path] = {}       # further folders of page files, by the first part of their address
        self.name = name
        self.port = 0
        self.gate: Callable | None = None   # gate(method, path) -> an error message while no one may act (not signed in)

    def route(self, method: str, path: str, open_route: bool = False):
        def deco(fn):
            (self.open_routes if open_route else self.routes)[(method, path)] = fn
            return fn
        return deco

    def serve(self, port: int = 0) -> ThreadingHTTPServer:
        app = self

        class Handler(BaseHTTPRequestHandler):
            server_version = "Othello"

            def log_message(self, *args):
                pass

            def _headers(self, code: int, ctype: str, length: int | None, extra: dict | None = None):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                if length is not None:
                    self.send_header("Content-Length", str(length))
                self.send_header("Content-Security-Policy", CSP)
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Cache-Control", "no-store")
                for k, v in (extra or {}).items():
                    self.send_header(k, v)
                self.end_headers()

            def _json(self, code: int, data) -> None:
                raw = json.dumps(data, ensure_ascii=False, default=str).encode("utf-8")
                self._headers(code, "application/json; charset=utf-8", len(raw))
                self.wfile.write(raw)

            def _stream(self, work: Callable) -> None:
                def emit(data) -> None:
                    self.wfile.write(json.dumps(data, ensure_ascii=False, default=str).encode("utf-8") + b"\n")
                    self.wfile.flush()
                self.close_connection = True      # HTTP/1.0: the end of the reply is the end of the connection
                self._headers(200, "application/x-ndjson; charset=utf-8", None)
                try:
                    emit({"done": work(emit)})
                except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
                    pass                          # whoever asked has gone; the work ended with it
                except Exception as e:
                    known = isinstance(e, (ApiError, ValueError, PermissionError, ServiceError))
                    if not known:
                        traceback.print_exc()
                    try:
                        emit({"error": str(e) if known else f"{type(e).__name__}: {e}",
                              "status": e.status if isinstance(e, ApiError) else 500})
                    except OSError:
                        pass

            def _host_ok(self) -> bool:
                host = (self.headers.get("Host") or "").split(":")[0]
                return host in ("127.0.0.1", "localhost")

            def _origin_ok(self) -> bool:
                origin = self.headers.get("Origin")
                return origin is None or origin in (f"http://127.0.0.1:{app.port}", f"http://localhost:{app.port}")

            def _dispatch(self, method: str):
                if not self._host_ok():
                    return self._json(400, {"error": "wrong host"})
                path, _, query = self.path.partition("?")
                q = dict(p.partition("=")[::2] for p in query.split("&") if p)
                fn = app.open_routes.get((method, path))
                needs_token = fn is None
                fn = fn or app.routes.get((method, path))
                if fn is None:
                    if method == "GET" and not path.startswith("/api/"):
                        return self._static(path)
                    return self._json(404, {"error": "not found"})
                if needs_token and (not self._origin_ok() or not secrets.compare_digest(
                        self.headers.get("X-Token") or "", app.token)):
                    return self._json(403, {"error": "not allowed"})
                refused = app.gate(method, path) if needs_token and app.gate else None
                if refused:
                    return self._json(401, {"error": refused, "sign_in": True})
                try:
                    length = min(int(self.headers.get("Content-Length") or 0), 20_000_000)
                    raw = self.rfile.read(length) if length else b""
                    body = json.loads(raw) if raw and "json" in (self.headers.get("Content-Type") or "json") else {}
                except ValueError:
                    return self._json(400, {"error": "the request is not JSON"})
                try:
                    result = fn(body, q, self.headers) if fn.__code__.co_argcount >= 3 else fn(body, q)
                    if isinstance(result, Stream):
                        return self._stream(result.work)
                    self._json(200, result if result is not None else {"ok": True})
                except ApiError as e:
                    self._json(e.status, {"error": str(e)})
                except (ValueError, PermissionError) as e:
                    self._json(400 if isinstance(e, ValueError) else 403, {"error": str(e)})
                except ServiceError as e:   # Clavis or the model gateway said no, in words meant for a person
                    self._json(502, {"error": str(e)})
                except Exception as e:
                    traceback.print_exc()
                    self._json(500, {"error": f"{type(e).__name__}: {e}"})

            def _static(self, path: str):
                rel = "index.html" if path in ("/", "") else path.lstrip("/")
                root = app.static
                if rel.startswith("common/"):          # the look and the small script every page shares
                    root, rel = COMMON_PAGE, rel[len("common/"):]
                for name, folder in app.folders.items():
                    if rel.startswith(name + "/"):
                        root, rel = folder, rel[len(name) + 1:]
                target = (root / rel).resolve()
                if root.resolve() not in target.parents or not target.is_file():
                    return self._json(404, {"error": "not found"})
                data = target.read_bytes()
                if target.name == "index.html":   # the page learns its own token; other sites cannot read it
                    data = data.replace(b"__TOKEN__", app.token.encode())
                ctype = mimetypes.guess_type(target.name)[0] or "application/octet-stream"
                if ctype.startswith("text/") or ctype in ("application/javascript",):
                    ctype += "; charset=utf-8"
                self._headers(200, ctype, len(data))
                self.wfile.write(data)

            def do_GET(self):
                self._dispatch("GET")

            def do_POST(self):
                self._dispatch("POST")

            def do_DELETE(self):
                self._dispatch("DELETE")

        server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.port = server.server_address[1]
        threading.Thread(target=server.serve_forever, name=f"{self.name}-server", daemon=True).start()
        return server
