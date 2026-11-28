"""The web application: serves the interface (an HTML page) and the JSON API behind it.

Answer M1: Othello listens on this computer only (127.0.0.1). Requests must
carry an expected host name (this blocks "DNS rebinding" attacks from web
pages), every changing request carries a security token tied to the session,
and the page may load nothing from outside this computer.
"""

from __future__ import annotations

import logging
import sqlite3
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Callable

from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .. import __version__
from .. import engine
from ..config import Config
from ..db import Database, migrate
from ..jobs import Worker
from ..models import ModelBlocked, ModelError, ModelRefusal, keys, transcribe
from ..settings import ensure_presets
from .api import NotSignedIn, router

STATIC = Path(__file__).parent / "static"
CSP = ("default-src 'self'; img-src 'self' data:; style-src 'self'; script-src 'self'; connect-src 'self'; "
       "frame-ancestors 'none'; base-uri 'none'; form-action 'self'")
log = logging.getLogger("othello.web")


def _error(status: int, message: str) -> JSONResponse:
    return JSONResponse({"detail": message}, status_code=status)


def create_app(config: Config, *, start_worker: bool = True, factory: Callable | None = None,
               desktop: bool = False) -> FastAPI:
    config.data_dir.mkdir(parents=True, exist_ok=True)
    database = Database(config.db_path)
    with database.session() as conn:
        migrate(conn)
        ensure_presets(conn)
    keys.configure(config.data_dir)
    transcribe.configure(config.data_dir)
    engine.configure(config.data_dir, database=database)
    (config.data_dir / "inbox").mkdir(parents=True, exist_ok=True)
    worker = Worker(database, config.backup_dir, factory=factory) if start_worker else None

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        left = engine.manager().clean_leftovers()
        if left:
            log.info("stopped %s engine process(es) left by an earlier run", left)
        if worker:
            worker.start()
        yield
        if worker:
            worker.stop()
            worker.join(timeout=10)
        engine.manager().stop_all()

    app = FastAPI(title="Othello", version=__version__, lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url=None)
    app.state.database = database
    app.state.config = config
    app.state.factory = factory
    app.state.desktop = desktop
    app.state.window = None  # the desktop window, once it is open
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=sorted(config.allowed_hosts))

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        response = await call_next(request)
        response.headers.setdefault("Content-Security-Policy", CSP)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(LookupError)
    async def not_found(request: Request, exc: LookupError):
        if isinstance(exc, (KeyError, IndexError)):  # programming errors, not "not found"
            log.exception("unexpected error", exc_info=exc)
            return _error(500, "Something went wrong inside Othello. The details are in the log.")
        return _error(404, str(exc) or "Not found.")

    @app.exception_handler(NotSignedIn)
    async def not_signed_in(request: Request, exc: NotSignedIn):
        return _error(401, str(exc))

    @app.exception_handler(PermissionError)
    async def forbidden(request: Request, exc: PermissionError):
        return _error(403, str(exc) or "You are not allowed to do that.")

    @app.exception_handler(ValueError)
    async def bad_request(request: Request, exc: ValueError):
        return _error(400, str(exc) or "That request was not valid.")

    @app.exception_handler(ModelError)
    async def model_error(request: Request, exc: ModelError):
        status = 409 if isinstance(exc, ModelBlocked) else 422 if isinstance(exc, ModelRefusal) else 502
        return _error(status, str(exc))

    @app.exception_handler(sqlite3.IntegrityError)
    async def conflict(request: Request, exc: sqlite3.IntegrityError):
        return _error(409, "That conflicts with data already in Othello.")

    app.include_router(router, prefix="/api")
    app.mount("/static", StaticFiles(directory=STATIC), name="static")

    @app.get("/", include_in_schema=False)
    def index() -> FileResponse:
        return FileResponse(STATIC / "index.html", headers={"Cache-Control": "no-cache"})

    return app
