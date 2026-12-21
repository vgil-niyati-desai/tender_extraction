"""Sign-in endpoints and the open health check."""
from __future__ import annotations

import logging

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from . import config, sessions, users
from .guard import client_address

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api")


class Login(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=1, max_length=256)


def _me(session: sessions.Session) -> dict:
    return {**session.user.public(), "csrf_token": session.csrf, "expires_at": int(session.expires_at)}


@router.get("/health")
async def health() -> dict:
    return {"ok": True}


@router.post("/auth/login")
async def login(body: Login, request: Request) -> JSONResponse:
    username = body.username.strip()
    address = client_address(request)
    wait = sessions.locked_for(username, address)
    if wait:
        logger.warning("Sign-in refused (locked) for %r from %s", username[:64], address)
        raise HTTPException(429, f"Too many failed sign-ins. Try again in {max(1, round(wait / 60))} min.",
                            headers={"Retry-After": str(wait)})
    user = users.authenticate(username, body.password)
    if user is None:
        sessions.record_failure(username, address)
        logger.warning("Failed sign-in for %r from %s", username[:64], address)
        raise HTTPException(401, "The username or password is not right.")
    sessions.clear_failures(username)
    old = request.cookies.get(config.COOKIE_NAME)
    if old:
        sessions.destroy(old)
    token, session = sessions.create(user)
    logger.info("Signed in: %s from %s", user.username, address)
    response = JSONResponse(_me(session))
    # The cookie lives as long as the session can; the server ends it earlier when idle (sliding expiry).
    response.set_cookie(config.COOKIE_NAME, token, max_age=config.session_max_days() * 86400,
                        httponly=True, secure=config.cookie_secure(), samesite="lax", path="/")
    return response


@router.post("/auth/logout")
async def logout(request: Request) -> JSONResponse:
    token = request.cookies.get(config.COOKIE_NAME)
    session = sessions.resolve(token)
    if session is not None and not sessions.csrf_ok(session, request.headers.get(config.CSRF_HEADER)):
        raise HTTPException(403, "The page is out of date. Reload it and try again.")
    sessions.destroy(token)
    response = JSONResponse({"ok": True})
    response.delete_cookie(config.COOKIE_NAME, path="/", httponly=True, secure=config.cookie_secure(), samesite="lax")
    return response


@router.get("/auth/me")
async def me(request: Request) -> dict:
    session = request.state.session  # set by the guard: this route needs a session
    return _me(session)
