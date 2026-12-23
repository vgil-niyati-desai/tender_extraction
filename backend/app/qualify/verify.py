"""Self-check of a finished run, the way an independent reviewer would do it.

For every evidence item a verdict USED:
* re-fetch its page through the GET-only PMS client (fresh cache, so a real re-read) and confirm the file name,
  document type, page and that the quote is on that page;
* confirm the fact stays within its quote (``facts.check_fact``; pattern facts are generated from the quote and
  are counted separately; neutral restatements pass by construction);
For every evidence document: re-run the unfilled-template check on the whole document and confirm the run recorded
the same level; for every Meets: confirm it does not rest only on (or take its years anchor from) such a document.
For every part: confirm the verdict agrees with its own text (no 'not proven / lacks / missing' on a Meets) and
that a Meets rests on no unverified inputs.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from ..kind_gate.gate import app_view
from .facts import check_fact
from .pms_client import ReadOnlyPMS, pages_of
from .policy import MEETS, NEGATIVE
from .quotes import fragments_on_page, verify_quote
from .second_text import overlay
from .template import scan


def verify_run(run_dir: Path, pms: ReadOnlyPMS | None = None) -> dict[str, Any]:
    run_dir = Path(run_dir)
    v = app_view(json.loads((run_dir / "verdicts.json").read_text(encoding="utf-8")))  # the app's own answer is verified
    pms = pms or ReadOnlyPMS(run_dir / "verify_cache")
    counts = {"evidence_used": 0, "quotes_checked": 0, "quote_on_page": 0, "file_type_match": 0,
              "structured_records": 0, "llm_facts": 0, "llm_facts_within_quote": 0, "pattern_facts": 0,
              "composite_quotes": 0, "parts": 0, "parts_consistent": 0, "meets_parts": 0, "template_checked": 0,
              "meets_template_cap_checked": 0, "scope_checks": 0}
    templates: dict[str, dict[str, Any]] = {}
    problems: list[str] = []
    pages_cache: dict[tuple, tuple[dict, dict[int, str]]] = {}
    for c in v["criteria"]:
        for e in c.get("evidence") or []:
            counts["evidence_used"] += 1
            counts["composite_quotes"] += 1 if e.get("composite") else 0
            if e.get("extracted_by") == "pms_record":
                counts["structured_records"] += 1
                continue
            span = (e.get("verification") or {}).get("pages") or [e["page"]]
            key = (e["pms_doc_id"], tuple(span))
            if key not in pages_cache:
                spec = str(span[0]) if len(span) == 1 else f"{min(span)}-{max(span)}"
                data = pms.get("doc", id=e["pms_doc_id"], pages=spec, max_chars=40000)
                pages_cache[key] = (data.get("document") or {}, overlay(e["pms_doc_id"], pages_of(data))[0])
            meta, pages = pages_cache[key]
            counts["quotes_checked"] += 1
            if meta.get("file_name") == e.get("file_name") and meta.get("document_type") == e.get("document_type"):
                counts["file_type_match"] += 1
            else:
                problems.append(f"{e['id']}: file/type {meta.get('file_name')}/{meta.get('document_type')} != "
                                f"{e.get('file_name')}/{e.get('document_type')}")
            page_text = {n: pages.get(n, "") for n in span}
            if (e.get("composite") and fragments_on_page(e["quote"], "\n".join(page_text.values()))) or \
                    verify_quote(e["quote"], page_text, claimed_page=e["page"])["verified"]:
                counts["quote_on_page"] += 1
            else:
                problems.append(f"{e['id']}: quote not found on {e.get('file_name')} p.{e['page']}")
            if e.get("extracted_by") == "llm":
                counts["llm_facts"] += 1
                fact = e.get("fact") or ""
                meta_text = " ".join(str(e.get(k) or "") for k in ("client", "project_title", "document_type"))
                if fact.startswith("Document states:") or check_fact(fact, e["quote"], meta_text)["status"] == "supported":
                    counts["llm_facts_within_quote"] += 1
                else:
                    problems.append(f"{e['id']}: fact goes beyond its quote: {fact[:120]}")
            else:
                counts["pattern_facts"] += 1
        by_id = {e["id"]: e for e in c.get("evidence") or []}
        for e in c.get("evidence") or []:  # the template check, recomputed on the WHOLE document
            if e.get("extracted_by") == "pms_record" or not e.get("pms_doc_id"):
                continue
            if e["pms_doc_id"] not in templates:
                data = pms.get("doc", id=e["pms_doc_id"], max_chars=60000)
                templates[e["pms_doc_id"]] = scan(data.get("document") or {}, overlay(e["pms_doc_id"], pages_of(data))[0])
            counts["template_checked"] += 1
            level = templates[e["pms_doc_id"]]["level"]
            if (e.get("template") or {}).get("level") != level:
                problems.append(f"{e['id']}: template level {(e.get('template') or {}).get('level')} in the run, "
                                f"{level} on re-check ({e.get('file_name')})")
        for p in c.get("parts") or []:
            if p["verdict"] != MEETS:
                continue
            cited = [by_id[i] for i in p.get("evidence_ids") or [] if i in by_id
                     and by_id[i].get("extracted_by") != "pms_record"]
            if cited and all(templates.get(e["pms_doc_id"], {}).get("level") == "template" for e in cited):
                problems.append(f"{c['id']} '{p['part'][:50]}': Meets rests only on template-looking documents")
            anchor = (p.get("duration") or {}).get("evidence_ids") or []
            for i in anchor:
                if i in by_id and templates.get(by_id[i].get("pms_doc_id"), {}).get("level") == "template":
                    problems.append(f"{c['id']} '{p['part'][:50]}': Meets anchored on a template-looking document "
                                    f"({by_id[i].get('file_name')})")
            counts["meets_template_cap_checked"] += 1
        for p in c.get("parts") or []:  # scope checks: both quotes, and the verdict agrees with the result
            sc = p.get("scope_check")
            if not sc:
                continue
            counts["scope_checks"] += 1
            req_text = f"{c.get('requirement') or ''} {c.get('evidence_required') or ''}"
            if sc["required"]["source"] == "requirement" and \
                    re.sub(r"\s+", " ", sc["required"]["quote"]).lower() not in re.sub(r"\s+", " ", req_text).lower():
                problems.append(f"{c['id']} '{p['part'][:40]}': required-scope quote not in the requirement text")
            ev_id = (sc.get("actual") or {}).get("evidence_id")
            if sc.get("actual") and (not ev_id or ev_id not in by_id):
                problems.append(f"{c['id']} '{p['part'][:40]}': certificate scope not cited as verified evidence")
            if sc.get("result") != "covered" and p["verdict"] == MEETS:
                problems.append(f"{c['id']} '{p['part'][:40]}': Meets with scope result {sc.get('result')}")
            for e in sc.get("elements") or []:
                words = e.get("certificate_words")
                if e["status"] in ("covered", "partly") and words and sc.get("actual") and \
                        re.sub(r"\s+", " ", words).lower() not in re.sub(r"\s+", " ", sc["actual"]["text"]).lower() \
                        and not words.startswith("CMMI for"):
                    problems.append(f"{c['id']} '{p['part'][:40]}': scope words '{words[:40]}' not in the certificate scope")
        for p in c.get("parts") or []:
            counts["parts"] += 1
            ok = True
            if p["verdict"] == MEETS:
                counts["meets_parts"] += 1
                text = " ".join([str(p.get("explanation") or "")] + [str(x) for x in p.get("gaps") or []]
                                + [str(x) for x in p.get("notes") or []])
                m = NEGATIVE.search(text)
                if m or p.get("unverified_inputs"):
                    ok = False
                    problems.append(f"{c['id']} '{p['part'][:50]}': Meets but text says '{m.group(0) if m else 'unverified'}'")
            counts["parts_consistent"] += 1 if ok else 0
    pms.close()
    result = {"run": str(run_dir), "counts": counts, "problems": problems, "pms": pms.stats}
    (run_dir / "verify.json").write_text(json.dumps(result, indent=1, ensure_ascii=False), encoding="utf-8")
    return result
