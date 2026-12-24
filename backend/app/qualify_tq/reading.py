"""How a row is read: three separate readings, two must agree.

Rules (items.py, scheme.py) read wordings they know and can be silently wrong on ones they do not. So two different
LLMThing models read the same row into the same structure, code checks every number they use against the row's own text,
and the readings are compared by the marks they GIVE over a set of test values, not by their form:
  * two of the three agree -> that reading is used (the rules' own when it is one of the two);
  * no two agree -> the marks go to a person, with the readings shown. The evidence check still runs.
Without the LLM (diagnostic mode) the rules stand alone and the row says so.
"""
from __future__ import annotations

import re
from typing import Any

from . import items as I
from . import scheme as S

_KINDS = {"bands", "per_unit", "base_plus", "all_or_nothing", "proportional", "named", "options", "none"}
_COUNTS = {"projects", "clients", "states", "certificates", "years", "employees", "offices", "rupees", "other"}
_SYSTEM = (
    "You read one row of a tender's technical marking table and write down (1) WHAT EARNS THE MARKS and (2) the printed rule "
    "that turns it into marks. Use only what the row prints; never invent a mark, a limit or a step. Reply with one JSON "
    "object:\n"
    '{"earns": "<experience|years|turnover|other_financial|certification|ownership|presence|headcount|registration|person>", "kind": "<bands|per_unit|base_plus|all_or_nothing|proportional|named|options|none>", '
    '"counts": "<projects|clients|states|certificates|years|employees|offices|rupees|other>", ...}\n'
    "with the fields of its kind:\n"
    '- bands: marks per range of one number. "bands": [{"from": "<figure>"|null, "from_included": true|false, "to": "<figure>"|null, '
    '"to_included": true|false, "marks": number}]. A range printed as "5 to 10" includes both ends; "more than 5" does not '
    'include 5; "any two" or "2 projects" has the same from and to; "5 or more" has "to": null; an exact number has the same from and to; the highest band is open upwards '
    '("to": null) unless the row says otherwise.\n'
    '- per_unit: N marks for each one. "marks_per_step", "units_per_step" (1 unless "for every 20 ..."), "max_units" or null.\n'
    '- base_plus: a first amount, then more for each additional one. "base_units", "base_marks", "marks_per_step", '
    '"units_per_step".\n'
    '- all_or_nothing: one condition, all marks or none (also yes/no, and a row that states one condition and no scale). '
    '"target": the number the condition asks for (at least 3 projects -> 3), null when it asks for no number.\n'
    '- proportional: marks in proportion to a printed target number. "target".\n'
    '- named: separate marks for separately named things. "items": [{"name": "...", "marks": number}], '
    '"alternatives": true when only one of them can count (levels of one thing), false when they add up.\n'
    '- options: each band can be met by a number of projects of a value. "bands": [{"marks": number, "any_of": '
    '[{"projects": number, "min_value": "<figure>"}]}].\n'
    '- none: the row prints no rule that gives a number: the committee decides, grades (good, average), or marks relative to '
    "other bidders.\n"
    "A <figure> is a string copied as printed WITH its unit word: '40 crore', '80 lakh', '1,00,000', '5', 'three'. Do not "
    "convert or calculate; when the unit is printed only once for the row ('in Rs. crore'), add it to every figure. targets, "
    "units_per_step and base_units are figures too. Marks are plain numbers. 'counts' is the thing the number counts; "
    "use 'other' for things inside a project (users, branches, records, modules, reports).")


def _num(x: Any) -> float | None:
    if isinstance(x, bool) or x is None:
        return None
    try:
        return float(str(x).replace(",", ""))
    except ValueError:
        return None


def _figure(x: Any) -> float | None:
    """'40 crore' -> 4e8, '80 lakh' -> 8e6, 'three' -> 3, 5 -> 5: the arithmetic is the code's, never the model's."""
    if isinstance(x, (int, float)) or x is None:
        return _num(x)
    t = S.normalise(str(x)).lower()
    m = re.search(rf"{S._N}", t, re.I)
    v = S.number(m.group(0)) if m else None
    if v is None:
        return None
    return v * (1e7 if re.search(r"(?<![a-z])cr", t) else 1e5 if re.search(r"(?<![a-z])la(?:kh|c)", t) else 1.0)


def _printed_numbers(text: str) -> set[float]:
    """Every number a row prints, plain and with its lakh / crore."""
    t = S.normalise(text)
    out: set[float] = set()
    for m in re.finditer(r"\d[\d,]*(?:\.\d+)?", t):
        v = _num(m.group(0).rstrip(","))
        if v is not None:
            out |= {v, v * 1e5, v * 1e7}
    words = {**S._WORDS, "half": 0.5, "single": 1, "once": 1, "twice": 2, "thirty": 30, "forty": 40, "fifty": 50, "hundred": 100,
             "eleven": 11, "thirteen": 13, "fourteen": 14, "sixteen": 16, "eighteen": 18, "twenty five": 25, "twenty-five": 25}
    for w, v in words.items():
        if re.search(rf"\b{w}\b", t, re.I):
            out |= {float(v), v * 1e5, v * 1e7}
    out |= {v + 0.5 for v in list(out) if re.search(r"\bhalf\b|½", t, re.I) and v < 100}
    return out


def _shares_as_amounts(got: dict[str, Any], body: str, base: float) -> dict[str, Any]:
    shares = {float(x) for x in re.findall(r"(?<![\d.])(\d+(?:\.\d+)?)\s*(?:%|per\s*cent)", body, re.I)}

    def up(x: Any) -> Any:
        v = _figure(x)
        return round(v / 100 * base, 2) if v in shares and not re.search(r"cr|la(?:kh|c)", str(x), re.I) else x
    return {**got, **{k: up(got[k]) for k in ("target", "base_units", "units_per_step") if got.get(k) is not None},
            "bands": [{**b, "from": up(b.get("from")), "to": up(b.get("to"))} for b in got.get("bands") or []]}


def to_scheme(got: dict[str, Any], item: dict[str, Any]) -> dict[str, Any] | None:
    """An LLM reading as a scheme; None when it is malformed or uses a number the row does not print."""
    kind = str(got.get("kind") or "").strip().lower()
    if kind not in _KINDS:
        return None
    maxm = float(item.get("max_marks") or 0)
    body = str(item.get("description") or item.get("source_quote") or "")
    counts = str(got.get("counts") or "").strip().lower()
    money = counts in ("rupees", "crore", "crores", "lakh", "lakhs") or str(got.get("earns") or "").strip().lower() == "turnover"
    hint = S._unit_hint(body, str(item.get("title") or ""))
    share = S.base_of(body, S._bases(item))
    if share and share[1]:  # '80%' of a known amount: the arithmetic is the code's
        got, body = _shares_as_amounts(got, body, share[1]), S.share_of_base(body, S._bases(item))[0]
        money, hint = True, None
    elif money and any("%" in str(x) for b in [got, *(got.get("bands") or [])] if isinstance(b, dict) for x in b.values() if isinstance(x, str)) and \
            not share:
        return None  # a percentage is no amount
    limits = [v for b in got.get("bands") or [] for v in (_figure(b.get("from")), _figure(b.get("to"))) if v] + \
        [v for v in (_figure(got.get(k)) for k in ("target", "base_units", "units_per_step")) if v]
    # 'INR in Crores' printed once in the heading: figures copied without it get it here
    scale = (1e7 if hint.startswith("cr") else 1e5) if money and hint and kind in ("bands", "proportional", "all_or_nothing", "base_plus") \
        and limits and max(limits) < 1e5 else 1.0
    if scale > 1:
        def up(x):
            return None if _figure(x) is None else _figure(x) * scale
        got = {**got, **{k: up(got[k]) for k in ("target", "base_units", "units_per_step") if got.get(k) is not None},
               "bands": [{**b, "from": up(b.get("from")), "to": up(b.get("to"))} for b in got.get("bands") or []]}
    if money:
        counts = "rupees"
    printed = _printed_numbers(f"{item.get('title') or ''} . {body} . {item.get('source_quote') or ''}") | {maxm, 0.0, 1.0}
    measure = {"offices": "centres", "other": "scale"}.get(counts, counts) if counts in _COUNTS else None
    out: dict[str, Any] = {"kind": kind, "measure": measure, "bands": [], "flags": [], "readable": True, "source": "llm",
                           "max_marks": maxm, "person_reason": None, "wording": " ".join(body.split())[:400]}
    if share and share[1] is None and kind != "none":  # '80% of the estimated cost' copied as 80, or as 80 rupees
        return S._person(out, S.share_of_base(body, S._bases(item))[1])

    def ok(v: float | None, off: bool = True) -> bool:
        # a limit may be written one whole step from the printed one ('more than 5' as from 6)
        return v is None or any(abs(v - p) < 1e-6 for p in printed) or (off and v < 1000 and any(abs(abs(v - p) - 1) < 1e-9 for p in printed))
    if kind == "none":
        out.update(kind="person", readable=False, person_reason="no printed rule that gives a number")
        return out
    if kind == "bands":
        for b in got.get("bands") or []:
            m, lo, hi = _num(b.get("marks")), _figure(b.get("from")), _figure(b.get("to"))
            if m is None or not ok(m, False) or not ok(lo) or not ok(hi) or (lo is None and hi is None):
                return None
            label = f"{'' if lo is None else f'{lo:g}'} to {'' if hi is None else f'{hi:g}'}"
            out["bands"].append({"label": label, "marks": m, "lo": lo, "lo_inc": b.get("from_included") is not False, "hi": hi,
                                 "hi_inc": b.get("to_included") is not False})
        out["bands"].sort(key=lambda b: (b["lo"] if b["lo"] is not None else -1.0, b["marks"]))
        return S.finish_bands(out, out["bands"], measure, maxm) if out["bands"] else None
    title = str(item.get("title") or "")
    rate = S.read_rate(S.normalise(body), title, hint) if kind in ("per_unit", "base_plus") else None
    if kind == "per_unit":
        per, step, cap = _num(got.get("marks_per_step")), _figure(got.get("units_per_step")) or 1.0, _figure(got.get("max_units"))
        if not per or per <= 0 or not ok(per, False) or not ok(step, False) or step <= 0:
            return None
        if rate and (rate["start"] is not None or rate["add"] or rate["from_minimum"] or rate["part"]):
            # the row prints where the count starts ('over and above 5 years') or 'part thereof', and the answer has no place for it
            return S.rate_scheme(out, {**rate, "per": per, "step": step, "bare": False}, body, title, [], hint, maxm)
        limit = S.printed_cap(body)
        if limit and limit < maxm - 1e-9:
            cap = min(cap or limit / per, limit / per)
            out["unprinted"] = round(maxm - limit, 2)
        out.update(per=per, step=step, cap=cap if cap and cap * per < maxm else None)
        return out
    if kind == "base_plus":
        bu, bm = _figure(got.get("base_units")), _num(got.get("base_marks"))
        inc, step = _num(got.get("marks_per_step")), _figure(got.get("units_per_step")) or 1.0
        if None in (bu, bm, inc) or not inc or step <= 0 or not all(ok(x, False) for x in (bu, bm, inc, step)):
            return None
        if rate and rate["part"]:
            return S.rate_scheme(out, {**rate, "per": inc, "step": step, "bare": False}, body, title, [], hint, maxm)
        out.update(kind="base_increment", base_n=bu, base_marks=bm, inc=inc, step=step)
        return out
    if kind in ("all_or_nothing", "proportional"):
        target = _figure(got.get("target"))
        if not ok(target, False) or (kind == "proportional" and not target):
            return None
        out.update(target=target if target and target > 0 else None, condition=I.strip_marking(body) or str(item.get("title") or ""))
        if kind == "all_or_nothing" and out["target"] and S.excluded_limit(f"{title}. {body}", out["target"], hint if money else None):
            del out["target"]  # the answer gives the number only: 'more than 5' is not met by 5
            S.one_step(out, {"lo": target, "lo_inc": False, "hi": None, "hi_inc": True}, maxm)
        return out
    if kind == "named":
        for x in got.get("items") or []:
            m = _num(x.get("marks"))
            if m is None or not ok(m, False) or not str(x.get("name") or "").strip():
                return None
            if m > 0:
                out["bands"].append({"label": " ".join(str(x["name"]).split()), "marks": m})
        out["alternatives"] = bool(got.get("alternatives"))
        return out if len(out["bands"]) >= 2 else None
    for b in got.get("bands") or got.get("options") or []:  # options
        m = _num(b.get("marks"))
        opts = [{"n": int(_num(o.get("projects")) or 0), "value": _figure(o.get("min_value")) or 0.0} for o in b.get("any_of") or []]
        if m is None or not ok(m, False) or not opts or any(o["n"] < 1 or not ok(o["value"], False) or not ok(float(o["n"]), False) for o in opts):
            return None
        out["bands"].append({"label": " or ".join(f"{o['n']} of Rs {o['value'] / 1e7:g} Cr" for o in opts), "marks": m, "options": opts})
    out.update(kind="compound", measure="projects")
    return out if out["bands"] else None


# ---------------------------------------------------------------- comparing readings by what they give


def _probes(schemes: list[dict[str, Any]]) -> list[float]:
    nums: set[float] = {0.0, 1.0, 2.0, 3.0}
    for s in schemes:
        for b in s.get("bands") or []:
            nums |= {float(v) for v in (b.get("lo"), b.get("hi")) if v is not None}
        nums |= {float(s[k]) for k in ("target", "base_n", "step", "cap") if s.get(k)}
        if s.get("per"):
            nums |= {s["step"] * n for n in (1, 2, 3, 5, 8, 13)}
        if s.get("inc") and s.get("base_n") is not None:
            nums |= {s["base_n"] + s["step"] * n for n in (1, 2, 3, 6)}
    out: set[float] = set()
    for v in nums:
        gap = 1.0 if v < 1000 else v * 0.01
        out |= {v, v + gap, max(0.0, v - gap)}
    return sorted(out)


def same(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """The two readings give the same marks for every test value (or name the same things for the same marks)."""
    if a["kind"] == "person" or b["kind"] == "person":
        return a["kind"] == b["kind"]
    if a["kind"] == "compound" or b["kind"] == "compound":
        def flat(s):
            return sorted((x["marks"], sorted((o["n"], round(o["value"])) for o in x["options"])) for x in s["bands"]) \
                if s["kind"] == "compound" else None
        return flat(a) == flat(b)
    if a["kind"] == "named" or b["kind"] == "named":
        if a["kind"] != b["kind"]:
            return False
        return sorted(x["marks"] for x in a["bands"]) == sorted(x["marks"] for x in b["bands"]) and \
            bool(a.get("alternatives")) == bool(b.get("alternatives"))
    money = {s.get("measure") == "rupees" for s in (a, b) if s.get("measure")}
    if len(money) > 1:
        return False
    return all(abs(S.marks_for(a, v) - S.marks_for(b, v)) < 0.011 for v in _probes([a, b]))


def within(rules: dict[str, Any], model: dict[str, Any]) -> bool:
    """The model's marks are the rules' own, or lie in the range the rules show where the tender itself prints two slabs for one value,
    or a slab that asks for more than the number. The rules' reading is then the fuller one."""
    if same(rules, model):
        return True
    if any(s["kind"] in ("person", "compound", "named") for s in (rules, model)):
        return False
    if len({s.get("measure") == "rupees" for s in (rules, model) if s.get("measure")}) > 1:
        return False
    pairs = [(S.marks_range(rules, v), S.marks_range(model, v)) for v in _probes([rules, model])]
    return all(r[0] - 0.011 < m[0] and m[1] < r[1] + 0.011 for r, m in pairs)


def limits_only(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """The readings differ only exactly AT a printed limit ('more than 5' read as including 5)."""
    if any(s["kind"] not in ("bands", "all_or_nothing") for s in (a, b)):
        return False
    at = {float(v) for s in (a, b) for x in s.get("bands") or [] for v in (x.get("lo"), x.get("hi")) if v is not None} | \
        {float(s["target"]) for s in (a, b) if s.get("target")}
    return all(v in at for v in _probes([a, b]) if abs(S.marks_for(a, v) - S.marks_for(b, v)) >= 0.011)


_NUMBERS = ("bands", "all_or_nothing", "per_unit", "base_increment", "proportional")


def side_by_side(rules: dict[str, Any], models: list[dict[str, Any] | None]) -> dict[str, Any] | None:
    """Readings that differ somewhere, but may give the same marks for the bidder's own number: all of them are kept, and S.marks_range takes the lowest as certain and the highest as possible. None
    when a reading is missing, gives no numbers ('a person decides', separate things), or counts something else than another one (years, projects, rupees): then nobody knows what the number is."""
    every = [rules, *models]
    if any(not s or s["kind"] not in _NUMBERS or not s.get("readable") or s.get("partial") or s.get("unprinted") for s in every):
        return None
    if len({s["measure"] for s in every if s.get("measure")}) > 1 or not all(any(S.marks_for(s, v) for v in _probes(every)) for s in every):
        return None
    out: dict[str, Any] | None = None
    for s in reversed(every):
        chain, end = {k: v for k, v in s.items() if k not in ("flags", "wording", "condition", "source")}, None
        end = chain
        while end.get("also"):
            end["also"] = dict(end["also"]); end = end["also"]
        end["also"] = out
        out = chain
    measure = next((s["measure"] for s in every if s.get("measure")), None)
    return {**rules, "also": out["also"], "measure": rules.get("measure") or measure,
            "flags": [*rules["flags"], "the marking rule was not read the same way everywhere; the lowest marks any reading gives for the bidder's number are certain, the highest possible"]}


def uses_every_mark(s: dict[str, Any], item: dict[str, Any]) -> bool:
    """A reading has a vote only when it uses every 'N marks' the row prints (its maximum apart). 'Full marks when met' for a
    row that also prints '3 marks' overlooks something, whoever reads it so."""
    if s["kind"] == "person":
        return True
    return not S.unused_marks(s, str(item.get("description") or item.get("source_quote") or ""))


def ask(llm, item: dict[str, Any], model: str) -> dict[str, Any] | None:
    """One model's reading of the row: {type, scheme}; None when it does not answer or answers something else."""
    got = llm.json_call(
        "tq_read", _SYSTEM + "\n'earns' is exactly one of these words:\n" + "\n".join(f"- {k}: {v}" for k, v in I._TYPE_HELP.items()),
        f"Title: {item.get('title')}\nText: {str(item.get('description') or item.get('source_quote') or '')[:2500]}\n"
        f"Accepted proof: {I.printed_proof(item) or 'not stated'}\nMaximum marks of the row: {item.get('max_marks')}",
        model=model, max_tokens=1200, section=str(item.get("id")))
    if not isinstance(got, dict):
        return None
    t = str(got.get("earns") or "").strip().lower()
    return {"type": t if t in I._TYPE_HELP else None, "scheme": to_scheme(got, item), "raw": got}


def read(item: dict[str, Any], llm=None) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """(scheme, type, how the readings compare)."""
    rules = S.read(item)
    kind = I.row_type(item, rules)
    trace: dict[str, Any] = {"rules": {"type": kind["type"], "scheme": rules["kind"]}}
    if llm is None or not llm.enabled or not float(item.get("max_marks") or 0):
        return rules, kind, {**trace, "agreed": None}
    others = []
    for model in (llm.fast_model, llm.judge_model):
        got = ask(llm, item, model)
        trace[model] = got["raw"] if got else None
        others.append(got)
    a, b = others
    # type: two of three
    def vote(x):  # what the marks COUNT decides: 'experience in years of similar works' in slabs of years is a row about years
        return I.YEARS if x["type"] == I.EXPERIENCE and str((x.get("raw") or {}).get("counts") or "").lower() == "years" else x["type"]
    votes = [kind["type"]] + [vote(x) for x in others if x and x["type"]]
    best = max(dict.fromkeys(votes), key=votes.count)
    trace["type_votes"] = votes
    if votes.count(best) >= 2:
        if best != kind["type"]:
            kind = {"type": best, "sure": True, "why": f"{I._TYPE_HELP[best]} (read by both LLMThing models; the rules said {kind['type']})"}
        else:
            kind = {**kind, "sure": True}
    elif b and b["type"]:  # all differ: the larger model read types best on wordings nobody had tuned for
        kind = {"type": b["type"], "sure": False, "why": f"{I._TYPE_HELP[b['type']]} (the readings differ: {', '.join(votes)})"}
    else:
        kind = {**kind, "sure": False}
    # who gives the marks and what could prove the row are two questions: 'a person' answers only the first
    kind["marks_by_person"] = kind["type"] == I.PERSON
    if kind["type"] == I.PERSON:
        provable = [v for v in ((b or {}).get("type"), votes[0], (a or {}).get("type")) if v and v != I.PERSON]
        if provable:
            kind.update(type=provable[0], why=f"{I._TYPE_HELP[provable[0]]}; people give the marks, the evidence is checked all the same")
    # scheme: two of three, compared by the marks they give
    sa, sb = (x["scheme"] if x and x.get("scheme") and uses_every_mark(x["scheme"], item) else None for x in (a, b))
    rules_vote = uses_every_mark(rules, item)
    if rules_vote and (sa and within(rules, sa) or sb and within(rules, sb)):
        chosen, how = rules, "rules and a model"
        twin = sa if sa and within(rules, sa) else sb
        if twin.get("measure") and (not rules.get("measure") or sa and sb and sa.get("measure") == sb.get("measure") != rules.get("measure")
                                    and rules.get("measure") not in ("states",)):
            chosen = {**rules, "measure": twin["measure"]}
    elif sa and sb and same(sa, sb):
        chosen, how = {**sb, "flags": sb["flags"] + ["the marking scheme was read by both LLMThing models; the rules read it differently"]}, \
            "both models"
        if rules.get("measure") and not chosen.get("measure"):
            chosen["measure"] = rules["measure"]
        if rules_vote and rules["readable"] and limits_only(rules, chosen):
            chosen["also"] = {k: rules.get(k) for k in ("kind", "bands", "max_marks", "readable", "target", "rising", "full") if k in rules}
            chosen["flags"] = [*sb["flags"], "the readings differ exactly at a printed limit; the lower marks are used there"]
    elif numbers := side_by_side(rules, [x["scheme"] if x else None for x in (a, b)]):
        chosen, how = numbers, "compared at the value"
    else:
        chosen, how = S._person({**rules, "flags": list(rules["flags"])}, "the marking rule could not be read the same way twice"), None
    trace["agreed"] = how
    return chosen, kind, trace
