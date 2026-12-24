"""Contract terms, price lines and price rules: one extra pass after the finished rubric, through the shared reader (``list_reader``).

The model finds a clause, copies its words and says which topic it is; ``list_reader`` keeps only words that stand on the page. Every figure must
stand in the copied words, or it is dropped and the row says ``unread``. What a figure means for VGIL is decided by plain rules
(``commercial.flags``, ``financial.checks``), never here. Fields that exist already (tender_meta, evaluation_method, contract_terms) stay as they are.

Every page is asked. Whatever is missing all the same (a page without an answer, a row left out, a stand-in model, a file nobody could read) is counted,
said in ``block_status`` and in the job's issues, and the job is not 'complete'.
"""
from __future__ import annotations

import logging
import re
from typing import Any, Callable

from ..settings import Settings
from .gateway import Gateway
from .list_reader import FAILED, FOUND, NONE, SEPARATE_FILE, Reading, read_rows

logger = logging.getLogger(__name__)
PURPOSE = "commercial_financial"
BLOCKS = ("commercial_terms", "price_schedule", "price_rules")

TERMS = {  # topic: what the model is told
    "emd": "amount and form of the earnest money deposit / bid security",
    "emd_exemption": "who is or is not exempted from EMD or tender fee; who = every group named: MSE (micro and small), MSME, NSIC, startup, orders (only as government orders allow), none (no exemption)",
    "tender_fee": "tender fee, document cost, processing fee",
    "performance_security": "performance guarantee / security deposit: number in %, base",
    "retention": "money held back until later: number in %",
    "payment_milestone": "one row per milestone: number in %, base",
    "payment_period": "days or months until an invoice is paid",
    "advance_payment": "advance or mobilisation advance; who = allowed or not_allowed",
    "pay_when_paid": "the bidder is paid only after the buyer's own client has paid",
    "delay_damages": "liquidated damages or penalty for delay: number, unit, per, base; cap and cap_base",
    "sla_uptime": "uptime or availability asked, in %",
    "sla_penalty": "deduction for missed service levels: number, unit, per, base; cap and cap_base",
    "warranty": "length of the warranty",
    "support_period": "length of AMC, ATS or operation and maintenance",
    "contract_period": "length of the contract",
    "extension": "possible extension of the contract",
    "liability": "limit of the bidder's liability: number in % of base; who = capped, unlimited, or capped_with_exceptions (some losses stay without a cap)",
    "indemnity": "what the bidder indemnifies",
    "termination_convenience": "the buyer may end the contract without a fault of the bidder: number and unit of the notice",
    "termination_default": "ending the contract for the bidder's fault",
    "ip_ownership": "who owns the software; who = client_all (everything), client_custom (only work made for this project), bidder, or licence",
    "source_code": "source code to be handed over; who = handover or escrow",
    "data_location": "where data or data centres must be",
    "insurance": "insurance the bidder must hold",
    "integrity_pact": "integrity pact to be signed",
    "local_content": "Make in India, local content, purchase preference",
    "jurisdiction": "courts or law that apply",
    "arbitration": "arbitration; who = client (the buyer alone names the arbitrator) or mutual",
}
RULES = {
    "tax_basis": "are quoted prices with or without GST / taxes; who = included or excluded",
    "bid_validity": "how long the bid or the quoted price must stay valid",
    "firm_price": "prices firm, escalation, price variation",
    "award_rule": "how the winner is chosen; who = L1 or QCBS; for QCBS number = technical weight in %",
    "price_formula": "the formula for the financial score, copied with its symbols",
    "evaluated_part": "only a part of the quoted prices counts, or a part does not count, in the evaluation",
    "price_limit": "ceiling, estimated value, cap on one line, limit below or above which a price is rejected",
    "blank_price": "what an empty or zero price means",
    "arithmetic": "which figure wins when totals, rates or words differ",
    "price_envelope": "where prices may or may not be shown (technical bid, separate cover)",
    "separate_price_file": "the price form is in another file or only on the portal",
    "reverse_auction": "reverse auction",
    "stated_count": "a number of branches, users, sites, servers or licences the scope names; number, and unit = the thing counted",
}
UNITS = ("%", "INR", "hours", "days", "weeks", "months", "years")
PERS = ("hour", "day", "week", "fortnight", "month", "quarter", "year", "incident")
BASES = ("contract_value", "implementation_cost", "delayed_part", "monthly_payment", "quarterly_payment", "yearly_payment", "estimated_value", "bid_price", "other")
_WHO = {"emd_exemption": ("MSE", "MSME", "NSIC", "startup", "orders", "none"), "advance_payment": ("allowed", "not_allowed"), "liability": ("capped", "unlimited", "capped_with_exceptions"),
        "ip_ownership": ("client_all", "client_custom", "bidder", "licence"), "source_code": ("handover", "escrow"), "arbitration": ("client", "mutual"), "tax_basis": ("included", "excluded"),
        "award_rule": ("L1", "QCBS")}
FIELDS = ("topic", "number", "unit", "per", "base", "cap", "cap_base", "who", "item_no", "quantity", "quantity_unit", "section", "total_of")

SYSTEM = (
    "You read pages of an Indian public tender and list its contract terms and price rules for the bid team. Return STRICT JSON only: "
    '{"rows": [{"topic": "...", "text": "...", "page": 12, ...}]}. '
    "`text` is copied word for word from the page: the sentence, or the table row, that states the rule with its figures; at most 400 characters; never reworded, never joined from two places. "
    "One row per rule. When the tender states a rule twice, or in two ways, give both rows. Leave out headings, tables of contents, definitions, and functions the software itself must have "
    "(a penalty the software must calculate is not a contract penalty). Return {\"rows\": []} when the pages state none.\n"
    "Contract terms:\n" + "\n".join(f"- {k}: {v}" for k, v in TERMS.items()) + "\n"
    "Price rules:\n" + "\n".join(f"- {k}: {v}" for k, v in RULES.items()) + "\n"
    "Price form:\n- price_line: one row per line the bidder must quote. text = the item's description as printed; item_no, quantity and quantity_unit as printed; section = heading of its table; "
    "for a total line, total_of = the line numbers its formula adds, as printed.\n"
    "Other fields, only when the copied words state them: number (digits only), unit (" + ", ".join(UNITS) + "), per (" + ", ".join(PERS) + "), base (" + ", ".join(BASES) + "), "
    "cap (upper limit in %), cap_base (as base), who (as listed above; an array when several). "
    "contract_value = the whole contract, order or project. Never fill in a figure the words do not show."
)

def _digits(text: str) -> str:
    return re.sub(r"(?<=\d),(?=\d)", "", text)


def figure(value: Any, text: str) -> float | None:
    """The number, when it stands in the words as a number of its own."""
    m = re.fullmatch(r"\s*(?:Rs\.?|INR|₹)?\s*(\d[\d,]*(?:\.\d+)?)\s*(?:%|/-)?\s*", str(value if value is not None else ""), re.I)
    if not m:
        return None
    v = float(_digits(m.group(1)))
    return v if any(abs(float(x) - v) < 1e-9 for x in re.findall(r"(?<!\d)(?<!\d\.)\d+(?:\.\d+)?(?!\d|\.\d)", _digits(text))) else None


def _choice(value: Any, allowed: tuple[str, ...]) -> str | None:
    v = str(value or "").strip().lower()
    return next((a for a in allowed if a.lower() == v), None)


def _who(topic: str, value: Any) -> list[str]:
    allowed = _WHO.get(topic, ())
    return list(dict.fromkeys(c for v in (value if isinstance(value, list) else [value]) if (c := _choice(v, allowed))))


def term(row: dict) -> dict:
    """A term or rule with its checked values. ``unread``: the model gave a figure the words do not show."""
    text, out = row["text"], {"topic": row["topic"], "text": row["text"], "file": row["file"], "page": row["page"]}
    given = {k: row.get(k) for k in ("number", "cap") if row.get(k) not in (None, "")}
    for k, v in given.items():
        out[k] = figure(v, text)
    unit = _choice(row.get("unit"), UNITS)
    if row["topic"] == "stated_count":
        unit = re.sub(r"\s+", " ", str(row.get("unit") or "")).strip().lower() or None
        unit = unit if unit and unit.rstrip("s") in text.lower() else None
    out.update(unit=unit, per=_choice(row.get("per"), PERS), base=_choice(row.get("base"), BASES), cap_base=_choice(row.get("cap_base"), BASES), who=_who(row["topic"], row.get("who")))
    out["unread"] = any(out[k] is None for k in given)
    return {k: v for k, v in out.items() if v not in (None, [])}


def price_line(row: dict, page_text: str) -> dict:
    out = {"text": row["text"], "file": row["file"], "page": row["page"]}
    flat = re.sub(r"\s+", " ", page_text)
    for k in ("item_no", "quantity", "quantity_unit", "section", "total_of"):
        v = re.sub(r"\s+", " ", str(row.get(k) if row.get(k) is not None else "")).strip()
        if v and re.search(r"(?<!\w)" + re.escape(v) + r"(?!\w)", flat, re.I):
            out[k] = v
        elif v:
            out["unread"] = True
    return out


def sort_rows(rows: list[dict], page_text: dict[tuple[str, int], str]) -> dict[str, list[dict]]:
    blocks: dict[str, list[dict]] = {"commercial_terms": [], "price_schedule": [], "price_rules": []}
    for row in rows:
        topic = str(row.get("topic") or "").strip().lower()
        row = {**row, "topic": topic}
        if topic in TERMS:
            blocks["commercial_terms"].append(term(row))
        elif topic in RULES:
            blocks["price_rules"].append(term(row))
        elif topic == "price_line":
            blocks["price_schedule"].append(price_line(row, page_text.get((row["file"], row["page"]), "")))
    for name, prefix in (("commercial_terms", "CT"), ("price_schedule", "PL"), ("price_rules", "PR")):
        blocks[name] = [{"id": f"{prefix}-{n}", **r} for n, r in enumerate(blocks[name], 1)]
    return blocks


def _same_model(asked: Any, answered: Any) -> bool:
    a, b = (re.sub(r"[^a-z0-9]", "", str(x or "").lower()) for x in (asked, answered))
    return not b or a in b or b in a  # a service that names no model tells us nothing


def _places(pages: list[dict]) -> str:
    named = [f"{p['file']} p.{p['page']}" for p in pages]
    return ", ".join(named[:12]) + (f" and {len(named) - 12} more" if len(named) > 12 else "")


def account(every: list[dict], got: Reading, unknown: int, calls: list[dict], unread_files: list[str]) -> tuple[dict[str, int], list[str]]:
    """What was there against what was asked and answered, and every difference in words. An empty list is the only way to 'complete'."""
    with_text = [p for p in every if str(p.get("text") or "").strip()]
    asked = {(p["file"], p["page"]) for p in with_text}
    unanswered = {(p["file"], p["page"]) for p in got.not_read}
    counts = {"pages": len(every), "pages_asked": len(asked), "pages_answered": len(asked - unanswered), "pages_blank": len(every) - len(with_text) - len(unanswered - asked),
              "rows_read": len(got.rows) + got.dropped, "rows_kept": len(got.rows) - unknown}
    warnings = []
    poor = {(p["file"], p["page"]) for p in every if p.get("method") == "read_failed"}  # their text, if any, was asked; nobody vouches for it
    scans, silent = ([p for p in got.not_read if ((p["file"], p["page"]) in poor) is bad] for bad in (True, False))
    if scans:
        warnings.append(f"{len(scans)} of {len(every)} pages could not be read from the scan: {_places(scans)}")
    if silent:
        warnings.append(f"no answer for {len(silent)} of {len(every)} pages: {_places(silent)}")
    if got.dropped:
        warnings.append(f"{got.dropped} rows were left out: their words do not stand on the page")
    if unknown:
        warnings.append(f"{unknown} rows were left out: they name no known subject")
    others = sorted({str(c.get("response_model")) for c in calls if not _same_model(c.get("model"), c.get("response_model"))})
    if others:
        warnings.append(f"another model answered in place of {calls[0].get('model')}: {', '.join(others)}")
    if unread_files:
        warnings.append(f"files not read: {', '.join(unread_files)}")
    return counts, warnings


def gaps_of(rubric: dict) -> list[str]:
    """The same for a rubric that was read before: what its blocks say is missing."""
    status = rubric.get("block_status") if isinstance(rubric.get("block_status"), dict) else {}
    said = [w for b in BLOCKS if isinstance(status.get(b), dict) and not status[b].get("complete", True) for w in status[b].get("warnings") or ["not complete"]]
    return [f"Contract and price terms: {w}" for w in dict.fromkeys(said)]


def add(rubric: dict, pages: list[dict], amendments: list[tuple[str, list[dict]]], gateway: Callable[[], Gateway], cfg: Settings, unread_files: list[str] | None = None) -> list[str]:
    """Adds the three blocks and their ``block_status``; gives back what is missing, in words. Every page with text is asked: none is chosen,
    cut or capped here. A failure leaves everything else as it is."""
    try:
        every, gw = pages + [p for _, pgs in amendments for p in pgs], gateway()
        before = len(getattr(gw, "calls", []))
        got = read_rows(every, gw, cfg, purpose=PURPOSE, system=SYSTEM, fields=FIELDS)
        calls = [c for c in list(getattr(gw, "calls", []))[before:] if c.get("purpose") == PURPOSE]
        blocks = sort_rows(got.rows, {(p["file"], p["page"]): str(p.get("text") or "") for p in every})
        order = {name: n for n, (name, _) in enumerate(amendments, 1)}
        for r in (r for rows in blocks.values() for r in rows if r["file"] in order):
            r["amendment"] = order[r["file"]]  # 1 = the first; a later one governs
        counts, warnings = account(every, got, len(got.rows) - sum(map(len, blocks.values())), calls, unread_files or [])
        failed = counts["pages_asked"] == 0 or counts["pages_answered"] == 0
        if failed and not warnings:
            warnings.append("no page with text was there to read")
        state = {n: FAILED if failed else FOUND if rows else NONE for n, rows in blocks.items()}
        if state["price_schedule"] == NONE and any(r["topic"] == "separate_price_file" for r in blocks["price_rules"]):
            state["price_schedule"] = SEPARATE_FILE
    except Exception as error:  # noqa: BLE001 - the extra pass never costs the tender its rubric
        logger.error("Commercial and financial terms could not be read: %s", type(error).__name__)
        blocks, state, counts, warnings, got = dict.fromkeys(BLOCKS, []), dict.fromkeys(BLOCKS, FAILED), {}, ["the step failed"], Reading()
    for name in BLOCKS:
        rubric[name] = blocks[name]
        rubric.setdefault("block_status", {})[name] = {"state": state[name], "complete": not warnings, "warnings": warnings, "not_read": got.not_read, "dropped": got.dropped, "counts": counts}
    return gaps_of(rubric)
