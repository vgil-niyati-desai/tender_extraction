"""Certificate scope evaluation: does the scope printed on a certificate cover the scope a tender requires?

Data-driven and type-agnostic (ISO 9001 / 14001 / 27001 / 20000-1 / 22301 / 45001, CMMI, STQC, CERT-In or any other
named certificate go through the same path).

1. Required scope (``required_scopes``), per certificate named in the requirement, with a verbatim quote: "for X",
   "in the field of X", "in providing X", "with scope covering X", "scope of certification shall include X", a
   required site — only from the criterion's own wording. A scope phrase belongs to the nearest certificate named
   before it in the same sentence. A tender that states no scope has NO scope condition: nothing is inferred from its
   title or subject ("similar scope" without naming it gives only an informational note); "valid", "from an
   accredited body" or "in the name of the bidder" are not scope.
2. Actual scope (``certificate_scope``): the certificate's own scope statement ("valid for the following scope of
   operations", "for the scope of", "Scope:", "applicable to", "for the following activities", continuation lines),
   quote-verified with page. Company name, address, issuer and the standard's title are not scope. The holder named
   on the certificate must be the bidder.
3. Comparison (``compare``): deterministic first (content words of each required element in the scope text); the
   LLM only when wording differs, given both quotes, returning covered / partly / not covered per element and the
   certificate words relied on; code checks those words are in the quoted scope. Direction matters: a broad scope
   covers a narrower need only when it genuinely includes it.
4. Outcome (``scope_outcome``): covered -> the certificate's own verdict stands; not covered -> Unable to Verify
   with both scopes quoted; partly covered (several activities, some covered) -> Partially Meets listing which;
   unclear, unreadable or no LLM to decide differing wording -> Unable to Verify with needs_review; never Does Not
   Meet on scope.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any

from ..rubric.validate import norm

SPECIFIC_CERT = re.compile(
    r"\bISO\s*(?:/\s*IEC\s*)?\d{4,5}(?:-\d)?(?:\s*[:\-]\s*(?:19|20)\d{2})?|\bCMMI\b(?:[\s-]*(?:DEV|SVC|ACQ)\b)?|"
    r"\bSTQC\b|\bCERT-?In\b", re.I)
# any other named certificate: capitalised name words before certificate / empanelment / accreditation
NAMED_CERT = re.compile(r"\b((?:[A-Z][A-Za-z0-9&-]{1,15}\s+){1,3})(?:[Cc]ertificat(?:e|ion)|[Ee]mpanel+ment|[Aa]ccreditation)\b")


class _Mention:
    def __init__(self, text: str, start: int, end: int):
        self.text, self._start, self._end = text, start, end

    def group(self, _: int = 0) -> str:
        return self.text

    def start(self) -> int:
        return self._start

    def end(self) -> int:
        return self._end


def cert_mentions(sentence: str) -> list[_Mention]:
    """Certificates named in a sentence: specific standards first; a generic named certificate only when the
    sentence names no specific one."""
    specific = [_Mention(m.group(0), m.start(), m.end()) for m in SPECIFIC_CERT.finditer(sentence)]
    if specific:
        return specific
    out = []
    for m in NAMED_CERT.finditer(sentence):
        name = m.group(1).strip()
        if name.split()[0].lower() in {"the", "a", "an", "valid", "such", "this", "of", "and", "or", "copies", "copy"}:
            continue
        out.append(_Mention(m.group(0), m.start(), m.end()))
    return out
_SCOPE_PHRASE = re.compile(
    r"\b(?:with\s+(?:a\s+|the\s+)?scope\s+(?:covering|including|of|for)|scope\s+of\s+(?:the\s+)?certification\s+"
    r"(?:shall|should|must)\s+(?:include|cover)|(?:whose|its)\s+scope\s+(?:shall|should|must)?\s*(?:include|cover)s?|"
    r"in\s+the\s+field\s+of|in\s+(?:providing|respect\s+of|the\s+area\s+of)|for\s+(?:providing|the\s+provision\s+of)|"
    r"for\s+(?:carrying\s+out|conducting|undertaking|performing)|"
    r"applicable\s+to|(?:shall|should|must)\s+be\s+(?:for|in\s+respect\s+of)|(?:shall|should|must)\s+cover|"
    r"(?:appraisal|certification|certificate|accreditation)\s+scope\s+(?:shall|should|must)\s+(?:include|cover)|"
    r"(?<=valid)\s+for|,\s*for|"
    r"covering|(?<=\d)\s+for|(?<=certificate)\s+for|(?<=certification)\s+for|(?<=CERT-In)\s+for|(?<=CERTIn)\s+for|"
    r"(?<=STQC)\s+for|(?<=CMMI)\s+for|(?<=empanelment)\s+for|(?<=empanelled)\s+for|(?<=accreditation)\s+for)\s+"
    r"(?P<scope>.{3,200}?)"
    r"(?=[.;]|\s+(?:and|&|or)\s+(?:a\s+)?(?:valid\s+)?(?:ISO|CMMI|STQC|CERT)|,\s+(?:and\s+)?(?:ISO|CMMI|STQC|CERT)|$)",
    re.I)
_TENDER_SUBJECT = re.compile(r"similar\s+scope|(?:services|works?|activities)\s+(?:offered|tendered|(?:under|of)\s+this\s+"
                             r"(?:tender|contract|bid))|relevant\s+to\s+(?:this|the)\s+(?:tender|work|scope)|scope\s+of\s+"
                             r"(?:this|the)\s+(?:tender|work|contract)", re.I)
_SITE = re.compile(r"\b(?:for|at|covering)\s+(?:its|the|their|a)\s+(?:office|facility|premises|site|unit|plant|location|"
                   r"centre|center)s?\s+(?:at|in)\s+(?P<site>[A-Z][A-Za-z .-]{2,40}?)(?=[,.;]|\s+and\b|$)", re.I)
# words that carry no scope of their own
# filler words: ignored when comparing
FILLER = set("the and of for in to a an with its their including include includes etc various all any other such "
             "relevant required certified certification standard standards scope field area respect quality providing "
             "provision provide related".split())
# generic words: they must still match, but a scope element made only of them is never decided by word overlap
GENERIC = set("quality service services providing provision provide management system systems related activities "
              "activity solution solutions work works operation operations the and of for in to a an with its their "
              "including include includes etc various all any other such relevant required certified certification "
              "standard standards scope field area respect maintenance facility facilities software it technology "
              "information support products product business general data".split())
# wording that is not scope: validity, accreditation, the holder's name
_NOT_SCOPE = re.compile(r"^\s*(?:the\s+|a\s+)?(?:bidder|tenderer|company|firm|organi[sz]ation|applicant)\b(?!['’]s)|accredit|"
                        r"in\s+the\s+name\s+of|^\s*valid|^\s*the\s+(?:bid|tender)|evaluation|submission", re.I)
# phrases that are standard titles, not scope ('ISO 9001 for Quality Management System')
_STANDARD_TITLE = re.compile(r"^\s*(?:quality|information\s+security|environment(?:al)?|occupational\s+health(?:\s+and|\s*&)\s*"
                             r"safety|it\s+service|business\s+continuity|energy|food\s+safety)(?:\s+management)?"
                             r"(?:\s+systems?)?\s*$", re.I)

_SCOPE_START = re.compile(
    r"(?:valid\s+for\s+the\s+following\s+scope(?:\s+of\s+(?:operations|activities|certification|registration))?|"
    r"for\s+the\s+(?:following\s+)?scope(?:\s+of\s+[A-Za-z ]{0,30}?)?(?=\s*[:\n])|for\s+the\s+scope\s+of|"
    r"scope\s+of\s+(?:certification|registration|operations|supply|activities|accreditation)|"
    r"(?:^|\n)\s*scope\s*[:\-]|applicable\s+to\s*[:\-]|for\s+the\s+following\s+(?:activities|products|services)|"
    r"scope\s+of\s+registration|(?:^|\n)\s*activities\s*[:\-]|for\s+the\s+provision\s+of|"
    r"(?:areas?|fields?|categor(?:y|ies)|domains?|disciplines?)\s+(?:of\s+\w+\s+)?for\s+which[^:\n]{0,80}:|"
    r"(?:^|\n)\s*organi[sz]ational\s+unit\s*[:\-]|(?:certified|registered)\s+for\s*[:\-]?)\s*[:\-]?",
    re.I)
_SCOPE_END = re.compile(
    r"(?:\n\s*(?::+\s*)?(?:Certificate\s*(?:No|Number)|Date\s+of|Issue\s+Date|Registration\s+Date|Applicable\s+SoA|"
    r"Validity|This\s+Certificate|Expiry|Initial\s+(?:registration|certification)|Surveillance|Recertification|"
    r"Original\s+(?:Approval|Certification)|Accredit|Signed|Director|Authori[sz]ed|Valid\s+(?:until|till|from))|"
    r"\n\s*\n\s*\n)", re.I)
_HOLDER = re.compile(
    r"(?:Management\s+System\s+of|this\s+is\s+to\s+certify\s+that(?:\s+the\s+(?:management\s+system|organi[sz]ation)"
    r"\s+of)?|awarded\s+to|issued\s+to|certif(?:y|ies)\s+that)\s*[:\-]?\s*(?:M/?S\.?\s*)?\n*\s*"
    r"(?P<holder>[A-Z][A-Za-z0-9&.,()' \-]{3,90}?)\s*(?=\n|,\s*(?:\d|Plot|Survey|No\.)|\s+(?:at|having|located)\b)",
    re.I)
_CMMI_MODEL = re.compile(r"CMMI[\s-]*(DEV|SVC|ACQ)\b|CMMI\s+for\s+(Development|Services|Acquisition)|"
                         r"\b(Development|Services)\s+V?\d\.\d", re.I)
_MODEL_NAME = {"dev": "Development", "svc": "Services", "acq": "Acquisition", "development": "Development",
               "services": "Services", "acquisition": "Acquisition"}


def _content(text: str) -> list[str]:
    """Words that make an element specific (neither filler nor generic)."""
    return [w for w in re.findall(r"[a-z][a-z\-]{2,}", norm(text)) if w not in GENERIC]


def _significant(text: str) -> list[str]:
    """Every word that must be found for a rule match (generic words included, filler words not)."""
    return [w for w in re.findall(r"[a-z][a-z\-]{1,}", norm(text)) if w not in FILLER]


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z][a-z\-]{2,}", norm(text))


def _elements(scope: str) -> list[dict[str, Any]]:
    """Required scope -> elements (split on ',', ';' and top-level 'and'); a '/' inside an element lists
    alternatives ('cleaning/sanitation/housekeeping')."""
    parts = re.split(r"\s*(?:,|;|\band\b|&|\bie\b|\beg\b|\bincluding\b|\bsuch\s+as\b)\s*", scope)
    out = []
    for p in parts:
        p = p.strip(" .:()")
        if not p or _STANDARD_TITLE.match(p):
            continue
        alts = [a.strip() for a in re.split(r"\s*/\s*", p) if a.strip()]
        if any(_content(a) for a in alts):
            out.append({"element": p, "alternatives": alts, "generic_only": False})
        elif any(len(_words(a)) for a in alts) and not _STANDARD_TITLE.match(p):
            # only generic words ('IT services'): still a scope condition, but never decided by word overlap
            out.append({"element": p, "alternatives": alts, "generic_only": True})
    return out


def required_scopes(requirement: str, evidence: str = "", tender_title: str = "") -> list[dict[str, Any]]:
    """[{certificate, scope, quote, elements, source, site}] per certificate that carries a scope condition."""
    out: list[dict[str, Any]] = []
    for text in (requirement or "", evidence or ""):
        text = re.sub(r"\b([iI])\.\s?([eE])\.,?", r"\1\2", text)   # 'i.e.' / 'e.g.' do not end a sentence
        text = re.sub(r"\b([eE])\.\s?([gG])\.,?", r"\1\2", text)
        for sentence in re.split(r"(?<=[.;])\s+", text):
            certs = cert_mentions(sentence)
            if not certs:
                continue
            for m in _SCOPE_PHRASE.finditer(sentence):
                scope = m.group("scope").strip()
                cond = APPLICABILITY.search(scope)
                quote_text = m.group(0)
                if cond:  # 'for X if X is included in the scope': the applicability clause is not part of the scope
                    scope = scope[:cond.start()].strip(" ,")
                    quote_text = quote_text[:m.start("scope") - m.start() + cond.start()].rstrip(" ,(")
                    if len(scope) < 3:
                        continue
                before = [c for c in certs if c.end() <= m.start() + 1]
                group = [before[-1] if before else certs[0]]
                for c in reversed(before[:-1]):  # 'ISO 9001 or ISO 13485 certificate, valid for X': X applies to both
                    if re.fullmatch(r"\s*(?:/|\bor\b)\s*", sentence[c.end():group[-1].start()], re.I):
                        group.append(c)
                    else:
                        break
                cert = group[0].group(0)
                source = "requirement"
                if _TENDER_SUBJECT.search(scope) or _NOT_SCOPE.search(scope):
                    continue  # never inferred from the tender's subject; validity/holder wording is not scope
                if _STANDARD_TITLE.match(scope) or not _elements(scope):
                    continue
                sites = [x.group("site").strip() for x in _SITE.finditer(sentence)] + \
                    [x.group(1).strip() for x in re.finditer(r"\bsites?\s*\(\s*([A-Z][A-Za-z .-]{2,30}?)\s*\)", sentence)]
                for c in group:
                    out.append({"certificate": " ".join(c.group(0).split()), "scope": scope, "quote": quote_text.strip(),
                                "elements": _elements(re.sub(r"\s*\([^)]*\)", "", scope)), "source": source,
                                "site": sites[0] if sites else None, "sites": sites})
            for m in _SITE.finditer(sentence):  # a site condition with no other scope phrase
                if not any(r["site"] for r in out):
                    cert = certs[0].group(0)
                    out.append({"certificate": " ".join(cert.split()), "scope": "", "quote": m.group(0).strip(),
                                "elements": [], "source": "requirement", "site": m.group("site").strip()})
            for m in _CMMI_MODEL.finditer(sentence):
                model = _MODEL_NAME[(m.group(1) or m.group(2) or m.group(3)).lower()]
                if not any(r.get("cmmi_model") for r in out):
                    out.append({"certificate": "CMMI", "scope": f"CMMI for {model}", "quote": m.group(0),
                                "elements": [], "source": "requirement", "site": None, "cmmi_model": model})
    return out


# when the requirement applies, not what the certificate must cover: 'if software development is included in the
# scope', 'where the scope of work involves X', 'in case X forms part of the scope (of work)'
APPLICABILITY = re.compile(
    r"\(?\s*\b(?:if|where|wherever|when(?:ever)?|in\s+case|provided\s+that)\b(?:(?!\b(?:if|where|when)\b)[^.;()]){0,100}?"
    r"(?:\b(?:is|are|be|forms?|being)\s+(?:a\s+)?(?:part\s+of|included\s+(?:in|under)|covered\s+(?:in|under|by)|"
    r"within)\s+(?:the\s+)?(?:scope|SoW)\b(?:\s+of\s+(?:work|(?:this|the)\s+(?:project|contract|tender|work|bid)))?|"
    r"\b(?:the\s+)?(?:scope|SoW)(?:\s+of\s+(?:work|(?:this|the)\s+(?:project|contract|tender|work)))?\s+"
    r"(?:includes?|involves?|covers?|has|contains?)\b[^.;()]{0,80}|\bapplicable\s+(?:to|in)\s+(?:the\s+)?(?:scope|SoW)"
    r"(?:\s+of\s+work)?)\s*\)?", re.I)


def applicability_clauses(text: str) -> list[str]:
    """Conditions on when a requirement applies ('if software development is included in the scope'): not a
    certificate scope."""
    return [" ".join(m.group(0).strip(" ()").split()) for m in APPLICABILITY.finditer(text or "")]


_SCOPE_ASKED = re.compile(r"\bscope\b|applicable\s+to|in\s+respect\s+of|(?:shall|should|must)\s+(?:be\s+for|cover|include)|"
                          r"\bvalid\s+for\s+(?!the\s+(?:bid|tender|period)|\d)\w|\bcovering\b", re.I)


def unrecognised_scope(requirement: str) -> str | None:
    """A sentence that names a certificate and seems to ask for a scope, but whose wording `required_scopes` does
    not read: the scope result must then be 'unclear' (needs review), never a silent pass."""
    text = re.sub(r"\b([iI])\.\s?([eE])\.,?", r"\1\2", requirement or "")
    for sentence in re.split(r"(?<=[.;])\s+", text):
        asked = APPLICABILITY.sub(" ", sentence)  # 'if X is included in the scope' says when, not what scope
        if cert_mentions(asked) and _SCOPE_ASKED.search(asked) and not required_scopes(asked):
            if _TENDER_SUBJECT.search(asked):
                continue
            return " ".join(sentence.split())[:240]
    return None


def _table_activities(t: str) -> tuple[str, str] | None:
    """A scope printed as a table (a header row with an 'Activities' / 'Scope' column): the cells of that column."""
    lines = t.splitlines()
    for i, line in enumerate(lines):
        if "|" not in line or not re.search(r"\b(?:activit|scope)", line, re.I):
            continue
        cols = [c.strip().lower() for c in line.split("|")]
        k = next((j for j, c in enumerate(cols) if re.search(r"activit|scope", c)), None)
        if k is None:
            continue
        cells, last = [], i
        for j in range(i + 1, min(len(lines), i + 30)):
            row = lines[j]
            if "|" not in row:
                if cells and row.strip() and not re.match(r"^[-=+\s|]+$", row):
                    break
                continue
            parts = [c.strip() for c in row.split("|")]
            if k < len(parts) and parts[k] and not re.match(r"^[-=+\s]+$", parts[k]):
                cells.append(parts[k])
                last = j
        if cells:
            start = t.find(line)
            end = t.find(lines[last], start) + len(lines[last])
            return "\n".join(cells), t[start:end]
    return None


def certificate_scope(pages: dict[int, str]) -> dict[str, Any] | None:
    """{text, quote, page} of the certificate's own scope statement, or None when it has none readable."""
    for n, t in sorted(pages.items()):
        table = _table_activities(t)
        if table and len(_significant(table[0])) >= 2:
            return {"text": table[0], "quote": table[1][:1500], "page": n, "label": "scope table"}
    for n, t in sorted(pages.items()):
        m = _SCOPE_START.search(t)
        if not m:
            continue
        rest = t[m.end():]
        end = _SCOPE_END.search(rest)
        raw = rest[:end.start()] if end else rest[:900]
        body = raw
        if not end and n + 1 in pages and len(rest) < 400:  # a scope that runs on to the next page
            body += "\n" + pages[n + 1][:400]
        body = _strip_identity(body, pages)
        if re.search(r"\b(?:described|given|listed|detailed|specified|mentioned)\s+in\s+(?:the\s+)?(?:attached\s+)?"
                     r"(?:appendix|annex(?:ure)?|schedule|attachment)", body, re.I):
            continue  # the scope itself is on another page that is not here
        if len(_significant(body)) >= 2:
            return {"text": body, "quote": (t[m.start():m.end()] + raw).strip()[:1500], "page": n,
                    "label": " ".join(m.group(0).split())}
    return None


_ADDRESS = re.compile(r"\b\d{6}\b|\bPIN\b|,\s*India\b|\b(?:road|street|lane|colony|square|sector|plot|nagar|marg|floor|"
                      r"building|society|layout|chowk|estate|phase|district|tehsil|taluka)\b", re.I)
_COMPANY_LINE = re.compile(r"^\s*(?:M/?S\.?\s*)?([A-Z][A-Z0-9&.,()' \-]{3,80}?\b(?:LIMITED|LTD|PVT|PRIVATE|LLP|INC|"
                           r"COMPANY|CORPORATION|CO)\b\.?)\s*$", re.M)
_BOILERPLATE = re.compile(r"management\s+system|\bISO\b|standard|certif|conform|complian|^\s*the\b", re.I)
# a certifying / assessing body's own name (printed in capitals, often before the holder)
def _deocr(s: str) -> str:
    """Undo common OCR digit-for-letter swaps before matching words ('REG1STRAR' -> 'REGISTRAR')."""
    return s.replace("1", "i").replace("0", "o").replace("5", "s")


_CERTIFIER = re.compile(r"certif|assess|registrar|accredit|inspection|audit|quality\s+(?:control|assurance)|"
                        r"\bverification\b", re.I)


def _strip_identity(body: str, pages: dict[int, str]) -> str:
    """Scope text without the holder's name and address lines (layouts that print them after the scope label)."""
    holder = certificate_holder(pages)
    keep = []
    for line in body.splitlines():
        stripped = line.strip()
        if not stripped:
            continue
        address_hits = len(_ADDRESS.findall(stripped))
        if re.search(r"\b\d{6}\b|,\s*India\b", stripped) or re.match(r"^\d+[\w/-]*\s*[,/]", stripped) or \
                address_hits >= 2:
            continue
        if holder and same_entity(stripped, holder["name"]):
            continue
        if _COMPANY_LINE.match(stripped):
            continue
        keep.append(stripped)
    return "\n".join(keep).strip()


def certificate_holder(pages: dict[int, str]) -> dict[str, Any] | None:
    for n, t in sorted(pages.items()):
        m = _HOLDER.search(t)
        if m and not _BOILERPLATE.search(m.group("holder")) and not _CERTIFIER.search(_deocr(m.group("holder"))):
            return {"name": " ".join(m.group("holder").split()).strip(" ,."), "quote": m.group(0).strip(), "page": n,
                    "block": t[m.start():m.start() + 400]}
    for n, t in sorted(pages.items()):  # letters: 'M/s X Pvt. Ltd. has been empanelled'
        m = re.search(r"\bM/s\.?\s+(?P<holder>[A-Z][A-Za-z0-9&.,()' \-]{3,80}?(?:Limited|Ltd\.?|Pvt\.?|LLP|Inc\.?|"
                      r"Company|Corporation))\b", t)
        if m and not _CERTIFIER.search(_deocr(m.group("holder"))):
            return {"name": " ".join(m.group("holder").split()).strip(" ,."), "quote": m.group(0).strip(), "page": n,
                    "block": t[m.start():m.start() + 400]}
    for n, t in sorted(pages.items()):  # layouts that print the holder on a line of its own (not the certifier)
        anchor = re.search(r"certif(?:y|ies)\s+that|awarded\s+to|issued\s+to", t, re.I)
        lines = sorted(_COMPANY_LINE.finditer(t), key=lambda m: (bool(anchor) and m.start() < anchor.start(), m.start()))
        for m in lines:
            if _CERTIFIER.search(_deocr(m.group(1))):
                continue
            return {"name": " ".join(m.group(1).split()).strip(" ,."), "quote": m.group(0).strip(), "page": n,
                    "block": t[m.start():m.start() + 400]}
    return None


def certificate_model(pages: dict[int, str]) -> str | None:
    for t in pages.values():
        m = _CMMI_MODEL.search(t)
        if m:
            return _MODEL_NAME[(m.group(1) or m.group(2) or m.group(3)).lower()]
    return None


_LEGAL = re.compile(r"\b(?:m/?s|the|limited|ltd|private|pvt|llp|inc|co|company|corporation|corp|plc)\b\.?", re.I)


def same_entity(a: str, b: str) -> bool:
    x = re.sub(r"[^a-z0-9 ]", " ", _LEGAL.sub(" ", (a or "").lower()))
    y = re.sub(r"[^a-z0-9 ]", " ", _LEGAL.sub(" ", (b or "").lower()))
    x, y = " ".join(x.split()), " ".join(y.split())
    if not x or not y:
        return False
    return x in y or y in x or SequenceMatcher(None, x, y).ratio() >= 0.85


def _has(word: str, text_words: list[str]) -> bool:
    return any(w.startswith(word[:5]) or (len(word) >= 5 and SequenceMatcher(None, word, w[:len(word) + 2]).ratio() >= 0.85)
               for w in text_words)


def compare_rules(elements: list[dict[str, Any]], scope_text: str) -> list[dict[str, Any]]:
    """Deterministic: an element is covered when every content word of one of its alternatives is in the scope
    text; 'none' when no word is; 'some' otherwise (the LLM decides 'none' and 'some')."""
    words = _words(scope_text)
    out = []
    for e in elements:
        best = "none"
        for alt in ([] if e.get("generic_only") else e["alternatives"]):
            need = _significant(alt)
            hits = [w for w in need if _has(w, words)]
            if need and _content(alt) and len(hits) == len(need):
                best = "covered"
                break
            if hits:
                best = "some"
        out.append({"element": e["element"], "status": "covered" if best == "covered" else "undecided",
                    "rule_hint": best, "method": "rule" if best == "covered" else None, "certificate_words": None})
    return out


COMPARE_SYSTEM = (
    "You compare the scope a tender requires of a certificate with the scope printed on the bidder's certificate. "
    "For each required element answer 'covered' (the certificate scope genuinely includes it, in the same or "
    "different words), 'partly' (only a part of it), 'not_covered', or 'unclear' (the text does not let you decide). "
    "A shared generic word ('services', 'management', 'maintenance', 'facility', 'software') is never enough. A broad certificate scope covers a narrower "
    "need only if it truly includes it: 'IT managed services' does not cover 'housekeeping facility management'; "
    "'software development' does not by itself cover 'data centre operations'. A scope that names only one stage, "
    "part or kind of the required activity (e.g. 'printing of answer sheets' for 'examination management') is "
    "'partly', never 'covered'. Use ONLY the certificate scope text, "
    "never company names, addresses or the certifying body. For covered/partly, give the exact certificate words you "
    "rely on (copied from the scope text). Reply with JSON {\"elements\": [{\"element\": \"...\", \"status\": "
    "\"covered|partly|not_covered|unclear\", \"certificate_words\": \"...\"}]}.")


def compare(elements: list[dict[str, Any]], scope_text: str, llm=None, section: str | None = None) -> list[dict[str, Any]]:
    results = compare_rules(elements, scope_text)
    pending = [r for r in results if r["status"] == "undecided"]
    if pending and llm is not None and getattr(llm, "enabled", False):
        got = llm.json_call(
            "scope_compare", COMPARE_SYSTEM,
            "Required elements:\n" + "\n".join(f"- {r['element']}" for r in pending) +
            f"\n\nCertificate scope (verbatim):\n\"{scope_text[:1500]}\"", max_tokens=600, section=section)
        answers = {str(a.get("element") or "").strip().lower(): a for a in (got or {}).get("elements") or []
                   if isinstance(a, dict)}
        scope_norm = re.sub(r"\s+", " ", norm(scope_text))
        for r in pending:
            a = answers.get(r["element"].strip().lower())
            if not a:
                continue
            status = str(a.get("status") or "").lower()
            words = str(a.get("certificate_words") or "").strip()
            if status in ("covered", "partly"):
                if not words or re.sub(r"\s+", " ", norm(words)) not in scope_norm:
                    r.update(status="not_covered", method="llm (cited words not in the certificate scope)",
                             certificate_words=words or None)
                    continue
                r.update(status=status, method="llm", certificate_words=words)
            elif status in ("not_covered", "unclear"):
                r.update(status=status, method="llm")
    for r in results:
        if r["status"] == "undecided":  # no LLM (or no answer): differing wording cannot be decided by rules
            r.update(status="unclear", method="rule (no LLM decision)")
    return results


def scope_outcome(req: dict[str, Any], cert: dict[str, Any], llm=None, section: str | None = None) -> dict[str, Any]:
    """Evaluate one certificate against one required scope. ``cert``: {file_name, pages, holder_expected}.

    Returns {result: covered|not_covered|mixed|unreadable|holder_mismatch, explanation, scope_check}."""
    pages = cert["pages"]
    holder = certificate_holder(pages)
    check: dict[str, Any] = {"required": {"certificate": req["certificate"], "scope": req["scope"], "quote": req["quote"],
                                          "source": req["source"], "site": req.get("site")},
                             "certificate": cert.get("file_name"), "holder": holder and holder["name"],
                             "actual": None, "elements": [], "method": "rule"}
    if cert.get("holder_expected") and holder and not same_entity(holder["name"], cert["holder_expected"]):
        check["result"] = "holder_mismatch"
        return {"result": "holder_mismatch", "scope_check": check,
                "explanation": f"the certificate is issued to {holder['name']}, not the bidder"}
    if req.get("cmmi_model"):
        held = certificate_model(pages)
        if held:
            ok = held == req["cmmi_model"]
            check.update(actual={"text": f"CMMI for {held}", "quote": None, "page": None},
                         elements=[{"element": req["scope"], "status": "covered" if ok else "not_covered",
                                    "method": "rule", "certificate_words": f"CMMI for {held}"}])
            check["result"] = "covered" if ok else "not_covered"
            return {"result": check["result"], "scope_check": check,
                    "explanation": f"required {req['scope']}; the certificate is CMMI for {held}"}
    actual = certificate_scope(pages)
    elements = list(req["elements"])
    if req.get("cmmi_model"):  # the model is not printed: compare it with the scope statement instead
        elements.append({"element": req["cmmi_model"].lower(), "alternatives": [req["cmmi_model"].lower()]})
    if not actual:
        check["result"] = "unreadable"
        return {"result": "unreadable", "scope_check": check,
                "explanation": f"the scope could not be read on {cert.get('file_name')} (no scope statement found)"}
    check["actual"] = {"text": actual["text"], "quote": actual["quote"], "page": actual["page"], "label": actual["label"]}
    results = compare(elements, actual["text"], llm, section)
    for site in req.get("sites") or ([req["site"]] if req.get("site") else []):
        # a required site must be in the certified scope / site list, not merely in the holder's address
        site_ok = bool(re.search(r"\b" + r"\s+".join(map(re.escape, site.split())) + r"\b", actual["text"], re.I))
        results.append({"element": f"site: {site}", "status": "covered" if site_ok else "not_covered",
                        "method": "rule", "certificate_words": site if site_ok else None})
    check["elements"] = results
    check["method"] = "llm" if any(str(r.get("method", "")).startswith("llm") for r in results) else "rule"
    statuses = {r["status"] for r in results}
    if statuses <= {"covered"}:
        result = "covered"
    elif "unclear" in statuses:
        result = "unclear"
    elif statuses <= {"not_covered"}:
        result = "not_covered"
    else:
        result = "partly"
    check["result"] = result
    covered = [r["element"] for r in results if r["status"] == "covered"]
    missing = [r["element"] for r in results if r["status"] != "covered"]
    expl = {"covered": f"the certificate's scope covers {', '.join(covered)}",
            "not_covered": f"the certificate's scope does not cover {', '.join(missing)}",
            "partly": f"the certificate's scope covers {', '.join(covered) or 'part of it'} but not {', '.join(missing)}",
            "unclear": f"whether the certificate's scope covers {', '.join(missing)} is unclear"}[result]
    return {"result": result, "scope_check": check, "explanation": expl}


RANK = {"covered": 0, "partly": 1, "unclear": 2, "not_covered": 3, "unreadable": 4, "holder_mismatch": 5}


def scope_notes(requirement: str) -> list[str]:
    """Informational only: the requirement refers to 'similar scope' / the tender's own work without naming it."""
    m = _TENDER_SUBJECT.search(requirement or "")
    return [f"the requirement mentions '{m.group(0)}' without naming the scope: no scope test is applied"] if m else []
