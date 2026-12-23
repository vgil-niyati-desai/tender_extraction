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


_NUM = r"(?:\d+|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty)"
# 'N years of professional practice or equivalent experience': the years are checked in code over the bidder's work
# (check=code, scope=bidder); the 'or' inside the phrase joins no alternatives of the work
_YEARS_OR_PHRASE = re.compile(r",?\s*(?:\b(?:with|having)\s+)?(?:\ban?\s+)?(?:\bminimum\s+(?:of\s+)?|\bat\s+least\s+)?\b"
                              + _NUM + r"\s*(?:\(\s*\w+\s*\)\s*)?\s+years?['’]?\s+(?:of\s+)?(?:[a-z]+\s+){0,2}?"
                              r"(?:experience|practice)\s+or\s+(?:[a-z]+\s+){0,2}?(?:experience|practice)\b", re.I)
# an option that is itself a number of years ('5 years of professional practice'): such a list is code-checked
_YEARS_OPTION = re.compile(r"^\W*(?:(?:a\s+)?minimum\s+(?:of\s+)?|at\s+least\s+)?" + _NUM + r"\s*(?:\(\s*\w+\s*\)\s*)?\s*"
                           r"\+?\s*years?\b|\byears?['’]?\s+(?:of\s+)?(?:[a-z]+\s+)?(?:experience|practice)\b|"
                           r"\b(?:experience|practice)\s+of\s+(?:at\s+least\s+|minimum\s+)?" + _NUM + r"\s+years?\b", re.I)


def code_checked_list(options: list[str]) -> bool:
    """An 'or' list one of whose options is a number of years ('5 years of professional practice | equivalent
    experience'): it is checked in code (required_years), never an alternative of the work."""
    return any(_YEARS_OPTION.search(str(o)) for o in options or [])


def condition_only(text: str) -> str:
    """The requirement without its proof-document sentences and with non-alternative 'or' removed."""
    sents = re.split(r"(?<=[.;])\s+", text or "")
    keep = [x for x in sents if not (len(_PROOF_LIST.findall(x)) >= 2 or re.match(r"\s*(?:Proof|Evidence|Supporting|"
                                                                                 r"Documents?)\b", x, re.I))]
    if not keep:  # every sentence lists proof documents: the 'or' joins documents, not alternatives of work
        return ""
    out = _MANNER_PHRASE.sub(" ", " ".join(keep))
    out = _YEARS_OR_PHRASE.sub(" ", out)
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
    if got and code_checked_list(got.get("options") or []):
        return None  # 'N years of practice | equivalent experience': code checks the years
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


# ---------------------------------------------------------------- the things a requirement asks, as option lists
# Each list is {phrase, options, mode, scope, source}:
#   mode  'any': one option is enough ('A, B or C'; a slash list 'A / B / C'; 'any of A / B');
#         'all': each option is asked (the tender JOINS them with 'and': 'A, B, C and D');
#   scope 'project': ONE project must show it ('a project comprising A and B', 'one project ... involving',
#         'similar project including ...', '... along with ...');
#         'bidder': the bidder's work as a whole may show it, each item by a different project ('experience in A and
#         B', 'software projects particularly in A, B, C and D').
# A list of activities of one work ('design, development and implementation of ...') is the description of that
# work, not a list of things asked; a list of client kinds joined by 'and' ('Government and PSUs') is no list.

_AND_LIST = re.compile(r"(?P<first>[^,;:()]+?)(?P<rest>(?:,\s*[^,;:()]+?)*),?\s+and\s+(?P<last>[^,;:().]+)", re.I)
_SLASH_ITEM = r"[A-Za-z][\w&.\-]*(?:\s+&\s+[A-Za-z][\w&.\-]*|(?:\s+[A-Za-z][\w&.\-]*){0,2})"  # 'QA & QC', 'Proc. & Inv.': one item each
_SLASH_LIST = re.compile(r"(?P<head>\bany\s+(?:one\s+)?of\s+(?:the\s+)?(?:[a-z]+\s+){0,2}?)?"
                         r"(?P<items>" + _SLASH_ITEM + r"(?:\s*/\s*" + _SLASH_ITEM + r"){1,})", re.I)
_ITEM_TAIL = re.compile(r"\s+(?:to|for|with|in|during|within|over|having|which|that|where|since|from|as|at|under|"
                        r"across|on|by|through|via|each|of|worth|valued|showing|will|shall|should|must|is|are)\b.*$",
                        re.I)
_ITEM_PREP = re.compile(r".*\b(?:for|with|of|to|in|on|by|from|such as|like|including|among|particularly|especially|"
                        r"specifically|namely|viz\.?|i\.e\.?|e\.g\.?|comprising|involving|covering|encompassing|"
                        r"having|consisting\s+of)\s+", re.I)
# an item that starts with one of these words starts the list afresh ('projects, including A, B and C')
_ITEM_LEAD = re.compile(r"^(?:including|includes|such\s+as|like|namely|viz\.?|i\.e\.?|e\.g\.?|particularly|"
                        r"especially|specifically|comprising|involving|covering|with)\s+", re.I)
_EXAMPLES = re.compile(r"\b(?:like|such\s+as|e\.\s?g\.?|for\s+example|for\s+instance|viz\.?)\s*$", re.I)
_ARTICLE = re.compile(r"^(?:the|a|an|its|their|all)\s+", re.I)
_NOT_ITEM = re.compile(r"^(?:any|more|one|other|etc)\b|\b(?:or|and|should|must|shall|will|would|may|can|be|is|are|"
                       r"was|were|has|have|had)\b|[₹]|\bRs\b|\bINR\b|\d{2,}|\b(?:certificates?|memorandum|incorporation|cop(?:y|ies)|documents?|"
                       r"letters?|affidavit|declaration|undertaking\s+of)\b", re.I)
_ACTIVITY = re.compile(r"^(?:design\w*|develop\w*|implement\w*|maint\w*|test\w*|deploy\w*|suppl\w*|install\w*|"
                       r"commission\w*|manag\w*|configur\w*|customi[sz]\w*|operat\w*|o&m|host\w*|support\w*|"
                       r"integrat\w*|roll|out|rollout|roll-?out|plan\w*|analy\w*|execut\w*|go-?live|migrat\w*|"
                       r"train\w*|upgrad\w*|enhanc\w*|monitor\w*|creat\w*|build\w*|buil[dt]|deliver\w*|provid\w*|"
                       r"servic\w*|end-to-end|successful\w*|complet\w*|study|studies|documentation|handover|"
                       r"hand-?holding|warranty|amc|fms|stabili[sz]\w*|modif\w*|redesign\w*|re-?develop\w*|"
                       r"programm\w*|coding|debug\w*|sign-?off|audit\w*|consult\w*|setting|set|up|commissioning)$",
                       re.I)
_CLIENT_ITEM = re.compile(r"\b(?:gov(?:ernmen)?t\.?|psus?|public\s+sector|semi[\s-]*gov\w*|ministr\w*|department\w*|"
                          r"central|state|private|banks?|societ\w*|institut\w*|universit\w*|colleges?|clients?|"
                          r"customers?|organi[sz]ations?|bod(?:y|ies)|undertakings?|companies|company|entit\w*|"
                          r"municipal\w*|corporations?|boards?|authorit\w*|ulbs?|agenc\w*|autonomous|statutory|"
                          r"co-?operative|dccbs?|ucbs?|iim|iit|nit|india|abroad|firms?)\b", re.I)
# ONE project must show the things: 'a / one / single / same project ...', 'project comprising / including /
# involving ...', '... along with / together with / integrated with ...'
_ONE_PROJECT = re.compile(r"\b(?:a|an|one|single|same|each|every)\s+(?:\(\s*\d+\s*\)\s*)?(?:[\w/-]+\s+){0,3}?"
                          r"(?:projects?|works?|assignments?|orders?|contracts?|engagements?|implementations?|"
                          r"installations?|deployments?|solutions?|systems?|applications?|platforms?|portals?|"
                          r"software)\b|"
                          r"\b(?:comprising|compris\w+|including|includ\w+|involving|involv\w+|covering|consisting\s+of|"
                          r"encompassing|(?<!experience\s)(?<!expertise\s)(?:having|with)|along\s+with|together\s+with|integrated\s+with|combined\s+with|"
                          r"as\s+well\s+as)\b", re.I)
# the bidder's work as a whole: 'experience in / of A and B', 'particularly in A, B and C', 'expertise in ...'
_BIDDER_WIDE = re.compile(r"\b(?:experience|expertise|exposure)\s+(?:of|in|on|with)\b|\b(?:particularly|especially|"
                          r"specifically|namely)\b", re.I)
_LIST_STOP = set("the a an of and or in on for to with by from as at any other its their this that".split())
# words that name no particular thing ('Chatbot application' ~ 'Chatbot')
_GENERIC_ITEM = set("application applications system systems software solution solutions development design "
                    "management module modules service services based project projects work works similar".split())


def _clean_item(item: str) -> str:
    return _ARTICLE.sub("", " ".join(item.split()).strip(" .,-/'\""))


def _item_ok(item: str) -> bool:
    return (0 < len(item.split()) <= 6 and bool(re.search(r"[A-Za-z]{2,}", item)) and not _NOT_ITEM.search(item)
            and not _PROOF_LIST.search(item) and not _YEARS_OPTION.search(item))


def _words(item: str) -> list[str]:
    return [w for w in re.findall(r"[A-Za-z&-]+", item) if w.lower() not in _LIST_STOP]


def _activity_only(items: list[str]) -> bool:
    """Activities of one work, not things asked: 'design, development and implementation', 'developing and
    implementing ERP solutions', 'cloud deployment and management' (every item names an activity, and at most one
    item names anything else: the object they share)."""
    words = [[w for w in _words(it) if w.lower() not in _GENERIC_ITEM] or _words(it) for it in items]
    if not all(any(_ACTIVITY.match(w) for w in ws) for ws in words):
        return False
    return sum(1 for ws in words if not all(_ACTIVITY.match(w) for w in ws)) <= 1


def _client_only(items: list[str]) -> bool:
    return all(_CLIENT_ITEM.search(it) for it in items)


def _scope(head: str) -> str:
    """'project' when the words before the list bind the things to ONE project, 'bidder' when they ask the
    bidder's experience in them, else 'project' (today's reading: every attribute of one project)."""
    if _ONE_PROJECT.search(head):
        return "project"
    return "bidder" if _BIDDER_WIDE.search(head) else "project"


def _and_lists(sentence: str) -> list[dict[str, Any]]:
    out = []
    for m in _AND_LIST.finditer(sentence):
        if not m.group("rest") and re.search(r":\s*$", sentence[:m.start()]) and re.match(r"\s*,\s*\w", sentence[m.end():]):
            continue  # 'modules: Financial Accounting and Control, Production Planning, ...': the 'and' stands inside the first item
        raw = [m.group("first")] + [x for x in m.group("rest").split(",")[1:]] + [m.group("last")]
        offsets, pos = [], m.start()
        for r in raw:  # where each raw item starts in the sentence
            pos = sentence.find(r, pos)
            offsets.append(pos)
            pos += len(r)
        k = max([i for i, r in enumerate(raw) if i and _ITEM_LEAD.search(r.strip())], default=0)
        raw, offsets = raw[k:], offsets[k:]
        lead = _ITEM_LEAD.match(raw[0].strip()) if k else None
        first_raw = raw[0].strip()[lead.end():] if lead else raw[0]
        first = _clean_item(_ITEM_PREP.sub("", first_raw))
        items = [first] + [_clean_item(_ITEM_LEAD.sub("", x.strip())) for x in raw[1:-1]] + \
                [_clean_item(_ITEM_TAIL.sub("", raw[-1]))]
        items = [i for i in items if i]
        if len(items) < 2 or not all(_item_ok(i) for i in items):
            continue
        if _activity_only(items) or _client_only(items):
            continue
        start = offsets[0] + max(0, raw[0].find(first)) if first in raw[0] else offsets[0]
        head = sentence[:start]
        if re.search(r"\b(?:between|both)\s*$", head, re.I):
            continue
        end = sentence.find(items[-1], offsets[-1])
        phrase = sentence[start:end + len(items[-1])] if end >= 0 else m.group(0)
        mode = "any" if _EXAMPLES.search(head) else "all"  # 'like A, B and C': examples, one is enough
        out.append({"phrase": _clean_item(phrase), "options": items, "mode": mode, "scope": _scope(head),
                    "source": "rule_and"})
    return out


def _slash_lists(sentence: str) -> list[dict[str, Any]]:
    out = []
    for m in _SLASH_LIST.finditer(sentence):
        parts = [x for x in m.group("items").split("/")]
        items = [_clean_item(_ITEM_PREP.sub("", parts[0]))] + [_clean_item(x) for x in parts[1:-1]] + \
                [_clean_item(_ITEM_TAIL.sub("", parts[-1]))]
        items = [i for i in items if i]
        if m.group("head") is None and len(items) < 3:
            continue  # 'hosting/O&M', 'Work Order/Contract': no list unless three or more, or 'any of'
        if len(items) < 2 or not all(_item_ok(i) and len(i.split()) <= 4 for i in items):
            continue
        if _PROOF_LIST.search(m.group("items")) or _activity_only(items) or \
                any(_CLIENT_ITEM.search(i) for i in items):
            continue  # a slash list of client kinds ('Urban/DCC/State Co-op banks') is the client, not the work
        out.append({"phrase": _clean_item(m.group(0)), "options": items, "mode": "any", "scope": "project",
                    "source": "rule_slash"})
    return out


def joined_lists(text: str) -> list[dict[str, Any]]:
    """The 'and' lists (mode=all) and slash lists (mode=any) of the requirement's conditions, with their scope.
    Deterministic; proof-document sentences, years phrases and activity lists are not lists of things asked."""
    out: list[dict[str, Any]] = []
    for sentence in re.split(r"(?<=[.;])\s+(?![&/])", condition_only(text)):  # 'Proc. & Inv.' is no end of a sentence
        out += _and_lists(sentence) + _slash_lists(sentence)
    return out


def _item_words(s: str) -> set[str]:
    out = set()
    for w in re.findall(r"[a-z0-9]+", (s or "").lower()):
        if len(w) < 2 or w in _LIST_STOP or w in _GENERIC_ITEM:
            continue
        out.add(w[:-3] + "y" if w.endswith("ies") and len(w) > 4 else w[:-1] if w.endswith("s") and len(w) > 3 else w)
    return out


def item_match(item: str, label: str) -> float:
    """How well an option label (the judge's words) names a listed item (0..1): shared distinctive words over the
    smaller side ('web portal design' ~ 'Web portal design/development'; 'Chatbot' !~ 'WhatsApp bot')."""
    a, b = _item_words(item), _item_words(label)
    if not a or not b:  # only generic words ('software solution'): compare them
        a = set(re.findall(r"[a-z0-9]+", item.lower())) - _LIST_STOP
        b = set(re.findall(r"[a-z0-9]+", label.lower())) - _LIST_STOP
    if not a or not b:
        return 0.0
    return len(a & b) / min(len(a), len(b))


def requirement_lists(text: str, alts: dict[str, Any] | None) -> list[dict[str, Any]]:
    """Every option list of the requirement: the 'or' list of split_alternatives first (mode=any, unless it is
    code-checked: 'N years of practice | equivalent experience'), then the joined lists; a joined list that repeats
    an earlier one is dropped."""
    out: list[dict[str, Any]] = []
    legacy = [str(o) for o in (alts or {}).get("options") or [] if str(o).strip()]
    if legacy and not code_checked_list(legacy):
        out.append({"phrase": (alts or {}).get("phrase"), "options": legacy, "mode": "any", "scope": "project",
                    "source": (alts or {}).get("source") or "rule", "primary": True})
    for lst in joined_lists(text):
        if any(sum(max((item_match(i, o) for o in prev["options"]), default=0) >= 0.5 for i in lst["options"]) * 2
               > len(lst["options"]) for prev in out):
            continue
        out.append(lst)
    return out
