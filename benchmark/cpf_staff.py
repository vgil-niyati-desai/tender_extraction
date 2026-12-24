"""Key staff for the runner of the sealed set (issue_board/integration/CATEGORY_RUN_CONTRACT.md): ``read(files, out)`` and ``score(key, got)``.

``read`` takes one tender through the app's own steps: the whole rubric (the verdicts need its bid date, corrigenda and marks table), the staff rows, and their check
against the two PMS snapshots (company papers with the payroll returns, and staff with CVs and certificates). ``score`` compares one tender of the key with that;
the fields it needs of a key row are in ``issue_board/categories/FORMAT_STAFF.md``. Whether a cited paper really proves a Meets (DECISIONS 13, 13a) is for the
key's owner to say: every row carries its verdict, its parts and their papers."""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

BLOCK, MEETS = "staff_requirements", "Meets"
VERDICTS = {MEETS, "Partially Meets", "Does Not Meet", "Unable to Verify"}
KINDS = {"headcount": {"headcount"}, "certified_people": {"certified", "headcount"}, "role": {"role"}, "team": {"team", "role", "cv_format"}}  # of the key: those of the app
ALSO_CALLED = {"certified": "certified_people", "named_role": "role", "team_no_rule": "team", "scored_team": "team", "cv_format": "team"}
SAME = 0.6  # share of the words two wordings of one demand have in common


def _named(files: list[dict[str, Any]], folder: Path) -> dict[str, dict[str, Any]]:
    """{file name: file}: links under the files' own names, told apart when two are the same."""
    folder.mkdir(parents=True, exist_ok=True)
    out: dict[str, dict[str, Any]] = {}
    for f in files:
        path = Path(f["path"]).resolve()
        name, n = path.name, 2
        while name.lower() in {x.lower() for x in out}:
            name, n = f"{path.stem} ({n}){path.suffix}", n + 1
        link = folder / name
        if not link.exists():
            link.symlink_to(path)
        out[name] = {**f, "link": link}
    return out


def snapshots() -> Any:
    """Both PMS snapshots as one, or a loud stop: without the payroll returns or the CVs the verdicts would only look like answers."""
    from datetime import date

    from backend.app.qualify import checks
    from backend.app.qualify.context import Ctx
    from backend.app.qualify.llm import QualifyLLM
    from backend.app.qualify.snapshot import StaffSnapshotPMS

    pms = StaffSnapshotPMS(use_run_caches=False)
    returns = checks._ecr_docs(Ctx(pms, QualifyLLM(enabled=False), date.today(), {}))
    unread = [d["id"] for d, _, _ in returns if not pms.get("doc", id=d["id"]).get("pages")]
    if not returns or unread:
        raise RuntimeError("the snapshot of the company papers has no readable payroll return")
    if not pms.staff or not any(pms.get("doc", id=i).get("pages") for p in pms.staff[:50] for i in (p.get("cv_document_ids") or [])[:1]):
        raise RuntimeError("the staff snapshot has no people or no CVs")
    return pms


def read(files: list[dict[str, Any]], out: Path) -> dict[str, Any]:
    from backend.app.qualify import pipeline as qualify
    from backend.app.rubric import pipeline as rubric_pipeline
    from backend.app.rubric.classify import TenderFile
    from backend.app.rubric.gateway import Gateway
    from backend.app.rubric.list_reader import FAILED
    from backend.app.settings import settings

    pms = snapshots()  # before any question to the model
    if not settings.rubric_staff:
        raise RuntimeError("RUBRIC_STAFF is off: the staff rows would not be read")
    out = Path(out)
    named = _named(files, out / "inputs")
    gw = Gateway(settings)
    try:
        result = rubric_pipeline.run_pipeline([TenderFile(f["link"], f["role"], n) for n, f in enumerate(named.values())], settings, lambda: gw, out / "page-cache")
    finally:
        gw.close()
    status = result.rubric["block_status"][BLOCK]
    if status["state"] == FAILED:
        raise RuntimeError("the staff requirements could not be read (see the log)")  # never an empty list instead of a fault
    path = out / "rubric.json"
    path.write_text(json.dumps(result.rubric, ensure_ascii=False, indent=1), encoding="utf-8")
    judged = qualify.run(path, out / "staff", pms=pms, block=BLOCK)["verdicts"] if result.rubric.get(BLOCK) else {"criteria": [], "tender": {}}
    whole = [] if result.complete else ["the rubric of this tender is not complete: bid date, corrigenda or marks table may be missing"]
    return shown(result.rubric, judged, [*whole, *result.block_gaps, *result.issues], {n: f["id"] for n, f in named.items()})


def shown(rubric: dict[str, Any], judged: dict[str, Any], warnings: list[str], ids: dict[str, str]) -> dict[str, Any]:
    """The staff rows with verdict and papers, with the key's names for the files. ``verdict`` is the matcher's own; ``verdict_in_app`` is what is left of it behind
    the kind gate, which keeps every staff kind closed until this very measurement."""
    from backend.app.kind_gate import gate

    by_id = {c["id"]: c for c in judged["criteria"]}
    gated = {c["id"]: c["verdict"] for c in gate.gate_pq(judged)["criteria"]} if by_id else {}
    rows = []
    for r in rubric.get(BLOCK) or []:
        row = {k: r.get(k) for k in ("id", "title", "requirement", "staff_kind", "stage", "status", "page", "personnel", "evidence_required", "max_marks")} | {"file": ids.get(r.get("file"), r.get("file"))}
        if v := by_id.get(r["id"]):
            papers = {e["id"]: e for e in v.get("evidence") or []}
            row |= {k: v.get(k) for k in ("verdict", "explanation", "gaps", "review_reasons", "proven_marks", "possible_marks", "needs_person_marks", "error")} | {
                "verdict_in_app": gated.get(r["id"]),
                "parts": [{"part": p.get("part"), "verdict": p.get("verdict"), "proof": [
                    {"document": e.get("pms_doc_id"), "file": e.get("file_name"), "date": e.get("document_date"), "page": e.get("page"), "quote": e.get("quote"), "shows": e.get("fact"),
                     "degree_on_record": bool((e.get("values") or {}).get("recorded_degree"))}
                    for i in p.get("evidence_ids") or [] if (e := papers.get(i))]} for p in v.get("parts") or []]}
        rows.append(row)
    return {BLOCK: rows, "status": rubric["block_status"][BLOCK], "bid_date": (judged.get("tender") or {}).get("bid_date"), "warnings": warnings}


# ---------------------------------------------------------------- against the key

def _words(text: Any) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", str(text or "").lower()))


def _share(want: set[str], got: set[str]) -> float:
    return len(want & got) / len(want) if want else 0.0


def key_rows(key: dict[str, Any]) -> list[dict[str, Any]]:
    """The rows of one tender of the key, checked: a key in another form stops the scoring instead of being scored wrongly."""
    rows = key.get(BLOCK, key.get("rows"))
    if not isinstance(rows, list):
        raise ValueError(f"the key has no list '{BLOCK}' or 'rows'")
    out = []
    for n, r in enumerate(rows):
        kind = ALSO_CALLED.get(r.get("kind"), r.get("kind"))
        lack = [k for k in ("id", "file", "page", "quote", "stage") if r.get(k) in (None, "")]
        if kind not in KINDS or lack:
            raise ValueError(f"key row {r.get('id', n)}: " + (f"no {', '.join(lack)}" if lack else f"unknown kind {r.get('kind')!r}"))
        roles = r.get("personnel") or []
        if kind == "role" and not (roles and roles[0].get("role")):
            raise ValueError(f"key row {r['id']}: a named role without personnel[0].role")
        answer = r.get("answer") or {}
        allowed = [answer.get("verdict"), *(answer.get("also_acceptable") or [])]
        if r["stage"] in ("bid", "scoring") and not set(allowed) <= VERDICTS:
            raise ValueError(f"key row {r['id']}: verdict {allowed} is none of the four")
        out.append({**r, "kind": kind, "answer": answer, "allowed": allowed if r["stage"] in ("bid", "scoring") else []})
    if len({r["id"] for r in out}) != len(out):
        raise ValueError("two key rows have the same id")
    return out


def _fit(k: dict[str, Any], r: dict[str, Any]) -> float:
    """How well a row of the app is the demand of a key row; 0 when it is another one. A demand may be printed twice, so another page is a worse fit and no other demand."""
    if r.get("staff_kind") not in KINDS[k["kind"]]:
        return 0.0
    place = 1.0 if (k["file"], k["page"]) == (r.get("file"), r.get("page")) else 0.0
    want, got = _words(k["quote"]), _words(r.get("requirement"))
    text = max(_share(want, got), _share(got, want) if len(got) >= 6 else 0.0)
    if k["kind"] == "role":
        named = _share(_words(k["personnel"][0]["role"]), _words(r.get("title")))
        return 2 + place + text + named if named >= SAME and (place or text >= SAME) else 0.0
    if k["kind"] == "team" and place and r["staff_kind"] == "team":
        return 1 + place + text
    return 1 + place + text if text >= SAME else 0.0


def _papers(row: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """(papers of the proven parts, the parts that say Meets without a paper and page). A degree on the PMS staff record counts without one (DECISIONS 22)."""
    papers, bare = [], []
    for p in row.get("parts") or []:
        if p.get("verdict") in (MEETS, "Partially Meets"):
            papers += p.get("proof") or []
        if p.get("verdict") == MEETS and not any(e.get("document") and e.get("page") or e.get("degree_on_record") for e in p.get("proof") or []):
            bare.append(p.get("part"))
    return papers, bare


def score(key: dict[str, Any], got: dict[str, Any]) -> dict[str, Any]:
    """A row is right when the demand was found, the verdict is one the key accepts, and a Meets cites a document and page for every part that says so."""
    rows = [r for r in (got or {}).get(BLOCK) or [] if (r.get("status") or "active") == "active"]
    keys = key_rows(key)
    fits = sorted(((s, a, b) for a, k in enumerate(keys) for b, r in enumerate(rows) if (s := _fit(k, r))), key=lambda x: (-x[0], x[1], x[2]))
    chosen: dict[int, int] = {}
    for _, a, b in fits:
        if a not in chosen and b not in chosen.values():
            chosen[a] = b
    out = []
    for a, k in enumerate(keys):
        r, answer = rows[chosen[a]] if a in chosen else None, k["answer"]
        # the same demand read twice is shown twice: a wrong Meets counts wherever it stands, unless that row answers another row of the key
        twins = [rows[b] for _, x, b in fits if x == a and b not in chosen.values()]
        meets = [x for x in [*([r] if r else []), *twins] if x.get("verdict") == MEETS]
        line = {"id": k["id"], "kind": k["kind"], "stage": k["stage"], "found": r is not None, "key_verdict": answer.get("verdict"), "also_acceptable": answer.get("also_acceptable") or [],
                "false_meets": bool(meets and k["allowed"] and MEETS not in k["allowed"])}
        if r is None:
            out.append({**line, "right": False, "why": "not found", "verdict": None})
            continue
        papers, bare = _papers(r)
        judged = not k["allowed"] or r.get("verdict") in k["allowed"]
        unproven = r.get("verdict") == MEETS and (bool(bare) or not papers)
        known = {str(i) for p in answer.get("people") or [] for i in p.get("papers") or []} | {str(p.get("document")) for p in answer.get("payroll_papers") or []}
        want, have = (k.get("personnel") or [{}])[0], (r.get("personnel") or [{}])[0]
        numbers = {n: have.get(n) in (want[n], want[n] - 1) for n in ("count", "experience_years") if want.get(n) not in (None, 1)}  # 'more than 100' is 101 in a key
        why = ["found"] + ([] if judged else [f"{r.get('verdict') or 'no verdict'} where the key says {answer.get('verdict')}"]) + (["Meets without a document and page for a part"] if unproven else []) + \
            (["read twice, and one of the rows is a false Meets"] if line["false_meets"] and judged else [])
        out.append({**line, "right": bool(judged and not unproven and not line["false_meets"]), "why": "; ".join(why), "verdict": r.get("verdict"), "verdict_in_app": r.get("verdict_in_app"), "app_row": r.get("id"),
                    "page_right": (k["file"], k["page"]) == (r.get("file"), r.get("page")), "stage_right": r.get("stage") == k["stage"], "numbers_right": numbers,
                    "marks_right": None if answer.get("marks_proven") is None else r.get("proven_marks") == answer["marks_proven"], "proven_marks": r.get("proven_marks"),
                    "proof_missing": bare if r.get("verdict") == MEETS else [], "a_paper_of_the_key_is_cited": bool(known & {str(e.get("document")) for e in papers}) if known and papers else None,
                    "to_rule_on": r.get("verdict") == MEETS, "explanation": r.get("explanation"), "gaps": r.get("gaps"), "parts": r.get("parts")})
    asked = {b for _, _, b in fits}
    extra = [r for b, r in enumerate(rows) if b not in asked and r.get("stage") in ("bid", "scoring")]
    return {"rows": out, "invented": len(extra), "invented_meets": sum(r.get("verdict") == MEETS for r in extra),
            "invented_rows": [{k: r.get(k) for k in ("id", "title", "requirement", "file", "page", "stage", "staff_kind", "verdict", "parts")} for r in extra],
            "counts": {"asked": len(out), "found": sum(r["found"] for r in out), "right": sum(r["right"] for r in out), "false_meets": sum(r["false_meets"] for r in out),
                       "key_meets": sum(r["key_verdict"] == MEETS for r in out), "meets_kept": sum(r["key_verdict"] == MEETS and r["verdict"] == MEETS for r in out)},
            "bid_date": (got or {}).get("bid_date"), "app_warnings": (got or {}).get("warnings") or []}
