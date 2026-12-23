"""May this row's Meets stand? The ONE place where that is asked for technical rows.

``why_not`` gets the whole condition, the questions that were really asked and what they rest on, and returns the reasons why nothing in the row may be called proven; [] lets it stand. It FAILS
CLOSED: an error, no model or no complete list is a reason, never a pass. Whatever wins the comparison of approaches (issue_board/FALSE_MEETS_BAKEOFF.md) replaces ``GUARD`` below or is
put behind it; nothing else in this package has to change. ``match`` lowers the row, names the reasons and flags it for a person.
"""
from __future__ import annotations

from typing import Any, Callable

from backend.app.qualify import experience as X

from . import items as I
from . import whole_row
from .asked import checklist


def by_words(ctx: Any, row: dict[str, Any]) -> list[str]:
    """The words and figures of the row that restrict something and stood in no question. The checklist says which of them ask something; without a whole list all of them do."""
    item, kind = row["item"], row["kind"]
    figures = {**item, **{k: X.plain_numbers(str(item[k])) for k in ("title", "description", "source_quote", "_parent_text") if item.get(k)}}  # 'five hundred employees' is 500
    asked = [X.plain_numbers(q) for q in row["asked"]]
    left = whole_row.unasked(figures, asked, row["tested"])
    if left and ctx.llm.enabled:
        got = checklist(ctx.llm, str(item.get("title") or ""), str(item.get("description") or item.get("source_quote") or ""), str(item.get("_parent_text") or ""), section=item["id"])
        if got["ok"]:  # (the list prints the row's own words: numbers in words too)
            # a heading names the subject; only where it goes into the question anyway (past work) can it restrict something
            title = whole_row.limits(str(item.get("title") or ""))
            settled = choices_asked(got["asked"], whole_row.limits(" ".join(asked)))  # 'NABL accreditation or recognition by BIS': one whole branch was looked at, that is enough
            said = whole_row.limits(X.plain_numbers(" ".join(a["words"] for a in got["asked"] if (a["either"] or " ")[0] not in settled and
                                                             not (a["kind"] == "unclear" and kind != I.EXPERIENCE and whole_row.limits(a["words"]) <= title))))
            left = [w for w in left if whole_row.limits(w) & said]
    return [f"the row also says '{', '.join(left[:8])}', which no check has looked at"] if left else []


def choices_asked(entries: list[dict[str, Any]], have: set[str]) -> set[str]:
    """The choices ('a' of 'a1', 'a2') of which one whole branch stands in the questions."""
    branches: dict[str, set[str]] = {}
    for a in entries:
        if a.get("either"):
            branches.setdefault(a["either"], set()).update(whole_row.limits(X.plain_numbers(a["words"])))
    return {mark[0] for mark, words in branches.items() if words and words <= have}


GUARD: Callable[[Any, dict[str, Any]], list[str]] = by_words


def why_not(ctx: Any, row: dict[str, Any]) -> list[str]:
    """``row``: item (title, description, _parent_text ...), kind (items.EXPERIENCE ...), asked (every question put and what a check used without one), tested (figures the marking scheme
    tests), units (what is called proven, with evidence and quotes), pq (PQ's verdicts and parts)."""
    try:
        return list(GUARD(ctx, row))
    except Exception as error:  # noqa: BLE001 - it fails closed
        return [f"whether everything the row asks was checked could not be established ({type(error).__name__})"]
