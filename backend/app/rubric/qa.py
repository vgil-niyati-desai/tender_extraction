"""Stage C4: pre-bid reply / corrigendum tables, row by row.

The rows are split in code (PyMuPDF table detection on typed pages; <tr>/<td> rows of an OCR reading). A focused
Gemma question per batch classifies each row: no_change / clarification / amendment (with clause, before, after,
impact). Only amendment rows become corrigenda_changes; ``amend.apply_changes`` then applies them to the rows they name.
"""
from __future__ import annotations

import concurrent.futures as cf
import html
import re
from dataclasses import dataclass, field

from .authority import row_verdict
from ..settings import RUBRIC_MODEL, Settings
from .gateway import Gateway, GatewayError, parse_json_lenient
from .unanswered import note_gap, why_not

ROW_BATCH = 25
MAX_QA_CALLS = 12
_TR = re.compile(r"(?is)<tr[^>]*>(.*?)</tr>")
_TD = re.compile(r"(?is)<t[dh][^>]*>(.*?)</t[dh]>")
_HEADER = re.compile(r"(?i)quer|repl|response|clarification|clause|existing|amended|revised|remarks?")


@dataclass
class QAResult:
    changes: list[dict] = field(default_factory=list)
    rows: int = 0
    by_class: dict[str, int] = field(default_factory=dict)
    calls: int = 0


def table_rows(pages: list[dict]) -> list[dict]:
    """[{page, cells}] for every table row of the file (typed tables via PyMuPDF; OCR HTML tables)."""
    out: list[dict] = []
    for p in pages:
        text = p.get("text") or ""
        if "<tr" in text.lower():
            for tr in _TR.findall(text):
                cells = [re.sub(r"\s+", " ", html.unescape(re.sub(r"<[^>]+>", " ", c))).strip() for c in _TD.findall(tr)]
                if sum(1 for c in cells if c) >= 2:
                    out.append({"page": p["page"], "cells": cells})
        elif p.get("path") and str(p.get("path")).lower().endswith(".pdf") and p.get("method") == "digital":
            try:
                import pymupdf

                with pymupdf.open(p["path"]) as doc:
                    for t in doc[p["page"] - 1].find_tables().tables:
                        for row in t.extract():
                            cells = [re.sub(r"\s+", " ", str(c or "")).strip() for c in row]
                            if sum(1 for c in cells if c) >= 2:
                                out.append({"page": p["page"], "cells": cells})
            except Exception:  # noqa: BLE001 - no table detected on this page
                continue
    return out


RULES = (
    "Each row below comes from a table in the tender file {name} (pre-bid replies / corrigendum); cells are separated "
    "by ' | '. For each row decide its class:\n"
    "- no_change: the reply keeps the tender as it is ('as per RFP', 'no change', 'remains same', 'not accepted', "
    "'refer corrigendum ...', a request turned down)\n"
    "- clarification: it explains without changing any requirement, value, date or document\n"
    "- amendment: it changes the tender - a new or deleted clause, value, date, form or document.\n"
    "For an amendment row also give clause_ref (the clause / section it changes), before (the old text or value when "
    "the row states it), after (the new text or value exactly as written in the row) and impact (date | fee | "
    "eligibility | technical | scope | form | other).\n"
    'Return {{"rows": [{{"n": <row number>, "class": "no_change|clarification|amendment", "clause_ref": "...", '
    '"before": "...", "after": "...", "impact": "..."}}]}} with one entry per row.\n\nROWS:\n'
)


def classify_rows(name: str, rows: list[dict], gw: Gateway, cfg: Settings) -> QAResult:
    res = QAResult(rows=len(rows))
    header = next((r for r in rows[:3] if _HEADER.search(" ".join(r["cells"]))), None)
    body = [r for r in rows if r is not header]
    batches = [body[i:i + ROW_BATCH] for i in range(0, len(body), ROW_BATCH)][:MAX_QA_CALLS]

    def run(batch_i: int) -> list[dict]:
        batch = batches[batch_i]
        start = batch_i * ROW_BATCH
        listing = ("HEADER: " + " | ".join(header["cells"]) + "\n" if header else "") + "\n".join(
            f"{start + k + 1}. [p.{r['page']}] " + " | ".join(c[:600] for c in r["cells"]) for k, r in enumerate(batch))
        try:
            ans = gw.chat(purpose="rubric_qa_rows", section="amendments", model=RUBRIC_MODEL, max_tokens=5000,
                          temperature=0.0, think=False, json_mode=True,
                          messages=[{"role": "system", "content": "You read tender pre-bid reply tables. Return strict JSON only."},
                                    {"role": "user", "content": RULES.format(name=name) + listing}])
            data = parse_json_lenient(ans.content) if ans.finish_reason != "length" else {}
            if not data:
                note_gap(gw, "rubric_qa_rows", len(batch), why=why_not(finish_reason=ans.finish_reason))
        except (GatewayError, ValueError) as error:
            note_gap(gw, "rubric_qa_rows", len(batch), why=why_not(error))
            data = {}
        out = []
        for x in data.get("rows") or []:
            if not isinstance(x, dict):
                continue
            cls = str(x.get("class") or "").lower()
            out.append(dict(x, **{"class": cls}))
        return out

    res.calls = len(batches)
    with cf.ThreadPoolExecutor(4) as ex:
        for answers in ex.map(run, range(len(batches))):
            for x in answers:
                res.by_class[x["class"]] = res.by_class.get(x["class"], 0) + 1
                if x["class"] == "amendment" and str(x.get("after") or "").strip():
                    n0 = int(x["n"]) - 1 if str(x.get("n") or "").isdigit() else -1
                    if 0 <= n0 < len(body) and row_verdict(body[n0]["cells"], header["cells"] if header else None, x.get("before"), x.get("after")) == "no":
                        res.by_class["query_not_accepted"] = res.by_class.get("query_not_accepted", 0) + 1
                        continue  # the bidder asked for it; the authority's reply keeps the tender as it is
                    n = int(x["n"]) - 1 if str(x.get("n") or "").isdigit() else -1
                    page = body[n]["page"] if 0 <= n < len(body) else None
                    res.changes.append({"source_file": name, "clause_ref": x.get("clause_ref"), "before": x.get("before"),
                                        "after": x.get("after"), "impact": x.get("impact") or "other",
                                        "page": f"p.{page}" if page else None, "extracted_by": "qa_rows"})
    return res
