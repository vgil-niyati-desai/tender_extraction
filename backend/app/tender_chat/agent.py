"""The TenderDetail chat agent: a short tool loop on LLMThing.

The model can search, open a notice and *propose* an import. It cannot import: there is no such tool, and the
import endpoint only accepts a signed-in user's click for a TDR shown in that user's conversation.

Budgets: ``TENDER_CHAT_TD_BUDGET`` TenderDetail calls per conversation (cached answers are free; default 20),
at most 4 searches and 6 model steps per user message. When a budget runs out, the tool says so and the model must
answer with what it has.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Callable

from ..storage import utc_now
from ..tenderdetail import importer
from ..tenderdetail.client import TenderDetailClient, TenderDetailError

MAX_STEPS = 6
MAX_SEARCHES_PER_TURN = 4
MAX_CARDS = 8
HISTORY_LIMIT = 40

STATES = [
    "Andaman and Nicobar Islands", "Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chandigarh",
    "Chhattisgarh", "Dadra and Nagar Haveli and Daman and Diu", "Delhi", "Goa", "Gujarat", "Haryana",
    "Himachal Pradesh", "Jammu and Kashmir", "Jharkhand", "Karnataka", "Kerala", "Ladakh", "Lakshadweep",
    "Madhya Pradesh", "Maharashtra", "Manipur", "Meghalaya", "Mizoram", "Nagaland", "Odisha", "Puducherry", "Punjab",
    "Rajasthan", "Sikkim", "Tamil Nadu", "Telangana", "Tripura", "Uttar Pradesh", "Uttarakhand", "West Bengal",
]
_STATE_ALIASES = {"orissa": "Odisha", "new delhi": "Delhi", "nct of delhi": "Delhi", "j&k": "Jammu and Kashmir",
                  "pondicherry": "Puducherry", "uttaranchal": "Uttarakhand", "up": "Uttar Pradesh",
                  "mp": "Madhya Pradesh", "tn": "Tamil Nadu", "wb": "West Bengal", "mh": "Maharashtra"}

SYSTEM_PROMPT = """You help VGIL's bid team find Indian government tenders on TenderDetail and bring the right one into Tender Desk for analysis.

How search works: search_tenders returns tenders whose TITLE contains ALL the keywords. So use 1-3 distinctive words (e.g. "core banking", "website development", "road construction"), never the user's whole sentence, and leave out words like tender, bid, work, services, state names. If a search finds nothing or very little, try one or two variants (a synonym, fewer words, a common abbreviation) before giving up. Use the state filter for a state; default to live tenders.

Ask ONE short clarifying question instead of searching when the request is too vague to search well (for example no subject at all, or "IT tenders" with no kind of work). Don't ask when a sensible default exists.

Results are shown to the user as cards automatically, so don't repeat their details or count the cards. If live results are thin, offer to look at closed tenders too (useful for past scope and pricing). Reply in 1-4 short plain sentences: what you searched, what you found, the TDR ids worth a look and why, and a next step. No markdown tables, no links.

Use open_notice when the user asks for details (EMD, fees, dates, files) or before proposing an import. Use propose_import only when the user wants to import or analyse a specific tender: it shows an "Import & analyse" button. You cannot import yourself; the user must press the button.

TenderDetail calls are limited per conversation; repeat searches are free. Today is {today}."""


def tool_specs() -> list[dict[str, Any]]:
    tools = [
        {"type": "function", "function": {
            "name": "search_tenders",
            "description": "Search Indian tenders on TenderDetail. Matches tenders whose title contains ALL keywords; "
                           "use 1-3 distinctive words. Returns up to 10 results per status with their TDR ids.",
            "parameters": {"type": "object", "properties": {
                "keywords": {"type": "string", "description": "1-3 distinctive title words, e.g. 'core banking'"},
                "state": {"type": "string", "description": "Optional Indian state name, e.g. 'Maharashtra'"},
                "status": {"type": "string", "enum": ["live", "closed", "all"], "description": "Default live"},
                "page": {"type": "integer", "minimum": 1, "description": "Results page, default 1"},
            }, "required": ["keywords"]}}},
        {"type": "function", "function": {
            "name": "open_notice",
            "description": "Open one tender's full notice: authority, value, EMD, fees, dates and the list of files. "
                           "Give the TDR id, or the row number from the latest search.",
            "parameters": {"type": "object", "properties": {
                "tdr_id": {"type": "string"}, "row": {"type": "integer", "minimum": 1}}}}},
        {"type": "function", "function": {
            "name": "propose_import",
            "description": "Show the user an 'Import & analyse' card for this tender. Does not import; the user decides.",
            "parameters": {"type": "object", "properties": {"tdr_id": {"type": "string"}}, "required": ["tdr_id"]}}},
    ]
    # Slot for a web search tool (no provider configured this round): register it here when one is chosen.
    return tools


def normalise_state(value: str | None) -> tuple[str, str | None]:
    """(state, error)."""
    text = re.sub(r"\s+", " ", (value or "")).strip()
    if not text:
        return "", None
    folded = text.casefold().replace("&", "and")
    for state in STATES:
        if state.casefold() == folded:
            return state, None
    if folded in _STATE_ALIASES:
        return _STATE_ALIASES[folded], None
    return "", f"Unknown state {text!r}. Use a full Indian state name such as Maharashtra or Tamil Nadu."


def _td_budget() -> int:
    try:
        return max(1, int(os.environ.get("TENDER_CHAT_TD_BUDGET", "20")))
    except ValueError:
        return 20


def _short(row: dict[str, Any]) -> dict[str, Any]:
    return {"tdr": row.get("tdr"), "title": (row.get("title") or "")[:180], "authority": row.get("authority"),
            "state": row.get("state"), "city": row.get("city"), "value": row.get("value"),
            "deadline": row.get("deadline"), "days_left": row.get("days_left"), "status": row.get("status")}


def notice_summary(notice: dict[str, Any]) -> dict[str, Any]:
    return {"tdr": notice.get("tdr"), "title": notice.get("title"), "authority": notice.get("authority"),
            "tender_no": notice.get("tender_no"), "city": notice.get("city"), "state": notice.get("state"),
            "value": notice.get("value"), "emd": notice.get("emd"), "doc_fee": notice.get("doc_fee"),
            "category": notice.get("category"), "publish_date": notice.get("publish_date"),
            "deadline": notice.get("deadline"), "opening_date": notice.get("opening_date"),
            "status": notice.get("status"),
            "files": [{"name": d.get("filename"), "description": d.get("description")}
                      for d in notice.get("documents") or []]}


class Turn:
    """One user message being answered: runs tools, collects what the UI shows."""

    def __init__(self, conv: dict[str, Any], client: TenderDetailClient, on_update: Callable[[], None]):
        self.conv = conv
        self.client = client
        self.on_update = on_update
        self.searches = 0
        self.rows: dict[str, dict[str, Any]] = {}
        self.proposals: list[dict[str, Any]] = []
        self.steps: list[dict[str, Any]] = []

    # -- budget ---------------------------------------------------------------------------------------------------
    def _spend(self, result: dict[str, Any]) -> None:
        if not result.get("cached"):
            self.conv["budget"]["td_calls"] = self.conv["budget"].get("td_calls", 0) + 1

    def _budget_left(self) -> int:
        return _td_budget() - self.conv["budget"].get("td_calls", 0)

    def _step(self, text: str, kind: str = "info") -> None:
        self.steps.append({"text": text, "kind": kind})
        self.on_update()

    def _see(self, row: dict[str, Any]) -> None:
        tdr = row.get("tdr")
        if tdr:
            self.conv["seen"][tdr] = _short(row)

    # -- tools ----------------------------------------------------------------------------------------------------
    def run_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        try:
            if name == "search_tenders":
                return self.search(args)
            if name == "open_notice":
                return self.open_notice(args)
            if name == "propose_import":
                return self.propose(args)
        except TenderDetailError as error:
            self._step(f"TenderDetail: {error}", "error")
            return {"error": str(error)}
        return {"error": f"There is no tool called {name!r}. Available: search_tenders, open_notice, propose_import."}

    def search(self, args: dict[str, Any]) -> dict[str, Any]:
        keywords = re.sub(r"\s+", " ", str(args.get("keywords") or "")).strip()
        if not keywords:
            return {"error": "Give 1-3 keywords."}
        if len(keywords.split()) > 5:
            return {"error": "Too many words: TenderDetail needs every word in the title. Use 1-3 distinctive words."}
        state, problem = normalise_state(args.get("state"))
        if problem:
            return {"error": problem}
        status = str(args.get("status") or "live").casefold()
        statuses = ["live", "closed"] if status == "all" else [status if status in ("live", "closed") else "live"]
        try:
            page = max(1, int(args.get("page") or 1))
        except (TypeError, ValueError):
            page = 1
        out: dict[str, Any] = {"keywords": keywords, "state": state or None, "results": []}
        for st in statuses:
            if self.searches >= MAX_SEARCHES_PER_TURN:
                out["note"] = "Search limit for this message reached: answer with what you have or ask the user."
                break
            if self._budget_left() <= 0:
                out["note"] = "The TenderDetail budget of this conversation is used up: answer with what you have."
                break
            self.searches += 1
            result = self.client.search(keywords, status=st, state=state, page=page)
            self._spend(result)
            rows = result["rows"][:10]
            for row in rows:
                self._see(row)
                self.rows.setdefault(row["tdr"], row)
            self.conv["last_search"] = {"keywords": keywords, "status": st, "state": state, "page": page,
                                        "tdrs": [r.get("tdr") for r in result["rows"]]}
            where = f" in {state}" if state else ""
            self._step(f"Searched “{keywords}”{where}, {st}: {result['total']} found", "search")
            out["results"].append({"status": st, "total": result["total"], "page": page,
                                   "rows": [_short(r) for r in rows]})
        return out

    def _tdr_from(self, args: dict[str, Any]) -> tuple[str | None, str | None]:
        tdr = re.sub(r"\D", "", str(args.get("tdr_id") or ""))
        if tdr:
            return tdr, None
        row = args.get("row")
        last = self.conv.get("last_search") or {}
        try:
            return (last.get("tdrs") or [])[int(row) - 1], None
        except (TypeError, ValueError, IndexError):
            return None, "Give a TDR id from the results (or a row number of the latest search)."

    def open_notice(self, args: dict[str, Any]) -> dict[str, Any]:
        tdr, problem = self._tdr_from(args)
        if problem:
            return {"error": problem}
        if self._budget_left() <= 0 and not self.client._cached("notice", tdr):
            return {"error": "The TenderDetail budget of this conversation is used up."}
        notice = self.client.notice(tdr)
        self._spend(notice)
        card = notice.get("card") or {"tdr": tdr, "title": notice.get("title"), "authority": notice.get("authority"),
                                      "state": notice.get("state")}
        self._see(card)
        self.rows.setdefault(tdr, card)
        self._step(f"Opened the notice of TDR {tdr}", "notice")
        return notice_summary(notice)

    def propose(self, args: dict[str, Any]) -> dict[str, Any]:
        tdr, problem = self._tdr_from(args)
        if problem:
            return {"error": problem}
        if tdr not in self.conv["seen"]:
            return {"error": "Search for or open this tender first, so the user has seen it."}
        existing = importer.status(tdr)
        if existing and existing.get("state") == "started":
            self.proposals.append({"tdr": tdr, "existing_job_id": existing.get("job_id"), **self.conv["seen"][tdr]})
            self._step(f"TDR {tdr} is already in Tender Desk", "notice")
            return {"already_imported": True, "job_id": existing.get("job_id"),
                    "say": "Tell the user it is already in Tender Desk; the card has an Open button."}
        files: list[dict[str, Any]] = []
        if self._budget_left() > 0 or self.client._cached("notice", tdr):
            notice = self.client.notice(tdr)
            self._spend(notice)
            files = notice_summary(notice)["files"]
        self.proposals.append({"tdr": tdr, "files": files, **self.conv["seen"][tdr]})
        self._step(f"Proposed importing TDR {tdr}", "propose")
        return {"proposed": True, "files": len(files),
                "say": "The user now sees an Import & analyse button for this tender; nothing is imported until "
                       "they press it."}


def _trim_history(history: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(history) <= HISTORY_LIMIT:
        return history
    cut = history[-HISTORY_LIMIT:]
    while cut and cut[0].get("role") != "user":  # never start on an orphan tool result
        cut = cut[1:]
    return cut


def _cards(turn: Turn, text: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """(cards, more): the tenders the reply names first; the rest of this turn's results go to 'more'."""
    rows = list(turn.rows.values())
    named = sorted((r for r in rows if r.get("tdr") and r["tdr"] in text), key=lambda r: text.index(r["tdr"]))
    rest = [r for r in rows if r not in named]
    if named:
        return [_short(r) for r in named][:MAX_CARDS], [_short(r) for r in rest][:20]
    return [_short(r) for r in rows][:MAX_CARDS], [_short(r) for r in rows[MAX_CARDS:]][:20]


def respond(conv: dict[str, Any], text: str, *, client: TenderDetailClient,
            model: Callable[[list[dict[str, Any]], list[dict[str, Any]] | None], dict[str, Any]],
            on_update: Callable[[], None] = lambda: None, today: str = "") -> dict[str, Any]:
    """Answer one user message (appends the assistant message to ``conv``); returns that message."""
    turn = Turn(conv, client, on_update)
    reply: dict[str, Any] = {"id": f"m{len(conv['messages']) + 1}", "role": "assistant", "text": "", "at": utc_now(),
                             "steps": turn.steps, "cards": [], "more": [], "proposals": turn.proposals}
    conv["messages"].append(reply)
    conv["history"].append({"role": "user", "content": text})
    system = {"role": "system", "content": SYSTEM_PROMPT.replace("{today}", today or utc_now()[:10])}
    tools = tool_specs()
    final = ""
    try:
        for step in range(MAX_STEPS + 1):
            last_step = step == MAX_STEPS
            conv["budget"]["model_calls"] = conv["budget"].get("model_calls", 0) + 1
            message = model([system, *_trim_history(conv["history"])], None if last_step else tools)
            calls = [] if last_step else (message.get("tool_calls") or [])
            content = (message.get("content") or "").strip()
            if not calls:
                final = content
                conv["history"].append({"role": "assistant", "content": final})
                break
            conv["history"].append({"role": "assistant", "content": content or None, "tool_calls": [
                {"id": c.get("id") or f"call_{step}_{i}", "type": "function",
                 "function": {"name": c.get("function", {}).get("name", ""),
                              "arguments": c.get("function", {}).get("arguments") or "{}"}}
                for i, c in enumerate(calls)]})
            for i, call in enumerate(calls):
                fn = call.get("function") or {}
                try:
                    args = json.loads(fn.get("arguments") or "{}")
                    if not isinstance(args, dict):
                        raise ValueError
                except ValueError:
                    result = {"error": "The arguments were not valid JSON."}
                else:
                    result = turn.run_tool(fn.get("name", ""), args)
                conv["history"].append({"role": "tool", "tool_call_id": call.get("id") or f"call_{step}_{i}",
                                        "content": json.dumps(result, ensure_ascii=False)[:6000]})
    except Exception as error:  # noqa: BLE001 - shown to the user; the conversation stays usable
        final = final or f"Sorry, something went wrong ({type(error).__name__}: {str(error)[:160]}). Please try again."
        reply["error"] = True
        conv["history"].append({"role": "assistant", "content": final})
    reply["text"] = final or "I couldn't put an answer together. Could you rephrase?"
    reply["cards"], reply["more"] = _cards(turn, reply["text"])
    if conv.get("title") in (None, "", "New search"):
        conv["title"] = text.strip()[:70] or "New search"
    return reply
