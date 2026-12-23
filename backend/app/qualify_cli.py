"""Evidence matching CLI: check a tender's eligibility criteria against the company's documents in PMS.

  python -m backend.app.qualify_cli run --rubric RUBRIC.json [--criteria PQ-3,PQ-6] [--out DIR]
         [--replay-pms DIR ...] [--offline] [--no-llm] [--tender-id JOB_ID]
  python -m backend.app.qualify_cli compare RUN_A RUN_B [--out DIR]
  python -m backend.app.qualify_cli verify RUN        (re-fetch every cited page; check quotes, facts, verdict text)
  python -m backend.app.qualify_cli check-link RUN --rubric RUBRIC.json   (files only: is RUN still valid for it?)

``run`` is also the default command (``qualify_cli --rubric ...``). PMS is read only (GET of read commands);
LLMThing is the only model backend. ``--no-llm`` is a DIAGNOSTIC mode for comparison only: the same pipeline
with every LLMThing call switched off (similarity criteria then stay Unable to Verify). Hybrid is the default.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

DEFAULT_ROOT = Path.home() / "apps" / "tender-extraction-bakeoff" / "qualify"


def _run(args: argparse.Namespace) -> int:
    from .qualify.pipeline import run

    rubric = Path(args.rubric).expanduser()
    tender = rubric.parent.name or "tender"
    mode = "rules_only" if args.no_llm else "hybrid"
    out = Path(args.out).expanduser() if args.out else \
        DEFAULT_ROOT / tender / f"{datetime.now():%Y%m%d-%H%M%S}-{mode}"
    only = [x for x in (args.criteria or "").split(",") if x.strip()] or None
    replay = [Path(p).expanduser() for p in args.replay_pms or []]
    result = run(rubric, out, use_llm=not args.no_llm, plan_mode=args.fact_plan, only=only, replay_dirs=replay,
                 offline=args.offline, tender_id=args.tender_id)
    v, m = result["verdicts"], result["metrics"]
    print(f"mode={v['mode']} bid_date={v['tender']['bid_date']} out={out}")
    for c in v["criteria"]:
        print(f"  {c['id']:<8} {c['verdict']:<16} {c['decided_by']:<9} {c['confidence']:<6} "
              f"{(c.get('title') or '')[:40]}")
    print(f"summary={v['summary']} seconds={m['total_seconds']} llm_calls={m['llm']['calls']} "
          f"pms_network={m['pms']['network_calls']} pms_cached={m['pms']['cache_hits'] + m['pms']['replayed']}")
    return 0


def _compare(args: argparse.Namespace) -> int:
    from .qualify.report import compare

    a, b = Path(args.run_a).expanduser(), Path(args.run_b).expanduser()
    md, data = compare(a, b)
    out = Path(args.out).expanduser() if args.out else a
    out.mkdir(parents=True, exist_ok=True)
    (out / "compare.md").write_text(md, encoding="utf-8")
    (out / "compare.json").write_text(json.dumps(data, indent=1, ensure_ascii=False), encoding="utf-8")
    print(md)
    print(f"written: {out / 'compare.md'}")
    return 0


def _verify(args: argparse.Namespace) -> int:
    from .qualify.verify import verify_run

    res = verify_run(Path(args.run).expanduser())
    print(json.dumps(res["counts"], indent=1))
    for p in res["problems"]:
        print("PROBLEM:", p)
    print(f"problems={len(res['problems'])} pms_network={res['pms']['network_calls']} written: {args.run}/verify.json")
    return 1 if res["problems"] else 0


def _check_link(args: argparse.Namespace) -> int:
    from .qualify.link import check_link, format_check

    res = check_link(Path(args.run).expanduser(), Path(args.rubric).expanduser())
    print(json.dumps(res, indent=1) if args.json else format_check(res))
    return {"current": 0, "equivalent": 0, "outdated": 1}.get(res["status"], 2)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] not in ("run", "compare", "verify", "check-link", "-h", "--help"):
        argv = ["run"] + argv
    parser = argparse.ArgumentParser(prog="qualify_cli", description=__doc__.split("\n\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)
    r = sub.add_parser("run", help="evaluate a tender's bid-stage eligibility criteria against PMS")
    r.add_argument("--rubric", required=True, help="rubric.json from the extraction pipeline")
    r.add_argument("--criteria", help="comma-separated criterion ids (default: all bid-stage pq_criteria)")
    r.add_argument("--out", help=f"run folder (default {DEFAULT_ROOT}/<tender>/<timestamp>-<mode>)")
    r.add_argument("--replay-pms", action="append", help="reuse PMS responses cached by an earlier run "
                   "(<run>/pms_cache); repeatable")
    r.add_argument("--offline", action="store_true", help="never call PMS; fail on anything not in the cache")
    r.add_argument("--fact-plan", choices=("off", "add", "replace"), default="off",
                   help="LLM reading of what each row asks: off (default, the wording rules alone), add (the rules stay; "
                        "checks only the plan names run too, uncovered facts block Meets, disagreements are flagged), "
                        "replace (the plan decides the checks)")
    r.add_argument("--no-llm", action="store_true", help="DIAGNOSTIC/comparison mode: zero LLMThing calls "
                   "(same pipeline; similarity criteria stay Unable to Verify). Not the production mode.")
    r.add_argument("--tender-id", help="the app's tender/job id for this rubric (recorded in verdicts.json; taken "
                   "from the path only for the app's jobs/rubric/<uuid>/rubric.json layout)")
    r.set_defaults(func=_run)
    c = sub.add_parser("compare", help="side-by-side table of two runs (e.g. hybrid vs --no-llm)")
    c.add_argument("run_a")
    c.add_argument("run_b")
    c.add_argument("--out", help="where to write compare.md/json (default: RUN_A)")
    c.set_defaults(func=_compare)
    vf = sub.add_parser("verify", help="re-fetch every cited page (GET only) and check quotes, facts, verdict text")
    vf.add_argument("run")
    vf.set_defaults(func=_verify)
    ck = sub.add_parser("check-link", help="is a run still valid for this rubric? files only, no PMS or LLM; exit 0 "
                        "current/equivalent, 1 outdated, 2 unknown")
    ck.add_argument("run")
    ck.add_argument("--rubric", required=True)
    ck.add_argument("--json", action="store_true", help="print the full result as JSON")
    ck.set_defaults(func=_check_link)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
