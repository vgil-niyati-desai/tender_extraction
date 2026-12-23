"""Conditions a reviewer wrote (rows of ANSWERS_FORMAT.md with their own text) as something the matcher can run: a rubric per tender, and, when the reviewer
invented a company, its papers. Errors name the row and the field, never the text of a row: whoever runs a locked file must not read it.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .score import FORMAT, AnswerError

CONDITION = ("requirement", "title", "category", "evidence_required", "applies_if", "numeric_rule", "certifications")


class PaperPMS:
    """PMS answers for a made-up company; every search finds nothing, as only company papers are asked about."""

    def __init__(self, papers: list[dict[str, Any]], staff: int = 0):
        self.docs = {}
        for n, p in enumerate(papers, 1):
            meta = {k: v for k, v in p.items() if k not in ("text", "pages")} | {"id": f"{n:024x}"}
            pages = p.get("pages") or {"1": p.get("text") or ""}
            self.docs[meta["id"]] = (meta, {str(k): str(v) for k, v in pages.items()})
        self.staff = staff
        self.stats: dict[str, Any] = {"network_calls": 0, "cache_hits": 0, "replayed": 0, "errors": 0, "seconds": 0.0}

    def get(self, command: str, **a: Any) -> Any:
        if command == "company":
            return {"company_documents": [dict(m) for m, _ in self.docs.values()]}
        if command == "doc":
            meta, pages = self.docs[a["id"]]
            return {"document": dict(meta), "pages_available": sorted(map(int, pages)), "pages": dict(pages)}
        if command == "staff_stats":
            return {"by_company": [["VGIL", self.staff]] if self.staff else []}
        return {"projects": [], "results": [], "count": 0, "staff": []}

    def close(self) -> None:
        pass


def load(path: Path, side: str = "eligibility") -> dict[str, dict[str, Any]]:
    """{tender: {"rubric": ..., "papers": [...] or None (the real company papers), "staff": n}} for the rows that carry a text."""
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if data.get("format") != FORMAT:
        raise AnswerError(f"format is not {FORMAT!r}")
    companies, out, bad = data.get("companies") or {}, {}, []
    whole = data.get("tenders") or {}  # tenders written as the reading would give them: {name: {"tender_meta": ..., "pq_criteria": [...]}}
    table = {"eligibility": ("pq_criteria", ("requirement",)), "technical": ("tq_criteria", ("description", "title", "source_quote"))}[side]
    ids = {t: {str(q.get("id")) for q in w.get(table[0]) or [] if any(q.get(k) for k in table[1])} for t, w in whole.items()}
    for n, r in enumerate(data.get("rows") or [], 1):
        if r.get("side", "eligibility") != side:
            bad.append(f"row {n}: is a row of the other side, only {side} rows are run here")
            continue
        if side == "technical" and r.get("tender") not in whole:
            bad.append(f"row {n}: a technical row needs its whole tender under 'tenders'")
            continue
        if r.get("tender") in whole and not r.get("requirement") and not r.get("condition"):
            if str(r.get("row")) not in ids[r["tender"]]:
                bad.append(f"row {n}: its tender has no such condition with a text")
            elif not (whole[r["tender"]].get("tender_meta") or {}).get("final_submission_date"):
                bad.append(f"row {n}: its tender needs final_submission_date")
            else:
                out.setdefault(str(r["tender"]), {"company": r.get("company"), "bid_date": None, "rubric": {
                    "pq_criteria": [], "tq_criteria": [], "evaluation_method": {}, "ambiguities": [], "corrigenda_changes": [], **whole[r["tender"]]}})
            continue
        c = {**{k: r[k] for k in (*CONDITION, "bid_date", "tender_title") if k in r}, **(r.get("condition") or {})}
        missing = [k for k in ("tender", "row") if not r.get(k)] + [k for k in ("requirement", "bid_date") if not c.get(k)]
        if r.get("company") and r["company"] not in companies:
            missing.append("its company under 'companies'")
        if missing:
            bad.append(f"row {n}: needs {', '.join(missing)}")
            continue
        t = out.setdefault(str(r["tender"]), {"company": r.get("company"), "bid_date": c["bid_date"], "rubric": {
            "tender_meta": {"title": c.get("tender_title") or "Tender", "final_submission_date": c["bid_date"]}, "pq_criteria": [], "tq_criteria": [],
            "evaluation_method": {}, "ambiguities": [], "corrigenda_changes": []}})
        if t["bid_date"] != c["bid_date"] or t["company"] != r.get("company"):
            bad.append(f"row {n}: another bid date or company than the rows of the same tender before it; use a tender name of its own")
            continue
        t["rubric"]["pq_criteria"].append({"id": str(r["row"]), "stage": "bid", "status": "active", "category": c.get("category") or "",
                                           "title": c.get("title") or r.get("title") or "", "evidence_required": c.get("evidence_required") or "",
                                           "search_keywords": [], **{k: c[k] for k in ("requirement", "applies_if", "numeric_rule", "certifications") if c.get(k)}})
    if bad:
        raise AnswerError("; ".join(bad[:20]) + (f"; and {len(bad) - 20} more" if len(bad) > 20 else ""))
    for t in out.values():
        co = companies.get(t.pop("company")) or {}
        t["papers"], t["staff"] = co.get("papers"), int(co.get("staff") or 0)
        t.pop("bid_date")
    return out


def folder(tender: str) -> str:
    return re.sub(r"[^A-Za-z0-9._-]+", "-", tender)[:80]
