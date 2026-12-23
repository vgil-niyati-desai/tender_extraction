"""Does a document look like an unfilled template (a draft never issued), from its page text alone?

Text cannot show whether a signature is present, so the result is worded as "looks like an unfilled template;
signed copy not confirmed", never "unsigned".

Signals (each with the exact trigger text and page):

* strong
  - ``issuing_instruction``: "(To be issued on Client's Letterhead)", "to be printed on company letterhead" ...
  - ``placeholder``: "[insert name]", "[Name of client]", "<client name>", "{{amount}}", "XXXX" where a value
    belongs (the OCR reader's own marks such as "[Signature]" or "[Stamp: ...]" are NOT placeholders)
* medium (counts as strong only together with another sign of a different kind)
  - ``unresolved_choice``: a status/answer field still offering both options, e.g. "Status  Completed / Ongoing",
    "Yes / No" right after a field label (alone it may have been struck out on paper)
* weak
  - ``blank_field``: a field label followed only by underscores or dots ("Name: ________")
  - ``strike_instruction``: "(strike out / delete whichever is not applicable)"

Level: ``template`` when a strong signal (or a medium one backed by another sign) is on the document's own pages; ``warning`` for weak signals only, or when
the strong signals sit in a long contract/order (a tender form reproduced inside a genuine instrument); ``clean``
otherwise. Slashes between ordinary words ("Design / Development") are not choices: only known status/answer pairs
right after a field label count.
"""
from __future__ import annotations

import re
from typing import Any

_INSTRUCTION = re.compile(
    r"\(?\s*(?:to\s+be\s+(?:issued|printed|typed|given|submitted|provided)|(?:issue|print)\s+this)\s+on\s+(?:the\s+)?"
    r"(?:client'?s?|company'?s?|customer'?s?|organi[sz]ation'?s?|employer'?s?|official|issuing\s+authority'?s?)?\s*"
    r"letter\s*-?\s*head\s*\)?|\(\s*on\s+(?:the\s+)?(?:client'?s?|company'?s?|organi[sz]ation'?s?)\s+letter\s*-?\s*head\s*\)",
    re.I)
# '[Signature]', '[Stamp: ...]', '[illegible]', '[seal]', '[logo]' are the OCR reader's marks for what IS on the
# page (a signature image, a stamp), not blanks: they are never placeholders.
_PLACEHOLDER = re.compile(
    r"\[\s*(?:insert|enter|name\s+of|client\s+name|company\s+name|date\s+of|dd[/.-]mm|amount|value\s+of|designation"
    r"|address|project\s+name|number\s+of|place|period|details?\s+of|to\s+be\s+filled)[^\]\n]{0,40}\]"
    r"|<\s*(?:insert|enter|name|date|client|amount|designation|company|address|project)[^>\n]{0,30}>"
    r"|\{\{[^}\n]{1,40}\}\}|(?<![\w*])(?:X{4,}|x{4,})(?![\w*])")
_CHOICES = (r"completed|ongoing|in\s+progress|on-?going|yes|no|satisfactory|unsatisfactory|excellent|good|average|"
            r"poor|successful|unsuccessful|achieved|not\s+achieved")
_FIELD = r"(?:status|project\s+status|performance|work\s+status|whether\s+completed|completion\s+status|rating|remarks)"
_UNRESOLVED = re.compile(rf"\b{_FIELD}\b[^\n/]{{0,25}}?\b({_CHOICES})\s*/\s*({_CHOICES})\b", re.I)
_UNRESOLVED_LINE = re.compile(rf"^\s*({_CHOICES})\s*/\s*({_CHOICES})\s*$", re.I | re.M)
_BLANK = re.compile(r"\b(?:name|date|designation|signature|place|contact\s+(?:number|no\.?)|email|e-mail|mobile|"
                    r"amount|value|period|from|to)\s*[:\-]?\s*(?:_{4,}|\.{6,})\s*(?:$|\n)", re.I | re.M)
_STRIKE = re.compile(r"\(?\s*(?:strike|delete|cross)\s+(?:out|off)?\s*(?:whichever|which\s+ever)\s+(?:is\s+)?"
                     r"not\s+applicable\s*\)?", re.I)
# any bracketed / angled FIELD NAME: '[Bank Name]', '[Name of the Bank]', '[Date]', '[Amount in Rs]', '[PO No.]',
# '<Client Name>' - words ending in (or starting with) a field word; the scanner's own marks for what IS on the page
# ('[Signature]', '[Stamp: ...]', '[Seal]', '[illegible]', '[logo]', '[photo]', '[QR code]') are never placeholders
_FIELD_WORD = r"(?:name|date|amount|no\.?|number|value|address|designation|place|period|title|details?|year|month|" \
              r"city|state|location|figure|sum|rate|reference|ref\.?)"
# the words of a field name may be joined by a slash, '&' or a hyphen, with or without spaces ('[Bank / Financial Institution
# Name]'); a comma or '|' joins field words only ('[Name, Designation]'): before one there may stand a real name that a
# reader copied from a stamp ('[A. B. Kumar | Designation]')
_JOIN = r"(?:\s*[/&]\s*|\s+|\s*-\s*)"
_FIELD_JOIN = r"(?:\s*[/&,|]\s*|\s+)"
# '[Bank / Financial Institution]': nothing but the kind of party that belongs there
_PARTY = r"(?:bank|client|customer|company|organi[sz]ation|institution|institute|department|vendor|bidder|agency|firm|society|employer|purchaser)"
_FIELD_NAME = re.compile(
    rf"\[\s*(?:[A-Za-z][\w&'.-]*{_JOIN}){{0,7}}{_FIELD_WORD}(?:{_FIELD_JOIN}{_FIELD_WORD})*(?:\s+(?:in\s+\w+|of\s+[\w /&]{{1,40}}))?\s*\]"
    rf"|\[\s*{_FIELD_WORD}\s+(?:of|in)\s+[^\]\n]{{1,40}}\]"
    rf"|\[\s*(?:the\s+)?(?:financial\s+)?{_PARTY}(?:{_JOIN}(?:or\s+)?(?:financial\s+)?{_PARTY})*\s*\]"
    rf"|<\s*(?:[A-Za-z][\w&'.-]*{_JOIN}){{0,7}}{_FIELD_WORD}\s*>", re.I)
_SCANNER_MARK = re.compile(r"^[\[<]\s*(?:signature|signed|stamp|seal|illegible|logo|photo|image|qr\s*code|barcode|"
                           r"handwritten|initials?|watermark|emblem|crest)\b", re.I)
# a blank where a NAME / DATE / AMOUNT belongs is an unfilled form (a blank signature / place line is not)
_BLANK_VALUE = re.compile(r"\b(?:name\s+of\s+(?:the\s+)?(?:bank|client|customer|organi[sz]ation|project|firm|company|"
                          r"vendor|bidder|branch|institution)|date|dated|amount|value|period|project|client|bank)\s*"
                          r"[:\-]?\s*"
                          r"(?:_{4,}|\.{6,})", re.I)
LONG_INSTRUMENT = {"Contract", "Agreement", "Work Order", "Purchase Order", "LOI", "Tender Document",
                   "Acceptance of Tender-cum-Order", "Acceptance of Quotation-cum-Order", "Addendum"}


def _signals(page: int, text: str) -> list[dict[str, Any]]:
    out = []

    def add(kind: str, strength: str, m: re.Match) -> None:
        out.append({"kind": kind, "strength": strength, "page": page, "quote": " ".join(m.group(0).split())[:160]})

    for m in _INSTRUCTION.finditer(text):
        add("issuing_instruction", "strong", m)
    seen = set()
    for rx in (_PLACEHOLDER, _FIELD_NAME):
        for m in rx.finditer(text):
            if _SCANNER_MARK.match(m.group(0)) or m.start() in seen:
                continue
            seen.add(m.start())
            add("placeholder", "strong", m)
    for m in _BLANK_VALUE.finditer(text):
        add("blank_value", "strong", m)
    for rx in (_UNRESOLVED, _UNRESOLVED_LINE):
        for m in rx.finditer(text):
            a, b = (x.lower().replace(" ", "") for x in m.groups())
            if a != b:
                add("unresolved_choice", "medium", m)
    for m in _BLANK.finditer(text):
        add("blank_field", "weak", m)
    for m in _STRIKE.finditer(text):
        add("strike_instruction", "weak", m)
    return out


def scan(meta: dict[str, Any], pages: dict[int, str]) -> dict[str, Any]:
    """{level: template|warning|clean, signals: [...], pages_scanned, note}."""
    signals = [s for n, t in sorted(pages.items()) for s in _signals(n, t)]
    if meta.get("document_type") in LONG_INSTRUMENT:
        # an award paper leaves the VENDOR's acceptance block blank ('I, ......, ACCEPT the award ... DATE: ____'):
        # there a blank name / date line is no sign that the paper itself was never filled
        for x in signals:
            if x["kind"] == "blank_value":
                x["strength"] = "weak"
    # cap only on an issuing instruction or a placeholder, or an unresolved choice backed by any other sign: a lone
    # 'Yes / No' or 'Completed / Ongoing' may have been struck out on paper, which page text cannot show
    strong = [s for s in signals if s["strength"] == "strong"]
    medium = [s for s in signals if s["strength"] == "medium"]
    if medium and len({s["kind"] for s in signals}) >= 2:
        strong = strong + medium
    level, note = "clean", ""
    if strong:
        long_instrument = meta.get("document_type") in LONG_INSTRUMENT and len(pages) > 3
        if long_instrument and all(s["page"] > 2 for s in strong):
            level, note = "warning", ("template signs only in later pages of a longer contract/order (likely a form "
                                      "reproduced inside it)")
        else:
            level, note = "template", "looks like an unfilled template; signed copy not confirmed"
    elif signals:
        level, note = "warning", ("weak template signs only (" + ", ".join(sorted({x["kind"] for x in signals}))
                                  + "); not enough to doubt the document")
    for x in signals:  # report a backed-up medium sign as strong
        if x in strong:
            x["strength"] = "strong"
    return {"level": level, "signals": signals[:12], "pages_scanned": sorted(pages), "note": note}


# what a person wrote in PMS about the paper itself. Read as a warning only: it never proves anything.
_NOTE_DOUBT = (
    ("not signed", re.compile(r"\bunsigned\b|\bnot\s+(?:yet\s+)?(?:counter-?\s?)?signed\b|\bno\s+signatures?\b|\bsignature\s+blocks?\b[^.;]{0,60}\b"
                              r"(?:blank|empty)\b|\bsignatory\s+block\s+(?:is\s+)?(?:blank|empty)\b|\bsigned\s+(?:on|by)\s+(?:the\s+)?[\w' ]{1,30}"
                              r"\bside\s+only\b", re.I)),
    ("weak evidence", re.compile(r"\bweak\s+evidence\b|\b(?:not|never)\s+(?:a\s+)?(?:valid\s+)?(?:proof|evidence)\b", re.I)),
    ("made with another company", re.compile(r"\bcounter-?party\b[^.;]{0,80}\bnot\b[^.;]{0,40}", re.I)))
_NOTE_HINT = (
    ("undated", re.compile(r"\bundated\b|\bdate\s+(?:line\s+)?blank\b", re.I)),
    ("something pending", re.compile(r"\b(?:go-?live|deliverables?|work|acceptance|completion)\s+(?:is\s+|still\s+)?pending\b|\bpending\s+(?:go-?live|deliverables?|work)\b", re.I)),
    ("price not readable", re.compile(r"\b(?:price|cost|amount|value|total)s?\b[^.;|]{0,60}\b(?:blacked|whited|blanked)\s+out\b|\b(?:price|cost|amount|value|total)s?\b"
                                      r"[^.;|]{0,40}\b(?:left\s+blank|(?:is|are)\s+blank|hidden|covered|redacted|not\s+legible|illegible|truncated)\b", re.I)))
_SIGNED_BOTH = re.compile(r"\b(?:signed\s+(?:on|by)\s+both|both\s+(?:sides\s+|parties\s+)?(?:have\s+)?signed|signatures?\)?\s*:?\s+for)\b", re.I)
# the sentence is about another file, or about a doubt that is settled
_NOTE_OTHER = re.compile(r"\b(?:another|other|separate|earlier|previous|superseded|replaced|instead\s+of|no\s+longer|resolved)\b", re.I)


def read_note(note: str | None) -> dict[str, Any] | None:
    """{level: template|warning, kind, quote}: what the paper's own PMS note says against it, in the note's words."""
    sentences = [s.strip() for s in re.split(r"(?<=[.;\n])\s+(?=[A-Z\[(\"\d])|\n|\s\|\s", note or "") if s.strip()]
    for level, kinds in (("template", _NOTE_DOUBT), ("warning", _NOTE_HINT)):
        for s in sentences:
            for kind, rx in kinds:
                m = rx.search(s)
                if m and not _NOTE_OTHER.search(s):
                    a = max(0, m.start() - 60)
                    level = "warning" if re.search(r"\bcheck\s+(?:it\s+)?visually\b", s, re.I) else level  # not looked at yet
                    return {"level": level, "kind": kind, "quote": " ".join(s[a:m.end() + 80].split())[:200]}
    return None


def flagged(e: dict[str, Any] | None) -> bool:
    """A paper that alone proves nothing: it looks like an unfilled template, or its PMS note says it is not signed,
    weak evidence or made with another company."""
    return bool(e) and "template" in ((e.get("template") or {}).get("level"), (e.get("pms_note") or {}).get("level"))


def signed_by_both(note: str | None) -> bool:
    """The PMS note says both sides signed. Page text never shows whether a signature is there."""
    return bool(_SIGNED_BOTH.search(note or ""))


def doubt(e: dict[str, Any]) -> str:
    """Why a flagged paper alone proves nothing, in words for the row."""
    note = e.get("pms_note") or {}
    if note.get("level") == "template":
        return f"which PMS notes as {note['kind']} ('{note['quote']}')"
    return "which looks like an unfilled template; signed copy not confirmed"


def describe(result: dict[str, Any], file_name: str | None) -> str:
    triggers = "; ".join(f"'{s['quote']}' (p.{s['page']})" for s in result["signals"] if s["strength"] == "strong")[:300]
    return f"{file_name}: {result['note']} ({triggers})"
