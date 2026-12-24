"""What a CV states about one person, each with the line of the page it stands on: dated jobs, degrees, certificates named.

Rules only: they read what CVs print in a common form (a section heading, 'Jun 2015 - Mar 2019', 'B.E. (Computer)') and leave the rest unread. A job
counts only under a heading for work, a degree only under one for education; without such headings nothing is read and the person stays unproven.
A CV is the person's own word: whether it is enough is for the caller (staff.py) to decide, by the proof the tender asks for.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MONTH = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_WHEN = rf"(?:(?:\d{{1,2}}(?:st|nd|rd|th)?\s+)?{_MONTH}\.?[\s,'’-]*(?:20|19)\d{{2}}|(?:\d{{1,2}}[/.-])?\d{{1,2}}[/.-](?:20|19)\d{{2}}|(?:20|19)\d{{2}})"
_NOW = r"(?:present|current(?:ly)?|now|today|(?:till\s+|to\s+)?date|till\s+now|ongoing|continuing)"  # 'date': what is left of 'till date'
_SPAN = re.compile(rf"(?<![\w/.-])(?P<a>{_WHEN})\s*(?:-|–|—|\bto\b|\btill\b|\buntil\b|\bupto\b|\bup\s+to\b)\s*(?:the\s+)?(?P<b>{_WHEN}|{_NOW})(?![\w/]|-\d)", re.I)
_SINCE = re.compile(rf"\b(?:since|from)\s+(?P<a>{_WHEN})(?:\s*(?:-|–|—|\bto\b|\btill\b)\s*(?P<b>{_NOW}))?(?!\s*(?:-|–|—|\bto\b|\btill\b|\w))", re.I)

_HEADINGS = (  # the heading of a section says what its lines are about
    ("work", re.compile(r"(?:(?:work|professional|employment|career|job|industry|relevant|total)\s+)*(?:experience|history|employment|employment\s+record|work\s+record)"
                        r"(?:\s+(?:details|summary|record|history))?|organi[sz]ational\s+experience|career\s+(?:profile|graph|history)", re.I)),
    ("study", re.compile(r"(?:(?:educational?|academic|professional|scholastic|technical)\s+)*(?:education|qualifications?|academics?|credentials|background)(?:\s+(?:details|summary|and\s+training))?|"
                         r"academic\s+(?:profile|details|record)|education(?:al)?\s+(?:details|profile|and\s+certifications?)", re.I)),
    ("certificates", re.compile(r"(?:(?:professional|technical)\s+)?(?:certifications?|certificates|trainings?|courses|licen[cs]es)(?:\s+(?:and|&)\s+\w+)*", re.I)),
    ("other", re.compile(r"(?:(?:key|major|academic|personal|professional|recent|selected|technical|core|soft|it)\s+)*(?:projects?(?:\s+(?:details|handled|undertaken|experience))?|skills?(?:\s+set)?|"
                         r"competenc(?:y|ies)|details|information|profile|summary|objective|hobbies|interests|languages?(?:\s+known)?|declaration|achievements?|awards|strengths|"
                         r"references?|responsibilities|internships?|career\s+objective)", re.I)),
)
_DEGREES = (  # as a tender names it (checks._norm_degree): how a CV writes it. Short forms only with capitals: 'be' and 'me' are words
    ("BE", re.compile(r"\bB\.\s?E\b\.?|\bBE\b|\bBachelor(?:['’]?s)?\s+(?:of|in)\s+Engineering\b", 0)),
    ("BTECH", re.compile(r"\bB\.?\s?[Tt](?:ech|ECH)\b|\bBachelor(?:['’]?s)?\s+(?:of|in)\s+Technology\b", 0)),
    ("ME", re.compile(r"\bM\.\s?E\b\.?|\bME\b(?=\s*[(,-])|\bMaster(?:['’]?s)?\s+(?:of|in)\s+Engineering\b", 0)),
    ("MTECH", re.compile(r"\bM\.?\s?[Tt](?:ech|ECH)\b|\bMaster(?:['’]?s)?\s+(?:of|in)\s+Technology\b", 0)),
    ("MCA", re.compile(r"\bM\.?\s?C\.?\s?A\b\.?|\bMaster(?:['’]?s)?\s+(?:of|in)\s+Computer\s+Applications?\b", 0)),
    ("BCA", re.compile(r"\bB\.?\s?C\.?\s?A\b\.?|\bBachelor(?:['’]?s)?\s+(?:of|in)\s+Computer\s+Applications?\b", 0)),
    ("MBA", re.compile(r"\bM\.?\s?B\.?\s?A\b\.?|\bMaster(?:['’]?s)?\s+(?:of|in)\s+Business\s+Administration\b", 0)),
    ("MSC", re.compile(r"\bM\.?\s?S[Cc]\b\.?|\bMaster(?:['’]?s)?\s+(?:of|in)\s+Science\b", 0)),
    ("BSC", re.compile(r"\bB\.?\s?S[Cc]\b\.?|\bBachelor(?:['’]?s)?\s+(?:of|in)\s+Science\b", 0)),
    ("MCOM", re.compile(r"\bM\.?\s?C(?:om|OM)\b|\bMaster(?:['’]?s)?\s+(?:of|in)\s+Commerce\b", 0)),
    ("BCOM", re.compile(r"\bB\.?\s?C(?:om|OM)\b|\bBachelor(?:['’]?s)?\s+(?:of|in)\s+Commerce\b", 0)),
    ("PHD", re.compile(r"\bPh\.?\s?D\b|\bDoctor\s+of\s+Philosophy\b", 0)),
    ("PGDM", re.compile(r"\bPGDM\b|\bPost\s?-?\s?[Gg]raduate\s+Diploma\s+in\s+Management\b", 0)),
)
_NOT_HELD = re.compile(r"\b(?:pursuing|appearing|appeared|perusing|discontinued|dropped|incomplete|not\s+completed|expected|awaited)\b", re.I)


def _lines(pages: dict[int, str]) -> list[tuple[int, str]]:
    return [(n, line.strip()) for n in sorted(pages) for line in str(pages[n]).split("\n") if line.strip()]


def _heading(line: str) -> str | None:
    """The kind of section a line opens; None for a line of text. A heading stands alone on its line, or before a colon that ends it."""
    bare = re.sub(r"^[\W\d_]+|[\W_]+$", "", line)
    if not bare or len(bare.split()) > 5:
        return None
    return next((kind for kind, rx in _HEADINGS if rx.fullmatch(bare)), None)


def sections(pages: dict[int, str]) -> list[tuple[str | None, int, str]]:
    """Every line with the kind of section it stands in: [(kind or None, page, line)]. A line too short to be found again on its page ('MCA') takes the
    next one with it."""
    out, kind, lines = [], None, _lines(pages)
    for n, (page, line) in enumerate(lines):
        if head := _heading(line):
            kind = head
            continue
        after = lines[n + 1] if n + 1 < len(lines) else (0, "")
        out.append((kind, page, f"{line} {after[1]}" if len(line) < 10 and after[0] == page and not _heading(after[1]) else line))
    return out


def _date(text: str, *, end: bool) -> date | None:
    """The month a CV prints. A bare year is read so that it never lengthens a job: its end as January, its start as December."""
    year = int(re.search(r"(?:20|19)\d{2}", text).group())
    if m := re.search(_MONTH, text, re.I):
        month = _MONTHS.index(m.group()[:3].lower()) + 1
    elif m := re.search(r"(\d{1,2})[/.-](?:20|19)\d{2}", text):
        month = int(m.group(1))
    else:
        month = 1 if end else 12
    return date(year, month, 1) if 1 <= month <= 12 else None


def jobs(pages: dict[int, str]) -> list[dict[str, Any]]:
    """The dated jobs under a heading for work: {start, end (None: still there), page, quote}. ``quote`` is the line with the dates."""
    out = []
    for kind, page, line in sections(pages):
        if kind != "work" or any(rx.search(line) for _, rx in _DEGREES):
            continue
        for m in list(_SPAN.finditer(line)) or list(_SINCE.finditer(line)):
            start = _date(m.group("a"), end=False)
            last = m.group("b") or "present"
            now = re.fullmatch(_NOW, last, re.I)
            stop = None if now else _date(last, end=True)
            if start is None or (stop is None and not now) or (stop is not None and stop < start):
                continue  # unreadable, or shorter than its own months: never guessed
            out.append({"start": start, "end": stop, "page": page, "quote": line})
    return out


def months_worked(found: list[dict[str, Any]], ref: date) -> int:
    """Whole months covered by the jobs up to ``ref``; months two jobs share count once. The month a job ends in is not counted, unless another job covers it."""
    covered: set[int] = set()
    upto = ref.year * 12 + ref.month - 1
    for j in found:
        a = j["start"].year * 12 + j["start"].month - 1
        b = min(upto, j["end"].year * 12 + j["end"].month - 1) if j["end"] else upto
        covered.update(range(a, b))
    return len(covered)


def degrees(pages: dict[int, str]) -> list[dict[str, Any]]:
    """The degrees under a heading for education, without those the line says are not finished: {degree, page, quote}."""
    out = []
    for kind, page, line in sections(pages):
        if kind == "study" and not _NOT_HELD.search(line):
            out += [{"degree": name, "page": page, "quote": line} for name, rx in _DEGREES if rx.search(line)]
    return out


def says_role(pages: dict[int, str], fits: Any) -> dict[str, Any] | None:
    """The first line under a heading for work, or of the CV's head, that names the role; ``fits(line)`` decides."""
    lines = sections(pages)
    for kind, page, line in [x for x in lines if x[0] == "work"] + [x for x in lines if x[0] is None][:8]:
        if len(line.split()) <= 16 and fits(line):
            return {"page": page, "quote": line}
    return None
