"""Offline mode and the network guard (answer C4, and "local app, internet optional").

Othello never contacts the internet on its own. Outbound requests happen only
when a user fetches sources (now or on a schedule) or chooses a frontier model
API. All of them go through `make_client()`. When offline mode is on, a request
to any host outside this computer or the local network is refused before a
connection is opened. Local model servers (Ollama, llama.cpp, LM Studio) stay
reachable because they run on this computer or the local network.
"""

from __future__ import annotations

import ipaddress
from urllib.parse import urlsplit

import httpx

from . import __version__

USER_AGENT = f"Othello/{__version__} (local news research workbench)"
LOCAL_SUFFIXES = (".localhost", ".local", ".lan", ".home.arpa", ".internal")


class OfflineModeError(RuntimeError):
    """Raised when a request would leave the local network while offline mode is on."""


def is_local_host(host: str | None) -> bool:
    name = (host or "").strip().lower().strip("[]").rstrip(".")
    if not name:
        return False
    if name == "localhost" or name.endswith(LOCAL_SUFFIXES):
        return True
    try:
        ip = ipaddress.ip_address(name)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private or ip.is_link_local


def is_local_url(url: str | None) -> bool:
    try:
        return is_local_host(urlsplit(url or "").hostname)
    except ValueError:
        return False


def make_client(*, offline: bool, timeout: float = 30.0,
                transport: httpx.BaseTransport | None = None) -> httpx.Client:
    """An HTTP client that enforces offline mode on every request, redirects included."""

    def guard(request: httpx.Request) -> None:
        if offline and not is_local_host(request.url.host):
            raise OfflineModeError(
                f"Offline mode is on, so Othello did not contact {request.url.host}. "
                "Turn offline mode off in Settings to use the internet."
            )

    return httpx.Client(
        timeout=timeout,
        headers={"User-Agent": USER_AGENT},
        event_hooks={"request": [guard]},
        transport=transport,
        follow_redirects=True,
    )
