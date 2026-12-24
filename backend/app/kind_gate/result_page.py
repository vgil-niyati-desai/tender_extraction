"""One tender as a page a person can read: every condition, the answer or 'a person decides', the papers with their page, what is missing.

    python -m backend.app.kind_gate.result_page --rubric rubric.json --pq verdicts.json [--tq tq_verdicts.json] [--note TEXT ...] --out result.html

One HTML file without links or scripts; opens in any browser and prints. Shows only what the gate lets through (runs without the gate get it here).
"""
from __future__ import annotations

import argparse
import html
import json
import re
from pathlib import Path
from typing import Any

from ..rubric.normalise import MARKS_NOT_FOUND, marks_not_found
from .gate import HINTS, at_reading, documents_found, gate_tq, hint, told, tq_answer
from .kinds import hints_on

ANSWERS = {"Meets": ("Met", "ok"), "Partially Meets": ("Partly met", "part"), "Does Not Meet": ("Not met", "bad"), "Unable to Verify": ("No proof found", "open")}
HINT_NOTE = ("The line beside 'A person decides' only sorts the work: whether the app found papers for every part, whether its second check confirmed them, and what it did not find. "
             "It is not an answer and it can be wrong. A person must read every condition, also those where all parts were found.")
STAGES = {"submission": "To hand in with the bid", "post_award": "After the award", "later_stage": "Later stage or scored", "price_bid": "Price bid"}
CSS = """:root{--line:#d5d9e0;--soft:#f5f6f8;--ink:#1d2330;--grey:#5b6474}
*{box-sizing:border-box}body{font:15px/1.5 system-ui,sans-serif;color:var(--ink);background:#fff;margin:0 auto;padding:24px 16px 60px;max-width:980px}
h1{font-size:25px;line-height:1.25;margin:0 0 4px}h2{font-size:19px;margin:36px 0 10px}p{margin:6px 0}.grey{color:var(--grey)}
.note{border-left:4px solid #b7791f;background:#fff8e8;padding:8px 14px;margin:14px 0}
table{border-collapse:collapse;width:100%;margin:8px 0}td,th{border:1px solid var(--line);padding:6px 9px;text-align:left;vertical-align:top}th{background:var(--soft)}
.row{border:1px solid var(--line);border-radius:8px;padding:12px 16px;margin:12px 0;break-inside:avoid-page}
.head{display:flex;gap:12px;justify-content:space-between;align-items:baseline}.head b{font-size:16px}
.first{font-weight:600;margin:8px 0}
.tag{white-space:nowrap;border-radius:5px;padding:2px 9px;font-weight:600;font-size:14px}
.ok{background:#dff3e4;color:#14532d}.part{background:#fdf0cf;color:#6b4300}.bad{background:#fbdedb;color:#7f1d1d}.open{background:#e8eaee;color:#374151}.person{background:#e2e8fb;color:#243b86}
blockquote{margin:6px 0;padding-left:12px;border-left:3px solid var(--line);color:#3b4252}ul{margin:4px 0;padding-left:20px}h3{font-size:14px;margin:10px 0 2px}
@media print{body{padding:0}.row{border-radius:0}}"""


_RAW = re.compile(r"\s*\(PMS look-up for reusable text failed:.*\)|PMS data not available:[^;\n]*", re.S)  # an engine error is nothing for the reader


def _t(value: Any, n: int = 1200) -> str:
    s = " ".join(_RAW.sub(lambda m: "" if m.group(0).lstrip().startswith("(") else "company documents could not be read", str(value or "")).split())
    return html.escape(s if len(s) <= n else s[:n].rsplit(" ", 1)[0] + " …")


def _list(title: str, items: list[str]) -> str:
    items = list(dict.fromkeys(i for i in items if i))
    return f"<h3>{title}</h3><ul>{''.join(f'<li>{i}</li>' for i in items)}</ul>" if items else ""


def _papers(row: dict[str, Any], most: int = 12) -> str:
    seen: dict[tuple, list[str]] = {}
    found = [d for d in row.get("documents_found") or documents_found(row)]
    for d in found:
        seen.setdefault((d["file_name"], d.get("page"), d["use"] == "also read"), []).append(_t(d["shows"], 260))
    out = [f"<b>{_t(f)}</b>{f', page {p}' if p else ''}{' (also read)' if also else ''}: {'; '.join(dict.fromkeys(x for x in s if x))}" for (f, p, also), s in seen.items()]
    more = [f"and {len(out) - most} more pages"] if len(out) > most else []
    return _list("Papers", out[:most] + more)


def _answer(row: dict[str, Any]) -> tuple[str, str]:
    if row.get("error"):
        return "Could not be checked", "open"
    if row.get("basis") == "declaration":
        return "The bidder declares this", "open"
    if row.get("person_decides"):
        return "A person decides", "person"
    return ANSWERS.get(str(row.get("verdict")), ANSWERS["Unable to Verify"])


def _reason(row: dict[str, Any]) -> list[str]:
    if row.get("error"):
        return ["The check stopped with an error; a person must look."]
    out = []
    for p in row.get("parts") or []:
        if p.get("report"):
            continue
        text = told(p.get("explanation"))
        mark = "" if row.get("person_decides") or p.get("formality") else f" ({ANSWERS.get(str(p.get('verdict')), ('', ''))[0].lower()})"
        out.append(f"<b>{_t(p.get('part'), 160)}</b>{mark}: {_t(text, 700) or 'nothing was found that shows it'}")
    return out


def eligibility(rubric: dict[str, Any], run: dict[str, Any], hints: bool = False) -> tuple[str, dict[str, int]]:
    rows, counts, out = {str(c["id"]): c for c in run.get("criteria") or []}, {}, []
    for q in [q for q in rubric.get("pq_criteria") or [] if (q.get("stage") or "bid") == "bid"]:
        c = rows.get(str(q["id"]))
        name, tone = _answer(c) if c else ("Not checked", "open")
        c = c or {}
        group, line = hint(c) if hints else ("", "")
        said = f"{name}: {HINTS[group]}" if group else name
        counts[said] = counts.get(said, 0) + 1
        where = " · ".join(x for x in (_t(q["id"]), f"tender {_t(q.get('rfp_page'))}" if q.get("rfp_page") else "") if x)
        checks = [_t(r, 400) for r in c.get("review_reasons") or [] if not str(r).startswith(("A person decides", "not checked: '"))]  # said above, and under 'What is missing'
        out.append(f'<div class="row"><div class="head"><span><b>{_t(q.get("title"), 160)}</b> <span class="grey">{where}</span></span><span class="tag {tone}">{name}</span></div>'
                   + (f'<p class="first">{_t(line, 500)}</p>' if line else "") +
                   f"<blockquote>{_t(q.get('requirement'))}</blockquote>{_list('What was found', _reason(c))}{_papers(c)}"
                   f"{_list('Could not be checked for a technical reason: run this row again', [_t(w, 200) for w in c.get('not_done') or []])}"
                   f"{_list('What is missing', [_t(told(g), 300) for g in c.get('gaps') or []])}"
                   f"{_list('What to do', [_t(told(g), 300) for g in (c.get('fixable') or []) + (c.get('actions') or [])])}{_list('Please check', checks[:6])}</div>")
    return "".join(out), counts


def technical(run: dict[str, Any]) -> str:
    t = run.get("totals") or {}
    g = lambda v: f"{float(v or 0):g}"  # noqa: E731
    head = (f"<table><tr><th>Marks in the tender</th><th>Proven</th><th>Possible, a person decides</th><th>Given by people</th><th>Nothing found</th></tr><tr>"
            f"<td>{g(t.get('max_marks'))}</td><td>{g(t.get('proven_marks'))}</td><td>{g(t.get('possible_marks'))}</td><td>{g(t.get('needs_person_marks'))}</td>"
            f"<td>{g(t.get('not_available_marks'))}</td></tr></table>" + _list("Please check", [_t(w, 400) for w in t.get("warnings") or []]))
    out = []
    for r in run.get("items") or []:
        if r.get("error"):
            name, tone = "Could not be checked", "open"
        elif not r.get("covered"):
            name, tone = "People give these marks", "person"
        elif r.get("person_decides"):
            name, tone = "A person decides", "person"
        else:
            name, tone = ANSWERS.get(str(tq_answer(r)), ANSWERS["Unable to Verify"])
        marks = f"{g(r.get('proven_marks'))} proven, {g(r.get('possible_marks'))} possible of {g(r.get('max_marks'))}" if r.get("covered") else f"{g(r.get('max_marks'))} marks"
        units = [f"<b>{_t(u.get('unit'), 200)}</b> ({_t(u.get('status'))}): {_t('; '.join(map(str, u.get('why') or [])), 400) or 'shown by its papers'}" for u in r.get("units") or []]
        first = f'<p class="first">{_t(r["summary"], 700)}</p>' if r.get("summary") and r.get("covered") else ""  # what was found and why it is only possible
        why = [_t(r.get("person_reason"), 300)] if r.get("person_reason") else []
        out.append(f'<div class="row"><div class="head"><span><b>{_t(r.get("title"), 160)}</b> <span class="grey">{_t(r["id"])}{" · tender " + _t(r["rfp_page"]) if r.get("rfp_page") else ""} · '
                   f'{marks}</span></span><span class="tag {tone}">{name}</span></div>{first}<blockquote>{_t(r.get("requirement"))}</blockquote>{_list("Why a person", why)}'
                   f"{_list('What was found', units[:10])}{_papers(r) if r.get('covered') else ''}{_list('What is missing', [_t(x, 300) for x in r.get('to_get') or []])}</div>")
    return head + "".join(out)


def page(rubric: dict[str, Any], pq: dict[str, Any], tq: dict[str, Any] | None, notes: list[str] = (), hints: bool | None = None) -> str:
    hints = hints_on() if hints is None else hints
    pq = at_reading(pq)
    if tq is not None and "kind_gate" not in tq:
        tq = gate_tq(tq, set())
    m = rubric.get("tender_meta") or {}
    body, counts = eligibility(rubric, pq, hints)
    other = [q for q in rubric.get("pq_criteria") or [] if (q.get("stage") or "bid") != "bid"]
    facts = [("Authority", m.get("authority")), ("Reference", m.get("reference_no")), ("Last day for the bid", m.get("final_submission_date")), ("Estimated value", m.get("estimated_value"))]
    table = "".join(f"<tr><th>{k}</th><td>{_t(v)}</td></tr>" for k, v in facts if v)
    summary = "".join(f"<tr><td>{html.escape(k)}</td><td>{n}</td></tr>" for k, n in sorted(counts.items(), key=lambda x: -x[1]))
    rest = "".join(f"<tr><td>{_t(q.get('title'), 160)}</td><td>{STAGES.get(str(q.get('stage')), _t(q.get('stage')))}</td><td>{_t(q.get('rfp_page'))}</td></tr>" for q in other)
    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{_t(m.get("title"), 90)}</title>'
            f"<style>{CSS}</style></head><body><h1>{_t(m.get('title'), 300)}</h1><p class=\"grey\">Checked against VGIL's documents. Suggestions only: a person confirms every answer before the bid.</p>"
            + "".join(f'<div class="note">{_t(n)}</div>' for n in [*notes, *([HINT_NOTE] if hints else [])]) + f"<table>{table}</table>"
            f"<h2>Eligibility in short</h2><table><tr><th>Answer</th><th>Conditions</th></tr>{summary}</table>"
            f"<h2>Eligibility, condition by condition</h2>{body}"
            + (f"<h2>Technical marks</h2>{technical(tq)}" if tq and tq.get("items") else f"<h2>Technical marks</h2><p>{MARKS_NOT_FOUND if marks_not_found(rubric) else 'The technical marks were not checked.' if rubric.get('tq_criteria') else 'The tender gives no technical marks.'}</p>")
            + (f"<h2>Other papers and duties the tender names ({len(other)})</h2><p>Not checked by the app. They are listed so that nothing is overlooked.</p>"
               f"<table><tr><th>What</th><th>When</th><th>Page</th></tr>{rest}</table>" if other else "") + "</body></html>")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="kind_gate.result_page")
    ap.add_argument("--rubric", required=True)
    ap.add_argument("--pq", required=True)
    ap.add_argument("--tq")
    ap.add_argument("--note", action="append", default=[])
    ap.add_argument("--hints", action="store_true", help="show the hint beside 'A person decides' (else as the settings say; off)")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    read = lambda f: json.loads(Path(f).read_text(encoding="utf-8")) if f else None  # noqa: E731
    text = page(read(a.rubric), read(a.pq), read(a.tq), a.note, a.hints or None)
    Path(a.out).write_text(re.sub(r"[ \t]+\n", "\n", text), encoding="utf-8")
    print(a.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
