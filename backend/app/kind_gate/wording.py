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
    return bool(_JUDGES.search(str(text or "")) or re.search(r">=|<=|\u2265|\u2264", str(text or "")))


def to_do(texts: list[str], title: Any) -> list[str]:
    """What to get or do, without the app's answer. Never empty when something was there."""
    kept = [t for t in texts if (_NAMES_PAPER.search(t) or _PLAIN_STEP.search(t)) and not judges(t)]
    return kept or ([f"a paper that shows: {str(title or '').strip() or 'this requirement'}"] if texts else [])


def missing(texts: list[str]) -> list[str]:
    """What was not found. A text that judges gives way to one neutral line, so that a gap never disappears ('experience of more than 5 years not in PMS')."""
    kept = [t for t in texts if not judges(t)]
    return kept + [OPEN_GAP] * (len(kept) < len(texts))


def hint_line(line: str) -> str:
    """One of the approved hints; when what it names judges, the hint for an open point without the detail."""
    return OPEN_HINT if judges(_HINT_FRAME.sub("", line)) else line


# --------------------------------------------------------------------------- what was found: the figure, never the comparison with the tender's limit

_AMOUNT = r"(?:\u20b9|rs\.?|inr)?\s*:?\d[\d,.]*(?:\s*(?:crores?|cr|lakhs?|%|years?|months?|marks?|people|employees|branches|projects))?"
_LIMIT = re.compile(
    rf"\s*\((?:>=|<=|>|<|\u2265|\u2264)\s*{_AMOUNT}\)|\s*(?:>=|<=|\u2265|\u2264|(?<=\s)[<>](?=\s))\s*{_AMOUNT}|\s*\((?:allowed|required|asked|accepted|minimum|needed)\b[^()]*\)|"
    rf"\s+(?:is|are|was)\s+(?:not\s+)?(?:above|below|at\s+least|under|over|less\s+than|more\s+than)\s+{_AMOUNT}|,?\s*(?:against|versus|vs\.?)\s+{_AMOUNT}(?=\s*(?:$|[;.,)]))|"
    rf",?\s*(?:against|of\s+the|versus|vs\.?)\s+{_AMOUNT}\s+(?:required|asked|needed)(?:\s*\([^()]*\))?|,\s*{_AMOUNT}\s+(?:asked|required|needed)|,?\s*(?:but\s+)?not\s+(?:in|at)\s+(?:the\s+)?(?:required|asked)\s+\w+", re.I)
_COMPARES = re.compile(
    r">=|<=|\u2265|\u2264|(?:^|\s)[<>](?:\s|$)|\b(?:above|below|at\s+least|at\s+most|minimum|maximum|threshold|short(?:fall|s)?|reach(?:es|ed)?|exceeds?|lower|less\s+than|more\s+than|fewer|enough|(?:in)?sufficient\w*|within\s+the\s+limit|"
    r"required|asked|needed|allowed|meets?|met|fail\w*|(?:dis)?qualif(?:y|ies|ying)|(?:in)?eligible|satisf\w+|fulfil\w*|compl(?:y|ies|iant)|proven|partially|older|newer|not\s+in\s+(?:the\s+)?(?:list|area)|too\s+\w+|\d+\s+(?:of|out\s+of)\s+\d+)\b", re.I)
SEE_PAPERS = "See the papers found."


def found(text: Any) -> str:
    """What the papers show, without the tender's limit beside it: 'average \u20b912,122.13 lakh >= \u20b9500.00 lakh (2023-24: ...)' -> 'average \u20b912,122.13 lakh (2023-24: ...)'.
    A clause that still compares or judges is left out; '' when nothing is left."""
    kept = []
    for line in str(text or "").split("\n"):
        for clause in re.split(r"(?<=[;.])\s+(?=\S)", line):
            plain = re.sub(r"\s+([;.,])", r"\1", _LIMIT.sub("", clause)).strip()
            if plain.strip(" ;.,:") and not _COMPARES.search(plain):
                kept.append(plain)
    return " ".join(kept).rstrip(" ;,:")


def found_line(row_explanation: Any, parts: list[dict[str, Any]]) -> str:
    """The line 'A person decides ... What was found: ...' of a closed row, built again from its parts."""
    first = str(row_explanation or "").split("\n", 1)[0]
    shown = "; ".join(f"{name}: {t.rstrip(' .;')}" for p in parts if (t := found(p.get("explanation"))) and (name := _LIMIT.sub("", str(p.get("part") or "")).strip(" :,")))
    return f"{first}\nWhat was found: {shown or SEE_PAPERS[0].lower() + SEE_PAPERS[1:]}"
