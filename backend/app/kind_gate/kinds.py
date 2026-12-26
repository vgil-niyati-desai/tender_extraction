"""The kinds of condition in plain words, and to which of them every check of the two matchers belongs.

A row has the kinds of all its parts that count for the verdict; it may be decided only when every one of them has passed. A check that
is not listed here gives the kind ``unknown``, which can never pass.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

UNKNOWN = "unknown"
KINDS = {  # kind: its name on the screen and in the reports
    "turnover": "Turnover",
    "net_worth_profit": "Net worth, profit and audited accounts",
    "solvency_credit": "Solvency, liquid assets and credit",
    "certificates": "Certificates (ISO, CMMI, STQC ...)",
    "registration": "Registration, legal form and tax (GST, PAN, incorporation)",
    "company_age": "Age of the company",
    "years_in_field": "Years in a line of work",
    "past_work": "Past work and similar projects",
    "staff": "Staff",
    "staff_roles": "Key staff: named people for a role",
    "office": "Office and place",
    "oem": "Own product, OEM and maker's authorisation",
    "declarations": "Declarations, undertakings and signing authority",
    "no_check": "Conditions no check covers",
    UNKNOWN: "Kind not known",
}
NEVER = {"no_check", UNKNOWN}  # nothing was checked: no measurement can let the app decide these

PQ_CHECKS = {  # check_type of a part (qualify.checks.CHECK_TYPES and the parts the pipeline adds)
    "turnover": "turnover", "net_worth": "net_worth_profit", "profit": "net_worth_profit", "solvency": "solvency_credit",
    "liquid_assets": "solvency_credit", "certification": "certificates", "tax_registration": "registration", "legal_entity": "registration",
    "years_in_business": "company_age", "similar_experience": "past_work", "compliance_experience": "past_work", "personnel": "staff", "staff_roles": "staff_roles", "certified_people": "staff",
    "local_presence": "office", "product_ownership": "oem", "own_or_oem": "oem", "oem_authorisation": "oem", "declaration": "declarations",
    "letter_if_applicable": "oem", "authorisation_document": "declarations", "other": "no_check", "deleted": "no_check",
}
# audited statements are asked beside a figure: they belong to the figure; alone they count as accounts
_ACCOUNTS, _FIGURES = "financial_documents", {"turnover", "net_worth_profit", "solvency_credit"}
_FIELD_PART = "Years in the line of work"  # checks.field_years_part: check_type years_in_business, but about a line of work

TQ_TYPES = {  # type of a technical row (qualify_tq.items); 'person' rows are scored by people and have no kind
    "experience": "past_work", "years": "company_age", "turnover": "turnover", "other_financial": "net_worth_profit",
    "certification": "certificates", "ownership": "oem", "presence": "office", "headcount": "staff", "registration": "registration",
}


PQ_WORDS = {  # the kind the eligibility matcher writes on every part (qualify.kinds.KINDS)
    "turnover": "turnover", "net worth and profit": "net_worth_profit", "solvency": "solvency_credit", "certificates": "certificates",
    "registration and tax": "registration", "company age": "company_age", "years in a line of work": "years_in_field", "office and place": "office",
    "declarations and authority": "declarations", "past work": "past_work", "staff": "staff", "staff roles": "staff_roles", "own product and OEM": "oem", "other": "no_check",
}
TQ_WORDS = {  # the kinds as the technical matcher writes them on its rows (qualify_tq.items.CONDITION_KINDS); 'person' rows have no kind here
    "turnover": "turnover", "net worth": "net_worth_profit", "profit": "net_worth_profit", "solvency": "solvency_credit", "certificates": "certificates",
    "registration and tax": "registration", "company age": "company_age", "years in a field": "years_in_field", "past work": "past_work", "staff": "staff",
    "office and place": "office", "OEM": "oem", "other": "no_check",
}


def _of_parts(parts: list[dict[str, Any]]) -> set[str]:
    out, accounts = set(), False
    for p in parts:
        check = str(p.get("check_type") or "")
        if check == _ACCOUNTS:
            accounts = True
        elif check == "years_in_business" and str(p.get("part") or "").startswith(_FIELD_PART):
            out.add("years_in_field")
        else:
            said = PQ_WORDS.get(str(p["kind"]), UNKNOWN) if p.get("kind") else None  # words no check read have the kind they ask for
            out |= {said} if said and PQ_CHECKS.get(check) == "no_check" else {k for k in (PQ_CHECKS.get(check, UNKNOWN), said) if k}
            if p.get("duration"):  # past work counted in years
                out.add("years_in_field")
    return out | ({"net_worth_profit"} if accounts and not out & _FIGURES else set())


def pq_kinds(row: dict[str, Any]) -> list[str]:
    """The kinds of an eligibility row. Undertakings beside real conditions (formality) and the plain list of papers (report) change no
    verdict, so they add no kind; a row of formalities only is a declaration."""
    if row.get("basis") == "declaration":
        return ["declarations"]
    parts = [p for p in row.get("parts") or [] if isinstance(p, dict)]
    counting = [p for p in parts if not p.get("report") and (not p.get("formality") or p.get("unchecked_condition"))]
    found = _of_parts(counting) if counting else _of_parts([{"check_type": t} for t in row.get("check_types") or []])
    return _sorted(found or {UNKNOWN})


def tq_kinds(row: dict[str, Any]) -> list[str]:
    """The kinds of a technical row; [] when people score it. What the row asked the eligibility matcher counts too ('turnover with
    positive net worth'), an undertaking does not."""
    if row.get("type") == "person" or not row.get("covered") and not row.get("error"):
        return []
    kind = TQ_TYPES.get(str(row.get("type")), UNKNOWN)
    said = {TQ_WORDS.get(w, UNKNOWN) for w in row.get("condition_kinds") or [] if w != "person"}  # the row's own list, when it has one, can only add kinds
    asked = [t for q in row.get("pq") or [] for t in q.get("check_types") or []]
    if row.get("type") == "years":  # its first question is always the firm's age; a second one means a line of work
        field = any(t in ("similar_experience", "compliance_experience") for t in asked)
        return _sorted(said | {"years_in_field" if field or "years_in_field" in said else "company_age"})
    found = {kind} | {k for k in _of_parts([{"check_type": t} for t in asked if t not in ("declaration", "other")])}
    return _sorted(found | said)


def _sorted(kinds: set[str]) -> list[str]:
    return [k for k in KINDS if k in kinds]


SETTINGS = Path(__file__).with_name("settings.json")
SIDES = ("eligibility", "technical")


def passed(side: str, path: Path | None = None) -> set[str]:
    """The kinds that have passed on this side. Anything unclear in the file (missing, unreadable, another word than 'passed', a kind that
    is not listed) means not passed."""
    file = path or Path(os.environ.get("KIND_GATE_SETTINGS") or SETTINGS)
    try:
        data = json.loads(file.read_text(encoding="utf-8"))["kinds"]
        return {k for k in KINDS if k not in NEVER and isinstance(data.get(k), dict) and data[k].get(side) == "passed"}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return set()


def hints_on(path: Path | None = None) -> bool:
    """May a closed row carry the hint of gate.hint? Off unless the settings say exactly true (``show_hints``)."""
    try:
        return json.loads((path or Path(os.environ.get("KIND_GATE_SETTINGS") or SETTINGS)).read_text(encoding="utf-8")).get("show_hints") is True
    except (OSError, ValueError, AttributeError):
        return False
