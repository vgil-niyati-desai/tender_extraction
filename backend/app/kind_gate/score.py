"""How good is the app per KIND of condition? Finished runs against expected answers with their accepted proof (DECISIONS 13).

    python -m backend.app.kind_gate.score --answers ANSWERS.json [--answers ...] --run TENDER=RUN_DIR [--run ...] [--runs RUNS.json] --out DIR

Reads files only: no model, no PMS. Always scores the app's OWN answer (``app_verdict``), never what the gate made of it. The format of the
answers is in ANSWERS_FORMAT.md, a made-up example in example_answers.json. RUNS.json: {"tender": ["run dir", ...]}. A row that was run
several times is right only when every run is right.

A kind has PASSED, separately for eligibility and technical rows, when all of this holds:
  on rows nobody tuned on (unseen or live): at least 10 rows, verdict AND proof right in at least 90 % of them, no false Meets and no
  false Does Not Meet; and on the live round, tuned rows included: no false Meets, no false Does Not Meet, at least 90 % right.
Rows we tuned on never help a kind to pass.
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from pathlib import Path
from typing import Any

from .gate import HINTS, answer_of_marks, app_view, hint_group, tq_answer
from .kinds import KINDS, NEVER, SIDES, UNKNOWN, pq_kinds, tq_kinds

FORMAT = "kind_answers/1"
MIN_ROWS, MIN_SHARE = 10, 90  # DECISIONS 13: fixed before the measurement
VERDICTS = ("Meets", "Partially Meets", "Does Not Meet", "Unable to Verify")
STRONG = ("Meets", "Does Not Meet")
SOURCES = ("unseen", "live", "tuned")
NOT_JUDGED = "not judged"


class AnswerError(ValueError):
    """The expected answers cannot be used as they are; nothing is guessed."""


def load_answers(paths: list[Path]) -> dict[tuple[str, str, str], dict[str, Any]]:
    """{(side, tender, row): expected answer}. A row that one file calls tuned on is tuned on, whatever another file says."""
    out: dict[tuple[str, str, str], dict[str, Any]] = {}
    for path in paths:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
        if data.get("format") != FORMAT:
            raise AnswerError(f"{path}: format is {data.get('format')!r}, expected {FORMAT!r}")
        for n, raw in enumerate(data.get("rows") or [], 1):
            r = {**{k: data[k] for k in ("source", "tuned_on") if k in data}, **raw}
            at = f"{Path(path).name} row {n} ({r.get('tender')} {r.get('row')})"
            side = r.get("side", "eligibility")
            if side not in SIDES or not r.get("tender") or not r.get("row"):
                raise AnswerError(f"{at}: needs tender, row and side ({' or '.join(SIDES)})")
            if r.get("source") not in SOURCES:
                raise AnswerError(f"{at}: source must be one of {', '.join(SOURCES)}")
            if not r.get("accepted") or any(v not in VERDICTS for v in r["accepted"]):
                raise AnswerError(f"{at}: accepted must list verdicts out of {', '.join(VERDICTS)}")
            if r.get("proof") is not None and not (isinstance(r["proof"], list) and all(isinstance(x, list) and x for x in r["proof"])):
                raise AnswerError(f"{at}: proof is a list of alternatives, each a list of file names that belong together")
            if r.get("kind") is not None and r["kind"] not in KINDS:
                raise AnswerError(f"{at}: kind must be one of {', '.join(KINDS)}")
            r["same_papers"] = data.get("same_papers") or []
            r["tuned_on"] = bool(r.get("tuned_on")) or r["source"] == "tuned"
            key = (side, str(r["tender"]), str(r["row"]))
            if (old := out.get(key)) is not None:
                if set(old["accepted"]) != set(r["accepted"]):
                    raise AnswerError(f"{at}: two files expect different answers for this row")
                r = {**old, "tuned_on": old["tuned_on"] or r["tuned_on"], "source": "live" if "live" in (old["source"], r["source"]) else old["source"]}
            out[key] = r
    return out


def load_run(run: Path) -> dict[tuple[str, str], dict[str, Any]]:
    """{(side, row id): the row as the app itself decided it} of one run folder."""
    out = {}
    for name, side, rows in (("verdicts.json", "eligibility", "criteria"), ("tq_verdicts.json", "technical", "items")):
        file = Path(run) / name
        if file.is_file():
            for r in app_view(json.loads(file.read_text(encoding="utf-8"))).get(rows) or []:
                out[side, str(r["id"])] = r
    if not out:
        raise AnswerError(f"{run}: no verdicts.json or tq_verdicts.json with rows")
    return out


def _name(file: Any) -> str:
    return re.sub(r"[^a-z0-9]+", " ", re.sub(r"\.(?:pdf|docx?|xlsx?|jpe?g|png|tiff?)$", "", str(file or "").strip().lower())).strip()


def cited(row: dict[str, Any]) -> set[str]:
    """File names and PMS ids of the papers the row's answer rests on."""
    ids = {i for p in (row.get("parts") or []) + (row.get("units") or []) for i in (p.get("evidence_ids") or []) + (p.get("noncompliance_evidence_ids") or [])}
    ev = [e for e in row.get("evidence") or [] if not ids or e.get("id") in ids]
    return {_name(e.get("file_name")) for e in ev} | {str(e["pms_doc_id"]).lower() for e in ev if e.get("pms_doc_id")}


def proof_right(want: dict[str, Any], row: dict[str, Any]) -> tuple[bool, str]:
    """(right, why not). A hand-read decision (``proof_read``) wins. An answer that says nothing about proof is not right by silence."""
    read = want.get("proof_read")
    if isinstance(read, dict) and isinstance(read.get("right"), bool):
        return read["right"], "" if read["right"] else f"read by hand: {read.get('why') or 'wrong proof'}"
    has = cited(row)

    def known(f: str) -> bool:  # PMS holds many papers under several names: the answer file says which are one paper
        copies = {f, *(x for group in want.get("same_papers") or [] if _name(f) in map(_name, group) for x in group)}
        return any(_name(x) in has or str(x).lower() in has for x in copies)

    if wrong := [f for f in want.get("not_proof") or [] if known(f)]:
        return False, f"rests on {', '.join(wrong)}"
    if want.get("proof") is None:
        return False, "the expected answer names no proof"
    if not want["proof"] or any(all(known(f) for f in alt) for alt in want["proof"]):
        return True, ""
    return False, "accepted papers not cited: " + " or ".join(" + ".join(a) for a in want["proof"])


def refused(want: dict[str, Any], row: dict[str, Any]) -> bool:
    """Are the row's papers settled as no proof: read by the independent reader, or named by the key as no proof?"""
    return isinstance((want.get("proof_read") or {}).get("right"), bool) or proof_right({**want, "proof": []}, row)[0] is False


def score_row(side: str, want: dict[str, Any], runs: list[dict[str, Any] | None]) -> dict[str, Any]:
    """One expected row against all its runs."""
    kinds, got, wrong, why, fewer, hints, pending = set(), [], [], [], False, [], False
    ok = proof = bool(runs)
    for row in runs or [None]:
        if row is None:
            got.append(NOT_JUDGED)
            ok = proof = False
            why.append("the run has no such row")
            continue
        kinds |= set((pq_kinds if side == "eligibility" else tq_kinds)(row)) or {UNKNOWN}
        verdict = str((tq_answer(row) if side == "technical" else None if row.get("error") else row.get("verdict")) or NOT_JUDGED)
        got.append(verdict)
        hints += [hint_group(row)[0]] if side == "eligibility" else []
        good = verdict in want["accepted"]
        if not good and verdict in STRONG:
            wrong.append(verdict)
        if side == "technical":
            may = answer_of_marks(row)
            if may and verdict not in may:  # the row shows one thing and its marks another: no reader can rely on it
                good = False
                why.append(f"says {verdict}, but its proven marks ({float(row.get('proven_marks') or 0):g} of {float(row.get('max_marks') or 0):g}) mean {' or '.join(may)}")
            most, has = want.get("proven_marks"), float(row.get("proven_marks") or 0)
            if most is not None and has > float(most) + 1e-6:
                good = False
                wrong.append("Meets")
                why.append(f"{has:g} marks proven, at most {float(most):g} are")
            elif good and most is not None and may and has < float(most) - 1e-6:
                fewer = True
                why.append(f"only {has:g} of {float(most):g} marks proven")
        right, reason = proof_right(want, row)
        if verdict == "Meets" and good and not right:  # DECISIONS 13a: the claim must stand on what it shows, also where Meets is the true answer
            good = False
            why.append(f"Meets on papers that do not prove it: {reason}")
            if refused(want, row):
                wrong.append("Meets")
            else:  # neither the key nor the reader has settled these papers yet: it blocks until the reader rules
                pending = True
        ok, proof = ok and good, proof and good and right
        why += [reason] if good and reason else []
    if want.get("kind"):  # the reviewer's kind counts too: a solvency row the app took for a declaration is a solvency row that went wrong
        kinds |= {want["kind"]}
    return {"side": side, "tender": want["tender"], "row": want["row"], "title": want.get("title"), "source": want["source"], "tuned_on": want["tuned_on"],
            "kinds": [k for k in KINDS if k in (kinds or {UNKNOWN})], "accepted": want["accepted"], "got": got, "verdict_right": ok, "proof_right": proof,
            "false_meets": "Meets" in wrong or pending, "pending_reader": pending and "Meets" not in wrong, "false_dnm": "Does Not Meet" in wrong, "fewer_marks": fewer, "hints": hints,
            "why": list(dict.fromkeys(why))}


def _count(rows: list[dict[str, Any]]) -> dict[str, int]:
    return {"rows": len(rows), "verdict_right": sum(r["verdict_right"] for r in rows), "both_right": sum(r["proof_right"] for r in rows),
            "false_meets": sum(r["false_meets"] for r in rows), "pending": sum(bool(r.get("pending_reader")) for r in rows), "false_dnm": sum(r["false_dnm"] for r in rows),
            "too_careful": sum(bool(r.get("fewer_marks")) for r in rows)}


def _enough(c: dict[str, int]) -> bool:
    return c["both_right"] * 100 >= MIN_SHARE * c["rows"]  # whole numbers: 90 % is 90 %, nothing is rounded up


def decide(kind: str, rows: list[dict[str, Any]]) -> dict[str, Any]:
    """The marks of DECISIONS 13 for one kind on one side."""
    fresh, live = [r for r in rows if not r["tuned_on"]], [r for r in rows if r["source"] == "live"]
    c, lv, why = _count(fresh), _count(live), []
    if kind in NEVER:
        why.append("no check covers this kind")
    if c["rows"] < MIN_ROWS:
        why.append(f"only {c['rows']} of {MIN_ROWS} rows nobody tuned on")
    for name, n in (("rows nobody tuned on", c), ("the live round", lv)):
        if n["rows"] and not _enough(n):
            why.append(f"{name}: verdict and proof right in {n['both_right']} of {n['rows']}, below {MIN_SHARE} %")
        why += [f"{name}: {k} false {word}" for k, word in ((n["false_meets"] - n["pending"], "Meets"), (n["pending"], "Meets, pending reader"), (n["false_dnm"], "Does Not Meet")) if k]
    return {"passed": not why, "why_not": why, "counting": c, "live": lv, "tuned": _count([r for r in rows if r["tuned_on"]]), "all": _count(rows),
            "sources": dict(Counter(("live" if r["source"] == "live" else "unseen" if r["source"] == "unseen" else "") + (" tuned on" if r["tuned_on"] else "")
                                    for r in rows))}


def score(answers: dict[tuple[str, str, str], dict[str, Any]], runs: dict[str, list[Path]]) -> dict[str, Any]:
    loaded = {t: [load_run(Path(p)) for p in ps] for t, ps in runs.items()}
    rows = []
    for (side, tender, row), want in sorted(answers.items()):
        rows.append(score_row(side, want, [r.get((side, row)) for r in loaded.get(tender, [])]))
    kinds = {side: {k: decide(k, [r for r in rows if r["side"] == side and k in r["kinds"]]) for k in KINDS} for side in SIDES}
    return {"rule": f"DECISIONS 13: at least {MIN_ROWS} rows, {MIN_SHARE} %, no false Meets, no false Does Not Meet", "kinds": kinds, "rows": rows,
            "no_answer": sorted({f"{t} {side} {i}" for t, ps in loaded.items() for r in ps for side, i in r if (side, t, i) not in answers})}


def _md(s: Any, n: int = 110) -> str:
    return " ".join(str(s or "").split()).replace("|", "/")[:n]


def _share(c: dict[str, int]) -> str:
    return f"{c['too_careful']} of {c['rows']} ({round(100 * c['too_careful'] / c['rows'])} %)" if c["rows"] else "no rows"


ANSWERS = ("Meets", "Partially Meets", "Unable to Verify", "Does Not Meet")


def answers_table(rows: list[dict[str, Any]], kinds: list[str]) -> list[str]:
    """Per kind: how often each answer of the app was right, and right with its proof. The app's own verdict, behind the gate."""
    out = []
    for title, some in (("Rows nobody tuned on", [r for r in rows if not r["tuned_on"]]), ("Live round", [r for r in rows if r["source"] == "live"])):
        out += [f"### How often each answer was right: {title.lower()}", "", "Read: right of given (of those, with right proof).", "",
                "| Kind | " + " | ".join(ANSWERS) + " | Not judged |", "|" + "---|" * 6]
        for k in kinds:
            mine = [r for r in some if k in r["kinds"]]
            cells = []
            for a in ANSWERS:
                said = [r for r in mine if a in r["got"]]
                cells.append(f"{sum(r['verdict_right'] for r in said)} of {len(said)} ({sum(r['proof_right'] for r in said)})" if said else "never given")
            out.append(f"| {KINDS[k]} | {' | '.join(cells)} | {sum(NOT_JUDGED in r['got'] for r in mine)} |")
        out.append("")
    return out


def hints_table(rows: list[dict[str, Any]]) -> list[str]:
    """What each hint is worth: how many of its rows are really met by the answer sheet, whatever the app's verdict."""
    out = ["### What each hint is worth", "", "Really met: the answer sheet accepts only Meets. Left open: it accepts Meets and another answer.", "",
           "| Hint beside 'A person decides' | Rows nobody tuned on | Really met | Left open | Live round | Really met | Left open |", "|" + "---|" * 7]
    for group, name in HINTS.items():
        cells = []
        for some in ([r for r in rows if not r["tuned_on"]], [r for r in rows if r["source"] == "live"]):
            mine = [r for r in some if group in r.get("hints", [])]
            cells += [len(mine), sum(r["accepted"] == ["Meets"] for r in mine), sum("Meets" in r["accepted"] and len(set(r["accepted"])) > 1 for r in mine)]
        out.append(f"| {name[0].upper()}{name[1:]} | {' | '.join(map(str, cells))} |")
    return [*out, ""]


def false_answers(rows: list[dict[str, Any]]) -> list[str]:
    """Every false Meets and false Does Not Meet by name."""
    bad = [r for r in rows if r["false_meets"] or r["false_dnm"]]
    name = lambda r: "FALSE MEETS, PENDING READER" if r.get("pending_reader") else "FALSE MEETS" if r["false_meets"] else "FALSE DOES NOT MEET"  # noqa: E731
    return [f"- {name(r)}: {_md(r['tender'], 60)} {r['row']} ({', '.join(KINDS[k] for k in r['kinds'])}; {r['source']}), expected {' or '.join(r['accepted'])}"
            + ("; the cited papers do not prove it" if r["false_meets"] and "Meets" in r["accepted"] and not r.get("pending_reader") else "") for r in bad] or ["None."]


def report(res: dict[str, Any]) -> str:
    out = ["# How right the app's own answers are, per kind of condition", "", res["rule"] + ". Only rows nobody tuned on count for passing; a false Meets or a false Does Not "
           "Meet in the live round blocks a kind also on a tuned row. A row counts in every kind it has.", "",
           "A Meets whose cited papers do not prove it counts as a false Meets (DECISIONS 13a); one that waits for the independent reader blocks until they rule.", "",
           "This table opens nothing. The gate stays closed for every kind until Vansh opens it by hand.", ""]
    for side in SIDES:
        used = {k: v for k, v in res["kinds"][side].items() if v["all"]["rows"] or k not in NEVER}
        out += [f"## {side.capitalize()} rows", "", "| Kind | Result | Rows that count | Verdict right | Verdict and proof right | False Meets | False Does Not Meet | "
                "Live round: right of rows | Tuned rows, only listed: right of rows | " + ("Too careful: right word, fewer marks than the key | " if side == "technical" else "") + "What is short |",
                "|" + "---|" * (11 if side == "technical" else 10)]
        for k, v in used.items():
            c = v["counting"]
            out.append(f"| {KINDS[k]} | {'reaches the marks' if v['passed'] else 'below the marks'} | {c['rows']} | {c['verdict_right']} | {c['both_right']} | {c['false_meets']} | "
                       f"{c['false_dnm']} | {v['live']['both_right']} of {v['live']['rows']} | {v['tuned']['both_right']} of {v['tuned']['rows']} | "
                       + (f"{_share(c)}; live round {_share(v['live'])} | " if side == "technical" else "") + f"{'; '.join(v['why_not'])} |")
        few = [f"{KINDS[k]} ({v['counting']['rows']})" for k, v in used.items() if k not in NEVER and v["counting"]["rows"] < MIN_ROWS]
        out += ["", f"Fewer than {MIN_ROWS} rows that count: {', '.join(few) or 'none'}.", ""]
        if side == "technical" and (n := sum(r.get("fewer_marks", False) for r in res["rows"] if r["side"] == side)):
            out += [f"{n} rows prove fewer marks than the key: too careful, listed but not counted as wrong.", ""]
        out += [*answers_table([r for r in res["rows"] if r["side"] == side], list(used)), *(hints_table([r for r in res["rows"] if r["side"] == side]) if side == "eligibility" else []), "### False Meets and false Does Not Meet by name", "",
                *false_answers([r for r in res["rows"] if r["side"] == side]), ""]
    out += ["## Every row", "", "| Tender | Row | Kinds | Source | Expected | App said | Verdict | Proof | Remark |", "|" + "---|" * 9]
    for r in res["rows"]:
        bad = " FALSE MEETS" * r["false_meets"] + ", PENDING READER" * bool(r.get("pending_reader")) + " FALSE DOES NOT MEET" * r["false_dnm"]
        out.append(f"| {_md(r['tender'], 40)} | {r['row']}{' (technical)' if r['side'] == 'technical' else ''} | {', '.join(r['kinds'])} | {r['source']}"
                   f"{', tuned on' if r['tuned_on'] and r['source'] != 'tuned' else ''} | {' or '.join(r['accepted'])} | {', '.join(r['got'])} | "
                   f"{'right' if r['verdict_right'] else '**wrong**'}{bad} | {'right' if r['proof_right'] else 'no'} | {_md('; '.join(r['why']), 200)} |")
    if res["no_answer"]:
        out += ["", f"Rows of the runs without an expected answer, not scored: {len(res['no_answer'])}."]
    return "\n".join(out) + "\n"


def proposed_settings(res: dict[str, Any]) -> dict[str, Any]:
    """What settings.json would say. Written beside the report; the real file is changed by hand, on Vansh's word."""
    return {"_note": "Proposal from the measurement, not in force.", "kinds": {
        k: {"name": name, **{side: "passed" if res["kinds"][side][k]["passed"] else "not passed" for side in SIDES}} for k, name in KINDS.items() if k not in NEVER}}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="kind_gate.score", description="Verdict and proof per kind of condition. Reads files only.")
    ap.add_argument("--answers", action="append", required=True)
    ap.add_argument("--run", action="append", default=[], metavar="TENDER=RUN_DIR")
    ap.add_argument("--runs", help='JSON file {"tender": ["run dir", ...]}')
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    runs: dict[str, list[Path]] = {}
    try:
        for t, ps in (json.loads(Path(a.runs).read_text(encoding="utf-8")) if a.runs else {}).items():
            runs.setdefault(t, []).extend(Path(p) for p in ps)
        for x in a.run:
            t, _, p = x.partition("=")
            runs.setdefault(t, []).append(Path(p))
        res = score(load_answers([Path(p) for p in a.answers]), runs)
    except (AnswerError, OSError, ValueError) as error:
        print(f"not scored: {error}", file=sys.stderr)
        return 2
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "kinds.json").write_text(json.dumps(res, indent=1, ensure_ascii=False), encoding="utf-8")
    (out / "KINDS.md").write_text(report(res), encoding="utf-8")
    (out / "settings.proposed.json").write_text(json.dumps(proposed_settings(res), indent=1, ensure_ascii=False), encoding="utf-8")
    print("passed:", {s: [k for k, v in res["kinds"][s].items() if v["passed"]] for s in SIDES}, "| written:", out / "KINDS.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
