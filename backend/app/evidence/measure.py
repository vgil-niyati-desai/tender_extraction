"""Measure the current matcher (saved runs) and the ledger matcher on the same criteria against a checked key.

  python -m backend.app.evidence.measure --key KEY.json --root BAKEOFF_DIR [--targets TARGETS.json]
         [--ours-tag dev-full] [--ours-repeat-tag dev-repeat] --out RESULTS.json

Key rows: {tender, bench, kind: PQ|TQ, id, expected (PQ) | expected_marks_note (TQ)}. TQ rows are scored on
"lowest slab proven" (Meets) versus not, since marks are not computed here.
Targets (optional, kept outside the code): {"<tender>|<id>": {"documents": ["<words of a relevant project>"],
"conditions": ["<words of a condition that must be listed>"]}}.
"""
from __future__ import annotations

import argparse
import json
import re
from pathlib import Path
from typing import Any

ORDER = {"Does Not Meet": 0, "Unable to Verify": 1, "Partially Meets": 2, "Meets": 3}
SHORT = {"M": "Meets", "PM": "Partially Meets", "UTV": "Unable to Verify", "DNM": "Does Not Meet"}


def tq_expected(note: str) -> list[str]:
    """Acceptable evidence verdicts for a TQ row from the key's marks note: '0' -> nothing proven; '0 proven, N
    possible' -> nothing fully proven; 'N proven, M possible' -> partly proven; 'N likely' -> the lowest slab met."""
    m = re.match(r"\s*(\d+(?:\.\d+)?)\s*(proven|likely)?(?:,\s*(\d+(?:\.\d+)?)\s*possible)?", note or "")
    n = float(m.group(1)) if m else 0.0
    if n > 0 and m.group(2) == "likely":
        return ["Meets"]
    if n > 0 and m.group(3):
        return ["Partially Meets"]
    if n > 0:
        return ["Meets"]
    if m and m.group(3):
        return ["Unable to Verify", "Partially Meets"]
    return ["Unable to Verify"]


def _runs(root: Path, sub: str, tender: str, bench: str, fname: str) -> list[Path]:
    d = root / sub / tender
    out = []
    for r in sorted(d.glob("*/" + fname)) if d.is_dir() else []:
        try:
            v = json.loads(r.read_text(encoding="utf-8"))
        except ValueError:
            continue
        rub = str((v.get("tender") or {}).get("rubric") or "")
        if f"/{bench}/" in rub and v.get("mode", "hybrid") == "hybrid":
            out.append(r)
    return out


def _rows(path: Path) -> dict[str, dict]:
    v = json.loads(path.read_text(encoding="utf-8"))
    return {r["id"]: r for r in (v.get("criteria") or []) + (v.get("items") or []) + (v.get("tq_items") or [])}


def baseline(root: Path, row: dict) -> list[dict]:
    """Verdict rows of the current matcher for this key row, newest first."""
    if row["kind"] == "PQ":
        runs = _runs(root, "qualify", row["tender"], row["bench"], "verdicts.json")
    else:
        runs = _runs(root, "qualify_tq", row["tender"], row["bench"], "tq_verdicts.json")
    got = []
    for r in sorted(runs, key=lambda p: p.parent.name, reverse=True):
        x = _rows(r).get(row["id"])
        if x is not None:
            got.append({**x, "_run": str(r.parent)})
    return got


def tq_base_verdict(x: dict) -> str:
    return SHORT.get(x.get("verdict"), x.get("verdict")) or "Unable to Verify"


def ours(root: Path, row: dict, tag: str) -> dict | None:
    d = root / "evidence" / row["tender"]
    for r in sorted(d.glob(f"{tag}*/verdicts.json"), reverse=True) if d.is_dir() else []:
        x = _rows(r).get(row["id"])
        if x is not None and x.get("verdict") is not None:
            return {**x, "_run": str(r.parent)}
    return None


def score(expected: Any, got: str | None, kind: str) -> dict[str, bool]:
    if got is None:
        return {"missing": True}
    ok = expected if isinstance(expected, list) else [expected]
    return {"agree": got in ok, "false_meets": got == "Meets" and "Meets" not in ok,
            "false_dnm": got == "Does Not Meet" and "Does Not Meet" not in ok,
            "too_low": got != "Does Not Meet" and all(ORDER.get(got, 1) < ORDER.get(e, 1) for e in ok)}


def _titles(x: dict) -> str:
    """Every project / document title the row read or cited (for evidence recall)."""
    blob = []
    for e in (x.get("evidence") or []) + (x.get("considered_not_used") or []):
        blob += [str(e.get("project_title") or ""), str(e.get("file_name") or "")]
    rl = x.get("retrieval_log") or {}
    blob += [str(j.get("title") or "") for j in rl.get("projects_judged") or []]
    tr = ((x.get("trace") or {}).get("retrieval") or {})
    for c in tr.get("candidates") or []:
        blob += [str(c.get("project") or ""), str(c.get("file_name") or "")]
    for u in x.get("units") or []:
        blob.append(str(u.get("project") or ""))
    for u in x.get("close_not_counted") or []:
        blob.append(json.dumps(u, ensure_ascii=False))
    blob.append(json.dumps((x.get("retrieval") or {}), ensure_ascii=False)[:20000])
    return " ".join(blob).lower()


def _cond_text(x: dict) -> str:
    parts = [str(p.get("part") or "") + " " + str(p.get("explanation") or "") for p in x.get("parts") or []]
    for c in x.get("conditions") or []:
        parts.append(c if isinstance(c, str) else str(c.get("tender_words") or "") + " " + str(c.get("status")))
    parts += [str(n) for n in x.get("notes") or []] + [str(n) for n in x.get("to_confirm") or []]
    return " ".join(parts).lower()


def stage_of(row: dict, o: dict | None, sc: dict, tgt: dict) -> str | None:
    """Which stage a remaining error comes from (ledger / retrieval / matching / verdict)."""
    if o is None or sc.get("agree"):
        return None
    ct = _cond_text(o)
    if any(w.lower() not in ct for w in tgt.get("conditions") or []):
        return "condition splitting (a condition was not listed)"
    if tgt.get("documents") and not any(w.lower() in _titles(o) for w in tgt["documents"]):
        return "retrieval (the relevant project was not read)"
    if any(c.get("guard") for c in o.get("conditions") or []):
        return "policy guard"
    return "matching (a condition judged wrongly) or verdict rule"


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--key", required=True)
    ap.add_argument("--root", required=True)
    ap.add_argument("--targets")
    ap.add_argument("--ours-tag", default="dev-full")
    ap.add_argument("--ours-repeat-tag")
    ap.add_argument("--out", required=True)
    a = ap.parse_args(argv)
    root = Path(a.root).expanduser()
    key = json.loads(Path(a.key).expanduser().read_text(encoding="utf-8"))["items"]
    targets = json.loads(Path(a.targets).expanduser().read_text(encoding="utf-8")) if a.targets else {}
    rows, tot = [], {"base": {}, "ours": {}}
    for k in key:
        exp = k.get("expected") if k["kind"] == "PQ" else tq_expected(k.get("expected_marks_note") or "")
        b = baseline(root, k)
        bv = None
        if b:
            bv = b[0].get("verdict") if k["kind"] == "PQ" else tq_base_verdict(b[0])
        bstable = None
        if len(b) >= 2:
            v2 = b[1].get("verdict") if k["kind"] == "PQ" else tq_base_verdict(b[1])
            bstable = v2 == bv
        o = ours(root, k, a.ours_tag)
        ov = o.get("verdict") if o else None
        orep = ours(root, k, a.ours_repeat_tag) if a.ours_repeat_tag else None
        ostable = (orep.get("verdict") == ov) if orep and o else None
        tgt = targets.get(f"{k['tender']}|{k['id']}") or {}
        rec = {}
        for name, x in (("base", b[0] if b else None), ("ours", o)):
            if x is None or not tgt.get("documents"):
                continue
            rec[name] = all(any(w.lower() in _titles(x) for w in alt.split("|")) for alt in tgt["documents"])
        conds = {}
        for name, x in (("base", b[0] if b else None), ("ours", o)):
            if x is None or not tgt.get("conditions"):
                continue
            ct = _cond_text(x)
            conds[name] = {w: (w.lower() in ct) for w in tgt["conditions"]}
        sb, so = score(exp, bv, k["kind"]), score(exp, ov, k["kind"])
        wrong_proven = [c for c in (o or {}).get("conditions") or [] if isinstance(c, dict) and c.get("status") == "proven"
                        and any(w.lower() in str(c.get("tender_words")).lower() for w in tgt.get("not_provable") or [])]
        nc = [c["tender_words"] for c in (o or {}).get("conditions") or [] if c.get("status") == "not_checked"]
        rows.append({"tender": k["tender"], "id": k["id"], "kind": k["kind"], "expected": exp,
                     "base": bv, "base_run": b[0]["_run"] if b else None, "base_stable": bstable,
                     "ours": ov, "ours_run": o["_run"] if o else None, "ours_stable": ostable,
                     "score_base": sb, "score_ours": so, "recall": rec, "conditions_listed": conds,
                     "ours_not_checked": nc, "ours_wrongly_proven": [c["tender_words"] for c in wrong_proven],
                     "stage": stage_of(k, o, so, tgt), "note": k.get("note")})
    for name in ("base", "ours"):
        s = [r[f"score_{name}"] for r in rows if not r[f"score_{name}"].get("missing")]
        st = [r[f"{name}_stable"] for r in rows if r[f"{name}_stable"] is not None]
        rc = [r["recall"][name] for r in rows if name in r["recall"]]
        cl = [v for r in rows if name in r["conditions_listed"] for v in r["conditions_listed"][name].values()]
        tot[name] = {"rows_scored": len(s), "agree": sum(x["agree"] for x in s),
                     "false_meets": sum(x["false_meets"] for x in s), "false_dnm": sum(x["false_dnm"] for x in s),
                     "too_low": sum(x["too_low"] for x in s),
                     "recall": f"{sum(rc)}/{len(rc)}", "target_conditions_listed": f"{sum(cl)}/{len(cl)}",
                     "stable": f"{sum(st)}/{len(st)}"}
    tot["ours"]["not_checked_flags"] = sum(len(r["ours_not_checked"]) for r in rows)
    out = {"totals": tot, "rows": rows}
    Path(a.out).expanduser().write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    print(json.dumps(tot, indent=1))
    for r in rows:
        flag = "" if r["score_ours"].get("agree") else "  <-- " + str(r["stage"])
        print(f"{r['tender'][:22]:<22} {r['id']:<7} exp={'/'.join(r['expected']) if isinstance(r['expected'], list) else r['expected']:<17} base={str(r['base']):<17} "
              f"ours={str(r['ours']):<17}{flag}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
