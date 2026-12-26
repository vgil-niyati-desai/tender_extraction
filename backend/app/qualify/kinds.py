"""The kind of condition of every part and every row (DECISIONS 13: which kinds the app may decide is measured kind by kind).

A part has the kind of the check that decided it. A part no check decided (words nobody read, a paper another party must show) has the kind its
own words ask for; when they name none, that of the condition they stand in, else 'other'. A row has the kinds of all its parts."""
from __future__ import annotations

import re
from typing import Any

TURNOVER, WORTH, SOLVENCY, CERTIFICATES, REGISTRATION = "turnover", "net worth and profit", "solvency", "certificates", "registration and tax"
AGE, FIELD, OFFICE, DECLARATION = "company age", "years in a line of work", "office and place", "declarations and authority"
PAST_WORK, STAFF, OEM, OTHER = "past work", "staff", "own product and OEM", "other"
STAFF_ROLES = "staff roles"  # named people against a role (staff.py); headcounts are STAFF
KINDS = (TURNOVER, WORTH, SOLVENCY, CERTIFICATES, REGISTRATION, AGE, FIELD, OFFICE, DECLARATION, PAST_WORK, STAFF, STAFF_ROLES, OEM, OTHER)
OF_CHECK = {
    "turnover": TURNOVER, "net_worth": WORTH, "profit": WORTH, "financial_documents": WORTH, "solvency": SOLVENCY, "liquid_assets": SOLVENCY,
    "certification": CERTIFICATES, "legal_entity": REGISTRATION, "tax_registration": REGISTRATION, "years_in_business": AGE,
    "local_presence": OFFICE, "declaration": DECLARATION, "authorisation_document": DECLARATION, "similar_experience": PAST_WORK,
    "compliance_experience": PAST_WORK, "personnel": STAFF, "staff_roles": STAFF_ROLES, "certified_people": STAFF, "product_ownership": OEM, "own_or_oem": OEM, "oem_authorisation": OEM,
    "letter_if_applicable": OEM}
_FIELD_PART = re.compile(r"^Years in the line of work", re.I)


def of_words(words: str) -> str | None:
    """The kind the words themselves ask for; None when they name none ('in the State of Sikkim')."""
    from .checks import _DECLARATION
    from .single import _TYPES

    if _DECLARATION.search(words or ""):
        return DECLARATION
    return next((OF_CHECK[t] for t, rx in _TYPES if re.search(rx, words or "", re.I)), None)


def of_part(p: dict[str, Any], row_types: list[str]) -> str:
    if p.get("kind") in KINDS:
        return p["kind"]
    if _FIELD_PART.search(str(p.get("part") or "")):
        return FIELD
    if p.get("check_type") in OF_CHECK:
        return OF_CHECK[p["check_type"]]
    own = of_words(str(p.get("unchecked_condition") or p.get("asked_words") or p.get("part") or ""))
    known = [OF_CHECK[t] for t in row_types if t in OF_CHECK]
    return own or (known[0] if known else OTHER)


def label(verdict: dict[str, Any]) -> dict[str, Any]:
    """The verdict with ``kind`` on every part and ``kinds`` on the row: those of the parts that count, else of all of them."""
    types = [t for t in verdict.get("check_types") or []]
    parts = [{**p, "kind": of_part(p, types)} for p in verdict.get("parts") or []]
    counting = [p for p in parts if not p.get("report") and (not p.get("formality") or p.get("unchecked_condition"))] or parts
    kinds = [k for k in KINDS if any(p["kind"] == k for p in counting)]
    return {**verdict, "parts": parts, "kinds": kinds or [next((OF_CHECK[t] for t in types if t in OF_CHECK), OTHER)]}
