"""'... experience for number of years as indicated above in bid document': a condition whose value is printed elsewhere, in a field
of the bid details ('Years of Past Experience Required for same/similar service  7 Year (s)'). Without the value there is nothing
to judge; the field alone does not say what is asked. The two are joined, each with its page."""
from __future__ import annotations

import re
from typing import Any

_POINTS = re.compile(r"(?i)\b(?:indicated|mentioned|specified|given|stated|shown|prescribed)\s+(?:above|below|elsewhere|in\s+(?:the\s+)?bid\s+(?:documents?|details?))\b")
_VALUE = re.compile(r"(?i)^\s*(?:(?:rs\.?|inr|\u20b9)\s*)?\d[\d,.]*\s*(lakhs?|crores?|years?|months?|days?|%)\s*(?:\(s\))?\s*$")
_SMALL = {"the", "for", "and", "same", "required", "last", "with", "from", "this", "that", "bid", "document", "bidder", "minimum", "must", "should", "have"}


def _words(t: Any) -> set[str]:
    return {w.rstrip("s") for w in re.findall(r"[a-z]{3,}", str(t or "").lower())} - {w.rstrip("s") for w in _SMALL}


def fields(pages: list[dict]) -> list[dict]:
    """The fields of the bid details: a value alone on its line under its label (the English part of a label in two languages)."""
    out: list[dict] = []
    for p in pages:
        lines = [ln.strip() for ln in str(p.get("text") or "").splitlines()]
        for n, line in enumerate(lines):
            m = _VALUE.match(line)
            if not m:
                continue
            up: list[str] = []
            for prev in reversed(lines[max(0, n - 4):n]):
                if not prev or _VALUE.match(prev) or re.fullmatch(r"(?i)yes|no|na|n/a", prev) or prev.endswith((".", ";")):
                    break
                up.insert(0, prev)
            label = re.sub(r"\s+", " ", re.split(r"[^\x20-\x7e]+", " ".join(up))[-1]).strip(" /%:-")
            if len(_words(label)) >= 2 and label[:1].isupper():
                out.append({"label": label, "value": re.sub(r"\s+", " ", line), "unit": m.group(1).lower().rstrip("s"), "file": p.get("file") or "", "page": p.get("page")})
    return out


def _field_for(row: dict, found: list[dict]) -> dict | None:
    req = re.sub(r"\s+", " ", str(row.get("requirement") or ""))
    m = _POINTS.search(req)
    if not m:
        return None
    before = req[max(0, m.start() - 260):m.start()]
    unit = re.search(r"(?i)\bnumber\s+of\s+(year|month|day)s?\b[^.]{0,40}$", before)
    money = re.search(r"(?i)\b(?:turnover|net\s*worth|amount|value)\b", before)
    about = _words(f"{row.get('title') or ''} {req[:m.end() + 160]}")
    scored = []
    for f in found:
        if unit and f["unit"] != unit.group(1).lower() or not unit and money and f["unit"] not in ("lakh", "crore", "%"):
            continue
        if bool(re.search(r"(?i)\boem\b", f["label"])) != bool(re.search(r"(?i)\boem\b", before)):
            continue
        own = _words(f["label"])
        scored.append((len(own & about) / len(own), f))
    scored.sort(key=lambda x: -x[0])
    if not scored or scored[0][0] < 0.5 or len(scored) > 1 and scored[1][0] == scored[0][0] and scored[1][1]["value"] != scored[0][1]["value"]:
        return None  # no field, or two that fit alike: the pointer stays as printed
    return scored[0][1]


def follow_pointers(rows: list[dict], pages: list[dict] | None) -> tuple[list[dict], int]:
    """Bid rows that point at a field get its label and value, with the page; the field read as a row of its own goes into them."""
    if not pages or not any(_POINTS.search(str(r.get("requirement") or "")) for r in rows):
        return rows, 0
    found, out, done = fields(pages), [dict(r) for r in rows], 0
    gone: set[int] = set()
    flat = lambda t: re.sub(r"[^a-z0-9]+", "", str(t or "").lower())  # noqa: E731
    several = len({p.get("file") for p in pages}) > 1
    for r in out:
        f = _field_for(r, found) if str(r.get("stage") or "bid") == "bid" else None
        if f is None or flat(f["label"]) + flat(f["value"]) in flat(r.get("requirement")):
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
