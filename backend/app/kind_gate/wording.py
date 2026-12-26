"""No text beside a kind that has not passed states or implies how the app judged it (DECISIONS 13 and 27).

``gate.told`` removes clauses with the verdict words. The matcher also writes texts that give the answer away without them: 'a Udyam certificate showing a
class the row accepts, if the bidder was reclassified' stands there only when the class does not fit. So what to do is kept only when it asks for a paper or
a plain step and holds no word of judgement; whatever else was written becomes one plain request. A new wording of the matcher fails to that side."""
from __future__ import annotations

import re
from typing import Any

# 'qualified staff' is the tender's own word and stays
_JUDGES = re.compile(
    r"\b(?:meets?|meeting|met|unmet|fail\w*|(?:dis|un)?qualif(?:y|ies|ying)|disqualified|unqualified|(?:in)?eligible|pass(?:es|ed)?|satisf(?:y|ies|ied|ying)|fulfil\w*|compl(?:y|ies|iant|ied)|non-?compl\w*|"
    r"short(?:fall|age)?|shorter|below|under\s+the|less\s+than|lower|fewer|too\s+\w+|(?:in)?sufficient\w*|enough|lacks?|lacking|exceeds?|above|reach(?:es|ed|ing)?|falls?|only|"
    r"prove[ns]?|proved|confirmed|accepted|accepts|counts?|counted|close|closest|nearest|partial\w*|verdict|reclassified|"
    r"further|additional|another|more|than|larger|bigger|higher|wider|stronger|greater|better|second|instead\s+of|right|correct|other\s+projects|consortium\s+partner|if\s+the\s+tender\s+allows|speaks?\s+against|against\s+the\s+condition|\d+(?:\.\d+)?\s*(?:of|/|out\s+of)\s*\d+)\b", re.I)
_NAMES_PAPER = re.compile(
    r"\b(?:certificates?|declarations?|undertakings?|affidavits?|acknowledge?ments?|statements?|orders?|contracts?|agreements?|letters?|cop(?:y|ies)|returns?|papers?|documents?|registration|resolution|attorney|cvs?|"
    r"forms?|formats?|receipts?|proof|listing|records?|cards?|itrs?|client\s+list|balance\s+sheets?|accounts|profile|details|licen[cs]e|report|appraisal|cheque|guarantee|not\s+(?:found\s+)?in\s+pms)\b", re.I)
_PLAIN_STEP = re.compile(r"^\W*(?:ask\s+the\s+authority|complete\s+the\s+submission\s+formality|state\s+the\s+office|upload\s+the|attach\s+the|fill\s+the)\b", re.I)
# the fixed words of the approved hints (gate.hint), which are not the matcher's
_HINT_FRAME = re.compile(r"^All parts found, please confirm\.$|not confirmed by the second check")
OPEN_GAP = "an open point: see the papers"
OPEN_HINT = "Open point: see the papers below. Please check."


def judges(text: Any) -> bool:
    t = str(text or "")
    return bool(_JUDGES.search(t) or _OF_FIGURE.search(t) or _ASKED_FIGURE.search(t) or re.search(r">=|<=|\u2265|\u2264", t))


def to_do(texts: list[str], title: Any) -> list[str]:
    """What to get or do, without the app's answer. Never empty when something was there."""
    kept = [t for t in texts if (_NAMES_PAPER.search(t) or _PLAIN_STEP.search(t)) and not judges(t)]
    return kept or ([f"a paper that shows: {str(title or '').strip() or 'this requirement'}"] if texts else [])


def missing(texts: list[str]) -> list[str]:
    """What was not found. A text that judges keeps what the papers show without the tender's figure ('the CV's dated jobs add up to 3.1 years, 20 years
    are asked' -> 'the CV's dated jobs add up to 3.1 years'); when nothing plain is left it gives way to one neutral line, so that a gap never disappears."""
    kept, lost = [], False
    for t in texts:
        if not judges(t):
            kept.append(t)
        elif _asked_only(t) and (plain := found(t)) and not judges(plain) and re.search(r"\d", plain) and _OWN_VERB.search(plain):
            kept.append(plain)
        else:
            lost = True
    return list(dict.fromkeys(kept)) + [OPEN_GAP] * lost


def _asked_only(text: str) -> bool:
    """The text judges ONLY by naming the tender's figure ('20 years are asked'); a stub of any other judging text would say that a paper we have is missing."""
    return bool(_ASKED_FIGURE.search(text)) and not (_JUDGES.search(text) or _OF_FIGURE.search(text) or re.search(r">=|<=|\u2265|\u2264", text))


# a sentence of its own: 'the CV's dated jobs add up to 3.1 years', '3 people are shown to be ...'; never a stub such as 'staff E3' or 'ISO 27001 certificate'
_OWN_VERB = re.compile(r"\b(?:is|are|was|were|has|have|had|adds?\s+up|shows?|shown|lists?|listed|holds?|records?|states?|names?|worked|works|joined)\b", re.I)


def hint_line(line: str) -> str:
    """One of the approved hints; when what it names judges, the hint for an open point without the detail."""
    return OPEN_HINT if judges(_HINT_FRAME.sub("", line)) else line


# --------------------------------------------------------------------------- what was found: the figure, never the comparison with the tender's limit

# One place where a clause starts to compare is enough: what was found stands before it, and from there on the clause is dropped. Whatever the comparison
# is worded like, the tender's figure then never stays in the place of ours.
_UNIT = r"(?:(?:million|billion|mn|bn|lacs?)|crores?|cr|lakhs?|%|per\s+cent|years?|months?|marks?|people|employees|branches|projects|users)\b"
_FIGURE = rf"(?:(?:\u20b9|\$|\u20ac|\brs\.?|\binr|\busd|\beur)\s*)?\d[\d,]*(?:\.\d+)?(?![\d,.]*\d)(?:\s*{_UNIT})?%?"  # a whole number: never '2' of '2.9'
_OF_FIGURE = re.compile(rf"(?<!page )(?<!pages ){_FIGURE}\s*(?:\bof\b|\bout\s+of\b|/|[<>]|\bvs\.?|\bversus\b|\bagainst\b)\s*(?:the\s+)?{_FIGURE}|\bthe\s+row\s+prints\b", re.I)  # '\u20b9640.50 of \u20b91,000.00 lakh shown'
_SYMBOL = re.compile(rf"\s*(?:>=|<=|=>|=<|\u2265|\u2264|>|<)\s*{_FIGURE}", re.I)
_ABBREVIATED = re.compile(r"(?:\b(?:rs|cr|crs|lac|lacs|usd|inr|no|nos|dept|govt|ltd|pvt|co|corp|inc|sl|sr|dr|mr|mrs|ms|st|viz|approx|dt|dtd|ref|reg|regn|fig|vol|vs|etc|i\.e|e\.g|m/s|art|sec|cl|p|pp|max|min)|(?:^|[\s(.])[a-z])\.$", re.I)
_STARTS = re.compile(  # small letters: 'Fulfil Ltd', 'Minimum Wages' and 'Required Services module' are names
    r">=|<=|=>|=<|\u2265|\u2264|[<>]|=\s*\d[\d.]*\s*%|"
    rf"\b(?:against|versus|vs\.?|v/s)\s+(?:the\s+|a\s+|an\s+)?(?:required|asked|needed|limit|minimum|tender|(?i:{_FIGURE}))|"
    rf"\bcompared\s+(?:with|to)\b|\bfor\s+a\s+requirement\b|\bout\s+of\s+(?i:{_FIGURE})|(?<=[a-z\d%])\s*/\s*(?=\u20b9|\$|\brs\b|\bRs\b|\binr\b|\bINR\b)|\s/\s+(?=(?:usd|eur)?\s?\d|USD|EUR)|\b(?:crosses|clears|misses|touches|that\s+counts?|on\s+a\s+floor|the\s+bar)\b|"
    r"\b(?:is|are|was|were|does|do|did|has|have)\s+not\b(?!\s+(?:blacklisted|debarred|insolvent|under))|\bno\s+longer\b|(?:,|\()\s*(?:but\s+)?not\b|\bnot\s+(?:in|among|at|within|inside|a|an|the)\b|^not\b|"
    r"\b(?:above|below|beyond|outside|inside|at\s+least|at\s+most|minimum|maximum|threshold|short(?:fall|s)?|short\s+of|reach(?:es|ed)?|exceeds?|beats?|lower|higher|greater|bigger|larger|smaller|less|more|fewer|enough|(?:in)?sufficient\w*|within\s+the\s+(?:limit|period|required|asked|last|area)|equal(?:s|\s+to)?|"
    r"meets?|met|fail\w*|(?:dis)?qualif(?:y|ies|ying)|(?:in)?eligible|satisf\w+|fulfil\w*|compl(?:y|ies|iant)|proven|partially|older|newer|too|instead|rather\s+than|only|so\s+the|therefore|hence|covers?|the\s+condition|condition\s+is|"
    r"i\.e\.|(?<![\d.,])\d[\d,.]*\s+times\s+(?:the|\u20b9|rs|\d)|this\s+is\s+ok|positive|negative|profitable|(?:in)?valid\s+(?:on|for)\s+the|in\s+force\s+on|"
    r"(?:after|before|by|on|until)\s+the\s+(?:bid|tender|closing|submission)\s*(?:date|deadline|day)?|"
    r"(?:is|are|was|were|dated|ends?|ended)\s+(?:after|before)|(?:after|before)\s+(?:the\s+)?(?:last|period|look-?back|start|date|it\b)|,\s*(?:after|before)\s+\d|already|not\s+counted|"
    r"the\s+row\s+prints|"
    r"the\s+(?:requirement|role|row|condition)\s+(?:asks?|states?|gives|wants?)|(?<![\d.,])\d[\d,]*(?:\.\d+)?\s*%\s+of\s+(?:rs|\u20b9|the)|(?:Does|Do)\s+Not|Meets?|Unable\s+to|"
    r"(?:the\s+|\()?tender(?:'s|\s*:|\s+(?:asks?|wants?|needs?|says?|requires?|limit|figure|also|allows?|accepts?|states?))|of\s+the\s+tender)\b|\btender\s*:|\b(?:Required|Asked|Needed)\s*:|(?<=\d)(?:\s*(?:crores?|cr\.?|lakhs?))?\s+of\s+(?=(?:the\s+)?(?:\u20b9|\$|\bRs\b|\bINR\b|\bUSD\b)\W*\d)|"
    rf"(?<!page\s)(?<!pages\s)(?<!p\.\s)(?<![\d.,/-])\b\d+\s+(?:of|out\s+of)\s+(?:the\s+)?\d+\b|\b(?:one|two|three|four|five)\s+(?:of|out\s+of)\s+(?:the\s+)?(?:\d+|two|three|four|five|six|seven)\b|(?<![\d.,/-])\b\d+/\d+\s+(?:{_UNIT}|orders|certificates)")
# the figure stands BEFORE these words: '3 projects, 2 needed', '₹116 Cr over the limit', '₹2 Cr missing'
_ENDS_WITH = re.compile(r"\b(?:required|asked|needed|wanted|allowed|permitted|accepted|missing|lacking|limit|to\s+be\s+shown|over\s+(?:the\s+)?(?:limit|minimum|threshold|required|asked|needed|amount)|under\s+the\s+(?:limit|minimum|threshold)|are\s+needed|is\s+needed)\b")
_JUDGED = re.compile(r"\b(?:the\s+(?:amount|figure|condition)\s+is|right|correct|(?i:okay|ok)|holds?|counts?)\b")
_LOOSE_END = re.compile(r"(?:[\s,;:(\u2013-]|\b(?:a|an|the|is|are|was|were|has|have|of|for|with|and|but|which|that|this|to|at|in|on|by|i\.e\.?|does|do|being|be|not|no|its))+$", re.I)
_YEARS = re.compile(r"\(\s*(?:FY\s*)?(?:19|20)\d\d-\d\d\s*:[^()]*\)|:\s*FY\s*(?:19|20)\d\d-\d\d(?=\s*$)")
SEE_PAPERS = "See the papers found."
NO_PAPERS = "Nothing found that shows it."  # a closed row without any paper (review D3): never 'see the papers'
OPEN_GAP_NO_PAPERS = "an open point: nothing found that shows it"
OPEN_HINT_NO_PAPERS = "Open point: nothing was found that shows it. Please check."
# the tender's own figure beside the bidder's: '20 years are asked', '(5 asked)', '3 people required', 'asks for 50' (review D2)
_ASKED_FIGURE = re.compile(rf"{_FIGURE}\s*(?:[\w'-]+\s+){{0,4}}?(?:(?:are|is|was|were)\s+)?(?:asked|required|needed|wanted|demanded|specified)\b|\b(?:asks?|requires?|needs?|demands?)\s+(?:for\s+|at\s+least\s+)?{_FIGURE}", re.I)


def _clauses(line: str) -> list[str]:
    """Cut after ';' and after the end of a sentence, never after 'Rs.', 'No.' or 'Dept.'."""
    out, start = [], 0
    for m in re.finditer(r"[;.](?=\s+\S)", line):
        if m.group() == "." and _ABBREVIATED.search(line[max(start, m.end() - 12):m.end()]):
            continue
        out.append(line[start:m.end()].strip())
        start = m.end()
    return [*out, line[start:].strip()]


def _first(rx: re.Pattern, text: str) -> re.Match | None:
    """The first hit; a clause may begin with a capital, but 'Minimum Wages registration' is a name."""
    first = text.split(" ", 1)[0]
    lower = first.lower() + text[len(first):] if len(first) > 4 and first.isupper() else text if re.match(r"[A-Z]\w*\s+[A-Z]", text) else text[:1].lower() + text[1:]
    return rx.search(lower)


def _found_in(clause: str) -> str:
    end = clause[-1] if clause[-1:] in ";." else ""
    text = clause.rstrip(" ;.")
    groups = re.compile(r"\s*\([^()]*\)")
    while m := next((g for g in groups.finditer(text) if _first(_STARTS, g.group().strip()) or _ENDS_WITH.search(g.group())), None):  # '(>= 3)', '(allowed: any positive value)'
        text = text[:m.start()] + text[m.end():]
    years = [y for y in _YEARS.findall(text)]
    text = _SYMBOL.sub("", text)
    cut = _first(_STARTS, text)
    if cut:
        text = text[:cut.start()]
    if last := _first(_ENDS_WITH, text):  # its own piece goes with it, and all that follows; the comma inside 12,122.13 ends no piece
        text = text[:max((m.start() for m in re.finditer(r"(?<!\d)[,;]|[,;](?!\d)", text[:last.start()])), default=0)]
    if re.search(r"\bbut\W*$", text) and not re.search(r"\d", text):  # 'records degrees, but not the institute': half of it misleads
        return ""
    while (short := _LOOSE_END.sub("", text)) != text:
        text = short
    if text.count("(") > text.count(")"):
        text = text[:text.rfind("(")].rstrip(" ,;:")
    whole = text == clause.rstrip(" ;.")
    if _JUDGED.search(text) or not whole and not re.search(r"\d", text) and (len(text.split()) < 3 or re.match(r"(?:all|no|none|every|each)\b", text, re.I)):  # half a sentence without a figure says nothing, or gives the answer
        return ""
    text += "".join(y if y[0] == ":" else f" {y}" for y in years if y not in text)
    return (text if text.endswith(end) else text + end).strip() if text.strip(" ;.,:") else ""


def found(text: Any) -> str:
    """What the papers show, without the tender's limit beside it: 'average \u20b912,122.13 lakh >= \u20b9500.00 lakh (2023-24: ...)' -> 'average \u20b912,122.13 lakh (2023-24: ...)'.
    From the word that starts to compare the clause is dropped; '' when nothing is left."""
    return " ".join(got for line in str(text or "").split("\n") for clause in _clauses(line.strip()) if clause and (got := _found_in(clause))).rstrip(" ;,:")


def found_line(row_explanation: Any, parts: list[dict[str, Any]]) -> str:
    """The line 'A person decides ... What was found: ...' of a closed row, built again from its parts."""
    first = str(row_explanation or "").split("\n", 1)[0]
    shown = "; ".join(f"{name}: {t.rstrip(' .;')}" for p in parts if (t := found(p.get("explanation"))) and (name := (_found_in(str(p.get("part") or "")) or _SYMBOL.sub("", str(p.get("part") or ""))).strip(" :,")))
    return f"{first}\nWhat was found: {shown or SEE_PAPERS[0].lower() + SEE_PAPERS[1:]}"
