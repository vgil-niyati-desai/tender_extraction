"""Deterministic filters for non-authoritative tender pages and boilerplate template clauses.

Public Indian tenders pack three things that pollute eligibility extraction and page citations:
1. Table of Contents / Index pages (e.g. p.2-3 listing '2.3 Conflict of Interest ... 18').
2. Fill-in proformas & sample legal instrument templates (Qualification Information forms to be
   filled in by the bidder, Bank Guarantee / Surety Bond / Power of Attorney / Joint Bidding
   Agreement templates, Covering Letter / Technical Bid Submission Sheet, and Appendix Forms
   that explicitly say '(Refer Clause X.Y)').
3. Continuation clauses of first-person sample letters/instruments ('We, the Surety Insurer...',
   'I/We hereby irrevocably...', questionnaire items 'Has the Applicant...').

Real rule-defining sections (NIT, ITB, Bid Data Sheet, Appendix to ITB, Evaluation/Qualification
Criteria, and standalone mandatory affidavits/declarations without '(Refer Clause ...)') are
always kept.
"""
from __future__ import annotations

import re

_TOC_HEADING = re.compile(
    r"(?im)^\s*(?:table\s+of\s+contents|contents|index|sr\.?\s*no\.?\s+contents\s+page)\b"
)
_DOTTED_PAGE = re.compile(r"(?:\.{4,}|_{4,}|\s{3,})\s*\d{1,3}\s*$")
_SHORT_NUM_LINE = re.compile(r"^\s*(?:[A-Z0-9][A-Z0-9.\-()]{0,12}\s+)?.{4,85}\s+\d{1,3}\s*$")
_PROSE_OBLIG = re.compile(r"(?i)\b(shall|must|minimum|turnover|bid\s+capacity|similar\s+work)\b")

_SAFE_RULE_HEADING = re.compile(
    r"(?i)\b(appendix\s+to\s+itb|bid\s+data\s+sheet|data\s+sheet|notice\s+inviting|"
    r"instructions?\s+to\s+bidders?|eligibility\s+criteria|qualification\s+criteria|"
    r"pre-?qualification\s+criteria|evaluation\s+criteria|section\s+[ivx\d]+\s*[-:.]?\s*"
    r"(?:eligibility|qualification|evaluation|instructions))\b"
)

_FILL_IN_FORM = re.compile(
    r"(?i)(?:the\s+information\s+to\s+be\s+filled\s+in\s+by\s+the\s+bidder|"
    r"qualification\s+information\s*\n.{0,180}(?:to\s+be\s+filled|clause\s+4|post\s+qualification)|"
    r"works\s+for\s+which\s+bids\s+(?:have\s+been\s+)?already\s+submitted|"
    r"to\s+be\s+filled\s+(?:in\s+)?by\s+the\s+(?:bidder|applicant|tenderer))"
)

_SAMPLE_INSTRUMENT_HEAD = re.compile(
    r"(?i)\b(?:format\s+for\s+(?:bank\s+guarantee|surety\s+bond|power\s+of\s+attorney|"
    r"joint\s+bidding\s+agreement|curriculum\s+vitae|cv|letter\s+comprising|bid\s+security|"
    r"performance\s+security)|"
    r"(?:form|proforma|specimen)\s+(?:of|for)\s+(?:bank\s+guarantee|surety\s+bond|"
    r"power\s+of\s+attorney|bid\s+security|performance\s+security|bid\b|agreement\b)|"
    r"bank\s+guarantee\s+for\s+(?:bid\s+security|earnest\s+money|performance\s+security)|"
    r"insurance\s+surety\s+bond\s+for\s+bid\s+security|"
    r"letter\s+comprising\s+the\s+(?:technical|financial)\s+bid|"
    r"technical\s+bid\s+submission\s+sheet|"
    r"curriculum\s+vitae\s*\(cv\)\s*for\s+proposed|sample\s+format\s+for\b)\b"
)

_REFER_CLAUSE_FORM = re.compile(
    r"(?i)\b(?:form|format|annex(?:ure)?)\s*[-–:.]?\s*[A-Z0-9]{1,5}\b.{0,220}?\(\s*refer\s+clause\b",
    re.S,
)

_TEMPLATE_BODY = re.compile(
    r"(?i)\b(?:we,\s+the\s+(?:surety\s+insurer|bank|guarantor),?\s+(?:do\s+hereby|further\s+agree)|"
    r"know\s+all\s+men\s+by\s+these\s+presents|"
    r"this\s+joint\s+bidding\s+agreement\s+is\s+entered\s+into|"
    r"in\s+witness\s+whereof\s+the\s+(?:bank|surety|parties)|"
    r"i/we\s+hereby\s+irrevocably\s+waive|"
    r"to\s+whom\s+it\s+may\s+concern\s*\n\s*letter\s+no)\b"
)

_TEMPLATE_CLAUSE = re.compile(
    r"(?i)(?:^\s*(?:\d+(?:\.\d+)*[.)]?\s*)?(?:i/we\s+(?:hereby|agree\s+to\s+keep|confirm\s+that|"
    r"undertake\s+that|declare\s+that)|"
    r"we,\s+the\s+(?:surety\s+insurer|bank|guarantor)\b|"
    r"our\s+firm,\s+including\s+any\s+subcontractors|"
    r"we\s+declare\s+that\s+we\s+have\s+complied\s+with\s+and\s+shall\s+continue)|"
    r"\b(?:we,\s+the\s+surety\s+insurer|we,\s+the\s+bank,\s+do\s+hereby|"
    r"know\s+all\s+men\s+by\s+these\s+presents|"
    r"has\s+the\s+applicant\s+or\s+any\s+of\s+the\s+members|"
    r"information\s+on\s+bid\s+capacity\s*\(works\s+for\s+which\s+bids)|"
    r"works\s+for\s+which\s+bids\s+(?:have\s+been|already)\s+submitted)\b"
)

_EMPLOYER_AWARD_CLAUSE = re.compile(
    r"(?i)\b(?:the\s+employer\s+will\s+award\s+the\s+contract\s+to\s+the\s+bidder|"
    r"during\s+the\s+detailed\s+evaluation\s+of\s+[\"']?technical\s+bids[\"']?,\s*the\s+employer\s+will\s+determine)\b"
)


def is_toc_page(text: str) -> bool:
    """True when a page is a Table of Contents / Index listing section titles and page numbers."""
    if not text:
        return False
    lines = [ln.strip() for ln in text.splitlines() if ln.strip()]
    if len(lines) < 4:
        return False
    dotted = sum(1 for ln in lines if _DOTTED_PAGE.search(ln))
    if dotted >= 7:
        return True
    has_head = bool(_TOC_HEADING.search("\n".join(lines[:10])))
    if not has_head:
        # Also catch multi-column OCR'd TOCs ("Sr. | No. | Contents | Page No.")
        head_blob = " ".join(lines[:10]).lower()
        has_head = ("contents" in head_blob and "page no" in head_blob) or "table of contents" in head_blob
    if has_head:
        prose = sum(1 for ln in lines if len(ln) > 105 and _PROSE_OBLIG.search(ln))
        if prose >= 4:
            return False
        num_lines = sum(1 for ln in lines if _SHORT_NUM_LINE.match(ln) or re.fullmatch(r"\d{1,3}", ln))
        if dotted >= 3 or num_lines >= 6:
            return True
    return False


def is_template_form_page(text: str) -> bool:
    """True when a page is a fill-in proforma or sample legal instrument template (not rule-defining text)."""
    if not text:
        return False
    head = text[:700]
    if _TEMPLATE_BODY.search(text):
        return True
    if _FILL_IN_FORM.search(head):
        return True
    if _SAFE_RULE_HEADING.search(head[:450]):
        return False
    if _SAMPLE_INSTRUMENT_HEAD.search(head):
        return True
    if _REFER_CLAUSE_FORM.search(head):
        return True
    return False


def is_template_clause(text: str) -> bool:
    """True when an extracted clause is first-person sample letter/bond boilerplate or a fill-in questionnaire."""
    if not text:
        return False
    return bool(_TEMPLATE_CLAUSE.search(text.strip()[:500]))


def is_employer_procedure_clause(text: str) -> bool:
    """True when a clause only restates the Employer's evaluation/award procedure referencing earlier ITB clauses."""
    if not text:
        return False
    return bool(_EMPLOYER_AWARD_CLAUSE.search(text.strip()[:500]))


_MULTIPAGE_FORM_START = re.compile(
    r"(?i)(?:the\s+information\s+to\s+be\s+filled\s+in\s+by\s+the\s+bidder|"
    r"format\s+for\s+(?:bank\s+guarantee|surety\s+bond|power\s+of\s+attorney|joint\s+bidding\s+agreement)|"
    r"insurance\s+surety\s+bond\s+for\s+bid\s+security|"
    r"bank\s+guarantee\s+for\s+(?:bid\s+security|earnest\s+money|performance\s+security)|"
    r"letter\s+comprising\s+the\s+(?:technical|financial)\s+bid|"
    r"technical\s+bid\s+submission\s+sheet|"
    r"this\s+joint\s+bidding\s+agreement\s+is\s+entered\s+into)"
)
_MAJOR_SECTION_RESUME = re.compile(
    r"(?im)^\s*(?:section\s*[-–:\s]*(?:[ivx]+|\d+)\b|part\s*[-–:\s]*(?:[ivx]+|\d+)\b|"
    r"appendix\s+to\s+(?:the\s+)?itb\b|bid\s+data\s+sheet\b|general\s+conditions\s+of\s+contract\b|"
    r"special\s+conditions\s+of\s+contract\b|contract\s+data\b|technical\s+specifications?\b|"
    r"schedule\s+of\s+(?:requirements|prices|rates)\b|bill\s+of\s+quantities\b|"
    r"eligibility\s+criteria\b|qualification\s+criteria\b|evaluation\s+criteria\b|"
    r"notice\s+inviting\b|annex(?:ure)?\s*[-–:.]?\s*(?:[ivx]+|\d+)\b)"
)


def non_rule_page_keys(pages: list[dict]) -> tuple[set[tuple[str, int]], set[tuple[str, int]]]:
    """Return (toc_keys, form_keys) across pages, propagating multi-page fill-in form/template sections."""
    toc_keys: set[tuple[str, int]] = set()
    form_keys: set[tuple[str, int]] = set()
    by_file: dict[str, list[dict]] = {}
    for p in pages:
        by_file.setdefault(p.get("file", ""), []).append(p)
    for fname, fpages in by_file.items():
        fpages.sort(key=lambda x: x.get("page", 0))
        in_form = 0  # remaining max continuation pages inside a multi-page form/template
        for p in fpages:
            pno = p.get("page", 0)
            txt = p.get("text") or ""
            key = (fname, pno)
            if is_toc_page(txt):
                toc_keys.add(key)
                in_form = 0
                continue
            head = "\n".join([ln.strip() for ln in txt.splitlines() if ln.strip()][:8])
            if in_form > 0:
                if _MAJOR_SECTION_RESUME.search(head) or _SAFE_RULE_HEADING.search(head[:400]):
                    in_form = 0
                else:
                    form_keys.add(key)
                    in_form -= 1
                    continue
            if is_template_form_page(txt):
                form_keys.add(key)
                if _MULTIPAGE_FORM_START.search(txt[:900]):
                    in_form = 5  # Qualification Information / Surety Bond / JBA span up to 5 continuation pages
    return toc_keys, form_keys
