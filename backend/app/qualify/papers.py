"""Every company paper a row names (in its condition or its accepted-proof text) against what PMS holds: found or not
found, one line each. A report beside the verdict: it cites the papers the deciding check did not open and names the
ones that are not on file. It never changes a verdict (checks.missing_proof_parts caps a Meets where a named kind is
absent)."""
from __future__ import annotations

import re
from typing import Any

from .context import Ctx, EvidenceBag, part
from .patterns import itr_facts, statement_year
from .pms_client import PMSError
from .policy import MEETS, PARTIAL, UTV

# (kind, words that name it in a tender, PMS document types, words that open the paper itself, nearest other kind)
KINDS: list[tuple[str, str, tuple[str, ...], str, str | None]] = [
    ("certificate of incorporation", r"certificate\s+of\s+(?:\w+\s*/\s*)?incorporation|incorporation\s+certificate",
     ("Incorporation Certificate",), r"incorporat|companies\s+act", None),
    ("Memorandum of Association", r"memorand[au]m?\s+(?:of|and)\s+(?:association|articles)|\bMoA\b|\bMOA\b",
     ("Memorandum of Association",), r"memorandum|objects?\b", None),
    ("Articles of Association", r"articles\s+of\s+association|\bAoA\b|\bAOA\b", ("Articles of Association",),
     r"articles|association", None),
    ("audited financial statements", r"audited\s+(?:annual\s+)?(?:financial\s+(?:statements?|reports?)|balance\s+sheets?|accounts?|"
     r"annual\s+reports?|profit)|balance\s+sheets?|annual\s+reports?|P\s*&\s*L\s+(?:accounts?|statements?)|profit\s*(?:and|&)\s*"
     r"loss\s+(?:accounts?|statements?)", ("Financial Statement",), r"balance\s+sheet|profit\s+and\s+loss", None),
    ("CA / auditor's certificate", r"\bCA\s+certificate|chartered\s+accountant|statutory\s+auditor'?s?|certificate[^.;]{0,30}"
     r"\bCA\b", ("CA Certificate",), r"certif|turnover|net\s*worth", None),
    ("income-tax returns", r"income\s*-?\s*tax\s+(?:returns?|filing)|\bITRs?\b|\bIT\s+returns?\b", ("Income Tax Return",),
     r"assessment\s*year|income\s*tax", None),
    ("GST registration certificate", r"\bGST(?:IN)?\b(?!\s*returns?)", ("GST Registration Certificate",),
     r"registration|GSTIN", None),
    ("GST returns", r"\bGST\s+returns?|\bGSTR", ("GST Return",), r"GSTR|return", None),
    ("PAN card", r"\bPAN\b", ("PAN Card",), r"permanent\s+account|\b[A-Z]{5}\d{4}[A-Z]\b", None),
    ("Udyam registration certificate", r"\budyam\b|\bMSM?E\s+(?:registration\s+)?certificate|\bNSIC\b",
     ("Udyam Registration Certificate", "NSIC"), r"udyam", None),
    ("EPF return (ECR)", r"\bE?PF\b[^.;]{0,20}(?:\bECR\b|returns?|statements?|challan)|\bECR\b|electronic\s+challan",
     ("PF Return (ECR)", "PF Challan"), r"return\s+statement|provident", None),
    ("EPF registration", r"\bE?PF\s+registration|provident\s+fund\s+(?:registration|code)", ("PF Registration",),
     r"provident|code", None),
    ("ESI registration", r"\bESIC?\s+registration|employees'?\s+state\s+insurance", ("ESIC Registration",), r"insurance|ESI", None),
    ("trade licence", r"trade\s+licen[cs]e", ("Trade Licence", "Trade License"), r"licen[cs]e", "shop and establishment registration"),
    ("shop and establishment registration", r"shops?\s*(?:and|&)\s*establishments?|\bgumasta\b",
     ("Shop and Establishment Registration",), r"shops?|establishment", "trade licence"),
    ("copyright / IPR registration", r"copyright|\bIPR\b|intellectual\s+property", ("Copyright Registration",),
     r"copyright", None),
    ("trade mark registration", r"trade\s*mark", ("Trade Mark Registration",), r"trade\s*mark", None),
    ("board resolution", r"board\s+resolution|resolution\s+(?:of|by|from)\s+(?:the\s+)?board", ("Board Resolution",),
     r"resol(?:ved|ution)", "power of attorney"),
    ("power of attorney", r"power\s+of\s+attorney|\bPOA\b", ("Power of Attorney",), r"attorney", "board resolution"),
    ("bank solvency certificate", r"solvency\s+(?:certificate|letter)", ("Solvency Certificate",), r"solvency", None),
    ("OEM authorisation", r"manufacturer'?s?\s+authori[sz]ation|\bMAF\b|OEM\s+authori[sz]ation|authori[sz]ation\s+letter\s+from\s+"
     r"(?:the\s+)?OEM", ("OEM Authorisation", "Manufacturer Authorization"), r"authori[sz]", None),
]
# papers whose kind says nothing about their subject: a CA certificate of turnover is not one of liquid assets, the
# copyright of one product is not that of another. Such a paper is reported only when the row's own check used it
SUBJECT_BOUND = {"CA / auditor's certificate", "copyright / IPR registration", "trade mark registration", "OEM authorisation"}
BY_YEAR = {"audited financial statements", "income-tax returns"}
# sentences that say which papers to attach; the condition's other sentences name facts, not papers
_PROOF_SENTENCE = re.compile(r"\b(?:cop(?:y|ies)|submit\w*|furnish\w*|enclos\w*|attach\w*|produce\w*|upload\w*|proof|evidence|"
                             r"supporting|supported\s+by|certificates?\s+of)\b", re.I)
_OR = re.compile(r"\bor\b|/|\be\.?g\.?\b|\blike\b|\bsuch\s+as\b|\bany\s+(?:one|of)\b|\bif\s+any\b|\bif\s+applicable\b", re.I)


def named_papers(crit: dict[str, Any]) -> list[dict[str, Any]]:
    """[{kind, optional}] in the order named. ``optional``: the clause offers it beside another paper ('A or B',
    'such as', 'if any'), so its absence is no gap while another paper of the clause is on file."""
    req, ev = crit.get("requirement") or "", crit.get("evidence_required") or ""
    clauses = [c for c in re.split(r"(?<=[.;])\s+|\n", req) if _PROOF_SENTENCE.search(c)]
    clauses += [c for c in re.split(r"(?<=[.;])\s+|\n", ev) if c.strip()]
    out: dict[str, dict[str, Any]] = {}
    for i, c in enumerate(clauses):
        kinds = [k for k in KINDS if re.search(k[1], c, re.I if k[0] not in ("PAN card",) else 0)]
        for k in kinds:
            optional = bool(_OR.search(c)) and len(kinds) > 1 or bool(re.search(r"\bif\s+(?:any|applicable)\b", c, re.I))
            got = out.setdefault(k[0], {"kind": k[0], "optional": optional, "with": set()})
            got["optional"] = got["optional"] and optional
            got["with"] |= {x[0] for x in kinds} - {k[0]} if optional else set()
    return list(out.values())


def paper_report(ctx: Ctx, crit: dict[str, Any], parts: list[dict[str, Any]], bag: EvidenceBag) -> tuple[list[dict], dict | None]:
    """(report lines, a part to show or None). A paper the deciding parts already cite is 'found, used'; one on file
    they did not open is quoted here; one not on file is named with the nearest paper held."""
    named = named_papers(crit)
    if not named:
        return [], None
    company = ctx.company_docs()
    cited = {e.get("pms_doc_id") for e in bag.items if any(e["id"] in p.get("evidence_ids", []) for p in parts)}
    by_name = {k[0]: k for k in KINDS}
    window = {fy for p in parts for fy in re.findall(r"20\d{2}-\d{2}", f"{p.get('part')}")}

    def held(kind: str) -> list[dict[str, Any]]:
        return [d for d in company if str(d.get("document_type") or "") in by_name[kind][2]]

    lines, ids = [], []
    for item in named:
        kind = item["kind"]
        docs = held(kind)
        line: dict[str, Any] = {"kind": kind, "status": "found" if docs else "not on file", "files": [], "used": False}
        if docs:
            used = [d for d in docs if d["id"] in cited]
            line["used"] = bool(used)
            if not used and kind in SUBJECT_BOUND:
                line["status"] = "papers of this kind are on file; none was matched to this row's subject"
            elif not used:
                pick = []
                for d in docs:
                    try:
                        meta, pages = ctx.doc(d["id"])
                    except PMSError:
                        continue
                    year = next((y["fy"] for t in pages.values() for y in (itr_facts(t) if kind == "income-tax returns" else
                                                                           [statement_year(t)]) if y), None)
                    if kind in BY_YEAR and window and year not in window:
                        continue
                    pick.append((d, meta, pages, year))
                for d, meta, pages, year in pick[:3] if kind in BY_YEAR else pick[:1]:
                    used.append(d)
                    quote = next(((n, ln.strip()) for n, t in sorted(pages.items()) for ln in t.splitlines()
                                  if re.search(by_name[kind][3], ln, re.I) and len(ln.strip()) >= 8), None)
                    fact = f"{kind}{f' FY {year}' if year else ''} on file"
                    ev = bag.add_quote(meta, pages, quote[1][:200], page=quote[0], extracted_by="pattern", fact=fact,
                                       supports="Papers the row names") if quote else None
                    ids.append(ev or bag.add_record("company", str(d.get("file_name")), fact=fact, supports="Papers the row names",
                                                    meta={**d, "_id": d["id"]}))
                if not used and kind in BY_YEAR:
                    line["status"] = "on file for other years only"
            line["files"] = [str(d.get("file_name")) for d in used][:4]
        elif item["optional"] and any(held(o) for o in item["with"]):
            line["status"] = "not on file, another accepted paper is"
        elif by_name[kind][4] and held(by_name[kind][4]):
            near = held(by_name[kind][4])[0]
            line["nearest"] = f"{near.get('document_type')} ({near.get('file_name')})"
        lines.append(line)
    absent = [x for x in lines if x["status"] in ("not on file", "on file for other years only")]
    opened = [x for x in lines if x["status"] == "found" and not x["used"]]
    told = " ".join(f"{p.get('part')} {p.get('explanation')}" for p in parts).lower()
    said = re.sub(r"\boem\s*/\s*vendor\b", "oem", told).replace("license", "licence")  # a check that already names it missing
    absent = [x for x in absent if x["kind"].split(" / ")[0].lower() not in said or x.get("nearest")]
    if not absent and not opened:
        return lines, None
    say = [f"{x['kind']}: {', '.join(x['files'])}" for x in opened]
    text = ("on file: " + "; ".join(say) if say else "") + ("; " if say and absent else "") + \
        "; ".join(f"{x['kind']}: {x['status']}" + (f" (nearest paper held: {x['nearest']}, which is not the paper named)"
                                                 if x.get("nearest") else "") for x in absent)
    p = part("Papers the row names", "other", (PARTIAL if ids else UTV) if absent else MEETS, text, ids,
             fixable=[x["kind"] for x in absent])
    p["formality"] = p["report"] = True  # it never lowers or lifts the verdict of the row's own checks (policy.finalize)
    return lines, p
