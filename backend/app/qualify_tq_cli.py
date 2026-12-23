"""Technical-scoring evidence matching (CLI only). PMS GET-only, LLMThing only.

    python -m backend.app.qualify_tq_cli run --rubric <rubric.json> [--items TQ-1,TQ-3] [--replay-pms DIR] [--offline]
                                             [--no-llm] [--out DIR]
    python -m backend.app.qualify_tq_cli verify <run dir>
"""
from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

from backend.app.kind_gate.run import run_tq
from backend.app.qualify_tq import verify


def main() -> None:
    ap = argparse.ArgumentParser(prog="qualify_tq_cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--rubric", required=True)
    r.add_argument("--items")
    r.add_argument("--replay-pms", action="append", default=[])
    r.add_argument("--offline", action="store_true")
    r.add_argument("--no-llm", action="store_true")
    r.add_argument("--out")
    v = sub.add_parser("verify")
    v.add_argument("run_dir")
    a = ap.parse_args()
    if a.cmd == "run":
        rubric = Path(a.rubric)
        out = Path(a.out) if a.out else Path.home() / "apps/tender-extraction-bakeoff/qualify_tq" / rubric.parent.name / \
            datetime.now().strftime("%Y%m%d-%H%M%S")
        res = run_tq(rubric, out, use_llm=not a.no_llm, only=a.items.split(",") if a.items else None,
                     replay_dirs=[Path(p) for p in a.replay_pms], offline=a.offline)
        print(f"mode={res['mode']} bid_date={res['tender']['bid_date']} out={out}")
        for row in res["items"]:
            print(f"  {row['id']:7} {str(row.get('type')):15} {str(row.get('evidence_verdict') or '-'):17} "
                  f"proven={row.get('proven_marks') or 0:g} possible={row.get('possible_marks') or 0:g} "
                  f"person={row.get('needs_person_marks') or 0:g} none={row.get('not_available_marks') or 0:g} "
                  f"max={row.get('max_marks'):g} {str(row.get('title') or '')[:50]}"
                  + (f" ERROR {row['error']}" if row.get("error") else ""))
        print(f"totals={res['totals']} seconds={res['metrics']['seconds']} llm_calls={res['metrics']['llm'].get('calls')} "
              f"pms_network={res['metrics']['pms'].get('network_calls')}")
    else:
        res = verify.verify_run(Path(a.run_dir))
        print(json.dumps(res["counts"], indent=1))
        for p in res["problems"]:
            print("PROBLEM:", p)
        print(f"problems={len(res['problems'])} written: {Path(a.run_dir) / 'tq_verify.json'}")


if __name__ == "__main__":
    main()
