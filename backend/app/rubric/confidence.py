"""Confidence gating: every extracted item is 'verified' or 'review', with short stable reason codes, decided only from
source evidence (the model never grades itself). Checks are exact about content but tolerant of format: the shared
date parser, digits without separators, lakh / crore and number words are used everywhere, so an item is not sent to
review for a cosmetic difference.

Reason codes: no_exact_span, unconfirmed_ocr, no_clause_number, clause_not_located, number_not_in_clause,
printed_max_mismatch, total_mismatch, slab_mark_not_by_label, group_mismatch, flagged_by_validation, amendment_file_unknown,
amendment_text_not_found, change_not_applied, conflict, inferred_no_evidence, method_not_in_text, schedule_mismatch,
models_disagree (C5: the second model reads a different value in the evidence).
"""
from __future__ import annotations

import re
from collections import Counter
from typing import Any

from .page_reader import UNCONF
from .validate import (_AMOUNT, amounts_in, _MAX_MARKS, _NUMWORD, _UNIT, Sources, _match_amendment, _value_found, _value_key, dates_in,
                       find_dates, find_text, norm, num, number_in, same_value, schedule, words_to_number, _year_in)

_STOPWORDS = {"shall", "should", "must", "with", "from", "that", "this", "which", "have", "been", "will", "bidder",
              "bidders", "read", "replaced", "amended", "revised", "clause", "following", "existing", "modified"}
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


_FY = re.compile(r"(?<!\d)(\d{4})\s*-\s*(\d{2,4})(?!\d)")


def _numbers_ok(source: str, *texts: Any) -> bool:
    """Every number of the texts is stated by the source - dates by meaning (31.03.2026 = 31st March 2026), financial
    years in any form (2022-23 = 2022-2023 = FY 22-23), amounts with lakh / crore, number words."""
    digits, values = _digits(source), _values(source)
    src_dates = set(dates_in(source))
    for t in texts:
        if isinstance(t, (int, float)) and not isinstance(t, bool):
            if t == 0:
                continue  # 0 encodes "positive" / "nil", not a printed number
            t = str(int(t)) if float(t).is_integer() else f"{t:g}"
        t = norm(str(t or ""))  # en dashes etc. -> '-'
        for d, a, b in reversed(find_dates(t)):  # dates by meaning, then out of the way
            if d not in src_dates:
                return False
            t = t[:a] + " " + t[b:]
        for m in reversed(list(_FY.finditer(t))):
            if not _year_in(m.group(0), digits):
                return False
            t = t[:m.start()] + " " + t[m.end():]
        for tok in _NUM_TOKEN.findall(t):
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


_CONTENT = re.compile(r"[a-z]{4,}")


def _slab_marks_by_labels(row: dict) -> bool:
    """Each slab whose label is printed in the clause has its marks printed right after that label (same line or
    the next one). A slab whose label cannot be found is not judged here."""
    ct = norm(row.get("clause_text"))
    for sl in row.get("slabs") or []:
        label, marks = norm(sl.get("label")), sl.get("marks")
        if len(label) < 6 or marks is None:
            continue
        i = ct.find(label)
        if i < 0:
            continue
        window = ct[i + len(label): i + len(label) + 80]
        mk = str(int(marks)) if float(marks).is_integer() else f"{marks:g}"
        if not number_in(float(mk), window):
            return False
    return True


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

    def table_text(row: dict) -> str:
        """The span pages, the page after them and, for an amended row, its amendment (C3: the surrounding table)."""
        texts = []
        for sp in row.get("source_spans") or []:
            for pg in (sp["page"], sp["page"] + 1):
                p = by_key.get((sp["file"], pg))
                if p:
                    texts.append(p.text)
        ai = _match_amendment(row.get("amended_by"), sources) if row.get("amended_by") else None
        if ai is not None:
            texts.append(sources.amendment_text(sources.amendments[ai][0]))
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
        elif not row.get("clause_text") and not amended and not row.get("source_spans"):
            reasons.append("clause_not_located")  # C3: exact spans + numbers in the table are enough
        nr = row.get("numeric_rule") if isinstance(row.get("numeric_rule"), dict) else {}
        text = text + "\n" + table_text(row)
        if text.strip() and not _numbers_ok(text, row.get("requirement"), nr.get("min_value"), nr.get("max_value"),
                                            " ".join(map(str, nr.get("years") or []))):
            reasons.append("number_not_in_clause")
        if (row.get("stage") or "bid") == "bid" and not row.get("parts"):
            req_s = str(row.get("requirement") or "")
            if re.search(r"(?i)\bas\s+per\s+(?:the\s+)?(?:appendix|nit|bid\s+data\s+sheet|data\s+sheet)\b", req_s) \
                    and not re.search(r"(?:rs\.?|inr|₹|lakh|crore|%)\s*\d|\d+\s*(?:%|lakh|crore|years?)", req_s, re.I):
                reasons.append("unresolved_cross_ref")
        if row.get("variants"):
            reasons.append("conflicting_versions")
        row["confidence"] = _status(reasons)
        record("eligibility", row.get("id"), row["confidence"], row.get("rfp_page"))

    for row in tq:
        reasons = []
        text = common(row, reasons) + "\n" + table_text(row)
        if row.get("group_mismatch"):  # C2: a total mismatch flags only the rows involved (and the section total)
            reasons.append("group_mismatch")
        printed = {float(v) for v in _MAX_MARKS.findall(row.get("clause_text") or "")}
        same = [c for c in tq if str(c.get("rfp_sl_no") or "") == str(row.get("rfp_sl_no") or "")]
        expected = num(row.get("group_max")) if row.get("is_group") else num(row.get("raw_max_marks") or row.get("max_marks"))
        if len(printed) == 1 and (len(same) == 1 or row.get("is_group")) and abs((expected or 0) - printed.pop()) > 0.01:
            reasons.append("printed_max_mismatch")
        if row.get("clause_text") and not _slab_marks_by_labels(row):
            reasons.append("slab_mark_not_by_label")
        marks = [s.get("marks") for s in row.get("slabs") or []] + [row.get("marks_per_unit"), row.get("cap")]
        if not row.get("is_group"):
            marks.append(row.get("raw_max_marks") or row.get("max_marks"))
        if text.strip() and not _numbers_ok(text, *[m for m in marks if m is not None]):
            reasons.append("number_not_in_clause")
        row["confidence"] = _status(reasons)
        record("technical", row.get("id"), row["confidence"], row.get("rfp_page"))
    if not total_ok:
        record("technical", "section total", _status(["total_mismatch"]))

    all_rows = (rubric.get("pq_criteria") or []) + tq

    def change_targets(c: dict) -> list[dict]:
        """The existing PQ/TQ rows a criteria change names by clause number; [] = exempt (dates, fees, meta, forms /
        formats / annexures, or clauses that are not rows)."""
        if str(c.get("impact") or "").lower() in ("date", "fee", "fees", "meta", "tender details", "boq", "scope"):
            return []
        ref = f"{c.get('clause_ref') or ''}"
        if re.search(r"(?i)\b(form|format|annex|annexure|appendix|schedule|proforma|template|specification|boq|bill\s+of|"
                     r"item|scope)\b", f"{ref} {c.get('after')}"):
            return []  # forms / formats / annexures, goods specifications, BOQ items and scope are not criteria rows
        labels = set(re.findall(r"\d{1,2}(?:\.\d{1,2}){0,2}(?:\s*\(\w{1,3}\))?", ref))
        if not re.search(r"(?i)clause|criteri|eligib|qualif|\bpq\b|\btq\b|technical\s+evaluation|marks?", ref):
            labels = {x for x in labels if "." in x or "(" in x}  # a bare number names a row only next to such words
        impact = str(c.get("impact") or "").lower()
        pool = (rubric.get("pq_criteria") or []) if impact in ("eligibility", "pq") else tq if impact in (
            "technical", "tq") else all_rows
        return [r for r in pool if str(r.get("rfp_sl_no") or "").strip() and
                re.sub(r"\s+", "", str(r.get("rfp_sl_no")).strip(".")) in {re.sub(r"\s+", "", x) for x in labels}]

    for i, c in enumerate(rubric.get("corrigenda_changes") or []):
        reasons = []
        ai = _match_amendment(c.get("source_file"), sources)
        if ai is None:
            reasons.append("amendment_file_unknown")
        elif not _value_found(c.get("after"), sources.amendment_text(sources.amendments[ai][0])):
            reasons.append("amendment_text_not_found")
        targets = change_targets(c)
        if targets and c.get("after"):  # C4: only a change to an existing row's value must show in that row
            after = str(c["after"])
            named = set(re.findall(r"\d{1,2}(?:\.\d{1,2}){0,2}", str(c.get("clause_ref") or "")))
            toks = [t for t in _NUM_TOKEN.findall(after) if t not in named]  # the clause's own number is not a value
            words = {w for w in re.findall(r"[a-z]{4,}", norm(after))} - _STOPWORDS
            def shows(row: dict) -> bool:
                rt = " ".join(str(row.get(k) or "") for k in ("requirement", "description", "source_quote", "clause_text",
                                                               "title"))
                if toks:
                    return all(number_ok(t, rt, _digits(rt), _values(rt)) for t in toks) or \
                        bool(dates_in(after)) and set(dates_in(after)) <= set(dates_in(rt))
                rw = set(re.findall(r"[a-z]{4,}", norm(rt)))
                return not words or len(words & rw) >= 0.6 * len(words)
            if not any(shows(r) for r in targets):
                reasons.append("change_not_applied")
        c["confidence"] = _status(reasons)
        record("amendments", f"{c.get('source_file')}: {str(c.get('clause_ref') or c.get('after'))[:50]}", c["confidence"])

    field_conf: dict[str, dict] = {}
    meta = rubric.get("tender_meta") or {}
    sources_by_field = meta.get("field_sources") if isinstance(meta.get("field_sources"), dict) else {}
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
        if isinstance(value, dict) and all(v in (None, "", [], {}) for v in value.values()):
            continue  # an all-empty structure means 'not stated'
        if value is None or value == "" or value == [] or value == {} or fld in ("field_sources", "brief", "executive_brief", "scope_summary",
                                                  "domain_keywords", "base_rfp_files", "corrigendum_files",
                                                  "extraction_warning", "other_fees") or fld.endswith("_by_model"):
            continue
        reasons = []
        entries = [e for e in sources_by_field.get(fld) or [] if isinstance(e, dict) and e.get("value") not in (None, "")]
        def as_stated(v: Any) -> Any:  # a bare number in a *_days field is a number of days
            return f"{v} days" if fld.endswith("_days") and re.fullmatch(r"\s*\d+\s*", str(v)) else v

        distinct: list = []
        for e in entries:
            if not any(same_value(as_stated(e["value"]), as_stated(d)) for d in distinct):
                distinct.append(e["value"])
        if len(distinct) > 1:
            reasons.append("conflict")
        # C5: code finds the evidence itself; a model quote counts only when it is on a page AND states the value
        quoted = any(isinstance(e.get("quote"), str) and find_text(e["quote"], all_pages, True)
                     and (_value_key(e.get("value")) == _value_key(value) or norm(str(value)) in norm(e["quote"])
                          or bool(set(dates_in(value)) & set(dates_in(e["quote"])))
                          or bool({x for x in amounts_in(str(value)) if x > 0} & amounts_in(e["quote"])))
                     for e in entries)
        is_schedule_date = fld in labels and labels[fld][1] == "date" and fld != "pre_bid_meeting"
        found = False
        if fld in labels:
            kw, kind = labels[fld]
            if kind == "date":
                target = dates_in(value)
                want_kind = "submission" if "submission" in fld else "opening" if "open" in fld else None
                if target and want_kind:
                    # C8: the date must sit next to its own label. An original date: in the base RFP's schedule (any
                    # document's when the RFP prints none). A final date: the latest date of that kind any document
                    # labels (extensions only move dates later).
                    base_sched = schedule(sources.base_text()).get(want_kind, [])
                    all_sched = sorted({d for p in all_pages for d in schedule(p.text).get(want_kind, [])})
                    if fld.startswith("original"):
                        gov = base_sched or all_sched
                        ok = target[0] in gov
                    else:
                        gov = all_sched
                        ok = bool(gov) and target[0] == gov[-1]
                    if ok:
                        found = True
                    elif gov and (fld.startswith("original") or target[0] in gov or target[0] < gov[-1]):
                        reasons.append("schedule_mismatch")
                        found = True
                    else:
                        found = target[0] in all_sched
                elif target:
                    found = _near(all_pages, kw, lambda w: target[0] in dates_in(w))
            else:
                vals = {v for v in amounts_in(str(value)) if v > 0}
                found = bool(vals) and _near(all_pages, kw, lambda w: bool(vals & amounts_in(w)))
        if not found and not is_schedule_date:  # C8: a schedule date is decided by its labelled schedule alone
            found = quoted
        if not found and isinstance(value, str) and len(norm(value)) >= 3 and not is_schedule_date:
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
        ok = {"L1": r"\bl1\b|least\s+cost|lowest", "QCBS": r"q\.?\s?c\.?\s?b\.?\s?s|quality[\s-]+(?:and|cum|&|-)[\s-]*cost|"
                                                         r"techno[\s-]*(?:commercial|financial)\s+(?:score|evaluation)|"
                                                         r"weightage|\d{2}\s*:\s*\d{2}",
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

    rubric["field_confidence"] = field_conf
    return summarise(rubric, review_items)


METHOD_KEYS = {"type", "min_technical_score", "total_technical_marks", "technical_weight", "commercial_weight"}


def summarise(rubric: dict, review_items: list[dict]) -> dict[str, Any]:
    def counts(items: list[dict]) -> dict[str, int]:
        c = Counter(i["status"] for i in items)
        return {"verified": c.get("verified", 0), "review": c.get("review", 0)}

    field_conf = rubric.get("field_confidence") or {}
    summary = {
        "eligibility": counts([r["confidence"] for r in rubric.get("pq_criteria") or [] if r.get("confidence")]),
        "technical": counts([r["confidence"] for r in rubric.get("tq_criteria") or [] if r.get("confidence")]),
        "amendments": counts([c["confidence"] for c in rubric.get("corrigenda_changes") or [] if c.get("confidence")]),
        "tender_details": counts([v for k, v in field_conf.items() if k not in METHOD_KEYS]),
        "evaluation_method": counts([v for k, v in field_conf.items() if k in METHOD_KEYS]),
        "top_reasons": Counter(r for i in review_items for r in i["reasons"]).most_common(10),
        "review_items": review_items,
    }
    summary["total"] = {k: sum(summary[s][k] for s in ("eligibility", "technical", "amendments", "tender_details",
                                                        "evaluation_method")) for k in ("verified", "review")}
    rubric["confidence_summary"] = summary
    return summary


# C5: reasons an agreeing second model clears. Calibrated on the saved Stage C runs (dev + probe, c6 answers): items
# in review only for these reasons were right 36 times out of 37 when the second model read the same value in the
# evidence; amendment_text_not_found (13 of 15) and the structural reasons are not cleared.
AGREE_CLEARS: frozenset[str] = frozenset({"inferred_no_evidence", "number_not_in_clause"})


def apply_opinions(rubric: dict) -> dict[str, int]:
    """Fold the stored second-model verdicts into the item statuses: a disagreement sends the item to review with both
    values (reason models_disagree); an agreement is recorded and clears only AGREE_CLEARS."""
    from .second import change_key  # noqa: PLC0415

    ops = rubric.get("second_opinion") or {}
    summary = rubric.get("confidence_summary") or {}
    if not ops or not summary:
        return {}
    items = [("eligibility", f"pq:{r.get('id')}", r.get("id"), r) for r in rubric.get("pq_criteria") or []]
    items += [("technical", f"tq:{r.get('id')}", r.get("id"), r) for r in rubric.get("tq_criteria") or []]
    items += [("amendments", change_key(c), f"{c.get('source_file')}: {str(c.get('clause_ref') or c.get('after'))[:50]}", c)
              for c in rubric.get("corrigenda_changes") or []]
    fc = rubric.get("field_confidence") or {}
    items += [("evaluation method" if k in METHOD_KEYS else "tender details", f"{'method' if k in METHOD_KEYS else 'meta'}:{k}",
               k, None) for k in fc]
    review = {(i["section"], i["item"]): i for i in summary.get("review_items") or []}
    tally = Counter()
    for section, key, label, holder in items:
        op = ops.get(key)
        conf = holder.get("confidence") if holder is not None else fc.get(label)
        if not op or not conf:
            continue
        reasons = set(conf.get("reasons") or [])
        conf["second_model"] = op.get("model")
        conf["second_verdict"] = op.get("verdict")
        tally[op.get("verdict")] += 1
        if op.get("verdict") == "disagree":
            reasons.add("models_disagree")
            conf["second_value"] = op.get("value")
        elif op.get("verdict") == "agree":
            reasons -= AGREE_CLEARS
        conf.update(_status(list(reasons)))
        page = holder.get("rfp_page") if holder is not None else None
        if conf["status"] == "review":
            entry = review.setdefault((section, label), {"section": section, "item": label, "page": page})
            entry["reasons"] = conf["reasons"]
            if op.get("verdict") == "disagree":
                entry["values"] = {"extracted": op.get("extracted"), op.get("model"): op.get("value")}
        else:
            review.pop((section, label), None)
    summarise(rubric, list(review.values()))
    return dict(tally)
