"""Who says it: only the authority's reply or a clause of a corrigendum changes the tender, never a bidder's query.

``verdict(change, pages)`` finds the place of the amendment file a change was read from and answers
- "yes": the authority states or accepts the new text;
- "no": the reply keeps the tender as it is ('As per RFP', 'no change', 'not accepted', an empty reply, a mere clarification);
- "unclear": the place or the speaker cannot be told. Nothing is rewritten on "unclear"."""
from __future__ import annotations

import re
from typing import Any

from .relations import _content, numbers

_QUERY_COLUMN = re.compile(r"(?i)\bquer(?:y|ies)\b|\bclarifications?\s+(?:sought|requested|required|asked)|\bpoints?\s+(?:of|for)\s+clarification|\b(?:bidder|vendor|agency|firm)['\u2019]?s?\s+(?:request|suggest|comment|remark|quer)"
                           r"|\bsuggest(?:ion|ed)|\brequest(?:ed|s)?\b|\bchanges?\s+(?:sought|requested|proposed)|\bjustification\b|\bquestions?\b")
_REPLY_COLUMN = re.compile(r"(?i)\brepl(?:y|ies)\b|\bresponses?\b|\banswers?\b|\bdecision\b|\bclarifications?\s*(?:given|issued|by|/|$)|\bremarks?\b|\b(?:amended|revised|modified|new|updated)\b|\bto\s+be\s+read\b|\bread\s+as\b|\bcorrigendum\b|\bamendment\b")
_OLD_COLUMN = re.compile(r"(?i)\b(?:existing|original|current|earlier|old|published)\b|\bas\s+per\s+(?:the\s+)?(?:rfp|tender|nit|bid)|\binstead\s+of\b|\bfor\b")
_ASKS = re.compile(r"(?i)\b(?:kindly|please|request(?:s|ed|ing)?|suggest(?:s|ed)?|we\s+(?:propose|would|understand|request|suggest)|would\s+like|can\s+(?:we|the\s+bidder)|may\s+(?:we|please)|clarify|allow\s+us|consider\s+(?:the|our))\b|\?")
_NOT = r"(?<!not )(?<!not be )(?<!no )(?<!cannot be )(?<!can not be )(?<!nor )(?<!without )(?<!never )"
_SETS = re.compile(rf"(?i){_NOT}\b(?:revised|amended|modified|changed|replaced|substituted|relaxed|reduced|increased|enhanced|extended|deleted|omitted|withdrawn|removed)\b|\bread\s+as\b|\binstead\s+of\b|\bstands?\s+(?:as|at)\b|\bshall\s+now\s+be\b")
_ACCEPTS = re.compile(rf"(?i){_NOT}\b(?:accepted|agreed|approved|allowed|permitted|acceptable|considered)\b|^\W*(?:yes|ok(?:ay)?)\b")
_KEEPS = re.compile(
    r"(?i)\bas\s+(?:per|mentioned|stated|specified|given|provided)\s+(?:in\s+)?(?:the\s+)?(?:original\s+|published\s+|existing\s+|floated\s+)?(?:rfp|tender|bid|nit|rfq|eoi|corrigend\w+|addend\w+|document|clause|terms|scope)"
    r"|\bno\s+(?:change|amendment|modification|revision|deviation|relaxation)|\bunchanged\b|\b(?:remains?|stays?|shall\s+be|is|are)\s+(?:the\s+)?same\b|\bremains?\s+as\b"
    r"|\b(?:not|cannot|can\s+not)\s+(?:be\s+)?(?:accepted|agreed|acceptable|considered|allowed|permitted|entertained|possible|changed|amended|revised|modified|relaxed|feasible)"
    r"|\b(?:rfp|tender|bid|nit|eligibility)\s+(?:document\s+)?(?:terms?|conditions?|clauses?|provisions?|criteria|requirements?)\b[^.;]{0,40}\b(?:prevails?|appl(?:y|ies)|stands?|holds?|final|adhered|followed)"
    r"|\b(?:please\s+|kindly\s+)?(?:refer|see|follow|adhere|comply|abide)\b[^.;]{0,30}\b(?:rfp|tender|clause|corrigend\w+|section|page|document|nit|terms)"
    r"|\b(?:is|are)\s+(?:clear|self[\s-]*explanatory)|\b(?:request|query|suggestion)\b[^.;]{0,30}\b(?:declined|rejected|turned\s+down|denied)|\bregret|^\W*noted\W*$|\balready\s+(?:mentioned|specified|provided|stated|clarified)")
_CLARIFIES = re.compile(r"(?i)\bclarif(?:y|ied|ication)|\bmeans\b|\brefers?\s+to\b|\bit\s+is\s+(?:understood|to\s+be\s+noted)|\bunderstanding\s+is\s+correct\b")
_EMPTY = re.compile(r"(?i)^[\W_]*(?:nil|n\.?\s?a\.?|none|no\s+comments?)?[\W_]*$")


def share(a: Any, b: Any) -> float:
    x, y = _content(a), _content(b)
    return len(x & y) / len(x) if x else 0.0


def _in(value: Any, text: str) -> float:
    """How much of the value the text holds; a date in any notation."""
    from .validate import dates_in  # noqa: PLC0415 - the one shared date parser

    ds = dates_in(value)
    if ds:
        return 1.0 if set(ds) <= set(dates_in(text)) else 0.0
    return share(value, text)


def reply_verdict(reply: Any, before: Any = "", after: Any = "") -> str:
    """What the authority's reply does to the tender: 'yes' it changes it, 'no' it does not, 'unclear' it cannot be told."""
    text = re.sub(r"\s+", " ", str(reply or "")).strip()
    if _EMPTY.match(text):
        return "no"
    sets = bool(_SETS.search(text))
    if _KEEPS.search(text) and not sets:  # a longer reply that prints new text and says 'as per the terms ...' in passing is for a person
        return "unclear" if after and len(text.split()) >= 12 and _in(after, text) >= 0.8 and share(after, before) < 1 else "no"
    if sets or _ACCEPTS.search(text):
        return "yes"
    if _CLARIFIES.search(text):  # 'It is clarified that <the new text>': kept in the list for a person, applied to nothing
        return "unclear" if after and _in(after, text) >= 0.8 and share(after, before) < 1 else "no"
    new = numbers(after) - numbers(before)
    if after and _in(after, text) >= 0.8 and (new <= numbers(text) or _in(after, text) == 1.0) and share(after, before) < 1:
        return "yes"  # the reply prints the new clause itself
    return "unclear"


def _header(cells: list[str]) -> tuple[int | None, int | None] | None:
    """(query column, reply column) of a header row."""
    if any(len(c) > 90 for c in cells) or sum(bool(c) for c in cells) < 2:
        return None
    q = next((i for i, c in enumerate(cells) if _QUERY_COLUMN.search(c)), None)
    r = next((i for i in range(len(cells) - 1, -1, -1) if i != q and _REPLY_COLUMN.search(cells[i])), None)
    old = any(_OLD_COLUMN.search(c) for i, c in enumerate(cells) if i != r)
    return (q, r) if r is not None and (q is not None or old) else None


def _reply_cell(cells: list[str], header: list[str] | None) -> tuple[str | None, bool]:
    """(the authority's reply, whether the row holds a query). Table readers add empty columns, so the reply is the filled cell
    under the reply heading or, failing that, after the query; '' when nothing follows the query; None when it cannot be told."""
    cols = _header(header) if header else None
    filled = [i for i, c in enumerate(cells) if c.strip()]
    asks = [i for i in filled if _ASKS.search(cells[i]) and not _KEEPS.search(cells[i]) and len(cells[i]) > 15]
    if cols:
        q, r = cols
        if len(cells) == len(header or []):
            return cells[r], q is not None
        if q is not None or asks:  # other column count: what is printed after the query
            at = max(asks) if asks else q
            later = [cells[i] for i in filled if i > (at or 0)]
            return (later[-1] if later else ""), True
        return (cells[filled[-1]] if filled else None), False
    if asks:
        later = [cells[i] for i in filled if i > max(asks)]
        return (later[-1] if later else ""), True
    return (cells[filled[-1]] if len(filled) >= 3 else None), False


def row_verdict(cells: list[str], header: list[str] | None, before: Any, after: Any) -> str:
    """The verdict for a change read from one table row."""
    reply, is_query = _reply_cell(cells, header)
    if reply is None:
        return "yes" if cells and _SETS.search(" ".join(cells)) and not any(_ASKS.search(c) for c in cells) else "unclear"
    if is_query:
        return reply_verdict(reply, before, after)
    if _EMPTY.match(reply) or _KEEPS.search(reply) and not _SETS.search(reply):
        return "no"
    return "yes" if _in(after, reply) >= 0.6 or _SETS.search(reply) or share(after, " ".join(cells)) < 0.3 and _SETS.search(str(after)) else "unclear"


_QA_FILE = re.compile(r"(?i)\bpre-?\s?bid\s+(?:quer|clarif|repl|meeting)|\bquer(?:y|ies)\b[\s\S]{0,400}?\b(?:repl(?:y|ies)|responses?|clarifications?)\b|\bclarifications?\s+sought\b")
_REPLY_MARK = re.compile(r"(?i)\b(?:repl(?:y|ies)|response|answer|clarification|authority(?:['\u2019]s)?\s+(?:reply|response)|ans)\s*(?:by\s+[\w\s]{2,30})?[:\-\u2013]\s*")


def verdict(change: dict, pages: list[dict], rows: list[dict] | None = None) -> str:
    """``rows``: the file's table rows when they are read already (finding tables on a page is slow)."""
    if rows is None:
        from .qa import table_rows  # noqa: PLC0415

        rows = table_rows(pages)
    before, after = str(change.get("before") or ""), str(change.get("after") or "")
    m = re.search(r"\d+", str(change.get("page") or ""))
    page = int(m.group(0)) if m else None
    header: list[str] | None = None
    found: list[tuple[float, list[str], list[str] | None]] = []
    for r in rows:
        if _header(r["cells"]):
            header = r["cells"]
            continue
        text = " ".join(r["cells"])
        a, b = _in(after, text), _in(before, text)
        if a >= 0.75 or b >= 0.75 and len(_content(before)) >= 3:
            found.append((a + b + (0.5 if page == r["page"] else 0), r["cells"], header))
    if found:
        best = max(f[0] for f in found)
        verdicts = {row_verdict(c, h, before, after) for s, c, h in found if s >= best - 0.01}
        return verdicts.pop() if len(verdicts) == 1 else "unclear"
    texts = [re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", str(p.get("text") or ""))) for p in sorted(pages, key=lambda p: p.get("page") != page)]
    qa = bool(_QA_FILE.search(" ".join(texts)[:200_000]))
    words = re.findall(r"[^\W_]+", after)
    for text in texts:
        hit = re.search(r"(?i)(?<![^\W_])" + r"[\W_]+".join(map(re.escape, words)) + r"(?![^\W_])", text) if words else None
        if qa:
            if hit:
                mark = _REPLY_MARK.search(text, hit.end())
                asked = text[max(0, hit.start() - 400):hit.start()]
                last_reply = max((x.end() for x in _REPLY_MARK.finditer(asked)), default=-1)
                if last_reply >= 0 and not re.search(r"(?i)\bquer(?:y|ies)\b|\bquestion\b", asked[last_reply:]):
                    return reply_verdict(asked[last_reply:] + text[hit.start():hit.end() + 80], before, after)  # printed inside a reply
                if mark and mark.start() - hit.end() <= 600:
                    return reply_verdict(re.split(r"(?i)\bquer(?:y|ies)\b", text[mark.end():mark.end() + 260])[0], before, after)
                return "unclear"
        elif hit or _in(after, text) >= 0.9 and (numbers(after) <= numbers(text) or _in(after, text) == 1.0):
            return "yes"
    return "unclear"
