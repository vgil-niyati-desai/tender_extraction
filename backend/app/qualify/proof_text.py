"""The text of a quoted paper as proof_check.py reads it: letters a scan confuses are read as one, and what a paper IS is taken from what it says.

``repair`` keeps the length, so places stay places. A number is never made to fit: only a letter standing inside a number is read as the digit it looks like."""
from __future__ import annotations

import re

_CLASS = str.maketrans({"0": "o", "q": "o", "1": "l", "i": "l", "|": "l", "!": "l", "5": "s", "$": "s", "8": "b", "2": "z", "9": "g", "6": "g", "e": "c", "v": "u"})
_DIGIT = str.maketrans({"O": "0", "o": "0", "I": "1", "l": "1", "|": "1", "S": "5", "s": "5", "B": "8", "Z": "2"})
_KNOWN = """turnover sales gross annual average revenue receipts operations networth net worth profit profits loss after before tax taxes year years financial ended ending
january february march april may june july august september october november december jan feb mar apr jun jul aug sep oct nov dec
limited private pvt ltd llp company companies certificate certificates certified certification certify registration registered incorporation incorporated originally date dated issue issued
expiry expires expire valid until upto till validity from status active cancelled canceled suspended withdrawn revoked provisional unaudited audited projected consolidated group subsidiaries
iso iec cmmi level maturity appraisal gst gstin reg pan permanent account number income department provident fund employees insurance state solvency solvent bank lakh lakhs lac lacs crore crores
rupees inr usd balance sheet statement shareholders funds equity total assets liabilities orders hand book name legal constitution public business order work purchase contract agreement
completion completed successfully implemented implementation project services software development office address director directors chartered accountant accountants udin auditor
nineteen twenty thousand hundred ninety eighty seventy sixty fifty forty thirty one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen day
system management quality information security conform attorney resolution authorised authorized resolved sign tender tenders bid code members wage month assessment filing return acknowledgement
not without except positive capital working corporate identity india government maharashtra""".split()


def fold(word: str) -> str:
    """One form for all words a scan may confuse; a pure number stays as it is."""
    low = word.lower()
    return low if low.isdigit() else low.translate(_CLASS)


def repair(text: str, more: list[str] = ()) -> str:
    words = {w.lower() for w in _KNOWN} | {w.lower() for w in more if len(w) >= 3 and re.fullmatch(r"[A-Za-z]+", w)}
    folded = {fold(w): w for w in sorted(words)}
    text = re.sub(r"(?<=[A-Za-z])[|!](?=[A-Za-z])", "l", text)
    text = re.sub(r"(?<=[A-Za-z])\$(?=[A-Za-z])", "s", text)

    def one(m: re.Match) -> str:
        w = m[0]
        digits = sum(ch.isdigit() for ch in w)
        if digits == len(w):
            return w
        if digits and digits * 2 >= len(w) and re.fullmatch(r"[0-9OoIl|SsBZ]+", w) and fold(w) not in folded:
            return w.translate(_DIGIT)
        if w.lower() in words or len(w) < 3:
            return w
        known = folded.get(fold(w))
        if not known:
            return w
        capitals = sum(ch.isupper() for ch in w)
        return known.upper() if capitals * 2 > sum(ch.isalpha() for ch in w) else known.capitalize() if w[0].isupper() or w[0].isdigit() and text[:m.start()].endswith((". ", "\n")) else known
    text = re.sub(r"[A-Za-z0-9|]*[A-Za-z][A-Za-z0-9|]*", one, text)
    return re.sub(r"(?<=[\d,./-])[OoIl](?=[\d,./-])|(?<=\d)[OoIl](?=\b)(?<=\d[OoIl])|(?<=[,./-])[OoIl](?=\d)", lambda m: m[0].translate(_DIGIT), text)


_WORK = re.compile(r"work\s*order|purchase\s*order|supply\s*order|letter\s+of\s+(?:award|intent)|\bL\.?O\.?[IA]\b|completion|go-?\s?live|experience\s+(?:certificate|letter)|performance\s+certificate|"
                   r"successfully\s+(?:implemented|completed|delivered|executed)|\bagreement\b|\bcontract\b|testimonial|installation", re.I)
# the name of a paper is short: one of these words in it is enough ('Work Done Certificate', 'Execution Order', 'PO copy')
_WORK_NAME = re.compile(r"\b(?:works?|orders?|P\.?O|contracts?|agreements?|projects?|completion|award|intent|LO[IA]|testimonial|performance|experience|delivery|installation|go-?live)\b", re.I)
_NAMES = [("assessed", re.compile(r"quality\s+certif|appraisal|management\s+system|banker'?s\s+certificate", re.I)),
          ("accounts", re.compile(r"financial\s+(?:accounts|reports?)|statement\s+of\s+accounts", re.I)),
          ("founding", re.compile(r"\bGST\b|provident\s+fund|\bE?PF\b|\bmemorandum\b|certificate\s+of\s+formation", re.I)), ("work", _WORK_NAME)]
_FOUNDING = re.compile(r"certificate\s+of\s+incorporation|incorporation\s+certificate|\bCOI\b|registrar\s+of\s+compan|corporate\s+identity\s+number|memorandum\s+of|articles\s+of\s+association|\bMoA\b|"
                       r"GST\s*REG|GST\s+registration|\bGSTIN\b|goods\s+and\s+services\s+tax|permanent\s+account\s+number|\be?-?PAN\b|udyam|shops?\s+(?:and|&)\s+establishment|gumasta|"
                       r"provident\s+fund\s+code|\bEPFO?\b|\bPF\s+registration|\bESIC?\b", re.I)
_ACCOUNTS = re.compile(r"balance\s+sheet|statement\s+of\s+profit|profit\s+(?:and|&)\s+loss|financial\s+statement|annual\s+accounts|audited\s+accounts", re.I)
_ASSESSED = re.compile(r"\bISO\b|\bIEC\b|\bCMMI\b|solven", re.I)
_AUDITOR = re.compile(r"\bCA\b|chartered\s+accountant|\bUDIN\b|auditor", re.I)


def kind(paper_type: str, text: str) -> str:
    """'work', 'founding', 'accounts', 'assessed' (renewed or assessed: ISO, CMMI, solvency), 'auditor' or 'other', by the type when it says so, else by the paper's own words."""
    for source, only in ((paper_type or "", False), (text[:1500], True)):
        if re.search(r"\bISO\b|\bCMMI\b|solven", source, re.I) and (not only or re.search(r"certif|apprais|solven", source, re.I) and not re.search(r"work\s*order|agreement", source, re.I)):
            return "assessed"
        if _ACCOUNTS.search(source):
            return "accounts"
        if _FOUNDING.search(source) and not (only and re.search(r"work\s*order|purchase\s*order|TO\s+WHOM|agreement|implement|ISO\b", source, re.I)):
            return "founding"
        if not only:
            named = next((k for k, rx in _NAMES if rx.search(source)), None)
            if named:
                return named
        if _WORK.search(source) and not (only and _AUDITOR.search(source)):
            return "work"
        if _AUDITOR.search(source):
            return "auditor"
    return "other"
