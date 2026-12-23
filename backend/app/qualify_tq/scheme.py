"""The marking scheme of a technical-scoring row: how marks are earned, read from the row's own printed words, and the
arithmetic. Pure functions (no PMS, no LLM).

The printed text decides; the extracted slabs are used when the text gives no complete scheme, and only if their marks
are printed in the row. A scheme no rule can read is 'person': the evidence is still checked, a person gives the marks.

Kinds:
  bands           marks per range of a number (projects, clients, states, years, employees, rupees, ...)
  base_increment  'minimum 3 projects: 5 marks, 1 more for every additional project'
  per_unit        N marks for each unit (or for every k units), up to a cap
  compound        bands whose labels are count-and-value options ('1 project of 10 Cr or 2 of 5 Cr')
  named           marks per separately named thing (alternatives of one thing: the best one counts, never the sum)
  all_or_nothing  the row's maximum when the stated condition (with its number, if any) is met
  proportional    maximum x shown / target, capped
  person          no printed rule that gives a number
"""
from __future__ import annotations

import re
from typing import Any

_WORDS = {"nil": 0, "zero": 0, "no": 0, "one": 1, "single": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
          "seven": 7, "eight": 8, "nine": 9, "ten": 10, "twelve": 12, "fifteen": 15, "twenty": 20}
_NW = "one|two|three|four|five|six|seven|eight|nine|ten|twelve|fifteen|twenty"
_N = rf"(?:\d+(?:,\d{{2,3}})*(?:\.\d+)?|\b(?:{_NW})\b)(?:\s*\(\s*\d+\s*\))?"
_MK = r"(?:marks?|points?|pts?\.?)"
_CRORE, _LAKH = r"cr(?:ores?|s)?\b\.?", r"(?:lakhs?|lacs?)\b\.?"


def number(raw: str | None) -> float | None:
    """'5', '1,000', 'two', 'two (02)' -> a number."""
    s = re.sub(r"\(.*?\)", "", str(raw or "")).strip().lower().replace(",", "")
    if s in _WORDS:
        return float(_WORDS[s])
    try:
        return float(s)
    except ValueError:
        return None


def normalise(text: str) -> str:
    """One spelling for operators, dashes and spaces; line breaks are kept (they separate slabs)."""
    t = (text or "").replace("≥", ">=").replace("≤", "<=").replace("=>", ">=").replace("=<", "<=")
    t = re.sub(r"([<>])\s+=", r"\1=", t)
    t = re.sub(r"[–—‒−]", "-", t).replace("₹", "Rs. ").replace("\r", "\n")
    t = re.sub(r"\babv\b\.?", "above", t, flags=re.I)
    t = re.sub(r"(\d)to(\d)", r"\1 to \2", t)
    t = re.sub(r"[ \t]+", " ", t)
    return re.sub(r" ?\n ?", "\n", t).strip()


# ---------------------------------------------------------------- what is counted

# things counted inside one project, or other papers: no check of PMS evidence gives these numbers
_SCALE = (r"users?|branch(?:es)?|records?|modules?|transactions?|beds?|seats?|accounts?|locations?|sites?|terminals?|"
          r"villages?|devices?|features?|languages?|audits?|audit\s+reports?|drills?|patents?|awards?|trainings?")
MEASURES = [  # (measure, noun)
    ("percent", r"%|per\s*cent|percent|deviation"),
    ("years", r"years?|yrs?\b"),
    ("states", r"states?|union\s+territor\w+|\bUTs?\b"),
    ("employees", r"employees?|staff|manpower|personnel|professionals?|engineers?|resources?\b|persons?|people|consultants?"),
    ("certificates", r"certificat(?:es?|ions?)|accreditations?|empanelments?"),
    ("centres", r"(?:support|service|development)?\s*(?:cent(?:re|er)s?|offices?)"),
    ("clients", r"banks?|\bUCBs?\b|\bDCCBs?\b|societ(?:y|ies)|unions?|clients?|customers?|institutions?|institutes?|"
                r"universit(?:y|ies)|municipalit(?:y|ies)|corporations?|departments?|organi[sz]ations?|hospitals?"),
    ("projects", r"projects?|assignments?|orders?|contracts?|works?\b|implementations?|installations?|deployments?|"
                 r"engagements?|credentials?|portals?|websites?|apps?\b|applications?|systems?|solutions?|integrations?|"
                 r"migrations?|references?|jobs?"),
]
UNCOUNTED = {"percent", "scale"}


def measure_of(text: str) -> str | None:
    """What a number in a label counts, from the noun that follows it (the first noun after the last number)."""
    t = normalise(text)
    after = re.split(r"\d[\d,.]*\+?|\b(?:" + _NW + r")\b", t, flags=re.I)[-1]
    money = re.search(rf"(?<![A-Za-z])(?:{_CRORE}|{_LAKH}|(?:Rs|INR)\b)", t, re.I)
    if money and not re.search(rf"(?:{_CRORE}|{_LAKH})\s*(?:\w+\s+)?(?:{_SCALE})\b", t, re.I):
        return "rupees"
    for chunk in (after, t):
        best = None
        for name, rx in [("scale", _SCALE)] + MEASURES:
            m = re.search(rf"(?<![A-Za-z])(?:{rx})(?![A-Za-z])", chunk, re.I)
            if m and (best is None or m.start() < best[0]):
                best = (m.start(), name)
        if best:
            return best[1]
    return None


# ---------------------------------------------------------------- bounds of one label


def _amounts(label: str, unit_hint: str | None) -> list[tuple[int, int, float]]:
    """(start, end, value) of the numbers of a label; crore / lakh are applied, a number without a unit takes the
    unit that follows it in the label ('10 to 25 Crore'), else the hint."""
    unit_rx = re.compile(rf"\s*({_CRORE}|{_LAKH})", re.I)
    raw = []
    for m in re.finditer(rf"(?<![\w.])(?:\d+(?:,\d{{2,3}})*(?:\.\d+)?)(?=\D|$)|\b(?:{_NW})\b(?:\s*\(\s*\d+\s*\))?", label, re.I):
        v = number(m.group(0))
        u = unit_rx.match(label, m.end())
        raw.append([m.start(), u.end() if u else m.end(), v, u.group(1).lower() if u else None])
    out, nxt = [], unit_hint
    for r in reversed(raw):
        nxt = r[3] or nxt
        mult = 1.0 if not nxt else 1e7 if nxt.startswith("cr") else 1e5 if nxt.startswith("la") else 1.0
        out.append((r[0], r[1], r[2] * mult))
    return out[::-1]


# numbers that are never the number a label counts: a look-back or averaging period, a standard's or level's number
_NOT_COUNTED = re.compile(rf"\(?\b(?:(?:avg|average)\.?\s+(?:of|for|over)\s+(?:the\s+)?(?:last\s+)?|last\s+|past\s+|previous\s+|"
                          rf"preceding\s+|within\s+)(?:the\s+)?(?:last\s+)?(?:{_N})\s*(?:completed\s+)?(?:financial\s+)?"
                          r"(?:years?|yrs?|months?|FYs?)\b\)?|\bnot\s+older\s+than\s+\d+\s+\w+|\b(?:ISO|IEC|CMMI?|Tier|Level|"
                          r"L|ML)\s*[-:/]?\s*(?:IEC\s*)?(?:(?:level|lev|ML|L)\.?\s*)?(?:\d+|[IV]+\b)(?:[-:]\d+)*", re.I)


_LO_EXC = r"(?:more\s+than|greater\s+than|above|over|exceeding|beyond|>)\s*(?:Rs\.?|INR)?\s*$"
_LO_INC = r"(?:>=|at\s*least|minimum(?:\s+of)?|min\.?|not\s+less\s+than|from)\s*(?:Rs\.?|INR)?\s*$"
_HI_INC = r"(?:<=|up\s*to|upto|not\s+(?:more|exceeding)(?:\s+than)?|maximum(?:\s+of)?|within)\s*(?:Rs\.?|INR)?\s*$"
_HI_EXC = r"(?:less\s+than|below|under|fewer\s+than|<)\s*(?:Rs\.?|INR)?\s*$"
_OPEN = r"^\s*(?:\+|(?:[A-Za-z./]+\s+){0,5}?(?:or|and|&)\s+(?:more|above|over|higher|up\b))"
_RANGE = r"^\s*(?:[A-Za-z./%]+\s+){0,3}?(?:-|to|and)\s*(?:Rs\.?|INR)?\s*$"


def bounds(label: str, unit_hint: str | None = None) -> dict[str, Any] | None:
    """{lo, lo_inc, hi, hi_inc} of a slab label; None when it holds no number."""
    lab = normalise(label)
    lab = re.sub(r"\b(?:all)\s+(?=(?:" + _NW + r"|\d)\b)", "at least ", lab, flags=re.I)
    lab = _NOT_COUNTED.sub(" ", re.sub(r"\(\s*\d+\s*\)", "", lab))
    nums = _amounts(lab, unit_hint)
    b = {"lo": None, "lo_inc": True, "hi": None, "hi_inc": True}
    if not nums:
        return None
    used = set()
    mid = re.search(r"(\d[\d.,]*)\s*(<=|<)\s*[A-Za-z][A-Za-z. ]*?(<=|<)\s*(\d[\d.,]*)", lab)  # '20 <= X <= 35'
    if mid and len(nums) >= 2:
        return {"lo": nums[0][2], "lo_inc": mid.group(2) == "<=", "hi": nums[1][2], "hi_inc": mid.group(3) == "<="}
    for i, (s, e, v) in enumerate(nums):
        before, after = lab[:s], lab[e:]
        if re.search(_LO_INC, before, re.I):
            b.update(lo=v, lo_inc=True)
        elif re.search(_LO_EXC, before, re.I):
            b.update(lo=v, lo_inc=False)
        elif re.search(_HI_INC, before, re.I):
            b.update(hi=v, hi_inc=True)
        elif re.search(_HI_EXC, before, re.I):
            b.update(hi=v, hi_inc=False)
        elif re.search(_OPEN, after, re.I):
            b.update(lo=v, lo_inc=True)
        else:
            continue
        used.add(i)
    rest = [i for i in range(len(nums)) if i not in used]
    for i in rest:
        if i + 1 < len(nums):
            gap = lab[nums[i][1]:nums[i + 1][0]]
            if i + 1 in rest and re.search(_RANGE, gap, re.I):  # '10 to 25 Crore', '5 - 10', 'between 2 and 4'
                return {"lo": nums[i][2], "lo_inc": True, "hi": nums[i + 1][2], "hi_inc": True}
            if i + 1 in used and b["lo"] is None and re.search(r"(?:-|to)\s*(?:below|less\s+than|under|up\s*to|upto|<=?)"
                                                               r"\s*(?:Rs\.?|INR)?\s*$", gap, re.I):
                b.update(lo=nums[i][2], lo_inc=True)  # 'Rs. 1 Cr to below Rs. 3 Cr'
                return b
    if used:
        # '> 10 - 20': a lower bound followed by the end of the range
        if b["lo"] is not None and b["hi"] is None:
            i = max(used)
            if i + 1 < len(nums) and re.search(_RANGE, lab[nums[i][1]:nums[i + 1][0]], re.I):
                b.update(hi=nums[i + 1][2], hi_inc=True)
        return b
    v = nums[-1][2] if len(nums) == 1 else nums[0][2]
    return {"lo": v, "lo_inc": True, "hi": v, "hi_inc": True, "exact": True}


def inside(v: float, b: dict[str, Any]) -> bool:
    if b.get("lo") is not None and (v < b["lo"] or (v == b["lo"] and not b.get("lo_inc", True))):
        return False
    return not (b.get("hi") is not None and (v > b["hi"] or (v == b["hi"] and not b.get("hi_inc", True))))


# ---------------------------------------------------------------- the row's printed (label, marks) pairs

_CAP = re.compile(r"\b(?:max(?:imum)?|overall|total|subject\s+to|up\s*to\s+a)\b[\s.:]*(?:of\s+)?(?:marks?|points?)?[\s.:]*"
                  r"(?:of\s+)?(?:" + _N + r")\s*(?:" + _MK + r")?|\bmax(?:imum)?\.?\s*(?:marks?|points?)\s*[:=-]?\s*\d+", re.I)
_END = r"(?=\s*(?:[;,.\n/)\]]|$|\(?(?:[a-z]|[ivx]{1,4}|\d{1,2})\)|\band\b))"
_PAIR = re.compile(
    rf"(?:(?:[:=]|-|\(|\[|\bcarr(?:y|ies)|\b(?:will|shall)\s+(?:get|earn|be\s+(?:given|awarded))|\bi\.e\.?)\s*"
    rf"(?P<a>{_N}|nil|zero)\s*{_MK}(?:\s*[)\]])?"
    rf"|(?:[:=]|\[|\bor\s+less\s*-|\belse|\botherwise)\s*(?P<b>\d+(?:\.\d+)?|nil|zero)(?:\s*\])?{_END})", re.I)
_LABEL_START = re.compile(r"\n|;|(?:basis\s+of\s+)?\b(?:marking|marks|slabs?|scoring|points)\b[^:;\n]{0,40}:|"
                          r"(?<![A-Z][a-z])(?<!Rs)(?<!Cr)(?<!No)(?<!Nos)(?<!avg)(?<!viz)\.\s+(?=[\d(<>A-Z])|"
                          r"(?<=[\s(;])\(?(?:[a-hj-z]|[ivx]{1,4})\)\s*", re.I)


def _clean_label(s: str) -> str:
    s = re.sub(r"^[\s;,.:)\]/&|-]+", "", s)
    s = re.sub(r"^(?:and|or|else)\b[\s,:]*", "", s, flags=re.I)
    s = re.sub(r"^\(?(?:[a-h]|[ivx]{1,4})\)\s*", "", s, flags=re.I)
    return re.sub(r"[\s:=(\[-]+$", "", " ".join(s.split()))


def pairs(text: str) -> list[tuple[str, float]]:
    """The printed (label, marks) pairs of a row, in order: label first ('A: 5 marks; B - 8 marks'), else marks first
    ('3 marks: A')."""
    t = normalise(text)
    if re.search(r"(?:^|[\s:;])1\.\s", t) and re.search(r"[\s;]2\.\s", t):  # '1. A - 5 marks; 2. B - 3 marks': list numbers
        t = re.sub(r"(^|[\s:;])\d{1,2}\.\s+(?=\S)", r"\1", t)
    t = re.sub(rf"(\bbelow|\bunder|\bfollows|:)\s*:?\s*\(\s*{_N}\s*{_MK}\s*\)", r"\1:", t, flags=re.I)  # the row's own maximum
    t = _CAP.sub(" ", t)
    out, last = [], 0
    for m in _PAIR.finditer(t):
        raw = m.group("a") or m.group("b")
        seg = t[last:m.start()]
        cut = [x.end() for x in _LABEL_START.finditer(seg) if _clean_label(seg[x.end():])]
        label = _clean_label(seg[cut[-1]:] if cut else seg)
        last = m.end()
        v = number(raw)
        if not label or v is None:
            continue
        out.append((label, v))
    if out and any(m.group("a") for m in _PAIR.finditer(t)) or len(out) >= 2:
        return out
    first = []  # marks first
    rx = re.compile(rf"(?:^|[\n;.])\s*(?:\(?[a-z]\)\s*)?({_N})\s*{_MK}\s*(?::|-|\bfor\b|\bif\b)\s*(.+?)(?=\n|;|"
                    r"(?<!Rs)(?<!No)(?<!Cr)(?<!Nos)\.\s|\.?$)", re.I)
    for m in rx.finditer(t):
        v = number(m.group(1))
        if v is not None and _clean_label(m.group(2)):
            first.append((_clean_label(m.group(2)), v))
    return first or out


# ---------------------------------------------------------------- the scheme

_RELATIVE = re.compile(r"highest\b[^.;]{0,60}\b(?:given|awarded|get|marks|score)|proportion\w*\s+to\s+the\s+highest|"
                       r"relative\s+(?:to|scor|mark|basis)|compared?\s+(?:to|with)\s+other\s+bidders|percentile|"
                       r"rank(?:ed|ing)?\s+(?:among|of\s+(?:the\s+)?bidders)", re.I)
_DISCRETION = re.compile(r"\bdiscretion\b|(?:evaluated|assessed|scored|judged)\s+(?:by|based|on|as\s+per)|\bmarks?\s+(?:will|"
                         r"shall)?\s*(?:be\s+)?(?:given|awarded)?\s*(?:based|on\s+the\s+basis)\s+(?:of|on)\b|"
                         r"\bbased\s+on\s+(?:the\s+)?(?:quality|clarity|extent|merit|performance|relevance|strength|"
                         r"compliance|usability|actual)|\bas\s+per\b[^.;]{0,60}\b(?:certificates?|availability)|"
                         r"scored\s+as\s+per|\b(?:awarded|given|assessed|evaluated|scored|decided)\s+by\s+(?:the\s+|an?\s+)?"
                         r"(?:\w+\s+){0,2}(?:committee|panel|experts?|authority)", re.I)
_GRADES = re.compile(r"\b(?:excellent|very\s+good|good|average|satisfactory|poor)\b", re.I)
_PRORATA = re.compile(r"\bpro[\s-]?rata\b|\bproportion(?:ate|ately|al|ally)\b", re.I)
_PARTIAL = re.compile(r"\bpartial(?:ly)?\b(?:\s+marks?)?", re.I)
_FULL = re.compile(rf"\bfull\s+{_MK}\s*(?:will\s+be\s+(?:given|awarded)\s+)?(?:if|for|when|where|to|on)\b\s*(.+?)(?=;|\n|\.\s|"
                   rf"\.?$|,?\s*\b(?:otherwise|else|no\s+marks)\b)", re.I)
_FULL_AFTER = re.compile(rf"(?:^|[\n;.]\s*)([^\n;]+?)\s+(?:shall|will)\s+(?:get|be\s+(?:given|awarded))\s+(?:the\s+)?full\s+{_MK}",
                         re.I)
_YES = re.compile(r"^(?:.*\W)?(?:yes|complian(?:t|ce)|complied|available|if\s+complied|submitted)$", re.I)
_NO = re.compile(r"^(?:no|non[\s-]?complian\w+|not\s+\w+|nil|none|otherwise|else)\b", re.I)
_PER = re.compile(
    rf"(?P<m>{_N})\s*{_MK}\s*(?:/|per|each\s+for|for\s+(?:each|every)|for\s+(?:an|a)\s+(?=\w+\s+project)|each\b(?!\s+for))\s*"
    rf"(?:completed\s+|valid\s+|additional\s+|such\s+|qualifying\s+)*(?P<k>\d+\s+)?(?P<u>[A-Za-z][A-Za-z/ -]*)?", re.I)
_PER_AFTER = re.compile(rf"\b(?:each|every|per)\s+(?P<u>[A-Za-z][A-Za-z /-]{{2,50}}?)\s*(?:carr(?:y|ies)|(?:will|shall)\s+"
                        rf"(?:carry|get|earn|be\s+(?:given|awarded))|gets?|earns?|=|:|-)\s*(?P<m>{_N})\s*{_MK}", re.I)
_BASE_INC = re.compile(
    rf"(?P<label>[^\n;]*?)\s*(?::|=|-|\bcarr(?:y|ies))\s*(?P<base>{_N})\s*{_MK}\s*[,.;]?\s*(?:and\s+|plus\s+|thereafter\s*,?\s*)*"
    rf"(?P<inc>{_N})\s*(?:additional\s+|extra\s+|more\s+)?{_MK}?\s*(?:additional\s+|extra\s+)?(?:for\s+(?:each|every)|per|each)\s+"
    rf"(?:additional|extra|further|subsequent|more)\s+(?P<k>\d+\s+)?(?P<u>[A-Za-z]+)", re.I)
_CAP_UNITS = re.compile(rf"\bmax(?:imum)?\.?\s*(?:of\s+)?(?P<n>{_N})\s+(?:projects?|states?|certificates?|assignments?|orders?|"
                        r"works?|clients?|banks?|units?)", re.I)
_OPTION = re.compile(rf"(?P<n>{_N})\s*(?:(?:similar|completed|such|single)\s+)*(?:projects?|orders?|works?|assignments?|contracts?)?\s*"
                     rf"(?:(?:with\s+)?(?:a\s+)?value\s+)?(?:of|>=|>|with|costing|having)?\s*(?:(?:a\s+)?(?:value\s+)?(?:of\s+)?"
                     rf"(?:minimum(?:\s+of)?|at\s+least|not\s+less\s+than|>=)\s*)?(?:Rs\.?|INR)?\s*"
                     rf"(?<![\d.])(?P<v>\d+(?:\.\d+)?)\s*(?P<u>{_CRORE}|{_LAKH})", re.I)


def _options(label: str) -> list[dict[str, float]]:
    """'1 project of 10 Cr or 2 of 5 Cr' -> [{n: 1, value: 1e8}, {n: 2, value: 5e7}]"""
    out = []
    for seg in re.split(r"\bor\b", normalise(label), flags=re.I):
        m = _OPTION.search(seg)
        if m and number(m.group("n")) and not re.match(r"\s*(?:-|to)\s*\d", seg[m.end("n"):]):
            out.append({"n": int(number(m.group("n"))),
                        "value": float(m.group("v")) * (1e7 if m.group("u").lower().startswith("cr") else 1e5)})
    return out


def _unit_hint(*texts: str) -> str | None:
    for t in texts:
        m = re.search(rf"(?<![A-Za-z])({_CRORE}|{_LAKH})", normalise(t), re.I)
        if m:
            return m.group(1).lower()
    return None


def _target(label: str, hint: str | None) -> tuple[float | None, dict | None]:
    """The number a condition asks for ('at least 2 projects', '>= 3 certifications'), not years of a look-back."""
    s = _NOT_COUNTED.sub(" ", normalise(label))
    if not re.search(rf"(?:at\s*least|minimum|min\.?|not\s+less\s+than|>=?|more\s+than)\s*(?:of\s+)?(?:Rs\.?\s*|INR\s*)?{_N}|{_N}\s*(?:\+|"
                     rf"(?:[A-Za-z./]+\s+){{0,5}}?(?:or|and|&)\s+(?:more|above))", s, re.I):
        return None, None
    b = bounds(s, hint)
    return (b["lo"], b) if b and b.get("lo") is not None else (None, None)


def _top_open(bands: list[dict[str, Any]], out: dict[str, Any]) -> None:
    """More of a thing never earns less: a value above the highest printed range earns the highest band."""
    top = max(bands, key=lambda b: (b["hi"] if b["hi"] is not None else float("inf"), b["marks"]))
    if top["hi"] is not None and top["marks"] == max(b["marks"] for b in bands) and top["marks"] > 0:
        out["flags"].append(f"the tender prints nothing above '{top['label']}'; more than that is read as the same marks")
        top["hi"] = None


def _bands(rows: list[tuple[str, float]], hint: str | None) -> list[dict[str, Any]] | None:
    out = []
    for label, marks in rows:
        b = bounds(label, hint)
        if b is None:
            if marks == 0 and _NO.match(label):
                continue
            return None
        out.append({"label": label, "marks": marks, **b})
    return sorted(out, key=lambda b: (b["lo"] if b["lo"] is not None else -1.0, b["marks"])) or None


def _overlaps(bands: list[dict], out: dict[str, Any], whole: bool) -> None:
    for a, b in zip(bands, bands[1:]):
        if a["hi"] is None or b["lo"] is None:
            continue
        if b["lo"] < a["hi"]:
            out["flags"].append(f"'{a['label']}' and '{b['label']}' overlap; the lower marks are used there")
        elif b["lo"] == a["hi"] and a["hi_inc"] and b["lo_inc"]:
            out["flags"].append(f"'{a['label']}' and '{b['label']}' both include the same value; the lower marks are used "
                                "at that value")
        elif b["lo"] > a["hi"] and not (whole and b["lo"] - a["hi"] <= 1):
            out["flags"].append(f"gap between '{a['label']}' and '{b['label']}': a value there scores 0")


def _rising(bands: list[dict]) -> bool:
    """'>= 300 lakh: 3; >= 600 lakh: 6': every label is a lower bound only, so the highest one reached counts."""
    return len(bands) > 1 and all(b["hi"] is None and b["lo"] is not None for b in bands)


def _printed(marks: float, text: str) -> bool:
    num = re.escape(f"{marks:g}")
    words = "|".join(w for w, v in _WORDS.items() if v == marks)
    return bool(re.search(rf"(?<![\d.])0?{num}(?![\d.])" + (rf"|\b(?:{words})\b" if words else ""), text, re.I))


def _person(out: dict[str, Any], why: str) -> dict[str, Any]:
    out.update(kind="person", readable=False, person_reason=why)
    return out


def read(item: dict[str, Any]) -> dict[str, Any]:
    """The marking scheme of a row, from its printed text (title, description / quote) and its extracted slabs."""
    title = normalise(str(item.get("title") or ""))
    body = normalise(str(item.get("description") or item.get("source_quote") or ""))
    whole = f"{body}\n{normalise(str(item.get('source_quote') or ''))}\n{normalise(str(item.get('clause_text') or ''))}"
    maxm = float(item.get("max_marks") or 0)
    slabs = [s for s in item.get("slabs") or [] if isinstance(s, dict)]
    out: dict[str, Any] = {"kind": None, "measure": None, "bands": [], "flags": [], "readable": True, "source": "text",
                           "max_marks": maxm, "person_reason": None,
                           "wording": " ".join((body or title).split())[:400]}
    hint = _unit_hint(body, title)
    text = f"{title}. {body}"
    if not maxm:
        return _person(out, "the row carries no marks of its own")
    if _RELATIVE.search(body):
        return _person(out, "marks depend on the other bidders")
    base = _BASE_INC.search(body)
    if base:
        b = bounds(_clean_label(re.split(r"\n|;|\.\s", base.group("label"))[-1]), hint)
        m0, inc = number(base.group("base")), number(base.group("inc"))
        if b and b.get("lo") is not None and m0 is not None and inc:
            meas = measure_of(base.group("label")) or measure_of(base.group("u"))
            out.update(kind="base_increment", measure=meas, base_n=b["lo"], base_marks=m0, inc=inc,
                       step=float((base.group("k") or "1").strip()))
            return out
    got = pairs(body)
    named_after = [x for x in _PER_AFTER.finditer(body)]
    per = _PER.search(body) if not named_after else None
    if per and re.match(r"\s*(?:additional|extra)", per.group("u") or "", re.I):
        per = None
    if named_after or per:
        m = named_after[0] if named_after else per
        mpu = number(m.group("m"))
        unit = (m.group("u") or "").strip()
        k = (m.groupdict().get("k") or "").strip()
        meas = measure_of(unit) if unit and not re.match(r"(?:max|subject|up\s*to)", unit, re.I) else None
        meas = meas or measure_of(re.split(rf"{_N}\s*{_MK}", body, flags=re.I)[0]) or measure_of(title)
        cap = _CAP_UNITS.search(body)
        if mpu:
            step = float(k) if k else 1.0
            cap_n = number(cap.group("n")) if cap else None
            out.update(kind="per_unit", measure=meas, per=mpu, step=step, cap=cap_n)
            for s in slabs:  # slabs that list counts must agree with the arithmetic
                if isinstance(s.get("marks"), (int, float)) and isinstance(s.get("min"), (int, float)) and \
                        s.get("min") == s.get("max") and abs(marks_for(out, float(s["min"])) - float(s["marks"])) > 1e-9:
                    return _person({**out, "flags": out["flags"] + [f"slab '{s.get('label')}' ({s['marks']:g}) disagrees "
                                                                    f"with {mpu:g} marks per {unit or 'unit'}"]},
                                   "the printed marks per unit and the extracted slabs disagree")
            return out
    if len({g for lab, _ in got for g in [x.group(0).lower() for x in _GRADES.finditer(lab)]}) >= 2 or \
            len({g for s in slabs for g in [x.group(0).lower() for x in _GRADES.finditer(str(s.get("label") or ""))]}) >= 2:
        return _person(out, "grades given by the committee")
    prorata = bool(_PRORATA.search(body))
    full = _FULL.search(body) or _FULL_AFTER.search(body)
    if full:
        cond = _clean_label(full.group(1))
        others = [(lab, v) for lab, v in got if v and not re.search(rf"full\s+{_MK}", lab, re.I) and lab not in cond]
        if others:  # 'Full marks if Leader; Challenger = 3 marks; Niche = 1 mark'
            out.update(kind="named", alternatives=True, bands=[{"label": cond, "marks": maxm}] +
                       [{"label": lab, "marks": v} for lab, v in others])
            return out
        n, _ = _target(cond, hint)
        if n is None:
            n, _ = _target(re.split(r"[;\n]", body[:full.start()])[-1], hint) if body[:full.start()].strip() else (None, None)
        return _single(out, cond, n, prorata, body, text)
    opts = [(lab, v, _options(lab)) for lab, v in got]
    if opts and any(len(o) >= 2 for _, _, o in opts):
        if all(o for _, v, o in opts if v):
            out.update(kind="compound", measure="projects", bands=[{"label": lab, "marks": v, "options": o}
                                                                   for lab, v, o in opts if o])
            return out
        return _person(out, "count-and-value options could not all be read")
    scoring = [(lab, v) for lab, v in got if v > 0 or bounds(lab, hint)]
    if scoring and all(v <= maxm + 1e-9 or _printed(v, body) for _, v in scoring):
        yes = [(lab, v) for lab, v in got if v > 0]
        if yes and len(yes) == 1:
            lab = yes[0][0]
            if abs(yes[0][1] - maxm) > 1e-9:
                out["flags"].append(f"the printed scale gives {yes[0][1]:g} of the row's {maxm:g} marks")
            cond = f"{title}. {re.split(r'[:;]', body)[0]}" if _YES.match(lab) and len(lab.split()) <= 3 else lab
            n, _ = _target(cond, hint)
            out["max_marks"] = maxm
            res = _single(out, cond, n, prorata, body, text)
            res["full"] = min(yes[0][1], maxm)
            return res
        bands = _bands(scoring, hint)
        certs = [lab for lab, _ in yes if re.search(r"\b(?:ISO|CMMI?|STQC|CERT-?In|SOC|PCI|Tier)\b", lab, re.I)]
        if certs and not all(re.match(r"\s*(?:any|all|only|at\s+least|\d+\s|" + _NW + r")\b", lab, re.I) for lab, _ in yes):
            levels = {re.search(r"\b(ISO\W*(?:IEC\W*)?\d{4,5}|CMM|STQC|CERT-?In|SOC|PCI|Tier)", lab, re.I).group(1).lower()
                      if re.search(r"\b(ISO\W*(?:IEC\W*)?\d{4,5}|CMM|STQC|CERT-?In|SOC|PCI|Tier)", lab, re.I) else lab
                      for lab, _ in yes}
            alt = len(levels) == 1 and len(yes) > 1  # levels of one certificate are alternatives, never added
            out.update(kind="named", measure="certificates", alternatives=alt,
                       bands=[{"label": lab, "marks": v} for lab, v in yes])
            return _cap_named(out, maxm)
        if bands:
            labels_measure = [measure_of(lab) for lab, _ in scoring]
            meas = next((m for m in labels_measure if m), None) or measure_of(title) or measure_of(re.split(r"[:\n]", body)[0])
            if meas in (None, "projects", "clients") and hint and any(re.search(r"\d", lab) and not measure_of(lab)
                                                                      for lab, _ in scoring) and \
                    re.search(r"turnover|net[\s-]*worth|revenue|order\s+value|contract\s+value", text, re.I):
                meas = "rupees"
            if meas != "rupees" and hint and meas not in ("scale",) and not any(
                    re.search(rf"{_CRORE}|{_LAKH}", lab, re.I) for lab, _ in scoring):
                bands = _bands(scoring, None)  # a unit elsewhere in the row ('value >= 250 lakh each') is not the bands'
            _finish_bands(out, bands, meas, maxm)
            return out
        alt = sum(v for _, v in yes) > maxm + 1e-9
        out.update(kind="named", alternatives=alt, bands=[{"label": lab, "marks": v} for lab, v in yes])
        return _cap_named(out, maxm)
    from_slabs = _from_slabs(out, slabs, whole, title, body, hint, maxm)
    if from_slabs:
        return from_slabs
    if prorata:
        n, _ = _target(body, hint)
        if n:
            return _single(out, body, n, True, body, text)
        return _person(out, "marks are proportional but the tender prints no target number")
    if _DISCRETION.search(body) or _GRADES.search(body):
        return _person(out, "no printed rule that gives a number; the committee decides")
    # a stated condition with no scale: full marks when it is met (said in the flags)
    printed = re.sub(rf"(?:{_N})\s*{_MK}(?:\s+if\s+complied)?|submission\s+of", " ", body, flags=re.I)
    printed = re.sub(r"(?:^|\s)[.;:-]+(?=\s|$)|\s+", " ", printed).strip(" .;:-")
    cond = f"{title}. {printed}" if len(printed.split()) < 4 else printed
    if not re.search(r"\b(?:should|must|shall|have|has|having|is|valid|at\s+least|not\s+less\s+than|minimum|carr(?:y|ies)|"
                     r"experience|certificate|certified|empanelled|live)\b", cond, re.I):
        return _person(out, "no marking scheme and no condition is printed")
    out["flags"].append("the tender prints no scale: read as full marks when the stated condition is met")
    n, _ = _target(cond, hint)
    return _single(out, cond, n, False, body, text)


def _cap_named(out: dict[str, Any], maxm: float) -> dict[str, Any]:
    total = sum(b["marks"] for b in out["bands"])
    if not out.get("alternatives") and total > maxm + 1e-9:
        out["flags"].append(f"the named marks add to {total:g}, above the row's maximum {maxm:g}; the total is capped")
    return out


def _finish_bands(out: dict[str, Any], bands: list[dict], meas: str | None, maxm: float) -> None:
    out.update(kind="bands", measure=meas, bands=bands, rising=_rising(bands))
    if not out["rising"]:
        _overlaps(bands, out, whole=meas != "rupees")
        _top_open(bands, out)
    top = max(b["marks"] for b in bands)
    if top > maxm + 1e-9:
        out["flags"].append(f"a band gives more than the row's maximum {maxm:g}; marks are capped")
    elif top < maxm - 1e-9:
        out["unprinted"] = round(maxm - top, 2)
        out["flags"].append(f"the printed bands stop at {top:g} of {maxm:g} marks: how the other {maxm - top:g} are earned is "
                            "not printed, a person must read it")


def _single(out: dict[str, Any], cond: str, n: float | None, prorata: bool, body: str, text: str) -> dict[str, Any]:
    """One condition: proportional when the tender says so and prints a target, else all or nothing."""
    out["condition"] = " ".join(cond.split())
    if n is not None:
        out["measure"] = measure_of(re.sub(r"\b(?:last|past|previous)\s+\w+\s+(?:financial\s+)?(?:years?|yrs?|FYs?)", " ", cond, flags=re.I)) \
            or measure_of(text)
    if prorata and n is None:  # 'with 5 projects get 10 marks, otherwise proportionate': a bare number is the target
        b = bounds(cond)
        n = b["lo"] if b and b.get("exact") else None
    if prorata and n:
        out.update(kind="proportional", target=n)
        return out
    out.update(kind="all_or_nothing", target=n)
    if prorata or _PARTIAL.search(body):
        out["partial"] = True
        out["flags"].append("partial marks are promised without a number: below the full condition a person decides")
    return out


def _from_slabs(out: dict[str, Any], slabs: list[dict], whole: str, title: str, body: str, hint: str | None,
                maxm: float) -> dict[str, Any] | None:
    """The extracted slabs, when the printed text could not be read: only marks printed in the row are believed."""
    good = [s for s in slabs if isinstance(s.get("marks"), (int, float)) and
            (s["marks"] == 0 or _printed(float(s["marks"]), whole))]
    invented = [s for s in slabs if s not in good]
    for s in invented:
        out["flags"].append(f"extracted slab '{s.get('label')}' is not used: its marks ({s.get('marks')}) are not a number "
                            "printed in the row")
    rows = [(str(s.get("label") or ""), float(s["marks"])) for s in good]
    if not [r for r in rows if r[1] > 0] or invented:
        return None
    opts = [(lab, v, _options(lab)) for lab, v in rows]
    if any(len(o) >= 2 for _, _, o in opts) and all(o for _, v, o in opts if v):
        out.update(kind="compound", measure="projects", source="slabs",
                   bands=[{"label": lab, "marks": v, "options": o} for lab, v, o in opts if o])
        return out
    bands = _bands(rows, hint)
    if not bands:
        return None
    meas = next((m for m in (measure_of(lab) for lab, _ in rows) if m), None) or measure_of(title) or measure_of(body)
    out["source"] = "slabs"
    _finish_bands(out, bands, meas, maxm)
    return out


# ---------------------------------------------------------------- arithmetic


def marks_for(s: dict[str, Any], value: float | None) -> float:
    """Marks for a number (count, years, rupees) under a readable scheme that counts one thing; several bands that
    contain it give the lowest of them (labels that are lower bounds only: the highest one reached)."""
    maxm = float(s["max_marks"])
    full = min(float(s.get("full", maxm)), maxm)
    if value is None or not s.get("readable"):
        return 0.0
    if s.get("also"):  # a second reading that differs only at a printed limit: the lower marks
        return min(marks_for({**s, "also": None}, value), marks_for(s["also"], value))
    k = s["kind"]
    if k == "bands":
        hits = [b["marks"] for b in s["bands"] if inside(value, b)]
        return min(max(hits) if s.get("rising") and hits else min(hits, default=0.0), maxm)
    if k == "per_unit":
        steps = int(value // s["step"])
        return min((min(steps, s["cap"]) if s.get("cap") else steps) * s["per"], maxm)
    if k == "base_increment":
        if value < s["base_n"]:
            return 0.0
        return min(s["base_marks"] + int((value - s["base_n"]) // s["step"]) * s["inc"], maxm)
    if k == "proportional":
        return round(min(full, full * max(value, 0.0) / s["target"]), 2)
    if k == "all_or_nothing":
        return full if value >= (s["target"] if s.get("target") else 1) else 0.0
    return 0.0


def top_need(s: dict[str, Any]) -> float | None:
    """The number that earns the most marks: how many units are worth looking for."""
    k = s.get("kind")
    if k == "bands":
        los = [b["lo"] + (0 if b.get("lo_inc", True) else 1) for b in s["bands"] if b.get("lo") is not None]
        return max(los) if los else None
    if k == "per_unit":
        return s.get("cap") or (s["step"] * -(-s["max_marks"] // s["per"]))
    if k == "base_increment":
        return s["base_n"] + s["step"] * -(-(s["max_marks"] - s["base_marks"]) // s["inc"])
    if k in ("proportional", "all_or_nothing"):
        return s.get("target")
    if k == "compound":
        return max(o["n"] for b in s["bands"] for o in b["options"])
    return None


def compound_marks(s: dict[str, Any], values: list[float]) -> tuple[float, str | None]:
    """Distinct projects (one value each) against 'k projects >= V' options: the best band any option of which is met."""
    best: tuple[float, str | None] = (0.0, None)
    for b in s["bands"]:
        for o in b["options"]:
            if sum(1 for v in values if v >= o["value"]) >= o["n"] and b["marks"] > best[0]:
                best = (min(b["marks"], s["max_marks"]),
                        f"{b['label']} (met by {o['n']} project(s) >= ₹{o['value'] / 1e7:g} Cr)")
    return best
