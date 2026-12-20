"""Deterministic Appendix-to-ITB / Bid Data Sheet (BDS) / Qualification Annexure joiner.

Indian public-works, road, and consultancy tenders (PMGSY, MoRTH, PWD, CPWD, World Bank SBD,
QCBS) split eligibility rules across two places:
  1. Instructions to Bidders (ITB): states the generic rule ("minimum turnover as specified in
     the Appendix to ITB", "key equipment stated in Appendix to ITB / Annexure-I").
  2. Appendix to ITB / Bid Data Sheet / Qualification Annexures: supplies the actual rupee
     thresholds, percentages, equipment/lab lists, key personnel tables, and state-specific rules.

This module parses those reference sections deterministically in code and joins each entry onto
the matching ITB clause (pre-extract in harvest.py) and PQ row (post-merge in pipeline.py).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from .page_filter import is_template_form_page, is_toc_page

_BDS_START = re.compile(
    r"(?im)^\s*(?:section\s*[-–:\s]*[ivx\d]+\s*[-–:\s]*)?"
    r"(?:appendix\s+to\s+(?:the\s+)?itb|bid\s+data\s+sheet|instructions?\s+to\s+bidders?\s+data\s+sheet|"
    r"data\s+sheet\s*(?:\(itb\))?)\s*$"
)
_BDS_INLINE_START = re.compile(
    r"(?i)\b(?:appendix\s+to\s+(?:the\s+)?itb|bid\s+data\s+sheet)\b"
)
_BDS_STOP = re.compile(
    r"(?im)^\s*(?:section\s*[-–:\s]*(?:3|iii|4|iv|5|v|6|vi|7|vii|8|viii|9|ix)\b|"
    r"qualification\s+information\b|form\s+of\s+bid\b|general\s+conditions\s+of\s+contract\b|"
    r"conditions\s+of\s+contract\b|bill\s+of\s+quantities\b|schedule\s+of\s+(?:prices|rates)\b|"
    r"technical\s+specifications?\b|part\s*[-–:\s]*(?:ii|2)\s*[-–:]\s*(?:conditions|contract))"
)
_ANNEX_QUAL = re.compile(
    r"(?is)(?:annex(?:ure)?\s*[-–:.]?\s*[ivx\dA-Z]+\b.{0,220}"
    r"(?:key\s+plant|equipment|machinery|key\s+person(?:nel|al)|technical\s+person(?:nel|al)|reference\s+c[l1]\.?\s*4)|"
    r"\[\s*reference\s+c[l1](?:ause)?\.?\s*\d+(?:\.\d+)*\s*(?:\([a-z0-9]+\))*\s*of\s+section)"
)
_REF_CL_IN_HEAD = re.compile(
    r"(?i)(?:reference\s+c[l1](?:ause)?\.?|ref\.?\s*(?:itb|c[l1](?:ause)?)\.?)\s*(\d{1,2}(?:\.\d{1,2}){0,3}(?:\s*[A-D])?(?:\s*\([a-z0-9ivx]+\))*)"
)

# Clause references at line start inside Appendix to ITB / BDS:
# e.g. "(4.4 A) (b)", "(4.4. B) (b)(i)", "(3.1)", "ITB 4.4A(a)", "Clause 4.5", "3."
_BDS_REF_PAREN = re.compile(
    r"^[ \t]*\(\s*(\d{1,2}(?:\.\d{1,2}){0,3}\.?(?:\s*[A-D])?)\s*\)"
    r"((?:\s*\(\s*[a-zA-Z0-9ivxIVX]{1,4}\s*\)){0,3})[ \t.:–-]*(.*)$"
)
_BDS_REF_PREFIX = re.compile(
    r"^[ \t]*(?:ITB|BDS|ITC|ITT|Clause|Cl\.?)\s*(\d{1,2}(?:\.\d{1,2}){0,3}(?:\s*[A-D])?"
    r"(?:\s*\(\s*[a-zA-Z0-9ivxIVX]{1,4}\s*\)){0,3})[ \t.:–-]+(.*)$",
    re.I,
)
_BDS_REF_NUM = re.compile(
    r"^[ \t]*(\d{1,2})\.[ \t]*(.*)$"
)

_TOPIC_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("turnover", re.compile(r"(?i)\b(?:annual\s+)?(?:financial\s+)?turn\s*-?\s*over\b")),
    ("similar_work", re.compile(r"(?i)\b(?:similar\s+(?:nature|work|road|civil|building|project)|same\s+nature\s+(?:civil\s+)?work|one-third\s+of\s+the\s+estimated)\b")),
    ("equipment", re.compile(r"(?i)\b(?:key\s+(?:plant|equipment)|field\s+testing\s+lab|vibratory\s+roller|concrete\s+mix(?:er|ture)|needle\s+vibrator|shuttering\s+plate|hmp\b|sieve\s+set)\b")),
    ("personnel", re.compile(r"(?i)\b(?:technical\s+person(?:nel|al)|key\s+person(?:nel|al)|degree\s+holder\s+in\s+civil|diploma\s+holder|project\s+manager|site\s+engineer)\b")),
    ("bid_capacity", re.compile(r"(?i)\b(?:bid\s+capacity|available\s+bid\s+capacity|\bM\s*=\s*\d)\b")),
    ("liquid_assets", re.compile(r"(?i)\b(?:liquid\s+assets?|line\s*\(?s?\)?\s*of\s+credit|credit\s+facilit|solvency)\b")),
    ("bid_security", re.compile(r"(?i)\b(?:bid\s+security|earnest\s+money|\bemd\b)\b")),
    ("eligible_bidders", re.compile(r"(?i)\b(?:eligible\s+bidders?|class\s+of\s+contractor|other\s+state\s+bidders?)\b")),
    ("affidavit_near_relations", re.compile(r"(?i)\b(?:near\s+relations?|retired\s+gazetted\s+officer)\b")),
    ("bid_validity", re.compile(r"(?i)\b(?:bid\s+validity|validity\s+date|validity\s+of\s+bid)\b")),
]

_CAT_TO_TOPICS = {
    "turnover": {"turnover"},
    "experience_similar_works": {"similar_work"},
    "technical_capacity": {"similar_work"},
    "equipment": {"equipment"},
    "personnel": {"personnel"},
    "bid_capacity": {"bid_capacity"},
    "profitability": {"liquid_assets"},
    "net_worth": {"liquid_assets"},
    "bid_security": {"bid_security"},
    "registration_class": {"eligible_bidders"},
    "legal_entity": {"eligible_bidders"},
}


@dataclass
class BdsEntry:
    raw_ref: str
    norm_ref: str
    base_ref: str
    file: str
    pages: list[int]
    text: str
    topics: set[str] = field(default_factory=set)
    is_numeric_item: bool = False  # True when numbered sequentially (1., 2., 3.) rather than ITB clause ref


def norm_clause_ref(ref: str) -> str:
    """Normalise '(4.4. B) (b)( ii)' / 'ITB 4.4B(b)(ii)' -> '4.4b(b)(ii)'."""
    s = str(ref or "").strip().lower()
    s = re.sub(r"^(?:itb|bds|itc|itt|gcc|scc|nit|clause|cl|section|pq|tq|sl|appendix|appx)[\s._:-]*", "", s)
    # Remove spaces inside parens and between digits and A-D letters
    s = re.sub(r"\s+", "", s)
    # Strip outer wrapper parens around leading clause stem: (4.4a)(b) -> 4.4a(b), (4.4.b)(b)(i) -> 4.4b(b)(i)
    m = re.match(r"^\((\d+(?:\.\d+)*)\.?([a-d]?)\)(.*)$", s)
    if m:
        s = f"{m.group(1)}{m.group(2)}{m.group(3)}"
    s = re.sub(r"\.([a-d])(?=[(\s]|$)", r"\1", s)
    s = s.strip(".:- ")
    return s


def _base_ref(nref: str) -> str:
    m = re.match(r"^(\d+(?:\.\d+)*)", nref)
    return m.group(1) if m else ""


def detect_topics(text: str) -> set[str]:
    return {name for name, pat in _TOPIC_PATTERNS if pat.search(text or "")}


def _find_bds_page_ranges(pages: list[dict]) -> tuple[list[list[dict]], list[list[dict]]]:
    """Return (bds_sections, qual_annex_sections) as lists of contiguous page dicts."""
    bds_sections: list[list[dict]] = []
    annex_sections: list[list[dict]] = []
    by_file: dict[str, list[dict]] = {}
    for p in pages:
        if p.get("doc_role") == "notice":
            continue
        by_file.setdefault(p["file"], []).append(p)

    for fname, fpages in by_file.items():
        fpages.sort(key=lambda x: x["page"])
        i = 0
        while i < len(fpages):
            txt = fpages[i].get("text") or ""
            if is_toc_page(txt) or is_template_form_page(txt):
                i += 1
                continue
            non_empty = [ln.strip() for ln in txt.splitlines() if ln.strip()]
            head = "\n".join(non_empty[:10])
            # Check Appendix to ITB / Bid Data Sheet start (standalone heading line near top of page)
            if _BDS_START.search(head):
                sec = [fpages[i]]
                j = i + 1
                while j < len(fpages) and len(sec) < 10:
                    ntxt = fpages[j].get("text") or ""
                    nhead = "\n".join([ln.strip() for ln in ntxt.splitlines() if ln.strip()][:8])
                    if is_toc_page(ntxt) or is_template_form_page(ntxt) or _BDS_STOP.search(nhead):
                        break
                    # Stop if a distinct Annexure starts (it will be handled as an annexure)
                    if re.search(r"(?im)^\s*annex(?:ure)?\s*[-–:.]?\s*[ivx\d]+", nhead):
                        break
                    sec.append(fpages[j])
                    j += 1
                bds_sections.append(sec)
                i = j
                continue

            # Check Qualification Annexure (Equipment / Key Personnel)
            if _ANNEX_QUAL.search(head[:500]):
                sec = [fpages[i]]
                j = i + 1
                while j < len(fpages) and len(sec) < 3:
                    ntxt = fpages[j].get("text") or ""
                    nhead = "\n".join([ln.strip() for ln in ntxt.splitlines() if ln.strip()][:6])
                    if is_toc_page(ntxt) or is_template_form_page(ntxt) or _BDS_STOP.search(nhead):
                        break
                    if re.search(r"(?im)^\s*(?:annex(?:ure)?|section|appendix|form)\s*[-–:.]?\s*[ivx\dA-Z]+", nhead):
                        break
                    # Continuation only if it looks like table rows of equipment/personnel
                    if re.search(r"(?i)\b(?:equipment|vibrator|roller|engineer|diploma|degree|s\.?\s*no|sl\.?\s*no|quantity|minimum)\b", ntxt[:600]):
                        sec.append(fpages[j])
                        j += 1
                    else:
                        break
                annex_sections.append(sec)
                i = j
                continue
            i += 1
    return bds_sections, annex_sections


def extract_bds_entries(pages: list[dict]) -> list[BdsEntry]:
    """Extract clause-keyed & topic-keyed entries from Appendix to ITB / BDS / Qualification Annexures."""
    bds_secs, annex_secs = _find_bds_page_ranges(pages)
    entries: list[BdsEntry] = []

    for sec in bds_secs:
        fname = sec[0]["file"]
        # Determine whether this BDS uses parenthesized/ITB refs or sequential numbers (1., 2., 3.)
        full = "\n".join(p.get("text") or "" for p in sec)
        paren_hits = len(re.findall(r"(?m)^[ \t]*\(\s*\d{1,2}\.\d", full))
        prefix_hits = len(re.findall(r"(?im)^[ \t]*(?:ITB|BDS|ITC|Clause|Cl\.?)\s*\d{1,2}\.\d", full))
        use_seq = (paren_hits + prefix_hits) < 2

        cur: BdsEntry | None = None
        for p in sec:
            pno = p["page"]
            for line in (p.get("text") or "").splitlines():
                m_par = _BDS_REF_PAREN.match(line)
                m_pre = None if m_par else _BDS_REF_PREFIX.match(line)
                m_num = _BDS_REF_NUM.match(line) if (use_seq and not m_par and not m_pre) else None

                if m_par:
                    raw_ref = f"({m_par.group(1)}){m_par.group(2)}".strip()
                    nref = norm_clause_ref(raw_ref)
                    if cur:
                        entries.append(cur)
                    cur = BdsEntry(raw_ref, nref, _base_ref(nref), fname, [pno], line.strip(), is_numeric_item=False)
                    continue
                if m_pre:
                    raw_ref = m_pre.group(1).strip()
                    nref = norm_clause_ref(raw_ref)
                    if cur:
                        entries.append(cur)
                    cur = BdsEntry(raw_ref, nref, _base_ref(nref), fname, [pno], line.strip(), is_numeric_item=False)
                    continue
                if m_num:
                    raw_ref = f"Appendix {m_num.group(1)}"
                    if cur:
                        entries.append(cur)
                    cur = BdsEntry(raw_ref, f"appx{m_num.group(1)}", "", fname, [pno], line.strip(), is_numeric_item=True)
                    continue
                if cur is not None:
                    if pno not in cur.pages:
                        cur.pages.append(pno)
                    if len(cur.text) < 3500:
                        cur.text += "\n" + line
        if cur:
            entries.append(cur)

    for sec in annex_secs:
        fname = sec[0]["file"]
        pgs = [p["page"] for p in sec]
        text = "\n".join((p.get("text") or "").strip() for p in sec)[:3500]
        mref = _REF_CL_IN_HEAD.search(text[:500])
        raw_ref = mref.group(1).strip() if mref else f"Annexure (p.{pgs[0]})"
        nref = norm_clause_ref(raw_ref) if mref else ""
        entries.append(BdsEntry(raw_ref, nref, _base_ref(nref), fname, pgs, text, is_numeric_item=not bool(mref)))

    # Compute topics & drop trivial entries
    cleaned: list[BdsEntry] = []
    for e in entries:
        e.text = e.text.strip()
        if len(e.text) < 12:
            continue
        e.topics = detect_topics(e.text)
        # Skip administrative-only entries with no qualification/eligibility content
        if e.is_numeric_item and not e.topics:
            continue
        cleaned.append(e)
    return cleaned


def _match_entries_for_ref_and_text(
    ref_str: str,
    text: str,
    category: str,
    entries: list[BdsEntry],
) -> list[BdsEntry]:
    """Find BDS/Appendix/Annexure entries that belong to a given clause/row."""
    if not entries:
        return []
    nref = norm_clause_ref(ref_str)
    matched: list[BdsEntry] = []

    # 1. Exact clause-ref match (e.g. '4.4a(b)' == '4.4a(b)', '4.3(e)' == '4.3(e)', '3.1' == '3.1')
    if nref and not nref.startswith("appx"):
        for e in entries:
            if not e.is_numeric_item and e.norm_ref and (
                e.norm_ref == nref
                or (len(e.norm_ref) >= 3 and len(nref) >= 3 and (e.norm_ref.startswith(nref) or nref.startswith(e.norm_ref))
                    and _base_ref(e.norm_ref) == _base_ref(nref)
                    and (not e.topics or not detect_topics(text) or bool(e.topics & detect_topics(text))))
            ):
                matched.append(e)
        if matched:
            return matched

    # 2. Topic match when text explicitly points to Appendix/Data Sheet/Annexure OR row is a core numeric category
    mentions_bds = bool(re.search(r"(?i)\b(?:appendix\s+to\s+itb|bid\s+data\s+sheet|data\s+sheet|annex(?:ure)?\s*[-–]?\s*[ivx\d]+)\b", text or ""))
    row_topics = detect_topics(text) | _CAT_TO_TOPICS.get((category or "").lower(), set())
    if not row_topics:
        return []
    for t in row_topics:
        cands = [e for e in entries if t in e.topics]
        if len(cands) == 1 and (mentions_bds or cands[0].is_numeric_item or t in ("equipment", "personnel", "similar_work", "turnover", "liquid_assets")):
            if cands[0] not in matched:
                matched.append(cands[0])
    return matched


def enrich_clauses(clauses: list[Any], entries: list[BdsEntry]) -> int:
    """Attach verbatim Appendix/BDS entries onto matching candidate clauses before harvest extraction."""
    if not entries:
        return 0
    bds_pages = {(e.file, pg) for e in entries for pg in e.pages}
    attached = 0
    for c in clauses:
        # Don't enrich a clause that is already inside the BDS itself
        if all((c.file, pg) in bds_pages for pg in c.pages):
            continue
        hits = _match_entries_for_ref_and_text(c.id, f"{c.heading} {c.text}", "", entries)
        if not hits:
            continue
        additions = []
        low_c = c.text.lower()
        for e in hits[:2]:
            snippet = e.text[:2500]
            if snippet[:80].lower() in low_c:
                continue
            pg_lbl = f"p.{e.pages[0]}" if len(e.pages) == 1 else f"p.{e.pages[0]}-{e.pages[-1]}"
            additions.append(f"[Appendix to ITB / Data Sheet {e.raw_ref} ({pg_lbl}) — copy numbers/details into requirement/structured fields, keep source_quote verbatim from the MAIN clause above]:\n{snippet}")
        if additions:
            c.text = (c.text.rstrip() + "\n\n" + "\n\n".join(additions))[:6500]
            attached += 1
    return attached


def enrich_rubric_rows(rubric: dict, pages: list[dict]) -> int:
    """Post-merge deterministic enrichment: attach Appendix/BDS/Annexure details & NIT EMD onto PQ rows."""
    entries = extract_bds_entries(pages)
    pq = rubric.get("pq_criteria") or []
    enriched = 0
    emd_meta = str((rubric.get("tender_meta") or {}).get("emd_amount") or "").strip()

    for row in pq:
        if not isinstance(row, dict):
            continue
        if str(row.get("stage") or "bid").lower() not in ("", "bid"):
            continue
        cat = row.get("category")
        cat_s = str(cat[0] if isinstance(cat, list) and cat else cat or "").lower()
        blob = " ".join(str(row.get(k) or "") for k in ("title", "requirement", "evidence_required", "source_quote", "clause_text"))
        hits = _match_entries_for_ref_and_text(str(row.get("rfp_sl_no") or ""), blob, cat_s, entries)
        added_any = False
        existing_parts = row.get("parts") or []
        existing_blob = (blob + " " + " ".join(str(pt.get("requirement") or "") for pt in existing_parts if isinstance(pt, dict))).lower()
        for e in hits[:2]:
            # Only attach if entry brings genuinely new information (not already in row)
            if e.text[:60].lower() in existing_blob:
                continue
            pg_lbl = f"p.{e.pages[0]}" if len(e.pages) == 1 else f"p.{e.pages[0]}-{e.pages[-1]}"
            row.setdefault("parts", []).append({
                "title": f"Appendix / Data Sheet ({e.raw_ref})",
                "rfp_sl_no": e.raw_ref,
                "rfp_page": pg_lbl,
                "requirement": e.text[:2500],
            })
            added_any = True

        # If a bid_security row says 'As per NIT' / lacks the actual EMD amount, attach tender_meta.emd_amount
        if cat_s == "bid_security" and emd_meta and emd_meta.lower() not in existing_blob:
            if not re.search(r"(?:rs\.?|inr|₹)\s*[\d,]+", existing_blob, re.I):
                row.setdefault("parts", []).append({
                    "title": "EMD Amount (from NIT / Tender Details)",
                    "requirement": f"EMD / Bid Security amount: {emd_meta}",
                })
                added_any = True

        if added_any:
            enriched += 1
    return enriched
