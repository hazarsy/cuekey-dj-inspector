"""Keep other web pages away from the local server.

The server has no login, so it must only answer CueKey's own page. A web site the
user visits can otherwise send requests to 127.0.0.1, or point its own domain at
it (DNS rebinding) and read the answers.
"""

from __future__ import annotations

import ipaddress
from collections.abc import Iterable
from urllib.parse import urlsplit

_SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}


def _host_allowed(host: str, extra: set[str]) -> bool:
    try:
        name = urlsplit(f"//{host}").hostname or ""
    except ValueError:
        return False
    if name == "localhost" or name in extra:
        return True
    try:
        # A domain can be re-pointed at this computer, a literal address cannot.
        ipaddress.ip_address(name)
    except ValueError:
        return False
    return True


class LocalOnly:
    """ASGI middleware (not BaseHTTPMiddleware, which would disturb the event streams)."""

    def __init__(self, app, extra_hosts: Iterable[str] = ()) -> None:
        self.app = app
        self.extra = {host.lower() for host in extra_hosts}

    async def __call__(self, scope, receive, send) -> None:
        if scope["type"] == "http" and not self._allowed(scope):
            body = b'{"detail":"Bu istek CueKey penceresinden gelmiyor."}'
            headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
            await send({"type": "http.response.start", "status": 403, "headers": headers})
            await send({"type": "http.response.body", "body": body})
            return
        await self.app(scope, receive, send)

    def _allowed(self, scope) -> bool:
        headers = {key.decode("latin-1").lower(): value.decode("latin-1") for key, value in scope["headers"]}
        host = headers.get("host", "")
        if not _host_allowed(host, self.extra):
            return False
        if scope["path"].startswith("/api/") and headers.get("sec-fetch-site") in ("cross-site", "same-site"):
            return False
        origin = headers.get("origin")
        if scope["method"] not in _SAFE_METHODS and origin is not None:
            return urlsplit(origin).netloc.lower() == host.lower()
        return True
