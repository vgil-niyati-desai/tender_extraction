"""Was everything the condition asks really read? A remark for the reviewer on rows that read Meets.

A false Meets nearly always leaves words of the condition that no check read: 'turnover ... FROM IT SERVICES', '50 TECHNICALLY QUALIFIED
employees', 'AND A POSITIVE NET WORTH'. No list of such words is needed. The things asked come from ``qualify_tq.asked.checklist`` (exact
words of the row). For each of them:

1. the phrase is taken out of the condition and the row is decided again by the rules alone. When the decision, its reasons and everything
   it says about what it looked at stay exactly the same, no rule read the phrase. A phrase the company passes easily changes the reason or
   the trace ('>= 5 years') and is read;
2. past work: the judge is not asked again. The phrase counts as read when it stands in a condition that both readings saw on the counted
   projects, or when the code's own part (count, value, period, years, dates, client) changes without it;
3. the finding itself may state the thing as a fixed fact ('registered under the Companies Act'), whatever the condition said;
4. what is still open goes to the judge model once per row: could a company for which all findings are true still fail this phrase? 'No' counts
   only with words of the finding that code looks up, or for a phrase without a figure that asks nothing by itself.

What then remains was asked and not checked. It is a REMARK for the reviewer and never changes the verdict: as a rule it lowered too many
rows that are met (integration/CONDITION_FORMAT.md, section 5). It is the only warning when a second condition of one sentence is lost.
"""
from __future__ import annotations

import copy
import json
import re
from datetime import date
from typing import Any, Callable

from . import patterns as P
from .amounts import read_amounts
from .context import Ctx
from .policy import MEETS

_LIGHT = set("a an the of or and in on for to with by from at as is are be been being was were has have had having it its their this that these those which who such any per etc then also if when should "
             "shall must may will would can could bidder bidders tenderer firm company agency vendor least minimum maximum not less more than valid copy reported possess possessing hold holding maintain submit provide".split()) - {"not"}
_WORDS = re.compile(r"[a-z]+|\d[\d,.]*", re.I)
FINDING_SYSTEM = (
    "A condition of an Indian tender was checked for one company. You get the CONDITION, the FINDINGS (what the check has established as true for this company) and some PHRASES of the condition that no rule "
    "looked at. For each phrase ask: suppose all findings are true; could the company still FAIL the condition because of this phrase?\n"
    "\"fails\": true when the phrase asks for something the findings do not establish: a further condition, or a narrower one. A wider fact never establishes a narrower one: turnover is not turnover from one "
    "kind of service or from one country, employees are not qualified or certified employees, an office or an address is no laboratory, support centre or data centre, one office is not five, an address in a "
    "State is not one in a named town, the age of a company is not years in one trade, one certificate is not two, the value of a contract is not the value of one part of it, an order is not completed work. "
    "Then write in \"example\" one short, realistic way to fail.\n"
    "\"fails\": false when the findings already settle it, also in other words or with a wide margin (then copy the words of the findings that settle it into \"settled_by\"), or when the phrase asks nothing "
    "by itself: who the sentence is about, 'should have', a numbering mark, a heading, a repetition of what another phrase asks, the day of the bid as the day to look at, how or where a paper is handed in "
    "(then \"settled_by\" is null).\n"
    "When in doubt: true. Reply with JSON {\"phrases\": [{\"n\": 1, \"fails\": true|false, \"example\": \"...\"|null, \"settled_by\": \"...\"|null}]}, one entry per phrase.")


def _content(text: str) -> set[str]:
    out = set()
    for w in _WORDS.findall(str(text or "").lower().replace("organiz", "organis").replace("authoriz", "authoris").replace("indian", "india")):
        w = w.strip(".,").replace(",", "")
        if w and (w not in _LIGHT) and (len(w) > 1 or w.isdigit()):
            out.add(w if w[0].isdigit() else re.sub(r"(?<=[a-z]{3})(?:ments?|ations?|ates?|ions?|ing|ed|ies|es|s|y|e)$", "", w))
    return out


_UPPER = re.compile(r"\b(?:not\s+(?:be\s+)?(?:more|older|later|exceed\w*|greater)|at\s*most|maximum|max\.?|below|less\s+than|up\s*to|within|before)\b", re.I)


def _figures_settled(phrase: str, words: str) -> bool:
    """Figures of the phrase are settled only by a figure of the same sort that reaches them (or stays under an upper limit); a law or
    standard by its own number."""
    from .experience import plain_numbers, quoted_amounts

    days = lambda t: {d for m in P.DATE_TOKEN.finditer(t) if (d := P._token_date(m))} | {date.fromisoformat(x) for x in re.findall(r"\b20\d\d-[01]\d-[0-3]\d\b", t)}  # noqa: E731
    asked_day, seen = days(phrase), days(words)
    if re.fullmatch(r"\W*as\s+(?:on|of|at)\s+(?:the\s+)?(?:\d{1,2}(?:st|nd|rd|th)?\s*[-/. ]\s*)?(?:\d{1,2}|[A-Za-z]{3,9})\.?\s*[-/., ]\s*(?:19|20)\d\d\W*", phrase, re.I):
        return True  # only the day a fact is looked at: whether it held then is what the model was asked
    if asked_day:  # 'as on 31.03.2026' is settled by that day, 'on or before' and the like by an earlier one
        return bool(asked_day & seen) or bool(seen) and bool(re.search(r"\b(?:before|not\s+later|by|till|until|up\s*to)\b", phrase, re.I)) and min(seen) <= max(asked_day)
    phrase, words = plain_numbers(phrase), plain_numbers(words)
    asked, have = quoted_amounts([phrase]), quoted_amounts([words])
    upper = bool(_UPPER.search(phrase)) and not re.search(r"\bnot\s+(?:be\s+)?less\s+than\b", phrase, re.I)
    if asked:
        return bool(have) and (min(have) <= max(asked) if upper else max(have) >= max(asked))
    share = r"(\d+(?:\.\d+)?)\s*(?:\(\w+\)\s*)?(times|%|per\s*cent)"
    if of := re.findall(share, phrase, re.I):  # 'twice the value of the bid', '30 % of it': a share of something else is settled only by that share
        return {(float(n), w[:3].lower()) for n, w in of} <= {(float(n), w[:3].lower()) for n, w in re.findall(share, words, re.I)}
    bare = phrase
    for a in reversed(read_amounts(phrase)):
        bare = f"{bare[:a.start]} {bare[a.end:]}"
    rest, got = re.findall(r"\d+(?:\.\d+)?", bare), [float(x) for x in re.findall(r"\d+(?:\.\d+)?", words.replace(",", ""))]
    if not rest:
        return True
    if any(len(x) >= 4 for x in rest):  # a year, an Act, a standard: the number itself
        return all(float(x) in got for x in rest if len(x) >= 4) or bool(re.search(r"\bAct\b", phrase)) and "act" in words.lower()
    return bool(got) and (min(got) <= max(map(float, rest)) if upper else max(got) >= max(map(float, rest)))


_COMMON_SHORT = set("GST GSTIN PAN TAN ISO IEC CMMI RFP NIT EOI LOI LOA INR EMD MSME LLP OEM OSD PSU PSE CBS ERP SLA FAT PAT CIN UDIN ROC MCA THE AND FOR WITH INDIA IT ITES ICT CSP MSP ASP SI JV PF EPF EPFO ESI ESIC ITR UTR".split())


def _names(phrase: str) -> set[str]:
    """Places, bodies and standards a phrase names: an abbreviation ('NASSCOM', 'NABCB') or a single capitalised word after 'in', 'with',
    'by' ('in Bihar', 'recognised by Meity'); words that only begin a title ('Main Bidder') are none."""
    text = phrase or ""
    out = [w for w in re.findall(r"\b[A-Z]{3,}\b", text) if w not in _COMMON_SHORT]
    out += re.findall(r"\b(?:in|at|near|with|by|from|within)\s+(?:the\s+)?(?:(?:State|city|town|district|UT)\s+of\s+)?([A-Z][a-z]+[A-Z]?[a-z]*)\b(?!\s+[A-Z])", text)
    return {w for w in _content(" ".join(out)) if w not in _content("Goods Services India Indian Government State Central Country Bidder Tender Company Form Annexure Clause Section Year January February March April May June July August "
                                                                     "September October November December")}


def _cut(value: Any, words: str) -> Any:
    """The same field with the phrase taken out of every text it holds, and figures of the phrase out of its numbers."""
    if isinstance(value, str):
        rx = r"\s+".join(re.escape(w) for w in words.split())
        got = re.sub(rf"(?<!\w){rx}(?!\w)", " ", value, flags=re.I)
        return re.sub(r"\s+([.,;:)])", r"\1", re.sub(r"[ \t]+", " ", got)).strip()
    if isinstance(value, dict):
        return {k: _cut(v, words) for k, v in value.items()}
    if isinstance(value, list):
        return [_cut(v, words) for v in value]
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return None if f"{value:g}" in {x.replace(",", "") for x in re.findall(r"\d[\d,.]*\d|\d", words)} else value
    return value


# what stays of a row when a phrase is taken out; ids and settled fields are no text of the condition
_KEEP = {"id", "check_types", "category", "stage", "criterion_fingerprint", "rfp_page", "page"}


def without(crit: dict[str, Any], words: str) -> dict[str, Any]:
    return {k: v if k in _KEEP else _cut(v, words) for k, v in crit.items()}


def _signature(verdict: dict[str, Any], row: str) -> str:
    """Everything the decision says: verdict, parts with their names, reasons, gaps and notes, the papers and facts it used. Of a part's
    name only what the check wrote itself: words it merely copied from ``row``, the whole condition, say nothing about reading them."""
    copied = _content(row)  # the same words for both wordings that are compared; by stem, figures too: '20 certified hackers' becomes '... 20 certified hacker'
    parts = [{k: " ".join(w for w in str(v).split() if _content(w) and not _content(w) <= copied) if k == "part" else v for k, v in p.items() if k in ("part", "verdict", "explanation", "gaps", "fixable", "notes", "needs_review", "formality", "shortfall", "actions")} for p in verdict.get("parts") or []]
    used = sorted(f"{e.get('file_name')} {e.get('page')} {e.get('fact')} {e.get('supports_part')}" for e in verdict.get("evidence") or [])
    return json.dumps([verdict.get("verdict"), verdict.get("basis"), parts, used, verdict.get("actions"), verdict.get("pms_findings")], ensure_ascii=False, default=str)


def _same(a: str, b: str, words: str) -> bool:
    """The same decision; that a label merely repeats the phrase is no sign that it was read."""
    def plain(s: str) -> str:
        return re.sub(r"\W+", " ", _cut(re.sub(r"\\n", " ", s), words)).strip().lower()
    return a == b or plain(a) == plain(b)


class _NoModel:
    enabled = False
    fast_model = judge_model = "none"

    def json_call(self, *a: Any, **k: Any) -> None:
        return None


def _rules_only(ctx: Ctx) -> Ctx:
    twin = copy.copy(ctx)
    twin.llm, twin.replays = _NoModel(), {}
    return twin


def read_by_rules(ctx: Ctx, crit: dict[str, Any], judge: Callable[[Ctx, dict[str, Any]], dict[str, Any]], phrases: list[str]) -> dict[str, str]:
    """{phrase: how} of the phrases a rule reads (without them the rules decide differently, or say something else) or states by itself: the
    decision still says it after it was taken out of the condition ('registered under the Companies Act', 'net worth positive')."""
    if not [t for t in crit.get("_types") or [] if t not in ("similar_experience", "compliance_experience")]:
        return {}  # past work only: read_test.unread asks its own replay
    twin, base, row = _rules_only(ctx), None, str(crit.get("requirement") or "")
    out: dict[str, str] = {}
    for words in phrases:
        if base is None:
            whole = judge(twin, crit)
            if not all(p.get("verdict") == MEETS for p in whole.get("parts") or [] if not p.get("formality")):
                return {}  # the rules do not reach the Meets by themselves here: that they say something else without a phrase means nothing
            base = _signature(whole, row)
        shorter = judge(twin, without(crit, words))
        if not _same(base, _signature(shorter, row), words):
            out[words] = "read by a rule"
        elif _content(words) <= _content(" ".join(findings(shorter, names=True))):
            out[words] = "stated by the check itself"
    return out


def _preferred(text: str, words: str) -> bool:
    from .checks import _PREFERENCE

    spans = [m.span() for m in _PREFERENCE.finditer(text)]
    at = [m.span() for m in re.finditer(r"\s+".join(re.escape(w) for w in words.split()), text, re.I)]
    return bool(at) and all(any(a <= x and y <= b for a, b in spans) for x, y in at)


def findings(verdict: dict[str, Any], names: bool = False) -> list[str]:
    """What the decision states as shown: the reasons of the parts that are met (not their names, which may repeat the condition) and
    the facts read from the papers; and what it lists for the bidder to declare."""
    by_id = {e["id"]: e for e in verdict.get("evidence") or []}
    out = []
    for p in verdict.get("parts") or []:
        if p.get("formality"):
            out.append(f"the bidder declares or arranges: {p.get('part')}: {p.get('explanation')}")
        elif p.get("verdict") == MEETS:
            text = (f"{p.get('part')}: " if names else "") + str(p.get("explanation") or "")
            out += [text] + [str(by_id[i].get("fact") or "") for i in p.get("evidence_ids") or [] if i in by_id]
    return list(dict.fromkeys(" ".join(x.split()) for x in out if x))


def _ask_findings(ctx: Ctx, crit: dict[str, Any], open_: list[dict[str, Any]], said: list[str]) -> None:
    if not open_:
        return
    for a in open_:  # until the model has said something about it: the question was not answered, which is not 'nobody read it'
        a["no_answer"] = True
    if not said or not ctx.llm.enabled:
        return
    told = "\n".join(f"- {x[:700]}" for x in said)[:9000]
    got = ctx.llm.json_call("read_test", FINDING_SYSTEM, f"CONDITION: {str(crit.get('requirement') or '')[:3000]}\n\nFINDINGS:\n{told}\n\nPHRASES:\n"
                            + "\n".join(f"{n}. {a['words']}" + (f"   (the word in '{a['in']}')" if a.get("in") else "") for n, a in enumerate(open_, 1)), max_tokens=110 * len(open_) + 300, section=crit.get("id"),
                            model=ctx.llm.judge_model)  # the fast model leaves twice as many needless phrases (measured)
    plain = re.sub(r"\W+", " ", told).lower()
    for x in (got.get("phrases") if isinstance(got, dict) else None) or []:
        if not isinstance(x, dict) or not str(x.get("n")).isdigit() or not 1 <= int(x["n"]) <= len(open_):
            continue
        a = open_[int(x["n"]) - 1]
        a.pop("no_answer", None)
        if x.get("fails") is not False:
            a["example"] = str(x.get("example") or "")[:200]
            continue
        pieces = [re.sub(r"\W+", " ", w).strip().lower() for w in re.split(r";|\.{2,}|…|\n|\band\b", str(x.get("settled_by") or ""))]
        words = [w for w in pieces if len(w) >= 4]  # often put together from two findings: each piece must stand there
        if words and _names(a["words"]) - _content(told):
            continue  # a place, body or standard the findings never name is not settled, whatever the model says
        if words and not _figures_settled(a["words"], str(x.get("settled_by") or "")):
            continue
        if words and all(w in plain for w in words):
            a["how"] = f"settled by the finding: '{str(x['settled_by'])[:160]}'"
        elif not words and not re.search(r"\d", re.sub(r"^\W*\(?\w{1,3}[).]\W*$", "", a["words"])):  # a figure asks something, a list mark does not
            a["how"] = "asks nothing by itself"
