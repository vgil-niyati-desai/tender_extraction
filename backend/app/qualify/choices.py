"""How many of the certificates a condition lists are needed: 'any two of the following', 'minimum 3 out of 5', 'ISO 14001 or CMMI Level 3'."""
from __future__ import annotations

import re

from .amounts import NUMBER_WORDS, number

_N = rf"(?P<n>\d{{1,2}}|{NUMBER_WORDS})\s*(?:\(\s*\w+\s*\)\s*)?"
_ANY_N = re.compile(rf"\b(?:any|at\s*-?\s*least|atleast|minimum(?:\s+of)?|min\.?|either)\s+(?:any\s+)?{_N}(?:\s*(?:nos?\.?|valid|more|or\s+more)\s*)*(?:\w+\s+){{0,3}}?(?:out\s+of|of|from|among(?:st)?)\b|"
                    rf"\b(?P<one>any|one|either)\s+(?:one\s+)?(?:of|from|among(?:st)?)\s+(?:the\s+|these\s+|below\s+)", re.I)
_CERT = re.compile(r"\bISO(?:\s*/\s*IEC)?\s*[:\-]?\s*\d{4,5}(?:-\d(?!\d))?(?:\s*[:\-]\s*(?:19|20)\d{2})?|\bCMMI[^,;/()]{0,25}?(?:level|ML)?\s*[-:]?\s*(?:[1-5]|V|IV|III|II)\b|\bCMMI\b|\bSTQC\b|\bCERT-?In\b|\bPCI[\s-]?DSS\b|\bSOC\s*[123](?:\s+Type\s*(?:II|I|1|2))?", re.I)
# 'CMMI Level 3 or above', 'ISO 9001 or latest version': a grade, no other certificate
_OR = re.compile(r"[\s,/]*\bor\b\s*(?:an?\s+)?(?!(?:above|higher|better|later|latest|newer|more|equivalent|similar|its|any\s+(?:later|higher|equivalent|other\s+equivalent))\b)", re.I)
# words between two certificates that say nothing on whether one of them is enough
_LINK = re.compile(r"\b(?:certif\w+|standards?|compliant|accredit\w+|or\s+(?:above|higher|later|better)|valid|for\s+[\w ]{3,40}|(?:it\s+)?(?:should|must|shall)\s+(?:be|have|hold|possess))\b|\([^()]{0,40}\)", re.I)


def choice(text: str | None) -> tuple[int, str] | None:
    """(how many are needed, the stretch of text that lists them); None when every certificate named is needed."""
    text = text or ""
    for m in _ANY_N.finditer(text):
        tail = re.split(r"(?<!Rs)(?<!No)\.\s+(?=[A-Z])", text[m.end():])[0]
        listed = _CERT.findall(tail)
        n = number(m.group("n")) if m.group("n") else 1
        if n and len(listed) > n:
            return n, tail
    certs = list(_CERT.finditer(text))
    for i in range(len(certs) - 1):  # 'A / B or C': the run of certificates that an 'or' closes
        gap = text[certs[i].end():certs[i + 1].start()]
        if not _OR.fullmatch(_LINK.sub(" ", gap)):
            continue
        first = i
        while first and re.fullmatch(r"[\s,/]*", _LINK.sub(" ", text[certs[first - 1].end():certs[first].start()])) and re.search(r"[,/]", text[certs[first - 1].end():certs[first].start()]):
            first -= 1
        last = i + 1
        while last + 1 < len(certs) and _OR.fullmatch(text[certs[last].end():certs[last + 1].start()]):
            last += 1
        return 1, text[certs[first].start():certs[last].end()]
    return None
