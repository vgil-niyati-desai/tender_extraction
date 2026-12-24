"""One reader for every period a condition names: start, end, financial years, months, 'as on' dates, assessment years.

``plain`` rewrites the many ways of writing a length of time into one ('a decade' -> '10 years', 'thirty six months' -> '36 months',
'10-year' -> '10 years', 'yrs' -> 'years'); ``read`` places the period; ``left_over`` names the time words nothing placed. A period that
cannot be placed carries ``problem``: the caller says 'not checked', never a silent default."""
from __future__ import annotations

import re
from collections.abc import Iterable
from datetime import date
from typing import Any

from .amounts import NUMBER_WORDS, number
from .dates import DATE_ANY, MONTH, MONTH_YEAR, MONTHS, _SHORT_YEAR, _TWO_DIGIT_YEAR, months_before, parse_end, parse_tender_date


def fy_label(start: int) -> str:
    return f"{start}-{(start + 1) % 100:02d}"


# ---------------------------------------------------------------- one way of writing a length of time

_N = rf"(?:\d{{1,3}}|{NUMBER_WORDS})"
_QUAL = r"(?:(?:consecutive|continuous|completed|complete|full|audited|immediate(?:ly)?|successive|preceding|previous|financial|fiscal|calendar|accounting|assessment|block)\s+)*"
_LENGTH = re.compile(rf"(?<![\w.,/])(?P<n>{_N})(?P<paren>\s*[(\[]\s*(?:\d{{1,3}}|{NUMBER_WORDS})\s*[)\]])?(?P<gap>\s*\+?\s*-?\s*)(?P<q>{_QUAL})(?P<unit>years?|yrs?\b\.?|months?|mths?\b\.?|decades?|quarters?|"
                     r"FYs?|F\.\s?Y\.?s?|AYs?|A\.\s?Y\.?s?)(?![a-z])(?P<tail>['’]s?|['’])?", re.I)
_DECADE = re.compile(r"\b(?:a|the|last|past|one)\s+(?:full\s+)?decade\b", re.I)
_HALF_DECADE = re.compile(r"\bhalf\s+a\s+decade\b", re.I)


def plain(text: str | None) -> str:
    """The text with every length of time written as digits and 'years' / 'months' / 'financial years' / 'assessment years'."""
    text = re.sub(r"\bF\.\s?Y\.?(?=\W|\d|$)", "FY", text or "")
    text = re.sub(r"\bA\.\s?Y\.?(?=\W|\d|$)", "AY", text)
    text = _HALF_DECADE.sub("5 years", text)
    text = _DECADE.sub(lambda m: (re.match(r"last|past", m.group(0), re.I).group(0) + " 10 years") if re.match(r"last|past", m.group(0), re.I) else "10 years", text)

    def one(m: re.Match) -> str:
        n, unit, q = number(m.group("n")), m.group("unit").lower().replace(".", "").replace(" ", ""), m.group("q").strip()
        if n is None or m.group("n").isdigit() and re.match(r"\s*-", m.group("gap")) and unit.startswith("m") and text[max(0, m.start() - 1):m.start()].isdigit():
            return m.group(0)
        if unit.startswith("decade"):
            n, unit = n * 10, "years"
        elif unit.startswith("quarter"):
            n, unit = n * 3, "months"
        elif unit.startswith("fy"):
            unit = "financial years"
        elif unit.startswith("ay"):
            unit = "assessment years"
        else:
            unit = "months" if unit.startswith("m") else "years"
        plus = "+" if "+" in m.group("gap") else ""
        return f"{n}{plus} {q + ' ' if q else ''}{unit}" + ("" if (m.group("tail") or "").strip() else "")
    return _LENGTH.sub(one, text)


# ---------------------------------------------------------------- financial years named one by one

FY = re.compile(r"(?<!\d)(?:FY\s*)?(20\d{2})\s*[-–—/]\s*(?:20)?(\d{2})(?!\d)", re.I)
_FY_SHORT = re.compile(r"(?<![\d.,/\-–])(\d{2})\s*[-–—/]\s*(\d{2})(?![\d/]|[.\-–]\d|\s*(?:%|years|months|marks|days|lakh|crore|persons|employees))")
_FY_WORD = re.compile(r"\b(?:FYs?|financial\s+years?|fiscal\s+years?|AYs?|assessment\s+years?|years?)\b", re.I)


def fy_start(a: str, b: str) -> int | None:
    y, end = int(a), int(b)
    return y if end == (y + 1) % 100 else None


def fy_mentions(text: str) -> list[tuple[int, int, int, bool]]:
    """[(first calendar year of the FINANCIAL year, start, end, written as an assessment year)] of '2024-25', 'FY 24-25', '2023-2024',
    'AY 2025-26' (= FY 2024-25)."""
    found = [(s, m.start(), m.end()) for m in FY.finditer(text) if (s := fy_start(m.group(1), m.group(2))) is not None]
    for m in _FY_SHORT.finditer(text):
        s = fy_start("20" + m.group(1), m.group(2))
        if s is None or not 2005 <= s <= 2045 or any(a < m.end() and m.start() < b for _, a, b in found):
            continue
        before = text[max(0, m.start() - 60):m.start()]
        listed = any(abs(m.start() - b) <= 25 or abs(a - m.end()) <= 25 for _, a, b in found)
        if listed or re.search(r"(?:\bFYs?|\bAYs?|\byears?)\b[^.;]{0,45}$", before, re.I):
            found.append((s, m.start(), m.end()))
    out = []
    for s, a, b in sorted(found, key=lambda x: x[1]):
        words = [w.group(0).lower() for w in _FY_WORD.finditer(text, max(0, a - 160), a + 2) if not re.search(r"[.;]\s", text[w.end():a])]
        named = [w for w in words if not re.fullmatch(r"years?", w)]
        after = re.match(r"\s*\(?\s*(AY|assessment\s+year)\b", text[b:], re.I)
        ay = bool(named and named[-1].startswith("a")) or bool(after)
        out.append((s - 1 if ay else s, a, b, ay))
    return out


# ---------------------------------------------------------------- 'the last N years' and its reference date

_LAST = r"(?:immediately\s+preceding|immediate\s+(?:past|preceding|last)|last|past|preceding|previous|prior|latest|trailing|recent)"
_YEARS = r"(?P<n>\d{1,3})\+?\s+(?P<q>(?:[a-z]+\s+){0,3}?)(?P<unit>years|months)\b['’]?"
_RELATIVE = re.compile(rf"\b{_LAST}\s+(?:the\s+)?(?:period\s+of\s+|block\s+(?:period\s+)?of\s+)?{_YEARS}", re.I)
_TO_BID = (r"(?:the\s+)?(?:\w+\s+){0,4}?(?:bids?|tenders?|submission|due|closing|opening|dates?|NIT|RFP|EOI|publication|issue)\b")
_REVERSED = (
    re.compile(rf"\b{_YEARS}\s+(?:period\s+)?(?:immediately\s+|just\s+)?(?:preceding|prior\s+to|previous\s+to|before|up\s*to)\s+{_TO_BID}", re.I),
    re.compile(rf"\bnot\s+(?:be\s+)?(?:older|earlier)\s+than\s+(?:the\s+)?(?:last\s+)?{_YEARS}", re.I),
    re.compile(rf"\bwithin\s+(?:a\s+period\s+of\s+)?(?:the\s+)?{_YEARS}\s+(?:(?<=years\s)(?:of|from)|before|prior\s+to|preceding)\s+(?:the\s+)?(?:bid|tender|last\s+date|due\s+date|date\s+of\s+(?:bid|submission|issue))", re.I))  # 'within six months from the last date' looks ahead
_ENDING = re.compile(rf"\b{_YEARS}\s+(?:period\s+)?(?:ending|ended)\b", re.I)
_BEFORE_FY = re.compile(rf"\b{_YEARS}\s+(?:immediately\s+)?(?:prior\s+to|preceding|before|previous\s+to)\s+(?:the\s+)?(?:FY|AY|financial\s+year|assessment\s+year|year)?\s*$", re.I)
# '3 years before the bid date' of the company itself is its age, not a window for its projects
_AGE_BEFORE = re.compile(r"\b(?:at\s+least|minimum(?:\s+of)?|not\s+less\s+than|existence|incorporat\w*|establish\w*|registered|founded|operational|"
                         r"in\s+(?:the\s+)?business|warranty|defect\w*|since)\b[^.;]{0,60}$", re.I)
_LAST_ONE = re.compile(rf"\b(?:in|for|during|of|as\s+per|as\s+on|at\s+the\s+end\s+of)\s+(?:the\s+)?(?:immediately\s+)?(?:last|preceding|previous|latest)\s+(?:completed\s+|audited\s+)*(?:financial|fiscal)\s+year\b(?!['’]?s\b)", re.I)

_DAY = (rf"(?:{DATE_ANY.pattern}|{_SHORT_YEAR.pattern}|{_TWO_DIGIT_YEAR.pattern}|{MONTH_YEAR.pattern.replace('?P<mon>', '?:').replace('?P<y>', '?:')})")
_AS_ON = re.compile(rf"\b(?:as\s+(?:on|at|of)|ending(?:\s+(?:on|with|in|at))?|ended(?:\s+(?:on|in|at))?)\s+(?:the\s+)?(?:date\s+|month\s+of\s+)?(?P<day>{_DAY})", re.I)


_YEAR_ENDING = re.compile(rf"\b(?:FY|(?:(?:financial|fiscal|accounting)\s+)?year)\s*(?:20\d\d\s*)?[(,\s]*(?:ending|ended)(?:\s+(?:on|in|as\s+on))?\s+(?:the\s+)?(?P<day>{_DAY})", re.I)


def as_on_date(text: str | None) -> tuple[date | None, str | None]:
    """The criterion's own reference date ('as on 31.03.2026', 'as at 31st March 2026', 'ending March 2025', "ended 31st March'25")."""
    for m in _AS_ON.finditer(text or ""):
        d = parse_end(m.group("day"))
        if d:
            return d, m.group(0).strip()
    return None, None


def _end_of_fy(text: str) -> tuple[date | None, str | None, tuple[int, int] | None]:
    """'as on the last day of FY 24-25', 'ending FY 2024-25', 'up to FY 2024-25': the end of that year."""
    for s, a, b, _ in fy_mentions(text):
        m = re.search(r"(?:\b(?:as\s+(?:on|at|of)|at)\s+(?:the\s+)?(?:last\s+day|end|close|31(?:st)?\s+March)\s+of|\bending(?:\s+(?:on|with|in))?|\bended(?:\s+(?:on|with|in))?|\bup\s*to|\btill)\s+(?:the\s+)?"
                      r"(?:FY|AY|financial\s+year|assessment\s+year|year)?\s*$", text[max(0, a - 70):a], re.I)
        if m and not re.search(r"(?:20\d\d|\d\d)\s*[-–]\s*\d\d\s*(?:up\s*to|till)", text[max(0, a - 40):a], re.I):
            return date(s + 1, 3, 31), " ".join(text[a - (len(text[max(0, a - 70):a]) - m.start()):b].split()), (a, b)
    return None, None, None


def relative_match(text: str) -> re.Match | None:
    """The look-back period of a ``plain`` text, in either word order ('last 3 years', '3 years preceding the bid date', '3 financial
    years ending March 2025', '3 financial years prior to 2025-26')."""
    if m := _RELATIVE.search(text):
        return m
    for rx in _REVERSED:
        for m in rx.finditer(text):
            if not _AGE_BEFORE.search(text[max(0, m.start() - 80):m.start()]):
                return m
    for m in _ENDING.finditer(text):
        if not re.search(r"\b(?:contract|warranty|validity|support|existence)\b[^.;]{0,40}$", text[max(0, m.start() - 60):m.start()], re.I):
            return m
    for _, a, _, _ in fy_mentions(text):
        m = _BEFORE_FY.search(text[:a])
        if m:
            return m
    return None


_BETWEEN = re.compile(rf"\b(?:between|from|during|period\s*:?)\s+(?:the\s+)?(?:period\s+(?:from\s+|of\s+)?)?(?P<a>{_DAY})\s*(?:to|and|till|until|up\s*to|[-–])\s*(?:the\s+)?(?P<b>{_DAY})", re.I)
_SINCE = re.compile(rf"\b(?P<cue>on\s+or\s+after|since|after|not\s+(?:earlier|before|prior)\s+(?:than|to)?|later\s+than|w\.?\s?e\.?\s?f\.?|from)\s+(?:the\s+)?(?P<a>{_DAY})", re.I)
_SINCE_FY = re.compile(r"\b(on\s+or\s+after|since|after|from)\s+(?:the\s+)?(?:FY|AY|financial\s+year|assessment\s+year)?\s*$", re.I)
# a date that belongs to a paper, a registration or the tender itself, not to when the work was done
_NOT_WORK_DATE = re.compile(r"\b(?:regist\w+|incorporat\w+|certificates?|licen[cs]e\w*|corrigend\w+|amend\w+|notif\w+|circular|G\.?O\.?|act|rules?|dated|valid\w*|establish\w+|exist\w+|"
                            r"turnover|net[\s-]*worth|warranty|EMD|guarantee)\b[^.;]{0,40}$", re.I)
_EACH = re.compile(r"\b(?:each|every)\s+(?:of\s+)?(?:the\s+)?(?:(?:last|past|preceding|previous)\s+)?(?:\d{1,2}\s+)?(?:(?:financial|fiscal|calendar|consecutive|assessment)\s+)*years?\b|\bper\s+(?:year|annum)\b|"
                   r"\b(?:each|every)\s+(?:of\s+)?(?:the\s+)?FYs?\b|\byear\s+(?:on|after|by)\s+year\b", re.I)
AUDITED = re.compile(r"\baudited\b", re.I)
_SENTENCE_END = re.compile(r"[.;](?=\s+[A-Z(•\-])|\n|•")
LAST_AUDITED_RX = re.compile(r"\b(?:last|latest|most\s+recent|preceding|previous)\s+audited\s+(?:financial\s+|annual\s+)?"
                             r"(?:year|report|statements?|balance[\s-]*sheets?|accounts?|results?)\b", re.I)


def says_audited(text: str, at: int | None = None) -> bool:
    """The sentence of ``text`` holding position ``at`` (else any sentence) says 'audited'."""
    text = text or ""
    if at is None:
        return bool(AUDITED.search(text))
    start = max((m.end() for m in _SENTENCE_END.finditer(text, 0, at)), default=0)
    nxt = _SENTENCE_END.search(text, at)
    return bool(AUDITED.search(text[start:nxt.start() if nxt else len(text)]))


def auditable_by(fy_end_year: int, bid_date: date) -> bool:
    """The financial year ending 31 March ``fy_end_year`` could be audited by ``bid_date``: from three months after it
    ends (audits of Indian companies are commonly signed from June; the statutory limit is the AGM by 30 September,
    so a bid in July-September is flagged by ``audit_assumed``). A year ended weeks before the bid is never audited."""
    return date(fy_end_year, 6, 30) <= bid_date


def audit_assumed(fy_end_year: int, bid_date: date) -> bool:
    """The year counts as audited by the bid date only on the common timetable, not on the statutory limit."""
    return date(fy_end_year, 6, 30) <= bid_date < date(fy_end_year, 9, 30)


def _last_fy_end(day: date) -> int:
    """The year in which the last financial year completed on or before ``day`` ends."""
    return day.year if (day.month, day.day) >= (3, 31) else day.year - 1


def read(text: str | None, bid_date: date | None, *, financial: bool = False, audited: bool | None = None,
         audited_fys: Iterable[str] = ()) -> dict[str, Any]:
    """{kind: 'explicit'|'relative'|None, n, unit, financial, fys, start, end, how, assumed, problem, each, not_yet_audited, unaudited_fys}.

    A list of years wins ('FY 2022-23, 23-24 and 24-25' as listed; 'to' between two fills the years between; assessment years are moved to
    their financial years); then dates ('between 01.04.2024 and 31.03.2025', 'since 1 April 2025'); then 'the last N years / months' counted
    back from the criterion's own date ('ending March 2025', 'as on 31.03.2026', 'prior to FY 2025-26'), else from the bid date, said as an
    assumption. ``financial`` reads 'years' as financial years. Audited years counted back from the bid date are those that could be
    audited by then (``auditable_by``) unless in ``audited_fys``. What cannot be placed gives ``problem``."""
    text = plain(text)
    out: dict[str, Any] = {"kind": None, "n": None, "unit": "years", "financial": financial, "fys": [], "start": None, "end": None,
                           "how": "not stated", "assumed": False, "problem": None, "not_yet_audited": None, "ref": None, "each": bool(_EACH.search(text))}
    m = relative_match(text)
    named = fy_mentions(text)
    ref, ref_quote = as_on_date(text)
    if not ref:
        ref, ref_quote, used = _end_of_fy(text)
        named = [x for x in named if used is None or (x[1], x[2]) != used]
    out["ref"] = ref
    if not m and financial and (ends := [d for x in _YEAR_ENDING.finditer(text) if (d := parse_end(x.group("day"))) and d.month == 3]):
        years = sorted({d.year - 1 for d in ends} | {x[0] for x in named})  # 'the financial year ending 31st March 2025', 'FY 2025 (ending 31.03.2025)'
        out.update(kind="explicit", n=len(years), financial=True, fys=[fy_label(y) for y in years], start=date(years[0], 4, 1), end=date(years[-1] + 1, 3, 31), how="explicit in the requirement")
        return out
    # a year named only as the limit of the period ('prior to 2025-26', 'after FY 2024-25', 'excluding 2020-21')
    listed, since = [], None
    for s, a, b, ay in named:
        before = text[max(0, a - 60):a]
        if re.search(r"\b(?:prior\s+to|preceding|before|previous\s+to|earlier\s+than)\s+(?:the\s+)?(?:FY|AY|financial\s+year|assessment\s+year|year)?\s*$", before, re.I):
            ref, ref_quote = date(s, 3, 31), " ".join((before[re.search(r"(?:prior\s+to|preceding|before|previous\s+to|earlier\s+than)[^;]*$", before, re.I).start():] + text[a:b]).split())
        elif re.search(r"\b(?:excluding|except(?:ing)?|other\s+than|barring|not\s+including)\b[^,;.]{0,25}$", before, re.I):
            out.update(problem=f"'{' '.join((before[-25:] + text[a:b]).split())}' leaves a year out of the period", how="not determined")
            return out
        elif (c := _SINCE_FY.search(before)) and not re.match(r"\s*(?:to|till|up\s*to|[-–])", text[b:], re.I) and (c.group(1).lower() != "from" or len(named) == 1):
            since = (date(s + 1, 4, 1) if c.group(1).lower() == "after" else date(s, 4, 1), " ".join((before[c.start():] + text[a:b]).split()))
        else:
            listed.append((s, a, b, ay))
    if m and len(listed) == 1 and int(m.group("n")) > 1 and m.group("unit").lower() == "years":
        s, a, b, _ = listed[0]
        out.update(problem=f"'{' '.join(m.group(0).split())}' and '{text[a:b]}' do not name the same years", how="not determined")
        return out
    if listed:
        years: list[int] = []
        for k, (s, a, b, _) in enumerate(listed):
            if k and s > listed[k - 1][0] and re.fullmatch(r"\s*\(?\s*(?:to|till|until|through|up\s*to|[-–])\s*(?:the\s+)?(?:FY|AY|financial\s+year|assessment\s+year)?\s*", text[listed[k - 1][2]:a], re.I):
                years += range(listed[k - 1][0] + 1, s)
            years.append(s)
        years = sorted(set(years))
        ay = any(x[3] for x in listed)
        out.update(kind="explicit", n=len(years), financial=True, fys=[fy_label(y) for y in years], start=date(years[0], 4, 1), end=date(years[-1] + 1, 3, 31),
                   how="explicit in the requirement" + (" (assessment years, one after their financial years)" if ay else ""))
        return out
    if not financial:
        if since:
            out.update(kind="relative", start=since[0], how=f"'{since[1]}' in the requirement")
            return out
        for rx in (_BETWEEN, _SINCE):
            d = next((x for x in rx.finditer(text) if not _NOT_WORK_DATE.search(text[max(0, x.start() - 60):x.start()])), None)
            if not d or m and rx is _SINCE:
                continue
            start = parse_tender_date(d.group("a")) or _month_start(d.group("a"))
            end = parse_end(d.group("b")) if rx is _BETWEEN else None
            if start and (end or rx is _SINCE):
                out.update(kind="relative", start=start, end=end, how=f"'{' '.join(d.group(0).split())}' in the requirement")
                return out
    elif since or (d := _BETWEEN.search(text)) and (parse_tender_date(d.group("a")) or _month_start(d.group("a"))) and parse_end(d.group("b")):
        first = since[0] if since else parse_tender_date(d.group("a")) or _month_start(d.group("a"))
        last = parse_end(d.group("b")) if not since else bid_date
        if last:
            fys = [y for y in range(first.year - 1, last.year + 1) if date(y, 4, 1) >= first and date(y + 1, 3, 31) <= last]
            if fys:
                out.update(kind="explicit", n=len(fys), financial=True, fys=[fy_label(y) for y in fys], start=date(fys[0], 4, 1), end=date(fys[-1] + 1, 3, 31),
                           how=f"'{since[1] if since else ' '.join(d.group(0).split())}' in the requirement")
                return out
    if m:
        n, unit, word = int(m.group("n")), m.group("unit").lower(), (m.group("q") or "").lower()
        fin = unit == "years" and (bool(re.search(r"financial|fiscal|assessment|accounting", word)) or financial and "calendar" not in word)
        quote = " ".join(m.group(0).split())
    else:
        if financial and not ref and (ends := sorted({d.year - 1 for x in re.finditer(_DAY, text, re.I) if (d := parse_end(x.group(0))) and (d.month, d.day) == (3, 31)})):
            # 'net worth on 31.03.2026', 'the audited balance sheet of 31st March 2026': the year that ends on that day
            out.update(kind="explicit", n=len(ends), financial=True, fys=[fy_label(y) for y in ends], start=date(ends[0], 4, 1), end=date(ends[-1] + 1, 3, 31), how="the year ending on the day the requirement names")
            return out
        m = LAST_AUDITED_RX.search(text) if financial else None
        if m:
            audited = True  # 'as per the last audited financial report': the latest audited year
        elif financial and not ref:
            m = _LAST_ONE.search(text)
        if not m:
            return out
        n, unit, fin, quote = 1, "years", True, " ".join(m.group(0).split())
    if not n:
        return out
    out.update(kind="relative", n=n, unit=unit, financial=fin)
    if fin:
        if ref:
            last_end = _last_fy_end(ref)
            how = f"the last {n} financial years ending 31.03.{last_end} ('{ref_quote}' in the requirement)"
        elif bid_date:
            last_end = bid_date.year if (bid_date.month, bid_date.day) > (3, 31) else bid_date.year - 1
            how = (f"assumed: the last {n} financial years completed before the bid date {bid_date:%d.%m.%Y} "
                   "(the requirement gives no 'as on' date)")
            out["assumed"] = True
            if (says_audited(text, m.start()) if audited is None else audited) and not auditable_by(last_end, bid_date):
                latest = fy_label(last_end - 1)
                years_ = "the latest audited financial year" if n == 1 else f"the last {n} audited financial years"
                if latest in set(audited_fys):
                    how = (f"assumed: {years_} before the bid date {bid_date:%d.%m.%Y}; FY {latest} ended "
                           f"31.03.{last_end}, less than three months before the bid, and counts because its audited "
                           "statement dated on or before the bid date is in PMS")
                else:
                    out["not_yet_audited"] = latest
                    out["unaudited_fys"] = [fy_label(y) for y in range(last_end - n, last_end)]
                    last_end -= 1
                    how = (f"assumed: {years_} before the bid date {bid_date:%d.%m.%Y}: FY {latest} ended "
                           f"31.03.{last_end + 1}, less than three months before the bid, so it could not yet be audited "
                           "(no audited statement for it dated on or before the bid date in PMS)")
        else:
            out.update(problem=f"'{quote}' cannot be placed: the requirement gives no 'as on' date and the bid date could not be read",
                       how="not determined (bid date not read)")
            return out
        out.update(fys=[fy_label(y) for y in range(last_end - n, last_end)], start=date(last_end - n, 4, 1), how=how)
        return out
    anchor = ref or bid_date
    if not anchor:
        out.update(problem=f"'{quote}' cannot be placed: the requirement gives no 'as on' date and the bid date could not be read",
                   how="not determined (bid date not read)")
        return out
    start = months_before(anchor, n if unit == "months" else 12 * n)
    out.update(start=start, end=ref, how=f"{n} {unit} back from {'the ' + repr(ref_quote) if ref else 'the bid date'} {anchor:%d.%m.%Y}")
    return out


def _month_start(s: str) -> date | None:
    m = MONTH_YEAR.search(s or "")
    if not m:
        return None
    y = int(m.group("y"))
    return date(y if y > 99 else 2000 + y, MONTHS[m.group("mon").lower()], 1)


# ---------------------------------------------------------------- how long: the age of the company, years of experience

_SPAN = re.compile(r"(?<![\w.])(?P<n>\d{1,3})\+?\s+(?P<q>(?:(?:completed|full|financial|fiscal|calendar|continuous|consecutive|relevant|audited|assessment|immediate|preceding|successive|complete)\s+){0,2})(?P<unit>years|months)\b", re.I)
_OF_CONTRACT = re.compile(r"\b(?:contract|agreement|warrant\w+|guarantee|tenure|duration|valid\w*|AMC|CMC|support|maintenance|O\s*&\s*M|retention|defect\w*|escrow|renew\w*|completion\s+period|"
                          r"turnover|profit|net[\s-]*worth|balance\s+sheets?|returns?|solvency)\b", re.I)
_OF_AGE = re.compile(r"\b(?:exist\w*|incorporat\w*|establish\w*|incept\w*|formation|formed|registered|registration|founded|operat\w*|in\s+(?:the\s+)?business|standing|old|function\w*|compan(?:y|ies)|firm)\b", re.I)
_OF_TRADE = re.compile(r"\b(?:experience|field|presence|sector|industry|domain|practice|engaged)\b", re.I)
_UPPER = re.compile(r"\b(?:not\s+(?:be\s+)?(?:more|older|greater)\s+than|(?:not\s+(?:to\s+)?exceed(?:ing)?)|less\s+than|within|maximum(?:\s+of)?|up\s*to|younger\s+than)\s*(?:the\s+)?(?:last\s+)?$", re.I)


def ages(text: str | None) -> list[dict[str, Any]]:
    """Every length of time a condition asks of the company: [{years, limit 'min'|'max', about 'age'|'trade'|None, text}]. The length of a
    contract, warranty or support, and the years of accounts, are left out."""
    text = plain(text)
    out = []
    for m in _SPAN.finditer(text):
        near_l, near_r = text[max(0, m.start() - 70):m.start()], text[m.end():m.end() + 60]
        near_l = re.split(r"[.;]\s", near_l)[-1]
        near_r = re.split(r"[.;](?:\s|$)|\band\b", near_r)[0]
        clause = re.split(r"\band\b", near_l)[-1]
        if _OF_CONTRACT.search(clause) and not _OF_AGE.search(near_r) or _OF_CONTRACT.search(near_r[:25]):
            continue
        limit = "max" if _UPPER.search(near_l) and not re.search(r"\bnot\s+(?:be\s+)?less\s+than\s*$", near_l, re.I) else "min"
        about = "age" if _OF_AGE.search(clause) or _OF_AGE.search(near_r) else "trade" if _OF_TRADE.search(clause) or _OF_TRADE.search(near_r) else None
        out.append({"years": int(m.group("n")) / (12 if m.group("unit").lower() == "months" else 1), "limit": limit, "about": about, "text": " ".join(m.group(0).split())})
    return out


# ---------------------------------------------------------------- what nothing placed

def left_over(text: str | None, per: dict[str, Any] | None = None) -> list[str]:
    """Time words of a condition that ``read`` does not place, to be named as not checked: single calendar years ('2023, 2024 and 2025'),
    and a period the reader found no form for ('the last few years')."""
    text = plain(text)
    out = []
    if not (per and (per.get("fys") or per.get("start"))):
        for m in re.finditer(r"\b(?:years?|FY|AY)\s*:?\s*(20\d\d(?:\s*(?:,|and|&|to|or)\s*20\d\d)*)(?!\s*[-–/]\s*\d)", text, re.I):
            out.append(" ".join(m.group(0).split()))
        for m in re.finditer(rf"\b{_LAST}\s+(?:few|several|couple\s+of|many)\s+(?:financial\s+)?years\b", text, re.I):
            out.append(" ".join(m.group(0).split()))
    return list(dict.fromkeys(out))


_LIMIT_DATE = re.compile(rf"\b(?:on\s+or\s+(?:before|after)|not\s+(?:later|earlier)\s+than|since|after|before|prior\s+to)\s+(?:the\s+)?{_DAY}", re.I)


def limits(text: str | None) -> list[str]:
    """Every length of time and every 'since / on or before <date>' a condition states, the length of a contract, warranty or support aside."""
    said = plain(text)
    out = []
    for m in _SPAN.finditer(said):
        near = re.split(r"[.;]\s", said[max(0, m.start() - 70):m.start()])[-1]
        ahead = re.search(r"\bwithin\s+(?:a\s+period\s+of\s+)?$", said[max(0, m.start() - 30):m.start()], re.I) and \
            re.match(r"\s*(?:from|of|after)\b(?![^.;]{0,40}\b(?:bids?|tender|submission|due\s+date|incorporation|registration)\b)", said[m.end():], re.I)
        later = ahead or re.match(r"\s*(?:from|of|after)\s+(?:the\s+)?(?:date\s+of\s+)?(?:the\s+)?(?:award|work\s*order|LO[IA]|receipt|signing|agreement|contract|issue)", said[m.end():], re.I)
        if not later and not _OF_CONTRACT.search(re.split(r"\band\b", near)[-1]) and not _OF_CONTRACT.search(said[m.end():m.end() + 30]):  # 'within one month from the award' is no condition at the bid
            lead = re.search(rf"(?:\b(?:in\s+each\s+of\s+|for\s+|during\s+)?(?:the\s+)?{_LAST}\s+|\bat\s+least\s+)+$", said[max(0, m.start() - 40):m.start()], re.I)
            out.append(" ".join(((lead.group(0) if lead else "") + m.group(0)).split()))
    out += [" ".join(m.group(0).split()) for m in _LIMIT_DATE.finditer(said) if not re.search(r"\b(?:bids?|tender|submission|EMD)\b[^.;]{0,30}$", said[max(0, m.start() - 40):m.start()], re.I)]
    return list(dict.fromkeys(out))
