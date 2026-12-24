"""Tie a matcher run to the exact extraction (rubric.json) it judged, and check a run against a newer extraction.

A run's ``verdicts.json`` carries an ``extraction`` block:

* ``rubric_sha256``: SHA-256 of the exact rubric.json bytes that were parsed (read once; hashed and parsed from the
  same bytes);
* ``tender_id``: the app's tender/job id, from ``--tender-id`` or, only when the rubric sits in the app's
  ``jobs/rubric/<uuid>/rubric.json`` layout, from the path; otherwise null (never guessed);
* ``matcher_commit``: the git commit of the matcher code, when available;
* ``tender_fingerprint`` and, on every judged criterion, ``criterion_fingerprint``: SHA-256 of canonical JSON
  (sorted keys, no whitespace) over the extracted fields the verdict depends on (see ``TENDER_FIELDS`` and
  ``EXCLUDED_CRITERION_FIELDS``).

``check_link`` (CLI ``check-link``) compares a finished run with a rubric file, reading files only: no PMS, no LLM.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path
from typing import Any

FINGERPRINT_SCHEME = "qualify-link/3"

# tender_meta fields that change verdicts: the bid date (validity and look-back windows; the final date, else the
# original one), the estimated value (thresholds written as a % of it) and the tender's title and executive brief
# (the experience judge's "similar to THIS tender" context).
# reference_no marks the award of this tender itself (never past experience for it); authority only labels the
# report and is deliberately left out. Add a field here when the matcher
# starts reading another tender_meta field (and bump FINGERPRINT_SCHEME).
TENDER_FIELDS = ("final_submission_date", "original_submission_date", "title", "executive_brief", "estimated_value",
                 "reference_no")

# The criterion fingerprint covers the WHOLE extracted pq_criteria row except its id (the match key, compared
# separately) and these fields. Each is extraction
# bookkeeping (how/where the extractor found the row, its own QA state) and is read nowhere in backend/app/qualify
# (guarded by tests/test_qualify_link.py::test_excluded_fields_are_not_read). Removing a name from this set is the
# way to start fingerprinting it; adding one needs the same proof that no verdict reads it.
EXCLUDED_CRITERION_FIELDS = frozenset({
    "evidence_status", "verification_status", "source_spans", "harvested",
    "quote_by_model", "page_cited_by_model", "context_window",
})

_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def canonical(obj: Any) -> bytes:
    """Canonical JSON: sorted keys, no insignificant whitespace, UTF-8, so key order and layout never matter."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def criterion_fingerprint(row: dict[str, Any]) -> str:
    """The row's content without its id: check-link matches the id and this fingerprint separately, so the same
    content under a new id is reported as moved, and the same id with other content is never current."""
    return _sha(canonical({k: v for k, v in row.items() if k not in EXCLUDED_CRITERION_FIELDS and k != "id"}))


def tender_values(rubric: dict[str, Any]) -> dict[str, Any]:
    meta = rubric.get("tender_meta") or {}
    return {k: meta.get(k) for k in TENDER_FIELDS}


def tender_fingerprint(rubric: dict[str, Any]) -> str:
    return _sha(canonical(tender_values(rubric)))


def read_rubric(path: Path) -> tuple[bytes, dict[str, Any]]:
    """The rubric's raw bytes and the dict parsed from those same bytes."""
    raw = Path(path).read_bytes()
    return raw, json.loads(raw.decode("utf-8"))


def tender_id_from_path(path: Path) -> str | None:
    """The job id when the rubric sits in the app's ``.../jobs/rubric/<uuid>/rubric.json`` layout, else None."""
    p = Path(path).expanduser().absolute()
    parts = p.parts
    if len(parts) >= 4 and parts[-1] == "rubric.json" and parts[-3] == "rubric" and parts[-4] == "jobs" \
            and _UUID.match(parts[-2]):
        return parts[-2]
    return None


def resolve_tender_id(path: Path, flag: str | None) -> tuple[str | None, str | None]:
    """(tender_id, source). The flag wins; a flag that contradicts the app layout's id is an error."""
    from_path = tender_id_from_path(path)
    if flag:
        flag = flag.strip()
        if from_path and from_path != flag:
            raise ValueError(f"--tender-id {flag} does not match the job id in the rubric path ({from_path})")
        return flag, "flag"
    if from_path:
        return from_path, "path"
    return None, None


def matcher_commit() -> dict[str, Any]:
    """Git commit of the matcher code and whether tracked files differ from it; nulls when git is unavailable."""
    here = Path(__file__).resolve().parent
    try:
        head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=here, capture_output=True, text=True, timeout=5)
        if head.returncode != 0:
            return {"matcher_commit": None, "matcher_dirty": None}
        dirty = subprocess.run(["git", "status", "--porcelain", "--untracked-files=no"], cwd=here,
                               capture_output=True, text=True, timeout=5)
        return {"matcher_commit": head.stdout.strip() or None,
                "matcher_dirty": bool(dirty.stdout.strip()) if dirty.returncode == 0 else None}
    except (OSError, subprocess.SubprocessError):
        return {"matcher_commit": None, "matcher_dirty": None}


def extraction_block(raw: bytes, rubric: dict[str, Any], rubric_path: Path, *, tender_id: str | None,
                     tender_id_source: str | None, only: list[str] | None = None) -> dict[str, Any]:
    return {
        "rubric_sha256": _sha(raw),
        "rubric_path": str(rubric_path),
        "tender_id": tender_id,
        "tender_id_source": tender_id_source,
        **matcher_commit(),
        "fingerprint_scheme": FINGERPRINT_SCHEME,
        "tender_values": tender_values(rubric),  # the TENDER_FIELDS judged, so check-link can name a change
        "excluded_criterion_fields": sorted(EXCLUDED_CRITERION_FIELDS),
        "tender_fingerprint": tender_fingerprint(rubric),
        "criteria_filter": [x.strip() for x in only if x.strip()] if only else None,
    }


def check_link(run_dir: Path, rubric_path: Path) -> dict[str, Any]:
    """Compare a finished run with a rubric. Status: ``current`` (same bytes), ``equivalent`` (different bytes, every
    fingerprint the verdicts depend on identical), ``outdated`` or ``unknown`` (the run has no extraction block)."""
    from .pipeline import load_criteria

    v = json.loads((Path(run_dir) / "verdicts.json").read_text(encoding="utf-8"))
    raw, rubric = read_rubric(rubric_path)
    new_sha = _sha(raw)
    ext = v.get("extraction")
    out: dict[str, Any] = {"run": str(run_dir), "rubric": str(rubric_path), "rubric_sha256": new_sha,
                           "schema_version": v.get("schema_version")}
    if not ext or not ext.get("rubric_sha256"):
        return {**out, "status": "unknown", "reason": "the run records no extraction block (written before "
                "qualify/2); it cannot be tied to any extraction", "criteria": []}
    out.update(run_rubric_sha256=ext["rubric_sha256"], tender_id=ext.get("tender_id"))
    if ext.get("fingerprint_scheme") != FINGERPRINT_SCHEME and ext["rubric_sha256"] != new_sha:
        return {**out, "status": "unknown", "reason": f"run uses fingerprint scheme {ext.get('fingerprint_scheme')}, "
                f"this matcher {FINGERPRINT_SCHEME}", "criteria": []}
    tender_changed = ext.get("tender_fingerprint") != tender_fingerprint(rubric)
    old_vals, new_vals = ext.get("tender_values") or {}, tender_values(rubric)
    tender_diff = [k for k in TENDER_FIELDS if old_vals.get(k) != new_vals.get(k)] if tender_changed else []
    tender_note = "content unchanged; tender field(s) changed: " + (", ".join(tender_diff) or "see tender_fingerprint")
    judged = {c["id"]: c.get("criterion_fingerprint") for c in v.get("criteria") or []}
    rows_by_id: dict[str, list[dict[str, Any]]] = {}
    for row in load_criteria(rubric, None, ext.get("block")):  # the rows a run of this rubric would judge (bid stage, active)
        rows_by_id.setdefault(row["id"], []).append(row)
    new_fp = {i: [criterion_fingerprint(r) for r in rows] for i, rows in rows_by_id.items()}
    old_by_fp = {fp: i for i, fp in judged.items() if fp}
    flt = ext.get("criteria_filter")
    rows = []
    for cid, fp in judged.items():
        got = new_fp.get(cid)
        if not got:
            moved = [i for i, fps in new_fp.items() if fp in fps]
            rows.append({"id": cid, "status": "missing",
                         "note": f"same content now under {', '.join(moved)}" if moved else ""})
        elif len(got) > 1:
            rows.append({"id": cid, "status": "changed", "note": f"id appears {len(got)} times in the new extraction"})
        elif not fp or got[0] != fp:
            moved = old_by_fp.get(got[0])
            note = f"content matches what {moved} had when judged" if moved and moved != cid else "content changed"
            rows.append({"id": cid, "status": "changed",
                         "note": note + (" (tender fields changed too)" if tender_changed else "")})
        elif tender_changed:
            rows.append({"id": cid, "status": "changed", "note": tender_note})
        else:
            rows.append({"id": cid, "status": "unchanged", "note": ""})
    for cid in rows_by_id:
        if cid not in judged:
            excluded = flt is not None and cid not in flt
            rows.append({"id": cid, "status": "not_judged" if excluded else "new",
                         "note": "outside the run's --criteria filter" if excluded else "new and not judged"})
    if ext["rubric_sha256"] == new_sha:
        status = "current"
    elif all(r["status"] in ("unchanged", "not_judged") for r in rows) and not tender_changed:
        status = "equivalent"
    else:
        status = "outdated"
    return {**out, "status": status, "tender_changed": tender_changed, "tender_fields_changed": tender_diff,
            "criteria": rows}


def format_check(res: dict[str, Any]) -> str:
    lines = [f"status={res['status']} run={res['run']}",
             f"  rubric={res['rubric']} sha256={res['rubric_sha256'][:12]}"]
    if res["status"] == "unknown":
        lines.append(f"  {res['reason']}")
        return "\n".join(lines)
    lines.append(f"  judged sha256={res['run_rubric_sha256'][:12]} tender_id={res.get('tender_id')}")
    if res["status"] == "current":
        lines.append("  same extraction bytes: every verdict applies")
        return "\n".join(lines)
    if res["status"] == "equivalent":
        lines.append("  different bytes, but every fingerprint the verdicts depend on is identical")
    if res.get("tender_changed"):
        lines.append(f"  tender field(s) the verdicts read changed ({', '.join(res.get('tender_fields_changed') or [])}): "
                     "every judged criterion is outdated")
    for r in res["criteria"]:
        lines.append(f"  {r['id']:<10} {r['status']:<10} {r['note']}".rstrip())
    counts: dict[str, int] = {}
    for r in res["criteria"]:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    lines.append("  " + " ".join(f"{k}={n}" for k, n in sorted(counts.items())))
    return "\n".join(lines)
