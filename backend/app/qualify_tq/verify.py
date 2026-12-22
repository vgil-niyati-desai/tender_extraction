"""Self-check of a technical-scoring run: every cited quote is re-read from its PMS page (GET only), every fact must
stay within its quote, and the marks are recomputed here, independently of the scoring code, from the stored
evidence and slabs."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from backend.app.qualify.facts import check_fact
from backend.app.qualify.pms_client import ReadOnlyPMS, pages_of
from backend.app.qualify.quotes import verify_quote


def _band(bands: list[dict], v: float) -> float:
    """Lowest marks among the slabs that contain v (bounds and inclusiveness as stored)."""
    got = []
    for b in bands:
        lo, hi = b.get("lo"), b.get("hi")
        if lo is not None and (v < lo or (v == lo and not b.get("lo_inc", True))):
            continue
        if hi is not None and (v > hi or (v == hi and not b.get("hi_inc", True))):
            continue
        got.append(b["marks"])
    return min(got) if got else 0.0


def recompute(row: dict[str, Any]) -> float | None:
    s = row.get("scheme") or {}
    if not s.get("readable"):
        return 0.0
    maxm = float(row["max_marks"])
    units = row.get("units") or []
    if s["kind"] == "certificates":
        return min(maxm, sum(u["marks"] for u in units if u["status"] == "proven"))
    if s["kind"] == "value":
        vals = [u["turnover_inr"] for u in units]
        if not vals or any("to confirm" in str(c) and "turnover must come" in str(c) for c in row.get("to_confirm") or []):
            return 0.0 if not vals else (0.0 if row["to_confirm"] else None)
        if any(str(c).startswith("turnover for FY") for c in row.get("to_confirm") or []):
            return 0.0
        avg = sum(vals) / len(vals) if "average" in " ".join(row.get("notes") or []) else min(vals)
        return min(maxm, _band(s["bands"], avg))
    proven = [u for u in units if u["status"] == "proven"]
    if str(s.get("unit") or "").startswith("state"):
        states = {st for u in proven for st in u.get("states") or []}
        if s["kind"] == "per_unit":
            b = s["bands"][0]
            return min(maxm, min(len(states), b["cap"] or len(states)) * b["per_unit"])
        return min(maxm, _band(s["bands"], len(states))) if states else 0.0
    if s["kind"] == "per_unit":
        b = s["bands"][0]
        return min(maxm, min(len(proven), b["cap"] or len(proven)) * b["per_unit"])
    if s["kind"] == "compound":
        best = 0.0
        for b in s["bands"]:
            if any(sum(1 for u in proven if u["value_without_tax"] >= o["value"]) >= o["n"] for o in b["options"]):
                best = max(best, b["marks"])
        return min(maxm, best)
    if s.get("unit") == "states":
        states = {st for u in proven for st in u.get("states") or []}
        return min(maxm, _band(s["bands"], len(states))) if states else 0.0
    return min(maxm, _band(s["bands"], len(proven))) if proven else 0.0


def verify_run(run_dir: Path, pms: ReadOnlyPMS | None = None) -> dict[str, Any]:
    data = json.loads((run_dir / "tq_verdicts.json").read_text(encoding="utf-8"))
    pms = pms or ReadOnlyPMS(run_dir / "verify_cache", replay_dirs=[run_dir / "pms_cache"])
    problems, counts = [], {"items": 0, "quotes_checked": 0, "facts_checked": 0, "marks_recomputed": 0}
    pages_cache: dict[str, dict[int, str]] = {}
    for row in data["items"]:
        counts["items"] += 1
        if not row.get("covered") or row.get("verdict") is None:
            if row.get("proven_marks") or row.get("possible_marks"):
                problems.append(f"{row['id']}: marks on an uncovered item")
            continue
        for e in row.get("evidence") or []:
            if not e.get("pms_doc_id") or e.get("page") is None:
                continue
            doc = e["pms_doc_id"]
            if doc not in pages_cache:
                pages_cache[doc] = pages_of(pms.get("doc", id=doc, max_chars=60000))
            chk = verify_quote(e["quote"], pages_cache[doc], e.get("file_name") or "", e.get("page"))
            counts["quotes_checked"] += 1
            if not chk["verified"]:
                problems.append(f"{row['id']} {e['id']}: quote not found on {e.get('file_name')} p.{e.get('page')}")
            if e.get("fact") and e.get("extracted_by") == "llm":
                counts["facts_checked"] += 1
                fc = check_fact(e["fact"], e["quote"])
                if fc.get("status") == "unsupported" and (e.get("fact_check") or {}).get("status") not in (
                        "rewritten", "replaced"):
                    problems.append(f"{row['id']} {e['id']}: fact not within its quote")
        for u in row.get("units") or []:
            if u.get("status") == "proven" and not u.get("evidence_ids"):
                problems.append(f"{row['id']}: proven unit '{u.get('project') or u.get('label')}' cites no evidence")
        again = recompute(row)
        counts["marks_recomputed"] += 1
        if again is not None and abs(again - float(row["proven_marks"])) > 1e-6:
            problems.append(f"{row['id']}: proven marks {row['proven_marks']} but recomputed {again}")
        if float(row["proven_marks"]) + float(row["possible_marks"]) > float(row["max_marks"]) + 1e-6:
            problems.append(f"{row['id']}: proven + possible above the maximum")
        if row["verdict"] == "Meets" and float(row["proven_marks"]) < float(row["max_marks"]) - 1e-6:
            problems.append(f"{row['id']}: Meets without full marks")
    pms.close()
    out = {"counts": counts, "problems": problems}
    (run_dir / "tq_verify.json").write_text(json.dumps(out, indent=1), encoding="utf-8")
    return out
