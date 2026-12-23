"""May a row's Meets stand? Only if code understands the WHOLE condition, every word, and finds each thing asked in the evidence.

Two steps, no language model:

1. ``read(text)`` reads a condition from its first to its last word with a small grammar of whole condition forms (turnover, net worth,
   profit, solvency, legal form, age of the company, tax registrations, ISO / CMMI, declarations, head count). Every word must fill a slot
   of a form (figure, direction, years, 'as on' date, scope, paper ...) or stand in ``FILLER``, a short list in which every entry carries
   the reason why it can never restrict anything. One word left over: not understood, and the words are named.
2. ``may_stand(row, verdict, ...)`` compares the forms with what the decision really used. Figures are worked out again from the yearly
   values of the cited evidence; names, dates and validity are looked up on the cited papers. Nothing is taken from the verdict's word.

Everything fails closed: a wording not in the grammar, a slot nobody checked, a paper without a readable name = the Meets does not stand.
The price is reach: many conditions, above all past work, are not understood. That is said, never guessed."""
from __future__ import annotations

import re
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Any

from . import own_paper
from .amounts import NUMBER_WORDS, UNITS, number, read_amounts
from .dates import MONTHS, parse_date

MEETS = "Meets"

# ---------------------------------------------------------------- the reviewed filler: (pattern, why it can never restrict anything)

FILLER: list[tuple[str, str]] = [
    (r"(?:and |& )?(?:the )?(?:supporting |supportive )?documents? required", "a column heading; what follows it is read as papers"),
    (r"eligible countries", "a heading; the country itself is read as part of the condition"),
    (r"(?:commercial|statutory) compliance", "a heading; the registrations after it are read one by one"),
    (r"legal entity(?= *: )", "a heading; the legal form after it is read"),
    (r"(?:quality|security)(?= *: *iso)", "a heading in front of an ISO standard that is itself read"),
    (r"cmmi(?= *: *(?:level|maturity))", "a heading in front of a CMMI level that is itself read"),
    (r"(?:bidding|the bid|participation) is on a sole[- ]bidder basis", "VGIL is checked as the only bidder: every form is compared with the bidder's own papers"),
    (r"held by the lead member", "a sole bidder is its own lead member, and only the bidder's own papers are accepted"),
]

# ---------------------------------------------------------------- normal form of the text

_DASH = dict.fromkeys(map(ord, "–—−‐‑‒"), "-") | dict.fromkeys(map(ord, "’‘`´"), "'") | dict.fromkeys(map(ord, "“”"), '"') | \
    dict.fromkeys(map(ord, "•▪●◦✓✔➢■□"), " ") | {0xa0: " ", 0x200b: "", 0xad: ""}


def normal(text: str | None) -> str:
    """Lower case, one kind of dash and quote, words broken at a line end joined, years written '2024-25'."""
    t = (text or "").translate(_DASH).lower().replace("₹", " rs ")
    t = re.sub(r"(?<=[a-z])-\s+(?=[a-z])", "", t)
    t = re.sub(r"(?<=\d)\s*-\s*(?=\d\d)", "-", t)
    return " ".join(t.split())


# ---------------------------------------------------------------- what a form holds

@dataclass
class Form:
    kind: str
    slots: dict[str, Any] = field(default_factory=dict)
    text: str = ""

    def __getitem__(self, k: str) -> Any:
        return self.slots.get(k)


@dataclass
class Reading:
    understood: bool
    forms: list[Form]
    left: str = ""          # the words the grammar could not place

    @property
    def kinds(self) -> list[str]:
        return list(dict.fromkeys(f.kind for f in self.forms if f.kind != "papers"))


# ---------------------------------------------------------------- the words of the slots

_NUM = rf"(?:\d{{1,3}}|{NUMBER_WORDS})"
_COUNT = rf"(?P<n>{_NUM})(?: ?\( ?(?P<np>{_NUM}) ?\))?"
_CUR = r"(?:indian rupees?|rupees?|inr|rs)\b\.?"
_UNIT = r"(?:crores?|crs?|lakhs?|lacs?)"
_AMOUNT = (rf"(?:(?P<cur>{_CUR}) ?)?(?:(?P<d>\d[\d,]*(?:\.\d+)?)|(?P<w>{NUMBER_WORDS}))(?: ?\( ?(?P<p>{_NUM}) ?\))? ?(?P<u>{_UNIT}|(?:millions?|mn|billions?|bn))?\b\.?"
           rf"(?: ?/ ?-)?(?: ?(?:{_CUR}))?(?: ?\( ?(?:{_CUR} ?)?(?P<r>{NUMBER_WORDS}) (?P<ru>{_UNIT})(?: rupees)?(?: only)? ?\))?(?: only)?")
_MIN = (r"(?:not |no )(?:be )?(?:less|lower|lesser) than|at ?-?least|minimum(?: of)?|min\.?(?: of)?|not (?:be )?below|(?:equal to or|equal or) (?:more|greater) than|"
        r"(?:more|greater) than or equal to|equal to or above|>=|≥")
_MORE = r"(?:more|greater|higher) than|above|over|exceeding|exceeds?|in excess of|>"
_MAX = r"(?:not |no )(?:be )?(?:more|greater|higher) than|not (?:to )?exceed(?:ing)?|up ?to|maximum(?: of)?|max\.?|(?:less|lower) than|below|under|within|<=|≤|<"
_Q = r"(?:(?:financial|fiscal|audited|completed|complete|consecutive|continuous|accounting|full|immediate(?:ly)?|successive|assessment|preceding|previous|past|last) )*"
_YEARS = r"(?:years|year|yrs?\.?|fys|fy|f\.y\.?s?)(?:')?"
_LAST = r"(?:immediate(?:ly)? past|immediate(?:ly)? preceding|immediate(?:ly)? last|last|past|previous|preceding|latest)"
_PRE = r"(?:(?:for|in|during|over|of|as per|within|at the end of) )?(?:(?:a )?(?P<each>each|every|all)(?: (?:financial )?years?)?(?: (?:one )?(?:of|for|in|during))? )?(?:the |its |their )?(?:(?:respective|said) )?"
_FYONE = r"(?:(?:and |for )*(?:fy|f\.y\.?|financial year|ay|a\.y\.?|assessment year)[ .:]*)?(?:\d{4}|\d{2})-\d{2,4}"
_FYLIST = (r"(?:(?:at|as at) the (?:close|end) of )?(?:(?:i\.? ?e\.?|namely|viz\.?|that is|being)[ ,:]*)?(?:(?:for|of|in|during|as per|from|over|between) )?(?:the )?(?:last )?(?P<w>(?:financial years?|fiscal years?|assessment years?|fys?|f\.y\.?s?|ays?|a\.y\.?s?)?)[ .:,(\[]*"
           rf"(?P<list>{_FYONE}(?:[ ,&/]*(?:and|to|till|&|,|/| )[ ,&]*{_FYONE})*)")
_BID = (r"(?:the )?(?:last |due |closing |final )?(?:date (?:and time )?)?(?:of |for )?(?:the )?(?:submission of (?:the |this |its |their )?(?:bids?|tenders?|proposals?|rfp|offers?)|(?:bid|tender|proposal)s?(?: (?:submission|due|closing|opening))? date|(?:bid|tender|proposal)s? (?:submission|due|closing)|"
        r"receipt of (?:the )?bids|submission|bidding|(?:the )?bids?|(?:the )?tender)")
_ISSUE = r"(?:the )?(?:date of )?(?:the )?(?:issue|publication|floating) of (?:the |this )?(?:rfp|tender|nit|bid|eoi)(?: document)?|(?:the )?date of (?:the |this )?(?:rfp|nit|eoi)"
_MON = "|".join(sorted((m for m in MONTHS), key=len, reverse=True))
_DAY = rf"(?:\d{{1,2}}[./-]\d{{1,2}}[./-]\d{{4}}|\d{{1,2}} ?(?:st|nd|rd|th)?(?: day of)?[ ,.'-]*(?:{_MON})[ ,.'-]*\d{{4}}|(?:{_MON}) \d{{1,2}}(?:st|nd|rd|th)?[ ,]+\d{{4}})"
_ASON = rf"(?:as on(?: the)? (?:financial year|fy) (?:ending|ended)(?: on)?|as on|as at|as of|at the time of|ending(?: on| in| with)?|ended(?: on| in)?|on)(?: the)? (?:(?P<day>{_DAY})|(?P<my>(?:{_MON})[ ,.'-]*\d{{4}})|(?P<issue>{_ISSUE})|(?P<bid>{_BID})|(?P<today>date\b))"

# where money comes from: only words that name a line of business; the phrase is compared word for word with what the app checked
_TRADE = (r"(?:it|ites|information|technology|software|hardware|erp|services?|solutions?|business|operations?|indian?|development|implementation|application|applications|maintenance|support|and|or|its|the|their|"
          r"related|developing|implementing|developers?|projects?|works?|consultancy|power|web|mobile|system|integration|domestic|cloud|associated|of|in|as|a|platform)")
_SCOPE = rf"(?:(?:exclusively|only|solely|generated|derived|earned|arising) )*(?:from|out of|by way of) (?P<scope>{_TRADE}(?:[ ,/&]+{_TRADE})*)"

_SUBJECT = (r"(?:(?:the|a|an|any|our) )?(?:(?:sole|prime|interested|prospective|participating|eligible|intending|bidding) )?(?:bidder|tenderer|applicant|agency|company or firm|firm|firms|company|vendor|service provider|bidders|bidding entity|supplier|contractor)"
            r"(?: ?(?:/|or) ?(?:the )?(?:consortium partners?|firm|company|agency|tenderer|(?:oem|original (?:solution|software) developer)(?: ?\( ?osd ?\))?))?(?:'s?)?(?! (?:should|shall|must) not have been)")
# Neutral words, each list with the reason why none of its words can restrict a condition:
#  _MODAL  says that the condition is a duty; which duty is said by the words after it
#  _HAVE   says that the bidder has, shows or hands in the thing named after it; the thing itself is always a slot of its own
#  _PLAIN  articles, 'be', and words that ask for a certificate or registration in force (which is checked in any case)
_MODAL = r"(?:should|shall|must|has to|have to|needs? to|(?:is|are) (?:required|expected|obliged) to|be able to|will|also|necessarily|mandatorily|compulsorily)"
_HAVE = (r"(?:have|has|having|had|possess(?:es|ing|ed)?|(?:be )?in possession of|hold(?:s|ing)?|held|own|maintain(?:s|ed|ing)?|demonstrate[sd]?|show(?:s|n|ed)?|exhibit(?:ed)?|attain(?:ed)?|achieved?|clocked|recorded|reported|posted|generated|obtained|"
         r"acquired|secured|submit(?:ted)?|furnish(?:ed)?|provided?|produced?|enclosed?|attach(?:ed)?|upload(?:ed)?|present|fulfil|satisfy|copies of|a copy of|proof of)")
_PLAIN = r"(?:a|an|the|its|their|be|been|is|are|valid|active|current|live|unexpired|existing|both|following|the following|as under|as follows|with)"
_GLUE = rf"(?:{_MODAL}|{_HAVE}|{_PLAIN}|and be|to be|registered a|of|for)"

_words: dict[str, re.Pattern] = {}


def _rx(p: str) -> re.Pattern:
    if p not in _words:
        _words[p] = re.compile(rf"(?:{p})(?![a-z0-9]|\.\d)")
    return _words[p]


_GAP = re.compile(r"[\s,:()\[\]\"'*]*")          # marks between the words of one condition: no meaning of their own
_BREAK = re.compile(r"(?:[\s.,;:()\[\]\"'*/-]|(?<![a-z0-9])(?:\(?(?:[a-h]|\d{1,2}|i{1,3}|iv|vi{0,3})(?:[.)](?!\d)))|(?<![a-z])o (?=iso))*")   # ... and between conditions, with '1.', 'a)', 'ii.'


class _Reader:
    """One reading of one text: ``far`` is the furthest place any slot reached, where the words left over begin."""

    def __init__(self, text: str):
        self.t, self.far, self.steps, self.dead = text, 0, 0, set()

    def at(self, p: str, i: int) -> re.Match | None:
        self.steps += 1
        if self.steps > 60000:
            raise _TooLong
        m = _rx(p).match(self.t, i)
        if m and m.end() > i:
            self.far = max(self.far, _GAP.match(self.t, m.end()).end())
            return m
        return None


def _lead(r: _Reader, i: int, extra: str = r"$^") -> int:
    """The place after the subject (once) and any neutral words: 'The bidder should have a valid ...'."""
    subject = False
    while True:
        m = None if subject else r.at(_SUBJECT, i)
        subject = subject or bool(m)
        m = m or r.at(_MODAL, i) or r.at(_HAVE, i) or r.at(_PLAIN, i) or r.at(extra, i)
        if not m:
            return i
        i = _GAP.match(r.t, m.end()).end()


class _TooLong(Exception):
    pass


# ---------------------------------------------------------------- readers of single slots: (end, name, value) or None

def _count(m: re.Match) -> int | None:
    n, p = number(m.group("n")), m.group("np")
    return n if not p or number(p) == n else None


def _amount(r: _Reader, i: int) -> tuple[int, str, Any] | None:
    if m := r.at(r"(?P<p>\d{1,3}(?:\.\d+)?) ?(?:%|per ?cent) of (?:the )?(?:total )?(?:estimated|tender(?:ed)?|project) (?:project |tender |contract )?(?:cost|value)(?: put to tender| of (?:the )?(?:work|tender|project|contract))?"
                 r"(?: ?\( ?= rs (?P<v>[\d,.]+) lakh ?\))?", i):
        return m.end(), "amount", float(m.group("v").replace(",", "")) * 1e5 if m.group("v") else ("share", float(m.group("p")) / 100)
    m = r.at(_AMOUNT, i)
    if not m:
        return None
    n = float(m.group("d").replace(",", "")) if m.group("d") else number(m.group("w"))
    unit = (m.group("u") or "").rstrip(".")
    if n is None or m.group("p") and number(m.group("p")) != n:
        return None
    if unit in ("million", "millions", "mn", "billion", "billions", "bn") and not m.group("cur"):
        return None  # millions of what?
    value = round(n * UNITS.get(unit, 1.0), 2)
    if not unit and (value < 1e5 or not (m.group("cur") or re.fullmatch(r"\d{1,3}(?:,\d\d)+,\d{3}(?:\.\d+)?", m.group("d") or ""))):
        return None  # a bare number, or a figure whose unit was lost
    if m.group("r") and abs(number(m.group("r")) * UNITS[m.group("ru")] - value) > 1:
        return None
    return m.end(), "amount", value


def _direction(r: _Reader, i: int) -> tuple[int, str, Any] | None:
    for p, v in ((_MIN, "min"), (_MAX, "max"), (_MORE, "more")):
        if m := r.at(p, i):
            return m.end(), "dir", v
    return None


def _after(r: _Reader, i: int) -> tuple[int, str, Any] | None:
    m = r.at(r"(?:or|and|&) (?:more|above|higher)|(?:at|as) (?:a |the )?(?:minimum|least)", i)
    return (m.end(), "dir", "min") if m else None


def _k_of_n(r: _Reader, i: int) -> tuple[int, str, Any] | None:
    m = r.at(rf"(?:(?:in|for|during) )?(?:(?:at least|any|minimum) )*(?P<k>{_NUM})(?: ?\( ?\d+ ?\))? (?:out )?of (?:the )?(?:{_LAST} )?{_COUNT} (?P<q>{_Q}){_YEARS}", i)
    if not m or (n := _count(m)) is None or not 0 < (number(m.group("k")) or 0) <= n:
        return None
    return m.end(), "years", {"n": n, "k": number(m.group("k")), "audited": "audited" in m.group("q"), "ay": "assessment" in m.group("q")}


def _years(r: _Reader, i: int) -> tuple[int, str, Any] | None:
    if got := _k_of_n(r, i):
        return got
    if (m := r.at(rf"{_COUNT}-years?(?= (?:average|avg))", i)) and (n := _count(m)):
        return m.end(), "years", {"n": n}
    for p in (rf"{_PRE}{_LAST} {_COUNT} (?P<q>{_Q}){_YEARS}", rf"{_PRE}{_COUNT} (?P<q>(?:{_LAST} |financial |fiscal |audited |assessment ){_Q}){_YEARS}"):
        m = r.at(p, i)
        if m and (n := _count(m)):
            return m.end(), "years", {"n": n, "audited": "audited" in m.group("q"), "ay": "assessment" in m.group("q"), "each": bool(m.group("each"))}
    m = r.at(rf"(?:in |for )?all (?:the |these )?(?:{_COUNT} )(?P<q>{_Q}){_YEARS}", i)
    if m and (n := _count(m)):
        return m.end(), "all_years", n
    m = r.at(rf"(?:(?:for|in|during|of|as per|at the end of) )?(?:the )?{_LAST} (?P<q>(?:(?:audited|completed|published) )*)(?:financial |fiscal )?(?:year|fy)", i) or \
        r.at(rf"(?:(?:for|in|during|of) )?(?:the )?{_LAST} (?P<q>(?:audited |completed )?)financial (?:year|fy)", i)
    if m:
        return m.end(), "years", {"n": 1, "audited": "audited" in m.group("q")}
    m = r.at(rf"{_PRE}(?:financial |fiscal )years", i)  # '... for the respective financial years (i.e. ...)': the list must follow
    if m:
        return m.end(), "years", {"n": None, "each": bool(m.group("each"))}
    return None


def _fy_list(r: _Reader, i: int) -> tuple[int, str, Any] | None:
    m = r.at(_FYLIST, i)
    if not m:
        return None
    word, items = m.group("w"), m.group("list")
    marked = bool(word) or bool(re.search(r"fy|f\.y|year|ay|a\.y", items))
    ay = bool(re.search(r"assessment|\bay|\ba\.y", word + " " + items))
    if ay and re.search(r"financial|fiscal|\bf\.?y", word + " " + items):
        return None
    starts = []
    for x in re.finditer(r"(?P<to>(?:to|till) (?:(?:fy|f\.y\.?|financial year|ay|a\.y\.?|assessment year)[ .:]*)?)?(?P<a>\d{4}|\d{2})-(?P<b>\d{2,4})(?!\d)", items):
        a, b = x.group("a"), x.group("b")
        if len(a) == 2 and not marked:
            return None
        s = int(a) if len(a) == 4 else 2000 + int(a)
        if int(b) % 100 != (s + 1) % 100 or len(b) == 3 or not 2000 <= s <= 2045:
            return None
        if x.group("to") and starts and s > starts[-1]:
            starts += range(starts[-1] + 1, s)
        starts.append(s)
    return m.end(), "fys", tuple(sorted({s - 1 if ay else s for s in starts}))


def _as_on(r: _Reader, i: int) -> tuple[int, str, Any] | None:
    if m := r.at(r"(?:ending(?: on)?|as on)(?: the)? 31(?:st)? march of the (?:previous|last|preceding) financial year", i):
        return m.end(), "as_on", "last"  # the last completed year, as without the words
    m = r.at(_ASON, i)
    if not m:
        return None
    if m.group("day"):
        d = parse_date(m.group("day"))
        return (m.end(), "as_on", d) if d else None
    if m.group("my"):
        w = re.match(rf"({_MON})\D*(\d{{4}})", m.group("my"))
        return m.end(), "as_on", date(int(w.group(2)), MONTHS[w.group(1)], 31 if MONTHS[w.group(1)] == 3 else 28)
    return m.end(), "as_on", "issue" if m.group("issue") else "bid"


def _simple(name: str, p: str, value: Any = True) -> Callable[[_Reader, int], tuple[int, str, Any] | None]:
    def f(r: _Reader, i: int) -> tuple[int, str, Any] | None:
        m = r.at(p, i)
        return (m.end(), name, value) if m else None
    return f


def _scope(r: _Reader, i: int) -> tuple[int, str, Any] | None:
    m = r.at(_SCOPE, i)
    if not m:
        return None
    s = re.sub(r"[ ,/&]+(?:in|of|and|or|the|as|a)$", "", m.group("scope"))
    return m.start("scope") + len(s), "scope", s


_subject = _simple("subject", _SUBJECT)
_glue = _simple("glue", _GLUE)
_audit_source = _simple("source", r"(?:as per|based on|according to)(?: the| its| their)? (?P<l>(?:last |latest )?)(?:published )?audited (?:financial (?:statements?|reports?)|balance sheets?|annual accounts|accounts|annual reports?)")


def _source(r: _Reader, i: int) -> tuple[int, str, Any] | None:
    m = r.at(r"(?:as per|based on|according to)(?: the| its| their)? (?P<l>(?:last |latest )?)(?:published )?audited (?P<w>financial (?:statements?|reports?)|balance sheets?|annual accounts|accounts|annual reports?)", i)
    if m:
        return m.end(), "source", "last" if m.group("l") else "audited"
    m = r.at(r"audited (?:balance sheets?|financial statements?|accounts)", i)  # '... the last three financial years' audited balance sheet'
    return (m.end(), "source", "audited") if m else None


# ---------------------------------------------------------------- one condition: a head, then its slots in any order, each at most once

_REPEAT = {"glue", "subject"}


def _merge(slots: dict[str, Any], name: str, value: Any) -> dict[str, Any] | None:
    """The slots with one more; None when it contradicts what is there: a second figure, a second period = another condition."""
    if name in _REPEAT:
        return {**slots, name: True}
    if name not in slots:
        return {**slots, name: value}
    if slots[name] == value and name in ("dir", "as_on", "fys", "each", "source", "mode", "alive", "by_ca"):
        return slots
    if name == "dir" and {slots[name], value} == {"min", "more"}:
        return {**slots, "dir": "more"}  # the stricter of the two
    return None


def _slots(r: _Reader, i: int, readers: list[Callable], slots: dict[str, Any], done: Callable[[dict[str, Any]], bool]) -> Iterator[tuple[int, dict[str, Any]]]:
    j = _GAP.match(r.t, i).end()
    for f in readers:
        got = f(r, j)
        if got and (new := _merge(slots, got[1], got[2])) is not None:
            yield from _slots(r, got[0], readers, new, done)
    if done(slots):
        yield i, slots


def _money(kind: str, head: Callable, extra: list[Callable], done: Callable[[dict[str, Any]], bool]) -> Callable[[_Reader, int], Iterator[tuple[int, Form]]]:
    readers = [_years, _fy_list, _as_on, _source, _scope, _simple("each", r"(?:in )?(?:each|every) (?:financial )?year"), _simple("glue", r"per (?:financial )?(?:year|annum)"), head, *extra, _amount, _direction, _after, _subject, _glue]

    def f(r: _Reader, i: int) -> Iterator[tuple[int, Form]]:
        for end, s in _slots(r, i, readers, {}, lambda s: "head" in s and done(s)):
            yield end, Form(kind, {k: v for k, v in s.items() if k not in ("glue", "subject")}, r.t[i:end])
    return f


def _turnover_head(r: _Reader, i: int) -> tuple[int, str, Any] | None:
    m = r.at(r"(?P<q>(?:(?:minimum|min\.?|overall|total|aggregate|cumulative|combined|audited|average|avg\.?|annual|yearly|financial|gross|and) )*)(?:turn ?-?over|maat)", i)
    if not m:
        return None
    q = m.group("q") + (" average" if m.group(0).endswith("maat") else "")
    mode = "average" if re.search(r"average|avg", q) else "total" if re.search(r"total|aggregate|cumulative|combined", q) else "each"
    return (m.end(), "head", mode) if not (mode == "average" and re.search(r"total|aggregate|cumulative|combined", q)) else None


_net_worth_head = _simple("head", r"(?:minimum )?net[ -]?worth")
_positive = _simple("positive", r"positive|not (?:be )?negative")


def _in_any(r: _Reader, i: int) -> tuple[int, str, Any] | None:
    """'in any of the last three years' of a figure: one year or every year? Read the strict way."""
    got = _not_in_any(r, i)
    return (got[0], "years", {**got[2], "never": False, "each": True}) if got else None


def _none_negative(r: _Reader, i: int) -> tuple[int, str, Any] | None:
    m = r.at(rf"not be negative in any of (?:the )?{_LAST} {_COUNT} (?P<q>{_Q}){_YEARS}", i)
    return (m.end(), "years", {"n": n, "audited": "audited" in m.group("q"), "ay": False, "positive": True}) if m and (n := _count(m)) else None


_by_ca = _simple("by_ca", r"(?:as |duly )*certified by (?:a |the |its |their )?(?:practi[sc]ing )?(?:chartered accountants?|statutory auditors?|ca)")
_BY_TIME = r"(?P<u>days?|months?|years?)"


def _not_in_any(r: _Reader, i: int) -> tuple[int, str, Any] | None:
    m = r.at(rf"in any (?:one )?of (?:the )?{_LAST} {_COUNT} (?P<q>{_Q}){_YEARS}", i)
    return (m.end(), "years", {"n": n, "audited": "audited" in m.group("q"), "ay": False, "never": True}) if m and (n := _count(m)) else None


_turnover = _money("turnover", _turnover_head, [_simple("mode", r"\(?average of", "average"), _simple("mode", r"on (?:an )?average", "average"), _simple("mode", r"(?:taken |put |all )together|in total|in aggregate|cumulatively", "total"), _by_ca, _in_any], lambda s: "amount" in s and (s.get("years") or {"n": 1}).get("n", 1) is not None or "amount" in s and "fys" in s)
_net_worth = _money("net_worth", _net_worth_head, [_none_negative, _positive, _by_ca], lambda s: ("positive" in s or (s.get("years") or {}).get("positive") or "amount" in s) and ("dir" not in s or "amount" in s))
_profit_head = _simple("head", r"profit[ -]?making(?: (?:company|entity|firm|organi[sz]ation))?|profitable(?: (?:company|entity|firm|organi[sz]ation))?|(?:(?:made|earned|earning|make|making|positive) )?(?:a )?(?:net )?profits?(?: after tax(?:es)?(?: ?\( ?pat ?\))?)?")
_no_loss = _simple("head", r"not (?:have )?(?:incurred|made|suffered)(?: an?y?)?(?: net)? loss(?:es)?|not be (?:a )?loss[- ]making(?: (?:company|firm|entity|organi[sz]ation))?", "no loss")
_profit = _money("profit", _profit_head, [_no_loss, _not_in_any, _by_ca], lambda s: ("dir" not in s or "amount" in s) and (s["head"] == "no loss" or not (s.get("years") or {}).get("never")))
_solvency_head = _simple("head", r"(?:(?:valid|latest|bank|bankers?'?s?) )*solvency certificates?|bank solvency|solvent (?:to the extent of|up to|for)|solvency")


def _bank(r: _Reader, i: int) -> tuple[int, str, Any] | None:
    m = r.at(r"(?:(?:as per|through|by|against|by way of) (?:a |the )?certificates? )?(?:from|issued by|certified by|of) (?:(?:a|any|its|their|the|bidder's|the bidder's) )*(?P<k>(?:(?:nationali[sz]ed|scheduled|commercial) (?:(?:or|/) )?)*)(?:bankers?|banks?)", i)
    if not m:
        return None
    k = m.group("k")
    return m.end(), "bank", "scheduled" if "scheduled" in k and " or" not in k.replace("scheduled or commercial", "") else "nationalised" if "national" in k and "scheduled" not in k else "scheduled" if k.strip() else "any"


def _fresh(r: _Reader, i: int) -> tuple[int, str, Any] | None:
    """How old the certificate may be: 'issued within six months before the bid date', 'not older than one year from the bid date'."""
    m = r.at(rf"(?:(?:which|and|it|should|shall|must|have|been|be) )*(?:(?:issued|dated|obtained) )?(?:not (?:be )?(?:older|earlier|more) than|within)(?: the)?(?: last| preceding)? {_COUNT} {_BY_TIME}(?: (?:before|prior to|preceding|from|of|as on|on)(?: the)? {_BID})?", i)
    if not m or not (n := _count(m)):
        return None
    return m.end(), "fresh_days", n * {"d": 1, "m": 30, "y": 365}[m.group("u")[0]]


def _dated_after(r: _Reader, i: int) -> tuple[int, str, Any] | None:
    m = r.at(rf"(?:(?:issued|dated|obtained) )?(?:on or after|after|not (?:earlier than|before))(?: the)? (?P<d>{_DAY})", i)
    return (m.end(), "after", d) if m and (d := parse_date(m.group("d"))) else None


_solvency = _money("solvency", _solvency_head, [_bank, _fresh, _dated_after, _simple("glue", r"submit|furnish|provide|produce|enclose|certificate|worth|(?:shall|should|must) be (?:submitted|furnished|enclosed|provided)")], lambda s: "amount" in s and "scope" not in s and not {"years", "fys", "as_on"} & set(s))

def _erosion(r: _Reader, i: int) -> Iterator[tuple[int, Form]]:
    m = r.at(rf"(?:(?:and )?(?:the )?net[ -]?worth(?: of (?:the )?(?:bidder|firm|company|agency))? )?(?:(?:should|shall|must|has|have) )*not (?:have )?(?:been )?eroded by more than (?P<p>\d{{1,2}}) ?(?:%|percent|per ?cent)?(?: ?\([a-z ]+(?:percent|per ?cent)?\))?", i)
    if m and re.search(r"%|per ?cent", r.t[m.start():m.end() + 2]):
        j = _GAP.match(r.t, m.end() + (r.t[m.end():m.end() + 1] == "%")).end()
        if (y := _years(r, j)) and y[1] == "years":
            yield y[0], Form("erosion", {"years": y[2], "percent": int(m.group("p"))}, r.t[i:y[0]])


# ---------------------------------------------------------------- legal form

_ACT = (r"(?:the )?(?:(?:relevant|applicable|appropriate|respective) (?:indian )?(?:acts?|laws?)|laws? of india|indian laws?|(?:indian )?(?:compan(?:y|ies) act|(?:indian )?partnerships? act|(?:limited liability partnerships?|llps?)(?: ?\( ?llps?\)?)? act|llp act|societies registration act|co-?operative societies act)"
        r"(?:(?:,? ?\(?of\)?)?,? ?(?:18|19|20)\d\d(?: ?(?:/|or|and|&) ?(?:(?:the )?(?:indian )?compan(?:y|ies) act,? ?)?(?:19|20)\d\d)*)?)")
_AMENDED = r"(?: ?\(?(?:as amended(?: till date| from time to time| up ?to date)?|(?:and|or) (?:any )?(?:subsequent )?amendments? thereto|(?:and|or) any amendments? thereof|or (?:any |the )?(?:previous|earlier|prior) compan(?:y|ies) (?:law|act)s?)\)?,?)*"
_FORMS_OF = [  # (what the wording names, does a public limited company fill it?)
    (r"(?:public ?/ ?private|private ?/ ?public|(?:a )?(?:private limited|public limited|private|public) or (?:a )?(?:private|public)) (?:limited|ltd\.?) compan(?:y|ies)", {"company"}),
    (r"(?:pvt\.?|private) (?:ltd\.?|limited) ?/ ?public (?:ltd\.?|limited)(?: compan(?:y|ies))?", {"company"}),
    (r"public (?:limited|ltd\.?) compan(?:y|ies)", {"public"}), (r"private (?:limited|ltd\.?) compan(?:y|ies)", {"private"}),
    (r"government compan(?:y|ies)|government organi[sz]ation|public sector undertakings?|psus?|pses?", {"government"}),
    (r"(?:limited )?compan(?:y|ies)|body corporate", {"company"}), (r"legal entit(?:y|ies)|entit(?:y|ies)|organi[sz]ation", {"any"}),
    (r"limited liability partnerships?(?: firms?)?(?: ?\( ?llps?\)?)?|llps?(?: firms?)?", {"llp"}), (r"partnerships?(?: firms?)?", {"partnership"}),
    (r"(?:sole )?propriet(?:orship|ary)(?: (?:firms?|concerns?))?", {"proprietorship"}), (r"co-?operative societ(?:y|ies)|societ(?:y|ies)|trusts?|institutions?", {"society"}),
    (r"consortium(?: ?/ ?joint venture)?|joint ventures?", {"consortium"}), (r"firms?", {"firm"})]
_REG = rf"(?:(?:(?:duly |legally )?(?:registered|incorporated|formed|established|constituted)|(?=within the meaning of|as defined))(?: and incorporated)?(?: in india)?(?: ?\(?(?:registered )?(?:under|as per|within the meaning of|as defined (?:in|under)) (?P<act>{_ACT})\)?{_AMENDED}(?:,? ?(?:or|and|&|/) (?P<act2>{_ACT})\)?{_AMENDED})*)?(?: in india)?(?: as a (?:company|legal entity))?)"


def _entity_one(r: _Reader, i: int) -> Iterator[tuple[int, dict[str, Any]]]:
    """One legal form with what is said of it: 'a company incorporated in India under the Companies Act, 1956'."""
    word = r"(?:either|a|an|the|any|valid|duly|registered|incorporated|legally|single|legal(?! entit)|indian(?! compan\w+ act| partnership act))"
    m = r.at(rf"{word}(?: {word})*", i)
    lead, j = (m.group(0) if m else ""), (_GAP.match(r.t, m.end()).end() if m else i)
    for p, fills in _FORMS_OF:
        if m := r.at(p, j):
            one = {"fills": fills, "india": "indian" in lead}
            k = _GAP.match(r.t, m.end()).end()
            q = r.at(r"in india " + _REG, k) or r.at(_REG, k)
            if q:
                if " act" in q.group(0) and not _company_act(q.group(0)):
                    one = {**one, "fills": one["fills"] - {"any", "company", "public", "private"} or {"another act"}}
                yield q.end(), {**one, "india": one["india"] or "in india" in q.group(0), "act": _company_act(q.group(0))}
            if q := r.at(r"in india", k):
                yield q.end(), {**one, "india": True}
            if "consortium" in fills and (q := r.at(r"subject to clause [\d.]*\d", k)):
                yield q.end(), one
            yield m.end(), one
    if q := r.at(_REG, i):  # 'should be registered under the Companies Act, 1956', 'shall be registered in India'
        if re.search(r"in india|act", q.group(0)):
            act = _company_act(q.group(0))
            yield q.end(), {"fills": {"company"} if act else {"any"} if " act" not in q.group(0) else {"partnership"}, "india": "in india" in q.group(0), "act": act}


def _company_act(text: str) -> bool:
    return bool(re.search(r"compan(?:y|ies) act|laws? of india|indian laws?|(?:relevant|applicable|appropriate|respective) (?:indian )?(?:act|law)", text))


def _entity(r: _Reader, i: int) -> Iterator[tuple[int, Form]]:
    j = i
    if m := r.at(_SUBJECT + r"(?= (?:should|shall|must|has to|needs to|is|are)\b)", i):
        j = _GAP.match(r.t, m.end()).end()
    while m := r.at(r"(?:should|shall|must|has to|needs to|also|either|be|is|are)", j):
        j = _GAP.match(r.t, m.end()).end()

    def more(k: int, got: list[dict[str, Any]]) -> Iterator[tuple[int, list[dict[str, Any]]]]:
        for end, one in _entity_one(r, k):
            new = [*got, one]
            sep = re.compile(r"[\s,;/()\-]*(?:(?:or|and/or|such as|namely|like|i\.e\.)(?![a-z])[\s,/()\-:]*)?(?:(?:[a-h]|\d)[.)]\s*)?").match(r.t, end)
            if sep.end() > end:
                yield from more(sep.end(), new)
            yield end, new
    for end, ones in more(j, []):
        m = r.at(r"[ ,]*(?:incorporated|registered) in india", end)
        yield (m.end() if m else end), Form("entity", {"any_of": ones, "india": bool(m)}, r.t[i:end])


# ---------------------------------------------------------------- how long the company exists

_ALIVE = r"(?:in (?:continuous )?existence|in (?:continuous )?operations?|existed|registered|in (?:the )?business|operational|operating|operations?|functioning|functional|existing|existence|active|standing|set up|incorporated|established|founded|formed|set up)"


def _span(r: _Reader, i: int) -> tuple[int, str, Any] | None:
    m = r.at(rf"(?:(?:for|since|of|from) )?(?:(?:the|a) )?(?:(?P<d>{_MIN}|{_MORE}|{_MAX}) )?(?:the )?(?:(?:{_LAST}) )?(?:(?P<d2>{_MIN}) )?(?:period of )?{_COUNT} ?\+?(?: or more)? (?:(?:completed|full|complete|consecutive|continuous|financial) )*{_YEARS}", i)
    if not m or not (n := _count(m)):
        return None
    d = m.group("d")
    limit = "min" if not d or re.fullmatch(_MIN, d) else "more" if re.fullmatch(_MORE, d) else "max"
    return m.end(), "span", (n, limit)


_trade_field = _simple("x", "x")


def _field(r: _Reader, i: int) -> tuple[int, str, Any] | None:
    """The line of work the years must be in: compared word for word with what the app looked for."""
    m = r.at(rf"(?:in the (?:business|field|area|domain) of|in|of(?= (?:it|software|information|erp)\b)|as an?) (?!india\b|existence|operation|business)(?P<f>{_TRADE}(?:[ ,/&]+{_TRADE})*)", i)
    if not m:
        return None
    f = re.sub(r"[ ,/&]+(?:in|of|and|or|the|as|a)$", "", m.group("f"))
    return m.start("f") + len(f), "field", f


def _field_named(r: _Reader, i: int) -> tuple[int, str, Any] | None:
    """'in the IT / software development field', 'in the software industry', 'providing IT services'."""
    m = r.at(rf"(?:active )?in the (?P<f>{_TRADE}(?:[ ,/&]+{_TRADE})*?) (?:field|industry|sector|domain|business)", i) or r.at(rf"(?:in )?(?:providing|engaged in|dealing in|working in|active in|carr(?:ied|ying) out|undertaking|delivering|doing|the provision of)(?: the (?:business|field|area) of)? (?P<f>{_TRADE}(?:[ ,/&]+{_TRADE})*)", i)
    if not m:
        return None
    f = re.sub(r"[ ,/&]+(?:in|of|and|or|the|as|a)$", "", m.group("f"))
    return (m.end() if m.end() > m.end("f") else m.start("f") + len(f)), "field", f


def _founded(r: _Reader, i: int) -> tuple[int, str, Any] | None:
    if m := r.at(r"since (?:the year )?(?P<y>(?:19|20)\d\d)(?: or (?:earlier|before))?", i):
        return m.end(), "founded_by", date(int(m.group("y")), 1, 1)
    m = r.at(rf"since(?: at least)? (?P<d>{_DAY})", i)
    if m and (d := parse_date(m.group("d"))):
        return m.end(), "founded_by", d
    m = r.at(rf"(?:incorporated|established|founded|formed|registered|(?:the )?date of incorporation(?: of the (?:bidder|company|firm))? (?:should|shall|must) be)(?: in india)? (?:on or before|before|prior to|not later than|by)(?: the)? (?P<d>{_DAY})", i)
    return (m.end(), "founded_by", d) if m and (d := parse_date(m.group("d"))) else None


def _since(r: _Reader, i: int) -> tuple[int, str, Any] | None:
    m = r.at(rf"(?:from|before|prior to|preceding|as on|as of|from the) (?:(?P<b>{_BID})|(?P<issue>{_ISSUE}))", i)
    return (m.end(), "as_on", "issue" if m.group("issue") else "bid") if m else None


_AGE = [_founded, _field_named, _field, _span, _simple("experience", r"(?:relevant |prior |proven )?(?:experience|track record|presence)"), _as_on, _since, _simple("alive", _ALIVE), _simple("india_ok", r"in india|within india"),
        _simple("alive", r"(?:since|from|of) (?:its |the )?(?:date of )?(?:incorporation|inception|establishment)(?: of the (?:bidder|company|firm))?|old"), _subject, _simple("glue", r"(?:should|shall|must|have|has|having|been|be|is|a|an|the|with|who|completed|of|minimum|as a (?:company|legal entity)|registered as|ago|or more|passed|elapsed|also|has to|engaged|working)")]


def _age(r: _Reader, i: int) -> Iterator[tuple[int, Form]]:
    for end, s in _slots(r, i, _AGE, {}, lambda s: "founded_by" in s and not {"span", "field"} & set(s) or "span" in s and "founded_by" not in s and ("field" in s or "alive" in s and "experience" not in s)):
        yield end, Form("age", {k: v for k, v in s.items() if k not in ("glue", "subject", "india_ok")}, r.t[i:end])


def _registered_since(r: _Reader, i: int) -> Iterator[tuple[int, Form]]:
    """'... registered under the LLP Act, 2008 since last five (5) years from last date of bid submission'."""
    m = r.at(rf"since (?:the )?{_LAST} {_COUNT} {_YEARS}(?: (?:from|before|as on) {_BID})?", i)
    if m and (n := _count(m)):
        yield m.end(), Form("age", {"span": (n, "min"), "alive": True, "as_on": "bid"}, m.group(0))
    elif (got := _span(r, i)) and re.match(r"for|since", r.t[i:]):  # '... a company registered in India for at least 7 years'
        yield got[0], Form("age", {"span": got[2], "alive": True, "as_on": "bid"}, r.t[i:got[0]])


# ---------------------------------------------------------------- registrations and certificates

_REGS = [
    ("GST", r"(?:goods (?:and|&) services? tax|gst)(?: ?\( ?gst ?\))?(?:in)?(?: ?(?:registration|registered))?(?: certificates?)?(?: (?:number|no\.?))?|gstin(?: (?:number|no\.?))?"),
    ("PAN", r"(?:income tax registration ?/ ?)?(?:permanent account number(?: ?\( ?pan ?\))?|pan)(?: ?card)?(?: ?registration)?(?: certificates?)?(?: (?:number|no\.?))?"),
    ("TAN", r"tan(?: (?:number|no\.?|registration))?"),
    ("EPF", r"(?:epfo?|(?:employees'? )?provident fund|pf)(?: ?\( ?e?pf ?\))?(?: registration)?(?: certificates?)?"),
    ("ESI", r"(?:esic?|employees'? state insurance)(?: ?\( ?esic? ?\))?(?: registration)?(?: certificates?)?"),
]


def _tax(r: _Reader, i: int) -> Iterator[tuple[int, Form]]:
    j = _lead(r, i, r"(?:registered (?:under|with|for)(?: the)?|registration (?:under|with|for)(?: the)?|(?:i{1,3}|\d|[a-h])[.)])")

    def more(k: int, got: list[str]) -> Iterator[tuple[int, list[str]]]:
        for name, p in _REGS:
            if name in got or not (m := r.at(p, k)):
                continue
            end = m.end()
            if q := r.at(r" ?\(?(?:where(?:ver)? applicable|if applicable)\)?", end):  # loosens a duty, never tightens it
                end = q.end()
            sep = re.compile(r"[\s,;/&()]*(?:(?:and|as well as|(?:must|should|shall) (?:have|hold|possess|be)(?: registered (?:for|under|with))?|registered (?:for|under|with)|\d[.)]|i{1,3}[.)])[\s,]*)*(?:valid |an? )?").match(r.t, end)
            if sep.end() > end:
                yield from more(sep.end(), [*got, name])
            q = r.at(r" ?(?:registrations?|act(?:,? 2017)?|authorities|department|numbers?|in india|of the (?:bidder|firm|company|agency)|(?:that|which) (?:is|are) (?:currently )?valid|issued by (?:the )?income tax department)(?: in india)?", end)
            if q:
                yield q.end(), [*got, name]
            yield end, [*got, name]
    for end, names in more(j, []):
        yield end, Form("tax", {"names": names}, r.t[i:end])


_STD = r"(?P<std>\d{4,5}(?:-\d)?)(?: ?: ?(?P<v>\d{4})(?P<vs>(?: ?/ ?(?:iso ?)?(?:(?P=std) ?: ?)?\d{4})*))?"
_CERT_NAMES = (r"(?:-? ?\(?(?:(?:it|information technology) service management(?: system)?|information security management(?: system)?|quality management(?: system)?|quality)\)?)?")
_ISO = rf"(?:iso(?: ?/ ?iec)?|is ?/ ?iso) ?-? ?{_STD}{_CERT_NAMES}(?: or (?:(?:its |the )?latest|higher|later|above)(?: version)?)?"
_CMMI = (r"(?:sei )?(?:capability maturity (?:model integration )?)?(?:cmmi?|level \d ?\( ?cmmi)(?: ?-? ?(?:dev(?:elopment)?))?(?: maturity| rating)?(?: of| at)?,? ?-?(?:level)? ?-? ?(?P<l>[1-5]|iii|iv|v)(?: ?\((?:capability maturity model integration)\))?"
         r"(?: certifi\w+)?(?: ?\(?(?:or|and|&) ?(?:above|higher)\)?)?")
_CERT_WORD = r"(?:appraised|assessed|rated|certifications?|certificates?|certified|appraisal|accreditation)(?: registrations?)?"


def _certs(r: _Reader, i: int) -> Iterator[tuple[int, Form]]:
    j = _lead(r, i, rf"(?:(?:assessed|appraised|certified|accredited) (?:at|for|under|to|as per)|(?:(?:quality|information security|it service) management systems?|quality|information security)|minimum|{_CERT_WORD})")

    need = None
    if m := r.at(rf"(?:(?:at ?least|any|minimum|a minimum of) )+(?P<k>{_NUM})(?: ?\( ?\d ?\))?(?: valid| quality)*(?: {_CERT_WORD})?(?: (?:of|from|out of))?(?: the| among)*(?: following)?(?: valid| quality)*(?: {_CERT_WORD})?", j):
        need, j = number(m.group("k")), _GAP.match(r.t, m.end()).end()

    def more(k: int, got: list[dict[str, Any]], slots: dict[str, Any]) -> Iterator[tuple[int, list[dict[str, Any]], dict[str, Any]]]:
        k = _GAP.match(r.t, k).end()
        ones = []
        if m := r.at(_ISO, k) or (r.at(r"(?=(?:9001|14001|20000|22301|27001|27017|27018)(?:-1)?)(?:\d{4,5}(?:-1)?)", k) and (got and "iso" in got[-1] or re.search(r"\biso certifi\w+ $", r.t[:k])) and r.at(_STD, k)):
            years = [int(m.group("v"))] if m.group("v") else []
            years += [int(y) for y in re.findall(r"(?<!\d)((?:19|20)\d\d)(?!\d)", (m.group("vs") or "").replace(m.group("std"), " "))]
            ones.append((m.end(), {"iso": m.group("std"), "versions": years}))
        if m := r.at(_CMMI, k):
            ones.append((m.end(), {"cmmi": {"iii": 3, "iv": 4, "v": 5}.get(m.group("l")) or int(m.group("l"))}))
        if not ones and (m := r.at(rf"(?:international organi[sz]ation for standardi[sz]ation ?\(? ?\"?iso\"?\)?|iso) (?:{_CERT_WORD})", k)):
            ones.append((m.end(), {"iso": None, "versions": []}))
        for end, one in ones:
            tail = end
            if q := r.at(rf" ?{_CERT_WORD}(?: for (?:it service management|information security(?: management)?|quality management))?", tail):
                tail = q.end()
            if q := r.at(r" ?(?:or|/) ?(?:(?:its |any )?equivalent|equal)(?: quality)?(?: certifications?| certificates?)?(?: registrations?)?", tail):  # one more way to meet it: it only widens
                tail = q.end()
            new = [*got, one]
            sep = re.compile(r"[\s,;/&().:-]*(?:(?:and|or|\d{1,2}[.)]|i{1,3}[.)]|[a-e][.)]|quality|security|cmmi(?= ?:))[\s,:.]*)*(?:(?:an?|the|valid) )*").match(r.t, tail)
            if sep.end() > tail:
                word = {"or", "and"} & set(re.findall(r"[a-z]+", sep.group(0)))
                yield from more(sep.end(), new, {"joins": [*slots.get("joins", []), "both" if len(word) == 2 else "or" if "or" in word else "and"]})
            yield tail, new, slots
    for end, got, slots in more(j, [], {}):
        joins = set(slots.get("joins", []))
        if need and need <= len(got):
            pass  # 'any two of the following: A, B, C and D'
        elif need or len(joins) > 1 and joins != {"and", "or"} or "both" in joins or len(joins) > 1 and re.search(r"\band\b", re.sub(r"above|higher", "", r.t[j:end])):
            continue  # 'A and B or C': which belongs to which cannot be told
        how = "k_of" if need else "any_of" if "or" in joins else "all_of"
        if q := r.at(r"[ ,]*(?:is|are) (?:mandatory|compulsory|required)(?: for (?:the )?bidders?)?", end):
            end = q.end()
        if q := r.at(r" ?(?:company|organi[sz]ation|firm|entity|agency|(?:should|shall|must) be held by the bidder|(?:is|are) held by the bidder)", end):
            end = q.end()
        k = _GAP.match(r.t, end).end()
        if q := r.at(rf"(?:of the bidder )?(?:(?:and|which|should|shall|must|be|is|are|remain) )*valid for (?:(?:at ?least|a minimum of|minimum|a further|a period of) )*{_COUNT} {_BY_TIME} (?:from|beyond|after) {_BID}", k):
            if n := _count(q):
                yield q.end(), Form("certificates", {how: got, "need": need, "beyond_days": n * {"d": 1, "m": 31, "y": 366}[q.group("u")[0]]}, r.t[i:q.end()])
        q = r.at(rf"(?:(?:and )?(?:each |all )?(?:should be |shall be |must be |(?:that|which) (?:is|are) )?(?:currently )?valid )?{_ASON}", k) or r.at(r"valid", k)
        if q and (not q.groupdict().get("day")) and (not q.groupdict().get("my")):
            yield q.end(), Form("certificates", {how: got, "need": need}, r.t[i:q.end()])
        yield end, Form("certificates", {how: got, "need": need}, r.t[i:end])


def _certs_lead(r: _Reader, i: int) -> Iterator[tuple[int, Form]]:
    """'... the following valid certifications as on the date of bid submission: 1) ISO ...' and '(they) should be valid as on ...'."""
    m = r.at(rf"(?:{_SUBJECT} )?(?:should|shall|must) (?:mandatorily )?(?:have|possess|hold)(?: the)? following (?:valid )?{_CERT_WORD}(?: valid)? {_ASON}", i) or \
        r.at(rf"(?:(?:the|all|both|each|these|such|said|of) )*(?:{_CERT_WORD}) (?:should|shall|must) (?:be|remain) valid {_ASON}", i)
    if m and not m.group("day") and not m.group("my"):
        yield m.end(), Form("validity", {}, m.group(0))


# ---------------------------------------------------------------- declarations: read for the reach only, no paper of ours proves them

_BLACK = r"(?:black ?-?listed|debarred|banned|barred|disqualified|suspended|declared ineligible|(?:declaration of )?ineligibility|blacklisting|debarment|banning)"
_AUTH = (r"(?:any|central|state|semi|quasi|govt\.?|government|governmental|goi|psus?|public|sector|undertakings?|banks?|departments?|department|ministr(?:y|ies)|authorit(?:y|ies)|bod(?:y|ies)|agenc(?:y|ies)|organi[sz]ations?|"
         r"institutions?|educational|financial|regulatory|statutory|autonomous|local|urban|corporations?|entit(?:y|ies)|union|territor(?:y|ies)|administration|co-?operative|university|universities|other|of|the|or|and|in|india|ut|etc\.?|by|a)")


def _black(r: _Reader, i: int) -> Iterator[tuple[int, Form]]:
    m = r.at(rf"(?:{_SUBJECT} )?(?:we )?(?:(?:should|shall|must|has|have|is|are) )*not (?:(?:have|be|been|currently|presently|a|under|any) )*{_BLACK}(?:[ ,/]*(?:(?:or|and|/) ?)?{_BLACK})*(?: (?:by|in|with) {_AUTH}(?:[ ,/&-]+{_AUTH})*)?(?:,? {_ASON})?", i)
    if m:
        yield m.end(), Form("not blacklisted", {}, m.group(0))


# ---------------------------------------------------------------- head count, plain

def _staff(r: _Reader, i: int) -> Iterator[tuple[int, Form]]:
    m = r.at(rf"(?:{_SUBJECT} )?(?:(?:should|shall|must|have|has|employ|be) )*(?:a )?(?:{_MIN}) (?:strength of )?(?P<n>\d[\d,]*|{NUMBER_WORDS})(?: ?\( ?(?:\d+|{NUMBER_WORDS}) ?\))? (?:employees|staff|personnel)"
             rf"(?: on (?:its|the|their|the bidder's|bidder's) (?:pay ?rolls?|rolls?))?(?: {_ASON})?", i)
    if m and not m.group("day"):
        n = m.group("n").replace(",", "")
        if value := int(n) if n.isdigit() else number(n):
            yield m.end(), Form("staff", {"count": value}, m.group(0))


# ---------------------------------------------------------------- the papers a row names

PAPERS = [  # (kind, wording)
    ("incorporation", r"certificates? of (?:incorporation|registration)(?: ?/ ?(?:registration|incorporation))?|(?:company registration|incorporation) certificates?|proof of indian registration"),
    ("other form", r"partnership deeds?|(?:llp|partnership) agreements?|firm takeover agreement|instrument of partnership"),
    ("client", r"work orders?|client certificates?|completion certificates?"),
    ("articles", r"memorandum of associations?|articles of associations?|moa|aoa"),
    ("accounts", r"(?:audited (?:and certified )?)?(?:annual )?(?:balance sheets?|(?<=audited )accounts(?: audited)?|(?<=audited annual )accounts|accounts audited|profit (?:and|&) loss(?: statements?| accounts?)?|p ?& ?l(?: statements?| accounts?)?|financial statements?|annual reports?)"),
    ("ca", r"(?:turnover |net ?worth )?certificates? (?:duly )?(?:signed |certified |issued |obtained )?(?:from|by|of)(?: a| the| an)?(?: practi[sc]ing| independent)? (?:statutory auditors?|chartered accountants?|ca)|(?:ca|chartered accountant|statutory auditor)(?:'s)? certificates?|the same (?:shall|should|must) be (?:duly )?certified by (?:a |the )?(?:chartered accountants?|statutory auditors?|ca)"),
    ("gst", r"gst(?: registration)?(?: certificates?)?|gstin"), ("pan", r"pan(?: ?cards?)?"),
    ("board resolution", r"board resolutions?"), ("power of attorney", r"powers? of attorney"),
    ("held", r"(?:any |other |relevant )*(?:documentary evidence|documents? to prove that the bidder is a legal entity)|assessment certificates?|(?:valid |relevant )*(?:iso|cmmi)(?: level [1-5])? certificates?|(?:valid |relevant |each |these |all |registration )*(?:certificates?|certifications?|certification documents?)(?: of registration)?"),
    ("bidder", r"self[- ]declarations?|declarations?|undertakings?|(?:company )?letter ?heads?|company profile"),
]
_PAPER_WORDS = (r"(?:its|in favou?r of (?:the|its) (?:authori[sz]ed )?signatory(?: signing the bid)?|authori[sz]ing (?:them|him|her|the (?:authori[sz]ed )?signatory|the person) to sign (?:the |this )?(?:bids?|tenders?|proposal)(?: on behalf of the bidder)?|in support thereof|certificate number|validity period|registration number|(?:or )?equivalent quality certification|or equivalent|year of execution of the work|ca's|a|an|the|of|or|and|&|/|if any|if applicable|copy|copies|valid|self[- ]attested|attested|certified|duly|signed|by|from|on|in|(?:(?:is )?to be|(?:should|shall|must) be)(?= (?:submitted|enclosed|attached|provided|furnished|uploaded|supported))|which (?:is|are) valid|independent|authenticated|self[- ]certified|like|such as|etc\.?|any|other|certification|auditing agency|copy|practi[sc]ing|submitted|enclosed|attached|submit|enclose|attach|"
                r"evidence|supported|issued|certifying body|certificate number|validity period|legible|(?:should|shall|must) be available|"
                r"provided|furnished|uploaded|chartered accountants?|ca|\(ca\)|statutory auditors?|auditors?|company secretary|authori[sz]ed signatory|bidder|company|clearly|mentions?|mentioning|stating|certifying|showing|the turnover|annual turnover|"
                r"turnover|net[ -]?worth|net profit|average annual turnover|respective|relevant|supporting|as|for|each|year|years|said|with|registration number|seal|signature|audited|proof|as per|published)")


def _papers(r: _Reader, i: int) -> Iterator[tuple[int, Form]]:
    """'Copy of Certificate of Incorporation / Partnership deed', 'Certificate from a CA with UDIN': which papers, and what must stand on them."""
    j, kinds, marks, fys, certs, asked = i, [], set(), None, [], {}
    ends = []
    if m := r.at(rf"(?:{_SUBJECT}|the (?:authori[sz]ed )?signatory) (?:should|shall|must) (?:also )?(?:submit|furnish|provide|enclose|attach|upload|have|hold|produce)", i) or r.at(r"the bid (?:should|shall|must) be signed by (?:a|the) (?:person|signatory) (?:duly )?authori[sz]ed by", i):
        j = m.end()
    while j < len(r.t):
        j = _GAP.match(r.t, j).end()
        cert = r.at(_ISO, j) or r.at(_CMMI, j)
        if cert:  # a certificate named by its standard: it is looked up like one the condition itself asks
            certs.append({"iso": cert.group("std"), "versions": [int(cert.group("v"))] if cert.group("v") else []} if "std" in cert.groupdict() else {"cmmi": {"iii": 3, "iv": 4, "v": 5}.get(cert.group("l")) or int(cert.group("l"))})
            j = cert.end()
            ends.append(j)
            continue
        long = r.at(r"certificate number|(?:or )?equivalent quality certification|registration(?= self)", j)
        for k, p in [] if long else PAPERS:
            if m := r.at(p, j):
                kinds.append(k)
                break
        else:
            if m := r.at(r"(?:with )?udin(?: (?:number|no\.?))?", j):
                marks.add("udin")
            elif got := _fy_list(r, j):
                fys, m = tuple(sorted({*(fys or ()), *got[2]})), None
                j = got[0]
                ends.append(j)
                continue
            elif (got := _years(r, j)) or (got := _as_on(r, j)) and (got[2] == "bid" or isinstance(got[2], date) and (got[2].month, got[2].day) == (3, 31)):
                if got[1] == "years" and got[2].get("k"):
                    break  # 'two of the last three' of a paper: no form for it
                value = got[2]["n"] if got[1] == "years" else got[2]
                if got[1] in asked and asked[got[1]] != value:
                    break  # two periods or two dates for one paper
                asked[got[1]] = value
                j, m = got[0], None
                ends.append(j)
                continue
            elif m := r.at(r"(?:in |for )?(?:each|every) (?:financial )?year(?! of)", j):
                asked["years"] = asked.get("years") or 1
            elif m := long or r.at(_PAPER_WORDS, j):
                pass
            else:
                n = re.match(r"[/&]", r.t[j:])
                if not n:
                    break
                j += 1
                continue
        j = m.end()
        ends.append(j)
        if re.match(r"\s*[.;](?!\d)", r.t[j:]):
            break
    if (kinds or certs) and ends:
        said = r.t[i:ends[-1]]
        yield ends[-1], Form("papers", {"kinds": list(dict.fromkeys(kinds)), "any": bool(re.search(r"\bor\b|/", said)), "marks": marks, "fys": fys, "certs": certs, **asked}, said)


_SIGNING = (r"(?:the|a|an|duly|its|this|their|said|bids?|tenders?|proposals?|(?:should|shall|must) (?:be|have|hold|submit|furnish|provide|enclose|attach|upload)|to be|signed|signing|sign|person|signatory|signatories|authori[sz]ed|authori[sz]ing|authori[sz]ation|bidder|"
            r"by|through|holding|in favou?r of|to|on behalf of|on their behalf|of|for|under|or|and|/|submitted|enclosed|attached|uploaded|in the form of|company|partners|valid|required|appointed|supported|proof|evidence|copy|by way of|such as|as|in (?:his|her|their)(?: or (?:her|his))? favou?r|them|him|her|who|is|documents|be)")
_SIGNS = [("board resolution", r"board resolutions?|resolutions? of the board(?: of directors)?|(?:the )?board of directors(?: ?/ ?partners)?"), ("power of attorney", r"powers? of attorney|poa")]


def _authority(r: _Reader, i: int) -> Iterator[tuple[int, Form]]:
    """Who may sign the bid, shown by a board resolution or a power of attorney: only words of this one subject."""
    j, kinds, last = i, [], None
    while j < len(r.t):
        j = _GAP.match(r.t, j).end()
        for k, p in _SIGNS:
            if m := r.at(p, j):
                kinds.append(k)
                break
        else:
            m = r.at(_SIGNING, j)
        if not m:
            break
        j = last = m.end()
        if re.match(r"\s*[.;]", r.t[j:]):
            break
    said = r.t[i:last or i]
    if kinds and re.search(r"sign|authori", said):
        yield last, Form("authority", {"kinds": list(dict.fromkeys(kinds)), "any": bool(re.search(r"\bor\b|/", said))}, said)


def _filler(r: _Reader, i: int) -> Iterator[tuple[int, None]]:
    for p, _ in FILLER:
        if m := r.at(p, i):
            yield m.end(), None


_IN = r"(?:in|at) (?:the )?(?:(?:state|city) of )?(?P<p>[a-z]+(?:,? (?:state of )?[a-z]+){0,3}?)"
_STOP = r"(?= *(?:[.;]|$))"


def _office(r: _Reader, i: int) -> Iterator[tuple[int, Form]]:
    """'an office in Pune, Maharashtra', 'its registered office should be in the State of Maharashtra', 'based in Maharashtra'."""
    lead = rf"(?:{_SUBJECT} )?(?:(?:should|shall|must|have|has|having|who|with) )*"
    kind = r"(?P<k>(?:registered|branch|corporate|head|local|operational|functional)(?: ?(?:/|or) ?(?:registered|branch|corporate|head|local))? |registered office or )?"
    noun = r"(?:offices?|address|principal place of business)"
    day = rf"(?: {_ASON})?"
    for p in (rf"{lead}(?:(?:an?|its|their|the|at ?least|one|own|existing|established) )+{kind}{noun} (?:located |situated )?{_IN}{day}{_STOP}", rf"(?:the )?{kind}{noun} of the (?:bidder|company|firm|agency) (?:should|shall|must) be (?:located |situated )?{_IN}{day}{_STOP}",
              rf"(?:{_SUBJECT} )(?:the )?{kind}{noun} (?:should|shall|must) be (?:located |situated )?{_IN}{day}{_STOP}", rf"{lead}(?:be )(?P<k>)(?:based|located|headquartered) {_IN}{day}{_STOP}"):
        if m := r.at(p, i):
            yield m.end(), Form("office", {"place": m.group("p"), "kind": (m.group("k") or "").strip()}, m.group(0))
    if m := r.at(rf"{lead}(?:its|their|a|the) registered offices? in india", i):
        yield m.end(), Form("office", {"place": "india", "kind": "registered"}, m.group(0))


def _returns(r: _Reader, i: int) -> Iterator[tuple[int, Form]]:
    """'Bidder should have filed Income Tax Returns for the last three assessment years'."""
    m = r.at(r"(?:income[- ]tax returns?|itrs?)(?: ?\( ?itrs?\)?)?", _lead(r, i, r"(?:regularly|duly|filed)"))
    if m:
        for end, s in _slots(r, m.end(), [_years, _fy_list], {}, lambda s: "fys" in s or (s.get("years") or {}).get("n")):
            yield end, Form("returns", s, r.t[i:end])


_ITEMS = [_office, _returns, _authority, _erosion, _entity, _registered_since, _age, _turnover, _net_worth, _profit, _solvency, _certs_lead, _certs, _tax, _black, _staff, _filler]
_JOIN = r"(?:and|&|as well as|with|having|who|that|also)"


def _walk(r: _Reader, i: int, forms: list[Form], items: list[Callable]) -> list[Form] | None:
    before, i = i, _BREAK.match(r.t, i).end()
    if i >= len(r.t):
        return forms
    if i in r.dead:
        return None
    starts = [i]
    if forms and (m := r.at(_JOIN, i)):
        starts.append(_BREAK.match(r.t, m.end()).end())
    apart = len(starts) > 1 or not forms or bool(re.search(r"[.,;:()\d]", r.t[max(0, before - 1):i]))
    for s in starts:
        for item in items:
            if s == i and not apart and item not in (_registered_since, _certs_lead) and not r.at(_SUBJECT, i):
                continue  # two conditions with nothing between them: one of them was cut short
            if item is _registered_since and not (forms and forms[-1].kind == "entity"):
                continue
            if item is _age and forms and forms[-1].kind != "entity" and not r.at(_SUBJECT, s):
                continue  # '... certificates should be at least 3 years old': not the company's age
            seen = set()
            for end, form in item(r, s):
                if end <= s or end in seen or not re.match(r"[^a-z0-9]|$", r.t[end:end + 1]):
                    continue
                if form and form.kind == "papers" and form["any"] and forms and not re.search(r"[.;:)]\s*$", r.t[max(0, s - 3):s]):
                    continue  # 'A or paper B' in the middle of a sentence: a choice of its own, not a paper to enclose
                seen.add(end)
                got = _walk(r, end, [*forms, form] if form else forms, items)
                if got is not None:
                    return got
    r.dead.add(i)
    return None


def read(text: str | None, *, papers_only: bool = False) -> Reading:
    """The condition as a list of filled forms, or the words that could not be placed."""
    t = normal(text)
    if not t:
        return Reading(False, [], "the condition is empty")
    r = _Reader(t)
    try:
        forms = _walk(r, 0, [], [_papers, _filler] if papers_only else [*_ITEMS, _papers])
    except _TooLong:
        return Reading(False, [], "too long to be read as one closed form")
    if forms and not papers_only and all(f.kind == "papers" for f in forms) and all(set(f["kinds"]) and set(f["kinds"]) <= {"accounts", "incorporation", "board resolution", "power of attorney"} and not f["certs"] for f in forms):
        for f in forms:  # the paper is itself what is asked
            f.kind = "accounts" if f["kinds"] == ["accounts"] else "authority" if not {"accounts", "incorporation"} & set(f["kinds"]) else "papers"
    if forms and (papers_only or any(f.kind != "papers" or f["kinds"] == ["incorporation"] for f in forms)):
        return Reading(True, forms)
    rest = r.t[min(r.far, len(r.t) - 1):] if not forms else r.t
    return Reading(False, [], " ".join(re.split(r"(?<=[a-z]{3})[.;](?:\s|$)", rest)[0].split()[:14]) or " ".join(r.t.split()[:14]))


# ================================================================ step 2: was every slot checked, with the same figure, years and party?

@dataclass
class Answer:
    stands: bool
    understood: bool
    kinds: list[str]
    left: str = ""                              # words of the condition nobody could place
    open: list[str] = field(default_factory=list)  # things asked that the evidence does not show
    remarks: list[str] = field(default_factory=list)  # for the person who reads the row

    @property
    def why(self) -> str:
        if self.stands:
            return "every word of the condition was read and each thing asked is shown"
        if not self.understood:
            return f"the condition was not understood completely; not read: '{self.left}'"
        return "not shown: " + "; ".join(self.open)


Papers = Callable[[str], dict[int, str] | None]
# the figure's own label on the paper: the nearest of these words before the figure must be the thing asked
_LABELS = {"turnover": r"t[uo](?:rn|m|ni)\s*-?\s*[o0]ver|revenue\s+from\s+operations|gross\s+receipts", "net_worth": r"net\s*-?\s*w[o0]r?th", "profit": r"profits?\b|\bPAT\b",
           "": r"total\s+assets|orders?\s+(?:in\s+hand|book)|liabilit\w+|paid[\s-]*up|receivables?|expenditure|\bexports?\b|bids?\s+quoted"}
_NOT_FINAL = re.compile(r"\bprovisional\b|\bun-?\s?audited\b|\bprojected\b|\bestimated\s+(?:turnover|figures?)", re.I)
_NOT_ALONE = re.compile(r"\bconsolidated\s+(?:group\s+)?(?:turnover|net\s*-?worth|revenue)|\bgroup\s+(?:turnover|net\s*-?worth)|\band\s+its\s+subsidiar", re.I)
_RUPEES = re.compile(r"\bturnover\s*(?:\|\s*)?\(?\s*(?:amount\s+)?in\s+(?:INR|Rs|rupees|₹)|\(\s*(?:amount\s+)?in\s+(?:INR|Rs|rupees|₹)|\bamount\s+in\s+(?:INR|Rs|rupees)", re.I)
_ABROAD = re.compile(r"\b(?:USD|EUR|GBP|AED|SGD|NPR)\b|US\s*\$|[$€£]|\bNRs\b", re.I)


def _said(e: dict[str, Any]) -> dict[str, Any]:
    """What an evidence item states, taken from its own words: {fy, amount} of a yearly figure, {cin, type, incorporated} of the company."""
    fact, out = str(e.get("fact") or ""), {}
    if m := re.match(r"(turnover|net worth|net profit)\D*?FY (\d{4})-\d\d: (-?)\s*₹\s*(-?)([\d,]+(?:\.\d+)?)", fact, re.I):
        out = {"what": {"net worth": "net_worth", "net profit": "profit"}.get(m.group(1).lower(), "turnover"), "fy": int(m.group(2)),
               "amount": float(m.group(5).replace(",", "")) * (-1 if m.group(3) or m.group(4) else 1)}
    if m := re.search(r"CIN ([LU]\d{5}[A-Z]{2}\d{4}[A-Z]{3}\d{6})\s*\(([^,)]+)", fact):
        out.update(cin=m.group(1), type=m.group(2).strip())
    if m := re.search(r"incorporated (?:on )?(\d{4}-\d\d-\d\d)", fact):
        out["incorporated"] = m.group(1)
    return out


def _on_quote(amount: float, fy: int, quote: str) -> bool:
    """The figure stands in the quoted words, in rupees, thousands, lakh, million or crore, and not beside another year only."""
    seen = {float(x.replace(",", "")) for x in re.findall(r"\d[\d,]*(?:\.\d+)?", quote) if x.replace(",", "")}
    years = {int(a) for a, b in re.findall(r"(?<!\d)(20\d\d)\s*[-–/]\s*(?:20)?(\d\d)(?!\d)", quote) if (int(a) + 1) % 100 == int(b)}
    return (not years or fy in years) and any(abs(x * k - abs(amount)) <= max(1.0, 0.001 * abs(amount)) for x in seen for k in (1, 1e3, 1e5, 1e6, 1e7))


class _Row:
    def __init__(self, verdict: dict[str, Any], bid: date | None, bidder: dict[str, Any], papers: Papers | None, tender: dict[str, Any] | None = None):
        self.tender = tender
        self.v, self.bid, self.bidder, self.papers = verdict, bid, bidder, papers
        self.remarks: list[str] = []
        self.ev = {e["id"]: e for e in verdict.get("evidence") or []}
        self.parts = [p for p in verdict.get("parts") or [] if not p.get("report") and not p.get("formality") and p.get("verdict") == MEETS]

    def of(self, check: str, name: str | None = None) -> list[dict[str, Any]]:
        return [p for p in self.parts if p.get("check_type") == check and (name is None or re.search(name, p.get("part") or "", re.I))]

    def cited(self, p: dict[str, Any]) -> list[dict[str, Any]]:
        return [self.ev[i] for i in p.get("evidence_ids") or [] if i in self.ev]

    def text(self, e: dict[str, Any]) -> str:
        pages = self.papers(e.get("pms_doc_id")) if self.papers and e.get("pms_doc_id") else None
        return "\n".join(str(t) for _, t in sorted((pages or {}).items(), key=lambda x: int(x[0])))

    def paper(self, e: dict[str, Any]) -> str | None:
        """Why this paper cannot carry a Meets; None when it is the bidder's own, in force and not later than the bid."""
        name, text = e.get("file_name") or "the paper", self.text(e)
        if not text.strip():
            return f"whose paper {name} is (its text is not at hand)"
        state, why = own_paper.look(text, self.bidder, self.bid)
        if state == "doubt" and why.startswith("no name can be read"):  # filed in PMS as the bidder's own, and nobody else is named on it: it counts, a person is told
            self.remarks.append(f"{name}: {why}")
        elif state != "own":
            return f"whose paper {name} is ({why})" if state != "dead" else f"that {name} is in force ({why})"
        if not self.bidder.get("names"):
            return "whose papers these are (the bidder is not known)"
        day = parse_date(str(e.get("document_date") or ""))
        if day and self.bid and day > self.bid:
            return f"{name} dated on or before the bid (it is dated {day.isoformat()})"
        return None

    def money(self, e: dict[str, Any], what: str) -> str | None:
        """The figure stands on the bidder's own final paper, in rupees, under the label of the thing asked."""
        if why := self.paper(e):
            return why
        pages = self.papers(e["pms_doc_id"]) or {}
        page = str(pages.get(e.get("page")) or pages.get(str(e.get("page"))) or self.text(e))
        quote = str(e.get("quote") or "")
        at = page.find(quote[:40])
        near = page[:at] + quote if at >= 0 else quote
        last = max(((m.start(), k) for k, rx in _LABELS.items() for m in re.finditer(rx, near, re.I)), default=None)
        name = e.get("file_name") or "the paper"
        if last is None or last[1] != what:
            return f"that the figures of {name} are {what.replace('_', ' ')} figures"
        v = _said(e)
        if v.get("what") == what and not _on_quote(v["amount"], v["fy"], quote):
            return f"that {name} gives Rs {v['amount'] / 1e7:,.2f} crore for FY {_label(v['fy'])} (not in the words quoted)"
        head = page[:at + len(quote) + 400] if at >= 0 else page
        for rx, said in ((_NOT_FINAL, "final, audited"), (_NOT_ALONE, "the bidder's alone"), (_ABROAD, "in rupees")):
            if rx is _ABROAD and _RUPEES.search(head):
                continue
            if (e.get("document_type") or "") != "Financial Statement" and (m := rx.search(head if rx is not _NOT_FINAL else page)):
                return f"that the figures of {name} are {said} ('{' '.join(m.group(0).split())}')"
        return None


# ---------------------------------------------------------------- which years a condition means

def _label(start: int) -> str:
    return f"{start}-{(start + 1) % 100:02d}"


def _last_start(day: date) -> int:
    """First calendar year of the last financial year completed by ``day``."""
    return day.year - 1 if (day.month, day.day) >= (3, 31) else day.year - 2


def _asked_years(f: Form, bid: date | None, slack: tuple[int, int] = (6, 30)) -> tuple[list[tuple[int, ...]], str | None]:
    """Each list of financial years (by first calendar year) that fills the condition, or why none can be set."""
    y, fys, day = f["years"] or {}, f["fys"], f["as_on"]
    n = y.get("n") or f["all_years"]
    if fys:
        if n and n != len(fys) or f["all_years"] and f["all_years"] != len(fys):
            return [], f"which years are meant ({n} years asked, {len(fys)} named)"
        if isinstance(day, date) and _last_start(day) != max(fys):
            return [], "which years are meant (the date and the years named do not agree)"
        return [tuple(fys)], None
    if isinstance(day, date):
        if (day.month, day.day) != (3, 31):
            return [], f"the figure on {day.isoformat()} (yearly figures only)"
        end = day.year - 1
        return [tuple(range(end - (n or 1) + 1, end + 1))], None
    if bid is None:
        return [], "which years are meant (no bid date)"
    n = n or 1
    end = _last_start(bid)
    out = [tuple(range(end - n + 1, end + 1))]
    if (y.get("audited") or f["source"]) and bid <= date(end + 1, *slack):  # the year ended just before the bid cannot be audited yet
        out.append(tuple(range(end - n, end)))
    return out, None


# ---------------------------------------------------------------- one check per form: what is open

def _check_money(row: _Row, f: Form) -> list[str]:
    what, name = f.kind, f.kind.replace("_", " ")
    windows, why = _asked_years(f, row.bid)
    if not windows:
        return [f"{name}: {why}"]
    if y := (f["years"] or {}).get("ay"):
        return [f"{name} of assessment years"]
    values: dict[int, float] = {}
    bad: list[str] = []
    for p in row.of(what):
        for e in row.cited(p):
            v = _said(e)
            if v.get("what") != what:
                continue
            if w := row.money(e, what):
                bad.append(w)
                continue
            values[v["fy"]] = min(values.get(v["fy"], v["amount"]), v["amount"])
    window = next((w for w in windows if all(y in values for y in w)), None)
    if window is None:
        return [f"{name}: {b}" for b in dict.fromkeys(bad)] or [f"{name} for {', '.join(map(_label, windows[0]))}"]
    if f["by_ca"] and not any(e.get("document_type") == "CA Certificate" for p in row.of(what) for e in row.cited(p)):
        return [f"{name} certified by a chartered accountant"]
    if f["scope"]:
        asked = _bag(f["scope"])
        if not any(_bag(p["part"]) >= asked | {"turnover"} and "from" in p["part"] for p in row.of(what)):
            return [f"{name} from {f['scope']} (only the whole {name} was looked at)"]
    got = [values[y] for y in window]
    mode = f["mode"] or f["head"]
    need, d = f["amount"], f["dir"] or "min"
    if isinstance(need, tuple):  # a share of the tender's own estimate
        known = [a.inr for a in read_amounts(str((row.tender or {}).get("estimated_value") or "")) if a.inr and a.inr >= 1e5]
        if len(known) != 1:
            return [f"{name}: the tender's estimated cost is not known"]
        need = need[1] * known[0]
    k = (f["years"] or {}).get("k")
    if need is None:
        ok = [g >= 0 if mode == "no loss" else g > 0 for g in got]
    else:
        figures = [sum(got) / len(got), *(got if f["each"] or (f["years"] or {}).get("each") else [])] if mode == "average" else [sum(got)] if mode == "total" else got
        ok = [g >= need if d == "min" else g > need if d == "more" else g <= need for g in figures]
        if f["positive"]:
            ok += [g > 0 for g in got]
    if k and (mode == "average" or mode == "total"):
        return [f"{name} in {k} of {len(window)} years together with an average or total"]
    if sum(ok) >= k if k else all(ok):
        return []
    shown = ", ".join(f"{_label(y)}: Rs {v / 1e7:,.2f} crore" for y, v in zip(window, got))
    return [f"{name} as asked ({shown})"]


_SMALL = {"and", "or", "of", "in", "the", "its", "a", "as", "their"}


def _bag(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", normal(text))) - _SMALL


_NATIONALISED = (r"state\s+bank\s+of\s+india|bank\s+of\s+(?:baroda|india|maharashtra)|punjab\s+(?:national|(?:and|&)\s+sind)\s+bank|canara\s+bank|union\s+bank\s+of\s+india|indian\s+(?:overseas\s+)?bank|central\s+bank\s+of\s+india|"
                 r"uco\s+bank")
_SCHEDULED = r"hdfc\s+bank|icici\s+bank|axis\s+bank|kotak\s+mahindra\s+bank|indusind\s+bank|yes\s+bank|idbi\s+bank|idfc\s+first\s+bank|federal\s+bank|south\s+indian\s+bank|karnataka\s+bank|rbl\s+bank"


def _check_erosion(row: _Row, f: Form) -> list[str]:
    windows, why = _asked_years(f, row.bid)
    values = {}
    for p in row.of("net_worth"):
        for e in row.cited(p):
            if (v := _said(e)).get("what") == "net_worth" and not row.money(e, "net_worth"):
                values[v["fy"]] = min(values.get(v["fy"], v["amount"]), v["amount"])
    window = next((w for w in windows if all(y in values for y in w)), None)
    if not window or len(window) < 2:
        return [f"net worth over the years asked ({why or 'not every year is shown'})"]
    got = [values[y] for y in window]
    worst = max((a - b) / a * 100 if a > 0 else 100 for a, b in zip([*got, got[0]], [*got[1:], got[-1]]))  # from year to year and over the whole period
    return [] if worst <= f["percent"] else [f"net worth not eroded by more than {f['percent']}% (it fell {worst:.0f}%)"]


def _check_accounts(row: _Row, f: Form) -> list[str]:
    windows = [tuple(f["fys"])] if f["fys"] else _asked_years(Form("accounts", {"years": {"n": f["years"] or 1, "audited": True}, "as_on": f["as_on"]}), row.bid)[0]
    have: set[int] = set()
    for p in row.of("financial_documents"):
        for e in row.cited(p):
            if m := re.search(r"audited financial statements for FY (20\d\d)-\d\d", str(e.get("fact"))):
                if not row.paper(e):
                    have.add(int(m.group(1)))
    return [] if any(set(w) <= have for w in windows) else [f"audited accounts for FY {', '.join(_label(y) for y in (windows or [()])[0])}"]


def _check_authority(row: _Row, f: Form) -> list[str]:
    """A board resolution or power of attorney of the bidder, for signing bids, in force, and not for another tender."""
    good, bad = set(), []
    if f["fys"] or f["years"] or isinstance(f["as_on"], date):
        return [f"the years or dates named with the paper ({f.text[:80]})"]
    for e in row.ev.values():
        kind = str(e.get("document_type") or "").lower()
        if kind not in ("board resolution", "power of attorney") or kind in good:
            continue
        text, end = row.text(e), own_paper.valid_to(row.text(e))
        if w := row.paper(e):
            bad.append(w)
        elif end and row.bid and end[0] < row.bid:
            bad.append(f"a {kind} in force on the bid date ('{end[1]}')")
        elif other := own_paper.for_other_tender(text, row.tender):
            bad.append(f"a {kind} for this tender ('{other}')")
        elif not re.search(r"\bsign|\bexecut", text, re.I) or not re.search(r"\btenders?\b|\bbids?\b|\bbidding\b", text, re.I):
            bad.append(f"that the {kind} is for signing bids")
        else:
            good.add(kind)
    want = set(f["kinds"])
    if good & want and (f["any"] or want <= good):
        row.remarks.append("the person named in the paper must be the one who signs this bid")
        return []
    return bad or [" or ".join(sorted(want))]


def _check_solvency(row: _Row, f: Form) -> list[str]:
    if isinstance(f["amount"], tuple):
        return ["solvency measured against the tender's estimate"]
    for p in row.of("solvency"):
        bad = [w for e in row.cited(p) if (w := row.paper(e))]
        m = re.search(r"for ₹([\d.,]+) Cr, dated (\d{1,2}/\d{1,2}/\d{4})", p.get("explanation") or "")
        if bad or not m:
            return bad or ["the figure and date of the solvency certificate"]
        have, day = float(m.group(1).replace(",", "")) * 1e7, parse_date(m.group(2))
        if f["dir"] == "max" or have < f["amount"] or f["dir"] == "more" and have <= f["amount"]:
            return [f"solvency of Rs {f['amount'] / 1e7:,.2f} crore"]
        if f["after"] and (not day or day < f["after"]):
            return [f"a solvency certificate of {f['after'].isoformat()} or later"]
        if (kind := f["bank"]) in ("nationalised", "scheduled") and not any(re.search(_NATIONALISED if kind == "nationalised" else _NATIONALISED + "|" + _SCHEDULED, row.text(e), re.I) for e in row.cited(p)):
            return [f"that the bank is a {kind} bank"]
        if not row.bid or not day or day > row.bid or (row.bid - day).days > (f["fresh_days"] or 366):
            return [f"a solvency certificate of the year before the bid (it is dated {m.group(2)})"]
        return []
    return ["the solvency certificate"]


def _identity(row: _Row) -> tuple[dict[str, Any], list[str]]:
    """What the bidder's own certificate of incorporation says: {type, cin, incorporated}."""
    out: dict[str, Any] = {}
    bad = []
    for e in row.ev.values():
        v = _said(e)
        if e.get("document_type") == "Incorporation Certificate" and not v.get("cin") and (m := re.search(r"\b[LU]\d{5}[A-Z]{2}\d{4}(PLC|PTC)\d{6}\b", row.text(e))):
            v = {**v, "cin": m.group(0), "type": {"PLC": "Public Limited Company", "PTC": "Private Limited Company"}[m.group(1)]}
        if e.get("document_type") == "Incorporation Certificate" and (v.get("cin") or v.get("incorporated")):
            if w := row.paper(e):
                bad.append(w)
                continue
            if v.get("incorporated") and (c := v.get("cin") or out.get("cin")) and c[8:12] != v["incorporated"][:4]:
                bad.append(f"the day the company was founded (the CIN says {c[8:12]}, the paper was read as {v['incorporated']})")
                continue
            out.update({k: x for k, x in v.items() if x})
    return out, bad


def _check_entity(row: _Row, f: Form) -> list[str]:
    known, bad = _identity(row)
    kind = str(known.get("type") or "")
    if not (row.of("legal_entity") or row.parts) or not kind:
        return bad or ["the legal form"]
    fills = {"any"} | ({"company", "public"} if re.search(r"public limited", kind, re.I) else {"company", "private"} if re.search(r"private limited", kind, re.I) else set())
    # a certificate of incorporation with a CIN is a registration in India under the Companies Act: 'in India' and the act are filled with it
    if any(one["fills"] & fills for one in f["any_of"]):
        return []
    return [f"the legal form asked (the bidder is a {kind})"]


_SOFTWARE = {"it", "ites", "information", "technology", "software", "services", "service", "solutions", "solution", "development", "application", "applications", "industry", "or", "related", "platform"}


def _check_field(row: _Row, f: Form, day: date) -> list[str]:
    """Years in a line of work: a client's paper on the bidder's work of this kind, dated that many years before."""
    n, limit = f["span"]
    said = f"{n} years in {f['field']}"
    if limit == "max":
        return [said]
    want = _bag(f["field"])
    by = date(day.year - n, day.month, min(day.day, 28))
    for e in row.ev.values():
        if not re.search(r"completion|testimonial|work order|contract|agreement|go-live|purchase order|LOI", str(e.get("document_type") or ""), re.I) or row.paper(e):
            continue
        text = row.text(e)
        about = bool(re.search(r"\bsoftware\b|information\s+technology|\bIT\s+(?:services|solutions|projects?)\b", text)) if want <= _SOFTWARE else all(re.search(rf"\b{re.escape(w[:6])}", text, re.I) for w in want)
        dates = [d for d in (parse_date(x) for x in re.findall(r"(?:dated|document date|award date|start date|completed)\D{0,12}(\d{4}-\d\d-\d\d)", " ".join(str(x.get("fact")) for x in row.ev.values() if x.get("pms_doc_id") == e.get("pms_doc_id"))))
                 if d]
        if about and dates and min(dates) <= by:
            return []
    return [said]


def _check_age(row: _Row, f: Form) -> list[str]:
    if f["field"] and row.bid:  # the company's age never shows it
        day = f["as_on"] if isinstance(f["as_on"], date) else row.bid
        return _check_field(row, f, day)
    known, bad = _identity(row)
    since = parse_date(str(known.get("incorporated") or ""))
    if not since or not row.bid:
        return bad or ["the day the company was founded"]
    if f["founded_by"]:
        return [] if since <= f["founded_by"] else [f"founded by {f['founded_by'].isoformat()} (it was {since.isoformat()})"]
    day = f["as_on"] if isinstance(f["as_on"], date) else row.bid
    if f["as_on"] == "issue":
        day = date(row.bid.year - 1, row.bid.month, min(row.bid.day, 28))  # the tender's own date lies before the bid; a year is the safe side
    age = day.year - since.year - ((day.month, day.day) < (since.month, since.day))
    n, limit = f["span"]
    if not (age >= n if limit == "min" else age > n if limit == "more" else age < n):
        return [f"{n} years (founded {since.isoformat()}, {age} years on {day.isoformat()})"]
    return []


_TAX_PARTS = {"GST": r"^GST", "PAN": r"^PAN\b", "TAN": r"^TAN\b", "EPF": r"^EPF", "ESI": r"^ESI"}


def _check_tax(row: _Row, f: Form) -> list[str]:
    out = []
    for name in f["names"]:
        got = row.of("tax_registration", _TAX_PARTS[name])
        cited = [e for p in got for e in row.cited(p) if e.get("pms_doc_id")]
        out += [f"{name} registration"] if not cited else [w for e in cited[:1] if (w := row.paper(e))]
    return out


def _check_returns(row: _Row, f: Form) -> list[str]:
    y = f["years"] or {}
    windows, why = _asked_years(Form("returns", {**f.slots, "years": {**y, "audited": True}}), row.bid, (10, 31))  # returns are due by 31 October
    got = row.of("tax_registration", r"income-?\s?tax returns?")
    if not windows or not got:
        return [f"income-tax returns: {why or 'for the years asked'}"]
    cited = [e for p in got for e in row.cited(p)]
    if bad := [w for e in cited if (w := row.paper(e))]:
        return bad[:1]
    filed = {int(a) - 1 for e in cited for a in re.findall(r"assessment\s+year\D{0,12}(20\d\d)-", row.text(e), re.I)}
    return [] if any(set(w) <= filed for w in windows) else [f"income-tax returns for FY {', '.join(map(_label, windows[0]))}"]


def _valid(row: _Row, p: dict[str, Any], beyond: int = 0) -> bool:
    m = re.search(r"valid until (\d{4}-\d\d-\d\d)", p.get("explanation") or "")
    return bool(m and row.bid and date.fromisoformat(m.group(1)) >= row.bid + timedelta(days=beyond))


def _check_cert(row: _Row, one: dict[str, Any], beyond: int = 0) -> list[str]:
    if "cmmi" in one:
        name, got = f"CMMI level {one['cmmi']}", row.of("certification", r"\bCMMI\b")
        good = [p for p in got if (m := re.search(r"CMMI level (\d)", p.get("explanation") or "")) and int(m.group(1)) >= one["cmmi"]]
    elif one["iso"] is None:
        name, got = "an ISO certificate", row.of("certification", r"\bISO\b")
        good = [p for p in got if re.search(r"\b\d{4,5}(?:-\d)?:\d{4} valid until", p.get("explanation") or "")]
    else:
        name, got = f"ISO {one['iso']}", row.of("certification", rf"\b{one['iso']}(?!\d|-\d)")
        good = [p for p in got if (m := re.search(rf"\b{one['iso']}:(\d{{4}})", p.get("explanation") or "")) and (not one["versions"] or int(m.group(1)) >= min(one["versions"]))]
    for p in good:
        cited = [e for e in row.cited(p) if e.get("pms_doc_id")]
        bad = [w for e in cited if (w := row.paper(e))]
        if cited and not bad and _valid(row, p, beyond):
            return []
        if bad:
            return [f"{name}: {bad[0]}"]
    return [f"{name}, valid on the bid date" + (f" and {beyond} days after it" if beyond else "")]


def _check_certs(row: _Row, f: Form) -> list[str]:
    beyond = f["beyond_days"] or 0
    if ones := f["any_of"] or f["k_of"]:
        opens = [_check_cert(row, one, beyond) for one in ones]
        return [] if sum(not o for o in opens) >= (f["need"] or 1) else [x for o in opens for x in o]
    return [x for one in f["all_of"] for x in _check_cert(row, one, beyond)]


def _check_staff(row: _Row, f: Form) -> list[str]:
    for p in row.of("personnel"):
        counts = [int(x.replace(",", "")) for x in re.findall(r"([\d,]+) (?:on the staff register|members)", p.get("explanation") or "")]
        if counts and min(counts) >= f["count"]:
            return []
    return [f"{f['count']} employees on the register and on the provident fund return"]


STATE_OF = {"AP": "andhra pradesh", "AS": "assam", "BR": "bihar", "CT": "chhattisgarh", "DL": "delhi", "GA": "goa", "GJ": "gujarat", "HR": "haryana", "HP": "himachal pradesh", "JH": "jharkhand", "KA": "karnataka", "KL": "kerala",
            "MP": "madhya pradesh", "MH": "maharashtra", "OR": "odisha", "PB": "punjab", "RJ": "rajasthan", "TN": "tamil nadu", "TG": "telangana", "UP": "uttar pradesh", "UR": "uttarakhand", "WB": "west bengal"}


def _check_office(row: _Row, f: Form) -> list[str]:
    """Every word of the place stands in the bidder's own address on its GST, incorporation or ISO paper."""
    want, kind = _bag(f["place"]) - {"state", "city"}, f["kind"] or ""
    registered = kind == "registered"
    if kind == "registered office or":
        kind = ""
    if kind and not registered and kind not in ("operational", "functional"):  # a branch, a local or a corporate office: no paper of ours tells it apart
        return [f"a {kind} office in {f['place']}"]
    cin = str(_identity(row)[0].get("cin") or "")
    if cin and (want == {"india"} or registered and STATE_OF.get(cin[6:8]) == " ".join(normal(f["place"]).split())):
        return []
    for e in row.ev.values():
        if registered and "or" not in kind and "/" not in kind and not re.search(r"registered (?:office|address)", str(e.get("fact")), re.I):
            continue
        if e.get("document_type") in ("GST Registration Certificate", "Incorporation Certificate", "ISO Certificate", "CA Certificate") and re.search(r"address|office|place of business", str(e.get("fact")), re.I) and not row.paper(e):
            address = str(e.get("quote")) + " " + (" india" if re.search(r"incorporation|gst", str(e.get("document_type")), re.I) else "")
            if want <= _bag(address):
                return []
    return [f"an office in {f['place']}"]


def _paper_years(row: _Row, f: Form, forms: list[Form]) -> list[str]:
    """Years named with a paper: they must be years the decision has figures, accounts or returns for."""
    day = f["as_on"] if isinstance(f["as_on"], date) else None
    if not (f["fys"] or f["years"] or day):
        return []
    if not any(x.kind in (*_MONEY, "returns") for x in forms):
        return [f"the years named with the paper ({f.text[:80]})"]
    have = {v["fy"] for e in row.ev.values() if (v := _said(e)).get("what") and not row.paper(e)}
    have |= {int(y) for p in row.of("financial_documents") for y in re.findall(r"(20\d\d)-\d\d", p.get("part") or "")}
    if any(x.kind == "returns" for x in forms):
        have |= {y for x in forms if x.kind == "returns" for w in _asked_years(x, row.bid)[0] for y in w}
    want = set(f["fys"] or ()) | ({day.year - 1} if day else set())
    return [f"FY {_label(y)} on the paper named" for y in sorted(want - have)] or ([f"{f['years']} years on the paper named"] if (f["years"] or 0) > len(have) else [])


def _check_papers(row: _Row, f: Form, forms: list[Form] = []) -> list[str]:
    """The papers named are among those the decision rests on; those only another kind of bidder has, and those the bidder writes for the bid,
    cannot fail here."""
    types = {e.get("document_type") for e in row.ev.values()}
    names = " | ".join(str(p.get("part")) for p in row.parts)
    listed = " ".join(str(p.get("explanation")) for p in row.v.get("parts") or [] if p.get("report") or p.get("formality"))
    have = {"incorporation": "Incorporation Certificate" in types, "articles": bool(re.search(r"on file:.*(?:memorandum|articles) of association", listed, re.I)),
            "accounts": "Financial Statement" in types, "ca": "CA Certificate" in types, "gst": bool(re.search(r"\bGST", names)), "pan": bool(re.search(r"\bPAN\b", names)),
            "client": any(re.search(r"work order|completion|testimonial|contract|agreement", str(t), re.I) for t in types), "held": bool(row.parts), "bidder": True, "other form": True,
            "board resolution": "Board Resolution" in types, "power of attorney": "Power of Attorney" in types}
    missing = [k for k in f["kinds"] if not have[k]]
    if missing and f["any"] and any(have[k] for k in f["kinds"] if k not in ("other form", "bidder")):
        missing = []
    out = [f"the paper named: {f.text[:90]}"] if missing else []
    if f["certs"]:
        opens = [_check_cert(row, one) for one in f["certs"]]
        out += [] if f["any"] and any(not o for o in opens) else [x for o in opens for x in o]
    out += _paper_years(row, f, forms)
    if "udin" in f["marks"] and not any(re.search(r"\bUDIN\b", row.text(e), re.I) for e in row.ev.values() if e.get("document_type") in ("CA Certificate", "Financial Statement")):
        out.append("a UDIN on the certificate")
    return out


_CHECKS: dict[str, Callable[[_Row, Form], list[str]]] = {
    "turnover": _check_money, "net_worth": _check_money, "profit": _check_money, "solvency": _check_solvency, "entity": _check_entity, "age": _check_age,
    "tax": _check_tax, "returns": _check_returns, "certificates": _check_certs, "validity": lambda row, f: [], "staff": _check_staff, "erosion": _check_erosion, "accounts": _check_accounts, "authority": _check_authority, "papers": _check_papers,
    "office": _check_office,
    "not blacklisted": lambda row, f: ["that the bidder is not blacklisted (its own declaration, no paper proves it)"],
}
_MONEY = ("turnover", "net_worth", "profit")


def _share_years(forms: list[Form]) -> None:
    """'turnover of X in the last three years and be profit-making in all three years': a money form without years of its own takes those of its
    neighbour."""
    whole = next((f for f in forms if f.kind in _MONEY and (f["fys"] or (f["years"] or {}).get("n"))), None)
    for f in forms:
        if whole and f is not whole and f.kind in _MONEY and not (f["fys"] or (f["years"] or {}).get("n") or f["as_on"] or f["source"]):
            for k in ("years", "fys", "as_on", "source"):
                if whole[k] is not None:
                    f.slots[k] = whole[k]


def _title_extra(title: str, requirement: str) -> str | None:
    """A figure or standard that stands in the row's title only."""
    said = re.sub(r"[ ,]", "", normal(requirement))
    for w in re.findall(r"\d[\d,.]*\d|\d", normal(title)):
        if re.sub(r"\.0+$", "", w.replace(",", "")) not in said:
            return w
    return None


def may_stand(crit: dict[str, Any], verdict: dict[str, Any], *, bid_date: date | None, bidder: dict[str, Any], papers: Papers | None, tender: dict[str, Any] | None = None) -> Answer:
    """May the Meets of this row stand? ``bidder``: {names, pan, cin}; ``papers``: document id -> {page: text}, for the papers cited."""
    requirement = str(crit.get("requirement") or "")
    got = read(requirement)
    if not got.understood:
        return Answer(False, False, [], got.left)
    _share_years(got.forms)
    row = _Row(verdict, bid_date, bidder, papers, tender)
    opens = [x for f in got.forms for x in (_check_papers(row, f, got.forms) if f.kind == "papers" else _CHECKS[f.kind](row, f))]
    if extra := _title_extra(str(crit.get("title") or ""), requirement):
        opens.append(f"'{extra}' of the row's title")
    asked = str(crit.get("evidence_required") or "")
    if asked.strip():
        named = read(asked, papers_only=True)
        if not named.understood:
            return Answer(False, False, got.kinds, f"papers asked: {named.left}")
        opens += [x for f in named.forms for x in _check_papers(row, f, got.forms)]
    return Answer(not opens and verdict.get("verdict") == MEETS, True, got.kinds, "", list(dict.fromkeys(opens)), list(dict.fromkeys(row.remarks)))


# ---------------------------------------------------------------- the same question on one self-contained case

_CHECK_OF = [("solvency", r"solvency"), ("financial_documents", r"^audited balance sheet"), ("turnover", r"turnover"), ("net_worth", r"net worth"), ("profit", r"net profit"), ("legal_entity", r"^legal entity"),
             ("years_in_business", r"^years in"), ("certification", r"\bISO\b|\bCMMI\b"), ("tax_registration", r"^(?:GST|PAN|TAN|EPF|ESI|income-?\s?tax returns)"), ("personnel", r"^at least [\d,]+ ")]


def judge(case: dict[str, Any]) -> dict[str, Any]:
    """A case with the condition, the finished row, the evidence and the pages of the cited papers -> {stands, not_shown, ...}. Works in memory
    only: no file, no log, no model, nothing kept from one case to the next."""
    started = time.monotonic()
    evidence = [{**e, "file_name": e.get("paper"), "document_type": e.get("type"), "document_date": e.get("date"), "pms_doc_id": e.get("paper")} for e in case.get("evidence") or []]
    row = case.get("row") or {}
    parts = [{**p, "evidence_ids": p.get("evidence") or [], "check_type": next((k for k, rx in _CHECK_OF if re.search(rx, p.get("part") or "", re.I)), None)} for p in row.get("parts") or []]
    who = case.get("bidder") or {}
    names = [n.strip(" ()") for n in re.split(r"\(?\s*(?:earlier|formerly)\s*:?", str(who.get("name") or "")) if n.strip(" ()")]
    pages = case.get("pages") or {}
    answer = may_stand({"requirement": case.get("condition"), "evidence_required": case.get("proof_asked")}, {"verdict": row.get("verdict"), "parts": parts, "evidence": evidence},
                       bid_date=parse_date(str(case.get("bid_date") or "")), bidder={"names": names, "pan": who.get("pan"), "cin": who.get("cin")}, papers=pages.get, tender=case.get("tender"))
    return {"stands": answer.stands, "not_shown": answer.open or ([answer.left] if answer.left else []), "seconds": time.monotonic() - started, "model_calls": 0,
            "understood": answer.understood, "kinds": answer.kinds, "why": answer.why, "remarks": answer.remarks}
