"""The conditions the judge works with may only ask what the row says.

The judge writes a row's conditions in its own words before it judges. Now and then it adds a widening the tender does not print: 'similar works' of a
tender for a web portal became 'web portal ... (or similar integrated digital ecosystem/IT system development)', and an ERP was 'the same work'. Both
readings use those conditions, so they agree on it. Such an addition is cut out here by rule; a project then has to show what is left.
A widening the row prints itself ('ERP or similar enterprise software', 'etc.', 'any other') stays, also when the judge words it a little differently.
"""
from __future__ import annotations

import re

_KIND = r"(?:similar|equivalent|comparable|related|allied|associated|analogous|akin|like|other|such\s+other|any\s+other|adjacent|corresponding)"
_JOIN = r"(?:\bor\b|\band\b|/|,|\bincluding\b|\bas\s+well\s+as\b|\bplus\b|&)"
_NOUN = r"(?:[A-Za-z][\w/&-]*)"
# 'or similar IT systems', 'and other related software', ', including allied applications', 'or any comparable platform', 'or the like'
_CLAUSE = rf"\s*,?\s*{_JOIN}\s*(?:{_JOIN}\s*)?(?:the\s+|an?\s+|any\s+|some\s+)?(?:other\s+)?{_KIND}\b(?:\s+(?!(?:for|in|at|with|by|from|during|within|to|on|under|as|of)\b){_NOUN}){{0,7}}"
_BRACKET = re.compile(rf"\s*[(\[][^()\[\]]*?(?:{_JOIN}\s*(?:the\s+|an?\s+|any\s+)?(?:other\s+)?{_KIND}\b|^\s*{_KIND}\b|\betc\b)[^()\[\]]*[)\]]", re.I)
_OPEN_BRACKET = re.compile(rf"\s*[(\[]\s*(?:any\s+)?(?:other\s+)?{_KIND}\b[^()\[\]]*[)\]]", re.I)
_PLAIN = re.compile(_CLAUSE, re.I)
_ETC = re.compile(r"\s*,?\s*(?:\betc\b\.?|\band\s+so\s+on\b|\band\s+the\s+like\b|\bor\s+the\s+like\b)", re.I)
# ', or a health-tech solution of any kind', 'or any billing software of like nature'; 'such as student websites or other digital services'
_ANY_KIND = re.compile(rf"\s*,?\s*\bor\s+(?:an?|any|some)\s+[^,;()]{{3,80}}?\s+of\s+(?:any|like|similar|the\s+same|whatever)\s+(?:kind|nature|type|sort)\b", re.I)
_SUCH_AS = re.compile(rf"\s*,?\s*\bsuch\s+as\b[^;()]*?\b(?:or|and)\s+(?:any\s+)?{_KIND}\b[^,;()]*", re.I)
# the row opens its own list: then what the judge repeats is the row's
_ROW_OPENS = re.compile(rf"{_JOIN}\s*(?:the\s+|an?\s+|any\s+)?(?:other\s+)?{_KIND}\b|\betc\b|\bsuch\s+as\b|\be\.\s?g\b|\band\s+so\s+on\b|\bany\s+other\b|\bthe\s+like\b|"
                        rf"[(\[]\s*(?:any\s+)?{_KIND}\b", re.I)


def widening(row: str, condition: str) -> str | None:
    """The words by which the condition asks for less than the row: a widening that the row does not print. None when there is none."""
    if _ROW_OPENS.search(row or ""):
        return None
    for rx in (_BRACKET, _OPEN_BRACKET, _SUCH_AS, _ANY_KIND, _PLAIN, _ETC):
        m = rx.search(condition or "")
        if m and m.group(0).strip():
            return m.group(0)
    return None


def narrow(row: str, condition: str) -> tuple[str, list[str]]:
    """(the condition without what the judge added, the additions)."""
    added: list[str] = []
    for _ in range(4):
        w = widening(row, condition)
        if not w or len(re.findall(r"[A-Za-z]{3,}", condition.replace(w, " "))) < 1:
            break
        added.append(" ".join(w.split()).strip(" ,"))
        condition = re.sub(r"\s+([,.;)])", r"\1", " ".join(condition.replace(w, " ", 1).split())).strip(" ,;")
    return condition, added
