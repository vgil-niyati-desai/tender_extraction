"""Condition-ledger evidence matching CLI (PQ criteria and TQ items; no marks).

  python -m backend.app.evidence_cli run --rubric RUBRIC.json [--criteria PQ-1,TQ-3] [--out DIR]
         [--replay-pms DIR ...] [--offline] [--no-tq]
  python -m backend.app.evidence_cli verify RUN      (re-fetch every cited page: quotes, facts, verdict text)
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime
from pathlib import Path

DEFAULT_ROOT = Path.home() / "apps" / "tender-extraction-bakeoff" / "evidence"


def _run(a: argparse.Namespace) -> int:
    from .evidence.pipeline import run

    rubric = Path(a.rubric).expanduser()
    out = Path(a.out).expanduser() if a.out else DEFAULT_ROOT / rubric.parent.name / f"{datetime.now():%Y%m%d-%H%M%S}"
    only = [x.strip() for x in (a.criteria or "").split(",") if x.strip()] or None
    res = run(rubric, out, only=only, replay_dirs=[Path(p).expanduser() for p in a.replay_pms or []],
              offline=a.offline, include_tq=not a.no_tq, workers=a.workers)
    v, m = res["verdicts"], res["metrics"]
    for c in v["criteria"] + v["tq_items"]:
        st = " ".join(f"{x['id']}={x['status']}" for x in c.get("conditions") or [])
        print(f"  {c['id']:<8} {str(c.get('verdict')):<16} {st[:150]}")
    print(f"out={out} seconds={m['total_seconds']} llm_calls={m['llm']['calls']} pms_network={m['pms']['network_calls']}")
    return 0


def _verify(a: argparse.Namespace) -> int:
    """The PQ verifier over criteria AND tq_items (it reads ``criteria``): a temporary copy with both."""
    from .qualify.verify import verify_run

    run = Path(a.run).expanduser()
    v = json.loads((run / "verdicts.json").read_text(encoding="utf-8"))
    tmp = run / "_verify_all"
    tmp.mkdir(exist_ok=True)
    (tmp / "verdicts.json").write_text(json.dumps({**v, "criteria": v["criteria"] + [
        r for r in v.get("tq_items") or [] if r.get("verdict")]}, ensure_ascii=False), encoding="utf-8")
    res = verify_run(tmp)
    shutil.copy(tmp / "verify.json", run / "verify.json") if (tmp / "verify.json").exists() else None
    print(json.dumps(res["counts"], indent=1))
    for p in res["problems"]:
        print("PROBLEM:", p)
    print(f"problems={len(res['problems'])}")
    return 1 if res["problems"] else 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="evidence_cli")
    sub = ap.add_subparsers(dest="cmd", required=True)
    r = sub.add_parser("run")
    r.add_argument("--rubric", required=True)
    r.add_argument("--criteria")
    r.add_argument("--out")
    r.add_argument("--replay-pms", action="append")
    r.add_argument("--offline", action="store_true")
    r.add_argument("--no-tq", action="store_true")
    r.add_argument("--workers", type=int, default=3)
    r.set_defaults(fn=_run)
    vv = sub.add_parser("verify")
    vv.add_argument("run")
    vv.set_defaults(fn=_verify)
    a = ap.parse_args(argv)
    return a.fn(a)


if __name__ == "__main__":
    sys.exit(main())
