"""Facts stay within their quote.

An LLM-written fact is checked against its verified quote:

1. deterministic: every number in the fact must be in the quote, and every claim term (develop, maintain, design,
   integrate, CMS, WCAG, payment gateway, college, company ...) must be in the quote. A missing claim term or number
   -> ``unsupported`` (sure). Otherwise, if most other content words are in the quote (or the document's own
   metadata: client, project, type) -> ``supported``; else ``uncertain``.
2. LLMThing, only for ``uncertain`` / ``unsupported`` facts, in one batched call per criterion: a rewrite using only
   the quote. A rewrite is accepted only if it passes the deterministic check; the model's own "supported" verdict
   is recorded but never accepted on its own.
3. A fact that still is not supported is replaced by a neutral restatement of the quote.

Pattern-generated facts are produced from the parsed quote itself and are not re-checked here.
"""
from __future__ import annotations

import re
from difflib import SequenceMatcher
from typing import Any

from ..rubric.validate import norm
from .garbled import _real_words, contradicts

# claim stems: a fact may only use them when the quote does (groups are accepted as equivalent wording)
CLAIM_GROUPS = [
    ("maintain", "maintenance", "maintainance", "amc", "annual maintenance"),
    ("develop",), ("design",), ("complet",), ("integrat", "interface"), ("host",), ("operat",), ("migrat",),
    ("support",), ("implement", "implemen"), ("deploy",), ("go-live", "go live", "live"), ("certif",),
    ("award",), ("website", "web site", "web portal", "web-portal", "portal", "web"), ("portal", "web portal"),
    ("cms", "content management"), ("wcag", "accessib"), ("gigw",), ("seo", "search engine"),
    ("harden",), ("security", "secur"), ("payment gateway", "payment-gateway"), ("sso", "single sign"),
    ("erp",), ("admission",), ("examination",), ("recruit",), ("responsive",),
    ("university",), ("college",), ("school",), ("institut",), ("education",), ("compan",), ("private",),
    ("autonomous",), ("mobile",), ("e-commerce", "ecommerce", "e commerce"), ("redesign",), ("upgrad",),
]
_STOP = set("the a an of and or in on for to with by from as at be is are was were this that these those its it "
            "their has have had which who whom into under over per via also any all document documents bidder "
            "vendor company's project projects client work works services service letter dated date confirms "
            "confirm states shows show involves involved includes include including scope provided provides".split())
_NUM = re.compile(r"\d[\d,./-]*\d|\d")


def _digits(s: str) -> list[str]:
    return [re.sub(r"\D", "", m) for m in _NUM.findall(s) if len(re.sub(r"\D", "", m)) >= 2]


def _words(s: str) -> list[str]:
    return [w for w in re.findall(r"[a-z][a-z\-]{3,}", s) if w not in _STOP]


def _has(term: str, q: str, q_words: list[str]) -> bool:
    """Term in the quote: exact prefix match, or each word close to a quote word the scan misread ('ponal' ~ 'portal').
    A real word is never a misreading of another ('cost' is not 'host', 'co-operative' is not 'operate')."""
    if re.search(rf"\b{re.escape(term)}" + (r"(?!at)" if term == "design" else ""), q):  # 'designated' is not 'designed'
        return True
    parts = term.split()
    return all(any(len(w) >= 4 and (qw.startswith(w) or (len(qw) >= 4 and _misread(qw) and
                                                          SequenceMatcher(None, w, qw[:len(w) + 2]).ratio() >= 0.7))
                   for qw in q_words) for w in parts)


def _misread(word: str) -> bool:
    real = _real_words()
    return not word.startswith("cooperat") and word not in real and not all(p in real for p in word.split("-")) and word.replace("-", "") not in real


_TO_COMPLETE = re.compile(r"\b(?:to\s+be|(?:shall|will|must|should|may|can)\s+(?:be\s+)?|yet\s+to\s+be|not\s+(?:yet\s+)?(?:been\s+)?|to)\s*complet\w+")
_COMPLETED = re.compile(r"\bcompleted\b|\bcompletion\b")


def check_fact(fact: str, quote: str, meta_text: str = "") -> dict[str, Any]:
    """{status: supported|uncertain|unsupported, missing_terms, missing_numbers, coverage}."""
    f = re.sub(r"\bco[\s-]+operat", "cooperat", norm(fact))  # 'co-operative' says nothing of operating
    q = re.sub(r"\s*…\s*", " ", norm(quote))  # a composite quote's gap is not a word
    q = re.sub(r"\bco[\s-]+operat", "cooperat", q)
    q_words = [w for w in re.findall(r"[a-z][a-z\-]+", q) if not w.startswith("designat")]  # not 'designed'
    q_digits = re.sub(r"\D", " ", re.sub(r"(?<=\d)[,./-](?=\d)", "", q))
    missing_numbers = [d for d in _digits(f) if d not in q_digits.split() and d not in re.sub(r"\D", "", q)]
    missing_terms = []
    for group in CLAIM_GROUPS:
        used = [t for t in group if re.search(rf"\b{re.escape(t)}", f)]
        if used and not any(_has(t, q, q_words) for t in group):
            missing_terms.append(used[0])
    if re.search(r"\bcompleted\b", f) \
            and not _TO_COMPLETE.search(f) and _TO_COMPLETE.search(q) and not _COMPLETED.search(_TO_COMPLETE.sub(" ", q)):
        missing_terms.append("completed")  # 'is to be completed by March' told as 'completed'
    context = q + " " + norm(meta_text)
    words = _words(f)
    present = [w for w in words if w[:5] in context]
    coverage = len(present) / len(words) if words else 1.0
    # 'shall not operate' told as 'operates', or a 'not' the quote does not have: the opposite statement
    opposite = contradicts(fact, quote)
    if missing_terms or missing_numbers or opposite:
        status = "unsupported"
    elif coverage >= 0.6:
        status = "supported"
    else:
        status = "uncertain"
    return {"status": status, "missing_terms": missing_terms, "missing_numbers": missing_numbers,
            "coverage": round(coverage, 2), **({"negation_differs": True} if opposite else {})}


def neutral_fact(quote: str) -> str:
    words = " ".join(quote.split()).split(" ")
    return "Document states: “" + " ".join(words[:30]) + ("…" if len(words) > 30 else "") + "”"


ENTAIL_SYSTEM = (
    "You check whether short facts are fully supported by their quotes. For each item: 'supported' is true only if "
    "every claim in the fact (actions such as developed/maintained/integrated, client type, numbers, dates, "
    "standards) is stated in the quote. If not, write 'rewrite': the same fact using ONLY what the quote states "
    "(no added claims, keep it short). Reply with JSON {\"items\": [{\"id\": \"...\", \"supported\": true|false, "
    "\"rewrite\": \"...\"}]}.")


def check_items(items: list[dict[str, Any]], llm=None, section: str | None = None) -> dict[str, int]:
    """Check every LLM-extracted evidence item in place: sets ``fact_check`` and fixes ``fact``. Returns counts."""
    counts = {"supported": 0, "rewritten": 0, "replaced": 0}
    pending = []
    for e in items:
        if e.get("extracted_by") != "llm":
            continue
        meta = " ".join(str(e.get(k) or "") for k in ("client", "project_title", "document_type"))
        res = check_fact(e.get("fact") or "", e["quote"], meta)
        e["fact_check"] = {"status": res["status"], "method": "terms", "missing_terms": res["missing_terms"],
                           "missing_numbers": res["missing_numbers"], "coverage": res["coverage"]}
        if res["status"] == "supported":
            counts["supported"] += 1
        else:
            pending.append((e, meta))
    answers: dict[str, dict] = {}
    if pending and llm is not None and llm.enabled:
        body = "\n".join(f"[{e['id']}] fact: {e.get('fact')}\n    quote: \"{e['quote'][:500]}\"" for e, _ in pending)
        got = llm.json_call("fact_check", ENTAIL_SYSTEM, body, max_tokens=200 + 120 * len(pending), section=section)
        for a in (got or {}).get("items") or []:
            if isinstance(a, dict) and a.get("id"):
                answers[str(a["id"])] = a
    for e, meta in pending:
        a = answers.get(e["id"])
        original = e.get("fact")
        # the LLM saying "supported" is not enough (it has confirmed facts that add claims): an uncertain or
        # unsupported fact is kept only as a rewrite that passes the deterministic check
        rewrite = str((a or {}).get("rewrite") or "").strip()
        if rewrite and check_fact(rewrite, e["quote"], meta)["status"] == "supported":
            e["fact"] = rewrite
            e["fact_check"].update(status="rewritten", method="terms+llm", original_fact=original)
            counts["rewritten"] += 1
        else:
            e["fact"] = neutral_fact(e["quote"])
            e["fact_check"].update(status="replaced", method="terms" + ("+llm" if a else ""), original_fact=original)
            counts["replaced"] += 1
    return counts
