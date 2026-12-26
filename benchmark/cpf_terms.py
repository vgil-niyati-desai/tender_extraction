"""What cpf_commercial.py and cpf_financial.py share: one tender read by the app's own pipeline, and its rows scored (integration/CATEGORY_RUN_CONTRACT.md)."""
from __future__ import annotations

import sys
from dataclasses import replace
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
sys.path[:0] = [p for p in (str(HERE), str(HERE.parent)) if p not in sys.path]
import score_cpf as S  # noqa: E402

SHOWN = ("commercial_terms", "price_rules", "price_schedule", "block_status", "evaluation_method")
FINE = ("could not be read from the scan", "rows were left out", "prints the RFP again", "no price form was found")  # said on the page; anything else means that a question got no proper answer


def read(files: list[dict[str, Any]], out: Path) -> dict[str, Any]:
    """The whole pipeline, as for an uploaded tender: method and weights come from the finished rubric, terms and prices from the pass after it."""
    from backend.app.rubric.classify import TenderFile
    from backend.app.rubric.gateway import Gateway
    from backend.app.rubric.pipeline import run_pipeline
    from backend.app.settings import settings
    from backend.app.storage import write_json_atomic

    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    cfg = replace(settings, rubric_commercial_financial=True)
    tender = [TenderFile(Path(f["path"]), "amendment" if f.get("role") == "amendment" else "rfp", n) for n, f in enumerate(files)]
    with Gateway(cfg) as gateway:
        result = run_pipeline(tender, cfg, lambda: gateway, out / "page-cache")
    write_json_atomic(out / "rubric.json", result.rubric)
    write_json_atomic(out / "pages.json", result.pages_dump())
    if bad := [g for g in result.block_gaps if not any(x in g for x in FINE)]:
        raise RuntimeError("; ".join(bad))
    return S.shown({k: result.rubric.get(k) for k in SHOWN})


def _why(x: dict[str, Any]) -> str:
    if x.get("conflict") and not S.right(x):
        if not x["answered"]:
            return "contradiction: nothing shown"
        if x["sides_value"] < x["versions"]:
            return f"contradiction: {'one side only' if x['sides_value'] == 1 else 'not every version'} ({x['sides_value']} of {x['versions']} versions shown)" if x["sides_value"] else "contradiction: no version is right"
        every = "both" if x["versions"] == 2 else "all"
        return f"contradiction: {every} shown, but {x['sides']} of {x['versions']} with a page and a row of their own" if not x["page"] else f"contradiction: {every} shown, not flagged"
    if S.right(x):
        return "right" + (f"; {x['stray']} other figures shown beside it" if x["stray"] else "")
    if x["invented"]:
        return "the app shows something the tender does not state"
    return "nothing shown" if not x["answered"] else "; ".join([*(f"{k} is not right" for k in x.get("wrong") or [] if not x["value"]), *(["another page"] if not x["page"] else [])]) or "not right"


def score(block: str, key: dict[str, Any], got: dict[str, Any] | None, lines: bool = False) -> dict[str, Any]:
    """A topic is right when the app speaks where the tender does, every checked value is right, and the page is one of the evidence.
    Where the tender contradicts itself: every entry of ``versions`` with its page, and the app's word that they contradict each other."""
    got, files = got or {}, {f["id"]: S._file(f["path"]) for f in key["files"]}
    rows, invented = [], 0
    for entry in key[block]:
        x = S.score_topic(entry, got, files)
        rows.append({"id": entry["topic"], "right": S.right(x), "why": _why(x), **{k: x.get(k) for k in ("answered", "value", "page", "stray", "conflict", "flagged", "false_conflict")}})
        invented += bool(x["invented"])
    if lines:
        found, extra = S.match_lines(key.get("price_lines") or [], [r for r in got.get("price_schedule") or [] if isinstance(r, dict)], files)
        for n, x in found.items():
            wrong = [c for c, ok in x["cells"].items() if not ok]
            why = "line not found" if not x["found"] else "; ".join([*(["another page"] if not x["page"] else []), *(f"{c} is not right" for c in wrong)]) or "right"
            rows.append({"id": f"line {n}", "right": bool(x["page"] and not wrong), "why": why, "found": x["found"], "page": x["page"], "cells": x["cells"]})
        return {"rows": rows, "invented": extra, "invented_topics": invented}
    return {"rows": rows, "invented": invented}
