"""One gate for every company paper before it counts: is it the bidder's own, is it still in force, does its date fit the bid?

``look`` gives one of
  * 'own'     the bidder's name (present or former, with the usual spelling and scan differences), PAN, GSTIN or CIN stands on it;
  * 'doubt'   nobody's name can be read: many real papers are poor scans, so it counts, with a remark for the reviewer;
  * 'other'   it is made out to another company or person: it proves nothing about the bidder;
  * 'dead'    it says itself that it is cancelled, suspended or withdrawn before the bid date."""
from __future__ import annotations

import re
from datetime import date
from difflib import SequenceMatcher
from typing import Any

from .dates import DATE_ANY, parse_date
from .policy import MEETS, PARTIAL, UTV

_LEGAL = re.compile(r"\b(?:private|pvt|public|limited|ltd|llp|inc|co|company|corporation|corp|the|m\s*/\s*s|messrs)\b\.?", re.I)
PAN = re.compile(r"(?<![A-Z0-9])[A-Z]{3}[ABCFGHLJPT][A-Z]\d{4}[A-Z](?![A-Z0-9])")
GSTIN = re.compile(r"(?<![A-Z0-9])\d{2}([A-Z]{5}\d{4}[A-Z])[0-9A-Z]Z[0-9A-Z](?![A-Z0-9])")
CIN = re.compile(r"(?<![A-Z0-9])[LU](\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6})(?![A-Z0-9])")


def words(name: str | None) -> list[str]:
    """The words that make a company name its own: 'M/s Virtual Galaxy Infotech Pvt. Ltd.' -> virtual, galaxy, infotech."""
    return re.findall(r"[a-z0-9]+", _LEGAL.sub(" ", (name or "").lower()))


def _squeeze(text: str) -> str:
    """Letters and digits only, with the letters a scan mixes up written one way (vv = w, rn = m, 0 = o, 1 = l = i)."""
    flat = re.sub(r"[^a-z0-9]", "", text.lower()).replace("vv", "w").replace("rn", "m")
    return flat.translate(str.maketrans("01l", "oii"))


def names(text: str, name: str) -> bool:
    """``name`` stands in ``text``: every word of it, one after the other, line breaks and marks between letters aside, with one word in
    the scan's spelling ('IN:FOTECH', 'Galaxv')."""
    ws = [_squeeze(w) for w in words(name)]
    if not ws:
        return False
    flat, whole = _squeeze(text), "".join(ws)
    if whole in flat:
        return True
    if len(ws) < 2 and len(whole) < 7:
        return False
    for i, w in enumerate(ws):  # anchor on a word that is read right, compare the others where they must stand
        if len(w) < 4:
            continue
        lead = sum(len(x) for x in ws[:i])
        for m in re.finditer(re.escape(w), flat):
            at, ok = m.start() - lead, True
            for k, x in enumerate(ws):
                if k != i:
                    pos = at + sum(len(y) for y in ws[:k])
                    best = max((SequenceMatcher(None, x, flat[max(0, pos + d):max(0, pos + d) + len(x)]).ratio() for d in (-2, -1, 0, 1, 2)), default=0)
                    ok = ok and best >= (0.8 if len(x) >= 5 else 0.99)
            if ok:
                return True
    return False


_FORMER = re.compile(r"(?:formerly|previously|erstwhile|earlier)\s+(?:known\s+as\s+|called\s+)?[\"“'(]*\s*(?P<n>[A-Z][A-Za-z0-9&.,()' \-]{3,80}?(?:Limited|Ltd\b\.?|LLP))|"
                     r"name\s+(?:of\s+the\s+company\s+)?(?:has\s+been\s+|is\s+)?changed\s+from\s+[\"“'(]*\s*(?P<m>[A-Z][A-Za-z0-9&.,()' \-]{3,80}?(?:Limited|Ltd\b\.?|LLP))", re.I)


def former_names(text: str) -> list[str]:
    return [" ".join((m.group("n") or m.group("m")).split()) for m in _FORMER.finditer(text or "")]


# who issues a paper is never the one it is made out to
_ISSUER = re.compile(r"\bbank\b|chartered\s+accountant|&\s*(?:associates|co\b)|associates|certif(?:ication|ying)|registra(?:r|tion)|assess(?:ment|ors?)|quality|accredit|insurance|housing\s+society|"
                     r"co-?operative|government|ministry|department|authority|council|commission|institute|depositor(?:y|ies)|consult(?:ants|ancy)|\bbureau|\bstandards?\b|inspection|TUV|\bSGS\b|\bUKAS\b|\bQRO\b", re.I)
_COMPANY = r"[A-Z][A-Za-z0-9&.,()'’\- ]{2,90}?(?:Private\s+Limited|Pvt\.?\s*Ltd\b\.?|PRIVATE\s+LIMITED|Limited|LIMITED|Ltd\b\.?|LTD\b\.?|LLP)"
_PERSON = r"(?:(?:Mr|Mrs|Ms|Shri|Smt|Dr)\b\.?\s*[A-Z][A-Za-z.]*(?:\s+[A-Z][A-Za-z.]*){0,3})"
# where a paper says whom it is about
_HOLDER = [re.compile(rx + r"\s*[:\-–]?\s*(?:(?-i:M\s*/\s*[Ss])\.?\s*)?(?P<h>(?-i:" + _PERSON + "|" + _COMPANY + r"))", re.I) for rx in (
    r"certif(?:y|ies|ied)\s+that\s+(?:the\s+)?(?:\w+\s+){0,6}?(?:of\s+)?", r"(?:turnover|net\s*-?\s*worth|solvency|revenue|profits?|accounts?|balance\s+sheet|records?|assets?)\s+(?:certificate\s+)?(?:of|for)\s+",
    r"\b(?:issued|awarded|granted|presented)\s+to\s+", r"\bname\s+of\s+(?:the\s+)?(?:assessee|company|firm|tax\s*payer|establishment|enterprise|entity|client|contractor|bidder|organi[sz]ation)\s*",
    r"\blegal\s+name\s*(?:of\s+business)?\s*", r"\bM\s*/\s*[Ss]\.?\s+")]
_NAME_FIELD = re.compile(r"(?m)^\W*Name\s*[:\-]\s*(?P<h>[A-Z][A-Za-z.& ]{3,60}?)(?=\s{2,}|\s+PAN\b|\s*$)")
_LINE = re.compile(rf"(?m)^\W{{0,4}}(?:M\s*/\s*s\.?\s+)?(?P<h>{_COMPANY})\W{{0,4}}$")
_KIN = re.compile(r"\b(?:subsidiar\w+|director|partner|promoter|holding|parent|group|sister\s+concern|associate|on\s+behalf|client|vendor|formerly|erstwhile)\b[^.\n]{0,30}$", re.I)


def made_out_to(text: str) -> list[str]:
    """The names a paper gives as the one it is about, issuers left out."""
    out = []
    for rx in [*_HOLDER, _NAME_FIELD]:
        for m in rx.finditer(text or ""):
            h = " ".join(m.group("h").split()).strip(" ,.-")
            if words(h) and not _ISSUER.search(h) and not re.search(r"\b(?:that|which|has|have|the\s+following)\b", h, re.I):
                out.append(h)
    if not out:
        out = [h for m in _LINE.finditer(text or "") if words(h := " ".join(m.group("h").split()).strip(" ,.-")) and not _ISSUER.search(h)]
    return list(dict.fromkeys(out))


_ENDED = r"(?:cancell?ed|suspended|withdrawn|revoked|terminated|surrendered|de-?listed|invalidated)"
_DEAD = re.compile(rf"(?P<a>\bstatus\s*[:\-–]?\s*(?:is\s+)?{_ENDED}\b)|(?P<b>\b(?:is|are|stands?|has\s+been|have\s+been|was|been|hereby)\s+(?:hereby\s+|now\s+|since\s+)?{_ENDED}\b(?:\s*/\s*{_ENDED})?)|"
                   rf"(?P<c>\bdate\s+of\s+(?:cancellation|suspension|withdrawal|revocation)\s*[:\-–]?\s*(?=\d))|(?P<d>(?m:^\W*{_ENDED.upper()}\W*$))", re.I)
_CONDITIONAL = re.compile(r"\b(?:if|unless|until|till|may|can|could|shall|will|would|should|must|might|in\s+case|when(?:ever)?|where|liable|subject\s+to|not|nor|never|or|resolution\w*|earlier|previous)\b[^.\n]{0,90}$", re.I)


def ended(text: str, bid: date | None) -> str | None:
    """The words by which the paper says it is no longer in force on the bid date; a sentence on when it MAY be cancelled is none."""
    for m in _DEAD.finditer(text or ""):
        line = text[text.rfind("\n", 0, m.start()) + 1:m.start()]
        if not m.group("a") and not m.group("c") and not m.group("d") and _CONDITIONAL.search(line):
            continue
        day = DATE_ANY.search(text, m.end(), m.end() + 90)
        when = parse_date(day.group(0)) if day else None
        if when and bid and when > bid:
            continue
        return " ".join(text[m.start():day.end() if day else m.end()].split())[:160]
    return None


def look(text: str, bidder: dict[str, Any], bid: date | None) -> tuple[str, str]:
    """(state, remark). ``bidder``: {names: [...], pan, cin}. Without a known bidder nothing can be said: 'own'."""
    text = text or ""
    if not bidder.get("names"):
        return "own", ""
    if gone := ended(text, bid):
        return "dead", f"it says '{gone}'"
    mine = any(names(text, n) for n in bidder["names"])
    pans = set(PAN.findall(text)) | set(GSTIN.findall(text))
    number = bool(bidder.get("pan") and bidder["pan"] in pans) or bool(bidder.get("cin") and bidder["cin"][1:] in CIN.findall(text))
    holders = made_out_to(text)
    others = [h for h in holders if not any(names(h, n) for n in bidder["names"])]
    if mine or number:
        # the bidder is named, but only as somebody's relation ('Mr Rao, Director of ...'), and the paper is about somebody else
        if others and len(others) == len(holders) and not number and all(_KIN.search(text[max(0, i - 60):i]) for i in _places(text, bidder["names"])):
            return "other", f"it is made out to {others[0]}; the bidder is named only in passing"
        return "own", ""
    if others:
        near = max(SequenceMatcher(None, "".join(words(others[0])), "".join(words(n))).ratio() for n in bidder["names"])
        if near >= 0.88:  # one name in two spellings, or two firms of nearly the same name: for a person to see
            return "doubt", f"it is made out to '{others[0]}': confirm that this is {bidder['names'][0]}"
        return "other", f"it is made out to {others[0]}, not to {bidder['names'][0]}"
    if bidder.get("pan") and pans:
        return "other", f"it carries the PAN {sorted(pans)[0]}, the bidder's is {bidder['pan']}"
    return "doubt", f"no name can be read on it: confirm it is a paper of {bidder['names'][0]}"


def _places(text: str, bidder_names: list[str]) -> list[int]:
    out = []
    for n in bidder_names:
        rx = r"[\W_]+".join(re.escape(w) for w in words(n))
        out += [m.start() for m in re.finditer(rx, text, re.I)] if rx else []
    return out or [0]


# ---------------------------------------------------------------- does its date fit the bid?

# whom an order, agreement or completion paper names as the one who does the work
_CONTRACTOR = re.compile(rf"(?:(?m:^\W*To)\s*[,:]?\s+|certif(?:y|ies|ied)\s+that\s+|\b(?:awarded|placed|issued)\s+(?:to|on|with|upon)\s+|\b(?:contractor|vendor|supplier|agency|service\s+provider|implementing\s+agency)(?:'s)?"
                         rf"(?:\s+name)?\s*[:\-–]\s*)(?:the\s+|our\s+)?(?:M\s*/\s*[Ss]\.?\s*)?(?P<h>{_COMPANY})")


def other_contractor(text: str, bidder: dict[str, Any]) -> str | None:
    """The company a project paper names as contractor when it is not the bidder and the bidder stands nowhere on it."""
    if not bidder.get("names") or any(names(text, n) for n in bidder["names"]) or bidder.get("pan") and bidder["pan"] in text:
        return None
    found = [" ".join(m.group("h").split()).strip(" ,.-") for m in _CONTRACTOR.finditer(text or "")]
    return next((h for h in found if words(h) and not _ISSUER.search(h)), None)


_VALID_TO = re.compile(r"\b(?:valid(?:ity)?|in\s+force|effective)\s*(?:period\s*)?(?:is\s+|only\s+)?(?:till|until|up\s*to|to|through|upto)\s*[:\-]?\s*(?:the\s+)?|\b(?:expir(?:y|es|ing)|validity)\s*(?:date\s*)?(?:on\s+|is\s+)?[:\-]?\s*", re.I)
_FOR_ONE = re.compile(r"\bfor\s+(?:the\s+)?(?P<w>[^.;\n]{4,90}?)\s+(?:tender|bid|work|project)\s+only\b|\bonly\s+for\s+(?:the\s+)?(?P<v>[^.;\n]{4,90}?)\s+(?:tender|bid|work|project)\b", re.I)


def ran_out(what: str, day: date, bid: date) -> str:
    return f"the {what} on file expired on {day.isoformat()}, before the bid date {bid.isoformat()}; a renewal may be missing from PMS"


_REGISTER_DATE = re.compile(r"\b(?:date\s+of\s+(?:registration|coverage|allotment|incorporation|commencement|enrol?ment)|registered\s+(?:on|since)|valid(?:ity)?\s+from|w\.?\s?e\.?\s?f\.?|with\s+effect\s+from|effective\s+(?:from|date))"
                            r"\s*(?:\w+\s+){0,3}?[:\-]?\s*", re.I)


def register_date(text: str) -> tuple[date, str] | None:
    """The date an official register gives its own entry (registration, coverage, allotment), the earliest named."""
    found = [(day, " ".join(text[m.start():d.end()].split())) for m in _REGISTER_DATE.finditer(text or "") if (d := DATE_ANY.match(text, m.end())) and (day := parse_date(d.group(0)))]
    return min(found) if found else None


def valid_to(text: str) -> tuple[date, str] | None:
    """The day a paper says it runs out ('valid till 31/12/2019'), the latest when it names several."""
    found = []
    for m in _VALID_TO.finditer(text or ""):
        d = DATE_ANY.match(text, m.end())
        if d and (day := parse_date(d.group(0))):
            found.append((day, " ".join(text[m.start():d.end()].split())))
    return max(found) if found else None


_SIGNED = re.compile(r"\bdated?\b\s*(?:the\s+)?[:\-]?\s*(?:the\s+)?", re.I)


def paper_day(d: dict[str, Any], pages: dict[int, str] | None = None) -> date | None:
    """The date of a paper: PMS's own field, else the day it is signed on ('Dated : 20/09/2023', 'the dated 9th of April 2024')."""
    day = parse_date(str(d.get("issue_date") or d.get("document_date") or ""))
    if day or not pages:
        return day
    found = [x for t in pages.values() for m in _SIGNED.finditer(t) if (hit := DATE_ANY.match(t, m.end())) and (x := parse_date(hit.group(0)))]
    return max(found) if found else None


def dated_after(d: dict[str, Any], bid: date | None, pages: dict[int, str] | None = None) -> date | None:
    """The paper's own date when it lies after the bid: the paper could not have been in the bid."""
    day = paper_day(d, pages)
    return day if day and bid and day > bid else None


def for_other_tender(text: str, tender: dict[str, Any] | None) -> str | None:
    """'authorised to sign the bid for the Gujarat Water Board tender only' when this is another tender."""
    here = set(re.findall(r"[a-z]{4,}", f"{(tender or {}).get('title')} {(tender or {}).get('authority')} {(tender or {}).get('reference_no')}".lower()))
    for m in _FOR_ONE.finditer(text or ""):
        said = " ".join((m.group("w") or m.group("v")).split())
        own = set(re.findall(r"[a-z]{4,}", said.lower())) - {"this", "above", "said", "present", "purpose", "company", "signing", "submission", "government"}
        if own and here and not own & here and not re.search(r"\b(?:this|above|said|present|any)\b", said, re.I):
            return " ".join(m.group(0).split())
    return None


_KINDS = {"certification": r"iso|cmmi|certif", "solvency": r"solvency", "tax_registration": r"gst|pan|tax|registration|pf|esi", "turnover": r"ca cert|financial", "net_worth": r"ca cert|financial",
          "profit": r"ca cert|financial", "authorisation_document": r"attorney|resolution", "financial_documents": r"financial"}


def _concerns(p: dict[str, Any], d: dict[str, Any]) -> bool:
    """The paper is of the kind this part looked for ('ISO 27001' for the ISO 27001 part)."""
    kind, label = f"{d.get('document_type')} {d.get('file_name')}".lower(), str(p.get("part") or "").lower()
    if not re.search(_KINDS.get(p.get("check_type") or "", r"$^"), kind):
        return False
    numbers = re.findall(r"\b\d{4,5}\b", re.sub(r"\b(?:19|20)\d\d\b(?!\d)", " ", label)) if p.get("check_type") == "certification" else []
    if numbers or "cmmi" in label:
        return any(n in kind for n in numbers) or "cmmi" in label and "cmmi" in kind
    if p.get("check_type") == "tax_registration":
        return any(w in kind for w in re.findall(r"gst|pan|income|pf|provident|esi|tan|labour|shop", label)) or "returns" in label and "income tax" in kind
    return True


def close_row(ctx: Any, parts: list[dict[str, Any]], bag: Any) -> None:
    """What the gate found is said on the parts it concerns: a doubt about the name on a cited paper, papers set aside, and papers dated
    after the bid, on which no Meets may rest. A paper that is itself marked cancelled or suspended, with no other to take its place, leaves
    the condition unproven: a renewal may be missing from PMS."""
    cited = {e["id"]: e for e in bag.items}
    company = {d["id"]: d for d in ctx.company_docs()} if any(p.get("check_type") in _DATED and p.get("evidence_ids") for p in parts) else {}
    for p in parts:
        if p.get("formality") or p.get("report"):
            continue
        docs = {cited[i].get("pms_doc_id"): cited[i] for i in p.get("evidence_ids") or [] if i in cited}
        notes = [log[1] for i, log in ctx.gate_log.items() if log[0] == "doubt" and i in docs]
        late = {i: day for i in docs if i in company and (day := dated_after(company[i], ctx.bid_date, ctx.doc(i)[1]))}
        if late and p["verdict"] == MEETS and p.get("check_type") in _DATED:
            names = "; ".join(f"{company[i].get('file_name')} (dated {day.isoformat()})" for i, day in late.items())
            p["verdict"] = PARTIAL
            p["explanation"] += f"; but it rests on a paper dated after the bid date {ctx.bid_date.isoformat()}: {names}"
            p["fixable"] = [*(p.get("fixable") or []), "the same paper dated on or before the bid date"]
        if p["verdict"] == MEETS and p.get("check_type") in ("legal_entity", "tax_registration", "years_in_business"):
            for i, e in docs.items():  # a register entry is proved by a later print too, with a remark (rule 14)
                d = ctx.gate_log.get(i, (None, None, None))[2]
                day = dated_after(d, ctx.bid_date) if d and re.search(r"pan card|incorporation|udyam", str(d.get("document_type")), re.I) else None
                if day:
                    p["notes"] = [*(p.get("notes") or []), f"the copy of {d.get('file_name')} is dated {day.isoformat()}, after the bid date: the register entry it repeats counts, attach the copy held on the bid date"]
        if p["verdict"] != MEETS:
            for i, (state, why, d) in ctx.gate_log.items():
                if state not in ("other", "dead") or not _concerns(p, d):
                    continue
                p["explanation"] += f"; not counted: {why}"
                notes.append(f"not counted: {why}")
                if state == "dead" and p["verdict"] == UTV:  # missing proof, never a refusal (rule 14)
                    p["explanation"] += "; a renewal may be missing from PMS"
        if notes:
            p["needs_review"] = list(dict.fromkeys([*(p.get("needs_review") or []), *notes]))


_DATED = {"turnover", "net_worth", "profit", "solvency", "financial_documents", "authorisation_document"}
