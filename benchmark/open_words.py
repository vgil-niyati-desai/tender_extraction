"""Which words of real rows about staff nobody reads (backend/app/qualify/asked.py). No model, no PMS check of people: only the wording.

    python benchmark/open_words.py            every row with words left over, then the words by how often they occur
    python benchmark/open_words.py --judge    besides: judged by the rules with the snapshots, the rows that these words ALONE keep from Meets

Rows: the staff development key (roles for the winner too) and the saved rubrics of the development tenders (read_staff.FOLDERS); nothing sealed. A word belongs on the lists of
asked.py only when a whole class of wordings with it asks nothing, with a test for the class; never to repair one row."""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections import Counter
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import cpf_staff as S  # noqa: E402
import judge_staff as J  # noqa: E402
import read_staff as D  # noqa: E402
from backend.app.qualify import checks, pipeline, staff  # noqa: E402
from backend.app.qualify.llm import QualifyLLM  # noqa: E402


def rows() -> list[dict[str, Any]]:
    out = []
    for r in json.loads(D.KEY.read_text(encoding="utf-8"))["rows"]:
        if r.get("personnel"):
            out.append({"id": r["id"], "title": r["personnel"][0]["role"], "requirement": r["quote"], "evidence_required": r["proof_asked"], "stage": "scoring" if r["stage"] == "scoring" else "bid", "personnel": r["personnel"], "bid_date": r.get("bid_date"), "marks": f"{r['marks']} marks" if r.get("marks") else None})
    for folder in D.FOLDERS:
        for f in sorted(folder.glob("*/*/rubric.json")) if folder.is_dir() else ():
            if f.parent.name not in ("system", "extract") or f.parents[1].name.startswith("_"):
                continue
            for q in json.loads(f.read_text(encoding="utf-8")).get("pq_criteria") or []:
                if any(isinstance(p, dict) and p.get("role") for p in q.get("personnel") or []):
                    out.append({"id": f"{f.parents[1].name}/{q['id']}", "title": q.get("title"), "requirement": q.get("requirement"), "evidence_required": q.get("evidence_required"), "stage": "bid", "personnel": [p for p in q["personnel"] if p.get("role")], "bid_date": None})
    return [{**r, "status": "active", "category": "personnel", "who_counts": None, "who_counts_silent": True} for r in out]


def left(row: dict[str, Any]) -> list[str]:
    """The words of a row that no check reads."""
    out = []
    for role in staff.named_roles(row):
        if staff.is_a_team(role):
            continue
        role = staff._from_the_words(role, row)
        asks = {"degrees_asked": True} if staff.education.asked(role.get("qualification")) else {}
        out += [f"[{role['role']}] {u}" for u in staff._what_is_asked(role, asks, row)["unread"]]
    counted = [p for p in row["personnel"] if p not in staff.named_roles(row)]
    if counted:
        crit = staff._for_the_headcount({**row, "personnel": counted, "also": [str(p["role"]) for p in staff.named_roles(row)]})
        kind = staff.kind_asked(crit)
        if words := staff.left_open(crit, kind) if not checks.staff_place(crit["requirement"]) else "":
            out.append(f"[headcount{' of ' + kind if kind else ''}] {words}")
    return out


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--judge", action="store_true")
    a = ap.parse_args(argv)
    every, words, held = rows(), Counter(), []
    for r in every:
        if found := left(r):
            words.update({w.lower().strip(".,():") for f in found for w in f.partition("] ")[2].split()})
            print(f"{r['id']}: {str(r['requirement'])[:170]}\n" + "\n".join(f"    {f}" for f in found))
    if a.judge:
        real = pipeline.run
        pipeline.run = lambda *x, **k: real(*x, **k, llm=QualifyLLM(enabled=False, unguarded="wording check by the rules alone"))
        try:
            verdicts, met = Counter(), []
            for r in every:  # each on its own: no person is taken by another row
                y, m, d = (r["bid_date"] or "2026-12-31").split("-")
                with tempfile.TemporaryDirectory() as out:
                    [got] = S.judge({"tender_meta": {"title": r["id"], "final_submission_date": f"{d}.{m}.{y}"}, S.BLOCK: [r]}, Path(out))["rows"]
                verdicts[got["verdict"]] += 1
                if got["verdict"] == S.MEETS:
                    met.append(r)
                if only := J.held_by_words(got):
                    held.append((r["id"], only))
            print("\nMEETS, to be read against the tender:" + "".join(f"\n    {r['id']}: {str(r['requirement'])[:600]} | proof: {r['evidence_required']}" for r in met))
            print(f"\nVERDICTS {dict(verdicts)}\nKEPT FROM MEETS ONLY BY WORDS: {len(held)}" + "".join(f"\n    {i}: {w}" for i, w in held))
        finally:
            pipeline.run = real
    print(f"\n{len(every)} rows, {sum(bool(left(r)) for r in every)} with words left; most common: {words.most_common(60)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
