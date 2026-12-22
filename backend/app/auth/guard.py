"""The sign-in guard: every API route needs a session; state-changing requests also need the CSRF token.

Open without a session: ``POST /api/auth/login``, ``POST /api/auth/logout`` and ``GET /api/health``, plus the static
frontend (which shows the sign-in page until ``/api/auth/me`` answers). The FastAPI docs are guarded too.
"""
from __future__ import annotations

from fastapi import Request
from fastapi.responses import JSONResponse, Response

from . import config, sessions

SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}
OPEN = {("POST", "/api/auth/login"), ("POST", "/api/auth/logout"), ("GET", "/api/health"), ("HEAD", "/api/health")}


def is_guarded(path: str) -> bool:
    return path == "/api" or path.startswith("/api/") or path in {"/docs", "/redoc", "/openapi.json"} \
        or path.startswith("/docs/")


def client_address(request: Request) -> str:
    """The caller's address. Behind cloudflared every request comes from loopback; its header names the client."""
    peer = request.client.host if request.client else ""
    if peer in {"127.0.0.1", "::1", "localhost", "testclient"}:
        forwarded = request.headers.get("cf-connecting-ip") or ""
        if forwarded and len(forwarded) <= 64:
            return forwarded.strip()
    return peer or "unknown"


def check(request: Request) -> Response | None:
    """None when the request may proceed (``request.state.user`` / ``.session`` set), else the refusal."""
    request.state.user = None
    request.state.session = None
    path = request.url.path
    if not is_guarded(path) or (request.method, path.rstrip("/") or "/") in OPEN:
        return None
    session = sessions.resolve(request.cookies.get(config.COOKIE_NAME))
    if session is None:
        return JSONResponse({"detail": "Sign in to continue.", "code": "AUTH_REQUIRED"}, status_code=401)
    if request.method not in SAFE_METHODS and not sessions.csrf_ok(session, request.headers.get(config.CSRF_HEADER)):
        return JSONResponse({"detail": "The page is out of date. Reload it and try again.", "code": "CSRF_FAILED"},
                            status_code=403)
    request.state.user = session.user
    request.state.session = session
    return None


async def middleware(request: Request, call_next):
    refused = check(request)
    if refused is not None:
        return refused
    response = await call_next(request)
    if is_guarded(request.url.path):
        response.headers.setdefault("Cache-Control", "no-store")
    return response


def current_username(request: Request) -> str | None:
    user = getattr(request.state, "user", None)
    return user.username if user is not None else None
