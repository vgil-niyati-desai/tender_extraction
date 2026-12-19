"""Leniency check for score_v2: corrupt real pipeline outputs on purpose and confirm the score falls.

Corruptions: (a) every number in eligibility/technical rows and tender details +1; (b) evaluation method swapped;
(c) half the eligibility and technical rows dropped; (d) all three. A scorer that still gives ~90% is too lenient.
Usage: python -I tamper_test.py bench/r2
"""
import copy
import json
import os
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SOURCES = Path(os.environ.get("BENCH_SOURCES", HERE / "sources"))  # tender files (gitignored)
sys.path.insert(0, str(HERE))
import score_v2 as s  # noqa: E402


def bump(o):
    if isinstance(o, dict):
        return {k: (v if k in ("id", "rfp_sl_no", "rfp_page", "pages", "page", "source_file") else bump(v)) for k, v in o.items()}
    if isinstance(o, list):
        return [bump(v) for v in o]
    if isinstance(o, bool) or o is None:
        return o
    if isinstance(o, (int, float)):
        return o + 1
    if isinstance(o, str):
        return re.sub(r"\d+", lambda m: str(int(m.group()) + 1), o)
    return o


def corrupt(r, kind):
    r = copy.deepcopy(r)
    if kind in ("numbers", "all"):
        r["tender_meta"] = bump(r.get("tender_meta") or {})
        r["pq_criteria"] = bump(r.get("pq_criteria") or [])
        r["tq_criteria"] = bump(r.get("tq_criteria") or [])
        em = r.get("evaluation_method") or {}
        for f in ("min_technical_score", "total_technical_marks"):
            if isinstance(em.get(f), (int, float)):
                em[f] += 1
    if kind in ("method", "all"):
        em = r.setdefault("evaluation_method", {})
        em["type"] = "QCBS" if str(em.get("type")).upper() != "QCBS" else "L1"
        if em["type"] == "QCBS":
            em["technical_weight"], em["commercial_weight"] = 0.7, 0.3
    if kind in ("drop", "all"):
        r["pq_criteria"] = (r.get("pq_criteria") or [])[::2]
        r["tq_criteria"] = (r.get("tq_criteria") or [])[::2]
        r["corrigenda_changes"] = (r.get("corrigenda_changes") or [])[::2]
    return r


if __name__ == "__main__":
    rnd = Path(sys.argv[1]) if Path(sys.argv[1]).is_dir() else HERE / sys.argv[1]
    print(f"{'tender':<38}{'real':>9}{'num+1':>9}{'method':>9}{'drop½':>9}{'all':>9}")
    for d in sorted(rnd.iterdir()):
        k, f = HERE / "keys" / f"{d.name}.json", d / "rubric.json"
        if not (k.exists() and f.exists()):
            continue
        key, r = json.loads(k.read_text()), json.loads(f.read_text())
        src = str(SOURCES / d.name)
        row = [s.score(key, r, src)["accuracy"]] + [s.score(key, corrupt(r, kind), src)["accuracy"] for kind in ("numbers", "method", "drop", "all")]
        print(f"{d.name:<38}" + "".join(f"{x:>9.1f}" for x in row))
