"""'Turnover excluding other income': the certified turnover is compared with the line 'Revenue from operations' of the audited profit and loss account.

A CA certificate says 'Turnover' and not what is in it. When the same sum stands in the profit and loss account of that year as revenue from operations,
other income is not in it. A year whose line is not found, or shows another sum, says nothing."""
from __future__ import annotations

import re
from typing import Any

from . import patterns as P

ASKED = re.compile(r"\b(?:excluding|without|exclusive\s+of|not\s+includ\w+|net\s+of)\s+(?:any\s+|the\s+)?(?:(?!and\b)\w+\s+){0,3}?other\s+income\b|\bother\s+income\b[^.;]{0,40}\b(?:not|excluded|ignored)\b|"
                   r"\brevenues?\s+from\s+(?:business\s+|core\s+)?operations?\b", re.I)
SHOWN = "the audited profit and loss accounts print the same sums as revenue from operations, so other income is not in them"
_LINE = re.compile(r"[^\n]*\brevenues?\s+from\s+operations?\b[^\n]*", re.I)


def same_as_accounts(statements: list[tuple[dict, dict, dict[int, str]]], values: dict[str, float], bag: Any) -> list[str]:
    """Evidence ids, one per year of ``values``, when every one of these sums is printed as that year's revenue from operations; else []."""
    ids = {}
    for _, meta, pages in statements:
        for n, text in sorted(pages.items()):
            line = _LINE.search(text)
            if not line or not P.statement_year(text):
                continue
            unit = P.amount_unit(text)[0]
            for _, figure in P._numbers(line.group(0)):
                for fy, asked in values.items():
                    if fy not in ids and asked and any(abs(figure * m - asked) <= 0.001 * asked for m in {unit, 1.0}):
                        if got := bag.add_quote(meta, pages, line.group(0).strip(" |"), page=n, extracted_by="pattern", fact=f"revenue from operations FY {fy}: \u20b9{asked:,.0f}", supports="turnover without other income"):
                            ids[fy] = got
    return [ids[fy] for fy in values] if values and set(ids) == set(values) else []
