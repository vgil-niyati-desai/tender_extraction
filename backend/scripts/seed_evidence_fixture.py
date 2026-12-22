"""DEV FIXTURE ONLY: put an existing qualify ``verdicts.json`` into a job as a finished evidence-check run.

    python backend/scripts/seed_evidence_fixture.py JOB_DIR VERDICTS.json [--run-id ID] [--by NAME] [--relink]

Copies the file to ``JOB_DIR/evidence/runs/<run_id>/verdicts.json`` and records a ``done`` attempt in
``JOB_DIR/evidence/state.json`` (latest_done = run_id). ``desk.json`` is never touched.

``--relink`` rewrites the extraction block and every criterion fingerprint against THIS job's rubric.json (criteria
matched by id), so ``check_link`` reports the run as current. That claims the verdicts were judged on this rubric when
they were not: use it for UI screenshots only, never on kept app data.
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from backend.app.qualify import link  # noqa: E402
from backend.app.qualify.pipeline import load_criteria  # noqa: E402
from backend.app.storage import utc_now, write_json_atomic  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("job_dir", type=Path)
    ap.add_argument("verdicts", type=Path)
    ap.add_argument("--run-id", default=None, help="default: now, UTC YYYYMMDD-HHMMSS")
    ap.add_argument("--by", default="fixture")
    ap.add_argument("--relink", action="store_true", help="re-fingerprint against the job's rubric (screenshots only)")
    args = ap.parse_args(argv)

    job_dir = args.job_dir.resolve()
    rubric_path = job_dir / "rubric.json"
    if not (job_dir / "status.json").is_file() or not rubric_path.is_file():
        print(f"error: {job_dir} is not a job directory with a rubric.json", file=sys.stderr)
        return 2
    run_id = args.run_id or datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    run_dir = job_dir / "evidence" / "runs" / run_id
    if run_dir.exists():
        print(f"error: {run_dir} exists", file=sys.stderr)
        return 2
    print("WARNING: this is a DEV FIXTURE, not a real evidence check of this job"
          + (" (--relink: fingerprints rewritten to match this rubric; freshness is fabricated)" if args.relink else ""),
          file=sys.stderr)

    run_dir.mkdir(parents=True)
    if not args.relink:
        shutil.copyfile(args.verdicts, run_dir / "verdicts.json")
    else:
        verdicts = json.loads(args.verdicts.read_text(encoding="utf-8"))
        raw, rubric = link.read_rubric(rubric_path)
        rows = {r["id"]: r for r in load_criteria(rubric)}
        verdicts["schema_version"] = "qualify/2"
        verdicts["extraction"] = {**link.extraction_block(raw, rubric, rubric_path, tender_id=job_dir.name,
                                                          tender_id_source="flag"),
                                  "fixture_relinked_from": str(args.verdicts.resolve())}
        matched, unmatched = [], []
        for c in verdicts.get("criteria") or []:
            row = rows.get(c.get("id"))
            if row is None:
                c.pop("criterion_fingerprint", None)
                unmatched.append(c.get("id"))
            else:
                c["criterion_fingerprint"] = link.criterion_fingerprint(row)
                matched.append(c["id"])
        write_json_atomic(run_dir / "verdicts.json", verdicts)
        print(f"relinked {len(matched)} criteria; not in this rubric's bid-stage rows: {unmatched or 'none'}")

    state_path = job_dir / "evidence" / "state.json"
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    state = {"attempts": state.get("attempts") or [], "latest_done": state.get("latest_done"),
             "audit": state.get("audit") or []}
    now = utc_now()
    state["attempts"].append({"run_id": run_id, "status": "done", "started_at": now, "finished_at": now,
                              "by": args.by, "message": ""})
    state["latest_done"] = run_id
    state["audit"].append({"at": now, "by": args.by, "action": "check_done", "run_id": run_id,
                           "note": f"dev fixture seeded from {args.verdicts}" + (" (relinked)" if args.relink else "")})
    write_json_atomic(state_path, state)

    res = link.check_link(run_dir, rubric_path)
    counts: dict[str, int] = {}
    for r in res.get("criteria") or []:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    print(f"run {run_id}: check_link={res['status']} {counts}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
