"""The rules each stage's helper runs under: its own folder, its own short list of addresses, and hand-over files.

A stage's helper is a separate program started by the host (v2/host.py). It may write only inside its own
folder, and may open connections only to the hosts on its list (Clavis, the host's model gateway, and for
Stage 1 the news feeds it was given). Results reach the next stage only as a hand-over file that the host
copies, read-only, into that stage's inbox.

These rules are enforced inside the helper (every file path and every web request goes through here, and
Python's own socket calls are checked too). They are not an operating-system sandbox: see README "Limits".
"""

from __future__ import annotations

import json
import os
import socket
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


class SandboxError(PermissionError):
    pass


def _is_loopback(host: str | None) -> bool:
    import ipaddress
    try:
        return ipaddress.ip_address(host or "").is_loopback
    except ValueError:
        return False


class Sandbox:
    def __init__(self, folder: str | Path, allow: list[str] | None = None, stage: str = "stage"):
        self.folder = Path(folder).resolve()
        self.folder.mkdir(parents=True, exist_ok=True)
        for sub in ("inbox", "outbox", "data"):
            (self.folder / sub).mkdir(exist_ok=True)
        self.stage = stage
        self.allow: set[str] = set()
        for entry in allow or []:
            self.allow_host(entry)

    # -------------------------------------------------- files

    def path(self, *parts: str) -> Path:
        p = (self.folder.joinpath(*parts)).resolve()
        if p != self.folder and self.folder not in p.parents:
            raise SandboxError(f"{self.stage} may only use its own folder")
        return p

    def write_json(self, rel: str, data) -> Path:
        target = self.path(rel)
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(target.parent), prefix=".tmp-")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)
        os.replace(tmp, target)
        return target

    def read_json(self, rel: str, default=None):
        try:
            return json.loads(self.path(rel).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return default

    # -------------------------------------------------- the network

    def allow_host(self, entry: str) -> None:
        entry = (entry or "").strip().lower()
        if "://" in entry:
            u = urllib.parse.urlsplit(entry)
            entry = u.hostname + (f":{u.port}" if u.port else "") if u.hostname else ""
        if entry:
            self.allow.add(entry)

    def allowed(self, url: str) -> bool:
        u = urllib.parse.urlsplit(url)
        if u.scheme not in ("http", "https") or not u.hostname:
            return False
        host = u.hostname.lower()
        port = u.port or (443 if u.scheme == "https" else 80)
        return host in self.allow or f"{host}:{port}" in self.allow

    def check(self, url: str) -> None:
        if not self.allowed(url):
            host = urllib.parse.urlsplit(url).hostname
            raise SandboxError(f"{self.stage} is not allowed to contact {host}")

    def fetch(self, url: str, *, data: bytes | None = None, headers: dict | None = None, method: str | None = None,
              timeout: float = 30.0, limit: int = 20_000_000) -> tuple[int, dict, bytes]:
        """The one way a stage reaches the network: only addresses on its list."""
        return self.fetch_from(url, data=data, headers=headers, method=method, timeout=timeout, limit=limit)[:3]

    def fetch_lines(self, url: str, *, data: bytes | None = None, headers: dict | None = None, timeout: float = 30.0):
        """One line at a time as this computer's own servers send them (the model gateway's reply while it is written).
        Gives (status, line). Only for an address on this computer, so nothing is forwarded anywhere."""
        self.check(url)
        u = urllib.parse.urlsplit(url)
        if not (u.hostname == "localhost" or _is_loopback(u.hostname)):
            raise SandboxError("only this computer's own servers are read line by line")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(url, data=data, headers=headers or {}, method="POST" if data is not None else "GET")
        try:
            with opener.open(req, timeout=timeout) as r:
                for line in r:
                    yield r.status, line
        except urllib.error.HTTPError as e:
            yield e.code, e.read(1_000_000)

    def fetch_from(self, url: str, *, data: bytes | None = None, headers: dict | None = None, method: str | None = None,
                   timeout: float = 30.0, limit: int = 20_000_000, on_redirect=None) -> tuple[int, dict, bytes, str]:
        """fetch, and the address that answered in the end. Every address a site forwards to must be on the list too;
        `on_redirect(address)` may add it first, or refuse."""
        self.check(url)
        sandbox = self

        class Redirects(urllib.request.HTTPRedirectHandler):
            def redirect_request(self, req, fp, code, msg, hdrs, newurl):
                if on_redirect:
                    on_redirect(newurl)
                sandbox.check(newurl)
                return super().redirect_request(req, fp, code, msg, hdrs, newurl)
        u = urllib.parse.urlsplit(url)
        local = u.hostname == "localhost" or _is_loopback(u.hostname)
        handlers = [Redirects()] + ([urllib.request.ProxyHandler({})] if local else [])   # this computer is reached directly
        opener = urllib.request.build_opener(*handlers)
        req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
        try:
            with opener.open(req, timeout=timeout) as r:
                return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read(limit), r.geturl()
        except urllib.error.HTTPError as e:
            return e.code, {k.lower(): v for k, v in e.headers.items()}, e.read(limit), e.geturl() or url

    def guard_sockets(self) -> None:
        """Make plain socket connections obey the list too (a library that bypasses fetch is still held to it)."""
        allow = self.allow
        proxies = {urllib.parse.urlsplit(v).hostname for k, v in os.environ.items()
                   if k.lower() in ("https_proxy", "http_proxy") and v}
        original = socket.create_connection
        stage = self.stage

        def create_connection(address, *args, **kwargs):
            host, port = address[0], address[1]
            ok = (str(host).lower() in allow or f"{str(host).lower()}:{port}" in allow
                  or host in proxies)   # the computer's own web proxy, which still sees only allowed addresses
            if not ok:
                raise SandboxError(f"{stage} is not allowed to contact {host}")
            return original(address, *args, **kwargs)

        socket.create_connection = create_connection


def handover_doc(stage: str, kind: str, payload: dict) -> dict:
    return {"stage": stage, "kind": kind, "version": 1, "made_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            **payload}
