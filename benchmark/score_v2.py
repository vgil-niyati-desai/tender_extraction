"""Score a pipeline rubric against a hand-built, independently verified answer key (shared key format).

The pipeline never grades itself and valid JSON earns nothing. Headline accuracy = passed / total over:
tender details, evaluation method, amendments (recall + no invented changes), eligibility rows (present, facts,
numbers, page, evidence quote on the page), technical rows (present, marks, page, slabs, parts, CV roles and
sub-marks, total), and extra rows the tender does not have. Ambiguities are reported separately (they are
judgement calls; keys list many) and are not in the headline.

Usage: python3 -I score_v2.py --key keys/<t>.json --rubric <dir>/rubric.json [--sources sources/<t>] [--json out.json]
"""
from __future__ import annotations

import argparse
import json
import re
import subprocess
from functools import lru_cache
from pathlib import Path

# ---------------------------------------------------------------- normalisation

def norm(s) -> str:
    s = str(s if s is not None else "").lower()
    for a, b in (("–", "-"), ("—", "-"), ("’", "'"), ("‘", "'"), ("“", '"'), ("”", '"'), ("&amp;", "&"), ("₹", "rs ")):
        s = s.replace(a, b)
    s = re.sub("[●•-]", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return re.sub(r"(?<=[a-z])- (?=[a-z])", "-", s)


NUMWORDS = {w: str(i) for i, w in enumerate(["zero", "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
                                               "ten", "eleven", "twelve", "thirteen", "fourteen", "fifteen", "sixteen",
                                               "seventeen", "eighteen", "nineteen", "twenty"])}


def nodig(s) -> str:
    t = re.sub(r"(?<=\d)[,\s](?=\d)", "", norm(s))
    # numbers written in words count as their digits ("three financial years" == "3 financial years")
    return t + " " + " ".join(NUMWORDS[w] for w in re.findall(r"\b(" + "|".join(NUMWORDS) + r")\b", t))


def num(v):
    if v is None or v == "":
        return None
    if isinstance(v, (int, float)):
        return float(v)
    m = re.search(r"-?\d+(?:\.\d+)?", nodig(v))
    return float(m.group()) if m else None


def num_eq(a, b) -> bool:
    x, y = num(a), num(b)
    if x is None or y is None:
        return False
    if abs(x - y) < 1e-6:
        return True
    # weights may be written as 70 or 0.7
    return (x <= 1 < y and abs(x * 100 - y) < 1e-6) or (y <= 1 < x and abs(y * 100 - x) < 1e-6)


MONTHS = {m: i for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}


def dates_in(s) -> set[tuple[int, int, int]]:
    s = norm(s)
    out = set()
    for d, m, y in re.findall(r"\b(\d{1,2})[./-](\d{1,2})[./-](\d{4})\b", s):
        out.add((int(d), int(m), int(y)))
    for y, m, d in re.findall(r"\b(\d{4})-(\d{1,2})-(\d{1,2})\b", s):
        out.add((int(d), int(m), int(y)))
    for d, mon, y in re.findall(r"\b(\d{1,2})(?:st|nd|rd|th)?[ -]([a-z]{3})[a-z]*[ ,-]+(\d{4})\b", s):
        if mon in MONTHS:
            out.add((int(d), MONTHS[mon], int(y)))
    return out


def digits_set(s) -> set[str]:
    return set(re.findall(r"\d+(?:\.\d+)?", nodig(s)))


def value_match(out_val, key_val, alts=()) -> bool:
    if out_val in (None, "", [], {}):
        return False
    raw = json.dumps(out_val, ensure_ascii=False) if not isinstance(out_val, str) else out_val
    o = nodig(raw)
    cands = [key_val] + list(alts or [])
    kd = set().union(*[dates_in(c) for c in cands if c is not None])
    if kd:  # dates are read from the un-joined text ("28-12-2026 18:00" must not become "28-12-202618:00")
        return bool(dates_in(raw) & kd)
    for c in cands:
        if c is None:
            continue
        c = nodig(c)
        if c and c in o:
            return True
    # amounts: the main number must be present (15,00,000 == 1500000)
    kn = [num(c) for c in cands if num(c) is not None]
    on = {float(x) for x in re.findall(r"\d+(?:\.\d+)?", o)}
    return any(k in on for k in kn)


STOP = {"the", "and", "for", "with", "from", "that", "this", "shall", "must", "should", "have", "has", "been", "any",
        "all", "each", "are", "its", "per", "not", "than", "into", "under", "such", "which", "their", "will", "may"}


ANNOT = re.compile(r"\((?:[^()]*\b(?:corrigendum|addendum|annex\w*|after|see|note|p\.\s*\d+|per|amended|unchanged)\b[^()]*)\)", re.I)


def _alt_ok(alt: str, b: str, bwords: set) -> bool:
    """A fact alternative holds if its exact text is in the row, or every number in it is in the row and at
    least 75% of its meaningful words are (order-free; facts in keys are often light paraphrases).
    Key-builder annotations in brackets ('(after Corrigendum-1)', '(p.14)') are not part of the fact."""
    a = nodig(ANNOT.sub(" ", str(alt)))
    if not a:
        return False
    if a in b:
        return True
    nums = set(re.findall(r"\d+(?:\.\d+)?", a))
    if nums and not nums <= set(re.findall(r"\d+(?:\.\d+)?", b)):
        return False
    words = {w for w in re.findall(r"[a-z]{3,}", a) if w not in STOP}
    if not words:
        return bool(nums)
    hit = sum(1 for w in words if w in bwords or any(x.startswith(w[:5]) for x in bwords if len(w) >= 6))
    return hit >= 0.75 * len(words)


def facts_ok(blob: str, facts) -> list[str]:
    b = nodig(blob)
    bwords = set(re.findall(r"[a-z]{3,}", b))
    return [f for f in facts or [] if not any(_alt_ok(x, b, bwords) for x in str(f).split("|"))]


def pages_of(v) -> set[int]:
    if v is None:
        return set()
    if isinstance(v, int):
        return {v}
    if isinstance(v, list):
        out = set()
        for x in v:
            out |= pages_of(x)
        return out
    if isinstance(v, dict):
        return pages_of(v.get("page") or v.get("pages"))
    s = str(v)
    out = set()
    for a, b in re.findall(r"(\d+)\s*[-–]\s*(\d+)", s):
        out |= set(range(int(a), int(b) + 1))
    out |= {int(n) for n in re.findall(r"\d+", s)}
    return out


def row_pages(row: dict) -> set[int]:
    for f in ("pages", "source_pages", "rfp_pages", "rfp_page", "page"):
        if row.get(f) not in (None, "", []):
            return pages_of(row[f])
    ev = row.get("evidence") or row.get("source") or {}
    return pages_of(ev)


def sl_norm(s) -> str:
    s = norm(s).strip(" .:")
    s = re.sub(r"^(pq|tq|sl|s\.?\s*no\.?|clause)[\s\-_.]*", "", s)
    return s.strip("() .")


# ---------------------------------------------------------------- source text for evidence checks

@lru_cache(maxsize=None)
def page_text(src_dir: str, file: str, page: int, layout: bool | None = True) -> str:
    """Page text in column layout or in reading order (table cells read differently in each)."""
    p = Path(src_dir) / file
    if not p.exists() or p.suffix.lower() != ".pdf":
        return ""
    if layout is None:  # third reading: PyMuPDF keeps each table cell together
        try:
            import pymupdf  # noqa: PLC0415
        except ImportError:
            return ""
        with pymupdf.open(str(p)) as d:
            return d[page - 1].get_text("text") if 0 < page <= len(d) else ""
    mode = ["-layout"] if layout else []
    r = subprocess.run(["pdftotext", "-f", str(page), "-l", str(page), *mode, str(p), "-"], capture_output=True, text=True)
    return r.stdout


def quote_on_pages(src_dir, file, pages, quote) -> bool | None:
    """True/False for typed pages; None when the pages have no text layer (scanned) or the file is unknown."""
    if not src_dir or not file or not pages or not quote:
        return None
    def qn(x):  # hyphens dropped (PDF readers join line-broken "e-\ngovernance" differently), trailing punctuation off
        return re.sub(r"\s+", " ", norm(x).replace("-", "")).strip(" .;,:")

    q = qn(quote)
    if len(q) < 12:
        return None
    seen_text = False
    for layout in (True, False, None):
        texts = [page_text(src_dir, file, p, layout) for p in sorted(pages)]
        if sum(len(t.strip()) for t in texts) < 40:
            continue
        seen_text = True
        if any(q in qn(t) for t in texts):
            return True
        # A table cell interrupted by another column or by a page break: the quote must be covered, with no
        # character skipped, by at most 4 pieces (each >= 15 chars) that appear in this order in the page text.
        whole = " ".join(qn(t) for t in texts)
        pos, rest, pieces = 0, q, 0
        while rest and pieces < 4:
            best = 0
            for j in range(len(rest), 14, -1):
                k = whole.find(rest[:j].strip(), pos)
                if k >= 0:
                    best, pos = j, k + len(rest[:j].strip())
                    break
            if not best:
                break
            rest, pieces = rest[best:].strip(), pieces + 1
        if not rest:
            return True
    return False if seen_text else None


# ---------------------------------------------------------------- scoring

class Card:
    def __init__(self):
        self.items = []

    def add(self, section, name, ok, detail=""):
        self.items.append({"section": section, "check": name, "ok": bool(ok), "detail": "" if ok else str(detail)[:300]})


META_FIELDS = {
    "reference_no": ["reference_no", "tender_reference", "nit_no"],
    "emd_amount": ["emd_amount", "emd"],
    "tender_fee": ["tender_fee", "document_fee"],
    "processing_fee": ["tender_processing_fee", "processing_fee", "other_fees"],
    "bid_validity_days": ["bid_validity_days", "bid_validity"],
    "original_submission_date": ["original_submission_date"],
    "final_submission_date": ["final_submission_date", "submission_deadline"],
    "original_bid_open_date": ["original_bid_open_date", "original_opening_date"],
    "final_bid_open_date": ["final_bid_open_date", "bid_open_date", "final_opening_date"],
}
RUBRIC_WORDS = re.compile(r"\b(pq|tq|meta|date|deadline|opening|submission|closing|emd|bid security|fee|eligib|qualif|"
                         r"technical evaluation|evaluation|marks?|weight|turnover|net ?worth|experience|certif|validity|"
                         r"key (?:personnel|expert|staff)|cv|criteri)", re.I)


def is_rubric_change(a: dict) -> bool:
    """Scored amendments: dates, fees/EMD, eligibility, technical evaluation, method. Goods specs / BOQ items
    / general clarifications are reported in the key but are not part of the evaluation rubric."""
    ap = str(a.get("applies_to") or "").strip().lower()
    tag = f"{ap} {a.get('field') or ''}"
    if re.match(r"(spec|boq|list of goods|contract|scope|bds|scc|gcc)\b", ap) or "not a rubric field" in ap:
        return False
    m = re.match(r"meta\.(\w+)", ap)
    if m:
        return m.group(1) in META_FIELDS
    if re.search(r"\b(spec item|list of goods|boq|schedule of requirement|bandwidth|scope of supply)\b", tag, re.I):
        return bool(re.match(r"(pq|tq)\b", ap))
    return bool(RUBRIC_WORDS.search(tag))


METHOD_ALIASES = {"l1": "l1", "lcs": "l1", "least cost": "l1", "lowest": "l1", "qcbs": "qcbs", "rfq_empanelment": "rfq",
                  "rfq": "rfq", "empanelment": "rfq", "qbs": "qbs", "fbs": "fbs"}


def clause_ids(*texts) -> set[str]:
    """Clause numbers named in a change ('PQ cl.3.4', 'Clause 3.10 (Annexure-B)', 'ITB 14.1')."""
    out = set()
    for t in texts:
        out |= set(re.findall(r"(?<![\d.])(\d{1,2}(?:\.\d{1,2}){1,3})(?![\d.])", str(t or "")))
    return {c for c in out if not re.fullmatch(r"\d{1,2}\.\d{1,2}\.\d{2,4}", c)}  # not dates


def same_file(a, b) -> bool:
    a, b = norm(a), norm(b)
    return bool(a) and bool(b) and (a in b or b in a or a.split(".")[0][:18] == b.split(".")[0][:18])


def method_kind(v) -> str:
    s = norm(v)
    for k, m in METHOD_ALIASES.items():
        if k in s:
            return m
    return s


def score(key: dict, r: dict, src_dir: str | None) -> dict:
    c = Card()
    meta = r.get("tender_meta") or {}
    em = r.get("evaluation_method") or {}

    # --- tender details
    for kf, outs in META_FIELDS.items():
        kv = (key.get("meta") or {}).get(kf)
        if kv is None:
            continue
        if isinstance(kv, list):
            kv = kv[0] if kv else None
        if not isinstance(kv, dict):
            continue
        out_val = next((meta.get(o) for o in outs if meta.get(o) not in (None, "", [], {})), None)
        if kv.get("not_stated") or kv.get("value") is None:
            if kf in ("processing_fee",):
                continue  # 'other_fees' may hold real fees of other kinds; nothing to check
            c.add("details", f"{kf}: not stated in tender, so must be empty", out_val in (None, "", [], {}), f"pipeline gave {out_val!r}")
            continue
        if kf == "processing_fee" and out_val is None:
            out_val = meta  # accept the fee anywhere in the tender details
        c.add("details", f"{kf} = {kv['value']}", value_match(out_val, kv["value"], kv.get("alt")), f"pipeline gave {str(out_val)[:120]!r}")

    # --- evaluation method
    kem = key.get("evaluation_method") or {}
    kt = method_kind(kem.get("type"))
    c.add("method", f"type {kem.get('type')}", method_kind(em.get("type")) == kt, f"pipeline gave {em.get('type')!r}")
    for f in ("min_technical_score", "total_technical_marks", "technical_weight", "commercial_weight"):
        kv = kem.get(f)
        if f in ("technical_weight", "commercial_weight") and kt != "qcbs":
            c.add("method", f"{f} empty for a {kt.upper()} tender", em.get(f) in (None, "", 0, 0.0), f"pipeline gave {em.get(f)!r}")
            continue
        if kv is None:
            if f == "total_technical_marks" and not key.get("tq_criteria"):
                ok = em.get(f) in (None, "", 0, 0.0)
                c.add("method", f"{f} empty (no technical marks)", ok, f"pipeline gave {em.get(f)!r}")
            elif f == "min_technical_score":
                c.add("method", f"{f} empty (tender sets none)", em.get(f) in (None, "", 0, 0.0), f"pipeline gave {em.get(f)!r}")
            continue
        c.add("method", f"{f} = {kv}", num_eq(em.get(f), kv), f"pipeline gave {em.get(f)!r}")

    # --- amendments
    changes = [x for x in (r.get("corrigenda_changes") or []) if isinstance(x, dict)]
    used = set()
    rubric_amends = [a for a in key.get("amendments") or [] if is_rubric_change(a)]
    for a in rubric_amends:
        after = a.get("after")
        kd, kn = dates_in(str(after)), digits_set(after) - {str(y) for y in range(2019, 2031)}
        hit = None
        kc = clause_ids(a.get("field"), a.get("applies_to"))
        for i, ch in enumerate(changes):
            blob = " ".join(str(ch.get(k) or "") for k in ("after", "field", "clause_ref", "description", "new_value"))
            if kd:
                ok = bool(dates_in(blob) & kd)
            else:
                ok = False
                if kn:
                    ok = kn <= digits_set(blob)
                if not ok:
                    kt_ = {w for w in re.findall(r"[a-z]{4,}", norm(after)) if w not in STOP}
                    ok = bool(kt_) and len(kt_ & set(re.findall(r"[a-z]{4,}", norm(blob)))) >= 0.5 * len(kt_)
                if not ok and kc:  # a change recorded for the same clause from the same amendment file
                    ok = bool(kc & clause_ids(ch.get("clause_ref"), ch.get("field"))) and same_file(ch.get("source_file"), a.get("source_file"))
            if ok:
                hit = i
                break
        if hit is not None:
            used.add(hit)
        c.add("amendments", f"{a.get('source_file')}: {a.get('field')} -> {str(after)[:60]}", hit is not None, "not recorded")
    if key.get("amendments") is not None:
        key_afters = " ".join(str(a.get("after") or "") + " " + str(a.get("quote_after") or "") + " " + str(a.get("quote_after_full") or "") for a in key.get("amendments") or [])
        kd_all, kn_all = dates_in(key_afters), digits_set(key_afters)
        for i, ch in enumerate(changes):
            if i in used:
                continue
            blob = str(ch.get("after") or "")
            d, n = dates_in(blob), digits_set(blob) - {str(y) for y in range(2019, 2031)}
            supported = bool((d and d <= kd_all) or (not d and n and n <= kn_all))
            if not supported and not d:  # text-only change: same clause in the same file, or the same wording
                cc = clause_ids(ch.get("clause_ref"), ch.get("field"))
                for a in key.get("amendments") or []:
                    if cc and cc & clause_ids(a.get("field"), a.get("applies_to")) and same_file(ch.get("source_file"), a.get("source_file")):
                        supported = True
                        break
                    kw = {w for w in re.findall(r"[a-z]{4,}", norm(f"{a.get('after')} {a.get('quote_after') or ''}")) if w not in STOP}
                    ow = {w for w in re.findall(r"[a-z]{4,}", norm(blob)) if w not in STOP}
                    if ow and len(ow & kw) >= 0.6 * len(ow):
                        supported = True
                        break
            c.add("amendments", f"no invented change: {str(ch.get('after'))[:60]}", supported, "change not in any amendment (or duplicate)")

    # --- eligibility
    pq = [x for x in (r.get("pq_criteria") or []) if isinstance(x, dict)]
    taken = set()

    def row_blob(row):
        return json.dumps(row, ensure_ascii=False)

    kpq = key.get("pq_criteria") or []
    for k in sorted(kpq, key=lambda r: bool(r.get("optional"))):  # required rows claim matches first
        cand = [i for i, x in enumerate(pq) if i not in taken and sl_norm(x.get("rfp_sl_no") or x.get("sl")) == sl_norm(k.get("sl"))]
        if not cand:  # fall back to content
            best, bi = 0, None
            kwords = {w for w in re.findall(r"[a-z]{4,}", norm(" ".join(str(k.get(f) or "") for f in ("title", "quote", "criterion_text")))) if w not in STOP}
            for i, x in enumerate(pq):
                if i in taken:
                    continue
                miss = facts_ok(row_blob(x), k.get("key_facts"))
                fsc = 1 - len(miss) / max(1, len(k.get("key_facts") or []))
                xw = set(re.findall(r"[a-z]{4,}", norm(row_blob(x))))
                wsc = len(kwords & xw) / max(1, len(kwords))
                sc = max(fsc, wsc)
                if sc > best:
                    best, bi = sc, i
            cand = [bi] if bi is not None and best >= 0.6 else []
        label = f"PQ {k.get('sl')} {k.get('title', '')[:40]}"
        if k.get("optional"):  # supporting condition: neither required nor penalised if extracted
            if cand:
                taken.add(cand[0])
            continue
        if not cand:
            c.add("eligibility", f"{label}: present", False, "missing")
            for n_ in ("facts", "page"):
                c.add("eligibility", f"{label}: {n_}", False, "row missing")
            continue
        i = cand[0]
        taken.add(i)
        x = pq[i]
        c.add("eligibility", f"{label}: present", True)
        miss = facts_ok(row_blob(x), k.get("key_facts"))
        c.add("eligibility", f"{label}: facts", not miss, f"missing {miss}")
        for nv in k.get("numeric") or []:
            c.add("eligibility", f"{label}: value {nv.get('value')} {nv.get('unit', '')}",
                  any(num_eq(v, nv.get("value")) for v in re.findall(r"\d+(?:\.\d+)?", nodig(row_blob(x)))), "value absent")
        kp, op = set(k.get("pages") or []), row_pages(x)
        cite = str(x.get("rfp_page") or x.get("source_file") or x.get("evidence_file") or "")
        amend_file = k.get("amended_by") if k.get("amended_by") and same_file(k.get("amended_by"), cite) else None
        qfile = amend_file or k.get("file")
        q = x.get("source_quote") or x.get("quote")
        if amend_file:  # an amended row citing the amendment page that carries its final text
            okp = bool(op) and bool(quote_on_pages(src_dir, amend_file, op, q))
        else:
            okp = bool(op) and op <= kp
        c.add("eligibility", f"{label}: page", okp, f"pipeline cited {sorted(op)}, actual {sorted(kp)}")
        ok = quote_on_pages(src_dir, qfile, op or kp, q)
        if ok is not None or not q:
            c.add("eligibility", f"{label}: evidence quote on the page", bool(ok), "no quote" if not q else "quote not found on the cited page")
    for i, x in enumerate(pq):
        if i not in taken:
            c.add("eligibility", f"no extra row: {str(x.get('title'))[:50]}", False, "row not in the tender's eligibility table")

    # --- technical
    tq = [x for x in (r.get("tq_criteria") or []) if isinstance(x, dict)]
    groups: dict[str, list[dict]] = {}
    for x in tq:
        groups.setdefault(sl_norm(x.get("rfp_sl_no") or x.get("sl") or x.get("id")), []).append(x)
    ktq = key.get("tq_criteria") or []
    if not ktq:
        c.add("technical", "no technical rows (tender has no technical marks)", not tq, f"pipeline gave {len(tq)} rows")
    gtaken = set()
    for k in ktq:
        g = sl_norm(k.get("sl"))
        rows = groups.get(g) if g in groups else None
        if rows is None and g:  # the pipeline split the row into sub-rows (2 -> 2(a), 2(b) / 2.1, 2.2)
            subs = [gk for gk in groups if gk not in gtaken and gk != g
                    and re.match(rf"^{re.escape(g)}(\s*[(.\-]\s*[a-z0-9ivx]+\)?)+$", gk)]
            if subs:
                rows = [x for gk in subs for x in groups[gk]]
                gtaken.update(subs)
        if rows is None:  # content fallback: same max marks and a shared title word
            words = set(re.findall(r"[a-z]{5,}", norm(k.get("title"))))
            for gk, rs in groups.items():
                if gk in gtaken:
                    continue
                m = sum(num(x.get("max_marks")) or 0 for x in rs)
                if num_eq(m, k.get("max_marks")) and words & set(re.findall(r"[a-z]{5,}", norm(row_blob(rs[0])))):
                    rows, g = rs, gk
                    break
        label = f"TQ {k.get('sl')} {k.get('title', '')[:40]}"
        if rows is None:
            c.add("technical", f"{label}: present", False, "missing")
            c.add("technical", f"{label}: marks {k.get('max_marks')}", False, "row missing")
            continue
        gtaken.add(g)
        blob = nodig(json.dumps(rows, ensure_ascii=False))
        c.add("technical", f"{label}: present", True)
        m = sum(num(x.get("max_marks")) or 0 for x in rows)
        c.add("technical", f"{label}: marks {k.get('max_marks')}", num_eq(m, k.get("max_marks")), f"pipeline gave {m}")
        kp = set(k.get("pages") or [])
        bad = [sorted(row_pages(x)) for x in rows if not (row_pages(x) and row_pages(x) <= kp)]
        c.add("technical", f"{label}: page", not bad, f"pipeline cited {bad}, actual {sorted(kp)}")
        printed = [s for s in (k.get("slabs") or []) if not s.get("derived") and num(s.get("marks")) is not None]
        if printed:
            got = sorted(num(s.get("marks")) for x in rows for s in (x.get("slabs") or []) if num(s.get("marks")) is not None)
            want = sorted(num(s.get("marks")) for s in printed)
            if len(printed) == len(k["slabs"]):
                ok = got == want
            else:  # derived slabs are not required: the printed ones must be there
                rest = list(got)
                ok = all(rest.remove(w) is None if w in rest else False for w in want)
            c.add("technical", f"{label}: slab marks {want}", ok, f"pipeline slab marks {got}")
        kparts = [p for p in (k.get("parts") or []) if num(p.get("marks")) is not None and not p.get("derived")]
        if kparts:
            row_marks = sorted(num(x.get("max_marks")) or 0 for x in rows)
            want = sorted(num(p.get("marks")) for p in kparts)
            in_text = all(re.search(rf"(?<![\d.]){re.escape(f'{w:g}')}(?![\d.])", blob) for w in want)
            c.add("technical", f"{label}: parts {want}", row_marks == want or in_text, f"rows {row_marks}; parts not all stated")
        if k.get("cv_roles"):
            role_ok, sub_ok = [], []
            for role in k["cv_roles"]:
                rw = [w for w in re.findall(r"[a-z]{2,}", norm(role["role"])) if w not in ("cum", "and", "the", "engineer", "expert", "senior", "of")][:2] or ["xxx"]
                rrows = [x for x in rows if any(re.search(rf"\b{re.escape(w)}\b", nodig(json.dumps(x, ensure_ascii=False))) for w in rw)]
                rblob = nodig(json.dumps(rrows or rows, ensure_ascii=False))
                rm = num(role.get("marks"))
                role_ok.append(bool(rrows) and (any(num_eq(x.get("max_marks"), rm) for x in rrows) or re.search(rf"\b{rm:g}\b", rblob) is not None))
                subs = role.get("sub") or []
                if subs:
                    # each sub-mark must be stated next to its own label (or as the role's split rows)
                    sub_ok.append(all(re.search(rf"{re.escape(norm(s['label']).split()[0][:6])}[^\]}}]{{0,90}}?\b{num(s['marks']):g}\b", rblob) for s in subs))
            c.add("technical", f"{label}: CV roles and marks", all(role_ok), f"per role {role_ok}")
            if sub_ok:
                c.add("technical", f"{label}: CV sub-marks", all(sub_ok), f"per role {sub_ok}")
    if ktq:
        total = sum(num(x.get("max_marks")) or 0 for x in tq)
        c.add("technical", f"technical marks add up to {kem.get('total_technical_marks')}", num_eq(total, kem.get("total_technical_marks")), f"sum {total}")
        for gk in groups:
            if gk not in gtaken:
                c.add("technical", f"no extra technical row: {gk}", False, "not a technical row of this tender")

    # --- ambiguities (reported, not in the headline)
    amb_out = json.dumps(r.get("ambiguities") or [], ensure_ascii=False)
    amb = []
    for a in key.get("ambiguities") or []:
        q = norm(a.get("quote"))
        words = set(re.findall(r"[a-z0-9]{4,}", q))
        o = norm(amb_out)
        hit = (q and q[:40] in o) or (words and len(words & set(re.findall(r"[a-z0-9]{4,}", o))) >= 0.6 * len(words))
        amb.append({"page": a.get("page"), "issue": str(a.get("issue"))[:120], "found": bool(hit)})

    head = [i for i in c.items]
    passed = sum(i["ok"] for i in head)
    by = {}
    for i in head:
        s = by.setdefault(i["section"], [0, 0])
        s[0] += i["ok"]
        s[1] += 1
    return {"passed": passed, "total": len(head), "accuracy": round(100 * passed / max(1, len(head)), 1),
            "by_section": {k: f"{v[0]}/{v[1]}" for k, v in by.items()},
            "failures": [i for i in head if not i["ok"]],
            "ambiguities_found": f"{sum(a['found'] for a in amb)}/{len(amb)}", "ambiguities": amb}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--key", required=True)
    ap.add_argument("--rubric", required=True)
    ap.add_argument("--sources")
    ap.add_argument("--json")
    a = ap.parse_args()
    key = json.loads(Path(a.key).read_text())
    raw = Path(a.rubric).read_text()
    try:
        r = json.loads(raw)
    except Exception:
        m = re.search(r"\{[\s\S]*\}", raw)
        r = json.loads(m.group()) if m else {}
    if "rubric" in r and isinstance(r["rubric"], dict):
        r = r["rubric"]
    s = score(key, r, a.sources)
    print(f"{key.get('tender_id')}: {s['passed']}/{s['total']} = {s['accuracy']}%  {s['by_section']}  ambiguities {s['ambiguities_found']}")
    for f in s["failures"]:
        print(f"  FAIL [{f['section']}] {f['check']}: {f['detail']}")
    if a.json:
        Path(a.json).write_text(json.dumps(s, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
