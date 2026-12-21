"""Remove leftover HTML markup from the user-facing text of a finished rubric.

The OCR reader (lightonocr) writes tables as HTML (``<table><tr><td>…``) and the model sometimes copies that markup
into its quotes, e.g. ``Digital Transformation Specialist:</strong>``. Reviewers then see raw tags in the UI and the
report. ``clean_rubric_text`` runs only on the FINAL rubric, after validation, confidence and the second opinion have
read it; page text (pages.json) and the model's raw answer are never touched, so the evidence checks (whose ``norm``
already ignores tags on both sides) and ``rubric_cli --revalidate`` see exactly what they saw before.
"""
from __future__ import annotations

import html
import re
from typing import Any

# Real HTML tags only: a known element name right after '<' or '</', then nothing or attributes, then '>'.
# "turnover > 5 Cr", "< 5%" and "a <less than 5 and > 3" are left alone.
_NAMES = ("a|abbr|b|big|blockquote|body|br|caption|center|code|col|colgroup|dd|del|div|dl|dt|em|font|h[1-6]|head|hr|"
          "html|i|img|ins|li|mark|ol|p|pre|s|small|span|strike|strong|sub|sup|table|tbody|td|tfoot|th|thead|tr|tt|u|ul")
TAG = re.compile(rf"</?(?:{_NAMES})(?:\s[^<>]*)?/?>", re.IGNORECASE)
# Tags that separate blocks of text: a line break between them; table cells get a space.
_BLOCK_TAG = (r"</?(?:br|p|div|li|ul|ol|tr|table|thead|tbody|tfoot|caption|h[1-6]|hr|blockquote|pre|dd|dt|dl)"
              r"(?:\s[^<>]*)?/?>")
_BLOCK = re.compile(_BLOCK_TAG, re.IGNORECASE)
_CELL_TAG = r"</?(?:td|th)(?:\s[^<>]*)?/?>"
# A run of separating tags plus the layout whitespace around them (OCR tables are pretty-printed):
# one line break if the run has a block tag (row / paragraph end), else one space (cell to cell).
_SEP_RUN = re.compile(rf"(?:\s*(?:{_BLOCK_TAG}|{_CELL_TAG}))+\s*", re.IGNORECASE)
ENTITY = re.compile(r"&(?:#\d{1,7}|#[xX][0-9a-fA-F]{1,6}|[a-zA-Z][a-zA-Z0-9]{1,31});")

# Keys whose string values reviewers read as quoted / extracted text.
TEXT_KEYS = frozenset({
    "source_quote", "quote", "quote_by_model", "text", "clause_text", "requirement", "requirement_before",
    "amendment_text", "before", "after", "description", "title", "issue",
})
# Code-owned bookkeeping that is not shown as quoted text.
_SKIP_TOP = frozenset({"extraction", "validation"})


def strip_html(s: str) -> str:
    """Tags out (block tags -> newline, cells -> space), entities decoded, repeated whitespace collapsed.
    A string with no tag and no entity comes back unchanged (same object)."""
    if not isinstance(s, str) or ("<" not in s and "&" not in s):
        return s
    has_tag = bool(TAG.search(s))
    has_ent = bool(ENTITY.search(s))
    if not (has_tag or has_ent):
        return s
    t = s
    if has_tag:
        t = _SEP_RUN.sub(lambda m: "\n" if _BLOCK.search(m.group(0)) else " ", t)
        t = TAG.sub("", t)
    if has_ent:
        t = html.unescape(t)
    t = t.replace(" ", " ")
    t = re.sub(r"[ \t\f\v]+", " ", t)
    t = re.sub(r" *\n *", "\n", t)
    t = re.sub(r"\n{3,}", "\n\n", t)
    return t.strip()


def clean_rubric_text(rubric: dict) -> int:
    """Clean every TEXT_KEYS string in place (outside ``extraction`` / ``validation``). Returns how many changed."""
    changed = 0

    def walk(node: Any) -> None:
        nonlocal changed
        if isinstance(node, dict):
            for k, v in node.items():
                if isinstance(v, str):
                    if k in TEXT_KEYS:
                        new = strip_html(v)
                        if new != v:
                            node[k] = new
                            changed += 1
                elif isinstance(v, (dict, list)):
                    walk(v)
        elif isinstance(node, list):
            for item in node:
                if isinstance(item, (dict, list)):
                    walk(item)

    if isinstance(rubric, dict):
        for key, value in rubric.items():
            if key not in _SKIP_TOP and isinstance(value, (dict, list)):
                walk(value)
    return changed
