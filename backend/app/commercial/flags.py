"""One flag per contract term, by plain rules on the values the extraction read. No model, no decision: a person accepts a term or asks about it.

``outside``  a figure or an arrangement beyond VGIL's limit
``check``    a person compares: no limit, no figure, another unit or another base
``inside``   read, comparable, and not beyond the limit; never 'accepted'
``info``     nothing to compare (which court, how long the contract runs)
"""
from __future__ import annotations

from typing import Any, Callable

from . import contradictions
from .profile import Limit, Profile

OUTSIDE, CHECK, INSIDE, INFO = "outside", "check", "inside", "info"
_ORDER = {OUTSIDE: 0, CHECK: 1, INSIDE: 2, INFO: 3}
_DAYS = {"days": 1, "weeks": 7, "months": 30, "years": 365}
_PER_WEEK = {"day": 7, "week": 1, "fortnight": 0.5, "month": 7 / 30}
WHOLE = ("contract_value", "bid_price")
Found = tuple[str, str, str | None]  # flag, why, key of the limit


def _n(v: float) -> str:
    return f"{v:g}"


def _over(p: Profile, key: str, value: float | None, unit: str, what: str, least: bool = False) -> Found:
    limit: Limit | None = p.limits.get(key)
    if value is None:
        return CHECK, f"{what}: no figure could be read.", key
    if limit is None or isinstance(limit.value, bool) or limit.unit != unit:
        return CHECK, f"{what}: {_n(value)} {unit}. VGIL has no limit for it.", key
    beyond = value < limit.value - 1e-9 if least else value > limit.value + 1e-9
    return (OUTSIDE if beyond else INSIDE), f"{what}: {_n(value)} {unit}; VGIL's limit is {'at least' if least else 'at most'} {_n(limit.value)}.", key


def _there(p: Profile, key: str, what: str) -> Found:
    """An arrangement that is in the tender: outside unless the profile allows it."""
    limit = p.limits.get(key)
    if limit is None or not isinstance(limit.value, bool):
        return CHECK, f"{what}. VGIL has no rule for it.", key
    return (INSIDE, f"{what}; VGIL's profile allows it.", key) if limit.value else (OUTSIDE, f"{what}; VGIL's profile does not allow it.", key)


def _pct(row: dict[str, Any], field: str = "number") -> float | None:
    return row.get(field) if field == "cap" or row.get("unit") == "%" else None


def _days(row: dict[str, Any]) -> float | None:
    k = _DAYS.get(row.get("unit") or "")
    return row["number"] * k if k and row.get("number") is not None else None


def _security(row, p):
    return [_over(p, "performance_security_pct_max", _pct(row), "%", "Performance guarantee")]


def _retention(row, p):
    return [_over(p, "retention_pct_max", _pct(row), "%", "Held back")]


def _payment_period(row, p):
    return [_over(p, "payment_days_max", _days(row), "days", "Payment after")]


def _pay_when_paid(row, p):
    return [_there(p, "pay_when_paid_allowed", "Paid only after the buyer's own client has paid")]


def _delay(row, p):
    out: list[Found] = []
    rate, per = _pct(row), _PER_WEEK.get(row.get("per") or "")
    if rate is None or per is None:
        out.append((CHECK, "Delay damages: no rate in % for a stretch of time could be read.", None))
    else:
        flag, why, key = _over(p, "delay_pct_per_week_max", round(rate * per, 4), "%", "Delay damages for one week")
        if flag == INSIDE and row.get("base") not in WHOLE and row.get("base") not in ("implementation_cost", "delayed_part"):
            flag, why = CHECK, why + " What the rate is counted on could not be read."
        out.append((flag, why, key))
    if row.get("cap") is not None:
        flag, why, key = _over(p, "delay_cap_pct_max", row["cap"], "%", "Cap on delay damages")
        if row.get("cap_base") not in (*WHOLE, "implementation_cost", "delayed_part") and flag == INSIDE:
            flag, why = CHECK, why + " What the cap is counted on could not be read."
        out.append((flag, why, key))
    elif not row.get("unread"):
        flag, _, key = _there(p, "delay_without_cap_allowed", "")
        out.append((flag, "This clause names no cap on delay damages.", key))
    return out


def _uptime(row, p):
    return [_over(p, "uptime_pct_max", _pct(row), "%", "Uptime")]


def _sla(row, p):
    if row.get("cap") is None:
        return [(CHECK, "Service deductions: this clause names no cap.", "sla_cap_pct_max")]
    return [_over(p, "sla_cap_pct_max", row["cap"], "%", "Cap on service deductions")]


def _warranty(row, p):
    days = _days(row)
    return [_over(p, "warranty_months_max", None if days is None else {"years": 12, "months": 1}.get(row["unit"], 1 / 30) * row["number"], "months", "Warranty")]


def _liability(row, p):
    who = row.get("who") or []
    out: list[Found] = []
    if "unlimited" in who:
        out.append(_there(p, "unlimited_liability_allowed", "Liability without a limit"))
    if "capped_with_exceptions" in who:
        out.append((CHECK, "Some losses stay without a limit. Read which: ordinary software faults among them would empty the limit.", "unlimited_liability_allowed"))
    if row.get("number") is not None or not out:
        flag, why, key = _over(p, "liability_pct_max", _pct(row), "%", "Limit of liability")
        if flag == INSIDE and row.get("base") not in WHOLE:
            flag, why = CHECK, why + " What it is counted on could not be read."
        out.append((flag, why, key))
    return out


def _termination(row, p):
    return [_over(p, "termination_notice_days_min", _days(row), "days", "Notice when the buyer ends the contract without fault", least=True)]


def _ip(row, p):
    who = row.get("who") or []
    if "client_all" in who:
        return [_there(p, "ip_all_to_client_allowed", "The buyer owns the whole software")]
    if not who:
        return [(CHECK, "Who owns the software could not be read.", "ip_all_to_client_allowed")]
    return [(INSIDE, "Only work made for this project goes to the buyer." if "client_custom" in who else "The software stays with the bidder.", "ip_all_to_client_allowed")]


def _source(row, p):
    return [(CHECK, "Source code goes into escrow." if row.get("who") == ["escrow"] else "Source code is to be handed over. Check that VGIL's own product is not meant.", None)]


def _arbitration(row, p):
    if "client" in (row.get("who") or []):
        return [_there(p, "arbitrator_named_by_client_allowed", "The buyer alone names the arbitrator")]
    return [(INFO, "", None)]


def _look(text: str) -> Callable[..., list[Found]]:
    return lambda row, p: [(CHECK, text, None)]


RULES: dict[str, Callable[[dict[str, Any], Profile], list[Found]]] = {
    "performance_security": _security, "retention": _retention, "payment_period": _payment_period, "pay_when_paid": _pay_when_paid, "delay_damages": _delay,
    "sla_uptime": _uptime, "sla_penalty": _sla, "warranty": _warranty, "liability": _liability, "termination_convenience": _termination, "ip_ownership": _ip, "source_code": _source,
    "arbitration": _arbitration, "indemnity": _look("Read what is indemnified and whether the limit of liability covers it."), "insurance": _look("Is such a policy in force?"),
    "integrity_pact": _look("To be signed and enclosed."), "local_content": _look("A declaration or certificate may be needed."),
}


def flag(row: dict[str, Any], profile: Profile) -> dict[str, Any]:
    """{flag, reasons, limit_confirmed}. The heaviest finding is the row's flag; a figure the words do not show is never 'inside'."""
    found = RULES[row["topic"]](row, profile) if row.get("topic") in RULES else [(INFO, "", None)]
    worst = min((f for f, _, _ in found), key=_ORDER.__getitem__)
    reasons = [why for f, why, _ in sorted(found, key=lambda x: _ORDER[x[0]]) if why]
    if row.get("by_code"):
        reasons.append("The figure was read from the words by a rule and may measure something else: please confirm it.")
        worst = CHECK
    if row.get("unread") and (row.get("cut") or not row.get("by_code")):
        reasons.append("The passage goes on after the copied words: read the rest on the page." if row.get("cut") else "Something read here does not stand in the copied words: look at the page.")
        worst = worst if worst == OUTSIDE else CHECK
    used = [profile.limits[k] for f, _, k in found if k in profile.limits and f != CHECK]
    return {"flag": worst, "reasons": reasons, "limit_confirmed": all(x.confirmed for x in used) if used else None}


IMPORTANT = {"liability": "a limit of liability", "delay_damages": "damages for delay", "payment_period": "when invoices are paid", "ip_ownership": "who owns the software",
             "termination_convenience": "ending the contract without fault"}


def silent(rows: list[dict[str, Any]], status: dict[str, Any]) -> dict[str, Any]:
    """Important terms without a row. 'Not found' is all the app can say; it says 'some pages were not read' whenever that is so."""
    missing = [text for topic, text in IMPORTANT.items() if not any(r.get("topic") == topic for r in rows)]
    return {"topics": missing, "all_pages_read": status.get("state") in ("found", "none") and status.get("complete") is True}


def elsewhere(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Rows whose subject another file states too: {row id: {replaced, rows}}. ``replaced``: a later corrigendum speaks of the subject, so it
    is to be read first; it may change this row or another side of the subject. Otherwise the two stand beside each other, and nobody here says which
    one counts."""
    out = {}
    for r in rows:
        others = [x for x in rows if x["topic"] == r["topic"] and x["file"] != r["file"]]
        later = [x for x in others if (x.get("amendment") or 0) > (r.get("amendment") or 0)]
        if shown := later or [x for x in others if x.get("file_role") and not x.get("amendment")]:
            out[r["id"]] = {"replaced": bool(later), "rows": [x["id"] for x in shown]}
    return out


def view(rubric: dict[str, Any], profile: Profile) -> dict[str, Any]:
    """What the two pages show of the rows: terms with flag and contradictions, price rules with contradictions, the findings of both. The sealed run
    takes its answer from here too. A term the tender contradicts is never ``inside``: the limit was compared with one of two versions."""
    from ..financial.checks import findings

    terms, rules = ([r for r in rubric.get(b) or [] if isinstance(r, dict) and r.get("id") and r.get("text")] for b in ("commercial_terms", "price_rules"))
    found, prices, beside = contradictions.compare(terms), findings(rubric), elsewhere(terms)
    against = {**contradictions.on_rows(found), **contradictions.on_rows(prices)}
    shown = []
    for r in terms:
        got = flag(r, profile)
        if got["flag"] == INSIDE and against.get(r["id"]):
            got["flag"] = CHECK
        shown.append({**r, **got, "elsewhere": beside.get(r["id"]), "against": against.get(r["id"])})
    order = (contradictions.CONFLICT, contradictions.UNCLEAR, contradictions.PITFALL)
    return {"terms": shown, "term_findings": sorted(found, key=lambda f: order.index(f["kind"])), "price_rules": [{**r, "against": against.get(r["id"])} for r in rules], "findings": prices}
