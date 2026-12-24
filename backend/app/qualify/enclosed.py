"""Papers the bidder writes or encloses himself (DECISIONS 16): a company profile, bank account details, a covering letter, a tender form, an
undertaking. The row lists them, they never lower it.

What a phrase means depends on its place in the condition: 'an undertaking' is a paper in 'submit an undertaking on stamp paper' and a client in 'work
for a State undertaking'. So a phrase is such a paper only when, at EVERY place where it stands in the condition,
  1. it is the whole thing asked, at least two words: nothing in front narrows it ('State', 'public sector') and nothing behind it says more ('of
     projects', 'that its turnover is ...'), and
  2. the condition asks the bidder to hand it in ('submit', 'enclose', '... to be attached').
Whatever is not clear is no such paper: the row is held and a person looks at it."""
from __future__ import annotations

import re

_PAPER = (r"(?:(?:company|organi[sz]ation(?:al)?|firm(?:'?s)?|bidder(?:'?s)?|corporate)\s+profile|bank\s+(?:account\s+)?details|(?:summary\s+(?:as|on)\s+(?:a\s+|the\s+)?)?cover(?:ing)?\s+(?:letter|page)|"
          r"(?:tender|bid|application)\s+form|undertaking|self[\s-]*(?:declaration|undertaking))")
OWN_PAPER = re.compile(rf"\b{_PAPER}\b", re.I)
_BEFORE = r"(?:(?:a|an|the|its|their|his|with|duly|signed|stamped|filled|filled[\s-]+in|filled[\s-]+up|and|(?:valid\s+)?cop(?:y|ies)\s+of)\s+)*"
_HANDED = r"(?:enclosed|submitted|attached|furnished|provided|uploaded)"
_ASKS = r"(?:submit|enclose|attach|furnish|provide|upload)"
# what may follow the paper without saying anything more about it: where it is written, its form, that it is to be handed in
_TAIL = (r"(?:\s*\(?\s*(?:on\s+(?:a\s+|an\s+|its\s+|their\s+|the\s+|(?:company|bidder|firm)(?:'?s)?\s+)*(?:non-?\s*judicial\s+)?(?:Rs\.?\s*\d+(?:/-)?\s+)?(?:stamp\s+paper|letter\s*-?\s*head)(?:\s+of\s+(?:the\s+)?(?:bidder|company|firm|Rs\.?\s*\d+(?:/-)?))?|"
         r"(?:in|as\s+per)\s+(?:the\s+)?(?:prescribed\s+|given\s+|enclosed\s+)?(?:format|proforma|annexure|form|appendix)(?:\s*-?\s*(?:[A-Z]|\d{1,2}|[IVX]{1,4})\b)?|"
         rf"duly\s+(?:signed|stamped|filled)(?:\s+and\s+(?:signed|stamped))?|(?:is\s+|are\s+|to\s+be\s+|shall\s+be\s+|must\s+be\s+|should\s+be\s+)+{_HANDED})\s*\)?)*")
_WHOLE = re.compile(rf"\W*(?:{_ASKS}\s+)?{_BEFORE}{_PAPER}{_TAIL}\W*", re.I)
_ENDS = re.compile(rf"{_TAIL}\s*(?:$|[.;,:)]|(?:and|as\s+well\s+as|along\s+with|together\s+with)\b)", re.I)
_VERB = re.compile(rf"\b{_ASKS}\b", re.I)
_HANDED_IN = re.compile(rf"\b(?:to|shall|must|should)\s+(?:also\s+)?be\s+(?:\w+\s+)?{_HANDED}\b", re.I)
# the words just in front of a paper that is asked for: an article, a list, the verb itself; never 'from', 'for', 'with', 'of' or a describing word
_IN_FRONT = re.compile(rf"(?:^|[,;:(&/]|\b(?:and|{_ASKS}|{_HANDED}|also|with\s+the\s+bid|along\s+with|together\s+with|copy\s+of|copies\s+of))\s*{_BEFORE}$", re.I)


def _places(condition: str, words: str) -> list[tuple[int, int]]:
    rx = r"\s+".join(re.escape(w) for w in words.split())
    return [m.span() for m in re.finditer(rf"(?<!\w){rx}(?!\w)", condition, re.I)] if rx else []


def _asked_for(condition: str, start: int, end: int) -> bool:
    a = max((m.end() for m in re.finditer(r"[.;]\s+(?=[A-Z(])|\n", condition[:start])), default=0)
    stop = re.search(r"[.;]\s+(?=[A-Z(])|\n|$", condition[end:])
    before, behind = condition[a:start], condition[end:end + stop.start()]
    if not _IN_FRONT.search(before) and not _VERB.match(condition[start:end].lstrip()):
        return False
    if not _ENDS.match(behind) and not _ENDS.match(behind.strip() + "."):
        return False
    return bool(_VERB.search(before) or _VERB.match(condition[start:end].lstrip()) or _HANDED_IN.search(condition[start:end] + behind) or re.search(rf"\bbe\s+{_HANDED}\s*$", before, re.I))


def bidders_own_paper(words: str, condition: str, every: bool = True) -> bool:
    """Is ``words``, as it stands in ``condition``, a paper the bidder writes or encloses himself and is asked to hand in?"""
    words, condition = " ".join(str(words or "").replace("\u2019", "'").split()).strip(" .,;:"), " ".join(str(condition or "").replace("\u2019", "'").split())
    if len(words.split()) < 2 or not _WHOLE.fullmatch(words):
        return False
    found = [_asked_for(condition, a, b) for a, b in _places(condition, words)]
    return bool(found) and (all(found) if every else any(found))
