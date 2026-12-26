"""Scores contract terms, price rules and price lines against a key of the form cpf_key/1 (issue_board/integration/FORMAT_CPF.md).

    python benchmark/score_cpf.py --key KEY.json --runs DIR [--json OUT] [--show]

DIR/<tender>/rubric.json is the app's output. Prints counts per topic and kind. The key's words and every single miss are printed only with --show:
never on the sealed set.

The key has one entry per topic, the app one row per clause. A topic is
  answered  the app speaks where the tender speaks and is silent where it is silent (a row on a silent topic is an invention)
  value     every key under ``check`` is right in the app's rows; where the tender contradicts itself (``conflict``) see below
  page      a row of the topic stands on a page of the evidence
  stray     the app also shows a figure for the topic that is neither the main value nor a variant
A contradiction is right only when the app shows EVERY entry of ``versions`` (two or three), each with one of its pages, AND says that they contradict
each other (FORMAT_CPF.md, DECISIONS 11). Every version needs a row of its own. 'Two figures, check whether both apply' is not enough. These rows are
counted apart; ``false_conflict`` counts topics the app calls contradictory and the key does not.
``all``: answered, value and page together. Lists (milestones, penalties) are also counted entry by entry. Rows with ``sure`` false are counted apart.
"""
from __future__ import annotations

import argparse
import itertools
import json
import re
from collections import Counter, defaultdict
from pathlib import Path
from typing import Any

UNITS = {"days", "weeks", "months", "years"}
# key topic -> (app block, app topics)
WHERE = {
    "emd_amount": ("emd",), "emd_exemption": ("emd_exemption",), "tender_fee": ("tender_fee",), "ps_rate": ("performance_security",), "ps_timing": ("security_timing",), "ps_validity": ("security_validity",),
    "retention": ("retention",), "payment_milestones": ("payment_milestone",), "payment_period": ("payment_period",), "advance_payment": ("advance_payment",), "ld_rate": ("delay_damages",), "ld_cap": ("delay_damages",),
    "sla_uptime": ("sla_uptime",), "sla_penalties": ("sla_penalty",), "sla_cap": ("sla_penalty",), "warranty": ("warranty",), "amc_support": ("support_period",), "contract_period": ("contract_period",),
    "contract_extension": ("extension",), "termination_convenience": ("termination_convenience",), "termination_default": ("termination_default",), "ip_ownership": ("ip_ownership",), "source_code": ("source_code",),
    "data_localisation": ("data_location",), "arbitration": ("arbitration",), "jurisdiction": ("jurisdiction",), "insurance": ("insurance",), "integrity_pact": ("integrity_pact",), "local_content": ("local_content",),
    "liability_cap": ("liability",), "price_basis": ("price_basis",), "tax_basis": ("tax_basis",), "price_validity": ("bid_validity",), "price_escalation": ("firm_price",), "evaluation_method": ("award_rule",),
    "evaluation_formula": ("price_formula",), "evaluated_total": ("evaluated_part",), "reverse_auction": ("reverse_auction",), "boq_file": ("separate_price_file",),
}
CAPS = {"ld_cap", "sla_cap"}
PRICE_RULES = {"price_basis", "tax_basis", "price_validity", "price_escalation", "evaluation_method", "evaluation_formula", "evaluated_total", "reverse_auction", "boq_file"}
PRESENT = {"contract_extension": "allowed", "termination_convenience": "allowed", "arbitration": "provided", "insurance": "required", "integrity_pact": "required", "local_content": "required", "reverse_auction": "used",
           "data_localisation": "in_india", "price_escalation": "firm"}  # yes or no is read from the clause the app shows
_SUBJECT = {"contract_extension": r"exten\w*|renew\w*", "termination_convenience": r"terminat\w*|cancel\w*|end(?:ed)?", "arbitration": r"arbitrat\w*", "insurance": r"insur\w*", "integrity_pact": r"integrity\s+pact", "local_content": r"local\s+content|make\s+in\s+india|mii",
            "reverse_auction": r"reverse\s+auction|e-?ra", "source_code": r"source\s+code"}
_NOT = r"\b(?:no|not|nor|neither)\b(?!\s+(?:less|later|more|exceed\w*|limited|only|earlier|beyond))"
_LEVY = r"\b(?:increase|decrease|variation|change|revision)\w*\s+(?:in|of)\s+(?:the\s+)?(?:any\s+)?(?:rates?\s+of\s+)?(?:statutory|(?:indirect\s+)?tax\w*|GST|lev\w+|dut(?:y|ies)|custom\w*|excise)"
_REFUSED = r"\b(?:is|are|be|shall|will|may|can)\s+not\s+(?:be\s+)?(?:\w+\s+)?(?:allowed|permitted|possible|granted|applicable|considered|required|available|provided|foreseen|needed|used|held|conducted|handed|given|shared|delivered)\b|\bnot\s+(?:applicable|required|allowed|permitted)\b"


def says(topic: str, row: dict) -> str | None:
    """'yes' or 'no' as the clause of one row says it: a clause that speaks of the thing says yes, unless its own words deny it. None: it does not speak
    of the question ('any increase in GST is borne by the buyer' says nothing about firm prices)."""
    text = str(row.get("text") or "")
    if topic == "price_escalation":
        denied = r"\b(?:no|not|without|nor)\b[^.;]{0,60}\b(?:escalat\w*|increase\w*|revis\w*|variation|enhance\w*)|\b(?:escalat\w*|increase\w*|revision|variation)\b[^.;]{0,40}\bnot\b"
        firm = re.search(r"\b(?:firm|fixed|locked|remain\s+(?:unchanged|constant))\b|" + denied, text, re.I)
        if firm and not re.search(r"\bnot\s+(?:be\s+)?(?:firm|fixed)\b", text, re.I):
            return "yes"
        moves = re.search(r"\bnot\s+(?:be\s+)?(?:firm|fixed)\b|\b(?:escalat\w*|increment\w*|increase\w*|enhance\w*|revis\w*|variation|variable)\b", re.sub(_LEVY, " ", text, flags=re.I), re.I)
        return "no" if moves else None
    if topic == "data_localisation":
        return "no" if re.search(r"\b(?:may|can|allowed|permitted)\b[^.;]{0,60}\boutside\s+(?:of\s+)?india\b", text, re.I) and not re.search(r"\bnot\b[^.;]{0,60}\boutside\b", text, re.I) else "yes"
    subject = _SUBJECT[topic]
    granted = topic == "contract_extension" and re.search(r"\b(?:may|can|shall|will)\s+(?:be\s+)?(?:further\s+)?(?:extend|renew)|\b(?:extend[ai]ble|renewable)\b|\bright\s+to\s+(?:extend|renew)", text, re.I)
    limit = r"(?!\s+(?:beyond|after)\b)" if granted else ""  # 'may be extended by 2 years, but no extension beyond that'
    return "no" if re.search(rf"{_NOT}(?:\s+\w+){{0,2}}\s+(?:{subject})\b{limit}|\b(?:{subject})\b[^.;]{{0,60}}?(?:{_REFUSED})", text, re.I) else "yes"


def norm(v: Any) -> str:
    """Lower case, no punctuation; the point inside a number stays ('99.5', but 'Nagpur.' is 'nagpur')."""
    return " ".join(re.sub(r"(?<!\d)\.|\.(?!\d)", " ", re.sub(r"[^a-z0-9.%]+", " ", str(v if v is not None else "").lower())).split())


def num(v: Any) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    m = re.fullmatch(r"\s*(\d[\d,]*(?:\.\d+)?)\s*", str(v))
    return float(m.group(1).replace(",", "")) if m else None


def same(a: Any, b: Any) -> bool:
    x, y = num(a), num(b)
    return x is not None and y is not None and abs(x - y) < 1e-9 * max(1.0, abs(x))


def numbers(v: Any) -> list[float]:
    """Every number of a value, whatever its shape; words around it do not matter."""
    if isinstance(v, dict):
        return [n for x in v.values() for n in numbers(x)]
    if isinstance(v, list):
        return [n for x in v for n in numbers(x)]
    if isinstance(v, (int, float)) and not isinstance(v, bool):
        return [float(v)]
    return [float(x) for x in re.findall(r"(?<![\d.])\d+(?:\.\d+)?", re.sub(r"(?<=\d),(?=\d)", "", v))] if isinstance(v, str) else []


def rows_of(topic: str, rubric: dict) -> list[dict]:
    rows = [r for b in ("commercial_terms", "price_rules") for r in rubric.get(b) or [] if isinstance(r, dict) and r.get("topic") in WHERE.get(topic, ())]
    return [r for r in rows if r.get("cap") is not None] if topic in CAPS else rows


def _entries(want: Any) -> list[Any]:
    return want if isinstance(want, list) else [want]


def value_ok(topic: str, key: str, want: Any, rows: list[dict], rubric: dict) -> bool:
    """One checked key against the app's rows."""
    who = {w for r in rows for w in r.get("who") or []}
    text = norm(" ".join(str(r.get("text") or "") for r in rows))
    method = rubric.get("evaluation_method") or {}
    if topic == "evaluation_method":
        if key == "method":
            kind = str(method.get("type") or "").upper()
            return ({"L1": "L1", "QCBS": "QCBS"}.get(kind, "other") if kind else None) == want
        got = {"technical_weight": method.get("technical_weight"), "financial_weight": method.get("commercial_weight"), "minimum_technical_score": method.get("min_technical_score")}.get(key)
        share = num(got) * 100 if key != "minimum_technical_score" and num(got) is not None and num(got) <= 1 else got
        return got is None if want is None else same(share, want)
    if topic == "boq_file" and key == "where":
        state = ((rubric.get("block_status") or {}).get("price_schedule") or {}).get("state")
        return want == {"found": "in_document", "separate_file": "separate_file"}.get(state) or want == "portal_form" and state == "separate_file"
    if topic == "boq_file" and key == "pages":  # as for every page in the key: one of the form's pages is a right page; no words to compare
        right = {int(n) for n in numbers([p.get("page") if isinstance(p, dict) else p for p in _entries(want)])}
        return bool(right & {r.get("page") for r in [*rows, *(rubric.get("price_schedule") or [])]})
    if topic == "tax_basis" and key == "gst":
        return who == {{"inclusive": "included", "exclusive": "excluded"}.get(want, want)}
    if topic == "tender_fee" and key == "gst":
        return who == {want}
    if topic == "emd_exemption" and key == "allowed":
        return bool(rows) and want == ("no" if who == {"none"} else "yes")
    if topic == "emd_exemption" and key == "who":
        name = {"mse": "MSE", "msme": "MSME", "nsic": "NSIC", "startup": "startup", "start up": "startup", "startups": "startup", "start ups": "startup"}
        return {name.get(norm(w), norm(w)) for w in _entries(want)} == who - {"orders"}
    if topic == "advance_payment" and key == "allowed":
        return {"yes": "allowed", "no": "not_allowed"}.get(want) in who
    if topic == "source_code" and key in ("handover", "escrow"):
        return any(want == ("yes" if key in (r.get("who") or []) else "no" if r.get("who") or says(topic, r) == "no" else None) for r in rows)
    if topic == "arbitration" and key == "appointed_by" and who:
        return want in who
    if key == PRESENT.get(topic):
        return bool(rows) and {x for r in rows if (x := says(topic, r))} == {want}
    if key in ("percent", "amount"):
        field, unit = ("cap", "%") if topic in CAPS else ("number", "%" if key == "percent" else "INR")
        have = [r[field] for r in rows if r.get(field) is not None and (field == "cap" or r.get("unit") == unit)]
        if topic == "tender_fee" and same(want, 0) and not have:
            return bool(rows)  # a row that speaks of the fee and names no amount: 'no fee'
        wanted = [e.get(key) if isinstance(e, dict) else e for e in _entries(want)]
        return all(any(same(w, h) for h in have) for w in wanted if w is not None)
    if key in ("period", "within", "notice", "notice_or_cure") and any(isinstance(e, dict) and "n" in e for e in _entries(want)):
        return all(any(same(e["n"], r.get("number")) and e.get("unit") == r.get("unit") for r in rows) for e in _entries(want) if isinstance(e, dict))
    if key in ("milestones", "penalties"):
        got, asked = entries_found(key, want, rows)
        return got == asked
    if key == "per":
        return any(norm(r.get("per")) == norm(want) for r in rows)
    if numbers(want) and num(want) is not None:
        return any(same(want, r.get("number")) for r in rows)
    return all(all(w in text.split() for w in norm(e).split()) for e in _entries(want))  # a name (a court, a city): its words stand in the clause shown


def entries_found(key: str, want: list[dict], rows: list[dict]) -> tuple[int, int]:
    """(found, asked): entries of a list whose numbers the app's rows give. Each row answers one entry; an entry without a number is wording."""
    asked, found, free = 0, 0, list(rows)
    for e in want or []:
        need = numbers([e.get("percent"), e.get("amount")] if key == "milestones" else e.get("penalty"))
        if not need:
            continue
        asked += 1
        hit = next((r for r in free if all(any(same(n, h) for h in (r.get("number"), r.get("cap"))) for n in need)), None)
        if hit is not None:
            found += 1
            free.remove(hit)
    return found, asked


def _pages(evidence: list[dict], files: dict[str, str]) -> set[tuple[str, int]]:
    return {(files.get(e.get("file"), norm(e.get("file"))), int(e["page"])) for e in evidence or [] if e.get("page")}


def _file(name: Any) -> str:
    return norm(re.sub(r"\.\w{2,5}$", "", Path(str(name or "")).name))


def score_topic(entry: dict, rubric: dict, files: dict[str, str]) -> dict[str, Any]:
    topic, status = entry["topic"], entry["status"]
    rows = rows_of(topic, rubric)
    spoken = bool(rows) or topic == "evaluation_method" and bool((rubric.get("evaluation_method") or {}).get("type")) \
        or topic == "boq_file" and ((rubric.get("block_status") or {}).get("price_schedule") or {}).get("state") in ("found", "separate_file")
    block = "price_rules" if topic in PRICE_RULES else "commercial_terms"
    if ((rubric.get("block_status") or {}).get(block) or {}).get("state") not in ("found", "none"):  # nothing was read: silence is no answer
        return {"answered": False, "value": False, "page": False, "invented": False, "stray": 0, "wrong": ["nothing was read"]}
    if status == "not_stated":
        return {"answered": not spoken, "value": not spoken, "page": not spoken, "invented": spoken, "stray": 0}
    if status == "separate_file":  # the tender names a file that is not there: no figure may be shown for it
        clean = not any(r.get("number") is not None for r in rows)
        return {"answered": clean, "value": clean, "page": clean, "invented": not clean, "stray": 0}
    main, check, versions = entry.get("value") or {}, entry.get("check") or [], entry.get("versions") or []
    if entry.get("conflict") and len(versions) < 2:
        raise ValueError(f"{topic}: a contradiction without its versions")
    value = spoken and all(value_ok(topic, k, main.get(k), rows, rubric) for k in check)
    right = _pages(entry.get("evidence"), files)
    shown = rows + (rubric.get("price_schedule") or [] if topic == "boq_file" else [])  # the form's own lines show where it stands
    page = any((_file(r.get("file")), r.get("page")) in right for r in shown)
    known = numbers([main, *[v.get("value") for v in [*(entry.get("variants") or []), *versions]]])
    figures = [r.get("cap") if topic in CAPS else r.get("number") for r in rows]
    stray = sum(1 for f in figures if f is not None and not any(same(f, k) for k in known)) if numbers([v.get(k) for k in check for v in [main, *[x.get("value") or {} for x in versions]]]) else 0
    said = [f for f in rubric.get("findings") or [] if f.get("kind") == "conflict" and set(f.get("rows") or []) & {r.get("id") for r in rows} and (f.get("side") == "cap") == (topic in CAPS)]
    if entry.get("conflict"):
        return {"answered": spoken, "invented": False, "stray": stray, "conflict": True, **_conflict(topic, check, versions, rows, rubric, files, said)}
    return {"answered": spoken, "value": value, "page": page, "invented": False, "stray": stray, "conflict": False, "false_conflict": bool(said), "wrong": [k for k in check if not value_ok(topic, k, main.get(k), rows, rubric)]}


def _own_rows(ids: list[set]) -> list[tuple]:
    """Every way to give each version a row of its own."""
    return [c for c in itertools.product(*ids) if len(set(c)) == len(c)]


def _conflict(topic: str, check: list[str], versions: list[dict], rows: list[dict], rubric: dict, files: dict[str, str], said: list[dict]) -> dict[str, Any]:
    """Every version by itself: its value anywhere in the app, its value on one of its own pages, and one 'contradicts itself' over a row of each. Versions
    that differ only in words have the same value (or none to compare): then their pages, a row for each, and the flag decide."""
    values, on_page, ids = [], [], []
    for v in versions:
        want = {k: x for k in check if (x := (v.get("value") or {}).get(k)) is not None}
        gives = lambda some: bool(some) and all(_in_rows(topic, k, x, some, rubric) for k, x in want.items())  # noqa: B023, E731
        ok = lambda some: any(gives([r]) for r in some) or gives(some)  # noqa: B023, E731 - one row alone, or a list spread over several
        where = _pages(v.get("evidence"), files)
        own = [r for r in rows if (_file(r.get("file")), r.get("page")) in where]
        values.append(ok(rows))
        on_page.append(ok(own))
        ids.append({r.get("id") for r in own if gives([r])} or ({r.get("id") for r in own} if gives(own) else set()))
    apart = _own_rows(ids)
    flagged = any(set(c) <= set(f["rows"]) for c in apart for f in said)
    most = next((n for n in range(len(ids), 0, -1) if any(_own_rows(list(part)) for part in itertools.combinations(ids, n))), 0)  # versions with a row of their own
    return {"value": all(values), "page": bool(apart), "flagged": flagged, "sides": most, "versions": len(versions), "sides_value": sum(values), "false_conflict": False, "wrong": []}


def _in_rows(topic: str, key: str, want: Any, rows: list[dict], rubric: dict) -> bool:
    """As value_ok, but from these rows alone: the rubric's one method and weight cannot show two versions."""
    if topic != "evaluation_method":
        return value_ok(topic, key, want, rows, rubric)
    if key == "method":
        return any(want in (r.get("who") or []) for r in rows)
    share = {"technical_weight": want, "financial_weight": 100 - num(want) if num(want) is not None else None}.get(key)
    return any(same(share, r.get("number")) for r in rows)


def right(x: dict[str, Any]) -> bool:
    return bool(x["answered"] and x["value"] and x["page"] and (x.get("flagged") or not x.get("conflict")))


def _words(v: Any) -> set[str]:
    return set(re.findall(r"[a-z0-9]{2,}", norm(v)))


def match_lines(key: list[dict], rows: list[dict], files: dict[str, str]) -> tuple[dict[int, dict[str, Any]], int]:
    """({place of a line in the key: found, page, cells, why}, lines the tender does not print). Lines are matched by their words, on the same page
    first; every app line answers one key line. A total, a tax row and a line only one reader saw are no miss and no invention."""
    free = list(range(len(rows)))

    def rate(entry: dict, i: int) -> tuple[bool, float, bool]:
        want, have = _words(entry.get("description")), _words(rows[i].get("text"))
        where = (files.get((entry.get("source") or {}).get("file"), ""), (entry.get("source") or {}).get("page"))
        near = (_file(rows[i].get("file")), rows[i].get("page")) == where
        share, inside = len(want & have) / max(1, len(want | have)), len(want & have) / max(1, min(len(want), len(have)))
        return near, share if share >= 0.5 or near and inside >= 0.8 else 0.0, norm(rows[i].get("item_no")) == norm(entry.get("line_no"))

    out: dict[int, dict[str, Any]] = {}
    for n, e in sorted(enumerate(key), key=lambda x: x[1].get("kind") != "line"):  # real lines choose first
        ranked = sorted(((rate(e, i), -i) for i in free), reverse=True)
        got = next((-i for r, i in ranked if r[1]), None)
        if got is not None:
            free.remove(got)
        if e.get("kind") != "line":
            continue
        cells: dict[str, bool] = {}
        if got is not None:
            for cell, field in (("line_no", "item_no"), ("quantity", "quantity"), ("unit", "quantity_unit")):
                if cell not in (e.get("open_cells") or []) and e.get(cell) is not None:
                    cells[cell] = same(e[cell], rows[got].get(field)) if cell == "quantity" else norm(e[cell]) == norm(rows[got].get(field))
        out[n] = {"found": got is not None, "page": got is not None and rate(e, got)[0], "cells": cells}
    return out, len(free)


def score(key: dict, runs: dict[str, dict | None]) -> dict[str, Any]:
    if key.get("format") != "cpf_key/1":
        raise ValueError("not a key of the form cpf_key/1")
    topics: dict[str, Counter] = defaultdict(Counter)
    kinds: dict[str, Counter] = defaultdict(Counter)
    lines, unsure, lists, clashes, misses, state = Counter(), Counter(), Counter(), Counter(), [], {}
    for name, tender in key["tenders"].items():
        rubric = runs.get(name)
        files = {f["id"]: _file(f["path"]) for f in tender["files"]}
        blocks = ("commercial_terms", "price_rules", "price_schedule")
        status = (rubric or {}).get("block_status") or {}
        state[name] = "no output" if rubric is None else "complete" if all((status.get(b) or {}).get("complete") is True for b in blocks) else "not complete"
        for entry in [*tender.get("commercial_terms", []), *tender.get("price_rules", [])]:
            if entry["topic"] not in WHERE:
                raise ValueError(f"the scorer does not know the topic {entry['topic']}")
            got = score_topic(entry, rubric or {}, files) if rubric is not None else {"answered": False, "value": False, "page": False, "invented": False, "stray": 0, "wrong": ["no output"]}
            row = Counter(rows=1, answered=got["answered"], value=got["value"], page=got["page"], all=right(got), invented=got["invented"], stray=got["stray"], false_conflict=bool(got.get("false_conflict")),
                          stated=entry["status"] == "stated", stated_all=entry["status"] == "stated" and right(got))
            if entry.get("conflict"):
                clashes.update(rows=1, right=right(got), all_shown=got["page"], one_side=got.get("sides", 0) < got.get("versions", 1), not_flagged=got["page"] and not got.get("flagged"))
            if entry.get("sure") is False:
                unsure.update(row)
            else:
                topics[entry["topic"]].update(row)
                kinds[entry["kind"]].update(row)
            for k in ("milestones", "penalties"):
                if k in (entry.get("check") or []):
                    f, a = entries_found(k, (entry.get("value") or {}).get(k), rows_of(entry["topic"], rubric or {}))
                    lists[f"{k}_found"] += f
                    lists[f"{k}_asked"] += a
            if not row["all"] or row["stray"]:
                misses.append({"tender": name, "topic": entry["topic"], "status": entry["status"], "sure": entry.get("sure") is not False, **got, "says": entry.get("says"),
                               "app": [{k: r.get(k) for k in ("page", "number", "unit", "per", "cap", "who", "text")} for r in rows_of(entry["topic"], rubric or {})][:4]})
        found, invented = match_lines(tender.get("price_lines") or [], [r for r in (rubric or {}).get("price_schedule") or [] if isinstance(r, dict)], files)
        lines["invented"] += invented
        for n, x in found.items():
            lines.update(lines=1, found=x["found"], page=x["page"], all_cells=x["found"] and all(x["cells"].values()))
            for cell, ok in x["cells"].items():
                lines.update({f"{cell}_asked": 1, f"{cell}_right": ok})
            if not (x["page"] and all(x["cells"].values())):
                misses.append({"tender": name, "topic": f"line {n}", **x, "says": tender["price_lines"][n].get("description")})
    total = sum(topics.values(), Counter())
    return {"total": total, "kinds": dict(kinds), "topics": dict(topics), "unsure": unsure, "lists": lists, "conflicts": clashes, "lines": lines, "state": state, "misses": misses}


def table(res: dict[str, Any]) -> str:
    cols = ("rows", "answered", "value", "page", "all", "invented", "stray", "stated", "stated_all", "false_conflict")
    out = [f"{'':26}" + "".join(f"{c:>15}" for c in cols)]
    for head, group in (("BY KIND", res["kinds"]), ("BY TOPIC", res["topics"]), ("", {"TOTAL (sure rows)": res["total"], "unsure rows": res["unsure"]})):
        out += [head, *[f"{k:26}" + "".join(f"{v[c]:15}" for c in cols) for k, v in group.items()]]
    x, y, z = res["lines"], res["lists"], res["conflicts"]
    out += ["", f"Where the tender contradicts itself: right {int(z['right'])}/{z['rows']} (every version shown on its page {int(z['all_shown'])}, not every version {int(z['one_side'])}, all shown but not flagged {int(z['not_flagged'])})",
            f"Price lines: found {x['found']}/{x['lines']}, page {x['page']}/{x['lines']}, all cells right {x['all_cells']}/{x['lines']}, invented {x['invented']}; "
            + ", ".join(f"{c} {x[c + '_right']}/{x[c + '_asked']}" for c in ("line_no", "quantity", "unit")),
            f"Milestones {y['milestones_found']}/{y['milestones_asked']}, service penalties {y['penalties_found']}/{y['penalties_asked']} (entries with a number)",
            "Tenders: " + ", ".join(f"{k} {v}" for k, v in res["state"].items())]
    return "\n".join(out)


def shown(rubric: dict) -> dict:
    """The rubric with the contradictions the app's pages show for it."""
    import sys

    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from backend.app.commercial import flags, profile

    view = flags.view(rubric, profile.load())
    return {**rubric, "findings": [*view["term_findings"], *view["findings"]]}


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--key", type=Path, required=True)
    ap.add_argument("--runs", type=Path, required=True)
    ap.add_argument("--json", type=Path, help="counts; with --show also every miss")
    ap.add_argument("--show", action="store_true", help="print the misses with the key's words: development keys only")
    a = ap.parse_args()
    key = json.loads(a.key.read_text(encoding="utf-8"))
    runs = {n: shown(json.loads(p.read_text(encoding="utf-8"))) if (p := a.runs / n / "rubric.json").is_file() else None for n in key["tenders"]}
    res = score(key, runs)
    print(table(res))
    if a.show:
        for m in res["misses"]:
            print(json.dumps(m, ensure_ascii=False))
    if a.json:
        a.json.write_text(json.dumps(res if a.show else {k: v for k, v in res.items() if k != "misses"}, indent=1, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
