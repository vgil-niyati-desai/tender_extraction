"""Server-side sessions, CSRF tokens and the login lockout.

The browser holds a random 256-bit token in an HttpOnly cookie; the server stores only its SHA-256, so the
sessions file can't be replayed. Each session has its own CSRF token, sent back by the client in ``X-CSRF-Token``
on every state-changing request. Sessions slide (idle limit) within an absolute limit, and survive a restart.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import secrets
import threading
import time
from dataclasses import dataclass
from typing import Any

from . import config
from .users import User, lookup, write_private_json

_LOCK = threading.Lock()
_FLUSH_EVERY = 300  # seconds between writes caused only by activity
_cache: dict[str, Any] = {"path": None, "sessions": None, "flushed": 0.0}


@dataclass(frozen=True)
class Session:
    user: User
    csrf: str
    expires_at: float


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _sessions() -> dict[str, dict[str, Any]]:
    path = config.auth_dir() / "sessions.json"
    if _cache["path"] != path or _cache["sessions"] is None:
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            data = {}
        _cache.update(path=path, sessions=data if isinstance(data, dict) else {}, flushed=time.time())
    return _cache["sessions"]


def _flush() -> None:
    now = time.time()
    store = _sessions()
    for key in [k for k, v in store.items() if v.get("expires_at", 0) <= now]:
        del store[key]
    write_private_json(_cache["path"], store)
    _cache["flushed"] = now


def _expiry(record: dict[str, Any], now: float) -> float:
    return min(now + config.session_idle_hours() * 3600, record["created_at"] + config.session_max_days() * 86400)


def create(user: User) -> tuple[str, Session]:
    token = secrets.token_urlsafe(32)
    now = time.time()
    record = {"username": user.username, "csrf": secrets.token_urlsafe(32), "created_at": now, "last_seen": now}
    record["expires_at"] = _expiry(record, now)
    with _LOCK:
        _sessions()[_digest(token)] = record
        _flush()
    return token, Session(user, record["csrf"], record["expires_at"])


def resolve(token: str | None) -> Session | None:
    """The live session for a cookie value (sliding its expiry), or None."""
    if not token or len(token) > 200:
        return None
    key = _digest(token)
    now = time.time()
    with _LOCK:
        store = _sessions()
        record = store.get(key)
        if record is None:
            return None
        user = lookup(record.get("username", ""))
        if record.get("expires_at", 0) <= now or user is None:
            del store[key]
            _flush()
            return None
        record["last_seen"] = now
        record["expires_at"] = _expiry(record, now)
        if now - _cache["flushed"] > _FLUSH_EVERY:
            _flush()
        return Session(user, record["csrf"], record["expires_at"])


def destroy(token: str | None) -> None:
    if not token:
        return
    with _LOCK:
        if _sessions().pop(_digest(token), None) is not None:
            _flush()


def csrf_ok(session: Session, sent: str | None) -> bool:
    return bool(sent) and hmac.compare_digest(session.csrf.encode(), str(sent).encode())


def reset_cache() -> None:
    """Forget the in-memory copy (tests)."""
    _cache.update(path=None, sessions=None, flushed=0.0)
    _failures.clear()


# ---- login lockout ------------------------------------------------------------------------------------------------
# Failed sign-ins are counted per username and per client address within a window. At the limit, sign-in for that
# username (or from that address, at 4x the limit) is refused until the window passes, even with the right password.

_failures: dict[str, list[float]] = {}


def _recent(key: str, now: float) -> list[float]:
    window = config.lockout_minutes() * 60
    hits = [t for t in _failures.get(key, []) if now - t < window]
    if hits:
        _failures[key] = hits
    else:
        _failures.pop(key, None)
    return hits


def locked_for(username: str, address: str) -> int:
    """Seconds until sign-in is allowed again for this username / address (0 = allowed)."""
    now = time.time()
    window = config.lockout_minutes() * 60
    limit = config.max_failures()
    wait = 0.0
    with _LOCK:
        for key, cap in ((f"u:{username.casefold()}", limit), (f"a:{address}", limit * 4)):
            hits = _recent(key, now)
            if len(hits) >= cap:
                wait = max(wait, hits[-cap] + window - now)
    return int(wait) + (1 if wait > 0 else 0)


def record_failure(username: str, address: str) -> None:
    now = time.time()
    with _LOCK:
        for key in (f"u:{username.casefold()}", f"a:{address}"):
            _failures.setdefault(key, []).append(now)


def clear_failures(username: str) -> None:
    with _LOCK:
        _failures.pop(f"u:{username.casefold()}", None)
