"""One row per condition: a paragraph of running text that states several bidder conditions is cut into one row for each.

A condition stands on its own when it is about another matter than the one before it (who the bidder is, what it has done, its
turnover, a certificate, ...) and has its own subject, threshold or prohibition. What only explains, limits or proves the
condition before it stays with it: definitions, 'however ...', 'in case of ...', the papers asked for. A numbered item of an
eligibility table is one requirement as printed; only a prohibition (consortium, more than one bid) is taken out of it."""

from __future__ import annotations

import re
from typing import Any

_PARTNERS = r"(?:consorti\w+|joint[\s-]+ventures?|jvs?|sub-?\s?contract\w*|sub-?\s?lett?ing)"
_BAN = r"(?:allowed|permitted|permissible|accepted|acceptable|entertained|eligible|considered|admissible)"
_NO_PARTNERS = re.compile(
    rf"(?i)\b(?:no|neither|without)\s+(?:any\s+|form\s+of\s+)*{_PARTNERS}\b[^.;]{{0,60}}"
    rf"|\b{_PARTNERS}\b[^.;]{{0,120}}?\b(?:not\s+(?:be\s+)?(?:\w+\s+)?{_BAN}|prohibited|disallowed|barred|ruled\s+out)"
    rf"|\bnot\s+(?:be\s+)?(?:\w+\s+)?{_BAN}\b[^.;]{{0,40}}\b{_PARTNERS}\b"
    rf"|\b(?:bids?|proposals?|offers?|applications?|responses?)\s+(?:\w+\s+)?(?:by|from|of|through|as|in)\b[^.;]{{0,30}}\b{_PARTNERS}\b[^.;]{{0,90}}?\b(?:rejected|disqualified|ignored)"
    rf"|\b(?:not|never|cannot)\s+(?:\w+\s+){{0,3}}?(?:part|member|form|enter|bid|apply|participate|partner|engage|resort)\b[^.;]{{0,40}}\b{_PARTNERS}\b(?:[^.;]{{0,30}}\b{_PARTNERS}\b)?")

# what a sentence is about: the first that fits; titles and categories of the rows cut out
_TOPICS: tuple[tuple[str, str, str, str], ...] = (
    ("blacklisting", r"black-?\s?list|debar", "Non-blacklisting", "blacklisting_debarment"),
    ("conflict", r"conflict\s+of\s+interest", "No conflict of interest", "conflict_of_interest"),
    ("turnover", r"\bturn-?\s?over\b|\bprofit(?:able|ability|-?\s?making)\b", "Turnover", "turnover"),  # asked and proved together
    ("net_worth", r"\bnet\s*-?\s*worth\b|\bsolven(?:t|cy)\b", "Net worth and solvency", "net_worth"),
    ("tax", r"\bgst(?:in)?\b|\bpan\b(?!\s*-?\s*india)|\bincome\s+tax\b", "Tax registrations", "tax_registration"),
    ("certificate", r"\biso\s*[/\d-]|\bcmmi\b|\bcert-?in\b|\bcertifi(?:ed|cations?)\b|\bempanel", "Certifications", "certification"),
    ("office", r"\b(?:local|branch|support|service|registered|own)\s+(?:office|centre|center)\b|\boffice\s+in\b", "Local office", "local_presence"),
    ("staff", r"\b(?:employees|professionals|engineers|personnel|manpower|staff)\b", "Manpower", "manpower_strength"),
    ("experience", r"\bexperience\b|\b(?:implement|deploy|install|execut|complet)ed\b|\bimplementations?\b|\b(?:running|live|operational|in\s+use|proven)\b[^.;]{0,60}\b(?:in|at|with|across|by)\b"
                   r"|\btrack\s+record\b", "Experience", "experience_similar_works"),
    ("entity", r"\b(?:individual|single|sole|independent|legal)\s+(?:legal\s+)?(?:entity|entities|company|firm|bidder|organi[sz]ation)\b|\bincorporated\b|\bregistered\s+(?:under|in|as|company|firm)\b"
               r"|\bin\s+(?:existence|business|operation)\b|\bin\s+(?:his|her|its|their)\s+own\s+(?:name|capacity)\b", "Bidder's legal status", "legal_entity"),
    ("product", r"\b(?:own|possess|offer|have|having|has|with|be)\b[^.;]{0,80}\b(?:solution|software|product|platform)\b|\b(?:solution|software|product|platform)\b[^.;]{0,40}\b(?:must|should|shall)\b", "Product offered", "technical_capacity"),
)
_TOPIC_RX = tuple((k, re.compile(rf"(?i){rx}"), title, cat) for k, rx, title, cat in _TOPICS)
_ONLY_ONE_BID = re.compile(r"(?i)\b(?:only\s+(?:one|a\s+single|1)|not\s+(?:\w+\s+){0,2}more\s+than\s+one|more\s+than\s+one)\s+(?:bid|proposal|offer|tender|application|response|eoi)\b")

_PARTY = (r"(?:bidders?|tenderers?|vendors?|firms?|compan(?:y|ies)|agenc(?:y|ies)|applicants?|contractors?|suppliers?|entit(?:y|ies)|organi[sz]ations?|"
          r"service\s+providers?|system\s+integrators?|participants?|respondents?|oems?)")
_THING = r"(?:solution|software|product|platform|system|application)s?"
_MUST = r"(?:must|shall|should|has\s+to|have\s+to|needs?\s+to|(?:is|are)\s+(?:required|expected)\s+to)"
_ASKS = re.compile(
    rf"(?i)\b(?:{_PARTY}|{_THING})\b[^.;]{{0,140}}?\b{_MUST}\b"
    rf"|\b(?:eligible|qualified|entitled|invit\w+|open|restricted|limited|confined)\b[^.;]{{0,120}}\b{_PARTY}\b[^.;]{{0,80}}?\b(?:having|with|whose|possess\w*|own\w*|(?:who|which|that)\s+(?:has|have|is|are|own|possess))\b"
    rf"|\b{_PARTY}\b[^.;]{{0,160}}?\b(?:may|can|are\s+eligible\s+to|are\s+invited\s+to|is\s+eligible\s+to)\s+(?:only\s+)?(?:apply|participate|bid|respond|submit)\b")
# a sentence that leans on the one before it, or only names the proof
_LEANS = re.compile(r"(?i)^\W*(?:\(?[a-z0-9]{1,3}[.)]\s*)?(?:this|these|those|such|the\s+same|it|they|he|the\s+(?:above|said|aforesaid)|however|provided|for\s+(?:this|the)\s+purpose|for\s+the\s+purposes?\s+of|"
                    r"in\s+(?:the\s+)?(?:case|event)|if|where|when|or|either|otherwise|note|i\.e|e\.g|explanation|only\s+those\s+(?:projects|works|orders))\b")
_DEFINES = re.compile(r"(?i)\b(?:shall|will|would)\s+(?:mean|be\s+(?:considered|calculated|computed|counted|treated|reckoned|construed|deemed))\b|\bmeans\b")
_PROOF = re.compile(r"(?i)\b(?:submit|furnish|enclose|attach|upload|produce|provide)\w*\b[^.;]{0,90}\b(?:proof|evidence|cop(?:y|ies)|certificates?|documents?|orders?|undertaking|declaration|letters?|statements?|details)\b"
                    r"|^\W*(?:self-?\s?certified\s+|certified\s+|valid\s+|true\s+)*(?:cop(?:y|ies)|proof|certificate|documentary)\b")
_SPLIT_AT = re.compile(r"(?<=[.;])\s+(?=[A-Za-z(\"\u201c\u2022\u25aa-])|\s*[\u2022\u25aa\uf0b7]\s+")
_ABBREVIATION = re.compile(r"(?i)\b(?:rs|no|nos|m/s|dept|govt|ltd|pvt|co|viz|i\.e|e\.g|etc|sr|sl|st|dr|mr|cl|approx|max|min|incl)\.$")
_JOIN = re.compile(rf"(?i)(?:\s*,\s*(?:and\s+|but\s+|also\s+|further\s+)*|\s+(?:and|but|while|whereas)\s+(?:also\s+)?)"
                   rf"(?=(?:no\s+(?:form\s+of\s+)?|any\s+)?{_PARTNERS}\b|(?:the\s+|each\s+|such\s+)?(?:\w+\s+){{0,2}}?(?:{_PARTY}|{_THING})\s+{_MUST}\b|(?:{_MUST}|cannot|may\s+not|can\s+not)\s+(?:also\s+|not\s+)?(?:be|have|possess|own|hold|offer|form|join|enter|bid|sub-?contract)\b"
                   rf"|(?:who|which)\s+(?:also\s+)?(?:is|are|has|have|own|possess|hold)\b)")
_BARE = re.compile(rf"(?i)^(?:{_MUST}|cannot|may\s+not|can\s+not)\b")
_WHO = re.compile(r"(?i)^(?:who|which)\b")
_VALUES = ("numeric_rule", "formula", "counting_rules", "updation_rule", "personnel", "equipment", "certifications", "variants", "parts")


_LIST_ITEM = re.compile(r"(?i)^\W*\(?(?:[a-z]|[ivx]{1,4}|\d{1,2})[.)]\s")


def topic(sentence: str) -> str | None:
    """What the sentence is about when it is a condition that can stand on its own, else None (it belongs to the one before)."""
    if _LIST_ITEM.match(sentence):  # '(d) participates in more than one bid': an item of the list its lead-in announces
        return None
    if _NO_PARTNERS.search(sentence):
        return "partners"
    if _LEANS.match(sentence) or _DEFINES.search(sentence):
        return None
    if _ONLY_ONE_BID.search(sentence):
        return "one_bid"
    if not _ASKS.search(sentence) or _PROOF.search(sentence):
        return None
    return next((k for k, rx, _t, _c in _TOPIC_RX if rx.search(sentence)), None)


def sentences(text: str) -> list[str]:
    out: list[str] = []
    for s in _SPLIT_AT.split(text):
        if out and _ABBREVIATION.search(out[-1]):
            out[-1] += " " + s
        elif s.strip():
            out.append(s.strip())
    return out


def _clauses(sentence: str) -> list[tuple[str, str]]:
    """(printed words, subject to read them with) of the conditions joined in one sentence; the sentence itself when it is one.
    A cut needs a condition on both sides: 'consortium, joint venture and sub-contracting are not permitted' stays whole."""
    m = re.match(rf"(?i)\W*(?:\w+\s+){{0,4}}?{_PARTY}\b(?=[^.;]{{0,60}}?\b{_MUST}\b)", sentence)
    who = m.group(0).strip() if m else "The bidder"  # the subject the joined parts share

    def lead(p: str) -> str:
        return who + " " if _BARE.match(p) else "Eligible are bidders " if _WHO.match(p) else ""

    out: list[tuple[str, str]] = []
    at = 0
    seen: set[str] = set()
    cuts = list(_JOIN.finditer(sentence))
    for i, c in enumerate(cuts):
        left = sentence[at:c.start()]
        t = topic(lead(left) + left)
        # the condition that starts here ends at one of the next joints
        ends = [x.start() for x in cuts[i + 1:]] + [len(sentence)]
        nxt = next((x for e in ends for x in [topic(lead(sentence[c.end():e]) + sentence[c.end():e])] if x), None)
        if t is None or nxt is None or nxt == t or nxt in seen:
            continue
        out.append((left, lead(left)))
        seen.add(t)
        at = c.end()
    out.append((sentence[at:], lead(sentence[at:])))
    return out


def _no_partners_title(text: str) -> str:
    """Names what is barred, and nothing else: a tender may allow a consortium and bar sub-contracting."""
    barred = " ".join(m.group(0) for m in _NO_PARTNERS.finditer(text)).lower()
    names = [n for rx, n in ((r"consorti", "consortium"), (r"joint[\s-]+venture|\bjvs?\b", "joint venture"), (r"sub-?\s?(?:contract|lett?ing)", "sub-contracting"))
             if re.search(rx, barred)]
    return "No " + (", ".join(names[:-1]) + " or " + names[-1] if len(names) > 1 else names[0] if names else "consortium")


def separate(text: str, numbered: bool = False) -> list[tuple[str, str, str]]:
    """[(topic, requirement, printed words)] - one entry for each condition; one entry in all when the text is one condition."""
    text = re.sub(r"\s+", " ", text).strip()
    pieces: list[list[Any]] = []  # [topic, requirement, printed]
    for s in sentences(text):
        for words, lead in ([(s, "")] if numbered else _clauses(s)):
            t = topic(lead + words)
            if numbered and t not in ("partners", "one_bid"):
                t = None if pieces else "item"
            if t is None or pieces and any(t == p[0] for p in pieces):
                if not pieces:
                    pieces.append([None, lead + words, words])
                    continue
                k = len(pieces) - 1 if t is None else next(i for i, p in enumerate(pieces) if p[0] == t)
                pieces[k][1] += " " + lead + words
                continue
            if pieces and pieces[-1][0] is None and len(pieces) == 1:  # an introduction belongs to the first condition
                pieces[0] = [t, f"{pieces[0][1]} {lead}{words}", words]
                continue
            pieces.append([t, lead + words, words])
    if len(pieces) < 2:
        return [(pieces[0][0] or "" if pieces else "", text, text)]
    return [(p[0], p[1], p[2]) for p in pieces]


def _is_item(row: dict, table: list[dict]) -> bool:
    """A numbered item of an eligibility table: another table row carries the number next to its own. An introduction that
    states three matters or more is no item, whatever number stands before it; nor is a clause of the running text."""
    if row.get("harvested"):
        return False
    m = re.fullmatch(r"\W*(?:[a-z]{1,4})?\W*((?:\d+\.)*)(\d{1,2})\W*(?:\(?[a-z]\)?)?\W*", str(row.get("rfp_sl_no") or "").strip().lower())
    if not m or len(separate(str(row.get("requirement") or ""))) >= 3:
        return False
    near = {m.group(1) + str(int(m.group(2)) + d) for d in (-1, 0, 1)}
    return any(re.sub(r"[^\d.]", "", str(o.get("rfp_sl_no") or "")).strip(".") in near for o in table if o is not row and not o.get("harvested"))


def separate_rows(rows: list[dict]) -> tuple[list[dict], int]:
    """Bid rows that hold several conditions become one row each; the first keeps the id. Signed forms, versions and rows of
    one condition are returned as they are."""
    out: list[dict] = []
    cut = 0
    for r in rows:
        req = str(r.get("requirement") or "")
        if str(r.get("stage") or "bid") != "bid" or str(r.get("status") or "active") != "active" or r.get("signed_form") or r.get("variants") \
                or re.search(r"\b(?:I\s*/\s*[Ww]e|[Ww]e|I)\b[^.;]{0,80}\b(?:hereby|certify|declare|undertake|confirm|agree|understand)\b", req):
            out.append(r)
            continue
        pieces = separate(req, _is_item(r, rows))
        if len(pieces) < 2:
            out.append(r)
            continue
        cut += len(pieces) - 1
        for n, (t, text, printed) in enumerate(pieces):
            new = dict(r, requirement=text[0].upper() + text[1:], source_quote=printed)
            for k in _VALUES:  # a value goes with the condition that states it
                if k in new and not _belongs(new[k], text):
                    new.pop(k)
            title, cat = next(((ti, c) for k, _rx, ti, c in _TOPIC_RX if k == t), (None, None))
            if t == "partners":
                title, cat = _no_partners_title(text), "jv_consortium"
            elif t == "one_bid":
                title, cat = "One bid per bidder", "other"
            if title and t != "item":
                new["title"], new["category"] = title, cat
            if n:
                new.pop("id", None)
                new.pop("evidence_required", None)
            out.append(new)
    return out, cut


def _belongs(value: Any, text: str) -> bool:
    nums = set(re.findall(r"\d+(?:\.\d+)?", str(value)))
    return bool(nums) and nums <= set(re.findall(r"\d+(?:\.\d+)?", text.replace(",", "")))
