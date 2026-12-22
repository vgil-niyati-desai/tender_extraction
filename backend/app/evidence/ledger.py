"""Condition ledger: split a criterion into separately checkable conditions, each carrying the exact tender words.

* The text judged is the requirement's own sentences: lists of documents to submit and (for technical-scoring items)
  marking clauses are removed first, so they never become conditions.
* An LLM proposes the conditions; code keeps a condition only when its ``tender_words`` are found in that text
  (whitespace / case / dash normalised). Rejected proposals are logged.
* A completeness check in code then finds every requirement-bearing phrase (numbers with units, amounts,
  registrations, certificates, financial measures, listings, client types, completion words, counts, office, staff,
  entity, declarations, periods). A phrase no kept condition covers becomes a ``not checked`` condition, so nothing
  the criterion asks for is silently skipped.
"""
from __future__ import annotations

import re
from typing import Any

STATUSES = ("proven", "close", "not_proven", "contradicted", "declaration", "not_checked", "not_applicable")
KINDS = ("applicability", "entity", "age", "registration", "financial", "certificate", "listing", "subject", "client_type", "value",
         "period", "count", "completion", "scope", "place", "staff", "years_experience", "declaration", "other")
# conditions judged per past project (the rest are judged on company documents)
PROJECT_KINDS = {"subject", "client_type", "value", "period", "completion", "scope"}

_DOC_LIST = re.compile(r"\bcop(?:y|ies)\b|documents?\s+(?:to\s+be|required)|to\s+be\s+(?:submitted|enclosed|uploaded|"
                       r"attached)|supporting\s+documents?|\bproof\s*:|\bevidence\s*:|self[-\s]attested", re.I)
_DOC_HEAD = re.compile(r"documents?\s+to\s+be\s+(?:submitted|furnished|enclosed)|documentary\s+evidence\s*(?:to\s+be|:)|"
                       r"supporting\s+documents?\s*:|evidence\s+required\s*:", re.I)
# marking clauses of technical-scoring items: '1 project: 8', '2 or more projects: 10', 'Government Project: 15',
# '>= 5 Cr - 10 marks', 'a) ... = 5 marks'
_MARKS = re.compile(r"(?:(?:^|[;.\s])(?:[a-e]\)|\([a-e]\)|[ivx]+\))?[^;.]{0,60}?(?::|=|-|–)\s*\d+(?:\.\d+)?\s*"
                    r"(?:marks?)?\s*(?=;|\.|$|\s[A-Z0-9(]))|\b\d+(?:\.\d+)?\s*marks?\b[^;.]*", re.I)


def norm(s: str) -> str:
    s = (s or "").replace("\u2010", "-").replace("\u2011", "-").replace("\u2013", "-").replace("\u2014", "-")
    s = s.replace("\u2019", "'").replace("\u2018", "'").replace("\u201c", '"').replace("\u201d", '"')
    s = re.sub(r"-\s+", "-", s)
    return re.sub(r"\s+", " ", s).strip().lower()


# a sentence that only names the proof documents ('Work Orders/Contracts and Completion/Go-Live Certificates from the
# client, in Form F-4'): no requirement verb, mostly document nouns
_PROOF_NOUNS = re.compile(r"work\s*orders?|purchase\s+orders?|contracts?|agreements?|certificates?|letters?\s+of|"
                          r"\bLoIs?\b|\bPOs?\b|go-?live|completion|testimonials?|form\s+[A-Z]?-?\d+|from\s+the\s+client",
                          re.I)
_REQ_VERB = re.compile(r"\b(?:must|should|shall|have|has|having|minimum|at\s+least|not\s+less|experience|undertaken|"
                       r"executed|completed\s+(?:at\s+least|minimum))\b", re.I)


def proof_list_sentence(s: str) -> bool:
    words = re.findall(r"[A-Za-z]{3,}", s)
    if not words or _REQ_VERB.search(s):
        return False
    covered = sum(len(m.group(0)) for m in _PROOF_NOUNS.finditer(s))
    return covered >= 0.45 * len(re.sub(r"[^A-Za-z]", "", s))


# 'as evidenced by the certificate of ...': the rest of the clause names proof documents, not a condition
_EVIDENCED_BY = re.compile(r",?\s*\(?\s*(?:as\s+)?(?:evidenced|supported|substantiated)\s+by\b[^.;]*", re.I)
# a clause that applies only to another class of bidder
APPLIES_RX = re.compile(r"\b(?:for|in\s+case\s+of|in\s+respect\s+of)\s+(?:the\s+)?(?:foreign|overseas|international|"
                        r"consortium|JV|joint\s+venture|MSEs?|MSMEs?|start-?ups?)\b[^.;:]*|land\s+border", re.I)


def in_proof_list(sentence: str, proof: str) -> bool:
    """The sentence repeats the row's own list of documents to submit (evidence_required)."""
    t = norm(sentence).strip(" .;")
    if len(t) < 12 or not proof:
        return False
    if t in proof:
        return True
    words = set(re.findall(r"[a-z0-9]{3,}", t))
    return bool(words) and len(words & set(re.findall(r"[a-z0-9]{3,}", proof))) / len(words) >= 0.85


def condition_text(row: dict[str, Any], kind: str = "PQ") -> str:
    """The requirement's own sentences: no document lists, no marking clauses."""
    text = row.get("requirement") if kind == "PQ" else (row.get("description") or row.get("requirement"))
    text = str(text or "")
    text = _DOC_HEAD.split(text, maxsplit=1)[0]
    sentences = re.split(r"(?<=[.;])\s+(?=[A-Z(])", text)
    proof = norm(str(row.get("evidence_required") or ""))
    sentences = [_EVIDENCED_BY.sub("", s) for s in sentences]
    keep = [s for s in sentences if not _DOC_LIST.search(s) and not proof_list_sentence(s)
            and not in_proof_list(s, proof)]
    out = " ".join(keep)
    if kind == "TQ":
        out = marks_stripped(out)
    return re.sub(r"\s+", " ", out).strip()


def marks_stripped(text: str) -> str:
    """Drop marking clauses ('1 project: 8; 2 or more projects: 10', 'Government Project: 15')."""
    parts = re.split(r"(?<=[.;])\s*", text)
    keep = []
    for p in parts:
        if re.search(r"(?::|=|-|–)\s*\d+(?:\.\d+)?\s*(?:marks?)?\s*[;.]?\s*$", p.strip()) and \
                len(re.sub(r"[^A-Za-z]", "", p)) < 60:
            continue
        p = re.sub(r"\s*\b\d+\s*(?:or\s+more\s+)?projects?\s*:\s*\d+(?:\.\d+)?\s*;?", " ", p, flags=re.I)
        p = re.sub(r"\s*\b(?:Government|Govt\.?)\s+Project\s*:\s*\d+(?:\.\d+)?\s*;?", " ", p, flags=re.I)
        keep.append(p)
    return re.sub(r"\s+", " ", " ".join(keep)).strip()


DECLARATION_RX = (r"affidavit|undertaking|self[-\s]declaration|\bdeclar\w+|not\s+(?:been\s+)?blacklisted|blacklist\w*|"
                  r"insolven\w*|liquidation|bankrupt\w*|debarred|not\s+under\s+(?:any\s+)?(?:legal\s+)?proceedings")
# requirement-bearing phrases (name, regex): every match must be covered by a condition's tender words
PHRASES: list[tuple[str, re.Pattern]] = [(n, re.compile(r, re.I)) for n, r in [
    ("period", r"\b(?:last|past|preceding|previous)\s+(?:\(?\d{1,2}\)?|one|two|three|four|five|six|seven|eight|nine|"
               r"ten)\s*(?:\(\s*\w+\s*\)\s*)?(?:financial\s+|fiscal\s+|calendar\s+)?years?\b|\bas\s+on\s+\d{1,2}(?:st|nd|rd|th)?"
               r"\s*[a-z]+\s*,?\s*\d{4}|\bas\s+on\s+\d{1,2}[./-]\d{1,2}[./-]\d{2,4}"
               r"|\bsince\s+(?:last\s+)?\d{1,2}\s*(?:\(\s*\w+\s*\)\s*)?years"),
    ("years", r"\b(?:minimum|min\.?|at\s+least|atleast|more\s+than|over)\s+(?:of\s+)?\(?\d{1,2}\)?\s*(?:\(\s*\w+\s*\)"
              r"\s*)?years?\b|\b\d{1,2}\s*\+?\s*years?\s+(?:of\s+)?(?:experience|old|standing|existence)"),
    ("amount", r"(?:Rs\.?|INR|₹)\s*[\d,]+(?:\.\d+)?\s*(?:/-)?\s*(?:crores?|cr\b|lakhs?|lacs?)?|\b[\d,]+(?:\.\d+)?\s*"
               r"(?:crores?|cr\b|lakhs?|lacs?)\b"),
    ("percent", r"\b\d+(?:\.\d+)?\s*%|\bper\s*cent\b"),
    ("registration", r"\bGST(?:IN)?\b|\bPAN\b|\bITRs?\b|income[\s-]*tax\s+returns?|\bEPF\b|\bESI[C]?\b|\bTAN\b|"
                     r"labour\s+licen[cs]e|shop\s+(?:and|&)\s+establishment"),
    ("certificate", r"\bISO[\s/:-]*\d{4,5}(?:[-:]\d{1,4})*|\bCMMI\b|\bSTQC\b|CERT-?In"),
    ("financial", r"turnover|net[\s-]*worth|solvency|profit[\s-]*making|net\s+profit|\beroded\b|\bprofitable\b"),
    ("listing", r"published\s+on|listed\s+on|official\s+(?:\w+\s+){0,2}(?:web\s*site|portal|site)|empanel\w*"),
    ("client_type", r"\b(?:government|govt\.?|PSUs?|public\s+sector|semi[-\s]government|ministr\w+|"
                    r"departments?|local\s+bod(?:y|ies)|statutory\s+bod(?:y|ies)|autonomous)\b"),
    ("completion", r"\b(?:completed|completion|go-?live|in\s+production|live\s+(?:use|operation)|operational|"
                   r"successfully\s+(?:executed|implemented|undertaken|completed))\b"),
    ("count", r"\b(?:\(?\d{1,2}\)?|one|two|three|four|five)\s*(?:\(\s*\w+\s*\)\s*)?(?:nos?\.?\s*(?:of\s+)?)?"
              r"(?:similar\s+|such\s+|government\s+|govt\.?\s+)?(?:projects?|assignments?|works|orders|"
              r"implementations?|clients?)\b"),
    ("place", r"\boffice\s+(?:in|at)\b|registered\s+office|branch\s+office|\boffice\b[^.;]{0,30}\b(?:state|city|district)"),
    ("staff", r"\b\d+\s*(?:\+\s*)?(?:\(\s*\w+\s*\)\s*)?(?:full[-\s]time\s+|technical\s+|IT\s+|qualified\s+)?(?:employees|"
              r"professionals|staff|personnel|engineers|resources|manpower)\b|\bon\s+(?:its|their|the)\s+"
              r"(?:pay\s*roll|rolls)\b"),
    ("entity", r"companies\s+act|\bLLP\b|partnership|proprietor\w*|registered\s+(?:in\s+India\s+)?under|"
               r"incorporated|legal\s+entity"),
    ("declaration", DECLARATION_RX),
]]


def phrases(text: str) -> list[dict[str, Any]]:
    """Requirement-bearing phrases with their spans in ``norm(text)``."""
    t = norm(text)
    out = []
    for name, rx in PHRASES:
        for m in rx.finditer(t):
            out.append({"kind": name, "text": m.group(0).strip(), "start": m.start(), "end": m.end()})
    out.sort(key=lambda p: (p["start"], -p["end"]))
    return out


def find_span(words: str, text: str) -> tuple[int, int] | None:
    """Span of the tender words in the normalised text (exact after normalisation; then ignoring punctuation)."""
    t, w = norm(text), norm(words)
    if not w:
        return None
    i = t.find(w)
    if i >= 0:
        return i, i + len(w)
    # punctuation-insensitive: map stripped positions back to the normalised text
    keep = [(k, ch) for k, ch in enumerate(t) if ch.isalnum()]
    stripped = "".join(ch for _, ch in keep)
    ws = "".join(ch for ch in w if ch.isalnum())
    if len(ws) < 3:
        return None
    j = stripped.find(ws)
    if j < 0:
        return None
    return keep[j][0], keep[j + len(ws) - 1][0] + 1


SPLIT_SYSTEM = (
    "You split ONE tender eligibility or scoring criterion into its separate checkable conditions, for a bidder "
    "checking its own documents. Each condition is ONE thing that a document must show. Copy the tender's own words "
    "for it into tender_words EXACTLY (a contiguous piece of the criterion text, verbatim, 2-25 words). Kinds:\n"
    "entity (legal form, e.g. company under the Companies Act), age (registered/in existence since N years), "
    "registration (GST, PAN, income-tax return, EPF, ESI ...: one condition EACH), financial (turnover, net worth, "
    "profit, erosion, solvency: one condition each measure), certificate (ISO/CMMI/... type, level, version, "
    "validity), listing (published / listed on an official site or register), subject (the kind of work or system a "
    "past project must be), client_type (who the client must be), value (minimum contract value and its basis), "
    "period (a look-back window such as 'last five financial years'), count (how many projects), completion "
    "(completed / go-live / in production), scope (a scope a certificate or project must cover, e.g. 'integration "
    "with existing Government applications'), place (office in a place, or work in a place), staff (number or kind "
    "of employees), years_experience ('N years of experience in X'), declaration (affidavit, undertaking, "
    "self-declaration, not blacklisted), other.\n"
    "A condition that applies only to another class of bidder (foreign bidders, a consortium or JV, start-ups, MSEs) "
    "is kind applicability, with the clause's opening words as tender_words. "
    "Negative undertakings (not blacklisted, not under insolvency or liquidation, not debarred) are declaration. "
    "Rules: split 'A and B' into two conditions when both must be shown. Alternatives ('A or B', 'A/B') stay ONE "
    "condition whose tender_words include all the options. Do NOT make conditions from lists of documents to submit, "
    "headings, marks, or consequences ('any deviation would lead to disqualification'). A period or 'as on' date "
    "that only qualifies another condition (turnover in the last 3 FYs, registered since 7 years as on a date) goes "
    "INSIDE that condition's tender_words, not as a condition of its own; a period is its own condition only as the "
    "window for past projects. applies_to is 'project' for "
    "conditions a single past project must meet (subject, its client, value, period, completion, project scope), "
    "else 'company'. core=true for the main thing the criterion asks (the subject of experience, the certificate "
    "type, the financial measure, the entity type), false otherwise.\n"
    'Reply JSON: {"conditions": [{"kind": "...", "tender_words": "...", "must_show": "<what proof must show, one '
    'line>", "applies_to": "project|company", "core": true|false}]}')


def split(llm, crit_id: str, text: str) -> dict[str, Any]:
    """Conditions with verified tender words, plus the completeness check. ``llm`` may be disabled (None reply):
    then every requirement phrase becomes a not-checked condition."""
    got = llm.json_call("ledger_split", SPLIT_SYSTEM, f"Criterion text:\n{text}", model=llm.judge_model,
                        max_tokens=2500, section=crit_id) if text else None
    kept, rejected = [], []
    proposals = list((got or {}).get("conditions") or [])
    first = _keep(proposals, text, [], [])
    missing = [p["text"] for p in phrases(text) if not p["text"].startswith("as on") and not any(
        c["span"][0] <= p["start"] + 1 and p["end"] <= c["span"][1] + 1 or (p["start"] < c["span"][1] and c["span"][0] < p["end"])
        for c in first[0])]
    if got and missing:  # one retry: the splitter is shown the phrases no condition covers
        more = llm.json_call("ledger_split_missing", SPLIT_SYSTEM, f"Criterion text:\n{text}\n\nYour conditions so "
                             f"far: {[c['tender_words'] for c in first[0]]}\nThese requirement phrases are covered by "
                             f"none of them: {missing}. Return ONLY the additional conditions needed (none for "
                             f"phrases that only qualify an existing condition).", model=llm.judge_model,
                             max_tokens=1500, section=crit_id)
        proposals += list((more or {}).get("conditions") or [])
    kept, rejected = _keep(proposals, text, [], [])
    return complete(text, kept, rejected)


def _keep(proposals: list, text: str, kept: list, rejected: list) -> tuple[list, list]:
    for c in proposals:
        if not isinstance(c, dict):
            continue
        words = str(c.get("tender_words") or "").strip()
        span = find_span(words, text)
        if span is None and re.search(r"\.\.\.|…", words):  # 'A ... B': every fragment in order
            frags = [f.strip() for f in re.split(r"\.\.\.|…", words) if f.strip()]
            spans = [find_span(f, text) for f in frags]
            if frags and all(spans) and all(spans[i][0] < spans[i + 1][0] for i in range(len(spans) - 1)):
                span = (spans[0][0], spans[-1][1])
        kind = str(c.get("kind") or "other").strip().lower()
        if kind not in KINDS:
            kind = "other"
        if span is None:
            rejected.append({"tender_words": words, "kind": kind, "reason": "tender words not found in the criterion"})
            continue
        if any(k["span"] == span and k["kind"] == kind for k in kept):
            continue
        applies = "project" if (str(c.get("applies_to")) == "project" or kind in ("years_experience", "subject")) and \
            kind not in ("certificate", "listing", "entity", "registration", "financial", "staff", "age") else "company"
        opt = c.get("option")
        kept.append({"kind": kind, "tender_words": words, "must_show": str(c.get("must_show") or "")[:300],
                     "applies_to": applies, "core": bool(c.get("core")), "span": span, "source": "llm",
                     "option": str(opt) if opt not in (None, "", "null") else None})
    return kept, rejected


def complete(text: str, kept: list[dict[str, Any]], rejected: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Completeness check in code: every requirement-bearing phrase must lie inside some condition's tender words;
    an uncovered phrase becomes a ``not checked`` condition."""
    uncovered = []
    t = norm(text)
    for m in APPLIES_RX.finditer(t):  # one condition for the whole clause (to the end of its sentence)
        end = len(t)
        nxt = re.search(r"(?<=[.;])\s+(?=for\s+domestic|the\s+bidder|bidder)", t[m.end():])
        if nxt:
            end = m.end() + nxt.start()
        if not any(c["span"][0] <= m.start() < c["span"][1] for c in kept):
            kept = kept + [{"kind": "applicability", "tender_words": m.group(0)[:120], "must_show": "whether the "
                            "bidder is in this class", "applies_to": "company", "core": False,
                            "span": (m.start(), m.start() + len(m.group(0)[:120])), "source": "completeness_check",
                            "option": None, "clause_end": end}]
    for c in kept:
        if c["kind"] == "applicability" and "clause_end" not in c:
            nxt = re.search(r"(?<=[.;])\s+(?=for\s+domestic|the\s+bidder|bidder)", t[c["span"][1]:])
            c["clause_end"] = c["span"][1] + nxt.start() if nxt else len(t)
    for p in phrases(text):
        if any(c["kind"] == "applicability" and c["span"][0] <= p["start"] < c.get("clause_end", 0) for c in kept):
            continue
        if any(c["span"][0] <= p["start"] and p["end"] <= c["span"][1] + 1 for c in kept):
            continue
        if any(u["start"] <= p["start"] and p["end"] <= u["end"] for u in uncovered):
            continue
        if any(p["start"] < c["span"][1] and c["span"][0] < p["end"] for c in kept):
            continue  # overlaps a condition's words: the condition holds the phrase (partly), not a skipped one
        uncovered.append(p)
    if not any(c["kind"] in ("subject", "years_experience") for c in kept):
        for c in kept:  # project conditions exist only where a past project's kind of work is asked
            c["applies_to"] = "company" if c["kind"] != "years_experience" else c["applies_to"]
    conds = list(kept)
    qualifiers = []
    for u in uncovered:
        if u["kind"] == "period" and u["text"].startswith("as on") and kept:
            qualifiers.append(u["text"])  # a reference date qualifies the neighbouring condition, not a condition
            continue
        kind = {"years": "age", "amount": "value", "percent": "financial"}.get(u["kind"], u["kind"])
        if kind not in KINDS:
            kind = "other"
        conds.append({"kind": kind, "tender_words": u["text"], "must_show": "", "applies_to": "company",
                      "core": False, "span": (u["start"], u["end"]), "source": "completeness_check",
                      "forced_status": "declaration" if kind == "declaration" else "not_checked"})
    conds.sort(key=lambda c: c["span"][0])
    if conds and not any(c["core"] for c in conds):
        for c in conds:  # the first substantive condition is the core one when the splitter named none
            if c["kind"] not in ("declaration", "period", "count") and c["source"] == "llm":
                c["core"] = True
                break
    for i, c in enumerate(conds, 1):
        c["id"] = f"C{i}"
        c["span"] = list(c["span"])
    return {"text": text, "conditions": conds, "rejected": rejected or [],
            "uncovered_phrases": [u["text"] for u in uncovered], "qualifiers": qualifiers}
