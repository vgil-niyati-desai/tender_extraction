"""verdicts.json / report.md / metrics.json writers, and the two-run comparison."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..kind_gate.gate import app_view


def _cell(s: Any, n: int = 160) -> str:
    s = " ".join(str(s or "").split()).replace("|", "/")
    return s if len(s) <= n else s[: n - 1] + "…"


def _cite(e: dict[str, Any]) -> str:
    where = f"p.{e['page']}" if e.get("page") else e.get("source") or "record"
    return f"{e.get('file_name') or e.get('source')} ({e.get('document_type') or 'PMS record'}, {where}, PMS doc {e.get('pms_doc_id') or '-'})"


def _ev_line(i: str, e: dict[str, Any]) -> str:
    extra = []
    if e.get("composite"):
        extra.append("composite quote")
    fc = (e.get("fact_check") or {}).get("status")
    if fc and fc != "supported":
        extra.append(f"fact {fc}")
    tpl = e.get("template") or {}
    if tpl.get("level") in ("template", "warning"):
        sig = (tpl.get("signals") or [{}])[0]
        extra.append(("⚠ looks like an unfilled template; signed copy not confirmed" if tpl["level"] == "template"
                      else "template warning") + (f": '{sig.get('quote')}' p.{sig.get('page')}" if sig else ""))
    tag = f"[{e.get('extracted_by')}{', ' + ', '.join(extra) if extra else ''}]"
    return f"  - [{i}] {_cell(e.get('fact'), 220)} — “{_cell(e.get('quote'), 300)}” — {_cite(e)} {tag}"


def _extraction_line(v: dict[str, Any]) -> str:
    e = v.get("extraction") or {}
    if not e:
        return "- Extraction: not recorded (run written before qualify/2)"
    commit = (e.get("matcher_commit") or "")[:10] or "unknown"
    return (f"- Extraction: rubric sha256 `{(e.get('rubric_sha256') or '')[:12]}` · tender id "
            f"{e.get('tender_id') or 'not known'} · matcher {commit}{' (modified)' if e.get('matcher_dirty') else ''}")


def render_report(v: dict[str, Any], m: dict[str, Any]) -> str:
    t = v["tender"]
    out = [f"# Evidence matching: {t.get('title')}", "",
           f"- Authority: {t.get('authority')} · Ref {t.get('reference_no')}",
           f"- Bid date (reference for validity and look-back): {t.get('bid_date')} (from '{t.get('bid_date_source')}')",
           _extraction_line(v),
           f"- Mode: **{v['mode']}**{' (diagnostic: no LLMThing calls)' if v['mode'] == 'rules_only' else ''} · "
           f"generated {v['generated_at']}",
           f"- Run time {m['total_seconds']} s · LLMThing calls {m['llm']['calls']} · PMS network calls "
           f"{m['pms']['network_calls']} (cached/replayed {m['pms']['cache_hits'] + m['pms']['replayed']})",
           "- Summary: " + ", ".join(f"{k}: {n}" for k, n in sorted(v["summary"].items()))
           + (f" · needs review: {', '.join(m.get('needs_review') or [])}" if m.get("needs_review") else ""), "",
           "Policy: Does Not Meet only when verified evidence shows non-compliance; missing evidence is Unable to "
           "Verify. Declarations are Unable to Verify with basis 'declaration'. Dates, amounts and counts that decide "
           "a verdict come from quoted pages; PMS record fields never lift a verdict (staff register excepted). "
           "Evidence lists show only what the verdict used.", "",
           "| ID | Criterion | Verdict | Confidence | Decided by | Evidence used | Explanation |",
           "|---|---|---|---|---|---|---|"]
    for c in v["criteria"]:
        mark = " ⚑" if c.get("needs_review") else ""
        out.append(f"| {c['id']} | {_cell(c.get('title'), 50)} | **{c['verdict']}**{mark} | {c['confidence']} | "
                   f"{c['decided_by']} | {len(_cited(c))} | {_cell(c.get('explanation'), 220)} |")
    if v.get("id_crosscheck"):
        out += ["", "## ID cross-check", ""] + [f"- {f}" for f in v["id_crosscheck"]]
    for c in v["criteria"]:
        out += ["", f"## {c['id']} {c.get('title') or ''} — {c['verdict']}", "",
                f"> {_cell(c.get('requirement'), 1000)}", "",
                f"- Evidence required by the tender: {c.get('evidence_required') or '-'} ({c.get('rfp_page') or ''})",
                f"- Check types: {', '.join(c.get('check_types') or [])} (classified by {c.get('classified_by')}) · "
                f"basis: {c.get('basis')} · decided by: {c['decided_by']} · confidence: {c['confidence']}"]
        if c.get("needs_review"):
            out.append("- ⚑ Needs review: " + "; ".join(_cell(x, 300) for x in c.get("review_reasons") or []))
        out.append("")
        if c.get("not_done"):
            out += ["**The check could not be done (technical, run this row again):** " + "; ".join(f"'{_cell(w, 200)}'" for w in c["not_done"]), ""]
        if c.get("not_checked"):
            out += ["**Not checked:** " + "; ".join(f"'{_cell(w, 200)}'" for w in c["not_checked"]), ""]
        evidence = {e["id"]: e for e in c.get("evidence") or []}
        for p in c.get("parts") or []:
            out.append(f"**{_cell(p['part'], 300)}** — {p['verdict']} ({p.get('decided_by')})  ")
            out.append(f"{_cell(p.get('explanation'), 1200)}")
            for i in p.get("evidence_ids") or []:
                if i in evidence:
                    out.append(_ev_line(i, evidence[i]))
            sc = p.get("scope_check")
            if sc:
                act = sc.get("actual") or {}
                out.append(f"  - scope check [{sc.get('result')}, {sc.get('method')}]: required ({sc['required']['source']}) "
                           f"“{_cell(sc['required']['quote'], 200)}” — certificate {sc.get('certificate')}"
                           + (f" p.{act.get('page')} “{_cell(act.get('text'), 260)}”" if act else " (no scope statement)")
                           + (f" — holder {sc.get('holder')}" if sc.get("holder") else ""))
                for e in sc.get("elements") or []:
                    out.append(f"    - {_cell(e['element'], 80)}: {e['status']} ({e.get('method')})"
                               + (f" — certificate words “{_cell(e.get('certificate_words'), 80)}”" if e.get("certificate_words") else ""))
            for n in (p.get("notes") or []) + (p.get("policy_notes") or []):
                out.append(f"  - note: {_cell(n, 400)}")
            out.append("")
        for label, key in (("Gaps", "gaps"), ("Fixable", "fixable"), ("Actions", "actions"), ("PMS findings", "pms_findings"),
                           ("Flags", "flags")):
            if c.get(key):
                out.append(f"- {label}: " + "; ".join(_cell(x, 300) for x in c[key]))
        for t in c.get("template_checks") or []:
            trig = "; ".join(f"'{x['quote']}' (p.{x['page']}, {x['kind']})" for x in t["signals"][:4])
            out.append(f"- Template check ({t['level']}): {_cell(t['file_name'], 90)} — {t['note']}: {_cell(trig, 300)}")
        considered = c.get("considered_not_used") or []
        rejected = (c.get("trace") or {}).get("rejected_quotes") or []
        if considered or rejected:
            out += ["", f"<details><summary>Considered, not used ({len(considered)}); model quotes dropped as not on "
                        f"the page: {len(rejected)}</summary>", ""]
            for e in considered:
                where = f" p.{e['page']}" if e.get("page") else ""
                fact = f": {_cell(e.get('fact'), 140)}" if e.get("fact") else ""
                out.append(f"- {_cell(e.get('file_name') or e.get('source'), 80)}{where}{fact} — {_cell(e.get('reason'), 200)}")
            out += ["", "</details>"]
    out += ["", "## Metrics", "", "```json", json.dumps(m, indent=1, default=str)[:4000], "```", ""]
    return "\n".join(out)


def write_outputs(out_dir: Path, verdicts: dict[str, Any], metrics: dict[str, Any]) -> None:
    (out_dir / "verdicts.json").write_text(json.dumps(verdicts, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    (out_dir / "metrics.json").write_text(json.dumps(metrics, indent=1, ensure_ascii=False, default=str), encoding="utf-8")
    (out_dir / "report.md").write_text(render_report(verdicts, metrics), encoding="utf-8")


def _cited(c: dict[str, Any]) -> list[dict[str, Any]]:
    ids = {i for p in c.get("parts") or [] for i in p.get("evidence_ids") or []}
    return [e for e in c.get("evidence") or [] if e["id"] in ids]


def compare(run_a: Path, run_b: Path) -> tuple[str, dict[str, Any]]:
    va = app_view(json.loads((run_a / "verdicts.json").read_text(encoding="utf-8")))
    vb = app_view(json.loads((run_b / "verdicts.json").read_text(encoding="utf-8")))
    ma = json.loads((run_a / "metrics.json").read_text(encoding="utf-8"))
    mb = json.loads((run_b / "metrics.json").read_text(encoding="utf-8"))
    by_b = {c["id"]: c for c in vb["criteria"]}
    rows, changed = [], []
    for a in va["criteria"]:
        b = by_b.get(a["id"]) or {}
        ea, eb = _cited(a), _cited(b)
        hybrid_side = ea if va["mode"] == "hybrid" else eb
        llm_only = [e for e in hybrid_side if e.get("extracted_by") == "llm"]
        row = {"id": a["id"], "title": a.get("title"), "verdict_a": a["verdict"], "verdict_b": b.get("verdict"),
               "decided_by_a": a["decided_by"], "decided_by_b": b.get("decided_by"), "evidence_a": len(ea),
               "evidence_b": len(eb), "verified_total_a": len(a.get("evidence") or []),
               "verified_total_b": len(b.get("evidence") or []),
               "llm_only_evidence": [f"{e.get('file_name')} p.{e.get('page')}: {e.get('fact')}" for e in llm_only][:5]}
        rows.append(row)
        if row["verdict_a"] != row["verdict_b"]:
            changed.append(f"{a['id']} {row['verdict_b']} -> {row['verdict_a']}"
                           if va["mode"] == "hybrid" and vb["mode"] != "hybrid"
                           else f"{a['id']} {row['verdict_a']} -> {row['verdict_b']}")
    if va["mode"] == vb["mode"]:
        summary = f"Verdicts differ in {len(changed)} of {len(rows)} criteria between two {va['mode']} runs" + \
            (f" (A -> B: {', '.join(changed)})" if changed else "") + "."
    else:
        hybrid_label = "A" if va["mode"] == "hybrid" else "B"
        summary = (f"LLMThing changed {len(changed)} of {len(rows)} verdicts"
                   + (f" (rules_only -> hybrid: {', '.join(changed)})" if changed else "")
                   + f"; hybrid is run {hybrid_label}.")
    md = [f"# Compare: A = {va['mode']} ({run_a}) vs B = {vb['mode']} ({run_b})", "", f"**{summary}**", "",
          "| | A | B |", "|---|---|---|",
          f"| mode | {va['mode']} | {vb['mode']} |",
          f"| run time (s) | {ma['total_seconds']} | {mb['total_seconds']} |",
          f"| LLMThing calls | {ma['llm']['calls']} | {mb['llm']['calls']} |",
          f"| PMS network calls | {ma['pms']['network_calls']} | {mb['pms']['network_calls']} |",
          f"| PMS cached/replayed | {ma['pms']['cache_hits'] + ma['pms']['replayed']} | "
          f"{mb['pms']['cache_hits'] + mb['pms']['replayed']} |",
          f"| summary | {va['summary']} | {vb['summary']} |", "",
          "Evidence = items cited by the verdict (all verified items read, cited or not, in brackets).", "",
          "| ID | Criterion | Verdict A | Verdict B | Decided by A | Decided by B | Evidence A | Evidence B | Cited evidence only the LLM found |",
          "|---|---|---|---|---|---|---|---|---|"]
    for r in rows:
        md.append(f"| {r['id']} | {_cell(r['title'], 40)} | {r['verdict_a']} | {r['verdict_b']} | {r['decided_by_a']} | "
                  f"{r['decided_by_b']} | {r['evidence_a']} ({r['verified_total_a']}) | {r['evidence_b']} ({r['verified_total_b']}) | "
                  f"{_cell('; '.join(r['llm_only_evidence']), 260) or '-'} |")
    data = {"a": str(run_a), "b": str(run_b), "summary": summary, "rows": rows,
            "time": {"a": ma["total_seconds"], "b": mb["total_seconds"]},
            "llm_calls": {"a": ma["llm"]["calls"], "b": mb["llm"]["calls"]},
            "pms_network_calls": {"a": ma["pms"]["network_calls"], "b": mb["pms"]["network_calls"]}}
    return "\n".join(md) + "\n", data
