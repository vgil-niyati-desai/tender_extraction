"""Stage C: eligibility harvested from EVERY requirement-bearing clause (C3), and file roles (C2).

Works, road and goods tenders spread eligibility over the instructions to bidders, the data sheet, the NIT and the
annexures, not only a pre-qualification table. So:
1. segment the base document(s) into clauses (numbering + headings) in code;
2. keep clauses that read like a requirement (obligation word + a bidder / contractor / firm ...) in code;
3. a focused Gemma question per batch: does this clause impose a requirement on bidders, and at which stage
   (bid / submission / price_bid / later_stage / post_award / none);
4. structured pq rows extracted batch by batch from the VERBATIM clause text handed to the model (it structures the
   given text; it cannot skip text it was given). Post-award clauses are counted, not extracted.
5. merged with the PQ-table rows, de-duplicated by clause number and meaning.
"""
from __future__ import annotations

import concurrent.futures as cf
import difflib
import os
import re
import threading
from collections import Counter
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from ..settings import RUBRIC_MODEL, RUBRIC_STRONG_MODEL, Settings
from .bds_join import enrich_clauses, extract_bds_entries
from .gateway import Gateway, GatewayError, parse_json_lenient
from .unanswered import LIMIT, note_gap
from .page_filter import (is_employer_procedure_clause, is_template_clause,
                          non_rule_page_keys)
from .prompt import SYSTEM

_LABEL = re.compile(r"^[ \t]*((?:(?:ITB|GCC|SCC|BDS|NIT|ITT|ITC|Clause|Section)[ \t.-]*)?\d{1,2}(?:\.\d{1,2}){0,3})[.:]?(?=[ \t]|$)(.*)$",
                    re.I)
_OBLIGATION = re.compile(r"(?i)\b(shall|must|should|required?|requirement|eligib\w*|qualif\w*|minimum|not\s+less\s+than|"
                         r"at\s*least|not\s+more\s+than|track\s+record|proven|pending|turnover|experience|certificat\w*|registration|registered|licen[cs]e|bid\s+security|"
                         r"earnest|emd|net\s*-?\s*worth|solvency|bid\s+capacity|personnel|equipment|machinery|"
                         r"joint\s+venture|consortium|blacklist\w*|debar\w*|affidavit|undertaking|authori[sz]ation|"
                         r"iso\s*\d|bis\b|cdsco|gst|pan\b|land\s+border|class\s+[a-z0-9]{1,3}\b|validity|not\s+eligible|"
                         r"declar(?:e|es|ation)|undertakes?|certif(?:y|ies)|confirms?|compl(?:y|ies|iant|iance)|ineligib\w*|"
                         r"has\s+to|have\s+to|disqualif\w*|reject(?:ed|ion))\b")
_PARTY = re.compile(r"(?i)\b(bidders?|tenderers?|contractors?|firms?|applicants?|agenc(?:y|ies)|suppliers?|manufacturers?|"
                    r"consultants?|vendors?|compan(?:y|ies)|jv|consortium|partners?|offerors?|participants?|"
                    r"bids?|offers?|proposals?|tenders?|applications?|he|she|they|it\s+shall)\b")
STAGES = ("bid", "submission", "price_bid", "later_stage", "post_award", "none")
EXTRACT_STAGES = ("bid", "submission", "price_bid", "later_stage")
MAX_CLAUSE_CHARS = 3500
FULL_CLAUSE_CHARS = 12000  # the clause text a harvested row carries (all pieces of a long clause)
CLASSIFY_BATCH = 28
EXTRACT_BATCH_CHARS = 6500
MAX_HARVEST_CALLS = 96


@dataclass
class Clause:
    id: str
    file: str
    pages: list[int]
    text: str
    heading: str = ""
    stage: str = ""
    group_id: int = 0
    alone: bool = False  # a sentence that is a condition of its own: read as its own clause, never joined to its neighbours
    announced: str = ""  # 'bids may be rejected under the following circumstances:' at the end of the clause this one is a part of


@dataclass
class Harvest:
    rows: list[dict] = field(default_factory=list)
    clauses: int = 0
    candidates: int = 0
    by_stage: dict[str, int] = field(default_factory=dict)
    calls: int = 0
    skipped_for_budget: int = 0
    asked_again: int = 0
    unanswered: int = 0  # clauses no classification answer covered
    certificates: int = 0  # signed forms taken whole by code
    from_text: int = 0  # bid clauses the extraction gave no row for, kept with their own text
    second_look: int = 0  # clauses called bid only on the second look


# R-C2b: sub-items of a clause at the start of a line - (a) / a) / (i) / (A) / A. - become clauses of their own
_SUB = re.compile(r"^\s*(?:\*\s*)?(?:\(([a-zA-Z]{1,4})\)|([a-z]{1,4})\)|([A-H])\.)(?:\s+(\S.{2,})|\s*$)")
# a part heading ('Annexure - I', 'Appendix IA', 'Schedule B', 'Section VII') starts a new clause id
# (the label is printed in capitals or digits: 'partners shall ...', 'annexures thereof', 'Schedule of ...' are running text)
_PART = re.compile(r"^\s*((?i:annexure|annex|appendix|schedule|section|chapter|part|form|format)(?:\s*[-\u2013:.]\s*|\s+|(?=\d))"
                   r"(?:(?:[IVXL]{1,5}|\d{1,2})[A-Z]?|[A-Z])(?:\s*[-\u2013]\s*\d{1,2})?)(?![A-Za-z0-9])[\s:.)\u2013-]*(.{0,70})$")
_ALTERNATIVES = re.compile(r"(?i)\beither\b|\bany\s+one\b|\bone\s+of\s+the\s+(?:following|below)|\balternatives?\b")
_OR_END = re.compile(r"(?i)\bor\s*[;,.:]?\s*$")
_ROMAN = re.compile(r"(?i)^(?:i{1,3}|iv|vi{0,3}|ix|x{1,2}i{0,3})$")


def _sub_label(m: re.Match, last_letter: str) -> tuple[str, bool] | None:
    """(label, is_roman) of a sub-item line, or None. 'i' after 'h' is a letter; otherwise i / ii / iv ... are roman."""
    lab = m.group(1) or m.group(2) or m.group(3)
    if lab is None:
        return None
    if len(lab) > 1 and not _ROMAN.match(lab):
        return None  # '(ab)' / 'etc)' are not labels
    roman = bool(_ROMAN.match(lab)) and not (lab.lower() in ("i", "v", "x") and last_letter.lower() == chr(ord(lab.lower()) - 1))
    return lab, roman


def _first_ends_with_or(lines: list[str], at: int) -> bool:
    """'... must have completed:' a) three works ...; OR b) two works ...: the items are the choices of one condition."""
    item = lines[at]
    for ln in lines[at + 1:at + 9]:
        if _SUB.match(ln) or _LABEL.match(ln):
            return bool(_OR_END.search(item))
        item = f"{item} {ln.strip()}"
    return False


def _pieces(text: str, size: int) -> list[str]:
    """A long text in pieces of at most ``size`` characters, cut after a sentence or at a line end, never inside a word."""
    out = []
    while len(text) > size:
        window = text[:size]
        cut = max((m.end() for m in re.finditer(r"[.;]\s*\n", window)), default=0)
        if cut < size // 2:
            cut = max(window.rfind("\n"), window.rfind(" ")) + 1
        cut = cut if cut > size // 4 else size
        out.append(text[:cut])
        text = text[cut:]
    return out + [text]


_LIST_LEAD = re.compile(r"(?i)\b(?:must|shall|should|required|requirements?|mandatory|has\s+to|have\s+to|need)\b[^\n]*(?:\n[^\n]*){0,3}:\s*[-\u2013]?\s*$")
_DEMAND_WORD = re.compile(r"(?i)\b(?:must|shall|should|will|has\s+to|have\s+to)\b")
_QUANTITY = re.compile(r"(?i)^\s*\d+\s+(?:years?|yrs?|months?|days?|weeks?|hours?|lakhs?|lacs?|crores?|cr|nos?|marks?|points?|per\s?cent|percent)(?![a-z])")


def _own_text(c: Clause) -> str:
    """The clause up to its first sub-item: the sentence that introduces the list."""
    return re.split(rf"\n\s*{re.escape(c.id)}\.\d", c.text, maxsplit=1)[0].strip()


PORTAL_FIELD = "NDA/Pre Qualification"
_PORTAL_FIELD = re.compile(r"(?i)\s*NDA\s*/\s*Pre[-\s]?Qualification\s*:?\s*")


def portal_condition(lines: list[str], at: int) -> str | None:
    """The value of the e-procurement portal's own field for the pre-qualification condition, when the buyer filled it in with a
    condition ('Please refer Tender documents', 'NA' are not one)."""
    if not _PORTAL_FIELD.fullmatch(lines[at]):
        return None
    value = next((ln.strip() for ln in lines[at + 1:at + 3] if ln.strip()), "")
    if len(value) < 25 or re.match(r"(?i)independent\s+external\s+monitor", value) or \
            re.search(r"(?i)\b(?:refer|as\s+per|as\s+mentioned|see)\b[^.]{0,60}\b(?:tender|nit|rfp|bid|documents?|attached)\b", value):
        return None
    return value


def segment(pages: list[dict]) -> list[Clause]:
    """Numbered clauses of the base document(s), across pages, and their (a) / (i) / A. sub-items; a clause too long
    for one question is split."""
    out: list[Clause] = []
    heads: dict[str, str] = {}
    cur: Clause | None = None
    base_id, lead, letter, sect = "", "", "", ""  # enclosing numbered clause, its lead-in, current (a) and (A) items
    pre_n = 0
    inner = 0  # last number of a list inside the current clause
    for p in pages:
        if cur and cur.file != p["file"]:
            out.append(cur)
            cur = None
            base_id, lead, letter, sect = "", "", "", ""
        lines = (p.get("text") or "").splitlines()
        for at, line in enumerate(lines):
            value = portal_condition(lines, at)
            if value:  # a field between the fee and the contract type: a clause of its own
                if cur:
                    out.append(cur)
                out.append(Clause(PORTAL_FIELD, p["file"], [p["page"]], f"{line.strip()}\n{value}"))
                cur = None
                base_id, lead, letter, sect = "", "", "", ""
                continue
            sm = _SUB.match(line)
            sub = _sub_label(sm, letter) if sm and cur is not None and not _LABEL.match(line) else None
            if sub is not None and sub[1]:
                sub = None  # (i) / (ii) items are the parts of their clause's requirement: kept inside it
            if sub is not None and not (sub[0].isupper() and len(sub[0]) == 1) and \
                    ((not letter and (_ALTERNATIVES.search(cur.text[-300:]) or cur.text.rstrip().endswith(":") and _first_ends_with_or(lines, at))) or _OR_END.search(cur.text)):
                sub = None  # 'either of the below: a) ... or b) ...' - alternatives of ONE requirement
            if sub is not None:
                lab, roman = sub
                if not base_id:
                    base_id = re.sub(r"\s*\(cont\. \d+\)$", "", cur.id) if not cur.id.startswith(cur.file) else ""
                if lab.isupper() and len(lab) == 1:  # A. / (A): a section of its own; its (a) items sit under it
                    sect, letter = lab, ""
                    sid = f"{base_id}({lab})"
                else:
                    letter = lab
                    sid = f"{base_id}({sect})({lab})" if sect else f"{base_id}({lab})"
                out.append(cur)
                cur = Clause(sid if base_id else f"({lab})", p["file"], [p["page"]], line.strip(),
                             (lead or cur.heading)[:160])
                continue
            pm = _PART.match(line)
            if pm and len(line.strip()) <= 90:
                if cur:
                    out.append(cur)
                pid = re.sub(r"\s+", " ", re.sub(r"\s*[-–:.]\s*", "-", pm.group(1).strip()))
                cur = Clause(pid, p["file"], [p["page"]], line.strip(), pm.group(2).strip()[:90])
                base_id, lead, letter, sect = pid, line.strip(), "", ""
                continue
            m = _LABEL.match(line)
            label = m.group(1).strip() if m else ""
            is_label = bool(m) and ("." in label or re.search(r"[A-Za-z]", label) or len(m.group(2).strip()) >= 3)
            if is_label and label.isdigit() and line[m.end(1):m.end(1) + 1] == ":":
                is_label = False  # '5: ...' is no clause number, 'Clause 5:' and '5.2:' are
            if is_label and "." not in label and _QUANTITY.match(line):
                is_label = False  # '7 Year (s)', '60 days' - a value at the start of a line, not clause 7
            if is_label and label.isdigit() and cur is not None:
                n_ = int(label)
                short = 2 < len(m.group(2).strip()) <= 70 and not _DEMAND_WORD.search(m.group(2))  # '1. ISO 27001:2022'
                if inner and n_ == inner + 1 and short:
                    inner = n_
                    is_label = False
                elif n_ == 1 and short and base_id and base_id != "1" and re.search(r"(?i)\b(?:following|listed\s+below|as\s+under)\b", cur.text[-260:]) \
                        and len(cur.text) < MAX_CLAUSE_CHARS // 2:
                    inner = 1
                    is_label = False
                elif n_ == 1 and base_id and base_id != "1" and _LIST_LEAD.search(cur.text) and len(cur.text) < MAX_CLAUSE_CHARS // 2:
                    inner = 1  # '6. ... must have completed: 1. three works ... or 2. two works ...' is ONE condition
                    is_label = False
                elif inner and n_ == inner + 1 and _OR_END.search(cur.text):
                    inner = n_
                    is_label = False
                else:
                    inner = 0
            if is_label and re.match(r"\s*[a-z(,;]", m.group(2)) and not re.search(r"[A-Za-z]", label):
                is_label = False  # '2.1.11 above.' - a wrapped cross-reference, not a new clause
            if is_label and cur is not None and base_id and label.startswith(base_id + ".") and _LIST_LEAD.search(_own_text(cur)) \
                    and len(cur.text) < MAX_CLAUSE_CHARS // 2:
                is_label = False  # '5.15 The bidder must be an OEM for:' - 5.15.1, 5.15.2 ... are the parts of that condition
            if is_label and not re.fullmatch(r"\d{4}", label):  # a year is not a clause number
                if cur:
                    out.append(cur)
                core = re.sub(r"^\D+", "", label)
                parent = core.rsplit(".", 1)[0] if "." in core else ""
                rest = m.group(2).strip()
                if rest and len(rest) < 90:
                    heads[core] = rest
                cur = Clause(label, p["file"], [p["page"]], line.strip(), heads.get(parent, ""))
                base_id, lead, letter, sect = label, line.strip(), "", ""
                continue
            if cur is None:
                pre_n += 1
                cur = Clause(f"{p['file']} p.{p['page']}", p["file"], [p["page"]], "")
            if p["page"] not in cur.pages:
                cur.pages.append(p["page"])
            cur.text += "\n" + line
    if cur:
        out.append(cur)
    # M4: running-text fallback for short NITs/notices with no numbered clauses (e.g. 4-page prose NITs)
    if pages and len(pages) <= 10 and len(out) <= max(2, len(pages) // 2):
        para_out: list[Clause] = []
        for p in pages:
            paras = [pr.strip() for pr in re.split(r"\n\s*\n+", p.get("text") or "") if len(pr.strip()) >= 35]
            if len(paras) > 1:
                for idx, pr in enumerate(paras, 1):
                    para_out.append(Clause(f"{p['file']} p.{p['page']}.{idx}", p["file"], [p["page"]], pr))
        if len(para_out) > len(out):
            out = para_out
    split: list[Clause] = []
    for gid, c in enumerate(out):
        t = c.text.strip()
        if not t:
            continue
        for i, part in enumerate(_pieces(t, MAX_CLAUSE_CHARS)):
            split.append(Clause(c.id if i == 0 else f"{c.id} (cont. {i + 1})", c.file, c.pages, part,
                                c.heading, group_id=gid, announced=_announced_above(out, gid)))
    return split


_ANNOUNCEMENT = re.compile(r"([^.:;\u2022]{15,300}?(?:circumstances|grounds|reasons|cases|conditions|events?|eventualities|instances|situations|following)[^:.]{0,40}:)\s*$")


def _announced_above(clauses: list[Clause], n: int) -> str:
    """The sentence at the end of the enclosing clause that says the list below it is one of grounds for refusal: '14 ... bids may be
    rejected under the following circumstances:' for 14.1 and 14.2, '(a)' and '(b)'."""
    c = clauses[n]
    for up in reversed(clauses[max(0, n - 25):n]):
        if up.file == c.file and up.id and re.match(re.escape(up.id) + r"[.(]", c.id):
            lines = [ln.strip() for ln in up.text.strip().splitlines()]
            m = _ANNOUNCEMENT.search(_lead_line(lines, len(lines) - 1))
            return m.group(1).strip() if m and re.search(rf"(?i){_REFUSED}|\bdisqualif", m.group(1)) else ""
    return ""


_CERT_OR_STATUTORY = re.compile(
    r"(?i)\b(?:iso\s*\d{4,5}|iec\s*\d{4,5}|cdsco|usfda|ce\s+(?:certif|mark)|bis\b|rohs\b|epeat\b|"
    r"rpfc\b|epf\s+reg|esic\s+reg|bank\s+solvency|electrical\s+licen[cs]e|sanitary\s+licen[cs]e|"
    r"earnest\s+money|bid\s+security|foreign\s+firms?\s+not\s+eligible)\b"
)


# 'The bidder shall:', 'Every tenderer must meet the following conditions -': the duty of every item under it
_OPENS_DUTIES = re.compile(r"(?i)(?:\bmandatory\s+for\s+(?:the|every|each|all)\s+\w+\s+to\s*:?\s*$|(?<!\bof )(?<!\bof a )(?<!\bof the )(?<!\bby the )(?<!\bto the )(?<!\bfrom the )\b(?:members?\s+of\s+(?:the\s+|a\s+)?consorti\w+|contractors?|service\s+providers?|bidders?|tenderers?|applicants?|vendors?|firms?|agenc(?:y|ies)|compan(?:y|ies)|participants?|consorti\w+|lead\s+(?:member|partner)|oems?|manufacturers?)\b(?!['\u2019])"
                           r"[^.;:]{0,80}\b(?:shall|must|should|has\s+to|have\s+to|needs?\s+to|(?:is|are)\s+(?:(?:required|expected)\s+)?to)\b(?:[^.;:]{0,120}(?:[:\-\u2013]|\bfollowing\b[^.;:]{0,60}:?))?\s*$)")
_BANS = re.compile(r"(?i)\b(?:bidders?|tenderers?|applicants?|vendors?|firms?|agenc(?:y|ies)|compan(?:y|ies)|participants?|contractors?)\b(?!['\u2019])[^.;:]{0,60}\b(?:may\s+not|cannot|(?:is|are)\s+(?:not\s+(?:allowed|permitted)|prohibited|barred|forbidden))\b"
                   r"(?:[^.;:]{0,80}(?:[:\-\u2013]|\bfollowing\b[^.;:]{0,60}))?\s*$|\bnot\s+(?:allowed|permitted)\s+for\s+(?:the|an?|any)\s+(?:bidder|tenderer|applicant|vendor|firm|agency|company)\b[^.;:]{0,60}:?\s*$|"
                   r"(?:\bcircumstances?|\bcase)\s+(?:shall|must|may|can)\s+(?:the|an?|any)\s+(?:bidder|tenderer|applicant|vendor|firm|agency|company)\b[^.;:]{0,40}:?\s*$")
_ELIGIBLE_WHO = re.compile(r"(?i)\bonly\s+(?:(?:such|those)\s+)?(?:bidders?|tenderers?|applicants?|vendors?|firms?|agencies|companies|participants?)\b[^.;:]{0,60}\b(?:eligible|qualif\w+|participate|considered)\b"
                           r"[^.;:]{0,40}\b(?:who|which|that|if)\s*:?\s*$")  # 'Only such bidders are eligible who:'
_UNDER_CONTRACT = re.compile(r"(?i)\b(?:on|upon|after)\s+(?:being\s+)?(?:selected|selection|appointed|appointment)\b|\bappointed\s+for\b|\b(?:during|throughout|under|in)\s+(?:the\s+)?(?:\w+\s+){0,2}(?:contract|warranty|amc|maintenance|operations?|implementation|execution)\b")
_ITEM_TEXT = re.compile(r"^\s*(?:\(?(?!(?:Rs|No|Sr|Mr|Ms|Dr|INR)\b)\w{1,4}[.)]|\d{1,2}(?:\.\d{1,2})+\.?|[-*\u2013\u2022\u25aa\u25cf\u25a0\u27a2\u2713\uf000-\uf0ff])\s*(?=\S)")


def under_duty(lead: str, item: str) -> bool:
    """'(c) have an office in the State of Goa' under 'The bidder shall:' - a condition without a word of obligation of its own. Not what
    the winner has to do later."""
    said, over = _ITEM_TEXT.sub("", _one_line(item)), _one_line(lead)
    if said in over or over[-60:] in _one_line(item):
        return False  # the introduction itself, or its heading: '9.2 Servers' + 'The bidder shall establish ...:'
    return len(said) >= 12 and not _PAGE_NO.fullmatch(said.strip()) and bool(re.search(r"[A-Za-z]{3}", said)) and bool(_OPENS_DUTIES.search(_one_line(lead)) or _ELIGIBLE_WHO.search(_one_line(lead)) or _BANS.search(_one_line(lead))) \
        and not _ONCE_CHOSEN.search(lead) and not _UNDER_CONTRACT.search(lead)


def only_by_its_lead(c: Clause) -> bool:
    """The clause has no word of obligation of its own: it is a condition only because of its introduction."""
    return under_duty(c.heading, c.text) and not _OBLIGATION.search(c.text) and not _DECLARED_FACT.search(c.text)


def candidates(clauses: list[Clause]) -> list[Clause]:
    """Clauses that read like a requirement (code pre-filter): an obligation word is enough. The subject need not be the
    bidder - 'the solution must be capable of ...' inside an eligibility list is a condition too; the model decides."""
    found = [c for c in clauses if len(c.text) >= 12 and refused_under(c.announced or c.heading, c.text) or (under_duty(c.heading, c.text) or _BANS.search(lead_in(c.text))) and not is_template_clause(c.text)
             or len(c.text) >= 25 and (_OBLIGATION.search(c.text) or _DECLARED_FACT.search(c.text) or linked_to_consultant(c.text) or clean_record(c.text) or refused_under(c.announced or c.heading, c.text))
            and (not is_template_clause(c.text) or _DECLARED_FACT.search(c.text)) and not is_employer_procedure_clause(c.text)]
    known = {id(c) for c in found}
    more = [c for k, c in enumerate(clauses) if id(c) not in known and 25 <= len(c.text) <= 600 and re.search(r"(?i)\d\s*(?:%|years?|months?|lakhs?|crores?|nos?\b)|\b(?:no|not|never|none)\b", c.text[len(c.id):])
            and not is_template_clause(c.text) and not is_employer_procedure_clause(c.text)
            and any(0 <= n < len(clauses) and id(clauses[n]) in known and _same_list(c, clauses[n]) for n in (k - 1, k + 1))]
    return [c for c in clauses if id(c) in known or any(c is m for m in more)]


def _same_list(a: Clause, b: Clause) -> bool:
    """4.2 and 4.3, (c) and (d), 5 and 6: neighbours of one list. What stands between conditions is shown to the model, whatever
    its words: 'Proven record of supplying 20,000 meters', 'No case is pending against the directors'."""
    x, y = (re.match(r"^(.*?)(\d{1,2}|[a-z])\)?$", c.id) for c in (a, b))
    if not x or not y or a.file != b.file or x.group(1) != y.group(1) or x.group(2).isdigit() != y.group(2).isdigit():
        return False
    p, q = (int(m.group(2)) if m.group(2).isdigit() else ord(m.group(2)) for m in (x, y))
    return abs(p - q) == 1


UNIT_CHARS = 650  # the text of one entry of a classify question: a clause is always read whole, in units of this size
_ITEM_START = re.compile(r"(?i)^\s*(?:\(?(?:\d{1,2}|[a-z]|[ivx]{1,4})[.)]\s|\d{1,2}(?:\.\d{1,2}){0,3}\.?\s*$|\d{1,2}(?:\.\d{1,2}){1,3}\s|[-*•▪➢o]\s|"
                         r"notes?\b|condition\s+\d|s\.?\s*no)")


# 'If the OEM is participating, the bids of its authorised partners shall be rejected'
_PARTY_REJECTED = re.compile(r"(?i)\b(?:if|where|in\s+case|when)\b[^.;]{0,140}\b(?:oem|manufacturer|principal|parent|partner|dealer|associate|affiliate|subsidiary|sister)\w*\b[^.;]{0,160}"
                             r"\b(?:shall|will|would)\s+(?:also\s+)?(?:not\s+be\s+(?:considered|accepted|allowed|eligible)|be\s+(?:rejected|disqualified|ineligible))"
                             r"|\beither\b[^.;]{0,80}\b(?:oem|manufacturer|principal)\b[^.;]{0,80}\bor\b[^.;]{0,100}\bcan\s+(?:bid|participate|quote)\b")
# a sentence that is a condition of its own wherever it stands (scope text, the note under a table): a paper the bidder has
# to give, or what does not count towards a qualification
_KEY_SENTENCE = re.compile(
    r"(?i)\b(?:bidders?|tenderers?|vendors?|contractors?|suppliers?|agency|firm|applicants?|implementer|integrator|\(?si\)?)\b[^.;]{0,60}?"
    r"\b(?:shall|must|should|will|has\s+to|have\s+to|needs?\s+to|is\s+required\s+to)\b[^.;]{0,40}?\b(?:provide|submit|furnish|give|enclose)\b"
    r"[^.;]{0,40}?\b(?:undertaking|declaration|certificate|affidavit|self-?\s?certif\w+|authori[sz]ation)\b"
    r"|\b(?:consorti\w+|joint\s+ventures?|jv)\b[^.;]{0,120}?\b(?:not\s+(?:be\s+)?)?(?:allowed|permitted|permissible|accepted|entertained|eligible)\b"
    r"|\b(?:credentials?|experience|turnover|projects?|works?|manpower|net\s*-?\s*worth)\b[^.;]{0,160}?\b(?:shall|will|would)\s+not\s+be\s+"
    r"(?:considered|counted|accepted|eligible|taken\s+into)")
_SENTENCE = re.compile(r"(?<=[.;:])(?<!\bGovt\.)(?<!\bDept\.)(?<!\bPvt\.)(?<!\bRs\.)(?<!\bNo\.)(?<!\bM/s\.)\s+(?=[A-Z(•▪*-])|\n\s*\n")


# wording that usually decides who may bid; a clause with it that was not called bid is looked at a second time
_BID_CUE = re.compile(
    r"(?i)\beligib(?:le|ility)\s+(?:to|for|criteri)|\bnot\s+(?:be\s+)?eligible\b|\bineligib|\bpre-?\s?qualif|\bonly\s+(?:those\s+)?(?:bidders|firms|companies|"
    r"tenderers)|\b(?:bidders?|tenderers?|firm|company|agency|vendor|applicant)\s+(?:must|should|shall)\s+(?:have|be|possess|hold|own|not\s+(?:have|be))\b|"
    r"\b(?:black-?\s?list|debar|insolven|bankrupt|liquidation)|\bconflict\s+of\s+interest|\bland\s+border|\bconsorti|\bjoint\s+venture|"
    r"\bminimum\s+(?:average\s+)?(?:annual\s+)?(?:turnover|experience|net\s*-?\s*worth)|\b(?:undertaking|self-?\s?declaration|affidavit)\b")


# a fact about itself the bidder declares in its letter, and conduct for which the tender rejects a bid
_DECLARED_FACT = re.compile(
    r"(?is)(?:\b(?:i\s*/\s*we|we|i)\b|\bthe\s+(?:bidder|firm|company|agency)\b)[^.;]{0,120}?\b(?:certify|declare|confirm|undertake|have\s+not|has\s+not|have\s+neither|has\s+neither|do\s+not|are\s+not|is\s+not)\b"
    r"[^.;]{0,260}?\b(?:black-?\s?list|debar|convict|charge-?\s?sheet|investigation|failed\s+to\s+perform|terminat\w+\s+(?:by|for)|expelled|"
    r"insolven|bankrupt|liquidation|litigation|legal\s+(?:action|proceedings|cases?)|criminal|conflict\s+of\s+interest|corrupt|fraudulent)"
    # the same fact put the other way round: 'No legal or regulatory action is pending against us'
    r"|\bno\b[^.;]{0,80}\b(?:actions?|proceedings?|cases?|litigations?|investigations?|enquir(?:y|ies)|inquir(?:y|ies)|suits?|prosecutions?)\b[^.;]{0,60}"
    r"\b(?:pending|initiated|instituted|under\s*way|contemplated|filed)\b[^.;]{0,40}\bagainst\s+(?:us|me|our|my|(?:(?:the|its|our|any\s+of\s+(?:the|its|our))\s+)?(?:bidder|firm|company|agency|tenderer|applicant|proprietors?|partners?|directors?|promoters?))\b"
    # and what it has paid: 'we have paid all taxes and filed our returns'
    r"|(?:\b(?:i\s*/\s*we|we|i)\b|\b(?:the|our)\s+(?:bidder|firm|company|agency)\b)[^.;]{0,160}?\b(?:have|has|having)\s+(?:\w+\s+){0,2}?(?:paid|deposited|cleared|discharged|filed)\b[^.;]{0,80}?\b(?:tax(?:es)?|statutory\s+dues|returns?|gst|epf|provident\s+fund)\b")
_CONDUCT = (r"(?:corrupt\w*|fraud\w*|collusi\w+|coerci\w+|brib\w+|bid-?\s?rigging|cartel\w*|(?:prohibited|undesirable|restrictive|obstructive|unethical|unfair|illegal)\s+(?:trade\s+)?(?:practices?|means|conduct|activit\w+))")
_DISQUALIFIES = re.compile(
    r"(?is)\b(?:canvass\w*|influenc\w+|corrupt|fraudulent|collusi\w+|coerci\w+|bribe\w*|misrepresent\w*)\b.{0,260}?\b(?:disqualif\w*|reject\w*|not\s+be\s+considered|debar\w*)\b"
    r"|\b(?:disqualif\w*|reject\w*)\b.{0,160}?\b(?:canvass\w*|influenc\w+|corrupt|fraudulent|collusi\w+|coerci\w+|bribe\w*|misrepresent\w*)\b"
    # the parties and agents a legal text lists between the two may take several lines: anywhere in the same sentence
    rf"|\b(?:bids?|proposals?|applications?|tenders?|offers?)\b[^.;]{{0,120}}\breject\w*[^.;]{{0,800}}?\b{_CONDUCT}"
    rf"|\breject\w*\s+(?:a|an|any|the)\s+(?:bids?|proposals?|applications?|tenders?|offers?)\b[^.;]{{0,800}}?\b{_CONDUCT}"
    rf"|\b(?:bidders?|tenderers?|applicants?|bids?|proposals?)\b[^.;]{{0,120}}\bdisqualif\w*[^.;]{{0,800}}?\b{_CONDUCT}"
    # forbidden outright, without naming what follows from it
    rf"|\b(?:bidders?|tenderers?|applicants?|participants?)\b[^.;]{{0,300}}?\b(?:shall|must|should|will)\s+(?:not|refrain\s+from|abstain\s+from|never)\b[^.;]{{0,120}}?\b(?:engag|indulg|resort|involv|commit|practi[sc]|adopt)\w*\b[^.;]{{0,160}}?\b{_CONDUCT}")


_CONDUCT_RX = re.compile(rf"(?i)\b{_CONDUCT}")


def conduct_rule(text: str) -> bool:
    """Bids are rejected for corrupt or prohibited practices: a condition of bidding wherever it is printed."""
    return bool(_DISQUALIFIES.search(text) and _CONDUCT_RX.search(text))


_LINK = r"(?:link\w*|associat\w*|affiliat\w*|connect\w*|relat\w*|engag\w*|hired|involv\w*)"
_CONSULTANT = r"\bconsultants?\b[^.;]{0,160}?\b(?:prepar\w*|design\w*|draft\w*|specification\w*)\b"
_NO_CONSULTANT = re.compile(rf"(?i)\b(?:not|no|nor|neither|never|without)\b[^.;]{{0,120}}?\b{_LINK}\b[^.;]{{0,160}}?{_CONSULTANT}")


def linked_to_consultant(text: str) -> bool:
    """'The bidder must have no link with the consultant who prepared the tender': who may bid, like a conflict of interest."""
    return bool(_NO_CONSULTANT.search(text))


# what the bidder must be able to say about its record with earlier clients. Told in the perfect tense or as a record, so that
# 'the contractor shall not abandon the work' (a term of the contract) is none
_WHO_BIDS = r"(?:\b(?:bidders?|tenderers?|applicants?|vendors?|firm|company|agency|organi[sz]ation)\b|\b(?:i\s*/\s*we|we|our|i)\b)"
_NEVER = r"\b(?:not|never|nor|neither|none|no|without)\b"
_BAD_RECORD = (r"(?:(?:poor|unsatisfactory|inadequate)\s+(?:past\s+)?(?:performance|record|quality)|non-?\s?performance|abandon\w*|rescind\w*|(?:left|leaving|leave)\s+(?:\w+\s+){0,4}?incomplete|"
               r"terminat\w*|foreclos\w*|penali[sz]ed|fail\w*\s+to\s+(?:complete|perform|execute))")
_WITHDREW = (r"(?:withdr(?:awn|ew)|back(?:ed)?\s+out|resiled|refused|declined|failed\s+to\s+(?:accept|sign|honou?r|enter)|walked\s+away)\b[^.;]{0,140}?"
             r"\b(?:bids?|offers?|tenders?|proposals?|work\s+orders?|contracts?|agreements?|awards?|l\s?-?\s?1|lowest)")
_PERFECT = r"\b(?:have|has|had|having|been|was|were|record|history)\b"
_TRACK_RECORD = re.compile(
    rf"(?i)(?=[^.;]*{_PERFECT}){_WHO_BIDS}[^.;]{{0,160}}?{_NEVER}[^.;]{{0,200}}?\b(?:{_BAD_RECORD}|{_WITHDREW})\b"
    rf"|{_WHO_BIDS}[^.;]{{0,160}}?\b(?:record|history)\b[^.;]{{0,60}}?{_NEVER}[^.;]{{0,120}}?\b{_BAD_RECORD}\b"
    rf"|{_NEVER}\s+(?:of\s+)?(?:(?:our|the|any|its|earlier|previous|past)\s+){{0,2}}(?:contracts?|projects?|works?|orders?)\b[^.;]{{0,120}}?{_PERFECT}[^.;]{{0,60}}?\b{_BAD_RECORD}\b")


# the same facts told as a ground for refusal, without a negation: 'subject to be disqualified if they have a record of poor
# performance such as abandoning the works, not properly completing the contract, inordinate delays ...'
_POOR = (r"(?:(?:poor|unsatisfactory|bad)\s+(?:past\s+)?(?:performance|(?:track\s+)?record|services?)|(?:performance|services?|work)\s+(?:\w+\s+){0,6}?(?:poor|unsatisfactory|not\s+(?:\w+\s+)?satisfactory)|"
         r"non-?\s?performance|abandon\w*|rescind\w*|(?:left|leaving|works?|projects?|contracts?)\s+(?:\w+\s+){0,4}?incomplete|not\s+(?:properly\s+|satisfactorily\s+)?complet\w+|inordinate\s+delays?|litigation\s+history|financial\s+failures?|"
         r"(?:contracts?|works?|orders?|agreements?|services)\s+(?:\w+\s+){0,3}?terminated|terminated\s+(?:for|by|due))")
_SAME_SENTENCE = r"(?:(?!\.\s+[A-Z]).)"
_REFUSED = (r"(?:disqualif\w*|ineligible|(?:not|nor)\s+(?:be\s+)?(?:eligible|considered|entertained|qualif\w+|allowed|permitted)|(?:bids?|tenders?|proposals?|offers?|applications?)\b[^.;]{0,60}\breject\w*|"
            r"(?:reject|refus|exclud)\w*\s+(?:the\s+|any\s+|such\s+|an?\s+)?(?:bids?|tenders?|proposals?|offers?|applications?|bidders?|tenderers?|applicants?|firms?|agenc(?:y|ies)|vendors?|compan(?:y|ies)))")
_OF_THE_PAST = r"\b(?:have|has|had|having|been|was|were|whose|record|past|earlier|previous|last|history)\b"
_REFUSED_FOR_RECORD = re.compile(rf"(?is)(?:{_REFUSED}{_SAME_SENTENCE}{{0,700}}?\b{_POOR}|\b{_POOR}{_SAME_SENTENCE}{{0,400}}?\b{_REFUSED})")
_NONE_ABANDONED = re.compile(r"(?i)\b(?:no|none\s+of\s+(?:the|its|our))\s+(?:\w+\s+){0,2}?(?:works?|contracts?|projects?|orders?)\b[^.;]{0,80}?\b(?:abandon\w*|terminated|rescinded|incomplete)\b[^.;]{0,120}?\b(?:last|past|previous|preceding|so\s+far|till\s+date|ever)\b")
_IN_THE_CONTRACT = re.compile(r"(?i)\b(?:successful|selected)\s+(?:bidder|tenderer|agency|vendor|contractor)\b|\bduring\s+the\s+(?:contract|currency|execution)|\bunder\s+(?:this|the)\s+(?:contract|agreement)\b|\bfuture\s+(?:tenders?|bids?|contracts?)|\bliquidated\s+damages\b")


def refused_for_record(text: str) -> bool:
    """A bidder with a record of poor performance, abandoned or terminated work is refused: a condition about its past."""
    t = re.sub(r"\s+", " ", text)
    if re.search(r"(?i)\byes\s*/\s*no\b", t) or not re.search(r"(?i)\b(?:bidders?|tenderers?|applicants?|firms?|agenc(?:y|ies)|compan(?:y|ies)|vendors?|they|bids?|proposals?)\b|\btrack\s+record\b", t):
        return False
    if _NONE_ABANDONED.search(t):
        return True
    m = _REFUSED_FOR_RECORD.search(t)
    return bool(m) and bool(re.search(rf"(?i){_OF_THE_PAST}", t[max(0, m.start() - 160):m.end() + 80])) and not _IN_THE_CONTRACT.search(m.group(0))


_PAST = re.compile(r"(?i)\b(?:black-?\s?list|debar|convict|insolven|bankrupt|liquidation|litigation|litigious)")


_FALSE_WORD = re.compile(r"(?i)\b(?:misrepresent\w*|conceal\w*|suppress\w*|forged|forgery|fabricated|(?:false|misleading|incorrect|fake)\s+(?:or\s+\w+\s+)?(?:information|statements?|representations?|declarations?|documents?|certificates?|particulars))\b")
_DEFAULTED = re.compile(r"(?i)\b(?:prior|past|previous|earlier)\s+defaults?\b|\bdefaulted\b|\bforfeit\w*\s+(?:of\s+)?(?:\w+\s+){0,2}(?:performance|security|deposit|emd|guarantee)\b|\bliquidated\s+damages\s+(?:\w+\s+){0,2}imposed\b")


def refused_under(lead: str, item: str) -> bool:
    """An item of a list read with the sentence that announces it: '(c) Fraudulent practice' under 'Bids will be rejected on the
    following grounds:', '(b) record of poor performance' under '... disqualified if they have:'."""
    if not lead:
        return False
    if refused_for_record(f"{lead} {item}"):
        return True
    return lead.rstrip().endswith(":") and bool(re.search(rf"(?i){_REFUSED}|\bdisqualif", lead)) and not _IN_THE_CONTRACT.search(lead) \
        and bool(re.search(rf"(?i)\b(?:{_POOR}|{_CONDUCT})|\bcanvass|\binfluenc|\blobby", item) or _PAST.search(item) or _FALSE_WORD.search(item) or _DEFAULTED.search(item))


def clean_record(text: str) -> bool:
    """'The bidder must not have shown poor performance, abandoned a work or had a contract terminated', 'has never withdrawn a bid
    after being L1': facts about the bidder's past, declared with the bid."""
    if refused_for_record(text):
        return True
    return any(_TRACK_RECORD.search(x) and not re.search(r"(?i)\?|\byes\s*/\s*no\b", x) for x in _SENTENCE.split(re.sub(r"\s+", " ", text)))


def bid_by_wording(text: str) -> bool:
    return bool(_DECLARED_FACT.search(text) or _DISQUALIFIES.search(text) or _PARTY_REJECTED.search(text) or linked_to_consultant(text) or clean_record(text))


def needs_second_look(c: Clause) -> bool:
    if bid_by_wording(c.text):
        return False  # decided by its wording
    return c.stage not in ("bid", "price_bid") and bool(_BID_CUE.search(c.text) or _KEY_SENTENCE.search(c.text)) and bool(_STRONG.search(c.text))


def units(c: Clause) -> list[Clause]:
    """A long clause (a table, a portal page, a form) cut into readable pieces at item / sentence boundaries, so that each
    piece is classified by its own words. A short clause is one unit (itself)."""
    if len(re.sub(r"\s+", " ", c.text)) <= UNIT_CHARS + 100:
        return [c]
    pieces: list[list[str]] = [[]]
    size = 0
    for line in c.text.splitlines():
        for i in range(0, max(1, len(line)), UNIT_CHARS):  # a paragraph printed as one long line
            part = line[i:i + UNIT_CHARS]
            prev = pieces[-1][-1].rstrip() if pieces[-1] else ""
            boundary = bool(_ITEM_START.match(part)) or prev.endswith((".", ";", "?"))
            if pieces[-1] and (size + len(part) > UNIT_CHARS + 100 or (size >= UNIT_CHARS // 2 and boundary)):
                pieces.append([])
                size = 0
            pieces[-1].append(part)
            size += len(part) + 1
    lead = re.sub(r"\s+", " ", c.text.strip())[:110]
    texts: list[str] = []
    key: set[int] = set()
    for lines in pieces:
        rest: list[str] = []
        for sent in _SENTENCE.split("\n".join(lines).strip()):
            if len(sent) >= 25 and (_KEY_SENTENCE.search(sent) or _PARTY_REJECTED.search(sent)):
                texts += [" ".join(rest), sent]
                key.add(len(texts) - 1)
                rest = []
            else:
                rest.append(sent)
        texts.append(" ".join(rest))
    out = []
    for k, text in enumerate(texts):
        text = text.strip()
        if text:
            out.append(Clause(c.id, c.file, c.pages, text, c.heading if k == 0 else f"{c.heading + ' / ' if c.heading else ''}{lead}",
                              group_id=c.group_id, alone=k in key, announced=c.announced))
    return out


def join_units(chosen: list[Clause]) -> list[Clause]:
    """Neighbouring units of one clause with the same stage are read together again."""
    out: list[Clause] = []
    for c in chosen:
        last = out[-1] if out else None
        if last is not None and not c.alone and not last.alone and (last.file, last.group_id, last.stage) == (c.file, c.group_id, c.stage) \
                and len(last.text) + len(c.text) <= MAX_CLAUSE_CHARS:
            last.text += "\n" + c.text
        else:
            out.append(Clause(c.id, c.file, c.pages, c.text, c.heading, c.stage, c.group_id, c.alone, c.announced))
    return out


CLASSIFY_SYSTEM = "You classify clauses of a public tender document. Return strict JSON only."
CLASSIFY_RULES = (
    "For each clause decide whether it imposes a requirement on BIDDERS and when it applies:\n"
    "- bid: a pass / fail condition the bidder or its bid must meet at the bid stage, failing which the bid is "
    "rejected: who may bid, registration / class, GST / PAN / EPF / ESIC / ITR tax registrations, turnover, net worth, "
    "experience, bid capacity, a declaration about the bidder's past (no conviction, no pending investigation or litigation, no terminated "
    "contract), corrupt practice or canvassing for which the bid is rejected, "
    "certifications, personnel or equipment required, JV / consortium rules, one bid per bidder, conflict of interest, "
    "debarment / blacklisting and the declarations about them, land-border restriction, product / specification "
    "compliance, bid security / EMD (amount, form, exemptions), bid validity, and the documents that prove such a "
    "condition (audited accounts for turnover, registration certificates)\n"
    "- submission: only how the bid is prepared and submitted: formats, covering letter, digital signature (DSC), "
    "e-procurement portal registration, signing, page numbering, sealing, language, file types, uploading, PoA undertaking, "
    "completeness of information, no conditional/alternative bids, a general acceptance of the tender's terms, blanks for the "
    "bidder's name, address and contact details\n- price_bid: a condition on the price bid\n- later_stage: evidence or a "
    "condition checked only later (on request, after shortlisting) or a criterion that only earns marks / points\n"
    "- post_award: an obligation of "
    "the selected bidder after award (agreement, performance security, execution, O&M, penalties)\n- none: procedure, "
    "information, an obligation or a right of "
    "the employer / purchaser (to verify, to contact or visit the bidder's clients, to reject), an optional benefit such as a purchase "
    "preference, or the scope of work: the services, deliverables, functions or features the selected "
    "bidder will provide (unless the bidder must already meet it to qualify).\n"
    "A filled-in form, certificate, declaration or undertaking that the bidder signs and encloses WITH the bid is judged by what "
    "it certifies: a fact or commitment about the bidder, its product, data centre, staff, projects, compliance, "
    "responsibility, intellectual property, service levels or support is bid, even when the promise covers the contract period; "
    "a tender clause telling the selected contractor what to do is post_award. The same holds when the scope text says the "
    "bidder has to provide an undertaking or certificate. A condition may be stated about the offered solution, "
    "system, data centre, goods or their maker instead of the bidder: in a list of eligibility conditions it is bid.\n"
    "How the bid is prepared, signed, paged, formatted, sealed or uploaded is submission, never bid.\n"
    "Return one compact JSON object that lists the tags (C1, C2 ... - never the clause's own number) under their stage, every tag "
    'exactly once: {"bid": ["C1", ..], "submission": [..], "price_bid": [..], "later_stage": [..], "post_award": [..], "none": [..]}'
    "\n\nCLAUSES:\n"
)


def stage_answers(ans: dict, n: int, ids: list[str] | None = None) -> dict[int, str]:
    """{position: stage} from {"bid": ["C1", "C4"], ...} (under two stages the stage of the bid wins), or from the longer
    {"clauses" | "rows": [{"n", "stage"}]} form. An answer that gives the clause's own number ('5.2') instead of its tag is
    accepted when only one listed clause has that number."""
    own: dict[str, int] = {}
    for k, cid in enumerate(ids or [], 1):
        key = _sl(cid)
        own[key] = 0 if key in own else k  # 0 = not unique
    out: dict[int, str] = {}
    for st in reversed(STAGES):
        for x in ans.get(st) if isinstance(ans.get(st), list) else []:
            m = re.fullmatch(r"\s*([A-Za-z]?)(\d+)\s*", str(x))
            if m and (m.group(1) or not ids or str(x).strip() not in own) and 1 <= int(m.group(2)) <= n:
                out[int(m.group(2))] = st
            elif own.get(_sl(x)):
                out[own[_sl(x)]] = st
    for x in (ans.get("clauses") or []) + (ans.get("rows") or []):
        if isinstance(x, dict) and str(x.get("n") or "").strip().isdigit() and 1 <= int(str(x["n"]).strip()) <= n:
            st = str(x.get("stage") or "").strip().lower()
            if st in STAGES:
                out[int(str(x["n"]).strip())] = st
    return out


NAME_RULES = (
    "Each numbered text below is a clause of a tender about how to submit, sign or price a bid. Give every clause that tells bidders "
    "something to do, submit or avoid a short title of 3 to 7 words naming that rule; leave out a clause that has none (a heading, a "
    'date, information). Return compact JSON {"titles": {"<number>": "<title>"}}.\n\nCLAUSES:\n'
)
EXTRACT_RULES = (
    "Below are clauses copied from the tender (id, page, verbatim text). Turn each clause that imposes a requirement on "
    "bidders into pq_criteria rows. Go through the clauses one by one in the order given, to the last one: every "
    "clause, whatever its stage, gives at least one row unless it states no condition, instruction or rule for bidders at all. Do NOT copy the requirement: give `start` = its first 6 words and `end` = its last 6 words, "
    "exactly as printed in the clause (complete: every sentence, condition, table and list item of this requirement up to the next one, "
    "the value printed after a field name, and all alternatives joined by 'or'; the program copies the text between them). Only when the requirement is not one continuous passage (a lead-in sentence far above "
    "its item) give `requirement` = the printed words joined, instead of start / end. rfp_sl_no = the number printed in front of the "
    "requirement, else the clause id given; evidence_required = the proof asked for, at most 25 words; "
    "stage = the stage given unless the clause clearly says otherwise; one row per separately assessable "
    "requirement; a requirement and the sentence naming its proof are ONE row - never a row for the proof alone; a certificate or "
    "undertaking form gives a row with what it certifies (every listed item); a note under a table that adds a condition is a row of its "
    "own; the title of a document in a file list or index gives no row; skip a clause that imposes none. Use only these clauses - add nothing that is not in them; leave "
    "OUT every field the clause does not state (no null, no empty value), id, status when active and applies_to_* when it is all, "
    "and write compact JSON on one line.\n\n"
    "Each row: {\"rfp_sl_no\", \"title\", \"start\", \"end\", \"evidence_required\", "
    "\"stage\", \"category\", \"applies_to_bidder_type\", \"applies_to_lot\", \"applies_if\", \"status\", "
    "\"numeric_rule\" (with \"alternatives\", \"years\", \"period_years\" when stated), \"formula\", \"updation_rule\", "
    "\"counting_rules\", \"personnel\", \"equipment\", \"certifications\"} - field meanings as in this schema:\n"
)


_WORD = re.compile(r"[^\W_]+", re.UNICODE)


_SIGNATURE = re.compile(r"(?is)(?:\b(?:date|place|name|designation|signature|seal)\s*[:\-]?\s*[\u2026._]{4,}|\(\s*(?:name|signature)\s*(?:&|and|of)\b|"
                        r"\byours\s+(?:faithfully|sincerely|truly)|\bthanking\s+you\b|\bauthori[sz]ed\s+signator(?:y|ies)(?:['\u2019]s)?\s*(?:name|signature|:|/[\w\s]{2,30}:)|\bplace\s*:\s*date\s*:|"
                        r"\bfor\s+and\s+on\s+behalf\s+of\b|\bcompany\s+seal\b).*$")


_PAGE_NO = re.compile(r"(?i)\bp\s*a\s*g\s*e\s*\|\s*\d+|\bpage\s*(?:no\.?\s*)?\d+(?:\s*(?:of|/)\s*\d+)?|\b\d+\s*\|\s*p\s*a\s*g\s*e\b")


def _no_digits(line: str) -> str:
    return re.sub(r"\d+", "#", re.sub(r"\s+", " ", line).strip().lower())


def page_furniture(pages: list[dict]) -> dict[str, set[str]]:
    """Per file: the running headers and footers - lines among the first or last three of a page that come back, but for their
    digits, on most pages (five at least), or that count the pages ('... Page 26 of 54' on three)."""
    seen: dict[str, Counter] = {}
    total: Counter = Counter()
    for p in pages:
        lines = [ln for ln in str(p.get("text") or "").splitlines() if ln.strip()]
        total[p["file"]] += 1
        seen.setdefault(p["file"], Counter()).update({_no_digits(ln) for ln in lines[:3] + lines[-3:]})
    return {f: {ln for ln, n in c.items() if len(ln) > 3 and (n >= max(5, 0.6 * total[f]) or n >= 3 and _PAGE_NO.search(ln.replace("#", "1")))} for f, c in seen.items()}


def without_furniture(text: str, furniture: set[str] | None) -> str:
    """A passage that runs over a page break, without the header and footer printed between its two halves. A short line on its own
    ('Municipal Corporation.') can be the end of a sentence: it stays unless a page number or another such line stands with it."""
    if not furniture:
        return text
    out: list[str] = []
    run: list[str] = []
    for ln in [*text.split("\n"), None]:
        if ln is not None and (_no_digits(ln) in furniture or run and not ln.strip()):
            run.append(ln)
            continue
        said = [x for x in run if x.strip()]
        if len(said) == 1 and len(said[0].strip()) < 45 and not _PAGE_NO.search(said[0]):
            out += run
        run = []
        if ln is not None:
            out.append(ln)
    return "\n".join(out)


def without_running_lines(text: str, furniture: set[str] | None) -> str:
    """The same for a text already on one line: only what cannot be part of a sentence, a page count or a long header."""
    for ln in sorted(furniture or (), key=len, reverse=True):
        if len(ln) >= 45 or _PAGE_NO.search(ln.replace("#", "1")):
            text = re.sub(r"(?i)\s*(?<![^\W_])" + r"\s+".join(re.escape(w).replace(r"\#", r"\d+") for w in ln.split()) + r"(?![^\W_])\s*", " ", text)
    text = re.sub(r"(?i)\s*(?:\bp\s*a\s*g\s*e\s*\|\s*\d+\b|(?<!\d)\d+\s*\|\s*p\s*a\s*g\s*e\b|\bpage\s+\d+\s+of\s+\d+\b)\s*", " ", text)  # a page counter is never part of a condition
    return re.sub(r"\s{2,}", " ", text).strip()


def strip_signature(text: str) -> str:
    """The certified text of a form without its signature block."""
    m = _SIGNATURE.search(text, 20)
    return text[:m.start()].rstrip(" \n-\u2013") if m else text


_CERTIFIES = re.compile(r"(?i)\b(?:this\s+is\s+to\s+certify|(?:i\s*/\s*we|we|i)\b[^.]{0,160}?\b(?:undertake|certify|confirm|declare|affirm|acknowledge)\b)")


_FORM_NAME = re.compile(r"(?i)\b(?:undertaking|declaration|certificate|affidavit|self-?\s?certif\w+|authori[sz]ation|certification)\b")
_NOT_A_CERTIFICATE = re.compile(r"(?i)\bcover(?:ing)?\s+letter\b|\bbid\s+letter\b|\b(?:letter|form)\s+of\s+(?:bid|tender)\b|\bbank\s+guarantee\b|\bguarantor\b|\bsurety\b|"
                                r"\b(?:msmes?|mses?|start-?\s?ups?)\s+(?:benefits?|exemptions?|concessions?|relaxations?)\b|\bexemption\s+from\b|"  # a claim, not a condition
                                r"\bnon-?\s?disclosure\b|\bnot\s+applicable\b|\bagreement\s+is\s+made\b|\bpower\s+of\s+attorney\b")
_CERTIFICATE_KINDS = (("blacklisting_debarment", r"black-?\s?list|debar"), ("land_border_restriction", r"land\s+border"), ("conflict_of_interest", r"conflict\s+of\s+interest|relative"),
                      ("manpower_strength", r"employees|manpower|pay-?roll"), ("turnover", r"turnover"), ("net_worth", r"net\s*-?\s*worth"),
                      ("certification", r"\biso\b|\bsoc\b|pci|cmmi|certifications?\s+and"), ("oem_authorization", r"authori[sz]e\b.{0,60}\bbid"))


def form_title(c: Clause) -> str | None:
    """The printed title line of a signed form ('Undertaking for ISO certification'), never a sentence that merely says 'undertaking'."""
    lines = [c.heading] + [ln for ln in c.text.strip().splitlines() if ln.strip()][:6]
    for ln in lines:
        ln = ln.strip(" \t()<>*-\u2013:")
        if ln and len(ln) <= 140 and _FORM_NAME.search(ln) and not ln[0].islower() and not re.match(r"(?i)(?:i\s*/\s*)?(?:we|i)\b", ln) \
                and not _CERTIFIES.search(ln) and not ln.endswith("."):
            return ln
    return None


def is_certificate(c: Clause) -> bool:
    """A short form the bidder signs ('Annexure-B (Undertaking for ...)  We ... certify that ...'): one paper, one certified text."""
    head = re.sub(r"\s+", " ", c.text.strip())[:260]
    return len(c.text) <= 2600 and form_title(c) is not None and not _NOT_A_CERTIFICATE.search(head) and bool(_CERTIFIES.search(c.text)) \
        and 60 <= len(_one_line(certified_text(c.text))) <= 1800


def certificate_row(c: Clause) -> dict:
    """The certificate as one row, its text taken by code: everything it certifies, with every listed item."""
    body = _one_line(certified_text(c.text))
    title = form_title(c) or "Undertaking"
    name = re.sub(r"(?i)^(?:\d+(?:\.\d+)*\s*\.?\s+)?(?:annexure|form(?:at)?|appendix|attachment)\s*-?\s*\w{1,5}\s*[-\u2013:(]*\s*", "", title).strip(" ()") or title
    # by its name, else by what it certifies first (a debarment named at the end is the penalty for a false statement)
    kind = next((k for t in (name, body[:300]) for k, rx in _CERTIFICATE_KINDS if re.search(rx, t, re.I)), "other")
    return {"rfp_sl_no": c.id, "title": first_sentences(name, 80), "requirement": body, "source_quote": first_sentences(body), "stage": "bid", "category": kind,
            "evidence_required": "The signed form", "harvested": True, "signed_form": True}


def certified_text(text: str) -> str:
    """What a letter-head form certifies: from its 'We ... undertake / certify' to the signature block; other text whole."""
    m = _CERTIFIES.search(text)
    return strip_signature(text[m.start():] if m else text).strip()


_NEXT_ITEM = re.compile(r"\n\s*\(?(?:\d{1,2}|[a-z])[.)]\s+(?=[A-Z])")


_LIST_ITEM = re.compile(r"^\s*(?:\d{1,2}(?:\.\d{1,2}){2,3}[.)]?(?=\s)|\(?(?:\d{1,2}|[a-z]|[ivx]{1,4})[.)]|[-\u2022\u25aa\u27a2\u2713o\uf0b7])\s*(\S.*)?$", re.I)
_ANNOUNCES = re.compile(r"(?i)\b(?:following|as\s+(?:under|below|follows)|below\s+mentioned|listed\s+below)\b|:\s*-?\s*$")


_OWN_CONDITION = re.compile(r"(?i)\b(?:turnover|experience|crores?|lakhs?|years?|net\s*-?\s*worth|must|shall|should|minimum|at\s*least|projects?)\b")


def with_its_list(passage: str, text: str, taken: list[str] | None = None) -> str:
    """'... complies with the following certifications ... enclosed herewith.' + the list printed right after it: a passage
    that announces a list and stops before it is completed with the list (up to the signature block or another row)."""
    at = text.find(passage)
    if at < 0 or not _ANNOUNCES.search(passage):
        return passage
    begun = any(_LIST_ITEM.match(ln) for ln in passage.splitlines()[1:])  # it stops after the first items
    rest = text[at + len(passage):]
    items, end, pos, blanks = 0, 0, 0, 0
    for line in rest.splitlines(keepends=True):
        pos += len(line)
        if not line.strip():
            blanks += 1
            if items and blanks > 1:
                break
            continue
        m = _LIST_ITEM.match(line)
        if m:
            items += 1
        elif not items or _SIGNATURE.search("x" * 25 + line) or re.match(r"(?i)\s*(?:note|date|place|name|authori[sz]ed)\b", line) or blanks:
            break  # no list follows, or the list is over; a line without a mark right after an item continues it
        blanks = 0
        end = pos
    added = rest[:end].rstrip()
    if items < (1 if begun else 2) or len(added) > 1500 or any(
            t and t in added and len(t.split()) >= 3 and (len(t) > 45 or _OWN_CONDITION.search(added[added.index(t):][:80])) for t in taken or []):
        return passage
    return passage + added


def sentence_start(text: str, at: int) -> int:
    """A passage that begins with a small letter in the middle of a sentence ('all services shall be provided by ...' after
    'We undertake that') is taken from the start of that sentence."""
    if not text[at:at + 1].islower():
        return at
    lo = max(0, at - 260)
    before = text[lo:at]
    cut = max((m.end() for m in re.finditer(r"(?<!\bRs)(?<!\bNo)(?<!\bSr)(?<!\bM/s)[.;:!?]\s+|\n\s*\n\s*|\n\s*(?:\(?(?:\d{1,2}(?:\.\d{1,2})*|[a-z])[.)]|[-\u2022])\s+", before)), default=None)
    if cut is None:
        return lo if lo == 0 else at
    return lo + cut


_DANGLING = re.compile(r"(?i)\b(?:not|no|is|are|be|been|was|were|shall|must|should|will|may|can|cannot|has|have|had|the|a|an|of|and|or|to|by|with|at|than|from|under|which|who|its|their)$")


_TELLS_ON = re.compile(r"[ \t]*\n?[ \t]*(?:shall|will|must|may|should|would|can|cannot|is|are|was|were|has|have|had)\s(?:[^.;\n]|\n(?!\s*\n)){2,260}(?=[.;])")
_OF_WHAT = re.compile(r"\)?[ \t]*\n?[ \t]*(?:of|in|for|from|per|during|within)\s[^.;:\n]{2,80}(?:\n[^.;:\n]{2,60})?(?=[.;])")


def _bracket_end(text: str, start: int, end: int) -> int:
    """'Average turnover (Last 3' - a passage never ends inside a bracket it opened: it runs to its end, and when a value follows
    ('...): Rs. 4 crore') to the end of that line."""
    said = text[start:end]
    if said.count("(") <= said.count(")"):
        return end
    m = re.match(r"[^()]{0,160}\)", text[end:])
    if not m:
        return end
    end += m.end()
    value = re.match(r"[ \t]*[:|][ \t]*[^\n]{1,60}(?=\n|$)", text[end:])
    return end + value.end() if value and re.search(r"\d", value.group(0)) else end


def sentence_end(text: str, end: int) -> int:
    """A passage given to end on a word no sentence ends with ('sub-contracting of the work is not' + 'permitted.' on the next
    line) runs to the end of that sentence: the word left out can turn the rule round."""
    if not _DANGLING.search(text[max(0, end - 20):end]) or re.match(r"\s*[.;:]", text[end:]):
        told = _TELLS_ON.match(text, end)
        if told:  # 'Any attempt to influence the evaluation' + 'shall result in rejection of the bid.'
            return told.end()
        rest = _OF_WHAT.match(text, end)  # '... equal to 80% (eighty percent)' + 'of the estimated cost.': of what, is part of the value
        return rest.end() if rest and re.search(r"(?i)(?:[%)\d]|per\s?cent)$", text[max(0, end - 12):end]) else end
    m = re.search(r"(?i)(?<!\brs)(?<!\bno)(?<!\bcr)(?<!\bgovt)[.;](?=\s|$)|\n\s*\n", text[end:end + 400])
    if m:
        return end + m.start()
    return len(text.rstrip()) if len(text.rstrip()) - end <= 400 else end


def named_line(text: str) -> str:
    """The first printed line that has a word in it ('9.5' alone on a line is a number, the form's name follows)."""
    lines = [ln.strip() for ln in text.strip().splitlines() if ln.strip()]
    return next((ln for ln in lines if re.search(r"[A-Za-z]{3}", ln)), lines[0] if lines else "")


def _lead_line(lines: list[str], n: int) -> str:
    """The sentence that ends on line ``n``, without the numbered heading above it."""
    lead = lines[n] if lines else ""
    for up in reversed(lines[:n]):
        numbered = _LABEL.match(up)
        if numbered and lead[:1].islower():  # '4.9 The Board may refuse a firm in case' + 'of:': the sentence begins on the numbered line
            lead = f"{numbered.group(2).strip()} {lead}"
        if not up or re.search(r"[.:;]$", up) or numbered or len(lead) > 300:
            break
        lead = f"{up} {lead}"
    return lead.rsplit(" | ", 1)[-1].strip()  # the cells before it in a table row are its number and its name


def own_lead(row: dict, item: str) -> str:
    """The sentence of the row's own clause that announces the list the item stands in, when the list is of grounds for refusal."""
    lines = [ln.strip() for ln in str(row.get("clause_text") or "").splitlines()]
    for n, line in enumerate(lines):
        if not line.endswith(":") or _one_line(item)[:60] not in _one_line(" ".join(lines[n + 1:])):
            continue
        lead = _lead_line(lines, n)
        if refused_under(lead, item):
            return lead
    return ""


_VERBAL = re.compile(r"(?i)\b(?:must|shall|should|will|may|can|has|have|had|having|is|are|was|were|be|been|hold\w*|possess\w*|submit\w*|provid\w*|declar\w*|certif(?:y|ies)|undertak\w*|confirm\w*|compl(?:y|ies)|not|no|required|mandatory|minimum|least)\b")


def with_list_lead(row: dict) -> dict:
    """'ISO/IEC 27001:2022' read as a row of its own from 'Mandatory certifications required: 5.12.1 ISO/IEC 27001:2022 5.12.2 PCI DSS':
    a bare name does not say that it is asked. It gets the sentence that announces its list; of a list of choices, the whole list."""
    req = _one_line(str(row.get("requirement") or ""))
    if not 4 <= len(req) <= 160 or _VERBAL.search(req) or str(row.get("stage") or "bid") != "bid":
        return row
    lines = [ln.strip() for ln in str(row.get("clause_text") or "").splitlines()]
    for n in range(len(lines) - 1, -1, -1):
        rest = _one_line(" ".join(lines[n + 1:]))
        if not lines[n].endswith(":") or req[:60] not in rest:
            continue
        lead = re.sub(r"^\W*(?:(?:clause|section)\s*)?\d{1,2}(?:\.\d{1,2})*[.:)]?\s+", "", _lead_line(lines, n))
        if len(lead) < 12 or len(lead) > 400 or not _OBLIGATION.search(lead) or lead.lower() in req.lower():
            return row
        choice = _ALTERNATIVES.search(lead) or re.search(r"(?i)[;,]?\s\bor\b\s*(?:\(?\w{1,4}[.)]\s|$)", rest[:rest.index(req[:60]) + len(req) + 12])
        return dict(row, requirement=f"{lead} {rest[:900] if choice and len(rest) <= 900 else req}")
    return row


_PARTY_SAID = r"(?:bidders?|tenderers?|applicants?|vendors?|firms?|agenc(?:y|ies)|compan(?:y|ies)|participants?|consorti\w+|contractors?|service\s+providers?|lead\s+(?:member|partner)|members?|oems?|manufacturers?)"
_MODAL = r"(?:shall|must|should|may|will|can|cannot|has\s+to|have\s+to)"
_NO_RELATIVE = r"(?:(?!\b(?:who|whose|whom|which|that|where)\b)(?:[^.;:]|(?<=\d)\.(?=\d)|(?<=\bRs)\.|(?<=\bNo)\.))"
_DETERMINER = r"(?:(?:the|an?|any|all|each|every|no|such|only|these|those)\s+)"
_BARE_VERB = r"(?:be|have|own|hold|work|employ|engage|possess|maintain|submit|provide|give|get|take|make|keep|use|supply|offer|act|do|not|run|bid(?!\s+(?:validity|security|documents?|price|bond|form|opening|amount|is|shall|must|should|will|has|may)\b)|sell|pay|share|join|enter|show|hide|send|sign)"
# a sentence of its own begins with its subject: 'The bidder shall ...', 'Interested firms must ...', 'Turnover of the firm should ...', 'Any effort by a bidder ... may ...',
# 'Only those bidders, who ..., shall ...'. Not 'be a firm whose director is ...', 'hold shares in an agency which must ...', 'bids that must be signed are sent unsigned'
_STANDS_ALONE = re.compile(rf"(?i)^\W*(?:(?:i\s*/\s*we|we|i|our|this|must|should|shall)\b|"
                           rf"{_DETERMINER}{{1,2}}(?:[\w/-]+\s+){{0,3}}?{_PARTY_SAID}\b{_NO_RELATIVE}{{0,90}}?\b(?:{_MODAL}|is|are)\b|"
                           rf"(?!{_BARE_VERB}\b)(?:[\w-]+\s+)?{_PARTY_SAID}\b{_NO_RELATIVE}{{0,90}}?\b(?:{_MODAL}|is|are)\b|"
                           rf"{_DETERMINER}{{1,2}}{_NO_RELATIVE}{{2,260}}?\b{_MODAL}\b|{_DETERMINER}{{1,2}}[^.;:]{{2,260}}?,\s*{_MODAL}\b|"
                           rf"(?:if|in\s+case|where|when)\b[^.;:]{{2,300}}?,\s*[^.;:]{{2,140}}?\b(?:{_MODAL}|is|are)\b)")
# 'In support of Sr. No. 1.1, the bidder has to furnish ...'
_PHRASE_THEN_SUBJECT = re.compile(rf"(?i)^\W*(?!{_BARE_VERB}\b)[^;:]{{3,90}}?,\s*{_DETERMINER}?(?:[\w/-]+\s+){{0,1}}?{_PARTY_SAID}\b{_NO_RELATIVE}{{0,60}}?\b(?:{_MODAL}|is|are)\b")
_STARTS_WITH_ITS_SUBJECT = re.compile(rf"^\W*(?!(?i:{_BARE_VERB}|it|he|she|they)\b)[A-Z]{_NO_RELATIVE}{{2,110}}?\b(?:{_MODAL}|is|are)\b")
_INTRODUCES = re.compile(r"(?i)[^.;:]{3,300}(?::(?=\s)|\b(?:shall|must|should|may|will|can)(?:\s+(?:not|never))?\b(?=\s*(?:\(?\w{1,4}[.)]|[-*\u2013\u2022\u25aa\u25cf\u25a0\u27a2\u2713\uf000-\uf0ff])\s))")
_AN_INTRODUCTION = re.compile(r"(?i)(?::|[\-\u2013]|\b(?:not|never|shall|must|should|may|will|can|to|from|who|which|if)|\bfollowing\b[^.;:]{0,60})\s*$")
# what can turn the meaning of an introduction round: with any of these it is not plain
_TURNS = re.compile(r"(?i)\bno\b(?!\s*[:.\d])|\b(?:not|nor|never|neither|none|cannot|without|except\w*|exempt\w*|unless|refrain\w*|abstain\w*|avoid\w*|desist\w*|free|clear|prohibit\w*|forbid\w*|forbidden|bann?(?:ed)?|barr?(?:ed)?|"
                    r"debar\w*|black-?\s?list\w*|reject\w*|disqualif\w*|exclu\w*|ineligib\w*|disallow\w*|invalid\w*|cancel\w*|terminat\w*|forfeit\w*|penal\w*|breach\w*|default\w*|false|wrong\w*|any\s+(?:one\s+)?of|either|if|who|which)\b")
_PLAINLY_ASKS = re.compile(rf"(?i)\b{_PARTY_SAID}\b(?:\s*/\s*\w+|\s*\([^)]*\)|\s+(?:of\s+(?:the|a)\s+)?consorti\w+)*,?\s+(?:shall|must|should|has\s+to|have\s+to|needs?\s+to|(?:is|are)\s+(?:(?:required|expected)\s+)?to)"
                           r"(?:\s+(?:also|necessarily|mandatorily|compulsorily))?(?:\s+(?:have|be|possess|meet|fulfil?l?|satisfy|comply\s+with|submit|provide|furnish|enclose|attach|upload))?"
                           r"(?:\s+(?:with\s+)?(?:(?:all|each)\s+(?:of\s+)?)?(?:the\s+|these\s+)?(?:(?:following|below)\b)?(?:\s*(?:mentioned|given|listed|minimum|mandatory|basic|eligibility|qualif\w+|pre-?\s?qualif\w+|technical|financial|and|&|"
                           r"conditions?|criteri\w+|requirements?|documents?|points?|items?|details|certificat\w+|below|above))*)?\s*[:\-\u2013]*\s*$")
_BARE_HEADING = re.compile(r"(?i)\b(?:shall|must|should|may|will|can|has|have|had|is|are|was|were|does|do|did|ensure\w*|considered|allowed|permitted)\b")


def asks_plainly(introduction: str) -> bool:
    """'The bidder shall have the following:', 'Eligibility criteria:' - an item under it can be read alone. Everything else ('... ensure that
    it does not:', '... refrain from:', 'Bidders which do any of the following shall be rejected:') may turn the meaning round."""
    said = _one_line(introduction)
    return not _TURNS.search(said) and (bool(_PLAINLY_ASKS.search(said)) or not _BARE_HEADING.search(said))


_LISTED = re.compile(r"(?i)(?:(?:^|(?<=[\s;:|.]))(?:\(?(?:\d{1,3}(?:\.\d{1,2})*|[a-z]|[ivx]{1,5})[.)]|[-*|\u2013\u2022\u25aa\u25cf\u25a0\u27a2\u2713\uf000-\uf0ff]))\s*$")  # the row stands behind the mark of a list
# The rule for doubt: may the introduction forbid, then it stands in front of the row; else the row stands alone.
def introduction_needed(row: dict, lead: str, req: str) -> str:
    """The introduction that has to stand in front of an item of a list: every one that is not known to ask plainly. Without '... shall not:'
    the item '(a) have an office in the premises of the Bank' asks for what the tender forbids; one too many only makes a row longer. The
    nearest introduction in the row's own clause counts, else the heading of the item. '' for a row that is a sentence of its own."""
    item = _ITEM_TEXT.sub("", req)
    always = bool(row.pop("_by_lead", False))  # the item was only taken for a condition because of its introduction
    if _STANDS_ALONE.match(item) or not always and _STARTS_WITH_ITS_SUBJECT.match(item):
        return ""
    lines = [ln.strip() for ln in str(row.get("clause_text") or "").splitlines() if ln.strip()]
    # a heading above ('Exclusion' + 'The Board may ... :') is a line of its own, not the beginning of the introduction
    text = _one_line(" ".join(f"{ln};" if n + 1 < len(lines) and len(ln) < 70 and ln[-1:].isalnum() and lines[n + 1][:1].isupper() and not _BARE_HEADING.search(ln) and not _GOES_ON_BEFORE.search(ln)
                               else ln for n, ln in enumerate(lines)))
    at = text.find(item[:50]) if len(item) >= 8 else -1
    near = [m for m in _INTRODUCES.finditer(text[:at])] if at > 0 else []
    if near and not always and not _LISTED.search(text[max(0, at - 40):at]) and re.search(r"[.]\s+[A-Z][^.;:]{5,250}\b(?:shall|must|should|will|may|is|are)\b", text[near[-1].end():at]):
        return ""  # whole sentences stand between the two and the row has no mark of a list: that list is over
    above = (near[-1].group(0) if near else re.split(r"(?<=[.;])\s+(?=[A-Z])|\s/\s", lead)[-1]).strip()
    if not above or not _AN_INTRODUCTION.search(above) or not always and asks_plainly(above):
        return ""
    if not always and not _TURNS.search(above) and _PHRASE_THEN_SUBJECT.match(item):
        return ""
    if near and not always and not _TURNS.search(above) and not _LISTED.search(text[max(0, at - 40):at]) and not _ITEM_TEXT.match(req) and at - near[-1].end() > 4:
        return ""  # unclear, but nothing in it can turn a meaning round, and the row is neither its first words nor an item of a list
    above = re.sub(r"^\W*(?:\d{1,2}(?:\.\d{1,2})*[.)]?\s+)?", "", above)
    return "" if _one_line(above).lower() in req.lower() else above


def with_its_lead(row: dict) -> dict:
    """'(b) record of poor performance such as abandoning the works ...' says the opposite of what is asked when it is read without
    'they are subject to be disqualified if they have:': the sentence that announces the list goes before the item."""
    lead = own = _one_line(row.pop("_lead", "") or "").strip()
    req = _one_line(str(row.get("requirement") or ""))
    announced = str(row.pop("_announced", "") or "")
    if re.search(rf"(?i){_REFUSED}|\bdisqualif", req) and not _BULLET.search(req):
        return row  # says itself that a bid is refused for it
    if not refused_under(lead, req):
        lead = own_lead(row, req) or lead
    if announced and not refused_under(lead, req) and announced.lower() not in req.lower() and refused_under(announced, req):
        first = _BULLET.search(req)
        if len(_BULLET.findall(req)) >= 2:  # the whole list in one row: ``split_grounds`` takes it apart under its sentence
            row["requirement"] = f"{announced} {req[first.start():].strip()}"
            return row
        lead = announced
    if lead and not clean_record(req) and refused_for_record(f"{lead} {req}") and re.search(rf"(?i)\b{_POOR}", req) and lead.lower() not in req.lower():
        row["requirement"] = f"{lead} {req}"
        row["title"] = "No record of poor performance or abandoned work"
        row["stage"] = "bid"
    elif lead and lead.endswith(":") and (_DISQUALIFIES.search(f"{lead} {req}") or refused_under(lead, req)) and not _DISQUALIFIES.search(req) and lead.lower() not in req.lower():
        row["requirement"], row["stage"] = f"{lead} {req}", "bid"  # '(a) made misleading or false representations ...'
    else:
        above = introduction_needed(row, _one_line(own), req)
        if above:
            row["requirement"] = f"{above} {req}"
    row.pop("_by_lead", None)
    return row


# 'Bids without power of authorization or other proof that the signatory can bind the bidder': the authority of the person who signs
_BINDS = re.compile(r"(?i)\bpower\s+of\s+(?:attorney|authori[sz]ation)\b|\b(?:ability|authority|competence)\s+of\s+the\s+signator|\bsignator\w+\s+(?:to|can)\s+bind\b")
_BULLET = re.compile(r"\s*(?:[\u2022\u25aa\u25cf\u27a2\uf000-\uf0ff]|(?<=[\s;:])\(?(?:[a-h]|[ivx]{1,4}|\d{1,2})[.)])\s+(?=[A-Za-z])")
def split_grounds(rows: list[dict]) -> list[dict]:
    """'... disqualify bidders in the following circumstances: incomplete proposals; collusion among bidders; previous history of poor
    performance; being blacklisted': every ground about the bidder's past or conduct is a condition of its own, the others (how the
    bid is handed in) stay together as they were."""
    out: list[dict] = []
    for r in rows:
        req = _one_line(str(r.get("requirement") or ""))
        m = re.match(r"(.{15,300}?(?:circumstances|grounds|reasons|cases?(?:\s+of)?|conditions|events?|eventualities|instances|situations|following|if\s+(?:they|it|the\s+bidder)(?:\s+(?:has|have|is|are))?)[^:]{0,40}:)\s*(.+)$", req)
        items = [x.strip(" ;,.") for x in _BULLET.split(m.group(2)) if x and x.strip(" ;,.")] if m else []
        if m and len(items) == 1:  # the marks of the list were lost: 'grounds: Poor performance ...; Bidder is blacklisted ...'
            items = [x.strip(" ;,.-") for x in re.split(r";\s*(?:and\s+|or\s+)?[-*]?\s*(?=[A-Z])", m.group(2)) if x.strip(" ;,.-")]
        if not m or len(items) < 2 or not re.search(rf"(?i){_REFUSED}|\bdisqualif", m.group(1)):
            out.append(r)
            continue
        lead = m.group(1)
        named: list[tuple[str, str, str]] = []
        rest: list[str] = []
        authority: list[str] = []
        for x in items:
            if _BINDS.search(x):
                authority.append(x)
            elif re.search(r"(?i)\b(?:separate(?:ly)?|multiple|more\s+than\s+one)\b[^.;]{0,80}\b(?:tender|bid|quotation|offer|proposal)|\btendered\s+separately|\bunder\s+different\s+names\b", x):
                named.append((x, "One bid per bidder", "conflict_of_interest"))  # blacklisting is what follows from it, not what is asked
            elif re.search(r"(?i)\b(?:has|have|had)\s+been\s+(?:\w+\s+)?(?:black-?\s?list|debar)|\bdeclared\s+ineligible\b", x):
                named.append((x, "Not blacklisted, insolvent or convicted", "blacklisting_debarment"))
            elif _FALSE_WORD.search(x):
                named.append((x, "No false or misleading statement", "other"))
            elif re.search(rf"(?i)\b{_POOR}", x) or _DEFAULTED.search(x):
                named.append((x, "No record of poor performance or abandoned work", "blacklisting_debarment"))
            elif _CONDUCT_RX.search(x) or re.search(r"(?i)\bcanvass|\binfluenc", x):
                named.append((x, "No corrupt or fraudulent practice", "other"))
            elif _PAST.search(x):
                named.append((x, "Not blacklisted, insolvent or convicted", "blacklisting_debarment"))
            else:
                rest.append(x)
        if not named and not authority:
            out.append(r)
            continue
        out += [dict(r, title="Authority of the signatory", requirement=f"{lead} {x}", source_quote=x, category="other", stage="submission", split_by_code=True) for x in authority]  # a paper to arrange: a condition only as an item of the eligibility list
        if rest:
            out.append(dict(r, requirement=f"{lead} {'; '.join(rest)}", source_quote=rest[0], split_by_code=True))
        for x, title, cat in named:
            out.append(dict(r, title=title, requirement=f"{lead} {x}", source_quote=x, category=cat, stage="bid", split_by_code=True))
    return out


def finish_first_pass(rows: list[dict], pages: list[dict]) -> list[dict]:
    """The rows of the first reading under the same rules as the others: a ground for refusal gets the sentence that announces it
    (looked up in its clause on the page), grounds of different kinds and the fact about earlier tenders become rows of their own."""
    clauses = segment(pages) if pages and any(_ground_kind(str(r.get("requirement") or "")) or _BACKED_OUT.search(str(r.get("requirement") or "")) for r in rows) else []
    texts = [(c, re.sub(r"[^a-z0-9]+", "", c.text.lower())) for c in clauses]
    done: list[dict] = []
    for r in rows:
        req = str(r.get("requirement") or "")
        if str(r.get("stage") or "bid") not in ("bid", "submission") or str(r.get("status") or "active") != "active" or not (_ground_kind(req) or _BACKED_OUT.search(req)):
            done.append(r)
            continue
        said = [re.sub(r"[^a-z0-9]+", "", str(r.get(k) or "").lower())[:60] for k in ("requirement", "source_quote")]
        c = next((c for q in said if len(q) >= 20 for c, t in texts if q in t), None)
        new = dict(r)
        if c is not None:
            new.update(_lead=c.heading, _announced=c.announced, clause_text=c.text)
        done.append(dict(with_its_lead(new), **({"clause_text": r["clause_text"]} if "clause_text" in r else {})))
        if "clause_text" not in r:
            done[-1].pop("clause_text", None)
    out = split_backed_out(split_sentence_of_grounds(split_grounds(done)))
    seen: set[str] = set()
    for r in out:  # the first part keeps the id
        if str(r.get("id") or "") in seen:
            r.pop("id")
        seen.add(str(r.get("id") or "-"))
    return out


_IF_BIDDER = re.compile(r"(?i)^(.{10,260}?\b(?:if|where|in\s+case)\s+(?:the\s+|any\s+|a\s+)?(?:bidder|tenderer|applicant|firm|agency|company|vendor|it|they)s?)\s+((?:has|have|had|is|was|were|are)\b.+)$")


def _ground_kind(text: str) -> str:
    return "past work" if re.search(rf"(?i)\b{_POOR}", text) or _DEFAULTED.search(text) else "conduct" if _CONDUCT_RX.search(text) or re.search(r"(?i)\bcanvass|\binfluenc|\blobby", text) \
        else "false" if _FALSE_WORD.search(text) else "debarred" if _PAST.search(text) else ""


def split_sentence_of_grounds(rows: list[dict]) -> list[dict]:
    """'... may reject the tender if the bidder has a history of poor performance; or has engaged in bid rigging': two grounds of
    different kinds in one sentence, each with the beginning of the sentence."""
    out: list[dict] = []
    for r in rows:
        req = _one_line(str(r.get("requirement") or ""))
        m = _IF_BIDDER.match(req)
        parts = re.split(r"(?i)\s*[;,]\s*(?:and\s*/\s*)?or\s+(?=(?:has|have|had|is|was|were|are)\b)", m.group(2)) if m and re.search(rf"(?i){_REFUSED}|\bdisqualif|\breject", m.group(1)) else []
        kinds = [_ground_kind(p) for p in parts]
        if len(parts) < 2 or not all(kinds) or len(set(kinds)) < 2:
            out.append(r)
            continue
        names = {"past work": "No record of poor performance or abandoned work", "conduct": "No corrupt or fraudulent practice", "false": "No false or misleading statement",
                 "debarred": "Not blacklisted, insolvent or convicted"}
        for k in dict.fromkeys(kinds):
            text = "; or ".join(p.rstrip(" .;,") for p, q in zip(parts, kinds) if q == k)
            out.append(dict(r, title=names[k], requirement=f"{m.group(1)} {text}.", source_quote=text, stage="bid", split_by_code=True))
    return out


# 'we have never withdrawn a bid after being L1', 'has not declined to sign after the letter of award', 'forfeited its deposit by
# withdrawing': what the bidder did in earlier tenders. Another fact than being blacklisted, asked in the same letter
_BACKED_OUT = re.compile(rf"(?i){_PERFECT}[^.;]{{0,120}}?\b(?:{_WITHDREW}|forfeit\w*\b[^.;]{{0,60}}\b(?:deposit|emd|security)\b[^.;]{{0,60}}\bwithdr\w+)")


_THIS_BID = re.compile(r"(?i)\b(?:our|this|the\s+present)\s+(?:\w+\s*/\s*)?(?:bid|proposal|offer|tender|quot\w*)\b")  # 'we have not withdrawn our quote after submitting it'


def split_backed_out(rows: list[dict]) -> list[dict]:
    out: list[dict] = []
    for r in rows:
        sents = [x.strip() for x in _SENTENCE.split(str(r.get("requirement") or "")) if x and x.strip()]
        own = [x for x in sents if _BACKED_OUT.search(x) and clean_record(x) and not (_THIS_BID.search(x) and not re.search(r"(?i)\bl\s?-?\s?1\b|\blowest\b|\baward", x))]
        rest = [x for x in sents if x not in own]
        if not own or not any(_PAST.search(x) or _DECLARED_FACT.search(x) for x in rest):
            out.append(r)
            continue
        out.append(dict(r, requirement=" ".join(rest), source_quote=first_sentences(rest[0]), split_by_code=True))
        out.append(dict({k: v for k, v in r.items() if k != "id"}, title="No withdrawal after being the lowest bidder", requirement=" ".join(own), source_quote=first_sentences(own[0]), category="other", stage="bid", split_by_code=True))
    return out


def split_rules(rows: list[dict]) -> list[dict]:
    """'Consortium is not allowed. If the OEM bids, bids of its partners are rejected.' - two rules about two things read as
    one row: the sentence that rejects a party's bid gets a row of its own. A row with one such rule stays whole."""
    out: list[dict] = []
    for r in rows:
        sents = _SENTENCE.split(str(r.get("requirement") or ""))
        own = [x for x in sents if _PARTY_REJECTED.search(x)]
        rest = " ".join(x for x in sents if x not in own)
        if r.get("stage") != "bid" or not own or not (_NOT_ALLOWED.search(rest) or _ONE_BID.search(rest)):
            out.append(r)
            continue
        out.append(dict(r, requirement=rest, source_quote=first_sentences(rest), split_by_code=True))
        out += [dict(r, title="Bids of related parties", requirement=x, source_quote=first_sentences(x), split_by_code=True) for x in own]
    return out


_ITEM_MARK = re.compile(r"(?i)[\s;,.]*(?:\(?(?:\d{1,2}(?:\.\d{1,2})*|[a-z]|[ivx]{1,4})[.)]?\s|[-\u2022\u25aa\u25cf\u27a2\u2713\uf000-\uf0ff])")


def one_row_per_list(rows: list[dict], group: list[Clause]) -> list[dict]:
    """Items of ONE announced list given as rows of their own ('complies with the following certifications: 1. ISO 27001 ...'
    four times): a row whose passage lies inside the completed passage of another row of the clause says nothing new."""
    found = []
    for r in rows:
        text, src = _passage(r, group, [str(x["start"]) for x in rows if x is not r and x.get("start") and x["start"] != r.get("start")])
        found.append((with_its_list(text, src.text, []) if text and src else None, src))
    drop: set[int] = set()
    for i, (a, sa) in enumerate(found):  # 'Certifications required: 1. X' and 'Certifications required: 1. X 2. Y': the list so far, twice
        longer = [j for j, (b, sb) in enumerate(found) if j != i and a and b and sa is sb and len(b) > len(a) and b.startswith(a)
                  and re.search(r":\s", a) and _ITEM_MARK.match(b[len(a):]) and not _OR_END.search(a)]
        if longer:
            best = max(longer, key=lambda j: len(found[j][0]))
            drop.add(i)
            lead = _one_line(re.split(r":\s", found[best][0], maxsplit=1)[0])
            if 8 <= len(lead) <= 90:
                rows[best]["title"] = lead[0].upper() + lead[1:]
            up = os.path.commonprefix([str(rows[i].get("rfp_sl_no") or ""), str(rows[best].get("rfp_sl_no") or "")]).rstrip(".")
            if up and re.fullmatch(re.escape(up) + r"\.\d{1,2}", str(rows[best].get("rfp_sl_no") or "")):
                rows[best]["rfp_sl_no"] = up
    for i, (a, sa) in enumerate(found):
        for j, (b, sb) in enumerate(found):
            if i != j and j not in drop and a and b and sa is sb and _ANNOUNCES.search(b) and a in b and (len(a) < len(b) or i > j) \
                    and (rows[i].get("start") == rows[j].get("start") or len(a) <= 90 and not _OWN_CONDITION.search(a)):
                drop.add(i)
                break
    return [r for k, r in enumerate(rows) if k not in drop]


_ROW_MARK = re.compile(r"(?m)^[ \t]*([A-Z][A-Za-z]{0,4})[ \t]*[-./#]?[ \t]*(\d{1,2})[.):]?(?=\s|$)[^\n]{0,80}$")
_NO_ROW_MARK = {"no", "sl", "sr", "l", "iso", "iec", "soc", "fy", "ay", "rs", "inr", "tier", "cmmi", "usb", "ram", "ddr", "os", "ipv", "level", "class", "form", "annex", "page", "phase", "stage",
                "year", "day", "month", "part", "lot", "zone", "type", "grade", "cat", "act", "rule", "table", "fig", "note", "in", "at", "of", "to", "the", "and", "or", "for", "by"}


def row_letters(text: str) -> set[str]:
    """The letters that number the rows of a table ('PQ' of PQ 1, PQ 2, PQ 4): at least two numbers that go up, three in a row when
    the letters are not all capitals. A number the page reader joined to the cell before it is simply missing here."""
    by: dict[str, list[int]] = {}
    for m in _ROW_MARK.finditer(text):
        if m.group(1).lower() not in _NO_ROW_MARK:
            by.setdefault(m.group(1), []).append(int(m.group(2)))
    out = set()
    for letters, found in by.items():
        capitals = letters.isupper() and len(letters) >= 2
        run = [found[0]]
        for n in found[1:]:
            if 0 < n - run[-1] <= (3 if capitals else 1):
                run.append(n)
        if len(run) >= (2 if capitals else 3):
            out.add(letters)
    return out


_POINTED_AT = re.compile(r"(?i)\b(?:see|refer(?:\s+to)?|under|of|in|to|per|for|with|and|or|clause|criteri(?:a|on)|at|from|against|by|sl|no)\W{0,2}$")


def row_marks(text: str, letters: set[str] | None = None) -> list[int]:
    """Where the rows of a table begin whose numbers carry letters ('PQ 4', 'EC-5', 'Cr. 6'). ``letters``: known from the whole
    document, when the piece of text shows one number only. A number stands at the start of a line, or closes one ('... years. PQ 3')."""
    out: list[int] = []
    for name in letters if letters is not None else row_letters(text):
        last = 0
        for m in re.finditer(rf"(?<![A-Za-z0-9]){re.escape(name)}[ \t]*[-./#]?[ \t]*(\d{{1,2}})[.):]?(?=\s|$)", text):
            line = text[text.rfind("\n", 0, m.start()) + 1:m.start()]
            alone = not line.strip() or name.isupper() and len(name) >= 2 and re.match(r"[ \t]*(?:\n|$)|[ \t]{2,}|[ \t]*\|", text[m.end():]) and not _POINTED_AT.search(line)
            if alone and last < int(m.group(1)) <= last + (99 if not last else 6):
                out.append(m.start())
                last = int(m.group(1))
    return sorted(out)


def within_its_row(text: str, passage: str, letters: set[str] | None = None) -> str:
    """A passage never runs over the number of the next row of its table."""
    at = text.find(passage)
    stop = next((m for m in sorted({*row_marks(text), *row_marks(text, letters or set())}) if at >= 0 and at + 12 < m < at + len(passage)), None)
    return passage if stop is None else text[at:stop].rstrip()


_OR_BETWEEN = re.compile(r"(?is)^[^.]{0,140}?\bor\b[\s;,:]*(?:\(?\w{1,4}[.)]|[-\u2022\uf0b7])?\s*$")
_OPENS_LIST = re.compile(r"[:\-\u2013]\s*(?:\(?\w{1,4}[.)]|[-\u2022\uf0b7])?\s*$")


def one_row_per_choice(rows: list[dict], group: list[Clause]) -> list[dict]:
    """'... must have completed: 1. three works of 40%; or 2. two works of 50%; or 3. one work of 80%' returned as three rows: read apart
    each would be asked, read together without the 'or' all three. They are one row again, from the sentence before them to the last."""
    at: list[tuple[Clause, int, int, int]] = []
    for k, r in enumerate(rows):
        text, src = _passage(r, group, [str(x["start"]) for x in rows if x is not r and x.get("start") and x["start"] != r.get("start")])
        if text and src is not None and src.text.count(text) == 1:
            at.append((src, src.text.index(text), src.text.index(text) + len(text), k))
    gone: set[int] = set()
    out = [dict(r) for r in rows]
    for c in {id(x[0]): x[0] for x in at}.values():
        mine = sorted((a, b, k) for src, a, b, k in at if src is c)
        chain: list[tuple[int, int, int]] = []
        for n, this in enumerate([*mine, None]):
            if this and chain and (this[0] >= chain[-1][1] and _OR_BETWEEN.match(c.text[chain[-1][1]:this[0]]) or this[0] < chain[-1][1] and _OR_END.search(re.sub(r"\(?\w{1,4}[.)]\s*$", "", c.text[chain[-1][0]:this[0]]))):
                chain.append(this)
                continue
            if len(chain) >= 2:
                first, stop = chain[0][0], sentence_end(c.text, max(b for _, b, _ in chain))
                before = c.text[:first]
                if _OPENS_LIST.search(before):  # the sentence that opens the list, back to the end of the one before it
                    ends = [m.end() for m in re.finditer(r"(?<!\bRs)(?<!\bNo)(?<!\bi\.e)(?<!\be)[.;]\s+(?=[A-Z])|\n\s*\n", before[:-1])]
                    first = max([0, *[e for e in ends if first - e >= 12]])
                whole = c.text[first:stop]
                words = _WORD.findall(whole)
                keep = out[chain[0][2]]
                keep.update(start=" ".join(words[:12]), end=" ".join(words[-12:]), title=re.sub(r"(?i)\W*\b(?:option|alternative|choice)\s*\w{0,3}$", "", str(keep.get("title") or "")) or keep.get("title"))
                keep["whole_choice"] = whole
                gone |= {k for _, _, k in chain[1:]}
            chain = [this] if this else []
    return [r for k, r in enumerate(out) if k not in gone]


_GOES_ON = re.compile(r"(?i)[\s;,.]*(?:and\s*/\s*)?\bor\b")


def _last_choice(text: str, words: list, end: tuple[int, int], ends: list, borders: list[int]) -> tuple[int, int]:
    """'three works of 40% of the estimated cost; or two works of 50% of the estimated cost; or one ...': the words given as the
    end are printed after every choice. While 'or' follows and they come again before the next row, the passage goes on."""
    while _GOES_ON.match(text, words[end[1]][2]):
        after = next((e for e in ends if e[0] > end[1]), None)
        if after is None or any(end[1] < b <= after[1] for b in borders) or words[after[1]][2] - words[end[1]][2] > 400:
            break
        end = after
    return end


_RUNS_ON = r"(?:[(,/&]|\b(?:of|the|in|to|and|or|for|by|with|an?|as|per|from|than|on|at|any|each|if|e\.g|i\.e|viz)\.?)\s*$"
_GOES_ON_BEFORE = re.compile(rf"(?i)(?:{_RUNS_ON}|\b(?:is|are|be|not|shall|must|should|will)\s*$)")
_MARK_BEFORE = re.compile(r"(?:(?:^|(?<=[\s;:|.]))(?:\(?\w{1,4}[.)]|[-*|\u2013\u2022\u25aa\u25cf\u27a2\u2713\uf000-\uf0ff])|(?:^|(?<=\n))[^\S\n]*o(?=[^\S\n]))\s*$")
_ITEM_OVER = re.compile(r"(?i)(?:^|[;:|.\n]|[;.\n]\s*(?:and|or))[^\S\n]*\n?[^\S\n]*$")
_SAYS_MUST = re.compile(r"(?i)\b(?:shall|must|should|has\s+to|have\s+to|is|are)\b")


def _can_begin(text: str, at: int) -> bool:
    """Whether a condition can begin at this word. Yes where an item starts - a new line, a list mark, behind ';', ':', '|', a full stop or
    '; and' - whatever its first letter, unless the words before run on into it ('each of' + new line + 'the members'). Yes at a capital or a
    number in the middle of a line, unless they run on. Words that run on are overruled only by a whole sentence: '... as per' + new line +
    'The firm should own a depot'."""
    before = text[max(0, at - 40):at]
    mark = _MARK_BEFORE.search(before)
    bare = before[:mark.start()] if mark else before
    starts = bool(mark or _ITEM_OVER.search(before))
    small = text[at:at + 1].islower()
    if starts and not re.search(rf"(?i){_RUNS_ON}", bare) or re.search(r"(?i)[;.\n]\s*(?:and|or)\s*$", bare):
        return True
    if not small and not _GOES_ON_BEFORE.search(before):
        return True
    return not small and (starts or before.rstrip().endswith("(")) and bool(_SAYS_MUST.search(text[at:at + 60]))


_SMALL_WORDS = frozenset("a an the this that of in on at to by for from with as is are be was were has have had must shall should will may can and or any all "
                         "each its their his her they it he she not no".split())
_INTO_IT = re.compile(r"(?i)(?:\(|\b(?:of|the|in|to|for|by|with|an?|as|per|from|than|on|at|any|each|if))\s*$")


def _same_words(want: list[str], found: list[str]) -> bool:
    """One word misread, not another word: 'duratoin' for 'duration', 'owns' for 'own', or one small word for another ('has', 'have').
    'validity' is no misreading of 'rejection', nor one number of another."""
    return all(a == b or a in _SMALL_WORDS and b in _SMALL_WORDS or not (a[:1].isdigit() or b[:1].isdigit())
               and difflib.SequenceMatcher(None, a, b).ratio() >= 0.7 for a, b in zip(want, found))


def _inside_a_sentence(text: str, at: int) -> bool:
    """Words that run on into it ('each of the members', 'a copy of' + new line + 'Tender Sheet signed ...'), unless a whole sentence begins
    there; or a small connecting word right behind a word ('must submit an earnest money deposit', 'agrees that the firm'). 'and', 'or' and a comma stand between two
    conditions of a list as well: they say nothing."""
    before = text[max(0, at - 40):at]
    if _INTO_IT.search(before):
        return text[at:at + 1].islower() or not _SAYS_MUST.search(text[at:at + 60])
    return bool(re.match(r"(?:an?|the|that|which|who|whose|to|of|in|for|by|with|on|at|from|as)\b", text[at:]) and re.search(r"[^\W\d] $", before) and not re.search(r"(?i)\b(?:and|or) $", before))


def cut_text(text: str, start: Any, end: Any, other_starts: list[str] | None = None, strict: bool = False,
             exact: bool = False) -> str | None:
    """The passage of the clause from the ``start`` words to the ``end`` words, verbatim (words compared without case and
    punctuation; one of the given words may be misread). None when the start is not there."""
    words = [(m.group(0).lower(), m.start(), m.end()) for m in _WORD.finditer(text)]
    seq = [w for w, _, _ in words]

    def places(given: Any, last: bool) -> list[tuple[int, int]]:
        want = [m.group(0).lower() for m in _WORD.finditer(str(given or ""))]
        want = want[-12:] if last else want[:12]
        if not want:
            return []
        for miss in ((0,) if exact or len(want) < 4 else (0, 1)):
            hits = [(i, i + len(want) - 1) for i in range(len(seq) - len(want) + 1)
                    if sum(a != b for a, b in zip(want, seq[i:i + len(want)])) <= miss]
            if hits:
                return hits
        return []

    starts, ends = places(start, False), places(end, True)
    if not starts:
        return None
    # rows of a table often open with the same words: of all start / end pairs the shortest passage is the row meant
    # where the other rows of the clause begin. With one word misread, 'The validity of the bid' of another clause is found in '... shall
    # result in the rejection of the bid', and the sentence would be cut there: such a place counts when the word looks like the one given,
    # or where a row can begin
    borders = sorted(i for o in other_starts or [] for i, k in places(o, False)
                     for want in [[m.group(0).lower() for m in _WORD.finditer(str(o or ""))][:12]]
                     if want == seq[i:k + 1] or _can_begin(text, words[i][1]) or _same_words(want, seq[i:k + 1]) and not _inside_a_sentence(text, words[i][1]))
    spans = [(next(e for e in ends if e[1] >= st[1] and e[0] >= st[0]), st) for st in starts
             if any(e[1] >= st[1] and e[0] >= st[0] for e in ends)]
    spans = [(e, st) for e, st in spans if not any(st[1] < b <= e[1] for b in borders)]  # never across another row
    spans = [(_last_choice(text, words, e, ends, borders), st) for e, st in spans]
    if not spans and strict:
        return None
    if not spans:  # the end was misquoted: to the next row or numbered item, else the end of the clause (a page of it at most)
        at = starts[0]
        lo = words[at[0]][1]
        hi = next((words[b][1] for b in borders if b > at[1]), len(text))
        item = _NEXT_ITEM.search(text, words[at[1]][2])
        hi = min(hi, item.start() if item else hi)
        return within_its_row(text, re.sub(r"\s*(?:(?<![\d.,])\d{1,2}[.)]?)?\s*$", "", text[lo:hi]) if hi - lo <= 1500 else text[lo:lo + 1500].rsplit(" ", 1)[0])
    b, a = min(spans, key=lambda x: x[0][1] - x[1][0])
    stop = _bracket_end(text, words[a[0]][1], sentence_end(text, words[b[1]][2]))
    tail = text[stop:stop + 2]
    return within_its_row(text, text[sentence_start(text, words[a[0]][1]):stop] + (re.match(r"[.;)%]*", tail).group(0)))


_STRONG = re.compile(r"(?i)\b(?:must|shall|should|minimum|at\s+least|not\s+less\s+than|has\s+to|have\s+to|valid|not\s+be(?:en)?)\b")


def printed_on(passage: str, file: str, pages: list[int], page_text: dict[tuple[str, int], str]) -> list[int]:
    """The page(s) of the clause where the opening and the end of a passage are printed; [] when not found."""
    flat = lambda t: re.sub(r"[^a-z0-9]+", "", str(t).lower())  # noqa: E731
    whole = flat(passage)
    head, tail = whole[:30], whole[-30:]
    first = next((n for n in pages if head and head in flat(page_text.get((file, n), ""))), None)
    if first is None:
        return []
    last = next((n for n in pages if n >= first and tail in flat(page_text.get((file, n), ""))), first)
    return list(range(first, last + 1)) if last - first <= 1 else [first]


def lead_in(text: str) -> str:
    """The sentence that announces the list of a clause ('... to be disqualified if they have:'); '' when it announces none."""
    m = re.match(r"(?s)\s*(.{20,400}?):\s", text)
    return _one_line(m.group(1)).strip() + ":" if m and not re.search(r"[.;]\s+[A-Z(]", m.group(1)[8:]) else ""


def _without_mark(text: str, start: int, end: int, marks: list[int]) -> str:
    """One row's share of a stretch. The tail of a sentence is given from the start of its sentence ('..., and one of them shall still
    be in use' says nothing alone); the number of a row and a name of one line under it are no text of a condition."""
    if start in marks:
        lines = text[start:end].split("\n", 1)
        return lines[1] if len(lines) > 1 else ""
    at = start + len(re.match(r"[\s,;]*", text[start:end]).group(0))
    if at < end and text[at].islower():
        row = max((m for m in marks if m <= at), default=0)
        ends = [m.end() for m in re.finditer(r"(?<!\bRs)(?<!\bNo)(?<!\bSr)(?<!\bM/s)[.;!?]\s+(?=[A-Z])", text[row:at])]
        begin = row + (ends[-1] if ends else 0)
        cells = [m.end() for m in re.finditer(r"\n(?=[A-Z])", text[begin:at]) if _PARTY.search(text[begin + m.end():at][:60])]
        return text[begin + (cells[-1] if cells else 0):end]  # the row's number and name stand on lines before the sentence
    return text[start:end]


def own_share(text: str, row: dict, letters: set[str] | None = None) -> str:
    """Of a clause that holds several rows of a table, the one the row was read from: by its number, else by most common words."""
    marks = sorted({*row_marks(text), *row_marks(text, letters or set())})
    if not marks:
        return text
    parts = [text[a:b] for a, b in zip([0, *marks], [*marks, len(text)]) if text[a:b].strip()]
    said = re.sub(r"[^a-z0-9]", "", str(row.get("rfp_sl_no") or "").lower())
    named = [p for p in parts if said and re.sub(r"[^a-z0-9]", "", p.strip()[:8].lower()).startswith(said)]
    want = set(re.findall(r"[a-z]{4,}", " ".join(str(row.get(k) or "") for k in ("title", "start", "end")).lower()))
    return (named or [max(parts, key=lambda p: len(want & set(re.findall(r"[a-z]{4,}", p.lower()))))])[0]


def left_out(text: str, passages: list[str], heading: str = "", letters: set[str] | None = None) -> list[str]:
    """The stretches of a clause that no row took and that still state a condition (60+ characters with an obligation, or a
    fact the bidder declares about itself)."""
    rest = [text]
    for p in passages:
        rest = [piece for part in rest for piece in (part.split(p, 1) if p in part else [part])]
    marks = sorted({*row_marks(text), *row_marks(text, letters or set())})
    if marks:  # a table: what is left of one row never joins the number and the name of the next
        rest = [_without_mark(text, a, b, marks) for piece in rest for at in [text.find(piece)] if at >= 0
                for a, b in zip([at, *[m for m in marks if at < m < at + len(piece)]], [*[m for m in marks if at < m < at + len(piece)], at + len(piece)])]
    lead = lead_in(text) or heading
    return [r.strip() for r in rest if len(_one_line(r)) >= 25 and lead and refused_for_record(f"{lead} {r}") or len(_one_line(r)) >= 60 and _STRONG.search(r) and _PARTY_OR_THING.search(r)
            or len(_one_line(r)) >= 20 and _ITEM_TEXT.match(r) and under_duty(lead, r)
            or len(_one_line(r)) >= 25 and (bid_by_wording(r) or _WHO_MAY_NOT.search(r))]  # 'any attempt to influence ... may result in the rejection of the bid'


_PARTY_OR_THING = re.compile(_PARTY.pattern[:-3] + r"|solution|system|software|product|data\s+cent(?:re|er)|experience|turnover|credentials)\b", re.I)


def first_sentences(text: str, limit: int = 240) -> str:
    """The opening of a passage as its quote: whole sentences up to the limit, else cut at a word."""
    t = _one_line(text)
    if len(t) <= limit:
        return t
    stop = max((m.end() for m in re.finditer(r"[.;:](?=\s)", t[:limit])), default=0)
    return t[:stop].strip() if stop >= 60 else t[:limit].rsplit(" ", 1)[0]


def _one_line(text: Any) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _call(gw: Gateway, cfg: Settings, purpose: str, system: str, user: str, max_tokens: int, think: bool = False) -> dict | None:
    """The answer, or None (server error, cut off, no JSON): the caller asks again or says so with ``note_gap``."""
    try:
        model_name = RUBRIC_STRONG_MODEL
        res = gw.chat(purpose=purpose, section="harvest", model=model_name, max_tokens=max_tokens, temperature=0.0,
                      think=think, json_mode=True,
                      messages=[{"role": "system", "content": system}, {"role": "user", "content": user}])
    except GatewayError:
        return None
    if res.finish_reason == "length" or not (res.content or "").strip():
        return None
    try:
        return parse_json_lenient(res.content)
    except ValueError:
        return None



_SPEC_STD_LINE = re.compile(
    r"(?i)\b(?:iec\s*[-]?\s*\d{4,5}(?:-\d+){0,2}|en\s+iso\s*\d{4,5}|"
    r"iso\s*[-]?\s*(?:13485|9001|27001|14001|20000|45001)\b|cdsco\b|us-?fda\b|"
    r"ce\s+(?:certif\w*|mark\w*|approv\w*)|bis\s+(?:certif\w*|licen[cs]e|mark|is\s*\d)|"
    r"\bis\s*[:\-]?\s*\d{4,5}\b|rohs\b|epeat\b|energy\s+star\b|"
    r"masimo\b|nellcor\b|proven\s+technology|type\s+approval\s+certificate)\b"
)


def _spec_standard_clauses(pages: list[dict], existing: list[Clause]) -> list[Clause]:
    """W3-F2: capture terse product/technology standard lines (IEC/ISO/EN/CDSCO/USFDA/BIS/RoHS/make-model)
    on Technical Specification pages that lack numbered clauses or '_PARTY' words."""
    covered_snippets = {re.sub(r"\s+", " ", c.text).lower() for c in existing}
    extra: list[Clause] = []
    seen_key: set[tuple[str, int, str]] = set()
    for p in pages:
        txt = p.get("text") or ""
        if not _SPEC_STD_LINE.search(txt):
            continue
        lines = txt.splitlines()
        for i, ln in enumerate(lines):
            m = _SPEC_STD_LINE.search(ln)
            if not m:
                continue
            std_tok = re.sub(r"\s+", "", m.group(0).lower())
            skey = (p["file"], p["page"], std_tok)
            if skey in seen_key:
                continue
            block = "\n".join(x.strip() for x in lines[max(0, i - 1):min(len(lines), i + 3)] if x.strip())
            if len(block) < 25:
                continue
            norm_b = re.sub(r"\s+", " ", block).lower()
            if any(norm_b[:60] in cov for cov in covered_snippets):
                continue
            seen_key.add(skey)
            extra.append(Clause(
                id=f"SPEC-p.{p['page']}.{len(extra) + 1}",
                file=p["file"],
                pages=[p["page"]],
                text=block[:1200],
                heading="Technical Specification Standard",
                group_id=100000 + len(extra),
            ))
            if len(extra) >= 20:
                return extra
    return extra


def harvest(pages: list[dict], gw: Gateway, cfg: Settings, skip_pages: set[tuple[str, int]] | None = None) -> Harvest:
    from .prompt import SCHEMA_V2

    h = Harvest()
    toc_keys, form_keys = non_rule_page_keys(pages)
    drop_keys = toc_keys | form_keys
    clean_pages = [p for p in pages if (p.get('file', ''), p.get('page', 0)) not in drop_keys]
    clauses = segment(clean_pages or pages)
    announced = {c.group_id: c.announced for c in clauses if c.announced}
    h.clauses = len(clauses)
    cands = [c for c in candidates(clauses)
             if not (skip_pages and all((c.file, pg) in skip_pages for pg in c.pages))]  # the PQ table is read already
    spec_cands = _spec_standard_clauses(clean_pages or pages, cands)
    if spec_cands:
        clauses.extend(spec_cands)
        cands.extend(spec_cands)
    # the letters and forms left out as samples still hold what the bidder declares about itself
    forms = [p for p in pages if (p.get('file', ''), p.get('page', 0)) in form_keys]
    declared = [Clause(c.id, c.file, c.pages, c.text, c.heading, group_id=200000 + k) for k, c in enumerate(segment(forms))
                if len(c.text) <= MAX_CLAUSE_CHARS and _DECLARED_FACT.search(c.text) and re.search(r"(?i)\b(?:i\s*/\s*we|we|i|us|me|our|my)\b", c.text)
                and not re.search(r"(?i)\b(?:guarantor|surety|the\s+bank)\b", c.text)]
    clauses.extend(declared)
    cands.extend(declared)
    cands = [u for c in cands for u in units(c) if len(u.text) >= 12 and refused_under(u.announced or u.heading, u.text) or u.heading == c.heading and (under_duty(u.heading, u.text) or _BANS.search(lead_in(u.text))) or len(u.text) >= 25 and (_OBLIGATION.search(u.text) or _DECLARED_FACT.search(u.text) or linked_to_consultant(u.text) or clean_record(u.text) or refused_under(u.announced or u.heading, u.text))]
    h.candidates = len(cands)
    budget = [MAX_HARVEST_CALLS]
    budget_lock = threading.Lock()

    def take() -> bool:
        with budget_lock:
            if budget[0] <= 0:
                return False
            budget[0] -= 1
            h.calls += 1
            return True

    batches = [cands[i:i + CLASSIFY_BATCH] for i in range(0, len(cands), CLASSIFY_BATCH)]

    def classify(batch: list[Clause], retry: bool = True) -> None:
        if not take():
            h.skipped_for_budget += len(batch)
            return
        # clauses are numbered by position: a clause id such as '3.10' read back as the JSON number 3.1, or two
        # sections both numbering a clause '2.1', would otherwise lose the answer
        listing = "\n".join(f"C{k + 1}: {('(' + c.heading + ') ') if c.heading else ''}"
                            f"{_one_line(c.text)[:UNIT_CHARS + 100]}" for k, c in enumerate(batch))
        ans = _call(gw, cfg, "rubric_harvest_classify", CLASSIFY_SYSTEM, CLASSIFY_RULES + listing, 2500) or {}
        for n, st in stage_answers(ans, len(batch), [c.id for c in batch]).items():
            batch[n - 1].stage = st
        missed = [c for c in batch if not c.stage]
        if retry and missed:  # numbers left out of the answer are asked again, once; a failed call in two smaller questions
            half = len(missed) // 2 if len(missed) > len(batch) / 2 and len(batch) > 4 else len(missed)
            for part in (missed[:half], missed[half:]):
                if part:
                    classify(part, retry=False)

    with cf.ThreadPoolExecutor(4) as ex:
        list(ex.map(classify, batches))
    # a borderline clause is answered differently next to other clauses: those with bid wording that went elsewhere are asked
    # once more among themselves; the stage check that follows still removes what is no bid condition
    look = [c for c in cands if needs_second_look(c)]
    first = {id(c): c.stage for c in look}
    again_unanswered = 0
    for c in look:
        c.stage = ""
    with cf.ThreadPoolExecutor(4) as ex:
        list(ex.map(classify, [look[i:i + CLASSIFY_BATCH] for i in range(0, len(look), CLASSIFY_BATCH)]))
    for c in look:
        if c.stage == "bid":
            h.second_look += 1
        else:
            again_unanswered += not c.stage
            c.stage = first[id(c)] or c.stage
    note_gap(gw, "rubric_harvest_second_look", again_unanswered)
    note_gap(gw, "rubric_harvest_classify", sum(not c.stage for c in cands))
    for c in cands:  # wording that by the stage definition is a bid condition (a wrong declaration / such conduct rejects the bid)
        if c.stage in ("submission", "none", "later_stage", "") and (bid_by_wording(c.text) or refused_under(c.heading, c.text) or refused_under(announced.get(c.group_id, ""), c.text)):
            c.stage = "bid"
    for c in cands:  # never lost silently: a clause no answer covered is read as a bid condition when it has bid wording
        if not c.stage:  # (the stage check that follows decides)
            h.unanswered += 1
            if _BID_CUE.search(c.text) or _KEY_SENTENCE.search(c.text):
                c.stage = "bid"
        h.by_stage[c.stage or "unclassified"] = h.by_stage.get(c.stage or "unclassified", 0) + 1
    chosen = join_units([c for c in cands if c.stage in EXTRACT_STAGES])
    bds_entries = extract_bds_entries(clean_pages or pages)
    if bds_entries:
        enrich_clauses(chosen, bds_entries)

    base_names = {p["file"] for p in pages if p.get("doc_role") != "notice"}
    by_group: dict[tuple[str, int], list[Clause]] = {}
    for c in clauses:
        by_group.setdefault((c.file, c.group_id), []).append(c)
    certified: set[tuple[str, int]] = set()
    fields = [(c.file, c.group_id) for c in clauses if c.id == PORTAL_FIELD]
    for key in dict.fromkeys([(c.file, c.group_id) for c in chosen if c.stage == "bid"] + fields):
        pieces = by_group.get(key) or []
        if not pieces:
            continue
        whole_form = Clause(pieces[0].id, pieces[0].file, pieces[0].pages, "\n".join(x.text for x in pieces), pieces[0].heading, "bid", key[1])
        if whole_form.id == PORTAL_FIELD:
            value = _one_line(whole_form.text.split("\n", 1)[1])
            r = {"rfp_sl_no": PORTAL_FIELD, "title": first_sentences(value, 80), "requirement": value, "source_quote": value, "stage": "bid", "harvested": True,
                 "category": "experience_similar_works" if re.search(r"(?i)\bexperience\b", value) else "other"}
        elif is_certificate(whole_form):
            r = certificate_row(whole_form)
        else:
            continue
        texts = {(p["file"], p["page"]): p.get("text") or "" for p in pages}
        pgs = printed_on(certified_text(whole_form.text), key[0], sorted(set(whole_form.pages)), texts) or whole_form.pages[:1]
        label = f"p.{pgs[0]}" if len(pgs) == 1 else f"p.{pgs[0]}-{pgs[-1]}"
        if key[0] not in base_names or len(base_names) > 1:
            label, r["source_file"] = f"{key[0]} {label}", key[0]
        r.update(rfp_page=label, clause_text=whole_form.text.strip()[:FULL_CLAUSE_CHARS])
        h.rows.append(r)
        certified.add(key)
        h.certificates += bool(r.get("signed_form"))
    chosen = [c for c in chosen if (c.file, c.group_id) not in certified]

    def grouped(items: list[Clause]) -> list[list[Clause]]:
        out: list[list[Clause]] = []
        size = 0
        for c in items:
            if not out or size + len(c.text) > EXTRACT_BATCH_CHARS:
                out.append([])
                size = 0
            out[-1].append(c)
            size += len(c.text)
        return out

    # bid conditions are read apart from submission / price rules, so a batch of formalities never drowns one. A short
    # tender whose clauses fit one question stays one question; otherwise the rules only need a name (``name_rules``)
    short = sum(len(c.text) for c in chosen) <= EXTRACT_BATCH_CHARS
    groups = grouped(chosen if short else [c for c in chosen if c.stage == "bid"])
    rules = [] if short else [c for c in chosen if c.stage != "bid"]
    read_from: set[int] = set()  # clauses a row came from
    not_asked: set[int] = set()  # no question was left for them
    unread: dict[int, Clause] = {}  # clauses whose question got no answer; asked again and answered, they are none
    covered: dict[int, list[str]] = {}  # the passages taken from each clause

    base_files = {p["file"] for p in pages if p.get("doc_role") != "notice"}
    whole: dict[tuple[str, int], list[Clause]] = {}  # contiguous pieces of ONE clause instance (never cross-section)
    for c in clauses:
        whole.setdefault((c.file, c.group_id), []).append(c)

    page_text = {(p["file"], p["page"]): p.get("text") or "" for p in pages}
    furniture = page_furniture(pages)
    letters = {f: {x for x in row_letters("\n".join(p.get("text") or "" for p in pages if p["file"] == f)) if x.isupper() and len(x) >= 2} | set() for f in {p["file"] for p in pages}}

    def full_clause(c: Clause) -> tuple[str, list[int]]:
        parts = whole.get((c.file, c.group_id)) or [c]
        pages = sorted({pg for x in parts for pg in x.pages})
        return "\n".join(x.text.strip() for x in parts)[:FULL_CLAUSE_CHARS], pages

    def extract(group: list[Clause], retry: bool = True) -> list[dict]:
        if not take():
            h.skipped_for_budget += len(group)
            unread.update({id(c): c for c in group})
            not_asked.update(id(c) for c in group)
            return []
        listing = "\n\n".join(f"[{c.id} | {c.file} p.{c.pages[0]} | stage: {c.stage}]"
                              f"{(' (' + c.heading + ')') if c.heading else ''}\n{c.text.strip()}" for c in group)
        ans = _call(gw, cfg, "rubric_harvest_extract", SYSTEM, EXTRACT_RULES + SCHEMA_V2 + "\n\nCLAUSES:\n" + listing
                    + '\n\nReturn {"pq_criteria": [...]}.', 9000)
        if ans is None:
            if retry and len(group) > 1:
                half = len(group) // 2
                return extract(group[:half], retry=False) + extract(group[half:], retry=False)
            unread.update({id(c): c for c in group})
            return []
        for c in group:
            unread.pop(id(c), None)
        rows = [r for r in ans.get("pq_criteria") or [] if isinstance(r, dict)]
        rows = one_row_per_choice(one_row_per_list(rows, group), group)
        ids = {c.id for c in group}
        for r in rows:
            r["harvested"] = True
            if not re.search(r"[A-Za-z]{2}", str(r.get("title") or "")):  # empty, or a mark ('10') taken for the name
                r["title"] = first_sentences(str(r.get("start") or r.get("requirement") or ""), 70)
            if str(r.get("rfp_sl_no") or "") not in ids and len(group) == 1:
                r["rfp_sl_no"] = group[0].id
            passage, src = _passage(r, group, [str(x['start']) for x in rows if x is not r and x.get('start') and x['start'] != r.get('start')])
            choice = r.pop("whole_choice", None)
            if choice:
                src = next((c for c in group if choice in c.text), src)
                passage = choice if src is not None and choice in src.text else passage
            if passage and src is not None:
                passage = within_its_row(src.text, passage, letters.get(src.file))
            if passage:
                passage = with_its_list(passage, src.text, [str(x["start"]) for x in rows if x is not r and x.get("start")])
                covered.setdefault(id(src), []).append(passage)
                passage = strip_signature(without_furniture(passage, furniture.get(src.file)))
                r["requirement"] = _one_line(passage)
                r["source_quote"] = first_sentences(passage)
            src = src or _source_clause(r, group)
            if not r.get("requirement") and src is not None and sum(x.get("rfp_sl_no") == r.get("rfp_sl_no") for x in rows) == 1:
                r["requirement"] = _one_line(own_share(src.text, r, letters.get(src.file)))[:1500]  # the ends were misquoted: the clause itself
                r["source_quote"] = first_sentences(src.text)
            if src is not None:  # the verbatim clause the row was read from (all its pieces), as evidence
                read_from.add(id(src))
                if announced.get(src.group_id):
                    r["_announced"] = announced[src.group_id]
                if src.heading:
                    r["section_heading"] = src.heading[:110]
                    r["_lead"] = src.heading
                    if only_by_its_lead(src):
                        r["_by_lead"] = True
                r["clause_text"], pgs = full_clause(src)
                # W3-C: cite pgs[0] alone if the clause spans 2 pages only because a short tail wrapped
                if len(pgs) == 2 and len(src.pages) == 1:
                    pgs = [src.pages[0]]
                if len(pgs) > 1 and passage:  # the page the passage itself is printed on, not the span of its clause
                    pgs = printed_on(passage, src.file, pgs, page_text) or pgs
                label = f"p.{pgs[0]}" if len(pgs) == 1 else f"p.{pgs[0]}-{pgs[-1]}"
                if src.file not in base_files or len(base_files) > 1:  # page 1 of which file? a notice cites its own
                    label = f"{src.file} {label}"
                    r["source_file"] = src.file
                r["rfp_page"] = label
        for r in rows:
            r.pop("start", None)
            r.pop("end", None)
        return _combine_parts([r for r in rows if str(r.get("requirement") or "").strip()])

    def name_rules(batch: list[Clause]) -> list[dict]:
        """Submission / price / later-stage rules: nothing in them is judged, so the clause itself is the row and the
        model only names it (or says that it holds no rule for bidders)."""
        listing = "\n".join(f"{k + 1}. {('(' + c.heading[:80] + ') ') if c.heading else ''}{_one_line(c.text)[:400]}" for k, c in enumerate(batch))
        ans = (_call(gw, cfg, "rubric_harvest_name", CLASSIFY_SYSTEM, NAME_RULES + listing, 1500) or {}) if take() else {}
        if not ans:
            note_gap(gw, "rubric_harvest_name", len(batch))
        names = ans.get("titles") if isinstance(ans.get("titles"), dict) else {}
        out = []
        for k, c in enumerate(batch):
            title = _one_line(names.get(str(k + 1)))
            text = strip_signature(c.text).strip()
            if (names and not title) or len(text) < 25:
                continue
            r = {"rfp_sl_no": c.id, "title": title or first_sentences(text, 70), "requirement": _one_line(text)[:1500],
                 "source_quote": first_sentences(text), "stage": c.stage, "category": "other", "harvested": True}
            r["clause_text"], pgs = full_clause(c)
            r["rfp_page"] = f"p.{pgs[0]}" if len(pgs) == 1 else f"p.{pgs[0]}-{pgs[-1]}"
            if c.file not in base_files or len(base_files) > 1:
                r["rfp_page"], r["source_file"] = f"{c.file} {r['rfp_page']}", c.file
            out.append(r)
        return out

    with cf.ThreadPoolExecutor(4) as ex:
        for rows in ex.map(extract, groups):
            h.rows.extend(rows)
        # a bid clause that gave no row, and a condition left out of the rows of its clause, are read once more
        skipped = [c for c in chosen if c.stage == "bid" and id(c) not in read_from]
        skipped += [Clause(c.id, c.file, c.pages, gap, lead_in(c.text) or c.heading or _one_line(c.text)[:90], c.stage, c.group_id, announced=c.announced)
                    for c in chosen if c.stage == "bid" and id(c) in covered for gap in left_out(c.text, covered[id(c)], c.heading, letters.get(c.file))]
        h.asked_again = len(skipped)
        for rows in ex.map(lambda g: extract(g, retry=False), [skipped[i:i + 5] for i in range(0, len(skipped), 5)]):
            h.rows.extend(rows)
        # still no row for a clause called bid: its own text is the row (never lost silently); the stage check decides
        got = {str(r.get("clause_text") or "")[:400] for r in h.rows if r.get("stage") == "bid"}
        taken = " ".join(re.sub(r"\W+", " ", str(r.get("requirement") or "")).lower() for r in h.rows)
        for c in skipped:  # a fact the bidder declares, left out of its clause's rows twice: its own sentence is the row
            if id(c) in read_from or any(c is x for x in chosen):
                continue
            by_lead = not clean_record(c.text) and refused_under(c.announced or c.heading, c.text)
            announced = [re.sub(r"^\W*(?:and\s*/?\s*or|and|or)?[\s;,]*", "", c.text)] if by_lead or refused_for_record(c.text) else []
            if not announced and _ITEM_TEXT.match(c.text) and under_duty(c.heading, c.text):
                announced = [f"{c.heading} {c.text}"]  # its duty stands in the introduction: the two are the condition
            for fact in announced or [x for x in _SENTENCE.split(c.text) if len(_one_line(x)) >= 25 and (_DECLARED_FACT.search(x) or clean_record(x) or conduct_rule(x) or _DISQUALIFIES.search(x) or _WHO_MAY_NOT.search(x) or eligibility_rule(x, f"{c.heading} {c.announced}"))]:
                if re.sub(r"\W+", " ", fact).lower().strip() in taken:
                    continue
                label = f"p.{c.pages[0]}" if len(c.pages) == 1 else f"p.{c.pages[0]}-{c.pages[-1]}"
                row = {"rfp_sl_no": c.id, "title": first_sentences(_one_line(fact), 80), "requirement": _one_line(fact)[:1500], "source_quote": first_sentences(fact),
                       "stage": "bid", "category": "other", "harvested": True, "clause_text": full_clause(c)[0], "_lead": c.heading, "_announced": c.announced}
                if c.file not in base_files or len(base_files) > 1:
                    label, row["source_file"] = f"{c.file} {label}", c.file
                h.rows.append(dict(row, rfp_page=label))
                h.from_text += 1
        for c in chosen + [s for s in skipped if not any(s is x for x in chosen)]:  # what the bidder must have or must not be, printed among other things
            if c.stage != "bid" or id(c) in read_from or any(c is x for x in chosen) and len(_one_line(c.text)) <= 300 or _CERTIFIES.search(c.text):
                continue  # (a short clause without a row is one row as a whole: below)
            for fact in own_conditions(c.text):
                key = re.sub(r"\W+", " ", fact).lower().strip()
                if key in taken or any(key in re.sub(r"\W+", " ", str(r.get("requirement") or "")).lower() for r in h.rows):
                    continue
                pgs = printed_on(fact, c.file, sorted(set(c.pages)), page_text) or c.pages[:1]
                label = f"p.{pgs[0]}" if len(pgs) == 1 else f"p.{pgs[0]}-{pgs[-1]}"
                row = {"rfp_sl_no": c.id, "title": first_sentences(_one_line(fact), 80), "requirement": _one_line(fact), "source_quote": first_sentences(fact),
                       "stage": "bid", "category": "other", "harvested": True, "clause_text": full_clause(c)[0], "_lead": c.heading, "_announced": c.announced}
                if c.file not in base_files or len(base_files) > 1:
                    label, row["source_file"] = f"{c.file} {label}", c.file
                h.rows.append(dict(row, rfp_page=label))
                h.from_text += 1
        for c in chosen:
            if c.stage != "bid" or id(c) in read_from:
                continue
            body = certified_text(c.text)
            whole_text, pgs = full_clause(c)
            record = clean_record(c.text) or refused_under(c.announced or c.heading, c.text)
            duty = under_duty(c.heading, c.text)
            if duty and not record:  # its duty stands in the introduction: the two are the condition
                body = f"{c.heading} {body}"
            worded = [x for x in _SENTENCE.split(c.text) if _DISQUALIFIES.search(x) or _PARTY_REJECTED.search(x) or linked_to_consultant(x) or _WHO_MAY_NOT.search(x)]
            if worded and not record and not _CERTIFIES.search(c.text):
                body = " ".join(worded)  # the sentence that decides who is refused, not the paragraph it stands in
            if not (record or duty or _CERTIFIES.search(c.text) or _KEY_SENTENCE.search(c.text) or _PARTY.search(c.text)) or \
                    re.search(r"(?i)\bcompliance\s*\(?\s*(?:yes|y)\s*/\s*(?:no|n)\b|\bspecification\s+item\b", c.text):
                continue  # a line of a product specification
            if not (record or bid_by_wording(c.text) or _CERTIFIES.search(c.text)) and re.search(r"(?i)\bdear\s+sir|\bletter\s*-?\s*head", c.text):
                continue  # the address block of a form whose text is another piece
            if re.search(r"(?i)\bcover(?:ing)?\s+letter\b|\bbid\s+letter\b|\b(?:letter|form)\s+of\s+(?:bid|tender)\b", c.text.strip()[:160]) and \
                    not bid_by_wording(c.text):
                continue  # the covering letter: a formality
            if re.search(r"(?i)\bnot\s+applicable\b", c.text.strip()[:160]) or whole_text[:400] in got or len(_one_line(body)) < 40 and not record or not (record or duty or worded or _STRONG.search(body) or _CERTIFIES.search(body) or _BID_CUE.search(body)):
                continue
            label = f"p.{pgs[0]}" if len(pgs) == 1 else f"p.{pgs[0]}-{pgs[-1]}"
            row = {"rfp_sl_no": c.id, "title": first_sentences(c.heading if c.heading and _CERTIFIES.match(re.sub(r"^\W*\d*\W*", "", c.text)) else _one_line(body) if worded and not record else named_line(c.text), 80), "requirement": _one_line(body)[:1500],
                   "source_quote": first_sentences(body), "stage": "bid", "category": "other", "harvested": True, "clause_text": whole_text}
            if c.heading:
                row["section_heading"], row["_lead"] = c.heading[:110], c.heading
            if c.announced:
                row["_announced"] = c.announced
            if c.file not in base_files or len(base_files) > 1:
                label, row["source_file"] = f"{c.file} {label}", c.file
            h.rows.append(dict(row, rfp_page=label))
            h.from_text += 1
        for rows in ex.map(name_rules, [rules[i:i + CLASSIFY_BATCH] for i in range(0, len(rules), CLASSIFY_BATCH)]):
            h.rows.extend(rows)
    never = [k for k in unread if k in not_asked]
    note_gap(gw, "rubric_harvest_extract", len(never), why=LIMIT)
    note_gap(gw, "rubric_harvest_extract", len(unread) - len(never))
    everywhere = set().union(*furniture.values()) if furniture else set()
    for r in h.rows:  # also the rows whose text is the clause itself, which runs over the page break
        lines = furniture.get(str(r.get("source_file") or ""), everywhere)
        r["requirement"] = without_running_lines(str(r.get("requirement") or ""), lines)
    h.rows = split_backed_out(split_rules(split_sentence_of_grounds(split_grounds([with_its_lead(with_list_lead(r)) for r in h.rows]))))
    return h




_COMMON = {"bidder", "bidders", "shall", "should", "must", "have", "having", "with", "from", "that", "this", "which", "been",
           "will", "their", "such", "also", "more", "than", "valid", "submit", "submitted", "copy", "copies", "documents",
           "document", "proof", "required", "tender", "bids", "firm", "company", "agency", "applicant", "consultant",
           "contractor", "under", "same", "other", "least", "provide", "along", "details", "case", "where", "and", "the",
           "for", "any", "all", "not", "are", "its", "has", "per", "etc", "was", "who", "may", "can", "into", "each"}


def _words(row: dict) -> set[str]:
    """Content words of a row (common tender words left out, so two rows do not match on 'bidder shall have')."""
    text = " ".join(str(row.get(k) or "") for k in ("requirement", "source_quote", "title")).lower()
    return set(re.findall(r"[a-z][a-z0-9]{2,}", text)) - _COMMON


def _match_score(h: dict, hw: set[str], r: dict) -> float:
    """How surely a harvested row restates row r: 0 = not the same requirement."""
    rw = _words(r)
    if not hw or not rw:
        return 0.0
    small, big = min(len(hw), len(rw)), max(len(hw), len(rw))
    common = len(hw & rw)
    o_min, o_max = common / small, common / big
    same_sl = bool(_sl(h.get("rfp_sl_no"))) and _sl(h.get("rfp_sl_no")) == _sl(r.get("rfp_sl_no"))
    pages = lambda x: set(re.findall(r"\d+", str(x.get("rfp_page") or "")))  # noqa: E731
    same_page = bool(pages(h) & pages(r))
    if same_sl and small >= 3 and o_min >= 0.3:
        return 1.0 + o_min
    if small >= 4 and ((same_page and o_min >= 0.5) or (o_min >= 0.7 and o_max >= 0.25)):
        return o_min
    if 2 <= small < 4 and same_page and o_min == 1.0 and o_max >= 0.4:  # a short row stated whole on the same page
        return o_min
    return 0.0


def _sl(v: Any) -> str:
    s = re.sub(r"\s+", "", str(v or "").lower()).strip(".()")
    return re.sub(r"^(?:pq|tq|sl|clause|itb|gcc|scc|bds|nit|itt|itc|section)[-_.]*", "", s)


_PCT = re.compile(r"(\d+(?:\.\d+)?)\s*%")


def _values_of(row: dict) -> set[float]:
    from .validate import amounts_in  # noqa: PLC0415

    text = " ".join(str(row.get(k) or "") for k in ("requirement", "title", "source_quote", "clause_text"))
    return {v for v in amounts_in(text) if v >= 1000} | {float(m) for m in _PCT.findall(text)}


def _same_category(h: dict, table: list[dict]) -> dict | None:
    """A harvested row restating a requirement of the eligibility table: the table has a row of the same category
    (not 'other') for the same bidder types, and every amount / percentage the harvested row states is in those
    rows (registration documents, a debarment clause, the balance sheets behind a turnover row ...)."""
    cat = h.get("category")
    cat = cat[0] if isinstance(cat, list) and cat else cat
    if not isinstance(cat, str) or not cat.strip() or cat.strip().lower() == "other":
        return None
    def cats(r: dict) -> set[str]:
        c = r.get("category")
        return {str(x).strip().lower() for x in (c if isinstance(c, list) else [c]) if x}
    def types(r: dict) -> set[str]:
        return {str(x).strip().lower() for x in r.get("applies_to_bidder_type") or [] if str(x).strip().lower() != "all"}
    same = [r for r in table if cat.strip().lower() in cats(r) and (not types(h) or not types(r) or types(h) & types(r))]
    if not same:
        return None
    sl = _sl(h.get("rfp_sl_no"))
    def _stem(s: str) -> str:
        s0 = re.sub(r"\([a-z0-9ivx]+\)$", "", s)
        if s0 != s:
            return s0
        return s.rsplit(".", 1)[0] if "." in s else ""
    parent = _stem(sl)
    table_sls = {_sl(r.get("rfp_sl_no")) for r in table if _sl(r.get("rfp_sl_no"))}
    if parent and sl not in table_sls and any(
        _stem(t) == parent or t.startswith(parent + ".") or t.startswith(parent + "(")
        for t in table_sls
    ):
        return None  # distinct sibling clause under same parent (e.g. 5.2.3 next to 5.2.1(vii), 4.5A(c) next to 4.5A(a))
    lots = lambda r: {str(x).strip().lower() for x in (r.get('applies_to_lot') or []) if str(x).strip()}
    if lots(h):
        same = [r for r in same if not lots(r) or lots(h) == lots(r)]
        if not same:
            return None
    # Same clause number or direct parent/child of a table row of same category -> merge
    same_sls = {_sl(r.get("rfp_sl_no")) for r in same if _sl(r.get("rfp_sl_no"))}
    if sl and any(sl == t or sl.startswith(t + "(") or t.startswith(sl + "(") for t in same_sls):
        return same[0]
    vals = _values_of(h)
    have = set().union(*(_values_of(r) for r in same))
    cl = cat.strip().lower()
    # Non-empty values that are a subset of table values -> true numeric restatement
    if vals and vals <= have:
        return same[0]
    # Singular topics where table row lacks numbers (e.g. ITB stub) or restates the same single rule
    if cl in ("bid_capacity", "bid_security", "jv_consortium", "blacklisting_debarment", "conflict_of_interest", "land_border_restriction"):
        if not have or not vals or vals <= have:
            return same[0]
    # W3-F1: when vals is EMPTY, do NOT blindly swallow distinct clauses (set() <= anything is True!).
    # Only merge empty-vals rows if they are pure documentary-proof restatements (e.g. 'Audited balance sheets').
    if not vals:
        h_text = f"{h.get('title') or ''} {h.get('requirement') or ''}"
        if re.search(r"(?i)\b(?:audited\s+(?:balance\s+sheets?|accounts?|financial\s+statement)|profit\s*&?\s*loss|ca\s+certificate|documentary\s+evidence|supporting\s+document)\b", h_text) and cl in ("turnover", "net_worth", "profitability"):
            return same[0]
    return None


# what the last merge_rows call in this context merged, for the run's harvest record (analysis of the merge rules)
MERGE_NOTES: ContextVar[list[dict]] = ContextVar("harvest_merge_notes", default=[])


def merge_rows(table_rows: list[dict], harvested: list[dict]) -> tuple[list[dict], int]:
    """PQ-table rows first; a harvested row with the same clause number or the same meaning (>= 60% shared words), or
    one restating a table requirement of the same category, only adds the v2 fields the table row lacks."""
    out = [dict(r) for r in table_rows]
    dup = 0
    merged_notes: list[dict] = []
    MERGE_NOTES.set(merged_notes)
    for h in harvested:
        hw = _words(h)
        scored = [(_match_score(h, hw, r), i) for i, r in enumerate(out)]
        best = max(scored, default=(0.0, -1))
        match = out[best[1]] if best[0] > 0 else None  # the best match, not the first
        _cat_hit = None
        if match is None:  # the table already states this kind of requirement and the clause adds no new value
            match = _cat_hit = _same_category(h, [r for r in out if not r.get("harvested")])
        if match is not None:
            dup += 1
            h_note = {"rfp_sl_no": h.get("rfp_sl_no"), "title": h.get("title"), "category": h.get("category"),
                      "rfp_page": h.get("rfp_page"), "stage": h.get("stage"), "requirement": h.get("requirement"),
                      "into": match.get("rfp_sl_no"), "by_category": bool(_cat_hit)}
            merged_notes.append(h_note)
            # R-C2d: the restatement's own detail (the EMD's form, PAN beside GST, the JV shares) stays with the row
            have = re.sub(r"\s+", " ", " ".join(str(match.get(k) or "") for k in ("requirement", "clause_text"))).lower()
            req = re.sub(r"\s+", " ", str(h.get("requirement") or "")).strip()
            if req and req.lower() not in have and not any(req == pt.get("requirement") for pt in match.get("parts") or []):
                match.setdefault("parts", []).append({"title": h.get("title"), "rfp_sl_no": h.get("rfp_sl_no"),
                                                      "requirement": req, "rfp_page": h.get("rfp_page")})
            for k in ("stage", "category", "applies_to_bidder_type", "applies_to_lot", "applies_if", "personnel",
                      "equipment", "certifications", "numeric_rule", "formula", "counting_rules", "updation_rule", "clause_text"):
                if k == "clause_text" and _cat_hit is not None:
                    continue  # a category restatement is another clause: never the row's own text
                if match.get(k) in (None, "", [], {}) and h.get(k) not in (None, "", [], {}):
                    match[k] = h[k]
            continue
        out.append(dict(h, id=f"PQ-H{len(out) + 1}"))
    return out, dup


VERIFY_BATCH = 1  # one row per question: asked together, a row's stage changed with the rows around it (same stage in 549 instead of 533 of 556)
VERIFY_RULES = (
    "Each row below was taken from a tender as a bid-stage ELIGIBILITY / QUALIFICATION condition. Check each one. "
    "Answer 'bid' when the tender makes it a pass / fail condition the bidder or its bid must meet at the bid stage, "
    "checked before technical scoring or price opening: legal status, registration / licence / class, GST / PAN / EPF / "
    "ESIC / Income Tax Returns (ITR), turnover, net worth, solvency, bid capacity, similar-work experience, minimum personnel or "
    "equipment required to qualify, certifications, manufacturer / OEM authorisation, standards the offered goods "
    "must meet, not blacklisted / debarred, conflict of interest, joint venture / consortium rules, one bid per "
    "bidder, land-border or nationality restrictions, bid security / EMD, and the documents or "
    "affidavits/declarations (non-blacklisting, near relations, not an employee, police verification, bid securing declaration, "
    "tests of responsiveness, experience certificates). Otherwise give its real stage: 'submission' (how the bid is "
    "prepared, signed, DSC / Digital Signature Certificate, e-procurement portal registration, PoA undertaking, Integrity Pact "
    "formality, alternative/conditional bids, commissions/gratuities disclosure, completeness of information, paged, formatted "
    "or uploaded), 'later_stage' (scored with marks in technical "
    "evaluation - e.g. key experts' qualifications and CVs - or checked at demonstration / on request), 'post_award' "
    "(what a tender clause tells the selected bidder to do under the contract: performance security, contract clauses, obligations of "
    "the contractor / system integrator / consultant, scope of work, deliverables, warranties, approved makes / "
    "brand lists of construction materials), 'none' (not a bidder eligibility criterion: employer evaluation or "
    "award procedure like 'Employer will award to lowest responsive bidder' or 'Responsiveness determination', "
    "generic boilerplate like 'comply with bidding documents' or 'no conditional bid', information, a definition, "
    "a right of the authority to verify, visit or contact clients, an optional benefit such as purchase preference, "
    "a sentence that only says the bidder must meet the criteria listed elsewhere, "
    "or text of a bank guarantee / surety bond / agreement template).\n"
    "A certificate, declaration or undertaking that the bidder signs and encloses with its bid is judged by what it certifies: "
    "a fact or commitment about the bidder, its product, data centre, staff, projects, compliance, responsibility, "
    "intellectual property, service levels or support is 'bid', even when the promise covers the contract period. A general "
    "acceptance of the tender's terms, a no-deviation statement, a covering letter or a non-disclosure agreement is 'submission'. "
    "A row under an eligibility / qualification heading is 'bid' also when it is about the offered product or an office in the State. "
    "A clause that says the bidder has to give such an undertaking or certificate is judged the same way. "
    "A paper the tender itself calls a qualifying requirement (only bidders who signed it are eligible) is 'bid'.\n"
    "Return one compact JSON object that lists the tags (R1, R2 ... - never the clause number) under their stage, every tag exactly "
    'once: {"bid": ["R1", ..], "submission": [..], "later_stage": [..], "post_award": [..], "none": [..]}\n\nROWS:\n'
)


def _combine_parts(rows: list[dict]) -> list[dict]:
    """Rows read from ONE clause with the same category and stage are parts of one requirement (the sub-conditions
    of 'not a non-performer', the parts of a JV rule): one row, the parts' titles and texts kept in it."""
    out: list[dict] = []
    by_key: dict[tuple, dict] = {}
    for r in rows:
        cat = r.get("category")
        cat = cat[0] if isinstance(cat, list) and cat else cat
        # rows of one table are separate conditions even in one category: only parts of ONE numbered item are joined
        key = (r.get("clause_text") or None, str(cat or "").lower(), str(r.get("stage") or "bid").lower(),
               str(r.get("status") or "active").lower(), _sl(r.get("rfp_sl_no")))
        if key[0] is None or not key[1] or key[1] == "other" or key not in by_key:
            out.append(r)
            if key[0] is not None and key[1] and key[1] != "other":
                by_key[key] = r
            continue
        base = by_key[key]
        base.setdefault("parts", [{"title": base.get("title"), "requirement": base.get("requirement")}])
        base["parts"].append({"title": r.get("title"), "requirement": r.get("requirement")})
        if str(r.get("requirement") or "") and str(r.get("requirement")) not in str(base.get("requirement") or ""):
            base["requirement"] = f"{base.get('requirement') or ''} {r['requirement']}".strip()
        for lf in ("personnel", "equipment", "certifications"):
            if isinstance(r.get(lf), list) and r[lf]:
                base[lf] = (base.get(lf) if isinstance(base.get(lf), list) else []) + r[lf]
        for k in ("numeric_rule", "formula", "applies_if", "counting_rules", "updation_rule"):
            if base.get(k) in (None, "", [], {}) and r.get(k) not in (None, "", [], {}):
                base[k] = r[k]
    return out


# categories a tender states as one requirement however many clauses restate it (amount, form and exemptions of the
# bid security; the conflict-of-interest rule; the JV rule ...)
SINGLE_TOPIC = frozenset({"bid_security", "portal_registration", "conflict_of_interest",
                          "blacklisting_debarment", "land_border_restriction", "jv_consortium", "site_visit",
                          "local_presence", "bid_capacity", "equipment"})


def combine_topics(rows: list[dict], topics: frozenset = SINGLE_TOPIC, by_words: bool = True) -> tuple[list[dict], int]:
    """NEW harvested bid rows of a single-topic category (or identical title/validity topic) become one row
    (parts kept): the same requirement restated across clauses is one requirement."""
    out: list[dict] = []
    first: dict[tuple, dict] = {}
    by_title: dict[str, dict] = {}
    merged = 0
    _STUB_REF = re.compile(r"(?i)\b(?:as\s+per\s+clause|referred\s+to\s+in\s+clause|in\s+accordance\s+with\s+clause|specified\s+in\s+(?:clause|section|appendix))\b")
    _FORM_SL = re.compile(r"(?i)^\s*(?:form|format|checklist|annexure\s*[-–]?\s*t)\b")

    def _defining_score(r: dict) -> float:
        req = str(r.get("requirement") or "")
        sl = str(r.get("rfp_sl_no") or "")
        sc = 3.0 * len(_values_of(r)) + min(len(req), 1200) / 300.0
        if _STUB_REF.search(req) and len(req) < 260 and not _values_of(r):
            sc -= 5.0
        if _FORM_SL.search(sl) or _FORM_SL.search(str(r.get("title") or "")):
            sc -= 4.0
        return sc

    def _promote_defining(base: dict, r: dict) -> None:
        """If r is clearly the richer defining clause (and base is a harvested stub/passing mention), swap primary fields."""
        if (base.get("harvested") and str(base.get("id", "")).startswith("PQ-H")) and _defining_score(r) > _defining_score(base) + 1.5:
            old_part = {"title": base.get("title"), "rfp_sl_no": base.get("rfp_sl_no"),
                        "requirement": base.get("requirement"), "rfp_page": base.get("rfp_page"),
                        "source_quote": base.get("source_quote")}
            for k in ("rfp_sl_no", "title", "requirement", "rfp_page", "source_quote", "clause_text", "source_file"):
                if r.get(k) not in (None, ""):
                    base[k] = r[k]
            base.setdefault("parts", []).append(old_part)
            for k in ("numeric_rule", "formula", "counting_rules", "updation_rule", "personnel", "equipment", "certifications"):
                if r.get(k) not in (None, '', [], {}):
                    base[k] = r[k]
            return
        base.setdefault("parts", [{"title": base.get("title"), "rfp_sl_no": base.get("rfp_sl_no"),
                                   "requirement": base.get("requirement")}])
        base["parts"].append({"title": r.get("title"), "rfp_sl_no": r.get("rfp_sl_no"), "requirement": r.get("requirement"),
                              "rfp_page": r.get("rfp_page"), "source_quote": r.get("source_quote")})
        for k in ("numeric_rule", "formula", "counting_rules", "updation_rule"):
            if base.get(k) in (None, '', [], {}) and r.get(k) not in (None, '', [], {}):
                base[k] = r[k]

    def _merge_into(base: dict, r: dict) -> None:
        _promote_defining(base, r)
    for r in rows:
        cat = r.get("category")
        cat = str(cat[0] if isinstance(cat, list) and cat else cat or "").lower()
        new_bid = r.get("harvested") and str(r.get("id", "")).startswith("PQ-H") and r.get("stage") == "bid" \
            and r.get("status", "active") == "active"
        tkey = re.sub(r"\W+", " ", str(r.get("title") or "").lower()).strip()
        if re.search(r"\b(bid\s+validity|validity\s+of\s+(?:bid|offer|tender|proposal))\b", tkey):
            tkey = "__bid_validity__"
        if new_bid and cat in topics:
            lot_key = tuple(sorted(str(x).strip().lower() for x in (r.get("applies_to_lot") or []) if str(x).strip()))
            btype_key = tuple(sorted(str(x).strip().lower() for x in (r.get("applies_to_bidder_type") or []) if str(x).strip().lower() != "all"))
            ckey = (cat, lot_key, btype_key)
            if ckey in first:
                _merge_into(first[ckey], r)
                merged += 1
                continue
            first[ckey] = r
        elif new_bid and tkey and tkey in by_title and (by_words or tkey == "__bid_validity__"):
            _merge_into(by_title[tkey], r)
            merged += 1
            continue
        elif new_bid and by_words:
            rw = _words(r)
            dup_target = None
            if len(rw) >= 3:
                for prev in out:
                    if (prev.get('stage') or 'bid') != 'bid':
                        continue
                    pw = _words(prev)
                    if len(pw) >= 3:
                        ov = len(rw & pw) / min(len(rw), len(pw))
                        if ov >= 0.80 and len(rw & pw) >= 4:
                            dup_target = prev
                            break
            if dup_target is not None:
                _merge_into(dup_target, r)
                merged += 1
                continue
        if tkey and (r.get('stage') or 'bid') == 'bid':
            by_title.setdefault(tkey, r)
        out.append(r)
    return out, merged


def _passage(row: dict, group: list[Clause], other_starts: list[str] | None = None) -> tuple[str | None, Clause | None]:
    """(verbatim passage, its clause) of a row given by its first and last words; the clause the row names is tried first."""
    if row.get("requirement") or not row.get("start"):
        return None, None
    sl = _sl(row.get("rfp_sl_no"))
    named = [c for c in group if _sl(c.id) == sl]
    others = [c for c in group if _sl(c.id) != sl]
    # two clauses can open with (almost) the same words: the named clause with both ends, another one with both ends word for
    # word, the named clause with a misquoted end, another one whose opening is exact; a misread word elsewhere only when no
    # clause carries the name
    tries = [(named, True, False), (others, True, True), (named, False, False), (others, False, True)]
    if not named:
        tries += [(others, True, False), (others, False, False)]
    for clauses, strict, exact in tries:
        for c in clauses:
            text = cut_text(c.text, row.get("start"), row.get("end"), other_starts, strict, exact)
            if text and len(text) >= 8:
                return text, c
    return None, None


def _source_clause(row: dict, group: list[Clause]) -> Clause | None:
    """The clause of the batch a row was read from: by clause id, else the clause sharing most of its words."""
    sl = _sl(row.get("rfp_sl_no"))
    same = [c for c in group if _sl(c.id) == sl]
    if len(same) == 1:
        return same[0]
    pool = same or group
    rw = _words(row)
    scored = sorted(((len(rw & _words({"requirement": c.text})) / max(1, len(rw)), i) for i, c in enumerate(pool)), reverse=True)
    return pool[scored[0][1]] if scored and scored[0][0] >= 0.5 else None


_NOT_ALLOWED = re.compile(r"(?i)\bno\s+(?:consorti|joint\s+venture|jv\b)|\b(?:consorti\w+|joint\s+ventures?|jvs?)\b[^.;]{0,80}\bnot\s+(?:be\s+)?(?:\w+\s+)?"
                          r"(?:allowed|permitted|permissible|accepted|acceptable|entertained|eligible)")
_COMMITS = re.compile(r"(?i)\b(?:undertak\w+|certificate|certif(?:y|ies)|declar\w+|affidavit)\b[^.;]{0,40}?\bthat\b(.{25,})", re.S)
_FORMAL = re.compile(r"(?i)\b(?:terms\s+(?:and|&)\s+conditions|read\s+and\s+understood|true\s+(?:and|&|to)|correct|deviations?|duly\s+authori[sz]ed|"
                     r"signatory|meet\s+(?:all\s+)?the\s+(?:eligibility|qualification)|bid\s+(?:is|shall\s+be|shall\s+remain)\s+valid|confidential)\b")


# 'the bidder has to provide an undertaking that the changes are made with authorised tools': given with the bid, whatever it promises
_GIVES_UNDERTAKING = re.compile(r"(?i)\b(?:bidders?|tenderers?|vendors?|applicants?|firm|agency)\b\W{0,3}(?:\w+\W+){0,3}?(?:has\s+to|have\s+to|must|shall|should)\s+(?:\w+\s+){0,2}?(?:provide|submit|furnish|give|enclose)\s+(?:an?\s+|the\s+)?"
                                r"(?:written\s+|signed\s+)?(?:undertaking|declaration|certificate|affidavit|confirmation)\s+(?:to\s+the\s+effect\s+)?that\b")
_ONCE_CHOSEN = re.compile(r"(?i)\b(?:successful|selected|awarded|winning)\s+(?:bidder|tenderer|vendor|agency|firm)|\b(?:after|on|upon|within\s+\d+\s+days\s+of)\s+(?:the\s+)?(?:award|receipt\s+of\s+(?:the\s+)?(?:letter|work|purchase)|signing|completion|delivery|go-?\s?live)\b|\bbefore\s+(?:final\s+)?payment")


_ONLY_THOSE = re.compile(r"(?i)\bonly\s+(?:those\s+)?(?:bidders?|tenderers?|firms?|companies|agencies|vendors?)\s+who\b[^.;]{0,120}\b(?:eligible|participate|qualif)|"
                         r"\bis\s+a\s+(?:basic\s+|mandatory\s+|essential\s+)?(?:pre-?\s?)?qualif\w+\s+(?:requirement|condition|criteri)")


_ONE_BID = re.compile(r"(?i)\b(?:only\s+)?(?:one|single|1)\s+(?:bid|proposal|offer|tender|quotation|application|response)\s*(?:only)?\b[^.;]{0,60}\b(?:each|every|per|by\s+(?:a|any)|bidder)|"
                      r"\b(?:each|every|a|the|any)\s+(?:bidder|tenderer|firm|agency|applicant)\b[^.;]{0,60}\bonly\s+(?:one|a\s+single|1)\s+(?:bid|proposal|offer|tender|application|response)\b|"
                      r"\bmore\s+than\s+one\s+(?:bid|proposal|offer|tender|application|response)\b")
_JV_SIZE = re.compile(r"(?i)\b(?:consorti\w+|joint\s+venture|jv)\b[^.;]{0,90}?\b(?:not\s+(?:more|exceed\w*)|maximum|max\.?|up\s*to|at\s+most|limited\s+to|not\s+consist)\b"
                      r"[^.;]{0,40}\b(?:two|three|four|five|[2-5])\b")
_DEMANDS = re.compile(r"(?i)\b(?:bidders?|tenderers?|firm|company|agency|applicant)\s+(?:should|must|shall)\s+(?:have|possess|be|hold|own)\b")


# 'We confirm that our product has the tax features of the country': a fact the offer stands or falls with, on a signed form
_PRODUCT_FACT = re.compile(r"(?i)\b(?:confirm|certif(?:y|ies)|declare|affirm|state)\w*\s+that\s+(?:our|the\s+(?:offered|proposed|quoted))\s+(?:[\w-]+\s+){0,4}?(?:products?|solutions?|software|systems?|platforms?|application|company|firm|organi[sz]ation)\b"
                           r"[^.;]{0,60}?\b(?:has|have|had|is|are|supports?|includes?|contains?|compl(?:y|ies)|meets?|provides?)\b[^.;]{8,160}")


# related firms that bid beside each other: 'multiple bidders ... under different names but with a common address'
_BID_APART = re.compile(r"(?i)\b(?:tenders?|bids?|quotations?|offers?|proposals?)\b[^.;]{0,60}\bunder\s+different\s+names\b|\btendered\s+separately\b")


# whose record counts, and how it is added up: 'credentials of parent companies shall not be considered'
_NOT_COUNTED = re.compile(r"(?i)\b(?:credentials?|experience|turnover|manpower|net\s*-?\s*worth|personnel|projects?)\b[^.;]{0,160}?\b(?:shall|will|would|must)\s+(?:not\s+be\s+(?:considered|counted|accepted|eligible|taken\s+into|added)|"
                          r"be\s+(?:aggregated|added\s+(?:up|together)|considered\s+(?:jointly|together|only)))")
_ONE_LEAD = re.compile(r"(?i)\b(?:members?|partners?|consorti\w+)\b[^.;]{0,120}?\bonly\s+one\s+(?:\w+\s+)?(?:bidder|member|consorti\w+|partner|bid)\b")


# 'employees of the Board and their relatives are not eligible to participate'; not 'shall not be eligible for a refund'
_WHO_MAY_NOT = re.compile(r"(?i)\b(?:not\s+(?:be\s+)?eligible|ineligible)\s+(?:to\s+(?:participate|bid|tender|submit|apply|take\s+part)|for\s+(?:participation|bidding|this\s+(?:bid|tender|rfp)))\b|\b(?:shall|will|are|is)\s+(?:not\s+(?:be\s+)?eligible|(?:be\s+)?ineligible)\s*(?=[.;]|$)")


def signed_commitment(row: dict) -> bool:
    """'We hereby undertake and certify that all services are given by the bidder or its authorised partner' - a commitment on a signed
    form. Called a formality by the reader, it is put to the stage check instead of being believed."""
    text = str(row.get("requirement") or "")
    return bool((_CERTIFIES.search(text) and _COMMITS.search(text) or _GIVES_UNDERTAKING.search(text)) and states_a_rule(row)) and len(text) <= 1500


# 'the bidder must have seven years of experience', 'the OEM shall not be under any declaration of blacklisting'
_WHO = r"\b(?:bidders?|tenderers?|applicants?|vendors?|firm|agency|company|oems?|manufacturers?|consorti\w+|lead\s+(?:member|partner))\b"
_MUST_HAVE = re.compile(rf"(?i){_WHO}[^.;:]{{0,60}}?\b(?:must|shall|should|has\s+to|have\s+to)\s+(?:also\s+|already\s+)?(?:have|possess|hold|own|be\s+(?:registered|certified|licen[cs]ed))\b"
                        r"(?=[^.;]*\b(?:experience|turnover|net\s*-?\s*worth|solvency|regist\w+|certif\w+|licen[cs]\w+|office|presence|years?|projects?|credentials?)\b)")
_BARRED = re.compile(rf"(?i){_WHO}[^.;:]{{0,60}}?\b(?:must|shall|should)\s+not\b[^.;]{{0,60}}?\b(?:black-?\s?list\w*|debar\w*|ineligib\w+|banned|banning|de-?listed)\b")


def barred(text: str) -> bool:
    """A text that says who is kept out - itself, not a page of specifications with such a sentence in it."""
    return len(_one_line(text)) <= 400 and bool(_BARRED.search(text))


def own_conditions(text: str) -> list[str]:
    """The sentences of a passage that say by themselves what the bidder must have or must not be. The number and the name of a table row
    printed before a sentence and the label of the next one ('Condition 2:') are no part of it; a line that earns marks, a question of
    a checklist and the announcement of a list are no such sentences."""
    out = []
    for s in _SENTENCE.split(text):
        for x in re.split(r"(?<=[.;:])\s*\n(?=\s*\(?\d{1,3}[.)]?\s+[A-Z])|\s*[\uf000-\uf0ff\u2022\u25aa\u25cf\u27a2\u2713]\s*", s):
            x = re.sub(r"\n\s*[^\n.;]{0,25}\d\s*:\s*$", "", re.sub(r"^\s*\(?\d{1,3}(?:\.\d{1,2})*[.)]?\s+(?=[A-Z])", "", x)).strip()
            m = _MUST_HAVE.search(x) or _BARRED.search(x)
            if not m or _ONCE_CHOSEN.search(x) or x.endswith(":") or len(re.findall(r"[<>]\s?=?\s*\d", x)) > 1 or re.search(r"(?i)\bmark\s?s?\b|^\W*whether\b|\?|\byes\s*[:/]", x):
                continue
            before = re.sub(r"(?i)\b(?:the|an?|each|every|any|all)\s+(?:\w+\s*/\s*)?$", "", x[:m.start()])
            if len(before.split()) <= 12 and not re.search(r"(?i),|\b(?:if|case|where|when|for|that|by)\b", before):
                x = x[len(before):].strip()
            if 40 <= len(_one_line(x)) <= 700:
                out.append(x)
    return out


def eligibility_rule(sentence: str, heading: str) -> bool:
    """A sentence of an eligibility clause the reader left out twice that can change who qualifies: a threshold, what does not count,
    what is not allowed. It becomes a row by code, the stage check decides on it."""
    if not re.search(r"(?i)\beligib|\bqualif", heading):
        return False
    s = _one_line(sentence)
    return len(s) <= 700 and bool(_NOT_COUNTED.search(s) or _NOT_ALLOWED.search(s) or _ONE_LEAD.search(s) or re.search(r"(?i)\b(?:not\s+less\s+than|at\s*least|minimum(?:\s+of)?|not\s+more\s+than)\s+(?:\w+\s+){0,2}?(?:rs\.?\s*|inr\s*|\u20b9\s*)?\(?\d", s) and _STRONG.search(s))


def states_a_rule(row: dict) -> bool:
    """'No consortium shall be allowed', 'the bidder has to give an undertaking that OEM tools are used': conditions, whatever
    paper carries them. Acceptance of terms, truth of the information or authority to sign stay formalities."""
    text = str(row.get("requirement") or "")
    if _NOT_ALLOWED.search(text) or _ONLY_THOSE.search(text) or _PARTY_REJECTED.search(text) or _ONE_BID.search(text) or _JV_SIZE.search(text) or barred(text) or bid_by_wording(text):
        return True
    m = _COMMITS.search(text)
    fact = _PRODUCT_FACT.search(text)
    return bool(m and not _FORMAL.search(m.group(1)[:220]) or fact and not _FORMAL.search(fact.group(0)) or _BID_APART.search(text) or _NOT_COUNTED.search(text) or _ONE_LEAD.search(text))


def keep_with_list(rows: list[dict]) -> int:
    """5.1 ... 5.20 is one list: when at least three quarters (and three) of the other items of a numbered list are bid
    conditions, an item the check put after the bid (later_stage / post_award) is one too. Formalities keep their stage."""
    lists: dict[tuple[str, str], list[dict]] = {}
    for r in rows:
        m = re.match(r"^\D{0,4}(\d{1,2}(?:\.\d{1,2}){0,2})\.\d{1,2}$", str(r.get("rfp_sl_no") or "").strip())
        if m:
            lists.setdefault((str(r.get("rfp_page") or "").split(" p.")[0] if " p." in str(r.get("rfp_page")) else "", m.group(1)), []).append(r)
    kept = 0
    for items in lists.values():
        for r in items:
            if r.get("verified_stage") in ("later_stage", "post_award"):
                others = [x for x in items if x is not r and x.get("rfp_sl_no") != r.get("rfp_sl_no")]
                bid = sum(1 for x in others if x.get("verified_stage", "bid") == "bid")
                if bid >= 3 and bid >= 0.75 * len(others):
                    r["verified_stage"] = "bid"
                    kept += 1
    return kept


def verify_new_rows(rows: list[dict], gw: Gateway, cfg: Settings) -> tuple[list[dict], dict[str, int]]:
    """C3 precision: a focused question re-checks every NEW harvested bid row (rows the eligibility table already has
    are not asked). A row answered with another stage takes that stage; 'none' makes it
    a formality marked ``stage_check: none`` - no row is ever dropped here. Unanswered rows stay."""
    ask = [r for r in rows if r.get("harvested") and str(r.get("id", "")).startswith("PQ-H") and r.get("stage") == "bid"]
    tally: dict[str, int] = {}
    if not ask:
        return rows, tally
    batches = [ask[i:i + VERIFY_BATCH] for i in range(0, len(ask), VERIFY_BATCH)]

    def run(batch: list[dict]) -> None:
        listing = "\n".join(f"R{k + 1}: [clause {r.get('rfp_sl_no') or '?'}{' | under: ' + r['section_heading'] if r.get('section_heading') else ''}] "
                            f"{r.get('title') or ''}: "
                            f"{_one_line(r.get('requirement'))[:700]}" for k, r in enumerate(batch))
        v_think = os.environ.get("RUBRIC_VERIFY_THINK", "0") == "1"
        ans = _call(gw, cfg, "rubric_harvest_verify", CLASSIFY_SYSTEM, VERIFY_RULES + listing, 3500 if v_think else 1500, think=v_think) or {}
        for n, st in stage_answers(ans, len(batch), [str(r.get("rfp_sl_no") or "") for r in batch]).items():
            batch[n - 1]["verified_stage"] = st

    with cf.ThreadPoolExecutor(4) as ex:
        list(ex.map(run, batches))
    note_gap(gw, "rubric_harvest_verify", sum(not r.get("verified_stage") for r in ask))
    keep_with_list(ask)
    for r in ask:  # a prohibition, a threshold or a stated commitment is no matter of how the bid is handed in
        req, st = str(r.get("requirement") or ""), r.get("verified_stage")
        around = f"{r.get('section_heading') or ''} {str(r.get('clause_text') or '')[:200]}"
        if r.get("list_item") or st not in (None, "bid") and (_NOT_ALLOWED.search(req) or bid_by_wording(req) or _NOT_COUNTED.search(req) or _ONE_LEAD.search(req)) or st in ("submission", "later_stage") and states_a_rule(r) \
                or st == "post_award" and _GIVES_UNDERTAKING.search(req) and not _ONCE_CHOSEN.search(req) \
                or st in ("post_award", "later_stage") and (r.get("signed_form") or _CERTIFIES.match(req) and _COMMITS.search(req)) \
                or st == "later_stage" and _DEMANDS.search(req) and re.search(r"(?i)\beligib|\bpre-?\s?qualif", around):
            r["verified_stage"] = "bid"
    out = []
    changed = []
    for r in rows:
        st = r.pop("verified_stage", None)
        if st:
            tally[st] = tally.get(st, 0) + 1
            if st != "bid":
                changed.append({"rfp_sl_no": r.get("rfp_sl_no"), "title": r.get("title"), "category": r.get("category"),
                                "rfp_page": r.get("rfp_page"), "requirement": r.get("requirement"), "to": st})
            if st == "none":  # nobody's condition, says the check - it can be wrong, so the text stays in the list as a formality, with its page
                r["stage"], r["stage_check"] = "submission", "none"
            else:
                r["stage"] = st
        out.append(r)
    tally["changed"] = changed  # type: ignore[assignment]
    return out, tally


ROLE_SYSTEM = "You sort the files uploaded for one public tender. Return strict JSON only."
ROLES = ("base_rfp", "amendment", "prebid_replies", "extension", "notice", "annexure_price_form", "duplicate")


def file_roles(files: list[tuple[str, list[dict]]], base_names: list[str], gw: Gateway, cfg: Settings) -> dict[str, str]:
    """C2: one focused question for every non-base file: its role in the tender."""
    if not files:
        return {}
    listing = "\n\n".join(f"FILE: {n} ({len(pgs)} pages)\n{_one_line(' '.join(p.get('text') or '' for p in pgs[:2]))[:1200]}"
                          for n, pgs in files)
    user = (f"The base tender document is: {', '.join(base_names)}. For each other file give its role: base_rfp (another "
            "part of the tender document), amendment (corrigendum / addendum changing the tender), prebid_replies (replies "
            "to bidders' queries / pre-bid meeting minutes), extension (only extends dates), notice (tender notice / NIT / "
            "portal page / newspaper advert restating the tender), annexure_price_form (forms, BOQ, price schedule), "
            'duplicate (another copy of a file). Return {"files": [{"name": "...", "role": "..."}]}.\n\n' + listing)
    ans = _call(gw, cfg, "rubric_file_roles", ROLE_SYSTEM, user, 1200) or {}
    out = {}
    for x in ans.get("files") or []:
        if isinstance(x, dict) and str(x.get("role")) in ROLES:
            out[str(x.get("name"))] = str(x["role"])
    note_gap(gw, "rubric_file_roles", sum(n not in out for n, _ in files))
    return out
