"""judge() of cpf_staff.py on the staff development key, against its answers, in one command.

    python benchmark/judge_staff.py --out DIR --rules-only     no request: what the rules alone say
    python benchmark/judge_staff.py --out DIR --gpu-released    the real run with the model, only after the coordinator has released the GPU

One line per row, then the totals, and every answer of the model step with the lines it relies on. A tender that is done with this code is not asked again. The key is
not blind and the rules were written on these rows: this shows faults, never how good the app is.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from collections import Counter
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parent), str(HERE)]
import cpf_staff as S  # noqa: E402
import read_staff as D  # noqa: E402  (where the development key and tenders are)
from backend.app.qualify import pipeline, staff  # noqa: E402
from backend.app.qualify.llm import QualifyLLM  # noqa: E402

READ_BY_THE_MODEL = (staff._NAMES["field"], staff._NAMES["projects"])


def rubrics(key: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """{tender: what the runner would pass}: the judged rows of the key, with the words of the tender on whose staff counts from its saved rubric."""
    out: dict[str, dict[str, Any]] = {}
    saved = {f.parents[1].name: f for folder in D.FOLDERS if folder.is_dir() for f in folder.glob("*/*/rubric.json") if f.parent.name in ("system", "extract")}
    for r in key:
        if r["stage"] not in ("bid", "scoring") or not (r.get("answer") or {}).get("verdict") or not r.get("bid_date"):
            continue
        if r["tender"] not in out:
            read = json.loads(saved[r["tender"]].read_text(encoding="utf-8")) if r["tender"] in saved else {}
            y, m, d = r["bid_date"].split("-")
            out[r["tender"]] = {"tender_meta": {"title": (read.get("tender_meta") or {}).get("title") or r["tender"], "authority": (read.get("tender_meta") or {}).get("authority"), "final_submission_date": f"{d}.{m}.{y}"},
                                S.BLOCK: [], "words": staff.staff_of_others(read)[1] or None}
        words = out[r["tender"]]["words"]
        out[r["tender"]][S.BLOCK].append({"id": r["id"], "title": (r["personnel"] or [{"role": ""}])[0]["role"], "requirement": r["quote"], "evidence_required": r["proof_asked"], "stage": r["stage"], "status": "active",
                                          "rfp_page": f"p.{r['page']}", "as_on": None, "who_counts": words, "who_counts_silent": words is None, "marks": f"{r['marks']} marks" if r.get("marks") else None, "personnel": r["personnel"]})
    return out


def held_by_words(row: dict[str, Any]) -> list[str]:
    """The words that alone keep a row from Meets: every other part of it is met. [] when something else is open too."""
    held = [p for p in row["parts"] if p.get("open_words")]
    return [w for p in held for w in p["open_words"]] if held and all(p["verdict"] == S.MEETS for p in row["parts"] if p not in held) else []


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--out", type=Path, required=True)
    ap.add_argument("--only", default="")
    how = ap.add_mutually_exclusive_group(required=True)
    how.add_argument("--rules-only", action="store_true")
    how.add_argument("--gpu-released", action="store_true")
    a = ap.parse_args(argv)
    key = json.loads(D.KEY.read_text(encoding="utf-8"))["rows"]
    want = {r["id"]: r["answer"] for r in key if r.get("answer")}
    code = hashlib.sha256(b"".join(f.read_bytes() for f in sorted((HERE.parent / "backend" / "app" / "qualify").glob("*.py")) + [HERE / "cpf_staff.py"]) + D.KEY.read_bytes() + str(a.rules_only).encode()).hexdigest()[:16]
    real, last = pipeline.run, {}
    if a.rules_only:
        pipeline.run = lambda *x, **k: real(*x, **k, llm=QualifyLLM(enabled=False, unguarded="development run of the rules alone"))
    else:
        pipeline.run = lambda *x, **k: last.update(got := real(*x, **k)) or got
    total: Counter = Counter()
    try:
        for tender, rubric in rubrics(key).items():
            if a.only not in tender:
                continue
            done = a.out / tender / "answer.json"
            old = json.loads(done.read_text(encoding="utf-8")) if done.is_file() else {}
            if old.get("code") != code:
                old = {"code": code, **S.judge(rubric, a.out / tender), "errors": ((last.get("metrics") or {}).get("llm") or {}).get("errors") or [], "calls": ((last.get("metrics") or {}).get("llm") or {}).get("by_purpose")}
                if not old["errors"]:  # a run with a failed answer is asked again the next time
                    done.write_text(json.dumps(old, ensure_ascii=False, indent=1), encoding="utf-8")
            print(f"\n{tender} {old['calls'] or ''}" + (f" ERRORS {old['errors'][:3]}" if old["errors"] else ""), flush=True)
            total["failed answers"] += len(old["errors"])
            for r in old["rows"]:
                k = want[r["id"]]
                good = "same" if r["verdict"] == k["verdict"] else "accepted" if r["verdict"] in k["also_acceptable"] else "FALSE MEETS" if r["verdict"] == S.MEETS else "MISSED MEETS" if k["verdict"] == S.MEETS else "other"
                total.update({"rows": 1, good: 1})
                print(f"  {good:12} {r['id'].split('/')[1]} app {r['verdict']}, key {k['verdict']}")
                if words := held_by_words(r):
                    total["kept open only by words"] += 1
                    print(f"     ONLY WORDS: {words}")
                for p in r["parts"]:
                    if str(p["part"]).endswith(READ_BY_THE_MODEL):
                        print(f"     {p['part']}: {p['verdict']}", *(f"\n        p.{e['page']} {str(e['quote'])[:150]}" for e in p["proof"]))
                if good not in ("same", "accepted"):
                    print("     gaps:", *(f"\n        {g[:220]}" for g in r["gaps"][:6]))
    finally:
        pipeline.run = real
    print("\nALL", dict(total))
    return 2 if total["failed answers"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
