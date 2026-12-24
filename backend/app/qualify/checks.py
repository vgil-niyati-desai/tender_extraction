"""Criterion classification and the deterministic checks (entity, years, turnover, certificates, tax, presence,
personnel, declarations). Experience checks live in ``experience.py``."""
from __future__ import annotations

import math
import re
from datetime import date, timedelta
from typing import Any

from . import amounts, choices, operating_revenue, own_paper, periods, places, position, yearly
from . import patterns as P
from .balance import balance_sheet, sheet_gap
from .dates import months_before
from .enclosed import bidders_own_paper
from .context import EXCLUDED_TYPES, PROOF_RANK, Ctx, EvidenceBag, not_checked, part
from .pms_client import PMSError
from .policy import DNM, MEETS, PARTIAL, UTV
from . import scope as S
from . import services as SV
from .rules import same_standard, certificate_gap, certificate_verdict, gstin_pan_consistent, id_variants, years_in_business

CHECK_TYPES = ("legal_entity", "years_in_business", "turnover", "net_worth", "profit", "solvency", "financial_documents",
               "certification", "liquid_assets", "product_ownership", "oem_authorisation", "letter_if_applicable", "authorisation_document",
               "own_or_oem",
               "tax_registration", "local_presence", "personnel", "similar_experience", "compliance_experience",
               "declaration", "other")

# types the LLM classifier may choose; liquid assets, product ownership, OEM letters and authorisation documents are
# routed by their own wording only (classify), so a row that merely mentions a signatory or an OEM is never sent there
LLM_TYPES = tuple(t for t in CHECK_TYPES if t not in ("liquid_assets", "product_ownership", "oem_authorisation", "letter_if_applicable",
                                                     "authorisation_document", "own_or_oem"))

CATEGORY_MAP = {
    "local_presence": "local_presence", "legal_entity": "legal_entity", "registration": "legal_entity",
    "turnover": "turnover", "financial": "turnover", "financial_capacity": "turnover",
    "net_worth": "net_worth", "financial_strength": "turnover",
    "certification": "certification", "quality_certification": "certification",
    "tax_registration": "tax_registration", "registration_class": "tax_registration",
    "statutory_registration": "tax_registration",
    "personnel": "personnel", "manpower": "personnel", "manpower_strength": "personnel",
    "experience_similar_works": "similar_experience", "experience": "similar_experience",
    "similar_works": "similar_experience", "past_experience": "similar_experience",
    "years_in_business": "years_in_business",
}
# submission formalities: the bidder declares, signs, fills or pays them; PMS evidence cannot decide them
FORMALITY_CATEGORIES = {
    "blacklisting_debarment", "conflict_of_interest", "declaration", "undertaking", "integrity_pact", "bid_validity",
    "jv_consortium", "consortium", "land_border_restriction", "bid_security", "emd", "tender_fee", "bid_form",
    "acceptance_of_terms", "submission",
}
_DECLARATION = re.compile(r"blacklist|debar|undertaking|declaration|affidavit|conflict of interest|"
                          r"(?:bids?|offer)\s+shall\s+remain\s+valid|validity of (?:the )?bids?|remain valid for", re.I)
# a criterion that IS a self-declaration ('I/We ... hereby confirm that ...') or a form to fill
_SELF_DECLARATION = re.compile(r"\b(?:I\s*/\s*We|We|I)\b[^.]{0,160}?\bhereby\s+(?:confirm|declare|undertake|certify|"
                               r"state)|\bhereby\s+(?:confirm|declare|undertake)\b", re.I)
_FORM = re.compile(r"separate\s+sheets?\s+(?:to|shall|should)\s+be\s+(?:provided|submitted|furnished)|"
                   r"\bin\s+the\s+(?:prescribed\s+|given\s+|following\s+)?format\b|"
                   r"\bas\s+per\s+(?:the\s+)?(?:prescribed\s+|given\s+)?format\b|\bproforma\b", re.I)
_THRESHOLD = re.compile(r"\b(?:at\s+least|minimum|not\s+less\s+than|atleast|more\s+than|exceeding)\b|"
                        r"\d+\s*(?:years?|crores?|cr\b|lakhs?|lacs?|%)", re.I)
_EXPERIENCE = re.compile(r"\bexperience\b", re.I)
_FIN_DOCS = re.compile(r"audited|balance\s+sheet|profit\s*(?:&|and)\s*loss|income\s*tax\s*returns?|\bITRs?\b", re.I)
_NET_WORTH = re.compile(r"net[\s-]*worth", re.I)
SOLVENCY_RX = re.compile(r"\bsolvency\b", re.I)
# solvency asked as a thing to show (a bank's solvency certificate, an amount), not the word in another condition
# ('no legal case that may affect the solvency / existence of the firm')
SOLVENCY_ASKED = re.compile(r"solvency\s+(?:certificate|letter|statement)|solvency\s+(?:of|for|amounting\s+to|worth|"
                            r"not\s+less\s+than)\s+(?:(?:at\s+least|minimum|a\s+minimum\s+of|not\s+less\s+than)\s+)?"
                            r"(?:₹|Rs\.?|INR|\d)|solvency[^.;]{0,40}?(?:₹|Rs\.?|INR)\s*[\d,.]+|"
                            r"bank(?:er)?'?s?\s+solvency|solvency\s+(?:from|issued\s+by)\s+(?:a\s+|any\s+|the\s+)?"
                            r"(?:\w+\s+){0,2}bank|^\s*(?:bank\s+)?solvency\s*(?:certificate)?\s*\.", re.I)
# the row's accepted proof is a self-declaration / undertaking ...
_DECL_PROOF = re.compile(r"(?:self[\s-]*)?(?:declar\w*|undertaking|affidavit)(?:\s+(?:certificate|letter|form|format|"
                         r"on\s+(?:the\s+)?(?:company'?s?\s+|bidder'?s?\s+)?letter\s*head))?|self[\s-]*certifi\w*",
                         re.I)
# ... unless it also names real documentary proof
_REAL_PROOF = re.compile(r"certificate|cop(?:y|ies)|audited|annual\s+reports?|balance\s+sheets?|work\s+orders?|"
                         r"purchase\s+orders?|\bP\.?O\.?s?\b|completion|contracts?|agreements?|invoices?|"
                         r"\bITRs?\b|returns?|registration|licen[cs]e|statements?|letters?\s+of|client|"
                         r"supporting\s+documents?|documentary|proof|evidence|\bCA\b|chartered|reports?|"
                         r"\bMAF\b|authori[sz]ation|empanelment|accreditation|\blist\s+of|enclos\w*|attach\w*|\bPAN\b|"
                         r"\bGST\b", re.I)
# real documents named in the requirement's own text (a list of papers to submit besides the declaration)
_REQ_DOCS = re.compile(r"certificates?\b|cop(?:y|ies)\b|\bPAN\s+card|work\s+orders?|purchase\s+orders?|audited|"
                       r"balance\s+sheets?|annual\s+reports?|\blist\s+of|documentary\s+evidence|supporting\s+documents?",
                       re.I)


def declaration_proof(crit: dict[str, Any]) -> bool:
    """The row's own accepted-proof field (evidence_required) is a self-declaration / undertaking and names no real
    document: the tender accepts the bidder's word, so the row is a declaration before any PMS search."""
    ev = str(crit.get("evidence_required") or "").strip()
    if not ev or not _DECL_PROOF.search(ev):
        return False
    rest = _DECL_PROOF.sub(" ", ev)
    return not _REAL_PROOF.search(rest) and not _REQ_DOCS.search(_DECL_PROOF.sub(" ", crit.get("requirement") or ""))


_FORMALITY_WORDS = re.compile(r"consortium|joint[\s-]+ventures?|\bJVs?\b|sub-?\s?contract\w*|blacklist|debar|"
                              r"declar\w*|undertak\w*|affidavit|conflict\s+of\s+interest|legal\s+cases?|litigation|"
                              r"not\s+(?:be\s+)?(?:permitted|allowed|eligible|entertained)|integrity\s+pact", re.I)


def _formality_sentence(crit: dict[str, Any]) -> bool:
    """A sentence of the row states a formality of its own (no consortium / JV / sub-contracting, an undertaking)
    apart from the OEM / authorisation wording."""
    for sent in re.split(r"(?<=[.;])\s+", crit.get("requirement") or ""):
        if _FORMALITY_WORDS.search(sent) and not re.search(r"\bOEM\b|authori[sz]|manufacturer|power\s+of\s+attorney|"
                                                          r"board\s+resolution|solvency|liquid", sent, re.I):
            return True
    return False
# words a requirement must contain for a check type that can give Does Not Meet (the type must match the requirement)
TYPE_WORDS = {
    "turnover": r"turnover|revenue", "net_worth": r"net[\s-]*worth", "profit": r"profit|loss|\bPAT\b",
    "solvency": r"solvency", "financial_documents": r"audited|balance\s+sheet|profit|income\s*tax|\bITR",
    "certification": r"certif|\bISO\b|CMMI|accredit|empanel|STQC|CERT-?In",
    "years_in_business": r"years?|\byrs?\b|decades?|existence|incorporat|establish", "personnel": r"employ|staff|personnel|manpower|"
    r"worker|engineer|professional|resource|team", "local_presence": r"office|presence|located|branch|premises|place\s+of\s+business",
    "tax_registration": r"\bGST|\bPAN\b|\bTAN\b|EPF|\bPF\b|ESI|tax|registration|\bITR|"
    r"\bMSM?Es?\b|\budyam\b|(?:micro|small|medium)\b.{0,40}enterprise",
    "liquid_assets": r"liquid\s+assets?|working\s+capital|current\s+(?:assets|ratio)|outside\s+liabilit|debt\W+(?:to\W+)?equity|\bTOL\b", "product_ownership": r"OEM|original\s+"
    r"equipment|in-?house|own\s+product|IPR|copyright|proprietary|original\s+software\s+developer|\bOSDs?\b|"
    r"owners?\b|developers?\s+of", "oem_authorisation": r"OEM|authori[sz]",
    "legal_entity": r"compan|firm|registered|partnership|proprietor|LLP|societ|entity|incorporat",
}


def type_matches(check_type: str, crit: dict[str, Any]) -> bool:
    """The check type is one the requirement's own words ask for."""
    rx = TYPE_WORDS.get(check_type)
    text = f"{crit.get('title') or ''} {crit.get('requirement') or ''}"
    if check_type == "local_presence" and _FACILITY.search(text) and not re.search(r"office|presence|branch|premises",
                                                                                  text, re.I):
        return False  # where a SOC / DR site / data centre is located is a fact about that facility, not an office
    return True if rx is None else bool(re.search(rx, text, re.I))


_FACILITY = re.compile(r"\bSOC\b|security\s+operations?\s+cent(?:re|er)|data\s*cent(?:re|er)|\bDR\s+(?:site|cent)|"
                       r"disaster\s+recovery|\bDC\b|\bNOC\b|network\s+operations?\s+cent|warehouse|factory|"
                       r"manufacturing\s+(?:unit|facility)|plant\b", re.I)


# conditions inside a criterion that have their own existing check (routed there) or none (shown as not checked)
_YEARS_OLD = re.compile(r"(?:since|for)\s+(?:the\s+)?(?:last|past)?\s*(?:(?:at\s+least|a\s+minimum\s+of|minimum(?:\s+of)?|"
                        r"not\s+less\s+than|more\s+than|over)\s+)?(?:\d{1,2}|one|two|three|four|five|six|seven|eight|"
                        r"nine|ten)\s*(?:\(\s*\w+\s*\)\s*)?years|\b\d{1,2}\s+years?\s+old\b|in\s+(?:existence|"
                        r"operation|business)\s+for", re.I)
_TAX_WORDS = re.compile(r"\bGST\b|\bPAN\b|income\s*tax\s+returns?|\bITRs?\b", re.I)
_OFFICIAL_SITE = re.compile(r"published\s+on\s+(?:the\s+)?(?:official\s+)?[\w\s]{0,30}?(?:web\s*site|portal|site)\b"
                            r"[^.;]{0,60}", re.I)

# a certificate's listing in a public registry, looked up outside PMS: the CMMI appraisal results system (PARS), the
# CMMI Institute's site, IAF CertSearch. Read in the requirement and in the proof wording ('verified from ...').
_REGISTRY = re.compile(r"(?:(?:verifi\w*|listed|published|appear\w*|available|registered|reflect\w*|valid\w*)\s+"
                       r"(?:(?:officially|online)\s+)?(?:from|through|on|at|in|via|with|by)\s+(?:the\s+)?)?"
                       r"(?:(?:CMMI\s+)?Published\s+Appraisal\s+Results?(?:\s+System)?(?:\s*\(\s*PARS\s*\))?|\bPARS\b|"
                       r"\bIAF\s*Cert\s*Search\b)(?:\s+(?:database|web\s*site|portal|site|listing))?|"
                       r"(?:verifi\w*|listed|published|appear\w*|available|registered|reflect\w*)\s+(?:(?:officially|online)\s+)?"
                       r"(?:from|through|on|at|in|via|with|by)\s+(?:the\s+)?CMMI\s+Institute(?:['’]s)?"
                       r"(?:\s+(?:database|web\s*site|portal|site|records?))?|"
                       r"CMMI\s+Institute(?:['’]s)?\s+(?:official\s+)?(?:web\s*site|portal|database)", re.I)


_DOC_LIST = re.compile(r"\bcop(?:y|ies)\b|documents?\s+(?:to\s+be|required)|to\s+be\s+(?:submitted|enclosed|uploaded|"
                       r"attached)|supporting\s+documents?|\bproof\s*:|\bevidence\s*:", re.I)


def condition_text(crit: dict[str, Any]) -> str:
    """The requirement's own sentences, without lists of documents to submit (those are not conditions)."""
    req = re.split(r"documents?\s+to\s+be\s+submitted", crit.get("requirement") or "", maxsplit=1, flags=re.I)[0]
    return " ".join(s for s in re.split(r"(?<=[.;])\s+", req) if not _DOC_LIST.search(s))


def routed_types(crit: dict[str, Any], types: list[str]) -> list[str]:
    """Existing checks for conditions written inside a legal-entity criterion: 'registered ... since last 07 years'
    (years in business), GST / PAN / income-tax returns (registrations). Only the requirement's own sentence is read,
    not the list of documents to submit."""
    req = condition_text(crit)
    full_req = crit.get("requirement") or ""
    out = list(types)
    if types and types[0] == "personnel" and "tax_registration" not in out and \
            re.search(r"\b(?:E?PF|ESIC?)\b[^.;]{0,30}(?:registration|registered|code)|(?:registration|registered)[^.;]{0,30}"
                      r"\b(?:E?PF|ESIC?)\b", req, re.I):
        out.append("tax_registration")  # 'employees with PF and ESI registration': the registrations are parts
    if types and types[0] == "tax_registration" and "financial_documents" not in out and _AUDITED_ACCOUNTS.search(full_req):
        out.append("financial_documents")  # 'income tax returns and audited accounts for the last three years'
    if types and types[0] in ("turnover", "net_worth", "profit") and "financial_documents" not in out and \
            _proof_clauses(crit):
        out.append("financial_documents")  # the documents the row names as proof are a part of their own
    if types and types[0] not in ("legal_entity", "tax_registration", "financial_documents", "turnover", "net_worth",
                                  "profit", "declaration") and "tax_registration" not in out and \
            _ITR_CONDITION.search(req):
        out.append("tax_registration")  # 'should have valid income tax returns for last 5 years' is a fact of its own
    if types and types[0] == "declaration" and "certification" not in out and _NAMED_STANDARD.search(full_req) and \
            _EVIDENCE_ENCLOSED.search(full_req):
        out.append("certification")  # an undertaking that also encloses certificates: the certificates are checked
    if types and types[0] == "legal_entity":
        if "years_in_business" not in out and _YEARS_OLD.search(re.sub(r"\([^()\d]{4,}\)", " ", req)):  # 'in existence (in the printing sector) for 5 years'
            out.append("years_in_business")
        if "tax_registration" not in out and _TAX_WORDS.search(req):
            out.append("tax_registration")
    return out


# income-tax returns stated as a condition of the bidder (not a document list): 'should have valid Income Tax Returns
# for last 5 years', 'must have filed ITRs for the last three assessment years'
_ITR_CONDITION = re.compile(r"\b(?:have|has|having|filed|file|submitted)\b[^.;]{0,40}(?:income\s*-?\s*tax\s+returns?|"
                           r"\bITRs?\b)", re.I)


_NAMED_STANDARD = re.compile(r"\bISO(?:/IEC)?\s*[:\-]?\s*\d{4,5}|\bCMMI\b|\bPCI[\s-]?DSS\b|\bSOC\s*[12]\b", re.I)
_EVIDENCE_ENCLOSED = re.compile(r"(?:documentary\s+evidence|certificates?|cop(?:y|ies))[^.;]{0,60}\b(?:enclosed|attached|"
                                r"submitted|annexed)|(?:enclose|attach|submit)\w*\s+(?:the\s+)?(?:documentary\s+evidence|"
                                r"certificates?|cop(?:y|ies))", re.I)


_AUDITED_ACCOUNTS = re.compile(r"audited\s+(?:financial\s+statements?|balance\s+sheets?|accounts?|annual\s+accounts?)", re.I)
_PROOF_DOC = re.compile(r"\bI\.?\s?T\.?\s?Rs?\b|income\s*-?\s*tax\s+returns?|audited\s+(?:financial\s+statements?|"
                        r"balance\s+sheets?|accounts?|P\s*&\s*L)|(?:P\s*&\s*L|profit\s*(?:&|and)\s*loss)\s+"
                        r"(?:statements?|accounts?)", re.I)


def _proof_clauses(crit: dict[str, Any]) -> str:
    """The clauses of a financial row that name ITRs / audited statements as the proof, when that proof has no
    alternative ('... or a CA certificate'): each named document is then checked for the row's years."""
    text = f"{crit.get('requirement') or ''}. {crit.get('evidence_required') or ''}"
    out = []
    for c in re.split(r"(?<=[.;])\s+", text):
        if _PROOF_DOC.search(c) and not re.search(r"\bor\b[^.;]{0,60}\b(?:certificate|CA\b|chartered|auditor'?s?\s+"
                                                  r"certificate)", c, re.I):
            out.append(c)
    return " ".join(out)


def unchecked_parts(crit: dict[str, Any], types: list[str]) -> list[dict[str, Any]]:
    """Conditions with no automatic check, shown as such (Unable to Verify, needs_review): a listing on an official
    site (e.g. the CMMI appraisal published on the CMMI site)."""
    req = condition_text(crit)
    out = []
    m = _OFFICIAL_SITE.search(req)
    if m and "certification" in types:
        name = " ".join(m.group(0).split())
        p = part(f"Condition: {name}", "certification", UTV, f"not checked automatically: '{name}' needs a look-up "
                 "on that site", gaps=[f"not checked automatically: {name}"], fixable=[f"confirm and print the "
                                                                                     f"listing ({name})"])
        p["needs_review"] = [f"condition not checked automatically: {name}"]
        p["unchecked_condition"] = name
        out.append(p)
    if not out and "certification" in types:  # a registry listing: no automatic look-up exists
        m = _REGISTRY.search(f"{req} {crit.get('evidence_required') or ''}")
        if m:
            name = " ".join(m.group(0).split())
            p = part(f"Condition: {name}", "certification", UTV, f"not checked automatically: '{name}' needs a "
                     "look-up in that registry; a certificate in PMS does not show the listing",
                     gaps=[f"not checked automatically: {name}"], fixable=[f"confirm and print the registry listing "
                                                                         f"({name})"])
            p["needs_review"] = [f"condition not checked automatically: {name}"]
            p["unchecked_condition"] = name
            out.append(p)
    return out + uncovered_condition_parts(crit, types)


# words that show a sentence's condition is one the row's checks read (per check type)
_COVER_WORDS = {
    "oem": r"in-?house|\bOEMs?\b|authori[sz]|partner|manufacturer|providers?|\bown(?:s|er|ed)?\b|\bIPR\b|copyright|MAF|"
           r"original\s+(?:software\s+)?developer|\bOSD\b",
    "tax_registration": TYPE_WORDS["tax_registration"] + r"|\breturns?\b",
    "declaration": _FORMALITY_WORDS.pattern,
    "similar_experience": r"experience|implement|projects?|works?\b|orders?|clients?|customers?|executed|completed|in\s+the\s+[\w/ &-]{2,60}\s+(?:field|domain|sector)\b|"
                          r"engaged|providing|supplied|deliver",
    "certification": TYPE_WORDS["certification"] + r"|certified|\btier\b|PCI|CMMI",
    "authorisation_document": r"attorney|resolution|authori[sz]",
}
_COVER_WORDS["compliance_experience"] = _COVER_WORDS["similar_experience"]
_CONDITION_SENTENCE = re.compile(r"\b(?:should|must|shall|will|required|eligible|permitted|allowed|limited\s+to|only)\b",
                                 re.I)
# sentences that are no condition of their own: notes, examples, conditional clauses, counting rules, proof lists
_NOT_OWN_CONDITION = re.compile(r"^\W*(?:note|n\.b|for\s+example|e\.g|i\.e|if|in\s+(?:this|that|such|the)\s+case|"
                                r"in\s+case|in\s+respect|where|whereas|failure|benefits?|\d)\b|documentary\s+"
                                r"(?:evidence|proof)|\b(?:produced|uploaded|enclosed|attached|furnished|submitted)\b|"
                                r"\bconsidered\b|non-?responsive|photo-?cop|\bmeans\b|\bshall\s+mean\b|refers?\s+to|"
                                r"\bshall\s+be\s+(?:the|deemed|treated|taken)\b|purview", re.I)
_ABBREV_END = re.compile(r"\b(?:Rs|i\.e|e\.g|No|Nos|viz|approx|Ltd|Pvt|Sr|Cl|\d+(?:\.\d+)*)\.$|(?:^|[\s(:;])(?:[ivx]{1,4}|[a-z])\.$", re.I)  # also the marker of a list item: 'a valid: I. GST ...'


def condition_sentences(text: str) -> list[str]:
    """Sentences of a requirement ('Rs. 2 Crores', 'i.e.', '5.4.' are not sentence ends)."""
    out: list[str] = []
    for chunk in re.split(r"(?<=[.;])\s+", text or ""):
        if out and (_ABBREV_END.search(out[-1]) or not re.match(r"\W*[A-Z]", chunk)):
            out[-1] = f"{out[-1]} {chunk}"
        else:
            out.append(chunk)
    return [x.strip() for x in out if x.strip()]


# sentences that state no condition of the bidder's own to prove: prohibitions / declarations, permissions ('may have
# a tie-up'), and consistency rules for the submitted papers ('names on all documents should be the same')
_NOT_A_STATED_CONDITION = re.compile(r"\b(?:not|never|no)\s+(?:be\s+)?(?:allowed|permitted|accepted|involved|engaged)|"
                                     r"\bshall\s+not\b|\bwill\s+not\s+be\b|\b(?:may|can)\s+(?:have|be|also|"
                                     r"submit|engage|tie)\b|names?\s+(?:appearing\s+)?(?:on|in)\s+(?:all\s+)?"
                                     r"(?:these|the)\s+documents|should\s+be\s+(?:the\s+)?same\s+or\s+linked", re.I)


# 'The proposed software should be a web-based, ready-made, proven solution designed for co-operative banks': a
# description of the product the row's own product check already identifies, not a separate fact to prove; it stays
# visible as a note but does not cap the row. Anything measurable (a number, certificate, licence, support term,
# end-of-life, client count) is a condition of its own.
_PRODUCT_DESCRIPTION = re.compile(r"\s*(?:the|such)\s+(?:proposed|offered|quoted|said)\s+(?:core\s+banking\s+)?"
                                  r"(?:software|solution|system|product|application|platform|CBS)\b", re.I)
_MEASURABLE = re.compile(r"\d|certif|licen[cs]|ISO|CMMI|subscription|support|end[\s-]*of[\s-]*(?:life|support)|\bEOL\b|"
                         r"\bEOS\b|clients?|banks?\s+(?:live|running)|installations?|users?", re.I)


def uncovered_condition_parts(crit: dict[str, Any], types: list[str]) -> list[dict[str, Any]]:
    """A paragraph with several conditions: a condition sentence that none of the row's checks reads is shown as not
    checked (Unable to Verify, needs_review), never silently dropped. The subject (who may meet it) is set aside."""
    if not types or set(types) <= {"declaration"} or "other" in types or crit.get("_only"):
        return []  # _only: one condition taken out of its row; every other sentence has its own turn (single.py)
    sents = [x for x in condition_sentences(condition_text(crit)) if _CONDITION_SENTENCE.search(x)
             and len(x.split()) > 4 and not _NOT_OWN_CONDITION.search(x) and not _RULE_ONLY.search(x)
             and not _FOREIGN_SUBJECT.match(x)]  # a foreign bidder's duty is not this bidder's condition
    if not sents:
        return []
    rx = []
    for t in types:
        key = "oem" if t in ("own_or_oem", "oem_authorisation", "product_ownership") else t
        w = _COVER_WORDS.get(key) or TYPE_WORDS.get(key)
        if w:
            rx.append(w)
    if len(rx) < len(types):
        return []  # a check with no word list: coverage cannot be judged, nothing is claimed
    cover = re.compile("|".join(f"(?:{w})" for w in rx), re.I)
    out = []
    for sent in sents:
        if cover.search(predicate_text(sent)):
            continue
        name = " ".join(sent.split())[:160]
        p = part(f"Condition not checked: {name[:80]}", "other", UTV, f"not checked automatically: this condition of "
                 f"the row ('{name}') has no check of its own; review by hand", decided_by="none",
                 gaps=[f"not checked automatically: {name[:100]}"])
        p["needs_review"] = [f"condition not checked automatically: {name[:100]}"]
        describes_product = bool(set(types) & {"product_ownership", "own_or_oem"}) and \
            bool(_PRODUCT_DESCRIPTION.match(name)) and not _MEASURABLE.search(name)
        if not (_DECLARATION.search(name) or _NOT_A_STATED_CONDITION.search(name) or describes_product):
            p["unchecked_condition"] = name  # a substantive condition: the row cannot read Meets (policy.finalize)
        p["formality"] = True  # shown and flagged for review; it does not lower the verdict of the checked parts
        out.append(p)
    return out


# a profit condition (not the name of the 'profit and loss' statement)
PROFIT_RX = re.compile(r"profit[\s-]*making|\bprofitable\b|net\s+profit|\bPAT\b|profits?\s+after\s+tax|"
                       r"incurred\s+(?:any\s+)?(?:net\s+)?loss(?:es)?|\bin\s+profit\b|earned\s+(?:a\s+)?profit", re.I)


_LIQUID = re.compile("|".join([position.CAPITAL.pattern, position.RATIO.pattern, *(rx.pattern for _, rx in position.OTHER_RATIOS)]), re.I)
_WORTH_IN_RATIO = position.OTHER_RATIOS[0][1]  # 'outside liabilities to net worth' asks a ratio, not a net worth
# the bidder must be the software's developer / owner ('Only Original Software Developer (OSD) shall be eligible',
# 'the bidder should be the IPR owner / product owner / developer of the proposed software'): proved by a copyright
# registration of the product, not by the company's registration
_DEVELOPER_SELF = re.compile(r"\bonly\s+(?:the\s+|an?\s+)?original\s+software\s+developers?\b|\b(?:be|is|being)\s+"
                             r"(?:an?\s+|the\s+)?(?:original\s+software\s+developers?\b|OSDs?\b|(?:IPR|product|software)\s+"
                             r"owners?\b|owners?\s+of\s+(?:the\s+)?(?:proposed|offered|quoted)\s+(?:software|product|solution|"
                             r"application)|(?:original\s+)?developers?\s+of\s+(?:the\s+)?(?:proposed|offered|quoted)\s+"
                             r"(?:software|product|solution|application))", re.I)
# the bidder itself must own the product ('be the OEM of', 'in-house developed', 'own product', 'IPR')
_OEM_SELF = re.compile(r"\b(?:be|is|being)\s+(?:an?\s+|the\s+)?(?:OEM|original\s+equipment\s+manufacturer)\b|"
                       r"\bin-?house\s+(?:developed|built)\b|\bown\s+(?:developed\s+)?product\b|"
                       r"\bowner\s+of\s+(?:the\s+)?(?:IPR|intellectual|source\s+code)|" + _DEVELOPER_SELF.pattern, re.I)
# an authorisation from the product's maker ('authorised implementation partner of the OEM', 'MAF')
_OEM_PARTNER = re.compile(r"(?:OEM|vendor|manufacturer|principal)'?s?\W+(?:\w+\W+){0,3}authori[sz]ed\s+"
                          r"(?:implementation\s+)?(?:partner|representative|dealer|reseller|service\s+provider|"
                          r"distributor)|authori[sz]ed\s+(?:implementation\s+)?(?:partner|representative|dealer|reseller|"
                          r"service\s+provider|distributor)\s+(?:\w+\s+){0,4}?(?:of|from|for)\s+(?:the\s+|respective\s+|"
                          r"\w+\s+){0,3}(?:OEM|vendor|manufacturer|product)|OEM\s+authori[sz]ation|manufacturer'?s?\s+"
                          r"authori[sz]ation|\bMAF\b|authori[sz]ation\s+letter\s+from\s+(?:the\s+)?(?:OEM|vendor|"
                          r"manufacturer)|(?:OEM|vendor)'?s?\s+authori[sz]ation\s+letter", re.I)
_IF_APPLICABLE = re.compile(r"\bif\s+applicable\b|\bwhere\s+applicable\b|\bin\s+case\s+(?:of\s+)?(?:a\s+)?"
                            r"third[\s-]party|\bif\s+(?:the\s+)?(?:bidder\s+)?(?:is\s+not\s+the\s+OEM|offers?\s+a\s+"
                            r"third)", re.I)
# 'If the application is the product of another company, that company's letter of consent, if applicable': nothing is asked of a bidder with its own product
_ANOTHERS_LETTER = re.compile(r"^\W*(?:if|where|in\s+case)\b[^.;]{3,140}\b(?:another|other|third)\b[^.;]{0,40}\b(?:compan\w+|part(?:y|ies)|vendors?|firms?|OEMs?|manufacturers?|person)\b[^.;]*\b(?:letter|consent|authori[sz]\w+|MAF|no[\s-]*objection)\b", re.I)
_AUTH_DOC = re.compile(r"power\s+of\s+attorney|board\s+resolution|resolution\s+of\s+the\s+board", re.I)
# the condition is the signatory's authorisation itself, not a paper merely 'signed by the authorised signatory'
_SIGNATORY_AUTHORISED = re.compile(r"\b(?:signator(?:y|ies)|person\s+signing|signing\s+the\s+(?:bid|tender|proposal))\b[^.;]{0,120}"
                                   r"\bauthori[sz]ed\s+by\s+(?:the\s+|its\s+)?(?:board|directors?|partners?|competent|company|"
                                   r"management)", re.I)
_PARTICULARS = re.compile(r"\b(?:(?:company|firm|bidder'?s?|organi[sz]ation)\s+name|name\s+of\s+(?:the\s+)?(?:company|firm|"
                          r"bidder|organi[sz]ation|authori[sz]ed\s+signatory)|(?:official|registered|office|postal)\s+"
                          r"address|address\s+of\s+(?:the\s+)?(?:firm|company|bidder|office)|(?:phone|telephone|mobile|"
                          r"contact)\s+(?:no|number)|fax\s+(?:no|number)|e-?mail(?:\s+(?:id|address))?|web\s*site"
                          r"(?:\s+address)?|contact\s+(?:details|person)|title\s+of\s+the\s+project)\b", re.I)
_RULE_ONLY = re.compile(r"reserves?\s+the\s+right|\bmay\s+(?:contact|visit|verify|inspect|seek|call\s+for)\b|"
                        r"shall\s+not\s+be\s+(?:considered|counted|taken\s+into\s+account)|will\s+not\s+be\s+"
                        r"(?:considered|counted)", re.I)


def _NOT_A_CONDITION_ROW(req: str) -> bool:
    """Every sentence is the buyer's right or a rule on what is not counted: no condition the bidder must meet."""
    sents = [x for x in re.split(r"(?<=[.;])\s+", req or "") if len(x.split()) > 3]
    return bool(sents) and all(_RULE_ONLY.search(x) for x in sents)


# the entity's own registration ('registered as a Firm/Company under the ... Act', 'a company registered under the
# Companies Act'), not a tax / labour registration
_ENTITY_REGISTRATION = re.compile(r"registered\s+as\s+(?:an?\s+)?(?:firm|company|partnership|proprietor\w*|society|trust|"
                                  r"LLP|legal\s+entity|(?:private|public)\s+limited)|\b(?:firm|company|partnership|"
                                  r"proprietorship(?:\s+firm)?|society|LLP)\s+(?:duly\s+)?(?:registered|incorporated)\s+(?:either\s+)?under", re.I)
# '15 years experience in software development', 'experience of 5 years in e-governance': a kind of work is named
_EXPERIENCE_OF_WORK = re.compile(r"experience\s+(?:of\s+\d+\s*years?\s+)?(?:in|of|on|with|for)\s+(?!\d)(?!the\s+"
                                 r"(?:company|firm|bidder))\w+", re.I)


# a duty to supply information about the bidder's clients ('provide client contact details', 'furnish names,
# addresses and phone numbers of clients', 'give three client references'): the bidder's own list, not a fact of past
# work that PMS documents can prove
_INFO_VERB = r"\b(?:provide|give|furnish|submit|share|enclose|attach|mention|indicate|list)(?:s|d|ed|ing)?\b"
_CLIENTS = r"(?:clients?|customers?|buyers?|purchasers?|references?|referees?)"
_INFO_OBJECT = (rf"(?:clients?|customers?|buyers?|purchasers?)['’]?s?['’]?\s*(?:contacts?\s*(?:details|information|"
                rf"info|numbers?|persons?|nos?\.?)?|references?|referees?|details|names?|addresses?|list)\b|"
                rf"contact\s*(?:details|information|info|numbers?|persons?|nos?\.?)\s+(?:of|for)\s+(?:the\s+|its\s+|"
                rf"their\s+|all\s+|such\s+)?(?:\w+\s+){{0,2}}?{_CLIENTS}|"
                rf"references?\s+(?:of|from)\s+(?:the\s+|its\s+|their\s+)?(?:\w+\s+){{0,2}}?(?:clients?|customers?)|"
                rf"names?\s*,?\s*(?:and\s+)?(?:full\s+|complete\s+|postal\s+)?addresses?[^.;]{{0,50}}?(?:phone|"
                rf"telephone|mobile|contact|e-?mail)[^.;]{{0,50}}?{_CLIENTS}|"
                rf"(?:list|details|particulars)\s+of\s+(?:the\s+|its\s+|their\s+)?(?:\w+\s+){{0,2}}?(?:clients?|"
                rf"customers?)\s+(?:with|along\s+with|including)\s+(?:their\s+)?(?:contact|names?|addresses?|phone)")
_INFO_DUTY = re.compile(rf"{_INFO_VERB}[^.;]{{0,40}}?(?:{_INFO_OBJECT})", re.I)
# the reason the information is asked ('for verification of successful implementations') and which clients are meant
# ('clients for whom similar work was done') name no condition of their own
_INFO_PURPOSE = re.compile(r"\b(?:for|to\s+enable|to\s+allow|to\s+facilitate)\s+(?:the\s+)?(?:purpose\s+of\s+)?"
                           r"(?:(?:independent|cross)[\s-]*)?(?:verification|verifying|verify|reference|cross[\s-]?check)"
                           r"\w*\b.*$|\bso\s+that\b.*$|\b(?:for|to|with|of|by)\s+whom\b.*$", re.I | re.S)
# a past-work condition of the bidder's own ('must have implemented', 'experience in', 'similar works')
_PAST_WORK = re.compile(r"\b(?:ha(?:ve|s|ving)|had)\s+(?:been\s+)?(?:\w+\s+){0,3}?(?:implemented|executed|completed|"
                        r"undertaken|delivered|supplied|installed|commissioned|deployed|worked|engaged|experience|"
                        r"carried\s+out|successfully)\b|\bexperience\s+(?:of|in|with|on|for)\b|"
                        r"\b(?:similar|completed|executed)\s+(?:works?|projects?|assignments?|orders?)\b", re.I)


def information_duty(crit: dict[str, Any]) -> bool:
    """The row's condition is only a duty to supply client information (contact details, references, names,
    addresses and phone numbers of clients); no sentence of the requirement states a past-work condition of its own.
    A real experience row that asks for a client certificate or contacts as proof is not one."""
    sents = condition_sentences(crit.get("requirement") or "")
    duty = [s for s in sents if _INFO_DUTY.search(s)]
    if not duty:
        return False
    for s in sents:
        own = _INFO_PURPOSE.sub("", s) if s in duty else s
        if _PAST_WORK.search(own):
            return False
    return True


def classify(criterion: dict[str, Any], ctx: Ctx | None = None) -> tuple[list[str], str]:
    """(check types, how): deterministic mapping first; the LLM only when the category says nothing.

    A keyword rule (solvency, power of attorney, liquid assets, OEM authorisation / ownership) may ADD a part to the
    check of the row's extracted category; it never replaces that check silently (see classification_notes). Who must
    meet a condition (the subject: 'the OEM and/or authorised partner should ...') never chooses the check."""
    cat = str(criterion.get("category") or "").lower()
    req = criterion.get("requirement") or ""
    text = f"{criterion.get('title') or ''}. {req}"
    threshold = bool(_THRESHOLD.search(req))
    if _NOT_A_CONDITION_ROW(req):  # the buyer's rights or counting rules only: nothing the bidder must hold
        return ["declaration"], "rule"
    if len(_PARTICULARS.findall(req)) >= 3 and (not threshold or len(_PARTICULARS.findall(req)) >= 5):
        return ["declaration"], "rule"  # a form of particulars (name, address, phone ...) the bidder fills
    if declaration_proof(criterion):  # the row's own accepted proof is a self-declaration / undertaking
        return ["declaration"], "rule"
    if information_duty(criterion):  # 'provide client contact details': a list the bidder attaches, not experience
        return ["declaration"], "rule"
    if _ANOTHERS_LETTER.search(req) and not threshold and len(condition_sentences(req)) == 1:  # the row's other sentences have conditions of their own
        return ["letter_if_applicable"], "rule"
    base = _category_types(criterion, cat, req, text, threshold)
    keyword = _keyword_types(criterion, req, text, threshold)
    if not keyword:
        types = base
    elif not base or base == keyword:
        types = keyword
    elif base == ["declaration"]:
        # a formality row (consortium, undertaking) that also asks for an authorisation / a solvency proof: the
        # keyword check decides, the declaration stays as an action when the row states a formality of its own
        types = keyword + (["declaration"] if _formality_sentence(criterion) else [])
    elif keyword == ["letter_if_applicable"] and base != ["oem_authorisation"]:  # inside a substantive row: the
        types = base                  # row's own check decides; nothing to add
    elif keyword[0] == "solvency" and base[0] in ("turnover", "net_worth", "profit", "financial_documents"):
        types = keyword  # a bank solvency certificate is its own document check, never net worth / turnover
    elif keyword == ["authorisation_document"] and base == ["legal_entity"] and not states_entity_condition(text):
        types = keyword  # 'the signatory must be authorised by the firm': the firm is named, no entity type is asked
    elif keyword == ["liquid_assets"] and base[0] == "net_worth" and not _NET_WORTH.search(_WORTH_IN_RATIO.sub(" ", text)):
        types = keyword + base[1:]
    elif type_matches(base[0], criterion):
        types = base + [t for t in keyword if t not in base]  # both conditions are checked
    else:
        types = keyword  # the category's own words are not in the row: the keyword check is the row's check
    if types and not (not base and keyword and oem_branches(criterion)["auth_proof_only"]):
        return types, "rule"
    # an authorisation named only in the accepted-proof field of a row whose category says nothing: the row's own
    # check is still chosen (LLM), the authorisation is added to it
    extra = keyword if types else []
    if ctx is not None and ctx.llm.enabled:
        got = ctx.llm.json_call(
            "classify",
            "You classify one tender eligibility criterion into exactly one check type. Reply with JSON "
            '{"check_type": "<one of the allowed types>", "reason": "<short>"}.',
            f"Allowed types: {', '.join(LLM_TYPES)}.\n\nCriterion title: {criterion.get('title')}\n"
            f"Requirement: {criterion.get('requirement')}\nEvidence required: {criterion.get('evidence_required')}",
            max_tokens=200, section=criterion.get("id"))
        if got and got.get("check_type") in LLM_TYPES and type_matches(got["check_type"], criterion):
            return [got["check_type"]] + [t for t in extra if t != got["check_type"]], "llm"  # the LLM cannot route a
            # criterion to a check its words do not ask
    if extra:
        return extra, "rule"
    return ["other"], "default"


# checks a row's wording can name whatever its category (see _keyword_types)
KEYWORD_TYPES = ("letter_if_applicable", "solvency", "authorisation_document", "liquid_assets", "own_or_oem", "oem_authorisation",
                 "product_ownership")


def classification_notes(crit: dict[str, Any], types: list[str]) -> list[str]:
    """Review reasons where the wording's check and the extracted category disagree: the category's check is not run
    (the wording's check replaced it), or the wording added a check of its own to the category's."""
    cat = str(crit.get("category") or "").lower()
    cat_type = CATEGORY_MAP.get(cat)
    kw = [t for t in types if t in KEYWORD_TYPES]
    if not cat_type or not kw or types == ["declaration"]:
        return []
    if cat_type not in types and not ({cat_type, *types} <= {"turnover", "net_worth", "profit", "solvency",
                                                             "financial_documents", "liquid_assets"}):
        return [f"classification: the extracted category ({cat}) asks for a {cat_type} check, the wording for "
                f"{', '.join(kw)}; only {', '.join(types)} was checked"]
    if cat_type in types:
        return [f"classification: besides the {cat_type} check of the category ({cat}), the wording also asks for "
                f"{', '.join(kw)}; both are checked"]
    return []


# --- who must meet the condition (the subject) vs what must be shown (the check)
_HOLDER_NOUN = (r"(?:(?:principal|lead|prime|sole|main)\s+)?(?:bidders?|tenderers?|applicants?|SIs?|system\s+integrators?|"
                r"(?:CBS\s+|IT\s+|cloud\s+)?service\s+providers?|OEMs?|original\s+equipment\s+manufacturers?|"
                r"manufacturers?|vendors?|agency|agencies|MSPs?|firms?|compan(?:y|ies)|"
                r"(?:authori[sz]ed\s+)?(?:implementation\s+)?(?:partners?|representatives?|resellers?|dealers?|"
                r"distributors?))(?:\s*\(\s*(?:OEM|SI|MSP|CSP)\s*\))?")
_HOLDER_JOIN = r"\s*(?:/|,|&|\band\s*/\s*or\b|\bor\b|\band\b)\s*(?:the\s+|its\s+|their\s+|his\s+|an?\s+)?"
_HOLDER_SUBJECT = re.compile(rf"^\s*(?:the\s+|an?\s+)?{_HOLDER_NOUN}(?:{_HOLDER_JOIN}{_HOLDER_NOUN})*", re.I)
_HOLDER_PAREN = re.compile(rf"\(\s*(?:the\s+)?{_HOLDER_NOUN}(?:{_HOLDER_JOIN}{_HOLDER_NOUN})*\s*\)", re.I)


def predicate_text(text: str) -> str:
    """Each sentence without its subject when that subject only names who may meet it ('The bidder/OEM or authorised
    partner must have ...' -> 'must have ...'), and without bracketed lists of such holders ('(OEM or partner)')."""
    out = []
    for sent in re.split(r"(?<=[.;:])\s+|\n+", text or ""):
        sent = _HOLDER_PAREN.sub(" ", sent)
        m = _HOLDER_SUBJECT.match(sent)
        if m and re.match(r"\s*(?:'s\b|’s\b)", sent[m.end():]) is None:
            sent = sent[m.end():]
        out.append(sent)
    return " ".join(out)


# the authorisation itself is what must be shown: a MAF, an authorisation letter / certificate from the OEM, a partner
# certificate, a partner 'certified by the OEM'
_AUTH_PROOF = re.compile(r"\bbe\s+authori[sz]ed\s+(?:by|from)\s+(?:the\s+|its\s+|an?\s+)?(?:\w+\s+){0,3}?(?:OEMs?|"
                         r"manufacturers?|vendors?|principals?|service\s+providers?)\b|\bMAF\b|manufacturer'?s?\s+authori[sz]ation|authori[sz]ation\s+(?:letter|certificate|form)|"
                         r"letter\s+of\s+authori[sz]ation|(?:OEM|vendor|principal)'?s?\s+authori[sz]ation|"
                         r"partner(?:ship)?\s+certificate|authori[sz]ed\s+partners?\W+(?:\w+\W+){0,3}?certified\s+by|"
                         r"(?:partners?|resellers?|distributors?)\W+(?:\w+\W+){0,3}?certified\s+by\s+(?:the\s+)?"
                         r"(?:\w+\s*/\s*)?(?:OEM|original\s+equipment|manufacturer|principal)", re.I)
# 'the OEM or its authorised partner' / 'authorised partner or the OEM': the bidder's own product meets the first branch
_OEM_OR_PARTNER = re.compile(r"(?:OEM|manufacturer|in-?house|\bown\b|providers?)\W+(?:\w+\W+){0,6}?or\W+"
                             r"(?:\w+\W+){0,4}?(?:authori[sz]ed|partner|reseller|dealer)|authori[sz]ed\W+(?:\w+\W+){0,6}?"
                             r"or\W+(?:\w+\W+){0,4}?(?:OEM|manufacturer|in-?house)", re.I)


def oem_branches(crit: dict[str, Any]) -> dict[str, bool]:
    """Which OEM checks the row's own words ask for, read with the subject (who) set aside:
    auth: an authorisation / partner status is the thing shown; own: the bidder must own the product;
    either: 'OEM or authorised partner', so the bidder's own product satisfies without a letter."""
    req = crit.get("requirement") or ""
    title = str(crit.get("title") or "")
    pred = predicate_text(f"{title}. {req}")
    ev = str(crit.get("evidence_required") or "")
    in_text = bool(_OEM_PARTNER.search(pred) or _AUTH_PROOF.search(pred) or _AUTH_PROOF.search(req))
    in_proof = bool(_AUTH_PROOF.search(ev))
    own = bool(_OEM_SELF.search(pred))
    either = bool(_OEM_OR_PARTNER.search(f"{title}. {req}"))
    return {"auth": in_text or in_proof, "auth_proof_only": in_proof and not in_text, "own": own, "either": either}


def _keyword_types(crit: dict[str, Any], req: str, text: str, threshold: bool) -> list[str]:
    """The check a row's wording names whatever its category (solvency certificate, power of attorney, liquid
    assets, OEM authorisation / ownership); [] when none is named."""
    title = str(crit.get("title") or "")
    if SOLVENCY_ASKED.search(text):  # a bank solvency certificate is its own document check
        return ["solvency"] + (["net_worth"] if _NET_WORTH.search(req) else []) + (["liquid_assets"] if _LIQUID.search(req) else [])
    if (_AUTH_DOC.search(title) or len(req.split()) <= 30 and _AUTH_DOC.search(req) or _AUTH_DOC.search(req[:120])) \
            and not threshold and not re.search(r"\bOEM\b|manufacturer|vendor", text, re.I):
        return ["authorisation_document"]  # POA / board resolution: proved only by that document
    if _SIGNATORY_AUTHORISED.search(req) and len(req.split()) <= 60 and not threshold:
        return ["authorisation_document"]  # 'the signatory should be duly authorised by the Board of Directors'
    if _LIQUID.search(title) or (_LIQUID.search(req) and not _NET_WORTH.search(_WORTH_IN_RATIO.sub(" ", text))
                                 and not re.search(r"turnover", text, re.I)):
        return ["liquid_assets"]
    b = oem_branches(crit)
    if b["auth"] and b["either"]:
        return ["own_or_oem"]  # 'the OEM or its authorised partner': either one satisfies
    if b["auth"]:
        return ["letter_if_applicable"] if _IF_APPLICABLE.search(text) else ["oem_authorisation"]
    if b["own"]:
        return ["product_ownership"]
    return []


def _category_types(criterion: dict[str, Any], cat: str, req: str, text: str, threshold: bool) -> list[str]:
    """The check of the row's extracted category (and the parts its own words add)."""
    types: list[str] = []
    if (_SELF_DECLARATION.search(req) or _FORM.search(req)) and not threshold:
        types = ["declaration"]
    elif cat in FORMALITY_CATEGORIES:
        types = ["declaration"]
    elif cat == "spec_compliance" and _EXPERIENCE.search(text):
        types = ["compliance_experience"]
    elif cat in CATEGORY_MAP:
        types = [CATEGORY_MAP[cat]]
        if types == ["tax_registration"] and _ENTITY_REGISTRATION.search(req):
            types = ["legal_entity"]  # 'registered as a Firm/Company under ... Act': the entity's registration
        if types == ["certification"] and _ENTITY_REGISTRATION.search(req) and not _NAMED_STANDARD.search(req) and not re.search(r"certif", re.sub(r"certificates?\s+of\s+(?:incorporation|registration)|self-?\s*certified", " ", req, flags=re.I), re.I):
            types = ["legal_entity"]  # the only certificate the row names is that of the company itself
        if types == ["turnover"] and _NET_WORTH.search(req) and not re.search(r"turnover", req, re.I):
            types = ["net_worth"]
        elif types == ["turnover"] and _FIN_DOCS.search(req) and \
                P.required_amount_inr(req, criterion.get("numeric_rule")) is None and not re.search(r"turnover", req, re.I):
            types = ["financial_documents"]
    elif _DECLARATION.search(text):
        types = ["declaration"]
    if PROFIT_RX.search(req) and (not types or types[0] in ("turnover", "net_worth", "financial_documents")):
        # net profit is its own check: turnover or net worth never proves it
        if types == ["turnover"] and not re.search(r"turnover|revenue", req, re.I):
            types = ["profit"]
        elif types == ["financial_documents"] and not re.search(r"\b(?:cop(?:y|ies)|submit\w*|enclos\w*|furnish\w*|"
                                                               r"upload\w*|attach\w*)\b", req, re.I):
            types = ["profit"]  # 'as evidenced by the audited accounts' names the proof, not a document to submit
        elif not types:
            types = ["profit"] + (["turnover"] if re.search(r"turnover", req, re.I) else [])
        else:
            types.append("profit")
    if types and types[0] in ("legal_entity",) and re.search(r"\d+\s*years?\s+(?:of\s+)?experience|experience of \d+",
                                                             text, re.I):
        # 'Having 15 years experience' with no kind of work named is the company's age; 'experience in <work>' is
        # project experience
        if _EXPERIENCE_OF_WORK.search(text):
            types.append("similar_experience")
        elif "years_in_business" not in types:
            types.append("years_in_business")
    if types and types[0] == "legal_entity" and "years_in_business" not in types and \
            re.search(r"in (?:existence|business|operation) for|since incorporation|years? (?:old|of existence)|"
                      r"\d+\s*years?\s+of\s+(?:existence|establishment|operations?|incorporation|standing)|"
                      r"(?:established|incorporated|existing|operating)\s+(?:for|since)\b", text, re.I):
        types.append("years_in_business")
    if types and types[0] in ("similar_experience", "compliance_experience") and \
            re.search(r"\d[\d,]*\s+(?:employees|staff|personnel|workers)\s+on\s+(?:its|the|their)\s+(?:payroll|rolls?)",
                      req, re.I):
        types.append("personnel")  # 'with not less than 300 employees on its payroll' is a part of its own
    return types


# ---------------------------------------------------------------- legal entity / years in business

ENTITY_WORDS = [
    ("Private Limited Company", r"private\s+limited(?:\s+compan(?:y|ies))?"),
    ("Public Limited Company", r"public\s+limited(?:\s+compan(?:y|ies))?"),
    ("Sole Proprietorship", r"(?:sole\s+)?proprietor\w*(?:\s+(?:firm|concern))?"),
    ("Limited Liability Partnership", r"\bLLPs?\b|limited\s+liability\s+partnerships?"),
    ("Partnership Firm", r"partnership\s+firms?|\bpartnerships?\b(?!\s*\(llp)"),
    ("Co-operative Society", r"co-?\s?operative\s+(?:credit\s+)?societ(?:y|ies)"),
    ("Society", r"\bsociet(?:y|ies)\b"),
    ("Trust", r"\btrusts?\b"),
    ("Government entity", r"\bgovernment\s+(?:organi[sz]ations?|departments?|undertakings?|bod(?:y|ies)|entit(?:y|ies))|"
     r"\bPSUs?\b|\bPSEs?\b|public\s+sector\s+(?:undertakings?|enterprises?|units?)|\bstatutory\s+bod(?:y|ies)"),
    ("Company", r"registered under the companies act|\bcompan(?:y|ies)\b"),
]
_ENTITY_MATCH = {"Private Limited Company": r"private\s+limited", "Public Limited Company": r"public\s+limited|"
                 r"\blimited\s+company", "Sole Proprietorship": r"proprietor", "Partnership Firm": r"partnership\s+firm",
                 "Limited Liability Partnership": r"\bLLP\b|limited\s+liability\s+partnership", "Company": r"compan",
                 "Co-operative Society": r"co-?\s?operative", "Society": r"societ", "Trust": r"\btrust\b",
                 "Government entity": r"government|\bPSU\b|public\s+sector"}
# a word in an entity list that names a kind of legal entity the list above may not know ('Body Corporate', 'Govt.
# undertaking'): when such a word is present and unrecognised, the allowed list is incomplete and cannot refute
_ENTITY_NOUN = re.compile(r"\b(?:firm|compan(?:y|ies)|partnership|LLP|societ(?:y|ies)|trust|proprietor\w*|"
                          r"corporat\w*|undertaking|association|institution|bod(?:y|ies)|entit(?:y|ies)|"
                          r"organi[sz]ation|consortium|joint\s+venture|JV|PSU|enterprise)\b", re.I)


def _entity_list_tokens(requirement: str) -> list[str]:
    """The items of every list that names entity types: split on '/', ',', ';', '(' ')', 'or', 'and'."""
    out = []
    for seg in re.split(r"[.;]\s", requirement):
        if not _ENTITY_NOUN.search(seg):
            continue
        for tok in re.split(r"\s*(?:/|,|\(|\)|\bor\b|\band\b|:)\s*", seg):
            tok = re.sub(r"^.*?\b(?:be|as|is)\s+(?:an?\s+|the\s+)?", "", tok.strip(" .-"), flags=re.I).strip()
            tok = re.sub(r"^(?:an?|the|any|registered|\([a-z]\))\s+", "", tok, flags=re.I)
            if tok and len(tok.split()) <= 5 and _ENTITY_NOUN.search(tok):
                out.append(tok)
    return out


def _expand_entity_slashes(text: str) -> str:
    """'Public / Private Limited Company' -> 'Public Limited Company / Private Limited Company'."""
    return re.sub(r"\b(Public|Private|Pvt\.?)\s*/\s*(Public|Private|Pvt\.?)\s+(Limited|Ltd\.?)(\s+Compan(?:y|ies))?",
                  lambda m: f"{m.group(1)} Limited Company / {m.group(2)} Limited Company", text, flags=re.I)


def _allowed_entities(requirement: str) -> list[str]:
    """Entity types the requirement permits. Each specific phrase is matched and removed; whatever still says
    'company' (a bare list item 'Company', 'any company', 'registered under the Companies Act') allows any company."""
    requirement = _expand_entity_slashes(requirement or "")
    rest, found = requirement, []
    for name, rx in ENTITY_WORDS[:-1]:
        if name == "Society" and "Co-operative Society" in found and not re.search(rx, rest, re.I):
            continue
        if re.search(rx, rest, re.I):
            found.append(name)
            rest = re.sub(rx, " ", rest, flags=re.I)
    if re.search(ENTITY_WORDS[-1][1], rest, re.I) or found and re.search(r"\bor\b(?:\s+\(?[a-z0-9][.)])?[^.;]{0,30}\bcertificates?\s+of\s+incorporation\b", rest, re.I):
        found.append("Company")  # '... a proprietorship firm OR a certificate of incorporation': only a company has one
    return found


def unrecognised_entity_tokens(requirement: str) -> list[str]:
    """List items naming an entity kind that no entry of ENTITY_WORDS recognises."""
    return [t for t in _entity_list_tokens(_expand_entity_slashes(requirement))
            if not any(re.search(rx, t, re.I) for _, rx in ENTITY_WORDS)
            and not re.search(r"\b(?:shall|should|must|treated|considered|will|be|is|are)\b", t, re.I)
            and not re.search(r"^(?:legal\s+)?entit(?:y|ies)$|registered|incorporated|bidder|India", t, re.I)]


# the row itself asks for an entity kind or a registration: 'registered in India', 'incorporated under the Companies
# Act', 'should be a legal entity / firm'. A sentence that only names the words ('the criteria relating to Legal
# Entity ... shall be met by each member', 'firms of a country may be ineligible') states no such condition.
_ENTITY_CONDITION = re.compile(r"\bregist(?:ered|ration)\b|\bincorporat\w*|\bconstituted\b|\bestablished\s+under\b|"
                               r"\bunder\s+the\s+[\w\s,]{0,40}?\bAct\b|\b(?:be|is|being)\s+(?:an?\s+|the\s+)?"
                               r"(?:[\w-]+\s+){0,3}?(?:legal\s+entit(?:y|ies)|entit(?:y|ies)|firms?|compan(?:y|ies)|LLPs?|"
                               r"partnerships?|proprietor\w*|societ(?:y|ies)|trusts?|PSUs?|undertakings?|corporations?|"
                               r"organi[sz]ations?)\b", re.I)


_MUST_BE_REGISTERED = re.compile(r"\b(?:should|must|shall)\s+be\s+(?:\w+\s+){0,5}?(?:registered|incorporated)\b", re.I)


def states_entity_condition(requirement: str) -> bool:
    """The requirement states an entity kind or registration the bidder must have (not just the word 'entity')."""
    return bool(_allowed_entities(requirement) or _ENTITY_CONDITION.search(requirement or ""))


def entity_allowed(entity: str, allowed: list[str]) -> bool:
    """The entity type found on the certificates is one of the types the requirement permits."""
    if not allowed:
        return True
    return any(re.search(_ENTITY_MATCH[a], entity, re.I) for a in allowed if a in _ENTITY_MATCH)


def _identity_docs(ctx: Ctx) -> dict[str, list[tuple[dict, dict[int, str]]]]:
    out: dict[str, list] = {"gst": [], "pan": [], "incorporation": []}
    for key, types in (("gst", ("GST Registration",)), ("pan", ("PAN Card",)), ("incorporation", ("Incorporation",))):
        for d in ctx.company_docs_of(*types):
            out[key].append(ctx.doc(d["id"]))
    return out


def check_legal_entity(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> dict[str, Any]:
    requirement = crit.get("requirement") or ""
    allowed = _allowed_entities(requirement.split("With minimum")[0] if "With minimum" in requirement else requirement)
    docs = _identity_docs(ctx)
    entity, ids = None, []
    for meta, pages in docs["gst"]:
        for n, text in pages.items():
            g = P.gst_certificate(text)
            if g and g.get("constitution"):
                entity = entity or g["constitution"]
                ids.append(bag.add_quote(meta, pages, g["constitution_quote"], page=n, extracted_by="pattern",
                                         fact=f"GST registration: constitution of business is {g['constitution']}",
                                         supports="entity type"))
                break
    for meta, pages in docs["incorporation"]:
        for n, text in pages.items():
            m = re.search(r"Corporate Identity Number\s*:?\s*([LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6})", text)
            if m:
                cp = P.cin_parts(m.group(1)) or {}
                entity = entity or cp.get("type")
                ids.append(bag.add_quote(meta, pages, m.group(0), page=n, extracted_by="pattern",
                                         fact=f"MCA certificate of incorporation, CIN {m.group(1)} "
                                              f"({cp.get('type') or 'type unknown'}, registered {cp.get('year')})",
                                         supports="registration under Indian law", values={"cin": m.group(1), **cp}))
                ctx.identity.setdefault("cin", m.group(1))
            for inc in P.incorporation_dates(text):
                ids.append(bag.add_quote(meta, pages, inc["quote"], page=n, extracted_by="pattern",
                                         fact=f"originally incorporated on {inc['date'].isoformat()}",
                                         supports="registration under Indian law",
                                         values={"incorporated": inc["date"].isoformat()}))
                ctx.identity.setdefault("incorporated", inc["date"])
                break
    ids = [i for i in ids if i]
    if not ids:
        return part("Legal entity registered in India", "legal_entity", UTV, "no incorporation or registration "
                    "certificate with readable text found in PMS", gaps=["certificate of incorporation not found"])
    if not entity:
        return part("Legal entity registered in India", "legal_entity", PARTIAL, "registered, but the entity type is "
                    "not stated on the certificates read", ids)
    if not allowed and not states_entity_condition(f"{crit.get('title') or ''}. {condition_text(crit)}") and \
            not _MUST_BE_REGISTERED.search(requirement):
        # 'allowed: any' from a row that names no entity kind and no registration: nothing here to meet
        p = part("Legal entity registered in India", "legal_entity", UTV,
                 f"the row states no entity type or registration condition to check (the certificates show {entity}, "
                 "registered in India); what the row asks is not decided by the entity check", ids,
                 gaps=["no entity condition stated in the row"])
        p["needs_review"] = ["row states no entity condition: read what it asks"]
        p["no_entity_condition"] = True
        return p
    if entity_allowed(entity, allowed):
        return part("Legal entity registered in India", "legal_entity", MEETS,
                    f"{entity}, registered under the Companies Act (allowed: {', '.join(allowed) or 'any'})", ids)
    unknown = unrecognised_entity_tokens(requirement)
    if unknown:  # the permitted list was not fully read: it cannot refute the entity type
        p = part("Legal entity registered in India", "legal_entity", UTV,
                 f"{entity}; the requirement's list of permitted entity types was not fully recognised "
                 f"(read: {', '.join(allowed) or 'none'}; not recognised: {', '.join(unknown)})", ids,
                 gaps=["permitted entity types not fully read"])
        p["needs_review"] = [f"entity types not recognised: {', '.join(unknown)}"]
        return p
    return part("Legal entity registered in India", "legal_entity", DNM,
                f"{entity} is not among the permitted entity types ({', '.join(allowed)})", ids, noncompliance=ids)


# RoC state codes in a CIN (the state of the registered office)
CIN_STATES = places._ROC


def registration_state(requirement: str) -> str | None:
    """'a registered company in Karnataka', 'incorporated in the State of Kerala', 'registered office in Goa': the
    state the bidder must be registered in (None when the requirement names no state of registration)."""
    states = "|".join(re.escape(x) for x in P.STATES)
    m = re.search(rf"\b(?:registered|incorporated)(?:\s+(?:company|firm|entity|office|society|LLP|under\s+the\s+"
                  rf"companies\s+act))*\s+(?:in|at|within|under\s+the\s+laws\s+of)\s+(?:the\s+state\s+of\s+)?({states})\b",
                  requirement or "", re.I)
    if not m or re.match(r"[^.;]{0,30}\bor\b[^.;]{0,20}(?:any|other|outside|elsewhere|anywhere|India\b)",
                         (requirement or "")[m.end():], re.I):
        return None  # 'registered in X or any other state' sets no state
    return next((x for x in P.STATES if x.lower() == m.group(1).lower()), None)


def check_registration_state(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> dict[str, Any] | None:
    """The state of registration the row asks for, against the CIN's RoC state (the registered office) and the GST
    principal place. A different state on the MCA certificate is verified non-compliance; it always asks for review,
    because a tender often states the place loosely in one document and strictly in another."""
    want = registration_state(crit.get("requirement") or "")
    if not want:
        return None
    label = f"Registered in {want}"
    for meta, pages in _identity_docs(ctx)["incorporation"]:
        for n, text in pages.items():
            m = re.search(r"Corporate Identity Number\s*:?\s*([LU]\d{5}([A-Z]{2})\d{4}[A-Z]{3}\d{6})", text)
            if not m:
                continue
            have = CIN_STATES.get(m.group(2))
            ev = bag.add_quote(meta, pages, m.group(0), page=n, extracted_by="pattern",
                               fact=f"CIN {m.group(1)}: registered office state code {m.group(2)} ({have or 'unknown'})",
                               supports=label)
            if not ev or not have:
                continue
            if have == want:
                return part(label, "legal_entity", MEETS, f"registered in {have} (CIN state code {m.group(2)})", [ev])
            p = part(label, "legal_entity", DNM, f"registered in {have} (CIN state code {m.group(2)}), not in {want}",
                     [ev], noncompliance=[ev], fixable=[f"a consortium partner registered in {want}, if the tender allows"])
            p["needs_review"] = [f"the row asks for registration in {want}; confirm the tender's final wording"]
            return p
    return part(label, "legal_entity", UTV, f"state of registration not read from the incorporation certificate",
                gaps=[f"registration in {want} not shown"])


_BARE_EXPERIENCE = re.compile(r"\byears?['\u2019]?\s+(?:of\s+)?experience\b(?!\s+(?:in|of|with|as|on)\b)", re.I)


_OPERATING = re.compile(r"\b(?:in\s+operations?|operating|operational)\b", re.I)


_INC_DAY = re.compile(rf"\b(?:incorporated|established|registered|founded|formed|constituted|in\s+existence|incorporation)\b[^.;]{{0,60}}?\b(?P<cue>on\s+or\s+before|not\s+later\s+than|before|prior\s+to|by)\s+(?:the\s+)?(?P<day>{periods._DAY})", re.I)
_PUBLIC_FOR = re.compile(r"\b(?:been|be|being|existed\s+as|operating\s+as)\s+a\s+(?:listed\s+)?public\s+(?:limited\s+)?company\b[^.;]{0,40}\b(?:for|since|during)\b", re.I)


def _before_day(text: str) -> tuple[date, bool] | None:
    """(the day, whether the day itself counts) of 'incorporated on or before 31st March 1997'."""
    m = _INC_DAY.search(text or "")
    day = P.parse_tender_date(m.group("day")) or periods.parse_end(m.group("day")) if m else None
    return (day, not re.fullmatch(r"before|prior\s+to", m.group("cue"), re.I)) if day else None


def _became_public(ctx: Ctx) -> tuple[dict, dict, int, str, date] | None:
    """The day of the certificate of incorporation 'consequent upon conversion to public company', or of an incorporation as a public one."""
    for meta, pages in _identity_docs(ctx)["incorporation"]:
        for n, t in sorted(pages.items()):
            if re.search(r"conversion\s+(?:in)?to\s+(?:a\s+)?public", t, re.I):
                m = re.search(r"[Gg]iven\s+under[^\n]{0,80}?\bthis\s+(?P<day>[A-Za-z\-]+\s+day\s+of\s+[A-Za-z]+\s+[A-Za-z ]+)", t)
                day = P.words_date(m.group("day")) if m else None
                if day:
                    return meta, pages, n, m.group(0).strip(), day
    return None


def check_years_in_business(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> dict[str, Any]:
    text = crit.get("requirement") or ""
    asked = [a for a in periods.ages(text) if a["about"] != "trade"] or periods.ages(text)
    named = [a for a in asked if a["about"] == "age"] or asked  # years of existence before years nothing is said about
    most = min((a["years"] for a in named if a["limit"] == "max"), default=None)  # 'incorporated not more than 10 years before'
    rule = crit.get("numeric_rule") or {}
    min_years = max((a["years"] for a in named if a["limit"] == "min"), default=0.0) or (0.0 if named else float(
        rule.get("min_value") or 0) if re.search(r"year", f"{rule.get('unit')} {rule.get('metric')}", re.I) else 0.0)
    if not ctx.identity.get("incorporated"):
        check_legal_entity(ctx, crit, EvidenceBag("_scratch"))
    inc = ctx.identity.get("incorporated")
    ref, ref_how = P.reference_date(text, ctx.bid_date)
    if inc and not (min_years or most) and (day := _before_day(text)):
        for meta, pages in _identity_docs(ctx)["incorporation"] + _identity_docs(ctx)["pan"]:
            for n, t in pages.items():
                if d := next((d for d in P.incorporation_dates(t) if d["date"] == inc), None):
                    ev = bag.add_quote(meta, pages, d["quote"], page=n, extracted_by="pattern", fact=f"incorporated {inc.isoformat()}", supports="date of incorporation")
                    ok = inc <= day[0] if day[1] else inc < day[0]
                    return part(f"Incorporated {'on or ' if day[1] else ''}before {day[0]:%d.%m.%Y}", "years_in_business", MEETS if ok else DNM,
                                f"incorporated {inc.isoformat()}, {'' if ok else 'not '}{'on or ' if day[1] else ''}before {day[0].isoformat()}", [ev], noncompliance=None if ok else [ev])
    if inc and ref and min_years and (as_public := _PUBLIC_FOR.search(text)):  # 'a public limited company for not less than three years': since it became one
        got = _became_public(ctx)
        name = f"A public limited company for {min_years:g} years"
        if not got:
            return part(name, "years_in_business", UTV, "since when the company is a public limited one could not be read; its incorporation alone does not show it", gaps=["date of conversion into a public company"])
        meta, pages, n, quote, day = got
        ev = bag.add_quote(meta, pages, quote, page=n, extracted_by="pattern", fact=f"public limited company since {day.isoformat()}", supports=name)
        ok = P.years_before(ref, int(min_years)) >= day
        return part(name, "years_in_business", MEETS if ok else DNM, f"public limited company since {day.isoformat()}: {(ref - day).days / 365.25:.1f} years on the reference date ({ref_how}) {ref.isoformat()} "
                    f"({'>=' if ok else '<'} {min_years:g})", [ev], noncompliance=None if ok else [ev])
    if not inc or not ref or not (min_years or most):
        return part("Years in business", "years_in_business", UTV, "incorporation date, bid date or minimum years "
                    "not available")
    for meta, pages in _identity_docs(ctx)["incorporation"] + _identity_docs(ctx)["pan"]:
        for n, t in pages.items():
            for d in P.incorporation_dates(t):
                if d["date"] == inc:
                    ev = bag.add_quote(meta, pages, d["quote"], page=n, extracted_by="pattern",
                                       fact=f"incorporated {inc.isoformat()}", supports="years in business")
                    verdict, why = years_in_business(inc, ref, min_years, most)
                    why = why.replace("the bid date", f"the reference date ({ref_how})")
                    why += "; in existence since then" if verdict == MEETS else ""
                    if verdict == MEETS and (op := _OPERATING.search(text)) and not field_of_years(text):  # how it is read is said, not hidden
                        why += f"; '{op.group(0)}' is read as the age of the company"
                    if _BARE_EXPERIENCE.search(text) and not field_of_years(text):
                        why += "; the row names no field for the years of experience: read as the company's age"
                    return part("Years in business", "years_in_business", verdict, why, [ev],
                                noncompliance=[ev] if verdict == DNM else None)
    return part("Years in business", "years_in_business", UTV, "incorporation date not found on a page")


# the line of work a number of years is asked in: 'in the business of software development for the last three years'
_FIELD_YEARS = re.compile(
    r"\b(?:in\s+the\s+(?:business|field|domain|area)\s+of|engaged\s+in(?:\s+the\s+business\s+of)?|experience\s+(?:in|of)|presence\s+in)\s+(?:the\s+)?"
    r"(?P<a>[A-Za-z][\w /&,\-]{2,90}?)(?=\s*(?:,\s*)?(?:\b(?:for|since|during|over|as\s+on|of\s+at\s+least|with|offering)\b|[.;(]|$))|"
    r"\bin\s+the\s+(?P<b>[A-Za-z][\w /&\-]{2,60}?)\s+(?:sector|field|domain|industry|business)\b|"
    # 'in operation for at least three (3) years in Information Technology and Software Services'
    r"\byears?['’]?\s+(?:in|of)\s+(?!(?:operations?|existence|business|establishment|experience|incorporation|standing|service|registration|age|which|respect|the\s+(?:last|past))\b)"
    r"(?P<c>[A-Za-z][\w /&\-]{2,90}?)(?=\s*(?:\b(?:as\s+on|as\s+of|with|including|before|prior|preceding|from)\b|[.;,(]|$))", re.I)
_FIELD_NONE = re.compile(r"^\W*(?:same|similar|its|their|this|any|last|relevant|professional|(?:\d+|\w+)\s+years?)\b|\bIndia\b\W*$", re.I)
_SOFTWARE_WORK = re.compile(r"\bsoftware\b|\bERP\b|core\s+banking|\bCBS\b|application\s+development|web\s*-?\s*portal|website|mobile\s+app|"
                            r"information\s+technology|(?-i:\bIT\b)(?!\s+(?:may|is|was|has|had|shall|will|would|should|must|can|park|city|tower|building)\b)|\bITES\b|\bICT\b|e-?governance", re.I)
# a letterhead or address line names the client's or the bidder's own site, not a work: 'TO WHOMSOEVER IT MAY CONCERN', 'Website: www...', 'IT Park'
_LETTERHEAD = re.compile(r"\bwebsite\s*[:\-]|\bwww\.|https?:|@|to\s+whom(?:so)?ever|^\W*to\b[\s,.:]*$", re.I)
_DEVELOPING = re.compile(r"\bdevelop|\bdesign|\bcustomi[sz]|\bimplement", re.I)


def line_of_work(page: str, field: str) -> str | None:
    """The line of a client's paper that names work of the asked kind; for a field of development one that names making it, not only software."""
    for line in (x.strip() for x in page.splitlines()):
        if len(line) >= 12 and _SOFTWARE_WORK.search(line) and not _LETTERHEAD.search(line) and (not _DEVELOPING.search(field) or _DEVELOPING.search(line)):
            return line
    return None


MAX_FIELD_DOCS = 12


def field_of_years(text: str) -> str | None:
    """The line of work in which the condition asks for years ('software development'); None when only the company's age is asked."""
    if not re.search(r"\byears?\b", text or "", re.I):
        return None
    for m in _FIELD_YEARS.finditer(text or ""):
        field = " ".join((m.group("a") or m.group("b") or m.group("c")).split()).strip(" ,-")
        if not _FIELD_NONE.search(field) and re.search(r"\byears?\b", text[max(0, m.start() - 80):m.end() + 120], re.I):
            return field
    return None


def field_years_part(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> dict[str, Any] | None:
    """Years in a line of work (DECISIONS 8a): a client's dated paper shows since when it was done; the incorporation date does not.
    For software and IT the client papers in PMS can show it; for any other line of work nothing here reads it."""
    text = crit.get("requirement") or ""
    field = field_of_years(text)
    if not field or set(crit.get("check_types") or []) & {"similar_experience", "compliance_experience"}:
        return None  # the past-work check asks for the years itself
    from . import experience as X

    label, ref = f"Years in the line of work: {field[:80]}", P.reference_date(text, ctx.bid_date)[0]
    spans = periods.ages(text)
    n = math.ceil(next((a["years"] for a in spans if a["about"] == "trade"), spans[0]["years"] if spans else 0))
    gap = part(label, "years_in_business", UTV, f"not checked: the age of the company does not show {n or 'the'} years in {field[:80]}",
               gaps=[f"{n or 'the'} years in {field[:80]} not shown"], fixable=["the earliest work order or client certificate of this work"])
    gap["needs_review"] = [f"not checked: {n or 'the'} years in {field[:80]}"]
    if not n or not ref or not _SOFTWARE_WORK.search(field):
        return gap
    start = P.years_before(ref, n)
    docs = [(str(d.get("document_date") or ""), d, p) for p in ctx.projects() for d in p.get("documents") or []
            if str(d.get("document_date") or "9")[:10] <= start.isoformat() and PROOF_RANK.get(d.get("document_type"), 9) <= 4]
    docs.sort(key=lambda x: x[0], reverse=True)
    docs.sort(key=lambda x: PROOF_RANK.get(x[1].get("document_type"), 9) > 1)  # a client's certificate names the work and its date on one page
    for _, d, p in docs[:MAX_FIELD_DOCS]:
        try:
            meta, pages = ctx.doc(d["id"], pages="1-4", max_chars=7000)
        except PMSError:
            continue
        for page, t in sorted(pages.items()):
            days = [f for f in P.date_facts(t) + X.order_date_facts(t) if f["date"] <= start and f["role"] in ("award", "start", "document")]
            work = line_of_work(t, field)
            if not days or not work or (ctx.template_scan(d["id"]) or {}).get("level") == "template":
                continue
            meta.setdefault("client_name", p.get("client"))
            ids = [bag.add_quote(meta, pages, work[:300], page=page, extracted_by="pattern", fact=f"work of this kind for {p.get('client')}", supports=label),
                   bag.add_quote(meta, pages, days[0]["quote"], page=page, extracted_by="pattern", fact=f"dated {days[0]['date'].isoformat()}", supports=label)]
            if all(ids) and not any(e.get("doubtful") for e in bag.items if e["id"] in ids):  # a figure with two readings proves nothing: the next paper
                return part(label, "years_in_business", MEETS, f"a client's paper of {days[0]['date'].isoformat()} shows this work, {n} years or more before "
                            f"{ref.isoformat()}: {meta.get('file_name')}: '{' '.join(work.split())[:140]}'", ids)
    return gap


# ---------------------------------------------------------------- turnover

def check_turnover(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    requirement = crit.get("requirement") or ""
    per = _own_period(ctx, requirement, "turnover")
    window, how = per["fys"], per["problem"] or per["how"]
    ask = crit.get("_asked") or amounts.asked(requirement, "turnover", crit.get("numeric_rule"))
    parts = [not_checked(f"{x}", "turnover") for x in [*ask.open, *periods.left_over(requirement, per)]]
    if not ask.values:
        return _turnover_share_of_other_row(ctx, crit, bag) or \
            [part("Turnover", "turnover", UTV, "the turnover asked could not be read as a rupee figure" + (f": {'; '.join(ask.open)}" if ask.open else ""),
                  gaps=[f"not checked: {x}" for x in ask.open])]
    certs, doubts = [], []
    unread = []
    for d in ctx.company_docs_of("CA Certificate", "Financial Statement"):
        meta, pages = ctx.doc(d["id"])
        rows_found = False
        for n, text in pages.items():
            rows = [x for x in P.turnover_table(text) if not x.get("group") or re.search(r"consolidated|group", requirement, re.I)]
            if not rows:
                continue
            rows_found = True
            strict = re.search(r"audited|provisional", requirement, re.I)
            for x in [x for x in rows if x.get("doubt")]:
                doubts.append(f"FY {x['fy']} in {meta.get('file_name')}: '{x['doubt']}'")
            rows = [x for x in rows if not (strict and x.get("doubt"))]  # audited figures asked: a provisional one is none
            values, ev = {}, {}
            for r in rows:
                quote = r["quote"]
                eid = bag.add_quote(meta, pages, quote, page=n, extracted_by="pattern",
                                    fact=f"turnover FY {r['fy']}: ₹{r['amount']:,.0f}", supports=f"turnover FY {r['fy']}",
                                    values={"fy": r["fy"], "amount_inr": r["amount"]})
                if eid and r["fy"] not in values:
                    values[r["fy"]], ev[r["fy"]] = r["amount"], eid
            if values:
                certs.append({"name": meta.get("file_name"), "issued": own_paper.paper_day(d, pages),
                              "values": values, "ev": ev, "doc_type": d.get("document_type")})
            break
        if not rows_found and "CA Certificate" in str(d.get("document_type")):
            unread.append((d, meta, pages))
    if ctx.llm.enabled and unread and not any(set(window) <= set(c["values"]) for c in certs):
        for d, meta, pages in unread[:3]:  # LLM fallback only for CA certificates the patterns could not read
            got = _llm_turnover(ctx, crit, meta, pages, bag)
            if got:
                certs.append(got)
    in_time, late = yearly.before_the_bid(certs, ctx.bid_date)

    def judged(years: list[str]) -> dict[str, Any]:
        got = yearly.verdict(requirement, years, ask, in_time)
        said = {fy: [c["values"][fy] for c in in_time if fy in c["values"]] for fy in years}
        if got["verdict"] in (MEETS, DNM) and (apart := [fy for fy, v in said.items() if v and yearly.contradicts(min(v), max(v))]):
            ways = [yearly.verdict(requirement, years, ask, [{**c, "values": {fy: pick(said[fy]) if fy in apart else v for fy, v in c["values"].items()}} for c in in_time])["verdict"] for pick in (min, max)]
            if ways != [got["verdict"]] * 2:  # the answer hangs on which of two papers is right
                differ = "; ".join(f"FY {fy}: {', '.join(f'\u20b9{v / 1e5:,.2f} lakh' for v in dict.fromkeys(said[fy]))}" for fy in apart)
                got = {**got, "verdict": UTV, "noncompliance": [], "explanation": f"the papers on file disagree and the answer depends on it ({differ}). {got['explanation']}", "gaps": [*got["gaps"], "which of the figures is right"]}
        if late and got["verdict"] not in (MEETS, DNM):  # a paper dated after the bid shows the figure, but could not be in the bid
            more = yearly.verdict(requirement, years, ask, certs)
            if more["verdict"] in (MEETS, DNM, PARTIAL) or more["evidence_ids"] and not got["evidence_ids"]:
                names = "; ".join(f"{c['name']} (dated {c['issued'].isoformat()})" for c in late if set(c["ev"].values()) & set(more["evidence_ids"]))
                got = {**more, "verdict": PARTIAL if more["verdict"] == MEETS else more["verdict"]}
                if names and more["verdict"] != DNM:
                    got["explanation"] += f"; but only by a paper dated after the bid date {ctx.bid_date.isoformat()}: {names}"
                    got["fixable"] = [*got["fixable"], "a CA certificate dated on or before the bid date"]
        return got
    res = judged(window)
    by = "rule" if all(bag.items[int(i.split("/E")[1]) - 1]["extracted_by"] == "pattern" for i in res["evidence_ids"]) \
        else "rule+llm"
    mode = res.get("mode") or yearly.mode_of(requirement)
    named = " / ".join(dict.fromkeys(f"{'<=' if a.limit == 'max' else '>='} ₹{a.inr / 1e5:,.0f} lakh" for a in ask.values))
    label = f"{ {'average': 'Average', 'total': 'Total'}.get(mode.way, 'Annual')} turnover {named}{f', {mode.said}' if mode.way == 'some' else ''}, FY {', '.join(window)} ({how})"
    tp = part(label, "turnover", res["verdict"], res["explanation"], res["evidence_ids"], decided_by=by,
              gaps=res["gaps"], fixable=res["fixable"], noncompliance=res["noncompliance"], notes=res["notes"])
    if res.get("ask"):
        tp["needs_review"] = [res["ask"]]
    if res["verdict"] == MEETS and operating_revenue.ASKED.search(requirement):
        used = {fy: next((c["values"][fy] for c in certs if c["ev"].get(fy) in res["evidence_ids"]), 0.0) for fy in window}
        if same := operating_revenue.same_as_accounts(_fy_docs(ctx, ("Financial Statement",)), {fy: v for fy, v in used.items() if v}, bag) if all(used.values()) else []:
            tp["evidence_ids"] = list(dict.fromkeys([*tp["evidence_ids"], *same]))
            tp["explanation"] += f"; {operating_revenue.SHOWN}"
    if doubts:
        tp["needs_review"] = [*(tp.get("needs_review") or []), *(f"provisional or un-audited figure: {x}" for x in dict.fromkeys(doubts))]
    if per.get("assumed"):
        tp["explanation"] = f"Years {per['how']}. " + tp["explanation"]
    if per.get("not_yet_audited"):  # the year left out may have been audited by the bid date after all: say what
        alt = judged(per["unaudited_fys"])
        if alt["verdict"] != res["verdict"]:  # the verdict would be with it, for review
            line = (f"if FY {per['not_yet_audited']} was audited by the bid date (no audited statement for it dated by "
                    f"then is in PMS), FY {', '.join(per['unaudited_fys'])} give {alt['verdict']}: {alt['explanation']}")
            tp["notes"].append(line)
            tp["needs_review"] = list(tp.get("needs_review") or []) + [line]
    if per.get("problem"):
        ctx.bid_date_review(tp, "the financial years of the turnover condition could not be set")
    parts.insert(0, tp)
    segment = turnover_segment(requirement)
    if segment:
        parts.append(_turnover_segment(ctx, segment, bag,
                                       f"{requirement} {crit.get('evidence_required') or ''}"))
    return parts


_SEGMENT = re.compile(r"\bturnover\s+(?:of|from|in)\s+(?:the\s+)?((?:related|similar|relevant)\s+(?:services|works?|"
                      r"business|activities)|[A-Za-z/&\- ]{2,40}?\s+(?:services|works?|business|activities|projects|"
                      r"solutions))\b|\bfrom\s+((?:IT|ITeS|software|IT\s*/\s*Software|IT\s*/\s*ITeS)[\w /&-]*?)"
                      r"(?:\s+services|\s+business)?\s*[.;,]?$", re.I)
_SEGMENT_FROM = re.compile(r"\bturnover\b[^.;]{0,120}?\bfrom\s+((?:IT|ITeS|software|information\s+technology|"
                           r"application\s+(?:software\s+)?development|e-?governance|system\s+integration)"
                           r"[A-Za-z/&\- ]{0,60}?)(?=\s*(?:work|works|services|projects|business|activities|"
                           r"in\s+the\s+last|during|in\s+India|for\s+the|over\s+the|of\s+the\s+last|\(|[.;,]|$))",
                           re.I)
_SOFTWARE_SEGMENT = re.compile(r"\b(?:IT|ITeS|software|computer|e-?governance|information\s+technology|system\s+"
                               r"integration)\b", re.I)


# 'exclusively from their Indian operations': total turnover includes work done abroad, so it does not show this alone
_INDIA_ONLY = re.compile(r"\b(?:exclusively|only|solely)\s+(?:from|through|in)\s+(?:their|its|the|the\s+bidder'?s?)?\s*(?:"
                         r"(?:Indian|domestic)\s+(?:operations?|business)|operations?\s+(?:in|within)\s+India)|\bturnover\b"
                         r"[^.;]{0,80}?\bfrom\s+(?:their|its)?\s*(?:Indian\s+operations?|operations?\s+(?:in|within)\s+India)",
                         re.I)


# any 'from X' (or 'in X', 'the X turnover') that says where the money must come from, however far from the amount it stands
_MONEY = r"\b(?:turnover|turn\s+over|revenues?|profit\w*|PAT)\b"
_MONEY_FROM = re.compile(_MONEY + r"[^.;]*?\bfrom\s+(?:the\s+|their\s+|its\s+|such\s+)?(?P<x>[A-Za-z][\w/&\- ]{2,80}?)(?=\s*(?:[.,;]|$|\b(?:in\s+the\s+last|in\s+last|"
                         r"during|for\s+the|for\s+last|over\s+the|of\s+the\s+last|in\s+each|in\s+any|as\s+per|including|as\s+on|should|shall|must)\b))", re.I)
_MONEY_IN = re.compile(_MONEY + r"[^.;]*?(?:crores?|cr\b|lakhs?|lacs?|\d)\s*(?:and\s+above\s+|or\s+more\s+)?(?:in|from|through)\s+(?:the\s+)?(?P<x>(?!last|past|each|any|"
                       r"every|india\b|FY|F\.Y|financial|preceding|previous|two|three|five|respective)[A-Za-z][\w/&\- ]{2,60}?)(?=\s*(?:[.,;]|$|\b(?:in|during|for|over|as)\b))", re.I)
_MONEY_KIND = re.compile(r"\bannual\s+(?P<x>(?!average|total|gross|net|financial|minimum|sales|aggregate|turn)[a-z][\w\-]{2,30})\s+turnover\b", re.I)
_MONEY_WHOLE = re.compile(r"^(?:all|any|total|overall|whole|business|core)\s+(?:sources|operations?|business|activities)|^(?:operations?|audited|financial|FY|the\s+year|"
                          r"statutory|practi[cs]ing|chartered|CA|registered|commencement|and|or|\w+\s+20\d\d)\b|\b(?:years?|statements?|certificates?|accounts?|sheets?)\b", re.I)


def money_scope(requirement: str) -> str | None:
    """Where turnover or profit must come from ('Information Technology and Software Services', 'India operations'); None when the
    whole company's figure is asked."""
    text = re.sub(r"\([^()]*\)", " ", requirement or "")
    text = re.sub(r"\b(Rs|INR|No|approx|Cr)\.\s*", r"\1 ", re.sub(r"(\d)\.(\d)", r"\1\2", text), flags=re.I)
    text = re.sub(r",?\s*(?:namely|i\.?e\.?)?,?\s*(?:FY|F\.Y\.?)?\s*(?:20\d\d\s*[-–]\s*(?:20)?\d\d)(?:\s*(?:,|and|&|to)\s*(?:FY\s*)?(?:20\d\d\s*[-–]\s*(?:20)?\d\d))*,?", " ", text)
    for rx in (_MONEY_FROM, _MONEY_IN, _MONEY_KIND):
        for m in rx.finditer(" ".join(text.split())):
            x = m.group("x").strip(" ,-")
            if not _MONEY_WHOLE.search(x):
                return "Indian operations" if re.fullmatch(r"(?:India|Indian|domestic)\s+(?:operations?|business)", x, re.I) else x
    return None


def turnover_segment(requirement: str) -> str | None:
    """The business segment the turnover must come from ('from IT/Software services', 'of related services')."""
    if _INDIA_ONLY.search(requirement or ""):
        return "Indian operations"
    m = _SEGMENT.search((requirement or "").strip())
    if m:
        return (m.group(1) or m.group(2) or "").strip()
    text = re.sub(r"\b(Rs|INR|No|approx)\.\s*", r"\1 ", requirement or "", flags=re.I)  # 'Rs. 40 Crore' is no sentence end
    m = _SEGMENT_FROM.search(text)  # 'turnover ... from IT/ITeS/Application Development Work in the last'
    return " ".join(m.group(1).split()).strip(" /,") if m else money_scope(requirement)


def _turnover_segment(ctx: Ctx, segment: str, bag: EvidenceBag, requirement: str = "") -> dict[str, Any]:
    """The segment the turnover must come from. For an IT/software segment the MoA's object clause is the proof the
    tenders name; for any other segment ('related services' of a housekeeping tender, 'civil works' ...) PMS has
    only total turnover, so the part cannot be shown."""
    name = f"Turnover is from {segment}" + ("" if re.search(r"services|works?|business", segment, re.I) else " services")
    if segment == "Indian operations":
        return part("Turnover is from Indian operations only", "turnover", UTV, "the CA certificates and audited statements in "
                    "PMS give total turnover; none of them states how much of it was earned in India",
                    gaps=["turnover from Indian operations not stated separately"],
                    fixable=["CA certificate stating the turnover from Indian operations for each year asked"])
    if not _SOFTWARE_SEGMENT.search(segment):
        scope = (ctx.tender or {}).get("title") or "this tender"
        return part(name, "turnover", UTV, f"the CA certificates give total turnover only; no turnover from {segment} "
                    f"(this tender: {scope[:90]}) is shown in PMS", gaps=[f"turnover from {segment} not shown"],
                    fixable=[f"CA certificate stating turnover from {segment}, if any"])
    if not re.search(r"memorandum|\bMoA\b|object\s+clause|articles\s+of\s+association", requirement, re.I):
        return part(name, "turnover", UTV, "the CA certificates in PMS give total turnover only; the tender asks "
                    f"for turnover from {segment}, which no document in PMS separates", gaps=[f"turnover from {segment} "
                    "not separated"], fixable=[f"statutory auditor / CA certificate stating turnover from {segment}"])
    for d in ctx.company_docs_of("Memorandum of Association"):
        meta, pages = ctx.doc(d["id"], max_chars=20000)
        for n, text in sorted(pages.items()):
            m = re.search(r"(?:^|\n)\s*\d+\.\s*To\s+(?:engage|carry)[^\n]*(?:\n[^\n]*){0,2}", text, re.I)
            if m and re.search(r"software", m.group(0), re.I):
                ev = bag.add_quote(meta, pages, m.group(0).strip(), page=n, extracted_by="pattern",
                                   fact="MoA main object: software business", supports=name)
                if ev:
                    return part(name, "turnover", MEETS, "the MoA's main object is software business (the tender "
                                "names the MoA as the proof); the CA certificates do not split turnover by segment",
                                [ev], notes=["CA certificates give total turnover, not a segment split"])
    return part(name, "turnover", UTV, "no MoA object clause or CA segment split showing software services found",
                gaps=["turnover by segment not evidenced"], fixable=["CA certificate stating IT/software turnover, or "
                                                                     "the MoA object clause"])


def _llm_turnover(ctx: Ctx, crit: dict, meta: dict, pages: dict[int, str], bag: EvidenceBag) -> dict | None:
    text = "\n\n".join(f"=== Page {n} ===\n{t[:6000]}" for n, t in sorted(pages.items()))
    got = ctx.llm.json_call(
        "extract_turnover",
        "You read a Chartered Accountant certificate or financial statement and list the annual turnover per "
        "financial year exactly as printed. Reply with JSON {\"rows\": [{\"fy\": \"2022-23\", \"amount_inr\": "
        "123456.0, \"quote\": \"<verbatim text from the page that shows the year and the amount>\", \"page\": 1}]}. "
        "Use only figures labelled turnover / revenue from operations. No rows if none are printed.",
        f"Document: {meta.get('file_name')}\n\n{text}", max_tokens=1200, section=crit.get("id"))
    if not got:
        return None
    values, ev = {}, {}
    for r in got.get("rows") or []:
        m = re.match(r"(20\d{2})\s*[-–]\s*(?:20)?(\d{2})", str(r.get("fy") or ""))
        try:
            amount = float(r.get("amount_inr"))
        except (TypeError, ValueError):
            continue
        if not m or not P.fy_start(m.group(1), m.group(2)):
            continue
        fy = P.fy_label(int(m.group(1)))
        eid = bag.add_quote(meta, pages, str(r.get("quote") or ""), page=r.get("page"), extracted_by="llm",
                            fact=f"turnover FY {fy}: ₹{amount:,.0f}", supports=f"turnover FY {fy}",
                            values={"fy": fy, "amount_inr": amount})
        if eid and fy not in values:
            values[fy], ev[fy] = amount, eid
    if not values:
        return None
    return {"name": meta.get("file_name"), "issued": None, "values": values, "ev": ev}


# ---------------------------------------------------------------- net worth, audited financial documents

def _fy_docs(ctx: Ctx, types: tuple[str, ...]) -> list[tuple[dict, dict, dict[int, str]]]:
    out = []
    for d in ctx.company_docs_of(*types):
        meta, pages = ctx.doc(d["id"], max_chars=60000)
        out.append((d, meta, pages))
    return sorted(out, key=lambda x: bool(own_paper.dated_after(x[0], ctx.bid_date, x[2])))  # papers that existed on the bid date first


def _yearly_demands(req: str, thing: str, rule: dict | None, ask: amounts.Asked) -> list[yearly.Demand]:
    """Every amount the condition asks of one figure, each with its own way of counting the years (yearly.confirm tests them all)."""
    said = amounts.clause(req, thing)
    own = amounts.asked(said, thing, rule)
    if {a.inr for a in own.values} != {a.inr for a in ask.values}:  # the clause does not hold the same amounts: the way of the whole text for all of them
        way = yearly.mode_of(req) if len(ask.values) == 1 else yearly.Mode("open")  # several amounts whose own words are not found: decided only when every year agrees
        return [yearly.Demand(a.inr, way, a.limit == "max") for a in ask.values]
    out = yearly.demands(said, own)
    return out if thing == "profit" else [yearly.Demand(d.need, yearly.Mode("plain"), d.most, d.question) if d.mode.way == "either" else d for d in out]  # 'total net worth': never added up over years


def _loss_fails(mode: yearly.Mode, years: int, losses: int) -> bool:
    """Do these years with a loss fail every positive amount, whatever it is and whatever the other years show?"""
    return losses > (years - mode.n if mode.way == "some" else years - 1 if mode.way in ("open", "average", "total") else 0)


def _net_worth_over_the_years(ask: amounts.Asked, lowest: float | None, mode: yearly.Mode, window: list[str], found: dict[str, tuple[float, str]], summed: dict[str, list[str]],
                              missing: list[str], label: str, shown: str, ids: list[str], unsaid_period: bool) -> dict[str, Any]:
    """'an average net worth of Rs 5 crore over the last three years': one figure of all the years; a year PMS does not hold leaves it open."""
    label = label.replace("Net worth", f"{mode.way.capitalize()} net worth", 1)
    if missing:
        return part(label, "net_worth", UTV, f"net worth {shown}; the {mode.way} is not worked out without FY {', '.join(missing)}, not in PMS", ids,
                    gaps=[f"net worth for FY {', '.join(missing)} not in PMS"], fixable=[f"CA net-worth certificate for FY {', '.join(missing)}"])
    whole = sum(v for v, _ in found.values()) / (len(window) if mode.way == "average" else 1)
    says = f"{mode.way} net worth \u20b9{whole / 1e7:,.2f} Cr ({shown})"
    if whole >= ask.highest if ask.highest else whole > 0:
        return part(label, "net_worth", MEETS, says, ids)
    why = f"the condition names several amounts ({', '.join(a.text for a in ask.values)}) and which one applies is open" if lowest and whole >= lowest else \
        "the condition names no years" if unsaid_period else "a year is added up from the balance sheet; no certified figure is in PMS" if summed else ""
    if why:
        return part(label, "net_worth", UTV, f"{says}; {why}", ids, gaps=[why])
    return part(label, "net_worth", DNM, f"{says}: not above the minimum", ids, noncompliance=[e for _, e in found.values()])


def check_net_worth(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    """Positive (or minimum) net worth for the named years / as on a date, from CA net-worth certificates and
    certificate tables; 'not under insolvency / liquidation' is a declaration, i.e. an action."""
    req = crit.get("requirement") or ""
    per = _own_period(ctx, req, "net_worth")
    window, how = per["fys"], per["how"]
    ref = per["ref"]
    if not window and ref and not per["problem"]:
        start = ref.year - 1 if (ref.month, ref.day) <= (3, 31) else ref.year
        window, how = [P.fy_label(start)], f"as on {ref.isoformat()}"
    if not window and not per["problem"]:
        per = fy_period(ctx, req, "last three financial years")  # the default; audited when the row says so
        window, how = per["fys"], per["how"]
    if not window:
        p = part("Net worth", "net_worth", UTV, f"the financial years could not be set: {per['problem'] or per['how']}",
                 gaps=["financial years for the net-worth condition not determined"])
        return [ctx.bid_date_review(p, "the financial years of the net-worth condition could not be set")]
    ask = amounts.asked(req, "net_worth", crit.get("numeric_rule"))
    minimum = ask.highest or 0.0
    found: dict[str, tuple[float, str]] = {}
    summed: dict[str, list[str]] = {}  # a year whose net worth is added up from the balance sheet: the quotes of its other figures
    have = [((bool(own_paper.dated_after(d, ctx.bid_date, pages)), bool(f.get("computed"))), f, meta, pages, n)
            for d, meta, pages in _fy_docs(ctx, ("CA Certificate", "Financial Statement")) for n, t in sorted(pages.items()) for f in P.net_worth_facts(t) if f["fy"] in window]
    for _, f, meta, pages, n in sorted(have, key=lambda x: x[0]):  # a paper of the bid date before a later one, a printed net worth before a sum
        if f["fy"] in found:
            continue
        say = f"net worth FY {f['fy']}: ₹{f['amount']:,.0f}" + (f" ({f['computed']})" if f.get("computed") else "")
        ids = [bag.add_quote(meta, pages, q, page=n, extracted_by="pattern", fact=say, supports="net worth", values={"fy": f["fy"], "amount_inr": f["amount"]})
               for q in [f.get("raw_quote") or f["quote"], *(f.get("more_quotes") or [])]]
        if all(ids):
            found[f["fy"]] = (f["amount"], ids[0])
            if f.get("computed"):
                summed[f["fy"]] = ids[1:]
    label = f"Net worth {f'({ask.open[0]})' if ask.open and not minimum else 'positive' if not minimum else f'>= ₹{minimum / 1e5:,.0f} lakh'} for FY {', '.join(window)} ({how})"
    parts = []
    missing = [fy for fy in window if fy not in found]
    low = [fy for fy, (v, _) in found.items() if (v < minimum if minimum else v <= 0)]
    ids = [e for _, e in found.values()] + [i for x in summed.values() for i in x]
    shown = ", ".join(f"{fy}: ₹{v / 1e7:,.2f} Cr" for fy, (v, _) in sorted(found.items()))
    if summed:
        shown += f"; FY {', '.join(sorted(summed))} added up as share capital plus reserves and surplus of the audited balance sheet"
    wanted = _yearly_demands(req, "net_worth", crit.get("numeric_rule"), ask)
    mode = next((d.mode for d in wanted if d.need == minimum and not d.most), yearly.mode_of(amounts.clause(req, "net_worth")))
    lowest = min((d.need for d in wanted if d.need and d.mode == mode and not d.most), default=None)  # several amounts counted alike are lots; counted differently they are all asked
    unread = bool(ask.open) and not minimum
    settled = False
    if unread and found and not _loss_fails(mode, len(window), len(low)):  # an amount nobody could read is never 'above zero', in whichever year
        parts.append(part(label, "net_worth", UTV, f"net worth {shown}; not checked against the amount asked: {'; '.join(ask.open)}", ids, gaps=[f"not checked: {x}" for x in ask.open]))
        low, missing, settled = [], [], True
    elif mode.way in ("average", "total") and found and not unread:
        parts.append(_net_worth_over_the_years(ask, lowest, mode, window, found, summed, missing, label, shown, ids, str(how).startswith("no period stated")))
        low, missing, settled = [], [], True
    elif (low or missing) and found and mode.way == "some" and len(window) - len(low) - len(missing) >= mode.n:  # 'positive in two years out of the last three'
        parts.append(part(label.replace(" for FY", f" {mode.said}, FY", 1), "net_worth", MEETS, f"net worth {shown}: {len(window) - len(low) - len(missing)} of {len(window)} years, {mode.n} needed", ids))
        low, missing, settled = [], [], True
    good = len(window) - len(low) - len(missing)
    if low and missing and mode.way == "some" and good < mode.n <= good + len(missing):  # a year PMS does not hold may be the one that is needed: missing proof, no refusal
        parts.append(part(label.replace(" for FY", f" {mode.said}, FY", 1), "net_worth", PARTIAL if good else UTV, f"net worth {shown}: {good} of the {mode.n} years needed; FY {', '.join(missing)} not in PMS", ids,
                          gaps=[f"net worth for FY {', '.join(missing)} not in PMS"], fixable=[f"CA net-worth certificate for FY {', '.join(missing)}"]))
        low, missing, settled = [], [], True
    if low and mode.way == "open" and len(low) < len(window):  # 'not less than X in any of the last three years': every year, or one of them
        parts.append(part(label, "net_worth", UTV, f"the condition does not say whether one year is enough: net worth {shown}; not above the minimum in FY {', '.join(low)}", ids, gaps=["whether every year or one of them must reach the net worth"]))
        parts[-1]["actions"] = ["ask the authority whether one of the years is enough"]
        low, missing, settled = [], [], True
    lots = low and lowest is not None and lowest < minimum and all(found[fy][0] >= lowest for fy in low)
    if settled:
        pass
    elif lots:
        parts.append(part(label, "net_worth", UTV, f"the condition names several amounts ({', '.join(a.text for a in ask.values)}) and which one applies is open; net worth {shown}", ids))
    elif low and minimum and set(low) <= set(summed):  # a sum of two lines is near the net worth, not the certified figure: no refusal on it
        parts.append(part(label, "net_worth", UTV, f"net worth {shown}: below the minimum in FY {', '.join(low)} by that sum; no certified figure is in PMS", ids, gaps=["certified net worth not in PMS"]))
    elif low and per.get("assumed") and str(how).startswith("no period stated") and window[-1] not in low:  # nobody said which years count: a year the tender may not mean refuses nobody
        parts.append(part(label, "net_worth", UTV, f"the condition names no year; net worth {shown}: enough in FY {window[-1]}, not above the minimum in FY {', '.join(low)}", ids,
                          gaps=["which year the net worth is asked for is not stated"]))
    elif low:
        parts.append(part(label, "net_worth", DNM, f"net worth not above the minimum in FY {', '.join(low)} ({shown})",
                          ids, noncompliance=[found[fy][1] for fy in low]))
    elif not found:
        parts.append(part(label, "net_worth", UTV, "no net-worth figure for these years in PMS",
                          gaps=[f"net worth for FY {', '.join(window)} not in PMS"], fixable=["CA net-worth certificate"]))
    elif missing:
        parts.append(part(label, "net_worth", PARTIAL, f"net worth shown for FY {', '.join(found)} ({shown}); FY "
                          f"{', '.join(missing)} not in PMS", ids, fixable=[f"CA net-worth certificate for FY "
                                                                             f"{', '.join(missing)}"]))
    else:
        parts.append(part(label, "net_worth", MEETS, f"net worth {shown}", ids))
    others: dict[str, list[float]] = {}
    for (late, computed), f, *_ in have:
        if not late and not computed and f["fy"] in found and f["fy"] not in summed and yearly.contradicts(f["amount"], found[f["fy"]][0]):
            others.setdefault(f["fy"], []).append(f["amount"])
    yearly.confirm(parts[-1], wanted, {fy: v for fy, (v, _) in found.items()}, others, window,
                   may_refuse=not summed and not str(how).startswith("no period stated"))
    if per.get("assumed"):
        parts[-1]["explanation"] = f"Years {per['how']}. " + parts[-1]["explanation"]
    parts += [not_checked(x, "net_worth") for x in [*(ask.open if minimum else ()), *periods.left_over(req, per)]]
    er = re.search(r"(?:not|never)\s+(?:have\s+|be(?:en)?\s+)?erod\w*\s+(?:by\s+)?(?:more\s+than|beyond|over)\s+(\d+(?:\.\d+)?)\s*%",
                   req, re.I)
    if er:  # 'should not have eroded by more than 30%': year-on-year fall of net worth, from the same figures
        limit = float(er.group(1))
        name = f"Net worth not eroded by more than {er.group(1)}% (FY {', '.join(window)})"
        years = [fy for fy in window if fy in found]
        drops = [(a, b, (found[a][0] - found[b][0]) / found[a][0] * 100) for a, b in zip(years, years[1:])
                 if found[a][0] > 0]
        worst = max(drops, key=lambda x: x[2], default=None)
        ids_er = [found[fy][1] for fy in years]
        if worst and worst[2] > limit:
            parts.append(part(name, "net_worth", DNM, f"net worth fell {worst[2]:.1f}% from FY {worst[0]} to FY "
                              f"{worst[1]} ({shown})", ids_er, noncompliance=[found[worst[1]][1]]))
        elif len(years) == len(window) and len(window) >= 2:
            fall = f"largest fall {worst[2]:.1f}%" if worst and worst[2] > 0 else "no fall"
            parts.append(part(name, "net_worth", MEETS, f"{fall} between consecutive years ({shown})", ids_er))
        else:
            parts.append(part(name, "net_worth", UTV, "net worth not shown for every year, so erosion cannot be "
                              "computed", ids_er, gaps=["net worth per year incomplete for the erosion condition"]))
    if re.search(r"insolven|liquidat|bankrupt|winding\s+up", req, re.I):
        p = part("Not under insolvency or liquidation", "declaration", UTV, "a declaration: PMS cannot prove it",
                 decided_by="rule")
        p["formality"] = True
        p["actions"] = ["declaration that the company is not under insolvency or liquidation proceedings"]
        parts.append(p)
    return parts


_SOURCE_RANK = {"Financial Statement": 0, "CA Certificate": 1}


def audited_by_bid(ctx: Ctx) -> set[str]:
    """Financial years whose audited statement in PMS is dated on or before the bid date (the PMS document date; the
    year from the file name or the statement's own 'year ended 31 March' line in the PMS record)."""
    out: set[str] = set()
    if not ctx.bid_date:
        return out
    for d in ctx.company_docs_of("Financial Statement"):
        name = str(d.get("file_name") or "")
        if re.search(r"provisional|un-?audited|draft", name, re.I):
            continue
        y = P.statement_year(" ".join(str(x) for x in d.get("key_lines") or []))
        fys = {y["fy"]} if y else {P.fy_label(st) for m in P.FY.finditer(name) if (st := P.fy_start(m.group(1),
                                                                                                    m.group(2)))}
        for fy in fys:
            ended = date(int(fy[:4]) + 1, 3, 31)
            # the statement's date: the PMS document date, else the date it is signed on ('Dated : 20/09/2023'); a
            # date on or before the year's end is not an audit date
            dates = [P.parse_date(str(d.get("issue_date") or ""))] + [
                P.parse_tender_date(str(f.get("date") or "")) for f in d.get("dates_found") or []
                if re.search(r"\bDated?\s*[:\-]", str(f.get("context") or ""), re.I)]
            if not any(x and x > ended for x in dates) and ended < ctx.bid_date:  # else the day on the page itself: 'Nagpur, dated the 9th of April 2024'
                try:
                    dates.append(own_paper.paper_day(d, ctx.doc(d["id"])[1]))
                except PMSError:  # the paper cannot be read: its date stays unknown
                    pass
            signed = sorted(x for x in dates if x and x > ended)
            if signed and signed[0] <= ctx.bid_date:
                out.add(fy)
    return out


def _flag_assumed_audit(ctx: Ctx, req: str, per: dict[str, Any]) -> None:
    """'Audited' years whose latest year ended three to six months before the bid date, with no audited statement
    dated by the bid date in PMS: counted on the common audit timetable, and said so."""
    if not ctx.bid_date or not per.get("fys") or not P.says_audited(req):
        return
    last = max(per["fys"])
    end_year = int(last[:4]) + 1
    if P.audit_assumed(end_year, ctx.bid_date) and last not in audited_by_bid(ctx):
        per["how"] = (f"{per.get('how') or ''}; FY {last} ended less than six months before the bid date and no "
                      "audited statement dated by then is in PMS: its audit by the bid date is assumed").strip("; ")


def fy_period(ctx: Ctx, req: str, p_default: str | None = "last three financial years") -> dict[str, Any]:
    """The shared period resolver for financial checks; 'last three financial years' only when the requirement names
    no period at all (said so). Audited years ('last three audited financial years') are the years that could be
    audited by the bid date, a just-ended year only when PMS holds its audited statement dated by then."""
    def resolve(text: str, audited: bool | None) -> dict[str, Any]:
        got = P.period(text, ctx.bid_date, financial=True, audited=audited)
        if got.get("not_yet_audited") and got["not_yet_audited"] in audited_by_bid(ctx):
            got = P.period(text, ctx.bid_date, financial=True, audited=audited, audited_fys={got["not_yet_audited"]})
        return got
    per = resolve(req, None)
    _flag_assumed_audit(ctx, req, per)
    if not per["fys"] and not per["problem"] and per["kind"] is None and p_default:
        per = resolve(p_default, P.says_audited(req))
        if per["fys"]:
            per["how"] = f"no period stated; {per['how']}"
            per["assumed"] = True
    return per


def _own_period(ctx: Ctx, req: str, thing: str) -> dict[str, Any]:
    """The period of the clause that speaks of ``thing`` ('... and a net worth of Rs X as on 31.03.2026'), else that of the whole row."""
    clause = amounts.clause(req, thing)
    per = fy_period(ctx, clause, None) if clause != req else None
    return per if per and (per["kind"] or per["ref"] or per["problem"]) else fy_period(ctx, req, None)


def profit_scope_parts(crit: dict[str, Any]) -> list[dict[str, Any]]:
    """'profit from the India operations': the accounts in PMS state the profit of the whole company."""
    text = crit.get("requirement") or ""
    m = re.search(r"\bprofit\w*\b.*", text, re.I | re.S)
    scope = money_scope(m.group(0)) if m else None
    if not scope:
        return []
    p = part(f"Profit is from {scope}", "profit", UTV, f"the audited statements and CA certificates in PMS give the profit of the whole company; none states the profit "
             f"from {scope}", gaps=[f"profit from {scope} not stated separately"], fixable=[f"CA certificate stating the profit from {scope}"])
    p["needs_review"] = [f"not checked: profit from {scope}"]
    return [p]


def check_profit(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    """Net profit after tax (PAT) in every financial year asked for, from audited statements of profit and loss or a
    CA certificate, quoted per year. Turnover and net worth never prove profit; profit before tax is shown as PBT and
    never used as PAT. A quoted loss (or PAT not above a stated minimum) is positive non-compliance; a missing year
    is Partially Meets naming the year."""
    req = crit.get("requirement") or ""
    per = fy_period(ctx, req)
    window = per["fys"]
    ask = amounts.asked(req, "profit", crit.get("numeric_rule"))
    minimum = ask.highest or 0.0
    wanted = _yearly_demands(req, "profit", crit.get("numeric_rule"), ask)
    mode = next((d.mode for d in wanted if d.need == minimum and not d.most), yearly.mode_of(req))
    left = [not_checked(x, "profit") for x in [*ask.open, *periods.left_over(req, per)]]
    cond = "above ₹0 (a profit)" if not minimum else f">= ₹{minimum / 1e5:,.0f} lakh"
    label = f"Net profit after tax {cond} in each of FY {', '.join(window) or '(not determined)'} ({per['how']})"
    if not window:
        p = part(label, "profit", UTV, f"the financial years could not be set: {per['problem'] or per['how']}",
                 gaps=["financial years for the profit condition not determined"])
        return [ctx.bid_date_review(p, "the financial years of the profit condition could not be set")]
    pat: dict[str, list[tuple[int, float, str, dict]]] = {}
    pbt: dict[str, list[tuple[float, str, dict]]] = {}
    docs = sorted(_fy_docs(ctx, ("Financial Statement", "CA Certificate")),
                  key=lambda x: (bool(own_paper.dated_after(x[0], ctx.bid_date, x[2])), _SOURCE_RANK.get(next(
                      (k for k in _SOURCE_RANK if k in str(x[0].get("document_type"))), ""), 2)))
    for d, meta, pages in docs:
        rank = (2 if own_paper.dated_after(d, ctx.bid_date, pages) else 0) + (0 if "Financial Statement" in str(d.get("document_type")) else 1)
        for n, t in sorted(pages.items()):
            facts = [f for f in P.profit_facts(t) if f["fy"] in window]
            if not facts:
                continue
            header_ids: dict[str, str | None] = {}
            for f in facts:
                if f["header_quote"] not in header_ids:
                    header_ids[f["header_quote"]] = bag.add_quote(
                        meta, pages, f["header_quote"], page=n, extracted_by="pattern",
                        fact="column / row years of the profit table", supports="profit years")
                eid = bag.add_quote(meta, pages, f["quote"], page=n, extracted_by="pattern",
                                    fact=f"{'net profit after tax' if f['kind'] == 'PAT' else 'profit BEFORE tax (PBT)'} "
                                         f"FY {f['fy']}: ₹{f['amount']:,.0f} (printed {f['printed']}, unit {f['unit']})",
                                    supports=f"{f['kind']} FY {f['fy']}",
                                    values={"fy": f["fy"], "amount_inr": f["amount"], "kind": f["kind"]})
                if not eid:
                    continue
                ids = [eid] + ([header_ids[f["header_quote"]]] if header_ids[f["header_quote"]] else [])
                if f["kind"] == "PAT":
                    pat.setdefault(f["fy"], []).append((rank, f["amount"], ids, meta))
                else:
                    pbt.setdefault(f["fy"], []).append((f["amount"], ids, meta))
    chosen = {fy: sorted(v, key=lambda x: x[0])[0] for fy, v in pat.items()}
    review = []
    for fy, v in pat.items():
        if len(v) > 1 and (max(a for _, a, _, _ in v) - min(a for _, a, _, _ in v)) > 0.02 * max(abs(a) for _, a, _, _ in v):
            review.append(f"PAT for FY {fy} differs between sources: " + "; ".join(
                f"₹{a:,.0f} ({m_.get('file_name')})" for _, a, _, m_ in v) + "; the audited statement is used")
    shown = "; ".join(f"FY {fy}: ₹{chosen[fy][1] / 1e7:,.2f} Cr ({chosen[fy][3].get('file_name')})"
                      for fy in window if fy in chosen)
    missing = [fy for fy in window if fy not in chosen]
    pbt_only = [fy for fy in missing if fy in pbt]
    ids = [i for fy in window if fy in chosen for i in chosen[fy][2]]
    def short(v: float) -> bool:
        return v < minimum if minimum else v <= 0
    low = [fy for fy in window if fy in chosen and short(chosen[fy][1])]
    others = {fy: more for fy, v in pat.items() if (more := [a for rank, a, _, _ in v if rank < 2 and yearly.contradicts(a, chosen[fy][1])])}

    def done(p: dict[str, Any]) -> list[dict[str, Any]]:
        yearly.confirm(p, wanted, {fy: chosen[fy][1] for fy in window if fy in chosen}, others, window, may_refuse=True)
        if per.get("assumed"):
            p["explanation"] = f"Years {per['how']}. " + p["explanation"]
        return [p] + left
    notes = [f"FY {fy}: only profit before tax is shown (₹{pbt[fy][0][0]:,.0f}, {pbt[fy][0][2].get('file_name')}); "
             "PBT is not net profit after tax" for fy in pbt_only]
    if mode.way in ("total", "average") and minimum and chosen:  # 'a cumulative net profit of Rs 15 crore over the last three years'
        got = sum(chosen[fy][1] for fy in window if fy in chosen) / (len(window) if mode.way == "average" else 1)
        what = f"{mode.way} net profit after tax ₹{got / 1e7:,.2f} Cr, ₹{minimum / 1e7:,.2f} Cr asked: {shown}"
        p = part(label.replace("in each of FY", f"({mode.said}) FY"), "profit", UTV if missing else MEETS if got >= minimum else DNM, what + (f"; FY {', '.join(missing)} not in PMS" if missing else ""), ids,
                 noncompliance=ids if not missing and got < minimum else None, notes=notes, gaps=[f"net profit after tax for FY {', '.join(missing)} not in PMS"] if missing else [])
        return done(p)
    if ask.open and not minimum and chosen and not _loss_fails(mode, len(window), len(low)):  # an amount nobody could read is never 'above zero'
        p = part(label.replace(cond, f"({ask.open[0]})"), "profit", UTV, f"net profit after tax {shown}; not checked against the amount asked: {'; '.join(ask.open)}", ids, gaps=[f"not checked: {x}" for x in ask.open], notes=notes)
        return done(p)
    need = mode.n if mode.way == "some" else None
    unsaid_any = mode.way == "open"
    if need and need < len(window):  # 'profit in at least 2 of the last 3 years'
        good = [fy for fy in window if fy in chosen and not short(chosen[fy][1])]
        label = label.replace("in each of FY", f"in at least {need} of FY")
        if len(good) >= need:
            p = part(label, "profit", MEETS, f"net profit after tax above {'₹0' if not minimum else f'₹{minimum:,.0f}'} "
                     f"in {len(good)} of {len(window)} years (needed {need}): {shown}",
                     [i for fy in good for i in chosen[fy][2]], notes=notes)
        elif len(good) + len(missing) < need:
            p = part(label, "profit", DNM, f"net profit after tax is not above the minimum in {', '.join(low)}; at "
                     f"most {len(good) + len(missing)} of {len(window)} years can show a profit (needed {need})",
                     ids, noncompliance=[chosen[fy][2][0] for fy in low], notes=notes)
        else:
            p = part(label, "profit", PARTIAL if good else UTV, f"net profit after tax shown for {len(good)} of the "
                     f"{need} years needed ({shown or 'none'}); FY {', '.join(missing)} not shown", ids,
                     gaps=[f"net profit after tax for FY {', '.join(missing)} not shown"], notes=notes)
        return done(p)
    if low and unsaid_any and len(low) < len(window):  # a year that is good, or one PMS does not hold
        p = part(label, "profit", UTV, f"the condition does not say whether one year is enough: {shown}" + (f"; FY {', '.join(missing)} not shown" if missing else ""), ids, gaps=["whether every year or one of them must show the profit"], notes=notes)
    elif low:
        what = ", ".join(f"FY {fy} ₹{chosen[fy][1]:,.0f}" for fy in low)
        p = part(label, "profit", DNM, f"net profit after tax is {'a loss' if any(chosen[fy][1] < 0 for fy in low) else 'not above the minimum'}"
                 f" in {what} ({shown})", ids, noncompliance=[chosen[fy][2][0] for fy in low], notes=notes)
    elif not chosen:
        p = part(label, "profit", UTV, "no net profit after tax for these years found in audited statements or CA "
                 "certificates in PMS" + (f"; {'; '.join(notes)}" if notes else ""),
                 gaps=[f"net profit after tax for FY {', '.join(window)} not shown"],
                 fixable=["audited statements of profit and loss, or a CA certificate stating PAT per year"])
    elif missing:
        p = part(label, "profit", PARTIAL, f"net profit after tax shown for {shown}; FY {', '.join(missing)} not "
                 "shown" + (f" ({'; '.join(notes)})" if notes else ""), ids,
                 gaps=[f"net profit after tax for FY {', '.join(missing)} not shown"],
                 fixable=[f"audited statement of profit and loss or CA certificate for FY {', '.join(missing)}"],
                 notes=notes)
    else:
        p = part(label, "profit", MEETS, f"net profit after tax above {'₹0' if not minimum else f'₹{minimum:,.0f}'} "
                 f"in every year: {shown}", ids)
    if review:
        p["needs_review"] = review
    return done(p)


_NOT_A_CERTIFICATE = re.compile(r"tender|rfp|rfq|request\s+for|bid\b|proposal|letter\s+of\s+(?:intent|award)|\bLOI\b|"
                                r"work\s+order|contract|agreement|purchase\s+order|eoi", re.I)


_DAYS = re.compile(r"\b(\d{1,3})\s*(?:\(\s*\w+\s*\)\s*)?days\b", re.I)


def _solvency_date_fits(req: str, dated: date | None, bid: date | None) -> str | None:
    """Why the certificate's date does not fit the bid (after it, or older than the tender or, unsaid, one year allows); None when it does."""
    if not dated or not bid:
        return None
    if dated > bid:
        return f"after the bid date {bid.isoformat()}"
    m, span = _DAYS.search(req), next((a for a in re.finditer(r"\b(\d{1,3})\+?\s+(?:[a-z]+\s+){0,2}?(years|months)\b", periods.plain(req), re.I)), None)
    oldest = bid - timedelta(days=int(m.group(1))) if m else months_before(bid, int(span.group(1)) * (12 if span.group(2).lower() == "years" else 1)) if span else months_before(bid, 12)
    if dated < oldest:
        return f"older than the {m.group(0) if m else ' '.join(span.group(0).split()) if span else 'one year usual for it'} before the bid date {bid.isoformat()}"
    return None


def check_solvency(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    """A bank solvency certificate: a company document of that kind, issued by a bank, with its amount (and date)
    against what is asked. Net worth and turnover never prove or disprove it; text in tenders, proposals, LoIs or
    contracts that mentions solvency is not a certificate."""
    req = crit.get("requirement") or ""
    ask = amounts.asked(req, "solvency", crit.get("numeric_rule"))
    required = ask.highest
    need = f"₹{required / 1e7:,.2f} Cr" if required else ask.open[0] if ask.open else "the amount asked"
    label = f"Bank solvency certificate for at least {need}"
    found = []
    for d in ctx.own([d for d in ctx.company_docs() if re.search(r"solvency", f"{d.get('document_type') or ''} {d.get('file_name') or ''}", re.I)]):
        kind = f"{d.get('document_type') or ''} {d.get('file_name') or ''}"
        if not re.search(r"solvency", kind, re.I) or _NOT_A_CERTIFICATE.search(str(d.get("document_type") or "")):
            continue
        meta, pages = ctx.doc(d["id"])
        for n, t in sorted(pages.items()):
            if not (re.search(r"solvency", t, re.I) and re.search(r"\bbank\b", t, re.I)):
                continue
            am = next((a for a in amounts.read_amounts(t) if a.inr and a.inr >= 1e5 and a.about in ("solvency", "value", None)), None)
            amount = am.inr if am else None
            ids = [bag.add_quote(meta, pages, t[am.start:am.end] if am else re.search(r"[^\n]*solvency[^\n]*", t, re.I).group(0),
                                 page=n, extracted_by="pattern", supports="solvency",
                                 fact=f"bank solvency certificate{f' for ₹{amount:,.0f}' if amount else ''}")]
            dm = P._DATE_ANY.search(t)
            if dm:
                ids.append(bag.add_quote(meta, pages, dm.group(0), page=n, extracted_by="pattern", supports="solvency",
                                         fact=f"dated {dm.group(0)}"))
            found.append((amount, [i for i in ids if i], meta, dm.group(0) if dm else None, _solvency_date_fits(req, P.parse_date(dm.group(0)) if dm else None, ctx.bid_date)))
            break
    if not found:
        p = part(label, "solvency", UTV, "no bank solvency certificate in PMS (net worth and turnover do not prove "
                 "solvency)", gaps=["bank solvency certificate not in PMS"],
                 fixable=[f"get a bank solvency certificate for {need}"])
        p["actions"] = [f"get a bank solvency certificate for {need}"]
        return [p]
    best = max(found, key=lambda f: (f[4] is None, f[0] or 0))
    amount, ids, meta, dated, misfit = best
    when = f", dated {dated}" if dated else ""
    if misfit:  # a paper that does not count for this bid proves nothing and refuses nobody
        p = part(label, "solvency", UTV, f"the bank solvency certificate in PMS ({meta.get('file_name')}{f', ₹{amount / 1e7:,.2f} Cr' if amount else ''}) is dated {dated}: {misfit}", ids,
                 gaps=[f"no bank solvency certificate whose date fits the bid: {misfit}"], fixable=[f"get a fresh bank solvency certificate for {need}"])
    elif required and amount is not None and amount >= required:
        p = part(label, "solvency", MEETS, f"bank solvency certificate for ₹{amount / 1e7:,.2f} Cr{when} "
                 f"({meta.get('file_name')})", ids)
    elif required and amount is not None:
        p = part(label, "solvency", DNM, f"bank solvency certificate for ₹{amount / 1e7:,.2f} Cr{when}, below {need} "
                 f"({meta.get('file_name')})", ids, noncompliance=ids[:1])
    else:
        p = part(label, "solvency", UTV, f"a bank solvency certificate is in PMS ({meta.get('file_name')}{when}) but "
                 + (f"what the tender asks could not be read as rupees: {'; '.join(ask.open)}" if ask.open and not required else "its amount could not be read"), ids, gaps=["solvency amount not read"])
    if re.search(r"as\s+on\s+the\s+date|not\s+older|issued\s+(?:within|after)|dated\s+not", req, re.I) and dated:
        p["needs_review"] = [f"check the certificate date ({dated}) against the date condition in the requirement"]
    return [p]


_ALL_THE_YEARS = re.compile(rf"\s(?:for|of|in)\s+(?:all|each\s+(?:one\s+)?of|every\s+one\s+of)\s+(?:the\s+|these\s+)?(\d{{1,2}}|{amounts.NUMBER_WORDS})\s+(?:financial\s+)?years\b", re.I)
_LAST_N_NAMED = re.compile(r"\blast\s+(\d{1,2})\s+(?:FYs?|financial\s+years?)\b(?=[^.;A-Za-z]{0,5}(?:FY\s*)?20\d\d)", re.I)


def check_financial_documents(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    """Audited balance sheet / P&L (with UDIN when asked) and income-tax returns for the named years. Inside a
    turnover / net-worth / profit row only the clauses naming those documents are read (a UDIN asked for the CA
    certificate is not asked of the statements); the years come from the whole row."""
    full = f"{crit.get('requirement') or ''} {crit.get('evidence_required') or ''}"
    routed = (crit.get("check_types") or ["financial_documents"])[0] != "financial_documents"
    req = _proof_clauses(crit) if routed else full
    per = fy_period(ctx, _ALL_THE_YEARS.sub(r" for the last \1 financial years", full) if not periods.relative_match(periods.plain(full)) else full)
    window, how = per["fys"], per["problem"] or per["how"]
    if window and per["kind"] == "explicit" and (m := _LAST_N_NAMED.search(periods.plain(req))) and int(m.group(1)) > len(window):
        first = int(window[0][:4])  # 'balance sheets of the last three FY 2023-24, 2022-23': three are asked, two are named; the third is the one before
        window = [P.fy_label(y) for y in range(first - (int(m.group(1)) - len(window)), first)] + window
    if not window:
        p = part("Financial documents", "financial_documents", UTV, f"the financial years could not be set: {how}",
                 gaps=["financial years not determined"])
        return [ctx.bid_date_review(p, "the financial years of the documents could not be set")]
    # a year the papers' list asks for as provisional accounts only is not one of the audited years
    whole = periods.plain(full)
    draft = {P.fy_label(y) for y, a, b, _ in periods.fy_mentions(whole) if re.search(r"\bprovisional\b[^.;]{0,120}$", whole[max(0, a - 140):a], re.I)}
    draft -= {P.fy_label(y) for y, a, b, _ in periods.fy_mentions(whole) if not re.search(r"\bprovisional\b[^.;]{0,120}$", whole[max(0, a - 140):a], re.I)}
    window = [fy for fy in window if fy not in draft] or window
    need_udin = bool(re.search(r"\bUDIN\b", req))
    parts = []
    if re.search(r"audited|balance\s+sheet|profit\s*(?:&|and)\s*loss|\bP\s*&\s*L\b", req, re.I):
        found: dict[str, list[str]] = {}
        for d, meta, pages in _fy_docs(ctx, ("Financial Statement",)):
            year, udin, ids = None, None, []
            for n, t in sorted(pages.items()):
                y = P.statement_year(t)
                if y and not year:
                    year = y["fy"]
                    ids.append(bag.add_quote(meta, pages, y["quote"], page=n, extracted_by="pattern",
                                             fact=f"audited financial statements for FY {y['fy']}", supports="statements"))
                u = P.UDIN.search(t)
                if u and not udin:
                    udin = u.group(1)
                    ids.append(bag.add_quote(meta, pages, u.group(0), page=n, extracted_by="pattern",
                                             fact=f"UDIN {udin}", supports="statements"))
            ids = [i for i in ids if i]
            if year in window and year not in found and (udin or not need_udin):
                found[year] = ids
        missing = [fy for fy in window if fy not in found]
        label = f"Audited balance sheet and P&L{' with UDIN' if need_udin else ''} for FY {', '.join(window)}"
        ids = [i for v in found.values() for i in v]
        if not found:
            parts.append(part(label, "financial_documents", UTV, "no audited statements for these years in PMS",
                              gaps=[f"audited statements for FY {', '.join(window)} not in PMS"],
                              fixable=["audited financial statements"]))
        elif missing:
            parts.append(part(label, "financial_documents", PARTIAL, f"shown for FY {', '.join(sorted(found))}; FY "
                              f"{', '.join(missing)} not in PMS{' with a UDIN' if need_udin else ''}", ids,
                              fixable=[f"audited statements{' with UDIN' if need_udin else ''} for FY {', '.join(missing)}"]))
        else:
            parts.append(part(label, "financial_documents", MEETS, f"audited statements for FY {', '.join(window)}"
                              f"{' with UDIN' if need_udin else ''}", ids))
    if "tax_registration" not in (crit.get("check_types") or []) and \
            re.search(r"income\s*-?\s*tax\s+returns?|\bI\.?\s?T\.?\s?Rs?\b", req, re.I):
        parts.append(_itr_part(ctx, {**crit, "requirement": full if routed else req}, bag))
    return parts or [part("Financial documents", "financial_documents", UTV, "documents asked for not recognised")]


# ---------------------------------------------------------------- certificates

def _own_words(crit: dict[str, Any]) -> str:
    return f"{crit.get('title') or ''} {crit.get('requirement') or ''} {crit.get('evidence_required') or ''}"


def _named_in_row(c: dict[str, Any], crit: dict[str, Any]) -> bool:
    """A structured certification entry is judged only when the row's own words name it (its standard number, or
    its name): a list carried over from another row must not decide this one."""
    own = _own_words(crit)
    label = f"{c.get('type') or ''} {c.get('standard') or ''}"
    nums = re.findall(r"\b\d{4,5}\b", label)
    if nums:
        return any(re.search(rf"\b{n}\b", own) for n in nums)
    words = [w for w in re.findall(r"[A-Za-z]{3,}", label) if w.lower() not in {"certificate", "certification", "valid",
                                                                              "equivalent", "level", "quality"}]
    return not words or any(re.search(rf"\b{re.escape(w)}\b", own, re.I) for w in words)


def _required_certs(crit: dict[str, Any]) -> list[tuple[str, str | None, str]]:
    out = []
    texts = [f"{c.get('type') or ''} {c.get('standard') or ''}" for c in crit.get("certifications") or []
             if _named_in_row(c, crit)] or [crit.get("requirement") or ""]
    if not any(P.ISO_STD.search(t) or re.search(r"ISO\s*(?:/\s*IEC\s*)?\d{4}", t) for t in texts):
        texts.append(crit.get("requirement") or "")
    for t in texts:  # every standard of a list ('1. ISO 9001 2. ISO 27001'), dated or not
        dated = [(m.start(), m.end(), m.group(1), m.group(2), m.group(0)) for m in P.ISO_STD.finditer(t)]
        plain = [(m.start(), m.end(), m.group(1), None, m.group(0)) for m in _ISO_UNDATED.finditer(t)
                 if not any(a <= m.start() < b for a, b, *_ in dated)]
        out += [(fam, ver, label) for _, _, fam, ver, label in sorted(dated + plain)]
        out += [(x.group(1), x.group(2), f"ISO {x.group(0).strip()}") for m in _ISO_LIST.finditer(t)
                for x in re.finditer(r"\b((?!(?:19|20)\d\d\b)\d{4,5}(?:-\d)?)(?:\s*[:\-]\s*((?:19|20)\d{2}))?", m.group(1))]
    seen, uniq = set(), []
    with_year = {fam for fam, ver, _ in out if ver}
    for fam, ver, label in out:
        if (fam, ver) not in seen and not (ver is None and fam in with_year):
            seen.add((fam, ver))
            uniq.append((fam, ver, label))
    return uniq


# 'ISO 9001:2015, 27001:2022 and 22301:2019': the later standards of a list without the word ISO
_ISO_LIST = re.compile(r"\bISO\s*(?:/\s*IEC\s*)?[:\-]?\s*\d{4,5}(?:-\d)?(?:\s*[:\-]\s*(?:19|20)\d{2})?((?:\s*(?:,|/|&|and)\s*(?:(?!(?:19|20)\d\d\b)\d{4,5}(?:-\d)?"
                       r"(?:\s*[:\-]\s*(?:19|20)\d{2})?))+)", re.I)
_ISO_UNDATED = re.compile(r"\bISO\s*(?:/\s*IEC\s*)?[:\-]?\s*(\d{4,5}(?:-\d(?!\d))?)(?!\d)")
_ISO_ANY = r"ISO\s*(?:/\s*IEC\s*)?[:\-]?\s*\d{4,5}(?:-\d(?!\d))?(?:\s*[:\-]\s*(?:19|20)\d{2})?"
# 'ISO 9001 / ISO 27001 / CMMI or equivalent', 'ISO 9001 or ISO 27001': any one of them satisfies. A slash alone
# ('ISO 9001 / ISO 27001') does not say so; it needs an 'or' that closes the list
_ISO_ALTERNATIVES = re.compile(rf"{_ISO_ANY}(?:\s*(?:/|,)\s*(?:{_ISO_ANY}|CMMI[^/,.;]{{0,20}}))*\s*(?:/|,)?\s*\bor\b\s*"
                               rf"(?:{_ISO_ANY}|CMMI\b|(?:an?\s+|any\s+)?(?:other\s+)?(?:equivalent|similar))", re.I)


# 'ISO 9001 / ISO 27001', 'ISO 9001, ISO 14001 or equivalent': nothing says whether one of them is enough
_UNCLEAR_LIST = re.compile(rf"(?:{_ISO_ANY}|\bCMMI\b[^/,.;]{{0,20}})\s*/\s*(?:{_ISO_ANY}|CMMI\b)|\bor\s+(?:an?\s+|any\s+)?(?:other\s+)?(?:equivalent|similar)\b", re.I)


def iso_alternatives(text: str) -> set[str]:
    """The standards of the row that are alternatives of one list (two or more of them, joined by 'or'); empty when there are none.
    'ISO 9001 and ISO 22301 or ISO 14001' offers a choice between the last two only."""
    m = _ISO_ALTERNATIVES.search(text or "")
    if m and re.search(r"\bor\b\s*(?:an?\s+|any\s+)?(?:other\s+)?(?:equivalent|similar)\W*$", m.group(0), re.I) and len(re.findall(r"\bor\b", m.group(0), re.I)) == 1:
        return set()  # 'ISO 9001, ISO 14001 or equivalent': an equivalent may replace each of them, one of them does not replace the others
    named = {x.split("-")[0] for x in re.findall(r"\d{4,5}(?=\D|$)", re.sub(r"[:\-]\s*(?:19|20)\d{2}\b", " ", m.group(0)))} if m else set()
    return named if len(named) >= 2 else set()


def _required_cmmi(crit: dict[str, Any]) -> int | None:
    texts = [f"{c.get('type') or ''} {c.get('standard') or ''}" for c in crit.get("certifications") or []
             if re.search(r"CMMI", f"{c.get('type')} {c.get('standard')}", re.I)]
    for t in texts + [crit.get("requirement") or ""]:
        t = re.sub(r"\b((?:level|ML)\s*[-:–]?\s*)(V|IV|III|II)\b", lambda m: m.group(1) + {"V": "5", "IV": "4", "III": "3", "II": "2"}[m.group(2).upper()],
                   t, flags=re.I)  # 'CMMI Level V'
        m = re.search(r"CMMI[^.\n]{0,40}?(?:level|ML|\bL)\s*[-:]?\s*(\d)|(?:level|ML)\s*(\d)[^.\n]{0,20}CMMI", t, re.I) or \
            (re.search(r"Level\s*(\d)", t, re.I) if re.search(r"CMMI", t, re.I) else None) or \
            re.search(r"\bCMMI(?:[\s-]*(?:DEV|SVC))?\s*[-:]?\s*([1-5])(?![\d.])", t, re.I)  # 'CMMI 3', not the model version 'CMMI 2.0'
        if m:
            return int(next(g for g in m.groups() if g))
    return None


def check_cmmi(ctx: Ctx, required_level: int, bag: EvidenceBag) -> dict[str, Any]:
    label = f"CMMI level {required_level} or above"
    held = []
    for d in ctx.company_docs_of("CMMI"):
        meta, pages = ctx.doc(d["id"])
        for n, text in pages.items():
            f = P.cmmi_facts(text)
            if f:
                held.append((f, meta, pages, n))
                break
    if not held:
        return part(label, "certification", UTV, "no CMMI certificate with readable text in PMS",
                    gaps=["CMMI certificate not found"], fixable=["upload the current CMMI appraisal certificate"])
    bid = ctx.bid_date or date.today()

    def in_force(f: dict) -> bool:  # issued (or its certification cycle begun) on or before the bid date
        start = f.get("initial") or f.get("issued")
        return start is None or start <= bid
    valid = [h for h in held if h[0].get("valid_until") and h[0]["valid_until"] >= bid and in_force(h[0])]
    later = [h for h in held if h[0].get("valid_until") and h[0]["valid_until"] >= bid and not in_force(h[0])]
    gap = certificate_gap([h[0] for h in held], bid) if not valid else None
    if gap and gap[0].get("valid_until_quote") and \
            (gap[1].get("initial_quote") if gap[1].get("initial") else gap[1].get("issued_quote")):
        # PMS holds the whole sequence (one lapsed before the bid date, the next began after it, nothing in between): both
        # are quoted; no refusal, an extension or a renewal may be missing from PMS (rule 14)
        (fo, mo, po, no), (fn, mn, pn, nn) = [next(h for h in held if h[0] is g) for g in gap]
        start_key = "initial" if fn.get("initial") else "issued"
        ids = [bag.add_quote(mo, po, fo["quote"], page=no, extracted_by="pattern", fact=f"CMMI level {fo['level']}",
                             supports=label),
               bag.add_quote(mo, po, fo["valid_until_quote"], page=no, extracted_by="pattern",
                             fact=f"'{fo['valid_until_label']}' = {fo['valid_until'].isoformat()}", supports=label),
               bag.add_quote(mn, pn, fn["quote"], page=nn, extracted_by="pattern", fact=f"CMMI level {fn['level']}",
                             supports=label),
               bag.add_quote(mn, pn, fn[start_key + "_quote"], page=nn, extracted_by="pattern",
                             fact=f"certificate date = {fn[start_key].isoformat()}", supports=label)]
        ids = [i for i in ids if i]
        p = part(label, "certification", UTV, f"the CMMI certificate in PMS expired on {fo['valid_until'].isoformat()} "
                 f"('{fo['valid_until_quote']}'), before the bid date {bid.isoformat()}, and the next one is dated "
                 f"{fn[start_key].isoformat()} ('{fn[start_key + '_quote']}'), after it; PMS holds both and nothing in "
                 "between, so no CMMI certificate in force on the bid date is shown; an extension or a renewal may be missing from PMS", ids,
                 gaps=["CMMI certificate in force on the bid date not in PMS"],
                 fixable=["extension / validity letter from the appraiser or certification body covering the bid "
                          "date, if one exists"])
        p["needs_review"] = ["CMMI certificate lapsed across the bid date: ask for an extension / validity letter "
                             "covering the bid date"]
        p["_src"] = [(mn, pn, nn), (mo, po, no)]
        return p
    if not valid and later:
        f, meta, pages, n = max(later, key=lambda h: h[0]["level"])
        ids = [i for i in [bag.add_quote(meta, pages, f["quote"], page=n, extracted_by="pattern",
                                         fact=f"CMMI level {f['level']}", supports=label),
                           bag.add_quote(meta, pages, f.get("issued_quote") or f.get("initial_quote") or f["quote"],
                                         page=n, extracted_by="pattern", fact="certificate date", supports=label)] if i]
        # first issued after the bid date with no appraisal/registration on or before it: no proof of a certificate
        # in force on the bid date (missing proof, not a partial match and not non-compliance)
        p = part(label, "certification", UTV, f"CMMI level {f['level']} certificate in PMS is dated "
                 f"{(f.get('initial') or f.get('issued')).isoformat()}, after the bid date {bid.isoformat()}; no "
                 "certificate in force on the bid date is in PMS", ids,
                 gaps=["CMMI certificate in force on the bid date not in PMS"],
                 fixable=["upload the CMMI certificate that was in force on the bid date, if held"])
        p["_src"] = [(meta, pages, n)]
        return p
    best = max(valid or held, key=lambda h: (h[0]["level"], h[0].get("valid_until") or date.min))
    f, meta, pages, n = best
    full_meta, full_pages = ctx.doc(meta.get("_id") or meta.get("id"), max_chars=60000)
    ids = [bag.add_quote(meta, pages, f["quote"], page=n, extracted_by="pattern", fact=f"CMMI level {f['level']}",
                         supports=label)]
    if f.get("valid_until_quote"):
        ids.append(bag.add_quote(meta, pages, f["valid_until_quote"], page=n, extracted_by="pattern",
                                 fact=f"'{f['valid_until_label']}' = {f['valid_until'].isoformat()}", supports=label))
    if f.get("certificate_number_quote"):
        ids.append(bag.add_quote(meta, pages, f["certificate_number_quote"], page=n, extracted_by="pattern",
                                 fact="certificate number", supports=label))
    ids = [i for i in ids if i]
    if not valid:
        if all(h[0].get("valid_until") for h in held):
            ran = max(h[0]["valid_until"] for h in held)
            p = part(label, "certification", UTV, own_paper.ran_out("CMMI certificate", ran, bid), ids, gaps=[f"CMMI certificate in force on the bid date not in PMS (the one on file expired on {ran.isoformat()})"],
                     fixable=["renewed CMMI appraisal valid on the bid date"])
            p["needs_review"] = [own_paper.ran_out("CMMI certificate", ran, bid)]
        else:
            p = part(label, "certification", PARTIAL, f"CMMI level {f['level']} held; validity on the bid date not "
                     "shown", ids)
    elif f["level"] >= required_level and f.get("issued") and f["issued"] > bid:  # assessed anew: a copy issued after the bid proves no Meets (rule 14)
        p = part(label, "certification", PARTIAL, f"CMMI level {f['level']} (>= {required_level}), but the certificate in PMS ({meta.get('file_name')}) is dated {f['issued'].isoformat()}, after the "
                 f"bid date {bid.isoformat()}", ids, fixable=["the CMMI certificate that was in force on the bid date"])
        p["_cert"] = (full_meta, full_pages)
    elif f["level"] >= required_level:
        p = part(label, "certification", MEETS, f"CMMI level {f['level']} (>= {required_level}), valid until "
                 f"{f['valid_until'].isoformat()} (bid date {bid.isoformat()})", ids)
        p["_cert"] = (full_meta, full_pages)
    else:
        p = part(label, "certification", DNM, f"highest valid CMMI level held is {f['level']} (< {required_level})",
                 ids, noncompliance=ids)
    p["_src"] = [(meta, pages, n)]
    return p


# 'which should remain valid during the entire contract period of five years': no certificate on file can show that, only its last day
_STAYS_VALID = re.compile(rf"\b(?:remain|kept?|stay|be|maintain\w*)\s+(?:in\s+force|valid\w*)\s+(?:during|throughout|through|till|until|up\s*to|for)\b[^.;]{{0,40}}?\b(?:contract|project|agreement|engagement)(?:\s+(?:period|duration|tenure|term))?"
                          rf"(?:\s+of\s+(?:(\d{{1,2}})|({amounts.NUMBER_WORDS}))\s+years?)?", re.I)


def _through_the_contract(p: dict[str, Any], stay: re.Match, ends: date | None, label: str, bid: date) -> None:
    """Names the renewal the bidder takes on. Where the condition gives the length of the contract and the certificate ends before it does, only the first
    half of the condition is met."""
    until = f"{label} on file runs to {ends.isoformat()}" if ends else f"the last day of {label} on file was not read"
    p["actions"] = [*(p.get("actions") or []), f"keep {label} valid through the contract ({until}): the renewal is the bidder's undertaking"]
    years = amounts.number(stay.group(1) or stay.group(2))
    if years and (not ends or ends < date(bid.year + years, bid.month, min(bid.day, 28))):
        p["verdict"] = PARTIAL
        p["explanation"] += f"; the condition asks for it through a contract of {years} years: {until}, a renewal will be needed"


def check_certification(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    required = _required_certs(crit)
    cmmi = _required_cmmi(crit)
    generic = _generic_iso_cmmi(crit) if not required and not cmmi else None
    if generic:  # 'a valid ISO/CMMI certification' names no standard or level: any valid one of the kinds named
        return [check_any_iso_cmmi(ctx, generic, bag)] + [check_named_certificate(ctx, crit, n, [], bag)
                                                         for n in _named_certificates(crit)]
    if not required and (cmmi or _named_certificates(crit)):
        held = []
    elif not required:
        return _certificates_of_other_rows(ctx, crit, bag) or \
            [part("Certification", "certification", UTV, "the required certificate could not be read from the requirement")]
    held: list[dict[str, Any]] = _held_iso(ctx, [fam for fam, _, _ in required])
    parts = []
    scope_reqs = S.required_scopes(crit.get("requirement") or "", crit.get("evidence_required") or "")
    scope_info = S.scope_notes(crit.get("requirement") or "")
    issuer = P.required_issuer(crit.get("requirement") or "")
    for fam, ver, label in required:
        res = certificate_verdict(fam, ver, held, ctx.bid_date or date.today())
        req_scope = next((r for r in scope_reqs if re.search(rf"\b{re.escape(fam.split('-')[0])}\b", r["certificate"])), None)
        scope_res = None
        if req_scope:
            res, scope_res = _best_scope(ctx, fam, ver, held, res, req_scope, crit)
        ids, nc = [], []
        chosen = res["chosen"]
        lapse = _lapse_quotes(res, bag, label, ctx.bid_date or date.today()) if res.get("lapse") else None
        if res.get("lapse") and not lapse:  # a date of the sequence is not quoted: missing proof, not non-compliance
            res = {**res, "verdict": UTV, "noncompliance": [], "later_edition": True,
                   "explanation": res["explanation"].split("; PMS holds both")[0] + "; the dates could not both be "
                   "quoted on the certificates, so no certificate in force on the bid date is shown"}
        if chosen:
            ids = _cert_evidence(chosen, bag, label)
            if lapse:
                ids = list(dict.fromkeys(ids + lapse[0]))
            else:
                for h in res["noncompliance"]:
                    nc += _cert_evidence(h, bag, label)
        gaps, fixable = [], []
        if res["verdict"] == UTV and res.get("expired"):
            gaps.append(f"{label} certificate in force on the bid date not in PMS")
            fixable.append(f"renewed {label} certificate valid on the bid date")
        elif res["verdict"] == UTV and res.get("later_edition"):
            gaps.append(f"{label} certificate in force on the bid date not in PMS")
            fixable.append(f"upload the {label} certificate that was in force on the bid date, if held")
        elif res["verdict"] == UTV:
            gaps.append(f"{label} certificate not found in PMS")
            fixable.append(f"upload the current {label} certificate to PMS")
        if lapse:
            fixable.append("extension / validity letter from the certification body covering the bid date, if one "
                           "exists")
        elif res["verdict"] == DNM:
            fixable.append(f"renewed {label} certificate valid on the bid date")
        p = part(label, "certification", res["verdict"], lapse[1] if lapse else res["explanation"], ids, gaps=gaps,
                 fixable=fixable, noncompliance=nc, notes=res["notes"])
        if res.get("expired"):
            p["needs_review"] = [f"{label}: {res['explanation']}"]
        if res["verdict"] == MEETS and chosen and (stay := _STAYS_VALID.search(crit.get("requirement") or "")):
            _through_the_contract(p, stay, (chosen.get("cycle_end") or chosen.get("valid_until")), label, ctx.bid_date or date.today())
        if lapse:
            p["needs_review"] = [f"{label} certificate lapsed across the bid date: ask for an extension / validity "
                                 "letter covering the bid date"]
        if scope_res:
            _apply_scope(p, scope_res, chosen, bag, label)
        if issuer and issuer["kind"] == "accreditation" and chosen:
            _apply_issuer(p, issuer, [(chosen["meta"], chosen["pages"], chosen["page"])], bag, label)
        parts.append(p)
    picked = choices.choice(crit.get("requirement"))
    choice = iso_alternatives(crit.get("requirement") or "") if not picked else set()
    met = [p for p in parts if p["verdict"] == MEETS]
    if met and len(met) < len(parts) and not choice and _UNCLEAR_LIST.search(crit.get("requirement") or ""):  # all are asked; which reading holds is for a person
        held = " and ".join(dict.fromkeys(str(p["part"]) for p in met))
        say = f"the tender may mean any one of these certificates; {held} {'is' if len(met) == 1 else 'are'} held, please confirm with the tender's authority"
        met[0]["notes"].append(say)
        met[0]["needs_review"] = [*(met[0].get("needs_review") or []), say]
    among = [p for p, (fam, _, _) in zip(parts, required) if fam.split("-")[0] in choice]
    if len(among) > 1:
        order = {MEETS: 0, PARTIAL: 1, UTV: 2, DNM: 3}
        best = min(among, key=lambda p: order[p["verdict"]])
        best["notes"].append("the row accepts any one of these certificates; the others: " + "; ".join(
            f"{p['part']} ({p['verdict']})" for p in among if p is not best))
        parts = [p for p in parts if p is best or p not in among]
    if cmmi:
        cp = check_cmmi(ctx, cmmi, bag)
        src = cp.pop("_src", None)
        if issuer and issuer["kind"] == "cmmi_institute" and src:
            _apply_issuer(cp, issuer, src, bag, cp["part"])
        req_scope = next((r for r in scope_reqs if "CMMI" in r["certificate"].upper()), None)
        if req_scope and cp.get("_cert"):
            meta, pages = cp["_cert"]
            out = S.scope_outcome(req_scope, {"file_name": meta.get("file_name"), "pages": pages,
                                              "holder_expected": ctx.identity.get("legal_name")}, ctx.llm, crit.get("id"))
            _apply_scope(cp, out, {"meta": meta, "pages": pages}, bag, cp["part"])
        cp.pop("_cert", None)
        parts.append(cp)
    named = _named_certificates(crit)
    for name in named:
        parts.append(check_named_certificate(ctx, crit, name, scope_reqs, bag))
    if picked:  # 'any two of the following', 'ISO 14001 or CMMI Level 3': the best N of the listed ones decide
        need, listing = picked
        keys = [fam.split("-")[0] for fam, _, _ in required] + (["CMMI"] if cmmi else []) + named
        among = [p for p, k in zip(parts, keys) if re.search(rf"(?<![A-Za-z0-9]){re.escape(k)}", listing, re.I)]
        if len(among) > need:
            order = {MEETS: 0, PARTIAL: 1, UTV: 2, DNM: 3}
            ranked = sorted(among, key=lambda p: order[p["verdict"]])
            ranked[0]["notes"].append(f"the row accepts any {need} of these certificates; the others: " + "; ".join(f"{p['part']} ({p['verdict']})" for p in ranked[need:]))
            parts = [p for p in parts if p not in among or any(p is x for x in ranked[:need])]
    if scope_info and parts:
        parts[0]["notes"].extend(scope_info)
    applies = S.applicability_clauses(crit.get("requirement") or "")
    if applies and parts:  # 'if software development is included in the scope': judged as applying
        parts[0]["notes"].append(f"the requirement applies only '{applies[0]}'; it is judged as applying: confirm "
                                 "against the tender's scope of work")
    hint = None if scope_reqs else S.unrecognised_scope(crit.get("requirement") or "")
    if hint:  # a scope seems to be asked but its wording was not read: unclear, never a silent pass
        for p in parts:
            key = re.escape(str(p.get("part") or "").split(":")[0].split()[-1]) if p.get("part") else ""
            if p.get("verdict") == MEETS and (not key or re.search(key, hint, re.I)):
                p["verdict"] = UTV
                p["explanation"] += (f"; a certificate scope seems to be asked ('{hint}') but its wording was not "
                                     "recognised, so the scope is unclear")
                p.setdefault("needs_review", []).append(f"scope wording not recognised: '{hint}'")
                p["scope_check"] = {"result": "unclear", "method": "wording not recognised", "certificate":
                                    p.get("part"), "required": {"source": "requirement", "quote": hint, "scope": None},
                                    "actual": None, "elements": []}
    return parts


# 'the certifications prescribed in Clause 7.2', 'the turnover requirement specified in Section 3'
_PRESCRIBED = r"(?:prescribed|specified|stated|listed|mentioned|laid\s+down|set\s+out|required)\s+(?:in|at|under|by)\s+(?:the\s+)?" \
              r"(?:clause|section|para(?:graph)?|table|annexure|article)\b"
_CERTS_ELSEWHERE = re.compile(r"\b(?:certifications?|certificates?|accreditations?)\s+" + _PRESCRIBED, re.I)
_TURNOVER_SHARE = re.compile(r"(?:not\s+less\s+than|at\s+least|minimum(?:\s+of)?)\s+(\d{1,3})\s*%\s+of\s+the\s+(?:average\s+annual\s+)?"
                             r"turnover\s+requirement", re.I)


def _certificates_of_other_rows(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    """The row names certificates only by the clause that lists them: the tender's own certificate rows are read, each
    with its conditions, and said to come from there."""
    if not _CERTS_ELSEWHERE.search(crit.get("requirement") or ""):
        return []
    out = []
    for row in ctx.rows:
        if row.get("id") == crit.get("id") or CATEGORY_MAP.get(str(row.get("category") or "").lower()) != "certification" or \
                _CERTS_ELSEWHERE.search(row.get("requirement") or "") or not (_required_certs(row) or _required_cmmi(row)):
            continue
        for p in check_certification(ctx, row, bag) + unchecked_parts(row, ["certification"]):
            p["notes"].append(f"named by {row.get('id')}, the row this one refers to")
            p["part"] = f"{p['part']} (as asked in {row.get('id')})"
            out.append(p)
    return out


def _turnover_share_of_other_row(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    """'not less than 75% of the Average Annual Turnover requirement prescribed in Clause 7.2': that share of the
    amount the tender's own turnover row asks, for that row's years. What else the sentence asks stays unchecked."""
    req = crit.get("requirement") or ""
    m = _TURNOVER_SHARE.search(req)
    rows = [r for r in ctx.rows if r.get("id") != crit.get("id") and not _TURNOVER_SHARE.search(r.get("requirement") or "")
            and CATEGORY_MAP.get(str(r.get("category") or "").lower()) == "turnover"
            and re.search(r"turnover", r.get("requirement") or "", re.I)
            and P.required_amount_inr(r.get("requirement") or "", r.get("numeric_rule"))]
    if not m or len(rows) != 1:
        return []
    row, share = rows[0], int(m.group(1))
    full = P.required_amount_inr(row.get("requirement") or "", row.get("numeric_rule"))
    part_of = amounts.Amount(0, 0, f"{share}% of Rs {full / 1e5:,.2f} lakh", full * share / 100, "INR", None, "min", "turnover")
    out = check_turnover(ctx, {**row, "_asked": amounts.Asked((part_of,), ())}, bag)
    for p in out:
        p["part"] = f"{share}% of the turnover asked in {row.get('id')}: {p['part']}"
    rest = part("Other shares and members named in the row", "turnover", UTV, "not checked automatically: the row also sets "
                "shares of other requirements or for other members; read by hand", decided_by="none",
                gaps=["the row's other shares are not checked"])
    rest.update(formality=True, unchecked_condition=" ".join(req.split())[:160],
                needs_review=["only the turnover share of this row is checked"])
    return out + [rest]


def _lapse_quotes(res: dict, bag: EvidenceBag, label: str, bid: date) -> tuple[list[str], str] | None:
    """Quotes of a lapse across the bid date (rules.certificate_gap): the old certificate's expiry and the next one's
    issue/initial date. Returns (non-compliance evidence ids, explanation), or None when a date is not quoted."""
    old, nxt = res["lapse"]

    def dated(h: dict, keys: tuple[str, ...], when: date) -> dict | None:
        return next((d for k in keys if (d := h["facts"]["dates"].get(k)) and d.get("date") == when), None)
    start_key = "initial" if nxt.get("initial") else "issued"
    end = dated(old, ("recertification_due", "expiry", "surveillance_or_expiry"), old.get("cycle_end") or old["valid_until"])
    start = dated(nxt, (start_key,), nxt[start_key])
    if not end or not start:
        return None
    ids = []
    for h, d in ((old, end), (nxt, start)):
        ids.append(bag.add_quote(h["meta"], h["pages"], h["std_quote"], page=h["page"], extracted_by="pattern",
                                 fact=f"certificate to {h['std_quote']}", supports=label))
        ids.append(bag.add_quote(h["meta"], h["pages"], d["date_quote"], page=h["page"], extracted_by="pattern",
                                 fact=f"'{' '.join(d['label_quote'].split())}' = {d['date'].isoformat()}",
                                 supports=label))
    ids = [i for i in ids if i]
    expl = (f"{label} certificate {old.get('certificate_number') or ''} expired on {end['date'].isoformat()} "
            f"('{end['date_quote']}'), before the bid date {bid.isoformat()}, and the next one "
            f"{nxt.get('certificate_number') or ''} is dated {start['date'].isoformat()} ('{start['date_quote']}'), "
            "after it; PMS holds both and nothing in between, so none in force on the bid date is shown; an extension or a renewal may be missing from PMS")
    return ids, " ".join(expl.split())


def _apply_issuer(p: dict[str, Any], req: dict, src: list[tuple], bag: EvidenceBag, label: str) -> None:
    """Tests the issuer the tender names ('from CMMI Institute', 'by a NABCB accredited body') on the certificate page
    cited. Another issuer printed there, or none readable, leaves that part unproven (Unable to Verify; a Does Not
    Meet keeps its verdict); a different issuer quoted is flagged for review."""
    order = {"named": 0, "other": 1, "unreadable": 2}
    meta, pages, n, got = min(((m, pg, k, P.certificate_issuer(pg.get(k) or "", req)) for m, pg, k in src),
                              key=lambda t: (order[t[3]["status"]], t[3].get("rank", 0)))
    asked = f"the tender asks for a certificate '{req['quote']}'"
    if got["quote"]:
        ev = bag.add_quote(meta, pages, got["quote"], page=n, extracted_by="pattern", fact="certificate issuer",
                           supports=label)
        if ev:
            p["evidence_ids"].append(ev)
    if got["status"] == "named":
        p["notes"].append(f"issuer named on the certificate: '{got['quote']}' ({asked})")
        return
    if got["status"] == "other":
        reason = f"{asked}, but the certificate names '{got['quote']}'"
        p["needs_review"] = (p.get("needs_review") or []) + [f"{label}: {reason}"]
    else:
        reason = f"{asked}; no issuer could be read on the certificate"
    if p["verdict"] == DNM:
        p["notes"].append(reason)
        return
    p["verdict"] = UTV
    p["noncompliance_evidence_ids"] = []
    p["explanation"] = f"{p['explanation']}; but {reason}"
    p["gaps"].append(f"{label}: certificate from the issuer the tender names ({', '.join(req['bodies'])}) not shown")
    p["fixable"].append(f"{label} certificate issued as the tender asks ('{req['quote']}'), if held")


def _best_scope(ctx: Ctx, fam: str, ver: str | None, held: list[dict], res: dict, req_scope: dict, crit: dict):
    """Every held certificate of the family that passes validity/version is scope-checked on its own; the best scope
    result wins (scopes are never combined across certificates)."""
    bid = ctx.bid_date or date.today()
    best = None
    for h in [h for h in held if same_standard(h.get("family"), fam)]:
        own = certificate_verdict(fam, ver, [h], bid)
        if own["verdict"] not in (MEETS, PARTIAL):
            continue
        meta, pages = ctx.doc(h["doc"]["id"], max_chars=60000)
        out = S.scope_outcome(req_scope, {"file_name": meta.get("file_name"), "pages": pages,
                                          "holder_expected": ctx.identity.get("legal_name")}, ctx.llm, crit.get("id"))
        key = (S.RANK[out["result"]], own["verdict"] != MEETS)
        if best is None or key < best[0]:
            best = (key, own, out, h, meta, pages)
    if best is None:
        return res, None
    _, own, out, h, meta, pages = best
    own = {**own, "chosen": {**h, "meta": meta, "pages": pages}}
    return own, out


def _apply_scope(p: dict[str, Any], out: dict[str, Any], chosen: dict | None, bag: EvidenceBag, label: str) -> None:
    """Map a scope outcome onto a certificate part (never Does Not Meet on scope)."""
    check = out["scope_check"]
    p["scope_check"] = check
    actual = check.get("actual") or {}
    if chosen and actual.get("quote"):
        ev = bag.add_quote(chosen["meta"], chosen["pages"], actual["quote"], page=actual.get("page"),
                           extracted_by="pattern", fact=f"certificate scope ({actual.get('label')})",
                           supports=f"{label} scope")
        if ev:
            p["evidence_ids"].append(ev)
            check["actual"]["evidence_id"] = ev
    req = check["required"]
    side = (f"Required scope: '{req['quote']}'" + (f" ({req['source']})" if req["source"] != "requirement" else "") +
            (f"; certificate scope ({check['certificate']} p.{actual.get('page')}): '{actual.get('text', '')[:220]}'"
             if actual else ""))
    result = out["result"]
    if result == "covered":
        p["notes"].append(f"scope covered: {out['explanation']}. {side}")
        return
    if p["verdict"] == DNM:  # expiry / wrong version keeps its own verdict
        return
    reason = {"not_covered": "the certificate's scope is different from the scope required",
              "unreadable": "the scope could not be read on the certificate",
              "holder_mismatch": out["explanation"],
              "unclear": "whether the certificate's scope covers the scope required could not be decided",
              "partly": "the certificate's scope covers only some of the activities required"}[result]
    p["verdict"] = PARTIAL if result == "partly" else UTV
    p["noncompliance_evidence_ids"] = []
    p["explanation"] = f"{p['explanation']}; but {reason} ({out['explanation']}). {side}"
    p["gaps"].append(f"{label}: {reason}")
    p["fixable"].append(f"{label} certificate whose scope covers '{req['scope']}', if held")
    if result in ("unclear", "unreadable"):
        p["needs_review"] = (p.get("needs_review") or []) + [f"{label}: {reason}"]


def _generic_iso_cmmi(crit: dict[str, Any]) -> list[str] | None:
    """'valid ISO/CMMI certification', 'ISO or CMMI certified': ISO without a standard number and/or CMMI without
    a level. Returns the kinds named (any one of them satisfies), else None."""
    text = " ".join([crit.get("requirement") or ""] + [f"{c.get('type') or ''} {c.get('standard') or ''}"
                                                       for c in crit.get("certifications") or []])
    if re.search(r"ISO\s*(?:/\s*IEC\s*)?\d{4}", text):
        return None
    kinds = [k for k, rx in (("ISO", r"\bISO\b"), ("CMMI", r"\bCMMI\b")) if re.search(rx, text)]
    return kinds or None


def check_any_iso_cmmi(ctx: Ctx, kinds: list[str], bag: EvidenceBag) -> dict[str, Any]:
    """Any valid certificate of the kinds named (ISO of any standard; CMMI of any level): the best one decides."""
    label = f"A valid {' or '.join(kinds)} certificate (no standard or level named)"
    bid = ctx.bid_date or date.today()
    results = []
    if "ISO" in kinds:
        held = _held_iso(ctx, None)
        for fam in sorted({h["family"] for h in held}):
            res = certificate_verdict(fam, None, held, bid)
            if res["chosen"]:
                results.append((res, fam))
    if "CMMI" in kinds:
        cp = check_cmmi(ctx, 1, bag)
        cp.pop("_cert", None)
        cp.pop("_src", None)
        if cp["verdict"] in (MEETS, PARTIAL, DNM, UTV) and cp.get("evidence_ids"):
            results.append(({"verdict": cp["verdict"], "explanation": cp["explanation"], "_part": cp}, "CMMI"))
    if not results:
        return part(label, "certification", UTV, f"no {' or '.join(kinds)} certificate with readable text in PMS",
                    gaps=[f"{' / '.join(kinds)} certificate not found"])
    order = {MEETS: 0, PARTIAL: 1, UTV: 2, DNM: 3}
    res, fam = min(results, key=lambda r: order[r[0]["verdict"]])
    if fam == "CMMI":
        cp = res["_part"]
        return part(label, "certification", cp["verdict"], cp["explanation"], cp["evidence_ids"],
                    noncompliance=cp.get("noncompliance_evidence_ids") or None)
    ids = _cert_evidence(res["chosen"], bag, label)
    if res.get("lapse"):  # lapsed across the bid date: quoted from both certificates, else missing proof
        lq = _lapse_quotes(res, bag, fam, bid)
        expl = lq[1] if lq else res["explanation"].split("; PMS holds both")[0] + "; the dates could not both be quoted"
        p = part(label, "certification", UTV, f"{fam}: {expl}", list(dict.fromkeys(ids + (lq[0] if lq else []))),
                 notes=res["notes"] + ["the requirement names no ISO standard: confirm the buyer accepts this one"])
        if lq:
            p["needs_review"] = [f"{fam} certificate lapsed across the bid date: ask for an extension / validity "
                                 "letter covering the bid date"]
        return p
    return part(label, "certification", res["verdict"], f"{fam}: {res['explanation']}", ids,
                noncompliance=ids if res["verdict"] == DNM else None,
                notes=res["notes"] + ["the requirement names no ISO standard: confirm the buyer accepts this one"])


def _held_iso(ctx: Ctx, families: list[str] | None) -> list[dict[str, Any]]:
    held = []
    for d in ctx.company_docs_of("ISO", "Certificate"):
        if d.get("category") != "Certifications":
            continue
        label = f"{d.get('file_name')} {d.get('certificate_number')}"
        if families is not None and not any(fam.split("-")[0] in label for fam in families):
            continue
        meta, pages = ctx.doc(d["id"])
        for n, text in pages.items():
            facts = P.certificate_facts(text)
            for std in facts["standards"]:
                dates = facts["dates"]
                # the 'Surv. audit on or before / Certificate expiry' date is the one this edition runs to; the
                # recertification date is only the end of the three-year cycle
                cycle = (dates.get("recertification_due") or dates.get("expiry") or {}).get("date")
                end = (dates.get("surveillance_or_expiry") or dates.get("expiry") or {}).get("date") or cycle
                held.append({"family": std["family"], "version": std["version"], "valid_until": end,
                             "cycle_end": cycle or end,
                             "issued": (dates.get("issued") or {}).get("date"),
                             "initial": (dates.get("initial") or {}).get("date"),
                             "certificate_number": facts["certificate_number"], "meta": meta, "pages": pages,
                             "page": n, "std_quote": std["quote"], "facts": facts, "doc": d})
            break
    return held


# a certificate named as 'certified X' / 'X certified' / 'X certificate' (up to four capitalised words)
_CERT_PHRASES = (re.compile(r"\b((?:[A-Z][A-Za-z0-9&-]{1,15}\s+){1,4})(?:[Cc]ertificat(?:e|ion)|[Ee]mpanel+ment|"
                            r"[Aa]ccreditation)\b"),
                 re.compile(r"\b((?:[A-Z][A-Za-z0-9&-]{1,15}\s+){1,3}[Ii]nsurance)\b"),
                 re.compile(r"\b[Cc]ertified\s+((?:[A-Z][A-Za-z0-9&-]{1,15}\s*){1,3})"),
                 re.compile(r"\b((?:[A-Z][A-Za-z0-9&-]{1,15}\s+){1,4})[Cc]ertified\b"))
# 'by a CERT-In empanelled agency / auditor': names who audits, not a certificate the bidder holds
_AUDITOR_NAME = re.compile(r"CERT-?In\s*[-‐]?\s*empanel\w*", re.I)

_NAMED_SKIP = {"iso", "cmmi", "gst", "pan", "incorporation", "registration", "completion", "experience", "turnover",
               "solvency", "udyam", "msme", "work", "valid", "quality", "copies", "copy", "the", "such", "required",
               "relevant", "necessary", "performance", "go-live", "client", "ca", "auditor", "self"}


_FACILITY_WORDS = {"data", "centre", "center", "centres", "centers", "facility", "facilities", "site", "sites", "dc", "dr"}


def _named_certificates(crit: dict[str, Any]) -> list[str]:
    """Certificates the requirement names that are neither ISO nor CMMI (STQC, CERT-In, any other): each goes
    through the same generic check, never an error or a silent pass."""
    text = f"{crit.get('requirement') or ''} " + " ".join(f"{c.get('type') or ''} {c.get('standard') or ''}"
                                                         for c in crit.get("certifications") or []
                                                         if _named_in_row(c, crit))
    text = _AUDITOR_NAME.sub(" ", text)
    names = []
    for m in re.finditer(r"\b(STQC|CERT-?In|PCI[\s-]?DSS|SOC\s*[123](?:\s*/\s*[123])*(?:\s+Type\s*(?:II|I|1|2)\b)?)",
                         text, re.I):
        names.append(" ".join(m.group(1).split()))
    for rx in _CERT_PHRASES:
        for m in rx.finditer(text):
            name = m.group(1).strip()
            words = name.split()
            while words and words[0].lower() in _NAMED_SKIP | {"a", "an", "of", "and", "or", "by", "for", "in"}:
                words = words[1:]
            while len(words) > 1 and words[-1].lower() in _FACILITY_WORDS:  # 'certified Tier IV Data Centre'
                words = words[:-1]
            name = " ".join(words)
            if not name or re.search(r"\bISO\b|CMMI|STQC|CERT-?In|PCI|\bSOC\b", name, re.I):
                continue
            names.append(name)
    seen, out = set(), []
    for n in names:
        if n.lower() not in seen:
            seen.add(n.lower())
            out.append(n)
    # a name that is only the tail of a longer name found ('Institute Tier III' inside 'Uptime Institute Tier III')
    return [n for n in out if not any(o != n and o.lower().endswith(n.lower()) for o in out)]


def check_named_certificate(ctx: Ctx, crit: dict, name: str, scope_reqs: list[dict], bag: EvidenceBag) -> dict:
    label = f"{name} certificate"
    key = re.sub(r"[^a-z0-9]", "", name.lower())
    docs = ctx.own([d for d in ctx.company_docs() if key and key in re.sub(r"[^a-z0-9]", "", f"{d.get('document_type')} "
                                                                             f"{d.get('file_name')} {d.get('title') or ''}".lower())])
    if not docs:
        return part(label, "certification", UTV, f"no {name} certificate in PMS", gaps=[f"{label} not in PMS"],
                    fixable=[f"upload the {label}"])
    bid = ctx.bid_date or date.today()
    best = None
    for d in docs:
        meta, pages = ctx.doc(d["id"], max_chars=60000)
        page_n, text = min(pages.items()) if pages else (1, "")
        facts = P.certificate_facts(text)
        end = (facts["dates"].get("surveillance_or_expiry") or facts["dates"].get("expiry")
               or facts["dates"].get("recertification_due") or {}).get("date")
        if not end and d.get("expiry_date"):
            end = None  # a PMS record date alone does not show validity
        valid = None if end is None else end >= bid
        rank = (0 if valid else 1 if valid is None else 2)
        if best is None or rank < best[0]:
            best = (rank, d, meta, pages, page_n, facts, end, valid)
    _, d, meta, pages, page_n, facts, end, valid = best
    ids = []
    name_line = re.search(rf"[^\n]*{re.escape(name)}[^\n]*", pages.get(page_n, ""), re.I)
    if name_line:
        ids.append(bag.add_quote(meta, pages, name_line.group(0).strip(), page=page_n, extracted_by="pattern",
                                 fact=f"{name} certificate", supports=label))
    for k in ("surveillance_or_expiry", "expiry", "recertification_due"):
        dd = facts["dates"].get(k)
        if dd and dd.get("date"):
            ids.append(bag.add_quote(meta, pages, dd["date_quote"], page=page_n, extracted_by="pattern",
                                     fact=f"'{' '.join(dd['label_quote'].split())}' = {dd['date'].isoformat()}",
                                     supports=label))
            break
    ids = [i for i in ids if i]
    if valid is False:
        p = part(label, "certification", UTV, own_paper.ran_out(f"{name} certificate", end, bid), ids, gaps=[f"{label} in force on the bid date not in PMS"], fixable=[f"renewed {label}"])
        p["needs_review"] = [own_paper.ran_out(f"{name} certificate", end, bid)]
    elif valid is None and ids and _NO_EXPIRY.search(f"{name} {d.get('document_type')}"):
        p = part(label, "certification", MEETS, f"{name} held ({d.get('file_name')}); a {name.lower()} registration "
                 "does not expire", ids)
        holder = _holder_note(ctx, pages)
        if holder:
            p["notes"].append(holder)
    elif valid is None:
        p = part(label, "certification", PARTIAL if ids else UTV, f"{name} certificate held ({d.get('file_name')}); "
                 "its validity on the bid date is not shown on the page", ids)
    else:
        p = part(label, "certification", MEETS, f"{name} certificate valid until {end.isoformat()}", ids)
    req_scope = next((r for r in scope_reqs if re.search(re.escape(name), r["certificate"], re.I)), None)
    if req_scope:
        out = S.scope_outcome(req_scope, {"file_name": meta.get("file_name"), "pages": pages,
                                          "holder_expected": ctx.identity.get("legal_name")}, ctx.llm, crit.get("id"))
        _apply_scope(p, out, {"meta": meta, "pages": pages}, bag, label)
    return p


# registrations without an expiry date: copyright (life of the work), IPR registration of software
_NO_EXPIRY = re.compile(r"copyright|\bIPR\b", re.I)


def _name_key(name: str) -> str:
    return re.sub(r"[^a-z]", "", re.sub(r"\b(?:private|pvt|public|limited|ltd|llp|m\s*/\s*s)\b\.?", "", name.lower()))


def _holder_note(ctx: Ctx, pages: dict[int, str]) -> str | None:
    """When the certificate names the company with another suffix (Pvt Ltd before conversion), say so."""
    legal = ctx.identity.get("legal_name")
    if not legal:
        return None
    text = " ".join(pages.values())
    if legal.lower() in " ".join(text.split()).lower():
        return None
    key = _name_key(legal)
    if key and key in _name_key(text):
        return (f"issued in an earlier form of the company's name (current: {legal}); submit the name-change "
                "certificate with it")
    return f"the holder named on the certificate could not be matched to {legal}: confirm it is the bidder"


def _cert_evidence(h: dict[str, Any], bag: EvidenceBag, label: str) -> list[str]:
    meta, pages, n, facts = h["meta"], h["pages"], h["page"], h["facts"]
    ids = [bag.add_quote(meta, pages, h["std_quote"], page=n, extracted_by="pattern",
                         fact=f"certificate to {h['std_quote']}", supports=label)]
    if facts.get("certificate_number_quote"):
        ids.append(bag.add_quote(meta, pages, facts["certificate_number_quote"], page=n, extracted_by="pattern",
                                 fact=f"certificate number {facts['certificate_number']}", supports=label))
    for key in ("issued", "surveillance_or_expiry", "recertification_due", "expiry"):
        d = facts["dates"].get(key)
        if d and d.get("date"):
            label_text = " ".join(d["label_quote"].split())
            ids.append(bag.add_quote(meta, pages, d["date_quote"], page=n, extracted_by="pattern",
                                     fact=f"'{label_text}' = {d['date'].isoformat()} (certificate date table)",
                                     supports=label, values={key: d["date"].isoformat()}))
    return [i for i in ids if i]


# ---------------------------------------------------------------- tax registration, local presence, IDs

PRINTED_LATER = "_printed_later"  # the day a certificate copy was printed, when that is after the bid date


def _gst_cert(ctx: Ctx) -> tuple[dict, dict[int, str], int, dict] | None:
    """The GST certificate: the latest copy issued on or before the bid date (a later one cannot have been in the bid), else the
    earliest later one, marked under PRINTED_LATER in its metadata."""
    copies = []
    for d in ctx.company_docs_of("GST Registration"):
        meta, pages = ctx.doc(d["id"])
        for n, text in pages.items():
            g = P.gst_certificate(text)
            if g:
                day = re.match(r"\d{4}-\d\d-\d\d", str(d.get("issue_date") or ""))
                issued = date.fromisoformat(day.group(0)) if day else P.parse_date(str(d.get("issue_date") or ""))
                copies.append((meta, pages, n, g, issued))
                break
    if not copies:
        return None
    bid = ctx.bid_date
    in_time = [c for c in copies if c[4] is None or bid is None or c[4] <= bid]
    if in_time:
        return max(in_time, key=lambda c: c[4] or date.min)[:4]
    meta, pages, n, g, issued = min(copies, key=lambda c: c[4])
    return {**meta, PRINTED_LATER: issued.isoformat()}, pages, n, g


REGISTRATIONS = [  # (label, requirement pattern, company document types)
    ("Certificate of incorporation", r"incorporation", ("Incorporation",)),
    ("EPF registration", r"\bE?PF\b|provident\s+fund", ("PF Registration",)),
    ("ESI registration", r"\bESIC?\b|state\s+insurance", ("ESIC Registration",)),
    ("TAN", r"\bTAN\b", ("TAN Certificate",)),
    ("Shop and establishment registration", r"shop\s*(?:and|&)\s*establishment", ("Shop and Establishment",)),
    ("Labour licence", r"labou?r\s+licen[cs]e", ("Labour Licence", "Labour License")),
]


def check_tax_registration(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    """Every registration or tax filing the requirement lists is a part of its own: GST, PAN, income-tax returns
    for the named years, GST returns, incorporation, EPF, ESI, TAN, shop & establishment, labour licence."""
    text = f"{crit.get('requirement')} {crit.get('evidence_required')}"
    parts = []
    if re.search(r"\bGST(?!\s*returns?)", text):
        got = _gst_cert(ctx)
        if not got:
            parts.append(part("GST registration", "tax_registration", UTV, "no GST registration certificate found",
                              gaps=["GST certificate not in PMS"], fixable=["upload the GST REG-06 certificate"]))
        else:
            meta, pages, n, g = got
            ids = [bag.add_quote(meta, pages, g["gstin_quote"], page=n, extracted_by="pattern",
                                 fact=f"GSTIN {g['gstin']} (GST REG-06)", supports="GST registration",
                                 values={"gstin": g["gstin"]})]
            if g.get("validity_quote"):
                ids.append(bag.add_quote(meta, pages, g["validity_quote"], page=n, extracted_by="pattern",
                                         fact=f"valid from {g['validity']['from']} to {g['validity']['to']}",
                                         supports="GST registration"))
            if g.get("type_quote"):
                ids.append(bag.add_quote(meta, pages, g["type_quote"], page=n, extracted_by="pattern",
                                         fact=f"type of registration: {g['type']}", supports="GST registration"))
            ctx.identity["gstin"] = g["gstin"]
            to = (g.get("validity") or {}).get("to", "")
            end = P.parse_date(to)
            if end and ctx.bid_date and end < ctx.bid_date:
                parts.append(part("GST registration", "tax_registration", UTV, own_paper.ran_out("GST registration", end, ctx.bid_date), ids, gaps=["GST registration in force on the bid date not in PMS"]))
                parts[-1]["needs_review"] = [own_paper.ran_out("GST registration", end, ctx.bid_date)]
            else:
                parts.append(part("GST registration", "tax_registration", MEETS,
                                  f"registered under GST by its registration certificate, GSTIN {g['gstin']}"
                                  + (f", valid from {begin} to {to or 'not stated'}" if (begin := (g.get("validity") or {}).get("from")) else ""), ids,
                                  notes=["active status on the GST portal on the bid date is not checked"]
                                  + ([f"the copy in PMS was printed on {meta[PRINTED_LATER]}, after the bid date: attach the copy that "
                                      "was held on the bid date"] if meta.get(PRINTED_LATER) else [])))
    if re.search(r"\bPAN\b", text):
        parts.append(_pan_part(ctx, bag))
    if re.search(r"income\s*-?\s*tax\s+returns?|\bITRs?\b", text, re.I):
        parts.append(_itr_part(ctx, crit, bag))
    if re.search(r"GST\s+returns?", text, re.I):
        parts.append(_document_part(ctx, bag, "GST returns", ("GST Return",), r"GSTR|GST\s*R-?\d|return",
                                    fix="GST return filing status from the GST portal"))
        asked = re.search(r"GST\s+returns?[^.;]{0,30}?\b(?:for|of)\s+([^.;]{0,60}?(?:quarter|months?|years?|FY|20\d\d)[^.;,]{0,30})", text, re.I)
        if asked and parts[-1]["verdict"] == MEETS:
            period = " ".join(asked.group(1).split())
            parts[-1].update(verdict=PARTIAL, explanation=f"{parts[-1]['explanation']}; not checked: whether the returns are for {period}")
            parts[-1]["needs_review"] = [f"not checked: GST returns for {period}"]
    for label, rx, types in REGISTRATIONS:
        if re.search(rx, text, re.I):
            parts.append(_document_part(ctx, bag, label, types, None, fix=f"{label} certificate"))
    if _ENTERPRISE_CLASS.search(crit.get("requirement") or "") or not parts and _ENTERPRISE_CLASS.search(text):
        parts.append(_enterprise_class_part(ctx, crit, bag))
    if parts:  # other papers the same list asks for are facts of their own, never covered by the registrations
        if _BANK_PROOF.search(text):  # a submission formality: listed to arrange, never lowers the registrations
            bp = _document_part(ctx, bag, "Bank account proof (cancelled cheque / bank letter)",
                                ("Cancelled Cheque", "Bank Letter", "Bank Mandate", "Bank Account"), None,
                                fix="a cancelled cheque or the bank's letter on the account")
            bp["formality"] = True
            if bp["verdict"] != MEETS:
                bp["actions"] = [f"{TO_ENCLOSE}bank account details (a cancelled cheque or the bank's letter)"]
            parts.append(bp)
        if any(bidders_own_paper(m.group(0), text, every=False) for m in _PROFILE_DOC.finditer(text)):
            p = part("Company / organisational profile", "declaration", UTV, "a document the bidder prepares (company "
                     "profile); PMS cannot prove it", decided_by="rule")
            p["formality"] = True
            p["actions"] = [f"{TO_ENCLOSE}company / organisational profile"]
            parts.append(p)
    return parts or [part("Tax registration", "tax_registration", UTV, "tax registration type not recognised")]


TO_ENCLOSE = "to enclose with the bid: "  # papers the bidder writes or encloses himself: listed, they never lower a row (DECISIONS 16)
# the bidder's enterprise class (Micro / Small / Medium), proved by the Udyam registration certificate
_ENTERPRISE_CLASS = re.compile(r"\bMSEs?\b|\bMSMEs?\b|\bUdyam\b|\b(?:micro|small|medium)\b[^.;]{0,40}?\benterprises?\b", re.I)
_CLASS_ROW = re.compile(r"(20\d{2}\s*-\s*\d{2})\s+(Micro|Small|Medium)\s+(\d{1,2}[/.-]\d{1,2}[/.-]\d{4})", re.I)


_CLASS_SHUT_OUT = re.compile(r"[^.;]*\b(?:are|is|shall|will)\s+not\s+(?:be\s+)?(?:eligible|allowed|permitted|considered|entitled)\b[^.;]*|\b(?:other\s+than|except(?:ing)?|excluding|not)\s+(?:the\s+)?"
                             r"(?:medium|large)(?:\s+(?:and|or|/)\s*(?:medium|large))*(?:\s+(?:enterprises?|units?|scale))*", re.I)


def classes_asked(text: str) -> set[str]:
    """The enterprise classes a row accepts: 'MSE' / 'Micro and Small' leave Medium out; 'MSME', a class named on its
    own, or the Udyam registration alone (any class) are read as written."""
    t = _CLASS_SHUT_OUT.sub(" ", text or "")  # 'reserved for Micro and Small Enterprises; Medium and Large enterprises are not eligible'
    named = {c for c in ("micro", "small", "medium") if re.search(rf"\b{c}\b", t, re.I)}
    if re.search(r"\bMSMEs?\b", t, re.I) or {"micro", "small", "medium"} <= named:
        return {"micro", "small", "medium"}
    if re.search(r"\bMSEs?\b", t, re.I):
        return {"micro", "small"} | named
    return named or {"micro", "small", "medium"}


def udyam_classes(text: str) -> list[dict[str, Any]]:
    """[{year, cls, date, quote}] from the certificate's 'TYPE OF ENTERPRISE' table, one row per classification year."""
    return [{"year": re.sub(r"\s", "", m.group(1)), "cls": m.group(2).lower(), "date": P.parse_tender_date(m.group(3)),
             "quote": m.group(0)} for m in _CLASS_ROW.finditer(text or "")]


def _enterprise_class_part(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> dict[str, Any]:
    """The class in force on the bid date (the latest classification dated on or before it) against the class asked."""
    req = f"{crit.get('title') or ''}. {crit.get('requirement') or ''}"
    asked = classes_asked(req)
    label = "Enterprise class: " + " or ".join(c.title() for c in ("micro", "small", "medium") if c in asked)
    bid = ctx.bid_date or date.today()
    docs = ctx.company_docs_of("Udyam", "MSME", "NSIC")
    for d in docs:
        meta, pages = ctx.doc(d["id"])
        for n, t in sorted(pages.items()):
            rows = [r for r in udyam_classes(t) if r["date"] and r["date"] <= bid]
            if not rows:
                continue
            r = max(rows, key=lambda x: x["date"])
            number = re.search(r"UDYAM-[A-Z]{2}-\d{2}-\d{5,}", t)
            ids = [bag.add_quote(meta, pages, r["quote"], page=n, extracted_by="pattern", supports=label,
                                 fact=f"Udyam classification {r['year']}: {r['cls'].title()} (from {r['date'].isoformat()})",
                                 values={"class": r["cls"], "year": r["year"]}),
                   bag.add_quote(meta, pages, number.group(0), page=n, extracted_by="pattern", supports=label,
                                 fact=f"Udyam registration {number.group(0)}") if number else None]
            ids = [i for i in ids if i]
            shown = f"the Udyam certificate classifies the bidder as {r['cls'].title()} for {r['year']} (from " \
                    f"{r['date'].isoformat()}), its latest entry on or before the bid date"
            if r["cls"] in asked:
                p = part(label, "tax_registration", MEETS, shown, ids)
            else:
                p = part(label, "tax_registration", DNM, f"{shown}; the row asks for "
                         f"{' or '.join(sorted(c.title() for c in asked))}", ids, noncompliance=ids,
                         fixable=["a Udyam certificate showing a class the row accepts, if the bidder was reclassified"])
                p["needs_review"] = ["enterprise class decides this row: print the current Udyam certificate and confirm "
                                     "whether the tender makes the class a condition or only a preference"]
            return ctx.bid_date_review(p, "the class was read for the run date")
    if docs:
        ev = bag.add_record("company", f"{docs[0].get('file_name')}", fact="Udyam certificate listed in PMS",
                            supports=label, meta={**docs[0], "_id": docs[0]["id"]})
        p = part(label, "tax_registration", UTV, f"a Udyam certificate is in PMS ({docs[0].get('file_name')}); its class "
                 "on the bid date could not be read", [ev], gaps=["enterprise class on the bid date not read"])
        p["needs_review"] = ["read the enterprise class on the Udyam certificate"]
        return p
    return part(label, "tax_registration", UTV, "no Udyam registration certificate in PMS", gaps=["Udyam certificate not "
                "in PMS"], fixable=["Udyam registration certificate"])


# a proof document of the bank account (not 'bank account details', which the bidder only fills in)
_BANK_PROOF = re.compile(r"bank\s+account\s+(?:document|proof)|cancell?ed\s+cheque|bank(?:'s)?\s+(?:letter|mandate|"
                         r"certificate)", re.I)
_PROFILE_DOC = re.compile(r"\b(?:company|organi[sz]ational|organi[sz]ation|corporate|firm'?s?|bidder'?s?)\s+profile\b", re.I)


def _document_part(ctx: Ctx, bag: EvidenceBag, label: str, types: tuple[str, ...], text_rx: str | None,
                   fix: str) -> dict[str, Any]:
    """A registration/filing proven by a company document: its number (or a matching line) quoted from its page."""
    docs = [d for d in ctx.company_docs_of(*types)]
    for d in docs:
        meta, pages = ctx.doc(d["id"])
        number = str(d.get("certificate_number") or "").strip()
        for n, t in sorted(pages.items()):
            quote = None
            if number and len(number) >= 6 and re.sub(r"\s", "", number) in re.sub(r"\s", "", t):
                m = re.search(r"\s*".join(re.escape(c) for c in number if not c.isspace()), t)
                quote = m.group(0) if m else None
            elif text_rx:
                m = re.search(rf"[^\n]*(?:{text_rx})[^\n]*", t, re.I)
                quote = m.group(0).strip() if m else None
            if quote:
                ev = bag.add_quote(meta, pages, quote, page=n, extracted_by="pattern",
                                   fact=f"{label}: {d.get('document_type')} {number}".strip(), supports=label)
                if ev:
                    end, late = own_paper.valid_to("\n".join(pages.values())), own_paper.dated_after(d, ctx.bid_date)
                    if end and ctx.bid_date and end[0] < ctx.bid_date:
                        return part(label, "tax_registration", UTV, f"{d.get('document_type')} {number} ({d.get('file_name')}) ran out before the bid date {ctx.bid_date.isoformat()}: '{end[1]}'; "
                                    "no renewal is in PMS", [ev], gaps=[f"{label} in force on the bid date not in PMS"], fixable=[fix])
                    if late and (entry := own_paper.register_date("\n".join(pages.values()))) and entry[0] <= ctx.bid_date:
                        return part(label, "tax_registration", MEETS, f"{d.get('document_type')} {number} ({d.get('file_name')}), registered since {entry[0].isoformat()}", [ev],
                                    notes=[f"the copy in PMS is dated {late.isoformat()}, after the bid date; the register entry it repeats is of {entry[0].isoformat()}"])
                    if late:
                        return part(label, "tax_registration", PARTIAL, f"{d.get('document_type')} {number} ({d.get('file_name')}) is dated {late.isoformat()}, after the bid date "
                                    f"{ctx.bid_date.isoformat()}", [ev], fixable=[f"{label}: the paper held on the bid date"])
                    return part(label, "tax_registration", MEETS, f"{d.get('document_type')} {number} "
                                f"({d.get('file_name')})".strip(), [ev])
    if docs:
        d = docs[0]
        ev = bag.add_record("company", f"{d.get('file_name')} ({d.get('document_type')} {d.get('certificate_number') or ''})",
                            fact=f"{label} document listed in PMS; its number is not readable on the page",
                            supports=label, meta={**d, "_id": d["id"]})
        return part(label, "tax_registration", PARTIAL, f"{d.get('document_type')} is listed in PMS but its number is "
                    "not readable on the page", [ev], fixable=[f"a legible copy of the {label} certificate"])
    return part(label, "tax_registration", UTV, f"no {label} document in PMS", gaps=[f"{label} not in PMS"],
                fixable=[fix])


_ITR_UP_TO_DATE = re.compile(r"(?:up[\s-]*to[\s-]*date|latest|current|last\s+filed|most\s+recent)\s+(?:income[\s-]*tax"
                             r"\s+returns?|ITRs?)", re.I)


def latest_due_fy(ref: date) -> str:
    """The latest financial year whose income-tax return was due by ``ref`` (due 31 October after the FY ends)."""
    y = ref.year if (ref.month, ref.day) >= (3, 31) else ref.year - 1  # the last FY ending on or before ref
    if ref <= date(y, 10, 31):
        y -= 1  # that year's return is not yet due
    return f"{y - 1}-{str(y)[2:]}"


def _itr_part(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> dict[str, Any]:
    req = condition_text(crit)
    ref = P.as_on_date(req)[0] or ctx.bid_date
    if _ITR_UP_TO_DATE.search(req) and ref:
        # 'up-to-date Income Tax Return': the latest return due by the reference date, not another condition's
        # period (e.g. the company-age window 'since last 07 years' of the same sentence)
        need = latest_due_fy(ref)
        window, how = [need], f"up-to-date: the latest return due by {ref.isoformat()} is for FY {need}"
        later = sorted({f["fy"] for d in ctx.company_docs_of("Income Tax Return") for _, t in ctx.doc(d["id"])[1].items()
                        for f in P.itr_facts(t) if f["fy"] > need})
        window += later[:1]  # a later return is up to date as well
        late: dict[str, tuple[date, list[str]]] = {}
        found_any = _itr_window(ctx, bag, window, late)
        if found_any:
            fy = max(found_any)
            return part(f"Income-tax return (up to date as on {ref.isoformat()})", "tax_registration", MEETS,
                        f"ITR acknowledgement for FY {fy} ({how})", [found_any[fy]])
        if late and ctx.bid_date:
            fy, (filed, ids) = min(late.items())
            return part(f"Income-tax return (up to date as on {ref.isoformat()})", "tax_registration", UTV,
                        f"the FY {fy} return was filed on {filed.isoformat()}, after the bid date "
                        f"{ctx.bid_date.isoformat()} ({how})", ids, gaps=[f"ITR for FY {need} filed after the bid date"],
                        fixable=[f"ITR acknowledgement for FY {need} filed on or before the bid date"])
        return part(f"Income-tax return (up to date as on {ref.isoformat()})", "tax_registration", UTV,
                    f"no ITR acknowledgement for FY {need} or later in PMS ({how})",
                    gaps=[f"ITR for FY {need} not in PMS"], fixable=[f"ITR acknowledgement for FY {need}"])
    per = fy_period(ctx, crit.get("requirement") or "")
    window, how = per["fys"], per["problem"] or per["how"]
    if not window:
        p = part("Income-tax returns", "tax_registration", UTV, f"the financial years could not be set: {how}",
                 gaps=["financial years not determined"])
        return ctx.bid_date_review(p, "the financial years of the income-tax returns could not be set")
    late: dict[str, tuple[date, list[str]]] = {}
    found = _itr_window(ctx, bag, window, late)
    late = {fy: v for fy, v in late.items() if fy not in found}
    missing = [fy for fy in window if fy not in found and fy not in late]
    label = f"Income-tax returns for FY {', '.join(window)}"
    after = "; ".join(f"FY {fy} return filed on {d.isoformat()}, after the bid date {ctx.bid_date.isoformat()}"
                      for fy, (d, _) in sorted(late.items())) if late and ctx.bid_date else ""
    late_ids = [i for _, ids in late.values() for i in ids]
    late_kw = dict(notes=["a return filed after the bid date cannot show the condition on the bid date"],
                   gaps=[f"ITR for FY {fy} filed after the bid date" for fy in sorted(late)]) if late else {}
    if not found:
        if late:
            return part(label, "tax_registration", UTV, f"no return filed by the bid date in PMS ({after})"
                        + (f"; FY {', '.join(missing)} not in PMS" if missing else ""), late_ids,
                        fixable=[f"ITR acknowledgement filed on or before the bid date for FY {', '.join(sorted(late))}"],
                        **late_kw)
        return part(label, "tax_registration", UTV, "no income-tax return acknowledgement for these years in PMS",
                    gaps=[f"ITR for FY {', '.join(window)} not in PMS"], fixable=["ITR acknowledgements"])
    if missing or late:
        why = "; ".join(x for x in (after, f"FY {', '.join(missing)} not in PMS" if missing else "") if x)
        p = part(label, "tax_registration", PARTIAL, f"ITR acknowledgements for FY {', '.join(found)}; {why}",
                 list(found.values()) + late_ids,
                 gaps=([f"ITR for FY {', '.join(missing)} not in PMS"] if missing else []) + late_kw.get("gaps", []),
                 fixable=[f"ITR acknowledgement for FY {', '.join(missing or sorted(late))}"],
                 notes=late_kw.get("notes", []))
        return p
    p = part(label, "tax_registration", MEETS, f"ITR acknowledgements for FY {', '.join(window)} ({how})",
             list(found.values()))
    if re.search(r"\bregular(?:ly)?\b", crit.get("requirement") or "", re.I):  # 'regular in filing returns': the acknowledgements say how they were filed
        late_filed = []
        for d in ctx.company_docs_of("Income Tax Return"):
            for _, t in ctx.doc(d["id"])[1].items():
                m = _FILED_LATE.search(t)
                late_filed += [f"FY {f['fy']} ({' '.join(m.group(0).split())})" for f in P.itr_facts(t)
                               if m and f["fy"] in window]
        if late_filed:
            p["needs_review"] = ["the row asks for regular filing; the acknowledgements show late or updated returns: "
                                 + ", ".join(sorted(set(late_filed)))]
    return p


_FILED_LATE = re.compile(r"139\s*\(\s*4\s*\)(?:\s*-?\s*After\s+due\s+date)?|139\s*\(\s*8A\s*\)(?:\s*-?\s*Updated\s+Return)?", re.I)


_ITR_FILED = re.compile(r"Date\s+of\s+filing\s*[:\-]?\s*(\d{1,2}[\s\-/.](?:[A-Za-z]{3,9}|\d{1,2})[\s\-/.]\d{4})", re.I)


def itr_filing_date(text: str) -> tuple[date, str] | None:
    """The filing date an income-tax return acknowledgement prints ('Date of filing : 30-Dec-2025'), with its quote."""
    m = _ITR_FILED.search(text or "")
    if not m:
        return None
    raw = m.group(1)
    d = P.parse_date(re.sub(r"(\d{1,2})[\-/.]([A-Za-z]{3,9})[\-/.](\d{4})", r"\1 \2 \3", raw))
    return (d, m.group(0)) if d else None


def _itr_window(ctx: Ctx, bag: EvidenceBag, window: list[str],
                late: dict[str, tuple[date, list[str]]] | None = None) -> dict[str, str]:
    """{fy: evidence id} of the returns for ``window`` filed on or before the bid date. A return whose
    acknowledgement prints a filing date after the bid date cannot show the condition on the bid date: it is not
    counted, and is put in ``late`` ({fy: (filing date, evidence ids)}) so the part can name it. A return filed on
    time for the same year is preferred to a later one."""
    found: dict[str, str] = {}
    for d in ctx.company_docs_of("Income Tax Return"):
        meta, pages = ctx.doc(d["id"])
        for n, t in sorted(pages.items()):
            filed = itr_filing_date(t)
            for f in P.itr_facts(t):
                if f["fy"] not in window or f["fy"] in found:
                    continue
                if filed and ctx.bid_date and filed[0] > ctx.bid_date:
                    if late is not None and f["fy"] not in late:
                        ids = [bag.add_quote(meta, pages, q, page=n, extracted_by="pattern", fact=fact, supports="ITR")
                               for q, fact in ((f["quote"], f"income-tax return for AY {f['ay']} (FY {f['fy']})"),
                                               (filed[1], f"return filed on {filed[0].isoformat()}"))]
                        late[f["fy"]] = (filed[0], [i for i in ids if i])
                    continue
                ev = bag.add_quote(meta, pages, f["quote"], page=n, extracted_by="pattern",
                                   fact=f"income-tax return for AY {f['ay']} (FY {f['fy']})", supports="ITR")
                if ev:
                    found[f["fy"]] = ev
    return found


def _pan_part(ctx: Ctx, bag: EvidenceBag) -> dict[str, Any]:
    for meta, pages in _identity_docs(ctx)["pan"]:
        for n, text in pages.items():
            p = P.pan_from_card(text)
            if p:
                ctx.identity["pan"] = p["pan"]
                ev = bag.add_quote(meta, pages, p["quote"], page=n, extracted_by="pattern", fact=f"PAN {p['pan']}",
                                   supports="PAN")
                return part("PAN", "tax_registration", MEETS, f"e-PAN card {p['pan']}", [ev])
    return part("PAN", "tax_registration", UTV, "PAN card not found", gaps=["PAN card not in PMS"])


_PRESENCE_PROOF = re.compile(r"trade\s+licen[cs]e|rent(?:al)?\s+agreement|lease\s+(?:deed|agreement)|leave\s+and\s+licen[cs]e|"
                             r"shop\s*(?:&|and)?\s*establishment|property\s+tax|electricity\s+bill|telephone\s+bill|"
                             r"municipal\s+licen[cs]e", re.I)


_NOT_PROOF = re.compile(r"\bnot\s+(?:a\s+|an\s+|to\s+be\s+(?:treated|construed|considered)\s+as\s+(?:a\s+)?)?(?:valid\s+)?"
                        r"proof\s+of\s+(?:the\s+)?(?:place|address|premises|business|office|location)", re.I)


def office_places(crit: dict[str, Any]) -> list[str]:
    """The named places an office is asked at (India itself is no place: any Indian address is in it)."""
    ask = places.asked(_PREFERENCE.sub(" ", crit.get("requirement") or ""))
    return list(dict.fromkeys(p.name for p in ask.places))


def _doc_address_text(ctx: Ctx, d: dict[str, Any]) -> str:
    """What PMS says about where a document is from: its record (issuer, notes, key lines, dated contexts) and, when
    it can be read, its own text."""
    bits = [str(d.get(k) or "") for k in ("issuing_organisation", "notes", "file_name")]
    bits += [str(x) for x in d.get("key_lines") or []]
    bits += [str(x.get("context") or "") for x in d.get("dates_found") or [] if isinstance(x, dict)]
    try:
        bits += list(ctx.doc(d["id"])[1].values())
    except Exception:  # noqa: BLE001 - the record alone is read when the text cannot be fetched
        pass
    return " ".join(" ".join(bits).split())


def presence_proof_parts(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    """The specific proof of an office the row names ('Trade License copy to be submitted'): that document, looked up
    by its name among the company documents. When the office is asked at a named place, the document proves it only
    with an address AT that place: one from another city, or one that says it is no proof of a place of business,
    proves nothing (Unable to Verify)."""
    text = f"{crit.get('requirement') or ''} {crit.get('evidence_required') or ''}"
    asked_at = office_places(crit)
    out = []
    for m in {x.group(0).lower(): x for x in _PRESENCE_PROOF.finditer(text)}.values():
        name = " ".join(m.group(0).split())
        words = re.findall(r"[a-z]+", name.lower())
        rx = r"\W*(?:and\W*)?".join(re.sub(r"licen[cs]e", "licen[cs]e", re.escape(w)) for w in words if w != "and")
        docs = [d for d in ctx.company_docs() if re.search(rx, f"{d.get('document_type')} {d.get('file_name')}", re.I)]
        label = f"{name[:1].upper()}{name[1:]} (named as proof of the office)"
        if not docs:
            out.append(part(label, "local_presence", UTV, f"no {name} in PMS", gaps=[f"{name} not in PMS"],
                            fixable=[f"{name} of the office"]))
            continue
        d = docs[0]
        ev = bag.add_record("company", f"{d.get('file_name')}", fact=f"{d.get('document_type')} listed in PMS",
                            supports=label, meta={**d, "_id": d["id"]})
        if asked_at:
            where = _doc_address_text(ctx, d)
            there = {p.name for p in places.named(where)} | {p.state for p in places.named(where)}
            hit = [pl for pl in asked_at if pl in there or re.search(rf"\b{re.escape(pl)}\b", where, re.I)]
            issuer = f", issued by {d.get('issuing_organisation')}" if d.get("issuing_organisation") else ""
            if _NOT_PROOF.search(where) or not hit:
                why = ("the document itself says it is not proof of a place of business" if _NOT_PROOF.search(where)
                       else f"no address in {' / '.join(asked_at)} is shown on it")
                p = part(label, "local_presence", UTV, f"{d.get('document_type')} in PMS ({d.get('file_name')}"
                         f"{issuer}), but {why}: it does not prove an office in {' / '.join(asked_at)}",
                         gaps=[f"proof of an office in {' / '.join(asked_at)} not in PMS"],
                         fixable=[f"{name} of the office in {' / '.join(asked_at)}"])
                if ev:
                    bag.not_used[ev] = why
                out.append(p)
                continue
            out.append(part(label, "local_presence", PARTIAL, f"{d.get('document_type')} in PMS ({d.get('file_name')}"
                            f"{issuer}) names {', '.join(hit)}; its full address and validity are not read "
                            "automatically", [ev]))
            continue
        out.append(part(label, "local_presence", PARTIAL, f"{d.get('document_type')} in PMS ({d.get('file_name')}); "
                        "its address and validity are not read automatically", [ev]))
    return out


# a clause that states a preference ('preferably in X', 'an office in Y is desirable', '(Z will be preferred)')
_PREFERENCE = re.compile(r"(?:\b(?:and\s+|or\s+)?|,\s*)(?:preferab\w*|desirab\w*|if\s+possible)\b[^.;)]*|"
                         r"[,;(]?[^,;.()]*\b(?:is|are|will\s+be|shall\s+be)\s+(?:desirable|preferred|preferable|an?\s+"
                         r"advantage|given\s+preference)\b[^,;.)]*\)?", re.I)
_PLACE_ASKED = re.compile(r"\b(?:in|within|at)\s+(?:India|the\s+state|[A-Z][a-z]+)|\bkm\b|\blocal\b", re.I)
# 'specify the nearest support centre, contacts and SLA': a statement the bidder makes, not an office it must have
_STATEMENT = re.compile(r"\b(?:specify|state|indicate|furnish|provide|share|mention)\b[^.;]{0,60}?\b(?:office|centre|"
                        r"center|address|location)", re.I)
_HAS_OFFICE = re.compile(r"\b(?:have|has|having|maintain\w*|own|establish\w*|set\s*up|open)\b[^.;]{0,50}?\b(?:office|"
                         r"centre|center|presence|branch)", re.I)


# 'Registered Office in Mumbai / Navi Mumbai / Thane', 'registered office located at Bengaluru': a company has exactly
# one registered office, so a quoted registered address elsewhere is verified non-compliance
_REG_OFFICE_PLACES = re.compile(r"registered\s+office\s+(?:should\s+be\s+|must\s+be\s+|shall\s+be\s+)?(?:located\s+|situated\s+"
                                r"|based\s+)?(?:in|at|within)\s+(?:the\s+)?(?:city\s+of\s+|state\s+of\s+)?([^.;()]{3,120})",
                                re.I)
_REG_OFFICE_OR = re.compile(r"registered\s+office\s*(?:or|/|and/or)\s*(?:an?\s+|its\s+)?(?:branch|corporate|head|any|"
                            r"local|regional|operational|support|development)|(?:branch|corporate|head|local|regional)\s+"
                            r"office\s*(?:or|/|and/or)\s*registered\s+office", re.I)
_REG_ADDRESS = re.compile(r"registered\s+(?:office|address)\s*(?:of\s+the\s+company\s*)?(?:is\s+|at\s+|:\s*-?\s*|"
                          r"situated\s+(?:at|in)\s+|located\s+at\s+)((?:[^.]|\.(?=\s*\w{1,4}\b))"
                          r"{12,220}?(?:\b\d{6}\b|\b\d{3}\s\d{3}\b)[^.]{0,60})", re.I | re.S)  # past the PIN code to the state


def registered_address(ctx: Ctx) -> tuple[dict, dict, int, str] | None:
    """The bidder's own registered address, quoted from its company documents (incorporation, CA / Udyam
    certificates, MoA), never from a client's papers."""
    for d in ctx.company_docs_of("Incorporation", "CA Certificate", "Udyam", "Memorandum", "GST Registration"):
        meta, pages = ctx.doc(d["id"])
        for n, text in pages.items():
            m = _REG_ADDRESS.search(text)
            if m:
                return meta, pages, n, m.group(0).strip()
    return None


def check_registered_office_place(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> dict[str, Any] | None:
    """A registered office demanded in named places: the quoted registered address names one of them (Meets) or none
    of them (Does Not Meet, verified on the bidder's own document, with a review note). None when the row does not
    demand the registered office itself there, or no registered address is quoted."""
    req = _PREFERENCE.sub(" ", crit.get("requirement") or "")
    m, ask = _REG_OFFICE_PLACES.search(req), places.asked(req)
    india = not ask and bool(m and re.search(r"\bIndia\b", m.group(1)))
    if _REG_OFFICE_OR.search(req) or not (india or ask and ask.registered):
        return None
    got = registered_address(ctx)
    if not got:
        return None
    meta, pages, n, quote = got
    addr = " ".join(quote.split())
    if not any(re.search(rf"\b{re.escape(st)}\b", addr, re.I) for st in P.STATES) and not re.search(r"\b\d{6}\b", addr):
        return None  # the quote must itself show where the office is
    at = places._address("registered", quote, meta, pages, n)
    hit = ["India"] if india else [p.name for p in ask.places if at and at.shows(p)]
    if not hit and (not at or any(p.level == "unknown" or p.level == "state" and not at.states for p in ask.places)):
        return None  # a place the list does not hold, or an address that names no place: no conclusion
    eid = bag.add_quote(meta, pages, quote, page=n, extracted_by="pattern", fact=f"registered office: {addr[:120]}",
                        supports="registered office location")
    if not eid:
        return None
    if hit:
        return part("Registered office in the required place", "local_presence", MEETS,
                    f"registered office in {', '.join(hit)} ({addr[:120]})", [eid])
    p = part("Registered office in the required place", "local_presence", DNM,
             f"the registered office is at '{addr[:150]}', not in {ask.label}", [eid], noncompliance=[eid])
    p["needs_review"] = [f"registered office quoted outside {ask.label}: confirm no change of registered "
                         "office has been filed"]
    return p


_ASKED_FACILITY = re.compile(r"\b(?:(?:own|proper|adequate|necessary|required)\s+)?(?:data\s*cent(?:re|er)s?|(?:[\w-]+\s+){0,2}(?:support|service|development|delivery|training|"
                       r"operations?|call|repair|testing|research)\s+cent(?:re|er)s?|facilit(?:y|ies)|laborator(?:y|ies)|labs?|warehouses?|workshops?|godowns?|plants?|"
                       r"factor(?:y|ies)|R\s*&\s*D(?:\s+\w+)?|C?SOC)\b", re.I)
_OFFICE_WORD = re.compile(r"\b(?:offices?|branch(?:es)?|presence|place\s+of\s+business|headquarters?)\b", re.I)
_PLACES_COUNT = re.compile(r"\boffices?\b[^.;]{0,30}?\b(\d{1,3}|two|three|four|five|six|seven|eight|ten)\s+(?:\(\s*\w+\s*\)\s*)?(?:different\s+)?(?:states|cities|districts|"
                           r"locations|places|regions)\b|\b(\d{1,3}|two|three|four|five|six|seven|eight|ten)\s+(?:\(\s*\w+\s*\)\s*)?(?:[a-z]+\s+){0,2}offices\b", re.I)


def office_not_shown(requirement: str) -> str | None:
    """What the condition asks beyond an office at the places it names: a facility, or a number of offices. An address shows none of these."""
    facility = _ASKED_FACILITY.search(requirement)
    if facility and not _OFFICE_WORD.search(requirement):
        return f"the {' '.join(facility.group(0).split())} asked for"
    if m := re.search(r"\b(?:all|every|each)\s+(?:of\s+)?(?:the\s+)?(?:districts?|states?|cit(?:y|ies)|divisions?|talukas?|blocks?|zones?)\b", requirement, re.I) or _PLACES_COUNT.search(requirement):
        return f"'{' '.join(m.group(0).split())}'"
    return None


# 'its principal place of business or a branch office in Bihar': the GST paper says nothing about the branch
_ANOTHER_OFFICE = re.compile(r"\b(?:or|and/or)\b|/|\b(?:branch|additional|other|any)\s+(?:offices?|places?)\b", re.I)


def check_local_presence(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> dict[str, Any]:
    reg = check_registered_office_place(ctx, crit, bag)
    if reg:
        return reg
    full = crit.get("requirement") or ""
    pref = _PREFERENCE.search(full)
    requirement = _PREFERENCE.sub(" ", full)  # 'preferably in X' is a preference, not a condition
    ask = places.asked(requirement)
    states = list(dict.fromkeys(p.name for p in ask.places))
    if not ask:  # 'local presence in Kerala': the state is named, the office in other words
        states = [s for s in P.STATES if re.search(rf"\b{re.escape(s)}\b", requirement, re.I)]
        ask = places.Asked(tuple(places.Place(s, "state") for s in states), len(states) > 1 and not re.search(r"\bor\b|/|\bany\b", requirement, re.I), " / ".join(states))
    in_india = not states and bool(re.search(r"\b(?:in|within)\s+India\b", requirement, re.I))
    statement = bool(_STATEMENT.search(requirement)) and not _HAS_OFFICE.search(requirement)
    if statement or (not states and not in_india and not _PLACE_ASKED.search(requirement)):
        # no place is required: the bidder states its office / support centre
        p = part("Office / support location", "local_presence", UTV, "the requirement names no place; the bidder "
                 "states its office or support location", decided_by="rule")
        p["formality"] = True
        p["actions"] = ["state the office / support centre, contacts and escalation as the tender asks"]
        return p
    radius = re.search(r"(\d+)\s*km\s+(?:from|of)\s+([A-Z][A-Za-z]+)", requirement)
    ids, found_states = [], set()
    got = _gst_cert(ctx)
    if got:
        meta, pages, n, g = got
        if g.get("state_quote"):
            ids.append(bag.add_quote(meta, pages, g["state_quote"], page=n, extracted_by="pattern",
                                     fact=f"GST principal place of business in {g['state']}", supports="office location"))
            found_states.add(g["state"].title())
        code = P.STATE_CODES.get(g["gstin"][:2])
        ids.append(bag.add_quote(meta, pages, g["gstin_quote"], page=n, extracted_by="pattern",
                                 fact=f"GSTIN state code {g['gstin'][:2]} = {code}", supports="office location"))
        if code:
            found_states.add(code)
    dated = lambda d: str(d.get("issue_date") or "")  # noqa: E731 - the newest copy the bidder held on the bid date, not one that had run out
    held = [d for d in ctx.company_docs_of("ISO Certificate") if not own_paper.dated_after(d, ctx.bid_date) and dated(d)] or ctx.company_docs_of("ISO Certificate")
    for d in sorted(held, key=dated, reverse=True)[:1]:
        meta, pages = ctx.doc(d["id"])
        for n, text in pages.items():
            for sm in P.state_mentions(text)[:1]:
                ids.append(bag.add_quote(meta, pages, sm["quote"], page=n, extracted_by="pattern",
                                         fact=f"registered address on the ISO certificate is in {sm['state']}",
                                         supports="office location"))
                found_states.add(sm["state"])
    own = places.of_bidder(ctx)
    if ask.registered or ask.head:  # a branch or a place of business elsewhere never shows the registered office
        own, found_states = [a for a in own if a.kind == "registered"], set()
    shown = {p: next((a for a in own if a.shows(p)), None) or (p.level == "state" and p.name in found_states) for p in ask.places}
    for a in dict.fromkeys(id(a) for a in shown.values() if a and a is not True):
        a = next(x for x in own if id(x) == a)
        ids.append(bag.add_quote(a.meta, a.pages, a.quote, page=a.page, extracted_by="pattern", supports="office location",
                                 fact=f"{a.kind if a.kind != 'other' else 'an'} address in {', '.join(sorted(a.towns or a.districts or a.states))}"))
    ids = [i for i in ids if i]
    hit = list(dict.fromkeys(p.name for p, a in shown.items() if a))
    absent = list(dict.fromkeys(p.name for p, a in shown.items() if not a)) if ask.every else []
    found_states |= {st for a in own for st in a.states}
    pref_note = [f"preference, not a condition: '{' '.join(pref.group(0).split())[:120]}'"] if pref else []
    if hit or (in_india and found_states & set(P.STATE_CODES.values())):
        where_ok = ", ".join(hit) if hit else f"{', '.join(sorted(found_states))} (India)"
        lacking = f"an office in {', '.join(absent)}" if absent else office_not_shown(requirement)
        if lacking:
            p = part("Office within the required area", "local_presence", PARTIAL, f"registered office / principal place of business in {where_ok}; "
                     f"not shown: {lacking}", ids, notes=pref_note, gaps=[f"not shown: {lacking}"], fixable=[f"a paper that shows {lacking}"])
            p["needs_review"] = [f"not checked: {lacking}; the company's address alone does not show it"]
            return p
        done = part("Office within the required area", "local_presence", MEETS,
                    f"registered office / principal place of business in {where_ok}", ids, notes=pref_note)
        if ask.head:
            done["needs_review"] = ["the papers show the registered office there; confirm that it is also the head / corporate office"]
        return done
    undertaking = re.search(r"\bundertaking\b[^.;]{0,200}?\b(?:will|shall)\s+(?:establish|open|set\s*up)[^.;]{0,160}|"
                            r"\bwho\s+do\s+not\s+have\b[^.;]{0,120}?\b(?:shall|will|must)\s+(?:establish|open|set\s*up)"
                            r"[^.;]{0,160}|\bor\s+(?:an?\s+)?undertaking\b[^.;]{0,160}|\bundertak(?:e|ing)\s+(?:to|for)\s+(?:the\s+)?"
                            r"(?:establish|open|set\s*(?:ting)?\s*up)"
                            r"[^.;]{0,160}|\b(?:or|else|otherwise)\b[^.;]{0,40}?\b(?:commit\w*\s+to\s+|shall\s+|will\s+)"
                            r"(?:establish\w*|open\w*|set\s*(?:ting)?\s*up)[^.;]{0,160}", requirement, re.I)
    where = ", ".join(sorted(found_states)) or "no state found"
    towns = sorted({t for a in own for t in a.towns or a.districts})
    if any(p.level != "state" for p in ask.places) and towns:
        where = f"{', '.join(towns)} ({where})"
    states = [ask.label] if ask else states
    if undertaking:
        p = part("Office within the required area", "local_presence", UTV,
                 f"office found in {where}, not in {', '.join(states) or 'the required area'}; the requirement accepts "
                 "an undertaking instead", ids)
        p["actions"] = [f"submit the undertaking the requirement allows ({' '.join(undertaking.group(0).split())[:160]})"]
        p["formality"] = True
        return p
    given = next((a for a in own if a.kind != "registered" and a.towns), None) if re.search(r"principal\s+place\s+of\s+business", requirement, re.I) and not _ANOTHER_OFFICE.search(requirement) else None
    if given and not radius and all(p.level != "unknown" for p in ask.places) and ids:  # the GST paper names it: another town is a fact, not a gap
        p = part("Principal place of business in the required place", "local_presence", DNM, f"the GST certificate gives {where}, not {ask.label}", ids, noncompliance=ids)
        p["needs_review"] = [f"principal place of business outside {ask.label}: confirm that the registration has not been amended"]
        return p
    if radius and ids:
        return part("Office within the required area", "local_presence", UTV,
                    f"office found in {where}; distance to {radius.group(2)} not computed",
                    ids, gaps=["office distance not verified"])
    if ids:
        return part("Office within the required area", "local_presence", UTV,
                    f"office found in {where}, not in {', '.join(states) or 'the required area'}", ids,
                    gaps=[f"office in {', '.join(states) or 'the required area'} not shown"])
    return part("Office within the required area", "local_presence", UTV, "no office address found in PMS",
                ids, gaps=["office address proof not found"])


def id_crosscheck(ctx: Ctx) -> list[str]:
    """GSTIN / CIN printed on company documents vs the issuing authority's certificate; GSTIN vs PAN."""
    if "gstin" not in ctx.identity or "legal_name" not in ctx.identity:
        got = _gst_cert(ctx)
        if got:
            ctx.identity["gstin"] = got[3]["gstin"]
            if got[3].get("legal_name"):
                ctx.identity["legal_name"] = got[3]["legal_name"]
    if "pan" not in ctx.identity:
        for meta, pages in _identity_docs(ctx)["pan"]:
            for text in pages.values():
                p = P.pan_from_card(text)
                if p:
                    ctx.identity["pan"] = p["pan"]
    if "cin" not in ctx.identity or "incorporated" not in ctx.identity:  # before the first row, so no row's question depends on the rows judged before it
        for meta, pages in _identity_docs(ctx)["incorporation"]:
            for text in pages.values():
                if m := re.search(r"Corporate Identity Number\s*:?\s*([LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6})", text):
                    ctx.identity.setdefault("cin", m.group(1))
                for inc in P.incorporation_dates(text)[:1]:
                    ctx.identity.setdefault("incorporated", inc["date"])
    company_ids = {d["id"] for d in ctx.company_docs()}
    gst_mentions, cin_mentions = [], []
    for (doc_id, _, _), (meta, pages) in list(ctx._docs.items()):
        if doc_id not in company_ids:
            continue
        for n, text in pages.items():
            for m in P.gstin_mentions(text):
                gst_mentions.append({**m, "file_name": meta.get("file_name"), "page": n})
            for m in P.cin_mentions(text):
                cin_mentions.append({**m, "file_name": meta.get("file_name"), "page": n,
                                     "where": "certificate body" if "Corporate Identity" in m["quote"] else "letterhead"})
    flags = []
    gstin, pan, cin = ctx.identity.get("gstin"), ctx.identity.get("pan"), ctx.identity.get("cin")
    if gstin:
        flags += id_variants(gstin, gst_mentions, "GSTIN")
    if gstin and pan and not gstin_pan_consistent(gstin, pan):
        flags.append(f"GSTIN {gstin} does not embed PAN {pan}")
    if cin:
        flags += id_variants(cin, cin_mentions, "CIN")
        listed = {m["value"] for m in cin_mentions if m["value"][1:] == cin[1:] and m["value"] != cin}
        if listed:
            ctx.identity["cin_current"] = sorted(listed)[0]
    ctx.id_flags = flags
    return flags


# ---------------------------------------------------------------- personnel

ROLE_KEYWORDS = [
    (r"\bdevelop|\bprogramm|software engineer", ["DEVELOPER"]),
    (r"\bQA\b|quality assurance|\btest", ["TEST", "QA"]),
    (r"\bsupport\b", ["SUPPORT"]),
    (r"project manager", ["PROJECT MANAGER"]),
    (r"designer|\bUI\b|\bUX\b", ["DESIGNER"]),
    (r"business analyst", ["BUSINESS ANALYST"]),
    (r"database|DBA", ["DATABASE"]),
    (r"network", ["NETWORK"]),
    (r"security", ["SECURITY"]),
]


# words of a role that every such job title implies; what remains must stand in the designation ('Java' of a Java developer)
_ROLE_COMMON = set("""expert experts specialist specialists engineer engineers professional professionals officer officers staff personnel executive senior junior sr jr lead leads team member members
resource resources consultant consultants head in-charge incharge associate assistant qualified certified experienced dedicated full time fulltime regular permanent onsite on-site and of the for a an with
software application applications it ict system systems technical administrator administrators key""".split())
_TITLE_SAME = {"dba": "database", "qa": "test", "quality": "test", "assurance": "test", "testing": "test", "tester": "test", "programmer": "develop", "programming": "develop", "ui": "design", "ux": "design",
               "info": "information", "infosec": "security"}


def _role_words(text: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z]+(?:[+#.][a-z0-9+#]+)*[+#]*", (text or "").lower()):
        if w not in _ROLE_COMMON:
            out.add(re.sub(r"(?<=[a-z]{4})(?:ers?|ment|ing|s)$", "", _TITLE_SAME.get(w, w)))
    return out


def _holds_role(role: str, designation: str) -> bool:
    """The designation says the whole role: every word of it that is not common to all such titles ('information security' is not shown
    by SECURITY GUARD, 'Java developer' not by PHP DEVELOPER). Of 'IT professionals / software developers' one is enough."""
    have = _role_words(designation)
    role = re.split(r"\s[-–:]\s|\(", role or "")[0]  # 'Development Lead - Finance module': the title, then where it is used
    return any(need <= have for alt in re.split(r"/|,|\bor\b", role or "") if (need := _role_words(alt))) or not _role_words(role)


# a headcount: the number is the requirement ('50 technically qualified employees on payroll', 'a team of 50-100
# experts', '200 IT professionals'); a range counts from its lower end
_HEAD_ADJ = (r"(?:permanent|full[\s-]?time|regular|on-?roll|technical(?:ly)?|qualified|IT|ICT|skilled|professional|"
             r"experienced|certified|trained|domain|software|in-?house|dedicated)")
_HEAD_NOUN = (r"(?:employees|staff|personnel|manpower|persons|people|workers|professionals|experts|workforce|"
              r"resources|team\s+members|headcount)")
# '150 (One Hundred Fifty) staff', '100 nos. of employees'
_COUNT_TAIL = r"(?:\s*\([A-Za-z][A-Za-z\s-]{2,40}\))?(?:\s*nos?\b\.?(?:\s+of)?)?"
_HEADCOUNT = re.compile(rf"(\d[\d,]*)(?:\s*(?:-|–|to)\s*\d[\d,]*)?\s*\)?{_COUNT_TAIL}\s+(?:{_HEAD_ADJ}\s+){{0,3}}{_HEAD_NOUN}\b"
                        r"(?P<rest>[^.;,]{0,40})", re.I)
# 'PQ 5 Manpower Strength', 'Sr. No. 5 Staff', 'Clause 7 Personnel': the number is the row's label, not a count
_ROW_LABEL = re.compile(r"(?:\b(?:[PT]Q|EC|Sr|Sl|S|No|Nos|Clause|Cl|Section|Sec|Para|Point|Item|Row|Annexure|Table|Page|Form|"
                        r"Criteri(?:on|a))\b\s*[.:\-]*\s*(?:No\b\.?\s*:?\s*)?|\d\.)$", re.I)


# '18 Personnel: All persons ...', '19 Staff Welfare: ...': a numbered heading
_HEADING_AFTER = re.compile(r"\s+(?:[A-Z][A-Za-z]+\s+){0,2}[A-Z][A-Za-z]+\s*(?::|[-–]\s)")


def _headcounts(text: str) -> list[re.Match]:
    """Each 'N employees' of the text, without numbers that only label a row or clause."""
    out, at = [], 0
    while m := _HEADCOUNT.search(text or "", at):
        if _ROW_LABEL.search(text[max(0, m.start() - 24):m.start()]) or (
                re.search(r"(?:^|[.;:\n])\s*$", text[:m.start()]) and _HEADING_AFTER.match(text, m.end(1))):
            at = m.end(1)  # the count may stand right after the label ('PQ 5 Manpower: at least 50 employees')
        else:
            out.append(m)
            at = max(m.end(), m.start() + 1)
    return out


# 'N employees, including technical, implementation and support personnel': the roles describe the total
_TOTAL_INCLUDING = re.compile(r"\b(?:employees|staff|personnel|manpower)\b[^.;]{0,30}?\b(?:including|incl\.?|comprising|"
                              r"consisting\s+of|covering)\b", re.I)


_MONTH_NAMES = ("january february march april may june july august september october november december").split()
_MONTH_RX = r"(jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*\.?"
_GENERIC_ROLE = re.compile(rf"^\s*(?:total\s+|all\s+)?(?:{_HEAD_ADJ}\s+){{0,3}}{_HEAD_NOUN}\s*$", re.I)
# conditions on WHERE people studied or which credential they hold: the staff register cannot answer them
_QUALIFIER = re.compile(r"premier\s+institut|\bNIRF\b|QS\s+World|Times\s+Higher|World\s+University\s+Rank|\bIITs?\b|"
                        r"\bNITs?\b|institut\w*\s+of\s+(?:national\s+)?importance|(?:graduat\w*|degree|qualified)\s+from\s+"
                        r"(?:a\s+)?(?:recogni[sz]ed|reputed|premier|top)|ranked\s+(?:among|within|in)", re.I)


def _ecr_docs(ctx: Ctx) -> list[tuple[dict, int, tuple[int, int] | None]]:
    """EPF ECR returns in PMS: (document, members, (year, month) of the wage month) from the document record."""
    out = []
    for d in ctx.company_docs_of("PF Return", "ECR"):
        name = f"{d.get('file_name') or ''} {d.get('title') or ''}"
        m = re.search(r"\((\d+)\s+members\)", name)
        if not m:
            continue
        w = re.search(rf"wage\s+month\s+{_MONTH_RX}\s*,?\s*(20\d{{2}})", name, re.I)
        period = (int(w.group(2)), _MONTH_NAMES.index(next(n for n in _MONTH_NAMES if n.startswith(w.group(1).lower())))
                  + 1) if w else None
        out.append((d, int(m.group(1)), period))
    return out


def payroll_period(text: str) -> tuple[int, int] | None:
    """The month a requirement asks the payroll proof for ('EPFO ECR/challan for March 2026'; else 'as on
    31.03.2026')."""
    m = re.search(rf"(?:ECR|challan|return|payroll|wage|EPF)[^.;]{{0,60}}?\b(?:for|of)\s+(?:the\s+)?(?:(?:wage\s+)?month\s+(?:of\s+)?)?"
                  rf"{_MONTH_RX}\s*[,'-]?\s*(20\d{{2}})", text or "", re.I)
    if m:
        return int(m.group(2)), _MONTH_NAMES.index(next(n for n in _MONTH_NAMES if n.startswith(m.group(1).lower()))) + 1
    ref, how = P.reference_date(text, None)
    return (ref.year, ref.month) if ref else None


def _ecr_month(d: dict, period: tuple[int, int] | None) -> tuple[int, int] | None:
    """The month an EPF return speaks for: its wage month; else the month before it was issued (a return is filed for
    the previous month); None when neither is recorded."""
    if period:
        return period
    m = re.match(r"(20\d{2})-(\d{2})", str(d.get("issue_date") or ""))
    if not m:
        return None
    y, mo = int(m.group(1)), int(m.group(2))
    return (y, mo - 1) if mo > 1 else (y - 1, 12)


def _ecr_label(p: tuple[int, int] | None) -> str:
    return f"wage month {_MONTH_NAMES[p[1] - 1].title()[:3]} {p[0]}" if p else "wage month not stated"


def _payroll_cutoff(ctx: Ctx, text: str) -> tuple[tuple[int, int] | None, tuple[int, int] | None, str]:
    """(the period asked for, the last month payroll evidence may speak for, what that limit is). Evidence dated after
    the bid date (or the row's own reference date) does not show the count on that date."""
    target = payroll_period(text)
    if target:
        return target, target, f"the period asked ({_ecr_label(target)[11:]})"
    ref, how = P.reference_date(text, ctx.bid_date)
    if not ref:
        return None, None, ""
    what = f"the bid date ({ref:%d/%m/%Y})" if how == "bid date" else f"the reference date ({ref:%d/%m/%Y})"
    return None, (ref.year, ref.month), what


def pick_ecr(ctx: Ctx, text: str) -> dict[str, Any] | None:
    """The EPF return for the period the requirement asks for; else the latest one on or before the bid date (or the
    row's reference date), saying so. A return for a later month never counts for that date: None then (see
    later_ecr_note)."""
    docs = _ecr_docs(ctx)
    if not docs:
        return None
    target, cutoff, what = _payroll_cutoff(ctx, text)
    exact = [x for x in docs if target and x[2] == target]
    if exact:
        d, members, period = exact[0]
        note = ""
    else:
        usable = [x for x in docs if not cutoff or (_ecr_month(x[0], x[2]) or (0, 0)) <= cutoff]
        if not usable:
            return None
        d, members, period = max(usable, key=lambda x: (_ecr_month(x[0], x[2]) or (0, 0),
                                                         str(x[0].get("issue_date") or "")))
        note = (f"the requirement asks for {_ecr_label(target)}, which is not in PMS; the latest on or before it is "
                "used" if target else "")
    return {"doc": d, "members": members, "period": _ecr_label(period), "note": note}


def later_ecr(ctx: Ctx, text: str) -> tuple[str, int, str] | None:
    """When every EPF return in PMS is for a month after the date the count is asked for: (a note naming the earliest
    of them, its members, its wage month)."""
    docs = _ecr_docs(ctx)
    _, cutoff, what = _payroll_cutoff(ctx, text)
    if not docs or not cutoff or pick_ecr(ctx, text):
        return None
    d, members, period = min(docs, key=lambda x: _ecr_month(x[0], x[2]) or (9999, 12))
    return (f"the only EPF ECR returns in PMS are for months after {what} (earliest: {d.get('file_name')}, "
            f"{_ecr_label(period)}, {members} members); a later return is not used for the count on that date", members, _ecr_label(period))


# how many months after the date asked an EPF return still supports (never proves) the count on that date
_LATER_ECR_MONTHS = 12


def later_ecr_support(ctx: Ctx, text: str, need: int) -> dict[str, Any] | None:
    """The earliest EPF return after the date asked, when it lists at least ``need`` members within a year of it: the
    payroll proof exists for the wrong month (Partially Meets), as a turnover certificate for a wrong window does."""
    docs = _ecr_docs(ctx)
    target, cutoff, what = _payroll_cutoff(ctx, text)
    if not docs or not cutoff or pick_ecr(ctx, text):
        return None
    d, members, period = min(docs, key=lambda x: _ecr_month(x[0], x[2]) or (9999, 12))
    # the return to obtain: the month asked, else the last wage month that had ended on the date
    missing = target or ((cutoff[0], cutoff[1] - 1) if cutoff[1] > 1 else (cutoff[0] - 1, 12))
    month = _ecr_month(d, period)
    if not month or members < need:
        return None
    gap = (month[0] - cutoff[0]) * 12 + month[1] - cutoff[1]
    return {"doc": d, "members": members, "period": _ecr_label(month), "months": gap, "what": what,
            "missing": _ecr_label(missing)} \
        if 0 < gap <= _LATER_ECR_MONTHS else None


def later_ecr_note(ctx: Ctx, text: str) -> str | None:
    later = later_ecr(ctx, text)
    return later[0] if later else None


# the payroll proof (EPF members) far below the staff register: the register may hold people not on the payroll
_EPF_GAP = 0.5


def epf_gap_review(p: dict[str, Any], members: int | None, register: int | None, period: str) -> dict[str, Any]:
    if members is not None and register and members < _EPF_GAP * register:
        line = (f"the EPF return ({period}) lists {members} members, under half of the {register} people on the PMS "
                "staff register: the register may count people who are not on the payroll")
        p["explanation"] = f"{p.get('explanation') or ''}; review: {line}"
        p["needs_review"] = list(p.get("needs_review") or []) + [f"staff register and EPF return far apart "
                                                                 f"({register} vs {members})"]
    return p


def _record_ecr(bag: EvidenceBag, ecr: dict, supports: str) -> str:
    d = ecr["doc"]
    return bag.add_record("company", f"{d['file_name']} (issued {d.get('issue_date')})",
                          fact=f"EPF ECR return ({ecr['period']}) lists {ecr['members']} members", supports=supports,
                          meta={**d, "_id": d["id"]}, values={"epf_members": ecr["members"], "period": ecr["period"]})


def mark_shortfall(p: dict[str, Any], required: int, shown: int, source: str, period: str, measure: str) -> dict:
    """A payroll proof that shows fewer people than required: a structured entry, a plain first line in the
    explanation and the gaps, and needs_review. The verdict mapping is not changed here (policy decision open)."""
    p["shortfall"] = {"required": required, "shown": shown, "source": source, "period": period, "measure": measure}
    line = f"Shortfall: {measure} shows {shown} against {required} required ({source}, {period})."
    p["explanation"] = line + " " + str(p.get("explanation") or "")
    p["gaps"] = [line] + [g for g in p.get("gaps") or [] if g != line]
    p["needs_review"] = (p.get("needs_review") or []) + [
        f"payroll proof shows {shown} against {required} required; whether that is Does Not Meet is a policy decision"]
    return p


_STAFF_KIND = re.compile(r"\b\d[\d,]*\s*\)?" + _COUNT_TAIL + r"\s+(?P<k>(?:(?:" + _HEAD_ADJ[3:-1] + r")\s+){0,3})(?P<n>" + _HEAD_NOUN[3:-1] + r"|engineers|developers)\b", re.I)
_ANY_STAFF = re.compile(r"\b(?:permanent|full[\s-]?time|regular|on-?roll|in-?house|dedicated|domain)\b", re.I)
_BY_DESIGNATION = ("DEVELOPER", "TEST", "QA", "DESIGNER", "DATABASE", "NETWORK", "SECURITY", "SUPPORT")


def staff_kind(text: str) -> str | None:
    """The kind of staff a headcount asks for ('technically qualified', 'IT professionals'); None for a plain headcount. 'N employees,
    including technical and support personnel' describes the total."""
    if _TOTAL_INCLUDING.search(text or ""):
        return None
    m = _STAFF_KIND.search(text or "")
    if not m:
        return None
    adj = " ".join(_ANY_STAFF.sub(" ", m.group("k")).split())
    noun = m.group("n").lower()
    return f"{adj} {noun}".strip() if adj or noun in ("professionals", "experts", "engineers", "developers") else None


def _staff_of_kind(ctx: Ctx, kind: str, company: str | None, need: int, bag: EvidenceBag, label: str) -> dict[str, Any]:
    """Designations on the register show who does software or IT work; they never show a qualification or certificate."""
    if re.search(r"qualified|certified|skilled|trained|experienced", kind, re.I) or not re.search(r"\b(?:IT|ICT|software|technical|developers?|engineers?)\b", kind, re.I):
        return {"why": "the register and the EPF return do not state it"}
    people: set[str] = set()
    try:
        for word in _BY_DESIGNATION:
            res = ctx.pms.get("staff", designation=word, company=company)
            people |= {str(s.get("id") or f"{word}{k}") for k, s in enumerate(res.get("staff") or [])}
    except PMSError:
        return {"why": "the designations could not be read"}
    if len(people) < need:
        return {"why": f"{len(people)} have such a designation on the register"}
    ev = bag.add_record("staff", f"PMS staff register ({company or 'all companies'}): {len(people)} people with a software or IT designation",
                        fact=f"{len(people)} people with a software or IT designation", supports=label, values={"count": len(people)})
    return {"ids": [ev], "why": f"{len(people)} people on the register have a software or IT designation"}


def _headcount_parts(ctx: Ctx, crit: dict, bag: EvidenceBag, counts: list[tuple[int, str]], company: str | None,
                     by_company: dict) -> list[dict[str, Any]]:
    """'Minimum of 250 employees on the rolls': the total staff register vs the EPF return for the period asked.
    The register is PMS's own record (it can support but not refute: it may be incomplete); the EPF return is the
    payroll proof tenders ask for."""
    req = f"{crit.get('requirement') or ''} {crit.get('evidence_required') or ''}"
    register = by_company.get(company) if company else None
    ecr = pick_ecr(ctx, req)
    reg_ev = bag.add_record("staff_stats", f"PMS staff register: {register} {company or ''} people", fact=f"{register} "
                            f"people on the PMS staff register ({company})", supports="headcount",
                            values={"count": register}) if register else None
    ecr_ev = _record_ecr(bag, ecr, "headcount") if ecr else None
    later_info = None if ecr else later_ecr(ctx, req)
    later = later_info[0] if later_info else None
    parts = []
    for n, scope in counts:
        label = f"At least {n} employees{(' ' + scope.strip()) if scope.strip() else ''}"
        ids = [i for i in (reg_ev, ecr_ev) if i]
        members = ecr["members"] if ecr else None
        support = later_ecr_support(ctx, req, n) if later and (register or 0) >= n else None
        if support:
            m = support["months"]
            p = part(label, "personnel", PARTIAL, f"the earliest EPF ECR return on file ({support['period']}, {m} month"
                     f"{'s' if m > 1 else ''} after {support['what']}) lists {support['members']} members, at least the {n} "
                     f"asked, and the staff register (undated) holds {register}; the count on the date itself is still to be "
                     "shown", [i for i in (_record_ecr(bag, support, label), reg_ev) if i],
                     gaps=[f"payroll proof for {n} employees on the date asked: the EPF return for {support['missing']} is "
                           "not in PMS"],
                     fixable=[f"EPF ECR return for {support['missing']}"])
            p["needs_review"] = [f"the EPF return on file ({support['period']}) is later than {support['what']}; the return for "
                                 f"{support['missing']} is missing"]
            if re.search(r"qualif|technical|\bIT\b|software|professional", f"{crit.get('title')} {scope} "
                         f"{crit.get('requirement') or ''}", re.I):
                p["notes"].append("the EPF return counts every member; the qualified staff are to be named in the HR letter")
            epf_gap_review(p, support["members"], register, support["period"])
        elif later:
            p = part(label, "personnel", UTV, f"{register or 'no'} on the staff register (an undated record); {later}",
                     ids, gaps=[f"payroll proof for {n} employees on or before the date asked not shown"],
                     fixable=["EPF ECR / payroll records for a month on or before the bid date"])
            p["notes"].append(later)
            p["needs_review"] = ["payroll proof in PMS is only for months after the date the count is asked for"]
            epf_gap_review(p, later_info[1], register, later_info[2])
        elif register is None and not ecr:
            p = part(label, "personnel", UTV, "no staff register or EPF return in PMS")
        elif ecr and members >= n and (register or 0) >= n:
            p = part(label, "personnel", MEETS, f"{register} on the staff register; the EPF ECR return "
                     f"({ecr['period']}) lists {members} members", ids)
        elif (register or 0) >= n:
            p = part(label, "personnel", PARTIAL, f"{register} on the staff register, but the EPF ECR return "
                     f"(the payroll proof, {ecr['period'] if ecr else 'none'}) lists {members if ecr else 'no'} members",
                     ids, gaps=[f"payroll proof for {n} employees not shown"],
                     fixable=["EPF ECR / payroll records covering all employees on the rolls"])
            p["needs_review"] = ["staff register and EPF return disagree"]
        else:
            p = part(label, "personnel", UTV, f"only {register or 0} on the staff register and "
                     f"{members if ecr else 'no'} EPF members: {n} not shown (the register may be incomplete)",
                     ids, gaps=[f"{n} employees not shown"],
                     fixable=["HR/CA certificate of employee strength with EPF records"])
        kind = staff_kind(req)
        if kind and p["verdict"] == MEETS:  # both counts are of everybody on the payroll
            shown = _staff_of_kind(ctx, kind, company, n, bag, label)
            if shown.get("ids"):
                p["evidence_ids"] += shown["ids"]
                p["explanation"] += f"; {shown['why']}"
            else:
                p.update(verdict=PARTIAL, explanation=f"{p['explanation']}; not checked: whether {n} of them are {kind} ({shown['why']})")
                p["gaps"] = [*p["gaps"], f"{n} {kind} staff not shown"]
                p["needs_review"] = [*(p.get("needs_review") or []), f"not checked: that {n} of the staff are {kind}"]
        if ecr and members < n:
            mark_shortfall(p, n, members, ecr["doc"]["file_name"], ecr["period"], "the EPF ECR return")
        if ecr and ecr["note"]:
            p["notes"].append(ecr["note"])
        if ecr:
            epf_gap_review(p, members, register, ecr["period"])
        parts.append(p)
    return parts


def _qualification_part(ctx: Ctx, crit: dict, role: str, count: Any, bag: EvidenceBag) -> dict[str, Any]:
    """A condition on where staff studied or which credential they hold ('from Premier Institutes', 'NIRF top
    100'): the PMS staff register records degrees, not institutes, so it cannot be shown from PMS."""
    req = crit.get("requirement") or ""
    cond = _QUALIFIER.search(req)
    certificate = [d for d in ctx.company_docs() if re.search(r"(?:HR|human\s+resource|director)[^.]{0,40}certificate|"
                                                              r"manpower\s+certificate|employee\s+strength",
                                                              f"{d.get('document_type')} {d.get('file_name')}", re.I)]
    need = f"{int(count)} " if isinstance(count, (int, float)) and count else ""
    expl = (f"the requirement counts {need}{role} by a qualification condition ('{cond.group(0)}'); the PMS staff "
            "register records degrees but not the institute, and "
            + ("a staff certificate is listed in PMS but does not state institutes"
               if certificate else "no Director/HR certificate of such staff is in PMS"))
    return part(role, "personnel", UTV, expl, gaps=[f"{role}: institute/qualification condition not recorded in PMS"],
                fixable=["Director/HR certificate listing the qualified staff with their institutes"])


# 'at least 100 on its payroll', 'minimum 250 persons on rolls': a headcount without the word 'employees'
_ON_PAYROLL = re.compile(r"(\d[\d,]*)\s*\)?\s+(?:\w+\s+){0,3}?on\s+(?:its\s+|the\s+|their\s+|company'?s?\s+|"
                         r"(?:the\s+)?(?:bidder|firm|agency|company)['’]?s?\s+)?(?:payroll|pay\s+roll|rolls?)\b", re.I)


# staff counted at a named place: 'at their office in <place>', 'based at <place>', 'stationed in <place>'
_STAFF_PLACE = re.compile(r"\b(?:at|in|from)\s+(?:their|its|his|the(?:ir)?|own|the\s+bidder'?s?)?\s*(?:own\s+)?"
                          r"(?:registered\s+|branch\s+|local\s+|development\s+|regional\s+)?(?:offices?|premises|"
                          r"centres?|centers?|facilit(?:y|ies)|branch(?:es)?|units?)\s+(?:in|at|located\s+(?:in|at)|"
                          r"situated\s+(?:in|at))\s+(?P<a>[^.;()]{2,60})|\b(?:based|located|stationed|posted|deployed|"
                          r"working)\s+(?:at|in|out\s+of|from)\s+(?P<b>(?-i:[A-Z])[^.;()]{1,60})", re.I)
_NOT_A_PLACE = re.compile(r"^(?:India|the\s+country|any\s+|all\s+|the\s+(?:project|client|site)|project|site|client|"
                          r"respective)", re.I)


def staff_place(requirement: str) -> str | None:
    """The place the counted staff must be at, when the requirement names one (not 'India' or 'the project')."""
    for m in _STAFF_PLACE.finditer(requirement or ""):
        place = re.split(r"\s+(?:for|with|during|as\s+on|as\s+of|on\s+(?:its|the|their)|and\s+(?:should|must|shall"
                         r"|having))\b|,", (m.group("a") or m.group("b") or "").strip(), maxsplit=1, flags=re.I)[0]
        place = place.strip(" .,-/")
        if place and not _NOT_A_PLACE.match(place):
            return place
    return None


def _at_place(p: dict[str, Any], place: str) -> dict[str, Any]:
    """A count shown company-wide does not show the count at the named place: never Meets or Partially Meets on it."""
    if p.get("verdict") in (MEETS, PARTIAL):
        p["verdict"] = UTV
        p["explanation"] = (f"the requirement counts staff at {place}; the PMS staff register and the EPF return count "
                            f"staff company-wide and no PMS record ties them to {place} (company-wide: "
                            f"{p['explanation']})")
    p["gaps"] = list(p.get("gaps") or []) + [f"staff at {place} not shown"]
    p["fixable"] = list(p.get("fixable") or []) + [f"HR / Director certificate of the staff posted at {place}"]
    p["needs_review"] = list(p.get("needs_review") or []) + [f"headcount at a named place ({place}): check the "
                                                             "office-wise staff list"]
    p["place"] = place
    return p


# ---------------------------------------------------------------- staff counted by the certificates they hold

# '5 certified professionals', '10 OEM certified engineers': a count of people holding a certificate, not a job title
_CERT_NOUN = r"(?:professionals?|engineers?|experts?|specialists?|personnel|staff|employees|resources|members|people|persons)"
_CERTIFIED_TEXT = re.compile(rf"(\d[\d,]*)\s*\+?\s*\)?\s+(?!(?:years?|yrs?)\b)(?:\w+\s+){{0,3}}?(?:certified|accredited)\s+(?:\w+\s+){{0,2}}?"
                             rf"{_CERT_NOUN}\b(?P<rest>[^.;]{{0,120}})", re.I)
# '10 staff holding CCNA certification', '8 engineers having valid ITIL certificates (or any OEM certification)'
_HOLDING_TEXT = re.compile(rf"(\d[\d,]*)\s*\+?\s*\)?\s+(?:\w+\s+){{0,3}}?{_CERT_NOUN}\s+(?:each\s+)?(?:holding|having|"
                           r"possessing|with)\s+(?P<cert>[^.;()]{2,80}?)\s+certific(?:ation|ate)s?\b(?P<rest>[^.;]{0,80})",
                           re.I)
_CERTIFIED_ROLE = re.compile(r"\b(?:certified|accredited)\b", re.I)
# 'or any OEM certification', 'or equivalent certification': any certificate also counts
_ANY_CERT_ALT = re.compile(r"\b(?:or|and/or)\s+(?:any\s+)?(?:other\s+)?(?:OEM|vendor|equivalent|relevant|industry|"
                           r"recogni[sz]ed|professional|technical)\b[\w\s/-]{0,25}?certifi\w*", re.I)
_CERT_FILLER = {"certified", "certification", "certifications", "certificate", "certificates", "certifi", "valid",
                "any", "other", "the", "a", "an", "of", "in", "holding", "having", "with", "possessing", "each",
                "oem", "vendor", "equivalent", "relevant", "industry", "recognised", "recognized", "professional",
                "professionals", "technical", "it", "staff", "personnel", "engineer", "engineers", "experts", "people",
                "persons", "employees", "resources", "members", "or", "and", "from", "by", "accredited", "level",
                "such", "as", "like", "eg", "e", "g"}
# a course, training or academic record is not a certification ('CCNA course', 'Introduction to AWS', 'MCA passing
# certificate'); the register's certifications field holds all of these
_COURSE_ENTRY = re.compile(r"\b(?:courses?|training|workshops?|bootcamp|boot\s+camp|masterclass|preparation|tutorials?|"
                           r"beginners?|essentials|introduction|intro|introductory|basics?|101|completion|passing|marks?\s+"
                           r"statements?|degree|diploma|webinar|simulation|awareness|orientation|fundamental\s+of)\b",
                           re.I)
_CERT_GRADE = re.compile(r"\bcertifi(?:ed|cation)\b|\b(?:associate|professional|expert|practitioner|architect|"
                         r"specialist|foundation)\b|\b(?:AWS|OCP|OCA|RHCSA|RHCE|MCSA|MCSE|MCP|MCTS|CKA|CKAD|ISTQB|"
                         r"AZ-\d{3}|PL-\d{3}|DP-\d{3}|SC-\d{3}|CompTIA|GCP)\b", re.I)


def _cert_words(text: str) -> list[str]:
    words = (re.sub(r"-(?:certified|certification|certificate)s?$", "", w)
             for w in re.findall(r"[a-z0-9][a-z0-9+#.-]*", (text or "").lower()))
    return [w for w in words if w and w not in _CERT_FILLER]


def _cert_names(text: str) -> tuple[list[str], bool, bool]:
    """(named certificates, any certificate also counts, every name is needed) from a qualification / certificate
    phrase: 'CCNA / CCNP or any OEM certification' -> (['CCNA', 'CCNP'], True, False); 'Certified' -> ([], True, False)."""
    text = text or ""
    any_ok = bool(_ANY_CERT_ALT.search(text))
    core = re.sub(r"[()\[\]]", " ", _ANY_CERT_ALT.sub(" ", text))
    every = bool(re.search(r",|\band\b", core)) and not re.search(r"/|\bor\b", core, re.I)
    names = []
    for piece in re.split(r"\s*(?:/|,|\bor\b|\band\b|;)\s*", core, flags=re.I):
        if not piece.strip():
            continue
        kept = [k for w in piece.split() if (k := re.sub(r"-(?:certified|certification|certificate)s?$", "", w,
                                                         flags=re.I)) and k.lower().strip(".:-") not in _CERT_FILLER]
        if kept and _cert_words(" ".join(kept)):
            names.append(" ".join(kept).strip(" .:-"))
        else:
            any_ok = True  # 'any OEM certification', 'Certified': any certificate counts
    return names, any_ok or not names, every and len(names) > 1


def _cert_count_ask(p: dict[str, Any]) -> dict[str, Any] | None:
    """A personnel role counted by the certificates its people hold ('Certified Professional' x 5, 'Staff' with
    certifications CCNA): no job title of the register to search. A role with a designation keyword ('certified
    network engineer') stays a designation search with a certificate condition."""
    role = str(p.get("role") or "")
    if not role or any(re.search(rx, role, re.I) for rx, _ in ROLE_KEYWORDS):
        return None
    certs = [str(c) for c in p.get("certifications") or [] if str(c).strip()]
    qual = str(p.get("qualification") or "")
    named_in_qual = bool(_CERT_NAMED.search(qual)) or bool(_CERT_WORD.search(qual))
    if not (_CERTIFIED_ROLE.search(role) or (_GENERIC_ROLE.search(role) and (certs or named_in_qual))):
        return None
    if _QUALIFIER.search(f"{role} {qual}"):
        return None
    phrase = " / ".join(certs) if certs else (qual if named_in_qual else "")
    names, any_ok, every = _cert_names(phrase)
    count = p.get("count")
    return {"role": role, "count": int(count) if isinstance(count, (int, float)) and count else 1, "names": names,
            "any": any_ok, "every": every}


def _certified_counts(crit: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
    """(certificate counts, the rest of the row for the usual personnel reading, or None when nothing is left)."""
    req = crit.get("requirement") or ""
    if _QUALIFIER.search(req):
        return [], crit
    roles = [p for p in crit.get("personnel") or [] if p.get("role")]
    asks, rest_roles = [], []
    for p in roles:
        a = _cert_count_ask(p)
        if a:
            asks.append(a)
        else:
            rest_roles.append(p)
    spans = []
    for rx in (_HOLDING_TEXT, _CERTIFIED_TEXT):
        for m in rx.finditer(req):
            if any(m.start() < e and s < m.end() for s, e in spans):
                continue
            spans.append((m.start(), m.end()))
            if asks or rest_roles:
                continue  # the role list already says who is counted; the sentence is not counted twice
            cert = m.groupdict().get("cert") or ""
            names, any_ok, every = _cert_names(f"{cert} {m.group('rest') if _ANY_CERT_ALT.search(m.group('rest')) else ''}")
            label = m.group(0)[:m.end(0) - m.start(0) - len(m.group("rest"))].strip()
            asks.append({"role": label[0].upper() + label[1:], "count": int(m.group(1).replace(",", "")),
                         "names": names, "any": any_ok, "every": every})
    if not asks:
        return [], crit
    left = req
    for s, e in sorted(spans, reverse=True):
        left = left[:s] + " " + left[e:]
    if rest_roles or _headcounts(left) or _ON_PAYROLL.search(left):
        return asks, {**crit, "personnel": rest_roles, "requirement": left}
    return asks, None


def _cert_query_key(name: str) -> str:
    """The word the PMS staff search ('cert=' matches part of an entry) is given: a certificate acronym, else the
    first all-capitals word, else the first significant word."""
    m = _CERT_NAMED.search(name)
    if m:
        return m.group(1)
    caps = [w for w in re.findall(r"\b[A-Z][A-Z0-9-]{1,}\b", name) if w.lower() not in _CERT_FILLER]
    words = _cert_words(name)
    return caps[0] if caps else (max(words, key=len) if words else name)


def _initials(text: str) -> str:
    return "".join(w[0] for w in re.findall(r"[A-Za-z][A-Za-z]*", text or "")).upper()


def _entry_holds(entry: str, name: str) -> bool:
    """The register entry names the certificate: every significant word of the name is in it, or the name is the
    acronym of the entry's words ('CCNA' in 'Cisco Certified Network Associate') or the other way round."""
    if _COURSE_ENTRY.search(entry):
        return False
    low = entry.lower()
    words = _cert_words(name)
    if words and all(re.search(rf"(?<![a-z0-9]){re.escape(w)}(?![a-z0-9])", low) for w in words):
        return True
    acr = re.sub(r"[^A-Z0-9]", "", name.upper())
    if len(acr) >= 4 and name.strip().isupper() and acr in _initials(entry):
        return True
    full = _initials(name)
    return len(full) >= 4 and re.search(rf"\b{re.escape(full)}\b", entry.upper()) is not None


def _is_certification(entry: str) -> bool:
    """A professional certification, not a course, training or academic record."""
    return not _COURSE_ENTRY.search(entry) and bool(_CERT_GRADE.search(entry) or _CERT_NAMED.search(entry))


def _certified_part(ctx: Ctx, ask: dict[str, Any], company: str | None, ref: date | None,
                    bag: EvidenceBag) -> dict[str, Any]:
    """Distinct people on the staff register whose certifications field names the certificate (or any
    certification when none is named, or when 'or any OEM certification' is allowed)."""
    from .pms_client import PMSError
    role, need, names = ask["role"], ask["count"], ask["names"]
    what = (" / ".join(names) if not ask["every"] else " and ".join(names)) if names else "a certification"
    if names and ask["any"]:
        what += " (or any certification)"
    keys = list(dict.fromkeys(_cert_query_key(n) for n in names))
    if ask["any"] or not names:
        keys.append("certif")
    records: dict[str, dict] = {}
    short: list[str] = []
    try:
        for k in keys:
            res = ctx.pms.get("staff", cert=k, company=company)
            got = list(res.get("staff") or [])
            if int(res.get("count") or 0) > len(got):
                short.append(f"'{k}': {len(got)} of {res.get('count')} matching records returned")
            for r in got:
                records.setdefault(str(r.get("id") or r.get("employee_code") or r.get("full_name") or id(r)), r)
    except PMSError as error:
        return part(role, "personnel", UTV, f"the staff register could not be read for {what}: {error}",
                    gaps=[f"{role}: staff certificates not read"], fixable=[f"certificates of the {role}"])

    def held(r: dict) -> list[str]:
        entries = [str(c) for c in r.get("certifications") or []]
        if names:
            hits = [e for e in entries if any(_entry_holds(e, n) for n in names)]
            if ask["every"] and not all(any(_entry_holds(e, n) for e in entries) for n in names):
                hits = []
            if hits or not ask["any"]:
                return hits
        return [e for e in entries if _is_certification(e)]

    late, holders = 0, []
    for r in records.values():
        h = held(r)
        if not h:
            continue
        joined = P.parse_tender_date(str(r.get("date_of_joining") or "")) if r.get("date_of_joining") else None
        if ref and joined and joined > ref:
            late += 1  # joined after the date the staff is counted on
            continue
        holders.append((r, h))
    shown = [f"emp {r.get('employee_code') or r.get('id')}: {h[0]}" for r, h in holders[:need]]
    partial = f"; the staff register search was partly returned ({'; '.join(short)}), so more people may hold it" \
        if short else ""
    late_note = f"; {late} more joined after {ref:%d.%m.%Y} and are not counted" if late and ref else ""
    ev = bag.add_record("staff", f"PMS staff register ({company or 'all companies'}), certifications field searched for "
                        f"{', '.join(repr(k) for k in keys)}: {len(holders)} people hold {what}",
                        fact=f"{len(holders)} people on the staff register hold {what} ({'; '.join(shown[:6])})",
                        supports=role, values={"count": len(holders), "read": len(records), "late": late,
                                               "partial": bool(short), "certificates": shown})
    basis = (f"{len(holders)} distinct people on the staff register hold {what}, named in their records "
             f"(needed {need}): {'; '.join(shown)}" if holders else
             f"no one on the staff register holds {what} in the records read (needed {need})") + late_note + partial
    if len(holders) >= need:
        p = part(role, "personnel", MEETS, basis, [ev])
    else:
        p = part(role, "personnel", PARTIAL if holders else UTV, basis + ("" if short else
                 " (the register may be incomplete)"), [ev] if holders else [],
                 gaps=[f"{role}: {what} shown for {len(holders)} of {need}"],
                 fixable=[f"certificates of the {role}"])
    if short:
        p["needs_review"] = [f"{role}: staff register search partly returned ({'; '.join(short)})"]
    return p


def check_personnel(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    parts = _personnel_parts(ctx, crit, bag)
    place = staff_place(crit.get("requirement") or "")
    return [_at_place(p, place) for p in parts] if place else parts


def _personnel_parts(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    asks, rest = _certified_counts(crit)
    if not asks:
        return _role_parts(ctx, crit, bag)
    parts = _role_parts(ctx, rest, bag) if rest is not None else []
    stats = ctx.pms.get("staff_stats")
    company = "VGIL" if "VGIL" in dict((c, n) for c, n in stats.get("by_company") or []) else None
    ref = P.reference_date(crit.get("requirement") or "", ctx.bid_date)[0]
    return parts + [_certified_part(ctx, a, company, ref, bag) for a in asks]


def _role_parts(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    roles = [(p.get("role"), p.get("count")) for p in crit.get("personnel") or [] if p.get("role")]
    stats = ctx.pms.get("staff_stats")
    by_company = dict((c, n) for c, n in stats.get("by_company") or [])
    company = "VGIL" if "VGIL" in by_company else None
    req = crit.get("requirement") or ""
    text_counts = [(int(m.group(1).replace(",", "")), m.group("rest")) for m in _headcounts(req)] or \
        [(int(m.group(1).replace(",", "")), "") for m in _ON_PAYROLL.finditer(req)]
    if _QUALIFIER.search(req):
        return [_qualification_part(ctx, crit, role, count, bag) for role, count in roles] or \
            [_qualification_part(ctx, crit, "qualified staff", text_counts[0][0] if text_counts else None, bag)]
    generic = [(r, c) for r, c in roles if _GENERIC_ROLE.search(r)]
    if text_counts and _TOTAL_INCLUDING.search(req):
        return _headcount_parts(ctx, crit, bag, text_counts[:1], company, by_company)
    if not roles or (generic and len(generic) == len(roles)):
        # total headcount ('300 employees on its payroll'): the whole register and the payroll proof, not a title
        counts = [(int(c), "") for _, c in generic if isinstance(c, (int, float)) and c] or text_counts
        if counts:
            return _headcount_parts(ctx, crit, bag, counts, company, by_company) + _generic_asks(crit, generic)
        return [part("Personnel", "personnel", UTV, "the requirement names no roles or headcount the staff register "
                     "can answer")]
    head: list[dict[str, Any]] = []
    pairs = list(zip(roles, _role_asks(crit)))
    head_counts = [(int(c), "") for _, c in generic if isinstance(c, (int, float)) and c]
    if head_counts:
        # '200 IT professionals, at least 10 of them with 5 years in cloud': the total is a headcount (the whole
        # register and the payroll proof), the named specialists are roles
        head = _headcount_parts(ctx, crit, bag, head_counts, company, by_company) + _generic_asks(crit, generic)
        pairs = [(rc, a) for rc, a in pairs if rc not in generic]
    parts = []
    ecr_text = f"{req} {crit.get('evidence_required') or ''}"
    ecr = pick_ecr(ctx, ecr_text)
    shared = bool(_ROLES_MAY_SHARE.search(f"{req} {crit.get('evidence_required') or ''}"))
    used_ids: set[str] = set()          # people already counted for an earlier role
    used_by_kws: dict[tuple, int] = {}  # headcount already taken from a designation group
    ref = P.reference_date(req, ctx.bid_date)[0]
    for (role, count), asks in pairs:
        kws = next((k for rx, k in ROLE_KEYWORDS if re.search(rx, role, re.I)), None)
        if not kws:
            need = int(count) if isinstance(count, (int, float)) and count else None
            expl = f"the PMS staff register has no designation for '{role}'"
            ids = []
            if ecr and need:  # the payroll proof the tender asks for still shows how many people are on the payroll
                ids = [_record_ecr(bag, ecr, role)]
                expl += f"; the EPF ECR return ({ecr['period']}) lists {ecr['members']} members in all"
            p = part(role, "personnel", UTV, expl, ids, gaps=[f"{role}: not on the staff register"])
            if ecr and need and ecr["members"] < need:
                mark_shortfall(p, need, ecr["members"], ecr["doc"]["file_name"], ecr["period"],
                               "the EPF ECR return (all members, any role)")
            parts.append(p)
            untested = _untested_part(role, asks, set())
            if untested:
                parts.append(untested)
            continue
        total, sample, records = 0, [], []
        other_title, late = [], 0
        for kw in kws:
            res = ctx.pms.get("staff", designation=kw, company=company)
            found = list(res.get("staff") or [])
            fits = [s for s in found if _holds_role(role, str(s.get("designation") or kw))]
            other_title += [str(s.get("designation")) for s in found if s not in fits]
            in_time = [s for s in fits if not (ref and (j := P.parse_tender_date(str(s.get("date_of_joining") or ""))) and j > ref)]
            late += len(fits) - len(in_time)  # joined after the date the staff is counted on
            total += int(res.get("count") or 0) - (len(found) - len(in_time))
            records += in_time
            sample += [s.get("designation") for s in in_time[:200]]
        designations = sorted({s for s in sample if s})
        need = int(count) if isinstance(count, (int, float)) and count else 1
        key = tuple(kws)
        taken = 0 if shared else used_by_kws.get(key, 0)
        free = max(0, total - taken)
        tested = {("certificate" if k == "certificate_any" else k) for k in asks
                  if k in _REGISTER_TESTS or k == "certificate_any"}
        if tested and records:
            # the register's own degree / experience / certificate fields, one person per role
            pool = [r for r in records if shared or str(r.get("id") or id(r)) not in used_ids]
            ok = [r for r in pool if _person_meets(r, asks, ref)]
            chosen = ok[:need]
            if not shared:
                used_ids.update(str(r.get("id") or id(r)) for r in chosen)
            used_by_kws[key] = used_by_kws.get(key, 0) + len(chosen)
            what = ", ".join(_ASK_NAMES[k] for k in sorted(tested))
            ev = bag.add_record("staff", f"PMS staff register ({company or 'all companies'}): {len(ok)} of {len(pool)} "
                                f"records read with designation containing {' / '.join(kws)} meet {what}",
                                fact=f"{len(ok)} {role} on the staff register meet {what} "
                                     f"({', '.join(designations[:6])})", supports=role,
                                values={"count": len(ok), "read": len(pool), "designations": designations[:20]})
            basis = (f"{len(ok)} of the {len(pool)} staff register records read with a matching designation meet "
                     f"{what} (needed {need})" + (f"; {total} carry the designation in all" if total > len(records)
                                                  else ""))
            if len(ok) >= need:
                p = part(role, "personnel", MEETS, basis, [ev])
            else:
                p = part(role, "personnel", UTV if not ok else PARTIAL, basis + " (the register may be incomplete)",
                         [ev] if ok else [], gaps=[f"{role}: {what} shown for {len(ok)} of {need}"],
                         fixable=[f"CVs and certificates of the proposed {role}"])
        else:
            used_by_kws[key] = taken + min(free, need)
            ev = bag.add_record("staff", f"PMS staff register ({company or 'all companies'}): {total} people with "
                                f"designation containing {' / '.join(kws)}",
                                fact=f"{total} {role} on the staff register ({', '.join(designations[:6])})",
                                supports=role, values={"count": total, "designations": designations[:20]})
            avail = f"{free} not yet counted for another role, of " if free < total else ""
            if free >= need:
                p = part(role, "personnel", MEETS, f"{avail}{total} on the staff register (needed {need})", [ev])
            else:
                p = part(role, "personnel", UTV if free == 0 else PARTIAL,
                         f"only {avail}{total} found on the staff register (needed {need})"
                         + (f"; not counted: {len(other_title)} with another title ({', '.join(sorted(set(other_title))[:3])})" if other_title else "")
                         + (f"; not counted: {late} who joined after the date asked" if late else "")
                         + ("; the same people cannot be counted for two roles" if taken else ""),
                         [ev] if free else [], gaps=[f"{role}: staff register shows {free}"])
        parts.append(p)
        untested = _untested_part(role, asks, tested if records else set())
        if untested:
            parts.append(untested)
    later = None if ecr else later_ecr_note(ctx, ecr_text)
    if later:
        for p in parts:
            if p["verdict"] == MEETS:
                p["notes"].append(later)
    if ecr:
        ev = _record_ecr(bag, ecr, "staff on payroll")
        staff_total = by_company.get(company) if company else None
        members = ecr["members"]
        note = (f"EPF ECR ({ecr['period']}) shows {members} members against {staff_total} {company} people on the PMS "
                "staff register: the payroll list to submit must reconcile the two") \
            if staff_total and staff_total > members * 1.5 else None
        for p in parts:
            if p["verdict"] == MEETS:
                p["evidence_ids"].append(ev)
                if note:
                    p["notes"].append(note)
                    p["explanation"] += f"; caveat: EPF ECR return ({ecr['period']}) lists {members} members vs " \
                                        f"{staff_total} {company} staff on the register (the payroll list must reconcile them)"
                if staff_total and members < _EPF_GAP * staff_total:
                    p["needs_review"] = list(p.get("needs_review") or []) + [
                        f"staff register and EPF return far apart ({staff_total} vs {members})"]
    return head + parts


def _generic_asks(crit: dict[str, Any], generic: list[tuple]) -> list[dict[str, Any]]:
    """What a headcount role asks beyond the number ('50 professionals with B.E / MCA'): not tested by the count."""
    out = []
    for (role, count), asks in zip([(p.get("role"), p.get("count")) for p in crit.get("personnel") or []
                                    if p.get("role")], _role_asks(crit)):
        if (role, count) in generic and asks:
            untested = _untested_part(role, asks, set())
            if untested:
                out.append(untested)
    return out


def personnel_mode(crit: dict[str, Any]) -> tuple[str, list]:
    """How a personnel row is read, without PMS: ('headcount', counts), ('roles', role names), ('mixed', both),
    ('certified', counts of certificate holders), ('qualifier', ...) or ('none', [])."""
    asks, rest = _certified_counts(crit)
    if asks:  # people counted by the certificates they hold, with or without other roles / a headcount
        return ("certified", [a["role"] for a in asks]) if rest is None else ("mixed", [a["role"] for a in asks])
    roles = [(p.get("role"), p.get("count")) for p in crit.get("personnel") or [] if p.get("role")]
    req = crit.get("requirement") or ""
    text_counts = [int(m.group(1).replace(",", "")) for m in _headcounts(req)] or \
        [int(m.group(1).replace(",", "")) for m in _ON_PAYROLL.finditer(req)]
    if _QUALIFIER.search(req):
        return "qualifier", [r for r, _ in roles]
    generic = [(r, c) for r, c in roles if _GENERIC_ROLE.search(r)]
    if text_counts and _TOTAL_INCLUDING.search(req):
        return "headcount", text_counts[:1]
    if not roles or (generic and len(generic) == len(roles)):
        counts = [int(c) for _, c in generic if isinstance(c, (int, float)) and c] or text_counts
        return ("headcount", counts) if counts else ("none", [])
    if any(isinstance(c, (int, float)) and c for _, c in generic):
        return "mixed", [r for r, _ in roles]
    return "roles", [r for r, _ in roles]


# ---------------------------------------------------------------- key personnel: what each role asks beyond a title

# a degree named for the role ('B.Tech/B.E/MCA', 'Engineer/Technical Graduate', 'MBA preferred' is not required)
_DEGREE_TOKEN = re.compile(r"\b(B\.?\s?Tech|B\.?\s?E\b\.?|M\.?\s?Tech|M\.?\s?E\b\.?|MCA|BCA|MBA|M\.?\s?Sc|B\.?\s?Sc|"
                           r"PGDBM|PGDM|Ph\.?\s?D|M\.?\s?Com|B\.?\s?Com|CA|ICWA|CMA)(?![a-z])", re.I)
_DEGREE_WORD = re.compile(r"\bgraduat\w*|\bdegree\b|\bdiploma\b|post[\s-]?graduat|\bengineer(?:ing)?\s+graduat|"
                          r"minimum\s+(?:education|qualification)", re.I)
_OPTIONAL = re.compile(r"\b(?:desirable|preferred|preferabl[ey]|added\s+advantage|advantageous|optional)\b", re.I)
_FULL_TIME = re.compile(r"\bfull[\s-]?time\b", re.I)
_BRANCH = re.compile(r"\((?:IT|CS|CSE|ECE|Computer)[^)]*\)|\bin\s+(?:IT|CS|CSE|Computer\s+Science|Mechanical|"
                     r"Electrical|Electronics)\b", re.I)
_YEARS_ASK = re.compile(r"(\d+)\s*\+?\s*(?:yrs?|years?)\b", re.I)
# years in a particular role or line of work: the register records total experience only
_ROLE_YEARS = re.compile(r"(?:yrs?|years?)\.?\s+(?:or\s+more\s+)?(?:of\s+)?(?:work\s+)?(?:experience\s+)?(?:in|as|of\s+"
                         r"working\s+on|of\s+handling|on)\s+(?!total\b)|experience\s+(?:in|as)\s+(?:the\s+|a\s+)?"
                         r"(?:similar\s+)?role", re.I)
_CYCLES = re.compile(r"full\s+cycles?|\b(?:at\s+least|minimum(?:\s+of)?|completed)\s+(?:\w+\s+){0,3}(?:projects?|cycles?|"
                     r"implementations?)\b|\bhandling\s+(?:of\s+)?(?:at\s+least\s+)?(?:\w+\s+){0,3}projects\b|"
                     r"\b(?:two|three|four|five|\d+)\s+(?:\w+\s+)?(?:e-?governance\s+|similar\s+|ERP\s+)?projects\b", re.I)
_CERT_NAMED = re.compile(r"\b(CCNA|CCNP|CCIE|PMP|PRINCE\s?2?|ITIL|CISSP|CISA|CISM|CRISC|CEH|OSCP|TOGAF|OCP|OCA|MCSE|"
                         r"RHCE|CSM|Six\s+Sigma)\b", re.I)
_CERT_WORD = re.compile(r"\bcertifi(?:ed|cation|cate)s?\b", re.I)
_ROLES_MAY_SHARE = re.compile(r"same\s+(?:person|resource|individual|personnel)\s+(?:may|can|could)|(?:may|can)\s+be\s+"
                              r"combined|more\s+than\s+one\s+(?:role|position)|multiple\s+roles", re.I)
_ASK_NAMES = {"degree": "the degree", "years": "the years of experience", "certificate": "the certificates",
              "role_years": "years in the role", "cycles": "the project / implementation cycles",
              "full_time": "full-time mode of the degree", "branch": "the degree branch",
              "degree_kind": "the qualification"}
_REGISTER_TESTS = {"degree", "years", "certificate"}


def _clauses(text: str) -> list[str]:
    return [c.strip() for c in re.split(r"[;\u2022\n]|\.\s+(?=[A-Z])", text or "") if c.strip()]


def _role_asks(crit: dict[str, Any]) -> list[dict[str, Any]]:
    """For each role of the row: what it asks beyond the job title, from the role's own fields (qualification,
    experience_years, certifications). A role with none of these fields asks nothing more (a plain headcount)."""
    out = []
    for p in crit.get("personnel") or []:
        if not p.get("role"):
            continue
        asks: dict[str, Any] = {}
        qual = str(p.get("qualification") or "")
        for c in _clauses(qual):
            opt = _OPTIONAL.search(c)
            if opt:  # 'PMP is desirable' drops the clause; 'Graduate, preferably with MBA' keeps what comes before
                c = "" if len(c[opt.end():].split()) < 3 else c[:opt.start()]
            degrees = {_norm_degree(m.group(1)) for m in _DEGREE_TOKEN.finditer(c)}
            certs = {m.group(1).upper().replace(" ", "") for m in _CERT_NAMED.finditer(c)}
            if degrees:
                asks.setdefault("degree", set()).update(degrees)
            elif _DEGREE_WORD.search(c):
                asks["degree_kind"] = True  # 'Technical Graduate': no named degree the register can match
            if _FULL_TIME.search(c) and degrees:
                asks["full_time"] = True
            if _BRANCH.search(c) and degrees:
                asks["branch"] = True
            if certs:  # 'CISA / CEH or OEM certified' is any one of them; 'CCNA, CCNP' is each of them
                ms = list(_CERT_NAMED.finditer(c))
                span = c[ms[0].start():ms[-1].end() + 25]
                key = "certificate_any" if re.search(r"/|\bor\b", span, re.I) else "certificate"
                asks.setdefault(key, set()).update(certs)
            elif _CERT_WORD.search(c) and not degrees:
                asks["cert_other"] = True
            if _CYCLES.search(c):
                asks["cycles"] = True
            if _YEARS_ASK.search(c) and _ROLE_YEARS.search(c):
                asks["role_years"] = True
        for c in p.get("certifications") or []:
            m = _CERT_NAMED.search(str(c))
            if m:
                asks.setdefault("certificate_any", set()).add(m.group(1).upper().replace(" ", ""))
            else:
                asks["cert_other"] = True
        if isinstance(p.get("experience_years"), (int, float)) and p["experience_years"]:
            asks["years"] = float(p["experience_years"])
        out.append(asks)
    return out


def _norm_degree(s: str) -> str:
    return re.sub(r"[^A-Z]", "", s.upper())


def _edu_degrees(rec: dict) -> set[str]:
    out = set()
    for e in rec.get("education") or []:
        m = re.match(r"\s*([A-Za-z][A-Za-z.\s]{0,8}?)(?=\s*\(|\s*$|\s+(?:in|IN)\b|\s*[-,])", str(e))
        if m:
            out.add(_norm_degree(m.group(1)))
    return out


def _person_years(rec: dict, ref: date | None) -> float | None:
    """Years of experience on the reference date from the register: career start, else joining (a lower bound)."""
    from .rules import years_between
    if not ref:
        return None
    best = None
    for k in ("career_start_date", "date_of_joining"):
        d = P.parse_tender_date(str(rec.get(k) or "")) if rec.get(k) else None
        if d and d <= ref:
            y = years_between(d, ref)
            best = y if best is None else max(best, y)
    return best


def _person_meets(rec: dict, asks: dict[str, Any], ref: date | None) -> bool:
    joined = P.parse_tender_date(str(rec.get("date_of_joining") or "")) if rec.get("date_of_joining") else None
    if ref and joined and joined > ref:
        return False  # joined after the date the staff is counted on
    if "degree" in asks:
        held = _edu_degrees(rec)
        certs = " ".join(str(c) for c in rec.get("certifications") or [])
        if not (held & asks["degree"]) and not (asks["degree"] & {_norm_degree(m.group(1)) for m in
                                                                   _DEGREE_TOKEN.finditer(certs)}):
            return False
    if "years" in asks:
        y = _person_years(rec, ref)
        if y is None or y < asks["years"]:
            return False
    certs = " ".join(str(c) for c in rec.get("certifications") or []).upper().replace(" ", "")
    if "certificate" in asks and not all(c in certs for c in asks["certificate"]):
        return False
    if "certificate_any" in asks and not any(c in certs for c in asks["certificate_any"]):
        return False
    return True


def _untested_part(role: str, asks: dict[str, Any], tested: set[str]) -> dict[str, Any] | None:
    """What the role asks that the staff register cannot show: one visible part per role, never silently Meets."""
    names = [_ASK_NAMES[k] for k in ("degree", "years", "certificate") if k in asks and k not in tested]
    if "certificate_any" in asks and "certificate" not in tested:
        names.append(_ASK_NAMES["certificate"])
    names += [_ASK_NAMES[k] for k in ("degree_kind", "full_time", "branch", "role_years", "cycles") if k in asks]
    if "cert_other" in asks:
        names.append("a certification the register cannot match by name")
    names = list(dict.fromkeys(names))
    if not names:
        return None
    what = "; ".join(names)
    p = part(f"{role}: conditions not tested", "personnel", UTV,
             f"the role asks for {what}: not tested (the PMS staff register does not record "
             f"{'it' if len(names) == 1 else 'them'}); a job title alone does not show them",
             gaps=[f"{role}: {what} not tested"], fixable=[f"CVs and certificates of the proposed {role}"])
    p["needs_review"] = [f"{role}: {what} not tested"]
    return p


# ---------------------------------------------------------------- declarations

def check_declaration(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> tuple[list[dict[str, Any]], list[str]]:
    text = f"{crit.get('title')} {crit.get('requirement')}"
    findings = []
    if re.search(r"blacklist|debar", text, re.I):
        hits = []
        for q in ("blacklisted", "debarred"):
            res = ctx.pms.get("search", q=q, limit=25)
            for r in res.get("results") or []:
                if r.get("document_type") not in ("Tender Document", "Technical Proposal", "Submitted Bid", "Corrigendum") \
                        and r.get("category") != "Tender":
                    hits.append(r)
        kinds = sorted({str(h.get("document_type")) for h in hits})
        findings.append("PMS search ('blacklisted', 'debarred') found no blacklisting or debarment order against "
                        "the company" + (f"; non-tender documents mentioning the words: {', '.join(kinds)}" if hits else ""))
    lib_failed = ""
    try:
        lib = ctx.pms.get("library", q=crit.get("title") or "declaration")
    except PMSError as error:  # the reusable-text look-up is a hint only: its failure keeps the declaration's action
        lib, lib_failed = {}, f" (PMS look-up for reusable text failed: {error})"
    items = lib.get("results") or lib.get("items") or lib.get("library") or []
    if items:
        first = items[0]
        findings.append(f"proposal library has a reusable text for this: {first.get('title') or first.get('heading') or first.get('id')}")
    info = information_duty(crit)
    kind = "information the bidder supplies (its clients' contact details / references), not an experience " \
        "condition" if info else \
        "a form or format the bidder fills" if _FORM.search(crit.get("requirement") or "") else \
        "a submission formality (fee, security, consortium or similar)" if str(crit.get("category") or "").lower() in \
        {"bid_security", "emd", "tender_fee", "jv_consortium", "consortium", "submission"} else "a self-declaration item"
    p = part(crit.get("title") or "Declaration", "declaration", UTV,
             f"{kind}: PMS cannot prove it; the bidder provides it{lib_failed}", decided_by="rule", notes=findings)
    if info:
        p["actions"] = ["attach the client list with contacts (client names, addresses, phone numbers)"]
        p["own_action_only"] = True  # the list is what is submitted, not a self-declaration / affidavit
    elif kind.startswith("a form"):
        p["actions"] = ["fill the prescribed form/format (" + (crit.get("title") or "form") + ")"]
    elif kind.startswith("a submission"):
        p["actions"] = ["complete the submission formality: " + (crit.get("title") or "")]
    return [p], findings


# ---------------------------------------------------------------- a condition no check reads: search PMS text for it
#
# A row no check type covers ('24x7 technical support', 'onsite support capability', 'partner of <vendor>') is not
# judged, but PMS is searched for its subject (one search for the subject phrase, a second one for a vendor / product
# name or a spelling variant): a client order or agreement of the bidder that shows the subject gives at most
# Partially Meets with a review flag, never Meets; nothing found is Unable to Verify naming the searches made.

_TWENTY_FOUR_SEVEN = re.compile(r"\b24\s*[x×*/]\s*7\b|\bround[\s-]the[\s-]clock\b", re.I)
_MODAL = re.compile(r"\b(?:must|should|shall|will|needs?\s+to|is\s+required\s+to|are\s+required\s+to)\b", re.I)
_SUBJECT_LEAD = re.compile(r"^(?:\W*\b(?:be|been|have|has|having|possess\w*|demonstrat\w*|show\w*|provid\w*|offer\w*|"
                           r"give|run|operat(?:e|ing)|perform|render|extend|furnish|establish|arrange|undertake|"
                           r"maintain\w*|ensure|either|experience\s+(?:in|of|with|on)|the|an?|its|their|own|"
                           r"capabilit\w*|capable|capacity|ability|able|of|for|to|necessary|requisite|adequate|"
                           r"sufficient|proven|well|requir\w*)\b)+",
                           re.I)
_SUBJECT_END = re.compile(r"\s+(?:during|within|in\s+(?:this|the|case|accordance)|as\s+(?:per|required|and\s+when)|"
                          r"at\s+(?:all|the|any)|through|save|except|including|which|that|who|where|when|so|if|"
                          r"for\s+(?:a|the|all|each|any|critical)|along\s+with|with|without|under|on\s+(?:its|the|their)|"
                          r"from|by|of\s+the|or|to\s+(?:the|all|its|their|our|any|each|users?|clients?|customers?))\b|"
                          r"[,.;:()\[\]]|(?<=[A-Za-z])/(?=[A-Za-z])|\s+-\s+", re.I)
_SUBJECT_STOP = {
    "a", "an", "the", "of", "for", "to", "in", "on", "at", "by", "with", "and", "or", "its", "their", "own", "any", "all",
    "each", "such", "this", "that", "these", "be", "is", "are", "has", "have", "must", "should", "shall", "will", "may",
    "can", "bidder", "bidders", "tenderer", "applicant", "agency", "firm", "company", "vendor", "consortium",
    "capability", "capable", "capacity", "ability", "demonstrate", "provide", "provision", "ensure", "maintain",
    "possess", "necessary", "adequate", "sufficient", "proven", "required", "requirement", "details", "letterhead",
    "document", "documents", "proof", "evidence", "rfp", "tender", "scope", "entire", "complete", "minimum", "least",
    "relevant", "appropriate", "functional", "dedicated", "well", "set", "good", "either", "experience", "different",
    "following", "not", "no", "submit", "related", "meet", "summarily", "rejected", "stating", "respect",
}
_NAME_AFTER = re.compile(r"\b(?i:of|from)\s+((?:[A-Z][\w&.-]*)(?:\s*/\s*[A-Z][\w&.-]*(?:\s+[a-z]+)?)*)")
_NAME_STOP = {"india", "government", "the", "rfp", "tender", "bank", "state", "central", "this", "clause", "section",
              "annexure", "form", "schedule", "bidder", "oem", "si", "authority"}
_NEGATED = re.compile(r"\b(?:not|no|excluding|excludes?|excluded|without|except)\b[^.;]{0,60}$", re.I)
_SPEC_ROW = re.compile(r"compliance\s*\(\s*yes\s*/\s*no\s*\)|\bspecifications?\b|^\W*(?:the|such)\s+(?:proposed|offered|"
                       r"quoted)\b", re.I)
# a statement of compliance the bidder gives ('confirm compliance against each parameter', a Yes/No compliance column)
_COMPLIANCE_STATEMENT = re.compile(r"\bconfirm\w*\s+(?:its\s+|their\s+|full\s+)?compliance\b|compliance\s*\(\s*yes\s*/\s*"
                                   r"no\s*\)", re.I)
NO_CHECK_ORDER_TYPES = {t for t in PROOF_RANK if t != "CA Certificate"}  # a client's order / agreement / certificate
NO_CHECK_MAX_DOCS = 3


def _distinctive(word: str) -> bool:
    """A word of letters and digits, a standard's number or an acronym in capitals ('24x7', '27001', 'SOC'): specific
    enough to search alone. A bare count or grade ('3') names nothing."""
    if re.fullmatch(r"\d{1,3}", word):
        return False
    return bool(re.search(r"\d", word)) or (word.isupper() and len(word) > 1)


def _formality_condition(crit: dict[str, Any]) -> bool:
    """A sentence of the row states a formality (sub-contracting, consortium / JV, undertaking, litigation) in what
    it asks, the holder before the modal set aside ('The bidder / consortium partner should have ...' is no
    consortium condition); OEM / authorisation wording is not one."""
    for sent in condition_sentences(crit.get("requirement") or ""):
        m = _MODAL.search(sent[:120])
        pred = sent[m.end():] if m else sent
        if _FORMALITY_WORDS.search(pred) and not re.search(r"\bOEM\b|authori[sz]|manufacturer|power\s+of\s+attorney|"
                                                           r"board\s+resolution|solvency|liquid", pred, re.I):
            return True
    return False


_ROMAN = {"1": "i", "2": "ii", "3": "iii", "4": "iv", "5": "v"}
_GRADE = re.compile(r"\b(tier|level|grade|class|category|type|stage|phase)[\s-]*(\d|i{1,3}|iv|v)\b", re.I)


def _grades(text: str) -> list[str]:
    """Patterns of the grades a condition names ('Tier 3', 'Level III'): the word with its number, in digits or Roman."""
    out = []
    for word, n in _GRADE.findall(text or ""):
        d = next((k for k, v in _ROMAN.items() if n.lower() in (k, v)), n)
        out.append(rf"\b{word.lower()}[\s-]*(?:{d}|{_ROMAN.get(d, d)})\b")
    return list(dict.fromkeys(out))


def _norm_247(text: str) -> str:
    return _TWENTY_FOUR_SEVEN.sub("24x7", text or "")


def _token_rx(tok: str) -> str:
    if tok.lower() == "24x7":
        return _TWENTY_FOUR_SEVEN.pattern
    stem = re.sub(r"(?:es|s)$", "", tok.lower()) if len(tok) > 4 else tok.lower()
    stem = re.sub(r"i[sz]", "i[sz]", re.escape(stem))  # authorised / authorized
    return rf"\b{stem}\w{{0,4}}\b"


def _first_condition(crit: dict[str, Any]) -> tuple[str, str]:
    """(the row's first condition, the words of its object)."""
    req = _norm_247(condition_text(crit) or crit.get("requirement") or "")
    own = [s for s in condition_sentences(req) if not _NOT_OWN_CONDITION.search(s) and not _RULE_ONLY.search(s)]
    sents = [s for s in own if _CONDITION_SENTENCE.search(s)] or own
    first = sents[0] if sents else ""
    m = _MODAL.search(first[:120])  # the holder ('The bidder / consortium partner should be') is set aside
    tail = first[m.end():] if m else first
    tail = _SUBJECT_LEAD.sub("", tail)
    return first, _SUBJECT_END.split(tail, maxsplit=1)[0]


def no_check_subject(crit: dict[str, Any]) -> dict[str, Any]:
    """{phrase: subject words in order, names: vendor / product names the row names after 'of / from / by',
    queries: at most two PMS searches}. The subject is the object of the row's first condition, with the holder
    ('The bidder / consortium partner should be') and the verbs of capability set aside."""
    first, phrase_text = _first_condition(crit)
    phrase = [w for w in re.findall(r"[A-Za-z0-9][\w+-]*", phrase_text)
              if w.lower() not in _SUBJECT_STOP and not re.fullmatch(r"\d{1,3}", w)][:4]
    if not phrase and not (crit.get("requirement") or "").strip():  # no requirement text: the title names it
        phrase = [w for w in re.findall(r"[A-Za-z0-9][\w+-]*", _norm_247(crit.get("title") or ""))
                  if w.lower() not in _SUBJECT_STOP][:4]
    names: list[str] = []
    for nm in _NAME_AFTER.finditer(first):  # 'partner of <vendor> / <product>' in the same condition
        for alt in re.split(r"\s*/\s*", nm.group(1)):
            alt = alt.strip(" .")
            if alt and alt.split()[0].lower() not in _NAME_STOP and alt.lower() not in {w.lower() for w in phrase}:
                names.append(alt)
    names = list(dict.fromkeys(names))[:3]
    if len(phrase) < 2 and not any(_distinctive(w) for w in phrase):
        return {"phrase": phrase, "names": names, "queries": []}  # one plain word ('time', 'professional'): no search
    queries = [" ".join(phrase)]
    if names:
        queries.append(" ".join(names[:2]))
    elif any(w.lower() == "24x7" for w in phrase):  # PMS text writes it '24 x 7', '24*7', '24/7' as often as '24x7'
        queries.append(" ".join("24 x 7" if w.lower() == "24x7" else w for w in phrase if w.lower() != "technical"))
    return {"phrase": phrase, "names": names, "queries": [q for q in queries if q.strip()][:2],
            "grades": _grades(phrase_text)}


def subject_window(text: str, phrase: list[str], names: list[str] | None = None,
                   grades: list[str] | None = None) -> str | None:
    """The page's own text (about 300 characters) that shows the subject: the last subject word (its head), every
    specific word near it, and half of the other words (rounded down) just before it - at least two words of the
    subject always stand together, unless it is a single specific one; a vendor name the row names must be on the same page; a mention under 'not / excluding / without' is not one."""
    if not phrase or not text:
        return None
    if names and not any(re.search(_token_rx(w), text, re.I) for n in names for w in n.split()[:1]):
        return None
    head = phrase[-1]
    must = [w for w in phrase[:-1] if _distinctive(w)]
    rest = [w for w in phrase[:-1] if w not in must]
    for m in re.finditer(_token_rx(head), text, re.I):
        lo, hi = max(0, m.start() - 150), min(len(text), m.end() + 150)
        win = text[lo:hi]
        if not all(re.search(_token_rx(w), win, re.I) for w in must) or not all(re.search(g, win, re.I) for g in grades or []):
            continue
        before = text[max(0, m.start() - 60):m.start()]  # plain modifiers stand just before their head word
        if sum(1 for w in rest if re.search(_token_rx(w), before, re.I)) < max(len(rest) // 2, 1 if rest and not must else 0):
            continue
        anchors = [m.start()] + [lo + x.start() for w in must for x in [re.search(_token_rx(w), win, re.I)] if x]
        if any(_NEGATED.search(text[max(0, a - 80):a]) for a in anchors):
            continue
        while lo > 0 and not text[lo - 1].isspace():
            lo -= 1
        while hi < len(text) and not text[hi].isspace():
            hi += 1
        return text[lo:hi].strip()
    return None


def no_check_parts(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> tuple[list[dict[str, Any]], str | None,
                                                                               dict[str, Any]]:
    """(parts, basis, trace) for a row no check type covers. A row that reads as a formality (sub-contracting,
    consortium, undertaking) is a declaration; otherwise PMS is searched for the row's subject."""
    title = crit.get("title") or "Requirement"
    text = f"{crit.get('title') or ''}. {crit.get('requirement') or ''}"
    if _formality_condition(crit) or _DECLARATION.search(text) or _COMPLIANCE_STATEMENT.search(text):
        got, _ = check_declaration(ctx, crit, bag)
        return got, "declaration", {"no_check": "formality: declaration"}
    services = SV.named_services(condition_text(crit) or crit.get("requirement") or "")
    if services:  # 'onsite and ongoing support': each service is searched and shown by its own words
        got, trace = SV.service_parts(ctx, title, services, bag)
        return got, None, trace
    hosting = SV.graded_hosting_parts(ctx, crit, bag)
    if hosting:
        return hosting, None, {"graded_hosting": True}
    subject = no_check_subject(crit)
    phrase, names, queries = subject["phrase"], subject["names"], subject["queries"]
    trace: dict[str, Any] = {"no_check_search": {**subject, "hits": [], "unavailable": []}}
    if not queries:
        p = part(title, "other", UTV, "not checked automatically; no subject words could be read from the row to "
                 "search PMS for it", decided_by="none", gaps=["not checked automatically"])
        p["needs_review"] = ["condition not checked automatically"]
        return [p], None, trace
    spec = str(crit.get("category") or "").lower() == "spec_compliance" or bool(_SPEC_ROW.search(
        predicate_text(crit.get("requirement") or "")))
    found: list[tuple[dict, int, str]] = []  # (search result, page, the search's page text that shows the subject)
    elsewhere: list[str] = []
    seen: set[str] = set()
    for q in queries:
        try:
            res = ctx.pms.get("search", q=q, limit=100)
        except PMSError as error:
            trace["no_check_search"]["unavailable"].append(f"'{q}': {error}")
            continue
        for r in res.get("results") or []:
            if r["id"] in seen or r.get("document_type") in EXCLUDED_TYPES or r.get("category") == "Tender" or \
                    r.get("tender_id") or SV.after_bid(ctx, r):
                continue
            hit = next(((mt.get("page"), w) for mt in r.get("matches") or []
                        for w in [subject_window(mt.get("text") or "", phrase)] if w), None)
            if not hit:
                continue
            seen.add(r["id"])
            if r.get("document_type") not in NO_CHECK_ORDER_TYPES:
                elsewhere.append(f"{r.get('document_type')} {r.get('file_name')}")
                continue
            if len(found) < NO_CHECK_MAX_DOCS:
                found.append((r, hit[0], hit[1]))
    searched = ", ".join(f"'{q}'" for q in queries)
    missing = trace["no_check_search"]["unavailable"]
    notes = [f"PMS search not available for {x}" for x in missing]
    if elsewhere:
        notes.append("the subject is also named in documents that are not a client's order or agreement (not used): "
                     + "; ".join(elsewhere[:4]))
    evidence: list[str] = []
    where: list[str] = []
    used: list[str] = []  # file names of the documents quoted
    for r, page, snippet in found:
        meta = {**r, "_id": r["id"], "client_name": r.get("client")}
        ev, quote, read = None, None, False
        for pages_arg in ([str(page)] if page else []) + [None]:
            try:
                meta_doc, pages = ctx.doc(r["id"], pages=pages_arg)
            except PMSError:
                continue
            read = read or bool(pages)
            for n in sorted(pages, key=lambda n: (n != page, n)):
                quote = subject_window(pages[n], phrase, names, subject.get("grades"))
                if quote:
                    ev = bag.add_quote({**meta, **meta_doc, "_id": r["id"]}, pages, quote, page=n,
                                       fact=f"the row's subject ({' '.join(phrase)}) in a {r.get('document_type')}",
                                       supports=title, extracted_by="pattern")
                    break
            if ev or quote:
                break
        if not read and not names:  # page text not readable: the search's own page text is quoted
            ev = bag.add_record("search", snippet, fact=f"PMS search snippet: the row's subject in a "
                                f"{r.get('document_type')}", supports=title, meta=meta)
            quote = snippet
        if ev:
            trace["no_check_search"]["hits"].append({"pms_doc_id": r["id"], "file_name": r.get("file_name"),
                                                     "document_type": r.get("document_type"), "quote": quote[:300]})
            evidence.append(ev)
            used.append(str(r.get("file_name")))
            where.append(f"{r.get('document_type')} {r.get('file_name')}: '{' '.join(quote.split())[:200]}'")
    if evidence and spec:
        p = part(title, "other", UTV, f"not checked automatically: a specification of the offered product or service; "
                 f"PMS search for {searched} found the words in a past order ({where[0]}), which does not show that "
                 "the offer meets it", decided_by="none", gaps=["not checked automatically"], notes=notes)
        p["needs_review"] = [f"condition has no automatic check; found in {used[0]} (a past order; the "
                             "specification is of the offer)"]
        return [p], None, trace
    if evidence:
        p = part(title, "other", PARTIAL, f"no automatic check exists for this condition; PMS search for {searched} "
                 f"found its subject in the bidder's client documents: {' | '.join(where)}. A document that names the "
                 "subject is not a check of every word of the condition", evidence, decided_by="rule",
                 gaps=["condition not checked automatically: the subject is named in a client document, the full "
                       "condition is not judged"], notes=notes)
        p["needs_review"] = [f"condition has no automatic check; found in {', '.join(used)}"]
        p["unchecked_condition"] = " ".join(phrase)  # never Meets (policy.finalize)
        return [p], None, trace
    if missing and len(missing) == len(queries):
        why = f"not checked automatically; PMS search for {searched} could not be made ({missing[0]})"
    else:
        why = f"not checked automatically; PMS searched for {searched} with no result in a client order or agreement" \
              + (f" (search not available for {', '.join(missing)})" if missing else "")
    p = part(title, "other", UTV, why, decided_by="none", gaps=["not checked automatically"], notes=notes)
    p["needs_review"] = ["condition not checked automatically"]
    return [p], None, trace


# ---------------------------------------------------------------- liquid assets, product ownership, OEM letters,
#                                                                  authorisation documents

def _section_subtotal(text: str, heading: str) -> tuple[str, list[float]] | None:
    """The 'Sub-total' line of a balance-sheet section ('CURRENT ASSETS', 'CURRENT LIABILITIES'; never the NON-
    CURRENT one): (the line as printed, its figures in column order). The sub-total must equal the sum of the
    section's own lines (within 1%) in the first column: an OCR-damaged figure is never used."""
    for m in re.finditer(rf"(?<![A-Za-z-])(?<!NON-)(?<!NON )\**{heading}\**", text):
        body = text[m.end():m.end() + 2500]
        nxt = re.search(r"(?:\n|\|)[^\n]*?(?:Sub-?\s*total|Total\s+" + heading.split()[-1].title() + r")[^\n]*", body)
        if not nxt:
            continue
        line = nxt.group(0).strip(" |\n")
        nums = [v for _, v in P._numbers(line)]
        if not nums:
            continue
        items = []
        for ln in body[:nxt.start()].splitlines():
            vals = [v for _, v in P._numbers(ln)]
            if re.search(r"[A-Za-z]{3,}", ln) and len(vals) >= 2:
                items.append(vals[-2])  # current-year column (the last two are this year and last year)
        if not items or abs(sum(items) - nums[0]) > max(1.0, 0.01 * abs(nums[0])):
            return None  # the sub-total does not add up from its lines: not read
        return line, nums
    return None


def _line_of(text: str, words: str) -> tuple[str, list[float]] | None:
    """A printed line of the balance sheet with its figures; a dash is nothing."""
    m = re.search(rf"[^\n]*\b{words}\b[^\n]*", text, re.I)
    nums = [v for _, v in P._numbers(re.sub(r"\|\s*\d\.\d{2}\s*\|", "|", m.group(0)))] if m else []
    return (m.group(0).strip(" |"), nums or [0.0]) if m else None


class _Positions(dict):
    """The position used for each year; ``others``: (current assets, current liabilities, factor) of further papers for the same year."""

    def __init__(self, *a: Any) -> None:
        super().__init__(*a)
        self.others: dict[str, list[tuple[float, float, float]]] = {}


def _positions(ctx: Ctx) -> dict[str, tuple]:
    """{financial year: current assets and liabilities as the audited balance sheet of that year prints them, and the page itself}."""
    out = _Positions()
    for d, meta, pages in sorted(_fy_docs(ctx, ("Financial Statement",)), key=lambda x: str(x[0].get("file_name")), reverse=True):
        for n, t in sorted(pages.items()):
            y = P.statement_year(t)
            ca, cl = _section_subtotal(t, "CURRENT ASSETS"), _section_subtotal(t, "CURRENT LIABILITIES")
            damaged = None
            if y and not (ca and cl):  # a damaged figure: read it from the section's own lines, if the sheet balances
                sheet = balance_sheet(t)
                if sheet:
                    ca, cl = ((sheet[k]["quote"], [sheet[k]["value"]]) for k in ("current_assets", "current_liabilities"))
                    damaged = sheet if any(f["how"] != "printed" for f in sheet.values()) else None
            if y and ca and cl:
                mult, unit = P.amount_unit(t)
                if y["fy"] in out and not damaged:
                    out.others.setdefault(y["fy"], []).append((ca[1][0], cl[1][0], mult))
                out.setdefault(y["fy"], (y["fy"], meta, pages, n, y, ca, cl, mult, unit, damaged, 0.0 if damaged else (sheet_gap(t) or 0.0), t))
                break
    return out


def _made_of(what: str, held: tuple) -> tuple[float, str, list[str]] | None:
    """(the ratio, how it is worked out, the lines it rests on) of a year's balance sheet; None when a part of it cannot be read."""
    text = held[-1]
    if what == "current assets / current liabilities":
        ca, cl = held[5], held[6]
        return (ca[1][0] / cl[1][0], f"current assets {ca[1][0]:,.2f} / current liabilities {cl[1][0]:,.2f} ({held[8]})", []) if cl[1][0] else None
    worth = next((x for h in ("SHAREHOLDERS' FUNDS", "SHAREHOLDERS\u2019 FUNDS", "SHAREHOLDER'S FUNDS") if (x := _section_subtotal(text, h))), None)
    if not worth or worth[1][0] <= 0 or held[9] or held[10]:
        return None
    if what.startswith("total outside"):
        long_term = _section_subtotal(text, "NON-CURRENT LIABILITIES")
        if not long_term:
            return None
        a, b = long_term[1][0], held[6][1][0]
        return (a + b) / worth[1][0], f"non-current liabilities {a:,.2f} + current liabilities {b:,.2f}, over shareholders' funds {worth[1][0]:,.2f} ({held[8]})", [long_term[0], worth[0]]
    lines = [_line_of(text, w) for w in (r"Long[\s-]*Term\s+Borrowings?", r"Short[\s-]*Term\s+Borrowings?")]
    if not all(lines):
        return None
    a, b = lines[0][1][0], lines[1][1][0]
    return (a + b) / worth[1][0], f"long-term {a:,.2f} + short-term borrowings {b:,.2f}, over shareholders' funds {worth[1][0]:,.2f} ({held[8]})", [lines[0][0], lines[1][0], worth[0]]


def check_liquid_assets(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    """Liquid assets or working capital = current assets less current liabilities, or the current ratio, for the years the condition names (else
    the last completed one), from the audited balance sheets' section sub-totals; a bank credit-facility certificate is the alternative when
    the tender allows it."""
    req = crit.get("requirement") or ""
    ask = position.asked(req, crit.get("numeric_rule")) or position.Asked(False, amounts.asked(req, "credit", crit.get("numeric_rule")).highest, False, yearly.Mode("plain"), ())
    need = ask.least if ask.most is None else ask.most
    if need is None and not ask.ratio:  # a plain rupee amount ('not less than ₹1,92,85,200')
        m = re.search(r"(?:₹|Rs\.?|INR)\s*(\d{1,3}(?:,\d{2,3})+|\d{5,})(?:\.\d+)?(?:\s*/-)?(?!\s*(?:lakh|lac|crore|cr)\b)",
                      req, re.I)
        need = float(m.group(1).replace(",", "")) if m else None
    credit_ok = bool(re.search(r"credit\s+facilit|access\s+to\s+credit|bank\s+certificate", req, re.I))
    bid = ctx.bid_date or date.today()
    latest = fy_label_of(bid.year - 1 if bid.month < 4 else bid.year)  # the last financial year completed
    per = fy_period(ctx, amounts.clause(req, "credit") if not ask.ratio else req, None)
    unplaced = per["problem"] if not per["fys"] else None
    years = per["fys"] or ([fy_label_of(per["ref"].year if (per["ref"].month, per["ref"].day) >= (3, 31) else per["ref"].year - 1)] if per["ref"] else [latest])
    what = (f"Current ratio ({ask.what})" if ask.what.startswith("current") else ask.what[0].upper() + ask.what[1:]) if ask.ratio else "Liquid assets (current assets less current liabilities)"
    label = what + (" above zero" if ask.positive else f" {'<=' if ask.most is not None else '>='} {need:g}" if ask.ratio and need is not None else f" >= ₹{need / 1e5:,.2f} lakh" if need else "")
    if years != [latest]:
        label += f", FY {', '.join(years)}"
    for d in ctx.company_docs():
        name = f"{d.get('document_type')} {d.get('file_name')}"
        if re.search(r"liquid|working\s+capital|credit\s+facilit", name, re.I):
            meta, pages = ctx.doc(d["id"])
            ev = bag.add_record("company", f"{d.get('file_name')}", fact=f"{d.get('document_type')} listed in PMS",
                                supports=label, meta={**d, "_id": d["id"]})
            p = part(label, "liquid_assets", UTV, f"a liquid-asset / credit certificate is in PMS "
                     f"({d.get('file_name')}); its amount is not read automatically", [ev],
                     gaps=["liquid-asset amount not read"])
            p["needs_review"] = ["read the certificate amount"]
            return [p]
    named = {P.fy_label(y) for y, *_ in periods.fy_mentions(req)}
    over = periods.relative_match(periods.plain(req))
    if not unplaced and over and over.group("unit").lower().startswith("year") and int(over.group("n")) > len(years) and named:
        unplaced = f"'{' '.join(over.group(0).split())}' and FY {', '.join(sorted(named))} do not name the same years"
    if unplaced:  # 'an average over the last three years and at least X in FY 2025-26': never judged on one of the two periods alone
        return [part(label, "liquid_assets", UTV, f"the financial years could not be set: {unplaced}", gaps=["financial years for the balance-sheet position not determined"])]
    have = _positions(ctx)
    if not have:
        return [part(label, "liquid_assets", UTV, "current assets and current liabilities could not be read from the "
                     "audited balance sheets in PMS", gaps=["liquid assets not shown"],
                     fixable=["CA certificate of liquid assets (current assets less current liabilities)"])]
    absent = [fy for fy in years if fy not in have]
    if absent == years == [latest]:  # the year asked cannot be read: the newest one that can is shown, it never settles the row
        years = [max(have)]
    ids, shown, review, value, unsure = [], [], [], {}, set()
    for fy in (fy for fy in years if fy in have):
        _, meta, pages, n, y, ca, cl, mult, unit, damaged, gap, _ = have[fy]
        made = _made_of(ask.what, have[fy]) if ask.ratio else None
        if ask.ratio and not made:
            absent.append(fy)
            continue
        ids += [bag.add_quote(meta, pages, y["quote"], page=n, extracted_by="pattern", fact=f"balance sheet FY {fy}", supports=label),
                bag.add_quote(meta, pages, ca[0], page=n, extracted_by="pattern", fact=f"current assets sub-total FY {fy}: {ca[1][0]:,.2f} ({unit})", supports=label),
                bag.add_quote(meta, pages, cl[0], page=n, extracted_by="pattern", fact=f"current liabilities sub-total FY {fy}: {cl[1][0]:,.2f} ({unit})", supports=label)]
        ids += [bag.add_quote(meta, pages, q, page=n, extracted_by="pattern", fact=f"balance sheet line FY {fy}", supports=label) for q in (made[2] if made else [])]
        value[fy] = made[0] if made else (ca[1][0] - cl[1][0]) * mult
        say = f"FY {fy}: {made[1]} = {value[fy]:.2f}" if made else \
            f"FY {fy}: current assets {ca[1][0]:,.2f} less current liabilities {cl[1][0]:,.2f} ({unit}) = ₹{value[fy] / 1e5:,.2f} lakh"
        if damaged:  # say which printed figure was set aside, and what confirms the one used
            for key, name in (("current_assets", "current assets"), ("current_liabilities", "current liabilities")):
                f = damaged[key]
                if f["how"] == "lines":
                    say += (f"; the scan's {name} sub-total reads {f['printed']:,.2f}" if f["printed"] is not None else
                            f"; the scan's {name} sub-total is unreadable") + \
                        f", its lines add up to {f['lines']:,.2f}, and the balance sheet balances only with that figure"
                    review.append(f"{name} sub-total damaged in the scan ({meta.get('file_name')}): check the figure on "
                                  "the signed balance sheet")
        if gap:  # a figure misread in its line and its sub-total alike: the sheet as a whole shows it
            say += f"; the sheet as read is {gap:,.2f} off balance, so one of its figures is misread"
            review.append(f"the balance sheet as read does not balance ({meta.get('file_name')}, by {gap:,.2f}): check the "
                          "figures on the signed balance sheet")
            off = gap / cl[1][0] * (1 + value[fy]) if ask.ratio and cl[1][0] else gap * mult
            if need is not None and value[fy] - off < need <= value[fy]:
                unsure.add(fy)
        shown.append(say)
    ids, said = [i for i in ids if i], "; ".join(shown)
    if not value:
        return [part(label, "liquid_assets", UTV, f"{ask.what} could not be read from the balance sheet of FY {', '.join(absent)}", gaps=[f"{ask.what} for FY {', '.join(absent)} not shown"])]
    if need is None:
        return [part(label, "liquid_assets", UTV, f"{said}; the required {'ratio' if ask.ratio else 'amount'} could not be read" + (f" ({ask.open[0]})" if ask.open else ""), ids)]
    if unsure:
        p = part(label, "liquid_assets", UTV, f"{said}; the amount asked lies inside that difference", ids,
                 gaps=["liquid assets not certain from the scan"], fixable=["CA certificate of liquid assets"])
        p["needs_review"] = review
        return [p]
    if ask.ratio:
        wanted_all = [yearly.Demand(need, yearly.Mode("plain") if ask.mode.way == "either" else ask.mode, ask.most is not None)]
    else:
        wanted_all = _yearly_demands(req, "credit", crit.get("numeric_rule"), amounts.asked(req, "credit", crit.get("numeric_rule"))) if not ask.positive else [yearly.Demand(0.0, ask.mode)]
        if not ask.positive and not any(d.need == need for d in wanted_all):  # the plain rupee figure read above
            wanted_all = [yearly.Demand(need, ask.mode)]
    mode = next((d.mode for d in wanted_all if d.need == need), ask.mode)

    every_year = list(dict.fromkeys([*years, *absent]))

    def done(p: dict[str, Any]) -> list[dict[str, Any]]:
        others = {fy: more for fy, v in getattr(have, "others", {}).items() if fy in value and (more := [x for a, b, m in v if yearly.contradicts(x := (a / b if b else 0.0) if ask.ratio else (a - b) * m, value[fy])])}
        yearly.confirm(p, wanted_all, value, others, every_year, may_refuse=not review and not credit_ok)
        return [p]

    if mode.way in ("average", "total") and not ask.ratio and not absent and len(value) == len(years) > 1:  # 'an average working capital of Rs 1 crore over the last three years'
        whole = sum(value.values()) / (len(value) if mode.way == "average" else 1)
        ok, name = whole > 0 if ask.positive else whole >= need, mode.way
        refutes = not ok and not review and not credit_ok
        p = part(label, "liquid_assets", MEETS if ok else DNM if refutes else UTV, f"{said}; {name} ₹{whole / 1e5:,.2f} lakh, {'' if ok else 'below '}₹{need / 1e5:,.2f} lakh asked", ids, noncompliance=ids if refutes else None)
        if review:
            p["needs_review"] = review
        return done(p)
    if mode.way in ("average", "total") and (ask.ratio and len(years) > 1 or absent):
        return [part(label, "liquid_assets", UTV, f"{said}; an {mode.way} over these years is not worked out" + (f"; FY {', '.join(absent)} not readable in PMS" if absent else ""), ids, gaps=[f"{mode.way} over FY {', '.join(years)} not shown"])]
    good = [fy for fy, v in value.items() if (v > 0 if ask.positive else v <= need if ask.most is not None else v >= need)]
    low = [fy for fy in value if fy not in good]
    wanted = mode.n if mode.way == "some" else len(set(years) | set(absent))
    asked_for = f"₹{need / 1e5:,.2f} lakh" if not ask.ratio else f"{need:g}"
    if mode.way == "open" and low and (good or absent):  # a year that is good, or one PMS does not hold
        return [part(label, "liquid_assets", UTV, f"{said}; the condition does not say whether one year is enough" + (f"; FY {', '.join(absent)} not readable in PMS" if absent else ""), ids, gaps=["whether every year or one of them must reach it"])]
    if absent and len(good) >= wanted:
        absent = []
    if len(good) >= wanted and not absent:
        p = part(label, "liquid_assets", MEETS, said, ids)
    elif low and len(low) > len(set(years) | set(absent)) - wanted:  # enough years are below for the condition to fail, whatever the others show
        if credit_ok:
            p = part(label, "liquid_assets", UTV, f"{said}, below the amount; the tender also accepts bank credit "
                     "facilities, not in PMS", ids, gaps=["bank credit-facility certificate not in PMS"])
        else:
            refutes = not review and not (absent and set(years).isdisjoint(per["fys"] or [latest]))  # a figure read around a damaged scan never refutes the condition
            p = part(label, "liquid_assets", DNM if refutes else UTV, f"{said}, {'above the most allowed' if ask.most is not None else 'below the required'} {asked_for}", ids, noncompliance=ids if refutes else None)
    elif good:
        p = part(label, "liquid_assets", PARTIAL, f"{said}; the year asked (FY {', '.join(absent)}) is not readable in PMS", ids, gaps=[f"liquid assets for FY {', '.join(absent)} not shown"])
    else:
        p = part(label, "liquid_assets", UTV, f"{said}; the year asked (FY {', '.join(absent)}) is not readable in PMS", ids, gaps=[f"liquid assets for FY {', '.join(absent)} not shown"])
    if review:
        p["needs_review"] = list(p.get("needs_review") or []) + review
    fy = max(value)
    if re.search(r"certificate[^.]{0,160}liquid\s+assets?|liquid\s+assets?[^.]{0,80}certificate|CA\s+certificate\s+for\s+"
                 r"liquid", f"{req} {crit.get('evidence_required') or ''}", re.I):
        p["actions"] = [f"obtain the auditor's / CA certificate of liquid assets as on 31 March {fy[:2]}{fy[-2:]} "
                        "(the tender asks for it beside the financial statements; none for that year was found by name)"]
    return done(p) + [not_checked(x, "liquid_assets") for x in ask.open]


def fy_label_of(start: int) -> str:
    return P.fy_label(start - 1)


_PRODUCT_STOP = {"the", "a", "an", "of", "for", "and", "or", "be", "must", "should", "shall", "bidder", "solution",
                 "software", "system", "web", "based", "proposed", "oem", "original", "equipment", "manufacturer",
                 "in", "house", "developed", "own", "product", "ready", "made", "proven", "specifically", "designed",
                 "sector", "with", "its", "is", "to", "by", "copy", "certificate", "ipr", "copyright", "all", "both",
                 "from", "one", "single", "company", "no", "partner", "solutions", "allowed", "third", "party",
                 "tier", "eligible", "participate", "individual", "entities", "entity", "authorized", "authorised"}
# words every copyright / IPR registration prints whatever the work is ('Copyright Office', 'Registrar of
# Copyrights', 'Government of India'): never evidence that the registered work is the product asked for
_REGISTRATION_BOILERPLATE = {"office", "registrar", "copyrights", "registration", "registered", "register", "government",
                             "india", "extract", "diary", "work", "works", "author", "authors", "title", "class",
                             "literary", "computer", "programme", "program", "date", "applicant", "name", "address",
                             "nationality", "publication", "published", "unpublished", "language", "rights", "deputy"}


# words of a developer / owner condition that name no product ('Only Original Software Developer shall bid')
_DEVELOPER_ROLE_WORDS = {"only", "osd", "osds", "developer", "developers", "owner", "owners", "submit", "bid", "bids",
                         "bidders", "may", "shall", "should", "must", "can", "will", "are"}


def _product_items(req: str) -> list[str]:
    """The products the bidder must own: the list after 'OEM ... for' / 'in-house developed', split per item."""
    m = re.search(r"(?:OEM|original\s+equipment\s+manufacturer|in-?house\s+developed|own)\b[^:]{0,40}?"
                  r"(?:\bfor\b|\bof\b|:)\s*(.+)", req, re.I | re.S)
    lead = re.match(r"\s*(?:the\s+)?(?:bidder|vendor|tenderer|agency)\s+(?:must|shall|should)\s+(?:offer|provide|propose|have|"
                    r"own|supply)\s+(?:an?\s+|the\s+|its\s+)?", req, re.I)  # else the clause itself hides the first item
    body = re.sub(r"\([^()]*\)", " ", m.group(1) if m else req[lead.end():] if lead else req)  # '(ATM, POS, UPI)' details one item
    body = re.split(r"(?<=[.])\s+(?=[A-Z])", body)[0] if not re.search(r"\d+\.\d+\.\d+", body) else body
    items = [i.strip(" .;,()") for i in re.split(r"\s*(?:\d+(?:\.\d+){1,3}|;|,|\band\b|\(|\))\s*", body)]
    # 'Tier-1 CBS solutions are eligible to participate': the product is the noun phrase, not the clause after it
    items = [re.split(r"\s+(?:are|is|should|must|shall|will|having|has|have|can|may)\b", i, maxsplit=1, flags=re.I)[0]
             for i in items]
    items = [i for i in items if len([w for w in re.findall(r"[A-Za-z]+", i) if w.lower() not in _PRODUCT_STOP]) >= 1
             and not re.search(r"copyright|intellectual\s+property|\bIPR\b|\bon\s+its\s+name\b", i, re.I)]
    return items[:8] or [req]


def _key_words(text: str) -> set[str]:
    """Distinctive words; an acronym is also expanded to the initials of any capitalised word run in ``text``
    ('Core Banking Solution' adds 'cbs')."""
    words = {w.lower() for w in re.findall(r"[A-Za-z]{3,}", text) if w.lower() not in _PRODUCT_STOP}
    for run in re.findall(r"(?:\b[A-Z][a-z]+\s+){1,3}[A-Z][a-z]+", text):
        words.add("".join(w[0] for w in run.split()).lower())
    return words


def _named_together(words: set[str], text: str) -> bool:
    """The words of the product's name stand side by side: 'Contract Labour Management' is not 'Contract Management'."""
    names = _name_words(words)
    run: set[str] = set()
    for w in re.findall(r"[a-z]+", text.lower()):
        run = run | {w} if w in names else run if w in _PRODUCT_STOP or w in _REGISTRATION_BOILERPLATE else set()
        if run >= set(names):
            return True
    return not names


def _name_words(words: set[str]) -> set[str]:
    """The words that make the product's name: neither an abbreviation of them ('CBS') nor how it is built ('web based')."""
    longer = {w for w in words if len(w) > 3} - {"based", "cloud", "online", "enabled", "integrated", "ready", "made", "proven", "native", "browser", "latest", "version"}
    return longer or words


def check_product_ownership(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    """The bidder owns the product (OEM / in-house): a copyright / IPR registration of a product of that kind held in
    the company's name. A product with no registration in PMS is Unable to Verify; nothing here proves the absence
    of ownership (a third party named elsewhere is a review point, never Does Not Meet)."""
    req = condition_text(crit) or crit.get("requirement") or ""
    regs = [d for d in ctx.company_docs() if re.search(r"copyright|\bIPR\b|patent|software\s+registration",
                                                       f"{d.get('document_type')} {d.get('file_name')}", re.I)]
    held = []
    for d in regs:
        meta, pages = ctx.doc(d["id"])
        text = " ".join(pages.values())
        title = re.search(r"title\s+of\s+the\s+work\s*[:\-]?\s*([^\n]{3,120})", text, re.I)
        held.append((d, meta, pages, _key_words(f"{d.get('file_name')} {meta.get('title') or ''} "
                                                f"{title.group(1) if title else text[:600]}")
                     - _REGISTRATION_BOILERPLATE))
    parts = []
    items = _product_items(req)
    tender_product = None
    named = [i for i in items if i != req and not _DEVELOPER_SELF.search(i) and
             {w.lower() for w in re.findall(r"[A-Za-z]+", i)} - _PRODUCT_STOP - _DEVELOPER_ROLE_WORDS]
    if not named and _DEVELOPER_SELF.search(req):
        # 'Only the Original Software Developer may bid' names no product: the product is the one this tender buys
        t = ctx.tender or {}
        tender_product = " ".join(str(t.get(k) or "") for k in ("title", "scope_summary")).strip() or None
        items = [tender_product] if tender_product else items
    for item in items:
        words = _key_words(item) - _REGISTRATION_BOILERPLATE
        label = f"Bidder owns the product: {item[:80]}" if not tender_product else \
            f"Bidder is the original developer of the tender's software " \
            f"({str((ctx.tender or {}).get('scope_summary') or item)[:80]})"
        if tender_product:  # many words: the registration sharing the most of them, at least two
            scored = sorted(((len(words & kw), (d, meta, pages)) for d, meta, pages, kw in held), key=lambda x: -x[0])
            hit = scored[0][1] if scored and scored[0][0] >= 2 else None
        else:
            hit = next(((d, meta, pages) for d, meta, pages, kw in held if words and _name_words(words) <= kw and _named_together(words, f"{d.get('file_name')} {meta.get('title') or ''} {' '.join(pages.values())[:3000]}")), None) or next(
                ((d, meta, pages) for d, meta, pages, kw in held if words and len(words & kw) >= min(2, len(words))), None)
            whole = bool(hit) and _name_words(words) <= _key_words(near := f"{hit[0].get('file_name')} {hit[1].get('title') or ''} {' '.join(hit[2].values())[:3000]}") and _named_together(words, near)
        if not hit:
            p = part(label, "product_ownership", UTV, f"no copyright / IPR registration for '{item[:80]}' in PMS",
                     gaps=[f"ownership of '{item[:60]}' not shown"],
                     fixable=[f"copyright / IPR registration of the {item[:60]} in the company's name"])
            p["needs_review"] = [f"ownership of '{item[:60]}' not shown: check whether a third party provides it"]
            parts.append(p)
            continue
        d, meta, pages = hit
        n, t = min(pages.items())
        line = next((ln.strip() for ln in t.splitlines() if words & _key_words(ln)), None) if not tender_product else \
            max((ln.strip() for ln in t.splitlines() if words & (_key_words(ln) - _REGISTRATION_BOILERPLATE)),
                key=lambda ln: len(words & _key_words(ln)), default=None)
        ids = [bag.add_quote(meta, pages, line, page=n, extracted_by="pattern",
                             fact=f"{d.get('document_type')}: {line[:120]}", supports=label)] if line else []
        ids = [i for i in ids if i]
        if ids and not tender_product and not whole:  # only some words of the product's name: perhaps another product
            p = part(label, "product_ownership", PARTIAL, f"{d.get('document_type')} held ({d.get('file_name')}), but its title does not name the whole product '{item[:60]}'", ids,
                     gaps=[f"a registration that names '{item[:60]}'"])
            p["needs_review"] = [f"decide whether {d.get('file_name')} is the registration of '{item[:60]}'"]
        elif ids:
            p = part(label, "product_ownership", MEETS, f"{d.get('document_type')} held ({d.get('file_name')})", ids)
        else:  # matched by the document's name in PMS; the product name could not be quoted from its page
            title = str(meta.get("title") or d.get("title") or "")
            tkw = (_key_words(f"{d.get('file_name')} {title}") - _REGISTRATION_BOILERPLATE)
            named = bool(words) and len(words & tkw) >= min(2, len(words))
            ev = bag.add_record("company", f"{d.get('file_name')}" + (f" (PMS title: {title})" if title else ""),
                                fact=f"{d.get('document_type')} listed in PMS", supports=label, meta={**d, "_id": d["id"]})
            if named:  # as for a registration listed in PMS whose number is unreadable: at most Partially Meets
                p = part(label, "product_ownership", PARTIAL, f"{d.get('document_type')} listed in PMS for this "
                         f"product ({d.get('file_name')}); the product name could not be read on its page",
                         [ev], gaps=[f"'{item[:60]}' not readable on the registration"],
                         fixable=[f"a legible copy of the {d.get('document_type')}"])
            else:
                p = part(label, "product_ownership", UTV, f"{d.get('document_type')} in PMS ({d.get('file_name')}), "
                         "but the product name could not be read on its page", [ev],
                         gaps=[f"'{item[:60]}' not readable on the registration"])
            p["needs_review"] = [f"read the registration for '{item[:60]}'"]
        holder = _holder_note(ctx, pages)
        if holder:
            p["notes"].append(holder)
            if "could not be matched" in holder:
                p["verdict"] = PARTIAL if ids else UTV
                p.setdefault("needs_review", []).append(holder)
        parts.append(p)
    return parts


# the kind of product a vendor / OEM sentence speaks of: 'respective ERP Product Vendor' -> ERP. Only short product
# names (an acronym, 'e-Office') the tender itself also uses for what it buys, never a role word
_KIND_TOKEN = re.compile(r"\b(?:[A-Z]{2,6}|[eE]-?[A-Z][a-z]{3,})\b")
_NOT_A_KIND = {"OEM", "OEMS", "MAF", "SI", "LOA", "LOI", "RFP", "RFQ", "EOI", "IT", "ICT", "PSU", "GST", "PAN", "ISO", "CMMI",
               "CSP", "MSP", "JV", "NIT", "TOR", "SLA", "AMC", "INR", "TQ", "PQ", "COTS", "IPR", "OSD", "ASP", "AND", "OR",
               "THE", "FOR", "OF", "ITES", "UAT", "DC", "DR"}
_ORDER_TYPES = {"Work Order", "Purchase Order", "Contract", "Agreement", "LOI", "Completion Certificate",
                "Client Testimonial", "Acceptance of Tender-cum-Order", "Acceptance of Quotation-cum-Order"}


def product_kinds(ctx: Ctx, crit: dict[str, Any]) -> list[str]:
    """Every product kind named in the row's vendor / OEM sentences that the tender's title or scope also names."""
    t = ctx.tender or {}
    bought = " ".join(str(t.get(k) or "") for k in ("title", "scope_summary", "executive_brief"))
    out: list[str] = []
    for sent in condition_sentences(crit.get("requirement") or ""):
        if not re.search(r"\bOEM|vendor|manufacturer|authori[sz]", sent, re.I):
            continue
        for tok in _KIND_TOKEN.findall(sent):
            if tok.upper() not in _NOT_A_KIND and tok not in out and re.search(rf"\b{re.escape(tok)}\b", bought, re.I):
                out.append(tok)
    return out


def registered_works(ctx: Ctx) -> list[dict[str, Any]]:
    """Software works registered to the company: [{doc, meta, pages, page, title, title_quote, names}] with the short names of the
    work ('IBS - INTEGRATED BUSINESS SUITE' -> IBS, INTEGRATED BUSINESS SUITE)."""
    out = []
    for d in ctx.company_docs_of("Copyright", "Software Registration"):
        meta, pages = ctx.doc(d["id"])
        for n, t in sorted(pages.items()):
            m = re.search(r"tit?le\s+of\s+the\s+work\s*[:\-+©]?\s*[‘'“\"]?([^\n’'”\"]{3,90})", t, re.I)
            if m:
                title = " ".join(m.group(1).split())
                names = [x.strip() for x in re.split(r"\s+[-–—:]\s+", title) if len(x.strip()) >= 3]
                out.append({"doc": d, "meta": meta, "pages": pages, "page": n, "title": title, "names": names or [title],
                            "title_quote": m.group(1).strip()})
                break
    return out


def own_product_evidence(ctx: Ctx, kinds: list[str], bag: EvidenceBag, label: str) -> tuple[dict, list[str], str] | None:
    """A work registered to the bidder that a CLIENT's order or certificate calls a product of every kind asked ('IBS -
    ERP Software'): (the work, evidence ids, the client's words). The bidder's own proposals and brochures are claims
    and are never used; a kind no client document gives the work is not assumed from its name."""
    works = registered_works(ctx)
    if not kinds or not works:
        return None
    kind_rx = [re.compile(rf"\b{re.escape(k)}\b", re.I) for k in kinds]
    docs = [(p, d) for p in ctx.projects() for d in p.get("documents") or [] if d.get("document_type") in _ORDER_TYPES]
    for w in works:
        name_rx = [re.compile(rf"(?<![A-Za-z]){re.escape(x)}(?![A-Za-z])") for x in w["names"]]
        ranked = sorted(docs, key=lambda pd: -sum(bool(rx.search(f"{pd[0].get('title')} {pd[1].get('file_name')}"))
                                                  for rx in name_rx + kind_rx))
        for proj, d in ranked[:8]:
            if not any(rx.search(f"{proj.get('title')} {d.get('file_name')}") for rx in name_rx + kind_rx):
                break
            try:
                meta, pages = ctx.doc(d["id"], max_chars=60000)
            except PMSError:
                continue
            for n, t in sorted(pages.items()):
                flat = re.sub(r"\s+", " ", t)
                hit = next((m for rx in name_rx for m in rx.finditer(flat)
                            if all(k.search(flat[m.start():m.end() + 40]) for k in kind_rx)), None)
                if not hit:
                    continue
                quote = re.split(r"(?<=[a-z]{3})[.;]\s", flat[hit.start():hit.start() + 150])[0].strip()
                quote = quote.rsplit(" ", 1)[0] if len(quote) >= 145 else quote
                ids = [bag.add_quote({**meta, "client_name": proj.get("client")}, pages, quote, page=n,
                                     extracted_by="pattern", supports=label,
                                     fact=f"a client's {d.get('document_type')} calls {w['names'][0]} "
                                          f"{' '.join(kinds)} software"),
                       bag.add_quote(w["meta"], w["pages"], w["title_quote"], page=w["page"], extracted_by="pattern",
                                     supports=label, fact=f"copyright registration of '{w['title']}'")]
                if all(ids):
                    return w, ids, quote
    return None


def check_letter_if_applicable(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> tuple[list[dict[str, Any]], str | None,
                                                                                         list[str]]:
    """'Bidder should provide the product vendor's authorisation letter, if applicable': the letter applies to a third
    party's product. When the bidder owns a product of the kind asked, it is itself the vendor and no letter is due;
    otherwise the row stays what it was, a paper the bidder obtains."""
    kinds = product_kinds(ctx, crit)
    label = f"Vendor of the {' / '.join(kinds)} product" if kinds else "Vendor of the product"
    got = own_product_evidence(ctx, kinds, bag, label)
    holder = _holder_note(ctx, got[0]["pages"]) if got else None
    if not got or holder and "could not be matched" in holder:
        parts, notes = check_declaration(ctx, crit, bag)
        for p in parts:
            p["actions"] = list(p.get("actions") or []) + ["if a third party's product is offered: that vendor's "
                                                           "authorisation letter; if the bidder's own: proof of ownership"]
        return parts, "declaration", notes
    work, ids, quote = got
    p = part(label, "product_ownership", MEETS, f"the bidder is itself the vendor: '{work['title']}' is registered to it "
             f"({work['doc'].get('file_name')}) and a client's document calls it {' '.join(kinds)} ('{quote[:120]}'); the row "
             "asks for another vendor's letter only 'if applicable'", ids)
    if holder:
        p["notes"].append(holder)
    p["actions"] = [f"offer the bidder's own {work['names'][0]}; if another vendor's product is offered instead, obtain that "
                    "vendor's authorisation letter"]
    p["needs_review"] = ["holds only when the bidder offers its own product"]
    return [p], None, []


def check_oem_authorisation(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    """An authorisation letter / partner certificate from the product's maker, in the company documents."""
    label = "Authorisation from the product's OEM / vendor"
    docs = [d for d in ctx.company_docs() if re.search(r"authori[sz]ation|partner\s*(?:ship)?\s+certificate|\bMAF\b",
                                                       f"{d.get('document_type')} {d.get('file_name')}", re.I)]
    if not docs:
        return [part(label, "oem_authorisation", UTV, "no OEM / vendor authorisation letter or partner certificate in "
                     "PMS", gaps=["OEM authorisation not in PMS"], fixable=["OEM authorisation / partner certificate"])]
    d = docs[0]
    meta, pages = ctx.doc(d["id"])
    n, t = min(pages.items()) if pages else (1, "")
    line = next((ln.strip() for ln in t.splitlines() if re.search(r"authori[sz]|partner", ln, re.I)), None)
    ids = [i for i in [bag.add_quote(meta, pages, line, page=n, extracted_by="pattern", fact="authorisation letter",
                                     supports=label)] if i] if line else []
    p = part(label, "oem_authorisation", PARTIAL if ids else UTV, f"{d.get('document_type')} in PMS "
             f"({d.get('file_name')}); the period and product it covers are not checked automatically", ids,
             gaps=["authorisation period / product not checked"])
    p["needs_review"] = ["check the OEM, product and period on the authorisation"]
    return [p]


# a power of attorney among the members of a consortium / JV (nominating the lead member, executed by all members):
# a document of the consortium, not the bidder's own authorisation of its signatory
_MEMBERS_POA = re.compile(r"\blead\s+(?:member|partner|bidder|firm)\b|\bconsortium\b|\bjoint[\s-]+venture\b|\bJV\b|"
                          r"\bexecuted\s+by\s+(?:all|each|every)\s+(?:the\s+)?(?:members?|partners?|constituents?)\b|"
                          r"\b(?:all|each|other)\s+(?:the\s+)?(?:consortium\s+|JV\s+)?members\b", re.I)
_OWN_SIGNATORY = re.compile(r"signator(?:y|ies)|\bsign(?:ing)?\s+(?:the\s+|this\s+|all\s+)?(?:bid|tender|proposal|offer)"
                            r"|authori[sz]ed\s+(?:person|representative|official)", re.I)


_DEED = re.compile(r"\bpower\s+of\s+attorney\b(?=[^.;]*\b(?:notar\w+|non-?\s*judicial|stamp(?:ed)?\s+paper|naming\s+this\s+tender|specific\s+to\s+this\s+(?:tender|bid|work)|for\s+this\s+(?:tender|bid)\s+only))", re.I)


def check_authorisation_document(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    """A power of attorney / board resolution for the signatory: only that document proves it. A power of attorney
    among consortium members (nominating the lead member) is not the bidder's own: never Meets on a board resolution."""
    text = f"{crit.get('title') or ''}. {crit.get('requirement') or ''}. {crit.get('evidence_required') or ''}"
    if _MEMBERS_POA.search(text) and not _OWN_SIGNATORY.search(text):
        label = "Power of attorney among consortium / JV members"
        p = part(label, "authorisation_document", UTV, "a power of attorney executed by the members of a consortium "
                 "/ JV (e.g. nominating the lead member): it applies only to a consortium bid, not to a single bidder; "
                 "the bidder's own board resolution / signatory authorisation does not prove it", decided_by="rule",
                 gaps=["consortium members' power of attorney: applies only to a consortium bid"])
        p["notes"].append("not applicable if the bid is by a single entity")
        p["actions"] = ["if bidding as a consortium / JV: power of attorney from all members nominating the lead member"]
        return [p]
    label = "Power of attorney / board resolution for the authorised signatory"
    docs = ctx.own([d for d in ctx.company_docs() if _AUTH_DOC.search(f"{d.get('document_type')} {d.get('file_name')}")])
    unfit = []
    if _DEED.search(text) and not re.search(r"resolution", text, re.I):  # a notarised deed that names this tender: a resolution on file is no such paper
        label = "Power of attorney, notarised or naming this tender"
        docs = [d for d in docs if re.search(r"attorney|\bPOA\b", f"{d.get('document_type')} {d.get('file_name')}", re.I)]
        if not docs:
            p = part(label, "authorisation_document", UTV, "no power of attorney in PMS; the board resolution on file is the ground for one, not the deed itself", gaps=["power of attorney in the form asked not in PMS"],
                     fixable=["execute the power of attorney in the form the tender asks, on the strength of the board resolution"])
            p["actions"] = ["execute the power of attorney in the form the tender asks, on the strength of the board resolution"]
            return [p]
    for d in sorted(docs, key=lambda d: bool(own_paper.dated_after(d, ctx.bid_date))):
        meta, pages = ctx.doc(d["id"])
        whole = "\n".join(pages.values())
        end, other = own_paper.valid_to(whole), own_paper.for_other_tender(whole, ctx.tender)
        if end and ctx.bid_date and end[0] < ctx.bid_date or other:
            unfit.append(f"{d.get('file_name')}: " + (f"'{end[1]}', before the bid date {ctx.bid_date.isoformat()}" if end and ctx.bid_date and end[0] < ctx.bid_date else f"'{other}', not this tender"))
            continue
        for n, t in sorted(pages.items()):
            m = re.search(r"[^\n]*(?:resolved|resolution|power\s+of\s+attorney|authori[sz]e)[^\n]*", t, re.I)
            if m:
                ev = bag.add_quote(meta, pages, m.group(0).strip(), page=n, extracted_by="pattern",
                                   fact=f"{d.get('document_type')}: {m.group(0).strip()[:120]}", supports=label)
                if ev:
                    p = part(label, "authorisation_document", MEETS, f"{d.get('document_type')} in PMS "
                             f"({d.get('file_name')}); the signatory named must be the one signing this bid", [ev])
                    p["actions"] = ["use the signatory named in the resolution, or issue a fresh one for this bid"]
                    if re.search(r"power\s+of\s+attorney", text, re.I) and not re.search(r"resolution", text, re.I) and \
                            not re.search(r"attorney", f"{d.get('document_type')} {d.get('file_name')}", re.I):
                        p["actions"].append("execute the power of attorney the tender names as proof, on the strength of "
                                            "this resolution")
                    return [p]
    p = part(label, "authorisation_document", UTV, "no power of attorney or board resolution in PMS" + (f" that fits this bid ({'; '.join(unfit)})" if unfit else ""),
             gaps=["POA / board resolution not in PMS"], fixable=["board resolution / POA for the signatory"])
    p["actions"] = ["issue a board resolution / power of attorney for the signatory"]
    return [p]


# ---------------------------------------------------------------- hand-over from extraction

def _words(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]{3,}", (text or "").lower())
            if w not in {"the", "and", "shall", "should", "must", "bidder", "with", "for", "have", "has", "copy", "of"}}


def unjudged_rubric_parts(crit: dict[str, Any]) -> list[str]:
    """A rubric row's ``parts`` are not judged by the matcher. A part that states a condition of its own (a number or
    a must/should, with words largely NOT in the row's requirement) is listed as 'not checked' with a review flag. It
    is a note, not a verdict part: parts often restate the row in other words."""
    req = _words(f"{crit.get('requirement') or ''} {crit.get('evidence_required') or ''}")
    out = []
    for p in crit.get("parts") or []:
        text = (p.get("requirement") if isinstance(p, dict) else str(p)) or ""
        w = _words(text)
        if len(w) < 4 or len(w & req) / len(w) >= 0.6:
            continue
        if not re.search(r"\d|\b(?:must|shall|should|minimum|at\s+least|not\s+less|registered|valid)\b", text, re.I):
            continue
        title = (p.get("title") if isinstance(p, dict) else None) or text[:60]
        out.append(f"{title}: '{' '.join(text.split())[:180]}'")
    return out


# a place of the tender: 'Clause 3.2', 'the eligibility table in Annexure II', 'the checklist', 'p.25', '03_portal_notice.html'
_PLACE = re.compile(r"\b(?:clause|section|sec\.|annexure|annex|appendix|schedule|corrigendum|addendum|form(?:at)?|table|check-?\s?list|portal(?:\s+notice)?|"
                    r"notice|cover\s+page|page|p\.|pp\.|nit|data\s+sheet|bid\s+document|main\s+body)\b\.?\s*[\w.]*|\b[\w-]+\.(?:html|pdf|docx?|xlsx?)\b", re.I)
_AGAINST = re.compile(r"\b(?:but|whereas|while|however|contradict\w*|conflict\w*|inconsisten\w*|differ(?:s|ent|ently)?|mismatch|restricts?|instead|"
                      r"do(?:es)?\s+not\s+(?:match|agree|tally)|cannot\s+follow\s+both|under\s+the\s+other|on\s+the\s+other\s+hand)\b", re.I)
# the reader says that the places agree, or remarks on spelling, numbering or one unclear phrase
_NO_CONFLICT = re.compile(r"\b(?:same\s+(?:condition|requirement|value|figure|amount|meaning|thing|in\s+substance)|in\s+substance|agree(?:s)?\b(?<!not agree)|"
                          r"not\s+(?:a\s+)?contradict\w*|rather\s+than\s+a\s+contradiction|typo\w*|misprint|spelling|spelt|grammatical\w*|"
                          r"number(?:ed|ing)|identical|consistent\s+with|no\s+(?:real\s+)?(?:difference|conflict))\b", re.I)


TWO_VERSIONS_SYSTEM = (
    "A reader of a tender wrote remarks. You get one condition of the tender and the remarks that quote it. For each remark decide: "
    "does it report that two places of the tender (clauses, volumes, forms, annexures, notices, replies to queries ...) set THIS "
    "condition differently, so that a bidder could satisfy one place and fail the other? Not so: a remark on grammar, spelling, "
    "numbering or unclear wording; a difference that asks the same in substance; a difference about another condition; a remark that "
    "something is missing or hard to obtain. Write both versions in a few words. Reply with JSON {\"remarks\": [{\"n\": 1, "
    "\"two_versions\": true|false, \"one_place\": \"<what one place asks>\", \"other_place\": \"<what the other asks>\"}]}.")


def ask_two_versions(ctx: Ctx, crit: dict[str, Any], remarks: list[str]) -> list[str]:
    """The remarks the fast model reads as two versions of this condition, each with both versions written down."""
    if not remarks or not ctx.llm.enabled:
        return []
    got = ctx.llm.json_call("two_versions", TWO_VERSIONS_SYSTEM, f"Condition: {crit.get('requirement')}\n\nRemarks:\n" + "\n".join(
        f"{n}. {r[:900]}" for n, r in enumerate(remarks, 1)), max_tokens=150 + 120 * len(remarks), section=crit.get("id"))
    out = []
    for x in (got or {}).get("remarks") or []:
        if not isinstance(x, dict) or x.get("two_versions") is not True or str(x.get("n")) not in map(str, range(1, len(remarks) + 1)):
            continue
        one, other = (" ".join(str(x.get(k) or "").lower().split()) for k in ("one_place", "other_place"))
        if one and other and one != other:
            out.append(remarks[int(x["n"]) - 1])
    return out


# a table of marks beside the condition is no second version of it
_MARKS_REMARK = re.compile(r"\bslabs?\b|\bmarks?\b|\bscor(?:e|es|ing)\b|\btechnical\s+evaluation\b|\bTQ\b", re.I)


def linked_remarks(crit: dict[str, Any], ambiguities: list[dict[str, Any]]) -> list[str]:
    """What extraction noted about this row's own condition: the remark quotes its sentence (perhaps in other words) and itself
    speaks of the same matter."""
    own = _content(crit.get("requirement") or "")
    out = []
    for a in ambiguities or []:
        quote, issue = _content(str(a.get("quote") or "")), " ".join(str(a.get("issue") or "").split())
        shared = len(quote & own)
        if issue and len(quote) >= 3 and shared >= 3 and shared / min(len(quote), len(own)) >= 0.6 \
                and own & _content(issue) and not _MARKS_REMARK.search(issue):
            out.append(issue)
    return list(dict.fromkeys(out))


def tender_contradictions(crit: dict[str, Any], ambiguities: list[dict[str, Any]]) -> list[str]:
    """The contradictions extraction recorded about this row's own condition: the remark sets two places of the tender
    against each other. A remark on spelling, numbering or one unclear phrase is none, nor is one on another row's
    condition."""
    out = []
    for issue in linked_remarks(crit, ambiguities):
        places = {re.sub(r"\W+", "", m.group(0).lower()) for m in _PLACE.finditer(issue)}
        if len(places) >= 2 and _AGAINST.search(issue) and not _NO_CONFLICT.search(issue):
            out.append(issue)
    return out


_FILLER_WORDS = set("the and for from with shall should must will may not than any all such has have been being bidder bidders tenderer agency "
                    "are was were its their this that which who during least minimum considered allowed entertained required".split())


def _content(text: str) -> set[str]:
    """Content words and numbers, cut to a stem ('allowed' and 'filler' words left out)."""
    return {(w[:-1] if len(w) > 3 and w.endswith("s") else w)[:6] for w in re.findall(r"[a-z]{3,}|\d+", (text or "").lower())
            if w not in _FILLER_WORDS}


_IF_AVAILABLE = re.compile(r"([^.;\n]{3,80}?)[\s,(\[]*\b(?:if|where|wherever)\s+available\b", re.I)


def only_if_available(crit: dict[str, Any], parts: list[dict[str, Any]]) -> None:
    """What the tender asks for 'if available' can be missing or out of date without refusing the bidder: never Does Not Meet."""
    text = f"{crit.get('requirement') or ''}\n{crit.get('evidence_required') or ''}"
    whole = str(crit.get("applies_if") or "").lower().startswith("optional")
    asked = [_content(" ".join(m.group(1).split()[-5:])) - {"certif", "copy"} for m in _IF_AVAILABLE.finditer(text)]
    for p in parts:
        if p.get("verdict") == DNM and (whole or any(x & _content(str(p.get("part"))) for x in asked)):
            p["verdict"], p["noncompliance_evidence_ids"] = UTV, []
            p["explanation"] = f"asked for only if available, so it cannot refuse the bidder: {p['explanation']}"


def carry_variants(crit: dict[str, Any], verdict: dict[str, Any]) -> None:
    """'variants' (other versions of the same condition) and the row's own needs_review from extraction: the review
    flag is kept and the explanation names every version, saying which one governs."""
    variants = [v for v in crit.get("variants") or [] if isinstance(v, dict)]
    reasons = list(verdict.get("review_reasons") or [])
    unjudged = unjudged_rubric_parts(crit)
    if unjudged:
        verdict["explanation"] = (verdict.get("explanation") or "") + " Not checked (held in the row's parts, not " \
            "judged automatically): " + "; ".join(unjudged) + "."
        reasons.append("conditions in the row's parts were not judged: " + "; ".join(u.split(":")[0] for u in unjudged))
    if crit.get("estimate_note"):
        verdict["explanation"] = (verdict.get("explanation") or "") + f" ({crit['estimate_note']}.)"
    if variants:
        lines = []
        for v in variants:
            where = " ".join(str(x) for x in (v.get("file"), f"p.{v.get('page')}" if v.get("page") else None) if x)
            lines.append(f"{'governs' if v.get('governs') else 'other version'}{' (' + where + ')' if where else ''}: "
                         f"'{' '.join(str(v.get('text') or v.get('quote') or '').split())[:200]}'"
                         + (f" [{v.get('difference')}]" if v.get("difference") else ""))
        verdict["explanation"] = (verdict.get("explanation") or "") + " Versions of this condition in the tender: " + \
            "; ".join(lines) + ". The row is judged on its main (stricter) text."
        reasons.append("the tender states this condition in more than one version: check which governs")
    if crit.get("needs_review") is True or (isinstance(crit.get("needs_review"), str) and crit.get("needs_review")):
        reasons.append("extraction flagged this row for review" + (f": {crit['needs_review']}"
                                                                    if isinstance(crit.get("needs_review"), str) else ""))
    if reasons != list(verdict.get("review_reasons") or []):
        verdict["review_reasons"] = list(dict.fromkeys(reasons))
        verdict["needs_review"] = True


def check_own_or_oem(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]]:
    """'The bidder should be the OEM or an authorised partner of the OEM': either proof satisfies; the better of the
    two is used and the other is named."""
    own = check_product_ownership(ctx, crit, bag)
    oem = check_oem_authorisation(ctx, crit, bag)
    rank = {MEETS: 3, PARTIAL: 2, UTV: 1, DNM: 0}
    score = lambda ps: min(rank[p["verdict"]] for p in ps)  # noqa: E731
    best, other = (own, oem) if score(own) >= score(oem) else (oem, own)
    for p in best:
        p["notes"].append("either alternative satisfies; the other: " + "; ".join(
            f"{q['part']}: {q['verdict']}" for q in other))
    return best


# ---------------------------------------------------------------- proof documents named by the row

# kinds of company document a row may name as proof -> (requirement words, PMS document types / file-name words)
PROOF_KINDS = [
    ("certificate of incorporation", r"certificate\s+of\s+incorporation|incorporation\s+certificate", r"incorporation"),
    ("audited financial statements", r"audited\s+(?:financial\s+statements?|balance\s+sheets?|accounts?)|balance\s+sheets?",
     r"financial\s+statement|balance\s+sheet|audited"),
    ("income-tax returns", r"income\s*-?\s*tax\s+returns?|\bI\.?\s?T\.?\s?Rs?\b", r"income\s+tax\s+return|\bITR"),
    ("CA certificate", r"\bCA\s+certificate|chartered\s+accountant'?s?\s+certificate|statutory\s+auditor'?s?\s+"
     r"certificate", r"CA\s+certificate|chartered|auditor"),
    ("GST registration certificate", r"\bGST\s+(?:registration\s+)?certificate", r"GST"),
    ("PAN card", r"\bPAN\s+card", r"PAN"),
    ("bank solvency certificate", r"solvency\s+certificate", r"solvency"),
    ("Udyam / MSME certificate", r"\budyam\b|\bMSME\s+certificate|\bNSIC\b", r"udyam|msme|nsic"),
    ("Memorandum of Association", r"memorandum\s+of\s+association|\bMoA\b", r"memorandum"),
    ("EPF / ESI registration", r"\b(?:EPF|ESIC?)\s+registration", r"\bPF\b|EPF|ESIC"),
    ("trade licence", r"trade\s+licen[cs]e", r"trade\s+licen[cs]e"),
]


# proof-of-execution documents a work-experience row may ask for 'any N of'; checked in this order, because
# 'release of performance security after completion' is a security release, not a completion certificate
EXECUTION_PROOFS = [
    ("performance security / bank guarantee release", r"performance\s+(?:security|bank\s+guarantee)|\bP\.?B\.?G\b|"
     r"bank\s+guarantee|security\s+deposit|\bEMD\b", r"guarantee|\bP\.?B\.?G\b|security\s+deposit"),
    ("payment proof", r"payment|settlement|invoice|\bTDS\b|26\s*AS|bank\s+statement", r"payment|receipt|invoice|"
     r"\bTDS\b|26\s*AS|bank\s+statement"),
    ("completion / performance certificate", r"complet|performance\s+(?:report|certificate)|client\s+certificate|"
     r"testimonial|satisfactory|go-?\s?live", r"complet|testimonial|performance\s+(?:report|certificate)|go-?\s?live"),
    ("award document", r"work\s+order|purchase\s+order|\bP\.?O\.?\b|letter\s+of\s+(?:intent|award|acceptance)|\bLO[IA]\b|"
     r"agreement|contract", r"order|\bLO[IA]\b|agreement|contract|acceptance"),
]
_ANY_N_OF = re.compile(r"\bany\s+(\d|one|two|three|four|five)\s+(?:\(\s*\w+\s*\)\s*)?(?:(?:of\s+the\s+)?(?:documents?|"
                       r"proofs?|evidences?)\s+)?(?:(?:out\s+)?of|from)\b\s*(?:the\s+)?(?:following|below|these)?\s*:?\s*(.+)",
                       re.I | re.S)


def any_n_proof_parts(ctx: Ctx, crit: dict[str, Any]) -> list[dict[str, Any]]:
    """'Work order & any two documents out of: payment receipts, release of performance security, final payment,
    completion certificate': N different kinds must exist. A kind of document PMS does not hold at all cannot be one
    of the N; they must be about one work, so they are counted project by project, and the order asked beside them too."""
    text = f"{crit.get('requirement') or ''}\n{crit.get('evidence_required') or ''}"
    m = _ANY_N_OF.search(text)
    if not m:
        return []
    n = int(m.group(1)) if m.group(1).isdigit() else P.NUM_WORDS[m.group(1).lower()]
    listing = re.split(r"\n|(?<=[a-z)])\.\s+(?=[A-Z])", m.group(2), maxsplit=1)[0]
    options = [o.strip(" ,;:&") for o in re.split(r"\(\s*(?:[ivx]+|[a-h]|\d)\s*\)|;|,|\bor\b", listing, flags=re.I)]
    kinds = []
    for o in options:
        for name, need, have in EXECUTION_PROOFS:
            if o and re.search(need, o, re.I):
                if name not in (k[0] for k in kinds):
                    kinds.append((name, have))
                break
    if len(kinds) < 2 or n < 2 or n > len(kinds):
        return []
    release = re.compile(r"releas|return|refund|discharg", re.I)

    def held_by(p: dict[str, Any]) -> list[str]:
        papers = [f"{d.get('document_type') or ''} {d.get('file_name') or ''}" for d in p.get("documents") or []]
        return [name for name, have in kinds if any(  # a guarantee in force is no proof that it was released
            re.search(have, t, re.I) and (not name.startswith("performance security") or release.search(t)) for t in papers)]

    lead = text[max(0, m.start() - 80):m.start()]
    award_need, award_have = next((need, have) for name, need, have in EXECUTION_PROOFS if name == "award document")
    order_too = bool(re.search(award_need, lead, re.I)) and "award document" not in (k[0] for k in kinds)
    best: tuple[int, str, list[str]] = (0, "", [])
    for p in ctx.projects():  # the papers must be about one and the same work
        if order_too and not any(re.search(award_have, str(d.get("document_type") or ""), re.I) for d in p.get("documents") or []):
            continue
        held = held_by(p)
        if len(held) > best[0]:
            best = (len(held), str(p.get("title") or ""), held)
    if best[0] >= n:
        return []
    absent = [name for name, _ in kinds if name not in best[2]]
    p = part(f"Any {n} proofs of execution", "other", "Partially Meets" if best[0] else UTV,
             f"the row asks for any {n} of: {', '.join(k[0] for k in kinds)}, for the same work; "
             + (f"the best project in PMS ({best[1]}) holds only {best[0]} ({', '.join(best[2])})" if best[0] else
                "no project in PMS holds any of them") + f", so {n} cannot be shown",
             decided_by="rule", gaps=[f"no {a} with the project in PMS" for a in absent], fixable=absent)
    p["needs_review"] = [f"no project holds {n} of the proofs of execution asked for; the best holds {best[0]}"]
    return [p]


# whose condition is this: a separate party the bidder brings (cloud service provider, OEM of the offered product,
# sub-contractor), not the bidder. 'manufacturer' / 'importer' / 'JV' in applies_to_bidder_type usually mean "when
# the bidder is one", so only these explicit third parties count.
_THIRD_PARTY = (r"CSPs?|cloud\s+service\s+providers?|OEMs?|original\s+equipment\s+manufacturers?|sub-?\s?contractors?|"
                r"(?:hosting|data\s*cent(?:re|er)|internet|telecom)\s+service\s+providers?|ISPs?|(?:ultimate\s+)?(?:holding|parent|subsidiary|group|sister|associate|promoter)\s+compan(?:y|ies)|"
                r"promoters?|guarantors?")
_THIRD_PARTY_TYPE = re.compile(rf"^\s*(?:{_THIRD_PARTY}|cloud[_\s]service[_\s]provider|sub[_\s]?contractor)\s*$", re.I)
_THIRD_PARTY_TITLE = re.compile(rf"^\s*(?:the\s+)?(?:{_THIRD_PARTY})\b\s*(?:[:\-–]|\s(?!(?:authori[sz]ation|"
                                r"authori[sz]ed|partner|letter|support|undertaking|MAF)\b))", re.I)
_THIRD_PARTY_SUBJECT = re.compile(rf"^\s*(?:the\s+)?(?:proposed\s+|offered\s+|selected\s+)?(?:{_THIRD_PARTY})"
                                  r"(?:\s*\([^)]{0,40}\))?(?:\s+of\s+(?:the\s+)?(?:bidder|tenderer|applicant|agency|firm|company))?\s+(?:should|must|shall|has|have|is|needs?|to\s+be)\b", re.I)
_BIDDER_NOUN = re.compile(r"\b(?:bidders?|tenderers?|SI|system\s+integrators?|service\s+providers?|vendors?|agency|"
                          r"agencies|firms?|applicants?|MSP)\b", re.I)
_BIDDER_TYPE = re.compile(r"\b(?:all|bidders?|msp|system\s+integrator|si|lead|prime|sole)\b", re.I)
# the bidder named as one of the allowed holders: 'The bidder / consortium partner', 'Bidder/CSP', 'bidder or its
# OEM', 'CSP or the bidder'. Then the bidder may itself meet the condition, so its own documents count. 'Bidder and
# CSP' (both of them) is not such a choice.
_ALLOWED_OTHER = rf"(?:(?:consortium|JV)\s+(?:partners?|members?)|{_THIRD_PARTY})"
_JOINT_HOLDER = re.compile(rf"\b(?:bidders?|tenderers?|applicants?)\s*(?:/|\bor\b|\band\s*/\s*or\b)\s*"
                           rf"(?:the\s+|its\s+|their\s+|an?\s+)?{_ALLOWED_OTHER}\b|"
                           rf"\b{_ALLOWED_OTHER}\s*(?:/|\bor\b|\band\s*/\s*or\b)\s*(?:the\s+|an?\s+)?"
                           r"(?:bidders?|tenderers?|applicants?)\b", re.I)


def bidder_is_allowed_holder(crit: dict[str, Any]) -> bool:
    """The bidder is one of the holders the condition allows: the requirement names it beside the other party
    ('The bidder / consortium partner should ...'), or the requirement has no subject of its own and its section
    does ('Certification; a valid copy of ISO 27001' in a CSP section whose rows read 'The bidder / consortium
    partner ...'). A requirement whose own subject is solely the other party ('The OEM should have ...') never is."""
    req = crit.get("requirement") or ""
    if _JOINT_HOLDER.search(req):
        return True
    if _THIRD_PARTY_SUBJECT.match(req):
        return False
    return bool(_JOINT_HOLDER.search(str(crit.get("clause_text") or "")))


def condition_holder(crit: dict[str, Any]) -> str | None:
    """The third party a condition is about (e.g. 'CSP', 'OEM'), or None when it is the bidder's own condition.
    Read from extraction's applies_to_bidder_type (explicit third-party values only), the row title ('CSP: ...',
    'OEM Turnover') and the requirement's own subject ('The OEM should have ...'). None as well when the bidder is
    one of the allowed holders (bidder_is_allowed_holder): only a condition placed solely on another company is a
    third party's."""
    if bidder_is_allowed_holder(crit):
        return None
    kinds = [str(k) for k in crit.get("applies_to_bidder_type") or [] if k]
    if kinds and not any(_BIDDER_TYPE.search(k) for k in kinds):
        third = [k for k in kinds if _THIRD_PARTY_TYPE.match(k.replace("_", " "))]
        if third:
            name = third[0].replace("_", " ")
            return name.upper() if len(name) <= 4 else name
    from .single import other_party

    if (party := other_party(crit.get("requirement") or "")) and re.search(r"member|partner|contractor|vendor", party, re.I) and not kinds:
        return party  # 'the consortium member responsible for the hardware should have been incorporated ...'
    names_bidder = _BIDDER_NOUN.search(crit.get("requirement") or "")
    for text, rx in ((crit.get("title") or "", _THIRD_PARTY_TITLE), (crit.get("requirement") or "", _THIRD_PARTY_SUBJECT)):
        if rx is _THIRD_PARTY_TITLE and names_bidder:
            continue  # 'OEM Status: the bidder must be an OEM' is the bidder's own condition
        m = rx.match(text)
        if m:
            return re.match(rf"\s*(?:the\s+)?(?:proposed\s+|offered\s+|selected\s+)?({_THIRD_PARTY})", text, re.I).group(1)
    return None


# checks written for a third party's papers (authorisations, the offered product); every other check reads the
# bidder's own company documents
THIRD_PARTY_CHECKS = {"letter_if_applicable", "oem_authorisation", "authorisation_document", "own_or_oem", "product_ownership", "declaration"}


def third_party_parts(crit: dict[str, Any], parts: list[dict[str, Any]], holder: str) -> list[dict[str, Any]]:
    """A condition on a third party is never decided from the bidder's own documents: no Does Not Meet ever, and no
    Meets either, except that the bidder may be its own OEM (kept, with a review note)."""
    out = []
    own_oem = re.match(r"OEM|original", holder, re.I) is not None
    for p in parts:
        if p.get("check_type") in THIRD_PARTY_CHECKS:
            out.append(p)
            continue
        if p.get("verdict") == "Meets" and own_oem:
            p.setdefault("needs_review", []).append(f"condition on the {holder}: met from the bidder's own documents, "
                                                    f"which holds only if the bidder is itself the {holder}")
            out.append(p)
            continue
        if p.get("verdict") in ("Meets", "Partially Meets", "Does Not Meet"):
            p = {**p, "verdict": UTV, "noncompliance_evidence_ids": [], "evidence_ids": [],
                 "explanation": f"condition on the {holder}, not the bidder: the bidder's own documents cannot prove "
                                f"or disprove it; check the {holder}'s documents (the bidder's own figures were: "
                                f"{p.get('explanation')})",
                 "gaps": [f"{holder}'s documents not in PMS"], "fixable": [f"{holder}'s certificate / documents"]}
            p["needs_review"] = list(p.get("needs_review") or []) + [f"condition on the {holder}: its documents "
                                                                    "are needed"]
        out.append(p)
    return out


# a duty placed only on a foreign bidder ('A foreign entity shall register in India within six months')
_FOREIGN = (r"(?:foreign|overseas|non-?\s?(?:indian|resident))\s+(?:entit(?:y|ies)|bidders?|compan(?:y|ies)|firms?|tenderers?|"
            r"applicants?|vendors?)|(?:entit(?:y|ies)|bidders?|compan(?:y|ies)|firms?|tenderers?)\s+(?:incorporated|registered|"
            r"established)\s+outside\s+india")
_FOREIGN_SUBJECT = re.compile(rf"^\W*(?:\(?\w{{1,3}}[.)]\s*)?(?:(?:in\s+(?:the\s+)?case\s+of|if\s+the\s+bidder\s+is|where\s+the\s+"
                              rf"bidder\s+is|for)\s+)?(?:an?\s+|any\s+|the\s+|all\s+)?(?:{_FOREIGN})\b", re.I)
_DUTY = re.compile(r"\b(?:shall|must|should|is\s+required|are\s+required|has\s+to|have\s+to|will\s+have\s+to)\b", re.I)


def foreign_bidder_duty(crit: dict[str, Any]) -> str | None:
    """The row's duty sentence when every duty it states is on a foreign bidder, else None. A sentence that also binds
    an Indian bidder keeps the row a condition of its own."""
    duties = [x for x in condition_sentences(crit.get("requirement") or "") if _DUTY.search(x)]
    if not duties or not all(_FOREIGN_SUBJECT.match(x) for x in duties):
        return None
    if any(re.search(r"\b(?:both|indian\s+(?:and|or)\s+foreign|foreign\s+(?:and|or)\s+indian)\b", x, re.I) for x in duties):
        return None
    return " ".join(duties[0].split())


def not_applicable_parts(ctx: Ctx, crit: dict[str, Any], bag: EvidenceBag) -> list[dict[str, Any]] | None:
    """A duty of a foreign bidder does not apply to a bidder incorporated in India (its MCA certificate, quoted): shown
    as not applicable, never as met. None when the row is not such a duty or the bidder's country is not proven."""
    duty = foreign_bidder_duty(crit)
    if not duty:
        return None
    entity = check_legal_entity(ctx, {**crit, "requirement": "a company registered under the Companies Act"}, bag)
    ids = [i for i in entity["evidence_ids"] if (next((e for e in bag.items if e["id"] == i), {}).get("values") or {}).get("cin")]
    if not ids:
        return None
    return [part(crit.get("title") or "Duty of a foreign bidder", "other", UTV, "not applicable: this duty is placed on a "
                 f"foreign bidder only ('{duty[:160]}'); the bidder is incorporated in India (certificate of incorporation), "
                 "so there is nothing to prove", ids, decided_by="rule")]


# certificates asked of a proposed facility ('the proposed Data Centre and DRC comply with ISO 27001 ...'), not of
# the bidder: the bidder's own certificate (its own site) does not cover that scope / site
_FACILITY_CERTS = re.compile(r"\b(?:proposed|offered)\s+(?:data\s*cent(?:re|er)s?|DCs?\b|DRCs?\b|DR\s+(?:site|cent)|"
                             r"disaster\s+recovery|SOC\b|facilit\w+|hosting\s+(?:site|facilit\w+))", re.I)


def facility_certificate_parts(crit: dict[str, Any], parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A certificate the requirement asks of a proposed facility: the bidder's own certificate covers its own site,
    a wrong scope / site, so the part is Unable to Verify (the facility's certificate is needed)."""
    m = _FACILITY_CERTS.search(crit.get("requirement") or "")
    if not m:
        return parts
    out = []
    for p in parts:
        if p.get("check_type") == "certification" and p.get("verdict") in (MEETS, PARTIAL):
            p = {**p, "verdict": UTV, "noncompliance_evidence_ids": [],
                 "explanation": f"the certificate in PMS is the bidder's own (its own site); the requirement asks it of "
                                f"the {' '.join(m.group(0).split())}, so its scope / site is not covered "
                                f"({p.get('explanation')})",
                 "gaps": list(p.get("gaps") or []) + [f"certificate for the {' '.join(m.group(0).split())} not in PMS"],
                 "needs_review": list(p.get("needs_review") or []) + ["certificate site / scope: asked of the "
                                                                     f"{' '.join(m.group(0).split())}"]}
        out.append(p)
    return out


# papers a condition can demand that no other check reads: (name, words in the condition, words in a document's type or file name)
DEMANDED_PAPERS = [
    ("credit rating", r"\bcredit\s+rating|\brating\s+(?:letter|certificate|rationale)|\binvestment[\s-]*grade\b", r"\brating\b|\bCRISIL\b|\bICRA\b|\bCARE\b|\bacuite\b|brickwork|india\s*ratings"),
    ("professional tax registration", r"\bprofession(?:al)?\s+tax\b|\bPTEC\b|\bPTRC\b", r"profession(?:al)?\s*tax|\bPT[ER]C\b"),
    ("contract labour licence", r"contract\s+labou?r|\bCLRA\b", r"labou?r\s*licen[cs]e|contract\s*labou?r|\bCLRA\b"),
    ("import export code", r"\bimport\s*[-/&]?\s*(?:and\s+)?export\s+code\b|\bIEC\s+(?:code|registration|certificate)\b(?!\s*\d)", r"import\s*export|\bIEC\s*(?:code|certificate)\b"),
    ("start-up recognition", r"\bDPIIT\b|\bstart-?\s?up\s+(?:india\s+)?(?:recognition|registration|certificate)", r"\bDPIIT\b|start-?\s?up"),
    ("NSIC registration", r"\bNSIC\b", r"\bNSIC\b"),
    ("legal entity identifier", r"\blegal\s+entity\s+identifier\b|\bLEI\s+(?:code|number|certificate)\b", r"\bLEI\b|entity\s*identifier"),
    ("empanelment", r"\bempanel(?:l?ed|l?ment)\s+(?:with|by|of|in|under)\b", r"empanel"),
    ("factory licence", r"\bfactory\s+licen[cs]e\b|\bfactories\s+act\b", r"factory\s*licen[cs]e"),
]
_NOT_DEMANDED = re.compile(r"\bif\s+(?:any|applicable|available)\b|\bwh?ere(?:ver)?\s+applicable\b|\bor\b(?!\s+(?:better|above|higher|more|equivalent))|\bexempt|\bpreferabl|\bnot\s+(?:required|mandatory|necessary)\b|\bfor\s+(?:MSME|MSE)s?\b", re.I)


def demanded_papers(ctx: Ctx, crit: dict[str, Any], parts: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A licence, registration or rating the condition itself demands beside what a check reads ('GST, PAN and a Professional Tax certificate'): looked
    for by name among the company's papers. None on file: a gap of its own, so the other parts stay proven. One on file is shown for a person to read."""
    text = condition_text(crit)
    out = []
    for name, asked, held in DEMANDED_PAPERS:
        m = re.search(asked, text, re.I)
        if not m or _PREFERENCE.search(text) and _PREFERENCE.search(text).start() <= m.start() < _PREFERENCE.search(text).end():
            continue
        a = max((x.end() for x in re.finditer(r"[.;]", text[:m.start()])), default=0)
        b = re.search(r"[.;](?=\s|$)", text[m.end():])
        if _NOT_DEMANDED.search(text[max(a, m.start() - 40):m.end() + min(40, b.start() if b else 40)]) or any(re.search(asked, str(p.get("part")), re.I) for p in parts):
            continue
        label = name[0].upper() + name[1:]
        doc = next((d for d in ctx.company_docs() if re.search(held, f"{d.get('document_type') or ''} {d.get('file_name') or ''}", re.I)), None)
        if doc:
            p = not_checked(f"{label} ({doc.get('file_name')} is on file; what it says is not read)", "tax_registration")
        else:
            p = part(label, "tax_registration", UTV, f"looked for by name among the company's papers: no {name} is on file", gaps=[f"{name} not in PMS"], fixable=[name])
        out.append(p)
    return out


def missing_proof_parts(ctx: Ctx, crit: dict[str, Any], types: list[str]) -> list[dict[str, Any]]:
    """Each proof document the row names (outside 'A or B' alternatives) must exist in PMS: a kind PMS does not hold
    at all is a part of its own (Unable to Verify), so the row cannot be a plain Meets on other papers."""
    if not set(types) - {"declaration", "other", "similar_experience", "compliance_experience"}:
        return []
    text = f"{crit.get('evidence_required') or ''}"
    if not text.strip():
        return []
    docs = " ".join(f"{d.get('document_type')} {d.get('file_name')}" for d in ctx.company_docs())
    out = []
    for item in re.split(r"[;\n]|\.\s+|\band\b|,", text):
        kinds = [(name, have) for name, need, have in PROOF_KINDS if re.search(need, item, re.I)]
        if not kinds:
            continue
        if any(re.search(have, docs, re.I) for _, have in kinds):
            continue  # one of the kinds named here ('A or B') is in PMS
        if re.search(r"\bor\b|/", item) and len(kinds) == 1:
            continue  # 'X or <another document>': the other alternative may be what the bidder holds
        names = " or ".join(n for n, _ in kinds)
        p = part(f"Proof named by the row: {names}", "other", UTV, f"the row asks for {names} as proof; no such "
                 "document is in PMS", decided_by="rule", gaps=[f"{names} not in PMS"], fixable=[f"{names}"])
        out.append(p)
    return out


# ---------------------------------------------------------------- deleted by a corrigendum

_DELETED_AFTER = re.compile(r"^\s*(?:stands?\s+)?deleted\b|\b(?:is|are|stands?|has\s+been|have\s+been|hereby)\s+(?:hereby\s+)?"
                            r"(?:deleted|withdrawn|removed|omitted)\b", re.I)
_DELETED_STATUS = re.compile(r"^\s*(?:deleted|withdrawn|removed|omitted|struck|cancell?ed)\b", re.I)


def _words(text: str) -> set[str]:
    return {w.lower() for w in re.findall(r"[A-Za-z]{3,}|\d+", text or "")}


def deleted_by_corrigendum(crit: dict[str, Any], changes: list[dict[str, Any]] | None) -> dict[str, Any] | None:
    """The row is deleted when extraction marks it so (status deleted / withdrawn), or when the rubric's own change
    list deletes its text: a change whose 'after' says the clause is deleted and whose 'before' is the row's own
    condition (nearly all of its words in the requirement). None otherwise. The deleted row is shown, never judged."""
    if _DELETED_STATUS.match(str(crit.get("status") or "")):
        return {"why": f"the row is marked '{crit.get('status')}'", "source_file": None, "page": None}
    req = _words(f"{crit.get('title') or ''} {crit.get('requirement') or ''}")
    for ch in changes or []:
        if not isinstance(ch, dict):
            continue
        after, before = str(ch.get("after") or ""), str(ch.get("before") or "")
        if len(after) > 250 or not _DELETED_AFTER.search(after):
            continue
        bw = _words(re.sub(r"^\s*\(?\d+[.)]\s*", "", before))
        if len(bw) >= 4 and len(bw & req) >= 0.8 * len(bw):
            return {"why": f"'{' '.join(before.split())[:120]}' -> '{' '.join(after.split())[:120]}'",
                    "source_file": ch.get("source_file"), "page": ch.get("page"), "clause_ref": ch.get("clause_ref")}
    return None
