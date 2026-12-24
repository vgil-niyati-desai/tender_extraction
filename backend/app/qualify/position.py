"""What a condition asks of the balance sheet: working capital or liquid assets (current assets less current liabilities) or the current ratio (one
divided by the other), for which years, and how much. Only the condition is read here; checks.check_liquid_assets reads the papers."""
from __future__ import annotations

import re
from dataclasses import dataclass

from . import amounts, periods
from .yearly import Mode, mode_of

RATIO = re.compile(r"\bcurrent\s+ratio\b|\bratio\s+of\s+(?:its\s+)?current\s+assets?\s+(?:to|and)\s+current\s+liabilit", re.I)
# (name as shown, words of the condition, what it is made of): the parts are sub-totals or lines of the balance sheet
OTHER_RATIOS = [
    ("total outside liabilities / net worth", re.compile(r"\b(?:total\s+)?outside\s+liabilit\w+\s*(?:\(\s*TOL\s*\)\s*)?(?:to|/|and|upon)\s*(?:the\s+)?(?:total\s+|tangible\s+)*net[\s-]*worth|\bTOL\s*(?:/|:|to)\s*T?NW\b", re.I)),
    ("debt / equity", re.compile(r"\bdebt\s*(?:-|–|/|:|\s+to\s+|\s)\s*equity(?:\s+ratio)?\b", re.I)),
]
CAPITAL = re.compile(r"liquid\s+assets?|working\s+capital(?!\s+(?:limits?|loans?|facilit\w+|finance|demand|term))|"
                     r"current\s+assets?\s+(?:less|minus|exceed\w*|over|in\s+excess\s+of)\s+(?:the\s+|its\s+)?current\s+liabilit", re.I)
_DAY = re.compile(periods._DAY, re.I)
_PLACE = re.compile(r"\b(?:annexures?|appendix|clause|section|schedule|form|table|para(?:graph)?|page|s(?:r|l)\.?\s*no\.?)\s*[-:]?\s*\(?\d+(?:\.\d+)*\)?", re.I)  # the 4 of 'Annexure 4' is no ratio
_MOST = re.compile(r"\b(?:not\s+(?:be\s+)?(?:more|higher|greater|above)(?:\s+than)?|not\s+(?:to\s+)?exceed\w*|at\s+most|maximum|max\.?|up\s*to|(?<!not )(?<!not be )(?:less|below|under)(?:\s+than)?)\s*$", re.I)
_POSITIVE = re.compile(r"\bpositive\b|\bnot\s+(?:be\s+)?(?:negative|below\s+zero)\b|\bgreater\s+than\s+zero\b", re.I)


@dataclass(frozen=True)
class Asked:
    ratio: bool              # else an amount of rupees
    least: float | None      # rupees, or the ratio; 0.0 with ``positive``
    positive: bool
    mode: Mode
    open: tuple[str, ...]    # what is asked and could not be read
    what: str = "current assets / current liabilities"
    most: float | None = None  # not higher than


def asked(text: str | None, rule: dict | None = None) -> Asked | None:
    """None when the condition does not speak of the balance-sheet position at all."""
    text = text or ""
    name, rx = next(((n, r) for n, r in [*OTHER_RATIOS, (Asked.what, RATIO)] if r.search(text)), (None, None))
    if rx:
        part = _around(text, rx)
        bare = _PLACE.sub(" ", periods.FY.sub(" ", _DAY.sub(" ", part)))
        found = [m for m in re.finditer(r"(?<![\d.,/])(\d{1,2}(?:\.\d{1,3})?)(?:\s*:\s*(\d(?:\.\d+)?))?(?![\d,/%]|\.\d|\s*(?:years?|crores?|lakhs?|months?|financial|days?|out\s+of|of\s+the))", bare) if float(m.group(1)) < 20]
        named = [m for m in found if m.group(2) or "." in m.group(1)] or found
        if len({(m.group(1), m.group(2)) for m in named}) != 1:
            return Asked(True, None, False, mode_of(part), ("the ratio asked",), name)
        m = named[0]
        value = float(m.group(1)) / float(m.group(2) or 1)
        if _MOST.search(bare[:m.start()].rstrip()) or re.match(r"\s*(?:or|and)\s+(?:less|below|lower)\b", bare[m.end():], re.I):
            return Asked(True, None, False, mode_of(bare), (), name, value)
        if name != Asked.what and not re.search(r"\b(?:at\s*least|minimum|not\s+(?:be\s+)?(?:less|lower|below))\b|\bor\s+(?:more|above|better)\b", bare, re.I):
            return Asked(True, None, False, mode_of(part), (f"whether {m.group(0).strip()} is the most or the least",), name)  # a debt ratio is a ceiling as a rule: not guessed
        return Asked(True, value, False, mode_of(bare), (), name)
    if not CAPITAL.search(text):
        return None
    part = amounts.clause(text, "credit")
    ask = amounts.asked(text, "credit", rule)
    least = ask.highest
    if least is None and not ask.open and _POSITIVE.search(part):
        return Asked(False, 0.0, True, mode_of(part), ())
    return Asked(False, least, False, mode_of(part), tuple(ask.open))


def _around(text: str, rx: re.Pattern) -> str:
    """The sentence that names the ratio, without a second demand joined to it ('... together with a credit rating')."""
    m = rx.search(text)
    a = max((x.end() for x in re.finditer(r"[.;]\s+(?=[A-Z(])", text[:m.start()])), default=0)
    b = re.search(r"[.;]\s+(?=[A-Z(])|\b(?:together|along)\s+with\b|\band\s+(?:shall|must|should|also|an?\s)", text[m.end():])
    return text[a:m.end() + (b.start() if b else len(text))]
