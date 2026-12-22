"""Conversations, one JSON file each, per user: ``<data>/chat/<user>/<id>.json``.

A conversation holds what the UI shows (``messages``: user / assistant turns with steps, result cards and import
proposals), the model's own history (``history``, chat-completions format, tool results trimmed), the TDR ids shown to
the user (``seen``: only these can be previewed or imported from this conversation) and the TenderDetail call budget.
"""
from __future__ import annotations

import hashlib
import json
import re
import threading
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

from ..auth import config as app_config
from ..storage import utc_now, write_json_atomic

_LOCK = threading.RLock()


def _user_dir(username: str) -> Path:
    slug = re.sub(r"[^a-z0-9._-]+", "_", username.casefold())[:40]
    digest = hashlib.sha256(username.casefold().encode()).hexdigest()[:8]
    return app_config.data_dir() / "chat" / f"{slug}-{digest}"


def _path(username: str, conv_id: str) -> Path:
    try:
        normal = str(UUID(conv_id))
    except (ValueError, TypeError) as error:
        raise FileNotFoundError("Conversation not found.") from error
    return _user_dir(username) / f"{normal}.json"


def new(username: str) -> dict[str, Any]:
    now = utc_now()
    conv = {"id": str(uuid4()), "owner": username, "title": "New search", "created_at": now, "updated_at": now,
            "messages": [], "history": [], "seen": {}, "last_search": None,
            "budget": {"td_calls": 0, "model_calls": 0}, "running": False}
    save(conv)
    return conv


def load(username: str, conv_id: str) -> dict[str, Any]:
    path = _path(username, conv_id)
    with _LOCK:
        conv = json.loads(path.read_text(encoding="utf-8"))
    if conv.get("owner") != username:
        raise FileNotFoundError("Conversation not found.")
    return conv


def save(conv: dict[str, Any]) -> None:
    conv["updated_at"] = utc_now()
    with _LOCK:
        write_json_atomic(_path(conv["owner"], conv["id"]), conv)


def delete(username: str, conv_id: str) -> None:
    path = _path(username, conv_id)
    with _LOCK:
        path.unlink(missing_ok=True)


def listing(username: str) -> list[dict[str, Any]]:
    directory = _user_dir(username)
    out = []
    if directory.is_dir():
        for p in directory.glob("*.json"):
            try:
                conv = json.loads(p.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            out.append({"id": conv.get("id"), "title": conv.get("title"), "updated_at": conv.get("updated_at"),
                        "running": bool(conv.get("running")), "messages": len(conv.get("messages") or [])})
    out.sort(key=lambda c: c.get("updated_at") or "", reverse=True)
    return out


def public(conv: dict[str, Any]) -> dict[str, Any]:
    """What the UI gets (no model history)."""
    return {k: conv.get(k) for k in ("id", "title", "created_at", "updated_at", "messages", "running", "budget")}
