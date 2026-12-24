"""The extraction warnings stored on a job, for the top of the Eligibility and Technical sections.

When there is one, every suggestion of the evidence checks carries the note READ_NOTE: what was matched may rest on a tender that
was not read completely. Read from the job's own files only (``status.json`` and ``rubric.json``); the extraction pipeline
(``rubric/``) is not touched. The reading fixes (feature/pq-extraction-delivery2) write into the same fields (``issues``,
``validation.warnings`` with check "reading", ``tender_meta.extraction_warning``), so their warnings show here once merged.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

READ_NOTE = "The tender may not have been read completely."
MAX_WARNINGS = 12
MAX_LEN = 400
# a duplicate or copy of a tender file that was left out on purpose is no reading problem
_BENIGN = re.compile(r"(?:the duplicate was not used|is another copy of a tender file|repeats the base RFP)", re.I)
_RAW = re.compile(r"(?:Traceback|Error\(|Exception\(|https?://\S+|/home/\S+)")


def _load(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _clean(text: Any) -> str:
    s = " ".join(str(text or "").split())
    if not s or _RAW.search(s):
        return "" if not s else "A step of the reading failed (details are in the server log)."
    s = s[0].upper() + s[1:]
    return s if len(s) <= MAX_LEN else s[:MAX_LEN].rsplit(" ", 1)[0] + " …"


def extraction_warnings(directory: Path) -> list[str]:
    """Plain sentences, each once, most serious first; [] when the tender was read without a warning."""
    status, rubric = _load(directory / "status.json"), _load(directory / "rubric.json")
    validation = rubric.get("validation") if isinstance(rubric.get("validation"), dict) else {}
    meta = rubric.get("tender_meta") if isinstance(rubric.get("tender_meta"), dict) else {}
    found: list[str] = []
    problem = status.get("completeness_problem") or validation.get("completeness_problem")
    if problem:
        found.append(f"The reading is incomplete: {problem}")
    if status.get("status") == "incomplete" and not problem:
        found.append("The reading of this tender ended incomplete.")
    try:
        failed = int(status.get("pages_failed") or 0)
    except (TypeError, ValueError):
        failed = 0
    if failed:
        found.append(f"{failed} page{'s' if failed != 1 else ''} could not be read.")
    extraction = rubric.get("extraction") if isinstance(rubric.get("extraction"), dict) else {}
    found += [str(i) for i in status.get("issues") or [] if isinstance(i, str)]
    found += [str(u.get("message") if isinstance(u, dict) else u) for u in extraction.get("unanswered") or [] if u]  # the reading fixes' notes
    found += [str(w.get("message")) for w in validation.get("warnings") or [] if isinstance(w, dict) and w.get("check") == "reading"]
    if meta.get("extraction_warning"):  # several messages joined with "; ": only what no whole message above already says
        found.append(str(meta["extraction_warning"]))
    texts = [t for w in found if not _BENIGN.search(w) and (t := _clean(w))]
    keys = [re.sub(r"[^a-z0-9]+", "", t.lower()) for t in texts]
    out: list[str] = []
    kept: list[str] = []
    for text, key in zip(texts, keys):
        if not key or any(key in k for k in kept):  # the same, or standing inside a line already kept
            continue
        joined = [k for k in kept if k in key]
        if joined and len(key) - sum(len(k) for k in joined) < 40:  # a join of lines already kept says nothing new
            continue
        kept.append(key)
        out.append(text)
    if len(out) > MAX_WARNINGS:
        return out[:MAX_WARNINGS - 1] + [f"And {len(out) - MAX_WARNINGS + 1} more warnings in the job's reading log."]
    return out
