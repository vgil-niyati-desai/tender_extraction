"""The users store and the admin bootstrap.

``<data>/auth/users.json`` (mode 600)::

    {"version": 1, "users": {"<username lowercased>": {"username", "role", "password_hash", "disabled",
                                                        "created_at", "updated_at"}}}

Only an admin account exists for now; ``role`` is kept so viewers / evaluators can be added later. The admin is
bootstrapped from ``admin-login.env`` (``APP_ADMIN_USER``, ``APP_ADMIN_PASSWORD``): created when missing, and its
hash replaced when the file's password changes (the file stays the source of truth for the admin password).
"""
from __future__ import annotations

import json
import logging
import os
import re
import stat
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..storage import utc_now
from . import config
from .passwords import hash_password, verify_password

logger = logging.getLogger(__name__)
ROLES = ("admin",)  # later: "evaluator", "viewer"
USERNAME = re.compile(r"^[A-Za-z0-9._@-]{1,64}$")
_LOCK = threading.Lock()


@dataclass(frozen=True)
class User:
    username: str
    role: str

    def public(self) -> dict[str, str]:
        return {"username": self.username, "role": self.role}


def _path() -> Path:
    return config.auth_dir() / "users.json"


def write_private_json(path: Path, value: Any) -> None:
    """Atomic write, readable by the owner only."""
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    temp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        json.dump(value, handle, ensure_ascii=False, indent=2)
    os.replace(temp, path)


def _load() -> dict[str, Any]:
    try:
        data = json.loads(_path().read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {"version": 1, "users": {}}
    if not isinstance(data, dict) or not isinstance(data.get("users"), dict):
        raise ValueError("The users store is not valid.")
    return data


def get(username: str) -> dict[str, Any] | None:
    record = _load()["users"].get((username or "").strip().casefold())
    return record if isinstance(record, dict) else None


def authenticate(username: str, password: str) -> User | None:
    """The user when the password matches (always does the scrypt work, so timing says nothing)."""
    from .passwords import dummy_verify  # noqa: PLC0415

    record = get(username)
    if record is None or record.get("disabled"):
        dummy_verify(password)
        return None
    if not verify_password(password, str(record.get("password_hash", ""))):
        return None
    return User(record["username"], record.get("role", "admin"))


def lookup(username: str) -> User | None:
    record = get(username)
    if record is None or record.get("disabled"):
        return None
    return User(record["username"], record.get("role", "admin"))


def upsert(username: str, password: str, role: str = "admin") -> None:
    if not USERNAME.match(username or ""):
        raise ValueError("A username has 1-64 letters, digits or . _ @ -")
    if role not in ROLES:
        raise ValueError(f"Unknown role {role!r}.")
    with _LOCK:
        data = _load()
        key = username.casefold()
        now = utc_now()
        existing = data["users"].get(key) or {}
        data["users"][key] = {"username": username, "role": role, "password_hash": hash_password(password),
                              "disabled": False, "created_at": existing.get("created_at", now), "updated_at": now}
        write_private_json(_path(), data)


def read_admin_file(path: Path | None = None) -> tuple[str, str] | None:
    """(user, password) from ``admin-login.env``, or None when it is missing or unusable. Never logs the values."""
    path = path or config.admin_file()
    try:
        info = path.stat()
        text = path.read_text(encoding="utf-8")
    except OSError:
        return None
    if os.name == "posix" and info.st_mode & (stat.S_IRWXG | stat.S_IRWXO):
        logger.warning("Admin login file %s is readable by others; refusing it (chmod 600).", path)
        return None
    values: dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip().removeprefix("export ").strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "'\"":
            value = value[1:-1]
        values[key] = value
    user, password = values.get("APP_ADMIN_USER", ""), values.get("APP_ADMIN_PASSWORD", "")
    if not user or not password or not USERNAME.match(user):
        logger.warning("Admin login file %s has no usable APP_ADMIN_USER / APP_ADMIN_PASSWORD.", path)
        return None
    return user, password


def bootstrap_admin() -> str:
    """Create the admin from the env file, or refresh its hash when the file's password changed. Returns what
    happened (for the log; never the password)."""
    found = read_admin_file()
    if found is None:
        return "no admin login file" if not _load()["users"] else "kept existing users"
    user, password = found
    record = get(user)
    if record is not None and record.get("role") == "admin" and not record.get("disabled") \
            and verify_password(password, str(record.get("password_hash", ""))):
        return "admin unchanged"
    upsert(user, password, "admin")
    return "admin created" if record is None else "admin password updated"
