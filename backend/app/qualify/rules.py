"""Deterministic judgement rules (pure functions: no PMS, no LLM). Unit-tested in test_qualify_rules.py."""
from __future__ import annotations

from datetime import date
from typing import Any

from .policy import DNM, MEETS, PARTIAL, UTV

# (family, old version) -> {newer version: (transition end date, note)}. A required old version counts as met by the
# newer one only once the transition has ended by the bid date (an old-version certificate can no longer be valid).
SUPERSEDES: dict[tuple[str, str], dict[str, tuple[date, str]]] = {
    ("27001", "2013"): {"2022": (date(2025, 10, 31), "ISO/IEC 27001:2022 replaced 27001:2013; the transition ended "
                                                     "31 Oct 2025, so no 27001:2013 certificate can be valid after it")},
    ("9001", "2008"): {"2015": (date(2018, 9, 15), "ISO 9001:2015 replaced 9001:2008; the transition ended "
                                                   "15 Sep 2018")},
    ("14001", "2004"): {"2015": (date(2018, 9, 15), "ISO 14001:2015 replaced 14001:2004; the transition ended "
                                                    "15 Sep 2018")},
    ("20000-1", "2011"): {"2018": (date(2021, 9, 29), "ISO/IEC 20000-1:2018 replaced 20000-1:2011; the transition "
                                                      "ended 29 Sep 2021")},
    ("22301", "2012"): {"2019": (date(2022, 10, 31), "ISO 22301:2019 replaced 22301:2012; the transition ended "
                                                     "31 Oct 2022")},
}


def years_between(start: date, end: date) -> float:
    years = end.year - start.year - ((end.month, end.day) < (start.month, start.day))
    anniversary = start.replace(year=start.year + years) if not (start.month == 2 and start.day == 29) else \
        date(start.year + years, 3, 1)
    return years + max(0, (end - anniversary).days) / 365.25


def years_in_business(incorporated: date, bid_date: date, min_years: float, most: float | None = None) -> tuple[str, str]:
    years = years_between(incorporated, bid_date)
    if most is not None and years > most:
        return DNM, f"incorporated {incorporated.isoformat()}: {years:.1f} years on the bid date, more than the {most:g} years allowed"
    if most is not None and not min_years:
        return MEETS, f"incorporated {incorporated.isoformat()}: {years:.1f} years on the bid date {bid_date.isoformat()} (at most {most:g})"
    if years >= min_years:
        return MEETS, f"incorporated {incorporated.isoformat()}: {years:.1f} years on the bid date {bid_date.isoformat()} (>= {min_years:g})"
    return DNM, f"incorporated {incorporated.isoformat()}: only {years:.1f} years on the bid date (< {min_years:g})"


def certificate_gap(held: list[dict[str, Any]], bid_date: date) -> tuple[dict[str, Any], dict[str, Any]] | None:
    """A lapse across the bid date: (the latest certificate that expired before the bid date, the earliest one whose
    cycle began after it), only when every certificate held is one or the other with its dates known (the complete
    sequence, nothing in between). A re-print whose initial registration/appraisal is on or before the bid date was
    in force, so it is never part of a gap. Items: {valid_until, issued, initial} dates."""
    expired, nxt = [], []
    for h in held:
        end, start = h.get("cycle_end") or h.get("valid_until"), h.get("initial") or h.get("issued")
        if end is not None and end < bid_date:
            expired.append(h)
        elif start is not None and start > bid_date and (end is None or end >= bid_date):
            nxt.append(h)
        else:
            return None
    if not expired or not nxt:
        return None
    return (max(expired, key=lambda h: h.get("cycle_end") or h["valid_until"]),
            min(nxt, key=lambda h: h.get("initial") or h["issued"]))


def same_standard(held: str | None, required: str) -> bool:
    """'ISO 20000' without a part number is met by the certifiable part 'ISO/IEC 20000-1'; a part that is named must
    be the one held ('20000-1' is not '20000-2')."""
    return held == required or ("-" not in required and (held or "").split("-")[0] == required)


def certificate_verdict(required_family: str, required_version: str | None, held: list[dict[str, Any]],
                        bid_date: date) -> dict[str, Any]:
    """``held``: [{family, version, valid_until (date|None), issued (date|None), cycle_end (date|None), ...}].
    ``valid_until`` is the audit / expiry date of that edition, ``cycle_end`` the recertification date.

    Returns {verdict, explanation, chosen (held item or None), notes, noncompliance (held items)}.
    """
    same = [h for h in held if same_standard(h.get("family"), required_family)]
    if not same:
        return {"verdict": UTV, "explanation": f"no {required_family} certificate found", "chosen": None, "notes": [],
                "noncompliance": []}

    def acceptable(h: dict[str, Any]) -> tuple[bool, str | None]:
        if not required_version or h.get("version") == required_version:
            return True, None
        sup = SUPERSEDES.get((required_family, required_version), {}).get(h.get("version") or "")
        if sup and sup[0] <= bid_date:
            return True, f"holds :{h['version']}, which supersedes the required :{required_version} ({sup[1]})"
        if (h.get("version") or "") > required_version:
            return False, f"holds the newer :{h['version']} (required :{required_version}); buyer must accept the newer version"
        return False, f"holds the older :{h.get('version')} (required :{required_version})"

    def valid(h: dict[str, Any]) -> bool | None:
        end = h.get("valid_until")
        return None if end is None else end >= bid_date

    def later_edition(h: dict[str, Any]) -> bool:
        """Issued after the bid date, and its certification cycle (date of initial registration) did not start by
        then: not in force on the bid date. A re-print of a running cycle ('Date of initial registration' earlier)
        was in force."""
        if h.get("initial") and h["initial"] <= bid_date:
            return False
        return bool(h.get("issued") and h["issued"] > bid_date)

    def printed_later(h: dict[str, Any]) -> bool:
        """This copy did not exist on the bid date: it cannot have been in the bid."""
        return bool(h.get("issued") and h["issued"] > bid_date)

    # the latest copy issued on or before the bid date comes before every later one, however good the later one looks
    ranked = sorted(same, key=lambda h: (valid(h) is not True, printed_later(h), later_edition(h), not acceptable(h)[0],
                                         -(h.get("issued") or date.min).toordinal()))
    best = ranked[0]
    if valid(best) and printed_later(best):  # every valid copy was issued after the bid: the first of them is named
        best = min((h for h in same if valid(h) and not later_edition(h) and acceptable(h)[0]), key=lambda h: h["issued"], default=best)
    gap = certificate_gap(same, bid_date)
    if gap:
        # PMS holds the whole sequence: one lapsed before the bid date, the next began after it, nothing in between
        # and every date known. Still no refusal (rule 14): an extension or a renewal may be missing from PMS; both dates are named.
        old, nxt = gap
        start = nxt.get("initial") or nxt.get("issued")
        return {"verdict": UTV, "explanation": f"{required_family} certificate {old.get('certificate_number') or ''} "
                f"expired on {(old.get('cycle_end') or old['valid_until']).isoformat()}, before the bid date {bid_date.isoformat()}, and the next "
                f"one {nxt.get('certificate_number') or ''} is dated {start.isoformat()}, after it; PMS holds both and "
                f"nothing in between, so no {required_family} certificate in force on the bid date is shown; an extension or a renewal may be missing from PMS",
                "chosen": nxt, "notes": [], "noncompliance": [], "lapse": gap}
    if valid(best) and later_edition(best):
        # first issued after the bid date and no initial registration on/before it: nothing shows a certificate in
        # force on the bid date. That is missing proof, not non-compliance and not a partial match.
        return {"verdict": UTV, "explanation": f"{required_family}:{best.get('version')} certificate in PMS was "
                f"issued on {best['issued'].isoformat()}, after the bid date {bid_date.isoformat()}, and shows no "
                "initial registration on or before it; no certificate in force on the bid date is in PMS",
                "chosen": best, "notes": [], "noncompliance": [], "later_edition": True}
    ok_version, version_note = acceptable(best)
    is_valid = valid(best)
    notes = [version_note] if version_note else []
    if is_valid:
        before = [h for h in same if h is not best and h.get("certificate_number") == best.get("certificate_number")
                  and h.get("valid_until") and h.get("issued") and h["issued"] <= bid_date]
        if printed_later(best) and before:
            # PMS holds the copy of the bid date and it had run out; the next was printed after the bid
            ran = max(h["valid_until"] for h in before)
            return {"verdict": PARTIAL, "explanation": f"{required_family} certificate {best.get('certificate_number') or ''}: the copy "
                    f"in force before the bid date ran to {ran.isoformat()}; the next is dated {best['issued'].isoformat()}, after the "
                    f"bid date {bid_date.isoformat()}: whether the audit was passed in time is not shown", "chosen": best, "notes": notes,
                    "noncompliance": []}
        if printed_later(best):
            notes.append(f"the copy in PMS was printed on {best['issued'].isoformat()}, after the bid date; it states the registration "
                         f"since {best['initial'].isoformat() if best.get('initial') else 'an earlier date'}: attach the copy that was in force "
                         "on the bid date")
    if is_valid is False:
        running = [h for h in same if (h.get("cycle_end") or h["valid_until"]) >= bid_date]
        if running:
            # its audit / expiry date has passed but not its three-year cycle: only a later edition shows the audit passed
            h = max(running, key=lambda h: h["valid_until"])
            return {"verdict": UTV, "explanation": f"{required_family} certificate {h.get('certificate_number') or ''} was "
                    f"to be audited (or expired) by {h['valid_until'].isoformat()}, before the bid date "
                    f"{bid_date.isoformat()}, and PMS holds no later edition of it", "chosen": h, "notes": notes,
                    "noncompliance": [], "later_edition": True}
        if all(valid(h) is False for h in same):
            ran = max(h["valid_until"] for h in same)  # a renewal may be missing from PMS: missing proof, no proof of failing (rule 14)
            return {"verdict": UTV, "explanation": f"the {required_family} certificate on file expired on {ran.isoformat()}, before the bid date {bid_date.isoformat()}; a renewal may be missing from PMS",
                    "chosen": best, "notes": notes, "noncompliance": [], "expired": True}
    if is_valid is None:
        return {"verdict": PARTIAL, "explanation": f"{required_family}:{best.get('version')} certificate held but its "
                "validity on the bid date is not shown on the certificate", "chosen": best, "notes": notes,
                "noncompliance": []}
    if ok_version and printed_later(best):  # renewed or assessed papers must themselves be dated by the bid (rule 14)
        return {"verdict": PARTIAL, "explanation": f"{required_family}:{best.get('version')} valid until {best['valid_until'].isoformat()}, but the certificate in PMS is dated "
                f"{best['issued'].isoformat()}, after the bid date {bid_date.isoformat()}", "chosen": best, "notes": notes, "noncompliance": []}
    if ok_version:
        replaced = f", the edition that replaced {required_family}:{required_version}: that one can no longer be certified" if version_note else ""
        return {"verdict": MEETS, "explanation": f"{required_family}:{best.get('version')} valid until "
                f"{best['valid_until'].isoformat()} (bid date {bid_date.isoformat()}){replaced}", "chosen": best,
                "notes": notes, "noncompliance": []}
    return {"verdict": PARTIAL, "explanation": f"{required_family} certificate valid on the bid date but version "
            f"differs", "chosen": best, "notes": notes, "noncompliance": []}


def turnover_verdict(window: list[str], threshold: float, average: bool, certs: list[dict[str, Any]],
                     any_year: bool = False) -> dict[str, Any]:
    """``certs``: [{name, issued (date|None), values: {fy: amount}, ev: {fy: evidence id}}].

    Picks one certificate that covers the exact window when there is one; otherwise combines FYs across
    certificates (newest certificate wins per FY) and says so. Returns {verdict, explanation, evidence_ids,
    noncompliance, notes, gaps, fixable, values}.
    """
    out: dict[str, Any] = {"notes": [], "gaps": [], "fixable": [], "evidence_ids": [], "noncompliance": []}
    if not window:
        out.update(verdict=UTV, explanation="the FY window could not be determined from the requirement")
        return out
    exact = [c for c in certs if set(window) <= set(c["values"])]
    exact.sort(key=lambda c: (set(c["values"]) != set(window), -(c.get("issued") or date.min).toordinal()))
    values: dict[str, float] = {}
    ev: dict[str, str] = {}
    if exact:
        chosen = exact[0]
        values = {fy: chosen["values"][fy] for fy in window}
        ev = {fy: chosen["ev"][fy] for fy in window}
        source = f"one CA certificate covers the exact window ({chosen['name']})"
    else:
        for c in sorted(certs, key=lambda c: (c.get("issued") or date.min)):
            for fy in window:
                if fy in c["values"]:
                    values[fy], ev[fy] = c["values"][fy], c["ev"][fy]
        source = "no single certificate covers the window; years combined across certificates"
        if values:
            out["fixable"].append(f"ask the CA for one certificate covering FY {window[0]} to {window[-1]}")
    for c in certs:  # the same FY with different amounts in two certificates
        for fy, amount in c["values"].items():
            if fy in values and abs(amount - values[fy]) > max(1, 0.005 * abs(values[fy])):  # a figure rounded to lakhs or crores is no difference
                out["notes"].append(f"FY {fy}: {c['name']} shows {amount:,.0f}, the figure used is {values[fy]:,.0f}")
    out["values"] = values
    out["evidence_ids"] = [ev[fy] for fy in window if fy in ev]
    missing = [fy for fy in window if fy not in values]
    lakh = lambda v: f"₹{v / 1e5:,.2f} lakh"  # noqa: E731
    if missing and not values:
        out.update(verdict=UTV, explanation=f"no turnover figures found for FY {', '.join(window)}")
        out["gaps"].append(f"turnover for FY {', '.join(window)} not found in PMS")
        out["fixable"].append(f"CA certificate for FY {window[0]} to {window[-1]}")
        return out
    if missing and any_year and any(v >= threshold for v in values.values()):
        good = [fy for fy, v in values.items() if v >= threshold]
        out.update(verdict=MEETS, explanation=f"FY {', '.join(good)} >= {lakh(threshold)} (any one year is enough); "
                   f"{source}")
        return out
    if missing:
        shown = ", ".join(f"{fy}: {lakh(v)}" for fy, v in values.items())
        all_above = all(v >= threshold for v in values.values())
        out.update(verdict=PARTIAL if all_above else UTV,
                   explanation=f"turnover shown only for FY {', '.join(values)} ({shown}); FY {', '.join(missing)} "
                               f"not evidenced")
        out["gaps"].append(f"FY {', '.join(missing)} turnover not in any CA certificate in PMS")
        out["fixable"].append(f"CA certificate covering FY {', '.join(missing)}")
        return out
    shown = ", ".join(f"{fy}: {lakh(values[fy])}" for fy in window)
    if average:
        avg = sum(values[fy] for fy in window) / len(window)
        if avg >= threshold:
            out.update(verdict=MEETS, explanation=f"average {lakh(avg)} >= {lakh(threshold)} ({shown}); {source}")
        else:
            out.update(verdict=DNM, explanation=f"average {lakh(avg)} < {lakh(threshold)} ({shown})",
                       noncompliance=list(out["evidence_ids"]))
        out["values"]["average"] = avg
    elif any_year:  # 'in any one of the last three years'
        good = [fy for fy in window if values[fy] >= threshold]
        if good:
            out.update(verdict=MEETS, explanation=f"FY {', '.join(good)} >= {lakh(threshold)} (any one year is "
                       f"enough; {shown}); {source}")
        else:
            out.update(verdict=DNM, explanation=f"no year reaches {lakh(threshold)} ({shown})",
                       noncompliance=list(out["evidence_ids"]))
    else:
        low = [fy for fy in window if values[fy] < threshold]
        if not low:
            out.update(verdict=MEETS, explanation=f"every year >= {lakh(threshold)} ({shown}); {source}")
        else:
            out.update(verdict=DNM, explanation=f"FY {', '.join(low)} below {lakh(threshold)} ({shown})",
                       noncompliance=[ev[fy] for fy in low])
    if not exact:
        out["notes"].append(source)
    return out


def gstin_pan_consistent(gstin: str, pan: str) -> bool:
    return len(gstin) == 15 and gstin[2:12] == pan


def id_variants(canonical: str, mentions: list[dict[str, Any]], kind: str) -> list[str]:
    """Flags for every place an ID is printed differently from the issuing authority's certificate."""
    flags = []
    seen = set()
    for m in mentions:
        value = m["value"]
        if value == canonical or (kind == "CIN" and value[1:] == canonical[1:]):
            continue
        key = (value, m.get("file_name"))
        if key in seen:
            continue
        seen.add(key)
        flags.append(f"{kind} printed as {value} in {m.get('file_name')} p.{m.get('page')} ({m.get('where', 'letterhead')}) "
                     f"differs from {canonical} on the issuing authority's certificate")
    return flags
