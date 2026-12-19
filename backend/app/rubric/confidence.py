"""Confidence gating: every extracted item is 'verified' or 'review', with short stable reason codes, decided only from
source evidence (the model never grades itself). Checks are exact about content but tolerant of format: the shared
date parser, digits without separators, lakh / crore and number words are used everywhere, so an item is not sent to
review for a cosmetic difference.

Reason codes: no_exact_span, unconfirmed_ocr, no_clause_number, clause_not_located, number_not_in_clause,
printed_max_mismatch, total_mismatch, group_mismatch, flagged_by_validation, amendment_file_unknown,
amendment_text_not_found, change_not_applied, conflict, inferred_no_evidence, method_not_in_text, schedule_mismatch.
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any

from .page_reader import UNCONF
from .validate import (_AMOUNT, amounts_in, _MAX_MARKS, _NUMWORD, _UNIT, Sources, _match_amendment, _value_found, _value_key, dates_in,
                       find_text, norm, num, number_in, relax, schedule, words_to_number)

ROW_FLAGS = {"value_not_in_source": "number_not_in_clause", "evidence_missing": "no_exact_span",
             "unconfirmed_value": "unconfirmed_ocr", "amendment_row": "amendment_text_not_found",
             "max_marks": "printed_max_mismatch"}
_NUM_TOKEN = re.compile(r"\d[\d,]*(?:\.\d+)?(?:[-/]\d+)*")
_WORD_NUMS = re.compile(rf"\b{_NUMWORD}(?:[\s-]+(?:and[\s-]+)?{_NUMWORD})*\b", re.I)


def _digits(text: str) -> str:
    """Digit groups joined across commas only ('15,00,000' -> '1500000'); '20 10' stays two numbers."""
    return re.sub(r"(?<=\d),(?=\d)", "", norm(text))


def _values(text: str) -> set[float]:
    """Numbers a text states in words or with a lakh / crore / million unit (plain digits are matched by
    ``number_in``, which does not take '25' out of '2024-25')."""
    vals = {round(float(m.group(1).replace(",", "")) * _UNIT.get(m.group(2).lower().rstrip("."), 1), 2)
            for m in _AMOUNT.finditer(text or "") if m.group(2)}
    for m in _WORD_NUMS.finditer(text or ""):
        w = words_to_number(m.group(0))
        if w is not None:
            vals.add(float(w))
    return vals


def number_ok(token: str, text: str, digits: str, values: set[float]) -> bool:
    t = token.replace(",", "")
    v = num(t) if re.fullmatch(r"\d+(?:\.\d+)?", t) else None
    if v is not None:
        return number_in(v, digits) or v in values
    return bool(re.search(rf"(?<![\d.]){re.escape(t)}(?![\d])", digits))  # e.g. '2022-23', '1956/2013' 


def _numbers_ok(source: str, *texts: Any) -> bool:
    digits, values = _digits(source), _values(source)
    for t in texts:
        if isinstance(t, (int, float)) and not isinstance(t, bool):
            if t == 0:
                continue  # 0 encodes "positive" / "nil", not a printed number
            t = str(int(t)) if float(t).is_integer() else f"{t:g}"
        for tok in _NUM_TOKEN.findall(str(t or "")):
            if not number_ok(tok, source, digits, values):
                return False
    return True


def _near(pages: list, keywords: str, match) -> bool:
    """True when `match(window)` holds for a window of text around a keyword on any page."""
    kw = re.compile(keywords, re.I)
    for p in pages:
        for m in kw.finditer(p.text):
            if match(p.text[max(0, m.start() - 160): m.end() + 220]):
                return True
    return False


def _text_found(value: str, pages: list) -> bool:
    """A text value is on a page: word for word, as a compact string (references), or >= 80% of its words on one page
    (all of them for a short value such as 'Patna')."""
    if find_text(value, pages, True):
        return True
    compact = re.sub(r"\W+", "", value.lower())
    if len(compact) >= 6 and any(compact in re.sub(r"\W+", "", p.text.lower()) for p in pages):
        return True
    words = set(re.findall(r"[a-z0-9]+", norm(value)))
    need = len(words) if len(words) < 4 else 0.8 * len(words)
    return bool(words) and any(len(words & set(re.findall(r"[a-z0-9]+", p.n))) >= need for p in pages)


def _status(reasons: list[str]) -> dict[str, Any]:
    reasons = sorted(set(reasons))
    return {"status": "review" if reasons else "verified", "reasons": reasons}


def assess(rubric: dict, sources: Sources, rows_info: list[dict], warnings: list[dict], problem: str,
           key_dates: dict) -> dict[str, Any]:
    info = {r["id"]: r for r in rows_info}
    flags: dict[str, set[str]] = {}
    cosmetic = re.compile(r"slab \d+ (?:min|max) =|= 0 not found")  # encodings of '>7' / open bounds / 'positive'
    for w in warnings:
        if w.get("row") and w.get("check") in ROW_FLAGS and not cosmetic.search(w.get("message") or ""):
            flags.setdefault(w["row"], set()).add(ROW_FLAGS[w["check"]])
    all_pages = sources.base + [p for _, pgs in sources.amendments for p in pgs]
    by_key = {(p.file, p.page): p for p in all_pages}
    em = rubric.get("evaluation_method") or {}
    tq = rubric.get("tq_criteria") or []
    tq_sum = sum(num(c.get("max_marks")) or 0.0 for c in tq if not c.get("is_group"))
    total = num(em.get("total_technical_marks"))
    total_ok = not tq or (total is not None and abs(tq_sum - total) < 0.01 and "technical rows add up" not in (problem or ""))

    def evidence_text(row: dict) -> str:
        spans = row.get("source_spans") or []
        if row.get("clause_text"):
            return row["clause_text"]
        texts = []
        for sp in spans:  # no located clause: the span pages (and the next page, for tables)
            p = by_key.get((sp["file"], sp["page"]))
            if p:
                texts.append(p.text)
                nxt = by_key.get((sp["file"], sp["page"] + 1))
                texts.append(nxt.text if nxt else "")
        return "\n".join(texts)

    def common(row: dict, reasons: list[str]) -> str:
        spans = row.get("source_spans") or []
        if not spans:
            reasons.append("no_exact_span")
        if any(UNCONF in (sp.get("text") or "") for sp in spans):
            reasons.append("unconfirmed_ocr")
        reasons.extend(flags.get(row.get("id"), set()))
        return evidence_text(row)

    review_items: list[dict] = []

    def record(section: str, item: str, conf: dict, page: Any = None) -> None:
        if conf["status"] == "review":
            review_items.append({"section": section, "item": item, "reasons": conf["reasons"], "page": page})

    for row in rubric.get("pq_criteria") or []:
        reasons: list[str] = []
        text = common(row, reasons)
        amended = info.get(row.get("id"), {}).get("evidence_status") == "found_in_amendment"
        if not str(row.get("rfp_sl_no") or "").strip():
            reasons.append("no_clause_number")
        elif not row.get("clause_text") and not amended:
            reasons.append("clause_not_located")
        nr = row.get("numeric_rule") if isinstance(row.get("numeric_rule"), dict) else {}
        if text and not _numbers_ok(text, row.get("requirement"), nr.get("min_value"), nr.get("max_value"),
                                    " ".join(map(str, nr.get("years") or []))):
            reasons.append("number_not_in_clause")
        row["confidence"] = _status(reasons)
        record("eligibility", row.get("id"), row["confidence"], row.get("rfp_page"))

    for row in tq:
        reasons = []
        text = common(row, reasons)
        if not total_ok:
            reasons.append("total_mismatch")
        if row.get("group_mismatch"):
            reasons.append("group_mismatch")
        printed = {float(v) for v in _MAX_MARKS.findall(row.get("clause_text") or "")}
        same = [c for c in tq if str(c.get("rfp_sl_no") or "") == str(row.get("rfp_sl_no") or "")]
        if len(printed) == 1 and len(same) == 1 and not row.get("is_group") \
                and abs((num(row.get("max_marks")) or 0) - printed.pop()) > 0.01:
            reasons.append("printed_max_mismatch")
        marks = [s.get("marks") for s in row.get("slabs") or []] + [row.get("marks_per_unit"), row.get("cap")]
        if not row.get("is_group"):
            marks.append(row.get("max_marks"))
        if text and not _numbers_ok(text, *[m for m in marks if m is not None]):
            reasons.append("number_not_in_clause")
        row["confidence"] = _status(reasons)
        record("technical", row.get("id"), row["confidence"], row.get("rfp_page"))

    row_texts = [relax(" ".join(str(r.get(k) or "") for k in ("requirement", "description", "source_quote", "clause_text")))
                 for r in (rubric.get("pq_criteria") or []) + tq]
    for i, c in enumerate(rubric.get("corrigenda_changes") or []):
        reasons = []
        ai = _match_amendment(c.get("source_file"), sources)
        if ai is None:
            reasons.append("amendment_file_unknown")
        elif not _value_found(c.get("after"), sources.amendment_text(sources.amendments[ai][0])):
            reasons.append("amendment_text_not_found")
        if str(c.get("impact") or "").lower() in ("eligibility", "technical", "pq", "tq", "criteria") and c.get("after"):
            after = str(c["after"])
            toks = _NUM_TOKEN.findall(after)
            applied = any(all(number_ok(t, rt, _digits(rt), _values(rt)) for t in toks) for rt in row_texts) if toks \
                else any(relax(after)[:60] in rt for rt in row_texts)
            if not applied:
                reasons.append("change_not_applied")
        c["confidence"] = _status(reasons)
        record("amendments", f"{c.get('source_file')}: {str(c.get('clause_ref') or c.get('after'))[:50]}", c["confidence"])

    field_conf: dict[str, dict] = {}
    meta = rubric.get("tender_meta") or {}
    sources_by_field = meta.get("field_sources") if isinstance(meta.get("field_sources"), dict) else {}
    amb_text = " ".join(str(a.get("issue") or "") for a in rubric.get("ambiguities") or [] if a.get("origin") == "validation")
    sub = [d for d in key_dates.get("submission") or []]
    opn = [d for d in key_dates.get("opening") or []]
    labels = {
        "original_submission_date": (r"last\s+date|due\s+date|deadline|closing|submission", "date"),
        "final_submission_date": (r"last\s+date|due\s+date|deadline|closing|submission", "date"),
        "original_bid_open_date": (r"open", "date"), "final_bid_open_date": (r"open", "date"),
        "tender_fee": (r"fee|cost\s+of\s+(?:the\s+)?(?:tender|bid|rfp)|document\s+(?:fee|cost|price)", "amount"),
        "processing_fee": (r"processing|portal|e-?proc|tpf|service\s+charge", "amount"),
        "tender_processing_fee": (r"processing|portal|e-?proc|tpf|service\s+charge", "amount"),
        "emd_amount": (r"\bemd\b|earnest|bid\s+security", "amount"),
        "estimated_value": (r"estimated|approximate|cost\s+of\s+(?:the\s+)?(?:work|project)|value", "amount"),
        "bid_validity_days": (r"valid", "amount"),
        "contract_duration": (r"period|duration|term|tenure|months|years", "amount"),
        "performance_security": (r"performance\s+(?:security|guarantee|bank)|security\s+deposit", "amount"),
        "pre_bid_meeting": (r"pre-?\s?bid", "date"),
    }
    for fld, value in meta.items():
        if value is None or value == "" or value == [] or value == {} or fld in ("field_sources", "brief", "executive_brief", "scope_summary",
                                                  "domain_keywords", "base_rfp_files", "corrigendum_files",
                                                  "extraction_warning", "other_fees") or fld.endswith("_by_model"):
            continue
        reasons = []
        entries = [e for e in sources_by_field.get(fld) or [] if isinstance(e, dict) and e.get("value") not in (None, "")]
        if len({_value_key(e["value"]) for e in entries}) > 1 or re.search(rf"\b{re.escape(fld)}\b", amb_text):
            reasons.append("conflict")
        quoted = any(isinstance(e.get("quote"), str) and find_text(e["quote"], all_pages, True) for e in entries)
        found = quoted
        if not found and fld in labels:
            kw, kind = labels[fld]
            if kind == "date":
                target = dates_in(value)
                chain = {"final_submission_date": sub[-1:], "original_submission_date": sub[:1],
                         "final_bid_open_date": opn[-1:], "original_bid_open_date": opn[:1]}.get(fld)
                want_kind = "submission" if "submission" in fld else "opening" if "open" in fld else None
                if chain and target:
                    if chain[0]["date"] == target[0].strftime("%d.%m.%Y"):
                        found = True
                    else:
                        reasons.append("schedule_mismatch")  # the schedule printed in the documents says otherwise
                        found = True  # evidence exists; the mismatch is the reason
                elif target and want_kind:
                    found = any(target[0] in schedule(p.text).get(want_kind, []) for p in all_pages)
                elif target:
                    found = _near(all_pages, kw, lambda w: target[0] in dates_in(w))
            else:
                vals = {v for v in amounts_in(str(value)) if v > 0}
                found = bool(vals) and _near(all_pages, kw, lambda w: bool(vals & amounts_in(w)))
        if not found and isinstance(value, str) and len(norm(value)) >= 3:
            found = _text_found(value, all_pages)
        if not found and isinstance(value, dict):  # structured: every text part must be on some page
            leaves = [str(v) for v in value.values() if isinstance(v, (str, int, float)) and not isinstance(v, bool)
                      and str(v).strip()]
            found = bool(leaves) and all(_text_found(x, all_pages) for x in leaves)
        if not found and fld == "submission_mode":
            found = _near(all_pages, r"submi", lambda w: str(value).lower().split()[0] in w.lower())
        allowed = value.get("allowed") if isinstance(value, dict) else value if isinstance(value, bool) else None
        if not found and fld.startswith("consortium") and allowed is not None:
            want = r"\bnot\b|\bno\b|shall\s+not|isn.t" if allowed is False else r"allowed|permitted|may"
            found = _near(all_pages, r"consortium|joint\s+venture|\bjv\b", lambda w: bool(re.search(want, w, re.I)))
        if not found:
            reasons.append("inferred_no_evidence")
        field_conf[fld] = _status(reasons)
        record("tender details", fld, field_conf[fld])

    base_text = sources.base_text()
    if em.get("type"):
        ok = {"L1": r"\bl1\b|least\s+cost|lowest", "QCBS": r"qcbs|quality\s+(?:and|cum|&)\s+cost",
              "EMPANELMENT": r"empanel|rate\s+contract|rfq"}.get(em["type"])
        field_conf["type"] = _status([] if ok and re.search(ok, base_text, re.I) else ["method_not_in_text"])
    if em.get("min_technical_score") is not None:
        v = num(em["min_technical_score"])
        field_conf["min_technical_score"] = _status([] if _near(
            sources.base, r"minimum|qualif|at\s+least|cut-?\s?off|threshold|pass", lambda w: v in amounts_in(w)
            and re.search(r"mark|score|%|point", w, re.I) is not None) else ["number_not_in_clause"])
    if total is not None:
        reasons = [] if total_ok else ["total_mismatch"]
        if not _near(sources.base, r"total|max(?:imum)?\s+marks|out\s+of", lambda w: total in amounts_in(w)):
            reasons.append("number_not_in_clause")
        field_conf["total_technical_marks"] = _status(reasons)
    for wf in ("technical_weight", "commercial_weight"):
        if em.get(wf) is not None:
            v = num(em[wf])
            pct = {v, v * 100} if v is not None and v <= 1 else {v}
            field_conf[wf] = _status([] if _near(sources.base, r"weight|ratio|technical\s*:\s*financial|\d+\s*:\s*\d+",
                                                 lambda w: bool(pct & amounts_in(w))) else ["number_not_in_clause"])
    for fld, conf in field_conf.items():
        if fld in ("type", "min_technical_score", "total_technical_marks", "technical_weight", "commercial_weight"):
            record("evaluation method", fld, conf)

    def counts(items: list[dict]) -> dict[str, int]:
        c = Counter(i["status"] for i in items)
        return {"verified": c.get("verified", 0), "review": c.get("review", 0)}

    method_keys = {"type", "min_technical_score", "total_technical_marks", "technical_weight", "commercial_weight"}
    summary = {
        "eligibility": counts([r["confidence"] for r in rubric.get("pq_criteria") or []]),
        "technical": counts([r["confidence"] for r in tq]),
        "amendments": counts([c["confidence"] for c in rubric.get("corrigenda_changes") or []]),
        "tender_details": counts([v for k, v in field_conf.items() if k not in method_keys]),
        "evaluation_method": counts([v for k, v in field_conf.items() if k in method_keys]),
        "top_reasons": Counter(r for i in review_items for r in i["reasons"]).most_common(10),
        "review_items": review_items,
    }
    summary["total"] = {k: sum(summary[s][k] for s in ("eligibility", "technical", "amendments", "tender_details",
                                                        "evaluation_method")) for k in ("verified", "review")}
    rubric["field_confidence"] = field_conf
    rubric["confidence_summary"] = summary
    return summary
