"""Self-check of a technical-scoring run: every cited quote is re-read from its PMS page (GET only), every fact must stay
within its quote, no proven unit is without evidence, the four figures of a row add up to its maximum, and the proven
marks are recomputed here, independently of the scoring code, from the stored units and scheme."""
from __future__ import annotations

import json
from itertools import combinations
from pathlib import Path
from typing import Any

from backend.app.kind_gate.gate import app_view
from backend.app.qualify.facts import check_fact
from backend.app.qualify.pms_client import ReadOnlyPMS, pages_of
from backend.app.qualify.quotes import verify_quote


def _in(b: dict, v: float) -> bool:
    lo, hi = b.get("lo"), b.get("hi")
    return not ((lo is not None and (v < lo or (v == lo and not b.get("lo_inc", True)))) or
                (hi is not None and (v > hi or (v == hi and not b.get("hi_inc", True)))))


def _for_number(s: dict[str, Any], v: float) -> float:
    if s.get("also"):
        return min(_for_number({**s, "also": None}, v), _for_number(s["also"], v))
    k = s["kind"]
    if k == "bands":
        got = [b["marks"] for b in s["bands"] if _in(b, v)]
        return (max(got) if s.get("rising") else min(got)) if got else 0.0
    if k == "per_unit":
        n = int(v // s["step"])
        return (min(n, s["cap"]) if s.get("cap") else n) * s["per"]
    if k == "base_increment":
        return 0.0 if v < s["base_n"] else s["base_marks"] + int((v - s["base_n"]) // s["step"]) * s["inc"]
    full = s.get("full", s["max_marks"])
    if k == "proportional":
        return round(min(full, full * v / s["target"]), 2)
    return full if v >= (s.get("target") or 1) else 0.0


def recompute(row: dict[str, Any]) -> float | None:
    """The proven marks from the row's stored units; None when the row's shape cannot be recomputed here (a list of things
    is recounted from the quoted items)."""
    s = row.get("scheme") or {}
    if not row.get("marks_calculated"):
        return 0.0
    maxm = float(row["max_marks"])
    proven = [u for u in row.get("units") or [] if u["status"] == "proven"]
    if not proven:
        return 0.0
    k, kind = s.get("kind"), row["type"]
    if any(u.get("shown_items") for u in row["units"]):
        sets = [set(u.get("shown_items") or []) for u in proven]
        if s.get("measure") == "scale" and k == "bands":
            both = "both" in str(row.get("requirement") or "").lower()
            n = max((len(a & b) for a, b in combinations(sets, 2)), default=0) if both else max(map(len, sets), default=0)
            return min(maxm, _for_number(s, n)) if n else 0.0
        return None
    if k == "named" or all(u.get("marks") is not None for u in proven):
        marks = [u["marks"] for u in proven]
        return min(maxm, sum(marks) if k == "named" and not s.get("alternatives") and kind == "certification" else max(marks))
    if kind == "turnover":
        vals = [u["turnover_inr"] for u in row["units"]]
        how = str(row.get("basis") or "")
        v = sum(vals) / len(vals) if how.startswith("average") else sum(vals) if how.startswith("cumulative") else min(vals)
        return min(maxm, _for_number(s, v))
    if kind == "years":
        return min(maxm, _for_number(s, max(u["years"] for u in proven)))
    if k == "compound":
        return min(maxm, max((b["marks"] for b in s["bands"] if any(
            sum(1 for u in proven if u["value_without_tax"] >= o["value"]) >= o["n"] for o in b["options"])), default=0.0))
    if s.get("measure") == "rupees":
        return None if "total" in str(row.get("requirement") or "").lower() else \
            min(maxm, max(_for_number(s, u["value_without_tax"] or 1.0) for u in proven))
    if s.get("measure") == "states":
        n = len({x for u in proven for x in (u.get("states") or [])[:1]})
        return min(maxm, _for_number(s, n)) if n else 0.0
    return min(maxm, _for_number(s, len(proven)))


def verify_run(run_dir: Path, pms: ReadOnlyPMS | None = None) -> dict[str, Any]:
    data = app_view(json.loads((run_dir / "tq_verdicts.json").read_text(encoding="utf-8")))
    pms = pms or ReadOnlyPMS(run_dir / "verify_cache", replay_dirs=[run_dir / "pms_cache"])
    problems: list[str] = []
    counts = {"items": 0, "quotes_checked": 0, "facts_checked": 0, "marks_recomputed": 0}
    cache: dict[str, dict[int, str]] = {}
    for row in data["items"]:
        counts["items"] += 1
        parts = [float(row.get(k) or 0) for k in ("proven_marks", "possible_marks", "needs_person_marks", "not_available_marks")]
        if data.get("marks_reliable") is False:
            if any(row.get(k) is not None for k in ("proven_marks", "possible_marks", "needs_person_marks", "not_available_marks")) or row.get("marks_calculated"):
                problems.append(f"{row['id']}: marks shown although the tender's marks are not reliable")
        elif abs(sum(parts) - float(row.get("max_marks") or 0)) > 0.02:
            problems.append(f"{row['id']}: proven, possible, needs a person and not available add to {sum(parts):g}, not "
                            f"{row.get('max_marks')}")
        if not row.get("covered"):
            if row.get("proven_marks") or row.get("possible_marks"):
                problems.append(f"{row['id']}: marks on a row no check covers")
            continue
        for e in row.get("evidence") or []:
            if not e.get("pms_doc_id") or e.get("page") is None or e.get("extracted_by") == "pms_record":
                continue
            doc = e["pms_doc_id"]
            if doc not in cache:
                cache[doc] = pages_of(pms.get("doc", id=doc, max_chars=60000))
            pages = cache[doc]
            if e["page"] not in pages:  # a long document: the page itself
                pages = pages_of(pms.get("doc", id=doc, pages=str(e["page"]), max_chars=16000))
            counts["quotes_checked"] += 1
            if not verify_quote(e["quote"], pages, e.get("file_name") or "", e.get("page"))["verified"]:
                problems.append(f"{row['id']} {e['id']}: quote not found on {e.get('file_name')} p.{e.get('page')}")
            if e.get("fact") and e.get("extracted_by") == "llm":
                counts["facts_checked"] += 1
                if check_fact(e["fact"], e["quote"]).get("status") == "unsupported" and \
                        (e.get("fact_check") or {}).get("status") not in ("rewritten", "replaced", "supported"):
                    problems.append(f"{row['id']} {e['id']}: fact not within its quote")
        known = {e["id"] for e in row.get("evidence") or []}
        for u in row.get("units") or []:
            if u.get("status") == "proven" and not set(u.get("evidence_ids") or []) & known:
                problems.append(f"{row['id']}: proven unit '{u.get('unit')}' cites no evidence")
            if u.get("status") == "possible" and not (u.get("to_get") or u.get("why") or row.get("to_confirm")):
                problems.append(f"{row['id']}: possible unit '{u.get('unit')}' does not say what is missing")
        again = recompute(row) if data.get("marks_reliable") is not False else None
        counts["marks_recomputed"] += again is not None
        if again is not None and abs(again - float(row["proven_marks"])) > 1e-6:
            problems.append(f"{row['id']}: proven marks {row['proven_marks']} but recomputed {again}")
        if row["verdict"] == "Meets" and row.get("marks_calculated") and float(row["proven_marks"]) < float(row["max_marks"]) - 1e-6:
            problems.append(f"{row['id']}: Meets without full marks")
    pms.close()
    out = {"counts": counts, "problems": problems}
    (run_dir / "tq_verify.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out
