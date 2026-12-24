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


PROBLEM_PREFIX = "The reading is incomplete: "


def _key(message: str) -> str:
    """A whole message for comparison: case and spacing do not count, nothing else is cut."""
    return " ".join(message.split()).casefold().rstrip(" .;")


def extraction_warnings(directory: Path) -> list[str]:
    """Plain sentences, each once, most serious first; [] when the tender was read without a warning."""
    status, rubric = _load(directory / "status.json"), _load(directory / "rubric.json")
    validation = rubric.get("validation") if isinstance(rubric.get("validation"), dict) else {}
    meta = rubric.get("tender_meta") if isinstance(rubric.get("tender_meta"), dict) else {}
    problem = status.get("completeness_problem") or validation.get("completeness_problem")
    lines: list[tuple[str, str]] = []  # (shown text, message it stands for)
    if problem:
        lines.append((f"{PROBLEM_PREFIX}{problem}", str(problem)))
    if status.get("status") == "incomplete" and not problem:
        lines.append(("The reading of this tender ended incomplete.", ""))
    try:
        failed = int(status.get("pages_failed") or 0)
    except (TypeError, ValueError):
        failed = 0
    if failed:
        lines.append((f"{failed} page{'s' if failed != 1 else ''} could not be read.", ""))
    extraction = rubric.get("extraction") if isinstance(rubric.get("extraction"), dict) else {}
    for m in [*(i for i in status.get("issues") or [] if isinstance(i, str)),
              *(u.get("message") if isinstance(u, dict) else u for u in extraction.get("unanswered") or [] if u),  # the reading fixes' notes
              *(w.get("message") for w in validation.get("warnings") or [] if isinstance(w, dict) and w.get("check") == "reading")]:
        if m:
            lines.append((str(m), str(m)))
    joined = str(meta.get("extraction_warning") or "")
    if joined:  # several messages joined with "; ": the known whole ones are cut out, whatever is left is shown, however short
        for _, m in sorted(lines, key=lambda x: -len(x[1])):
            if m and m.strip():  # only where it stands whole between the joins, so "p.4" never eats into "p.40"
                joined = re.sub(rf"(^|;\s*){re.escape(m.strip())}(?=\s*;|\s*$)", r"\1", joined)
        rest = re.sub(r"(?:^|;)\s*(?=;|$)", "", joined).strip(" ;")
        if rest:
            lines.append((rest, rest))
    out: list[str] = []
    seen: set[str] = set()
    for text, message in lines:
        if _BENIGN.search(text):
            continue
        key = _key(message or text)
        if key in seen:
            continue
        seen.add(key)
        if shown := _clean(text):
            out.append(shown)
    out = list(dict.fromkeys(out))  # e.g. two raw errors both shown as "A step of the reading failed"
    if len(out) > MAX_WARNINGS:
        return out[:MAX_WARNINGS - 1] + [f"And {len(out) - MAX_WARNINGS + 1} more warnings in the job's reading log."]
    return out
