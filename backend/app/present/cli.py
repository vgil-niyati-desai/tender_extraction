"""Generate display text (display.json) for rubric jobs.

    python -m backend.app.present.cli --job <id> | --all [--model M] [--force] [--out DIR]

Jobs live under TENDER_JOB_ROOT (as for the app). A job whose display.json was written for the current rubric.json
(same source_hash) is skipped unless --force. --out DIR writes DIR/<id>.display.json instead of the job directory.
"""
from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

from ..rubric import jobs
from .generate import DEFAULT_MODEL
from .service import generate_for_job


def job_ids_with_rubric() -> list[str]:
    root = jobs.root()
    if not root.is_dir():
        return []
    return sorted(d.name for d in root.iterdir() if d.is_dir() and (d / "rubric.json").is_file())


def main(argv: list[str] | None = None, chat=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m backend.app.present.cli", description=__doc__.split("\n\n")[0])
    which = ap.add_mutually_exclusive_group(required=True)
    which.add_argument("--job", action="append", help="job id (repeatable)")
    which.add_argument("--all", action="store_true", help="every job with a rubric.json")
    ap.add_argument("--model", default=None, help=f"LLMThing model (default {DEFAULT_MODEL}; env TENDER_DISPLAY_MODEL)")
    ap.add_argument("--force", action="store_true", help="regenerate even when display.json is current")
    ap.add_argument("--out", type=Path, default=None, help="write <out>/<id>.display.json instead of the job dir")
    args = ap.parse_args(argv)

    ids = job_ids_with_rubric() if args.all else args.job
    failures = 0
    for job_id in ids:
        try:
            display = asyncio.run(generate_for_job(job_id, model=args.model, force=args.force, out=args.out,
                                                   chat=chat))
        except Exception as error:  # noqa: BLE001 - report and continue with the next job
            failures += 1
            print(f"{job_id}  error: {error}", file=sys.stderr)
            continue
        if display is None:
            print(f"{job_id}  skipped (display.json is current)")
            continue
        s = display["stats"]
        reasons: dict[str, int] = {}
        for f in display["fallback"]:
            kind = f["reason"].split(":")[0]
            reasons[kind] = reasons.get(kind, 0) + 1
        detail = ", ".join(f"{k} {v}" for k, v in sorted(reasons.items()))
        print(f"{job_id}  model {display['model']}  fields {s['fields']}  generated {s['generated']}  "
              f"fallback {s['fallback']}" + (f" ({detail})" if detail else ""))
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
