"""'... experience for number of years as indicated above in bid document': a condition whose value is printed elsewhere, in a field
of the bid details ('Years of Past Experience Required ...  7 Year (s)', 'Average Annual Turnover: Rs. 4 Crore'). Without the value
there is nothing to judge; the field alone does not say what is asked. The two are joined, each with its page. When the value cannot
be found with certainty the condition says so: never another party's number, never a silent gap."""
from __future__ import annotations

import re
from typing import Any

_POINTS = re.compile(r"(?i)\b(?:as\s+)?(?:indicated|mentioned|specified|given|stated|shown|prescribed|defined|notified|stipulated|laid\s+down|set\s+out|furnished|displayed)\s+(?:above|below|elsewhere|overleaf|"
                     r"(?:in|under|at|against)\s+(?:the\s+)?(?:\w+\s+){0,2}?(?:bid|tender|nit|data|summary|details?|particulars|schedule|notice|key|sheet)(?:\s+\w+){0,2})\b")
_AMOUNT = r"(?:(?:rs\.?|inr|\u20b9)\s*[\d,.]*\d(?:\s*/-)?(?:\s*(?:lakhs?|lacs?|crores?|cr\.?|millions?))?|[\d,.]*\d\s*(?:lakhs?|lacs?|crores?|cr\b\.?))"
_VALUE = rf"(?:{_AMOUNT}|\d[\d,.]*\s*(?:%|per\s?cent|years?|months?|days?|hours?|units?|nos?\.?|numbers?))\s*(?:\(\s*s?\s*\))?"
_ALONE = re.compile(rf"(?i)^\s*({_VALUE})\s*$")
_BESIDE = re.compile(rf"(?i)^\s*(\S.{{6,140}}?)\s*(?::|\||\t|\s{{3,}}|\.{{3,}})\s*({_VALUE})\s*\|?\s*$")
_SMALL = {"the", "for", "and", "same", "required", "last", "with", "from", "this", "that", "bid", "document", "bidder", "minimum", "must", "should", "have"}
NOT_FOUND = "value not found in the tender documents"


def _words(t: Any) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-z]{3,}", str(t or "").lower())} - {w.rstrip("s") for w in _SMALL}


def _kind(value: str) -> str:
    v = value.lower()
    if re.search(_AMOUNT, v, re.I):
        return "money"
    m = re.search(r"%|per\s?cent|year|month|day|hour|unit|no", v)
    return {"percent": "%", "per cent": "%"}.get(m.group(0), m.group(0)) if m else ""


def fields(pages: list[dict]) -> list[dict]:
    """The fields of the bid details: a value beside its label, or alone on the line under it (the English part of a label in two
    languages)."""
    out: list[dict] = []
    for p in pages:
        lines = [ln.strip() for ln in str(p.get("text") or "").splitlines()]
        for n, line in enumerate(lines):
            beside, alone = _BESIDE.match(line), _ALONE.match(line)
            if beside and not re.search(r"(?i)\b(?:shall|must|should|has|have|is|are|will)\b", beside.group(1)):
                label, value = beside.group(1), beside.group(2)
            elif alone:
                value, up = alone.group(1), []
                for prev in reversed(lines[max(0, n - 4):n]):
                    if not prev or _ALONE.match(prev) or _BESIDE.match(prev) or re.fullmatch(r"(?i)yes|no|na|n/a", prev) or prev.endswith((".", ";")):
                        break
                    up.insert(0, prev)
                label = " ".join(up)
            else:
                continue
            label = re.sub(r"\s+", " ", re.split(r"[^\x20-\x7e]+", label)[-1]).strip(" /%:|-")
            if len(_words(label)) >= 1 and label[:1].isupper():
                out.append({"label": label, "value": re.sub(r"\s+", " ", value).strip(), "kind": _kind(value), "file": p.get("file") or "", "page": p.get("page")})
    return out


def _wanted(req: str) -> tuple[re.Match, str] | None:
    """The pointer of a condition and the kind of value it stands for; None when it points at no threshold ('documents as listed
    below') or the value is printed in the condition itself."""
    for m in _POINTS.finditer(req):
        before = req[max(0, m.start() - 260):m.start()]
        near = before[-110:]
        unit = re.search(r"(?i)\bnumber\s+of\s+(year|month|day)s?\b", near)
        if unit:
            kind = unit.group(1).lower()
        elif re.search(r"(?i)\bpercent(?:age)?\b|\bper\s?cent\b|%", near):
            kind = "%"
        elif re.search(r"(?i)\b(?:turnover|net\s*-?\s*worth|solvency|amount|value|limit|revenue|credit|sum)\b", before):
            kind = "money"
        elif re.search(r"(?i)\b(?:years?|period|duration)\b[^.;]{0,30}$", near):
            kind = "year"
        else:
            continue
        has = {"money": rf"(?i){_AMOUNT}", "%": r"(?i)\d\s*(?:%|per\s?cent)"}.get(kind)
        if has and re.search(has, req):
            return None
        return m, kind
    return None


def _party(text: str) -> str:
    return "oem" if re.search(r"(?i)\boem\b|\bmanufacturer", text) else "partner" if re.search(r"(?i)\b(?:consortium|jv|lead)\s+(?:member|partner)|\bsub-?contractor", text) else ""


def _field_for(row: dict, found: list[dict]) -> tuple[dict | None, str]:
    """(the field, '') or (None, the pointer) when none fits with certainty; (None, '') when the row points at no value."""
    req = re.sub(r"\s+", " ", str(row.get("requirement") or ""))
    want = _wanted(req)
    if want is None:
        return None, ""
    m, kind = want
    head = f"{row.get('title') or ''} {req[:m.end()]}"
    about = _words(f"{head} {req[m.end():m.end() + 160]}")
    named = _party(req[:m.start()])
    scored = []
    for f in found:
        other = _party(f["label"])
        if f["kind"] != kind or other and not (named and re.search(rf"(?i)\b{other}", req)) or named and not other and not re.search(r"(?i)\bbidder", req):
            continue
        own = _words(f["label"])
        scored.append((len(own & about) / len(own), f))
    scored.sort(key=lambda x: -x[0])
    if not scored or scored[0][0] < 0.5 or any(s == scored[0][0] and f["value"] != scored[0][1]["value"] for s, f in scored[1:]):
        return None, m.group(0)
    return scored[0][1], ""


def follow_pointers(rows: list[dict], pages: list[dict] | None) -> tuple[list[dict], int]:
    """Bid rows that point at a field get its label and value, with the page; the field read as a row of its own goes into them.
    A row whose value is not found says so in its text and asks for a review."""
    if not pages or not any(_POINTS.search(str(r.get("requirement") or "")) for r in rows):
        return rows, 0
    found, out, done = fields(pages), [dict(r) for r in rows], 0
    gone: set[int] = set()
    flat = lambda t: re.sub(r"[^a-z0-9%]+", "", str(t or "").lower())  # noqa: E731
    several = len({p.get("file") for p in pages}) > 1
    for r in out:
        if str(r.get("stage") or "bid") != "bid" or NOT_FOUND in str(r.get("requirement") or "") or any(
                p.get("title") == "Value printed in the bid details" for p in r.get("parts") or [] if isinstance(p, dict)):
            continue
        f, pointer = _field_for(r, found)
        if f is None:
            if pointer:
                r["requirement"] = f"{str(r['requirement']).rstrip()} [{NOT_FOUND}: the tender only says \"{pointer.strip()}\"]"
                r["needs_review"] = True
                r["review_reasons"] = [*(r.get("review_reasons") or []), f"the value this condition points to (\"{pointer.strip()}\") was not found with certainty; look it up in the tender"]
            continue
        if flat(f["label"]) + flat(f["value"]) in flat(r.get("requirement")):
            continue
        at = f"{f['file']} p.{f['page']}" if several else f"p.{f['page']}"
        r["requirement"] = f"{str(r['requirement']).rstrip()} {f['label']}: {f['value']}"
        r["parts"] = [*(r.get("parts") or []), {"title": "Value printed in the bid details", "rfp_page": at, "requirement": f"{f['label']}: {f['value']}"}]
        done += 1
        for k, o in enumerate(out):
            text = flat(o.get("requirement"))
            if o is not r and flat(f["label"]) in text and flat(f["value"]) in text and len(text) <= len(flat(f["label"] + f["value"])) + 60 and not o.get("variants"):
                gone.add(k)
    return [r for k, r in enumerate(out) if k not in gone], done
