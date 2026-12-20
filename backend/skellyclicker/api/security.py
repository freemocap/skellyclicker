"""Loopback request checks, in place of an auth token.

The API runs headless and needs no token. What it must stop is a web page in the user's
browser driving it: a cross-site page sends an ``Origin`` header, and a DNS-rebinding page
sends a foreign ``Host``. So requests are refused unless

- ``Host`` is a loopback name (or a host the server was started with), and
- ``Origin``, when present, is a loopback origin (any port, so the Vite dev server works).

Scripts, notebooks and curl send no ``Origin`` and pass.
"""

from __future__ import annotations

import json
from urllib.parse import urlsplit

from starlette.types import ASGIApp, Receive, Scope, Send

LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "testserver"})


def _host_only(value: str) -> str:
    value = value.strip().lower()
    if value.startswith("["):  # [::1]:8000
        return value[1 : value.find("]")]
    return value.rsplit(":", 1)[0] if value.count(":") == 1 else value


class LoopbackGuard:
    def __init__(self, app: ASGIApp, extra_hosts: frozenset[str] = frozenset()) -> None:
        self.app = app
        self.hosts = LOOPBACK_HOSTS | {h.lower() for h in extra_hosts}

    def allowed(self, headers: dict[str, str]) -> str | None:
        """None if allowed, else the reason."""
        host = headers.get("host")
        if host is not None and _host_only(host) not in self.hosts:
            return f"host {host!r} is not allowed"
        origin = headers.get("origin")
        if origin is not None and origin != "null":
            origin_host = urlsplit(origin).hostname or ""
            if origin_host.lower() not in self.hosts:
                return f"origin {origin!r} is not allowed"
        elif origin == "null":
            return "opaque origin is not allowed"
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] not in ("http", "websocket"):
            await self.app(scope, receive, send)
            return
        headers = {k.decode("latin-1").lower(): v.decode("latin-1") for k, v in scope["headers"]}
        reason = self.allowed(headers)
        if reason is None:
            await self.app(scope, receive, send)
            return
        if scope["type"] == "websocket":
            await send({"type": "websocket.close", "code": 1008})
            return
        body = json.dumps(
            {"error": {"code": "forbidden_origin", "message": reason, "details": {}}}
        ).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 403,
                "headers": [(b"content-type", b"application/json")],
            }
        )
        await send({"type": "http.response.body", "body": body})
