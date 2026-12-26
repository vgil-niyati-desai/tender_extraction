"""How two eligibility rows relate: the same condition, another version of it, or a different condition.

The matcher judges a row's ``requirement`` only. A condition folded into another row's ``parts`` is therefore never
judged, so rows are folded only when the folded text adds nothing to judge:

1. ``restates`` (code): the text is contained in the row, or repeats it with no number, standard or negation of its own.
2. ``relate_rows`` (one focused question per batch): for every other new row, which earlier row states the same
   condition, if any -
   * ``same``       -> kept in that row's ``parts`` (display only);
   * ``version``    -> ONE row: the stricter text governs (it becomes ``requirement``); every version is kept in the
                       optional ``variants`` list and ``needs_review`` is set;
   * ``different``  -> its own row.
Rows are never folded on a shared serial number or category alone.

``variants`` (optional row field): [{"text", "page", "file", "quote", "clause", "governs": bool, "difference": str}],
the governing version first. A reader that ignores it still sees the governing text in ``requirement``.
"""
from __future__ import annotations

import concurrent.futures as cf
import copy
import re
from typing import Any

from ..settings import RUBRIC_STRONG_MODEL, Settings
from .gateway import Gateway, GatewayError, parse_json_lenient
from .unanswered import note_gap

RELATE_BATCH = 12
ROW_CHARS = 420
VERSION_FIELDS = ("rfp_sl_no", "requirement", "rfp_page", "source_quote", "clause_text", "source_file", "numeric_rule", "formula",
                  "counting_rules", "updation_rule", "evidence_required", "certifications", "personnel", "equipment")

_NUM = re.compile(r"\d[\d,]*(?:\.\d+)?")
_NEG = re.compile(r"(?i)\b(?:not|no|never|neither|without|prohibited|barred|disallowed)\b")
_STANDARD = re.compile(r"(?i)\b(?:iso(?:\s*/\s*iec)?\s*[-:]?\s*\d{4,5}|soc\s*[-]?\s*[123]\b|pci[\s-]*dss|cmmi?\b|stqc|cert-?in|tier\s*[-]?\s*"
                       r"(?:iv|iii|ii|i|\d)\b|gst(?:in)?\b|pan\b|epf\b|esic?\b|bis\b|cdsco|udyam)")
_FILLER = {"the", "a", "an", "of", "to", "in", "and", "or", "for", "by", "with", "be", "is", "are", "as", "on", "at", "any", "must", "should",
           "shall", "have", "has", "having", "bidder", "bidders", "tenderer", "their", "its", "from", "that", "this", "whether", "copy",
           "copies", "submitted", "submit", "uploaded", "yes", "will", "duly", "signed"}


def flat(s: Any) -> str:
    return re.sub(r"[^a-z0-9₹%.]+", " ", str(s or "").lower().replace(",", "")).strip()


def _content(s: Any) -> set[str]:
    return {w.strip(".") for w in flat(s).split() if len(w.strip(".")) > 1} - _FILLER


def numbers(s: Any) -> set[str]:
    return {m.group(0).replace(",", "").rstrip(".").lstrip("0") or "0" for m in _NUM.finditer(str(s or ""))}


def standards(s: Any) -> set[str]:
    return {re.sub(r"[\s\-:/]+|iec", "", m.group(0).lower()) for m in _STANDARD.finditer(str(s or ""))}


def category(row: dict) -> str:
    c = row.get("category")
    return str(c[0] if isinstance(c, list) and c else c or "").strip().lower()


def is_bid(row: dict) -> bool:
    return str(row.get("stage") or "bid").lower() == "bid" and str(row.get("status") or "active").lower() == "active"


_SUBJECTS = {
    "bidder": re.compile(r"(?i)\b(?:bidders?|tenderers?|vendors?|firm|company|agency|applicants?|contractors?|service\s+provider|system\s+integrator|si|we)\b"),
    "product": re.compile(r"(?i)\b(?:solution|software|system|product|platform|application|module|erp|cbs|portal|model)\b"),
    "oem": re.compile(r"(?i)\b(?:oem|original\s+equipment\s+manufacturer|manufacturer)\b"),
}
_MODAL = re.compile(r"(?i)\b(?:must|shall|should|has|have|is|are|was|were)\b")


# 'Experience in the implementation of ERP in 20 banks', 'Minimum 5 years of experience in ...': what the one who bids has done
_OWN_EXPERIENCE = re.compile(r"(?i)\W*(?:\d[\d.)]*\s+)?(?:(?:must|shall|should)\s+have\s+|having\s+|(?:a\s+)?minimum\s+|at\s*least\s+|prior\s+|past\s+|proven\s+|previous\s+|relevant\s+|\w+\s+(?:\(\w+\)\s+)?years?['\u2019]?\s+(?:of\s+)?)*"
                             r"experience\s+(?:in|of|with|for)\b")


def subject(text: Any) -> str | None:
    """Whose experience or property a sentence states: the last party or thing named before its first verb ('The proposed
    solution should ...' product, 'The bidder should ...' bidder); None when it starts without one."""
    t = re.sub(r"\s+", " ", str(text or "")).strip()
    if _OWN_EXPERIENCE.match(t):
        return "bidder"
    m = _MODAL.search(t)
    if not m or m.start() > 160:
        return None
    named = [(hit.start(), k) for k, rx in _SUBJECTS.items() for hit in [rx.search(t[:m.start()])] if hit]
    return min(named)[1] if named else None


_YEARS_OF_EXPERIENCE = re.compile(r"(?i)\b(?:number\s+of\s+years|years?(?:\s*\(s\))?(?:['\u2019])?\s+(?:of\s+)?(?:\w+\s+){0,2}experience)\b|\bexperience\s+(?:of|for)\s+(?:at\s*least\s+|a\s+minimum\s+(?:of\s+)?|minimum\s+)?(?:\w+\s*)?(?:\(?\d{1,2}\)?\s*)years\b")
_WORKS_DONE = re.compile(r"(?i)\b(?:one|two|three|four|five|\d{1,2})\b\s*(?:\(\w+\)\s*)?(?:\w+\s+){0,3}(?:works?|services?|projects?|orders?|contracts?|implementations?)\b[^.]{0,120}?\b(?:cost\w*|value|worth|not\s+less\s+than)\b")


def years_beside_works(a: str, b: str) -> bool:
    """'Experience for 7 years' and 'three works of a value in the last seven years': how long the bidder has done it, and what it
    has done. A bidder can meet one and miss the other."""
    ya, yb, wa, wb = (bool(rx.search(t)) for rx in (_YEARS_OF_EXPERIENCE, _WORKS_DONE) for t in (a, b))
    return ya and not wa and wb and not yb or yb and not wb and wa and not ya


def other_subject(a: Any, b: Any) -> bool:
    x, y = subject(a), subject(b)
    return x is not None and y is not None and x != y


def split_records(rows: list[dict]) -> list[dict]:
    """'The offered platform should run in 12 hospitals. Minimum 6 years of experience in deploying it in 12 hospitals.' - what the
    product has done and what the bidder has done, each with its number: two conditions, whichever reading joined them."""
    from .harvest import _SENTENCE, first_sentences  # noqa: PLC0415

    out: list[dict] = []
    for r in rows:
        sents = [x.strip() for x in _SENTENCE.split(str(r.get("requirement") or "")) if x and x.strip()]
        who = [subject(x) if re.search(r"\d", x) and re.search(r"(?i)\b(?:experience|implement\w*|install\w*|deploy\w*|running|live|operational|operation|suppl\w+|in\s+use)\b", x) else None for x in sents]
        if not is_bid(r) or r.get("variants") or not {"product", "bidder"} <= set(who) or len(sents) > 6:
            out.append(r)
            continue
        first = who.index(next(w for w in who if w))
        at = next(n for n, w in enumerate(who) if w and w != who[first])  # the other party's record begins here
        out.append(dict(r, requirement=" ".join(sents[:at]), source_quote=first_sentences(sents[0]), split_by_code=True))
        out.append(dict({k: v for k, v in r.items() if k not in ("id", "evidence_required")}, title=("Bidder's own experience" if who[at] == "bidder" else "The product's record"), requirement=" ".join(sents[at:]),
                        source_quote=first_sentences(sents[at]), split_by_code=True))
    return out


def completes(text: str, cut: str) -> bool:
    """The text is the other one with the rest of its sentence: '... two portals' and '... two portals, and one of them shall be in use'."""
    a, b = re.sub(r"\s+", " ", text).strip(), re.sub(r"\s+", " ", cut).strip().rstrip(" .;,")
    return len(b) >= 30 and a.lower().startswith(b.lower()) and 10 <= len(a) - len(b) <= 500 and bool(re.match(r"\s*,?\s*[a-z]", a[len(b):]))


def restates(text: str, row: dict) -> bool:
    """The text adds nothing to judge to the row: contained in it, or nearly all its words are the row's own with no
    number, named standard or negation the row lacks."""
    own = " ".join(str(row.get(k) or "") for k in ("title", "requirement", "source_quote", "evidence_required"))
    a, b = flat(text), flat(own)
    if not a or a in b:
        return True
    if numbers(text) - numbers(own) or standards(text) - standards(own):
        return False
    if category(row) in _EXPERIENCE and (other_subject(text, row.get("requirement")) or years_beside_works(text, str(row.get("requirement") or ""))):
        return False  # the bidder's own experience and the product's record are two things to prove
    if bool(_NEG.search(text)) != bool(_NEG.search(own)):
        return False
    wa, wb = _content(text), _content(own)
    if len(wa) < 3:
        return False
    # every word of its own must be a proof word or a variant of a word of the row: ONE new word (a State's name, 'average') can
    # be another condition
    for w in wa - wb - _PROOF:
        if not any(w[:5] == x[:5] and abs(len(w) - len(x)) <= 3 for x in wb if len(x) >= 5 and len(w) >= 5):
            return False
    return True


_PROOF = {"certificate", "certificates", "certified", "documents", "document", "documentary", "evidence", "proof", "attached", "enclosed", "enclose",
          "attach", "relevant", "details", "along", "bid", "tender", "same", "also", "if", "may", "please", "mandatory", "following", "self", "attested",
          "main", "etc", "all", "above", "below", "mentioned", "per", "which", "it", "he", "they", "possess", "provide", "furnish", "required"}
# a limit to one State ('registered in Kerala', 'office within the State of Bihar'), not an address in a page header
_STATES = re.compile(r"(?i)\b(?:in|within|from|across|throughout)\s+(?:the\s+)?(?:state\s+of\s+)?(andhra\s+pradesh|arunachal|assam|bihar|chhattisgarh|goa|gujarat|haryana|"
                     r"himachal|jharkhand|karnataka|kerala|madhya\s+pradesh|maharashtra|manipur|meghalaya|mizoram|nagaland|odisha|punjab|rajasthan|"
                     r"sikkim|tamil\s*nadu|telangana|tripura|uttar\s+pradesh|uttarakhand|west\s+bengal|delhi)\b")
_AVERAGE = re.compile(r"(?i)\baverage\b")
_ANY_YEAR = re.compile(r"(?i)\b(?:any|either)\s*(?:one|1|single)?\s+(?:of\s+the\s+|financial\s+)*(?:last\s+)?(?:\w+\s+)?(?:financial\s+)?years?\b|\bin\s+any\s*(?:one|1)\b")
_FORBIDS = re.compile(r"(?i)\bnot\s+(?:be\s+)?(?:\w+\s+)?(?:allowed|permitted|permissible|accepted|entertained)|\bno\s+(?:consorti|joint)")


def places(s: Any) -> set[str]:
    return {re.sub(r"\s+", " ", m.group(1).lower()) for m in _STATES.finditer(str(s or ""))}


def harder(a: str, b: str) -> str | None:
    """'a' / 'b' when code can tell which text is harder to satisfy, else None: forbidden over allowed, one State over
    anywhere, an average over any one year."""
    if bool(_FORBIDS.search(a)) != bool(_FORBIDS.search(b)):
        return "a" if _FORBIDS.search(a) else "b"
    if bool(places(a)) != bool(places(b)):
        return "a" if places(a) else "b"
    for x, y, name in ((a, b, "a"), (b, a, "b")):
        if _AVERAGE.search(x) and not _ANY_YEAR.search(x) and _ANY_YEAR.search(y) and not _AVERAGE.search(y):
            return name
    return None


_QUANTITIES = {
    "money": re.compile(r"(?i)(?:rs\.?|inr|\u20b9)\s*\d|\d\s*(?:crores?|cr\b|lakhs?|lacs?)"),
    "percent": re.compile(r"(?i)\d\s*(?:%|per\s?cent|percent)"),
    "time": re.compile(r"(?i)(?:\d|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|twelve))\s*\)?\s*(?:\w+\s+){0,2}?(?:years?|yrs?|months?|days?)\b"),
    "count": re.compile(r"(?i)(?:\d|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|twenty|fifty|hundred))\s*\)?\s*(?:[\w-]+\s+){0,3}?"
                        r"(?:projects?|works?|clients?|customers?|banks?|branches|employees|professionals|users|installations|orders|members|sites)\b"),
}


def quantities(s: Any) -> set[str]:
    """The kinds of measured threshold a text states (money, percent, a period, a count of things)."""
    return {k for k, rx in _QUANTITIES.items() if rx.search(str(s or ""))}


RELATE_SYSTEM = "You compare conditions of one public tender and say which of them are the same. Return strict JSON only."
RELATE_RULES = (
    "Above are eligibility conditions taken from different places of ONE tender (tender text, annexures, forms, checklist, "
    "portal page). A bidder will be judged on every row separately, so a row may only be folded into another row when "
    "nothing is lost. For each row number asked below, compare it with every EARLIER row (a lower number) and answer:\n"
    "- same: an earlier row already states this condition completely - same subject, same values, or the row only repeats "
    "it, names the documents / form that prove it, or leaves blanks to fill in for it. Also same: a summary row whose "
    "conditions are all in several earlier rows (give the closest), and how the bid security is paid when a bid-security row exists.\n"
    "- version: an earlier row is about the SAME condition (same subject and same kind of proof) but states it "
    "differently: another amount, count, period, date, place, list of allowed entities or certificates, or the opposite "
    "rule (allowed / not allowed). Give in `stricter` the number of the row that is harder to satisfy (an "
    "average or every year is harder than any one year, one State harder than anywhere in India, a longer list of things all needed is "
    "harder, not allowed is harder than allowed), and in "
    "`difference` the two values in at most 12 words, no reasoning.\n"
    "- different: everything else. Two conditions a bidder must prove separately are different even when they share many "
    "words: another certificate or standard, another kind of experience or past project, projects or clients of another description, "
    "staff and turnover, an undertaking about another subject. Also different: each row has a condition the other lacks.\n"
    "The same serial number in two files means nothing. When unsure between same and version, answer version; when unsure "
    "between version and different, answer different.\n"
    "Return compact JSON with an entry only for the rows asked that are same or version (a row left out is different): "
    '{"rows": [{"n": <row asked>, "relation": "same", "of": <earlier row number>}, {"n": <row asked>, "relation": "version", '
    '"of": <earlier row number>, "stricter": <row number>, "difference": "..."}]}\n'
)


def _one_line(row: dict, n: int) -> str:
    req = re.sub(r"\s+", " ", str(row.get("requirement") or row.get("source_quote") or "")).strip()
    return f"{n}. [{row.get('rfp_page') or '?'} | {row.get('rfp_sl_no') or '-'}] {row.get('title') or ''}: {req[:ROW_CHARS]}"


def full_text(row: dict) -> str:
    return " ".join(str(row.get(k) or "") for k in ("title", "requirement", "source_quote", "evidence_required"))


def ask_relations(rows: list[dict], ask: list[int], gw: Gateway, model: str = RUBRIC_STRONG_MODEL) -> dict[int, dict]:
    """{index: {"relation", "of" (index), "stricter" (index), "difference"}} for the rows asked (indexes into rows)."""
    listing = "ROWS\n" + "\n".join(_one_line(r, k + 1) for k, r in enumerate(rows))
    batches = [ask[i:i + RELATE_BATCH] for i in range(0, len(ask), RELATE_BATCH)]

    def run(batch: list[int], retry: bool = True) -> dict[int, dict]:
        user = f"{listing}\n\n{RELATE_RULES}\nROWS ASKED: {', '.join(str(k + 1) for k in batch)}"
        try:
            res = gw.chat(purpose="rubric_relate", section="harvest", model=model, max_tokens=2200, temperature=0.0,
                          think=False, json_mode=True, messages=[{"role": "system", "content": RELATE_SYSTEM},
                                                                 {"role": "user", "content": user}])
            ans = parse_json_lenient(res.content) if res.finish_reason != "length" else {}
        except (GatewayError, ValueError):
            ans = {}
        if not isinstance(ans.get("rows"), list):  # cut off (a rambling difference) or not JSON: once more in two halves
            if not retry:
                note_gap(gw, "rubric_relate", len(batch))
                return {}
            half = (len(batch) + 1) // 2
            return {**run(batch[:half], False), **(run(batch[half:], False) if batch[half:] else {})}
        out: dict[int, dict] = {k: {"relation": "different", "of": None, "stricter": None, "difference": ""} for k in batch}
        for x in ans["rows"]:
            if not isinstance(x, dict):
                continue
            n, of, st = (_int(x.get(k)) for k in ("n", "of", "stricter"))
            rel = str(x.get("relation") or "").strip().lower()
            if n is None or n - 1 not in batch or rel not in ("same", "version", "different"):
                continue
            if rel != "different" and (of is None or not 1 <= of < n):
                rel = "different"  # no earlier row named: nothing to fold into
            out[n - 1] = {"relation": rel, "of": of - 1 if of and rel != "different" else None,
                          "stricter": st - 1 if st is not None and st in (n, of) else None, "difference": str(x.get("difference") or "").strip()[:240]}
        return out

    answers: dict[int, dict] = {}
    with cf.ThreadPoolExecutor(4) as ex:
        for got in ex.map(run, batches):
            answers.update(got)
    return answers


def _int(v: Any) -> int | None:
    m = re.fullmatch(r"\s*(?:row\s*)?(\d+)\s*", str(v if v is not None else ""), re.I)
    return int(m.group(1)) if m else None


def _file_page(row: dict) -> tuple[str, str]:
    ref = str(row.get("rfp_page") or "")
    m = re.match(r"(?s)(.*?)\s*(p\.\s*\d+(?:\s*[-–]\s*\d+)?)\s*$", ref)
    return (str(row.get("source_file") or (m.group(1) if m else "")).strip(), (m.group(2) if m else ref).strip())


def as_variant(row: dict, governs: bool, difference: str) -> dict:
    file, page = _file_page(row)
    return {"text": str(row.get("requirement") or row.get("source_quote") or "").strip(), "page": page, "file": file,
            "quote": str(row.get("source_quote") or "").strip(), "clause": row.get("rfp_sl_no"), "governs": governs,
            "difference": difference}


def fold_same(into: dict, row: dict) -> None:
    """A restatement: shown with the row, adds only the structured fields the row lacks."""
    req = str(row.get("requirement") or "").strip()
    if req and flat(req) not in flat(into.get("requirement")) and not any(
            flat(req) == flat(p.get("requirement")) for p in into.get("parts") or [] if isinstance(p, dict)):
        into.setdefault("parts", []).append({"title": row.get("title"), "rfp_sl_no": row.get("rfp_sl_no"), "requirement": req,
                                             "rfp_page": row.get("rfp_page")})
    for v in row.get("variants") or []:  # versions already known to the folded row stay versions
        add_variant(into, v)
    for k in ("category", "applies_to_bidder_type", "applies_to_lot", "applies_if", "personnel", "equipment", "certifications",
              "numeric_rule", "formula", "counting_rules", "updation_rule", "clause_text"):
        if into.get(k) in (None, "", [], {}) and row.get(k) not in (None, "", [], {}):
            into[k] = row[k]


def add_variant(into: dict, variant: dict) -> None:
    have = into.setdefault("variants", [as_variant(into, True, "")])
    if not any(flat(v.get("text")) == flat(variant.get("text")) for v in have):
        have.append({**variant, "governs": False})
    if len(have) < 2:
        into.pop("variants", None)


def fold_version(into: dict, row: dict, row_is_stricter: bool, difference: str) -> None:
    """Two versions of one requirement: one row, the stricter text governs, both are quoted, a person decides."""
    if row_is_stricter:
        old = {k: into.get(k) for k in VERSION_FIELDS}
        earlier = [v for v in into.get("variants") or [] if not v.get("governs")]
        into["variants"] = [as_variant(row, True, difference), as_variant({**into, **old}, False, difference)] + earlier
        for k in VERSION_FIELDS:  # values of the version that does not govern never stay on the row
            if row.get(k) not in (None, "", [], {}):
                into[k] = row[k]
            elif k not in ("rfp_sl_no", "evidence_required"):
                into.pop(k, None)
    else:
        add_variant(into, as_variant(row, False, difference))
        if into.get("variants") and not into["variants"][0].get("difference"):
            into["variants"][0]["difference"] = difference
    if into.get("variants"):
        into["needs_review"] = True
        note = "the tender states this requirement in different versions; the stricter one governs here"
        reasons = into.setdefault("review_reasons", [])
        if note not in reasons:
            reasons.append(note)
    if not is_bid(into) and is_bid(row):
        into["stage"] = "bid"


_PAPER = re.compile(r"(?i)\b(?:certificates?|statements?|cop(?:y|ies)|work\s*orders?|purchase\s*orders?|proof|reports?|balance\s+sheets?|returns?|documents?|evidence)\b")


def proof_only(row: dict) -> bool:
    """A line of a document list ('Audited Financial Statement of 3 years'): names papers, asks no value."""
    req = str(row.get("requirement") or "")
    return bool(_PAPER.search(req)) and not _ASKS.search(req) and not quantities(req) & {"money", "percent", "count"} and not places(req)


_GOVT_CLIENT = re.compile(r"(?i)\b(?:psus?|public\s+sector|(?:central|state)\s*(?:/|and|or|,)?\s*(?:\w+\s+)?gov(?:t|ernment)\w*|government\s+(?:organi|department|bod))")
_EXPERIENCE = frozenset({"experience_similar_works", "technical_capacity"})


# facts about the bidder's past that 'not blacklisted' does not cover: each is proved, or broken, on its own
_FACT_KINDS = (re.compile(r"(?i)\blitigations?\b|\blegal\b[^.;]{0,30}\b(?:actions?|proceedings?|cases?)\b|\b(?:actions?|proceedings?|cases?|suits?)\b[^.;]{0,40}\b(?:pending|initiated|instituted)\b"),
               re.compile(r"(?i)\bconvict\w*|\bcriminal\b"), re.compile(r"(?i)\binsolven\w*|\bbankrupt\w*|\bliquidation\b|\bwinding[-\s]up\b"),
               re.compile(r"(?i)\bcorrupt\w*|\bfraudulent\b|\bcoerci\w+|\bcollusi\w+|\bcanvass\w*|\binfluenc\w*|\bbrib\w+|\b(?:prohibited|undesirable|restrictive)\s+practices?\b"),
               re.compile(r"(?i)\bconsultants?\b[^.;]{0,120}\b(?:prepar\w*|design\w*|specification\w*|tender|bid|project)\b"),
               # one by one: 'not disqualified for poor performance' says nothing about a work it abandoned
               re.compile(r"(?i)\b(?:poor|unsatisfactory)\s+(?:past\s+)?(?:performance|record)\b|\bnon-?\s?performance\b|\bpenali[sz]ed\b"),
               re.compile(r"(?i)\babandon\w*|\brescind\w*|\bterminated\b|\bincomplete\b|\bnot\s+(?:properly\s+)?complet"),
               re.compile(r"(?i)\b(?:withdrawn|withdrew|backed\s+out|resiled)\b"))


def adds_something(text: str, others: str, into: str | None = None) -> bool:
    """The text holds a rule (a prohibition, one bid per bidder, the size of a consortium) that the row it would be folded
    into lacks, or a named standard or an amount that none of the other rows states."""
    from .harvest import _JV_SIZE, _ONE_BID, _PARTY_REJECTED  # noqa: PLC0415

    target = others if into is None else into
    if any(rx.search(text) and not rx.search(target) for rx in (_FORBIDS, _JV_SIZE, _ONE_BID, _PARTY_REJECTED)):
        return True
    if any(rx.search(text) and not rx.search(target) for rx in _FACT_KINDS):
        return True
    if standards(text) - standards(others):
        return True
    money = {m.group(0) for m in re.finditer(r"\d+(?:\.\d+)?(?=\s*(?:crore|cr\b|lakh|lac|%|per\s?cent))", text.lower().replace(",", ""))}
    return bool(money - set(re.findall(r"\d+(?:\.\d+)?", others.lower().replace(",", ""))))


def other_project(a: str, b: str) -> bool:
    """Two experience conditions that differ in at least two of: how many, how much, over how long, for whom - two projects
    to prove, not two versions of one."""
    def values(t: str) -> dict[str, set[str]]:
        t = str(t)
        out = {k: {n for m in rx.finditer(t) for n in re.findall(r"\d+(?:\.\d+)?|\b(?:one|two|three|four|five|six|seven|eight|nine|ten|twenty)\b", m.group(0).lower())}
               for k, rx in _QUANTITIES.items()}
        out["client"] = {"govt"} if _GOVT_CLIENT.search(t) else set()
        return out
    x, y = values(a), values(b)
    return sum(1 for k in x if x[k] != y[k] and not (x[k] and y[k] and x[k] & y[k])) >= 2


_PAPERS = re.compile(r"(?i)\b(?:submit|provide|furnish|upload|enclose|attach|produce)\w*\b[^.;]{0,60}\b(?:documentary\s+(?:proof|evidence)|documents?|proofs?|cop(?:y|ies))\b")


def asks_for_papers(row: dict) -> bool:
    """'The bidder must submit proof of incorporation, turnover, PAN ...': names the proof of conditions stated elsewhere."""
    req = str(row.get("requirement") or "")
    return bool(_PAPERS.search(req[:260])) and not quantities(req) & {"money", "percent", "count"}


_MEMBERS = re.compile(r"(?i)\b(?:lead|other|each|every|all|any\s+one|individual)\s+(?:consortium\s+|jv\s+)?(?:members?|partners?)\b|\b(?:members?|partners?)\s+of\s+(?:the|a|any)\s+(?:consorti\w+|jv|joint\s+venture)\b")


def shared_among_members(text: str, into: str) -> bool:
    """'Certifications shall be held by the lead member' beside 'the bidder shall hold ISO 9001': how the members of a consortium
    share a condition is a rule of its own, never a restatement of the condition."""
    return bool(_MEMBERS.search(text)) and not _MEMBERS.search(into)


def _matter(text: Any) -> set[str]:
    """The words that say what a condition is about: without its numbers and 'not less than', which two thresholds share by chance."""
    return {w for w in _content(text) if not re.search(r"\d", w)} - {"not", "less", "least", "more", "than", "minimum", "maximum", "bidder", "bidders", "shall", "must", "should"}


# matters a tender states once and repeats in other words: two texts on one of them are versions of each other however they are worded
_ONE_MATTER = {
    "debarment": re.compile(r"(?i)\b(?:black-?\s?list|back\s+listed|debar|banned|ineligib)"),
    "partners": re.compile(r"(?i)\b(?:consorti|joint\s+venture|jv\b)"),
    "turnover": re.compile(r"(?i)\b(?:turnover|(?:overall|total|annual)\s+revenue)\b"),
    "net worth": re.compile(r"(?i)\bnet\s*-?\s*worth\b"),
    "legal form": re.compile(r"(?i)\b(?:companies\s+act|partnerships?|llps?|limited\s+compan(?:y|ies)|legal\s+entity|proprietor\w*)\b"),
    "office": re.compile(r"(?i)\b(?:local|branch|project|own|liaison|registered|regional)\s+(?:\w+\s+)?offices?\b|\boffices?\b[^.;]{0,40}\b(?:in|at|within)\b"),
}


def _stems(text: str) -> set[str]:
    return {re.sub(r"(?:ing|ed|es|s|ation|ions?)$", "", w)[:7] for w in _content(text) if not re.fullmatch(r"[\d.%]+", w)}


def same_matter(a: str, b: str) -> bool:
    """Whether two texts can be versions of one condition: they share a good part of their words, or are about a matter a tender
    has only one condition on. 'Certified by the payments body, with a direct line' is no version of 'integrated in five banks'."""
    x, y = _stems(a), _stems(b)
    if len(x & y) >= 0.35 * max(1, min(len(x), len(y))):
        return True
    head = 220  # what the text is about stands at its beginning: 'keep the papers secret ... or be blacklisted' is not about debarment
    return any(rx.search(a[:head]) and rx.search(b[:head]) for rx in _ONE_MATTER.values())


_NUMBER = r"(?:\d[\d,]*(?:\.\d+)?|one|two|three|four|five|six|seven|eight|nine|ten)"
_THRESHOLD = re.compile(rf"(?i)\b(?:at\s*least|minimum(?:\s+of)?|min\.?|not\s+less\s+than|not\s+fewer\s+than|more\s+than|over|above)\s+(?:of\s+)?(?:rs\.?\s*|inr\s*|\u20b9\s*)?({_NUMBER})\+?\s*(?:\(\s*\w+\s*\)\s*)?((?:[\w%/-]+\s+){{0,3}}[\w%/-]+)?")


def _measured(words: str) -> set[str]:
    """What a number counts: money, a share, years - or the things named after it."""
    w = words.lower()
    if re.match(r"(?:crores?|cr\b|lakhs?|lacs?|millions?)", w):
        return {"money"}
    if re.match(r"(?:%|per\s?cent)", w):
        return {"share"}
    if re.search(r"^(?:[\w%/-]+\s+){0,3}(?:years?|yrs?|months?|days?)\b", w):
        return {"time"}
    return {re.sub(r"(?:ies|es|s|ing|ed)$", "", x)[:6] for x in re.findall(r"[a-z]{3,}", w)} - {"differ", "simila", "such", "the", "and", "with", "any", "each", "bidder", "urban", "suc", "valid", "their", "its", "for", "from"}


def hidden_thresholds(loser: str, governing: str) -> list[str]:
    """The thresholds of a text that would be hidden behind another one without a value for the same thing: 'at least 3 data centres in
    at least 2 zones' behind 'the sites are in different zones'. Another value for the same thing (5 crore, 10 crore) is a version."""
    counted = [_measured(m.group(1)) for m in re.finditer(rf"(?i)(?<![\w.]){_NUMBER}\+?\s*(?:\(\s*\w+\s*\)\s*)?((?:[\w%/-]+\s+){{0,4}}[\w%/-]+)", governing)]
    if re.search(r"(?i)(?:rs\.?|inr|\u20b9)\s*\d", governing):
        counted.append({"money"})
    out = []
    for m in _THRESHOLD.finditer(loser):
        of_years = re.match(r"(?i)\s*(?:out\s+)?of\s+(?:the\s+|these\s+|last\s+|past\s+)*(?:\w+\s+){0,3}?years?\b", loser[m.end(1):])  # 'in at least two of the last three years'
        what = {"money"} if re.search(r"(?i)(?:rs\.?|inr|\u20b9)\s*\d", m.group(0)) else {"time"} if of_years else _measured(m.group(2) or "")
        if what and not any(what & c for c in counted):
            out.append(re.sub(r"\s+", " ", m.group(0)).strip())
    return out


_CHOICE = re.compile(r"(?i)\bor\b|\bany\s+(?:one|of)\b|\bequivalent\b|\w\s*/\s*(?:iso|cmmi?|soc|pci)")


def _certificates(text: str) -> set[str]:
    """The certificates a text names, without tiers and tax numbers (two tiers for one data centre are versions)."""
    return {x for x in standards(text) if not re.match(r"tier|gst|pan|epf|esi", x)}


def vanishing_thresholds(text: str, into: str, others: str) -> list[str]:
    """The thresholds that would be gone if the text were folded: not in the row it goes into, and in no other row with the same number
    for the same thing. '51% of the team' is not kept by '51% of the work' elsewhere."""
    out = []
    for phrase in hidden_thresholds(text, into):
        number = re.search(rf"(?i){_NUMBER}", re.sub(r"(?i)^\D*?(?=\d)", "", phrase)) or re.search(rf"(?i)\b{_NUMBER}\b", phrase)
        at = re.sub(r"\s+", " ", text).find(phrase)
        what = _stems(re.sub(r"\s+", " ", text)[at + (number.end() if number else 0):at + len(phrase) + 50]) if at >= 0 else set()
        kept = number and any(what & _stems(m.group(1)) for m in re.finditer(rf"(?i)(?<![\d.]){re.escape(number.group(0))}(?![\d])(.{{0,90}})", re.sub(r"\s+", " ", others)))
        if not kept:
            out.append(phrase)
    return out


_MAKER = re.compile(r"(?i)^\W*(?:\d{1,3}\W+)?(?:the\s+|each\s+|every\s+)?(?:proposed\s+|respective\s+)?(?:oems?|original\s+equipment\s+manufacturers?|manufacturers?)\b(?!\s*(?:/|or\b|and\b))")
_RECORD_WORD = re.compile(r"(?i)\b(?:black-?\s?list|debar|ineligib|bann(?:ed|ing))")


def settle(row: dict, into: dict, relation: str, row_stricter: bool, difference: str, others: str | None = None) -> tuple[str, bool, str]:
    """The model's answer about ``row`` against ``into``, corrected by what code can tell:
    - 'same', but limited to one State the other text does not name -> a version;
    - 'version', but a mere list of papers or two words ('Not permitted.') -> the same;
    - 'same', but an amount or share of its own on another matter with hardly a word in common -> different;
    - 'same', but it says how the members of a consortium share a condition the other states for the bidder -> different;
    - 'version', but a threshold of the text that would not govern has no counterpart in the governing one -> different rows;
    - 'version', but hardly a word in common on a matter that can have several conditions -> different rows;
    - 'version', but the two name different certificates -> different rows;
    - which version is harder: code's answer (``harder``) before the model's;
    - 'version', but the text that would govern lacks a kind of threshold only the other states -> different rows."""
    req, other = str(row.get("requirement") or ""), str(into.get("requirement") or "")
    if relation == "same" and category(row) == category(into) and places(req) - places(other) \
            and len(_content(req) & _content(other)) >= 0.6 * len(_content(other)):
        relation, difference = "version", "limited to " + ", ".join(sorted(places(req))).title()
    if relation == "same" and is_bid(row) and shared_among_members(req, full_text(into)):
        return "different", False, difference
    # nor another version of it (two rules about consortia can be): the rule for a consortium would govern, and the bidder's own condition would not be judged
    both = [category(x) == "jv_consortium" for x in (row, into)]
    if relation == "version" and not all(both) and (any(both) or shared_among_members(req, other) or shared_among_members(other, req)):
        return "different", False, difference
    own = _matter(req)
    if relation == "same" and is_bid(row) and category(row) != category(into) and quantities(req) & {"money", "percent", "count"} \
            and own and len(own & _matter(f"{into.get('title') or ''} {full_text(into)}")) < 0.34 * len(own):
        return "different", False, difference  # its own threshold on another matter: '51 % of the team' is not '51 % of the work'
    if relation == "same" and is_bid(row) and adds_something(req, others if others is not None else full_text(into), full_text(into)):
        relation = "different"
    if relation != "different" and category(row) in _EXPERIENCE and category(into) in _EXPERIENCE and (other_subject(req, other) or years_beside_works(req, other)):
        return "different", False, difference
    if relation != "different" and is_bid(row) and bool(_MAKER.match(req)) != bool(_MAKER.match(other)) and _RECORD_WORD.search(req) and _RECORD_WORD.search(other):
        return "different", False, difference  # the maker's own record is no other wording of the bidder's
    named, others_named = (_certificates(t) for t in (req, other))
    if relation != "different" and is_bid(row) and not proof_only(row) and not (asks_for_papers(row) and not asks_for_papers(into)) and named and others_named and named != others_named and not (named < others_named and not _CHOICE.search(other)) and category(row) in ("certification", "product_certification", "other"):
        return "different", False, difference  # 'ISO 27001 is mandatory' is no version of 'ISO 9001 / ISO 27001 / CMMI or equivalent': each is judged by what it names
    if relation == "same" and is_bid(row) and not proof_only(row) and vanishing_thresholds(req, full_text(into), others or ""):
        return "different", False, difference
    if relation != "version":
        return relation, False, difference
    if is_bid(row) and not proof_only(row) and not (asks_for_papers(row) and not asks_for_papers(into)) and len(_content(req)) >= 4 and not same_matter(req, other):
        return "different", False, difference
    if category(row) in _EXPERIENCE and category(into) in _EXPERIENCE and other_project(req, other):
        return "different", False, difference
    if proof_only(row) or asks_for_papers(row) and not asks_for_papers(into) or len(_content(req)) < 4 and not numbers(req):
        return "same", False, ""
    h = harder(req, other)
    row_stricter = h == "a" if h else row_stricter
    governing, loser = (req, other) if row_stricter else (other, req)
    if quantities(loser) - quantities(governing) or hidden_thresholds(loser, governing):
        return "different", False, difference
    return "version", row_stricter, difference


# 'the project for a Government client shall be of the lead member'
_OF_THE_LEAD = re.compile(r"(?i)\b(?:projects?|works?|orders?|contracts?|experience|turnover|certificates?|licen[cs]es?|office)\b[^.;]{0,30}?\b(?:shall|must|should|has\s+to|have\s+to)\s+be\s+"
                          r"(?:of|from|by|held\s+by|executed\s+by|completed\s+by|in\s+the\s+name\s+of)\s+(?:the\s+)?(?:lead|prime|main)\s+(?:member|partner|bidder)\b")


def _rule_kind(text: str) -> str:
    """The rule a text states about who may bid or whose record counts, by name; '' when it states none."""
    from .harvest import _BID_APART, _NOT_ALLOWED, _NOT_COUNTED, _ONE_LEAD, conduct_rule, clean_record  # noqa: PLC0415

    return next((n for n, ok in (("not counted", _NOT_COUNTED.search(text)), ("one lead", _ONE_LEAD.search(text)), ("of the lead", _OF_THE_LEAD.search(text)), ("not allowed", _NOT_ALLOWED.search(text)), ("bid apart", _BID_APART.search(text)),
                                 ("conduct", conduct_rule(text)), ("record", clean_record(text))) if ok), "")


def nothing_lost(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    """The last look at what was folded away. Every step asks whether a text is kept somewhere - and the row that kept it can itself be
    folded by the next step. So at the end: a folded text whose threshold or rule stands in no judged text any more is a row again."""
    judged = [r for r in rows if is_bid(r)]
    texts = [re.sub(r"\s+", " ", str(r.get("requirement") or "")) for r in judged]
    everything = " ".join(texts)
    back: list[dict] = []
    for r in judged:
        for p in list(r.get("parts") or []):
            q = re.sub(r"\s+", " ", str(p.get("requirement") or "")).strip() if isinstance(p, dict) else ""
            if len(q) < 25 or len(q) > 900 or p.get("title") in ("Fact-audit detail", "Value printed in the bid details") or proof_only(dict(r, requirement=q)) or earns_marks({"requirement": q}) or is_form_field({"requirement": q}) or withdrawing_this_bid({"requirement": q}):
                continue
            kind = _rule_kind(q)
            gone = vanishing_thresholds(q, str(r.get("requirement") or ""), everything) or (kind and not any(_rule_kind(t) == kind and (kind in ("not allowed", "bid apart", "one lead") or len(_stems(q) & _stems(t)) >= 0.5 * len(_stems(q))) for t in texts))
            if not gone or any(restates(q, {"requirement": t}) for t in texts):
                continue
            back.append({"title": p.get("title") or q[:70], "requirement": q, "rfp_sl_no": p.get("rfp_sl_no") or r.get("rfp_sl_no"), "rfp_page": p.get("rfp_page") or r.get("rfp_page"), "source_quote": p.get("source_quote") or q[:240],
                         "stage": "bid", "category": r.get("category") or "other", "harvested": True, **({"source_file": r["source_file"]} if r.get("source_file") else {})})
            r["parts"] = [x for x in r["parts"] if x is not p]
            texts.append(q)
            everything += " " + q
    used = {str(r.get("id") or "") for r in rows}
    n = len(rows)
    for b in back:
        while f"PQ-H{n}" in used:
            n += 1
        b["id"] = f"PQ-H{n}"
        used.add(b["id"])
    return rows + back, [{"id": b["id"], "rfp_page": b["rfp_page"], "text": b["requirement"][:160]} for b in back]


def relate_rows(fixed: list[dict], new: list[dict], gw: Gateway, cfg: Settings, model: str = RUBRIC_STRONG_MODEL
                ) -> tuple[list[dict], dict[str, Any]]:
    """The rows with every new row placed: folded as a restatement, kept as another version, or a row of its own."""
    out = [dict(r) for r in fixed]
    stats: dict[str, Any] = {"asked": 0, "restated_by_code": 0, "same": 0, "version": 0, "different": 0, "unanswered": 0, "log": []}
    pending: list[dict] = []
    for r in new:
        cut = next((o for o in out + pending if is_bid(o) and is_bid(r) and completes(str(r.get("requirement") or ""), str(o.get("requirement") or ""))), None)
        if cut is not None:  # the same sentence, read to its end this time
            cut["requirement"] = r["requirement"]
            stats["completed"] = stats.get("completed", 0) + 1
            continue
        hit = next((o for o in out + pending if is_bid(o) and restates(str(r.get("requirement") or ""), o)), None)
        if hit is not None:
            fold_same(hit, r)
            stats["restated_by_code"] += 1
        else:
            pending.append(dict(r))
    if not pending:
        return out, stats
    rows = out + pending
    first = len(out)
    ask = [k for k in range(first, len(rows)) if k > 0]
    answers = ask_relations(rows, ask, gw, model)
    stats["asked"] = len(ask)
    target: dict[int, int] = {}
    keep = set(range(len(rows)))

    def resolve(k: int) -> int:
        while k in target:
            k = target[k]
        return k

    for k in ask:
        a = answers.get(k)
        if a is None:
            stats["unanswered"] += 1
            continue
        stats[a["relation"]] += 1
        if a["relation"] == "different":
            continue
        of = resolve(a["of"])
        row, into = rows[k], rows[of]
        a["relation"], row_stricter, a["difference"] = settle(
            row, into, a["relation"], a["stricter"] == k, a["difference"], " ".join(full_text(rows[j]) for j in sorted(keep) if j != k))
        if a["relation"] == "different":
            stats["kept_apart"] = stats.get("kept_apart", 0) + 1
            continue
        stats["log"].append({"row": f"{row.get('rfp_page')} {row.get('rfp_sl_no')}: {row.get('title')}", "relation": a["relation"],
                             "of": f"{into.get('rfp_page')} {into.get('rfp_sl_no')}: {into.get('title')}", "difference": a["difference"]})
        if a["relation"] == "same":
            fold_same(into, row)
        else:
            fold_version(into, row, row_stricter, a["difference"])
        target[k] = of
        keep.discard(k)
    return [rows[k] for k in sorted(keep)], stats


# one requirement however many clauses describe its amount, mode, form or exemptions; not a condition on the bidder's record
FORMALITY_TOPICS = frozenset({"bid_security", "portal_registration", "site_visit"})
_SCORING_PAGE = re.compile(r"(?i)\bmax(?:imum)?\s*\.?\s*(?:marks?|points?|score)\b|\bmarks?\s+(?:allotted|awarded|breakup|break-up)|"
                           r"(?:technical|scoring|score|marking|evaluation)\s+(?:score\s+)?(?:matrix|scheme|sheet)|\bscore\s+matrix")


_ELIGIBILITY_PAGE = re.compile(r"(?i)\beligibility\b|\bpre-?\s?qualif|\b(?:minimum\s+)?qualif\w+\s+(?:criteri|requirement)")


def scored_not_required(row: dict, tq_rows: list[dict], page_texts: dict[tuple[str, int], str]) -> bool:
    """A harvested row read from a scoring table (or the form that repeats it): it earns marks, it does not decide who may
    bid. Needs both: the row's words are a technical row's words, and its page is a scoring page."""
    text = f"{row.get('title') or ''} {row.get('requirement') or ''}"
    asked = re.split(r"(?i)\b(?:documents?|papers?|proofs?|evidence)\s+(?:required|needed|to\s+be\s+\w+)\b", str(row.get("requirement") or ""))[0]  # the item, not the papers that show it
    words = _content(asked if len(_content(asked)) >= 3 else str(row.get("requirement") or ""))
    if len(words) < 3 or not tq_rows:
        return False
    file, page = _file_page(row)
    nums = [int(x) for x in re.findall(r"\d+", page)]
    for q in tq_rows:  # printed on the page of the scoring row it repeats
        q_file, q_page = _file_page(q)
        q_nums = [int(x) for x in re.findall(r"\d+", q_page)]
        if (file and q_file and q_file != file) or not q_nums or not nums:
            continue
        share_ = len(words & _content(f"{q.get('title') or ''} {q.get('description') or ''} {q.get('source_quote') or ''}")) / len(words)
        gap = min(abs(a - b) for a in q_nums for b in nums)
        same_number = str(row.get("rfp_sl_no") or "").strip(" .") and str(row.get("rfp_sl_no")).strip(" .") == str(q.get("rfp_sl_no") or "").strip(" .")
        if gap == 0 and (share_ >= 0.8 or same_number and share_ >= 0.7) or gap == 1 and share_ >= 0.9:  # the model's page of a scoring row can be one off
            return True
    on_page = [t for (f, p), t in page_texts.items() if p in nums and (not file or f == file)]
    if any(re.search(r"(?i)\b\d{1,3}\s*(?:points|marks)\b", t) for t in on_page):  # the table goes on from the page before
        on_page += [t for (f, p), t in page_texts.items() if p + 1 in nums and p not in nums and (not file or f == file)]
    if not any(_SCORING_PAGE.search(t) for t in on_page):  # e.g. the criteria titles a portal repeats: nothing asked, same words
        return not _ASKS.search(str(row.get("requirement") or "")) and any(
            len(words & _content(f"{q.get('title') or ''} {q.get('description') or ''}")) >= 0.6 * len(words) for q in tq_rows)
    # a page that holds only scoring: half of the words are enough (the form shortens and adds "enclose certificate")
    mixed = any(_ELIGIBILITY_PAGE.search(t) for t in on_page)
    if not mixed and not _ASKS.search(str(row.get("requirement") or "")):
        return True  # 'Office set up in the city having a development team' in a score sheet: a parameter, nothing asked
    share = 0.7 if mixed else 0.5
    for tq in tq_rows:
        tq_text = f"{tq.get('title') or ''} {tq.get('description') or ''} {tq.get('source_quote') or ''} {tq.get('clause_text') or ''}"
        common = len(words & _content(tq_text))
        if common >= share * len(words) and not numbers(text) - numbers(tq_text) - {"0", "1"} or not mixed and common >= 0.6 * len(words):
            return True
    return False


_DOC_TITLE = re.compile(r"(?i)^\W*(?:(?:annexures?|annex|appendix|form(?:at)?|attachment|schedule|enclosure|exhibit|proforma)(?:\s*-?\s*\d+)?\b|"
                        r"(?:\(?[a-z0-9]{1,2}[.)]\s*)?(?:self-?\s?)?(?:undertaking|declaration|certificate|affidavit|letter|(?:[\w'/\u2019]+\s+){0,2}authori[sz]ation\s+form)"
                        r"(?:\s+(?:on|for|of|regarding|from)\b|\W*$|\.))")
_SAYS_SOMETHING = re.compile(r"(?i)\b(?:is|are|was|were|be|has|have|had|not|must|shall|should|will|undertakes?|confirms?|certif(?:y|ies)|declares?|"
                             r"agrees?|compl(?:y|ies|iant)|minimum|least|valid|years?|crores?|lakhs?)\b")


def names_a_document(row: dict) -> bool:
    """'Annexure 4 Undertaking from the Bidder .pdf' - the name of a paper, not a condition."""
    text = str(row.get("requirement") or "")
    if len(re.findall(r"(?i)\b(?:form|annexure|format|attachment)\s*-?\s*\d+", text)) >= 3 and not quantities(text) & {"money", "percent"}:
        return True  # the list of forms to enclose
    return bool(_DOC_TITLE.search(text)) and len(text.split()) <= 18 and not _SAYS_SOMETHING.search(text) and not standards(text)


_FIELD = re.compile(r"(?i)^\W*(?:\d{1,2}[.)]?\s*)?(?:name|address|(?:[\w.&/]+\s+){0,4}?(?:no\.?|nos\.?|number|details|particulars|date|year))(?!\w)[^.;:]{0,40}\b(?:of|for)\s+(?:the\s+)?"
                    r"(?:firm|agency|bidder|company|tenderer|vendor|applicant|organi[sz]ation|contact|establishment|registration|incorporation)\b")
_ASKS = re.compile(r"(?i)\b(?:must|shall|should|minimum|at\s*least|not\s+less|required|mandatory|has\s+to|have\s+to|only|not)\b|\u2265|>")


def asks_nothing(row: dict) -> bool:
    """A topic without a demand ('Experience of the System Integrator and local presence'): no verb, no threshold, no named
    standard, no place."""
    req = str(row.get("requirement") or "")
    from .harvest import bid_by_wording  # noqa: PLC0415

    if bid_by_wording(req):
        return False  # 'any attempt to influence the evaluation may result in rejection': a ground for refusal needs no 'shall'
    if signatory_authority(row):
        return False  # 'Authorised signatory: power of attorney or board resolution'
    return not (_ASKS.search(req) or _SAYS_SOMETHING.search(req) or standards(req) or quantities(req) or places(req))


_QUESTION = re.compile(r"(?is)^\W*(?:\d{1,2}[.)]?\s*|\(?[ivx]{1,4}\)\s*)?(?:has|have|is|are|does|do|did|was|were)\b.{5,260}?(?:\byes\s*/\s*no\b|\?)")


_COLUMN = (r"(?:s\.?\s*no\b\.?|sl\.?\s*(?:no\b)?\.?|sr\.?\s*(?:no\b)?\.?|basic\s+requirements?|specific\s+requirements?|documents?\s+(?:required|to\s+be\s+(?:submitted|attached|enclosed))|"
           r"(?:pre-?\s?qualification|eligibility|qualification)\s+(?:criteri\w+|conditions?|requirements?)|criteri\w+|parameters?|particulars|descriptions?|supporting\s+documents?|"
           r"documentary\s+(?:evidence|proof)|documents?|page\s+no\b\.?|remarks?|compliance|requirements?|proof)")
_COLUMNS = re.compile(rf"(?i)(?:\b{_COLUMN}[\s|:/()#.,-]*){{3,}}")
_NUMBER_COLUMN = re.compile(r"(?i)\bs(?:l|r)?\.?\s*no\b")
_CAPS_HEADING = re.compile(r"^\W*(?:\d+(?:\.\d+)*[.)]?\s*)?[A-Z][A-Z\s/()&,.-]{7,}(?![a-z])")


def table_heading(row: dict) -> bool:
    """The head of the eligibility table read as a row ('3. PRE-QUALIFICATION ... S.No. Basic Requirement Specific Requirements
    Documents Required Legal Entity. 10.00 Crores.'): column names and stray cells, no sentence that asks for anything."""
    req = re.sub(r"\s+", " ", str(row.get("requirement") or "")).strip()
    m = _COLUMNS.search(req)
    if not m or not (_NUMBER_COLUMN.search(m.group(0)) or _CAPS_HEADING.match(req)):
        return False
    rest = _CAPS_HEADING.sub("", req[:m.start()]) + " . " + req[m.end():]
    asks = [x for x in re.split(r"(?<=[.;:])\s+", rest) if not _WRAPPER.search(x) and not re.search(r"(?i)\b(?:following|below|above|table)\b", x)
            and re.search(r"(?i)\b(?:must|shall|should|minimum|at\s+least|not\s+less|has\s+to|have\s+to|valid|is|are|be)\b", x)]
    return not asks and len(_matter(" ".join(x for x in re.split(r"(?<=[.;:])\s+", rest) if not re.search(r"(?i)\b(?:following|below|above|table)\b", x)))) <= 8


_COMPONENT = re.compile(r"(?i)^\W*(?:\d[\d.)]*\s*)?(?:the\s+|all\s+|each\s+|every\s+|any\s+)?(?:proposed\s+|offered\s+|supplied\s+|quoted\s+)?(?:\w+\s+){0,2}?"
                        r"(?:databases?|dbms|rdbms|servers?|operating\s+systems?|switch(?:es)?|routers?|firewalls?|storage|appliances?|hypervisors?|middleware|load\s+balancers?|ups|"
                        r"printers?|desktops?|laptops?|cameras?|racks?|web\s+application\s+firewall|devices?|tablets?|scanners?|(?:touch\s+)?kiosks?|sensors?|readers?|terminals?|monitors?|displays?|screens?|"
                        r"batter(?:y|ies)|machines?|handhelds?|gps(?:\s+units?)?|phones?|smartphones?|projectors?|access\s+points?|workstations?)\s+(?:\([^)]*\)\s*)?(?:must|shall|should|has\s+to|is\s+to)\b")


_MEASURED = re.compile(r"(?i)\b\d+(?:\.\d+)?\s*(?:gb|tb|mb|mhz|ghz|inch(?:es)?|mah|dpi|mp|megapixels?|ppm|rpm|watts?|volts?|kva|kg|mm|mbps|gbps|fps|nits|lumens?|cores?)\b|\bip\s?[56]\d\b|\bandroid\s+\d|\busb\b|\bbluetooth\b|\bwi-?fi\b|\bprocessor\b|\bram\b")


def device_sheet(row: dict) -> bool:
    """'Tablet: 10 inch display, 4 GB RAM, 6000 mAh battery, IP65': two or more measured properties of a thing, no word about the
    bidder: what is to be supplied. 'Bidders shall confirm compliance against each parameter' only announces the sheet."""
    req = " ".join(x for x in re.split(r"(?<=[.;])\s+", str(row.get("requirement") or "")) if not re.search(r"(?i)\b(?:confirm|indicat|stat|furnish|submit|mention)\w*\s+(?:\w+\s+){0,2}?compliance\b", x))
    return len({m.group(0).lower() for m in _MEASURED.finditer(req)}) >= 2 and not _SPEAKS_OF_BIDDER.search(req) and not re.search(r"(?i)\boem\b|\bdata\s+cent(?:re|er)\b|\bexperience\b|\bturnover\b", req)


# which projects or papers count as proof - not whose: 'credentials of the parent company shall not be considered' is a condition
_COUNTED = re.compile(r"(?i)\b(?:projects?|works?|work\s*-?\s*orders?|purchase\s+orders?|orders?|agreements?|certificates?|experience|assignments?|contracts?|credentials|documents?|proofs?|copies)\b[^.;]{0,160}?"
                      r"\b(?:(?:shall|will|should|may|must)\s+(?:only\s+|not\s+|also\s+)?be|(?:is|are)\s+(?:not\s+)?(?:to\s+be\s+)?)\s*(?:only\s+|not\s+|also\s+)?(?:considered|counted|accepted|taken|treated|evaluated|valid|reckoned|eligible)\b"
                      r"|\bonly\s+(?:those\s+|such\s+)?(?:\w+\s+){0,3}?(?:projects?|works?|orders?|certificates?|experience)\b[^.;]{0,120}?\b(?:considered|counted|accepted|taken)\b")
_WHOSE = re.compile(r"(?i)\b(?:parent|holding|subsidiar\w+|group|sister|associates?|affiliates?)\b")


_RECKONED = re.compile(r"(?i)\b(?:turn-?\s?over|net\s*-?\s*worth|experience|certifications?|credentials)\b[^.;]{0,140}\b(?:reckoned|counted|considered|assessed|computed)\b[^.;]{0,60}\b(?:bidding\s+entity|bidder|entity)\s+(?:itself|alone|only)\b")
# another paper in place of the usual one: 'where the audited accounts are not finalised, provisional accounts may be submitted'
_INSTEAD = re.compile(r"(?i)^\W*(?:\(?\d[\d.)]*\s*)?(?:where|if|in\s+(?:the\s+)?case)\b[^;]{0,220}?\b(?:not\s+(?:been\s+)?(?:yet\s+)?(?:finali[sz]ed|audited|available|ready|completed|prepared|mandator\w+|applicable)|under\s+(?:audit|finali[sz]ation)|unaudited)\b[^;]{0,260}?"
                      r"\b(?:provisional|certificates?|certified|statements?|undertaking|affidavit|declaration)\b")


def instead_of_proof(row: dict) -> bool:
    """A paper accepted in place of another: no condition of its own but proof of the condition it belongs to."""
    req = re.sub(r"\s+", " ", str(row.get("requirement") or "")).strip()
    return bool(_INSTEAD.search(req)) and len(req) <= 900 and not _FORBIDS.search(req) and not re.search(r"(?i)\breject|\bdisqualif|\bminimum\b|\bat\s+least\b", req)


_CATEGORY_WORDS = (("turnover", r"\bturn-?\s?over\b|\baccounts?\b|\bbalance\s+sheet|\bfinancial\s+statements?"), ("net_worth", r"\bnet\s*-?\s*worth\b|\baccounts?\b|\bfinancial\s+statements?"),
                   ("experience_similar_works", r"\bexperience\b|\bprojects?\b|\bworks?\b|\borders?\b|\bcredentials\b"), ("certification", r"\bcertifications\b"),
                   ("bid_capacity", r"\bliquid\s+assets\b"), ("profitability", r"\baccounts?\b"))


def counting_rule(row: dict) -> bool:
    """'Only completed projects with a client certificate will be counted': every sentence says what counts as proof."""
    req = re.sub(r"\s+", " ", str(row.get("requirement") or "")).strip()
    if _RECKONED.search(req) and len(req) <= 300:
        return True
    sents = [x for x in re.split(r"(?<=[.;])\s+(?=[A-Z(])", req) if len(_content(x)) >= 3]
    return bool(sents) and all(_COUNTED.search(x) for x in sents) and not _WHOSE.search(req) and not _DEMAND.search(req) \
        and not re.search(r"(?i)\b(?:bids?|tenders?|offers?|proposals?|consorti\w+|joint\s+ventures?)\b[^.;]{0,60}\b(?:considered|accepted)|\bbids?\s+(?:from|of|by)\b|\breject|\bminimum\b|\bat\s+least\b|\bdebar|\bblack-?\s?list", req)


_CLAIMS = re.compile(r"(?i)^\W*(?:\d[\d.)]*\s*)?(?:in\s+(?:the\s+)?case|if|where|when)\b[^,.;]{0,120}?\b(?:seek\w*|claim\w*|avail\w*|want\w*|wish\w*|desir\w*|opt\w*|eligible)\b[^,.;]{0,80}?\b(?:exempt\w*|relax\w*|benefits?|concessions?|preference|waiver)")


def optional_claim(row: dict) -> bool:
    """'In case a bidder is seeking exemption from turnover, the supporting documents must be uploaded': only who claims it."""
    return bool(_CLAIMS.search(str(row.get("requirement") or "")))


_PRICE_BIDS = re.compile(r"(?i)\b(?:financial|price|commercial)\s+(?:bids?|proposals?|offers?|evaluation|part)\b|\bl\s?-?\s?1\b|\blowest\s+(?:\w+\s+){0,2}?(?:bid|price|quot|offer|rate|cost)|\bquoted\s+(?:price|rate|amount)")
_PROCEDURE = re.compile(r"(?i)\b(?:(?:shall|will|may|would)\s+(?:then\s+|only\s+|also\s+)?be\s+(?:\w+ly\s+)?(?:opened|evaluated|compared|ranked|considered|determined|declared|selected|awarded|calculated|computed|worked\s+out|invited|added|loaded)|"
                        r"evaluation\s+(?:of|shall|will)|(?:shall|will)\s+(?:open|evaluate|compare|rank|award|negotiate|select))\b")


def price_evaluation(row: dict) -> bool:
    """'The financial bids of the qualified bidders shall be opened and the lowest one ranked L1': what the buyer does later."""
    from .harvest import bid_by_wording  # noqa: PLC0415
    from .separate import _ONLY_ONE_BID, bars_partners  # noqa: PLC0415

    req = str(row.get("requirement") or "")
    req = re.sub(r"(?i)\b(?:bidders?|firms?|tenderers?|agenc(?:y|ies))\s+(?:shall|will)\s+be\s+(?:notified|invited|informed|intimated|called)\b", "the notice", req)
    asked = re.sub(r"(?i)\b(?:of|from|for|to)\s+(?:the\s+|all\s+)?(?:\w+\s+){0,4}?(?:bidders?|firms?|tenderers?|agenc(?:y|ies)|compan(?:y|ies))\b(?:\s+(?:who|which|that)\s+(?:have|has|are|is)\b)?", " ", req)  # 'the bids of the qualified bidders shall be opened'
    return any(_PRICE_BIDS.search(x) and _PROCEDURE.search(x) for x in re.split(r"(?<=[.;])\s+(?=[A-Z(])", req)[:2]) and not _COMMITMENT.search(req) and not _DEMAND.search(asked) and not bid_by_wording(req) and not bars_partners(req) and not _ONLY_ONE_BID.search(req) \
        and not re.search(r"(?i)\bdebar|\bblack-?\s?list|\bturn-?\s?over\b|\bnet\s*-?\s*worth\b|\bone\s+bid\b", req)


def component_spec(row: dict) -> bool:
    """'The database should be certified at EAL4': a property of a component to be supplied, met by the product offered and
    answered in the compliance sheet. A sentence that speaks of the bidder, its record or its data centre is none."""
    req = str(row.get("requirement") or "")
    return bool(_COMPONENT.search(req)) and not _SPEAKS_OF_BIDDER.search(req) and not re.search(r"(?i)\boem\b|\bcertificate\b[^.;]{0,60}\b(?:submit|enclos|attach)|\breject|\beligib|\bdisqualif", req)


_SIGNATORY = re.compile(r"(?i)\b(?:signator(?:y|ies)|(?:person|persons|official|officer|individual|representative)s?\s+(?:who\s+(?:is|are|will\s+be|has|have)?\s*)?(?:signing|signed|signs|authori[sz]ed)|sign(?:ing|ed)?\s+(?:of\s+)?(?:the\s+)?(?:bid|tender|proposal))\b")
_AUTHORITY = re.compile(r"(?i)\bpowers?\s+of\s+attorney\b|\bboard(?:\s+of\s+directors)?(?:['\u2019]s?)?\s+(?:of\s+)?resolution\b|\bresolution\s+of\s+the\s+board\b|\b(?:duly|legally|properly)\s+authori[sz]ed\s+(?:by|through)\b|\bletters?\s+of\s+authori[sz]ation\b|\bauthori[sz]ation\s+letters?\b|\bis\s+(?:an?\s+|the\s+|duly\s+)*authori[sz]ed\s+(?:person|signatory|representative|to\s+sign)\b")


def signatory_authority(row: dict) -> bool:
    """'The person signing the bid must be authorised by a power of attorney or board resolution.'"""
    req = str(row.get("requirement") or "")
    text = f"{row.get('title') or ''}. {req}"
    return bool(_SIGNATORY.search(text) and _AUTHORITY.search(text)) and len(req) <= 700 and not re.search(r"(?i)\bseal\b[^.;]{0,30}\bdate\b|\bdear\s+sir|\bletter\s*head\b", text)


def only_who_signs(row: dict) -> bool:
    """The authority of the person who signs, or a bid refused for want of it: a paper to arrange. How a consortium names its lead
    member is another matter."""
    from .harvest import _BINDS  # noqa: PLC0415

    req = str(row.get("requirement") or "")
    refused = re.search(r"(?i)\b(?:bids?|tenders?|offers?|proposals?)\s+(?:\w+\s+){0,2}?(?:without|lacking|not\s+accompanied|missing)\b", req)
    return category(row) != "jv_consortium" and len(req) <= 700 and bool(signatory_authority(row) or refused and (_BINDS.search(req) or _SIGNATORY.search(req) and _AUTHORITY.search(req)))


def _list_place(row: dict) -> tuple[str, str, int] | None:
    m = re.match(r"\W*(?:pq|sl|sr|no|clause)?\W*((?:\d+\.)*)(\d{1,2})\W*(?:\(?[a-z]{1,3}\)?)?\W*$", str(row.get("rfp_sl_no") or "").strip().lower())
    return (_file_page(row)[0], m.group(1), int(m.group(2))) if m else None


def in_eligibility_list(row: dict, rows: list[dict]) -> bool:
    """The row stands under an eligibility heading, or between items of the same numbered list that are bid conditions."""
    if _ELIGIBILITY_PAGE.search(str(row.get("section_heading") or "")):
        return True
    mine = _list_place(row)
    if mine is None:
        return False
    pages = [int(x) for x in re.findall(r"\d+", _file_page(row)[1])]

    def close(o: dict) -> bool:  # item 10 of the instructions is no neighbour of items 9 and 11 of a table 40 pages earlier
        theirs = [int(x) for x in re.findall(r"\d+", _file_page(o)[1])]
        return not pages or not theirs or min(abs(a - b) for a in pages for b in theirs) <= 2

    near = {p[2] for o in rows if o is not row and is_bid(o) and close(o) and not signatory_authority(o) for p in [_list_place(o)] if p and p[1] == mine[1] and (p[0] == mine[0] or not p[0] or not mine[0]) and 0 < abs(p[2] - mine[2]) <= 2}
    return len(near) >= 2


_OWN_MARKS = re.compile(r"(?i)\b\d{1,3}(?:\.\d+)?\s*marks?\b|\b(?:max(?:imum)?\.?|full)\s+marks?\b|\bmarks?\s*[:=-]\s*\d|\b\d{1,3}\s*points?\s+(?:each|per|for|will|shall)\b|\b(?:max(?:imum)?\.?|score\s+of)\s+\d{1,3}\s+points?\b")


_SLAB = re.compile(r"(?i)(?:>=?|<=?|\u2265|\u2264|\babove|\bmore\s+than|\bupto|\bup\s+to|\bbetween)\s*\d[\d.,]*\s*(?:(?:to|and|-)\s*(?:<=?|\u2264)?\s*\d[\d.,]*\s*)?(?:\w+\s+){0,3}?\d{1,2}(?=\s*(?:marks?|points?|[;,.]|$|>=?|<=?|\u2265|\babove|\bmore))")


def earns_marks(row: dict) -> bool:
    """The row's own text says what it scores ('... 5 marks'): a scoring parameter, whatever table it was read from."""
    req = str(row.get("requirement") or "")
    if re.match(r"(?i)\W*tq\W*\d", str(row.get("rfp_sl_no") or "")) or len(_SLAB.findall(req)) >= 2:
        return True  # numbered in the technical table, or steps with their points: '>=2 to <5 projects 03; >=5 to <10 projects 06'
    return len(req) <= 600 and bool(_OWN_MARKS.search(req))  # a longer text only mentions marks somewhere


_VERB = re.compile(r"(?i)\b(?:must|shall|should|will|may|can|has|have|had|having|is|are|be|been|was|were|not|no|declares?|compl(?:y|ies)|undertakes?|certif(?:y|ies)|confirms?|minimum|least|"
                   r"required?|possess\w*|hold\w*|disqualif\w*|reject\w*|valid)\b")


def garbled(row: dict) -> bool:
    """Cells and file names run together: extensions, words printed twice, more loose numbers and letters than words."""
    req = re.sub(r"\s+", " ", str(row.get("requirement") or "")).strip()
    if len(re.findall(r"(?i)\.(?:pdf|docx?|xlsx?|jpe?g|zip|rar)\b", req)) >= 2 and not re.search(r"(?i)\b(?:must|shall|should)\b", req):
        return True
    words = re.findall(r"[^\W_]+", req)
    if len(words) < 8:
        return False
    twice = sum(a.lower() == b.lower() and len(a) > 2 for a, b in zip(words, words[1:]))
    loose = sum(len(w) == 1 or w.isdigit() and len(w) <= 3 for w in words)
    return twice >= 3 or loose >= 0.45 * len(words) and "money" not in quantities(req) or \
        not _VERB.search(req) and loose >= 0.2 * len(words) and not (quantities(req) & {"money", "percent"}) and not standards(req)


_HOSTED = re.compile(r"(?i)^\W*(?:\d[\d.)]*\s*)?(?:the\s+|all\s+|entire\s+|complete\s+)*(?:proposed\s+|offered\s+|production\s+)?(?:\w+\s+){0,3}?"
                     r"(?:hosting(?:\s+(?:environment|infrastructure|services?|platform))?|cloud(?:\s+(?:environment|infrastructure|services?|platform))?|solution|software|application|portal|website|system|platform|"
                     r"data|databases?|environment|infrastructure|servers?|backups?|vm|virtual\s+machines?)\s+(?:must|shall|should|will|has\s+to|is\s+to)\b")
_HOSTING = re.compile(r"(?i)\bhost(?:ed|ing)\b|\bcloud\b|\bdata\s+cent(?:re|er)s?\b|\bdr\s+site\b|\buptime\b|\bbandwidth\b|\bvcpu\b|\bram\b|\bauto-?\s?scal")


def hosting_spec(row: dict, rows: list[dict]) -> bool:
    """'The application shall be hosted on a cloud with ...': how the system is to be run, outside every eligibility list and
    without a word about the bidder. The same sentence as an item of the eligibility list is a condition."""
    req = str(row.get("requirement") or "")
    return bool(_HOSTED.search(req) and _HOSTING.search(req)) and not _SPEAKS_OF_BIDDER.search(req) \
        and not re.search(r"(?i)\boem\b|\bprovider\b|\bcsp\b|\breject|\beligib|\bdisqualif|\bcertificates?\b[^.;]{0,60}\b(?:submit|enclos|attach)", req) and not in_eligibility_list(row, rows)


def is_form_field(row: dict) -> bool:
    """A blank of a bidder-particulars form ('PAN No. of the Agency', 'Has the Applicant been blacklisted? Yes/No'): asks for
    a value, sets no condition."""
    text = str(row.get("requirement") or "")
    if re.match(r"(?i)\W*whether\b[^.;]{0,120}\b(?:enclosed|attached|submitted|uploaded)\W*(?:yes|no|$)", text) or _QUESTION.search(text) and not re.search(r"(?i)\b(?:must|shall|should)\b", text) or re.match(r"(?i)\W*curriculum\s+vitae\b", text):
        return True
    return len(text.split()) <= 45 and bool(_FIELD.search(text)) and not _ASKS.search(text)


_PREFERENCE = re.compile(r"(?i)\bpreference\s+(?:will|shall|may|would|can)\s+be\s+given|\b(?:will|shall|would)\s+be\s+preferred\b|\b(?:is|are)\s+(?:preferred|preferable|desirable)\b|"
                         r"\badded\s+advantage\b|\b(?:gets?|has|have)\s+(?:a\s+)?preference\b|\bgiven\s+(?:a\s+)?(?:purchase\s+)?preference\b")


_FEE = re.compile(r"(?i)\b(?:emd|earnest\s+money|bid\s+security|tender\s+fee|processing\s+fee|transaction\s+fees?|document\s+fee)\b")
_HANDLING = re.compile(r"(?i)\b(?:credit(?:ed)?|refund\w*|return(?:ed)?|interest|bank\s+accounts?|single\s+transaction|payment\s+gateway|e-?payment|receipt|forfeit\w*)\b")


def fee_handling(row: dict) -> bool:
    """How a fee or the EMD is paid in, credited, refunded or forfeited: no amount asked, nothing to qualify by."""
    req = str(row.get("requirement") or "")
    return bool(_FEE.search(req) and _HANDLING.search(req)) and "money" not in quantities(req) and not re.search(r"\d{4,}", req.replace(",", ""))


_ACCEPTS = re.compile(r"(?i)\b(?:accept\w*|agree\w*|abide\w*|compl(?:y|iance))\b[^.;]{0,60}\b(?:all\s+)?(?:the\s+)?(?:\w+\s+){0,3}terms\b|\bno[\s-]+deviation\s+(?:certificate|statement)")


_WRAPPER = re.compile(r"(?i)\b(?:fulfil\w*|meet\w*|satisf\w+|comply\w*|submit)\b[^.;:]{0,30}\b(?:the|all|only)\b[^.;:]{0,40}\b(?:following|above|below|relevant|minimum|mentioned|laid)\b"
                      r"[^.;:]{0,60}\b(?:criteri\w+|requirements?|conditions?|credentials)\b")
_DEFINES = re.compile(r"(?i)^\W*(?:the\s+)?(?:use\s+of\s+)?(?:the\s+)?(?:term|word|expression)\b|^[^.;]{3,80}?\b(?:shall\s+mean|means|refers\s+to)\b")


_ALL_OF_THEM = re.compile(r"(?i)\b(?:meet|fulfil\w*|satisfy|comply\s+with)\b\s+(?:all\s+)(?:of\s+)?(?:the\s+)?(?:\w+\s+){0,2}?(?:mandatory|minimum|eligibility|qualification|compliance|tender|rfp)\b[^.;:]{0,30}\b(?:requirements?|criteria|conditions)\b")
_AWARD_PROMISE = re.compile(r"(?i)\b(?:in\s+case|if|when|upon|on)\b[^.;]{0,60}\b(?:award\w*|accepted|selected)\b[^.;]{0,120}\b(?:we|i)\s+(?:shall|will|undertake\s+to)\b[^.;]{0,60}\b(?:performance\s+(?:bank\s+)?(?:guarantee|security)|sign\w*|execut\w*|enter)")
_CVS = re.compile(r"(?i)^\W*(?:the\s+)?(?:curricul(?:a|um)\s+vitae|cvs?\b|resumes?)\b[^.;]{0,260}\b(?:attached|submitted|enclosed|furnished|provided)\b")


def says_nothing_itself(row: dict) -> bool:
    """'Bidder should fulfil the following minimum requirements', 'The term Lead Member means ...': points to conditions
    or defines a word, asks nothing of its own."""
    req = re.sub(r"\s+", " ", str(row.get("requirement") or "")).strip()
    if re.search(r"(?i)\b(?:qualify|fulfil\w*|meet|satisfy)\b[^.;]{0,40}\ball\s+(?:the\s+)?(?:eligibility|qualification)\s+criteria", req) and not quantities(req):
        return True
    if _ALL_OF_THEM.search(req) and not quantities(req) and not standards(req) and len(req) <= 320:
        return True
    if _AWARD_PROMISE.search(req) and len(req) <= 400:
        return True  # 'in case the contract is awarded to us, we shall submit the performance guarantee'
    if _CVS.search(req) and not re.search(r"(?i)\b(?:minimum|at\s+least|not\s+less)\b", req):
        return True  # the paper is asked for; what the persons must have is stated elsewhere
    if _DEFINES.search(req):
        return not re.search(r"(?i)\b(?:must|minimum|at\s+least|not\s+less)\b", req)
    return bool(_WRAPPER.search(req[:220])) and not quantities(req) and not standards(req) and not _FORBIDS.search(req)


_BUYER_RIGHT = re.compile(r"(?i)\breserves?\s+(?:the|its|all)\s+rights?\b|\bat\s+(?:its|their|his)\s+(?:sole\s+|absolute\s+|own\s+)*discretion\b|\bright\s+to\s+(?:accept|reject|cancel|annul|verify|modify)\b")
_LETTER_TALK = re.compile(r"(?i)\b(?:our|this)\s+(?:bid|offer|tender|proposal|quotation)\b|\bhas\s+reference\s+to\b|\bin\s+the\s+event\s+of\s+(?:my|our)\b|\bbinding\s+contract\b|"
                          r"\bif\s+(?:our|my|this)\s+(?:bid|offer|proposal)\s+is\s+accepted\b|\bsubmitted\s+the\s+(?:emd|bid\s+security|earnest)")
_PAST_FACT = re.compile(r"(?i)\b(?:black-?\s?list|debar|convict|charge-?\s?sheet|investigation|terminat|expelled|insolven|bankrupt|liquidation|litigation|failed\s+to\s+perform)")


def buyer_or_letter_talk(row: dict) -> bool:
    """A right the authority keeps for itself, or the phrases of a covering letter: nothing the bidder has to prove. Conduct
    that gets a bid rejected and facts the bidder declares about its past are conditions wherever they are printed."""
    from .harvest import _CERTIFIES, _DISQUALIFIES, clean_record  # noqa: PLC0415

    req = str(row.get("requirement") or "")
    if _PAST_FACT.search(req) or clean_record(req):
        return False
    if _LETTER_TALK.search(req) and _CERTIFIES.search(req):
        return True
    return bool(_BUYER_RIGHT.search(req)) and not _DISQUALIFIES.search(req) and not _DEMAND.search(req) and not quantities(req)


_OFFERS = re.compile(r"(?i)\b(?:sir|madam)\b.{0,400}?\b(?:we|undersigned)\b.{0,60}?\boffer\s+to\b", re.S)


def whole_bid_letter(row: dict, others: list[dict]) -> bool:
    """The bid letter read as one row ('Sir, having examined the tender we offer to supply ... We confirm that ...'): how the bid is
    handed in, when every fact about the bidder's past in it is a condition of another row. Otherwise the letter keeps its row."""
    req = str(row.get("requirement") or "")
    if not _OFFERS.search(req):
        return False
    facts = {m.group(0).lower().replace("-", "").replace(" ", "")[:9] for m in _PAST_FACT.finditer(req)}
    known = {m.group(0).lower().replace("-", "").replace(" ", "")[:9] for o in others for m in _PAST_FACT.finditer(str(o.get("requirement") or ""))}
    return facts <= known


def name_the_conduct(row: dict) -> None:
    """A clause that rejects bids for misconduct is titled by the conduct, not by the authority's right to reject."""
    from .harvest import _DISQUALIFIES  # noqa: PLC0415

    title, req = str(row.get("title") or ""), str(row.get("requirement") or "")
    if not _DISQUALIFIES.search(req):
        return
    # a title that shares nothing with the sentence is the head of the page or clause it was read from
    strange = row.get("harvested") and len(_content(title) & _content(req)) < 0.5 * len(_content(title)) and not re.search(r"(?i)corrupt|fraud|canvass|influenc|misrep|conduct|ethic|integrity|collusi", title)
    if not strange and not re.search(r"(?i)\bright\b|\breject|\bcancel", title) and len(title) <= 90:
        return
    for rx, name in ((r"misrepresent", "No misrepresentation of facts"), (r"canvass|influenc", "No canvassing or influence"),
                     (r"corrupt|fraud|collusi|coerci|bribe", "No corrupt or fraudulent practice")):
        if re.search(rf"(?i){rx}", req):
            row["title"] = name
            return


def general_acceptance(row: dict) -> bool:
    """'Unconditional acceptance of all tender terms' and nothing else."""
    req = str(row.get("requirement") or "")
    return len(req.split()) <= 25 and bool(_ACCEPTS.search(req)) and not quantities(req) and not standards(req)


_DEMAND = re.compile(r"(?i)\b(?:bidders?|firm|company|agency|tenderers?)\s+(?:must|shall|should)\s+(?:have|be|possess|hold)\b")


def only_a_preference(row: dict) -> bool:
    """'Preference will be given to ...': an advantage, not something a bidder is rejected for."""
    req = str(row.get("requirement") or "")
    if not _PREFERENCE.search(req):
        return False
    # what is asked apart from the preference: a list without a full stop may run straight into "Preference may be given ..."
    m = _PREFERENCE.search(req)
    head = re.split(r"(?<=[.;:])\s+", req[:m.start()])
    rest = " ".join(head if _DEMAND.search(head[-1]) else head[:-1]) + " " + (re.split(r"(?<=[.;])\s+", req[m.end():], maxsplit=1) + [""])[1]
    return not re.search(r"(?i)\b(?:must|minimum|at\s+least|not\s+less\s+than|mandatory|(?:bidders?|firm|company|agency|tenderers?)\s+(?:shall|should)\s+(?:have|be|possess|hold))\b", rest)


_SPEAKS_OF_BIDDER = re.compile(r"(?i)\b(?:bidders?|tenderers?|vendors?|firm|company|agency|applicants?|contractors?|suppliers?|we)\b")


_SPEC_PAGE = re.compile(r"(?i)\btechnical\s+specifications?\b|\bspecifications?\s+(?:for|of)\s+(?:the\s+)?\w+|\bminimum\s+technical\s+requirements?\b")
_HOLDS = re.compile(r"(?i)\b(?:bidders?|tenderers?|vendors?|firm|company|agency|applicants?|csp|oem|manufacturer)\s+(?:must|shall|should)\s+(?:have|be|possess|hold|own)\b|\bcertificate\b")
_COMMITMENT = re.compile(r"(?i)\b(?:undertak\w+|declar\w+|certif(?:y|ies))\b")


def _around(row: dict, page_texts: dict[tuple[str, int], str], reach: int) -> list[str]:
    file, page = _file_page(row)
    nums = [int(x) for x in re.findall(r"\d+", page)]
    return [t for (f, p), t in page_texts.items() if (not file or f == file) and any(abs(p - n) <= reach for n in nums)]


def _on_spec_page(row: dict, page_texts: dict[tuple[str, int], str]) -> bool:
    near = _around(row, page_texts, 2)
    return any(_SPEC_PAGE.search(t) for t in near) and not any(_ELIGIBILITY_PAGE.search(t) for t in _around(row, page_texts, 1))


def spec_line(row: dict, page_texts: dict[tuple[str, int], str]) -> bool:
    """A line of an equipment / software specification outside every eligibility list ('Each server should have redundant fans'):
    met by the offered model, answered in the compliance sheet, not by the bidder's record. A named standard, a certificate or a
    line that speaks of the bidder or its credentials is kept."""
    from .harvest import _KEY_SENTENCE  # noqa: PLC0415

    req = str(row.get("requirement") or "")
    if _on_spec_page(row, page_texts) and category(row) in ("spec_compliance", "technical_capacity", "equipment", "certification") \
            and not (_HOLDS.search(req) or standards(req) or _COMMITMENT.search(req)):
        return True  # 'the bidder shall provision the servers with ...' in the specification: delivery, not qualification
    if category(row) not in ("spec_compliance", "technical_capacity", "equipment", "other", "") or _SPEAKS_OF_BIDDER.search(req) \
            or standards(req) or _KEY_SENTENCE.search(req) or re.search(r"(?i)\bcertifi(?:ed|cate|cation)\b.{0,60}\b(?:submit|enclos|attach|valid)", req) \
            or _ELIGIBILITY_PAGE.search(str(row.get("section_heading") or "")):
        return False
    file, page = _file_page(row)
    nums = [int(x) for x in re.findall(r"\d+", page)]
    around = [t for (f, p), t in page_texts.items() if (not file or f == file) and any(p in (n - 1, n, n + 1) for n in nums)]
    return bool(around) and not any(_ELIGIBILITY_PAGE.search(t) for t in around)


_PACT_PAGE = re.compile(r"(?i)\bintegrity\s+pact\b|\bprinciple\s+employer\b|\bindependent\s+external\s+monitor")
_PACT_PARTY = re.compile(r"(?i)\bbidder\s*(?:\(s\))?\s*/\s*contractor|\bbidder\(s\)")


def pact_text(row: dict, page_texts: dict[tuple[str, int], str]) -> bool:
    """A clause of the integrity pact's own text: signing the pact is the condition, its clauses are what is signed."""
    if not _PACT_PARTY.search(str(row.get("requirement") or "")):
        return False
    file, page = _file_page(row)
    nums = [int(x) for x in re.findall(r"\d+", page)]
    near = " ".join(t for (f, p), t in page_texts.items() if (not file or f == file) and any(abs(p - n) <= 3 for n in nums))
    return bool(_PACT_PAGE.search(near))


_WARRANTS = re.compile(r"(?i)\b(?:warrants?\s*(?:and|&|sand)\s*represents?|represents?\s*(?:and|&|sand)\s*warrants?|representations?\s+(?:and\s+warranties\s+)?(?:of|by)\s+the\s+(?!bidder|tenderer))")


_BARE_PAPER = re.compile(r"(?i)^\W*(?:the\s+)?(?:bidders?|tenderers?|agency|firm)\s+(?:should|shall|must|has\s+to|have\s+to)\s+(?:submit|furnish|provide|give|attach|upload)\s+(?:an?\s+|the\s+)?(?:self-?\s?)?(?:declaration|affidavit|undertaking)\b[^.;]*\b(?:format|annexure|stamp)\b[^.;]*\.?\s*$")


_PRESENT_BID = re.compile(r"(?i)\b(?:withdraw\w*|modif\w+|substitut\w+|revok\w+)\b[^.;]{0,80}\b(?:its|their|his|the|any|such|a)?\s*(?:bids?|tenders?|offers?|proposals?)\b")
_WHILE_VALID = re.compile(r"(?i)\bvalidity\b|\b(?:after|before|prior\s+to|subsequent\s+to)\b[^.;]{0,40}\b(?:deadline|closing|due\s+date|last\s+date|submission|expiry|opening)\b")


def withdrawing_this_bid(row: dict) -> bool:
    """'No bidder may withdraw its bid before the validity ends, else the EMD is forfeited': how the present bid is handled. What the
    bidder did in earlier tenders ('has never withdrawn after being L1') is a condition."""
    from .harvest import _BACKED_OUT, clean_record  # noqa: PLC0415

    req = str(row.get("requirement") or "")
    return bool(_PRESENT_BID.search(req) and _WHILE_VALID.search(req)) and not _BACKED_OUT.search(req) and not clean_record(req) and len(req) <= 900


def bare_paper(row: dict) -> bool:
    """'The bidder should submit a declaration on stamp paper as per the given format': a paper without a word on what it declares."""
    req = str(row.get("requirement") or "")
    return bool(_BARE_PAPER.match(req)) and not re.search(r"(?i)\b(?:that|regarding|for|about|towards|not|non)\b|black-?\s?list|debar|litigation|conflict|consorti", req)


def contract_representation(row: dict, page_texts: dict[tuple[str, int], str]) -> bool:
    """'The system integrator represents and warrants to the authority that: iii. it has the financial standing ... under this
    Agreement': the text of the draft contract, said on signing it. Nobody is asked for it with the bid."""
    req = str(row.get("requirement") or "")
    if re.search(r"(?i)\b(?:bidders?|tenderers?|applicants?)\b", req):
        return False
    file, page = _file_page(row)
    nums = [int(x) for x in re.findall(r"\d+", page)]
    if not nums:
        return False
    near = " ".join(re.sub(r"\s+", " ", t) for (f, p), t in sorted(page_texts.items()) if (not file or f == file) and nums[0] - 1 <= p <= nums[-1])
    lead = _WARRANTS.search(near)
    at = near.find(re.sub(r"\s+", " ", req)[:40])
    return bool(lead) and at > lead.start() and len(re.findall(r"(?i)\bthis\s+(?:agreement|contract)\b", near)) >= 3


_VALIDITY = re.compile(r"(?i)\b(?:bids?|offers?|tenders?|proposals?|quotations?)\b[^.;]{0,60}?\bvalid(?:ity)?\b|\bvalidity\s+(?:period\s+)?of\s+(?:the\s+)?"
                       r"(?:bids?|offers?|tenders?|proposals?)\b|\bvalid\s+for\b[^.;]{0,60}\b(?:opening|submission)\s+of\b")


def only_bid_validity(row: dict) -> bool:
    """How long the offer stands is a property of the bid paper; nothing about the bidder can fail it."""
    title, req = str(row.get("title") or ""), str(row.get("requirement") or "")
    return bool(re.search(r"(?i)\bvalidity\b", title)) and not re.search(r"(?i)\b(?:emd|security|guarantee|certificat|licen[cs]e)", title) \
        and bool(_VALIDITY.search(f"{title}. {req}"))


def join_declarations(rows: list[dict]) -> tuple[list[dict], int]:
    """What the bidder declares about itself in ONE signed letter or form (no conviction, no pending investigation, no
    withheld deposit ...) is proved by that one paper: one row whose requirement lists every declared fact. Rows with a
    threshold, a version or a standard of their own stay apart, and so does a declaration that is alone in its form."""
    from .harvest import _BACKED_OUT, _DECLARED_FACT  # noqa: PLC0415

    groups: list[list[dict]] = []
    for r in rows:
        req = str(r.get("requirement") or "")
        if not (r.get("harvested") and is_bid(r)) or r.get("variants") or standards(req) or quantities(req) & {"money", "percent", "count"} \
                or _BACKED_OUT.search(req) or not re.search(r"\b(?:I\s*/\s*[Ww]e|We|I|[Oo]ur)\b", req) or not (_DECLARED_FACT.search(req) or re.match(r"\W*(?:I\s*/\s*)?(?:We|we|I)\s+(?:have|are|hereby|further|certify|declare)\b", req)):
            continue
        file, page = _file_page(r)
        nums = [int(x) for x in re.findall(r"\d+", page)]
        last = groups[-1][-1] if groups else None
        if last is not None and nums:
            l_file, l_page = _file_page(last)
            l_nums = [int(x) for x in re.findall(r"\d+", l_page)]
            if l_file == file and l_nums and abs(nums[0] - l_nums[-1]) <= 1:
                groups[-1].append(r)
                continue
        groups.append([r])
    gone: set[int] = set()
    for g in groups:
        if len(g) < 2:
            continue
        head = g[0]
        head["requirement"] = " ".join(re.sub(r"\s+", " ", str(r["requirement"])).strip().rstrip(".") + "." for r in g)[:3000]
        head["title"] = "Declarations in the bid letter / form"
        head.setdefault("parts", []).extend({"title": r.get("title"), "rfp_sl_no": r.get("rfp_sl_no"), "requirement": r["requirement"],
                                             "rfp_page": r.get("rfp_page")} for r in g[1:])
        gone |= {id(r) for r in g[1:]}
    return [r for r in rows if id(r) not in gone], len(gone)


def conduct_out_of_price(rows: list[dict]) -> list[dict]:
    """The clause on the price evaluation with 'any attempt to influence the evaluation may result in rejection' in the middle: the
    sentence on conduct is a condition of its own, the procedure around it is none."""
    from .harvest import _DISQUALIFIES, first_sentences  # noqa: PLC0415

    out: list[dict] = []
    for r in rows:
        sents = re.split(r"(?<=[.;])\s+(?=[A-Z(])", str(r.get("requirement") or ""))
        own = [x for x in sents if _DISQUALIFIES.search(x)]
        rest = " ".join(x for x in sents if x not in own)
        if not is_bid(r) or not own or len(sents) - len(own) < 2 or price_evaluation(r) or not price_evaluation(dict(r, requirement=rest)):
            out.append(r)
            continue
        out.append(dict(r, requirement=rest, source_quote=first_sentences(rest)))
        out.append(dict({k: v for k, v in r.items() if k != "id"}, title="No canvassing or influence", requirement=" ".join(own), source_quote=first_sentences(own[0]), category="other"))
    return out


_FORMAL_PROMISE = re.compile(r"(?i)\bconfidential|\b(?:abide|agree)\b[^.;]{0,60}\b(?:terms|conditions)\b|\bterms\s+(?:and|&)\s+conditions\b[^.;]{0,60}\baccept|\bnot\s+bound\s+to\s+(?:accept|shortlist)")


def lift_conditions(rows: list[dict]) -> list[dict]:
    """'Disputes go to the courts of the State. Corrupt practices lead to disqualification.' read as one formality: the sentence that
    says for what conduct or record a bidder is refused is a condition of its own, whatever stands around it."""
    from .harvest import _CERTIFIES, _DECLARED_FACT, _SENTENCE, clean_record, conduct_rule, first_sentences, linked_to_consultant  # noqa: PLC0415

    out: list[dict] = []
    for r in rows:
        req = str(r.get("requirement") or "")
        sents = [x.strip() for x in _SENTENCE.split(req) if x and x.strip()]
        own = [x for x in sents if (conduct_rule(x) or clean_record(x) or linked_to_consultant(x)) and not re.search(r"(?i)\bthis\s+agreement\b", x)]
        rest = " ".join(x for x in sents if x not in own)
        facts = [x for x in sents if x in own or _DECLARED_FACT.search(x)]
        if is_bid(r) and facts and len(facts) < len(sents) and all(x in facts or _FORMAL_PROMISE.search(x) for x in sents):
            out.append(dict(r, requirement=" ".join(facts), source_quote=first_sentences(facts[0]), split_by_code=True))
            continue  # 'We keep all information secret. We have not been blacklisted.': only the second is a condition
        if str(r.get("stage") or "bid") not in ("submission", "none") or not own or len(rest) < 25 or _CERTIFIES.search(req) or r.get("signed_form"):
            out.append(r)
            continue
        out.append(dict(r, requirement=rest, source_quote=first_sentences(rest)))
        out += [dict({k: v for k, v in r.items() if k != "id"}, title="No corrupt or fraudulent practice" if conduct_rule(x) else first_sentences(x, 70), requirement=x,
                     source_quote=first_sentences(x), category="other", stage="bid", split_by_code=True) for x in own]
    return out


def place_counting_rules(rows: list[dict]) -> tuple[list[dict], int]:
    """A rule on what counts as proof (which projects or papers, whose record, a paper accepted in place of another) goes to the
    rows whose proof it is about: their ``evidence_required``, for experience also ``counting_rules``."""
    gone = set()
    for r in rows:
        if not (r.get("harvested") and is_bid(r)) or not (counting_rule(r) or instead_of_proof(r)):
            continue
        text = re.sub(r"\s+", " ", str(r["requirement"])).strip()
        wanted = {c for c, rx in _CATEGORY_WORDS if re.search(rf"(?i){rx}", text)}
        owners = [o for o in rows if o is not r and id(o) not in gone and is_bid(o) and category(o) in wanted and not counting_rule(o) and not instead_of_proof(o)]
        if not owners:
            continue
        for o in owners:
            if flat(text) in flat(f"{o.get('requirement') or ''} {o.get('evidence_required') or ''}"):
                continue
            o["evidence_required"] = f"{str(o.get('evidence_required') or '').rstrip('.; ')}; {text} ({r.get('rfp_page') or ''})".lstrip("; ")
            if category(o) == "experience_similar_works" and counting_rule(r) and not o.get("counting_rules"):
                o["counting_rules"] = text
        gone.add(id(r))
    return [r for r in rows if id(r) not in gone], len(gone)


# between two choices: '; or', the footer and header of a page, the number of the next choice
_OR_THEN = re.compile(r"(?i)^[\s;,.]*(?:and\s*/\s*)?or\b[\s;,:]*(?P<lines>(?:[^\n]*\n){0,4}?)[^\S\n]*(?:\(?\w{1,4}[.)]|[-\u2022\uf0b7])?\s*$")
_CHOICES = _EXPERIENCE | {"turnover", "net_worth", "solvency", "bid_capacity", "financial"}


# '; or 2. two works of 50%; or 3.': a whole choice between two rows for which the reader gave no row
_ONE_BETWEEN = re.compile(r"(?is)^[\s;,.]*or\b[\s;,:]*(?:\(?\w{1,4}[.)]\s*|[-\u2022\uf0b7]\s*)?(?P<choice>\S[^;]{25,500}?)[\s;,.]*\bor\b[\s;,:]*(?:\(?\w{1,4}[.)]|[-\u2022\uf0b7])?\s*$")


def _behind(text: str, choice: str, extra: str) -> str:
    """The text with what one choice asks beside it in brackets behind that choice; unchanged when the choice is not in it."""
    kept = [(i, ch.lower()) for i, ch in enumerate(text) if ch.isalnum()]
    want = "".join(ch.lower() for ch in choice if ch.isalnum())
    at = "".join(ch for _, ch in kept).find(want)
    if at < 0 or not want:
        return text
    end = kept[at + len(want) - 1][0] + 1
    return f"{text[:end]} ({extra}){text[end:]}"


def _heading_of_choices(before: str, others: list[str]) -> str:
    """What stands over a list of choices, when it is a heading or an opening sentence by itself: '... any one of the following:' from the
    start of its sentence, or a line with the number of its clause and no sentence in it. The end of a neighbour's sentence is neither."""
    from .harvest import _PAGE_NO  # noqa: PLC0415

    lines = re.sub(r"\n\s*\(?\w{1,4}[.)]\s*$", "\n", before).rstrip().split("\n")
    head = lines[-1].strip()
    if head.endswith(":"):
        for ln in reversed(lines[:-1]):  # a sentence printed over several lines, from its beginning
            if not ln.strip() or ln.rstrip().endswith((".", ";", ":")) or len(head) > 400 or _PAGE_NO.search(ln):
                break
            if re.match(r"[A-Z0-9]", head) and not re.search(r"(?i)(?:\b(?:of|the|in|and|or|for|to|by|with|an?|on|at|from|as)|[,(/&-])\s*$", ln):
                break  # it begins here: the line above is a title or a letter head
            head = f"{ln.strip()} {head}"
    elif not re.search(r"(?i)^\(?\d{1,2}(?:\.\d{1,2}){0,3}[.)]?\s+[A-Z]|\b(?:clause|section|para(?:graph)?|criteri(?:on|a))\s*(?:no\.?\s*)?\d", head) \
            or re.search(r"(?i)\b(?:shall|must|should|will|has|have|is|are|be)\b", head):
        return ""
    if not 12 <= len(head) <= 420 or not re.match(r"[A-Z0-9(\u2022]", head) or head.endswith((".", ";")) or _PAGE_NO.search(head):
        return ""
    return "" if any(flat(head) in o for o in others) else head


def _pages_together(labels: list[str]) -> str:
    """'p.4', 'p.5' -> 'p.4-5'; pages of several files are named one by one."""
    parts = [re.fullmatch(r"(.*?)p\.(\d+)(?:-(\d+))?", x.strip()) for x in labels]
    if all(parts) and len({m.group(1) for m in parts if m}) == 1:
        nums = [int(n) for m in parts if m for n in m.groups()[1:] if n]
        return f"{parts[0].group(1)}p.{min(nums)}" + (f"-{max(nums)}" if max(nums) > min(nums) else "")  # type: ignore[union-attr]
    return "; ".join(dict.fromkeys(x for x in labels if x))


def join_choices(rows: list[dict], pages: list[dict] | None) -> list[dict]:
    """'1. three works of 40%; or 2. two works of 50%; or 3. one work of 80%' printed as clauses of their own, also over a page break:
    one of them is enough. As rows of their own all of them would be asked. They become one row, with the line that heads them.
    Only conditions with a number: grounds for refusal joined by 'or' each stand alone. Every choice stays whole as a part of the row
    (its text, page, quote, rule); what one choice asks beside its text is said behind that choice, so it binds nobody else."""
    from .harvest import _PAGE_NO  # noqa: PLC0415

    files: dict[str, str] = {}
    for p in pages or []:
        files[str(p.get("file") or "")] = files.get(str(p.get("file") or ""), "") + str(p.get("text") or "").rstrip() + "\n"
    out = list(rows)
    for text in files.values():
        kept = [(i, ch.lower()) for i, ch in enumerate(text) if ch.isalnum()]
        flat_text = "".join(ch for _, ch in kept)
        places: list[tuple[int, int, dict]] = []
        for r in out:
            if not is_bid(r) or r.get("variants") or category(r) not in _CHOICES or not re.search(r"\d", str(r.get("requirement") or "")):
                continue
            q = "".join(ch.lower() for ch in re.sub(r"(?i)[\s;,.]*\bor\W*$", "", str(r.get("requirement") or "")) if ch.isalnum())
            if len(q) >= 30 and flat_text.count(q) == 1:
                at = flat_text.index(q)
                places.append((kept[at][0], kept[at + len(q) - 1][0] + 1, r))
        places.sort(key=lambda x: x[0])
        chains: list[list[tuple[int, int, dict]]] = []
        for this in places:
            m = _OR_THEN.match(text[chains[-1][-1][1]:this[0]]) if chains and this[0] >= chains[-1][-1][1] else None
            between = [ln for ln in m.group("lines").splitlines() if ln.strip()] if m else []
            gap = _ONE_BETWEEN.match(text[chains[-1][-1][1]:this[0]]) if chains and this[0] >= chains[-1][-1][1] else None
            unread = gap.group("choice").strip() if gap else ""
            if m and (not between or any(_PAGE_NO.search(ln) for ln in between)):
                chains[-1].append(this)
            elif gap and re.search(r"\d", unread) and not re.search(r"\.\s+[A-Z]", unread) and not _PAGE_NO.search(unread):
                start = chains[-1][-1][1] + gap.start("choice")
                own = next((o for o in out if is_bid(o) and not o.get("variants") and all(o is not r for _, _, r in places)
                            and (flat(o.get("requirement")) in flat(unread) or flat(unread) in flat(o.get("requirement")) and len(flat(o.get("requirement"))) < 1.5 * len(flat(unread)))), None)
                chains[-1] += [(start, start + len(unread), own or {"requirement": unread, "rfp_page": chains[-1][-1][2].get("rfp_page")}), this]
            else:
                chains.append([this])
        for chain in (c for c in chains if len(c) > 1):
            members = [r for _, _, r in chain]
            ids = {id(r) for r in members}
            others = [flat(f"{o.get('requirement') or ''} {o.get('clause_text') or ''}") for o in out if id(o) not in ids]
            head = _heading_of_choices(text[:chain[0][0]], others)
            whole = [re.sub(r"\s+", " ", text[a:b]).strip() for a, b, _ in chain]
            parts: list[dict] = []
            said: list[str] = []
            asks: list[str] = []
            for n, (own, r) in enumerate(zip(whole, members), 1):
                parts.append({"title": f"Choice {n}", "requirement": own, **{k: copy.deepcopy(v) for k, v in r.items()
                              if v not in (None, "", [], {}) and k not in ("id", "title", "requirement", "parts", "stage", "category", "harvested")}})
                beside = []
                for p in (x for x in r.get("parts") or [] if isinstance(x, dict)):
                    extra = re.sub(r"\s+", " ", str(p.get("requirement") or "")).strip()
                    parts.append(dict(copy.deepcopy(p), title=f"Choice {n}: {p.get('title') or 'detail'}"))
                    if extra and flat(extra) not in flat(own) and not proof_only(dict(r, requirement=extra)):
                        beside.append(extra.rstrip(" .;"))
                asks.append("; ".join(beside))
                said.append(f"{own} ({asks[-1]})" if beside else own)
            first = members[0]
            first["_choices"] = [(head, ""), *zip(whole, asks)]
            joined = "; or ".join(said)
            first["requirement"] = f"{head} {joined}".strip() if flat(head) not in flat(joined) else joined
            first["title"] = re.sub(r"(?i)\W*\b(?:option|alternative|choice)\s*\w{0,3}$", "", str(first.get("title") or "")) or first.get("title")
            first["parts"] = parts
            first["rfp_page"] = _pages_together([str(r.get("rfp_page") or "") for r in members])
            first["source_quote"] = re.sub(r"\s+", " ", text[chain[0][0]:chain[-1][1]]).strip()[:1500]
            first["clause_text"] = "\n".join(dict.fromkeys(str(r.get("clause_text") or w).strip() for r, w in zip(members, whole)))
            papers = [str(r.get("evidence_required") or "").strip() for r in members]
            if any(papers):
                first["evidence_required"] = "; ".join(dict.fromkeys(x for x in papers if x))
            for k in ("numeric_rule", "formula", "counting_rules", "updation_rule", "personnel", "equipment", "certifications", "applies_if"):
                if any(r.get(k) != first.get(k) for r in members[1:]):
                    first.pop(k, None)  # true for one choice only: it stays with that choice
            if any(r.get("needs_review") for r in members):
                first["needs_review"] = True
                first["review_reasons"] = [x for r in members for x in r.get("review_reasons") or []]
            gone = ids - {id(first)}
            out = [r for r in out if id(r) not in gone]
    return out


def place_harvested(table: list[dict], harvested: list[dict], gw: Gateway, cfg: Settings, tq_rows: list[dict] | None = None,
                    pages: list[dict] | None = None) -> tuple[list[dict], dict[str, Any]]:
    """The eligibility-table rows plus the harvested ones. Rows that are not bid conditions follow the old merge rules
    (nothing in them is judged); a harvested bid condition is checked (stage), then placed by ``relate_rows``."""
    from .harvest import MERGE_NOTES, barred, clean_record, finish_first_pass, signed_commitment, combine_topics, conduct_rule, linked_to_consultant, merge_rows, verify_new_rows  # noqa: PLC0415 - harvest does not import this
    from .separate import separate_rows  # noqa: PLC0415

    from .pointers import follow_pointers  # noqa: PLC0415

    table, _ = follow_pointers(finish_first_pass(table, pages or []), pages)
    harvested, _ = follow_pointers(harvested, pages)
    table, cut_t = separate_rows(split_records(table))  # a paragraph that states several conditions: a row for each
    harvested, cut_h = separate_rows(split_records(lift_conditions(conduct_out_of_price(harvested))))
    table, harvested = join_choices(table, pages), join_choices(harvested, pages)
    for r in [r for r in harvested if r.get("_choices")]:  # the table row that already prints all the choices under the same heading is that condition
        same = next((t for t in table if is_bid(t) and all(flat(x) in flat(t.get("requirement")) for x, _ in r["_choices"])), None)
        if same is not None:
            for choice, extra in r["_choices"]:  # what one choice asks beside its text is judged there as well
                if extra and flat(extra) not in flat(same.get("requirement")):
                    same["requirement"] = _behind(str(same["requirement"]), choice, extra)
            fold_same(same, r)
            harvested = [x for x in harvested if x is not r]
    for r in table + harvested:
        r.pop("_choices", None)
    # called a formality by the reader, a conduct rule would be merged into the conflict-of-interest row and never be judged
    harvested = [dict(r, stage="bid") if str(r.get("stage") or "") in ("submission", "later_stage", "none") and (conduct_rule(str(r.get("requirement") or "")) or clean_record(str(r.get("requirement") or "")) or linked_to_consultant(str(r.get("requirement") or "")) or str(r.get("stage") or "") == "submission" and signed_commitment(r))
                 else r for r in harvested]
    # the authority of the person who signs, asked as an item of the eligibility list, is one of its conditions whatever the paper
    lists = table + harvested
    harvested = [dict(r, stage="bid", list_item=True) if r.get("stage") in ("bid", "submission") and signatory_authority(r) and in_eligibility_list(r, lists) else r for r in harvested]
    table = [dict(r, stage="bid") if r.get("stage") == "submission" and signatory_authority(r) and in_eligibility_list(r, table) else r for r in table]
    lists = table + harvested
    table, harvested = ([dict(r, stage="submission") if is_bid(r) and only_who_signs(r) and not in_eligibility_list(r, lists) else r for r in part] for part in (table, harvested))
    heads = [r for r in harvested if table_heading(r)]
    harvested = [r for r in harvested if not table_heading(r)]
    table = [dict(r, stage="submission") if is_bid(r) and table_heading(r) else r for r in table]
    bid = [dict(r, id=f"PQ-H{len(table) + k + 1}") for k, r in enumerate(harvested) if is_bid(r)]
    bid_keys = {id(r) for r in harvested if is_bid(r)}
    other = [r for r in harvested if id(r) not in bid_keys]
    page_texts = {(p.get("file", ""), int(p.get("page") or 0)): p.get("text") or "" for p in pages or []}
    scored = 0
    for r in bid:
        if r.get("list_item") or barred(str(r.get("requirement") or "")):  # who is barred stays out, also when a specification sheet says it
            continue
        if names_a_document(r) or component_spec(r) or device_sheet(r) and not in_eligibility_list(r, lists) or optional_claim(r) or garbled(r) or hosting_spec(r, lists) or is_form_field(r) or asks_nothing(r) or spec_line(r, page_texts) or pact_text(r, page_texts) or bare_paper(r) or withdrawing_this_bid(r):
            r["stage"] = "submission"
        elif contract_representation(r, page_texts):
            r["stage"] = "post_award"
        elif price_evaluation(r) or earns_marks(r) or scored_not_required(r, tq_rows or [], page_texts):
            r["stage"] = "later_stage"
            scored += 1
    bid, verdicts = verify_new_rows(bid, gw, cfg)
    for r in bid + other:
        r.pop("section_heading", None)
        r.pop("signed_form", None)
        r.pop("list_item", None)
    other += [r for r in bid if not is_bid(r)]
    bid, topics = combine_topics([r for r in bid if is_bid(r)], FORMALITY_TOPICS, by_words=False)
    fixed = [dict(r) for r in table]
    for r in fixed + bid:
        if is_bid(r) and (clean_record(str(r.get("requirement") or "")) or conduct_rule(str(r.get("requirement") or ""))):
            name_the_conduct(r)  # a ground for refusal is a condition however the sentence begins
        elif is_bid(r) and (only_bid_validity(r) or general_acceptance(r) or r.get("harvested") and (
                fee_handling(r) or says_nothing_itself(r) or buyer_or_letter_talk(r)
                or whole_bid_letter(r, [o for o in fixed + bid if o is not r and is_bid(o)]))):
            r["stage"] = "submission"
        elif is_bid(r) and only_a_preference(r):
            r["stage"] = "later_stage"
        elif r.get("harvested"):
            name_the_conduct(r)
    other += [r for r in bid if not is_bid(r)]
    bid = [r for r in bid if is_bid(r)]
    placed: list[dict] = []
    for r in bid:  # the EMD's mode / form / receipt belongs to the tender's one EMD row unless it states another amount
        same = [t for t in fixed if category(t) == category(r) and category(r) in FORMALITY_TOPICS]
        if len(same) == 1 and not {n for n in numbers(r.get("requirement")) - numbers(same[0].get("requirement")) if len(n) > 3}:
            fold_same(same[0], r)
        else:
            placed.append(r)
    rows, stats = relate_rows(fixed, placed, gw, cfg)
    rows, stats["declarations_joined"] = join_declarations(rows)
    rows, stats["counting_rules"] = place_counting_rules(rows)
    aside = [r for r in other if r.get("stage_check") == "none"]
    rows, dup = merge_rows(rows, [r for r in other if r.get("stage_check") != "none"])
    used: set[str] = {str(r.get("id") or "") for r in rows}
    seen: set[str] = set()
    n = len(rows)
    for r in sorted(rows, key=lambda r: bool(r.get("harvested"))):  # ids stay unique; a harvested row keeps its PQ-H mark
        if not r.get("id") or r["id"] in seen:
            while f"PQ-H{n}" in used:
                n += 1
            r["id"] = f"PQ-H{n}"
            used.add(r["id"])
        seen.add(str(r["id"]))
    for r in aside:  # last, so no other row changes: folded into nothing, only a text that stands in another row word for word needs no row
        if not any(flat(r.get("requirement")) in flat(x.get("requirement")) for x in rows):
            while f"PQ-H{n}" in used:
                n += 1
            used.add(f"PQ-H{n}")
            rows.append(dict(r, id=f"PQ-H{n}"))
    return rows, {"merged_as_duplicates": dup, "merged": list(MERGE_NOTES.get()), "verify": verdicts, "topics_combined": topics,
                  "scored_not_required": scored, "separated": cut_t + cut_h, "table_headings": len(heads), "relations": stats}


_JV_WORD = r"(?:consorti\w+|joint\s+ventures?|jvs?|sub-?\s?contract\w*|sub-?\s?lett?ing)"
_TITLE_YES = re.compile(r"(?i)\b(?:is\s+|are\s+)?(allowed|permitted|permissible|acceptable|accepted)\b")
_RULE_NO = re.compile(rf"(?i){_JV_WORD}[^.;]{{0,60}}?\b(?:not\s+(?:be\s+)?(?:\w+\s+)?(?:allowed|permitted|permissible|acceptable|accepted|entertained|"
                      rf"considered|eligible)|prohibited|disallowed)|\bno\s+{_JV_WORD}|"
                      rf"\bshall\s+not\s+(?:\w+\s+){{0,2}}(?:form|{_JV_WORD})")


_ONLY_FOR = {  # who the sentence is about: the subject at its start, or "in case of a consortium"
    "consortium": re.compile(r"(?i)^\W*(?:the\s+|each\s+|every\s+|all\s+|any\s+|a\s+|an\s+)?(?:(?:other\s+|lead\s+)?(?:members?|partners?)\s*(?:\(s\)\s*)?(?:of\s+(?:the|a|one)\s+)?(?:consorti\w+|jv|joint\s+venture)?"
                             r"|composition\s+of\s+(?:the\s+)?(?:consorti\w+|jv)|consorti\w+(?:\s*/\s*(?:jv|joint\s+venture))?|jv|joint\s+venture|lead\s+(?:bidder|partner))\s+(?:shall|must|should|has|have|will)\b"
                             r"|\b(?:in\s+(?:the\s+)?case\s+of|if|where)\s+(?:the\s+bidder\s+is\s+)?(?:a\s+|any\s+)?(?:consorti\w+|jv|joint\s+venture)\b"),
    "cloud_service_provider": re.compile(r"(?i)^\W*(?:the\s+)?(?:proposed\s+|offered\s+)?(?:csp|cloud\s+service\s+provider)s?(?:\s*\(csp\))?\s+(?:shall|must|should|has|have|will|to)\b"),
    "oem": re.compile(r"(?i)^\W*(?:the\s+)?(?:proposed\s+|offered\s+|\w+\s+)?(?:oem|original\s+equipment\s+manufacturer|manufacturer)s?(?:\s*\(oem\))?\s+(?:shall|must|should|has|have|will|to)\b"),
}


_JV = r"(?:consorti\w+|joint\s+ventures?|jvs?)"
_ONLY_IF_JV = re.compile(rf"(?i)\b{_JV}\b[^.;]{{0,40}}\b(?:where|wherever|if|when|in\s+case)\s+(?:so\s+)?(?:it\s+is\s+|they\s+are\s+)?(?:permitted|allowed|permissible|applicable)"
                         rf"|^\W*(?:\d[\d.)]*\s*)?(?:in\s+(?:the\s+)?case|if|where|when|for)\b[^,.;]{{0,60}}?\b{_JV}\b"
                         rf"|^\W*(?:\d[\d.)]*\s*)?(?:the\s+|all\s+(?:the\s+)?|each\s+|every\s+)?(?:lead\s+|other\s+|individual\s+)?(?:members?|partners?)\s+of\s+(?:the\s+|a\s+|any\s+)?{_JV}\b|^\W*(?:\d[\d.)]*\s*)?(?:the\s+)?lead\s+(?:member|partner)\b")
_ONLY_IF_GOODS = re.compile(r"(?i)\b(?:in\s+(?:the\s+)?case\s+of|for|if\s+the\s+tender\s+is\s+for)\s+(?:the\s+)?(?:procurement|supply|purchase|tenders?)\s+(?:of|for)\s+goods\b|\bin\s+case\s+of\s+goods\b")
_GOODS = re.compile(r"(?i)\b(?:supply|purchase)\s+(?:of|and)\b|\bprocurement\s+of\s+(?!(?:\w+\s+){0,3}?(?:services?|agency|software|solution|consultan\w+|system\s+integrator|service\s+provider|application|portal|erp)\b)|\bhardware\b|\bequipment\b|\bgoods\b")
_SERVICES = re.compile(r"(?i)\bselection\s+of\s+(?:an?\s+)?(?:\w+\s+){0,3}(?:agency|consultant|service\s+provider|system\s+integrator|firm|vendor)|\bservices?\b|\bdevelopment\b|\bimplementation\b|\bconsultancy\b")


_FOREIGN = re.compile(r"(?i)\b(?:foreign|overseas|non-?\s?indian)\s+(?:entit(?:y|ies)|bidders?|firms?|compan(?:y|ies)|tenderers?|agenc(?:y|ies))\b")
_AFTER_AWARD = re.compile(r"(?i)\b(?:within|before|after|prior\s+to|upon|on)\b[^.;]{0,80}?\b(?:letter\s+of\s+(?:intent|award|acceptance)|lo[ai]\b|award|work\s+order|signing|first\s+invoice|commencement)\b")


def only_for_foreign(row: dict) -> bool:
    """Every demand of the row is made on a foreign bidder ('A foreign entity shall register in India within six months ...')."""
    sents = [x for x in re.split(r"(?<=[.;])\s+(?=[A-Z(])", str(row.get("requirement") or "")) if re.search(r"(?i)\b(?:shall|must|should|has\s+to)\b", x)]
    return bool(sents) and all(_FOREIGN.search(x) for x in sents) and not re.search(r"(?i)\bland\s+border|\bnot\s+(?:be\s+)?(?:eligible|allowed|permitted)", str(row.get("requirement") or ""))


def mark_not_applicable(rubric: dict) -> int:
    """A condition that starts from a case the tender itself rules out: 'joint ventures, where permitted' when another row bars
    them; 'in case of procurement of goods' in a tender for services. ``applies_if`` names the case, ``status`` becomes
    not_applicable. When the tender does not decide it the row stays live, with ``applies_if`` filled."""
    rows = [r for r in rubric.get("pq_criteria") or [] if isinstance(r, dict)]
    from .separate import _NO_PARTNERS, bars_partners  # noqa: PLC0415

    def bars(r: dict) -> bool:
        req = str(r.get("requirement") or "")
        return is_bid(r) and not r.get("variants") and not _ONLY_IF_JV.search(req) and bars_partners(req) and any(re.search(rf"(?i){_JV}", m.group(0)) for m in _NO_PARTNERS.finditer(req))

    barred = [r for r in rows if bars(r)]
    said = (rubric.get("tender_meta") or {}).get("consortium_jv_allowed")
    if not barred and isinstance(said, dict) and said.get("allowed") is False and bars_partners(str(said.get("conditions") or "")):
        barred = [{"id": "tender details", "rfp_page": "consortium not allowed"}]  # printed, but in no row of its own
    allows = any(is_bid(r) and re.search(rf"(?i)\b{_JV}\b[^.;]{{0,60}}\b(?:is|are|shall\s+be|may\s+be)\s+(?:allowed|permitted|eligible)\b|\bbids?\s+(?:can|may)\s+be\s+submitted\s+by\s+(?:a\s+)?{_JV}", str(r.get("requirement") or "")) for r in rows)
    meta = rubric.get("tender_meta") or {}
    about = f"{meta.get('title') or ''} {meta.get('executive_brief') or ''}"
    n = 0
    for r in rows:
        req = str(r.get("requirement") or "")
        if not is_bid(r):
            continue
        if only_for_foreign(r):
            r["applies_if"] = "only for a foreign bidder"
            if _AFTER_AWARD.search(req):
                r["stage"] = "post_award"  # what the foreign winner has to do then
            continue
        jv, goods = _ONLY_IF_JV.search(req), _ONLY_IF_GOODS.search(req)
        if not (jv or goods):
            continue
        if not r.get("applies_if"):
            r["applies_if"] = "only for a consortium / joint venture" if jv else "only for the procurement of goods"
        if jv and barred and not allows and r not in barred:
            r["status"] = "not_applicable"
            r["applies_if"] = f"only for a consortium / joint venture, which this tender does not allow ({barred[0].get('id')}, {barred[0].get('rfp_page')})"
        elif goods and not jv and _SERVICES.search(about) and not _GOODS.search(about):
            r["status"] = "not_applicable"
            r["applies_if"] = "only for the procurement of goods; this tender is for services"
        n += r.get("status") == "not_applicable"
    return n


def mark_who_applies(rubric: dict) -> int:
    """``applies_to_bidder_type`` says when a row binds only a consortium, the cloud provider or the OEM, so that it is not
    read as a condition on every bidder. A rule against consortia binds everyone."""
    marked = 0
    for row in rubric.get("pq_criteria") or []:
        if not isinstance(row, dict):
            continue
        have = [str(x).strip().lower() for x in row.get("applies_to_bidder_type") or [] if str(x).strip()]
        if [x for x in have if x != "all"]:
            continue
        req = str(row.get("requirement") or "")
        if _FORBIDS.search(req[:300]):
            continue
        who = next((k for k, rx in _ONLY_FOR.items() if rx.search(req[:300] if k == "consortium" else req)), None)
        if who:
            row["applies_to_bidder_type"] = [who]
            marked += 1
    return marked


def fix_polarity_titles(rubric: dict) -> int:
    """'Consortium Allowed' over a rule that says consortium is not allowed misleads a reader who sees only titles."""
    fixed = 0
    for row in rubric.get("pq_criteria") or []:
        title = str(row.get("title") or "")
        if not isinstance(row, dict) or not re.search(rf"(?i)\b{_JV_WORD}\b", title) or not _TITLE_YES.search(title) \
                or re.search(r"(?i)\b(?:not|no|non|whether|if)\b", title):
            continue
        if _RULE_NO.search(f"{row.get('requirement') or ''} {row.get('source_quote') or ''}"):
            row["title"] = _TITLE_YES.sub(lambda m: "Not " + m.group(1), title, count=1)
            fixed += 1
    return fixed
