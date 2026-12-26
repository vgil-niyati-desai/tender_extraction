"""Run the rubric pipeline on files without the web app.

    python -m backend.app.rubric_cli --rfp RFP.pdf [--rfp PART2.docx] [--amendment CORR1.pdf --amendment NOTICE.html]
                                     [--file UNLABELLED.pdf] --out OUT_DIR

Writes to OUT_DIR:
  rubric_raw.json   the model's answer as returned (before normalisation and validation)
  rubric.json       after normalisation and deterministic validation (with the validation section)
  pages.json        every page's text and how it was read (digital / read2 / merged / unclear / read_failed)
  telemetry.json    every LLMThing call: purpose, model, think, max_tokens, finish_reason, usage, seconds
  rubric-report.pdf the readable report (marked INCOMPLETE when the completeness check fails)
  metrics.json      wall-clock seconds per stage, OCR page (each reader + Tesseract), model call and validation step,
                    plus counts (pages, OCR pages, rows, every correction by type, retries fired)
With --pages-only, only pages.json and telemetry.json are written (page reading only, no extraction call).
The page cache lives in OUT_DIR/page-cache, so a rerun does not repeat image reading (failed pages are re-read).

    python -m backend.app.rubric_cli --revalidate OUT_DIR
re-runs normalisation and validation on OUT_DIR/rubric_raw.json + pages.json with NO LLMThing call, and rewrites
rubric.json and rubric-report.pdf (useful after a validator change).
Options (defaults from RUBRIC_FIRST_THINK / RUBRIC_MODE / RUBRIC_REPAIR, else on / single / off):
  --first-think on|off   thinking on the first extraction call
  --mode single|sectioned
                         single: one iTES call (cut-off/loop -> one thinking-off retry; gap -> one targeted retry;
                         max 3 calls). sectioned: three focused calls on the same input (details + method + amendments
                         + ambiguities / pq_criteria / tq_criteria), merged, same validation; per section one
                         thinking-off retry and one targeted retry; max 6 calls.
  --repair on|off        after validation, one focused call per section whose gap the source shows (missing amendment
                         date change, CV sub-marks, dropped numbered rows), within the same ceiling
Exit code: 0 complete, 2 incomplete (completeness failure kept with a warning), 1 failed.
The LLMThing key comes from LLMTHING_API_KEY or the app key file; it is never printed or written.
"""
from __future__ import annotations

import argparse
from dataclasses import replace
import json
import sys
import threading
import time
from pathlib import Path
from typing import Any

from .rubric.classify import TenderFile
from .rubric.extract import RubricError
from .rubric.gateway import Gateway, GatewayError
from .rubric.pipeline import run_pipeline
from .rubric.unanswered import flag_gaps
from .settings import settings
from .storage import write_json_atomic


def main(argv: list[str] | None = None, gateway_factory=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--rfp", action="append", default=[], type=Path, help="base RFP PDF (repeatable)")
    ap.add_argument("--amendment", action="append", default=[], type=Path,
                    help="corrigendum / addendum / pre-bid reply / extension notice: PDF, HTML or TXT (repeatable)")
    ap.add_argument("--file", action="append", default=[], type=Path,
                    help="unlabelled file, classified with the iTES name / first-page heuristics (repeatable)")
    ap.add_argument("--out", type=Path)
    ap.add_argument("--revalidate", type=Path, metavar="OUT_DIR", help="re-validate an earlier run; no model calls")
    ap.add_argument("--first-think", choices=["on", "off"],
                    help="thinking on the first extraction call (default: RUBRIC_FIRST_THINK, else on)")
    ap.add_argument("--mode", choices=["single", "sectioned"],
                    help="single = one iTES call (max 3 calls); sectioned = details / pq / tq calls (max 6) "
                         "(default: RUBRIC_MODE, else single)")
    ap.add_argument("--repair", choices=["on", "off"],
                    help="one focused follow-up call per section with a gap the source shows "
                         "(default: RUBRIC_REPAIR, else off)")
    ap.add_argument("--pages-only", action="store_true",
                    help="only read the pages (OCR where needed): writes pages.json and telemetry.json, no extraction")
    args = ap.parse_args(argv)
    if args.revalidate:
        return revalidate(args.revalidate)
    if not args.out:
        ap.error("--out is required")
    overrides: dict[str, Any] = {}
    if args.first_think:
        overrides["rubric_first_think"] = args.first_think == "on"
    if args.mode:
        overrides["rubric_mode"] = args.mode
    if args.repair:
        overrides["rubric_repair"] = args.repair == "on"
    cfg = replace(settings, **overrides)
    labelled = [(p, "rfp") for p in args.rfp] + [(p, "amendment") for p in args.amendment] + [(p, "unlabelled") for p in args.file]
    if not labelled:
        ap.error("give at least one --rfp or --file")
    for p, _ in labelled:
        if not p.is_file():
            ap.error(f"not a file: {p}")
    out: Path = args.out
    out.mkdir(parents=True, exist_ok=True)
    files = [TenderFile(p.resolve(), label, i) for i, (p, label) in enumerate(labelled)]

    calls: list[dict[str, Any]] = []
    lock = threading.Lock()
    started = time.time()

    def write_telemetry() -> None:
        entries = [dict(c, seconds=c.get("duration_seconds")) for c in calls]
        totals: dict[str, int] = {}
        for c in calls:
            for k, v in (c.get("usage") or {}).items():
                totals[k] = totals.get(k, 0) + int(v)
        write_json_atomic(out / "telemetry.json", {
            "started_at": started, "elapsed_seconds": round(time.time() - started, 1),
            "extraction_calls": sum(1 for c in calls if str(c.get("purpose")).startswith("rubric_")),
            "ocr_calls": sum(1 for c in calls if str(c.get("purpose")).startswith("ocr_")),
            "token_totals": totals, "calls": entries})

    def on_call(entry: dict[str, Any]) -> None:
        with lock:
            calls.append(entry)
            write_telemetry()

    holder: dict[str, Gateway] = {}

    def gateway() -> Gateway:
        if "gw" not in holder:
            holder["gw"] = (gateway_factory or (lambda cb: Gateway(cfg, on_call=cb)))(on_call)
        return holder["gw"]

    seen_pages: list[dict] = []
    status = 1
    if args.pages_only:
        from .rubric import doc_extract

        try:
            cache = doc_extract.PageCache(out / "page-cache")
            dump = []
            for f in files:
                for p in doc_extract.read_document(f.path, cache, gateway, max(1, cfg.llm_max_concurrent_requests // 2)):
                    dump.append({k: p.get(k) for k in ("file", "page", "method", "unconfirmed", "clarity", "tesseract_used",
                                                       "notes", "text", "typed")} | {"role": f.label})
            write_json_atomic(out / "pages.json", dump)
            print(json.dumps([{k: d[k] for k in ("file", "page", "method", "unconfirmed", "clarity", "tesseract_used")}
                              for d in dump], indent=1))
            return 0 if all(d["method"] != "read_failed" for d in dump) else 2
        finally:
            if "gw" in holder:
                holder["gw"].close()
            write_telemetry()
    try:
        result = run_pipeline(files, cfg, gateway, out / "page-cache",
                              on_raw=lambda raw: write_json_atomic(out / "rubric_raw.json", raw),
                              on_stage=lambda s: print(f"[rubric] {s}", file=sys.stderr, flush=True),
                              on_page=seen_pages.append)
        write_json_atomic(out / "rubric_raw.json", result.raw)
        write_json_atomic(out / "rubric.json", result.rubric)
        write_json_atomic(out / "pages.json", result.pages_dump())
        from .rubric.report import write_rubric_report

        with result.metrics.stage("report_build"):
            write_rubric_report(out / "rubric-report.pdf", result.rubric, {}, result.complete)
        write_json_atomic(out / "metrics.json", result.metrics_summary(list(calls)))
        v = result.rubric["validation"]
        print(json.dumps({"status": v["status"], "completeness_problem": v["completeness_problem"],
                          "mode": cfg.rubric_mode, "first_think": cfg.rubric_first_think, "repair": cfg.rubric_repair,
                          "repairs": result.rubric["extraction"].get("repairs"),
                          "context_mode": result.context.mode, "warnings": v["counts"]["warnings"],
                          "rows": v["counts"], "extraction_calls": [
                              {k: c.get(k) for k in ("purpose", "section", "think", "finish_reason", "outcome", "usage")}
                              for c in result.calls]}, indent=1))
        status = 0 if result.complete and not result.block_gaps else 2
    except (RubricError, GatewayError) as error:
        print(f"[rubric] FAILED: {error}", file=sys.stderr)
        write_json_atomic(out / "pages.json", [{k: p.get(k) for k in ("file", "page", "method", "unconfirmed", "notes", "text")}
                                               for p in seen_pages])
        write_json_atomic(out / "error.json", {"error": str(error), "type": type(error).__name__,
                                                "code": getattr(error, "code", None)})
    finally:
        if "gw" in holder:
            holder["gw"].close()
        write_telemetry()
    return status


def revalidate(out: Path) -> int:
    import copy

    from .rubric.html_clean import clean_rubric_text
    from .rubric.normalise import REFUSED, normalise, rubric_problem
    from .rubric.pipeline import finalise_rubric
    from .rubric.report import write_rubric_report
    from .storage import read_json

    raw = read_json(out / "rubric_raw.json")
    pages = read_json(out / "pages.json")
    previous = read_json(out / "rubric.json") if (out / "rubric.json").is_file() else {}
    base = [p for p in pages if p.get("role") == "rfp"]
    amendments: list[tuple[str, list[dict]]] = []
    for p in pages:
        if p.get("role") != "amendment":
            continue
        if not amendments or amendments[-1][0] != p["file"]:
            amendments.append((p["file"], []))
        amendments[-1][1].append(p)
    for group in [base] + [g for _, g in amendments]:
        for p in group:
            p.setdefault("typed", p.get("text", "") if p.get("method") == "digital" else "")
    rubric = normalise(copy.deepcopy(raw))
    problem = rubric_problem(rubric)
    if problem and any(f in problem for f in REFUSED):
        print(f"[rubric] the saved answer is not usable: {problem}", file=sys.stderr)
        return 1
    if problem:
        rubric["tender_meta"]["extraction_warning"] = problem
    old_val = previous.get("validation") or {}
    issues = [w["message"] for w in old_val.get("warnings", []) if w.get("check") == "reading"]
    rubric = finalise_rubric(rubric, base, amendments, old_val.get("amendment_order") or [], issues,
                             sorted({p["file"] for p in base}, key=[p["file"] for p in base].index))
    if previous.get("extraction"):
        rubric["extraction"] = previous["extraction"]
        flag_gaps(rubric, [x for x in previous["extraction"].get("unanswered") or [] if isinstance(x, dict)])
    clean_rubric_text(rubric)  # after validation, as in run_pipeline
    write_json_atomic(out / "rubric.json", rubric)
    complete = rubric["validation"]["status"] == "complete"
    write_rubric_report(out / "rubric-report.pdf", rubric, {}, complete)
    print(json.dumps({"status": rubric["validation"]["status"], "warnings": rubric["validation"]["counts"]}, indent=1))
    return 0 if complete else 2


if __name__ == "__main__":
    sys.exit(main())
