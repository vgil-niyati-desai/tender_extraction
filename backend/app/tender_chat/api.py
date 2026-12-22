"""Tender chat API (``/api/tender-chat``). Every route needs a signed-in session (see auth/guard.py).

- ``GET    /status``                               model, TenderDetail set up?, imports today / daily cap
- ``GET    /conversations``                        this user's conversations
- ``POST   /conversations``                        start one
- ``GET    /conversations/{id}``                   messages (poll while ``running``)
- ``DELETE /conversations/{id}``
- ``POST   /conversations/{id}/messages``          {text}: the agent answers in the background (202)
- ``POST   /conversations/{id}/preview``           {tdr}: the notice (user click; TDR must be in this conversation)
- ``POST   /conversations/{id}/import``            {tdr}: import & analyse (user click; TDR must be in this conversation)
- ``GET    /imports/{tdr}``                        import progress / result
"""
from __future__ import annotations

import logging
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from ..tenderdetail import client as td_client
from ..tenderdetail import importer
from ..tenderdetail.client import TenderDetailError
from . import agent, store
from .model import ModelError, call_model, model_name

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/tender-chat")
_RUNNING: set[str] = set()
_RUN_LOCK = threading.Lock()


def get_td_client() -> td_client.TenderDetailClient:
    return td_client.get_client(importer.cache_dir())


def spawn(fn: Callable[[], None]) -> None:
    threading.Thread(target=fn, name="tender-chat", daemon=True).start()


def _user(request: Request) -> str:
    user = getattr(request.state, "user", None)
    if user is None:
        raise HTTPException(401, "Sign in to continue.")
    return user.username


def _conv(username: str, conv_id: str) -> dict[str, Any]:
    try:
        conv = store.load(username, conv_id)
    except (FileNotFoundError, ValueError) as error:
        raise HTTPException(404, "Conversation not found.") from error
    if conv.get("running") and conv["id"] not in _RUNNING:
        conv["running"] = False  # the server restarted mid-answer
        store.save(conv)
    return conv


class MessageIn(BaseModel):
    text: str = Field(min_length=1, max_length=1500)


class TdrIn(BaseModel):
    tdr: str = Field(min_length=5, max_length=12, pattern=r"^\d+$")


@router.get("/status")
async def chat_status() -> dict[str, Any]:
    return {"model": model_name(), "tenderdetail_configured": td_client.creds_path().is_file(),
            "imports_today": importer.imports_today(), "daily_cap": importer.daily_cap(),
            "td_budget_per_conversation": agent._td_budget(), "web_search": False}


@router.get("/conversations")
async def list_conversations(request: Request) -> list[dict[str, Any]]:
    return store.listing(_user(request))


@router.post("/conversations", status_code=201)
async def create_conversation(request: Request) -> dict[str, Any]:
    return store.public(store.new(_user(request)))


def _with_imports(conv: dict[str, Any]) -> dict[str, Any]:
    """The conversation for the UI, with the import state of every tender it has shown."""
    return {**store.public(conv), "imports": importer.statuses(conv.get("seen") or {})}


@router.get("/conversations/{conv_id}")
async def get_conversation(conv_id: str, request: Request) -> dict[str, Any]:
    return _with_imports(_conv(_user(request), conv_id))


@router.delete("/conversations/{conv_id}")
async def delete_conversation(conv_id: str, request: Request) -> dict[str, Any]:
    username = _user(request)
    conv = _conv(username, conv_id)
    if conv["id"] in _RUNNING:
        raise HTTPException(409, "Wait for the answer to finish.")
    store.delete(username, conv_id)
    return {"ok": True}


def _today() -> str:
    now = datetime.now(timezone(timedelta(hours=5, minutes=30)))
    return now.strftime("%d %b %Y")


@router.post("/conversations/{conv_id}/messages", status_code=202)
async def post_message(conv_id: str, body: MessageIn, request: Request) -> dict[str, Any]:
    username = _user(request)
    with _RUN_LOCK:
        conv = _conv(username, conv_id)
        if conv["id"] in _RUNNING:
            raise HTTPException(409, "Still answering the last message.")
        _RUNNING.add(conv["id"])
    text = body.text.strip()
    conv["messages"].append({"id": f"m{len(conv['messages']) + 1}", "role": "user", "text": text,
                             "at": conv["updated_at"]})
    conv["running"] = True
    store.save(conv)
    client = get_td_client()

    def work() -> None:
        try:
            agent.respond(conv, text, client=client, model=call_model, on_update=lambda: store.save(conv),
                          today=_today())
        except Exception:  # noqa: BLE001 - respond already turns errors into a message; this is the last guard
            logger.exception("Tender chat turn failed")
        finally:
            conv["running"] = False
            store.save(conv)
            with _RUN_LOCK:
                _RUNNING.discard(conv["id"])

    spawn(work)
    return _with_imports(conv)


def _seen(conv: dict[str, Any], tdr: str) -> None:
    if tdr not in (conv.get("seen") or {}):
        raise HTTPException(403, "This tender was not shown in this conversation.")


@router.post("/conversations/{conv_id}/preview")
async def preview(conv_id: str, body: TdrIn, request: Request) -> dict[str, Any]:
    conv = _conv(_user(request), conv_id)
    _seen(conv, body.tdr)
    client = get_td_client()
    cached = client._cached("notice", body.tdr) is not None
    if not cached and conv["budget"].get("td_calls", 0) >= agent._td_budget():
        raise HTTPException(429, "This conversation's TenderDetail budget is used up. Start a new search.")
    try:
        notice = client.notice(body.tdr)
    except TenderDetailError as error:
        raise HTTPException(502, str(error)) from error
    if not notice.get("cached"):
        latest = _conv(conv["owner"], conv_id)  # don't overwrite a turn that saved meanwhile
        latest["budget"]["td_calls"] = latest["budget"].get("td_calls", 0) + 1
        store.save(latest)
    summary = agent.notice_summary(notice)
    existing = importer.status(body.tdr)
    summary["existing_job_id"] = existing.get("job_id") if existing and existing.get("state") == "started" else None
    return summary


@router.post("/conversations/{conv_id}/import", status_code=202)
async def import_tender(conv_id: str, body: TdrIn, request: Request) -> JSONResponse:
    username = _user(request)
    conv = _conv(username, conv_id)
    _seen(conv, body.tdr)
    try:
        record = importer.start_import(body.tdr, username, get_td_client())
    except importer.ImportRefused as error:
        return JSONResponse({"detail": str(error), "code": error.code, "job_id": error.job_id},
                            status_code=error.status)
    logger.info("Import of TDR %s requested by %s", body.tdr, username)
    return JSONResponse(record, status_code=202)


@router.get("/imports/{tdr}")
async def import_status(tdr: str) -> dict[str, Any]:
    record = importer.status(tdr)
    if record is None:
        raise HTTPException(404, "No import for this TDR.")
    return record


__all__ = ["router", "ModelError"]
