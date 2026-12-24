"""What a CV states about one person, each with the line of the page it stands on: dated jobs, degrees, certificates named.

Rules only: they read what CVs print in a common form (a section heading, 'Jun 2015 - Mar 2019', 'B.E. (Computer)') and leave the rest unread. A period
counts under a heading for work, or where its own line or the one beside it names an employer or a job title: in a CV with two columns the text runs
'Languages', then the jobs. Studies, projects and internships are no years of experience. A degree counts only under a heading for education.
A CV is the person's own word: whether it is enough is for the caller (staff.py) to decide, by the proof the tender asks for.
"""
from __future__ import annotations

import re
from datetime import date
from typing import Any

_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_MONTH = r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sept?(?:ember)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_WHEN = rf"(?:(?:\d{{1,2}}(?:st|nd|rd|th)?[\s,-]+)?{_MONTH}\.?[\s,'’-]*(?:\d{{1,2}}(?:st|nd|rd|th)?[\s,]+)?(?:20|19)\d{{2}}|(?:\d{{1,2}}[/.-])?\d{{1,2}}[/.-](?:20|19)\d{{2}}|(?:20|19)\d{{2}})"
_NOW = r"(?:present(?:ly(?:\s+working)?)?|still(?:\s+now)?|current(?:ly)?|now|today|(?:till\s+|to\s+)?date|till\s+now|ongoing|continuing)"  # 'date': what is left of 'till date'
_SPAN = re.compile(rf"(?<![\w/.-])(?P<a>{_WHEN})[\s.]*(?:-|–|—|\bto\b|\btill\b|\buntil\b|\bupto\b|\bup\s+to\b)\s*:?(?:\s*(?:-|–|—|\bto\b))?\s*(?:the\s+)?(?P<b>{_WHEN}|{_NOW})(?![\w/]|-\d)", re.I)
_SINCE = re.compile(rf"\bsince\s+(?P<a>{_WHEN})(?!\s*(?:-|–|—|\bto\b|\btill\b|(?!(?:as|in|at|with)\b)\w))", re.I)  # 'from Jan 2000' without an end says nothing of the end
_SUMMARY = re.compile(r"\b\d+(?:\.\d+)?\s*\+?\s*(?:years?|yrs?)\b|\b(?:career|experience[ds]?|expertise)\b[^,;|]*\bsince\b|\b(?:field|industry|domain|sector|area)\b", re.I)  # '20 years since 2000', 'in the IT field since 2005': a career summed up, no job
_NOT_WORK = re.compile(r"\b(?:career\s+(?:break|gap)|break|study\s+leave|travel(?:l?ing|s)?\s+(?:abroad|overseas)|sabbatical|gap\s+(?:year|period)|not\s+(?:working|employed)|un-?employ\w*|maternity|paternity|on\s+leave|long\s+leave|illness|medical\s+reasons?|(?:family|personal|health)\s+reasons?|preparation|preparing|volunteer\w*|"
                       r"(?:member(?:ship)?|secretary|president|treasurer)\b.{0,30}\b(?:society|association|club|committee|trust|temple)|bar\s+association|charitable\s+trust|job\s+search\w*|seeking|retired|retirement|household|home\s?maker)\b", re.I)  # a period with one of these words and no employer of its own is no work
_EMPLOYER = re.compile(r"\b(?:pvt|ltd|limited|inc|llp|llc|corp(?:oration)?|company|co|technologies|solutions|softwares?|soft|infotech|systems|services|labs?|bank|industries|enterprises|consultanc(?:y|ies)|department|ministry|municipal|government|VGIL|VGIPL|galaxy|employer|organi[sz]ation)\b", re.I)
_OPEN_END = re.compile(rf"(?:{_WHEN})\W*(?:to\b|till\b)?\W*$", re.I)  # a period whose end stands on the next line
_NOW_CELL = r"(?:till\s+(?:date|now)|to\s+date|present|current(?:ly)?|ongoing|continuing)(?!\s+\w)"  # alone in its cell: 'Date: 5 May', 'Present address' are something else
_TWO_CELLS = re.compile(rf"(?<![\w/.-])(?P<a>{_WHEN})\W+(?P<b>{_WHEN}|{_NOW_CELL})(?![\w/])", re.I)
_NEXT_DATE = re.compile(rf"^\W*(?:to\b(?!\s+date)|till\b(?!\s+(?:date|now)))?\W*(?:{_WHEN}|{_NOW_CELL})(?![\w/])", re.I)
_STUDY = re.compile(r"\b(?:cgpa|cgpi|sgpa|gpa|percentage|percentile|aggregate|marks|ssc|hsc|university|college|vidyalaya|school|semester|birth|dob)\b|\d\s*%", re.I)
_JOB = re.compile(r"\b(?:pvt|ltd|limited|inc|llp|infotech|technologies|solutions|softwares?\s+(?:private|pvt)|bank|work(?:ed|ing)\s+(?:as|at|in|with|for)|employer|organi[sz]ation|"
                  r"engineer|developer|programmer|manager|executive|analyst|officer|administrator|consultant|designer|tester|specialist|associate|architect|supervisor|accountant|director|"
                  r"team\s+lead(?:er)?|tech(?:nical)?\s+lead)\b", re.I)
_SURE_JOB = re.compile(r"\b(?:work(?:ing)?\s+(?:duration|period|tenure)|worked\s+as|working\s+as|position\s+held|employer|employment|virtual\s+galaxy)\b", re.I)  # says it is a job, whatever stands above
_NO_JOB = re.compile(r"\b(?:college|university|school|institute|polytechnic|vidyalaya|board|ssc|hsc|cgpa|cgpi|sgpa|percentage|semester|course|training|intern(?:ship)?s?|projects?|expected|pursuing|"
                     r"certificat\w*|diploma)\b|%", re.I)

_HEADINGS = (  # the heading of a section says what its lines are about
    ("work", re.compile(r"(?:(?:work|working|professional|employment|career|job|industry|relevant|total|details\s+of|it)\s+)*(?:experience|history|employment|employment\s+record|work\s+record)"
                        r"(?:\s+(?:details|summary|record|history))?|organi[sz]ational\s+experience|career\s+(?:profile|graph|history)|(?:work|job|employment)\s+profile", re.I)),
    ("study", re.compile(r"(?:(?:educational?|academic|professional|scholastic|technical)\s+)*(?:education|qualifications?|academics?|credentials|background)(?:\s+(?:details|summary|and\s+training))?|"
                         r"academic\s+(?:profile|details|record)|education(?:al)?\s+(?:details|profile|and\s+certifications?)", re.I)),
    ("certificates", re.compile(r"(?:(?:professional|technical)\s+)?(?:certifications?|certificates|trainings?|courses|licen[cs]es)(?:\s+(?:and|&)\s+\w+)*", re.I)),
    ("projects", re.compile(r"(?:(?:key|major|main|academic|personal|professional|recent|selected|technical|relevant)\s+)*(?:projects?(?:\s+(?:details|handled|undertaken|experience|profile|summary))?|internships?)", re.I)),
    ("other", re.compile(r"(?:(?:key|major|academic|personal|professional|recent|selected|technical|core|soft|it)\s+)*(?:skills?(?:\s+set)?|"
                         r"competenc(?:y|ies)|details|information|profile|summary|objective|hobbies|interests|languages?(?:\s+known)?|declaration|achievements?|awards|strengths|"
                         r"references?|responsibilities|career\s+objective)|(?:key\s+)?areas?\s+of\s+(?:expertise|interest)|(?:key\s+)?expertise|(?:skills?|career)\s+summary", re.I)),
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
_NOT_HELD = re.compile(r"\b(?:pursuing|appearing|appeared|perusing|discontinued|dropped|incomplete|not\s+completed|expected|awaited|under\s*-?\s*graduate\s+in)\b", re.I)


def _lines(pages: dict[int, str]) -> list[tuple[int, str]]:
    return [(n, line.strip()) for n in sorted(pages) for line in str(pages[n]).split("\n") if line.strip()]


def _heading(line: str) -> str | None:
    """The kind of section a line opens; None for a line of text. A heading stands alone on its line, or before a colon that ends it."""
    bare = re.sub(r"^[\W\d_]+|[\W_]+$", "", line)
    if not bare or len(bare.split()) > 5:
        return None
    return next((kind for kind, rx in _HEADINGS if rx.fullmatch(bare)), None)


def sections(pages: dict[int, str]) -> list[tuple[str | None, int, str]]:
    """Every line with the kind of section it stands in: [(kind or None, page, line)]."""
    out, kind = [], None
    for page, line in _lines(pages):
        if head := _heading(line):
            kind = head
            continue
        out.append((kind, page, line))
    return out


def _quote(lines: list[tuple[str | None, int, str]], n: int) -> str:
    """The line; one too short to be found again on its page ('MCA') takes the next one with it."""
    kind, page, line = lines[n]
    after = lines[n + 1] if n + 1 < len(lines) and lines[n + 1][:2] == (kind, page) else None
    return f"{line} {after[2]}" if after and len(line) < 10 else line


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


def _periods(lines: list[tuple[str | None, int, str]]) -> list[tuple[str | None, int, str, list[re.Match], str]]:
    """The lines with a period: (section, page, line, periods, the lines beside it). A period broken over two lines, as in the cells of a table, is put together."""
    out, skip = [], False
    for n, (kind, page, line) in enumerate(lines):
        if skip:
            skip = False
            continue
        found = list(_SPAN.finditer(line)) or [m for m in _SINCE.finditer(line) if not _SUMMARY.search(line) and any(rx.search(x) for rx in (_EMPLOYER, _TITLE_NOUN) for x in [line, *(y[2] for y in lines[max(0, n - 1):n + 2] if y[:2] == (kind, page) and not _SPAN.search(y[2]))])]
        after = lines[n + 1] if n + 1 < len(lines) and lines[n + 1][:2] == (kind, page) else None
        if not found and after and _OPEN_END.search(line) and _NEXT_DATE.search(after[2]):
            line, skip = f"{line} {after[2]}", True
            found = list(_SPAN.finditer(line)) or [m for m in _TWO_CELLS.finditer(line)]
        if found:
            near = [x[2] for x in (lines[n - 1:n] + lines[n + 1 + skip:n + 2 + skip]) if x[1] == page and not _SPAN.search(x[2])]
            out.append((kind, page, line, found, " | ".join(near)))
    return out


def _is_job(kind: str | None, line: str, near: str) -> bool:
    """Under a heading for work everything but studies and internships; elsewhere only a line that names an employer or a title, itself or beside it."""
    if any(rx.search(line) for _, rx in _DEGREES):
        return False
    if _SURE_JOB.search(line) or _SURE_JOB.search(near):
        return not re.search(r"\bintern(?:ship)?s?\b", f"{line} | {near}", re.I) and not _STUDY.search(line)
    if kind in ("study", "certificates", "projects"):
        return False
    if kind == "work":
        return not re.search(r"\bintern(?:ship)?s?\b", f"{line} | {near}", re.I) and not _STUDY.search(line) and (not _STUDY.search(near) or bool(_JOB.search(line)))
    return bool(_JOB.search(line) or _JOB.search(near)) and not _NO_JOB.search(line) and not _NO_JOB.search(near)


def jobs(pages: dict[int, str]) -> list[dict[str, Any]]:
    """The dated jobs: {start, end (None: still there), page, quote, named}. ``quote`` is the line with the dates; ``named``: see _named."""
    out = []
    lines = sections(pages)
    for kind, page, line, found, near in _periods(lines):
        if not _is_job(kind, line, near):
            continue
        at = next((n for n, x in enumerate(lines) if x[:2] == (kind, page) and (line == x[2] or line.startswith(f"{x[2]} "))), None)
        for m in found:
            start = _date(m.group("a"), end=False)
            last = m.groupdict().get("b") or "present"
            now = re.fullmatch(_NOW, last, re.I)
            stop = None if now else _date(last, end=True)
            if start is None or (stop is None and not now) or (stop is not None and stop < start):
                continue  # unreadable, or shorter than its own months: never guessed
            out.append({"start": start, "end": stop, "page": page, "quote": line, "named": _named(lines, at, line)})
    return out


_WORK_LABEL = re.compile(r"\b(?:work(?:ing)?|job|employment)\s+(?:duration|period|tenure)\b|\bworking\s+(?:as|since)\b", re.I)


def _named(lines: list[tuple[str | None, int, str]], n: int | None, quote: str) -> bool:
    """The period has an employer or a title of its own, on its line or within two lines that carry no other period, and is no break, membership or time without work."""
    says = lambda x: bool(_EMPLOYER.search(x) or _TITLE_NOUN.search(re.sub(r"(?<!team )\bmember\b(?!\s+(?:of\s+)?(?:technical|staff|the\s+team))", " ", x, flags=re.I)))  # noqa: E731
    if _NOT_WORK.search(quote):
        return False  # also when it names the employer that was left
    if says(quote):
        return True
    near = [lines[m][2] for m in _beside(lines, n, quote)] if n is not None else []
    return not any(_NOT_WORK.search(x) for x in near) and (any(says(x) for x in near) or bool(_WORK_LABEL.search(quote)))


def _dated(line: str) -> bool:
    return bool(_SPAN.search(line) or _SINCE.search(line))


def _beside(lines: list[tuple[str | None, int, str]], n: int, quote: str) -> list[int]:
    """The lines, up to two on a side, that speak of the period on line ``n`` and of no other. Between two periods it is the layout of the list that says to which a line belongs:
    where lines stand above its first period, those above each period are its own and those below only where no other period follows; where none do, the other way round."""
    first = n
    while first > 0 and lines[first - 1][0] == lines[n][0]:
        first -= 1
    last = n
    while last + 1 < len(lines) and lines[last + 1][0] == lines[n][0]:
        last += 1
    cell = int(n < last and lines[n][2] != quote)  # a period that runs over two cells of a table
    head = 0  # lines above the first period of the section
    while first + head < n and not _dated(lines[first + head][2]) and not (first + head + 1 <= n and _OPEN_END.search(lines[first + head][2]) and _NEXT_DATE.search(lines[first + head + 1][2])):
        head += 1
    before = next((m for m in range(n - 1, first - 1, -1) if _dated(lines[m][2])), None)
    after = next((m for m in range(n + 1 + cell, last + 1) if _dated(lines[m][2])), None)
    up = [m for m in (n - 1, n - 2) if m >= first and (before is None or m > before)]
    down = [m for m in (n + 1 + cell, n + 2 + cell) if m <= last and (after is None or m < after)]
    if head:
        up = up if before is None else up[:min(2, head)]
        down = [] if after is not None else down
    elif before is not None:
        own = up and len(lines[up[0]][2].split()) <= 4 and not _EMPLOYER.search(lines[up[0]][2]) and not _TITLE_NOUN.search(lines[up[0]][2])  # a short line of its own above it: what stands below is the next job's
        up, down = [], [] if own and after is not None else down
    return [*up, *down]


def months_worked(found: list[dict[str, Any]], ref: date) -> int:
    """Whole months covered by the jobs up to ``ref``; months two jobs share count once. The month a job ends in is not counted, unless another job covers it."""
    covered: set[int] = set()
    upto = ref.year * 12 + ref.month - 1
    for j in found:
        a = j["start"].year * 12 + j["start"].month - 1
        b = min(upto, j["end"].year * 12 + j["end"].month - 1) if j["end"] else upto
        covered.update(range(a, b))
    return len(covered)


def degrees(pages: dict[int, str], ref: date | None = None) -> list[dict[str, Any]]:
    """The degrees under a heading for education: {degree, page, quote}. Not one the line says is unfinished, nor one whose latest year, on its line or the
    next, is the year of ``ref`` or later: it may not have been held on that day."""
    out, lines = [], sections(pages)
    for n, (kind, page, line) in enumerate(lines):
        if kind != "study" or _NOT_HELD.search(line):
            continue
        beside = lines[n + 1][2] if n + 1 < len(lines) and lines[n + 1][:2] == (kind, page) else ""
        years = re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)", line) or re.findall(r"(?<!\d)(?:19|20)\d{2}(?!\d)", beside)
        if ref and years and max(map(int, years)) >= ref.year:
            continue
        out += [{"degree": name, "page": page, "quote": _quote(lines, n)} for name, rx in _DEGREES if rx.search(line)]
    return out


_LABEL = re.compile(r"^\W*(?:\d+[.)]\s*)?(?:(?:(?:job|position|current|present|last)\s+)?(?:title|designation|role|position|post)(?:\s+held)?\s*[:\-–]\s*|(?:worked|working)\s+as\s+)?(?:an?\s+)?", re.I)
_AS = re.compile(r"^\W*(?:currently\s+)?(?:work(?:ed|ing)|employed|associated)\s+(?:with|at|in|for)\s+.+?\s+as\s+(?:an?\s+|the\s+)?(?P<t>.+)$", re.I)
_PIECE = re.compile(r"\s*([|,;:()•–—\t]|\s-\s|\bat\b|\bwith\b|\bin\b|\bfor\b|\bfrom\b|\bsince\b)\s*", re.I)
_TITLE_NOUN = re.compile(r"\b(?:manager|engineer|developer|programmer|lead|leader|head|principal|architect|analyst|administrator|admin|dba|consultant|designer|tester|scientist|specialist|expert|trainer|director|"
                         r"co-?ordinator|officer|clerk|executive|assistant|trainee|intern|apprentice|president|operator|technician|accountant|supervisor|superintendent|representative|salesperson|faculty|teacher|"
                         r"lecturer|professor|associate|in-?charge|advis[eo]r|secretary|cashier|partner|founder|owner|member|auditor|surveyor|agent|planner|writer|editor|researcher|draftsman|draughtsman|draftsperson|geologist|statistician|economist|cartographer|scrum\s+master|inspector|strategist|evaluator)s?\b", re.I)
_COMPANY = re.compile(r"\b(?:pvt|ltd|limited|inc|llp|llc|corp(?:oration)?|company|co|technologies|solutions|softwares?|soft|infotech|systems|services|labs?|bank|university|institute|college|group|industries|enterprises|"
                      r"consultanc(?:y|ies)|department|ministry|municipal|government|VGIL|VGIPL|galaxy)\b", re.I)
_ENDS_AS_TITLE = re.compile(rf"(?:{_TITLE_NOUN.pattern})(?:\s+(?:[IVX]+|\d))?$", re.I)  # 'Software Developer', but not 'Example Consultants Pvt Ltd'
_NOT_THE_JOB = re.compile(r"\b(?:trainee|intern(?:ship)?|apprentice(?:ship)?|course|certification|training|certificate|workshop|seminar)\b", re.I)
_PLACE_OR_FIELD = re.compile(r"^(?:[\w&/.]+\s+){0,3}?(?:it|infrastructure|software|erp|sap|projects?|delivery|operations|banking|gis|testing|development|applications?|web|mobile|cloud|security|network\w*|data|"
                             r"nagpur|mumbai|pune|delhi|india|bangalore|bengaluru|hyderabad|chennai)$", re.I)


def _title(line: str, *, dated: bool) -> str | None:
    """The job title a line gives, '' when it gives none, None when it names one in a way that is not sure to be the person's own ('Project Manager: Ravi Shah')."""
    if m := _AS.match(_SINCE.sub(" ", _SPAN.sub(" ", line))):
        line = m.group("t")
    bare = _LABEL.sub("", _SINCE.sub(" ", _SPAN.sub(" ", line)), count=1).strip(" .-–|,()\t")
    cut = _PIECE.split(bare)
    pieces, marks = [x.strip(" .") for x in cut[::2]], cut[1::2]
    first = next((n for n, x in enumerate(pieces) if _TITLE_NOUN.search(x) and (_ENDS_AS_TITLE.search(x) or not _COMPANY.search(x)) and not re.search(r"\bhead\s+office\b", x, re.I)), None)
    if first is None:
        return ""
    if _NOT_THE_JOB.search(line) or len(pieces[first].split()) > 6:
        return None
    after = [x for x in pieces[first + 1:] if x and not re.fullmatch(r"[\W\d]*", x)]
    if after and marks[first].strip() == ":":
        return None  # 'Project Manager: Ravi Shah' is somebody else
    if not dated and (first or not all(_COMPANY.search(x) or _PLACE_OR_FIELD.search(x) for x in after)):
        return None  # beside the dates only a line that is the title, with an employer, a place or a field behind it
    return pieces[first]


_CHANGED = re.compile(r"\b(?:promot(?:ed|ion)|re-?designat\w+|elevated|joined\s+as|start(?:ed|ing)\s+as|began\s+as|initially|upgraded\s+(?:to|as)|became|appointed\s+as|transferred\s+as|earlier\s+as|previously|formerly|designation\s+changed)\b", re.I)  # another title within one job
_UNTIL = re.compile(r"\b(?:until|till|upto|up\s+to|then|later|thereafter|from|w\.?e\.?f)\b|\b(?:19|20)\d{2}\b", re.I)


_POST = re.compile(r"\b(?:designations?|posts?|positions?|rank|grade|cadre|titles?)\b", re.I)
_LONG = re.compile(rf"\b(?:19|20)\d{{2}}\b|\b(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty|first|last|initial|few|many|some|several)\s+(?:\w+\s+)?(?:years?|yrs?|months?)\b", re.I)
_ABOUT_OTHERS = re.compile(rf"\b(?:to|with|for|of|by|under|between|among)\s+(?:[\w&/-]+\s+){{0,3}}?{_TITLE_NOUN.pattern}", re.I)
_BEFORE = re.compile(r"\b(?:before|prior\s+to|earlier|history|present|current)\b", re.I)


def _another_title(line: str, title: str) -> bool:
    """A line beside a job that gives the person another title for a part of it, or a length or a date to the title. Somebody else's title in a duty ('reports to the director') is none."""
    if _CHANGED.search(line):
        return True
    rest = re.sub(rf"(?<!\w){re.escape(title)}(?!\w)", " ", line, flags=re.I) if title else line
    noun = _TITLE_NOUN.search(rest)
    if (noun or rest != line or _POST.search(line)) and (_LONG.search(line) or _POST.search(line) and _BEFORE.search(line)):
        return True
    if not noun or noun.group(0).lower().endswith("s") or _COMPANY.search(rest):
        return bool(noun and re.search(r"\bas\s+(?:an?\s+|the\s+)?(?:[\w&/-]+\s+){0,3}?" + _TITLE_NOUN.pattern, rest, re.I))
    return bool(re.search(r"\bas\b", rest, re.I) or _POST.search(line) or not _ABOUT_OTHERS.search(rest) and len(rest.split()) <= 6)


def _one_title(lines: list[tuple[str | None, int, str]], n: int | None, job: dict[str, Any], others: set[int]) -> bool:
    """One title for one period: neither the line of the job nor those around it, up to the next job, name a second title, a second period or a change."""
    quote, title = job["quote"], job["title"]
    bare = _SINCE.sub(" ", _SPAN.sub(" ", quote))
    titles = {" ".join(x.lower().split()) for x in _PIECE.split(bare)[::2] if _ENDS_AS_TITLE.search(x.strip(" ."))}
    if len(titles) > 1 or len(_SPAN.findall(quote)) + len(_SINCE.findall(quote)) > 1 or _CHANGED.search(quote) or _UNTIL.search(bare):
        return False
    for m in _block(lines, n) if n is not None else ():
        if m == n or m in others or lines[m][2] in (job["title_quote"], quote) or _heading(lines[m][2]) or _dated(lines[m][2]) and not _POST.search(lines[m][2]):
            continue
        if m < n and any(_dated(lines[x][2]) for x in range(max(0, m - 2), m)):  # could be the end of the job above; the last check sees it
            continue
        if _another_title(lines[m][2], title):
            return False
    return True


def _block(lines: list[tuple[str | None, int, str]], n: int, most: int = 40) -> range:
    """The lines around the dates of a job: from two above them to the next period."""
    first = n
    while first > 0 and n - first < 2 and lines[first - 1][0] == lines[n][0] and not _dated(lines[first - 1][2]):
        first -= 1
    last = n
    while last + 1 < len(lines) and last + 1 - first < most and lines[last + 1][0] == lines[n][0] and not (_dated(lines[last + 1][2]) and not re.search(rf"{_POST.pattern}", lines[last + 1][2], re.I)):
        last += 1
    return range(first, last + 1)


def _months(job: dict[str, Any]) -> tuple[int, int]:
    end = job["end"]
    return job["start"].year * 12 + job["start"].month, end.year * 12 + end.month if end else 10 ** 6


def _history(job: dict[str, Any], other: dict[str, Any]) -> bool:
    """The other period lies inside this one, under another title and with no employer of its own: posts held one after the other. The long period then has no one title."""
    (a, b), (c, d) = _months(job), _months(other)
    if min(b, d) - max(a, c) < 2 or d - c > b - a or not (other["title"] or _TITLE_NOUN.search(other["quote"])) or other["title"].lower() == job["title"].lower():
        return False
    named = lambda x: {w for w in re.findall(r"[a-z]{3,}", _SPAN.sub(" ", x["quote"]).lower()) if not _TITLE_NOUN.fullmatch(w) and not _EMPLOYER.fullmatch(w)} - set(re.findall(r"[a-z]+", x["title"].lower()))  # noqa: E731
    return not _EMPLOYER.search(other["quote"]) or bool(named(job) & named(other))


def around(pages: dict[int, str], page: int, quote: str, most: int = 12) -> list[str]:
    """The lines around the dates of a job, for a reader: from two above them to the next job; a period inside the job's own is shown, as it can be a history of posts."""
    lines, found = [(None, *x) for x in _lines(pages)], jobs(pages)
    n = next((k for k, x in enumerate(lines) if x[1] == page and (x[2] == quote or quote.startswith(f"{x[2]} "))), None)
    job = next((j for j in found if j["page"] == page and j["quote"] == quote), None)
    if n is None or job is None:
        return []
    inside = {j["quote"] for j in found if j is not job and _months(j)[0] >= _months(job)[0] and _months(j)[1] <= _months(job)[1]}
    first = n
    while first > 0 and n - first < 2 and not _dated(lines[first - 1][2]):
        first -= 1
    last = n
    while last + 1 < len(lines) and last + 1 - first < most and (not _SPAN.search(lines[last + 1][2]) or lines[last + 1][2] in inside or lines[last + 1][2] in quote):
        last += 1
    return [x[2] for x in lines[first:last + 1]]


def _between(line: int, dated: list[int | None]) -> bool:
    """The line stands within reach of the dates of a job above it and of one below it."""
    return any(d is not None and 0 < line - d <= 2 for d in dated) and any(d is not None and 0 < d - line <= 2 for d in dated)


def titled_jobs(pages: dict[int, str]) -> list[dict[str, Any]]:
    """jobs(), each with the ONE title the CV gives it: {.., title, title_page, title_quote}; title '' when none is sure. The title stands on the line with the dates; when that
    line gives none, on one of the two lines above or below, on the side where this CV puts them. ``sure``: the title can belong to no other job; only then do its years count."""
    lines, found = sections(pages), jobs(pages)
    at = [next((n for n, (_, page, line) in enumerate(lines) if page == j["page"] and (line == j["quote"] or j["quote"].startswith(f"{line} "))), None) for j in found]

    def beside(n: int | None, step: int) -> tuple[str, int] | None:
        for k in (1, 2) if n is not None else ():
            m = n + k * step
            if not 0 <= m < len(lines) or lines[m][:2] != lines[n][:2] or _SPAN.search(lines[m][2]) or _SINCE.search(lines[m][2]):
                return None
            said = _title(lines[m][2], dated=False)
            if said != "":
                return (said, m) if said else None  # the nearest line that speaks of a title decides, also when it is not sure
        return None

    own = [_title(j["quote"], dated=True) for j in found]
    open_ = [k for k, said in enumerate(own) if said == ""]
    above, below = ({k: x for k in open_ if (x := beside(at[k], step))} for step in (-1, 1))
    side = below if len(below) > len(above) else above
    tie = bool(above) and len(above) == len(below)  # titles could belong to the job above or to the one below them
    lines_used = [side[k][1] for k in side]
    out = []
    for k, j in enumerate(found):
        title, where = (own[k], None) if own[k] != "" else side.get(k) or ("", None)
        page, quote = (lines[where][1], _quote(lines, where)) if where is not None else (j["page"], j["quote"])
        out.append({**j, "title": title or "", "title_page": page, "title_quote": quote, "sure": where is None or not (tie and _between(where, at)) and lines_used.count(where) == 1})
    for k, j in enumerate(out):
        others = {m for x, (_, m) in side.items() if x != k}  # lines that give another job its title
        j["sure"] = j["sure"] and _one_title(lines, at[k], j, others) and not any(_history(j, x) for x in out if x is not j)
    return out


def says_role(pages: dict[int, str], fits: Any) -> dict[str, Any] | None:
    """A dated job whose title is the role, by the line that gives the title. The head of a CV, a wish, a duty, a project or another person's name beside a job name a role
    without the person having held it. ``fits(title)`` decides."""
    return next(({"page": j["title_page"], "quote": j["title_quote"]} for j in titled_jobs(pages) if j["title"] and fits(j["title"])), None)


_DUTY = re.compile(r"\b(?:seek\w*|looking|aspir\w*|prepar\w*|train(?:ing|ed)|meetings?|reports?|reporting|under|support\w*|assist\w*)\b", re.I)


def _title_line(line: str) -> str:
    """The first piece of a line that may name a role, for a person to look at; '' for a sentence or a duty."""
    if len(line.split()) > 10 or _DUTY.search(line):
        return ""
    return next((x for x in _PIECE.split(_LABEL.sub("", line, count=1))[::2] if x.strip()), "").strip()


def names_role(pages: dict[int, str], fits: Any) -> dict[str, Any] | None:
    """A line that names the role without a dated job: the head of the CV, the position it was made for, a project. Shown to a person, proves nothing."""
    lines = sections(pages)
    for page, line in [x[1:] for x in lines if x[0] in ("work", "projects")] + [x[1:] for x in lines if x[0] is None][:8]:
        if (title := _title_line(line)) and fits(title):
            return {"page": page, "quote": line}
    return None


_WRITTEN = re.compile(r"^\W*(?:date|dated|updated(?:\s+on)?|last\s+updated(?:\s+on)?)\b\s*[:\-–.]?\s*(?P<d>.{4,24})$", re.I)


def written_on(pages: dict[int, str]) -> date | None:
    """The day a CV was written, where a line of its own says so ('Date: 05/05/2016')."""
    from . import patterns as P
    found = [d for _, line in _lines(pages) if (m := _WRITTEN.match(line)) and (d := P.parse_tender_date(m.group("d")))]
    return max(found, default=None)


_PROPOSED = re.compile(r"^\W*(?:\d+\W+)?(?:proposed\s+position|position\s+title|job\s+title\s+of\s+(?:the\s+)?candidate)\b\s*[:\-–]?\s*(?P<what>.*)$", re.I)


def proposed_position(pages: dict[int, str]) -> dict[str, Any] | None:
    """The position a CV made for a bid puts the person forward for: {position, page, quote}; None in an ordinary CV."""
    lines = _lines(pages)
    for n, (page, line) in enumerate(lines):
        if m := _PROPOSED.match(line):
            beside = lines[n + 1][1] if n + 1 < len(lines) and lines[n + 1][0] == page else ""
            what = (m.group("what") or beside).strip(" .:•")
            if what and len(what.split()) <= 6 and not re.search(r"\d{4}|\bname\b|\bposition\b|\bpresent\b", what, re.I):
                return {"position": what, "page": page, "quote": line if m.group("what") else f"{line} {beside}"}
    return None
