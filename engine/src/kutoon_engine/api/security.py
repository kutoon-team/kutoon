"""Request guard: bearer token on every request plus a loopback Host check.

Implemented as pure ASGI middleware (not BaseHTTPMiddleware) so it also covers
unknown routes and does not buffer the SSE streams added in later milestones.
"""

from __future__ import annotations

import hmac
import json

from starlette.types import ASGIApp, Receive, Scope, Send

from kutoon_engine.schemas import ErrorBody, ErrorCode, ErrorResponse

ALLOWED_HOSTS = frozenset({"127.0.0.1", "localhost", "[::1]"})


def _host_without_port(raw: str) -> str:
    if raw.startswith("["):  # IPv6 literal
        return raw.split("]", 1)[0] + "]"
    return raw.rsplit(":", 1)[0] if ":" in raw else raw


def _error_body(code: ErrorCode, message: str) -> bytes:
    payload = ErrorResponse(error=ErrorBody(code=code, message=message))
    return json.dumps(payload.model_dump(by_alias=True, mode="json")).encode()


class TokenAuthMiddleware:
    def __init__(self, app: ASGIApp, token: str) -> None:
        if not token:
            raise ValueError("engine token must not be empty")
        self._app = app
        self._expected = f"Bearer {token}".encode()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return

        headers = dict(scope.get("headers") or [])
        # DNS-rebinding defence: a browser page can make us see a foreign Host header.
        host = _host_without_port(headers.get(b"host", b"").decode("latin-1")).lower()
        if host not in ALLOWED_HOSTS:
            await self._reject(send, 403, ErrorCode.FORBIDDEN_HOST, "Host header must be a loopback address")
            return

        provided = headers.get(b"authorization", b"")
        if not hmac.compare_digest(provided, self._expected):
            await self._reject(send, 401, ErrorCode.UNAUTHORIZED, "Missing or invalid bearer token", bearer=True)
            return

        await self._app(scope, receive, send)

    @staticmethod
    async def _reject(send: Send, status: int, code: ErrorCode, message: str, *, bearer: bool = False) -> None:
        body = _error_body(code, message)
        headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
        if bearer:
            headers.append((b"www-authenticate", b"Bearer"))
        await send({"type": "http.response.start", "status": status, "headers": headers})
        await send({"type": "http.response.body", "body": body})
