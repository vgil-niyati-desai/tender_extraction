"""'A, B, or C' alternatives in an experience requirement.

Deterministic first: a comma list that ends in 'or X' ('educational institutes, colleges, or companies'; 'ERP,
Admission, ..., SSO or other enterprise applications') is split into its items, with the words before the list
trimmed at the last preposition and the words after it trimmed at the next clause word. Only short noun phrases are
accepted. An 'or' the rule cannot place (e.g. 'X or Y' between long phrases) is ambiguous: the LLM is asked to split
it (hybrid mode only). 'and' lists and slashes ('developing/redeveloping') are not alternatives here.

The requirement is met if ANY alternative is met; the judge reports, per project, which alternative it shows.
"""
from __future__ import annotations

import re
from typing import Any

_LIST = re.compile(r"(?P<first>[^,;:()]+?)(?P<rest>(?:,\s*[^,;:()]+?)+),?\s+or\s+(?P<last>[^,;:().]+)")
_PREP = re.compile(r".*\b(?:for|with|of|to|in|by|from|such as|like|including|among)\s+", re.I)
_TAIL = re.compile(r"\s+(?:during|within|in the|over|having|with|for|which|that|where|since|from|as)\b.*$", re.I)


def _short(item: str) -> bool:
    return 0 < len(item.split()) <= 6


def split_rule(text: str) -> dict[str, Any] | None:
    m = _LIST.search(text or "")
    if not m:
        return None
    first = _PREP.sub("", m.group("first")).strip()
    rest = [x.strip() for x in m.group("rest").split(",") if x.strip()]
    last = _TAIL.sub("", m.group("last")).strip()
    options = [first] + rest + [last]
    if len(options) < 2 or not all(_short(o) for o in options):
        return None
    head = text[:m.start("first") + m.group("first").rfind(first)].strip()
    tail = text[m.end("last") - (len(m.group("last")) - len(last)):].strip()
    return {"phrase": text[m.start("first") + m.group("first").rfind(first):m.end("last") -
                           (len(m.group("last")) - len(last))].strip(),
            "options": options, "head": head, "tail": tail, "source": "rule"}


# 'or' that joins no alternatives: '20 or more branches', 'Tier III or higher'
_NOT_ALTERNATIVE_OR = re.compile(r"\bor\s+(?:more|less|above|below|higher|lower|greater|fewer|later|earlier)\b", re.I)
# a sentence that lists the documents to submit as proof: its 'or' is between proof documents, not alternatives of work
_PROOF_LIST = re.compile(r"work\s+orders?|purchase\s+orders?|go-?\s*live\s+certificates?|client\s+(?:references?|"
                         r"certificates?|list)|self-?\s*declaration|confirmation\s+letters?|completion\s+certificates?|"
                         r"\bPOs?\b|\bLOIs?\b|letters?\s+of\s+(?:intent|award)|testimonials?|copies\s+of", re.I)


# 'directly or via an authorised service provider', 'on its own or through a partner', 'directly or as a
# sub-contractor': how the work was done, which is no alternative of the work
_MANNER_PHRASE = re.compile(r",?\s*\b(?:either\s+)?(?:directly|on\s+its\s+own|by\s+itself|itself|independently|in-?house)"
                            r"\s+or\s+(?:indirectly|via|through|as|by|jointly|in\s+(?:a\s+)?(?:consortium|JV))\b"
                            r"[^,.;]{0,60}", re.I)


def condition_only(text: str) -> str:
    """The requirement without its proof-document sentences and with non-alternative 'or' removed."""
    sents = re.split(r"(?<=[.;])\s+", text or "")
    keep = [x for x in sents if not (len(_PROOF_LIST.findall(x)) >= 2 or re.match(r"\s*(?:Proof|Evidence|Supporting|"
                                                                                 r"Documents?)\b", x, re.I))]
    if not keep:  # every sentence lists proof documents: the 'or' joins documents, not alternatives of work
        return ""
    out = _MANNER_PHRASE.sub(" ", " ".join(keep))
    return _NOT_ALTERNATIVE_OR.sub(lambda m: "and " + m.group(0).split(None, 1)[1], out)


# an option that names HOW the work was done, not what or for whom ('directly', 'via an authorised service provider',
# 'on its own or through a partner'): a list of such options covers every case and is no condition
_MANNER = re.compile(r"^\s*(?:either\s+)?(?:directly|indirectly|via\b|through\b|by\s+(?:itself|its\s+own|a\s+partner)|"
                     r"on\s+its\s+own|itself|in-?house|outsourc\w*|own\s+or|jointly|independently|as\s+(?:a\s+)?"
                     r"(?:prime|lead|sub-?contractor|consortium))", re.I)


def _manner_only(options: list[str]) -> bool:
    return bool(options) and all(_MANNER.search(o) for o in options)


def split_alternatives(text: str, llm=None, section: str | None = None) -> dict[str, Any] | None:
    """{phrase, options, head, tail, source: rule|llm} or None (no alternatives). Only the requirement's conditions
    are split: proof-document lists, '20 or more' and options that only name the manner ('directly or via a service
    provider') are not alternatives."""
    got = _split(condition_only(text), llm, section)
    if got and _manner_only(got.get("options") or []):
        return None
    return got


def _split(text: str, llm=None, section: str | None = None) -> dict[str, Any] | None:
    got = split_rule(text)
    if got:
        return got
    if not re.search(r"\bor\b", text or "", re.I):
        return None
    if llm is None or not llm.enabled:
        return {"phrase": None, "options": [], "source": "ambiguous_not_split",
                "note": "the requirement contains 'or' that the rule could not split (no LLM in this mode)"}
    res = llm.json_call(
        "split_alternatives",
        "Does this tender requirement offer ALTERNATIVES joined by 'or' (any one of them satisfies it)? If yes, "
        "return the exact phrase and the alternatives as short noun phrases copied from the text. Ignore 'or' "
        "inside a single modifier (e.g. 'design or redesign' of the same thing). Reply with JSON {\"phrase\": "
        "\"...\" or null, \"options\": [\"...\"]}.", f"Requirement: {text}", max_tokens=300, section=section)
    options = [str(o).strip() for o in (res or {}).get("options") or [] if str(o).strip()]
    phrase = (res or {}).get("phrase")
    if len(options) >= 2 and phrase and str(phrase).lower() in text.lower():
        return {"phrase": str(phrase), "options": options, "source": "llm"}
    return None


def match_option(value: str, options: list[str]) -> str | None:
    v = (value or "").strip().lower()
    for o in options:
        if v == o.lower() or v in o.lower() or o.lower() in v:
            return o
    return None
