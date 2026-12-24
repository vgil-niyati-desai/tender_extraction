"""Technical scoring of a tender: row type (items.py) -> marking scheme (scheme.py) -> evidence through the PQ matcher
(evidence.py) -> marks, computed here in code.

Every row's maximum is split into four figures that always add up to it:
  proven         evidence passes every condition of the row
  possible       more marks if the papers named in `to_get` are found, or the buyer accepts what is named there
  needs_person   the tender leaves the marks to people (demo, CVs, visits ...) or prints no rule that gives a number
  not_available  a check ran and PMS shows nothing that would earn them
The evidence check runs whether or not the marks can be calculated.
"""
from __future__ import annotations

import json
import re
import time
from datetime import datetime
from itertools import combinations
from pathlib import Path
from typing import Any

from backend.app.qualify import amounts as A
from backend.app.qualify import checks as C
from backend.app.qualify import experience as X
from backend.app.qualify import link
from backend.app.qualify import patterns as P
from backend.app.qualify import periods as R
from backend.app.qualify.context import Ctx
from backend.app.qualify.llm import QualifyLLM
from backend.app.qualify.pms_client import ReadOnlyPMS
from backend.app.qualify.yearly import mode_of

from . import evidence as E
from . import items as I
from . import lists as L
from . import reading
from . import scheme as S
from . import stand, whole_row
from . import whole_row

SCHEMA = "qualify_tq/2"
CR = 1e7
_REUSE = re.compile(r"over\s+and\s+above|in\s+addition\s+to\s+the\s+projects?\s+(?:submitted|used)|other\s+than\s+the\s+projects?\s+"
                    r"(?:submitted|used)\s+for|not\s+(?:be\s+)?(?:counted|considered)\s+again", re.I)
_THIRD_TOO = re.compile(r"certificates?\s+(?:of|from)\s+(?:the\s+|both\s+)?(?:OEMs?\s+(?:and|&)\s+(?:the\s+)?(?:integrator|bidder|SI)|"
                        r"(?:integrator|bidder|SI)\s+(?:and|&)\s+(?:the\s+)?OEMs?)\b", re.I)
_BOTH_PROJECTS = re.compile(r"\b(?:both|two|2)\s+(?:the\s+|of\s+the\s+)?projects?\b", re.I)
_SUM_VALUE = re.compile(r"\b(?:cumulative|total|aggregate|combined)\s+(?:order\s+|contract\s+|project\s+)?value\b", re.I)
_QUALIFIED_STAFF = re.compile(r"(?i:technical|qualified|certified|engineer|professional|degree|graduate|PMP|ITIL|\bOCP\b)|\bIT\b")  # 'It is yes/no' is no IT staff


class Result:
    """What the evidence says for one row: a proven and a possible number (or units), and what is still open."""

    def __init__(self) -> None:
        self.units: list[dict[str, Any]] = []
        self.proven_marks: float | None = None  # None: the marks cannot be calculated
        self.possible_total: float | None = None  # proven + possible
        self.evidence_verdict: str | None = None
        self.notes: list[str] = []
        self.open: list[str] = []
        self.review: list[str] = []
        self.pq: list[dict[str, Any]] = []
        self.rejected: list[str] = []
        self.basis: str | None = None
        self.stood = False  # stand.py looked at the row and lets it stand; without that nothing in it is proven
        self.past: list[dict[str, Any]] = []  # PQ's answers about past work
        self.questions: list[str] = []  # the PQ category of each question asked: the kinds of condition in this row
        self.field = False  # a years row that names a line of work
        self.word: dict[str, Any] | None = None  # the row's last word as stand.py gave it; None: not asked, nothing was to be proven
        self.measured: list[str] = []  # words and figures of the row a check used without asking PQ
        self.below_lowest = False
        self.person_reason: str | None = None

    def ask(self, ctx: Ctx, item: dict[str, Any], requirement: str, category: str, **kw: Any) -> dict[str, Any]:
        """Put a question to PQ and remember its words: what no question holds was not checked (stand.by_words)."""
        if not category.startswith("experience"):  # of past work only what was looked at counts as asked (take)
            self.measured.append(requirement)
        self.questions.append(category)
        return E.ask_pq(ctx, item, requirement, category, **kw)

    def take(self, v: dict[str, Any]) -> dict[str, Any]:
        """Keep PQ's own verdict and reasons for the reader."""
        self.pq.append({**({"without_last_word": True} if v.get("without_last_word") else {}), "id": v["id"], "requirement": v.get("requirement"), "check_types": v.get("check_types"),
                        "verdict": v["verdict"], "parts": [{k: p.get(k) for k in ("part", "check_type", "verdict", "explanation")}
                                                           | ({"attributes": p["attributes"], "assessments": [
                                                               {k: a.get(k) for k in ("project", "status", "work_type", "client_type",
                                                                "shows", "missing", "caveats", "judge_reason", "open_conditions")}
                                                               for a in p["assessments"]]} if p.get("assessments") else {})
                                                           for p in v["parts"]],
                        "readings": next((t.get("judge_readings") for t in (v.get("trace") or {}).get("parts") or []
                                          if t.get("judge_readings")), None)})
        self.review += v.get("review_reasons") or []
        if any(p.get("check_type") in E._EXP for p in v.get("parts") or []):
            self.past.append(v)
        return v


def _count(units: list[dict[str, Any]], *status: str) -> int:
    return sum(1 for u in units if u["status"] in status)


def _most(s: dict[str, Any], value: float | None) -> float:
    """The highest marks a number may earn: where the tender prints two slabs for it, the certain marks are the lower and these the higher (S.marks_range)."""
    return S.marks_range(s, value)[1] if value is not None and s.get("readable") else 0.0


def _set(r: Result, proven: float, total: float) -> None:
    r.proven_marks, r.possible_total = proven, max(proven, total)


# ---------------------------------------------------------------- one function per type


def experience(ctx: Ctx, item: dict[str, Any], s: dict[str, Any]) -> Result:
    r = Result()
    text = E.conditions(item)
    # a row that counts projects, clients or states keeps its own sentence: the list is then one condition of each project
    counts_work = s["kind"] == "compound" or s.get("measure") in ("projects", "clients", "states", "rupees")
    listed = None if counts_work else L.read(str(item.get("title") or ""), str(item.get("description") or item.get("source_quote") or ""),
                                             ctx.llm, item["id"])
    if listed is None and s["kind"] == "named" and len(s["bands"]) >= 2:  # things that each have marks of their own
        listed = {"things": [b["label"] for b in s["bands"]], "asked": None, "source": "scheme"}
    if listed:
        return _listed(ctx, item, s, listed, r)
    options = [o["value"] for b in s["bands"] for o in b.get("options") or []]
    by_value = s.get("measure") == "rupees" and s["kind"] in ("bands", "all_or_nothing", "proportional")
    lows = [b["lo"] for b in s["bands"]] if by_value and s["kind"] == "bands" else []
    floor = min(options) if options else min(lows) if lows and all(lows) else s.get("target") if by_value else None
    v = r.ask(ctx, E.with_search_words(item, text, ctx.tender), E.experience_requirement(text, s, floor, ctx.tender), "experience_similar_works")
    clients = s.get("measure") == "clients"
    r.units, r.rejected = E.project_units(ctx, v, count_clients=clients, want_value=by_value or bool(options))
    r.take(v)
    r.evidence_verdict = I.PARTIAL if r.units and v["verdict"] in (I.UTV, I.MEETS) and not _count(r.units, E.PROVEN) else v["verdict"]
    proven_n = _count(r.units, E.PROVEN)
    if proven_n:  # how many the row asks for at most: '1 of 2' is a part proven (DECISIONS 1), whatever PQ said of one project
        need = S.top_need(s) if s.get("measure") in ("projects", "clients") else None
        r.evidence_verdict = I.MEETS if proven_n >= (need or 1) and v["verdict"] in (I.MEETS, I.UTV) else I.PARTIAL
        if need and proven_n < need:
            r.notes.append(f"{proven_n} of the {need:g} {s['measure']} the row gives full marks for are proven")
    if not r.units and any(p.get("check_type") in E._EXP and p.get("assessments") for p in v["parts"]):
        r.evidence_verdict = I.UTV  # PQ accepted a project that did not stand here (unpaid, another kind of client ...): nothing is left
    if not r.units:
        r.notes.append(next((p["explanation"][:400] for p in v["parts"] if p.get("check_type") in E._EXP), v["explanation"][:400]))
    minimum = E.S.bounds(m.group(1)) if (m := re.search(
        r"value\s*((?:>=|of\s+(?:at\s+least|minimum|not\s+less\s+than)|not\s+less\s+than)\s*(?:Rs\.?|INR)?\s*[\d.,]+\s*(?:crores?|cr|lakhs?|lacs?))",
        S.normalise(text), re.I)) else None
    if minimum and minimum.get("lo"):  # a minimum reached only with tax included is not proven
        for u in r.units:
            if u["status"] == E.PROVEN and u["value_without_tax"] < minimum["lo"] <= u["value_any"]:
                u.update(status=E.POSSIBLE, to_get=f"the value of {u['unit']} without tax",
                         why=u["why"] + [f"reaches ₹{minimum['lo'] / CR:g} Cr only with tax included, or tax is not stated"])
    if _REUSE.search(text) and _count(r.units, E.PROVEN):
        u = min((u for u in r.units if u["status"] == E.PROVEN), key=lambda u: u["value_without_tax"])
        u.update(status=E.POSSIBLE, to_get="which project the bid uses for eligibility",
                 why=u["why"] + ["the row excludes the project submitted for eligibility; which one that is, is not known"])
    proven = [u for u in r.units if u["status"] == E.PROVEN]
    if s["kind"] == "person":
        return r
    if s["kind"] == "compound":
        pm, r.basis = S.compound_marks(s, [u["value_without_tax"] for u in proven])
        am, _ = S.compound_marks(s, [max(u["value_any"], u["value_without_tax"]) for u in r.units])
        _set(r, pm, am)
        return r
    if by_value:
        total = _SUM_VALUE.search(f"{item.get('title')} {item.get('description')}")

        def marks(units: list[dict[str, Any]], key: str, of=S.marks_for) -> float:
            vals = [u[key] for u in units]
            if total:
                return of(s, sum(vals)) if vals else 0.0
            # an order whose value is not shown still earns what the lowest open-ended slab gives any order
            return max((of(s, v if v else 1.0) for v in vals), default=0.0)
        _set(r, marks(proven, "value_without_tax"), max(marks(r.units, "value_any", _most), marks(r.units, "value_without_tax", _most)))
        r.basis = "; ".join(f"{u['unit']}: ₹{u['value_any'] / CR:.2f} Cr" for u in proven) or None
        return r
    if s.get("measure") == "states":
        ps = {x for u in proven for x in u["states"][:1]}
        extra = {x for u in r.units for x in u["states"][:1]} | {f"?{i}" for i, u in enumerate(r.units) if not u["states"]}
        _set(r, S.marks_for(s, len(ps)), _most(s, len(ps | extra)))
        r.basis = f"{len(ps)} state(s): {', '.join(sorted(ps))}" if ps else None
        return r
    counted = s.get("measure") in ("projects", "clients") or (s["kind"] == "all_or_nothing" and not s.get("target")) or \
        s.get("measure") is None
    if not counted:
        r.person_reason = f"the marks count {_noun(s)}, which no check of past documents counts"
        return r
    if s["kind"] in ("proportional", "bands", "per_unit", "base_increment", "all_or_nothing"):
        _set(r, S.marks_for(s, len(proven)) if proven else 0.0, _most(s, len(r.units)) if r.units else 0.0)
        r.basis = f"{len(proven)} {'client(s)' if clients else 'project(s)'} proven" if proven else None
    return r


def _noun(s: dict[str, Any]) -> str:
    return {"scale": "something inside a project (users, modules, reports ...)", "percent": "a percentage",
            "employees": "people"}.get(str(s.get("measure")), str(s.get("measure") or "something the row does not name"))


_ONE_PROJECT = re.compile(r"\b(?:(?:a\s+)?single|the\s+same|(?:in|within|under|by|through|from)\s+(?:any\s+)?one(?:\s+single)?)\s+(?:such\s+)?(?:project|work\s+order|purchase\s+order|order|contract|assignment|client|bank|installation)\b", re.I)


def _listed(ctx: Ctx, item: dict[str, Any], s: dict[str, Any], listed: dict[str, Any], r: Result) -> Result:
    """Marks for a list of things: all of them, each on its own, or how many of them one project covers. PQ reads the
    list as alternatives and records, with quoted words, which of them each project shows."""
    things = listed["things"]
    r.measured += [*things, "module modules service services item items system systems channel channels"]  # asked under their short names
    short = {t: E.short_name(t) for t in things} if s["kind"] != "named" else {t: t for t in things}
    if len(set(short.values())) < len(things):
        short = {t: t for t in things}
    asked = L.question(listed, short) if listed["asked"] else E.list_requirement(str(item.get("title") or ""), list(short.values()))
    parent = str(item.get("_parent_text") or "").strip()
    v = r.ask(ctx, item, f"{parent.rstrip('.')}. {asked}" if parent else asked, "experience_similar_works")
    r.notes.append(f"asked as a list ({listed['source']}): {asked}")
    units, r.rejected = E.project_units(ctx, v, count_clients=False, printed_list=True)
    r.take(v)
    clean = {re.sub(r"\W+", " ", x.lower()).strip(): t for t, x in short.items()}

    def shown(us: list[dict[str, Any]], key: str = "shown_items") -> set[str]:
        got = {x for u in us for x in (u.get(key) if u.get(key) is not None else u["shown_items"])}
        return {clean.get(re.sub(r"\W+", " ", x.lower()).strip(), x) for x in got} & set(things)
    proven_units = [u for u in units if u["status"] == E.PROVEN]
    have, could = shown(proven_units, "proven_items"), shown(units)
    if _ONE_PROJECT.search(f"{item.get('title')} {item.get('description')}"):  # 'all modules in a single project': two projects do not make it together
        have = max((shown([u], "proven_items") for u in proven_units), key=len, default=set())
        could = max((shown([u]) for u in units), key=len, default=set()) | have
    missing = [t for t in things if t not in could]
    r.units = units
    r.evidence_verdict = I.MEETS if have == set(things) else I.PARTIAL if could else I.UTV
    r.notes.append(f"shown on finished work: {', '.join(t for t in things if t in have) or 'none'}; only on orders or in part: "
                   f"{', '.join(t for t in things if t in could - have) or 'none'}; not in PMS: {', '.join(missing) or 'none'}")
    if s["kind"] == "named":
        mk = {b["label"]: b["marks"] for b in s["bands"]}
        pick = max if s.get("alternatives") else sum
        _set(r, min(pick([mk[t] for t in things if t in have] or [0.0]), s["max_marks"]),
             min(pick([mk[t] for t in things if t in could] or [0.0]), s["max_marks"]))
    elif s.get("measure") == "scale" and s["kind"] == "bands":  # how many of the listed modules one project (or both) covers
        def best(us: list[dict[str, Any]], key: str = "shown_items") -> int:
            sets = [shown([u], key) for u in us]
            if _BOTH_PROJECTS.search(str(item.get("description") or "")):
                return max((len(a & b) for a, b in combinations(sets, 2)), default=0)
            return max((len(x) for x in sets), default=0)
        n, m = best(proven_units, "proven_items"), best(units)
        _set(r, S.marks_for(s, n) if n else 0.0, max((_most(s, k) for k in range(1, m + 1)), default=0.0))
        r.basis = f"{n} of the listed modules proven, {m} with the orders" if m else None
        r.evidence_verdict = None
    elif s["kind"] == "all_or_nothing":
        _set(r, s["max_marks"] if have == set(things) else 0.0, s["max_marks"] if not missing else 0.0)
        if missing:
            r.open.append(f"the row asks for all of them; nothing in PMS shows {', '.join(missing)}")
    elif s["kind"] == "proportional":
        _set(r, round(s["max_marks"] * len(have) / len(things), 2), round(s["max_marks"] * len(could) / len(things), 2))
    return r


def _all_of(cond: str) -> list[str]:
    """The certificates of a condition that each must be held: 'ISO 9001 and ISO 27001', 'ISO 9001, 27001 & CMMI Level 3'. A choice ('A or B', 'A / B') stays one entry; [] when there is no
    more than one to show."""
    text = re.sub(r"(ISO\s*(?:/\s*IEC\s*)?\d{4,5}(?:\s*:\s*\d{4})?(?:\s*(?:,|&|and|or|/)\s*(?:ISO\s*)?\d{4,5}\b)+)",
                  lambda m: re.sub(r"(?<![\d:])(?<!ISO )(?<!IEC )(\d{4,5})\b(?!\s*ISO)", r"ISO \1", re.sub(r"ISO\s*(?:/\s*IEC\s*)?", "", m.group(1), flags=re.I)), cond, flags=re.I)
    found = [m.span() for m in E._CERT_TOKEN.finditer(text)]
    groups: list[list[str]] = []
    mixed = any(re.search(r"\bor\b", text[a[1]:b[0]], re.I) for a, b in zip(found, found[1:])) and not any(
        re.search(r"\band\b|&", text[a[1]:b[0]], re.I) for a, b in zip(found, found[1:]))  # 'A, B or C': the comma is an 'or' too
    for n, (a, b) in enumerate(found):
        between = text[found[n - 1][1]:a] if n else ""
        choice = n and (re.search(r"\bor\b|/", between, re.I) or mixed or re.search(r"\bany\s+(?:one|1)\b|\beither\b", text, re.I))
        (groups[-1].append if choice else lambda x: groups.append([x]))(" ".join(text[a:b].split()))
    out: dict[str, str] = {}
    for g in groups:  # 'ISO 9001, ISO 9001:2015': one certificate in two spellings
        key = " or ".join(sorted({E.certificate_family(c) for c in g}))
        out[key] = max(out.get(key, ""), " or ".join(dict.fromkeys(g)), key=len)
    return list(out.values()) if len(out) > 1 else []


def certification(ctx: Ctx, item: dict[str, Any], s: dict[str, Any]) -> Result:
    r = Result()
    title, body = str(item.get("title") or ""), str(item.get("description") or "")
    whole = f"{title}. {body}"
    if re.search(r"\bCMMI?\b", whole) and s["kind"] == "all_or_nothing" and s.get("target") and \
            str(int(s["target"])) in re.findall(r"\bLev\w*\.?\s*[-:]?\s*(\d)", whole, re.I):
        s = {**s, "target": None, "measure": None}  # 'Level 3' is a grade, not three certificates
    if s["kind"] == "named":
        r.units = [E.cert_unit(ctx, item, b["label"], n, b["marks"]) for n, b in enumerate(s["bands"], 1)]
    elif s.get("measure") == "certificates" and s["kind"] in ("bands", "per_unit", "proportional", "base_increment") or \
            s.get("target") and s.get("measure") == "certificates":
        r.measured.append(f"{S.top_need(s) or ''}".removesuffix(".0"))
        for n, (name, asked) in enumerate(E.held_certificates(ctx, whole), 1):
            u = E.cert_unit(ctx, item, name, n)
            if not asked and u["status"] == E.PROVEN:
                u.update(status=E.POSSIBLE, to_get=f"the buyer's word that {name} counts for this row",
                         why=u["why"] + ["the row does not name this certificate; it may or may not count it"])
            if asked or u["status"] != "not shown":
                r.units.append(u)
    else:
        cond = s.get("condition") or I.strip_marking(whole) or title
        r.measured += [m.group(0) for m in E._CERT_TOKEN.finditer(cond)]  # each of them is tried
        named = [m.group(0) for m in E._CERT_TOKEN.finditer(cond)] or [m.group(0) for m in E._CERT_TOKEN.finditer(title)]
        if s["kind"] == "person" and not named:
            generic = [k for k in ("ISO", "CMMI") if re.search(rf"\b{k}\b", whole)]
            named = [n for n, _ in E.held_certificates(ctx, "")] if generic else []
        every = max((_all_of(cond), _all_of(title), _all_of(I.strip_marking(body)), _all_of(body)), key=len)
        if every:  # joined by 'and': each one is asked for, and only all of them meet the row
            r.units = [E.cert_unit(ctx, item, name, n) for n, name in enumerate(every, 1)]
        elif s["kind"] == "person" and named:
            r.units = [E.cert_unit(ctx, item, name, n) for n, name in enumerate(dict.fromkeys(named), 1)]
        else:
            r.units = [E.cert_unit(ctx, item, cond if E._CERT_TOKEN.search(cond) or not E._CERT_TOKEN.search(title) else title, 1)]
    if _THIRD_TOO.search(whole):  # 'certificates of OEM and integrator': the bidder's own certificates are only its half
        for u in r.units:
            if u["status"] == E.PROVEN:
                u.update(status=E.POSSIBLE, to_get="the product maker's own certificates",
                         why=u["why"] + ["the row also asks for the product maker's certificates, which are not the bidder's"])
    for u in r.units:
        r.review += u.pop("needs_review", [])
    p, m = _count(r.units, E.PROVEN), _count(r.units, E.PROVEN, E.POSSIBLE)
    r.evidence_verdict = I.MEETS if r.units and p == len(r.units) else I.PARTIAL if m else I.UTV
    if s["kind"] == "person":
        return r
    if s["kind"] == "named":
        pick = max if s.get("alternatives") else sum
        _set(r, min(pick([u["marks"] for u in r.units if u["status"] == E.PROVEN] or [0.0]), s["max_marks"]),
             min(pick([u["marks"] for u in r.units if u["status"] in (E.PROVEN, E.POSSIBLE)] or [0.0]), s["max_marks"]))
    else:
        one = s["kind"] == "all_or_nothing" and s.get("measure") != "certificates"  # 'Level 3' is no count of certificates
        full = {**s, "target": None} if one else s
        whole_p, whole_m = (p == len(r.units), m == len(r.units)) if one and len(r.units) > 1 else (p, m)  # all or nothing: all of them
        _set(r, S.marks_for(full, p) if whole_p else 0.0, _most(full, m) if whole_m else 0.0)
    r.basis = f"{p} certificate(s) in force on the bid date" if p else None
    return r


def _without_slabs(text: str, s: dict[str, Any]) -> str:
    """The row without the printed labels of its marks slabs ('5 to 15 Crores - 3 points'): only where the label's own marks follow it. The same amount beside the words net worth stays."""
    for b in s.get("bands") or []:
        label = re.sub(r"^.*[A-Za-z]\s*[:\u2013\u2014-]\s*(?=(?:Rs\.?\s*|INR\s*|[<>=\u2265\u2264]\s*)*\d)", "", str(b.get("label") or ""), flags=re.S)  # 'with positive net worth: 5 crore' is the slab '5 crore'
        words = re.findall(r"[A-Za-z]+|\d+(?:\.\d+)?|[<>=\u2265\u2264]+", label)
        if words:
            text = re.sub(r"(?<![\w.])" + r"[\s.,]*".join(map(re.escape, words)) + r"(?!\w)(?=[\s.:=)\u2013\u2014-]*\d+(?:\.\d+)?\s*(?:marks?|points?|pts)\b)", " ", text, flags=re.I)
    return text


def turnover(ctx: Ctx, item: dict[str, Any], s: dict[str, Any]) -> Result:
    r = Result()
    text = f"{item.get('title') or ''}. {item.get('description') or ''} {item.get('evidence_required') or ''}"
    t = E.turnover(ctx, item, s, text)
    r.open += t["open"]
    r.notes.append(f"financial years: {t['period_how']}")
    r.measured += [str(t.get("segment") or ""), " ".join(t["fys"]), str(t["period_how"]), *E.period_words(text)]
    if t.get("net_worth"):  # 'turnover with positive net worth' was asked beside it (evidence.turnover)
        r.measured.append("positive net worth")
        r.questions.append("net_worth")
        printed = _without_slabs(S.normalise(text), s)  # '... with positive net worth: > 5 crores 3 points, 5 to 15 crores 3 points': a slab's amount is the turnover's
        clause = A.clause(printed, "net_worth")
        least = A.asked(clause, "net_worth").highest if clause != printed else None  # the amounts of a row that is about turnover are the turnover's
        v = r.take(r.ask(ctx, item, f"The bidder should have a net worth of not less than Rs. {least / CR:g} Crore{E.period_asked(ctx, text, 'net_worth')[0]}.", "net_worth", part=".w", ours=True)) if least else None
        if v and v["verdict"] != I.MEETS:
            t["open"].append(f"net worth of ₹{least / CR:g} Cr: {v['explanation'][:200]}")
            r.open.append(t["open"][-1])
    figures = [e for e in t["_evidence"] if (e.get("values") or {}).get("fy")]
    r.units = [{"unit": f"FY {fy}", "status": E.POSSIBLE if t["open"] else E.PROVEN, "turnover_inr": val,
                "evidence_ids": [e["id"] for e in figures if e["values"]["fy"] == fy and "net worth" not in str(e.get("fact"))],
                "why": list(t["open"]), "to_get": None} for fy, val in t["values"].items()]
    if r.units:
        r.units[0]["_evidence"] = t["_evidence"]
    m = t["measure"]
    if m is None:
        r.evidence_verdict = I.PARTIAL if t["values"] else I.UTV
        r.open.append(f"turnover for FY {', '.join(t['missing']) or 'the years asked'} not shown")
        if s["kind"] != "person":
            _set(r, 0.0, 0.0)
        return r
    r.basis = f"{t['how']} turnover ₹{m / CR:.2f} Cr over FY {', '.join(t['fys'])}"
    r.notes.append(r.basis)
    r.evidence_verdict = I.PARTIAL if t["open"] else I.MEETS
    amounts = {a.inr for a in A.asked(S.normalise(text), "turnover").values}
    if s["kind"] == "person" and amounts and m < max(amounts):
        r.evidence_verdict = I.PARTIAL
        r.open.append(f"the row prints ₹{max(amounts) / CR:g} Cr, the turnover shown is ₹{m / CR:.2f} Cr")
    elif amounts:  # the turnover shown was held against every amount the row prints
        r.measured += [f"{x / u:g}" for x in amounts if x <= m for u in (1, CR, 1e5)]
    if s["kind"] == "person":
        return r
    if s.get("measure") not in (None, "rupees"):  # 'turnover from at least 3 government clients': rupees are never held against a number of clients
        r.person_reason = f"the marks count {_noun(s)}, not the turnover alone"
        r.evidence_verdict = I.PARTIAL
        r.open.append(f"the row also counts {_noun(s)}; the turnover does not show them")
        return r
    marks = S.marks_for(s, m)
    _set(r, 0.0 if t["open"] else marks, _most(s, m))
    los = [b["lo"] for b in s["bands"] if b.get("lo") is not None and b["marks"] > 0] or [s.get("target") or 0]
    r.below_lowest = not t["open"] and m < min(los)
    if t["open"] and r.units:
        r.units[0]["to_get"] = "a statutory auditor / CA certificate that states " + (
            f"turnover from {t['segment']}" if t["segment"] else "what is open above")
    return r


def years(ctx: Ctx, item: dict[str, Any], s: dict[str, Any]) -> Result:
    """Years in a kind of work: from the first project whose own papers show it. The firm's age proves only its age."""
    r = Result()
    text = E.conditions(item)
    asked_years = max((int(n) for n in re.findall(r"\b(\d{1,2})\s*\+?\s*(?:or\s+more\s+)?(?:completed\s+|full\s+|consecutive\s+)?(?:years?|yrs?)\b", X.plain_numbers(whole_row.marks_out(item)), re.I)), default=0)
    top = S.top_need(s) or asked_years or 1  # the scheme's number, else the one the row prints
    field = E.field_of_work(text)
    r.field = bool(field)
    age_v = r.take(r.ask(ctx, item, f"The company should be in business for at least {int(top)} years.", "years_in_business",
                            part=".a", proof="", ours=True))
    inc = ctx.identity.get("incorporated")
    ref = P.reference_date(text, ctx.bid_date)[0]
    age = round((ref - inc).days / 365.25, 1) if inc and ref else None
    if not field and age and age >= asked_years:  # 'registered in India for at least 5 years': the certificate of incorporation answers all of it
        r.measured.append(text)
    by_id = E.evidence_of(age_v)
    ids = [i for p in age_v["parts"] for i in p.get("evidence_ids") or [] if i in by_id]
    proven_y = possible_y = None
    if age and ids:
        r.units.append({"unit": f"incorporated {inc.isoformat()}: {age:g} years", "years": age, "evidence_ids": ids,
                        "status": E.POSSIBLE if field or E.held_back(age_v) else E.PROVEN, "_evidence": [by_id[i] for i in ids],
                        "why": [f"the firm's age, not its years in {field}"] if field else [x for x in [E.held_back(age_v)] if x],
                        "to_get": f"its earliest work order in {field}" if field else None})
        possible_y = age
        proven_y = None if field or E.held_back(age_v) else age
    asked_of_the_field = f"The bidder should have minimum {int(top)} years of experience in {field}."
    reg = E.registered_since(ctx, field) if field and ref and E.asks_time_in_field(text) else None
    reg_y = round((ref - datetime(reg["year"], 12, 31).date()).days / 365.25, 1) if reg else 0.0
    own_software = {"unit": f"own software in the Copyright Register since {reg['year']}: {reg_y:g} years", "years": reg_y, "status": E.PROVEN, "evidence_ids": [reg["evidence"]["id"]],
                    "_evidence": [reg["evidence"]], "why": [], "to_get": None} if reg else None
    if own_software and re.search(r"\bdevelop", field, re.I) and s["kind"] in ("bands", "all_or_nothing", "per_unit") and s.get("measure") in (None, "years") and s.get("readable") and \
            S.marks_for(s, reg_y) >= s["max_marks"] - 1e-9 and reg_y >= asked_years:
        # a published program shows development, not years of support or services; for development the official register alone earns the full marks: no judge has to read sixty papers to say so again
        r.measured.append(asked_of_the_field)
        r.questions.append("experience_similar_works")
        r.units.insert(0, own_software)
        proven_y, possible_y = reg_y, max(possible_y or 0, reg_y)
        r.notes.append("the Copyright Register shows the time in this field; past projects were not read for it")
    elif field:
        v = r.take(r.ask(ctx, item, asked_of_the_field, "experience_similar_works", part=".b"))
        ev = E.evidence_of(v)
        p = next((p for p in v["parts"] if p.get("duration")), None)
        d = (p or {}).get("duration") or {}
        if d.get("years_since_first"):
            ok = d.get("anchored_on") == "match" and not E.open_conditions(v, E._EXP)
            # the years run from work that was done: the first project needs its completion paper, else the first one that has it
            units, r.rejected = E.project_units(ctx, v, count_clients=False, counts_years=True)
            done = sorted((min(str(x[0]) for x in u["dates"]), u) for u in units if u["status"] == E.PROVEN and u.get("dates")) if ok and ref else []
            if ok and d.get("first_project") not in [u["unit"] for u in units if u["status"] == E.PROVEN]:
                ok = False
                if done:
                    start, u = min(done, key=lambda x: x[0])
                    y = round((ref - datetime.fromisoformat(start).date()).days / 365.25, 1)
                    r.units.insert(0, {**u, "unit": f"{u['unit']} (from {start}): {y:g} years", "years": y, "to_get": None})
                    proven_y = y
            got = list(d.get("evidence_ids") or []) + [i for a in p["assessments"] if a["project"] == d.get("first_project")
                                                       for i in a["evidence_ids"]]
            r.units.insert(0 if ok else len(r.units), {"unit": f"{d['first_project']} (from {d['first_date']}): {d['years_since_first']:g} years",
                               "years": d["years_since_first"], "status": E.PROVEN if ok else E.POSSIBLE,
                               "evidence_ids": [i for i in got if i in ev], "_evidence": [ev[i] for i in got if i in ev],
                               "why": [] if ok else ["the earliest dated work is not shown as finished, or not fully shown"],
                               "to_get": None if ok else f"a completion certificate of {d['first_project']}"})
            proven_y = d["years_since_first"] if ok else proven_y
            possible_y = max(possible_y or 0, d["years_since_first"])
        if ref and E.asks_time_in_field(text):
            # how long the firm has been in the field (DECISIONS 8): the first dated paper that shows the activity, an order too
            starts = [(min(str(x[0]) for x in a["dates"]), a) for p_ in v["parts"] for a in p_.get("assessments") or []
                      if a["status"] in ("match", "close") and a.get("work_type") == "same" and not a.get("missing") and a.get("dates")
                      and not any(x.get("added_by_judge") for x in p_.get("attributes") or [])]
            if starts:
                start, a = min(starts, key=lambda x: x[0])
                y = round((ref - datetime.fromisoformat(start).date()).days / 365.25, 1)
                if y > (proven_y or 0):
                    got = [i for i in a["evidence_ids"] + a["date_evidence_ids"] if i in ev]
                    r.units = [u for u in r.units if a["project"] not in u["unit"]]
                    r.units.insert(0, {"unit": f"{a['project']} (from {start}): {y:g} years", "years": y, "status": E.PROVEN, "evidence_ids": got,
                                       "_evidence": [ev[i] for i in got], "why": ["the paper shows when the activity began; it need not show finished work"], "to_get": None})
                    proven_y = y
            if own_software and reg_y > (proven_y or 0):
                r.units.insert(0, own_software)
                proven_y = reg_y
            possible_y = max(possible_y or 0, proven_y or 0) or None
    if s["kind"] != "person" and s.get("measure") in (None, "years"):
        full = bool(proven_y) and S.marks_for(s, proven_y) >= s["max_marks"] - 1e-9
    else:  # the scheme could not be read: the longest time the row prints
        printed = [int(x) for x in re.findall(r"\b(\d{1,2})\s*\+?\s*(?:years?|yrs?)\b", f"{item.get('title')} {item.get('description')}", re.I) if int(x) <= 40]
        full = bool(proven_y) and proven_y >= max(printed, default=0)
    r.evidence_verdict = I.MEETS if full else I.PARTIAL if possible_y else I.UTV
    least = min([b["lo"] for b in s.get("bands") or [] if b.get("lo") is not None and b["marks"] > 0] or [S.top_need(s) or asked_years])
    if not field and age and s["kind"] in ("bands", "all_or_nothing") and s.get("measure") in (None, "years") and age < least:
        r.below_lowest, r.evidence_verdict = True, I.DNM  # incorporated 28 years ago, 90 asked: a fact, not a missing paper
        for u in r.units:
            u["why"] = list(u.get("why") or []) + [f"{least:g} years are asked"]
    if s["kind"] != "person":
        if s.get("measure") not in (None, "years"):
            r.person_reason = f"the marks count {_noun(s)}"
            return r
        _set(r, S.marks_for(s, proven_y) if proven_y else 0.0, _most(s, possible_y) if possible_y else 0.0)
    r.basis = r.units[0]["unit"] if r.units else None
    return r


def by_threshold(ctx: Ctx, item: dict[str, Any], s: dict[str, Any], category: str, ask, *, cap: str | None = None, need: float | None = None, ours: bool = False) -> Result:
    """A figure PQ tests against a minimum (net worth, solvency, headcount): each slab's minimum is asked in turn, from
    the highest; the first PQ accepts is proven, the first it accepts in part is possible."""
    r = Result()
    if s["kind"] == "bands" and s.get("bands"):
        steps = sorted({b["lo"] for b in s["bands"] if b.get("lo") and b["marks"] > 0}, reverse=True) or [need]
    else:
        steps = [S.top_need(s) or need]  # ``need``: the number the row prints when the scheme names none
    proven = possible = 0.0
    for n, step in enumerate(steps, 1):
        v = r.take(r.ask(ctx, item, ask(step), category, part=f".s{n}", ours=ours))
        ids = list(dict.fromkeys(i for p in v["parts"] for i in p.get("evidence_ids") or []))
        by_id = E.evidence_of(v)
        full = v["verdict"] == I.MEETS and not E.open_conditions(v, tuple(v.get("check_types") or []))
        ok = full and not cap
        held = E.held_back(v)  # PQ names the papers and holds its answer back: possible, not 'not shown'
        some = v["verdict"] in (I.MEETS, I.PARTIAL) or bool(held)
        marks = (S.marks_for(s, step) if step else s["max_marks"]) if s["kind"] != "person" else 0.0
        if some:
            r.units.append({"unit": ask(step).rstrip("."), "status": E.PROVEN if ok else E.POSSIBLE, "evidence_ids": ids,
                            "_evidence": [by_id[i] for i in ids if i in by_id], "marks": marks,
                            "why": ([held] if held else []) + [v["explanation"][:300]] + ([cap] if cap and full else []),
                            "to_get": None if ok else (cap or "; ".join(v.get("fixable") or [])[:200] or "see the reason")})
            possible = max(possible, marks)
            if ok:
                proven = marks
                break
        r.evidence_verdict = I.MEETS if ok else I.PARTIAL if possible or some else r.evidence_verdict or v["verdict"]
        if n == 1 and not some:
            r.notes.append(v["explanation"][:300])
    if r.units and any(u["status"] == E.PROVEN for u in r.units):
        r.evidence_verdict = I.MEETS
    if s["kind"] != "person":
        _set(r, proven, possible)
    return r


def other_financial(ctx: Ctx, item: dict[str, Any], s: dict[str, Any]) -> Result:
    text = whole_row.marks_out(item)  # the period often stands beside the marks: 'net worth of Rs 5 crore as on 31.03.2025: 10 marks'
    thing = "solvency" if re.search(r"solvency", text, re.I) else "profit" if re.search(r"profit", text, re.I) and not re.search(r"net[\s-]*worth", text, re.I) else "net_worth"
    tail, n = E.period_asked(ctx, text, thing)
    as_on, mode = R.as_on_date(A.clause(text, thing))[1], mode_of(A.clause(text, thing))
    if re.search(r"solvency", text, re.I):
        return by_threshold(ctx, item, s, "solvency", lambda v: "The bidder should submit a bank solvency certificate"
                            + (f" of Rs. {v / CR:g} Crore." if v and v >= 1e5 else "."), ours=True)
    if re.search(r"profit", text, re.I) and not re.search(r"net[\s-]*worth", text, re.I):
        def ask(v):
            # how many of the years are enough: said by the row ('in any 2 of the last 3 years'), or by its slabs ('in 3 years: 10 marks; in 2 years: 5'); else every year asked
            some = v if v and v < 50 and s["kind"] == "bands" and s.get("measure") == "years" else mode.n if mode.way == "some" else None
            if some and n and some < n:
                return f"The bidder should have net profit after tax in at least {int(some)} of the last {n} financial years{f' {as_on}' if as_on else ''}."
            return f"The bidder should have net profit after tax{tail or ' in the last three financial years'}."
        return by_threshold(ctx, item, s, "profit", ask, ours=True)
    if re.search(r"net[\s-]*worth", text, re.I):
        return by_threshold(ctx, item, s, "net_worth", lambda v: "The bidder should have a "
                            + (f"net worth of not less than Rs. {v / CR:g} Crore" if v and v >= 1e5 else "positive net worth") + f"{tail}.", ours=True)
    return by_threshold(ctx, item, s, "", lambda _: text)


# a number of people: '75 employees', '20 certified welders on its payroll', 'above 100 persons'
_STAFF_FIGURE = re.compile(r"(?<![\d.,])(\d{1,3}(?:,\d{3})+|\d{1,5})\b(?!\s*(?:years?|yrs?|months?|%|marks?|points?|crores?|lakhs?))(?=\s*(?:\+|or\s+more|and\s+above)?\s*(?:[A-Za-z&/().-]+\s+){0,5}?"
                           r"(?:employees?|staff|persons?|people|personnel|professionals?|engineers?|manpower|\w+(?:ers|ors|ists|ians|ants|ees)\b))", re.I)


_STAFF_AFTER = re.compile(r"\b(?:employees?|staff|manpower|personnel|persons)\b[^.;\d]{0,40}?(?:minimum|min\.?|at\s*least|not\s+less\s+than|>=)\s*(\d{1,5})\b", re.I)  # 'Full time staff - minimum 75'


def headcount(ctx: Ctx, item: dict[str, Any], s: dict[str, Any]) -> Result:
    text = I.strip_marking(f"{item.get('title') or ''}. {item.get('description') or ''}")
    share = re.search(r"\d+(?:\.\d+)?\s*(?:%|per\s*cent|percent)", text, re.I)
    if s.get("measure") == "percent" or share:  # 'at least 50% of the staff' is no number of employees
        r = Result()
        r.measured.append(text)
        r.evidence_verdict = I.UTV
        r.person_reason = "the marks depend on a share of the staff; PMS shows the number of employees, not who they are"
        r.open.append(f"a share of the staff is asked ({share.group(0) if share else 'percent'}): an HR certificate that states it is needed")
        return r
    kind = _QUALIFIED_STAFF.search(text)
    cap = (f"the staff register and the EPF return do not say who is '{kind.group(0)}'; an HR certificate that lists them is "
           "needed") if kind else None
    printed = [int(m.group(1).replace(",", "")) for rx in (_STAFF_FIGURE, _STAFF_AFTER) for m in rx.finditer(text)]
    asked: list[int] = []

    def ask(v: float | None) -> str:
        asked.append(int(v or 1))
        return f"The bidder should have at least {int(v or 1)} employees on its payroll."
    r = by_threshold(ctx, item, s, "personnel", ask, cap=cap, need=float(max(printed)) if printed else None, ours=True)  # 'at least 20 certified welders, else 0'
    r.measured += [n for n in re.findall(r"(?<![\d.,])\d{1,5}\b(?!\s*(?:years?|yrs?|months?|%))", text) if int(n) <= max(asked, default=0)] if printed else []  # the lower slab limits too
    return r


def _beyond_ownership(ctx: Ctx, item: dict[str, Any], text: str, r: Result) -> None:
    """'Ready-made, proven, web based software that complies with the RFP': a copyright shows the owner only. That it is web
    based and in use is shown by client papers; that it fits this tender by the bidder's own compliance statement."""
    ask = E.use_question(text, ctx.tender)
    if ask:
        v = r.take(r.ask(ctx, item, ask, "experience_similar_works", part=".u", proof="completion certificates, client certificates or work orders"))
        units, r.rejected = E.project_units(ctx, v, count_clients=False)
        best = sorted(units, key=lambda u: u["status"] != E.PROVEN)[:3]
        r.units += [{**u, "marks": 0.0} for u in best if u["status"] == best[0]["status"]] or [
            {"unit": ask, "marks": 0.0, "status": "not shown", "evidence_ids": [], "why": [v["explanation"][:300]],
             "to_get": "a client paper that says so"}]
    if m := E._FITS_TENDER.search(text):
        r.measured += [m.group(0), "functional requirements specified rfp tender compliance"]
        r.units.append({"unit": "fits this tender's requirements", "marks": 0.0, "status": "not shown", "evidence_ids": [],
                        "why": ["no past paper can show it: it is the bidder's own statement for this tender"],
                        "to_get": "the filled compliance statement (matrix) for this tender's requirements"})


_OWNER = "The bidder should be the owner of the proposed software."


def ownership(ctx: Ctx, item: dict[str, Any], s: dict[str, Any]) -> Result:
    r = Result()
    text = E.conditions(item)
    if not I.asks_ownership(item):
        # 'the maker is a Leader in a ranking': the row's own sentence, never a question about our own product
        v = r.take(r.ask(ctx, item, text, ""))
        by_id = E.evidence_of(v)
        ids = list(dict.fromkeys(i for p in v["parts"] for i in p.get("evidence_ids") or [] if i in by_id))
        proven = v["verdict"] == I.MEETS and ids and not E.open_conditions(v, tuple(v.get("check_types") or []))
        held = E.held_back(v)
        if ids and (v["verdict"] in (I.MEETS, I.PARTIAL) or held):
            r.units.append({"unit": str(item.get("title")), "marks": s["max_marks"], "status": E.PROVEN if proven else E.POSSIBLE, "evidence_ids": ids,
                            "_evidence": [by_id[i] for i in ids], "why": ([held] if held else []) + [v["explanation"][:300]],
                            "to_get": None if proven else "; ".join(v.get("fixable") or [])[:200] or "see the reason"})
        else:
            r.notes.append(v["explanation"][:400])
        r.evidence_verdict = I.MEETS if proven else I.PARTIAL if r.units else I.UTV
        if s["kind"] != "person":
            _set(r, s["max_marks"] if proven else 0.0, s["max_marks"] if r.units else 0.0)
        return r
    rows = [(b["label"], b["marks"]) for b in s["bands"]] if s["kind"] == "named" else [(None, s["max_marks"])]
    for n, (label, marks) in enumerate(rows, 1):
        req = text if label is None else f"The bidder should be the {re.sub(r'^bidder is (?:the |an? )?', '', label, flags=re.I)}."
        if E.names_no_product(req):  # PQ then takes the product from the tender's own title
            r.notes.append(f"the row names no product: the software this tender buys is meant ('{req[:160]}')")
            req = _OWNER
        types, _ = C.classify({"id": item["id"], "title": item.get("title"), "requirement": req, "category": "",
                               "evidence_required": item.get("evidence_required")})
        if not set(types) & {"product_ownership", "own_or_oem", "oem_authorisation"}:
            req = f"The bidder should be the owner of the proposed software. {req}"
        v = r.take(r.ask(ctx, item, req, "", part=f".o{n}", ours=req == _OWNER))
        by_id = E.evidence_of(v)
        ids = list(dict.fromkeys(i for p in v["parts"] for i in p.get("evidence_ids") or [] if i in by_id))
        open_ = E.open_conditions(v, ("product_ownership", "own_or_oem", "oem_authorisation"))
        held = E.held_back(v)
        status = E.PROVEN if v["verdict"] == I.MEETS and ids and not open_ else E.POSSIBLE if ids and (v["verdict"] in (I.MEETS, I.PARTIAL) or held) else "not shown"
        r.units.append({"unit": label or str(item.get("title")), "marks": marks, "status": status, "evidence_ids": ids,
                        "_evidence": [by_id[i] for i in ids], "why": ([held] if held else []) + [v["explanation"][:300]] + open_,
                        "to_get": None if status == E.PROVEN else "; ".join(v.get("fixable") or open_)[:200] or None})
    p = [u["marks"] for u in r.units if u["status"] == E.PROVEN]
    m = [u["marks"] for u in r.units if u["status"] in (E.PROVEN, E.POSSIBLE)]
    r.evidence_verdict = I.MEETS if p else I.PARTIAL if m else I.UTV
    if len(rows) == 1 and rows[0][0] is None:  # what else the row says of the software, each fact with its own paper
        _beyond_ownership(ctx, item, text, r)
        if any(u["status"] != E.PROVEN for u in r.units):
            r.evidence_verdict = I.PARTIAL if any(u["status"] in (E.PROVEN, E.POSSIBLE) for u in r.units) else I.UTV
            p, m = [], [rows[0][1]] if r.evidence_verdict == I.PARTIAL else []
    if s["kind"] != "person":
        _set(r, max(p, default=0.0), max(m, default=0.0))
    return r


def presence(ctx: Ctx, item: dict[str, Any], s: dict[str, Any]) -> Result:
    text = re.sub(r"\bHQ\b", "head office", E.conditions(item))
    if s.get("measure") == "centres" and s["kind"] in ("bands", "per_unit", "base_increment", "proportional"):
        r = by_threshold(ctx, item, {**s, "kind": "person", "bands": []}, "local_presence", lambda _: text)
        r.person_reason = "the marks count offices or centres; PMS shows where the company is registered, not how many it has"
        return r
    r = by_threshold(ctx, item, {**s, "kind": "all_or_nothing", "bands": [], "target": None} if s["kind"] != "person" else s,
                     "local_presence", lambda _: text)
    return r


_SHORT = {"COI": "Certificate of Incorporation", "MOA": "Memorandum of Association", "AOA": "Articles of Association"}


def _written_out(text: str) -> str:
    """The papers of a registration row by their full names only: 'COI' and 'Certificate of Incorporation (COI)' ask for one paper, and a paper never prints its own abbreviation."""
    for short, name in _SHORT.items():
        text = re.sub(rf"({re.escape(name)})\s*\(\s*{short}\s*\)", r"\1", text, flags=re.I)
        text = re.sub(rf"\b{short}\b", name, text)
    return text


# the three papers PQ's check reads each as a part of its own, and the words that say nothing beside them
_THREE = (("GST registration", re.compile(r"\b(?:GST(?:IN)?|goods\s+and\s+services?\s+tax)\b(?:\s+(?:registration|number|no\.?|certificates?))*", re.I)),
          ("PAN", re.compile(r"\b(?:PAN|permanent\s+account\s+number)\b(?:\s+(?:card|number|no\.?))*", re.I)),
          ("Certificate of Incorporation", re.compile(r"\b(?:certificates?\s+of\s+incorporation|incorporation\s+certificates?|COI)\b", re.I)))
# the only ways in which a row may speak of papers beside the three: marks for handing them in, a heading over their list, copies of them
_MARKS_FOR = re.compile(r"\b(?:award\s+of\s+)?(?:full\s+)?(?:marks?|points?)\s+(?:for|on)\s+(?:the\s+)?submission\s+of\b|\bcop(?:y|ies)\s+of\b", re.I)
_HEADS_THE_LIST = re.compile(r"\b(?:regulatory|statutory|legal|mandatory|registration)\s+(?:documentation|documents?|papers?)\b(?=\s*(?:\(|:|-|,?\s*(?:including|such\s+as|like|viz\b|namely|i\.\s?e\b)))", re.I)
_SAYS_NO_MORE = re.compile(r"\b(?:for|of|the|a|an|and|to|be|is|are|will|shall|should|must|have|has|submit|submitted|furnish|furnished|provide|provided|attach|attached|enclose|enclosed|valid|including|include|includes|such|as|like|"
                           r"viz|namely|bidder|bidders|its|i\.?e)\b|[\W_]+", re.I)


def only_three_papers(text: str) -> tuple[str, str] | None:
    """(our own question, the words of the row it answers) for a row that names GST, PAN or incorporation papers and nothing else. None, and with it the row's own text and PQ's last word, when any other
    word stands there: a place, a class, a period, and above all another paper ('company registration certificate', 'statutory registrations', 'licence')."""
    named, rest, seen = [], text, []

    def taken(m: re.Match[str]) -> str:
        seen.append(m.group(0))
        return " , "
    for rx in (_HEADS_THE_LIST, _MARKS_FOR):  # a heading stands before what it lists: read first
        rest = rx.sub(taken, rest)
    for name, rx in _THREE:
        if rx.search(rest):
            named.append(name)
            rest = rx.sub(taken, rest)
    if not named or re.search(r"\d|\bor\b|\betc\b", rest, re.I) or _SAYS_NO_MORE.sub("", rest):
        return None
    return f"The bidder should have {named[0] if len(named) == 1 else ', '.join(named[:-1]) + ' and ' + named[-1]}.", " ".join(seen)


def registration(ctx: Ctx, item: dict[str, Any], s: dict[str, Any]) -> Result:
    """GST, PAN, incorporation ...: PQ checks each one the row names as a part of its own."""
    text = E.conditions(item)
    ours, seen = only_three_papers(text) or (None, "")
    r = by_threshold(ctx, item, {**s, "kind": "all_or_nothing", "bands": [], "target": None} if s["kind"] != "person" else s,
                     "tax_registration", lambda _: ours or "The bidder should have: " + _written_out(text), ours=bool(ours))
    r.measured += [short for short in _SHORT if re.search(rf"\b{short}\b", text)]  # asked under its full name
    r.measured.append(seen)  # the names of the three papers as the row prints them, and its words about handing them in
    return r


_MEASURED = {  # what a check looks at without a question to PQ, in words
    I.CERT: "name accreditation accreditations accredited recognition certification certificates certified certificate process possess valid validity in force current quality product company maturity level leve lev iso iec cmmi cmm appraisal standard security audit report",
    I.TURNOVER: "annual average cumulative aggregate total consecutive turnover over each any one financial fiscal years last previous preceding three audited statement balance sheet profit loss account chartered accountant statutory auditor ca certificate till",
    I.YEARS: "age years since inception incorporation in business operation operations existence established incorporated registered presence company firm experience domain field industry",
    I.OTHER_FIN: "financial fiscal years last three net worth positive profit after tax pat solvency bank banker certificate audited balance sheet",
    I.HEADCOUNT: "employees staff on payroll rolls manpower strength full time permanent regular",
    I.OWNERSHIP: "owner ownership oem original equipment manufacturer developer proposed software solution product ready made",
    I.REGISTRATION: "registration registrations regulatory statutory"}


def _scheme_figures(s: Any, key: str = "") -> list[float]:
    """The figures the marking scheme tests (slab limits, targets, steps), never its marks."""
    if isinstance(s, dict):
        return [n for k, v in s.items() if "mark" not in str(k) and k not in ("wording", "flags", "per", "inc", "unprinted", "cap") for n in _scheme_figures(v, str(k))]
    if isinstance(s, (list, tuple)):
        return [n for v in s for n in _scheme_figures(v, key)]
    return [float(s)] if isinstance(s, (int, float)) and not isinstance(s, bool) and abs(s) < 1e15 else []


def _may_stand(ctx: Ctx, item: dict[str, Any], kind: str, s: dict[str, Any], r: Result, unanswered: str | None = None) -> None:
    """Nothing in a row is proven while something it asks was not checked (stand.last_word): the row is then not verified, its marks are possible, and a person is told what is open."""
    if not any(u["status"] == E.PROVEN for u in r.units) and not r.proven_marks and r.evidence_verdict != I.MEETS:
        return
    if r.below_lowest or r.evidence_verdict == I.DNM:  # one fact fails: what else the row says cannot lift it
        return
    tested = [f"{n:g}" for n in _scheme_figures(s) for n in ({n, n / CR, n / 1e5} if n >= 1e5 else {n})]  # tested against by the marking scheme
    for v in r.past:
        r.measured += E.read_of_past_work(v, r.units)
    # of a certificate row only the certificate is asked; the name of a project ('ERP for the Goa board') says nothing about what was asked
    asked = [_MEASURED.get(kind, "")] + [" ".join(m.group(0) for m in E._CERT_TOKEN.finditer(str(u["unit"]))) if kind == I.CERT else str(u["unit"]) for u in r.units if not r.past or kind not in (I.EXPERIENCE, I.YEARS)] + r.measured
    r.word = stand.last_word(ctx, {"item": item, "kind": kind, "asked": asked, "tested": tested, "units": r.units, "pq": r.pq, "scheme": s, "proven_marks": r.proven_marks,
                              "unanswered": unanswered})
    r.stood = r.word.get("stands") is True
    r.notes += [f"{C.TO_ENCLOSE}{w}" for w in r.word.get("enclose") or []]
    if not r.stood:
        _lower(r, r.word.get("why") or ["the last check gave no reason"])


def _lower(r: Result, why: list[str]) -> None:
    """What was called proven becomes possible, with the reasons, and a person is told."""
    r.open += why
    r.review += [f"a person decides: {w}" for w in why]
    for u in r.units:
        if u["status"] == E.PROVEN:
            u.update(status=E.POSSIBLE, why=why + list(u.get("why") or []), to_get=u.get("to_get") or f"a paper that settles: {why[0]}"[:200])
    _not_let_through(r)
    if r.proven_marks is not None:
        _set(r, 0.0, r.possible_total or 0.0)
    r.below_lowest = False
    if r.evidence_verdict in (I.MEETS, I.PARTIAL):
        r.evidence_verdict = I.UTV if r.evidence_verdict == I.MEETS else I.PARTIAL


def _not_let_through(r: Result) -> None:
    """A sub-question that PQ answered without its last word reads Meets only in a row that stood."""
    for v in r.pq:
        if v.get("without_last_word") and v["verdict"] == I.MEETS:
            v.update(verdict=I.UTV, before_last_word=I.MEETS)


CHECKS = {I.REGISTRATION: registration, I.EXPERIENCE: experience, I.YEARS: years, I.TURNOVER: turnover, I.OTHER_FIN: other_financial, I.CERT: certification,
          I.OWNERSHIP: ownership, I.PRESENCE: presence, I.HEADCOUNT: headcount}


# ---------------------------------------------------------------- rows


def with_parents(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A heading row that carries conditions but no marks ('1.2 ... at least 2 ERP projects ...: 0') passes them to the
    rows numbered under it ('1.2(a) modules covered: 5')."""
    heads = [(str(x.get("rfp_sl_no") or "").strip(), x) for x in rows if not float(x.get("max_marks") or 0) and
             len(I.strip_marking(str(x.get("description") or "")).split()) >= 8]  # a bare heading ('Firm strength') is no condition
    out = []
    for x in rows:
        no = str(x.get("rfp_sl_no") or "").strip()
        head = next((h for n, h in heads if n and no != n and re.match(re.escape(n) + r"(?:\W|[a-z])", no, re.I)), None)
        if head is not None and float(x.get("max_marks") or 0):
            x = {**x, "_parent_id": head["id"], "_parent_text": I.strip_marking(str(head.get("description") or ""))}
        out.append(x)
    return out


def _slim(e: dict[str, Any]) -> dict[str, Any]:
    return {k: e.get(k) for k in ("id", "pms_doc_id", "file_name", "document_type", "page", "quote", "fact", "supports_part",
                                  "extracted_by", "values", "fact_check", "template", "project_title", "client")}


STEPS = ("bands", "per_unit", "base_increment", "proportional", "compound")  # a marks table: more earns more


def _step(s: dict[str, Any], proven: float, maxm: float) -> dict[str, Any]:
    """{reached, next, text}: the step the proven marks reach, and what the next one needs, in the tender's own words where it prints steps."""
    bands = sorted((b for b in s.get("bands") or [] if b.get("marks")), key=lambda b: b["marks"])
    name = lambda b: " ".join(str(b.get("label") or "").split())[:160]  # noqa: E731
    here = next((name(b) for b in reversed(bands) if b["marks"] <= proven + 1e-9), None) if proven else None
    above = next((b for b in bands if b["marks"] > proven + 1e-9), None)
    unit = {"projects": "project", "clients": "client", "years": "year", "certificates": "certificate", "employees": "employee", "states": "state"}.get(str(s.get("measure")), "unit")
    if proven >= maxm - 1e-9:
        more = None
    elif above:
        more = f"{name(above)} ({min(above['marks'], maxm):g} marks)"
    elif s["kind"] == "per_unit":
        size = float(s.get("step") or 1)
        more = f"{size:g} more {unit}{'s' if size != 1 else ''} ({min(proven + s['per'], maxm):g} marks)"
    elif s["kind"] == "base_increment":
        more = f"{s['base_n']:g} {unit}s ({s['base_marks']:g} marks)" if not proven else f"{s['step']:g} more {unit}{'s' if s['step'] != 1 else ''} ({min(proven + s['inc'], maxm):g} marks)"
    elif s["kind"] == "proportional":
        more = f"more than is shown; full marks need {s['target']:g}" if s.get("target") else "more than is shown"
    else:
        more = "nothing the tender prints"
    text = (f"step reached on proven papers: {proven:g} of {maxm:g} marks" + (f" ('{here}')" if here else "") if proven else f"no step is proven (0 of {maxm:g} marks)") + (f"; the next one needs: {more}" if more else "")
    return {"reached": here, "next": more, "text": text}


def first_line(row: dict[str, Any]) -> str:
    """The first thing a reader sees: what was found, and why it is only possible. 'Unable to Verify' with papers behind it must never read like 'nothing found'."""
    units = row.get("units") or []
    proven, possible = ([u for u in units if u["status"] == x] for x in (E.PROVEN, E.POSSIBLE))
    names = lambda us: "; ".join(list(dict.fromkeys(str(u.get("client") or u["unit"])[:70] for u in us))[:3]) + (f" and {len(us) - 3} more" if len(us) > 3 else "")  # noqa: E731
    marks = f"; up to {row['possible_marks']:g} of {row['max_marks']:g} marks are possible" if row.get("possible_marks") else ""
    # the reason most of the possible ones share, in the words of the first of them
    whys = [str(w) for u in possible for w in (u.get("why") or [])[:1]]
    why = max(whys, key=whys.count) if whys else next(iter(row.get("to_confirm") or []), "")
    why = f" Why only possible: {' '.join(str(why).split())[:240].rstrip('.')}." if why else ""
    said = str(row.get("person_reason") or "")
    unread = f" {said.split(' (')[0][:1].upper()}{said.split(' (')[0][1:]}." if "a person scores it" in said else \
        f" A person scores it: {said.split(' (')[0]}." if said and row.get("marks_calculated") is False and "technical error" not in said else ""
    if units and "run this row again" not in why and any(str(x).startswith("technical error") for x in row.get("needs_review") or []):  # the reason above may only be the missing answer
        unread += " But a question to the model was not answered, so this may change: run this row again."
    if proven:
        short = " That alone is below the lowest step." if row.get("step") and not row.get("proven_marks") and row.get("marks_calculated") else ""
        things = list(dict.fromkeys(str(t) for u in proven for t in u.get("proven_items") or []))  # of a list, the things that are proven, not only by whom
        what = f"{', '.join(things[:8])}{f' and {len(things) - 8} more' if len(things) > 8 else ''} ({names(proven)})" if things else names(proven)
        return f"Proven: {what}." + short + (f" Found, not proven: {names(possible)}{marks}.{why}" if possible else "") + unread
    if possible:
        return f"Found, but not proven: {names(possible)}{marks}.{why}{unread}"
    if unread and not units:
        return f"Nothing found in PMS that shows this.{unread}"
    if any(str(x).startswith("technical error") for x in row.get("needs_review") or []):
        return "Not checked to the end because of a technical error: run this row again."
    return "Nothing found in PMS that shows this."


def _technical_errors(ctx: Ctx, r: Result, before: int) -> str | None:
    """What went wrong while the row was checked (a model that did not answer, a PMS page that could not be read), in words; None when nothing did."""
    said = next((str(p["explanation"])[:160] for v in r.pq for p in v["parts"] if re.search(r"did not answer|gave no answer|(?:was|were) not answered|not available:|\bfailed\b|timed?\s*out", str(p.get("explanation") or ""), re.I)), None)
    new = (getattr(ctx.llm, "errors", None) or [])[before:]
    return said or (f"{len(new)} question(s) to the model were not answered ({new[0].get('purpose')})" if new else None)


def is_deleted(item: dict[str, Any]) -> bool:
    """Taken out of the tender by a corrigendum: said by the extraction, or by the row itself ('This criterion stands deleted')."""
    text = f"{item.get('title') or ''}. {item.get('description') or ''}"
    return (item.get("status") or "active") != "active" or bool(re.search(
        r"\b(?:criteri(?:on|a)|clause|row|item|parameter|sl\.?\s*no\.?\s*\w+|condition|this)\b[^.;]{0,40}\b(?:stands?|is|are|has\s+been|have\s+been|hereby)\s+(?:hereby\s+)?(?:deleted|withdrawn|omitted|removed)\b|"
        r"^\W*(?:deleted|omitted)\b|\b(?:deleted|omitted)\s+(?:vide|by|as\s+per)\s+(?:the\s+)?(?:corrigendum|addendum|amendment)", text, re.I))


def evaluate_item(ctx: Ctx, item: dict[str, Any]) -> dict[str, Any]:
    t0 = time.monotonic()
    errors_before = len(getattr(ctx.llm, "errors", None) or [])
    if is_deleted(item):
        item = {**item, "max_marks": 0, "_deleted": True}
    item = I.with_printed_slabs(item)
    s, kind, how_read = reading.read(item, ctx.llm)
    if item.get("_marks_unconfirmed"):  # without its table the row would read 'full marks for any of it'
        s = S._person({**s, "flags": list(s["flags"])}, "the reading's marks table does not stand so in the tender's own clause")
    maxm = float(item.get("max_marks") or 0)
    covered = kind["type"] in I.EVIDENCE_TYPES and maxm > 0
    row: dict[str, Any] = {
        "id": item["id"], "title": item.get("title"), "requirement": item.get("description"), "source_quote": item.get("source_quote"),
        "rfp_page": item.get("rfp_page"), "max_marks": maxm, "type": kind["type"], "type_reason": kind["why"], "reading": how_read,
        "covered": covered, "verdict": None, "evidence_verdict": None, "marks_calculated": False, "proven_marks": None,
        "possible_marks": None, "needs_person_marks": 0.0, "not_available_marks": 0.0, "person_reason": None, "basis": None,
        "last_word": None, "to_get": [], "to_confirm": [], "needs_review": [], "notes": [], "units": [], "evidence": [], "not_counted": [], "pq": [],
        "scheme": {k: v for k, v in s.items()}, "parent": item.get("_parent_id"), "step": None, "condition_kinds": I.condition_kinds(kind["type"], [])}
    if not maxm:
        row["person_reason"] = "deleted by a corrigendum: not scored" if item.get("_deleted") else "carries no marks of its own; its conditions are applied to the rows under it"
        row["seconds"] = round(time.monotonic() - t0, 2)
        return row
    if not covered:
        row.update(needs_person_marks=maxm, person_reason=kind["why"], seconds=round(time.monotonic() - t0, 2))
        return row
    r = CHECKS[kind["type"]](ctx, item, s)
    _may_stand(ctx, item, kind["type"], s, r, _technical_errors(ctx, r, errors_before))
    fails = r.below_lowest or r.evidence_verdict == I.DNM  # one proven fact is against the bidder: that is no Meets to be looked at
    if not r.stood and not fails and (r.proven_marks or r.evidence_verdict == I.MEETS or any(u["status"] == E.PROVEN for u in r.units)):  # no other way past stand.py, also not by a later change
        _lower(r, ["the last check, whether the whole condition was read, did not let this stand"])
    if not r.stood and fails and stand.whole_row_decides():  # it fails anyway, so nobody was asked: then nothing beside the failing fact may read proven either
        for u in r.units:
            if u["status"] == E.PROVEN:
                u.update(status=E.POSSIBLE, why=["the row fails for another reason, so whether this is fully proven was not checked"] + list(u.get("why") or []))
        if r.proven_marks:
            _set(r, 0.0, r.possible_total or 0.0)
        _not_let_through(r)
    row["last_word"] = r.word
    row["condition_kinds"] = I.condition_kinds(kind["type"], r.questions, r.field)
    row["needs_review"] += [f"marking scheme: {f}" for f in s["flags"]]
    by_person = bool(kind.get("marks_by_person"))
    calculated = r.proven_marks is not None and s["readable"] and not by_person
    proven = min(r.proven_marks or 0.0, maxm) if calculated else 0.0
    possible = min(r.possible_total or 0.0, maxm) - proven if calculated else 0.0
    person = 0.0
    if not calculated:
        person = maxm
        row["person_reason"] = ("people give these marks; the evidence below is what the papers show" if by_person else None) or \
            r.person_reason or s.get("person_reason") or "the marks could not be calculated"
        row["notes"].append(f"the marks need a person: {row['person_reason']}; tender wording: {s['wording']}")
    elif s.get("unprinted") and proven + possible >= maxm - s["unprinted"] - 1e-9:
        person = s["unprinted"]  # the top printed band is reached; what the tender does not explain is not called missing
        # the reader of the marking says why: a slab that also asks something else, or a lower maximum in the row's own words
        why = next((f for f in reversed(s["flags"]) if re.search(r"also asks:|stop at|allows? [\d.]+ marks", f)), None)
        row["person_reason"] = why or f"the row's own words give at most {maxm - person:g} of its {maxm:g} marks; how the other {person:g} are earned is not printed"
    elif s.get("partial") and r.units and proven + possible < maxm - 1e-9:
        person = maxm - proven - possible
        row["person_reason"] = "partial marks are promised without a number; something is shown, a person decides how much it earns"
    for u in r.units:
        for e in u.pop("_evidence", []) or []:
            if e["id"] not in {x["id"] for x in row["evidence"]}:
                row["evidence"].append(_slim(e))
    if calculated and proven and proven >= maxm - float(s.get("unprinted") or 0.0) - 1e-9 and r.evidence_verdict in (I.PARTIAL, I.UTV) and r.open:
        proven, possible = 0.0, proven + possible  # full marks, yet something is still open: then the marks are not certain either
    failed = _technical_errors(ctx, r, errors_before) or (str(r.word["error"]) if stand.whole_row_decides() and r.word and r.word.get("error") else None)
    if failed:
        person = max(person, maxm - proven - possible)
        row["person_reason"] = row["person_reason"] or f"a technical error, no missing paper: {failed}; run this row again"
        row["needs_review"].append(f"technical error: {failed}")
    if not s["readable"] and not by_person:  # without a rule for its marks a row has no answer of its own; what was found is shown
        printed = bool(re.search(r"\d\s*(?:marks?|points?)\b|\bslabs?\b", f"{item.get('description') or ''} {s.get('wording') or ''}", re.I))
        row["person_reason"] = ("the marks table could not be read; a person scores it" if printed else "the tender prints no rule for these marks; a person scores it") + f" ({row['person_reason']})"
    # DECISIONS 15, for every kind of row, with steps or without: ONE answer, by the marks that are PROVEN. Partially Meets only where some are; what is only possible stands in the first line
    fails = (r.below_lowest or r.evidence_verdict == I.DNM) and not proven and not possible and not failed and (s["readable"] or by_person)
    seen = I.DNM if fails else I.UTV if not calculated or not proven or not r.stood else I.MEETS if proven >= maxm - 1e-9 else I.PARTIAL
    step = _step(s, proven, maxm) if calculated and s["kind"] in STEPS else None
    if step:
        row["notes"].append(step["text"])
    row.update(
        marks_calculated=calculated, proven_marks=round(proven, 2), possible_marks=round(possible, 2),
        needs_person_marks=round(person, 2), not_available_marks=round(max(0.0, maxm - proven - possible - person), 2),
        evidence_verdict=seen, basis=r.basis, units=r.units, not_counted=r.rejected[:12], pq=r.pq,
        verdict=seen, step=step,
        to_get=list(dict.fromkeys(u["to_get"] for u in r.units if u.get("to_get") and u["status"] != E.PROVEN))[:12],
        to_confirm=list(dict.fromkeys(r.open)))
    row["notes"] += r.notes
    row["needs_review"] = list(dict.fromkeys(row["needs_review"] + r.review))
    if proven and kind["type"] == I.EXPERIENCE:
        row["needs_review"].append("proven experience marks: read the cited documents before relying on them")
    row["summary"] = first_line(row)
    row["seconds"] = round(time.monotonic() - t0, 2)
    return row


def _failed(item: dict[str, Any], error: Exception) -> dict[str, Any]:
    maxm = float(item.get("max_marks") or 0)
    return {"id": item["id"], "title": item.get("title"), "max_marks": maxm, "type": "error", "condition_kinds": ["other"], "covered": False, "verdict": None,
            "proven_marks": None, "possible_marks": None, "needs_person_marks": maxm, "not_available_marks": 0.0,
            "person_reason": "the check failed; a person must look", "error": f"{type(error).__name__}: {error}"}


def marks_note(have: float, printed: float | None, check: dict[str, Any] | None) -> str | None:
    """Why the rows and the tender's total differ: the extraction's own finding (evaluation_method.marks_check) when the rubric
    has one, else only that they differ (older rubrics)."""
    kind = (check or {}).get("verdict")
    if kind == "total_corrected":
        return f"the total was corrected to {check.get('stated_total'):g}: {check.get('note') or 'the printed total was not the technical one'}"
    if kind == "rows_recovered":
        return ("the extraction had missed rows and read them from the printed marks table (check them): "
                + "; ".join(str(x) for x in check.get("rows") or []))
    if kind == "tender_inconsistent":
        return str(check.get("note") or f"the tender's own figures disagree: its rows add to {have:g}, its text says {printed:g}")
    if not printed or abs(have - printed) <= 0.5:
        return None
    if kind == "unresolved":
        open_ = "; ".join(str(x) for x in check.get("unclaimed") or [])
        return (f"the rows add to {have:g} marks but the tender's total is {printed:g}, and the extraction could not settle why"
                + (f" (printed rows no criterion covers: {open_})" if open_ else "") + ": a person must check the marks table")
    return f"the rows add to {have:g} marks but the tender's total is {printed:g}; the reason is not known, check the marks table"


MARK_FIELDS = ("proven_marks", "possible_marks", "needs_person_marks", "not_available_marks")


def why_no_marks(rubric: dict[str, Any]) -> str | None:
    """Why nothing may be scored for this tender, None when its marks can be relied on. The reading says it (evaluation_method.marks_reliable, marks_note: a scheme printed twice for two
    kinds of bidder). An older rubric without that field is relied on only when the rows' maxima add up to the printed total."""
    method = rubric.get("evaluation_method") or {}
    said = method.get("marks_reliable")
    if said is not None:
        return None if said is True else str(method.get("marks_note") or "the technical marks of this tender could not be read reliably")
    have = sum(float(x.get("max_marks") or 0) for x in rubric.get("tq_criteria") or [] if not is_deleted(x))
    try:
        printed = float(method.get("total_technical_marks") or 0)
    except (TypeError, ValueError):
        printed = 0.0
    if printed and abs(have - printed) <= 0.5:
        return None
    return f"the rows add to {have:g} marks, the tender prints {printed:g}" if printed else f"the tender's total of technical marks is not known (the rows add to {have:g})"


def without_marks(row: dict[str, Any], why: str) -> dict[str, Any]:
    """The row with its evidence and without any marks: a person decides."""
    out = {**row, **{k: None for k in MARK_FIELDS}, "marks_calculated": False, "step": None, "verdict": row.get("evidence_verdict"), "person_reason": f"a person decides: {why}"}
    if out.get("covered") and row.get("evidence_verdict"):
        out["summary"] = first_line({**row, "possible_marks": None, "marks_calculated": False})
    out["units"] = [{k: v for k, v in u.items() if k != "marks"} for u in row.get("units") or []]
    out["notes"] = [n for n in row.get("notes") or [] if not str(n).startswith(("the marks need a person", "step reached on proven", "no step is proven"))]
    return out


def heading_minimums(rows: list[dict[str, Any]], method: dict[str, Any]) -> list[dict[str, Any]]:
    """The least share of the marks a tender asks per heading ('at least 60% in each section') against what is proven and possible: 'reached' on proven marks alone, 'not reached' when even
    all that is open would not do, else 'open'. A minimum whose rows the reading does not name is 'open' too, and says so."""
    out = []
    for m in method.get("category_minimums") or []:
        share = float(m.get("min_percent") or 0) if isinstance(m, dict) and re.fullmatch(r"\d+(?:\.\d+)?", str(m.get("min_percent") or "")) else 0.0
        if not share:
            continue
        mine = [x for x in rows if x.get("id") in set(m.get("criterion_ids") or [])]
        total = lambda k: round(sum(float(x.get(k) or 0) for x in mine), 2)  # noqa: E731, B023
        full, proven, best = total("max_marks"), total("proven_marks"), round(total("max_marks") - total("not_available_marks"), 2)
        need = round(full * share / 100, 2)
        state = "open" if not mine or not full else "reached" if proven >= need - 1e-9 else "not reached" if best < need - 1e-9 else "open"
        out.append({"name": m.get("name"), "min_percent": share, "rows": [x["id"] for x in mine], "need": need if mine else None, "max_marks": full, "proven_marks": proven, "highest_possible": best, "state": state,
                    "note": f"the tender asks {share:g}% in this heading, but the rows that belong to it were not named" if not mine else
                    f"{m.get('name')}: {need:g} of {full:g} marks are needed; {proven:g} proven, at most {best:g} possible: {state}"})
    return out


def totals(rows: list[dict[str, Any]], printed: float | None, check: dict[str, Any] | None = None) -> dict[str, Any]:
    def total(key: str) -> float:
        return round(sum(float(x.get(key) or 0) for x in rows), 2)
    out = {"max_marks": total("max_marks"), "proven_marks": total("proven_marks"), "possible_marks": total("possible_marks"),
           "needs_person_marks": total("needs_person_marks"), "not_available_marks": total("not_available_marks"),
           "covered_items": sum(1 for x in rows if x.get("covered")), "uncovered_items": sum(1 for x in rows if not x.get("covered")),
           "tender_total": printed, "warnings": []}
    note = marks_note(out["max_marks"], printed, check)
    out["marks_check"] = (check or {}).get("verdict")
    out["warnings"] += [note] if note else []
    return out


def estimated_cost(meta: dict[str, Any]) -> float | None:
    """The tender's estimated value in rupees from its facts ('1.85 Cr.', '3,00,00,000', 'Rs. 24,00,000/-'); None when it is not stated."""
    text = str(meta.get("estimated_value") or "").strip()
    m = re.search(r"(\d[\d,]*(?:\.\d+)?)\s*(crores?|cr\b|lakhs?|lacs?)?", text, re.I)
    if not m:
        return None
    unit = (m.group(2) or "").lower()
    value = float(m.group(1).replace(",", "")) * (1e7 if unit.startswith("cr") else 1e5 if unit else 1.0)
    return value if value >= 1e5 else None


def run(rubric_path: Path, out_dir: Path, *, use_llm: bool = True, only: list[str] | None = None,
        replay_dirs: list[Path] | None = None, offline: bool = False) -> dict[str, Any]:
    t0 = time.monotonic()
    out_dir.mkdir(parents=True, exist_ok=True)
    raw, rubric = link.read_rubric(Path(rubric_path))
    meta = rubric.get("tender_meta") or {}
    bid_text = meta.get("final_submission_date") or meta.get("original_submission_date") or ""
    bid_date = P.amended_bid_date(P.parse_bid_date(bid_text), rubric.get("corrigenda_changes"))
    pms = ReadOnlyPMS(out_dir / "pms_cache", offline=offline, replay_dirs=replay_dirs, min_interval=1.2)  # shared token
    llm = QualifyLLM(enabled=use_llm)
    ctx = Ctx(pms, llm, bid_date, meta)
    estimate = estimated_cost(meta)
    ctx.ambiguities = [a for a in rubric.get("ambiguities") or [] if isinstance(a, dict)]  # a condition stated in two versions: the lower answer (DECISIONS 11)
    try:
        C.id_crosscheck(ctx)
    except Exception as error:  # noqa: BLE001 - a cross-check failure must not stop the run
        ctx.id_flags = [f"ID cross-check failed: {error}"]
    rows = []
    for item in with_parents([x for x in rubric.get("tq_criteria") or [] if (x.get("status") or "active") == "active"]):
        if only and item["id"] not in only:
            continue
        if estimate and not item.get("bases"):  # '80% of the estimated cost'
            item = {**item, "bases": {"estimated cost": estimate}}
        try:
            rows.append(evaluate_item(ctx, item))
        except Exception as error:  # noqa: BLE001 - one row failing is reported, never turned into marks
            rows.append(_failed(item, error))
    method = rubric.get("evaluation_method") or {}
    printed = method.get("total_technical_marks")
    no_marks = why_no_marks(rubric)
    if no_marks:  # criteria and evidence are shown, no marks and no total
        rows = [without_marks(x, no_marks) for x in rows]
        sums = {"max_marks": None, **{k: None for k in MARK_FIELDS}, "covered_items": sum(1 for x in rows if x.get("covered")), "uncovered_items": sum(1 for x in rows if not x.get("covered")),
                "tender_total": None, "marks_check": (method.get("marks_check") or {}).get("verdict"), "warnings": [f"No marks are shown for this tender, a person decides: {no_marks}"]}
    else:
        sums = totals(rows, float(printed) if printed and not only else None, None if only else method.get("marks_check"))
    out = {"schema_version": SCHEMA, "mode": "hybrid" if llm.enabled else "rules_only",
           "generated_at": datetime.now().isoformat(timespec="seconds"),
           "tender": {"title": meta.get("title"), "rubric": str(rubric_path), "bid_date": bid_date.isoformat() if bid_date else None,
                      "bid_date_source": bid_text},
           "extraction": link.extraction_block(raw, rubric, Path(rubric_path), tender_id=None, tender_id_source=None, only=only),
           "marks_reliable": not no_marks, "marks_note": no_marks, "totals": sums, "heading_minimums": [] if only or no_marks else heading_minimums(rows, method), "items": rows,
           "metrics": {"seconds": round(time.monotonic() - t0, 1), "stages_seconds": {k: round(v, 1) for k, v in ctx.stage_seconds.items()},
                       "llm": llm.metrics(), "pms": dict(pms.stats)}}
    pms.close()
    llm.close()
    (out_dir / "tq_verdicts.json").write_text(json.dumps(out, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    (out_dir / "tq_report.md").write_text(report(out), encoding="utf-8")
    return out


def _marks_table(rows: list[dict[str, Any]]) -> list[str]:
    lines = ["", "| Row | Type | Max | Evidence | Proven | Possible | Needs a person | Not available |", "|---|---|---|---|---|---|---|---|"]
    for r in rows:
        lines.append(f"| {r['id']} {str(r.get('title') or '')[:60]} | {r.get('type')} | {r.get('max_marks'):g} | "
                     f"{r.get('evidence_verdict') or '-'} | {r.get('proven_marks') or 0:g} | {r.get('possible_marks') or 0:g} | "
                     f"{r.get('needs_person_marks') or 0:g} | {r.get('not_available_marks') or 0:g} |")
    return lines


def report(out: dict[str, Any]) -> str:
    t = out["totals"]
    lines = [f"# Technical scoring: {out['tender']['title']}", "",
             f"Bid date {out['tender']['bid_date']} ('{out['tender']['bid_date_source']}'). Suggested marks only.", "",
             f"**{t['max_marks']:g} marks: {t['proven_marks']:g} proven, {t['possible_marks']:g} possible, {t['needs_person_marks']:g} "
             f"need a person, {t['not_available_marks']:g} not available.**" if t["max_marks"] is not None else "**No marks: a person decides.**", ""]
    lines += [f"- {w}" for w in t["warnings"]]
    if t["max_marks"] is None:
        lines += ["", "| Row | Type | Evidence |", "|---|---|---|"] + [f"| {r['id']} {str(r.get('title') or '')[:60]} | {r.get('type')} | {r.get('evidence_verdict') or '-'} |" for r in out["items"]]
    else:
        lines += _marks_table(out["items"])
    for r in out["items"]:
        lines += ["", f"## {r['id']} {r.get('title')}", "", f"*Type:* {r.get('type')} ({r.get('type_reason') or r.get('error')})"]
        if r.get("person_reason"):
            lines.append(f"- needs a person: {r['person_reason']}")
        if not r.get("covered"):
            continue
        if r.get("summary"):
            lines.insert(len(lines) - (2 if r.get("person_reason") else 1), f"**{r['summary']}**\n")
        lines.append(f"*Evidence:* {r['evidence_verdict']}" + (f"; proven {r['proven_marks']:g}, possible {r['possible_marks']:g} of {r['max_marks']:g}" if r["proven_marks"] is not None else ""))
        if r.get("basis"):
            lines.append(f"- basis: {r['basis']}")
        for u in r.get("units") or []:
            lines.append(f"- {u['status']}: {u['unit']}" + (f" ({'; '.join(u['why'])[:300]})" if u.get("why") else ""))
        for label, key in (("get", "to_get"), ("open", "to_confirm"), ("note", "notes"), ("not counted", "not_counted"),
                           ("review", "needs_review")):
            lines += [f"- {label}: {str(x)[:400]}" for x in r.get(key) or []]
        for e in r.get("evidence") or []:
            lines.append(f"- evidence {e['id']}: {e.get('file_name')} p.{e.get('page')} “{' '.join(str(e['quote']).split())[:220]}”")
    return "\n".join(lines) + "\n"
